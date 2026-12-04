"""C7 tables: Markdown tables for RESULTS.md from analyze.py outputs (summary.json, budgets.csv, hourly.csv, probe.json).

  python make_tables.py ..\\results       -> ..\\results\\tables.md
"""
import csv
import json
import os
import sys

GUARD_GROUP = {"B": "paper-s-locked", "C": "paper-s-v2c", "D": "baselines"}
GROUP_FILE = {"B": "locked.rules.yml", "C": "v2c.rules.yml", "D": "baselines.rules.yml"}


def f(x, nd=1, scale=1.0):
    if x is None or x == "":
        return "–"
    try:
        return ("%." + str(nd) + "f") % (float(x) * scale)
    except (TypeError, ValueError):
        return str(x)


def run_label(r):
    c = r["cell"]
    lab = "%s (N %d, B %d, c %g%%/min, s/I %d/%d%s)" % (r["run"], c["N"], c["B"], 100 * c["churn"], c["s"], c["I"],
                                                       ", od %ds" % c["od"] if c.get("od") else "")
    return lab


def main(d):
    S = json.load(open(os.path.join(d, "summary.json")))
    out = []
    out.append("## T1 Absolute cost per instance (soak window)\n")
    out.append("| run | N | B | churn %/min | s/I | inst | CPU (mcores) | RSS max (MiB) | heap max (MiB) | head series max "
               "| series created /min | samples appended /s | WAL (MiB) |")
    out.append("|---|---|---|---|---|---|---|---|---|---|---|---|---|")
    for r in S:
        c = r["cell"]
        for i, s in r["inst"].items():
            drop = " (dropped)" if i in r["dropped"] else ""
            out.append("| %s | %d | %d | %g | %d/%d | %s%s | %s | %s | %s | %s | %s | %s | %s |" % (
                r["run"], c["N"], c["B"], 100 * c["churn"], c["s"], c["I"], i, drop, f(s["cpu_cores"], 1, 1000),
                f(s["rss_max_mib"]), f(s["heap_max_mib"]), f(s["head_series_max"], 0), f(s["series_created_per_min"], 0),
                f(s["samples_per_s"], 0), f(s["wal_mib_end"])))
    out.append("\n## T2 Rule-group evaluation time (every evaluation in the soak; nearest-rank percentiles)\n")
    out.append("| run | inst | group | evaluations | p50 (ms) | p95 (ms) | max (ms) | p95 / interval | missed | failures "
               "| samples read per evaluation (sum over the group's rules) |")
    out.append("|---|---|---|---|---|---|---|---|---|---|---|")
    for r in S:
        I = r["cell"]["I"]
        for i, gs in r["groups"].items():
            for g, v in sorted(gs.items()):
                if "n" not in v:
                    continue
                sr = r.get("samples_read", {}).get(i, {})
                fil = {"public": "public.rules.yml", "paper-s-locked": "locked.rules.yml", "paper-s-v2c": "v2c.rules.yml",
                       "baselines": "baselines.rules.yml"}.get(g)
                tot = sum(v2 for k, v2 in sr.items() if k.startswith(fil + ":")) if sr and fil else None
                out.append("| %s | %s | %s | %d | %s | %s | %s | %s %% | %s | %s | %s |" % (
                    r["run"], i, g, v["n"], f(v["p50_s"], 1, 1000), f(v["p95_s"], 1, 1000), f(v["max_s"], 1, 1000),
                    f(v["p95_s"] / I if v.get("p95_s") is not None else None, 2, 100), f(v.get("missed"), 0),
                    f(v.get("failures"), 0), f(tot, 0)))
    out.append("\n## T3 Overhead against A in the same run (X − A)\n")
    out.append("| run | inst | ΔCPU (mcores) | ΔCPU / A | ΔRSS max (MiB) | ΔRSS / A | Δhead series | Δseries / A "
               "| Δsamples/s |")
    out.append("|---|---|---|---|---|---|---|---|---|")
    for r in S:
        A = r["inst"].get("A")
        if not A:
            continue
        for i in ("A0", "B", "C", "D"):
            X = r["inst"].get(i)
            if not X or i in r["dropped"]:
                continue

            def dd(k, scale=1.0, nd=1):
                if X.get(k) is None or A.get(k) is None:
                    return "–", "–"
                dv = X[k] - A[k]
                return f(dv, nd, scale), (f(dv / A[k], 0, 100) + " %") if A[k] else "–"
            c1, c2 = dd("cpu_cores", 1000)
            m1, m2 = dd("rss_max_mib")
            s1, s2 = dd("head_series_max", 1, 0)
            p1, _ = dd("samples_per_s", 1, 0)
            out.append("| %s | %s | %s | %s | %s | %s | %s | %s | %s |" % (r["run"], i, c1, c2, m1, m2, s1, s2, p1))
    out.append("\n## T4 Unknown burden (fraction of evaluations with suff = 0; no fault anywhere in the soak)\n")
    out.append("| run | N | churn %/min | replacements /min λ | od (s) | inst | U | evaluations | episodes | median episode "
               "(min) | longest (min) |")
    out.append("|---|---|---|---|---|---|---|---|---|---|---|")
    for r in S:
        c = r["cell"]
        for i, u in sorted(r["unknown"].items()):
            if u:
                out.append("| %s | %d | %g | %s | %d | %s | %s | %d | %d | %s | %s |" % (
                    r["run"], c["N"], 100 * c["churn"], f(c["churn"] * c["N"], 2), c.get("od", 0), i,
                    f(u["U"], 3), u["steps"], u["episodes"], f(u["ep_med_min"], 1), f(u["ep_max_min"], 1)))
    out.append("\n## T5 Alerts active in the fault-free soak (fraction of evaluations; any state)\n")
    out.append("| run | inst | alert:state | fraction |")
    out.append("|---|---|---|---|")
    for r in S:
        for i, al in r["alarms"].items():
            for k, v in sorted(al.items()):
                out.append("| %s | %s | %s | %s |" % (r["run"], i, k, f(v, 3)))
    bp = os.path.join(d, "budgets.csv")
    if os.path.exists(bp):
        out.append("\n## T6 Budgets (PROTOCOL.md 7)\n")
        out.append("| run | inst | L1 p95/I | L1 | L2 missed | L3 failures | R1 ΔCPU/A | R1 | R2 ΔRSS/A | R2 | U | U budget |")
        out.append("|---|---|---|---|---|---|---|---|---|---|---|---|")
        for b in csv.DictReader(open(bp)):
            out.append("| %s | %s | %s | %s | %s | %s | %s | %s | %s | %s | %s | %s |" % (
                b["run"], b["inst"], (f(b["L1_p95_frac"], 2, 100) + " %") if b["L1_p95_frac"] else "–", b["L1"] or "–",
                f(b["L2_missed"], 0), f(b["L3_failures"], 0),
                (f(b["R1_cpu_overhead"], 0, 100) + " %") if b["R1_cpu_overhead"] else "–", b["R1"] or "–",
                (f(b["R2_rss_overhead"], 0, 100) + " %") if b["R2_rss_overhead"] else "–", b["R2"] or "–",
                f(b.get("U"), 3), ("%s %s" % (b.get("U_budget") or "", b.get("U_verdict") or "")).strip() or "–"))
    out.append("\n## T7 Per-rule evaluation time, guard groups (mean / p95 ms over the soak)\n")
    out.append("| run | inst | rule | mean (ms) | p95 (ms) | samples read |")
    out.append("|---|---|---|---|---|---|")
    for r in S:
        for i in ("B", "C"):
            rr = r["rules"].get(i, {})
            sr = r.get("samples_read", {}).get(i, {})
            for rule, v in sorted(rr.items(), key=lambda x: -x[1]["mean_s"]):
                if v["group"] != GUARD_GROUP[i]:
                    continue
                out.append("| %s | %s | %s | %s | %s | %s |" % (r["run"], i, rule, f(v["mean_s"], 2, 1000),
                                                              f(v["p95_s"], 2, 1000),
                                                              f(sr.get(GROUP_FILE[i] + ":" + rule), 0)))
    hp = os.path.join(d, "hourly.csv")
    if os.path.exists(hp):
        out.append("\n## T8 Long soak per hour\n")
        rows = list(csv.DictReader(open(hp)))
        out.append("| hour | inst | CPU (mcores) | RSS max (MiB) | head series max | samples/s | WAL (MiB) | compactions "
                   "| guard p95 (ms) | guard max (ms) |")
        out.append("|---|---|---|---|---|---|---|---|---|---|")
        for h in rows:
            out.append("| %s | %s | %s | %s | %s | %s | %s | %s | %s | %s |" % (
                h["hour"], h["inst"], f(h["cpu_cores"], 1, 1000), f(h["rss_max_mib"]), f(h["head_series_max"], 0),
                f(h["samples_per_s"], 0), f(h["wal_mib_end"]), f(h["compactions"], 0), f(h["guard_p95_s"], 1, 1000),
                f(h["guard_max_s"], 1, 1000)))
    open(os.path.join(d, "tables.md"), "w", encoding="utf-8", newline="\n").write("\n".join(out) + "\n")
    print("wrote", os.path.join(d, "tables.md"), len(out), "lines")


if __name__ == "__main__":
    main(sys.argv[1])
