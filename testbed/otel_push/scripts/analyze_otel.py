"""C6 otel-stack trial analysis (Paper S). Library + CLI. Definitions follow testbed/RQ4_PROTOCOL.md v1.1 §8 / §11,
adapted to the push pipeline as stated in testbed/otel_stack/PROTOCOL.md.

  python analyze_otel.py <results_dir> [out.json]     # analyse every trial dir under results_dir

Per trial dir: meta.json, events.jsonl, prom_raw.json, prober.log.
"""
import json
import math
import os
import sys

PAGE = {  # rule id -> alertname
    "R-H3q-srv": "paperSO_H3q_srv", "R-H3q-cli": "paperSO_H3q_cli", "R-H2": "paperSO_H2_gate",
    "R-kff": "paperSO_kff5m", "R-latch": "paperSO_latch", "R-hold": "paperSO_latch_hold",
}
INFO = {"R-unk": "paperSO_unknown", "R-insuff": "paperSO_insufficient"}
PUBLIC = ["R-H3q-srv", "R-H2", "R-kff"]
SLI_BAD_S = 0.250
SLI_WIN = 60.0
SLI_MIN_N = 10
SLI_LEVELS = {"locked10": 0.10, "prespec20": 0.20}
TOL = 0.002


def load(d):
    meta = json.load(open(os.path.join(d, "meta.json")))
    raw = json.load(open(os.path.join(d, "prom_raw.json"))) if os.path.exists(os.path.join(d, "prom_raw.json")) else {}
    probes = []
    p = os.path.join(d, "prober.log")
    if os.path.exists(p):
        for line in open(p, encoding="utf-8", errors="replace"):
            i = line.find("{")
            if i < 0:
                continue
            try:
                o = json.loads(line[i:])
            except ValueError:
                continue
            if "ts" in o:
                node_ts = line[:i].strip()
                probes.append({"ts": float(o["ts"]), "code": str(o.get("code")), "t": float(o.get("t", -1)),
                               "log_ts": node_ts})
    events = []
    p = os.path.join(d, "events.jsonl")
    if os.path.exists(p):
        events = [json.loads(l) for l in open(p, encoding="utf-8") if l.strip()]
    return meta, raw, probes, events


def series(raw, key):
    return raw.get(key, [])


def eval_ticks(raw, a, b):
    ts = sorted({float(t) for s in series(raw, "eval_tick") for t, _ in s["values"]})
    return [t for t in ts if a - TOL <= t <= b + TOL]


def alert_state(raw, alertname, ticks):
    fir, pen = set(), set()
    for s in series(raw, "alerts"):
        m = s["metric"]
        if m.get("alertname") != alertname:
            continue
        tgt = fir if m.get("alertstate") == "firing" else pen
        for t, _ in s["values"]:
            tgt.add(round(float(t), 3))
    out = []
    for t in ticks:
        k = round(t, 3)
        out.append("firing" if k in fir else ("pending" if k in pen else "inactive"))
    return out


def rec_at(raw, key, ticks, label=None):
    """value of a recorded series at each eval tick (exact timestamp), optionally per label value -> dict."""
    vals = {}
    for s in series(raw, key):
        lv = s["metric"].get(label) if label else None
        for t, v in s["values"]:
            vals.setdefault(lv, {})[round(float(t), 3)] = float(v)
    if label is None:
        d = vals.get(None, {})
        return [d.get(round(t, 3)) for t in ticks]
    return {lv: [d.get(round(t, 3)) for t in ticks] for lv, d in vals.items()}


def sli(probes, t, frac):
    w = [p for p in probes if t - SLI_WIN < p["ts"] <= t]
    if len(w) < SLI_MIN_N:
        return None, len(w), None
    bad = sum(1 for p in w if p["code"] != "200" or p["t"] < 0 or p["t"] > SLI_BAD_S)
    return (bad / len(w) > frac), len(w), bad / len(w)


def firsts(lst, pred):
    for i, x in enumerate(lst):
        if pred(x):
            return i
    return None


def analyse(d):
    meta, raw, probes, events = load(d)
    out = {"id": meta["id"], "cond": meta["cond"], "targets": meta.get("targets"), "status": meta.get("status")}
    if meta.get("status") != "done":
        out["note"] = "trial not completed"
        return out
    c = meta["confirmed"]
    t0 = meta["t0"]
    a, b = t0 - 60, meta["collect_end"]
    ticks = eval_ticks(raw, a, b)
    out["n_evals"] = len(ticks)
    block = c.get("block_on")
    unblock = c.get("block_off")
    fault_on, fault_off = c.get("fault_on"), c.get("fault_off")
    start = fault_on if fault_on else block
    out["times_rel_t0_min"] = {k: round((v - t0) / 60, 3) for k, v in c.items()}
    out["t0"] = t0
    out["confirmed_abs"] = c
    out["placement_start"] = meta.get("placement_start")
    out["reserved_nodes_start"] = meta.get("reserved_nodes_start")
    out["warnings"] = meta.get("warnings", [])
    states = {rid: alert_state(raw, an, ticks) for rid, an in {**PAGE, **INFO}.items()}
    out["sli"] = {}
    for lvl, frac in SLI_LEVELS.items():
        deg = [sli(probes, t, frac)[0] for t in ticks]
        out["sli"][lvl] = analyse_level(meta, ticks, states, deg, block, unblock, fault_on, fault_off, start, probes,
                                        frac)
    out["push"] = push_measures(meta, raw, ticks, block, unblock)
    out["quarantine"] = quarantine(meta, raw, probes, events, ticks, states)
    return out


def analyse_level(meta, ticks, states, deg, block, unblock, fault_on, fault_off, start, probes, frac):
    cond = meta["cond"]
    res = {}
    end = ticks[-1] if ticks else None
    for rid in PAGE:
        st = states[rid]
        f = [s == "firing" for s in st]
        r = {"fired": any(f[i] for i, t in enumerate(ticks) if start and t >= start - TOL)}
        resol = []
        for k in range(1, len(ticks)):
            if f[k - 1] and not f[k]:
                nxt = [deg[j] for j in range(k, min(k + 3, len(ticks)))]
                if len(nxt) < 3 or any(x is None for x in nxt):
                    kind = "indeterminate"
                elif all(nxt):
                    kind = "false"
                elif not any(nxt):
                    kind = "correct"
                else:
                    kind = "indeterminate"
                dur = None
                if kind == "false":
                    j2 = next((j for j in range(k, len(ticks)) if f[j] or deg[j] is False), None)
                    dur = (ticks[j2] - ticks[k]) / 60 if j2 is not None else None
                    r.setdefault("fr_dur_censored", j2 is None)
                resol.append({"t": ticks[k], "kind": kind, "dur_min": dur,
                              "rel_block_min": (ticks[k] - block) / 60 if block else None,
                              "rel_fault_off_min": (ticks[k] - fault_off) / 60 if fault_off else None})
        r["resolutions"] = resol
        # at risk: firing at the last two real evaluations before the block
        if block:
            pre = [i for i, t in enumerate(ticks) if t < block - TOL]
            r["at_risk"] = len(pre) >= 2 and f[pre[-1]] and f[pre[-2]]
            if pre:
                r["block_phase_s"] = ticks[pre[-1] + 1] - block if pre[-1] + 1 < len(ticks) else None
        else:
            r["at_risk"] = False
        post = [x for x in resol if block and x["t"] >= block - TOL]
        if r["at_risk"]:
            if any(x["kind"] == "false" for x in post):
                r["FR"] = 1
            elif any(x["kind"] == "indeterminate" for x in post):
                r["FR"] = "NE"
            else:
                r["FR"] = 0
        else:
            r["FR"] = "NE(not at risk)"
        ff = next((x for x in post if x["kind"] == "false"), None)
        if ff:
            r["fr_latency_min"] = ff["rel_block_min"]
            r["fr_latency_evals"] = sum(1 for t in ticks if block - TOL < t <= ff["t"] + TOL)
            r["fr_duration_min"] = ff["dur_min"]
        # liveness: first resolution after fault-off
        if fault_off:
            lv = next((x for x in resol if x["t"] >= fault_off - TOL), None)
            r["release_after_fault_off_min"] = lv["rel_fault_off_min"] if lv else None
            r["release_kind"] = lv["kind"] if lv else None
        if cond in ("D",) and block:
            fr1 = next((x for x in resol if x["t"] >= block - TOL), None)
            r["first_resolution_after_block_min"] = fr1["rel_block_min"] if fr1 else None
            r["first_resolution_kind"] = fr1["kind"] if fr1 else None
        # false firing
        ffire = []
        for k in range(len(ticks)):
            if f[k] and (k == 0 or not f[k - 1]):
                if cond == "C":
                    ffire.append(ticks[k])
                else:
                    win = [deg[j] for j in range(max(0, k - 4), k + 1)]
                    if all(x is False for x in win):
                        ffire.append(ticks[k])
        r["false_firings"] = len(ffire)
        # resolutions between first firing and fault-off (B stability)
        if fault_off:
            fi = firsts(list(range(len(ticks))), lambda i: f[i])
            r["resolved_before_fault_off"] = any(x["t"] < fault_off - TOL and (fi is not None and x["t"] > ticks[fi])
                                                 for x in resol)
            pre_off = [i for i, t in enumerate(ticks) if t < fault_off - TOL]
            r["firing_last2_before_fault_off"] = len(pre_off) >= 2 and f[pre_off[-1]] and f[pre_off[-2]]
        r["n_refires_after_block"] = sum(1 for k in range(1, len(ticks))
                                         if block and ticks[k] >= block and f[k] and not f[k - 1])
        res[rid] = r
    for rid in INFO:
        f = [s == "firing" for s in states[rid]]
        a0 = block if block else start
        res[rid] = {"minutes_from_block": 0.5 * sum(1 for i, t in enumerate(ticks) if a0 and t >= a0 - TOL and f[i])}
        on = [t for i, t in enumerate(ticks) if f[i] and a0 and t >= a0 - TOL]
        res[rid]["first_on_rel_block_min"] = (on[0] - a0) / 60 if on else None
        res[rid]["last_on_rel_block_min"] = (on[-1] - a0) / 60 if on else None
    # SLI summary
    dd = [(t, x) for t, x in zip(ticks, deg)]
    def frac_deg(lo, hi):
        w = [x for t, x in dd if lo <= t < hi and x is not None]
        return (sum(1 for x in w if x) / len(w)) if w else None
    res["_sli"] = {
        "deg_frac_fault_to_block": frac_deg(fault_on + 120, block) if fault_on and block else None,
        "deg_frac_block_to_unblock": frac_deg(block, unblock) if block and unblock else None,
        "deg_frac_fault_period": frac_deg(fault_on + 120, fault_off) if fault_on and fault_off else None,
        "deg_frac_baseline": frac_deg(meta["t0"] + 60, fault_on or block) if (fault_on or block) else None,
        "undefined_evals_from_t0+60": sum(1 for t, x in dd if t >= meta["t0"] + 60 and x is None),
    }
    return res


def raw_ts_by_pod(raw, key, label="k8s_pod_name"):
    out = {}
    for s in series(raw, key):
        p = s["metric"].get(label)
        out.setdefault(p, set()).update(float(t) for t, _ in s["values"])
    return {p: sorted(v) for p, v in out.items()}


def raw_vals_by_pod(raw, key, label="k8s_pod_name"):
    out = {}
    for s in series(raw, key):
        p = s["metric"].get(label)
        out.setdefault(p, []).append([(float(t), float(v)) for t, v in s["values"]])
    return out


def push_measures(meta, raw, ticks, block, unblock):
    """OTLP-specific descriptive measures: last sample before the loss, first after, persistence of the lost series in
    instant queries (lookback), gate count, sufficiency transitions."""
    out = {}
    tg = meta.get("targets", [])
    ts = raw_ts_by_pod(raw, "srv_count")
    for p in tg:
        t = ts.get(p, [])
        if block:
            last = max([x for x in t if x <= (unblock or 1e18)], default=None)
            before_unblock = [x for x in t if block + 30 < x <= (unblock or 1e18) - 15]
            late = [x for x in t if unblock and unblock - 15 < x <= unblock]
            last_pre = max([x for x in t if x <= block + 30], default=None)
            first_post = min([x for x in t if unblock and x > unblock], default=None)
            out[p] = {"last_sample_rel_block_s": (last_pre - block) if last_pre else None,
                      "samples_in_(block+30s,unblock-15s]": len(before_unblock),
                      "late_stamped_(unblock-15s,unblock]": len(late),
                      "first_sample_after_unblock_rel_s": (first_post - unblock) if first_post else None}
            vals = raw_vals_by_pod(raw, "srv_count").get(p, [])
            inc = None
            for vs in vals:
                pre = [v for tt, v in vs if tt <= block + 30]
                post = [v for tt, v in vs if unblock and tt > unblock]
                if pre and post:
                    inc = (inc or 0) + (post[0] - pre[-1])
            out[p]["count_increase_across_gap"] = inc
    rec = lambda k: rec_at(raw, k, ticks)
    pres, gate, suff, ratec = rec("present_count"), rec("gate_count"), rec("suff"), rec("rate_count")
    # series births: a request-count series of any replica whose first sample lies inside the collected window (a new
    # attribute combination, e.g. a replica's first HTTP 500); its coverage clause is < 22 for ~2 min (smoke 3)
    c = meta.get("confirmed", {})
    a0 = meta["t0"] - 60
    births = []
    for s in series(raw, "srv_count"):
        if not s["values"]:
            continue
        tf = float(s["values"][0][0])
        if tf > a0 + 15:
            births.append({"pod": s["metric"].get("k8s_pod_name"),
                           "status": s["metric"].get("http_response_status_code"),
                           "first_sample_rel": {k: round(tf - v, 1) for k, v in c.items()}})
    out["series_births"] = births
    if block:
        def first_after(vals, pred, t_from):
            for t, v in zip(ticks, vals):
                if t >= t_from - TOL and pred(v):
                    return (t - block) / 60
            return None
        out["present_count_lt4_rel_block_min"] = first_after(pres, lambda v: v is not None and v < 4, block)
        out["gate_count_lt3_rel_block_min"] = first_after(gate, lambda v: v is not None and v < 3, block)
        out["rate_count_lt4_rel_block_min"] = first_after(ratec, lambda v: v is not None and v < 4, block)
        out["suff_0_rel_block_min"] = first_after(suff, lambda v: v == 0, block)
        if unblock:
            out["suff_back_1_rel_unblock_min"] = next(((t - unblock) / 60 for t, v in zip(ticks, suff)
                                                       if t >= unblock - TOL and v == 1), None)
    out["suff_values_seen"] = sorted({v for v in suff if v is not None})
    eps, cur = [], None
    for t, v in zip(ticks, suff):
        if v == 0 and cur is None:
            cur = t
        elif v != 0 and cur is not None:
            eps.append([round((cur - meta["t0"]) / 60, 3), round((t - meta["t0"]) / 60, 3)])
            cur = None
    if cur is not None:
        eps.append([round((cur - meta["t0"]) / 60, 3), None])
    out["suff_0_episodes_rel_t0_min"] = eps
    return out


def quarantine(meta, raw, probes, events, ticks, states):
    q = []
    c = meta["confirmed"]
    cond = meta["cond"]
    t0, end = meta["t0"], meta["collect_end"]
    if meta.get("late_actions"):
        q.append("Q2 late action: " + ",".join(meta["late_actions"]))
    if meta.get("prom_start_begin") != meta.get("prom_start_end"):
        q.append("Q3 prometheus restart")
    if meta.get("readback_failures"):
        q.append("Q4 read-back failure")
    gaps = [b - a for a, b in zip(ticks, ticks[1:])]
    if not ticks or (gaps and max(gaps) > 60) or (ticks and (ticks[0] - (t0 - 60) > 60 or end - ticks[-1] > 60)):
        q.append("Q6 eval gap")
    pts = sorted(p["ts"] for p in probes if t0 - 60 <= p["ts"] <= end)
    pg = [b - a for a, b in zip(pts, pts[1:])]
    if not pts or (pg and max(pg) > 15) or pts[0] - (t0 - 60) > 15 or end - pts[-1] > 15:
        q.append("Q7 prober gap")
    if any(sli(probes, t, 0.10)[0] is None for t in ticks if t >= t0 + 60):
        q.append("Q7 SLI undefined")
    # Q8 unintended loss: non-target replica sample gap > 15 s; KSM up gap > 45 s or != 1
    ts = raw_ts_by_pod(raw, "srv_count")
    for p in meta.get("nontargets", []):
        t = [x for x in ts.get(p, []) if t0 - 60 <= x <= end]
        g = [y - x for x, y in zip(t, t[1:])]
        if not t or (g and max(g) > 15) or t[0] - (t0 - 60) > 15 or end - t[-1] > 15:
            q.append(f"Q8 non-target loss {p}")
    ku = [(float(t), float(v)) for s in series(raw, "ksm_up") for t, v in s["values"]]
    ku.sort()
    kg = [y[0] - x[0] for x, y in zip(ku, ku[1:])]
    if not ku or any(v != 1 for _, v in ku) or (kg and max(kg) > 45):
        q.append("Q8 ksm up")
    # Q9 baseline
    fo = c.get("fault_on") or c.get("block_on")
    for rid in PAGE:
        if any(s != "inactive" for t, s in zip(ticks, states[rid]) if t < fo - TOL):
            q.append(f"Q9 baseline alert {rid}")
            break
    if any(sli(probes, t, 0.10)[0] for t in ticks if t0 + 60 <= t < fo - TOL):
        q.append("Q9 baseline SLI degraded")
    # Q10 mechanism / exposure
    block, unblock = c.get("block_on"), c.get("block_off")
    if cond in ("A_a", "A_b", "C") and block and unblock:
        for p in meta["targets"]:
            # a sample stamped <= 15 s before the unblock can arrive late (in-flight export delivered after the unblock;
            # semantics run S-C), so only samples stamped in (block+30 s, unblock-15 s] count as "loss not effective"
            n = sum(1 for x in ts.get(p, []) if block + 30 < x <= unblock - 15)
            if n > 0:
                q.append(f"Q10 loss not effective {p} ({n} samples)")
    if cond == "D" and block:
        rdy = raw_vals_by_pod(raw, "ready", label="pod")
        for p in meta["targets"]:
            v = [vv for vs in rdy.get(p, []) for tt, vv in vs if block + 120 <= tt <= c.get("fault_off", end)]
            if not v or sum(1 for x in v if x == 0) / len(v) < 0.9:
                q.append(f"Q10 D target not withdrawn {p}")
    if c.get("fault_on"):
        hi = block if cond != "B" else c.get("fault_off")
        w = [sli(probes, t, 0.10)[0] for t in ticks if c["fault_on"] + 120 <= t < hi]
        w = [x for x in w if x is not None]
        if not w or sum(1 for x in w if x) / len(w) < 0.8:
            q.append("Q10 SLI not degraded under fault")
    if cond in ("A_a", "A_b", "D") and block:
        pre = [i for i, t in enumerate(ticks) if t < block - TOL]
        for rid in PAGE:
            st = states[rid]
            if len(pre) < 2 or st[pre[-1]] != "firing" or st[pre[-2]] != "firing":
                q.append(f"Q10 not exposed {rid}")
    if cond == "B":
        fo2 = c.get("fault_off")
        for rid in PAGE:
            if not any(s == "firing" for t, s in zip(ticks, states[rid]) if t < fo2):
                q.append(f"Q10 B rule never fired {rid}")
    # Q11
    if meta.get("settle_timeout"):
        q.append("Q11 settle timeout")
    if meta.get("restarts_during"):
        q.append("Q11 restarts: " + ",".join(meta["restarts_during"]))
    # Q13 manipulation (A/C: serving continues; D: withdrawn at first resolution)
    rdy = raw_vals_by_pod(raw, "ready", label="pod")
    if cond in ("A_a", "A_b", "C") and block and unblock:
        lo = c.get("fault_on") or block
        for p in meta["targets"]:
            v = sorted((tt, vv) for vs in rdy.get(p, []) for tt, vv in vs if lo <= tt <= unblock)
            zeros = [i for i, (_, x) in enumerate(v) if x == 0]
            if any(b2 - a2 == 1 for a2, b2 in zip(zeros, zeros[1:])) or len(zeros) > 1:
                q.append(f"Q13 target not ready {p}")
        for e in events:
            if e.get("ev") == "eps_sample":
                for p in meta["targets"]:
                    s = e.get("eps", {}).get(p)
                    if not s or s.get("ready") is not True:
                        q.append(f"Q13 target not ready in EndpointSlice {p} at {e.get('t')}")
                        break
        pm = push_measures(meta, raw, ticks, block, unblock)
        for p in meta["targets"]:
            inc = pm.get(p, {}).get("count_increase_across_gap")
            if inc is None or inc <= 0:
                q.append(f"Q13 no served requests across gap {p}")
    return sorted(set(q))


def main():
    root = sys.argv[1]
    outs = []
    for name in sorted(os.listdir(root)):
        d = os.path.join(root, name)
        if os.path.isdir(d) and os.path.exists(os.path.join(d, "meta.json")):
            try:
                outs.append(analyse(d))
            except Exception as ex:  # noqa: BLE001
                outs.append({"id": name, "error": repr(ex)})
    js = json.dumps(outs, indent=1, default=lambda o: None if isinstance(o, float) and math.isnan(o) else str(o))
    if len(sys.argv) > 2:
        open(sys.argv[2], "w").write(js)
    else:
        print(js)


if __name__ == "__main__":
    main()
