#!/usr/bin/env python3
"""Compact result tables for RESULTS.md from an analyze_v2c.py output directory.
python -B analysis/make_results.py <analysis dir> <out md> <out json>"""
import json
import os
import statistics
import sys
from collections import Counter, defaultdict

A, OUT_MD, OUT_JSON = sys.argv[1], sys.argv[2], sys.argv[3]
T = json.load(open(os.path.join(A, "trials.json")))
S = json.load(open(os.path.join(A, "summary.json")))
kstar = S.get("kff_star_s")
KS = f"kff{kstar}s_sim"
MAIN = ["v2c_latch", "v2c_hold", "L_latch", "L_hold", "src", "plain", "H2gate", "kff5m", KS, "B_availhold",
        "B_cstar", "B_lot1h"]
ORDER = ["A", "Ap", "B", "C", "D", "R1", "R2", "O1", "O2", "O3", "V", "K", "J", "S"]
L = []
res = {"kff_star_s": kstar, "n_trials": len(T)}


def f0(x):
    return "-" if x is None else (f"{x:.0f}" if isinstance(x, (int, float)) else str(x))


# 1. accounting
L += ["## Trial accounting", "", "| app | cond | contract | done | valid | quarantined (reasons) |", "|---|---|---|---|---|---|"]
acc = {}
for app in ("sock-shop", "boutique"):
    for c in ORDER:
        ts = [t for t in T if t.get("app") == app and t.get("cond") == c]
        if not ts:
            continue
        val = [t for t in ts if not t["quarantine"]]
        q = Counter(r for t in ts for r in t["quarantine"])
        contracts = sorted({t.get("contract", "?") for t in ts})
        acc[f"{app}/{c}"] = {"done": len(ts), "valid": len(val), "quarantine": dict(q),
                             "ids_quarantined": [t["id"] for t in ts if t["quarantine"]], "contracts": contracts}
        L.append(f"| {app} | {c} | {'; '.join(x.split(' (')[0] for x in contracts)} | {len(ts)} | {len(val)} | "
                 f"{', '.join(f'{k} {v}' for k, v in q.items()) or '-'} |")
res["accounting"] = acc

# 2. per condition x rule
valid = [t for t in T if not t.get("error") and not t["quarantine"]]
L += ["", "## Per condition (valid trials; FR = at-risk trials with >= 1 false release / evaluable; carry-over "
      "trials of a rule excluded for that rule)", ""]
per = {}
for app in ("sock-shop", "boutique"):
    for c in ORDER:
        ts = [t for t in valid if t["app"] == app and t["cond"] == c]
        if not ts:
            continue
        L += [f"### {app} / {c} (n = {len(ts)}; {ts[0]['contract']})", "",
              "| rule | FR | FR inj. truth | false-release s | release delay s median [max] | stuck | rel. before T_rec | false firing (C) | carry-over |",
              "|---|---|---|---|---|---|---|---|---|"]
        for r in MAIN:
            rr = [t["rules"][r] for t in ts if r in t["rules"]]
            nc = [x for x in rr if not x.get("carry_over")]
            ev = [x["FR"] for x in nc if x["FR"] is not None]
            gt = [x["FR_gt"] for x in nc if x["FR_gt"] is not None]
            dl = [x["release_delay_s"] for x in nc if x["release_delay_s"] is not None and x["release_delay_s"] >= 0]
            st = [x["stuck"] for x in nc if x["stuck"] is not None]
            ff = [x["false_firing"] for x in nc if x["false_firing"] is not None]
            pre = sum(1 for x in nc if x["release_delay_s"] == -1.0)
            fs = sum(x["false_dur_total_s"] for x in nc)
            row = {"FR": [sum(ev), len(ev)], "FRgt": [sum(gt), len(gt)], "false_s": fs,
                   "delay_median": statistics.median(dl) if dl else None, "delay_max": max(dl) if dl else None,
                   "stuck": [sum(st), len(st)], "released_before_rec": pre, "false_firing": [sum(ff), len(ff)],
                   "carry_over": len(rr) - len(nc)}
            per.setdefault(app, {}).setdefault(c, {})[r] = row
            L.append(f"| {r} | {sum(ev)}/{len(ev)} | {sum(gt)}/{len(gt)} | {fs:.0f} | "
                     f"{f0(row['delay_median'])} [{f0(row['delay_max'])}] | {sum(st)}/{len(st)} | {pre} | "
                     f"{sum(ff)}/{len(ff)} | {len(rr) - len(nc)} |")
        bu = defaultdict(list)
        for t in ts:
            for k, v in t["burden"].items():
                bu[k].append(v)
        b = {k: statistics.median(v) for k, v in bu.items()}
        per[app][c]["_burden_median_s"] = b
        L += ["", "Median burden (s): v2c Unknown from loss/fault " + f0(b.get("v2c_unknown_s_from_loss_or_fault")) +
              ", after T_rec " + f0(b.get("v2c_unknown_s_after_rec")) + "; locked Unknown from loss/fault " +
              f0(b.get("L_unknown_s_from_loss_or_fault")) + ", after T_rec " + f0(b.get("L_unknown_s_after_rec")) +
              "; v2c insufficient total " + f0(b.get("v2c_insuff_total_s")) + " of " + f0(b.get("total_s")) +
              "; v2c insufficient in baseline " + f0(b.get("v2c_insuff_baseline_s")), ""]
res["per_condition"] = per

# 3. safety, McNemar, frontier copied from the summary
res["safety"] = S.get("safety")
res["mcnemar_A_Ap"] = S.get("mcnemar_A_Ap")
res["frontier"] = S.get("frontier")
L += ["## H1 safety (within / outside contract; every page rule)", "",
      "| contract | app | rule | FR | CP95 | one-sided 95% upper | FR inj. truth | excl. carry-over |",
      "|---|---|---|---|---|---|---|---|"]
for lab, x in (S.get("safety") or {}).items():
    for app, y in x.items():
        for r in MAIN:
            z = y.get(r)
            if z:
                L.append(f"| {lab} | {app} | {r} | {z['FR_k']}/{z['FR_n']} | {z['cp95']} | {z['one_sided_upper95']} | "
                         f"{z['FRgt_k']}/{z['FRgt_n']} | {z['excluded_carry_over']} |")
L += ["", "## H2/H3 exact McNemar, v2c latch vs comparator, A + A'", "",
      "| variant | app | comparator | pairs (excl.) | v2c FR | cmp FR | cmp-only | v2c-only | p exact | p Holm |",
      "|---|---|---|---|---|---|---|---|---|---|"]
for f in S.get("mcnemar_A_Ap") or []:
    L.append(f"| {f['variant']} | {f['app']} | {f['comparator']} | {f['n_pairs']} ({f['excluded_carry_over']}) | "
             f"{f['v2c_FR']} | {f['cmp_FR']} | {f['b_cmp_only']} | {f['c_v2c_only']} | {f['p_exact']:.3g} | {f['p_holm']:.3g} |")
L += ["", "## Frontier (within contract)", "", "| app | rule | FR loss trials | FR inj. truth | delay median [p90, max] | stuck | released before T_rec |",
      "|---|---|---|---|---|---|---|"]
for app, x in (S.get("frontier") or {}).items():
    for r, z in x.items():
        L.append(f"| {app} | {r} | {z['FR_k']}/{z['FR_n']} | {z['FRgt_k']}/{z['FRgt_n']} | {f0(z['delay_median'])} "
                 f"[{f0(z['delay_p90'])}, {f0(z['delay_max'])}] | {z['stuck_k']}/{z['stuck_n']} | {z['released_before_rec']} |")

# 4. manipulation checks
L += ["", "## Manipulation checks (all trials incl. quarantined)", "",
      "| app | cond | loss ok | fault ok | serving ok | Ready in EPS ok | D not-Ready ok | missed iterations>0 | prober cov min | late max s |",
      "|---|---|---|---|---|---|---|---|---|---|"]
man = {}
for app in ("sock-shop", "boutique"):
    for c in ORDER:
        ts = [t for t in T if t.get("app") == app and t.get("cond") == c and not t.get("error")]
        if not ts:
            continue

        def cnt(k):
            v = [t["manip"].get(k) for t in ts if t["manip"].get(k) is not None]
            return f"{sum(1 for x in v if x)}/{len(v)}" if v else "-"
        mi = sum(1 for t in ts if (t["manip"].get("missed_iterations") or 0) > 0)
        pc = min((t["manip"].get("prober_min_coverage", 1) for t in ts), default=None)
        lm = max((t["late_max_s"] for t in ts), default=None)
        man[f"{app}/{c}"] = {k: cnt(k) for k in ("loss_ok", "fault_ok", "serving_ok", "ready_in_eps_ok", "d_notready_ok")}
        man[f"{app}/{c}"].update(missed=mi, prober_cov_min=pc, late_max=lm)
        L.append(f"| {app} | {c} | {cnt('loss_ok')} | {cnt('fault_ok')} | {cnt('serving_ok')} | {cnt('ready_in_eps_ok')} | "
                 f"{cnt('d_notready_ok')} | {mi} | {pc if pc is None else round(pc, 2)} | {lm} |")
res["manipulation"] = man

# 5. V restarts / reset scan
L += ["", "## V: sidecar restarts and per-series reset scan (§6.4)", "",
      "| trial | pod | failed scrape around restart | pod-level reset visible | pair s | series classes | hidden lossy le |",
      "|---|---|---|---|---|---|---|"]
vs = []
for t in T:
    if t.get("cond") != "V" or t.get("error"):
        continue
    rs = {x["pod"]: x for x in t["manip"].get("restarts", [])}
    for x in t["manip"].get("reset_scan", []) or []:
        r = rs.get(x["pod"], {})
        vs.append({"trial": t["id"], **x, "failed_scrape": r.get("failed_scrape")})
        L.append(f"| {t['id']} | {x['pod']} | {r.get('failed_scrape')} | {x['pod_level_reset_visible']} | {x.get('pair_s')} | "
                 f"{x.get('series')} | {x.get('hidden_lossy_le')} |")
res["v_reset_scan"] = vs

# 6. Alertmanager-level closures
L += ["", "## Alertmanager notifications: closures while the fault was injected (resolved while fault active)", "",
      "| app | rule | trials with >= 1 such closure / trials with notifications | total closed-while-fault s |", "|---|---|---|---|"]
am = {}
for app in ("sock-shop", "boutique"):
    ts = [t for t in valid if t["app"] == app]
    for r in ["H3q_dest", "H2_gate", "kff5m", "H3q_src", "latch", "latch_hold", "latch_v2c", "latch_hold_v2c",
              "B_availhold", "B_cstar", "B_lot1h"]:
        n = [t for t in ts if r in (t.get("notifications") or {})]
        k = [t for t in n if any(c["fault_active"] for c in t["notifications"][r]["closures"])]
        s = sum((c.get("closed_while_fault_s") or 0) for t in n for c in t["notifications"][r]["closures"] if c["fault_active"])
        am[f"{app}/{r}"] = {"trials_with_closure_while_fault": len(k), "trials_with_notifications": len(n), "closed_while_fault_s": s}
        L.append(f"| {app} | {r} | {len(k)}/{len(n)} | {s:.0f} |")
res["alertmanager"] = am

open(OUT_MD, "w", encoding="utf-8", newline="\n").write("\n".join(L) + "\n")
json.dump(res, open(OUT_JSON, "w", newline="\n"), indent=1, default=str)
print("wrote", OUT_MD, OUT_JSON, len(L), "lines")
