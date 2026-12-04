#!/usr/bin/env python3
"""Analysis of the LIVE within-pod study (PROTOCOL.md sections 7-9). Offline and deterministic.

    python -B analyze.py            (run from this folder)

Reads raw/<stream>/trials/<tid>/ (stream a, b; fetched copies of the drivers' PVCs; MANIFEST.json verified) and, as
NON-CONFIRMATORY, raw/dev_<stream>/trials/<tid>/. Imports lib/analyze_v2c.py (byte copy of
../v2c_live/analysis/analyze_v2c.py, hash asserted) for the live definitions: alert states, prober SLI, rule_outcome,
Clopper-Pearson, one-sided bound, exact McNemar, Holm. Writes results/trials.json, results/SUMMARY.json,
results/TABLES.md and HEADLINE.json (no run timestamps, no absolute paths).
"""
import bisect
import gzip
import hashlib
import json
import math
import os
import statistics
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "lib"))
AV2C_SHA = "80fec9871ce8c0fffaac130b649c2d9178ef818ba7b765e58b9a6d79b1403f0e"
with open(os.path.join(HERE, "lib", "analyze_v2c.py"), "rb") as _f:
    assert hashlib.sha256(_f.read()).hexdigest() == AV2C_SHA, "lib/analyze_v2c.py differs from the v2c live copy"
import analyze_v2c as AV  # noqa: E402

P, R, L_MS = "paperS", "paperS:catalogue", 250
THETA = 150.0
LOWER_LE = {"0.5", "1", "1.0", "5", "5.0", "10", "10.0", "25", "25.0", "50", "50.0", "100", "100.0"}
LE_ORDER = None
PRIMARY = [("plain", "H3q_dest"), ("src", "H3q_src"), ("L_latch", "latch"), ("L_hold", "latch_hold"),
           ("v2c_latch", "latch_v2c"), ("v2c_hold", "latch_hold_v2c")]
DESCRIPTIVE = [("kff5m", "kff5m"), ("H2gate", "H2_gate"), ("B_availhold", "B_availhold"), ("B_cstar", "B_cstar"),
               ("B_lot1h", "B_lot1h")]
MIN_N = {"W": 8, "N": 6}          # PROTOCOL.md section 7: minimum valid paired n for a confirmatory claim
STREAMS = ["a", "b"]


def jl(p):
    return AV.jload(p)


def lefloat(s):
    return math.inf if s in ("+Inf", "Inf") else float(s)


# ------------------------------------------------------------------ raw-sample helpers
def series(res):
    return AV.matrix(res)


def samples(s):
    return [(float(t), float(v)) for t, v in s.get("values", [])]


def increase(vals, a, b):
    """Counter increase over [a, b] from raw samples (resets handled as in Prometheus: a decrease adds the new value)."""
    pts = [(t, v) for t, v in vals if a <= t <= b]
    if len(pts) < 2:
        return None
    inc = 0.0
    for (t0, v0), (t1, v1) in zip(pts, pts[1:]):
        inc += (v1 - v0) if v1 >= v0 else v1
    return inc


def quantile(q, buckets):
    """Prometheus bucketQuantile on a {le: count} cumulative histogram (monotonicity repaired)."""
    bs = sorted((lefloat(k), v) for k, v in buckets.items())
    if not bs or bs[-1][0] != math.inf:
        return None
    m = 0.0
    fixed = []
    for le, v in bs:
        m = max(m, v)
        fixed.append((le, m))
    total = fixed[-1][1]
    if total <= 0:
        return None
    rank = q * total
    i = next(i for i, (le, v) in enumerate(fixed) if v >= rank)
    if fixed[i][0] == math.inf:
        return fixed[-2][0] if len(fixed) > 1 else None
    lo, cnt_lo = (0.0, 0.0) if i == 0 else fixed[i - 1]
    hi, cnt_hi = fixed[i]
    if i == 0 and hi <= 0:
        return hi
    return lo + (hi - lo) * (rank - cnt_lo) / (cnt_hi - cnt_lo) if cnt_hi > cnt_lo else hi


def hist_over(ss, pods, a, b, name_pfx=""):
    """Interval histogram {le: increase} summed over the given pods (destination-reported) in [a, b]."""
    h = {}
    for s in ss:
        m = s["metric"]
        if m.get("reporter") != "destination" or (pods is not None and m.get("pod") not in pods):
            continue
        inc = increase(samples(s), a, b)
        if inc is None:
            continue
        h[m["le"]] = h.get(m["le"], 0.0) + inc
    return h


def norm_le(h):
    out = {}
    for k, v in h.items():
        kk = "+Inf" if k in ("+Inf", "Inf") else repr(float(k))
        out[kk] = out.get(kk, 0.0) + v
    return out


def share_between(h, lo, hi):
    h = {lefloat(k): v for k, v in h.items()}
    tot = h.get(math.inf, 0.0)
    if tot <= 0:
        return None
    c_lo = max([v for le, v in h.items() if le <= lo] or [0.0])
    c_hi = max([v for le, v in h.items() if le <= hi] or [0.0])
    return (c_hi - c_lo) / tot


# ------------------------------------------------------------------ fidelity (PROTOCOL.md section 5)
def fidelity(d, meta, F, H, t_on, t_off, fault_on, fault_off):
    out = {}
    acts = {a["ev"][1]: a for a in meta.get("actions", [])}
    on, off = acts.get("drop_on", {}).get("res", {}), acts.get("drop_off", {}).get("res", {})
    out["F1_config_readback"] = bool(on.get("cfgsw", {}).get("verified_in_running_config")
                                     and off.get("cfgsw", {}).get("verified_in_running_config")
                                     and set(on.get("cfgsw", {}).get("pods") or []) == set(F))
    obs = series(jl(os.path.join(d, "prom_dest_buckets.json.gz")))
    ref = series(jl(os.path.join(d, "prom_ref_buckets.json.gz")))
    upm = series(jl(os.path.join(d, "prom_up.json")))
    lo_dur = max(t_off - t_on, 1.0)
    exp_n = lo_dur / 5.0

    def per_pod(ss, pods, upper):
        res = {}
        for s in ss:
            m = s["metric"]
            if m.get("reporter") != "destination" or m.get("pod") not in pods:
                continue
            if (m.get("le") not in LOWER_LE) != upper:
                continue
            ts = [t for t, v in samples(s)]
            n_in = sum(1 for t in ts if t_on + 1.0 < t < t_off)
            after = [t for t in ts if t >= t_off]
            before = [t for t in ts if t <= t_on]
            r = res.setdefault(m["pod"], {"series": 0, "samples_in_loss": 0, "min_cov": 1e9, "returned": 0,
                                          "existed_before": 0})
            r["series"] += 1
            r["samples_in_loss"] += n_in
            r["min_cov"] = min(r["min_cov"], n_in / exp_n)
            r["returned"] += 1 if (after and after[0] - t_off <= 15.0) else 0
            r["existed_before"] += 1 if before else 0
        return res
    up_obs = per_pod(obs, F, True)
    lo_obs = per_pod(obs, F, False)
    up_ref = per_pod(ref, F, True)
    up_h = per_pod(obs, H, True)
    out["F2_dropped_series"] = {p: {k: v for k, v in r.items() if k != "min_cov"} for p, r in sorted(up_obs.items())}
    out["F2_no_sample_in_loss"] = bool(up_obs) and all(r["samples_in_loss"] == 0 and r["existed_before"] == r["series"]
                                                       and r["returned"] == r["series"] for r in up_obs.values()) \
        and set(up_obs) == set(F)
    out["F3_lower_kept_min_cov"] = {p: round(r["min_cov"], 3) for p, r in sorted(lo_obs.items())}
    upv = {}
    for s in upm:
        m = s["metric"]
        if m.get("job") == "istio-pods-by-annotation" and m.get("pod") in F:
            vs = [v for t, v in samples(s) if t_on < t < t_off]
            upv[m["pod"]] = (sum(1 for v in vs if v == 1.0), len(vs))
    out["F3_up_in_loss"] = {p: f"{a}/{b}" for p, (a, b) in sorted(upv.items())}
    out["F3_within_pod"] = (set(lo_obs) == set(F) and all(r["min_cov"] >= 0.8 for r in lo_obs.values())
                            and set(upv) == set(F) and all(b >= 0.8 * exp_n and a == b for a, b in upv.values()))
    out["F4_ref_upper_min_cov"] = {p: round(r["min_cov"], 3) for p, r in sorted(up_ref.items())}
    out["F4_ref_present"] = set(up_ref) == set(F) and all(r["min_cov"] >= 0.8 for r in up_ref.values())
    out["F5_healthy_upper_min_cov"] = {p: round(r["min_cov"], 3) for p, r in sorted(up_h.items())}
    out["F5_scope"] = set(up_h) == set(H) and all(r["min_cov"] >= 0.8 for r in up_h.values())
    out["n_dropped_series"] = sum(r["series"] for r in up_obs.values())
    out["ok"] = bool(out["F1_config_readback"] and out["F2_no_sample_in_loss"] and out["F3_within_pod"]
                     and out["F4_ref_present"] and out["F5_scope"])
    # complete-world (REF) profile over the fault before the loss and over the whole fault
    w0, w1 = fault_on + 60.0, fault_off
    pooled = norm_le(hist_over(ref, None, w0, w1))
    fp = norm_le(hist_over(ref, set(F), w0, w1))
    pre = norm_le(hist_over(ref, None, fault_on + 60.0, t_on))
    out["ref_pooled_p99_fault"] = quantile(0.99, pooled)
    out["ref_pooled_p99_preloss"] = quantile(0.99, pre)
    out["ref_faulty_p99_fault"] = quantile(0.99, fp)
    out["ref_faulty_p50_fault"] = quantile(0.50, fp)
    out["ref_faulty_share_100_250"] = share_between(fp, 100.0, 250.0)
    out["ref_faulty_share_gt250"] = (1.0 - share_between(fp, 0.0, 250.0) - 0.0) if share_between(fp, 0.0, 250.0) is not None else None
    return out


# ------------------------------------------------------------------ one trial
def analyze(d, stream):
    meta = jl(os.path.join(d, "meta.json"))
    recs = AV.series_by_name(jl(os.path.join(d, "prom_records.json")))
    ticks = sorted({AV.r3(t) for s in recs.get(f"{P}:eval_tick", []) for t, v in s["values"]})
    base = {"id": meta["id"], "stream": stream, "arm": meta.get("arm") or meta.get("cond"), "status": meta.get("status"),
            "delay_ms": meta.get("delay_ms"), "faulty": meta.get("faulty"), "pair": meta.get("pair"),
            "nodes": {p: meta.get("nodes", {}).get(p) for p in meta.get("faulty", [])}}
    if not ticks:
        return {**base, "valid": False, "invalid_reasons": ["no eval ticks"]}
    acts = {}
    for a in meta.get("actions", []):
        acts[a["ev"][1]] = a
    need = ("fault_on", "drop_on", "fault_off", "drop_off")
    if meta.get("status") != "ok" or not all(k in acts for k in need):
        return {**base, "valid": False, "invalid_reasons": [f"status {meta.get('status')}",
                                                            f"actions {sorted(acts)}"], "abort": meta.get("abort")}
    fault_on, fault_off = acts["fault_on"]["t_conf"], acts["fault_off"]["t_conf"]
    t_on = acts["drop_on"]["res"].get("t_effective") or acts["drop_on"]["t_conf"]
    t_off = acts["drop_off"]["res"].get("t_effective") or acts["drop_off"]["t_conf"]
    F = meta["faulty"]
    H = meta["others"]
    st = AV.alert_states(jl(os.path.join(d, "prom_alerts.json")), ticks, P)
    probes = AV.load_probes(d)
    deg, badfrac = AV.degraded_fn(probes, L_MS)
    deg20, _ = AV.degraded_fn(probes, L_MS, frac=0.20)
    D = [deg(t) for t in ticks]
    D20 = [deg20(t) for t in ticks]
    t_rec, t_evid = fault_off, t_off
    i_win = AV.first_after(ticks, fault_on)
    end_t = ticks[-1]

    def fault_active(t):
        return bool(fault_on <= t < fault_off)
    rules = {}
    for short, an in PRIMARY + DESCRIPTIVE:
        r = AV.rule_outcome(short, st[an], ticks, D, D20, i_win, t_on, t_off, fault_on, fault_off, t_rec, t_evid,
                            end_t, "R2", fault_active)
        rel_loss = [x["t"] - t_on for x in r["releases"] if t_on <= x["t"] < fault_off]
        r["first_release_after_loss_s"] = round(rel_loss[0], 1) if rel_loss else None
        r["false_before_loss"] = sum(1 for x in r["releases"] if x["cls"] == "false" and x["t"] < t_on)
        r["fired_s_after_loss"] = next((round(t - t_on, 1) for t, x in zip(ticks, st[an]) if x == "F" and t >= fault_on), None)
        r["carry_over"] = any(x == "F" for x in st[an][AV.first_after(ticks, meta["t0"]):i_win])
        r.pop("releases_detail", None)
        rules[short] = r
    il, ir = AV.first_after(ticks, t_on), AV.first_after(ticks, t_off)
    loss_ticks = ir - il
    suff2 = {}
    for s in recs.get(f"{R}_suff_v2c", []):
        for t, v in s["values"]:
            suff2[AV.r3(t)] = float(v)
    v2c_insuff = sum(1 for t in ticks[il:ir] if suff2.get(t) == 0.0)
    v2c_unknown = sum(1 for x in st["unknown_v2c"][il:ir] if x == "F")
    fid = fidelity(d, meta, F, H, t_on, t_off, fault_on, fault_off)
    # manipulation / validity checks
    fw = [D[i] for i in range(AV.first_after(ticks, fault_on + 60), AV.first_after(ticks, fault_off))]
    sli_deg_share = (sum(1 for x in fw if x is True) / len(fw)) if fw else None
    mins = {}
    for ts, c, x in probes:
        if meta["t0"] <= ts <= end_t:
            mins.setdefault(int((ts - meta["t0"]) // 60), 0)
            mins[int((ts - meta["t0"]) // 60)] += 1
    n_min = max(1, int((end_t - meta["t0"]) // 60))
    cov = sum(1 for k in range(n_min) if mins.get(k, 0) >= 30) / n_min
    rg = AV.series_by_name(jl(os.path.join(d, "prom_rule_group.json")))
    missed = 0.0
    for s in rg.get("prometheus_rule_group_iterations_missed_total", []):
        vs = [float(v) for t, v in s["values"]]
        if vs:
            missed += vs[-1] - vs[0]
    reasons = []
    if not fid["ok"]:
        reasons.append("fidelity")
    fp99 = fid.get("ref_faulty_p99_fault")
    pp = fid.get("ref_pooled_p99_fault")
    sh = fid.get("ref_faulty_share_100_250")
    if fp99 is None or fp99 <= THETA:
        reasons.append("fault not achieved (REF faulty p99 <= 150)")
    arm = base["arm"]
    if arm == "N" and not (sh is not None and sh >= 0.9 and pp is not None and THETA < pp <= 300.0):
        reasons.append("near-threshold profile not achieved (faulty share in (100,250] < 0.9 or REF pooled p99 "
                       "not in (150, 300])")
    if arm == "W" and not (pp is not None and pp > 250.0):
        reasons.append("strong profile not achieved (REF pooled p99 <= 250)")
    if cov < 0.8:
        reasons.append("prober coverage < 80 %")
    if missed > 0:
        reasons.append("missed rule iterations")
    if meta.get("unexpected_restarts"):
        reasons.append("unexpected restart")
    if (meta.get("late_max_s") or 0) > 60 or any((a.get("late_s") or 0) > 60 for a in meta.get("actions", [])):
        reasons.append("late action")
    return {**base, "valid": not reasons, "invalid_reasons": reasons, "t0": meta["t0"],
            "fault_on_s": round(fault_on - meta["t0"], 1), "loss_on_s": round(t_on - meta["t0"], 1),
            "fault_off_s": round(fault_off - meta["t0"], 1), "loss_off_s": round(t_off - meta["t0"], 1),
            "n_ticks": len(ticks), "loss_ticks": loss_ticks, "v2c_insuff_in_loss": v2c_insuff,
            "v2c_unknown_in_loss": v2c_unknown, "sli_degraded_share_fault": sli_deg_share,
            "prober_coverage": round(cov, 3), "missed_iterations": missed, "fidelity": fid, "rules": rules,
            "settle": meta.get("settle"), "live_check_on": acts["drop_on"]["res"].get("live_check"),
            "live_check_off": acts["drop_off"]["res"].get("live_check")}


# ------------------------------------------------------------------ summaries
def med(xs):
    return statistics.median(xs) if xs else None


def pct(xs, q):
    if not xs:
        return None
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(math.ceil(q * len(xs))) - 1)]


def counts(trials, rule):
    risk = [t for t in trials if t["rules"][rule]["at_risk"] and not t["rules"][rule]["carry_over"]]
    fr = [t for t in risk if t["rules"][rule]["FR"] == 1]
    ind = [t for t in risk if t["rules"][rule]["FR"] is None]
    n = len(risk) - len(ind)
    k = len(fr)
    gt = sum(1 for t in risk if t["rules"][rule]["FR_gt"] == 1)
    stuck = sum(1 for t in trials if t["rules"][rule]["stuck"] is True)
    dl = [t["rules"][rule]["release_delay_s"] for t in trials if (t["rules"][rule]["release_delay_s"] or -1) >= 0]
    lo, hi = AV.cp(k, n) if n else (None, None)
    return {"at_risk": len(risk), "n_eval": n, "FR": k, "indeterminate": len(ind), "FR_gt": gt,
            "CI95": [round(lo, 4), round(hi, 4)] if n else None,
            "UB1s": round(AV.one_sided_upper(k, n), 4) if n else None, "stuck": stuck, "n_trials": len(trials),
            "delay_med": med(dl), "delay_p90": pct(dl, 0.9), "delay_max": max(dl) if dl else None, "delay_n": len(dl)}


def mcnemar(trials, a, b):
    pairs, excl = [], []
    for t in trials:
        ra, rb = t["rules"][a], t["rules"][b]
        fa = 0 if not ra["at_risk"] else ra["FR"]
        fb = 0 if not rb["at_risk"] else rb["FR"]
        if fa is None or fb is None:
            excl.append(t["id"])
            continue
        pairs.append((fa, fb))
    b_only = sum(1 for x, y in pairs if x == 1 and y == 0)
    a_only = sum(1 for x, y in pairs if x == 0 and y == 1)
    return {"pairs": len(pairs), "excluded": excl, f"{a}_FR": sum(x for x, _ in pairs),
            f"{b}_FR": sum(y for _, y in pairs), f"{b}_only": a_only, f"{a}_only": b_only,
            "p": AV.mcnemar_exact(a_only, b_only)}


def fmt(x, nd=1):
    if x is None:
        return "–"
    if isinstance(x, float):
        return f"{x:.{nd}f}"
    return str(x)


def main():
    out_dir = os.environ.get("WP_OUT", os.path.join(HERE, "results"))
    os.makedirs(out_dir, exist_ok=True)
    trials, dev = [], []
    for grp, pfx in (("main", ""), ("dev", "dev_")):
        for s in STREAMS:
            root = os.path.join(os.environ.get("WP_RAW", os.path.join(HERE, "raw")), pfx + s, "trials")
            if not os.path.isdir(root):
                continue
            for tid in sorted(os.listdir(root)):
                d = os.path.join(root, tid)
                if not os.path.exists(os.path.join(d, "meta.json")):
                    continue
                try:
                    r = analyze(d, s)
                except Exception as e:  # noqa: BLE001 - reported, never hidden
                    r = {"id": tid, "stream": s, "valid": False, "invalid_reasons": [f"analysis error: {e!r}"[:300]]}
                (trials if grp == "main" else dev).append(r)
    valid = [t for t in trials if t["valid"]]
    summ = {"n_trials": len(trials), "n_valid": len(valid), "by_arm": {}, "mcnemar": {}, "dev": [t["id"] for t in dev]}
    ps = []
    for arm in ("W", "N"):
        tv = [t for t in valid if t["arm"] == arm]
        summ["by_arm"][arm] = {"n_valid": len(tv), "n_run": sum(1 for t in trials if t.get("arm") == arm),
                               "rules": {r: counts(tv, r) for r, _ in PRIMARY + DESCRIPTIVE}}
        mc = {c: mcnemar(tv, "v2c_latch", c) for c in ("L_latch", "plain", "L_hold", "src")}
        summ["mcnemar"][arm] = mc
        ps.append(mc["L_latch"]["p"])
        lat = [t["rules"]["L_latch"]["first_release_after_loss_s"] for t in tv
               if t["rules"]["L_latch"]["first_release_after_loss_s"] is not None]
        summ["by_arm"][arm]["L_latch_first_release_after_loss_s"] = {"n": len(lat), "min": min(lat) if lat else None,
                                                                     "median": med(lat), "max": max(lat) if lat else None}
        summ["by_arm"][arm]["v2c_insuff_in_loss"] = f"{sum(t['v2c_insuff_in_loss'] for t in tv)}/{sum(t['loss_ticks'] for t in tv)}"
        summ["by_arm"][arm]["v2c_unknown_in_loss"] = f"{sum(t['v2c_unknown_in_loss'] for t in tv)}/{sum(t['loss_ticks'] for t in tv)}"
        summ["by_arm"][arm]["confirmatory_n_reached"] = mc["L_latch"]["pairs"] >= MIN_N[arm]
        if arm == "N":   # sensitivity: strict near-threshold profile, REF pooled p99 in (150, 250]
            ts = [t for t in tv if (t["fidelity"].get("ref_pooled_p99_fault") or 1e9) <= 250.0]
            summ["by_arm"][arm]["strict_profile"] = {"n": len(ts), "rules": {r: counts(ts, r) for r, _ in PRIMARY},
                                                     "mcnemar_v2c_vs_L_latch": mcnemar(ts, "v2c_latch", "L_latch")}
        prof = [t["fidelity"].get("ref_pooled_p99_fault") for t in tv if t["fidelity"].get("ref_pooled_p99_fault")]
        summ["by_arm"][arm]["ref_pooled_p99_fault"] = {"min": min(prof) if prof else None, "median": med(prof),
                                                       "max": max(prof) if prof else None}
    h = AV.holm(ps)
    summ["holm_v2c_vs_L_latch"] = {"W": h[0], "N": h[1]}
    fid_all = [t for t in trials if "fidelity" in t]
    summ["fidelity"] = {"ok": sum(1 for t in fid_all if t["fidelity"]["ok"]), "checked": len(fid_all),
                        "n_trials": len(trials)}
    hl = {}
    for arm in ("W", "N"):
        a = summ["by_arm"][arm]
        hl[f"{arm}_n_valid"] = a["n_valid"]
        for r in ("plain", "L_latch", "v2c_latch", "src", "L_hold", "v2c_hold"):
            c = a["rules"][r]
            hl[f"{arm}_{r}_FR"] = f"{c['FR']}/{c['n_eval']}"
            hl[f"{arm}_{r}_stuck"] = f"{c['stuck']}/{c['n_trials']}"
            if c["UB1s"] is not None:
                hl[f"{arm}_{r}_UB1s"] = c["UB1s"]
            if c["delay_med"] is not None:
                hl[f"{arm}_{r}_delay_median_s"] = round(c["delay_med"], 1)
                hl[f"{arm}_{r}_delay_max_s"] = round(c["delay_max"], 1)
        hl[f"{arm}_mcnemar_v2c_vs_L_latch_p"] = round(summ["mcnemar"][arm]["L_latch"]["p"], 6)
        hl[f"{arm}_mcnemar_pairs"] = summ["mcnemar"][arm]["L_latch"]["pairs"]
        hl[f"{arm}_holm_p"] = round(summ["holm_v2c_vs_L_latch"][arm], 6)
    hl["fidelity_ok"] = f"{summ['fidelity']['ok']}/{summ['fidelity']['n_trials']}"
    hl["n_trials_run"] = len(trials)
    hl["n_trials_valid"] = len(valid)
    with open(os.path.join(out_dir, "trials.json"), "w", encoding="utf-8", newline="\n") as f:
        json.dump({"main": trials, "dev": dev}, f, indent=1, sort_keys=True, default=str)
    with open(os.path.join(out_dir, "SUMMARY.json"), "w", encoding="utf-8", newline="\n") as f:
        json.dump(summ, f, indent=1, sort_keys=True, default=str)
    with open(os.path.join(HERE, "HEADLINE.json"), "w", encoding="utf-8", newline="\n") as f:
        json.dump(hl, f, indent=1, sort_keys=True)
    # tables
    L = ["# TABLES (generated by `python -B analyze.py`)", ""]
    L.append("## Per-trial outcomes (FR = false release by the prober SLI; gt = release while fault on; "
             "delay = final release after fault-off, s; -1 = released before recovery and never re-fired)")
    L.append("")
    L.append("| trial | arm | delay ms | valid | reasons | REF pooled p99 pre-loss | REF faulty p99 | SLI deg share | "
             "fidelity | dropped series | plain FR | src FR | L_latch FR (1st rel. after loss, s) | L_hold FR | "
             "v2c latch FR | v2c hold FR | v2c insuff in loss | L delay | v2c delay | v2c stuck |")
    L.append("|" + "---|" * 20)
    for t in trials + [dict(x, id=x["id"] + " (DEV)") for x in dev]:
        if "rules" not in t:
            L.append(f"| {t['id']} | {t.get('arm', '?')} | {t.get('delay_ms', '?')} | {t['valid']} | "
                     f"{'; '.join(t['invalid_reasons'])} |" + " |" * 15)
            continue
        ru, fi = t["rules"], t["fidelity"]
        L.append(f"| {t['id']} | {t['arm']} | {t['delay_ms']} | {t['valid']} | {'; '.join(t['invalid_reasons']) or '–'} | "
                 f"{fmt(fi['ref_pooled_p99_preloss'])} | {fmt(fi['ref_faulty_p99_fault'])} | "
                 f"{fmt(t['sli_degraded_share_fault'], 2)} | {fi['ok']} | {fi['n_dropped_series']} | "
                 f"{fmt(ru['plain']['FR'])} | {fmt(ru['src']['FR'])} | {fmt(ru['L_latch']['FR'])} "
                 f"({fmt(ru['L_latch']['first_release_after_loss_s'])}) | {fmt(ru['L_hold']['FR'])} | "
                 f"{fmt(ru['v2c_latch']['FR'])} | {fmt(ru['v2c_hold']['FR'])} | "
                 f"{t['v2c_insuff_in_loss']}/{t['loss_ticks']} | {fmt(ru['L_latch']['release_delay_s'])} | "
                 f"{fmt(ru['v2c_latch']['release_delay_s'])} | {ru['v2c_latch']['stuck']} |")
    for arm in ("W", "N"):
        a = summ["by_arm"][arm]
        L += ["", f"## Arm {arm}: counts over valid trials (exact Clopper-Pearson 95 %; one-sided 95 % upper bound)",
              "", f"valid {a['n_valid']} of {a['n_run']} run", "",
              "| rule | at risk | FR (SLI) | indeterminate | 95 % CI | one-sided UB | FR_gt | stuck | "
              "delay median [p90, max] s (n) |", "|---|---|---|---|---|---|---|---|---|"]
        for r, _ in PRIMARY + DESCRIPTIVE:
            c = a["rules"][r]
            L.append(f"| {r} | {c['at_risk']}/{c['n_trials']} | {c['FR']}/{c['n_eval']} | {c['indeterminate']} | "
                     f"{c['CI95']} | {c['UB1s']} | {c['FR_gt']} | {c['stuck']}/{c['n_trials']} | "
                     f"{fmt(c['delay_med'])} [{fmt(c['delay_p90'])}, {fmt(c['delay_max'])}] ({c['delay_n']}) |")
        L += ["", f"Exact McNemar (two-sided), v2c latch vs comparator, arm {arm}:", "",
              "| comparator | pairs | excluded | v2c FR | comparator FR | comparator-only | v2c-only | p exact |",
              "|---|---|---|---|---|---|---|---|"]
        for c, m in summ["mcnemar"][arm].items():
            L.append(f"| {c} | {m['pairs']} | {len(m['excluded'])} | {m['v2c_latch_FR']} | {m[c + '_FR']} | "
                     f"{m[c + '_only']} | {m['v2c_latch_only']} | {m['p']:.6g} |")
        lt = a["L_latch_first_release_after_loss_s"]
        pr = a["ref_pooled_p99_fault"]
        L += ["", f"REF pooled p99 over the fault (ms): min={fmt(pr['min'])} median={fmt(pr['median'])} max={fmt(pr['max'])}"]
        if arm == "N":
            sp = a["strict_profile"]
            L += ["", f"Sensitivity (strict near-threshold profile, REF pooled p99 <= 250 ms): n={sp['n']}; "
                      + "; ".join(f"{r} FR {c['FR']}/{c['n_eval']}" for r, c in sp["rules"].items())
                      + f"; McNemar v2c vs L_latch p={sp['mcnemar_v2c_vs_L_latch']['p']:.6g} "
                        f"({sp['mcnemar_v2c_vs_L_latch']['pairs']} pairs)"]
        L += ["", f"L_latch first release after loss onset (s): n={lt['n']} min={fmt(lt['min'])} "
                  f"median={fmt(lt['median'])} max={fmt(lt['max'])}; v2c insufficient evaluations in loss: "
                  f"{a['v2c_insuff_in_loss']}; v2c Unknown firing in loss: {a['v2c_unknown_in_loss']}; "
                  f"confirmatory n reached (>= {MIN_N[arm]} pairs): {a['confirmatory_n_reached']}"]
    L += ["", f"Holm over the two pre-declared v2c-vs-L_latch tests: W {summ['holm_v2c_vs_L_latch']['W']:.6g}, "
              f"N {summ['holm_v2c_vs_L_latch']['N']:.6g}",
          f"Fidelity: {summ['fidelity']['ok']}/{summ['fidelity']['n_trials']} trials passed all checks F1-F5."]
    with open(os.path.join(out_dir, "TABLES.md"), "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(L) + "\n")
    print(json.dumps(hl, indent=1, sort_keys=True))


if __name__ == "__main__":
    main()
