"""C6 machine-readable summary for RESULTS.md / LEDGER_PROPOSED.md (post-hoc presentation; not part of the lock).

  python summarize_c6.py <results.json> <validity.json> <out_summary.json>

Every number is taken from make_report.py's results.json (locked analysis) or verify_main.py's validity.json
(read-only re-checks); this script only aggregates ranges/medians.
"""
import json
import os
import statistics as st
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import make_report as MR  # noqa: E402  (locked; only its exact Clopper-Pearson helper is used)

PAGE = ["R-H3q-srv", "R-H2", "R-kff", "R-H3q-cli", "R-latch", "R-hold"]


def rng(v):
    v = [x for x in v if x is not None]
    return {"min": round(min(v), 2), "max": round(max(v), 2), "median": round(st.median(v), 2), "n": len(v)} if v else None


def main():
    S = json.load(open(sys.argv[1]))
    V = json.load(open(sys.argv[2]))
    P = S["per_trial"]
    used = [s["chosen"] for s in S["slots"]]
    out = {"source": {"results": sys.argv[1], "validity": sys.argv[2]},
           "trials_run": sorted(P), "slots": len(S["slots"]), "slots_valid": sum(1 for s in S["slots"] if s["chosen"]),
           "used": used, "quarantined": {k: v for k, v in V["progress_quarantine"].items() if v},
           "recheck_problems": {k: v["problems"] for k, v in V["trials"].items() if v["problems"]},
           "by_level": {}}
    A = [t for t in used if P[t]["cond"] in ("A_a", "A_b")]
    for lvl in ("locked10", "prespec20"):
        L = S["by_level"][lvl]
        o = {"FR": {}, "TM": L["TM"], "MC": L["MC"]}
        for rid in PAGE:
            o["FR"][rid] = {p: {k: L[p][rid][k] for k in ("k", "n", "ne", "cp95", "upper95_one_sided")}
                            for p in ("A_a", "A_b", "A_pooled")}
            for p in ("A_a", "A_b", "A_pooled"):
                k_, n_ = L[p][rid]["k"], L[p][rid]["n"]
                # one-sided 95 % lower bound = lower end of the two-sided 90 % Clopper-Pearson interval
                o["FR"][rid][p]["lower95_one_sided"] = MR.cp(k_, n_, alpha=0.10)[0] if n_ else None
            o["FR"][rid]["latency_min"] = rng(L["A_pooled"][rid]["latencies_min"])
            o["FR"][rid]["duration_min"] = rng(L["A_pooled"][rid]["fr_durations_min"])
            o["FR"][rid]["release_after_fault_off_min_A"] = rng([P[t]["sli"][lvl][rid].get("release_after_fault_off_min")
                                                                 for t in A])
            o["FR"][rid]["release_after_fault_off_min_B"] = [P[t]["sli"][lvl][rid].get("release_after_fault_off_min")
                                                             for t in used if P[t]["cond"] == "B"]
            o["FR"][rid]["D_first_resolution"] = [(P[t]["sli"][lvl][rid].get("first_resolution_kind"),
                                                   P[t]["sli"][lvl][rid].get("first_resolution_after_block_min"))
                                                  for t in used if P[t]["cond"] == "D"]
        o["unknown_minutes"] = L["unknown_minutes"]
        out["by_level"][lvl] = o
    # re-firing of the public shapes after the unblock (from verify_main episodes)
    ref = {}
    for rid in PAGE:
        st_ub, st_fo, en_fo = [], [], []
        for t in A:
            eps = V["trials"][t]["episodes"][rid]
            post = [e for e in eps if e["start_rel_block_off_min"] is not None and e["start_rel_block_off_min"] >= 0]
            if post:
                st_ub.append(post[0]["start_rel_block_off_min"])
                st_fo.append(post[0]["start_rel_fault_off_min"])
                en_fo.append(post[0]["end_rel_fault_off_min"])
        ref[rid] = {"n_A_trials_refired_after_unblock": len(st_ub), "refire_rel_unblock_min": rng(st_ub),
                    "refire_rel_fault_off_min": rng(st_fo), "episode_end_rel_fault_off_min": rng(en_fo)}
    out["refire_after_unblock"] = ref
    # push-specific measures (A and C; seconds relative to the targets' last pre-block samples)
    pm = {"present_lt4_after_first_last_s": [], "gate_lt3_after_last_last_s": [], "rate_lt4_after_first_last_s": [],
          "suff0_after_last_last_s": [], "suff0_after_block_s": [], "suff1_after_unblock_s": [],
          "last_sample_rel_block_s": [], "first_sample_after_unblock_s": [], "served_increase_across_gap": []}
    for t in used:
        if P[t]["cond"] not in ("A_a", "A_b", "C"):
            continue
        p = P[t]["push"]
        last = [p[x]["last_sample_rel_block_s"] for x in P[t]["targets"]]
        pm["present_lt4_after_first_last_s"].append(p["present_count_lt4_rel_block_min"] * 60 - min(last))
        pm["gate_lt3_after_last_last_s"].append(p["gate_count_lt3_rel_block_min"] * 60 - max(last))
        pm["rate_lt4_after_first_last_s"].append(p["rate_count_lt4_rel_block_min"] * 60 - min(last))
        pm["suff0_after_last_last_s"].append(p["suff_0_rel_block_min"] * 60 - max(last))
        pm["suff0_after_block_s"].append(p["suff_0_rel_block_min"] * 60)
        pm["suff1_after_unblock_s"].append(p["suff_back_1_rel_unblock_min"] * 60)
        pm["last_sample_rel_block_s"] += last
        pm["first_sample_after_unblock_s"] += [p[x]["first_sample_after_unblock_rel_s"] for x in P[t]["targets"]]
        pm["served_increase_across_gap"] += [p[x]["count_increase_across_gap"] for x in P[t]["targets"]]
    for k in list(pm):
        if isinstance(pm[k], list):
            pm[k] = rng(pm[k])
    out["push_measures_A_and_C"] = pm
    late = {}
    for t in used:
        if P[t]["cond"] not in ("A_a", "A_b", "C"):
            continue
        for pod, m in V["trials"][t]["mechanism"].items():
            late[f"{t}/{pod[-5:]}"] = {"trial_level_unblock": m.get("late_stamps_rel_unblock_s"),
                                       "own_unblock": m.get("stamped_before_own_unblock_ingested_after_s")}
    out["late_stamped_samples_per_target"] = late
    out["n_targets_with_late_sample_own_unblock"] = {
        c: f"{sum(1 for k, v in late.items() if P[k.split('/')[0]]['cond'] == c and v['own_unblock'])}/"
           f"{sum(1 for k in late if P[k.split('/')[0]]['cond'] == c)}" for c in ("A_a", "A_b", "C")}
    out["max_late_samples_per_target_own_unblock"] = max(len(v["own_unblock"] or []) for v in late.values())
    out["counters_trial_window"] = {t: V["trials"][t]["counters_trial_window"] for t in V["trials"]}
    out["series_births"] = {t: P[t]["push"].get("series_births") for t in used if P[t]["push"].get("series_births")}
    out["own_node_mem_max_node_exporter"] = max(v["own_node_mem_max"] for v in V["trials"].values())
    out["baseline_p99_max_s_used"] = {"srv": max(V["trials"][t]["baseline_p99_srv_max_s"] for t in used),
                                      "cli": max(V["trials"][t]["baseline_p99_cli_max_s"] for t in used)}
    json.dump(out, open(sys.argv[3], "w"), indent=1, default=str)
    print(json.dumps({k: out[k] for k in ("slots", "slots_valid", "quarantined", "recheck_problems",
                                          "refire_after_unblock", "push_measures_A_and_C")}, indent=1, default=str))


if __name__ == "__main__":
    main()
