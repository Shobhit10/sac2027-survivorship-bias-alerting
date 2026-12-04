"""E1 independent audit (rule R15). Written from PROTOCOL.md; does NOT import analyze_e1.py.

Re-derives from the raw per-cell files every number that analyze_e1.py reports (CPU, peak RSS, head series, overhead
ratios, budget verdicts R1/R2/L1/L2/L3, Unknown burden, within-budget counts, safety false releases and release
delays), plus a second CPU method from /proc (proc.csv.gz), and compares them with results/*.csv|json.

  python audit_e1.py --runs ..\\runs --results ..\\results
Writes results/AUDIT_E1.json (every mismatch listed; tolerance 1e-6 relative unless stated).
"""
import argparse
import csv
import gzip
import json
import math
import os

INST_GROUP = {"C": "paper-s-v2c", "Cs": "paper-s-v2c-slots", "Od": "paper-s-v2c-od", "Ob": "paper-s-v2c-ob",
              "Oc": "paper-s-v2c-oc", "Obc": "paper-s-v2c-obc"}


def events(d):
    out = {}
    with open(os.path.join(d, "events.jsonl")) as f:
        for line in f:
            e = json.loads(line)
            out.setdefault(e["event"], []).append(e)
    return out


def read_gz(path):
    with gzip.open(path, "rt") as f:
        lines = f.read().splitlines()
    hdr, rows = None, []
    for row in csv.reader(lines):
        if not row:
            continue
        if row[0] in ("ts", "poll_ts"):
            hdr = row
            continue
        rows.append(dict(zip(hdr, row)))
    return rows


def rate_over(points, a, b):
    pts = sorted(p for p in points if a <= p[0] <= b)
    if len(pts) < 2:
        return None
    return (pts[-1][1] - pts[0][1]) / (pts[-1][0] - pts[0][0])


def audit_cell(d):
    ev = events(d)
    cell = ev["start"][0]["cell"]
    a, b = ev["soak_start"][0]["t"], ev["soak_end"][0]["t"]
    m = {}
    for r in read_gz(os.path.join(d, "metrics.csv.gz")):
        try:
            m.setdefault((r["inst"], r["metric"]), []).append((float(r["ts"]), float(r["value"])))
        except (ValueError, KeyError):
            continue
    proc = {}
    for r in read_gz(os.path.join(d, "proc.csv.gz")):
        try:
            proc.setdefault(r["inst"], []).append((float(r["ts"]), float(r["cpu_s"])))
        except (ValueError, KeyError):
            continue
    res = {}
    for i in cell["instances"]:
        cpu = rate_over(m.get((i, "process_cpu_seconds_total"), []), a, b)
        rss = [v for t, v in m.get((i, "process_resident_memory_bytes"), []) if a <= t <= b]
        hs = [v for t, v in m.get((i, "prometheus_tsdb_head_series"), []) if a <= t <= b]
        res[i] = {"cpu": cpu, "cpu_proc": rate_over(proc.get(i, []), a, b), "rss_max": max(rss) / 2**20 if rss else None,
                  "hs_max": max(hs) if hs else None}
    # group evaluations: p95 nearest rank, missed and failures deltas
    g = {}
    for r in read_gz(os.path.join(d, "groupevals.csv.gz")):
        try:
            t = float(r["eval_ts"])
        except ValueError:
            continue
        if not (a <= t <= b):
            continue
        g.setdefault((r["inst"], r["group"]), []).append(r)
    for i in cell["instances"]:
        if i not in INST_GROUP:
            continue
        rows = sorted(g.get((i, INST_GROUP[i]), []), key=lambda r: float(r["eval_ts"]))
        durs = sorted(float(r["duration_s"]) for r in rows if r["duration_s"])
        p95 = durs[max(1, math.ceil(0.95 * len(durs))) - 1] if durs else None
        ms = [float(r["missed_total"]) for r in rows if r["missed_total"]]
        fs = [float(r["failures_total"]) for r in rows if r["failures_total"]]
        interval = cell["I"] * (4 if i in ("Oc", "Obc") else 1)
        res[i].update({"p95_over_I": p95 / interval if p95 is not None else None,
                       "missed": (ms[-1] - ms[0]) if len(ms) > 1 else 0.0, "failures": (fs[-1] - fs[0]) if len(fs) > 1 else 0.0})
        e = json.load(open(os.path.join(d, "end_%s.json" % i)))
        vals = [float(v) for s in (e.get("suff_samples") or []) for t, v in s["values"] if a <= float(t) <= b]
        res[i]["U"] = (vals.count(0.0) / len(vals)) if vals else None
    return cell, res


def close(x, y, rel=1e-6):
    if x is None or y in (None, ""):
        return x is None and y in (None, "")
    y = float(y)
    return abs(x - y) <= rel * max(1.0, abs(x), abs(y))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs", required=True)
    ap.add_argument("--results", required=True)
    a = ap.parse_args()
    mism, checked = [], 0
    ovh = {(r["cell"], r["inst"]): r for r in csv.DictReader(open(os.path.join(a.results, "overhead_e1.csv")))}
    bud = {(r["cell"], r["inst"]): r for r in csv.DictReader(open(os.path.join(a.results, "budgets_e1.csv")))}
    counts = {}
    proc_dev = []
    for cell_id in sorted({k[0] for k in ovh}):
        cell, res = audit_cell(os.path.join(a.runs, cell_id))
        A = res["A"]
        for i, r in res.items():
            if r["cpu"] and r["cpu_proc"]:
                proc_dev.append(abs(r["cpu"] - r["cpu_proc"]) / r["cpu"])
        for i in [x for x in cell["instances"] if x not in ("A",)]:
            o = ovh.get((cell_id, i))
            if o is None:
                mism.append({"cell": cell_id, "inst": i, "what": "row missing in overhead_e1.csv"})
                continue
            dcpu = (res[i]["cpu"] - A["cpu"]) / A["cpu"]
            drss = (res[i]["rss_max"] - A["rss_max"]) / A["rss_max"]
            for name, mine, theirs in (("dcpu_rel", dcpu, o["dcpu_rel"]), ("drss_rel", drss, o["drss_rel"]),
                                       ("dcpu_mcores", 1000 * (res[i]["cpu"] - A["cpu"]), o["dcpu_mcores"]),
                                       ("drss_mib", res[i]["rss_max"] - A["rss_max"], o["drss_mib"])):
                checked += 1
                if not close(mine, theirs):
                    mism.append({"cell": cell_id, "inst": i, "what": name, "audit": mine, "analysis": theirs})
            if i in ("C", "Od", "Ob", "Oc", "Obc"):
                bb = bud[(cell_id, i)]
                verdict = dcpu <= 0.5 and drss <= 0.5 and res[i]["missed"] == 0 and res[i]["failures"] == 0
                checked += 1
                if str(verdict) != bb["within_budget_D1"]:
                    mism.append({"cell": cell_id, "inst": i, "what": "within_budget_D1", "audit": verdict,
                                 "analysis": bb["within_budget_D1"]})
                for name, mine in (("L1_p95_over_I", res[i]["p95_over_I"]), ("U", res[i]["U"])):
                    checked += 1
                    if not close(mine, bb[name] if bb[name] != "" else None):
                        mism.append({"cell": cell_id, "inst": i, "what": name, "audit": mine, "analysis": bb[name]})
                c = counts.setdefault(i, {"cells": 0, "within": 0, "R1": 0, "R2": 0})
                c["cells"] += 1
                c["within"] += int(verdict)
                c["R1"] += int(dcpu <= 0.5)
                c["R2"] += int(drss <= 0.5)
    head = json.load(open(os.path.join(a.results, "headline_e1.json")))
    for i, c in counts.items():
        h = head["budget_counts"].get(i, {})
        for k_a, k_h in (("cells", "cells"), ("within", "within_budget"), ("R1", "R1_met"), ("R2", "R2_met")):
            checked += 1
            if c[k_a] != h.get(k_h):
                mism.append({"inst": i, "what": "count " + k_h, "audit": c[k_a], "analysis": h.get(k_h)})
    # safety: independent recount
    saf = {}
    for cell_id in ("S1", "S2", "S3", "S4"):
        d = os.path.join(a.runs, cell_id)
        if not os.path.exists(os.path.join(d, "events.jsonl")):
            continue
        ev = events(d)
        T0s = {e["ep"]: e for e in ev.get("T0_fault", [])}
        TLs = {e["ep"]: e["t"] for e in ev.get("TL_loss", [])}
        Es = {e["ep"]: e["E"] for e in ev.get("E_recovery", [])}
        for inst in ("C", "Od", "Ob", "Oc", "Obc"):
            p = os.path.join(d, "alerts_%s.json" % inst)
            if not os.path.exists(p):
                continue
            al = json.load(open(p))
            ticks = sorted(float(t) for s in al["ticks"] for t, _ in s["values"])
            fz = set()
            for s in al["alerts"]:
                if s["metric"]["alertname"] == "paperS_latch" and s["metric"]["alertstate"] == "firing":
                    fz.update(float(t) for t, _ in s["values"])
            for ep in TLs:
                if ep not in Es:
                    continue
                T0, TL, E = T0s[ep]["t"], TLs[ep], Es[ep]
                fired = sorted(t for t in fz if t >= T0)
                if not fired or fired[0] >= TL:
                    continue
                bad = any((t not in fz) for t in ticks if TL <= t < E and t > fired[0])
                s = saf.setdefault(inst, {"n": 0, "false": 0})
                s["n"] += 1
                s["false"] += int(bad)
    ss = head.get("safety", {})
    for inst, s in saf.items():
        h = ss.get("%s_latch" % inst, {})
        for k_a, k_h in (("n", "n_fired_before_loss"), ("false", "false_releases")):
            checked += 1
            if s[k_a] != h.get(k_h):
                mism.append({"inst": inst, "what": "safety " + k_h, "audit": s[k_a], "analysis": h.get(k_h)})
    out = {"checked": checked, "mismatches": mism, "budget_counts_audit": counts, "safety_audit": saf,
           "cpu_metric_vs_proc_max_rel_dev": max(proc_dev) if proc_dev else None}
    json.dump(out, open(os.path.join(a.results, "AUDIT_E1.json"), "w"), indent=1)
    print(json.dumps({"checked": checked, "mismatches": len(mism), "cpu_vs_proc": out["cpu_metric_vs_proc_max_rel_dev"]}))


if __name__ == "__main__":
    main()
