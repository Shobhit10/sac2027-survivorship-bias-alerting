"""C7 analysis: per-run, per-instance, per-group and per-rule statistics over the soak window (PROTOCOL.md 5, 7).

  python analyze.py --results ..\\results\\raw --out ..\\results        (all runs found under --results)
Writes: runs.csv (run x instance), groups.csv (run x instance x group), rules.csv (run x instance x rule),
unknown.csv (run x guard), alarms.csv (healthy-soak alert fractions), budgets.csv, hourly.csv (L1), probe.json,
summary.json and tables.md.
"""
import argparse
import csv
import datetime as dt
import gzip
import json
import math
import os
import re
import statistics as st
from collections import defaultdict

GUARD_GROUP = {"B": "paper-s-locked", "C": "paper-s-v2c", "D": "baselines"}
CORE_V2C = {"paperS:catalogue_p99_dest_ms", "paperS:catalogue_slots_seen", "paperS:catalogue_suff",
            "paperS:catalogue_ok_suff", "paperS_latch", "paperS_latch_hold", "paperS_unknown", "paperS_insufficient"}
CORE_LOCKED = CORE_V2C - {"paperS:catalogue_slots_seen"}


def pct(xs, p):
    if not xs:
        return None
    s = sorted(xs)
    return s[max(0, math.ceil(p / 100.0 * len(s)) - 1)]


def rfc(s):
    if not s or s.startswith("0001"):
        return None
    m = re.match(r"(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)(\.\d+)?(Z|[+-]\d\d:\d\d)", s)
    if not m:
        return None
    base = dt.datetime.fromisoformat(m.group(1) + ("+00:00" if m.group(3) == "Z" else m.group(3)))
    frac = float("0" + m.group(2)) if m.group(2) else 0.0
    return base.timestamp() + frac


def rows(path):
    if not os.path.exists(path):
        return []
    with gzip.open(path, "rt", newline="") as f:
        try:
            return list(csv.DictReader(f))
        except EOFError:          # truncated tail of a stream still being written
            return []


def load_run(d):
    meta = json.load(open(os.path.join(d, "meta.json")))
    ev = [json.loads(l) for l in open(os.path.join(d, "events.jsonl")) if l.strip()]
    return meta, ev


def window(meta, ev):
    if "soak" in meta:
        return meta["soak"]
    sb = [e for e in ev if e["event"] == "soak_begin"]
    if sb:
        return [sb[-1]["t"], sb[-1]["until"]]
    return None


def series_by(rs, a, b):
    """{(inst, metric, labels): [(t, v)]} within [a, b]."""
    out = defaultdict(list)
    for r in rs:
        try:
            t = float(r["ts"])
            v = float(r["value"])
        except (ValueError, KeyError):
            continue
        if a <= t <= b:
            out[(r["inst"], r["metric"], r["labels"])].append((t, v))
    return out


def rate(pts):
    if len(pts) < 2:
        return None
    (t0, v0), (t1, v1) = pts[0], pts[-1]
    return (v1 - v0) / (t1 - t0) if t1 > t0 and v1 >= v0 else None


def delta(pts):
    return (pts[-1][1] - pts[0][1]) if len(pts) >= 2 else None


def inst_stats(S, inst):
    def one(metric, labels=""):
        return S.get((inst, metric, labels), [])
    o = {}
    o["cpu_cores"] = rate(one("process_cpu_seconds_total"))
    rss = [v for _, v in one("process_resident_memory_bytes")]
    heap = [v for _, v in one("go_memstats_heap_inuse_bytes")]
    hs = [v for _, v in one("prometheus_tsdb_head_series")]
    o["rss_med_mib"] = st.median(rss) / 2**20 if rss else None
    o["rss_max_mib"] = max(rss) / 2**20 if rss else None
    o["heap_med_mib"] = st.median(heap) / 2**20 if heap else None
    o["heap_max_mib"] = max(heap) / 2**20 if heap else None
    o["head_series_end"] = hs[-1] if hs else None
    o["head_series_max"] = max(hs) if hs else None
    cr = rate(one("prometheus_tsdb_head_series_created_total"))
    o["series_created_per_min"] = cr * 60 if cr is not None else None
    o["samples_per_s"] = rate(one("prometheus_tsdb_head_samples_appended_total", '{type="float"}')) or rate(
        one("prometheus_tsdb_head_samples_appended_total"))
    w = one("prometheus_tsdb_wal_storage_size_bytes")
    o["wal_mib_end"] = w[-1][1] / 2**20 if w else None
    hc = one("prometheus_tsdb_head_chunks_storage_size_bytes")
    o["head_chunks_mib_end"] = hc[-1][1] / 2**20 if hc else None
    bl = one("prometheus_tsdb_storage_blocks_bytes")
    o["blocks_mib_end"] = bl[-1][1] / 2**20 if bl else None
    o["compactions"] = delta(one("prometheus_tsdb_compactions_total"))
    return o


def group_counters(S, inst):
    out = defaultdict(dict)
    for (i, m, lab), pts in S.items():
        if i != inst:
            continue
        g = re.search(r'rule_group="[^"]*;([^"]*)"', lab)
        if not g:
            continue
        if m == "prometheus_rule_group_iterations_missed_total":
            out[g.group(1)]["missed"] = delta(pts)
        elif m == "prometheus_rule_evaluation_failures_total":
            out[g.group(1)]["failures"] = delta(pts)
        elif m == "prometheus_rule_group_iterations_total":
            out[g.group(1)]["iterations"] = delta(pts)
    return out


def range_vals(res):
    if not isinstance(res, list) or not res:
        return []
    return [(float(t), float(v)) for t, v in res[0]["values"]]


def unknown(endj, a, b, step):
    vals = range_vals(endj.get("range", {}).get("paperS:catalogue_suff"))
    n_exp = int((b - a) // step) + 1
    if not vals:
        return None
    zeros = [t for t, v in vals if v == 0]
    eps, cur = [], 0
    for t, v in vals:
        if v == 0:
            cur += 1
        elif cur:
            eps.append(cur)
            cur = 0
    if cur:
        eps.append(cur)
    return {"steps": len(vals), "steps_expected": n_exp, "U": len(zeros) / len(vals), "episodes": len(eps),
            "ep_med_min": (st.median(eps) * step / 60) if eps else 0, "ep_max_min": (max(eps) * step / 60) if eps else 0}


def alarms(endj, a, b, step):
    res = endj.get("range", {}).get("count by (alertname, alertstate) (ALERTS)")
    out = {}
    if not isinstance(res, list):
        return out
    n = int((b - a) // step) + 1
    for s in res:
        m = s["metric"]
        out["%s:%s" % (m.get("alertname"), m.get("alertstate"))] = len(s["values"]) / n
    return out


def analyze_run(d, name):
    meta, ev = load_run(d)
    w = window(meta, ev)
    if not w:
        return None
    a, b = w
    cell = meta["cell"]
    step = cell["I"]
    S = series_by(rows(os.path.join(d, "metrics.csv.gz")), a, b)
    res = {"run": name, "cell": cell, "instances": meta["instances"], "dropped": meta.get("dropped", {}), "window": w,
           "inst": {}, "groups": {}, "rules": {}, "unknown": {}, "alarms": {}, "scrape": {}, "end": {}}
    for i in meta["instances"]:
        res["inst"][i] = inst_stats(S, i)
        gc = group_counters(S, i)
        res["groups"][i] = {g: dict(v) for g, v in gc.items()}
        p = os.path.join(d, "end_%s.json" % i)
        if os.path.exists(p):
            ej = json.load(open(p))
            if i in ("B", "C"):
                res["unknown"][i] = unknown(ej, a, b, step)
            res["alarms"][i] = alarms(ej, a, b, step)
            sc = {}
            for k, v in ej.get("instant", {}).items():
                if isinstance(v, list):
                    sc[k] = {json.dumps(x["metric"], sort_keys=True): float(x["value"][1]) for x in v}
            res["scrape"][i] = sc
            res["end"][i] = {"du": ej.get("du"), "head": (ej.get("tsdb_status") or {}).get("headStats")}
            sr = {}
            for k, v in (ej.get("samples_read") or {}).items():
                xs = [x[0] for x in v if isinstance(x, list)]
                if xs:
                    sr[k] = st.median(xs)
            res.setdefault("samples_read", {})[i] = sr
    ge = defaultdict(list)
    gs = defaultdict(list)
    for r in rows(os.path.join(d, "groupevals.csv.gz")):
        try:
            t = float(r["eval_ts"])
        except ValueError:
            continue
        if a <= t <= b and r["duration_s"]:
            ge[(r["inst"], r["group"])].append(float(r["duration_s"]))
            if r["samples"]:
                gs[(r["inst"], r["group"])].append(float(r["samples"]))
    for (i, g), xs in ge.items():
        res["groups"].setdefault(i, {}).setdefault(g, {}).update({
            "n": len(xs), "p50_s": pct(xs, 50), "p95_s": pct(xs, 95), "max_s": max(xs), "mean_s": st.mean(xs),
            "samples_med": st.median(gs[(i, g)]) if gs[(i, g)] else None})
    re_ = defaultdict(list)
    for r in rows(os.path.join(d, "ruleevals.csv.gz")):
        t = rfc(r.get("last_eval", ""))
        if t is None or not (a <= t <= b) or r["eval_time_s"] in ("", None):
            continue
        re_[(r["inst"], r["group"], r["rule"])].append(float(r["eval_time_s"]))
    for (i, g, rule), xs in re_.items():
        res["rules"].setdefault(i, {})[rule] = {"group": g, "n": len(xs), "mean_s": st.mean(xs), "p95_s": pct(xs, 95)}
    for i in ("B", "C"):
        if i in res["rules"]:
            core = CORE_V2C if i == "C" else CORE_LOCKED
            rr = res["rules"][i]
            g = GUARD_GROUP[i]
            res["groups"][i].setdefault(g, {})["core_mean_s"] = sum(v["mean_s"] for k, v in rr.items()
                                                                       if k in core and v["group"] == g)
    pr = rows(os.path.join(d, "proc.csv.gz"))
    by = defaultdict(list)
    for r in pr:
        try:
            t = float(r["ts"])
        except ValueError:
            continue
        if a <= t <= b:
            by[r["proc"]].append((t, float(r["cpu_s"]), float(r["rss_b"])))
    res["proc"] = {k: {"cpu_cores": ((v[-1][1] - v[0][1]) / (v[-1][0] - v[0][0])) if len(v) > 1 and v[-1][0] > v[0][0]
                       else None, "rss_max_mib": max(x[2] for x in v) / 2**20} for k, v in by.items()}
    tot = defaultdict(float)
    for r in pr:
        tot[r["ts"]] += float(r["rss_b"])
    res["pod_rss_max_mib"] = max(tot.values()) / 2**20 if tot else None
    return res


def budgets(res):
    out = []
    I = res["cell"]["I"]
    A = res["inst"].get("A", {})
    for i in ("B", "C", "D"):
        if i not in res["inst"] or i in res["dropped"]:
            continue
        g = res["groups"].get(i, {}).get(GUARD_GROUP[i], {})
        X = res["inst"][i]

        def ratio(k):
            if A.get(k) and X.get(k) is not None:
                return (X[k] - A[k]) / A[k]
            return None
        row = {"run": res["run"], "inst": i, "I": I,
               "L1_p95_frac": (g.get("p95_s") / I) if g.get("p95_s") is not None else None,
               "L2_missed": g.get("missed"), "L3_failures": g.get("failures"),
               "R1_cpu_overhead": ratio("cpu_cores"), "R2_rss_overhead": ratio("rss_max_mib")}
        row["L1"] = verdict(row["L1_p95_frac"], 0.10)
        row["L2"] = None if row["L2_missed"] is None else ("met" if row["L2_missed"] == 0 else "VIOLATED")
        row["L3"] = None if row["L3_failures"] is None else ("met" if row["L3_failures"] == 0 else "VIOLATED")
        row["R1"] = verdict(row["R1_cpu_overhead"], 0.50)
        row["R2"] = verdict(row["R2_rss_overhead"], 0.50)
        u = res["unknown"].get(i)
        if u:
            thr = 0.01 if res["cell"]["churn"] == 0 else 0.10
            row["U"] = u["U"]
            row["U_budget"] = "U0" if res["cell"]["churn"] == 0 else "U1"
            row["U_verdict"] = verdict(u["U"], thr)
        out.append(row)
    return out


def verdict(x, thr):
    if x is None:
        return None
    if x > thr:
        return "VIOLATED" + (" (marginal)" if x <= 1.2 * thr else "")
    return "met" + (" (marginal)" if x >= 0.8 * thr else "")


def hourly(d, name):
    meta, ev = load_run(d)
    w = window(meta, ev)
    if not w or w[1] - w[0] < 7200:
        return []
    out = []
    allrows = rows(os.path.join(d, "metrics.csv.gz"))
    ge = rows(os.path.join(d, "groupevals.csv.gz"))
    a = w[0]
    h = 0
    while a + 3600 <= w[1] + 1:
        b = a + 3600
        S = series_by(allrows, a, b)
        for i in meta["instances"]:
            s = inst_stats(S, i)
            xs = [float(r["duration_s"]) for r in ge if r["inst"] == i and r["duration_s"] and
                  r["group"] in GUARD_GROUP.values() and a <= float(r["eval_ts"]) <= b]
            out.append({"run": name, "hour": h, "inst": i, **{k: s[k] for k in (
                "cpu_cores", "rss_max_mib", "heap_max_mib", "head_series_max", "samples_per_s", "wal_mib_end",
                "compactions")}, "guard_p95_s": pct(xs, 95), "guard_max_s": max(xs) if xs else None})
        a = b
        h += 1
    return out


def probe(d, name):
    p = os.path.join(d, "probe_plan.json")
    if not os.path.exists(p):
        return None
    plan = json.load(open(p))
    meta, ev = load_run(d)
    out = {"run": name, "episodes": [], "restarts": [e for e in ev if e["event"] in ("probe_kill", "probe_back")]}
    pj = {i: json.load(open(os.path.join(d, "probe_%s.json" % i))) for i in meta["instances"]
          if os.path.exists(os.path.join(d, "probe_%s.json" % i))}

    def timeline(i, alert):
        res = pj.get(i, {}).get("ALERTS", [])
        if not isinstance(res, list):
            return []
        pts = defaultdict(set)
        for s in res:
            m = s["metric"]
            if m.get("alertname") == alert:
                for t, _ in s["values"]:
                    pts[float(t)].add(m.get("alertstate"))
        return sorted((t, "firing" if "firing" in v else "pending") for t, v in pts.items())
    for name_, T, length, fault_end, loss, restarts in plan["plan"]:
        epi = {"name": name_, "T": T, "fault": [T, T + fault_end], "loss": [T + loss[0], T + loss[1]] if loss else None,
               "restarts": [[T + r[0], r[1]] for r in restarts], "inst": {}}
        for i in ("A", "B", "C", "D"):
            if i not in pj:
                continue
            e = {}
            for al in ("paperS_H3q_dest", "paperS_latch", "paperS_latch_hold", "paperS_unknown", "paperS_insufficient",
                       "paperS_kff5m", "Bl_cov_latch", "Bl_oracle_gap", "paperS_H3q_src"):
                tl = [(t, s) for t, s in timeline(i, al) if T <= t <= T + length]
                fir = [t for t, s in tl if s == "firing"]
                if not tl:
                    continue
                gaps = []
                for x, y in zip(fir, fir[1:]):
                    if y - x > 7.5:
                        gaps.append([x - T, y - T])
                e[al] = {"first_firing_s": (fir[0] - T) if fir else None, "last_firing_s": (fir[-1] - T) if fir else None,
                         "firing_gaps_s": gaps}
            epi["inst"][i] = e
        out["episodes"].append(epi)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--results", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    runs = sorted(x for x in os.listdir(a.results) if os.path.exists(os.path.join(a.results, x, "meta.json"))
                  and ".attempt-" not in x)
    allres, allb, hrs, probes = [], [], [], []
    for r in runs:
        d = os.path.join(a.results, r)
        res = analyze_run(d, r)
        if res is None:
            continue
        allres.append(res)
        allb += budgets(res)
        hrs += hourly(d, r)
        pr = probe(d, r)
        if pr:
            probes.append(pr)
    os.makedirs(a.out, exist_ok=True)
    with open(os.path.join(a.out, "summary.json"), "w") as f:
        json.dump(allres, f, indent=1, default=str)
    keys = ["cpu_cores", "rss_med_mib", "rss_max_mib", "heap_med_mib", "heap_max_mib", "head_series_end",
            "head_series_max", "series_created_per_min", "samples_per_s", "wal_mib_end", "head_chunks_mib_end"]
    with open(os.path.join(a.out, "runs.csv"), "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["run", "N", "B", "churn", "s", "I", "od", "inst", "dropped"] + keys)
        for res in allres:
            c = res["cell"]
            for i, s in res["inst"].items():
                w.writerow([res["run"], c["N"], c["B"], c["churn"], c["s"], c["I"], c["od"], i, i in res["dropped"]] +
                           [s.get(k) for k in keys])
    with open(os.path.join(a.out, "groups.csv"), "w", newline="") as f:
        w = csv.writer(f)
        cols = ["n", "p50_s", "p95_s", "max_s", "mean_s", "core_mean_s", "samples_med", "missed", "failures",
                "iterations"]
        w.writerow(["run", "inst", "group"] + cols)
        for res in allres:
            for i, gs in res["groups"].items():
                for g, v in gs.items():
                    w.writerow([res["run"], i, g] + [v.get(k) for k in cols])
    with open(os.path.join(a.out, "rules.csv"), "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["run", "inst", "group", "rule", "n", "mean_s", "p95_s"])
        for res in allres:
            for i, rs in res["rules"].items():
                for rule, v in rs.items():
                    w.writerow([res["run"], i, v["group"], rule, v["n"], v["mean_s"], v["p95_s"]])
    with open(os.path.join(a.out, "unknown.csv"), "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["run", "N", "churn", "od", "lambda_per_min", "inst", "U", "steps", "steps_expected", "episodes",
                    "ep_med_min", "ep_max_min"])
        for res in allres:
            c = res["cell"]
            for i, u in res["unknown"].items():
                if u:
                    w.writerow([res["run"], c["N"], c["churn"], c["od"], c["churn"] * c["N"], i, u["U"], u["steps"],
                                u["steps_expected"], u["episodes"], u["ep_med_min"], u["ep_max_min"]])
    with open(os.path.join(a.out, "alarms.csv"), "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["run", "inst", "alert_state", "fraction_of_evaluations"])
        for res in allres:
            for i, al in res["alarms"].items():
                for k, v in sorted(al.items()):
                    w.writerow([res["run"], i, k, v])
    bk = ["run", "inst", "I", "L1_p95_frac", "L1", "L2_missed", "L2", "L3_failures", "L3", "R1_cpu_overhead", "R1",
          "R2_rss_overhead", "R2", "U", "U_budget", "U_verdict"]
    with open(os.path.join(a.out, "budgets.csv"), "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=bk)
        w.writeheader()
        for r in allb:
            w.writerow({k: r.get(k) for k in bk})
    if hrs:
        with open(os.path.join(a.out, "hourly.csv"), "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(hrs[0].keys()))
            w.writeheader()
            for r in hrs:
                w.writerow(r)
    if probes:
        json.dump(probes, open(os.path.join(a.out, "probe.json"), "w"), indent=1)
    print("runs:", len(allres), "budget rows:", len(allb), "hourly:", len(hrs), "probes:", len(probes))


if __name__ == "__main__":
    main()
