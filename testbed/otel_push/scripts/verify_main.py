"""C6 main-run validity verification and descriptive episode extraction (post-hoc, read-only over the fetched results).

  python verify_main.py <results_dir> <out_validity.json> <out_md>

Written after the run (NOT part of the protocol lock). It re-checks, from the
raw per-trial files, everything the locked driver/analysis already decided (completeness, read-backs, P6 placement,
guards, quarantine criteria, manipulation checks) and extracts firing episodes per rule for the description. It changes
no outcome: outcomes come from make_report.py / analyze_otel.py (locked).
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import analyze_otel as A  # noqa: E402

OWN = "node-08"
FILES = ["analysis.json", "events.jsonl", "meta.json", "pods_end.json", "prober.log", "prom_raw.json"]
RULES = list(A.PAGE) + list(A.INFO)


def strict_clean(out):
    v = {}
    for line in out.splitlines():
        if line.startswith("RB_"):
            k, _, rest = line.partition(":")
            v[k] = rest.strip()
    q = v.get("RB_QDISC", "")
    return (q.startswith("qdisc noqueue 0: root") and "netem" not in q and "prio" not in q
            and v.get("RB_FILTERS") == "0" and v.get("RB_IPT") == "" and v.get("RB_TOKENS") == ""
            and v.get("RB_SLEEPERS") == "" and v.get("RB_FAILMARKS") == "")


def episodes(ticks, states, t0, c):
    """firing episodes [start, end) of a rule, minutes from t0 and relative to the trial's confirmed actions."""
    eps, cur = [], None
    for t, s in zip(ticks, states):
        if s == "firing" and cur is None:
            cur = t
        elif s != "firing" and cur is not None:
            eps.append((cur, t))
            cur = None
    if cur is not None:
        eps.append((cur, None))
    out = []
    for a, b in eps:
        e = {"start_min": round((a - t0) / 60, 2), "end_min": round((b - t0) / 60, 2) if b else None}
        for k in ("fault_on", "block_on", "block_off", "fault_off", "ready_off"):
            if k in c:
                e[f"start_rel_{k}_min"] = round((a - c[k]) / 60, 2)
                e[f"end_rel_{k}_min"] = round((b - c[k]) / 60, 2) if b else None
        out.append(e)
    return out


def verify(d, run_start):
    meta, raw, probes, events = A.load(d)
    tid, cond = meta["id"], meta["cond"]
    c, t0 = meta.get("confirmed", {}), meta.get("t0")
    v = {"id": tid, "cond": cond, "problems": [], "notes": []}
    P = v["problems"]
    v["files_missing"] = [f for f in FILES if not os.path.exists(os.path.join(d, f))]
    if v["files_missing"]:
        P.append(f"missing files {v['files_missing']}")
    if meta.get("status") != "done":
        P.append(f"status {meta.get('status')}")
    for k in ("late_actions", "readback_failures", "restarts_during", "collect_errors"):
        if meta.get(k):
            P.append(f"{k}: {meta.get(k)}")
    if meta.get("settle_timeout"):
        P.append("settle timeout")
    if not (meta.get("prom_start_begin") == meta.get("prom_start_end") == run_start):
        P.append(f"prometheus start changed {meta.get('prom_start_begin')} {meta.get('prom_start_end')} run {run_start}")
    # action timing (confirmed - planned)
    pl = meta.get("planned", {})
    delays = {}
    for k, t in c.items():
        pk = "fault_off" if k == "ready_off" else k
        if pk in pl:
            delays[k] = round(t - pl[pk], 2)
    v["action_delay_s"] = delays
    v["max_action_delay_s"] = max(delays.values()) if delays else None
    # P6 placement records
    pre = [e for e in events if e.get("ev") == "preconditions_ok"]
    v["n_preconditions_ok"] = len(pre)
    if len(pre) != 1:
        P.append(f"preconditions_ok events {len(pre)}")
    pls = {"preconditions_ok": pre[-1].get("placement", {}) if pre else {},
           "placement_start": meta.get("placement_start") or {}, "placement_end": meta.get("placement_end") or {}}
    for name, p in pls.items():
        off = sorted(n for n, nd in p.items() if nd != OWN)
        if not p:
            P.append(f"P6 {name} record missing")
        if off:
            P.append(f"P6 {name}: pods off own node {off}")
    v["placement_pods"] = {k: len(p) for k, p in pls.items()}
    v["placement_nodes"] = sorted({nd for p in pls.values() for nd in p.values()})
    rs = meta.get("reserved_nodes_start")
    if rs is None:
        P.append("P6 reserved_nodes_start missing")
    elif OWN in rs:
        P.append("P6 reserved workload on own node at start")
    v["reserved_nodes_start"] = rs
    if pre:
        reps = pre[-1].get("replicas", [])
        bad = [r["name"] for r in reps if not (r["ready"] and r["inj"] and r["phase"] == "Running" and r["label"] is None
                                               and r["node"] == OWN)]
        if len(reps) != 4 or bad:
            P.append(f"precondition replicas {len(reps)} bad {bad}")
    # guards
    gs = [e for e in events if e.get("ev") == "guard"]
    v["n_guards"] = len(gs)
    span = (meta.get("collect_end", 0) - (t0 or 0)) / 60
    if len(gs) < int(span) - 2:
        P.append(f"few guard events {len(gs)} for {span:.1f} min")
    errs = sorted({k for g in gs for k in g if k.endswith("_err")})
    if errs:
        P.append(f"guard query errors {errs}")
    mem = [g["node_mem"].get(OWN) for g in gs if g.get("node_mem")]
    v["own_node_mem_max"] = max([m for m in mem if m is not None], default=None)
    v["nodes_not_ready_seen"] = sorted({n for g in gs for n in (g.get("nodes_not_ready") or [])})
    v["reserved_nodes_seen"] = sorted({n for g in gs for n in (g.get("reserved_nodes") or [])})
    if OWN in v["reserved_nodes_seen"]:
        P.append("reserved workload on own node during trial")
    if OWN in v["nodes_not_ready_seen"]:
        P.append("own node NotReady")
    ages = [g.get("eval_tick_age") for g in gs if g.get("eval_tick_age") is not None]
    v["eval_tick_age_max_s"] = round(max(ages), 1) if ages else None
    if {g.get("prom_start") for g in gs} - {run_start}:
        P.append("prom_start differs in guards")
    if meta.get("warnings"):
        P.append(f"warnings {meta['warnings']}")
    # injector actions
    acts = [e for e in events if e.get("ev") in ("apply", "revert")]
    v["n_apply"] = sum(1 for e in acts if e["ev"] == "apply")
    v["n_revert"] = sum(1 for e in acts if e["ev"] == "revert")
    badact = [f"{e['ev']} {e.get('pod')} {e.get('mech')} rc={e.get('rc')}" for e in acts
              if not e.get("ok") or e.get("rc") not in (0, None)]
    if badact:
        P.append(f"failed actions {badact}")
    exp = {"A_a": 8, "A_b": 8, "B": 4, "C": 4, "D": 8}[cond]
    if len(acts) != exp:
        P.append(f"actions {len(acts)} != {exp}")
    retries = [e for e in acts if e.get("attempt", 1) != 1]
    if retries:
        v["notes"].append(f"{len(retries)} action retries")
    ra = [e for e in events if e.get("ev") == "revert_all"]
    if ra:
        v["notes"].append(f"revert_all events {len(ra)} (precondition automatic revert)")
    # final per-target injector state: read-back printed by the last revert (same criterion as driver strict_clean)
    v["final_readback_clean"] = {}
    for pod in meta.get("targets", []):
        last = [e for e in acts if e.get("pod") == pod and e["ev"] == "revert" and "RB_QDISC" in (e.get("out") or "")]
        ok = strict_clean(last[-1]["out"]) if last else None
        v["final_readback_clean"][pod] = ok
        if ok is not True:
            P.append(f"final read-back not clean {pod}")
    # pods at end vs start (same pods, no restart, no label)
    pe = json.load(open(os.path.join(d, "pods_end.json")))
    if sorted(p["uid"] for p in pe) != sorted(meta.get("uids", {}).values()):
        P.append("replica set changed during trial")
    if any(p["restarts"] or p["label"] or not p["ready"] or p["node"] != OWN for p in pe):
        P.append("pods_end anomaly")
    # recomputed analysis
    an = A.analyse(d)
    v["quarantine_recomputed"] = an.get("quarantine")
    ticks = A.eval_ticks(raw, t0 - 60, meta["collect_end"])
    gaps = [b - a for a, b in zip(ticks, ticks[1:])]
    v["n_evals"] = len(ticks)
    v["max_eval_gap_s"] = round(max(gaps), 1) if gaps else None
    pts = sorted(p["ts"] for p in probes if t0 - 60 <= p["ts"] <= meta["collect_end"])
    pg = [b - a for a, b in zip(pts, pts[1:])]
    v["n_probes"] = len(pts)
    v["max_probe_gap_s"] = round(max(pg), 1) if pg else None
    # baseline
    fo = c.get("fault_on") or c.get("block_on")
    p99s, p99c = A.rec_at(raw, "p99_srv_s", ticks), A.rec_at(raw, "p99_cli_s", ticks)
    bl = [i for i, t in enumerate(ticks) if t0 + 60 <= t < fo - A.TOL]
    v["baseline_p99_srv_max_s"] = round(max([p99s[i] for i in bl if p99s[i] is not None], default=float("nan")), 4)
    v["baseline_p99_cli_max_s"] = round(max([p99c[i] for i in bl if p99c[i] is not None], default=float("nan")), 4)
    v["baseline_bad_frac_max"] = round(max([A.sli(probes, ticks[i], 0.1)[2] or 0 for i in bl], default=0), 4)
    states = {rid: A.alert_state(raw, an_, ticks) for rid, an_ in {**A.PAGE, **A.INFO}.items()}
    v["episodes"] = {rid: episodes(ticks, states[rid], t0, c) for rid in RULES}
    # mechanism / manipulation detail
    pm = an.get("push", {})
    block, unblock = c.get("block_on"), c.get("block_off")
    mech = {}
    rdy = A.raw_vals_by_pod(raw, "ready", label="pod")
    eps = [e for e in events if e.get("ev") == "eps_sample"]
    srv_ts = A.raw_ts_by_pod(raw, "srv_count")
    for pod in meta.get("targets", []):
        m = {}
        if cond in ("A_a", "A_b", "C"):
            x = pm.get(pod, {})
            m.update({k: x.get(k) for k in x})
            m["late_stamps_rel_unblock_s"] = [round(t - unblock, 1) for t in srv_ts.get(pod, [])
                                              if unblock - 15 < t <= unblock]
            ou = meta.get("per_pod", {}).get("block_off", {}).get(pod, unblock)
            m["stamped_before_own_unblock_ingested_after_s"] = [round(t - ou, 1) for t in srv_ts.get(pod, [])
                                                                if block + 30 < t <= ou]
            lo = c.get("fault_on") or block
            vals = sorted((tt, vv) for vs in rdy.get(pod, []) for tt, vv in vs if lo <= tt <= unblock)
            m["oracle_samples"] = len(vals)
            m["oracle_not_ready"] = sum(1 for _, x2 in vals if x2 == 0)
            m["eps_samples"] = len(eps)
            m["eps_not_ready"] = sum(1 for e in eps if not (e.get("eps", {}).get(pod) or {}).get("ready"))
        if cond == "D":
            vals = [vv for vs in rdy.get(pod, []) for tt, vv in vs if block + 120 <= tt <= c.get("fault_off")]
            m["oracle_not_ready_frac_block+120_to_fault_off"] = round(sum(1 for x2 in vals if x2 == 0) / len(vals), 3) \
                if vals else None
            m["eps_samples"] = len(eps)
            m["eps_ready_after_block+60"] = sum(1 for e in eps if e["t"] > block + 60
                                                and (e.get("eps", {}).get(pod) or {}).get("ready"))
            n = sum(1 for t in srv_ts.get(pod, []) if block + 30 < t <= c.get("fault_off"))
            m["telemetry_samples_block+30_to_fault_off"] = n
        mech[pod] = m
    v["mechanism"] = mech

    def ctr(key, lo, hi, match=None):
        tot = 0.0
        seen = False
        for s in raw.get(key, []):
            if match and not all(s["metric"].get(a) == b for a, b in match.items()):
                continue
            vs = sorted((float(t), float(x)) for t, x in s["values"])
            pre_ = [x for t, x in vs if t <= lo] or ([x for t, x in vs[:1]] if vs and vs[0][0] <= lo + 60 else [0.0])
            post_ = [x for t, x in vs if t <= hi]
            if post_:
                seen = True
                tot += post_[-1] - pre_[-1]
        return tot if seen else None
    lo_, hi_ = t0 - 60, meta["collect_end"]
    v["counters_trial_window"] = {
        "otlp_http_400": ctr("prom_otlp_req", lo_, hi_, {"code": "400"}),
        "otlp_http_200": ctr("prom_otlp_req", lo_, hi_, {"code": "200"}),
        "prom_ooo_float": ctr("prom_ooo", lo_, hi_, {"type": "float"}),
        "otelcol_send_failed": ctr("otelcol_send_failed", lo_, hi_),
    }
    if block and unblock:
        v["counters_trial_window"]["otelcol_filtered_block_to_unblock+30"] = ctr("otelcol_filtered", block, unblock + 30)
    v["sli"] = {lvl: an["sli"][lvl]["_sli"] for lvl in A.SLI_LEVELS}
    v["at_risk"] = {rid: an["sli"]["locked10"][rid].get("at_risk") for rid in A.PAGE}
    v["valid_by_recheck"] = not P and not an.get("quarantine")
    return v


def main():
    root, out_json, out_md = sys.argv[1], sys.argv[2], sys.argv[3]
    ri = json.load(open(os.path.join(root, "run_info.json")))
    run_start = ri["runtimeinfo"]["startTime"]
    prog = json.load(open(os.path.join(root, "progress.json")))
    res = {"run_prom_start": run_start, "prom_version": ri["buildinfo"]["version"], "env": ri.get("env"),
           "sha256_in_run_info": ri.get("sha256"), "trials": {}}
    for d in sorted(os.listdir(root)):
        p = os.path.join(root, d)
        if os.path.isdir(p) and os.path.exists(os.path.join(p, "meta.json")):
            res["trials"][d] = verify(p, run_start)
    uids = {json.dumps(sorted(json.load(open(os.path.join(root, d, "meta.json")))["uids"].items()))
            for d in res["trials"]}
    res["same_replicas_all_trials"] = len(uids) == 1
    res["progress_status"] = prog["status"]
    res["progress_quarantine"] = prog["quarantine"]
    res["stop"] = prog.get("stop")
    res["stops_cleared"] = prog.get("stops_cleared")
    json.dump(res, open(out_json, "w"), indent=1, default=str)
    md = ["| Trial | Cond | Driver status | Re-check problems | Quarantine (recomputed) | max action delay s | P6 pods start/end (nodes) | reserved nodes seen | own-node mem max (node-exp.) | max eval gap s | max probe gap s | baseline p99 srv / cli s | at risk (6 page rules) |",
          "|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for d, v in res["trials"].items():
        ar = v["at_risk"]
        md.append(f"| {d} | {v['cond']} | {prog['status'].get(d)} | {'; '.join(v['problems']) or 'none'} | "
                  f"{'; '.join(v['quarantine_recomputed']) or 'none'} | {v['max_action_delay_s']} | "
                  f"{v['placement_pods']['placement_start']}/{v['placement_pods']['placement_end']} "
                  f"({', '.join(n[-2:] for n in v['placement_nodes'])}) | "
                  f"{', '.join(n[-2:] for n in v['reserved_nodes_seen'])} | {v['own_node_mem_max']} | "
                  f"{v['max_eval_gap_s']} | {v['max_probe_gap_s']} | {v['baseline_p99_srv_max_s']} / "
                  f"{v['baseline_p99_cli_max_s']} | {sum(1 for x in ar.values() if x)}/6 |")
    open(out_md, "w", encoding="utf-8", newline="\n").write("\n".join(md) + "\n")
    print("\n".join(md))
    print("same replicas in all trials:", res["same_replicas_all_trials"])


if __name__ == "__main__":
    main()
