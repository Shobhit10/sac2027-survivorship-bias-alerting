"""E1 analysis (PROTOCOL.md sections 5-7). Offline, on the pulled per-cell folders runs/<cell>/.

  python analyze_e1.py --runs ..\\runs --out ..\\results

Writes per_instance_e1.csv, overhead_e1.csv, budgets_e1.csv, breakdown_e1.csv, scaling_e1.json, safety_e1.csv,
safety_summary_e1.json, tables_e1.md.
"""
import argparse
import csv
import gzip
import json
import math
import os
import re
import statistics
from collections import defaultdict

COST_CELLS = ["G01_center", "G02_N10", "G03_N50", "G04_N125", "G05_B10", "G06_B40", "G07_churn0", "G08_churn10",
              "G09_I15", "G10_maxstatic", "G11_maxstress", "G12_study5s", "G13_oracledelay", "G14_N200"]
NSERIES = ["G02_N10", "G03_N50", "G01_center", "G04_N125", "G14_N200"]
SAFETY_CELLS = ["S1", "S2", "S3", "S4"]
GUARD_GROUP = {"C": "paper-s-v2c", "Cs": "paper-s-v2c-slots", "Od": "paper-s-v2c-od", "Ob": "paper-s-v2c-ob",
               "Oc": "paper-s-v2c-oc", "Obc": "paper-s-v2c-obc"}
VARIANTS = ["C", "Cs", "Od", "Ob", "Oc", "Obc"]
GUARDS = ["C", "Od", "Ob", "Oc", "Obc"]


def jl(p):
    return [json.loads(x) for x in open(p) if x.strip()] if os.path.exists(p) else []


def rows_gz(p):
    with gzip.open(p, "rt", newline="") as f:
        r = csv.reader(f)
        hdr = None
        for row in r:
            if row and row[0] == "ts" or row and row[0] == "poll_ts":
                hdr = row
                continue
            if hdr:
                yield dict(zip(hdr, row))


def nearest_rank(xs, q):
    xs = sorted(xs)
    if not xs:
        return None
    k = max(1, math.ceil(q * len(xs)))
    return xs[k - 1]


def cell_stats(d):
    ev = jl(os.path.join(d, "events.jsonl"))
    start = next(e for e in ev if e["event"] == "start")
    c = start["cell"]
    ta = next(e["t"] for e in ev if e["event"] == "soak_start")
    tb = next(e["t"] for e in ev if e["event"] == "soak_end")
    series = defaultdict(list)          # (inst, metric) -> [(ts, value)]
    for r in rows_gz(os.path.join(d, "metrics.csv.gz")):
        m = r["metric"]
        if m in ("process_cpu_seconds_total", "process_resident_memory_bytes", "go_memstats_heap_inuse_bytes",
                 "prometheus_tsdb_head_series", "prometheus_tsdb_head_samples_appended_total"):
            try:
                series[(r["inst"], m)].append((float(r["ts"]), float(r["value"])))
            except ValueError:
                pass
    out = {}
    for inst in c["instances"]:
        s = {}
        for m in ("process_cpu_seconds_total", "prometheus_tsdb_head_samples_appended_total"):
            pts = [p for p in series.get((inst, m), []) if ta <= p[0] <= tb]
            s[m] = ((pts[-1][1] - pts[0][1]) / (pts[-1][0] - pts[0][0])) if len(pts) >= 2 else None
        rss = [v for t, v in series.get((inst, "process_resident_memory_bytes"), []) if ta <= t <= tb]
        heap = [v for t, v in series.get((inst, "go_memstats_heap_inuse_bytes"), []) if ta <= t <= tb]
        hs = [(t, v) for t, v in series.get((inst, "prometheus_tsdb_head_series"), []) if ta <= t <= tb]
        out[inst] = {"cpu_cores": s["process_cpu_seconds_total"], "samples_per_s": s["prometheus_tsdb_head_samples_appended_total"],
                     "rss_max_mib": max(rss) / 2**20 if rss else None,
                     "rss_median_mib": statistics.median(rss) / 2**20 if rss else None,
                     "heap_max_mib": max(heap) / 2**20 if heap else None,
                     "head_series_end": hs[-1][1] if hs else None, "head_series_max": max(v for _, v in hs) if hs else None}
    # rule groups
    ge = defaultdict(list)
    missed, fails = defaultdict(list), defaultdict(list)
    for r in rows_gz(os.path.join(d, "groupevals.csv.gz")):
        try:
            t = float(r["eval_ts"])
        except ValueError:
            continue
        if ta <= t <= tb:
            key = (r["inst"], r["group"])
            ge[key].append(float(r["duration_s"]) if r["duration_s"] else float("nan"))
            if r["missed_total"]:
                missed[key].append((t, float(r["missed_total"])))
            if r["failures_total"]:
                fails[key].append((t, float(r["failures_total"])))
    for inst in c["instances"]:
        g = GUARD_GROUP.get(inst)
        if not g:
            continue
        xs = [x for x in ge.get((inst, g), []) if not math.isnan(x)]
        mi = sorted(missed.get((inst, g), []))
        fa = sorted(fails.get((inst, g), []))
        interval = c["I"] * (4 if inst in ("Oc", "Obc") else 1)
        out[inst].update({"group": g, "interval_s": interval, "n_evals": len(xs),
                          "eval_p50_s": nearest_rank(xs, 0.5), "eval_p95_s": nearest_rank(xs, 0.95),
                          "eval_max_s": max(xs) if xs else None,
                          "missed": (mi[-1][1] - mi[0][1]) if len(mi) >= 2 else 0.0,
                          "failures": (fa[-1][1] - fa[0][1]) if len(fa) >= 2 else 0.0})
        # Unknown burden from the raw suff samples
        try:
            e = json.load(open(os.path.join(d, "end_%s.json" % inst)))
            vals = [(float(t), float(v)) for res in e.get("suff_samples", []) for t, v in res.get("values", [])]
            vals = [v for t, v in vals if ta <= t <= tb]
            out[inst]["U"] = (sum(1 for v in vals if v == 0.0) / len(vals)) if vals else None
            out[inst]["U_n"] = len(vals)
        except Exception:
            out[inst]["U"] = None
    # per-rule mean evaluation time of C (breakdown)
    rt = defaultdict(list)
    for r in rows_gz(os.path.join(d, "ruleevals.csv.gz")):
        if r["inst"] == "C" and r["group"] == "paper-s-v2c" and r["eval_time_s"]:
            rt[r["rule"]].append(float(r["eval_time_s"]))
    out["_rule_time_C"] = {k: statistics.mean(v) for k, v in rt.items()}
    out["_cell"] = c
    return out


def ols(xs, ys):
    n = len(xs)
    mx, my = sum(xs) / n, sum(ys) / n
    sxx = sum((x - mx) ** 2 for x in xs)
    b = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / sxx
    a = my - b * mx
    res = [y - (a + b * x) for x, y in zip(xs, ys)]
    s2 = sum(e * e for e in res) / (n - 2)
    se = math.sqrt(s2 / sxx)
    t975 = {1: 12.706, 2: 4.303, 3: 3.182, 4: 2.776, 5: 2.571}[n - 2]
    return {"intercept": a, "slope": b, "slope_ci95": [b - t975 * se, b + t975 * se], "n": n}


def cost(runs, out):
    stats = {}
    for cell in COST_CELLS:
        d = os.path.join(runs, cell)
        if os.path.exists(os.path.join(d, "events.jsonl")):
            try:
                stats[cell] = cell_stats(d)
            except StopIteration:
                pass
    per, ovh, bud, brk = [], [], [], []
    for cell, s in stats.items():
        c = s["_cell"]
        A = s["A"]
        noise_cpu = (s["A2"]["cpu_cores"] - A["cpu_cores"]) / A["cpu_cores"] if "A2" in s else None
        noise_rss = (s["A2"]["rss_max_mib"] - A["rss_max_mib"]) / A["rss_max_mib"] if "A2" in s else None
        for inst in c["instances"]:
            per.append(dict({"cell": cell, "inst": inst, "N": c["N"], "B": c["B"], "churn": c["churn"],
                             "s": c["s"], "I": c["I"]}, **s[inst]))
        for x in VARIANTS + ["A2"]:
            if x not in s:
                continue
            X = s[x]
            dcpu = X["cpu_cores"] - A["cpu_cores"]
            drss = X["rss_max_mib"] - A["rss_max_mib"]
            row = {"cell": cell, "inst": x, "N": c["N"], "B": c["B"], "churn": c["churn"], "s": c["s"], "I": c["I"],
                   "A_cpu_mcores": 1000 * A["cpu_cores"], "A_rss_mib": A["rss_max_mib"],
                   "dcpu_mcores": 1000 * dcpu, "dcpu_rel": dcpu / A["cpu_cores"],
                   "drss_mib": drss, "drss_rel": drss / A["rss_max_mib"],
                   "dseries": X["head_series_max"] - A["head_series_max"],
                   "dseries_rel": (X["head_series_max"] - A["head_series_max"]) / A["head_series_max"],
                   "noise_cpu_rel": noise_cpu, "noise_rss_rel": noise_rss}
            ovh.append(row)
            if x in GUARDS:
                r1 = row["dcpu_rel"] <= 0.5
                r2 = row["drss_rel"] <= 0.5
                l1 = (X["eval_p95_s"] / X["interval_s"]) < 0.10 if X.get("eval_p95_s") is not None else None
                l2 = X.get("missed", 0) == 0
                l3 = X.get("failures", 0) == 0
                U = X.get("U")
                u_ok = (U <= 0.01 if c["churn"] == 0 else U <= 0.10) if U is not None else None

                def marg(v, thr):
                    return abs(v - thr) <= 0.2 * thr
                bud.append({"cell": cell, "inst": x, "R1_rel": row["dcpu_rel"], "R1": r1, "R1_marginal": marg(row["dcpu_rel"], 0.5),
                            "R2_rel": row["drss_rel"], "R2": r2, "R2_marginal": marg(row["drss_rel"], 0.5),
                            "noise_cpu_rel": noise_cpu, "noise_rss_rel": noise_rss,
                            "L1_p95_over_I": (X["eval_p95_s"] / X["interval_s"]) if X.get("eval_p95_s") is not None else None,
                            "L1": l1, "L2_missed": X.get("missed"), "L2": l2, "L3_failures": X.get("failures"), "L3": l3,
                            "U": U, "U_budget": "U0" if c["churn"] == 0 else "U1", "U_ok": u_ok,
                            "within_budget_D1": bool(r1 and r2 and l2 and l3)})
        if all(k in s for k in ("C", "Cs", "Od")):
            for m, f in (("cpu_mcores", lambda z: 1000 * z["cpu_cores"]), ("rss_mib", lambda z: z["rss_max_mib"]),
                         ("series", lambda z: z["head_series_max"])):
                tot = f(s["C"]) - f(A)
                slots = f(s["Cs"]) - f(A)
                diag = f(s["C"]) - f(s["Od"])
                evald = f(s["Od"]) - f(s["Cs"])
                brk.append({"cell": cell, "measure": m, "total_C_minus_A": tot, "slots": slots, "diagnostics": diag,
                            "completeness_and_decision": evald, "residual": tot - slots - diag - evald,
                            "slots_share": slots / tot if tot else None, "diag_share": diag / tot if tot else None,
                            "eval_share": evald / tot if tot else None})
            rtc = s["_rule_time_C"]
            tt = sum(rtc.values())
            brk.append({"cell": cell, "measure": "rule_time_share_C",
                        **{k.replace("paperS:", "").replace("paperS_", ""): v / tt for k, v in rtc.items()}} if tt else {})
    # D6 scaling
    scal = {}
    for x in ["A"] + VARIANTS:
        pts = [(stats[c]["_cell"]["N"], stats[c][x]) for c in NSERIES if c in stats and x in stats[c]]
        if len(pts) < 3:
            continue
        if x == "A":
            scal[x] = {"cpu_ucores_per_pod": ols([p[0] for p in pts], [1e6 * p[1]["cpu_cores"] for p in pts]),
                       "rss_kib_per_pod": ols([p[0] for p in pts], [1024 * p[1]["rss_max_mib"] for p in pts])}
        else:
            dd = [(c, stats[c]) for c in NSERIES if c in stats and x in stats[c]]
            scal[x] = {"dcpu_ucores_per_pod": ols([s["_cell"]["N"] for _, s in dd],
                                                  [1e6 * (s[x]["cpu_cores"] - s["A"]["cpu_cores"]) for _, s in dd]),
                       "drss_kib_per_pod": ols([s["_cell"]["N"] for _, s in dd],
                                               [1024 * (s[x]["rss_max_mib"] - s["A"]["rss_max_mib"]) for _, s in dd]),
                       "dseries_per_pod": ols([s["_cell"]["N"] for _, s in dd],
                                              [s[x]["head_series_max"] - s["A"]["head_series_max"] for _, s in dd])}
    os.makedirs(out, exist_ok=True)
    for name, rows in (("per_instance_e1.csv", per), ("overhead_e1.csv", ovh), ("budgets_e1.csv", bud),
                       ("breakdown_e1.csv", [b for b in brk if b])):
        keys = []
        for r in rows:
            for k in r:
                if k not in keys:
                    keys.append(k)
        with open(os.path.join(out, name), "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=keys)
            w.writeheader()
            for r in rows:
                w.writerow(r)
    json.dump(scal, open(os.path.join(out, "scaling_e1.json"), "w"), indent=1)
    counts = {}
    for x in GUARDS:
        rs = [b for b in bud if b["inst"] == x]
        counts[x] = {"cells": len(rs), "within_budget": sum(b["within_budget_D1"] for b in rs),
                     "R1_met": sum(b["R1"] for b in rs), "R2_met": sum(b["R2"] for b in rs),
                     "L1_met": sum(1 for b in rs if b["L1"]), "U_ok": sum(1 for b in rs if b["U_ok"]),
                     "median_dcpu_rel": statistics.median([b["R1_rel"] for b in rs]) if rs else None,
                     "median_drss_rel": statistics.median([b["R2_rel"] for b in rs]) if rs else None}
    return stats, counts, scal


# ------------------------------------------------------------------------------------------------ safety
def safety(runs, out):
    rows = []
    for cell in SAFETY_CELLS:
        d = os.path.join(runs, cell)
        if not os.path.exists(os.path.join(d, "events.jsonl")):
            continue
        ev = jl(os.path.join(d, "events.jsonl"))
        eps = defaultdict(dict)
        for e in ev:
            if "ep" in e:
                eps[e["ep"]][e["event"]] = e
        A = {}
        for inst in ["A"] + GUARDS:
            p = os.path.join(d, "alerts_%s.json" % inst)
            if os.path.exists(p):
                A[inst] = json.load(open(p))

        def evals(inst, kind):
            res = A[inst].get(kind) or []
            return sorted(float(t) for r in res for t, _ in r.get("values", []))

        def firing_ts(inst, name):
            res = A[inst].get("alerts") or []
            return {float(t) for r in res if r["metric"].get("alertname") == name
                    and r["metric"].get("alertstate") == "firing" for t, _ in r.get("values", [])}
        for k, e in sorted(eps.items()):
            if "TL_loss" not in e or "E_recovery" not in e:
                continue
            kind = e["T0_fault"]["kind"]
            T0, TL, E = e["T0_fault"]["t"], e["TL_loss"]["t"], e["E_recovery"]["E"]
            r = {"cell": cell, "ep": k, "kind": kind, "k_pods": e["T0_fault"]["k"], "fired_ok": e.get("fired", {}).get("ok")}
            if "A" in A:
                pe = [t for t in evals("A", "pub") if TL <= t < E]
                fz = firing_ts("A", "paperS_H3q_dest")
                r["plain_false_resolution"] = any(t not in fz for t in pe) and any(t in fz for t in evals("A", "pub") if T0 <= t < TL)
            for inst in GUARDS:
                if inst not in A:
                    continue
                ticks = evals(inst, "ticks")
                for name, key in (("paperS_latch", "latch"), ("paperS_latch_hold", "hold")):
                    fz = firing_ts(inst, name)
                    first = min((t for t in fz if t >= T0), default=None)
                    win = [t for t in ticks if TL <= t < E and first is not None and t > first]
                    r["%s_%s_fired_before_loss" % (inst, key)] = bool(first is not None and first < TL)
                    r["%s_%s_false_release" % (inst, key)] = any(t not in fz for t in win)
                    after = [t for t in ticks if t >= E]
                    fe = after[0] if after else None
                    r["%s_%s_firing_at_E" % (inst, key)] = bool(fe is not None and fe in fz) or bool(
                        win and win[-1] in fz)
                    rel = next((t for t in after if t not in fz), None)
                    r["%s_%s_release_delay_s" % (inst, key)] = (rel - E) if rel is not None else None
                    r["%s_%s_stuck" % (inst, key)] = rel is None or rel - E > 600.0
            rows.append(r)
    keys = []
    for r in rows:
        for k in r:
            if k not in keys:
                keys.append(k)
    os.makedirs(out, exist_ok=True)
    with open(os.path.join(out, "safety_e1.csv"), "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=keys)
        w.writeheader()
        for r in rows:
            w.writerow(r)
    summ = {"episodes": len(rows), "by_kind": {kd: sum(1 for r in rows if r["kind"] == kd) for kd in ("SW", "SP")},
            "plain_false_resolution": sum(1 for r in rows if r.get("plain_false_resolution"))}
    for inst in GUARDS:
        for key in ("latch", "hold"):
            fr = [r for r in rows if r.get("%s_%s_fired_before_loss" % (inst, key))]
            d = [min(r["%s_%s_release_delay_s" % (inst, key)], 900.0) if r.get("%s_%s_release_delay_s" % (inst, key)) is not None
                 else 900.0 for r in rows if r.get("%s_%s_firing_at_E" % (inst, key))]
            summ["%s_%s" % (inst, key)] = {
                "n_fired_before_loss": len(fr),
                "false_releases": sum(1 for r in fr if r.get("%s_%s_false_release" % (inst, key))),
                "false_releases_SW": sum(1 for r in fr if r["kind"] == "SW" and r.get("%s_%s_false_release" % (inst, key))),
                "false_releases_SP": sum(1 for r in fr if r["kind"] == "SP" and r.get("%s_%s_false_release" % (inst, key))),
                "n_firing_at_E": len(d), "release_delay_median_s": statistics.median(d) if d else None,
                "stuck": sum(1 for r in rows if r.get("%s_%s_firing_at_E" % (inst, key)) and r.get("%s_%s_stuck" % (inst, key)))}
    json.dump(summ, open(os.path.join(out, "safety_summary_e1.json"), "w"), indent=1)
    return summ


# ------------------------------------------------------------------------------------------------ D7 (C7 agreement)
C7_RUN = {"G01_center": "G01_center", "G02_N10": "G02_N10", "G03_N50": "G03_N50", "G04_N125": "G04_N1000",
          "G05_B10": "G05_B10", "G06_B40": "G06_B40__s1", "G07_churn0": "G07_churn0__s1",
          "G08_churn10": "G08_churn10__s1", "G09_I15": "G09_I15", "G10_maxstatic": "G10_maxstatic__s1",
          "G11_maxstress": "G11_maxstress__s1", "G12_study5s": "G12_study5s__s1", "G13_oracledelay": "G13_oracledelay"}


def d7(out, c7_cells):
    """PROTOCOL.md D7: C's overhead in E1 versus C7 in the same cell (ratios; reported, not corrected)."""
    c7 = {}
    for r in csv.DictReader(open(c7_cells)):
        c7[(r["run"], r["inst"])] = r
    rows = []
    ovh = {(r["cell"], r["inst"]): r for r in csv.DictReader(open(os.path.join(out, "overhead_e1.csv")))}
    for cell, run in C7_RUN.items():
        e = ovh.get((cell, "C"))
        a, c = c7.get((run, "A")), c7.get((run, "C"))
        if not (e and a and c):
            continue
        c7_dcpu = 1000 * (float(c["cpu_cores"]) - float(a["cpu_cores"]))
        c7_drss = float(c["rss_max_mib"]) - float(a["rss_max_mib"])
        rows.append({"cell": cell, "c7_run": run, "e1_dcpu_mcores": float(e["dcpu_mcores"]), "c7_dcpu_mcores": c7_dcpu,
                     "ratio_dcpu": float(e["dcpu_mcores"]) / c7_dcpu if c7_dcpu else None,
                     "e1_drss_mib": float(e["drss_mib"]), "c7_drss_mib": c7_drss,
                     "ratio_drss": float(e["drss_mib"]) / c7_drss if c7_drss else None,
                     "e1_dcpu_rel": float(e["dcpu_rel"]), "c7_dcpu_rel": (float(c["cpu_cores"]) - float(a["cpu_cores"])) / float(a["cpu_cores"]),
                     "e1_drss_rel": float(e["drss_rel"]), "c7_drss_rel": (float(c["rss_max_mib"]) - float(a["rss_max_mib"])) / float(a["rss_max_mib"])})
    if rows:
        with open(os.path.join(out, "c7_agreement_e1.csv"), "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0]))
            w.writeheader()
            for r in rows:
                w.writerow(r)
    return rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    stats, counts, scal = cost(a.runs, a.out)
    summ = safety(a.runs, a.out)
    c7p = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..", "rq5_remedies", "costs_v2c",
                       "results", "cells.csv")
    d7rows = d7(a.out, c7p) if os.path.exists(c7p) else []
    json.dump({"budget_counts": counts, "safety": summ}, open(os.path.join(a.out, "headline_e1.json"), "w"), indent=1)
    print(json.dumps({"budget_counts": counts, "safety": summ}, indent=1)[:4000])


if __name__ == "__main__":
    main()
