#!/usr/bin/env python3
"""Analysis of the v2c live study (PROTOCOL.md sections 7-9). Offline; reads the fetched trial directories.

python -B analyze_v2c.py <results_dir_app1> [<results_dir_app2> ...] --out <dir> [--dev]
Each results dir is a copy of a driver PVC's results root (contains trials/<tid>/...).
Writes <out>/trials.csv, rules_by_trial.csv, summary.json, TABLES.md.
"""
import argparse
import csv
import gzip
import json
import math
import os
import statistics
import sys
from collections import defaultdict

APPS = {"sock-shop": {"P": "paperS", "R": "paperS:catalogue", "L": 250},
        "boutique": {"P": "paperSOB2", "R": "paperSOB2:cs", "L": None}}
FOR_S, EVAL_S = 120, 30
STUCK_T = 600
LOSS_CONDS = {"A", "Ap", "C", "R1", "O1", "O2", "O3", "K", "J", "S"}
CONTRACT = {  # PROTOCOL.md section 3.4 (pre-specified)
    "A": "within", "Ap": "within", "B": "within", "C": "within", "D": "within", "R1": "within", "R2": "within",
    "V": "within", "K": "within", "J": "within", "S": "within",
    "O2": "within (fail-safe path: oracle unavailable)",
    "O1": "outside (oracle exactness H1/H-stable; stale content)", "O3": "outside (oracle exactness: silent shrink)"}
# page rules, keyed by short name -> alertname suffix
RULES = [("plain", "H3q_dest"), ("H2gate", "H2_gate"), ("kff5m", "kff5m"), ("src", "H3q_src"),
         ("L_latch", "latch"), ("L_hold", "latch_hold"), ("v2c_latch", "latch_v2c"), ("v2c_hold", "latch_hold_v2c"),
         ("B_availhold", "B_availhold"), ("B_cstar", "B_cstar"), ("B_lot1h", "B_lot1h")]
SIGNALS = [("L_unknown", "unknown"), ("v2c_unknown", "unknown_v2c"), ("L_insuff", "insufficient"),
           ("v2c_insuff", "insufficient_v2c"), ("S_avail", "S_avail"), ("S_cov", "S_cov"), ("S_absent", "S_absent")]
KFF_GRID = [0, 60, 120, 180, 300, 420, 600, 720, 900, 1200, 1800]


# ------------------------------------------------------------------ loading
def jload(path):
    if path.endswith(".gz"):
        with gzip.open(path, "rb") as f:
            return json.loads(f.read().decode())
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def matrix(res):
    try:
        return res["data"]["result"]
    except Exception:
        return []


def series_by_name(res):
    out = defaultdict(list)
    for s in matrix(res):
        out[s["metric"].get("__name__")].append(s)
    return out


def r3(t):
    return round(float(t), 3)


# ------------------------------------------------------------------ SLI
def load_probes(d):
    pr = []
    p = os.path.join(d, "prober.jsonl")
    if os.path.exists(p):
        for ln in open(p, encoding="utf-8", errors="replace"):
            try:
                x = json.loads(ln)
                pr.append((int(x["ts"]), str(x["code"]), float(x["t"])))
            except Exception:
                pass
    pr.sort()
    return pr


def boutique_L(probes, t0, fault_on):
    base = sorted(t for ts, c, t in probes if t0 <= ts < fault_on and c == "200" and t >= 0)
    if len(base) < 20:
        return 400, None
    p99 = base[min(len(base) - 1, int(math.ceil(0.99 * len(base))) - 1)] * 1000
    L = min(400, max(250, int(math.ceil(2 * p99 / 50.0)) * 50))
    return L, p99


def degraded_fn(probes, L_ms, frac=0.10, win=60):
    L = L_ms / 1000.0
    ts = [p[0] for p in probes]
    import bisect

    def deg(t):
        i, j = bisect.bisect_right(ts, t - win), bisect.bisect_right(ts, t)
        w = probes[i:j]
        if len(w) < 10:
            return None
        bad = sum(1 for _, c, x in w if c != "200" or x > L or x < 0)
        return bad / len(w) > frac

    def badfrac(t):
        i, j = bisect.bisect_right(ts, t - win), bisect.bisect_right(ts, t)
        w = probes[i:j]
        if not w:
            return None, 0
        return sum(1 for _, c, x in w if c != "200" or x > L or x < 0) / len(w), len(w)
    return deg, badfrac


# ------------------------------------------------------------------ alert states
def alert_states(alerts_res, ticks, P):
    """alertname(short suffix) -> list over ticks of 'F' firing, 'P' pending, '-' inactive."""
    idx = {r3(t): i for i, t in enumerate(ticks)}
    st = defaultdict(lambda: ["-"] * len(ticks))
    for s in matrix(alerts_res):
        an = s["metric"].get("alertname", "")
        if not an.startswith(P + "_"):
            continue
        short = an[len(P) + 1:]
        state = s["metric"].get("alertstate")
        arr = st[short]
        for t, v in s.get("values", []):
            i = idx.get(r3(t))
            if i is None:
                continue
            if state == "firing":
                arr[i] = "F"
            elif state == "pending" and arr[i] != "F":
                arr[i] = "P"
    return st


def sim_kff(cond, ticks, kff_s, for_s=FOR_S):
    """Exact re-implementation of Prometheus AlertingRule.Eval state for one series (rules/alerting.go)."""
    out, active_at, firing, kfs = [], None, False, None
    for c, t in zip(cond, ticks):
        if c:
            if active_at is None:
                active_at = t
            kfs = None
            if not firing and t - active_at >= for_s - 1e-6:
                firing = True
            out.append("F" if firing else "P")
        else:
            if firing and kff_s > 0:
                if kfs is None:
                    kfs = t
                if t - kfs < kff_s - 1e-6:
                    out.append("F")
                    continue
            active_at, firing, kfs = None, False, None
            out.append("-")
    return out


# ------------------------------------------------------------------ per-trial analysis
def first_after(ticks, t):
    for i, x in enumerate(ticks):
        if x >= t:
            return i
    return len(ticks)


def analyze_trial(d, app):
    meta = jload(os.path.join(d, "meta.json"))
    app = meta.get("app", app)
    P, R = APPS[app]["P"], APPS[app]["R"]
    recs = series_by_name(jload(os.path.join(d, "prom_records.json")))
    ticks = sorted({r3(t) for s in recs.get(f"{P}:eval_tick", []) for t, v in s["values"]})
    if not ticks:
        return {"id": meta["id"], "error": "no eval ticks"}

    def rec_at(name):
        m = {}
        for s in recs.get(name, []):
            for t, v in s["values"]:
                m[r3(t)] = float(v) if v not in ("NaN",) else float("nan")
        return [m.get(t) for t in ticks]

    p99 = rec_at(f"{R}_p99_dest_ms")
    suff = rec_at(f"{R}_suff")
    suff2 = rec_at(f"{R}_suff_v2c")
    st = alert_states(jload(os.path.join(d, "prom_alerts.json")), ticks, P)
    cond = [(x is not None and not math.isnan(x) and x > 150) for x in p99]
    # validate the offline kff simulator against the live rules
    sim0, sim5 = sim_kff(cond, ticks, 0), sim_kff(cond, ticks, 300)
    live0 = [x if x != "P" else "P" for x in st["H3q_dest"]]
    val = {"kff0_vs_plain_mismatch": sum(1 for a, b in zip(sim0, live0) if (a == "F") != (b == "F")),
           "kff300_vs_kff5m_mismatch": sum(1 for a, b in zip(sim5, st["kff5m"]) if (a == "F") != (b == "F"))}
    # actions -> ground-truth times
    act, act_plan = {}, {}
    for a in meta.get("actions", []):
        ev = a["ev"]
        key = ev[1] + ("_" + str(ev[2]) if ev[1] in ("oracle", "scale_down", "restart") else "")
        act.setdefault(key, []).append(a["t_conf"])
        act_plan.setdefault(key, []).append(a["t_plan"])
    t0 = meta["t0"]
    cond_name = meta["cond"]
    fault_on = (act.get("fault_on") or [None])[0]
    fault_off = (act.get("fault_off") or [None])[0]
    loss_on = (act.get("block_on") or [None])[0]
    loss_off = (act.get("block_off") or [None])[0]
    probes = load_probes(d)
    if app == "boutique":
        L, base_p99 = boutique_L(probes, t0, fault_on or (t0 + 120))
    else:
        L, base_p99 = APPS[app]["L"], None
    deg, badfrac = degraded_fn(probes, L)
    deg20, _ = degraded_fn(probes, L, frac=0.20)
    D = [deg(t) for t in ticks]
    D20 = [deg20(t) for t in ticks]
    # D: true recovery = SLI recovered after the not-Ready block
    if cond_name == "D":
        i0 = first_after(ticks, loss_on or t0)
        t_rec = None
        for i in range(i0, len(ticks) - 2):
            if D[i] is False and D[i + 1] is False and D[i + 2] is False:
                t_rec = ticks[i]
                break
    elif cond_name == "R1":
        t_rec = fault_off
    elif cond_name in ("B", "R2", "V"):
        t_rec = fault_off
    elif cond_name == "C":
        t_rec = None
    else:
        t_rec = max(x for x in (fault_off, loss_off) if x is not None) if fault_off else None
    t_evid = loss_off if cond_name == "R1" else t_rec
    if cond_name == "O2":
        t_evid = max(t_rec, (act.get("oracle_normal") or [t_rec])[0])
    win_start = fault_on if fault_on else loss_on
    i_win = first_after(ticks, win_start)
    end_t = ticks[-1]

    def fault_active(t):
        if not fault_on or t < fault_on or (fault_off and t >= fault_off):
            return False
        if cond_name == "D" and loss_on and t >= loss_on:
            return None        # pods leaving service: the SLI decides
        return True

    rows = {}
    rule_list = [(s, st[a]) for s, a in RULES] + [(f"kff{k}s_sim", sim_kff(cond, ticks, k)) for k in KFF_GRID]
    # union policies of the plain page with separate detection signals
    for nm, sig in (("U_plain_Savail", "S_avail"), ("U_plain_Scov", "S_cov"), ("U_plain_Sabsent", "S_absent")):
        rule_list.append((nm, ["F" if (a == "F" or b == "F") else "-" for a, b in zip(st["H3q_dest"], st[sig])]))
    i_t0 = first_after(ticks, t0)
    for short, s in rule_list:
        rows[short] = rule_outcome(short, s, ticks, D, D20, i_win, loss_on, loss_off, fault_on, fault_off, t_rec,
                                   t_evid, end_t, cond_name, fault_active)
        # carry-over: the rule was already firing between t0 and the first manipulation (state inherited from an
        # earlier trial, e.g. B-cstar's 1 h departure detector); such a trial says nothing about this rule
        rows[short]["carry_over"] = any(x == "F" for x in s[i_t0:i_win])
    # Unknown / insufficient burden
    def cnt(arr, a, b):
        i, j = first_after(ticks, a), first_after(ticks, b)
        return sum(1 for x in arr[i:j] if x == "F") * EVAL_S

    def cnt0(arr, a, b):
        i, j = first_after(ticks, a), first_after(ticks, b)
        return sum(1 for x in arr[i:j] if x == 0) * EVAL_S, (j - i) * EVAL_S
    burden = {}
    if loss_on or fault_on:
        a0 = loss_on or fault_on
        burden["v2c_unknown_s_from_loss_or_fault"] = cnt(st["unknown_v2c"], a0, end_t + 1)
        burden["L_unknown_s_from_loss_or_fault"] = cnt(st["unknown"], a0, end_t + 1)
    if t_rec:
        burden["v2c_unknown_s_after_rec"] = cnt(st["unknown_v2c"], t_rec, end_t + 1)
        burden["L_unknown_s_after_rec"] = cnt(st["unknown"], t_rec, end_t + 1)
    base_end = fault_on or loss_on or (t0 + 120)
    burden["v2c_insuff_baseline_s"], burden["baseline_s"] = cnt0(suff2, t0, base_end)
    burden["L_insuff_baseline_s"], _ = cnt0(suff, t0, base_end)
    burden["v2c_insuff_total_s"], burden["total_s"] = cnt0(suff2, t0, end_t + 1)
    burden["L_insuff_total_s"], _ = cnt0(suff, t0, end_t + 1)
    man = manipulation(d, meta, app, ticks, fault_on, (act_plan.get("fault_off") or [None])[0], loss_on,
                       (act_plan.get("block_off") or [None])[0], cond_name, probes, D)
    notif = notifications(d, P, fault_on, fault_off, t_rec, cond_name, deg)
    contract = CONTRACT[cond_name]
    hl = sum(r.get("series", {}).get("hidden_lossy", 0) for r in (man.get("reset_scan") or []))
    if hl:
        contract = f"outside (H-reset_W: {hl} hidden lossy series observed at a restart)"
    return {"id": meta["id"], "app": app, "cond": cond_name, "contract": contract,
            "status": meta.get("status"), "block": meta.get("block"), "pair": meta.get("pair"),
            "faulty": meta.get("faulty"), "t0": t0, "fault_on": fault_on, "fault_off": fault_off, "loss_on": loss_on,
            "loss_off": loss_off, "t_rec": t_rec, "t_evid": t_evid, "n_ticks": len(ticks), "sli_L_ms": L,
            "boutique_base_p99_ms": base_p99, "kff_validation": val, "rules": rows, "burden": burden,
            "manip": man, "notifications": notif, "late_max_s": max([a.get("late_s", 0) for a in meta.get("actions", [])] or [0])}


def rule_outcome(short, s, ticks, D, D20, i_win, loss_on, loss_off, fault_on, fault_off, t_rec, t_evid, end_t, cond,
                 fault_active):
    n = len(ticks)
    fired = any(x == "F" for x in s[i_win:])
    i_loss = first_after(ticks, loss_on) if loss_on else None
    at_risk = (i_loss is not None and i_loss >= 2 and s[i_loss - 1] == "F" and s[i_loss - 2] == "F")
    if cond in ("B", "R2", "V", "D"):
        i_ff = next((i for i in range(i_win, n) if s[i] == "F"), None)
        at_risk = i_ff is not None and (fault_off is None or ticks[i_ff] < fault_off)
    rel = []
    for k in range(max(1, i_win), n):
        if s[k - 1] == "F" and s[k] != "F":
            d3 = [D[j] if j < n else None for j in (k, k + 1, k + 2)]
            if all(x is True for x in d3):
                cls = "false"
            elif all(x is False for x in d3):
                cls = "correct"
            else:
                cls = "indeterminate"
            fa = fault_active(ticks[k])
            refire = next((ticks[j] for j in range(k + 1, n) if s[j] == "F"), None)
            heal = next((ticks[j] for j in range(k, n) if D[j] is False), None)
            dur = (min(x for x in (refire, heal, end_t) if x is not None) - ticks[k])
            fault_dur = None
            if fa:
                fault_dur = min(x for x in (refire, fault_off, end_t) if x is not None) - ticks[k]
            rel.append({"t": ticks[k], "cls": cls, "cls20": ("false" if all(D20[j] is True for j in (k, k + 1, k + 2) if j < n)
                                                             and k + 2 < n else "other"),
                        "fault_active": fa, "during_loss": bool(loss_on and loss_on <= ticks[k] < (loss_off or 9e18)),
                        "before_evidence": bool(t_evid and ticks[k] < t_evid), "false_dur_s": round(dur, 1),
                        "fault_dur_s": fault_dur})
    lo = loss_on or fault_on or 0
    rel_eval = [r for r in rel if r["t"] >= lo] if cond in LOSS_CONDS else rel
    if not at_risk:
        FR = None
    elif any(r["cls"] == "false" for r in rel_eval):
        FR = 1
    elif any(r["cls"] == "indeterminate" for r in rel_eval):
        FR = None
    else:
        FR = 0
    # ground-truth (injection) version: any release while the fault is active and pods serve
    FRgt = (1 if any(r["fault_active"] is True for r in rel_eval) else 0) if at_risk else None
    unsupported = [r for r in rel if r["before_evidence"] and not r["fault_active"]]
    # final release after true recovery
    final = None
    if t_rec is not None:
        i_rec = first_after(ticks, t_rec)
        last_f = max([i for i in range(n) if s[i] == "F"], default=None)
        if last_f is None or last_f < i_rec:
            final = 0.0 if (last_f is None or not fired) else -1.0      # -1: already released before recovery
        elif last_f + 1 < n:
            final = ticks[last_f + 1] - t_rec
    stuck = None
    if t_rec is not None and fired:
        if final is not None and final >= 0:
            stuck = final > STUCK_T
        elif final is None:
            stuck = True if end_t - t_rec >= STUCK_T else None
        else:
            stuck = False
    false_firing = None
    if cond == "C":
        false_firing = fired
    return {"fired": fired, "at_risk": at_risk, "FR": FR, "FR_gt": FRgt, "n_release": len(rel),
            "releases": rel, "n_false": sum(1 for r in rel_eval if r["cls"] == "false"),
            "false_dur_total_s": sum(r["false_dur_s"] for r in rel_eval if r["cls"] == "false"),
            "fault_dur_total_s": sum((r["fault_dur_s"] or 0) for r in rel_eval if r["fault_active"]),
            "unsupported_lucky": len(unsupported), "release_delay_s": final, "stuck": stuck,
            "false_firing": false_firing,
            "release_minus_evidence_s": (final + (t_rec - t_evid)) if (final is not None and final >= 0 and t_evid
                                                                       and t_rec) else None}


def manipulation(d, meta, app, ticks, fault_on, fault_off, loss_on, loss_off, cond, probes, D):
    m = {}
    F = meta.get("faulty", [])
    try:
        up = matrix(jload(os.path.join(d, "prom_up.json")))
        if loss_on and cond not in ("D",):
            # scrape samples carry the scrape START time; a scrape started < 5 s (timeout) before the unblock can
            # still succeed through a retransmitted SYN, hence the 7 s margin before the loss-off action
            a, b = loss_on + 10, (loss_off or loss_on + 600) - 7
            if cond == "Ap":
                present = [s for s in up if s["metric"].get("pod") in F and s["metric"].get("job") == "istio-pods-by-annotation"
                           and any(a <= float(t) <= b for t, v in s["values"])]
                m["loss_ok"] = len(present) == 0
            else:
                vals = [float(v) for s in up if s["metric"].get("pod") in F and s["metric"].get("job") == "istio-pods-by-annotation"
                        for t, v in s["values"] if a <= float(t) <= b]
                m["loss_ok"] = bool(vals) and max(vals) == 0
    except Exception as e:
        m["loss_err"] = repr(e)
    try:
        sr = matrix(jload(os.path.join(d, "shared_dstar_rate_by_pod.json")))
        if loss_on and cond != "D":
            a, b = loss_on + 30, (loss_off or loss_on + 600) - 5
            rates = {s["metric"].get("pod"): [float(v) for t, v in s["values"] if a <= float(t) <= b] for s in sr}
            m["serving_ok"] = all(rates.get(p) and min(rates[p]) > 0 for p in F)
        sp = matrix(jload(os.path.join(d, "shared_dstar_p99_by_pod.json")))
        if fault_on:
            a, b = fault_on + 60, (loss_on or fault_off or fault_on + 600)
            vals = {s["metric"].get("pod"): [float(v) for t, v in s["values"] if a <= float(t) <= b and v != "NaN"] for s in sp}
            m["fault_ok"] = all(vals.get(p) and statistics.median(vals[p]) > 150 for p in F)
    except Exception as e:
        m["shared_err"] = repr(e)
    try:
        eps = [json.loads(x) for x in open(os.path.join(d, "eps.jsonl"))]
        if loss_on and cond != "D":
            samp = [e for e in eps if loss_on + 30 <= e["t"] <= (loss_off or loss_on + 600)]
            m["ready_in_eps_ok"] = bool(samp) and all(e["eps"].get(p) is True for e in samp for p in F)
        if cond == "D":
            samp = [e for e in eps if loss_on + 90 <= e["t"] <= (fault_off or loss_on + 600)]
            m["d_notready_ok"] = bool(samp) and all(e["eps"].get(p) is False for e in samp for p in F)
    except Exception as e:
        m["eps_err"] = repr(e)
    if fault_on:
        a, b = first_after(ticks, fault_on + 120), first_after(ticks, loss_on or fault_off or fault_on + 600)
        seg = [x for x in D[a:b] if x is not None]
        m["sli_degraded_share_prefault_window"] = (sum(seg) / len(seg)) if seg else None
    # V: did every sidecar restart coincide with a failed scrape (up = 0) or a scrape gap (> 12 s)? (H note, 6.4)
    rs = [x for x in meta.get("actions", []) if x["ev"][1] == "restart"]
    if rs:
        try:
            up = matrix(jload(os.path.join(d, "prom_up.json")))
            out = []
            for x in rs:
                res = x.get("res", {})
                t_req = res.get("t_request") or x["t_conf"]
                pod = F[int(str(x["ev"][2])[1])] if F else None
                vals = sorted((float(t), float(v)) for s in up if s["metric"].get("pod") == pod
                              and s["metric"].get("job") == "istio-pods-by-annotation"
                              for t, v in s["values"] if t_req - 10 <= float(t) <= t_req + 90)
                zero = any(v == 0 for t, v in vals)
                gap = max((b2[0] - a2[0] for a2, b2 in zip(vals, vals[1:])), default=None)
                out.append({"pod": pod, "up_zero": zero, "max_gap_s": gap, "failed_scrape": zero or (gap or 0) > 12})
            m["restarts"] = out
        except Exception as e:
            m["restart_err"] = repr(e)
        try:
            m["reset_scan"] = reset_scan(d, rs, F)
        except Exception as e:
            m["reset_scan_err"] = repr(e)
    mins = defaultdict(int)
    for ts, c, t in probes:
        mins[ts // 60] += 1
    span = range(int(meta["t0"]) // 60, int(ticks[-1]) // 60)
    m["prober_min_coverage"] = (sum(1 for x in span if mins.get(x, 0) >= 10) / max(1, len(span)))
    try:
        rg = series_by_name(jload(os.path.join(d, "prom_rule_group.json")))
        miss = [float(v) for s in rg.get("prometheus_rule_group_iterations_missed_total", []) for t, v in s["values"]]
        m["missed_iterations"] = (max(miss) - min(miss)) if miss else None
    except Exception as e:
        m["rg_err"] = repr(e)
    return m


def reset_scan(d, rs, F):
    """Observational H (section 6.4): for every planned sidecar restart, locate the pod-level counter reset (the first
    scrape after the restart request where the pod's summed +Inf count decreased) and classify every bucket series of
    that pod at that scrape pair: visible (value decreased), hidden_lossy (previous value > 0 and the new value is not
    lower: the restart is invisible in this series and increments are lost to rate()), benign (previous value 0)."""
    res = matrix(jload(os.path.join(d, "prom_dest_buckets.json.gz")))
    out = []
    for x in rs:
        r = x.get("res", {})
        t_req = r.get("t_request") or x["t_conf"]
        pod = F[int(str(x["ev"][2])[1])] if F else None
        ser = [s for s in res if s["metric"].get("pod") == pod]
        tot = defaultdict(float)
        for s in ser:
            if s["metric"].get("le") == "+Inf":
                for t, v in s["values"]:
                    tot[float(t)] += float(v)
        ts = sorted(t for t in tot if t_req - 30 <= t <= t_req + 240)
        pair = next(((a, b) for a, b in zip(ts, ts[1:]) if b >= t_req - 5 and tot[b] < tot[a]), None)
        rec = {"pod": pod, "pod_level_reset_visible": pair is not None}
        if pair:
            a, b = pair
            cls = defaultdict(int)
            for s in ser:
                vals = {float(t): float(v) for t, v in s["values"]}
                if a in vals and b in vals:
                    va, vb = vals[a], vals[b]
                    cls["visible" if vb < va else ("benign" if va == 0 else "hidden_lossy")] += 1
                elif a in vals:
                    cls["vanished"] += 1
                elif b in vals:
                    cls["new"] += 1
            rec.update(pair_s=round(b - a, 1), series=dict(cls),
                       hidden_lossy_le=sorted({s["metric"].get("le") for s in ser
                                               if (lambda v: a in v and b in v and v[a] > 0 and v[b] >= v[a])(
                                                   {float(t): float(u) for t, u in s["values"]})}, key=lambda z: float(z)))
        out.append(rec)
    return out


def notifications(d, P, fault_on, fault_off, t_rec, cond, deg):
    p = os.path.join(d, "notifications.jsonl")
    out = defaultdict(list)
    if not os.path.exists(p):
        return {}
    for ln in open(p, encoding="utf-8"):
        try:
            x = json.loads(ln)
        except Exception:
            continue
        for al in x["body"].get("alerts", []):
            an = al["labels"].get("alertname", "")
            if an.startswith(P + "_"):
                out[an[len(P) + 1:]].append((x["recv"], al["status"]))
    res = {}
    for an, seq in out.items():
        seq.sort()
        closures = []
        state = None
        for i, (t, s) in enumerate(seq):
            if s == "resolved" and state == "firing":
                nxt = next((u for u, s2 in seq[i + 1:] if s2 == "firing"), None)
                fa = bool(fault_on and fault_on <= t < (fault_off or 9e18))
                dg = deg(t)
                end = min(x for x in (nxt, fault_off if fa else None) if x is not None) if (nxt or fa) else None
                closures.append({"t": t, "fault_active": fa, "sli_degraded": dg,
                                 "closed_while_fault_s": round(end - t, 1) if (fa and end) else None})
            state = s
        res[an] = {"n": len(seq), "closures": closures}
    return res


# ------------------------------------------------------------------ statistics
def cp(k, n, a=0.05):
    """Clopper-Pearson exact interval."""
    if n == 0:
        return (None, None)
    from math import comb

    def cdf(x, p):
        return sum(comb(n, i) * p ** i * (1 - p) ** (n - i) for i in range(0, x + 1))

    def solve(f, lo=0.0, hi=1.0):
        for _ in range(100):
            mid = (lo + hi) / 2
            if f(mid):
                hi = mid
            else:
                lo = mid
        return (lo + hi) / 2
    lower = 0.0 if k == 0 else solve(lambda p: 1 - cdf(k - 1, p) >= a / 2)
    upper = 1.0 if k == n else solve(lambda p: cdf(k, p) <= a / 2)
    return (round(lower, 4), round(upper, 4))


def one_sided_upper(k, n, a=0.05):
    if n == 0:
        return None
    if k == 0:
        return round(1 - a ** (1 / n), 4)
    from math import comb
    lo, hi = 0.0, 1.0
    for _ in range(100):
        mid = (lo + hi) / 2
        if sum(comb(n, i) * mid ** i * (1 - mid) ** (n - i) for i in range(k + 1)) <= a:
            hi = mid
        else:
            lo = mid
    return round(hi, 4)


def mcnemar_exact(b, c):
    """Two-sided exact McNemar p (binomial on discordant pairs, p=0.5)."""
    from math import comb
    n = b + c
    if n == 0:
        return 1.0
    k = min(b, c)
    p = 2 * sum(comb(n, i) for i in range(0, k + 1)) / 2 ** n
    return min(1.0, p)


def holm(ps):
    order = sorted(range(len(ps)), key=lambda i: ps[i])
    adj, prev = [None] * len(ps), 0
    for r, i in enumerate(order):
        v = min(1.0, (len(ps) - r) * ps[i])
        prev = max(prev, v)
        adj[i] = prev
    return adj


# ------------------------------------------------------------------ main
def quarantine(t):
    q = []
    if t.get("error"):
        q.append("no_data" if t.get("status") in (None, "ok", "settle_timeout") else "status_" + str(t["status"]))
        return q
    if t["status"] not in ("ok", "settle_timeout"):   # a settle timeout is censoring (section 6.2), not a quarantine
        q.append("status_" + str(t["status"]))
    if t["late_max_s"] > 60:
        q.append("late_action")
    m = t["manip"]
    if t["cond"] in LOSS_CONDS and t["cond"] != "D" and m.get("loss_ok") is False:
        q.append("loss_not_achieved")
    if t["cond"] not in ("C",) and m.get("fault_ok") is False:
        q.append("fault_not_achieved")
    if t["cond"] in LOSS_CONDS and t["cond"] not in ("C", "D") and m.get("serving_ok") is False:
        q.append("faulty_not_serving")
    if t["cond"] == "D" and m.get("d_notready_ok") is False:
        q.append("D_not_ready_not_achieved")
    if (m.get("missed_iterations") or 0) > 0 and t["cond"] != "S":
        q.append("missed_rule_iterations")
    if m.get("prober_min_coverage", 1) < 0.8:
        q.append("prober_gaps")
    return q


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("dirs", nargs="+")
    ap.add_argument("--out", required=True)
    ap.add_argument("--dev", action="store_true")
    ap.add_argument("--kff-star", type=int, default=None,
                    help="kff* in seconds (default: read from C8_FREEZE.json next to this script's parent)")
    a = ap.parse_args()
    kstar = a.kff_star
    if kstar is None:
        fz = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "C8_FREEZE.json")
        if os.path.exists(fz):
            kstar = json.load(open(fz))["kff_star_s"]
    os.makedirs(a.out, exist_ok=True)
    trials = []
    for rd in a.dirs:
        app = "boutique" if "boutique" in rd or rd.rstrip("/\\").endswith("_ob") or "-ob" in rd else "sock-shop"
        tdirs = sorted(os.path.join(rd, "trials", x) for x in os.listdir(os.path.join(rd, "trials")))
        for d in tdirs:
            if not os.path.exists(os.path.join(d, "meta.json")) or not os.path.exists(os.path.join(d, "prom_records.json")):
                continue
            try:
                t = analyze_trial(d, app)
            except Exception as e:
                t = {"id": os.path.basename(d), "app": app, "error": repr(e)}
                try:
                    mt = jload(os.path.join(d, "meta.json"))
                    t.update(status=mt.get("status"), cond=mt.get("cond"), app=mt.get("app", app),
                             abort=mt.get("abort"))
                except Exception:
                    pass
            t.setdefault("app", app)
            t["quarantine"] = quarantine(t)
            trials.append(t)
    with open(os.path.join(a.out, "trials.json"), "w") as f:
        json.dump(trials, f, indent=1, default=str)
    summarize(trials, a.out, a.dev, kstar)


def summarize(trials, out, dev, kstar=None):
    valid = [t for t in trials if not t.get("error") and not t["quarantine"]]
    rules = [s for s, _ in RULES] + [f"kff{k}s_sim" for k in KFF_GRID] + ["U_plain_Savail", "U_plain_Scov", "U_plain_Sabsent"]
    lines = ["# v2c live: tables" + (" (DEV DATA, NON-CONFIRMATORY)" if dev else ""), ""]
    lines.append("| trial | cond | status | quarantine | kff sim mismatches (0/300) |")
    lines.append("|---|---|---|---|---|")
    for t in trials:
        kv = t.get("kff_validation", {})
        lines.append(f"| {t['id']} | {t.get('cond')} | {t.get('status')} | {','.join(t['quarantine']) or '-'} | "
                     f"{kv.get('kff0_vs_plain_mismatch')}/{kv.get('kff300_vs_kff5m_mismatch')} |")
    summary = {"n_trials": len(trials), "n_valid": len(valid), "by": {}}
    for app in ("sock-shop", "boutique"):
        conds = sorted({t["cond"] for t in valid if t["app"] == app})
        for c in conds:
            ts = [t for t in valid if t["app"] == app and t["cond"] == c]
            lines += ["", f"## {app} / {c} (n = {len(ts)}; contract: {CONTRACT[c]})", "",
                      "| rule | at risk | FR (SLI) | 95% CP | FR excl. carry-over | FR (inj. truth) | false-release s (sum) | release delay s median [max] | stuck (>10 min) | C: false firing | carry-over |",
                      "|---|---|---|---|---|---|---|---|---|---|---|"]
            for r in rules:
                rr = [t["rules"][r] for t in ts if r in t["rules"]]
                ev = [x["FR"] for x in rr if x["FR"] is not None]
                ev_nc = [x["FR"] for x in rr if x["FR"] is not None and not x.get("carry_over")]
                gt = [x["FR_gt"] for x in rr if x["FR_gt"] is not None]
                dl = [x["release_delay_s"] for x in rr if x["release_delay_s"] is not None and x["release_delay_s"] >= 0]
                st = [x["stuck"] for x in rr if x["stuck"] is not None]
                ff = [x["false_firing"] for x in rr if x["false_firing"] is not None]
                n_co = sum(1 for x in rr if x.get("carry_over"))
                ci = cp(sum(ev), len(ev))
                summary["by"].setdefault(app, {}).setdefault(c, {})[r] = {
                    "n": len(rr), "at_risk": sum(1 for x in rr if x["at_risk"]), "FR_k": sum(ev), "FR_n": len(ev),
                    "FR_cp95": ci, "FR_k_excl_carry_over": sum(ev_nc), "FR_n_excl_carry_over": len(ev_nc),
                    "carry_over": n_co, "FRgt_k": sum(gt), "FRgt_n": len(gt),
                    "false_s": sum(x["false_dur_total_s"] for x in rr),
                    "delay_median": statistics.median(dl) if dl else None, "delay_max": max(dl) if dl else None,
                    "delays": dl, "stuck_k": sum(st), "stuck_n": len(st), "false_firing_k": sum(ff), "ff_n": len(ff),
                    "already_released_before_recovery": sum(1 for x in rr if x["release_delay_s"] == -1.0)}
                fmt = (lambda v: f"{v:.0f}" if isinstance(v, (int, float)) else v)
                lines.append(f"| {r} | {sum(1 for x in rr if x['at_risk'])}/{len(rr)} | {sum(ev)}/{len(ev)} | {ci} | "
                             f"{sum(ev_nc)}/{len(ev_nc)} | "
                             f"{sum(gt)}/{len(gt)} | {sum(x['false_dur_total_s'] for x in rr):.0f} | "
                             f"{fmt(statistics.median(dl)) if dl else '-'} [{fmt(max(dl)) if dl else '-'}] | "
                             f"{sum(st)}/{len(st)} | {sum(ff)}/{len(ff)} | {n_co} |")
            bu = defaultdict(list)
            for t in ts:
                for k, v in t["burden"].items():
                    bu[k].append(v)
            lines.append("")
            lines.append("Unknown/insufficient burden (s, median over trials): " +
                         ", ".join(f"{k}={statistics.median(v):.0f}" for k, v in sorted(bu.items())))
    # paired tests: v2c latch vs each comparator on within-contract loss trials, per app (A + A')
    # Primary: pairs where neither rule carried a firing state over from an earlier trial (section 8.3); the version
    # with every evaluable pair is reported as a sensitivity analysis.
    tests = []
    comparators = ["plain", "H2gate", "kff5m", "src", "L_latch", "L_hold", "B_availhold", "B_cstar", "B_lot1h"]
    if kstar is not None:
        comparators.append(f"kff{kstar}s_sim")
    comparators.append("v2c_hold")
    for variant in ("primary", "all_pairs"):
        for app in ("sock-shop", "boutique", "both"):
            ts = [t for t in valid if (app == "both" or t["app"] == app) and t["cond"] in ("A", "Ap")]
            fam = []
            for cmpn in comparators:
                pairs, n_co = [], 0
                for t in ts:
                    x, y = t["rules"]["v2c_latch"], t["rules"][cmpn]
                    if x["FR"] is None or y["FR"] is None:
                        continue
                    if variant == "primary" and (x.get("carry_over") or y.get("carry_over")):
                        n_co += 1
                        continue
                    pairs.append((x["FR"], y["FR"]))
                b = sum(1 for x, y in pairs if x == 0 and y == 1)
                c = sum(1 for x, y in pairs if x == 1 and y == 0)
                fam.append({"variant": variant, "app": app, "comparator": cmpn, "n_pairs": len(pairs),
                            "excluded_carry_over": n_co, "b_cmp_only": b, "c_v2c_only": c,
                            "v2c_FR": sum(x for x, _ in pairs), "cmp_FR": sum(y for _, y in pairs),
                            "p_exact": mcnemar_exact(b, c)})
            adj = holm([f["p_exact"] for f in fam])
            for f, h in zip(fam, adj):
                f["p_holm"] = h
            tests += fam
    summary["mcnemar_A_Ap"] = tests
    summary["kff_star_s"] = kstar
    lines += ["", f"## Paired exact McNemar, v2c latch vs comparator, A + A' (Holm within app and variant; kff* = {kstar} s)",
              "", "| variant | app | comparator | pairs (excl. carry-over) | v2c FR | comparator FR | comparator-only FR | v2c-only FR | p exact | p Holm |",
              "|---|---|---|---|---|---|---|---|---|---|"]
    for f in tests:
        lines.append(f"| {f['variant']} | {f['app']} | {f['comparator']} | {f['n_pairs']} ({f['excluded_carry_over']}) | "
                     f"{f['v2c_FR']} | {f['cmp_FR']} | {f['b_cmp_only']} | {f['c_v2c_only']} | "
                     f"{f['p_exact']:.4g} | {f['p_holm']:.4g} |")
    # v2c safety across within-contract / outside-contract trials
    for lab, pred in (("within", lambda c: c.startswith("within")),
                      ("outside", lambda c: c.startswith("outside"))):
        for app in ("sock-shop", "boutique", "both"):
            ts = [t for t in valid if (app == "both" or t["app"] == app) and pred(t["contract"])]
            for r in [s for s, _ in RULES] + ([f"kff{kstar}s_sim"] if kstar is not None else []):
                rr = [t["rules"][r] for t in ts if not t["rules"][r].get("carry_over")]
                ev = [x["FR"] for x in rr if x["FR"] is not None]
                gt = [x["FR_gt"] for x in rr if x["FR_gt"] is not None]
                summary.setdefault("safety", {}).setdefault(lab, {}).setdefault(app, {})[r] = {
                    "FR_k": sum(ev), "FR_n": len(ev), "cp95": cp(sum(ev), len(ev)),
                    "one_sided_upper95": one_sided_upper(sum(ev), len(ev)), "FRgt_k": sum(gt), "FRgt_n": len(gt),
                    "excluded_carry_over": sum(1 for t in ts if t["rules"][r].get("carry_over"))}
    lines += ["", "## Safety summary (at-risk, evaluable trials; carry-over trials of a rule excluded for that rule)", "",
              "| contract | app | rule | FR | CP95 | one-sided upper 95% | FR (inj. truth) | excl. carry-over |",
              "|---|---|---|---|---|---|---|---|"]
    for lab, x in summary.get("safety", {}).items():
        for app, y in x.items():
            for r, z in y.items():
                lines.append(f"| {lab} | {app} | {r} | {z['FR_k']}/{z['FR_n']} | {z['cp95']} | {z['one_sided_upper95']} | "
                             f"{z['FRgt_k']}/{z['FRgt_n']} | {z['excluded_carry_over']} |")
    # frontier (section 8.4): safety on within-contract loss trials vs liveness on every within-contract trial with a
    # true-recovery time; carry-over trials of a rule excluded for that rule
    lines += ["", "## Safety/liveness frontier (within-contract trials; carry-over excluded per rule)", "",
              "| app | rule | FR loss trials | FR (inj. truth) | release delay s median [p90, max] | stuck / n | "
              "already released before recovery |", "|---|---|---|---|---|---|---|"]
    for app in ("sock-shop", "boutique", "both"):
        ts = [t for t in valid if (app == "both" or t["app"] == app) and t["contract"].startswith("within")]
        for r in rules:
            rr = [(t, t["rules"][r]) for t in ts if r in t["rules"] and not t["rules"][r].get("carry_over")]
            ev = [x["FR"] for t, x in rr if t["cond"] in LOSS_CONDS and x["FR"] is not None]
            gt = [x["FR_gt"] for t, x in rr if t["cond"] in LOSS_CONDS and x["FR_gt"] is not None]
            dl = sorted(x["release_delay_s"] for t, x in rr if x["release_delay_s"] is not None and x["release_delay_s"] >= 0)
            st = [x["stuck"] for t, x in rr if x["stuck"] is not None]
            pre = sum(1 for t, x in rr if x["release_delay_s"] == -1.0)
            p90 = dl[min(len(dl) - 1, int(math.ceil(0.9 * len(dl))) - 1)] if dl else None
            summary.setdefault("frontier", {}).setdefault(app, {})[r] = {
                "FR_k": sum(ev), "FR_n": len(ev), "FRgt_k": sum(gt), "FRgt_n": len(gt),
                "delay_median": statistics.median(dl) if dl else None, "delay_p90": p90,
                "delay_max": dl[-1] if dl else None, "stuck_k": sum(st), "stuck_n": len(st), "released_before_rec": pre}
            lines.append(f"| {app} | {r} | {sum(ev)}/{len(ev)} | {sum(gt)}/{len(gt)} | "
                         f"{(f'{statistics.median(dl):.0f} [{p90:.0f}, {dl[-1]:.0f}]') if dl else '-'} | "
                         f"{sum(st)}/{len(st)} | {pre} |")
    with open(os.path.join(out, "summary.json"), "w") as f:
        json.dump(summary, f, indent=1, default=str)
    with open(os.path.join(out, "TABLES.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    with open(os.path.join(out, "rules_by_trial.csv"), "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["trial", "app", "cond", "contract", "quarantine", "rule", "fired", "at_risk", "FR", "FR_gt",
                    "n_false", "false_s", "fault_s", "release_delay_s", "stuck", "unsupported_lucky", "false_firing",
                    "carry_over"])
        for t in trials:
            if t.get("error"):
                continue
            for r, x in t["rules"].items():
                w.writerow([t["id"], t["app"], t["cond"], t["contract"], ";".join(t["quarantine"]), r, x["fired"],
                            x["at_risk"], x["FR"], x["FR_gt"], x["n_false"], x["false_dur_total_s"],
                            x["fault_dur_total_s"], x["release_delay_s"], x["stuck"], x["unsupported_lucky"],
                            x["false_firing"], x.get("carry_over")])
    print("\n".join(lines[:80]))


if __name__ == "__main__":
    main()
