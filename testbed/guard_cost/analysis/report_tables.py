"""C7 report tables and RESULTS.md assembly [15 Oct 2026].

  python report_tables.py <analysis-out-dir> <template.md> <RESULTS.md>

Reads summary.json / cells.csv / budgets.csv / hourly.csv / probe.json / extra.json from <analysis-out-dir>, renders the
compact tables, and replaces every {{NAME}} placeholder of the template. Numbers in RESULTS.md therefore come only from
the analysis outputs (no hand transcription of table cells).
"""
import csv
import json
import os
import re
import sys

GG = {"B": "paper-s-locked", "C": "paper-s-v2c", "D": "baselines"}
SET = {"A0": "(e0) A0 public, no inventory", "A": "(a) A public + inventory", "B": "(b) + locked latch",
       "C": "(c) + v2c", "D": "(d) + baselines"}


def f(x, nd=1, scale=1.0):
    if x is None or x == "" or x == "None":
        return "–"
    try:
        return ("%." + str(nd) + "f") % (float(x) * scale)
    except (TypeError, ValueError):
        return str(x)


def num(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def main(d, tpl, outp):
    S = json.load(open(os.path.join(d, "summary.json")))
    cells = list(csv.DictReader(open(os.path.join(d, "cells.csv"))))
    by = {(c["run"], c["inst"]): c for c in cells}
    T = {}

    # realised grid
    L = ["| run | N requested → run | B | churn %/min | λ = c·N /min | s/I | od (s) | instances | pod RSS peak (MiB) |",
         "|---|---|---|---|---|---|---|---|---|"]
    for r in S:
        c = r["cell"]
        L.append("| %s | %d → %d | %d | %g | %s | %d/%d | %d | %s | %s |" % (
            r["run"], c.get("N_requested", c["N"]), c["N"], c["B"], 100 * c["churn"], f(c["churn"] * c["N"], 2), c["s"],
            c["I"], c.get("od", 0), ",".join(r["instances"]), f(r.get("pod_rss_max_mib"), 0)))
    T["X1_TABLE"] = "\n".join(L)

    # main per-cell table
    L = ["| run (N req→run, B, c %/min, s/I) | set | CPU (mcores) | RSS max (MiB) | heap max (MiB) | head series max "
         "| samples /s | WAL (MiB) | guard group p50 / p95 / max (ms) | p95 / I | missed / failures | U |",
         "|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for r in S:
        c = r["cell"]
        lab = "%s (%d→%d, %d, %g, %d/%d%s)" % (r["run"], c.get("N_requested", c["N"]), c["N"], c["B"], 100 * c["churn"],
                                             c["s"], c["I"], ", od %d s" % c["od"] if c.get("od") else "")
        first = True
        for i in ("A0", "A", "B", "C", "D"):
            if i not in r["inst"]:
                continue
            x = by[(r["run"], i)]
            g = "–"
            pi = "–"
            mf = "–"
            if i in GG:
                g = "%s / %s / %s" % (f(x["guard_p50_s"], 0, 1000), f(x["guard_p95_s"], 0, 1000), f(x["guard_max_s"], 0, 1000))
                pi = (f(num(x["guard_p95_s"]) / c["I"], 2, 100) + " %") if num(x["guard_p95_s"]) is not None else "–"
                mf = "%s / %s" % (f(x["guard_missed"], 0), f(x["guard_failures"], 0))
            L.append("| %s | %s | %s | %s | %s | %s | %s | %s | %s | %s | %s | %s |" % (
                lab if first else "", i, f(x["cpu_cores"], 1, 1000), f(x["rss_max_mib"], 0), f(x["heap_max_mib"], 0),
                f(x["head_series_max"], 0), f(x["samples_per_s"], 0), f(x["wal_mib_end"], 1), g, pi, mf, f(x["U"], 3)))
            first = False
    T["MAIN_TABLE"] = "\n".join(L)

    # overhead table (X - A)
    L = ["| run | set | ΔCPU (mcores) | ΔCPU / A | ΔRSS max (MiB) | ΔRSS / A | Δhead series | Δseries / A | Δsamples /s "
         "| ΔWAL (MiB) |", "|---|---|---|---|---|---|---|---|---|---|"]
    for r in S:
        if "A" not in r["inst"]:
            continue
        A = by[(r["run"], "A")]
        for i in ("A0", "B", "C", "D"):
            if (r["run"], i) not in by:
                continue
            X = by[(r["run"], i)]

            def dd(k, sc=1.0, nd=1):
                a, b = num(A[k]), num(X[k])
                if a is None or b is None:
                    return "–", "–"
                return f(b - a, nd, sc), (f((b - a) / a, 0, 100) + " %") if a else "–"
            c1, c2 = dd("cpu_cores", 1000)
            m1, m2 = dd("rss_max_mib")
            s1, s2 = dd("head_series_max", 1, 0)
            p1, _ = dd("samples_per_s", 1, 0)
            w1, _ = dd("wal_mib_end", 1, 1)
            L.append("| %s | %s | %s | %s | %s | %s | %s | %s | %s | %s |" % (r["run"], i, c1, c2, m1, m2, s1, s2, p1, w1))
    T["OVERHEAD_TABLE"] = "\n".join(L)

    # budgets table
    L = ["| run | set | L1 p95/I | L2 missed | L3 failures | R1 ΔCPU/A | R2 ΔRSS/A | U (budget) |",
         "|---|---|---|---|---|---|---|---|"]
    for b in csv.DictReader(open(os.path.join(d, "budgets.csv"))):
        def v(x, verdict, sc=100, nd=1, suf=" %"):
            if not x:
                return "–"
            return "%s%s %s" % (f(x, nd, sc), suf, "**" + verdict + "**" if verdict.startswith("VIOL") else verdict)
        L.append("| %s | %s | %s | %s %s | %s %s | %s | %s | %s |" % (
            b["run"], b["inst"], v(b["L1_p95_frac"], b["L1"], 100, 2), f(b["L2_missed"], 0), b["L2"], f(b["L3_failures"], 0),
            b["L3"], v(b["R1_cpu_overhead"], b["R1"], 100, 0), v(b["R2_rss_overhead"], b["R2"], 100, 0),
            ("%s (%s %s)" % (f(b["U"], 3), b["U_budget"], "**" + b["U_verdict"] + "**" if b["U_verdict"].startswith("VIOL")
                             else b["U_verdict"])) if b.get("U") else "–"))
    T["BUDGET_TABLE"] = "\n".join(L)

    # budget counts
    ex = json.load(open(os.path.join(d, "extra.json")))
    L = ["| rule set | L1 eval p95 < 10 % I | L2 0 missed | L3 0 failures | R1 ΔCPU/A ≤ 50 % | R2 ΔRSS/A ≤ 50 % "
         "| U0 U ≤ 1 % (churn 0) | U1 U ≤ 10 % (churn) |", "|---|---|---|---|---|---|---|---|"]
    for i in ("B", "C", "D"):
        bc = ex["budget_counts"].get(i, {})
        row = []
        for k in ("L1", "L2", "L3", "R1", "R2", "U0", "U1"):
            x = bc.get(k)
            if not x:
                row.append("–")
            else:
                nm, nv = len(x["met"]), len(x["VIOLATED"])
                row.append("%d met / %d violated" % (nm, nv) if nv else "%d/%d met" % (nm, nm))
        L.append("| %s | %s |" % ({"B": "(b) locked", "C": "(c) v2c", "D": "(d) baselines"}[i], " | ".join(row)))
    T["BUDGET_COUNTS"] = "\n".join(L)

    # unknown table
    L = ["| run | N | churn %/min | λ /min | od (s) | locked U | locked episodes (median / max min) | v2c U "
         "| v2c episodes (median / max min) |", "|---|---|---|---|---|---|---|---|---|"]
    rows = {}
    for r in S:
        base = r["run"].split("__")[0]
        c = r["cell"]
        e = rows.setdefault(base, {"c": c})
        for i in ("B", "C"):
            u = r["unknown"].get(i)
            if u:
                e[i] = u
    for base, e in rows.items():
        c = e["c"]

        def uu(u):
            if not u:
                return "–", "–"
            return f(u["U"], 3), "%d (%s / %s)" % (u["episodes"], f(u["ep_med_min"], 1), f(u["ep_max_min"], 1))
        b1, b2 = uu(e.get("B"))
        c1, c2 = uu(e.get("C"))
        L.append("| %s | %d | %g | %s | %d | %s | %s | %s | %s |" % (base, c["N"], 100 * c["churn"], f(c["churn"] * c["N"], 2),
                                                               c.get("od", 0), b1, b2, c1, c2))
    T["UNKNOWN_TABLE"] = "\n".join(L)

    # grid effects (per pod normalised) [post hoc normalisation]
    L = ["| run | N | B | c %/min | s/I | guard | guard p50 (ms) | p50 per pod (ms) | ΔCPU per pod (µcores) "
         "| ΔRSS per pod (KiB) | Δseries per pod | samples read per eval |", "|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for r in S:
        c = r["cell"]
        n = c["N"]
        for i in ("B", "C"):
            if (r["run"], i) not in by or (r["run"], "A") not in by:
                continue
            X, A = by[(r["run"], i)], by[(r["run"], "A")]
            p50 = num(X["guard_p50_s"])
            L.append("| %s | %d | %d | %g | %d/%d | %s | %s | %s | %s | %s | %s | %s |" % (
                r["run"], n, c["B"], 100 * c["churn"], c["s"], c["I"], i, f(p50, 0, 1000), f(p50 / n if p50 else None, 2, 1000),
                f((num(X["cpu_cores"]) - num(A["cpu_cores"])) / n, 0, 1e6), f((num(X["rss_max_mib"]) - num(A["rss_max_mib"])) / n, 0, 1024),
                f((num(X["head_series_max"]) - num(A["head_series_max"])) / n, 1), f(X["guard_samples_read"], 0)))
    T["GRID_TABLE"] = "\n".join(L)

    # hourly
    hp = os.path.join(d, "hourly.csv")
    if os.path.exists(hp):
        L = ["| hour | set | CPU (mcores) | RSS max (MiB) | heap max (MiB) | head series max | samples /s | WAL end (MiB) "
             "| compactions | guard p95 (ms) | guard max (ms) |", "|---|---|---|---|---|---|---|---|---|---|---|"]
        for h in csv.DictReader(open(hp)):
            L.append("| %s | %s | %s | %s | %s | %s | %s | %s | %s | %s | %s |" % (
                h["hour"], h["inst"], f(h["cpu_cores"], 1, 1000), f(h["rss_max_mib"], 0), f(h["heap_max_mib"], 0),
                f(h["head_series_max"], 0), f(h["samples_per_s"], 0), f(h["wal_mib_end"], 1), f(h["compactions"], 0),
                f(h["guard_p95_s"], 0, 1000), f(h["guard_max_s"], 0, 1000)))
        T["HOURLY_TABLE"] = "\n".join(L)
    else:
        T["HOURLY_TABLE"] = "(not available)"

    # L1 repeat and truncations (extra.json)
    l1 = ex.get("L1")
    if l1:
        g01 = [r for r in S if r["run"] == "G01_center"][0]
        L = ["| set | measure | G01_center (seed 101) | L1 first 30 min (seed 201) | rel. diff |", "|---|---|---|---|---|"]
        for i in ("A", "C"):
            G = g01["inst"][i]
            F = l1["first30"][i]
            for k, sc, nd, lab in (("cpu_cores", 1000, 1, "CPU (mcores)"), ("rss_max_mib", 1, 1, "RSS max (MiB)"),
                                   ("heap_max_mib", 1, 1, "heap max (MiB)"), ("head_series_max", 1, 0, "head series max"),
                                   ("samples_per_s", 1, 0, "samples /s")):
                a, b = G.get(k), F.get(k)
                L.append("| %s | %s | %s | %s | %s |" % (i, lab, f(a, nd, sc), f(b, nd, sc),
                                                        (f((b - a) / a, 0, 100) + " %") if a and b is not None else "–"))
            for g in ("public", GG.get(i)):
                if not g:
                    continue
                Gg = g01["groups"][i].get(g, {})
                Fg = F.get("grp_" + g, {})
                for k in ("p50_s", "p95_s"):
                    a, b = Gg.get(k), Fg.get(k)
                    L.append("| %s | %s group %s (ms) | %s | %s | %s |" % (i, g, k[:3], f(a, 0, 1000), f(b, 0, 1000),
                                                                          (f((b - a) / a, 0, 100) + " %") if a and b else "–"))
        T["REPEAT_TABLE"] = "\n".join(L)
        L = ["| set | head truncations | WAL truncations | compactions | persisted blocks at soak end (MiB) |",
             "|---|---|---|---|---|"]
        for i, t in l1["truncations"].items():
            L.append("| %s | %s | %s | %s | %s |" % (i, f(t["prometheus_tsdb_head_truncations_total"], 0),
                                                  f(t["prometheus_tsdb_wal_truncations_total"], 0),
                                                  f(t["prometheus_tsdb_compactions_total"], 0), f(t["blocks_mib_end"], 1)))
        T["TRUNC_TABLE"] = "\n".join(L)
    else:
        T["REPEAT_TABLE"] = T["TRUNC_TABLE"] = "(not available)"

    # probe
    pp = os.path.join(d, "probe.json")
    if os.path.exists(pp):
        L = ["| episode | fault / loss / restarts (s from episode start) | set | alert | first firing (s) | last firing (s) "
             "| firing gaps (s) |", "|---|---|---|---|---|---|---|"]
        for p in json.load(open(pp)):
            for e in p["episodes"]:
                T0 = e["T"]
                desc = "fault %d–%d; loss %s; restarts %s" % (
                    e["fault"][0] - T0, e["fault"][1] - T0,
                    ("%d–%d" % (e["loss"][0] - T0, e["loss"][1] - T0)) if e["loss"] else "none",
                    ", ".join("%d (outage req. %d)" % (a - T0, o) for a, o in e["restarts"]) or "none")
                first = True
                for i, al in sorted(e["inst"].items()):
                    for name in ("paperS_H3q_dest", "paperS_latch", "paperS_latch_hold", "paperS_unknown",
                                 "paperS_insufficient"):
                        v = al.get(name)
                        if v is None:
                            L.append("| %s | %s | %s | %s | never | never | – |" % (e["name"] if first else "", desc if first else "",
                                                                                 i, name))
                        else:
                            L.append("| %s | %s | %s | %s | %s | %s | %s |" % (
                                e["name"] if first else "", desc if first else "", i, name, f(v["first_firing_s"], 0) if v["first_firing_s"] is not None else "pending only",
                                f(v["last_firing_s"], 0), "; ".join("%d–%d" % (x, y) for x, y in v["firing_gaps_s"]) or "none"))
                        first = False
        T["PROBE_TABLE"] = "\n".join(L)
        L = ["| event | t (UTC) | details |", "|---|---|---|"]
        import datetime as dt
        for p in json.load(open(pp)):
            for e in p["restarts"]:
                L.append("| %s | %s | %s |" % (e["event"], dt.datetime.fromtimestamp(e["t"], dt.timezone.utc).strftime("%H:%M:%S"),
                                               json.dumps({k: v for k, v in e.items() if k not in ("event", "t")})[:400]))
        T["PROBE_RESTARTS"] = "\n".join(L)
    else:
        T["PROBE_TABLE"] = T["PROBE_RESTARTS"] = "(not available)"

    txt = open(tpl, encoding="utf-8").read()
    missing = []

    def rep(m):
        k = m.group(1)
        if k in T:
            return T[k]
        missing.append(k)
        return m.group(0)
    txt = re.sub(r"\{\{([A-Z0-9_]+)\}\}", rep, txt)
    open(outp, "w", encoding="utf-8", newline="\n").write(txt)
    print("wrote", outp, "tables:", sorted(T), "unresolved:", missing)


if __name__ == "__main__":
    main(*sys.argv[1:4])
