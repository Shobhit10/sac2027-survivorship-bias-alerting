"""E3 driver (PROTOCOL.md Sections 3-4): per rule, exclusions, then modes M1, M2, M3 x up to K scenarios
(stop per mode at the first hazard), witnesses, one JSON line per rule.

Usage (pod):
  python3 run_e3.py --bundle bundle_e3.jsonl --promtool /bin/promtool --out ../runs/e3_run.jsonl \
                    --witness-dir ../witnesses --workers 8 [--shard 0 --nshards 2] [--selx selx/selx-linux-amd64]
Resumable: rule_ids already in --out are skipped. Rule labels: H, N, V, X (excluded), ERR (harness error;
not a protocol label - such rules are re-run after the fix, see README_RUN.md). Each rule and mode stops after
--max-mode-seconds of wall clock (A3, default 1800 s): same label rule, sub-flag "truncated", scenarios tried.
"""
import argparse
import json
import multiprocessing as mp
import os
import platform
import shutil
import subprocess
import sys
import time
import traceback
from collections import Counter
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import oracle_e3  # noqa: E402
import scengen  # noqa: E402
from e3util import fmt_duration  # noqa: E402

HARNESS_VERSION = "e3-harness-1.1"   # 1.1 = AMENDMENTS.md A1 (levels per template) and A3 (cap per rule and mode)
K_DEFAULT = 150
BATCH_DEFAULT = 10
MODE_CAP_DEFAULT = 1800             # A3: 30 min wall clock per rule and mode
WINDOW_MAX_S = 26 * 3600


# ---------------------------------------------------------------------------------------------
# Section 3: exclusions
def static_exclusion(rec):
    """Exclusions decidable from the bundle, in protocol order. Returns (reason, detail) or None."""
    if not rec["selx"].get("ok"):
        return "parse_error", rec["selx"].get("error")
    for rr in rec.get("recording_rules", []):
        if not rr["selx"].get("ok"):
            return "parse_error_recording_rule", f"{rr['record']}: {rr['selx'].get('error')}"
    res = rec.get("resolution", {})
    if res.get("undefined"):
        return "undefined_recording_rule", ",".join(res["undefined"])
    if res.get("ambiguous"):
        return "multiply_defined_recording_rule", ",".join(res["ambiguous"])
    if res.get("cycle"):
        return "recording_rule_cycle", ",".join(res["cycle"])
    for sx in [rec["selx"]] + [rr["selx"] for rr in rec.get("recording_rules", [])]:
        vals = [sx.get("max_range_s", 0), sx.get("max_offset_s", 0)]
        for s in sx.get("selectors", []):
            vals += [s.get("range_s") or 0, s.get("offset_s") or 0]
            for q in s.get("subqueries", []):
                vals += [q.get("range_s") or 0, q.get("offset_s") or 0]
        if max(vals) > WINDOW_MAX_S:
            return "window_or_offset_gt_26h", f"{max(vals):g}s"
    return None


# ---------------------------------------------------------------------------------------------
def _write(path, text):
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)


def _observed(pr, group, checkpoints):
    return {t: set(pr.firing(group, t)) for t in checkpoints}


def _labels_wo_alertname(key):
    return {n: v for n, v in key if n != "alertname"}


def save_witness(opts, model, rule_yaml, sc, control, loss, verdict, hazard):
    """Replayable witness: test.yml (control + loss, exp_alerts [] as in the search), replay.yml (asserts the
    observed alert sets at the first missing checkpoint and at T_end in both worlds: promtool SUCCESS = the
    hazard and its own control reproduce), scenario.json. Both are re-run once here."""
    wdir = os.path.join(opts["witness_dir"], model.rule_id, f"{sc.mode}_j{sc.j}")
    os.makedirs(wdir, exist_ok=True)
    cps = model.checkpoints
    _write(os.path.join(wdir, "rules.yml"), rule_yaml)
    groups = [scengen.test_group(f"s{sc.j}_control", sc.input_series("control"), cps),
              scengen.test_group(f"s{sc.j}_loss", sc.input_series("loss"), cps)]
    _write(os.path.join(wdir, "test.yml"), scengen.test_file_yaml("rules.yml", groups))
    t_star = hazard["first_missing_t"]
    pts = sorted({t_star, model.T_end})
    exp_c = {t: [_labels_wo_alertname(k) for k in sorted(control[t])] for t in pts}
    exp_l = {t: [_labels_wo_alertname(k) for k in sorted(loss[t])] for t in pts}
    rgroups = [scengen.test_group(f"s{sc.j}_control_replay", sc.input_series("control"), pts, exp_c),
               scengen.test_group(f"s{sc.j}_loss_replay", sc.input_series("loss"), pts, exp_l)]
    _write(os.path.join(wdir, "replay.yml"), scengen.test_file_yaml("rules.yml", rgroups))
    side = sc.sidecar()
    side["verdict"] = verdict
    side["observed"] = {"control": {str(t): [dict(k) for k in sorted(control[t])] for t in cps},
                        "loss": {str(t): [dict(k) for k in sorted(loss[t])] for t in cps}}
    _write(os.path.join(wdir, "scenario.json"), json.dumps(side, indent=1, sort_keys=True, default=list))
    # Re-run once: (a) the search file through the oracle, (b) the assertive replay through plain promtool.
    pr = oracle_e3.run_promtool(opts["promtool"], os.path.join(wdir, "test.yml"), opts["promtool_timeout"])
    rerun_same = False
    if not pr.group_error(f"s{sc.j}_control") and not pr.group_error(f"s{sc.j}_loss"):
        v2 = oracle_e3.assess(_observed(pr, f"s{sc.j}_control", cps), _observed(pr, f"s{sc.j}_loss", cps),
                              cps, model.T_l, model.T_end, sc.owned)
        rerun_same = v2["hazard"] and any(h["key"] == hazard["key"] for h in v2["hazards"])
    p = subprocess.run([opts["promtool"], "test", "rules", "replay.yml"], cwd=wdir, capture_output=True,
                       text=True, encoding="utf-8", errors="replace", timeout=opts["promtool_timeout"])
    _write(os.path.join(wdir, "replay_output.txt"), f"exit {p.returncode}\n{p.stdout}\n{p.stderr}")
    return {"dir": os.path.relpath(wdir, opts["witness_root_rel"]).replace("\\", "/"),
            "rerun_same_hazard": rerun_same, "replay_success": p.returncode == 0}


def run_mode(model, mode, opts, workdir, rule_yaml):
    t0 = time.time()
    cps = model.checkpoints
    # A3: wall-clock cap per rule and mode (default 30 min); the label rule is unchanged, sub-flag "truncated".
    cap = opts.get("max_mode_seconds") or 0
    deadline = t0 + cap if cap > 0 else None
    st = {"label": None, "scenarios": 0, "na": 0, "valid": 0, "control_invalid": 0, "control_errors": 0,
          "loss_errors": 0, "owned_resolution_scenarios": 0, "first_owned": None, "pre_loss_mismatch": 0,
          "crosscheck_fail": 0, "replay_failed": 0, "hazard": None, "promtool_calls": 0, "promtool_seconds": 0.0,
          "worlds_run": 0, "truncated": False, "cap_seconds": cap, "na_reasons": Counter(), "error_examples": []}
    K, B = opts["K"], opts["batch"]
    j = 0
    per_world = None  # measured promtool seconds per world (for batch sizing near the cap)
    test_path = os.path.join(workdir, f"{mode}.yml")
    while j < K and st["hazard"] is None:
        b = B
        if deadline:
            remaining = deadline - time.time()
            if remaining <= 0:
                st["truncated"] = True
                break
            if per_world:  # keep a batch (control + loss worlds) within the remaining time
                b = max(1, min(B, int(remaining / (2 * per_world))))
        batch = []  # (j, scenario or None, na_reason)
        n_real = 0
        while n_real < b and j < K:
            sc = scengen.Scenario(model, mode, j)
            batch.append((j, sc if sc.na is None else None, sc.na))
            n_real += sc.na is None
            j += 1
        real = [sc for _, sc, _ in batch if sc is not None]
        control, cerr = {}, {}
        if real:
            groups = [scengen.test_group(f"s{sc.j}_control", sc.input_series("control"), cps) for sc in real]
            _write(test_path, scengen.test_file_yaml("rules.yml", groups))
            pr = oracle_e3.run_promtool(opts["promtool"], test_path, opts["promtool_timeout"])
            st["promtool_calls"] += 1
            st["worlds_run"] += len(real)
            st["promtool_seconds"] += pr.seconds
            st["crosscheck_fail"] += pr.crosscheck_ok is False
            per_world = pr.seconds / len(real)
            for sc in real:
                g = f"s{sc.j}_control"
                cerr[sc.j] = pr.group_error(g) or (pr.file_errors[0] if pr.file_errors and g not in pr.groups else None)
                control[sc.j] = _observed(pr, g, cps)
        valid_now = [sc for sc in real if not cerr[sc.j] and any(
            all(k in control[sc.j][t] for t in cps if t >= model.T_l) for k in control[sc.j][model.T_l])]
        loss, lerr = {}, {}
        if valid_now:
            groups = [scengen.test_group(f"s{sc.j}_loss", sc.input_series("loss"), cps) for sc in valid_now]
            _write(test_path, scengen.test_file_yaml("rules.yml", groups))
            pr = oracle_e3.run_promtool(opts["promtool"], test_path, opts["promtool_timeout"])
            st["promtool_calls"] += 1
            st["worlds_run"] += len(valid_now)
            st["promtool_seconds"] += pr.seconds
            st["crosscheck_fail"] += pr.crosscheck_ok is False
            for sc in valid_now:
                g = f"s{sc.j}_loss"
                lerr[sc.j] = pr.group_error(g) or (pr.file_errors[0] if pr.file_errors and g not in pr.groups else None)
                loss[sc.j] = _observed(pr, g, cps)
        # Evaluate in index order; counts stop at the first hazard (independent of the batch size).
        for jj, sc, na in batch:
            st["scenarios"] += 1
            if sc is None:
                st["na"] += 1
                st["na_reasons"][na] += 1
                continue
            if cerr[jj]:
                st["control_errors"] += 1
                if len(st["error_examples"]) < 3:
                    st["error_examples"].append(f"j{jj} control: {cerr[jj][:300]}")
                continue
            if jj not in loss and jj not in lerr:
                st["control_invalid"] += 1
                continue
            if lerr.get(jj):
                st["loss_errors"] += 1
                if len(st["error_examples"]) < 3:
                    st["error_examples"].append(f"j{jj} loss: {lerr[jj][:300]}")
                continue
            v = oracle_e3.assess(control[jj], loss[jj], cps, model.T_l, model.T_end, sc.owned)
            if not v["valid"]:  # cannot happen (valid_now uses the same rule); kept as a guard
                st["control_invalid"] += 1
                continue
            st["valid"] += 1
            st["pre_loss_mismatch"] += not v["pre_loss_equal"]
            if v["owned"]:
                st["owned_resolution_scenarios"] += 1
                if st["first_owned"] is None:
                    st["first_owned"] = {"j": jj, **v["owned"][0]}
            if v["hazard"]:
                hz = dict(v["hazards"][0])
                hz["j"] = jj
                hz["n_hazard_keys"] = len(v["hazards"])
                hz["scenario"] = {"archetype": sc.archetype, "R": sc.R, "k": sc.k, "m3": sc.m3_choice}
                w = save_witness(opts, model, rule_yaml, sc, control[jj], loss[jj], v, v["hazards"][0])
                hz["witness"] = w
                if not (w["rerun_same_hazard"] and w["replay_success"]):
                    st["replay_failed"] += 1  # not counted as a hazard; the search continues
                    st.setdefault("failed_replays", []).append(hz)
                    continue
                st["hazard"] = hz
                break
    if st["hazard"]:
        st["label"] = "H"
    elif st["valid"] > 0:
        st["label"] = "N"
    elif st["scenarios"] > 0 and st["na"] == st["scenarios"]:
        st["label"] = "NA"
    elif st["scenarios"] - st["na"] > 0 and st["control_errors"] + st["loss_errors"] == st["scenarios"] - st["na"]:
        st["label"] = "E"  # every applicable scenario ended in a promtool error
    else:
        st["label"] = "V"
    st["na_reasons"] = dict(st["na_reasons"])
    st["scenarios_tried"] = st["scenarios"]  # A3: reported explicitly (equals "scenarios")
    st["seconds"] = round(time.time() - t0, 3)
    st["promtool_seconds"] = round(st["promtool_seconds"], 3)
    return st


def process_rule(rec, opts):
    t0 = time.time()
    out = {"rule_id": rec["rule_id"], "key": rec.get("key"), "unit_id": rec.get("unit_id"),
           "stratum": rec.get("stratum"), "label": None, "reason": None, "detail": None, "modes": {},
           "K": opts["K"], "batch": opts["batch"], "harness_version": HARNESS_VERSION,
           "promtool_version": opts.get("promtool_version"), "host": platform.node()}
    workdir = os.path.join(opts["tmp_dir"], rec["rule_id"])
    try:
        ex = static_exclusion(rec)
        if ex:
            out["label"], out["reason"], out["detail"] = "X", ex[0], ex[1]
            return out
        model = scengen.RuleModel(rec)
        os.makedirs(workdir, exist_ok=True)
        rule_yaml = scengen.rule_file_yaml(model)
        _write(os.path.join(workdir, "rules.yml"), rule_yaml)
        msg = oracle_e3.check_rules(opts["promtool"], os.path.join(workdir, "rules.yml"))
        if msg:
            out["label"], out["reason"], out["detail"] = "X", "promtool_error", msg
            return out
        out["timeline"] = {"for_s": model.for_s, "keep_firing_for_s": model.kff_s, "W_s": model.W,
                           "T_l": model.T_l, "T_end": model.T_end, "checkpoints": len(model.checkpoints),
                           "raw_families": len(model.raw), "recording_rules": len(model.rrs)}
        out["max_mode_seconds"] = opts.get("max_mode_seconds") or 0
        for mode in scengen.MODES:
            out["modes"][mode] = run_mode(model, mode, opts, workdir, rule_yaml)
        labels = [m["label"] for m in out["modes"].values()]
        if "H" in labels:
            out["label"] = "H"
            out["reason"] = "hazard in " + ",".join(m for m, v in out["modes"].items() if v["label"] == "H")
        elif "N" in labels:
            out["label"] = "N"
        elif "V" in labels:
            out["label"] = "V"
        elif "E" in labels:
            out["label"], out["reason"] = "X", "promtool_error"
            out["detail"] = next(iter(e for m in out["modes"].values() for e in m["error_examples"]), None)
        else:
            out["label"] = "V"
        out["truncated"] = any(m["truncated"] for m in out["modes"].values())
        out["truncated_modes"] = [m for m, v in out["modes"].items() if v["truncated"]]
    except Exception as e:  # harness failure: visible, never silently a label
        out["label"], out["reason"] = "ERR", f"{type(e).__name__}: {e}"
        out["detail"] = traceback.format_exc()[-3000:]
    finally:
        out["seconds"] = round(time.time() - t0, 3)
        out["finished_utc"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        if not opts["keep_tmp"]:
            shutil.rmtree(workdir, ignore_errors=True)
    return out


def _worker(args):
    rec, opts = args
    return process_rule(rec, opts)


def promtool_version(promtool):
    p = subprocess.run([promtool, "--version"], capture_output=True, text=True, timeout=120)
    return (p.stdout or p.stderr).splitlines()[0].strip() if (p.stdout or p.stderr) else "unknown"


def selx_check(selx, records):
    """Re-parse every expression with the given selx binary and compare with the bundle's stored output."""
    import prepare_bundle
    exprs, stored = [], []
    for r in records:
        exprs.append(r["alert"]["expr"])
        stored.append(r["selx"])
        for rr in r.get("recording_rules", []):
            exprs.append(rr["expr"])
            stored.append(rr["selx"])
    fresh = prepare_bundle.selx_parse(selx, exprs)
    bad = [i for i, (a, b) in enumerate(zip(fresh, stored)) if a != b]
    return len(exprs), bad


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--bundle", required=True)
    ap.add_argument("--out", required=True, help="output JSONL (appended; resumable)")
    ap.add_argument("--promtool", required=True)
    ap.add_argument("--witness-dir", default=os.path.join(os.path.dirname(HERE), "witnesses"))
    ap.add_argument("--tmp-dir", default=None, help="scratch (default: <out>.tmp)")
    ap.add_argument("--workers", type=int, default=1)
    ap.add_argument("--shard", type=int, default=0)
    ap.add_argument("--nshards", type=int, default=1)
    ap.add_argument("--K", type=int, default=K_DEFAULT)
    ap.add_argument("--batch", type=int, default=BATCH_DEFAULT)
    ap.add_argument("--promtool-timeout", type=int, default=1800)
    ap.add_argument("--max-mode-seconds", type=float, default=MODE_CAP_DEFAULT,
                    help="A3 wall-clock cap per rule and mode (s); 0 = none")
    ap.add_argument("--rule-ids", default=None, help="comma-separated subset")
    ap.add_argument("--selx", default=None, help="re-parse with this selx and require equality with the bundle")
    ap.add_argument("--keep-tmp", action="store_true")
    ap.add_argument("--retry-errors", action="store_true", help="re-run rules whose stored label is ERR")
    a = ap.parse_args(argv)

    with open(a.bundle, encoding="utf-8") as f:
        records = [json.loads(line) for line in f if line.strip()]
    records.sort(key=lambda r: r["rule_id"])
    if a.selx:
        n, bad = selx_check(a.selx, records)
        print(f"selx check: {n} expressions, {len(bad)} differ from the bundle", flush=True)
        if bad:
            return 2
    if a.rule_ids:
        want = set(a.rule_ids.split(","))
        records = [r for r in records if r["rule_id"] in want]
    records = [r for i, r in enumerate(records) if i % a.nshards == a.shard]
    done = set()
    if os.path.exists(a.out):
        with open(a.out, encoding="utf-8") as f:
            for line in f:
                if line.strip():
                    row = json.loads(line)
                    if not (a.retry_errors and row.get("label") == "ERR"):
                        done.add(row["rule_id"])
    todo = [r for r in records if r["rule_id"] not in done]
    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    os.makedirs(a.witness_dir, exist_ok=True)
    opts = {"promtool": a.promtool, "K": a.K, "batch": a.batch, "promtool_timeout": a.promtool_timeout,
            "max_mode_seconds": a.max_mode_seconds, "witness_dir": os.path.abspath(a.witness_dir),
            "witness_root_rel": os.path.dirname(os.path.abspath(a.witness_dir)),
            "tmp_dir": os.path.abspath(a.tmp_dir or (a.out + ".tmp")), "keep_tmp": a.keep_tmp,
            "promtool_version": promtool_version(a.promtool)}
    print(f"{len(records)} rules in shard, {len(done & {r['rule_id'] for r in records})} done, {len(todo)} to run; "
          f"workers={a.workers} K={a.K} batch={a.batch}; {opts['promtool_version']}", flush=True)
    t0 = time.time()
    with open(a.out, "a", encoding="utf-8", newline="\n") as fo:
        if a.workers <= 1:
            results = (process_rule(r, opts) for r in todo)
            pool = None
        else:
            pool = mp.Pool(a.workers, maxtasksperchild=20)
            results = pool.imap_unordered(_worker, [(r, opts) for r in todo], chunksize=1)
        try:
            for n, res in enumerate(results, 1):
                fo.write(json.dumps(res, sort_keys=True, default=list) + "\n")
                fo.flush()
                print(f"[{n}/{len(todo)}] {res['rule_id']} {res['label']} {res.get('reason') or ''} "
                      f"{res['seconds']:.1f}s (elapsed {time.time() - t0:.0f}s)", flush=True)
        finally:
            if pool is not None:
                pool.close()
                pool.join()
    return 0


if __name__ == "__main__":
    sys.exit(main())
