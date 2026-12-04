#!/usr/bin/env python3
"""SUPPLEMENTARY (added after the lock; AMENDMENTS.md A1): release delay of the simulated keep_firing_for rules beyond
the collection window. A simulated kff rule that is still in its keep-firing phase when the window ends (the window
is driven by the LIVE alerts, so it can end before a long kff releases) has a release time that is fully determined:
kfs + kff, where kfs is the first evaluation at which the plain condition (p99 > 150 ms) became false after its last
true evaluation (Prometheus rules/alerting.go; 30 s evaluations), provided the condition does not become true again
(after true recovery the fault is gone). This script reports that extrapolated delay and the stuck flag (> 600 s
after T_rec); it does not change any confirmatory number of analyze_v2c.py.

python -B analysis/kff_extrapolate.py <results dir> [...] --out <json> [--md <md>]
"""
import argparse
import json
import math
import os
import statistics
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import analyze_v2c as AV  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("dirs", nargs="+")
ap.add_argument("--out", required=True)
ap.add_argument("--md")
ap.add_argument("--trials-json", help="analyze_v2c trials.json (quarantine / contract / T_rec source)")
a = ap.parse_args()
TJ = {t["id"]: t for t in json.load(open(a.trials_json))} if a.trials_json else {}
rows = []
for rd in a.dirs:
    for tid in sorted(os.listdir(os.path.join(rd, "trials"))):
        d = os.path.join(rd, "trials", tid)
        if not os.path.exists(os.path.join(d, "prom_records.json")):
            continue
        t = TJ.get(tid)
        if not t or t.get("error") or t["quarantine"] or t.get("t_rec") is None:
            continue
        meta = AV.jload(os.path.join(d, "meta.json"))
        app = meta["app"]
        P, R = AV.APPS[app]["P"], AV.APPS[app]["R"]
        recs = AV.series_by_name(AV.jload(os.path.join(d, "prom_records.json")))
        ticks = sorted({AV.r3(x) for s in recs.get(f"{P}:eval_tick", []) for x, v in s["values"]})
        m = {}
        for s in recs.get(f"{R}_p99_dest_ms", []):
            for x, v in s["values"]:
                m[AV.r3(x)] = float(v) if v != "NaN" else float("nan")
        cond = [(m.get(x) is not None and not math.isnan(m[x]) and m[x] > 150) for x in ticks]
        t_rec = t["t_rec"]
        for k in AV.KFF_GRID:
            r = t["rules"][f"kff{k}s_sim"]
            if not r["fired"]:
                continue
            sim = AV.sim_kff(cond, ticks, k)
            if r["release_delay_s"] is not None:
                rows.append({"id": tid, "app": app, "cond": t["cond"], "contract": t["contract"], "kff_s": k,
                             "delay_s": r["release_delay_s"], "source": "observed"})
                continue
            if sim[-1] != "F":
                continue
            last_true = max((i for i, c in enumerate(cond) if c), default=None)
            if last_true is None or last_true + 1 >= len(ticks):
                continue
            kfs = ticks[last_true + 1]
            rel = kfs + k
            rows.append({"id": tid, "app": app, "cond": t["cond"], "contract": t["contract"], "kff_s": k,
                         "delay_s": round(rel - t_rec, 1), "source": "extrapolated",
                         "window_end_minus_trec_s": round(ticks[-1] - t_rec, 1)})
out = {"rows": rows, "summary": {}}
lines = ["| app | kff s | n | release delay s median [max] | stuck (> 600 s) | extrapolated |", "|---|---|---|---|---|---|"]
for app in ("sock-shop", "boutique", "both"):
    for k in AV.KFF_GRID:
        rr = [x for x in rows if (app == "both" or x["app"] == app) and x["kff_s"] == k and x["delay_s"] >= 0
              and x["contract"].startswith("within")]
        if not rr:
            continue
        dl = [x["delay_s"] for x in rr]
        s = {"n": len(rr), "median": statistics.median(dl), "max": max(dl), "stuck": sum(1 for x in dl if x > 600),
             "extrapolated": sum(1 for x in rr if x["source"] == "extrapolated")}
        out["summary"].setdefault(app, {})[k] = s
        lines.append(f"| {app} | {k} | {s['n']} | {s['median']:.0f} [{s['max']:.0f}] | {s['stuck']}/{s['n']} | {s['extrapolated']} |")
json.dump(out, open(a.out, "w", newline="\n"), indent=1)
if a.md:
    open(a.md, "w", encoding="utf-8", newline="\n").write("\n".join(lines) + "\n")
print("\n".join(lines))
