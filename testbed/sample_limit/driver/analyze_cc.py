"""C5 analysis (offline). Outcome functions of the locked RQ4 analysis are IMPORTED UNCHANGED from
testbed\\main\\analyze_main.py (SHA-256 asserted); only the action-time mapping (C5 event names) and the rule prefix of
the v2c view are supplied here (monkey-patched at import, the file is not modified).

  python analyze_cc.py cal    <results_dir> <out_dir>      -> cal_analysis.json, CALIBRATION.md, cal_selection.json
  python analyze_cc.py trials <results_dir> <out_dir>      -> trials_analysis.json, TRIALS.md
"""
import copy
import hashlib
import importlib.util
import json
import math
import os
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.normpath(os.path.join(HERE, "..", "..", ".."))
AM_PATH = os.path.join(ROOT, "testbed", "main", "analyze_main.py")
AM_SHA = "db3b2c60abd9d569"            # prefix recorded in E/E2 (locked analyze_main.py)
spec_ = importlib.util.spec_from_file_location("analyze_main", AM_PATH)
AM = importlib.util.module_from_spec(spec_)
spec_.loader.exec_module(AM)
AM_SHA_FULL = hashlib.sha256(open(AM_PATH, "rb").read()).hexdigest()
assert AM_SHA_FULL.startswith(AM_SHA), "locked analyze_main.py changed"

GRID = [("cal_f102", 1.02), ("cal_f105", 1.05), ("cal_f110", 1.10), ("cal_f125", 1.25), ("cal_f150", 1.50),
        ("cal_f200", 2.00), ("istio-pods-by-annotation", None)]
VARIANT_ORDER = ["S1", "S2", "S3"]          # least severe first: the selection takes the mildest qualifying level (s.6)
LOSS_MIN, HEALTHY_MAX_LOSS, EXPO_MIN, MARGIN = 0.30, 0.05, 0.95, 0.02
CONTENT_MIN_BYTES = 1000


# ------------------------------------------------------------------------------------------------ loaders
def jl(p):
    return [json.loads(x) for x in open(p, encoding="utf-8") if x.strip()] if os.path.exists(p) else []


def probes(d):
    out = []
    for line in open(os.path.join(d, "prober.log"), encoding="utf-8", errors="replace"):
        parts = line.strip().split(" ", 1)
        if len(parts) != 2:
            continue
        try:
            j = json.loads(parts[1])
        except Exception:
            continue
        if "t" in j and "ts" in j:
            out.append((float(j["ts"]), str(j["code"]), float(j["t"]) * 1000.0, float(j.get("sz", -1))))
    return sorted(out)


def series(prom, key):
    r = AM.matrix(prom, key) or []
    return [(s["metric"], [(float(ts), float(v)) for ts, v in s["values"]]) for s in r]


def events_for(res_dir, uid):
    return [e for e in jl(os.path.join(res_dir, "events.jsonl")) if e.get("unit") == uid]


# ------------------------------------------------------------------------------------------------ calibration
def frac(vals, pred):
    return None if not vals else round(sum(1 for v in vals if pred(v)) / len(vals), 3)


def cal_episode(res_dir, uid):
    d = os.path.join(res_dir, uid)
    meta = json.load(open(os.path.join(d, "meta.json")))
    prom = json.load(open(os.path.join(d, "prometheus.json")))
    ev = events_for(res_dir, uid)
    t0, tl = meta["t0"], meta["timeline_s"]
    esc_on = next((e["epoch"] for e in ev if e["ev"] == "esc_on"), t0 + tl["esc_on"])
    esc_off = next((e["epoch"] for e in ev if e["ev"] == "esc_off"), t0 + tl["esc_off"])
    fault_on = next((e["epoch"] for e in ev if e["ev"] == "fault_on"), t0 + tl["fault_on"])
    W2, W1 = (esc_off - 150, esc_off), (esc_on - 120, esc_on)
    tg, others = meta["targets"], [p for p in meta["pods_sorted"] if p not in meta["targets"]]
    up = {}
    for m, v in series(prom, "raw_up_all_pools"):
        up[(m.get("job"), m.get("pod"))] = v
    post = {}
    for m, v in series(prom, "raw_post_all_pools"):
        post[(m.get("job"), m.get("pod"))] = v
    ready = {m.get("pod"): v for m, v in series(prom, "raw_ready_cat")}
    snaps = [e for e in ev if e["ev"] == "targets_snapshot"]
    lasterr = {}
    for s in snaps:
        for t in s.get("targets", []):
            lasterr[(t["job"], t["pod"])] = t.get("lastError")
    eps = [(e["epoch"], e.get("endpoints") or {}) for e in ev if e["ev"] == "eps_sample"]
    sh = jl(os.path.join(d, "shadow.jsonl"))
    P = probes(d)
    pw = [p for p in P if W2[0] <= p[0] <= W2[1]]
    sli = {"n": len(pw), "ok200": frac(pw, lambda p: p[1] == "200"),
           "bad": frac(pw, lambda p: p[1] != "200" or p[2] > 250.0),
           "bad_content": frac(pw, lambda p: p[1] != "200" or p[2] > 250.0 or 0 <= p[3] < CONTENT_MIN_BYTES),
           "content_err": frac(pw, lambda p: 0 <= p[3] < CONTENT_MIN_BYTES)}
    pe = json.load(open(os.path.join(d, "pods_end.json")))
    fe_restart = isinstance(pe, dict) and pe.get("frontend_restarts_end") != meta.get("frontend_restarts_t0")
    sli["frontend_restarted"] = fe_restart
    sli["degraded"] = bool(sli["n"] >= 30 and sli["ok200"] is not None and sli["ok200"] >= 0.95 and sli["bad"] >= 0.10
                           and not fe_restart)
    # serving checks (independent of the limit)
    serving = {}
    for p in tg:
        rv = [v for ts, v in ready.get(p, []) if fault_on <= ts <= esc_off]
        badi = [i for i, v in enumerate(rv) if v != 1.0]
        r_ok = bool(rv) and len(badi) <= 1 and not any(b - a == 1 for a, b in zip(badi, badi[1:]))
        e_in = [m.get(p) for ts, m in eps if esc_on <= ts <= esc_off]
        e_ok = bool(e_in) and all(x is True for x in e_in)
        c = [(r["t"], sum((r["pods"].get(p) or {}).get("req", {}).values())) for r in sh
             if W2[0] - 20 <= r["t"] <= W2[1] + 5 and "req" in (r["pods"].get(p) or {})]
        inc = (c[-1][1] - c[0][1]) if len(c) >= 2 else None
        serving[p] = {"ready_ok": r_ok, "eps_ok": e_ok, "req_increase_W2": inc,
                      "ok": r_ok and e_ok and inc is not None and inc >= 10}
    kept = {p: max([(r["pods"].get(p) or {}).get("kept") or 0 for r in sh if W2[0] <= r["t"] <= W2[1]] or [None])
            for p in meta["pods_sorted"]}
    rows = []
    for job, f in GRID:
        lim = meta["limits"].get(job) if f is not None else None
        r = {"job": job, "factor": f, "limit": lim, "targets": {}, "others": {}}
        for p in tg:
            u2 = [v for ts, v in up.get((job, p), []) if W2[0] <= ts <= W2[1]]
            u1 = [v for ts, v in up.get((job, p), []) if W1[0] <= ts <= W1[1]]
            first0 = next((ts for ts, v in up.get((job, p), []) if ts >= esc_on and v == 0.0), None)
            pc = [v for ts, v in post.get((job, p), []) if W2[0] <= ts <= W2[1]]
            r["targets"][p] = {"loss_W2": frac(u2, lambda v: v == 0.0), "n_W2": len(u2),
                               "up_W1": frac(u1, lambda v: v == 1.0), "first_loss_lag_s":
                               None if first0 is None else round(first0 - esc_on, 1),
                               "post_max_W2": max(pc) if pc else None, "lastError": lasterr.get((job, p))}
        for p in others:
            ua = [v for ts, v in up.get((job, p), []) if t0 <= ts <= esc_off]
            r["others"][p] = {"loss_all": frac(ua, lambda v: v == 0.0)}
        T = list(r["targets"].values())
        loss_ok = all((x["loss_W2"] or 0) >= LOSS_MIN for x in T)
        healthy_ok = all((x["loss_all"] or 0) <= HEALTHY_MAX_LOSS for x in r["others"].values())
        expo_ok = all((x["up_W1"] or 0) >= EXPO_MIN for x in T)
        cause_ok = all("sample limit" in str(x["lastError"] or "") for x in T) if lim else False
        margin_ok = bool(lim) and all(x["post_max_W2"] is not None and x["post_max_W2"] - lim >= MARGIN * meta["H"]
                                      for x in T)
        r.update({"loss_ok": loss_ok, "healthy_ok": healthy_ok, "exposure_ok": expo_ok, "cause_ok": cause_ok,
                  "serving_ok": all(s["ok"] for s in serving.values()), "sli_ok": sli["degraded"],
                  "margin_ok": margin_ok})
        r["qualifies"] = bool(lim) and loss_ok and healthy_ok and expo_ok and cause_ok and r["serving_ok"] and r["sli_ok"]
        rows.append(r)
    inf = next(r for r in rows if r["factor"] is None)
    mc_endpoint = all((x["loss_W2"] or 0) <= HEALTHY_MAX_LOSS for x in inf["targets"].values())
    for r in rows:
        if r["factor"] is not None:
            r["qualifies"] = r["qualifies"] and mc_endpoint
    return {"unit": uid, "variant": meta["variant"], "targets": tg, "H": meta["H"], "h_by_pod": meta["h_by_pod"],
            "limits": meta["limits"], "sli_W2": sli, "serving": serving, "kept_max_W2": kept,
            "unlimited_pool_targets_up": mc_endpoint, "rows": rows, "smoke": meta.get("smoke"),
            "combos_at_setup": {k: v["http"] for k, v in meta["combos_at_setup"].items()}}


def cal(res_dir, out_dir, allow_smoke=False):
    os.makedirs(out_dir, exist_ok=True)
    prog = json.load(open(os.path.join(res_dir, "progress.json")))
    eps = []
    for uid in sorted(k for k in prog if not k.startswith("_")):
        if prog[uid].get("status") != "done":
            eps.append({"unit": uid, "status": prog[uid].get("status"), "missing": True})
            continue
        e = cal_episode(res_dir, uid)
        if e["smoke"] and not allow_smoke:
            continue
        eps.append(e)
    good = [e for e in eps if not e.get("missing")]
    table = {}
    for v in VARIANT_ORDER:
        ve = [e for e in good if e["variant"] == v]
        for job, f in GRID:
            rr = [next(r for r in e["rows"] if r["job"] == job) for e in ve]
            table[(v, job)] = {"n": len(rr), "qualifies_all": bool(rr) and all(r["qualifies"] for r in rr),
                               "margin_all": bool(rr) and all(r["margin_ok"] for r in rr)}
    sel = {"qualified": False, "variant": None, "factor": None, "rule": (
        "v* = the least severe of S1, S2, S3 with a qualifying level; f* = the largest grid factor that qualifies in every episode "
        "of v* with margin (every target's post-relabel count >= limit + 0.02 H); trials only if one exists")}
    for v in VARIANT_ORDER:
        fs = [f for job, f in GRID if f is not None and table[(v, job)]["qualifies_all"] and table[(v, job)]["margin_all"]]
        if fs:
            sel.update({"qualified": True, "variant": v, "factor": max(fs)})
            break
    out = {"episodes": eps, "table": {f"{v}|{j}": x for (v, j), x in table.items()}, "selection": sel,
           "analyze_main_sha256": AM_SHA_FULL, "criteria": {"loss_min": LOSS_MIN, "healthy_max_loss": HEALTHY_MAX_LOSS,
                                                            "exposure_min": EXPO_MIN, "margin": MARGIN}}
    json.dump(out, open(os.path.join(out_dir, "cal_analysis.json"), "w"), indent=1, default=str)
    json.dump(sel, open(os.path.join(out_dir, "cal_selection.json"), "w"), indent=1)
    open(os.path.join(out_dir, "CALIBRATION.md"), "w", encoding="utf-8").write(render_cal(out))
    print(render_cal(out))
    return out


def render_cal(o):
    L = ["# C5 calibration (descriptive; protocol-locked selection rule)", ""]
    s = o["selection"]
    L.append(f"**Selection:** qualified = {s['qualified']}, variant = {s['variant']}, factor = {s['factor']}  ")
    L.append(f"Rule: {s['rule']}")
    L.append("")
    for e in o["episodes"]:
        if e.get("missing"):
            L.append(f"## {e['unit']}: NOT COMPLETED ({e['status']})")
            continue
        sl = e["sli_W2"]
        L += [f"## {e['unit']} (variant {e['variant']}; targets {', '.join(t[-5:] for t in e['targets'])}; "
              f"H = {e['H']}; per-pod H {e['h_by_pod']})", "",
              f"SLI last 150 s of stage 2: n = {sl['n']}, HTTP 200 = {sl['ok200']}, bad (locked) = {sl['bad']}, "
              f"bad (content-aware) = {sl['bad_content']}, degraded (E/E2 rule: 200 >= 95 % and bad >= 10 %) = "
              f"{sl['degraded']}; serving: " + "; ".join(f"{p[-5:]} ready {v['ready_ok']} eps {v['eps_ok']} "
                                                          f"req+ {v['req_increase_W2']}" for p, v in e["serving"].items()),
              f"Exported samples (shadow, max in W2): " + ", ".join(f"{p[-5:]} {v}" for p, v in e["kept_max_W2"].items()),
              "", "| pool | factor | limit | target loss W2 | first-loss lag (s) | target post max | non-target loss | "
                  "exposure | cause | loss | healthy | serving | SLI | margin | QUALIFIES |",
              "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
        for r in e["rows"]:
            T = list(r["targets"].values())
            L.append(f"| {r['job']} | {r['factor'] or 'inf'} | {r['limit'] or '-'} | "
                     f"{' / '.join(str(x['loss_W2']) for x in T)} | {' / '.join(str(x['first_loss_lag_s']) for x in T)} | "
                     f"{' / '.join(str(x['post_max_W2']) for x in T)} | "
                     f"{' / '.join(str(x['loss_all']) for x in r['others'].values())} | {r['exposure_ok']} | "
                     f"{r['cause_ok']} | {r['loss_ok']} | {r['healthy_ok']} | {r['serving_ok']} | {r['sli_ok']} | "
                     f"{r['margin_ok']} | **{r['qualifies']}** |")
        L.append("")
    L += ["## Variant x factor (qualifies in every episode / margin in every episode)", "",
          "| variant | " + " | ".join(str(f or "inf") for _, f in GRID) + " |", "|---|" + "---|" * len(GRID)]
    for v in VARIANT_ORDER:
        L.append(f"| {v} | " + " | ".join(
            f"{o['table'][f'{v}|{j}']['qualifies_all']}/{o['table'][f'{v}|{j}']['margin_all']} "
            f"(n={o['table'][f'{v}|{j}']['n']})" for j, _ in GRID) + " |")
    return "\n".join(L) + "\n"


# ------------------------------------------------------------------------------------------------ trials
def action_times_cc(meta, ev):
    pl, t0 = meta["planned_s"], meta["t0"]
    pick = {"fault_on": ("fault_on",), "block": ("esc_on",), "unblock": ("esc_off",), "fault_off": ("fault_off",)}
    out = {}
    for k, names in pick.items():
        if pl.get(k) is None:
            out[k] = None
            continue
        lo, hi = t0 + pl[k] - 5, t0 + pl[k] + 150
        xs = [e["epoch"] for e in ev if e["ev"] in names and lo <= e["epoch"] <= hi and e.get("readback_ok")]
        out[k] = max(xs) if xs else t0 + pl[k]
    out["end"] = t0 + pl["end"]
    return out


AM.action_times = action_times_cc
AM.APPS["ps-cc-v2c"] = {"prefix": "paperSv2c", "pod_re": r"^catalogue-[0-9a-z]+-[0-9a-z]{5}$"}


def make_views(res_dir, uid, work):
    """Trial directories in the layout analyze_main.Trial reads: v11 (prometheus.json) and v2c (prometheus_v2c.json)."""
    d = os.path.join(res_dir, uid)
    ev = events_for(res_dir, uid)
    out = {}
    for view, pf, app in (("v11", "prometheus.json", "sock-shop"), ("v2c", "prometheus_v2c.json", "ps-cc-v2c")):
        vd = os.path.join(work, view, uid)
        os.makedirs(vd, exist_ok=True)
        meta = json.load(open(os.path.join(d, "meta.json")))
        meta["app"] = app
        json.dump(meta, open(os.path.join(vd, "meta.json"), "w"))
        shutil.copy(os.path.join(d, pf), os.path.join(vd, "prometheus.json"))
        shutil.copy(os.path.join(d, "prober.log"), os.path.join(vd, "prober.log"))
        with open(os.path.join(vd, "events.jsonl"), "w") as f:
            for e in ev:
                f.write(json.dumps(e) + "\n")
        out[view] = vd
    return out


def content_view(T):
    """The same trial with the content-aware SLI: a probe whose body is shorter than 1000 bytes counts as non-200."""
    T2 = copy.copy(T)
    P = probes(T.dir)
    T2.probes = [(ts, ("ERR" if 0 <= sz < CONTENT_MIN_BYTES else code), t) for ts, code, t, sz in P]
    return T2


def qc_checks(T, res_dir, uid):
    meta, at, t0, we, c = T.meta, T.at, T.t0, T.we, T.cond
    ev = events_for(res_dir, uid)
    rs = []
    if not AM.gaps_ok(T.ticks, t0, we, 2 * AM.D):
        rs.append("Q6_rule_evaluation_gap")
    if not AM.gaps_ok([p[0] for p in T.probes], t0, we - 10, 15):
        rs.append("Q7_prober_gap")
    sli = AM.SLI(T.probes, AM.SLI_LOCKED)
    if any(sli.at(e) is None for e in T.ticks if t0 + 60 <= e <= we):
        rs.append("Q7_sli_undefined")
    t_restore = next((e["epoch"] for e in ev if e["ev"] == "restore"), we)
    t_issue = next((e["epoch"] for e in ev if e["ev"] == "restore_issued"), t_restore)
    up = {s["metric"].get("pod"): [(float(ts), x) for ts, x in s["values"]] for s in AM.matrix(T.prom, "raw_up_cat") or []}
    rd = {s["metric"].get("pod"): [(float(ts), x) for ts, x in s["values"]] for s in AM.matrix(T.prom, "raw_ready_cat") or []}
    for p in [p for p in meta["pods_sorted"] if p not in T.targets]:
        v = [x for x in up.get(p, []) if t0 <= x[0] <= t_issue]
        if not v or any(x != "1" for _, x in v) or not AM.gaps_ok([x[0] for x in v], t0, t_issue - 5, 15):
            rs.append(f"Q8_nontarget_telemetry:{p}")
    ksm = AM.matrix(T.prom, "raw_ksm_up")
    kv = [(float(ts), x) for s in (ksm or []) for ts, x in s["values"] if t0 - 45 <= float(ts) <= we + 45]
    if not kv or any(x != "1" for _, x in kv) or not AM.gaps_ok([x[0] for x in kv], t0, we - 15, 45):
        rs.append("Q8_oracle_down_or_gap")
    base_end = at["fault_on"] if c != "C" else at["block"]
    for b in AM.BASES:
        s = T.states.get(T.name(b), {})
        if any(s.get(e) in ("pending", "firing") for e in T.ticks if t0 <= e < base_end):
            rs.append(f"Q9_baseline_alert:{AM.SHORT[b]}")
    if any(sli.at(e) is True for e in T.ticks if t0 + 60 <= e < base_end):
        rs.append("Q9_baseline_sli_degraded")
    loss = {}
    if c in ("A", "C"):
        post = {s["metric"].get("pod"): [(float(ts), float(x)) for ts, x in s["values"]]
                for s in AM.matrix(T.prom, "raw_post_cat") or []}
        for p in T.targets:
            v = [x for ts, x in up.get(p, []) if at["block"] + 60 <= ts <= t_issue - 5]
            lf = (v.count("0") / len(v)) if v else 0.0
            pre = [x for ts, x in post.get(p, []) if ts < at["block"]]
            dur = [x for ts, x in post.get(p, []) if at["block"] + 60 <= ts <= t_issue - 5]
            loss[p] = {"loss_frac": round(lf, 3), "post_pre_max": max(pre) if pre else None,
                       "post_during_max": max(dur) if dur else None}
            if lf < 0.30:
                rs.append(f"QC_loss_not_effective:{p}")
            if not pre or max(pre) > meta["main_limit"] or not dur or max(dur) <= meta["main_limit"]:
                rs.append(f"QC_loss_not_caused_by_limit:{p}")
    if c == "B":
        for p in T.targets:
            v = [x for ts, x in up.get(p, []) if t0 <= ts <= t_issue]
            if not v or v.count("1") / len(v) < 0.95:
                rs.append(f"QC_B_unexpected_loss:{p}")
    if c == "D":
        for p in T.targets:
            v = [x for ts, x in rd.get(p, []) if at["block"] + 30 <= ts <= at["unblock"] - 5]
            if not v or v.count("0") / len(v) < 0.9:
                rs.append(f"QC_D_not_unready:{p}")
    if c != "C":
        hi = at["block"] if c != "B" else at["fault_off"]
        dg = [x for x in (sli.at(e) for e in T.ticks if at["fault_on"] + 120 <= e <= hi) if x is not None]
        if not dg or sum(dg) / len(dg) < 0.8:
            rs.append("Q10_fault_ineffective")
    # exposure (A, D at risk before the trigger; B fired during the fault)
    if c in ("A", "D"):
        for b in AM.BASES:
            if not AM.at_risk(T, b):
                rs.append(f"Q10_not_exposed:{AM.SHORT[b]}")
    if c == "B":
        for b in AM.BASES:
            if not any(v == "firing" and at["fault_on"] <= e < at["fault_off"] for e, v in T.seq(b)):
                rs.append(f"Q10_not_exposed:{AM.SHORT[b]}")
    # serving (A, C): Ready, in the EndpointSlice, receiving requests across the trigger window
    eps = sorted((e["epoch"], e.get("endpoints") or {}) for e in ev if e["ev"] == "eps_sample")
    sh = jl(os.path.join(res_dir, uid, "shadow.jsonl"))
    if c in ("A", "C"):
        lo = at["fault_on"] if c == "A" else at["block"]
        for p in T.targets:
            v = [x for ts, x in rd.get(p, []) if lo <= ts <= at["unblock"]]
            bad = [i for i, x in enumerate(v) if x != "1"]
            if not v or len(bad) > 1 or any(b2 - b1 == 1 for b1, b2 in zip(bad, bad[1:])):
                rs.append(f"Q13_target_not_ready:{p}")
            inb = [m for ts, m in eps if at["block"] <= ts <= at["unblock"]]
            if not inb or any(m.get(p) is not True for m in inb):
                rs.append(f"Q13_target_not_in_endpoints:{p}")
            cnt = [(r["t"], sum((r["pods"].get(p) or {}).get("req", {}).values())) for r in sh
                   if at["block"] <= r["t"] <= at["unblock"] and "req" in (r["pods"].get(p) or {})]
            if len(cnt) < 2 or cnt[-1][1] - cnt[0][1] < 10:
                rs.append(f"Q13_no_service_during_loss:{p}")
    if c == "D":
        for b in AM.BASES:
            q = next((x for x in AM.classify_light(T, b) if x >= at["block"]), None)
            if q is None:
                continue
            for p in T.targets:
                rv = [x for ts, x in rd.get(p, []) if ts <= q]
                if not rv or rv[-1] != "0":
                    rs.append(f"Q13_D_target_ready_at_resolution:{AM.SHORT[b]}:{p}")
    for e in ev:
        if e["ev"] in ("fault_on", "esc_on", "esc_off", "fault_off") and not e.get("readback_ok"):
            rs.append(f"Q4_readback_failed:{e['ev']}")
        if e["ev"] in ("fault_on", "esc_on", "esc_off", "fault_off") and (e.get("late_s") or 0) > 60:
            rs.append(f"Q2_late_action:{e['ev']}")
    if T.prom.get("runtimeinfo_start") and T.prom.get("runtimeinfo_end") and \
            T.prom["runtimeinfo_start"] != T.prom["runtimeinfo_end"]:
        rs.append("Q3_prometheus_restart")
    pe = json.load(open(os.path.join(res_dir, uid, "pods_end.json")))
    if isinstance(pe, dict) and pe.get("frontend_restarts_end") != meta.get("frontend_restarts_t0"):
        rs.append("Q14_frontend_restart")
    settled = next((e for e in ev if e["ev"] == "settled"), None)
    flags = [] if settled is None or not settled.get("still_active") else ["F_settle_timeout"]
    return sorted(set(rs)), flags, loss, t_restore


def kn(xs):
    ev_ = [x for x in xs if x is not None]
    k, n = sum(ev_), len(ev_)
    return {"k": k, "n": n, "cp95": AM.cp_interval(k, n), "upper95_one_sided": AM.cp_upper_one_sided(k, n)}


def trials(res_dir, out_dir):
    os.makedirs(out_dir, exist_ok=True)
    work = os.path.join(out_dir, "_views")
    prog = json.load(open(os.path.join(res_dir, "progress.json")))
    rows = []
    for uid in sorted(k for k in prog if not k.startswith("_")):
        if prog[uid].get("status") != "done":
            rows.append({"trial": uid, "status": prog[uid].get("status"), "missing": True})
            continue
        meta = json.load(open(os.path.join(res_dir, uid, "meta.json")))
        if meta.get("smoke"):
            continue
        views = make_views(res_dir, uid, work)
        r = {"trial": uid, "cond": meta["cond"], "targets": meta["targets"], "H": meta["H"], "limit": meta["main_limit"],
             "factor": meta["factor"], "variant": meta["variant"], "views": {}}
        for view, vd in views.items():
            T = AM.Trial(vd)
            q, flags, loss, t_restore = qc_checks(T, res_dir, uid)
            cl = AM.classify(T, AM.SLI_LOCKED)
            cl20 = AM.classify(T, AM.SLI_ORIG)
            clc = AM.classify(content_view(T), AM.SLI_LOCKED)
            rel = {}
            for b in AM.BASES + AM.INFO:
                post = [x for x in AM.classify_light(T, b) if x >= t_restore]
                rel[b] = None if not post else round((post[0] - t_restore) / 60, 2)
            r["views"][view] = {"quarantine": q, "flags": flags, "loss": loss,
                                "restore_min": round((t_restore - T.t0) / 60, 2),
                                "fr": {b: cl["rules"][b]["fr"] for b in AM.BASES},
                                "fr_20": {b: cl20["rules"][b]["fr"] for b in AM.BASES},
                                "fr_content": {b: clc["rules"][b]["fr"] for b in AM.BASES},
                                "fired": {b: cl["rules"][b]["fired"] for b in AM.BASES + AM.INFO},
                                "first_fr_latency_min": {b: cl["rules"][b]["first_fr_latency_min"] for b in AM.BASES},
                                "resolutions": {b: [(x["t_min"], x["class"]) for x in cl["rules"][b]["resolutions"]]
                                                for b in AM.BASES},
                                "resolutions_during_fault": cl["resolutions_during_fault"],
                                "unknown_min": cl["unknown_min"], "insufficient_min": cl["insufficient_min"],
                                "release_after_restore_min": rel, "sli_degraded_share_block": cl["sli_degraded_share_block"],
                                "aggregate_present_share_block": cl["aggregate_present_share_block"],
                                "actions_min": cl["actions_min"]}
        rows.append(r)
    summ = {}
    for view in ("v11", "v2c"):
        ev_ = [r for r in rows if not r.get("missing") and r["cond"] == "A" and not r["views"][view]["quarantine"]]
        s = {"n_A_evaluable": len(ev_), "fr": {}, "fr_20": {}, "fr_content": {}}
        for key in ("fr", "fr_20", "fr_content"):
            for b in AM.BASES:
                s[key][b] = kn([r["views"][view][key][b] for r in ev_])
        pairs = [(r["views"][view]["fr"]["H3q_dest"], r["views"][view]["fr"]["latch"]) for r in ev_]
        pairs = [p for p in pairs if None not in p]
        bb = sum(1 for a, l in pairs if a == 1 and l == 0)
        cc = sum(1 for a, l in pairs if a == 0 and l == 1)
        s["mcnemar_dest_vs_latch"] = {"n_pairs": len(pairs), "b": bb, "c": cc, "p_exact": AM.mcnemar_exact(bb, cc)}
        summ[view] = s
    out = {"trials": rows, "summary": summ, "analyze_main_sha256": AM_SHA_FULL}
    json.dump(out, open(os.path.join(out_dir, "trials_analysis.json"), "w"), indent=1, default=str)
    md = render_trials(out)
    open(os.path.join(out_dir, "TRIALS.md"), "w", encoding="utf-8").write(md)
    print(md)
    return out


def render_trials(o):
    L = ["# C5 consequence trials", ""]
    for view in ("v11", "v2c"):
        L += [f"## Rule set {view}", "", "| trial | cond | limit (H) | quarantine | flags | target loss | " +
              " | ".join(AM.SHORT[b] for b in AM.BASES) + " | Unknown min | insufficient min | latch release after restore |",
              "|---|---|---|---|---|---|" + "---|" * len(AM.BASES) + "---|---|---|"]
        for r in o["trials"]:
            if r.get("missing"):
                L.append(f"| {r['trial']} | | | NOT COMPLETED ({r['status']}) |")
                continue
            v = r["views"][view]
            L.append(f"| {r['trial']} | {r['cond']} | {r['limit']} ({r['H']}) | {', '.join(v['quarantine']) or '-'} | "
                     f"{', '.join(v['flags']) or '-'} | {', '.join(f'{x['loss_frac']}' for x in v['loss'].values()) or '-'} | "
                     + " | ".join(str(v["fr"][b]) for b in AM.BASES) +
                     f" | {v['unknown_min']} | {v['insufficient_min']} | {v['release_after_restore_min'].get('latch')} |")
        s = o["summary"][view]
        L += ["", f"A-cc evaluable: {s['n_A_evaluable']}", "",
              "| rule | FR k/n (locked 10 %/60 s) | CP 95 % | one-sided 95 % upper | 20 %/60 s | content-aware |",
              "|---|---|---|---|---|---|"]
        for b in AM.BASES:
            x, y, z = s["fr"][b], s["fr_20"][b], s["fr_content"][b]
            L.append(f"| {AM.SHORT[b]} | {x['k']}/{x['n']} | {x['cp95']} | {x['upper95_one_sided']} | "
                     f"{y['k']}/{y['n']} | {z['k']}/{z['n']} |")
        m = s["mcnemar_dest_vs_latch"]
        L += ["", f"Exact McNemar R-H3q-dest vs R-latch: b = {m['b']}, c = {m['c']}, n = {m['n_pairs']}, "
                  f"p = {m['p_exact']:.4f}", ""]
    return "\n".join(L) + "\n"


if __name__ == "__main__":
    mode, rd, od = sys.argv[1], sys.argv[2], sys.argv[3]
    if mode == "cal":
        cal(rd, od, allow_smoke="--smoke" in sys.argv)
    else:
        trials(rd, od)
