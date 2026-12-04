"""C7 extra tables [15 Oct 2026; descriptive, from the same raw data as analyze.py].

Adds the PROTOCOL.md section-5 measures that analyze.py stores in summary.json but make_tables.py does not print, plus
the realised-grid views, the L1 drift/repeat, and the section-6 probe timeline.

  python extra.py <analysis-out-dir> <raw-run-dir>      -> <analysis-out-dir>/extra_tables.md, cells.csv, extra.json

Items marked [post hoc] in the output are not pre-stated in PROTOCOL.md (fit of the scaling law, normalised costs,
ratio views for the laptop context).
"""
import csv
import json
import math
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import analyze as an  # noqa: E402

GG = {"B": "paper-s-locked", "C": "paper-s-v2c", "D": "baselines"}
GF = {"public": "public.rules.yml", "paper-s-locked": "locked.rules.yml", "paper-s-v2c": "v2c.rules.yml",
      "baselines": "baselines.rules.yml"}


def f(x, nd=1, scale=1.0):
    if x is None or x == "":
        return "–"
    try:
        return ("%." + str(nd) + "f") % (float(x) * scale)
    except (TypeError, ValueError):
        return str(x)


def jget(d, key):
    """value of the single-series instant result keyed by a JSON metric string containing `key`."""
    for k, v in (d or {}).items():
        if key in k:
            return v
    return None


def sr_sum(r, i, g):
    sr = r.get("samples_read", {}).get(i, {})
    fil = GF.get(g)
    if not sr or not fil:
        return None
    return sum(v for k, v in sr.items() if k.startswith(fil + ":"))


def linfit(xs, ys):
    n = len(xs)
    mx, my = sum(xs) / n, sum(ys) / n
    sxx = sum((x - mx) ** 2 for x in xs)
    sxy = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    b = sxy / sxx
    a = my - b * mx
    ss = sum((y - my) ** 2 for y in ys)
    sr = sum((y - a - b * x) ** 2 for x, y in zip(xs, ys))
    return a, b, 1 - sr / ss if ss else None


def l1_views(raw, name, res):
    """L1: first-30-min window (repeat of G01) and per-hour truncations."""
    d = os.path.join(raw, name)
    meta, ev = an.load_run(d)
    a, b = an.window(meta, ev)
    allrows = an.rows(os.path.join(d, "metrics.csv.gz"))
    S = an.series_by(allrows, a, a + 1800)
    first = {i: an.inst_stats(S, i) for i in meta["instances"]}
    ge = an.rows(os.path.join(d, "groupevals.csv.gz"))
    for i in meta["instances"]:
        for g in ("public", GG.get(i)):
            xs = [float(r["duration_s"]) for r in ge if r["inst"] == i and r["group"] == g and r["duration_s"]
                  and a <= float(r["eval_ts"]) <= a + 1800]
            if xs:
                first[i]["grp_" + g] = {"n": len(xs), "p50_s": an.pct(xs, 50), "p95_s": an.pct(xs, 95), "max_s": max(xs)}
    Sall = an.series_by(allrows, a, b)
    trunc = {}
    for i in meta["instances"]:
        trunc[i] = {m: an.delta(Sall.get((i, m, ""), [])) for m in (
            "prometheus_tsdb_head_truncations_total", "prometheus_tsdb_wal_truncations_total",
            "prometheus_tsdb_compactions_total")}
        trunc[i]["blocks_mib_end"] = res["inst"][i].get("blocks_mib_end")
    return {"window": [a, b], "first30": first, "truncations": trunc}


def intervals(ts, gap=7.5):
    out = []
    for t in sorted(ts):
        if out and t - out[-1][1] <= gap:
            out[-1][1] = t
        else:
            out.append([t, t])
    return out


def probe_detail(d):
    """PROTOCOL.md 6 outcome: firing/pending intervals per alert and episode, restart/outage durations,
    slots_seen / up / expected counts just before each kill and just after the instance is back."""
    pp = os.path.join(d, "probe_plan.json")
    if not os.path.exists(pp):
        return None
    plan = json.load(open(pp))
    ev = [json.loads(x) for x in open(os.path.join(d, "events.jsonl")) if x.strip()]
    pj = {}
    for i in ("A", "B", "C", "D"):
        p = os.path.join(d, "probe_%s.json" % i)
        if os.path.exists(p):
            pj[i] = json.load(open(p))

    def series(i, expr):
        res = pj.get(i, {}).get(expr)
        if not isinstance(res, list) or not res:
            return []
        return [(float(t), float(v)) for t, v in res[0]["values"]]
    out = {"episodes": [], "restarts": []}
    for name, T, length, fault_end, loss, restarts in plan["plan"]:
        e = {"name": name, "T": T, "len": length, "fault": [0, fault_end], "loss": list(loss) if loss else None,
             "restarts": restarts, "inst": {}}
        for i, j in pj.items():
            res = j.get("ALERTS")
            al = {}
            if isinstance(res, list):
                for s_ in res:
                    m = s_["metric"]
                    ts = [float(t) for t, _ in s_["values"] if T <= float(t) <= T + length]
                    if ts:
                        al.setdefault(m.get("alertname"), {})[m.get("alertstate")] = [
                            [round(a - T), round(b - T)] for a, b in intervals(ts)]
            suff0 = [t for t, v in series(i, "paperS:catalogue_suff") if T <= t <= T + length and v == 0]
            if suff0:
                al["suff==0"] = {"": [[round(a - T), round(b - T)] for a, b in intervals(suff0)]}
            e["inst"][i] = al
        out["episodes"].append(e)
    kills = [x for x in ev if x["event"] == "probe_kill"]
    backs = [x for x in ev if x["event"] == "probe_back"]
    for b in backs:
        for i, r in b.get("restarts", {}).items():
            tk, tr = r.get("t_kill"), r.get("t_ready")
            row = {"inst": i, "t_kill": tk, "t_ready": tr, "outage_s": r.get("outage_s"), "outage_req": r.get("outage_req")}
            for expr, key in (("count(paperS:catalogue_slots_seen)", "slots_seen"), ("paperS:catalogue_up_count", "up"),
                              ("paperS:catalogue_expected_count", "expected")):
                s_ = series(i, expr)
                before = [v for t, v in s_ if t < tk]
                after = [v for t, v in s_ if tr and t > tr]
                row[key + "_before"] = before[-1] if before else None
                row[key + "_after_first"] = after[0] if after else None
                row[key + "_after_max"] = max(after[:60]) if after else None
            out["restarts"].append(row)
    out["kills"] = kills
    return out


def main(out, raw):
    S = json.load(open(os.path.join(out, "summary.json")))
    L = []
    cells = []
    for r in S:
        c = r["cell"]
        for i, s in r["inst"].items():
            row = {"run": r["run"], "N_requested": c.get("N_requested", c["N"]), "N": c["N"], "B": c["B"],
                   "churn_per_min": c["churn"], "lambda_per_min": c["churn"] * c["N"], "s": c["s"], "I": c["I"],
                   "od": c.get("od", 0), "inst": i, "dropped": i in r["dropped"]}
            row.update({k: s.get(k) for k in ("cpu_cores", "rss_med_mib", "rss_max_mib", "heap_med_mib", "heap_max_mib",
                                              "head_series_end", "head_series_max", "series_created_per_min",
                                              "samples_per_s", "wal_mib_end", "head_chunks_mib_end", "compactions")})
            row["cpu_cores_proc"] = r["proc"].get(i, {}).get("cpu_cores")
            row["rss_max_mib_proc"] = r["proc"].get(i, {}).get("rss_max_mib")
            for g in ("public", GG.get(i)):
                if not g:
                    continue
                v = r["groups"].get(i, {}).get(g, {})
                pre = "pub_" if g == "public" else "guard_"
                for k in ("n", "p50_s", "p95_s", "max_s", "mean_s", "core_mean_s", "samples_med", "missed", "failures"):
                    row[pre + k] = v.get(k)
                row[pre + "samples_read"] = sr_sum(r, i, g)
            row["plain_rule_samples_read"] = r.get("samples_read", {}).get(i, {}).get("public.rules.yml:paperS_H3q_dest")
            u = r["unknown"].get(i) or {}
            row.update({"U": u.get("U"), "U_episodes": u.get("episodes"), "U_ep_med_min": u.get("ep_med_min"),
                        "U_ep_max_min": u.get("ep_max_min")})
            sc = r["scrape"].get(i, {})
            for job, tag in (("istio-pods-by-annotation", "istio"), ("kube-state-metrics", "ksm")):
                q95 = [v for k, v in sc.items() if k.startswith("max by (job) (quantile_over_time") for kk, v in
                       v.items() if job in kk]
                mx = [v for k, v in sc.items() if k.startswith("max by (job) (max_over_time") for kk, v in v.items()
                      if job in kk]
                smp = [v for k, v in sc.items() if k.startswith("sum by (job) (scrape_samples_scraped)") for kk, v in
                       v.items() if job in kk]
                upn = [v for k, v in sc.items() if k.startswith("count by (job) (up)") for kk, v in v.items() if job in kk]
                row["scrape_%s_p95_s" % tag] = q95[0] if q95 else None
                row["scrape_%s_max_s" % tag] = mx[0] if mx else None
                row["scrape_%s_targets" % tag] = upn[0] if upn else None
                row["scrape_%s_samples_per_scrape" % tag] = (smp[0] / upn[0]) if smp and upn and upn[0] else None
            names = [v for k, v in sc.items() if k.startswith("count by (__name__)")]
            names = names[0] if names else {}
            row["rec_series_total"] = sum(names.values()) if names else None
            row["slots_seen_series"] = jget(names, "slots_seen")
            row["coverage_min_series"] = jget(names, "coverage_min")
            e = r["end"].get(i, {})
            du = e.get("du") or {}
            row["du_wal_mib"] = du.get("wal", 0) / 2**20 if du else None
            row["du_total_mib"] = sum(v for v in du.values() if isinstance(v, (int, float))) / 2**20 if du else None
            hd = e.get("head") or {}
            row["head_numSeries_end"] = hd.get("numSeries")
            row["head_chunkCount_end"] = hd.get("chunkCount")
            row["pod_rss_max_mib"] = r.get("pod_rss_max_mib")
            cells.append(row)
    keys = list(cells[0].keys())
    for c in cells:
        for k in c:
            if k not in keys:
                keys.append(k)
    with open(os.path.join(out, "cells.csv"), "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=keys)
        w.writeheader()
        for c in cells:
            w.writerow(c)
    by = {(c["run"], c["inst"]): c for c in cells}
    runs = [r["run"] for r in S]

    # ---- X1 realised grid
    L.append("## X1 Realised grid (requested vs run; PROTOCOL.md 4.4 scale-downs, AMENDMENTS A2)\n")
    L.append("| run | N requested → run | B | churn %/min | λ = c·N /min | s/I | od (s) | instances | pod RSS max (MiB) |")
    L.append("|---|---|---|---|---|---|---|---|---|")
    for r in S:
        c = r["cell"]
        L.append("| %s | %d → %d | %d | %g | %s | %d/%d | %d | %s | %s |" % (
            r["run"], c.get("N_requested", c["N"]), c["N"], c["B"], 100 * c["churn"], f(c["churn"] * c["N"], 2),
            c["s"], c["I"], c.get("od", 0), ",".join(r["instances"]) + (" (dropped %s)" % ",".join(r["dropped"]) if
                                                                          r["dropped"] else ""),
            f(r.get("pod_rss_max_mib"), 0)))

    # ---- X2 CPU cross-check
    L.append("\n## X2 CPU and RSS cross-check: Prometheus self-metrics vs /proc of the same process (soak window)\n")
    L.append("| run | inst | CPU self (mcores) | CPU /proc (mcores) | rel. diff | RSS max self (MiB) | RSS max /proc (MiB) |")
    L.append("|---|---|---|---|---|---|---|")
    worst = 0.0
    for c in cells:
        a, b = c["cpu_cores"], c["cpu_cores_proc"]
        rd = abs(a - b) / a if a and b is not None else None
        if rd is not None:
            worst = max(worst, rd)
        L.append("| %s | %s | %s | %s | %s | %s | %s |" % (c["run"], c["inst"], f(a, 1, 1000), f(b, 1, 1000),
                                                         (f(rd, 1, 100) + " %") if rd is not None else "–",
                                                         f(c["rss_max_mib"]), f(c["rss_max_mib_proc"])))
    L.append("\nLargest relative CPU difference: %.1f %%." % (100 * worst))

    # ---- X3 exporter / agent processes
    L.append("\n## X3 Harness processes in the same pod (soak window; not part of any rule set)\n")
    L.append("| run | process | CPU (mcores) | RSS max (MiB) |")
    L.append("|---|---|---|---|")
    for r in S:
        for p, v in sorted(r["proc"].items()):
            if p in r["instances"]:
                continue
            L.append("| %s | %s | %s | %s |" % (r["run"], p, f(v.get("cpu_cores"), 1, 1000), f(v.get("rss_max_mib"))))

    # ---- X4 scrape
    L.append("\n## X4 Scrape (soak window; per instance; p95/max of scrape_duration_seconds, samples per scrape)\n")
    L.append("| run | inst | istio targets | istio p95 (ms) | istio max (ms) | istio samples/scrape | ksm p95 (ms) | ksm max (ms) "
             "| ksm samples/scrape |")
    L.append("|---|---|---|---|---|---|---|---|---|")
    for c in cells:
        L.append("| %s | %s | %s | %s | %s | %s | %s | %s | %s |" % (
            c["run"], c["inst"], f(c["scrape_istio_targets"], 0), f(c["scrape_istio_p95_s"], 1, 1000),
            f(c["scrape_istio_max_s"], 1, 1000), f(c["scrape_istio_samples_per_scrape"], 1),
            f(c["scrape_ksm_p95_s"], 1, 1000), f(c["scrape_ksm_max_s"], 1, 1000),
            f(c["scrape_ksm_samples_per_scrape"], 0)))

    # ---- X5 storage
    L.append("\n## X5 Storage at soak end (WAL and head-chunk self-metrics; data-directory `du`; head stats)\n")
    L.append("| run | inst | WAL (MiB) | head chunks (MiB) | du data dir (MiB) | head series (TSDB status) | head chunks (count) |")
    L.append("|---|---|---|---|---|---|---|")
    for c in cells:
        L.append("| %s | %s | %s | %s | %s | %s | %s |" % (c["run"], c["inst"], f(c["wal_mib_end"], 2),
                                                         f(c["head_chunks_mib_end"], 2), f(c["du_total_mib"], 2),
                                                         f(c["head_numSeries_end"], 0), f(c["head_chunkCount_end"], 0)))

    # ---- X6 recorded series and slots_seen vs 3*B*N
    L.append("\n## X6 Guard series at soak end: recorded series by name (count) and `slots_seen` vs 3·B·N\n")
    L.append("| run | inst | recorded paperS:/pub: series | slots_seen | 3·B·N | slots_seen / (3·B·N) | coverage_min series |")
    L.append("|---|---|---|---|---|---|---|")
    for c in cells:
        if c["inst"] not in ("B", "C"):
            continue
        tb = 3 * c["B"] * c["N"]
        L.append("| %s | %s | %s | %s | %d | %s | %s |" % (
            c["run"], c["inst"], f(c["rec_series_total"], 0), f(c["slots_seen_series"], 0), tb,
            f((c["slots_seen_series"] or 0) / tb if c["slots_seen_series"] else None, 2), f(c["coverage_min_series"], 0)))

    # ---- X7 laptop-comparable ratios [post hoc view]
    L.append("\n## X7 Ratios comparable in kind with the laptop benchmark [post hoc view; context only, never pooled]\n")
    L.append("Samples read = engine `totalQueryableSamples` at the soak end (AMENDMENTS A1, median of 3). Plain = "
             "`paperS_H3q_dest` alone. Group-time ratio = guard-group p50 / public-group p50 in the same instance.\n")
    L.append("| run | inst | plain samples | guard-group samples | samples ratio | guard p50 (ms) | public p50 (ms) | time ratio "
             "| v2c core share of group time |")
    L.append("|---|---|---|---|---|---|---|---|---|")
    ratios = {"B": [], "C": []}
    for c in cells:
        if c["inst"] not in ("B", "C"):
            continue
        pl, gs = c["plain_rule_samples_read"], c["guard_samples_read"]
        sr = gs / pl if pl and gs else None
        tr = c["guard_p50_s"] / c["pub_p50_s"] if c.get("guard_p50_s") and c.get("pub_p50_s") else None
        if sr:
            ratios[c["inst"]].append((sr, tr))
        core = c["guard_core_mean_s"] / c["guard_mean_s"] if c.get("guard_core_mean_s") and c.get("guard_mean_s") else None
        L.append("| %s | %s | %s | %s | %s× | %s | %s | %s× | %s |" % (
            c["run"], c["inst"], f(pl, 0), f(gs, 0), f(sr, 2), f(c.get("guard_p50_s"), 1, 1000),
            f(c.get("pub_p50_s"), 1, 1000), f(tr, 1), (f(core, 0, 100) + " %") if core else "–"))
    for i in ("B", "C"):
        xs = sorted(x for x, _ in ratios[i])
        ts = sorted(t for _, t in ratios[i] if t)
        if xs:
            L.append("\n%s: samples ratio median %.2f× (range %.2f–%.2f); time ratio median %.1f× (range %.1f–%.1f)." % (
                {"B": "locked (B)", "C": "v2c (C)"}[i], xs[len(xs) // 2], xs[0], xs[-1], ts[len(ts) // 2], ts[0], ts[-1]))

    # ---- X8 scaling fit [post hoc]
    L.append("\n## X8 Guard-group evaluation time vs evidence read [post hoc fit; descriptive]\n")
    L.append("x = guard-group samples read per evaluation (engine count, A1); y = group p50. Log–log least squares over "
             "every grid run (one point per run and guard).\n")
    L.append("| guard | runs | exponent | R² | µs per 1,000 samples (median of y/x) |")
    L.append("|---|---|---|---|---|")
    fits = {}
    for i in ("B", "C"):
        pts = [(c["guard_samples_read"], c["guard_p50_s"]) for c in cells if c["inst"] == i and c.get("guard_samples_read")
               and c.get("guard_p50_s") and not c["run"].startswith("L1")]
        if len(pts) >= 3:
            a, b, r2 = linfit([math.log(x) for x, _ in pts], [math.log(y) for _, y in pts])
            per = sorted(y / x * 1e9 for x, y in pts)
            fits[i] = {"n": len(pts), "exponent": b, "r2": r2, "us_per_1k": per[len(per) // 2]}
            L.append("| %s | %d | %.2f | %.3f | %.1f |" % (i, len(pts), b, r2, per[len(per) // 2]))

    # ---- X9 oracle and baselines
    L.append("\n## X9 Oracle ingest (A − A0) and matched baselines (D − A), runs with all five instances\n")
    L.append("| run | N | Δseries A−A0 | per pod | ΔCPU A−A0 (mcores) | ΔRSS A−A0 (MiB) | ΔCPU D−A (mcores) | ΔRSS D−A (MiB) "
             "| D group p95 (ms) |")
    L.append("|---|---|---|---|---|---|---|---|---|")
    for r in S:
        if "A0" not in r["inst"]:
            continue
        A0, A, D = r["inst"]["A0"], r["inst"]["A"], r["inst"].get("D", {})
        n = r["cell"]["N"]
        ds = A["head_series_max"] - A0["head_series_max"]
        dg = r["groups"].get("D", {}).get("baselines", {})
        L.append("| %s | %d | %d | %.1f | %s | %s | %s | %s | %s |" % (
            r["run"], n, ds, ds / n, f(A["cpu_cores"] - A0["cpu_cores"], 1, 1000), f(A["rss_max_mib"] - A0["rss_max_mib"]),
            f(D.get("cpu_cores", 0) - A["cpu_cores"], 1, 1000) if D else "–",
            f(D.get("rss_max_mib", 0) - A["rss_max_mib"]) if D else "–", f(dg.get("p95_s"), 1, 1000)))

    # ---- X14 A repeated across the sequential sub-runs of a split cell (same seed, identical workload) [post hoc view]
    L.append("\n## X14 Run-to-run variation from instance A of split cells (sub-run 1 vs 2: same seed and workload, "
             "sequential) [post hoc view]\n")
    L.append("| cell | CPU s1 / s2 (mcores) | RSS max s1 / s2 (MiB) | heap max s1 / s2 (MiB) | head series s1 / s2 | public p50 s1 / s2 (ms) "
             "| public p95 s1 / s2 (ms) | largest rel. diff |")
    L.append("|---|---|---|---|---|---|---|---|")
    reps = []
    for r in S:
        if not r["run"].endswith("__s1"):
            continue
        r2 = [x for x in S if x["run"] == r["run"][:-1] + "2"]
        if not r2:
            continue
        a1, a2 = by[(r["run"], "A")], by[(r2[0]["run"], "A")]
        ds = []
        cols = []
        for k, sc, nd in (("cpu_cores", 1000, 1), ("rss_max_mib", 1, 0), ("heap_max_mib", 1, 0), ("head_series_max", 1, 0),
                          ("pub_p50_s", 1000, 0), ("pub_p95_s", 1000, 0)):
            x1, x2 = a1.get(k), a2.get(k)
            cols.append("%s / %s" % (f(x1, nd, sc), f(x2, nd, sc)))
            if x1 and x2:
                ds.append(abs(x2 - x1) / ((x1 + x2) / 2))
        reps.append(max(ds))
        L.append("| %s | %s | %s |" % (r["run"][:-4], " | ".join(cols), f(max(ds), 0, 100) + " %"))

    # ---- X9b memory fit rule: predicted (P0 calibration) vs measured RSS max
    L.append("\n## X9b Memory model check: predicted RSS (fit rule, P0 calibration) vs measured RSS max\n")
    L.append("| run | inst | predicted (MiB) | measured max (MiB) | measured / predicted |")
    L.append("|---|---|---|---|---|")
    pm = []
    for r in S:
        evp = os.path.join(raw, r["run"], "events.jsonl")
        if not os.path.exists(evp):
            continue
        plan = [json.loads(x) for x in open(evp) if '"event": "plan"' in x]
        if not plan:
            continue
        for i, p in plan[0].get("predicted_rss_mib", {}).items():
            m = r["inst"].get(i, {}).get("rss_max_mib")
            if m:
                pm.append(m / p)
            L.append("| %s | %s | %s | %s | %s |" % (r["run"], i, f(p), f(m), f(m / p if m else None, 2)))
    if pm:
        pm.sort()
        L.append("\nmeasured / predicted: median %.2f, range %.2f–%.2f (n = %d)." % (pm[len(pm) // 2], pm[0], pm[-1], len(pm)))

    # ---- X9c alerts active in the fault-free soak, union per instance
    WATCH = ("paperS_H3q_dest", "paperS_latch", "paperS_latch_hold", "paperS_H3q_src", "paperS_H2_gate", "paperS_kff5m",
             "Bl_oracle_gap", "Bl_coverage_low", "Bl_cov_latch", "Pub_error_ratio")
    L.append("\n## X9c False alarms in the fault-free soaks (fraction of evaluations with any watched alert pending or "
             "firing; PROTOCOL.md 5)\n")
    L.append("Watched: " + ", ".join(WATCH) + ". `Pub_target_down` (up == 0 for 5m) and the Unknown alerts "
             "(`paperS_insufficient`, `paperS_unknown`) are reported separately in T5/T4.\n")
    L.append("| run | inst | evaluations | any watched pending | any watched firing | alerts seen |")
    L.append("|---|---|---|---|---|---|")
    fa = {}
    for r in S:
        a, b = r["window"]
        step = r["cell"]["I"]
        n = int((b - a) // step) + 1
        for i in r["instances"]:
            p = os.path.join(raw, r["run"], "end_%s.json" % i)
            if not os.path.exists(p):
                continue
            res = json.load(open(p)).get("range", {}).get("count by (alertname, alertstate) (ALERTS)")
            pend, fire, seen = set(), set(), set()
            if isinstance(res, list):
                for s_ in res:
                    m = s_["metric"]
                    if m.get("alertname") not in WATCH:
                        continue
                    seen.add("%s:%s" % (m.get("alertname"), m.get("alertstate")))
                    for t, _ in s_["values"]:
                        (fire if m.get("alertstate") == "firing" else pend).add(float(t))
            fa[(r["run"], i)] = (len(pend) / n, len(fire) / n)
            L.append("| %s | %s | %d | %s | %s | %s |" % (r["run"], i, n, f(len(pend) / n, 3), f(len(fire) / n, 3),
                                                       ", ".join(sorted(seen)) or "none"))

    # ---- X0 budget verdict counts
    bp = os.path.join(out, "budgets.csv")
    bsum = {}
    if os.path.exists(bp):
        for b in csv.DictReader(open(bp)):
            for k in ("L1", "L2", "L3", "R1", "R2", "U_verdict"):
                v = (b.get(k) or "").strip()
                if not v:
                    continue
                kk = k if k != "U_verdict" else b.get("U_budget")
                d_ = bsum.setdefault(b["inst"], {}).setdefault(kk, {"met": [], "VIOLATED": []})
                d_["met" if v.startswith("met") else "VIOLATED"].append(b["run"] + (" (marginal)" if "marginal" in v else ""))
        L.insert(0, "## X0 Budget verdicts per rule set (PROTOCOL.md 7; count of runs; marginal = within ±20 % of the "
                    "threshold)\n")
        L.insert(1, "| rule set | budget | met | violated | violated runs |")
        L.insert(2, "|---|---|---|---|---|")
        k_ = 3
        for i in ("B", "C", "D"):
            for kk in ("L1", "L2", "L3", "R1", "R2", "U0", "U1"):
                d_ = bsum.get(i, {}).get(kk)
                if not d_:
                    continue
                L.insert(k_, "| %s | %s | %d | %d | %s |" % ({"B": "(b) locked", "C": "(c) v2c", "D": "(d) baselines"}[i],
                                                           kk, len(d_["met"]), len(d_["VIOLATED"]),
                                                           ", ".join(d_["VIOLATED"]) or "–"))
                k_ += 1
        L.insert(k_, "")
    extra = {"fits": fits, "cpu_crosscheck_worst_rel": worst, "budget_counts": bsum,
             "rss_measured_over_predicted": [pm[len(pm) // 2], pm[0], pm[-1]] if pm else None,
             "false_alarms": {"%s/%s" % k: v for k, v in fa.items()}}
    # ---- L1 views
    l1 = [r for r in S if r["run"].startswith("L1")]
    if l1 and os.path.isdir(os.path.join(raw, l1[0]["run"])):
        v = l1_views(raw, l1[0]["run"], l1[0])
        extra["L1"] = v
        g01 = [r for r in S if r["run"] == "G01_center"]
        L.append("\n## X10 Run-to-run repeat: G01_center (seed 101) vs the first 30 min of L1 (seed 201), same cell "
                 "(N 100, B 20, c 1 %/min, 30/30)\n")
        L.append("| inst | metric | G01 | L1 first 30 min | rel. diff |")
        L.append("|---|---|---|---|---|")
        for i in ("A", "C"):
            if not g01 or i not in g01[0]["inst"]:
                continue
            G = g01[0]["inst"][i]
            F = v["first30"][i]
            for k, sc, nd in (("cpu_cores", 1000, 1), ("rss_max_mib", 1, 1), ("heap_max_mib", 1, 1),
                              ("head_series_max", 1, 0), ("samples_per_s", 1, 0), ("wal_mib_end", 1, 2)):
                a_, b_ = G.get(k), F.get(k)
                L.append("| %s | %s | %s | %s | %s |" % (i, k, f(a_, nd, sc), f(b_, nd, sc),
                                                         (f((b_ - a_) / a_, 0, 100) + " %") if a_ and b_ is not None else "–"))
            for g in ("public", GG.get(i)):
                if not g:
                    continue
                Gg = g01[0]["groups"][i].get(g, {})
                Fg = F.get("grp_" + g, {})
                for k in ("p50_s", "p95_s", "max_s"):
                    a_, b_ = Gg.get(k), Fg.get(k)
                    L.append("| %s | %s %s | %s | %s | %s |" % (i, g, k.replace("_s", " (ms)"), f(a_, 1, 1000),
                                                              f(b_, 1, 1000),
                                                              (f((b_ - a_) / a_, 0, 100) + " %") if a_ and b_ else "–"))
        L.append("\n## X11 L1 truncations and blocks over the 6-h soak\n")
        L.append("| inst | head truncations | WAL truncations | compactions | blocks at end (MiB) |")
        L.append("|---|---|---|---|---|")
        for i, t in v["truncations"].items():
            L.append("| %s | %s | %s | %s | %s |" % (i, f(t["prometheus_tsdb_head_truncations_total"], 0),
                                                  f(t["prometheus_tsdb_wal_truncations_total"], 0),
                                                  f(t["prometheus_tsdb_compactions_total"], 0), f(t["blocks_mib_end"], 2)))
    pp = os.path.join(out, "probe.json")
    if os.path.exists(pp):
        L.append("\n## X12 State-continuity probe (PROTOCOL.md 6): alert timelines relative to episode start (s)\n")
        L.append("first/last = first and last evaluation at which the alert was firing within the episode window; gaps = "
                 "intervals > 7.5 s without a firing sample (5 s query step).\n")
        L.append("| episode | fault (s) | loss (s) | restarts (s, requested outage s) | inst | alert | first firing | last firing "
                 "| firing gaps |")
        L.append("|---|---|---|---|---|---|---|---|---|")
        for p in json.load(open(pp)):
            for e in p["episodes"]:
                T = e["T"]
                fl = "%d–%d" % (e["fault"][0] - T, e["fault"][1] - T)
                lo = ("%d–%d" % (e["loss"][0] - T, e["loss"][1] - T)) if e["loss"] else "–"
                rs = ", ".join("%d (%d)" % (a_ - T, o) for a_, o in e["restarts"]) or "–"
                for i, al in sorted(e["inst"].items()):
                    for name, v in sorted(al.items()):
                        L.append("| %s | %s | %s | %s | %s | %s | %s | %s | %s |" % (
                            e["name"], fl, lo, rs, i, name, f(v["first_firing_s"], 0), f(v["last_firing_s"], 0),
                            "; ".join("%d–%d" % (x, y) for x, y in v["firing_gaps_s"]) or "none"))
            L.append("\nRestart events: " + json.dumps(p["restarts"])[:3000])
    for r in S:
        pdx = probe_detail(os.path.join(raw, r["run"]))
        if not pdx:
            continue
        extra["probe_detail"] = pdx
        L.append("\n## X13 Probe intervals (s from episode start; 5-s grid; merged when ≤ 7.5 s apart) [%s]\n" % r["run"])
        L.append("| episode | inst | alert | state | intervals |")
        L.append("|---|---|---|---|---|")
        for e in pdx["episodes"]:
            for i, al in sorted(e["inst"].items()):
                for an_, st_ in sorted(al.items()):
                    for s2, iv in sorted(st_.items()):
                        L.append("| %s | %s | %s | %s | %s |" % (e["name"], i, an_, s2 or "–",
                                                              "; ".join("%d–%d" % (a, b) for a, b in iv)))
        L.append("\n| restart of | killed (UTC s) | back (ready) | outage (s) | requested broken-config time (s) | slots_seen "
                 "before → first after (max within 5 min) | up before → after | expected before → after |")
        L.append("|---|---|---|---|---|---|---|---|")
        for x in pdx["restarts"]:
            L.append("| %s | %.0f | %s | %s | %s | %s → %s (%s) | %s → %s | %s → %s |" % (
                x["inst"], x["t_kill"], ("%.0f" % x["t_ready"]) if x["t_ready"] else "never", f(x["outage_s"], 0),
                f(x["outage_req"], 0), f(x["slots_seen_before"], 0), f(x["slots_seen_after_first"], 0),
                f(x["slots_seen_after_max"], 0), f(x["up_before"], 0), f(x["up_after_first"], 0),
                f(x["expected_before"], 0), f(x["expected_after_first"], 0)))
    json.dump(extra, open(os.path.join(out, "extra.json"), "w"), indent=1, default=str)
    open(os.path.join(out, "extra_tables.md"), "w", encoding="utf-8", newline="\n").write("\n".join(L) + "\n")
    print("wrote extra_tables.md", len(L), "lines; cells.csv", len(cells), "rows; fits", json.dumps(fits))


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
