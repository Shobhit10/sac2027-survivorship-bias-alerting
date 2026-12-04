"""Drill 2 analysis (PROTOCOL.md section 6). Reads runs\\c*\\{incidents,polls,events}.jsonl and tsdb_*.json.

  python -B analyze.py            -> analysis\\per_incident.csv, analysis\\summary.json, analysis\\tables.md
"""
import csv
import glob
import json
import math
import os
import statistics

HERE = os.path.dirname(os.path.abspath(__file__))
RUNS = os.path.normpath(os.path.join(HERE, "..", "runs"))
GROUP = {"paperS_latch": "paper-s-v2c", "paperS_latch_hold": "paper-s-v2c", "paperS_unknown": "paper-s-v2c",
         "paperSP_latch": "paper-s-v2c-persist", "paperSP_latch_hold": "paper-s-v2c-persist",
         "paperSP_unknown": "paper-s-v2c-persist", "Bl_cov_latch": "baselines", "paperS_kff5m": "baselines",
         "paperS_H3q_dest": "public"}
MAIN = ["paperS_latch", "paperS_latch_hold", "paperSP_latch", "paperSP_latch_hold"]
REFS = ["Bl_cov_latch", "paperS_kff5m", "paperS_H3q_dest"]
UNK = ["paperS_unknown", "paperSP_unknown"]
LABEL = {"paperS_latch": "V0 v2c latch", "paperS_latch_hold": "V0 v2c hold", "paperSP_latch": "V1 persist latch",
         "paperSP_latch_hold": "V1 persist hold", "Bl_cov_latch": "ref simple latch (Bl_cov_latch)",
         "paperS_kff5m": "ref keep_firing_for 5m", "paperS_H3q_dest": "plain alert",
         "paperS_unknown": "V0 Unknown", "paperSP_unknown": "V1 Unknown"}
CONDS = ["C", "P3", "P15", "P120", "PD"]
STUCK = 300.0


def binom_cdf(k, n, p):
    return sum(math.comb(n, i) * p ** i * (1 - p) ** (n - i) for i in range(0, k + 1))


def cp(k, n, a=0.05):
    """exact Clopper-Pearson interval by bisection on the binomial tails"""
    if n == 0:
        return (None, None)

    def solve(f):
        lo, hi = 0.0, 1.0
        for _ in range(80):
            m = (lo + hi) / 2
            if f(m):
                hi = m
            else:
                lo = m
        return (lo + hi) / 2
    lo = 0.0 if k == 0 else solve(lambda p: 1 - binom_cdf(k - 1, n, p) >= a / 2)
    hi = 1.0 if k == n else solve(lambda p: binom_cdf(k, n, p) <= a / 2)
    return (round(lo, 3), round(hi, 3))


def load_jsonl(p):
    if not os.path.exists(p):
        return []
    return [json.loads(l) for l in open(p) if l.strip()]


def valid(p, alert):
    if not p.get("up"):
        return False
    g = (p.get("groups") or {}).get(GROUP[alert])
    return g is not None and g >= (p.get("pstart") or 0)


def st(p, alert):
    return ((p.get("alerts") or {}).get(alert) or [None])[0]


def ev_ts(p, alert):
    return (p.get("groups") or {}).get(GROUP[alert])


def analyse_alert(polls, inc, alert, t_end):
    T0, L, R, E = inc["T0"], inc["L"], inc["R"], inc["E"]
    ps = [p for p in polls if T0 <= p["t"] <= t_end]
    out = {"alert": alert}
    first = next((p for p in ps if p["t"] < E and valid(p, alert) and st(p, alert) == "firing"), None)
    out["first_fire_rel_T0"] = round(ev_ts(first, alert) - T0, 1) if first else None
    if first is None:
        out.update(fired=False, FR=None, D=None, stuck=None)
        return out
    out["fired"] = True
    fr = next((p for p in ps if p["t"] > first["t"] and valid(p, alert) and st(p, alert) == "inactive"
               and ev_ts(p, alert) < E), None)
    out["FR"] = fr is not None
    out["FR_rel_R"] = round(ev_ts(fr, alert) - R, 1) if fr else None
    out["FR_rel_E"] = round(ev_ts(fr, alert) - E, 1) if fr else None
    rel = next((p for p in ps if p["t"] >= E and valid(p, alert) and st(p, alert) == "inactive"), None)
    if fr is not None:
        out["D"], out["stuck"] = None, False
    elif rel is None or ev_ts(rel, alert) - E > STUCK:
        out["D"], out["stuck"] = None, True
    else:
        out["D"], out["stuck"] = round(ev_ts(rel, alert) - E, 1), False
    # not-firing time between first firing and E (5-s poll resolution)
    seg = [p for p in ps if first["t"] <= p["t"] < E]
    nf = {"down_or_startup": 0.0, "pending": 0.0, "inactive": 0.0}
    for a, b in zip(seg, seg[1:] + [None]):
        dt = (b["t"] if b else E) - a["t"]
        if not valid(a, alert):
            nf["down_or_startup"] += dt
        elif st(a, alert) == "pending":
            nf["pending"] += dt
        elif st(a, alert) == "inactive":
            nf["inactive"] += dt
    out["notfiring_s"] = {k: round(v) for k, v in nf.items()}
    # re-fire after each restart: first valid firing poll after the restart was ready
    refire = []
    for r in inc.get("restarts", []):
        tr = r.get("t_ready") or r["t_kill"]
        q = next((p for p in ps if p["t"] >= tr and valid(p, alert) and st(p, alert) == "firing"), None)
        refire.append(round(ev_ts(q, alert) - R, 1) if q else None)
    out["refire_rel_R"] = refire
    return out


def unknown_gap(polls, inc, alert):
    a, E = inc["L"] + 30, inc["E"]
    ps = [p for p in polls if a <= p["t"] < E]
    gap = 0.0
    gap_after_first = 0.0
    firstgap = None
    seen = False
    for x, y in zip(ps, ps[1:] + [None]):
        dt = (y["t"] if y else E) - x["t"]
        if valid(x, alert) and st(x, alert) == "firing":
            seen = True
        if valid(x, alert) and st(x, alert) != "firing":
            gap += dt
            if seen:
                gap_after_first += dt
                if firstgap is None:
                    firstgap = round(x["t"] - inc["R"], 1)
    return round(gap), firstgap, round(gap_after_first)


def tsdb_view(name_dir, inc, alert):
    """cost-study view: ALERTS{alertstate=firing} visible on the 5-s query grid; last visible before E, gaps"""
    p = os.path.join(name_dir, "tsdb_%s.json" % inc["name"])
    if not os.path.exists(p):
        return None
    d = json.load(open(p))
    series = d.get("ALERTS")
    if not isinstance(series, list):
        return None
    ts = sorted(float(t) for s in series if s["metric"].get("alertname") == alert
                and s["metric"].get("alertstate") == "firing" for t, _ in s["values"])
    if not ts:
        return {"visible": False}
    pre = [t for t in ts if t < inc["E"]]
    gaps = [(round(a - inc["R"]), round(b - inc["R"])) for a, b in zip(pre, pre[1:]) if b - a > 6]
    last_pre = pre[-1] if pre else None
    return {"visible": True, "first_rel_T0": round(ts[0] - inc["T0"]),
            "last_before_E_rel_E": round(last_pre - inc["E"]) if last_pre else None,
            "gaps_rel_R": gaps, "absent_before_E": bool(pre) and (inc["E"] - last_pre) > 6}


def main():
    rows, incs = [], []
    for cdir in sorted(glob.glob(os.path.join(RUNS, "c*"))):
        if not os.path.isdir(cdir):
            continue
        chain = os.path.basename(cdir)
        polls = load_jsonl(os.path.join(cdir, "polls.jsonl"))
        events = load_jsonl(os.path.join(cdir, "events.jsonl"))
        ilist = load_jsonl(os.path.join(cdir, "incidents.jsonl"))
        for k, inc in enumerate(ilist):
            t_end = ilist[k + 1]["T0"] if k + 1 < len(ilist) else max(p["t"] for p in polls)
            outs = [r for r in inc.get("restarts", [])]
            rec = {"chain": chain, "incident": inc["name"], "cond": inc["cond"], "valid": inc["all_fired"] and
                   inc["p99_ok"], "all_fired": inc["all_fired"], "p99_ok": inc["p99_ok"],
                   "L_rel_T0": round(inc["L"] - inc["T0"]), "R_rel_L": round(inc["R"] - inc["L"]),
                   "outages_s": [round(r["outage_s"], 2) if r.get("outage_s") else None for r in outs],
                   "ready_rel_R": [round(r["t_ready"] - inc["R"], 1) if r.get("t_ready") else None for r in outs],
                   "alerts": {}, "unknown": {}, "tsdb": {}}
            for a in MAIN + REFS:
                rec["alerts"][a] = analyse_alert(polls, inc, a, t_end)
                rec["tsdb"][a] = tsdb_view(cdir, inc, a)
            for a in UNK:
                rec["unknown"][a] = unknown_gap(polls, inc, a)
            incs.append(rec)
            for a in MAIN + REFS:
                x = rec["alerts"][a]
                rows.append({"chain": chain, "incident": inc["name"], "cond": inc["cond"], "valid": rec["valid"],
                             "alert": a, "fired": x.get("fired"), "FR": x.get("FR"), "FR_rel_R": x.get("FR_rel_R"),
                             "FR_rel_E": x.get("FR_rel_E"), "D_s": x.get("D"), "stuck": x.get("stuck"),
                             "refire_rel_R": x.get("refire_rel_R"), "notfiring_s": json.dumps(x.get("notfiring_s")),
                             "outages_s": json.dumps(rec["outages_s"])})
    os.makedirs(HERE, exist_ok=True)
    if rows:
        with open(os.path.join(HERE, "per_incident.csv"), "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
            w.writeheader()
            w.writerows(rows)
    summ = {}
    for a in MAIN + REFS:
        summ[a] = {}
        for c in CONDS + ["ALL"]:
            sel = [r for r in incs if r["valid"] and (c == "ALL" or r["cond"] == c)]
            xs = [r["alerts"][a] for r in sel]
            n = len([x for x in xs if x.get("fired")])
            fr = sum(1 for x in xs if x.get("FR"))
            stk = sum(1 for x in xs if x.get("stuck"))
            Ds = [x["D"] for x in xs if x.get("D") is not None]
            summ[a][c] = {"n_valid": len(sel), "n_fired": n, "FR": fr, "FR_CI95": cp(fr, n), "stuck": stk,
                          "stuck_CI95": cp(stk, n), "D_median": statistics.median(Ds) if Ds else None,
                          "D_min": min(Ds) if Ds else None, "D_max": max(Ds) if Ds else None}
    pairs = []
    for r in incs:
        d0, d1 = r["alerts"]["paperS_latch"].get("D"), r["alerts"]["paperSP_latch"].get("D")
        h0, h1 = r["alerts"]["paperS_latch_hold"].get("D"), r["alerts"]["paperSP_latch_hold"].get("D")
        pairs.append({"incident": r["chain"] + "/" + r["incident"], "dD_latch": (d1 - d0) if None not in (d0, d1)
                      else None, "dD_hold": (h1 - h0) if None not in (h0, h1) else None})
    out = {"incidents": incs, "summary": summ, "paired_delay_diff": pairs,
           "n_incidents": len(incs), "n_valid": sum(1 for r in incs if r["valid"])}
    json.dump(out, open(os.path.join(HERE, "summary.json"), "w"), indent=1)
    # markdown tables
    L = []
    L.append("| chain | incident | cond | valid | outages (s) | " + " | ".join(LABEL[a] for a in MAIN) +
             " | V0 / V1 Unknown not firing in [L+30 s, E) (s) |")
    L.append("|" + "---|" * (6 + len(MAIN)))
    for r in incs:
        cells = []
        for a in MAIN:
            x = r["alerts"][a]
            if not x.get("fired"):
                cells.append("never fired")
            elif x.get("FR"):
                cells.append("**FR** at R%+.0f s (E%+.0f s)" % (x["FR_rel_R"], x["FR_rel_E"]))
            elif x.get("stuck"):
                cells.append("**stuck** (> 300 s)")
            else:
                nf = x["notfiring_s"]
                cells.append("D = %.0f s; pending %d s" % (x["D"], nf["pending"]))
        u0, u1 = r["unknown"]["paperS_unknown"][0], r["unknown"]["paperSP_unknown"][0]
        L.append("| %s | %s | %s | %s | %s | %s | %s / %s |" % (
            r["chain"], r["incident"], r["cond"], "yes" if r["valid"] else "**no**",
            ", ".join("%.1f" % o for o in r["outages_s"] if o is not None) or "–", " | ".join(cells), u0, u1))
    L.append("")
    L.append("| alert | " + " | ".join(CONDS) + " | all |")
    L.append("|" + "---|" * (len(CONDS) + 2))
    for a in MAIN + REFS:
        cells = []
        for c in CONDS + ["ALL"]:
            s = summ[a][c]
            ci = s["FR_CI95"]
            cells.append("%d/%d [%s–%s]" % (s["FR"], s["n_fired"], ci[0], ci[1]) if s["n_fired"] else "–")
        L.append("| FR: %s | %s |" % (LABEL[a], " | ".join(cells)))
    for a in MAIN + REFS[:1]:
        cells = []
        for c in CONDS + ["ALL"]:
            s = summ[a][c]
            cells.append("%d/%d; D %s (%s–%s)" % (s["stuck"], s["n_fired"], s["D_median"], s["D_min"], s["D_max"])
                         if s["n_fired"] else "–")
        L.append("| stuck; D median (min–max) s: %s | %s |" % (LABEL[a], " | ".join(cells)))
    L.append("")
    L.append("| chain | incident | cond | outages (s) | ready (s after R) | V0 latch re-fire (s after R) | V1 latch re-fire (s after R)"
             " | V0 / V1 latch pending (s) | V0 / V1 Unknown gap after first firing (s) | TSDB view: V0 latch last firing sample"
             " before E (s rel. E) | ref simple latch | ref kff5m |")
    L.append("|" + "---|" * 12)
    for r in incs:
        a0, a1 = r["alerts"]["paperS_latch"], r["alerts"]["paperSP_latch"]
        b = r["alerts"]["Bl_cov_latch"]
        k = r["alerts"]["paperS_kff5m"]
        tv = r["tsdb"].get("paperS_latch") or {}
        def fmt(xs):
            return ", ".join("–" if x is None else "%.0f" % x for x in xs) or "–"
        def ref(x):
            if not x.get("fired"):
                return "never fired"
            if x.get("FR"):
                return "FR at R%+.0f" % x["FR_rel_R"]
            return "stuck" if x.get("stuck") else "D %.0f" % x["D"]
        L.append("| %s | %s | %s | %s | %s | %s | %s | %s / %s | %s / %s | %s | %s | %s |" % (
            r["chain"], r["incident"], r["cond"], fmt(r["outages_s"]), fmt(r.get("ready_rel_R", [])),
            fmt(a0.get("refire_rel_R") or []), fmt(a1.get("refire_rel_R") or []),
            (a0.get("notfiring_s") or {}).get("pending", "–"), (a1.get("notfiring_s") or {}).get("pending", "–"),
            r["unknown"]["paperS_unknown"][2], r["unknown"]["paperSP_unknown"][2],
            tv.get("last_before_E_rel_E", "–"), ref(b), ref(k)))
    open(os.path.join(HERE, "tables.md"), "w", encoding="utf-8").write("\n".join(L) + "\n")
    print("\n".join(L))


if __name__ == "__main__":
    main()
