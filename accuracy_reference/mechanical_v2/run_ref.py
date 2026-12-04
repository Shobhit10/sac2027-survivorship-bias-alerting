"""Driver of the C1 reference search (one contract per process; resumable; optional sharding).

    python -B run_ref.py --sample sample/SAMPLE.jsonl --contract declared --out results/ref_declared.jsonl
    python -B run_ref.py --sample sample/SAMPLE.jsonl --contract original --out results/ref_original.jsonl
    python -B run_ref.py --dev-ids E031,E110 --contract declared --out _dev/dev_declared.jsonl   # old eval rules

Labels (PROTOCOL.md §5): HAZARD-WITNESSED (a found world replayed by promtool 3.15.0 with the original rule text),
NONE-WITHIN-BOUND (>= 1 buildable world, no hazard; NOT a proof of safety), OUT-OF-MODEL (outside the harness
grammar or no buildable world), WITNESS-REPLAY-FAILED (oracle/promtool disagreement; counted as OUT-OF-MODEL).
"""
from __future__ import annotations

import argparse
import json
import time
import traceback
from pathlib import Path

import mech2 as X
import common as C   # ../mechanical/common.py (read-only)

HERE = X.HERE


def run_one(rid, rule, idx, n_worlds, contract, wdir, tag, workers, budget_s, do_replay):
    row = {"rule_id": rid, "contract": contract, "n_worlds_bound": n_worlds}
    t0 = time.time()
    try:
        spec = X.M.RuleSpec(rule, idx)
    except X.OutOfModel as oom:
        row.update(status="OUT-OF-MODEL", oom_reason=oom.reason, oom_detail=oom.detail[:200], seconds=0.0)
        return row
    except Exception as exc:
        row.update(status="OUT-OF-MODEL", oom_reason="spec_error", oom_detail=f"{type(exc).__name__}: {exc}"[:200],
                   seconds=0.0)
        return row
    row["n_recording_rules"] = len(spec.recs)
    row["families"] = spec.families
    try:
        row["converter_check"] = X.M.converter_check(spec, workers=workers)
    except Exception as exc:
        row["converter_check"] = f"error: {type(exc).__name__}: {exc}"[:200]
    try:
        best, st = X.search(spec, n_worlds, contract, workers=workers, budget_s=budget_s)
    except Exception:
        row.update(status="ERROR", error=traceback.format_exc()[-800:], seconds=round(time.time() - t0, 1))
        return row
    row["stats"] = st
    if st["worlds"] == 0:
        row.update(status="OUT-OF-MODEL", oom_reason="no_buildable_world", oom_detail=json.dumps(st["build_errors"])[:200],
                   seconds=round(time.time() - t0, 1))
        return row
    if best is None:
        row["status"] = "NONE-WITHIN-BOUND"
        if st.get("budget_exhausted_at") is not None:
            row["truncated"] = True
    else:
        name = f"{tag}_{rid}"
        info = X.export_witness(spec, best, wdir, name, contract)
        row["witness"] = info
        if do_replay:
            ok, out = X.replay(Path(wdir) / info["file"])
            row["promtool_ok"] = ok
            if not ok:
                row["promtool_out"] = out
            row["status"] = "HAZARD-WITNESSED" if ok else "WITNESS-REPLAY-FAILED"
        else:
            row["status"] = "WITNESS-PENDING-REPLAY"
    row["seconds"] = round(time.time() - t0, 1)
    return row


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--sample", default=None)
    ap.add_argument("--dev-ids", default=None, help="old evaluation-set sample ids (E001..E200), development only")
    ap.add_argument("--contract", required=True, choices=("declared", "original"))
    ap.add_argument("--out", required=True)
    ap.add_argument("--wdir", default=None)
    ap.add_argument("--worlds", type=int, default=None, help="default: declared 4000, original 2000 (PROTOCOL §5.2)")
    ap.add_argument("--workers", type=int, default=2)
    ap.add_argument("--budget", type=int, default=3600)
    ap.add_argument("--no-replay", action="store_true")
    ap.add_argument("--shard", default=None, help="i/n: process every n-th rule starting at i")
    a = ap.parse_args()
    if a.worlds is None:
        a.worlds = {"declared": 4000, "original": 2000}[a.contract]
    rules = C.rules_by_id()
    idx = C.RecIndex(C.recording_rules())
    if a.sample:
        todo = [(r["unit_id"], r["rule_id"]) for r in C.read_jsonl(a.sample)]
        tag = {"declared": "v2d", "original": "v2o"}[a.contract]
    else:
        key = C.key()
        keep = a.dev_ids.split(",")
        todo = [(sid, key[sid]["rule_id"]) for sid in keep]
        tag = {"declared": "devd", "original": "devo"}[a.contract]
    if a.shard:
        i, n = map(int, a.shard.split("/"))
        todo = todo[i::n]
    out = Path(a.out)
    if not out.is_absolute():
        out = HERE / out
    out.parent.mkdir(parents=True, exist_ok=True)
    wdir = Path(a.wdir) if a.wdir else (HERE / "witnesses" / a.contract)
    if not wdir.is_absolute():
        wdir = HERE / wdir
    done = {r["rule_id"] for r in C.read_jsonl(out)} if out.exists() else set()
    t0 = time.time()
    with open(out, "a", encoding="utf-8") as fh:
        for n, (uid, rid) in enumerate(todo):
            if rid in done:
                continue
            row = run_one(rid, rules[rid][1], idx, a.worlds, a.contract, wdir, tag, a.workers, a.budget,
                          not a.no_replay)
            row["unit_id"] = uid
            fh.write(json.dumps(row, default=str) + "\n")
            fh.flush()
            st = row.get("stats", {})
            print(f"[{n + 1}/{len(todo)}] {uid} {rid} {a.contract} {row['status']} {row.get('oom_reason', '')} "
                  f"worlds={st.get('worlds')} fired={st.get('fired')} A={st.get('tierA')} "
                  f"conv={row.get('converter_check')} {row.get('seconds')}s  (t={time.time() - t0:.0f}s)", flush=True)


if __name__ == "__main__":
    main()
