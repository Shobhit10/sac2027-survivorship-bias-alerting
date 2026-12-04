"""Drill 2d analysis (locked with PROTOCOL.md in LOCK.md before the first trial).

  python -B analyze.py            -> analysis\\summary.json, analysis\\tables.md

Reads runs\\sm and runs\\ha (events.jsonl, webhook.jsonl, <unit>\\<rep>\\polls.jsonl). Measures as PROTOCOL.md §3.
"""
import datetime as dt
import json
import math
import os
import re

HERE = os.path.dirname(os.path.abspath(__file__))
RUNS = os.path.join(HERE, "runs")
OUT = os.path.join(HERE, "analysis")
GUARD = ["paperSP_latch", "paperSP_latch_hold"]
V2C_GROUP = "paper-s-v2c-persist"
DEDUP_S = 60.0
HA_TRIALS = ("H_one600", "H_roll300", "H_both300", "H_both600", "H_TL", "H_one900")
STUCK_S = 420.0
NF_OBS = 300.0
# drill 2c RESULTS.md (FINAL) §6: single-monitor M1 / M1+M2 latch alert-cases closed during the fault, outages <= 304 s
DRILL2C = {"M1": (0, 6), "M1+M2": (0, 6)}


def ts_parse(s):
    if not s or s.startswith("0001"):
        return None
    m = re.match(r"^(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)(\.\d+)?(Z|[+-]\d\d:\d\d)?$", s)
    if not m:
        return None
    base, frac, tz = m.groups()
    t = dt.datetime.fromisoformat(base).replace(tzinfo=dt.timezone.utc).timestamp()
    if frac:
        t += float("0" + frac)
    if tz and tz != "Z":
        sign = 1 if tz[0] == "+" else -1
        t -= sign * (int(tz[1:3]) * 3600 + int(tz[4:6]) * 60)
    return t


def ist(t):
    if t is None:
        return None
    return (dt.datetime.fromtimestamp(t, dt.timezone.utc) + dt.timedelta(hours=5, minutes=30)).strftime("%H:%M:%S")


def binom_cdf(k, n, p):
    return sum(math.comb(n, i) * p ** i * (1 - p) ** (n - i) for i in range(0, k + 1))


def cp(k, n, a=0.05):
    """exact Clopper-Pearson interval by bisection"""
    if n == 0:
        return (None, None)

    def solve(f):
        lo, hi = 0.0, 1.0
        for _ in range(100):
            mid = (lo + hi) / 2
            if f(mid):
                lo = mid
            else:
                hi = mid
        return (lo + hi) / 2
    lo = 0.0 if k == 0 else solve(lambda p: 1 - binom_cdf(k - 1, n, p) < a / 2)
    hi = 1.0 if k == n else solve(lambda p: binom_cdf(k, n, p) > a / 2)
    return (round(lo, 3), round(hi, 3))


def frac(k, n):
    lo, hi = cp(k, n)
    return {"k": k, "n": n, "ci": [lo, hi], "txt": "%d/%d [%s, %s]" % (k, n, lo, hi) if n else "0/0"}


def jl(path):
    out = []
    if not os.path.exists(path):
        return out
    with open(path) as f:
        for line in f:
            line = line.strip()
            if line:
                try:
                    out.append(json.loads(line))
                except Exception:
                    pass
    return out


def r1(x):
    return None if x is None else round(x, 1)


class Poll:
    def __init__(self, path):
        self.recs = jl(path)

    def valid(self, r):
        if not r.get("up"):
            return False
        return ((r.get("groups") or {}).get(V2C_GROUP) or 0) >= (r.get("pstart") or 0)

    def state(self, r, g):
        return ((r.get("alerts") or {}).get(g) or [None])[0]

    def vp(self, a=None, b=None):
        return [r for r in self.recs if self.valid(r) and (a is None or r["t"] >= a) and (b is None or r["t"] < b)]

    def first(self, g, st, a, b=None):
        for r in self.vp(a, b):
            if self.state(r, g) == st:
                return r["t"]
        return None

    def last_state_before(self, g, t):
        s = None
        for r in self.vp(None, t):
            s = self.state(r, g)
        return s


def analyse_chain(chain):
    d = os.path.join(RUNS, chain)
    ev = jl(os.path.join(d, "events.jsonl"))
    if not ev:
        return None
    hook = jl(os.path.join(d, "webhook.jsonl"))
    get = lambda k: [e for e in ev if e["event"] == k]
    T0 = (get("fault_on") or [{}])[0].get("T0")
    L = (get("loss_on") or [{}])[0].get("L")
    E = (get("recovery") or [{}])[0].get("E")
    nf = (get("nf_start") or [{}])[0].get("R")
    setup = (get("setup") or [{}])[0]
    units = sorted(setup.get("sched", {}))
    procs = sorted(setup.get("procs", {}))
    polls = {}
    for p in procs:
        u, rep = p.split("_", 1)
        polls[p] = Poll(os.path.join(d, u, rep, "polls.jsonl"))
    # trials
    trials = []
    for ts in get("trial_start"):
        te = [e for e in get("trial_end") if e["unit"] == ts["unit"] and e["k"] == ts["k"]]
        end = te[0]["end"] if te else (E if ts["trial"] == "H_TL" else None)
        rs = [e for e in get("restart") if e["unit"] == ts["unit"] and e["trial"] == ts["trial"]
              and e["t_kill"] >= ts["R"] - 1 and (end is None or e["t_kill"] < end)]
        trials.append({"unit": ts["unit"], "k": ts["k"], "trial": ts["trial"], "R": ts["R"], "end": end,
                       "how": ts.get("how"), "last_send": ts.get("last_send"), "restarts": rs})
    skipped = [{"unit": e["unit"], "k": e["k"], "trial": e["trial"]} for e in get("trial_skipped_timebox")]
    # notifications per unit, guard alerts, deduplicated across peers
    notes = {u: [] for u in units}
    other = {u: [] for u in units}
    replica_label = 0
    for h in hook:
        u = (h.get("path") or "").rsplit("/", 1)[-1]
        for a in h.get("alerts", []):
            if a.get("replica"):
                replica_label += 1
            rec = {"t": h["t"], "alert": a["alertname"], "status": a["status"], "peer": h.get("externalURL")}
            (notes if a["alertname"] in GUARD else other).setdefault(u, []).append(rec)
    dedup, dups = {}, {}
    for u, ns in notes.items():
        ns.sort(key=lambda x: x["t"])
        out = []
        for n in ns:
            prev = [o for o in out if o["alert"] == n["alert"] and o["status"] == n["status"]
                    and n["t"] - o["t"] <= DEDUP_S and o["peer"] != n["peer"] and not o.get("dup")]
            if prev:
                prev[-1]["dup"] = n["peer"]
                dups.setdefault(u, []).append({"alert": n["alert"], "status": n["status"], "t": n["t"],
                                               "dt": r1(n["t"] - prev[-1]["t"])})
                continue
            out.append(dict(n))
        dedup[u] = out

    def trial_of(u, t):
        for tr in trials:
            if tr["unit"] == u and tr["end"] is not None and tr["R"] <= t < tr["end"]:
                return "%s#%d" % (tr["trial"], tr["k"])
        return "between"

    closures = []
    first_firing = {}
    for u in units:
        for n in dedup.get(u, []):
            if T0 is None or n["t"] < T0:
                continue
            key = (u, n["alert"])
            if n["status"] == "firing":
                first_firing.setdefault(key, n["t"])
            elif n["status"] == "resolved" and key in first_firing and (E is None or n["t"] < E):
                reopen = next((m["t"] for m in dedup[u] if m["alert"] == n["alert"] and m["status"] == "firing"
                               and m["t"] > n["t"]), None)
                closures.append({"unit": u, "alert": n["alert"], "t": n["t"], "trial": trial_of(u, n["t"]),
                                 "reopen_firing": reopen, "reopen_after_s": r1(reopen - n["t"]) if reopen else None})
    # per-trial rows
    rows = []
    for tr in trials:
        u = tr["unit"]
        row = {"unit": u, "k": tr["k"], "trial": tr["trial"], "R_ist": ist(tr["R"]), "how": tr["how"],
               "end_rel": r1(tr["end"] - tr["R"]) if tr["end"] else None, "procs": {}}
        for r in tr["restarts"]:
            p = r["proc"]
            pr = {"outage_s": r1(r.get("outage_s")), "downtime_req": r.get("downtime_req"), "wipe": r.get("wipe"),
                  "wiped": r.get("wiped"), "kill_rel": r1(r["t_kill"] - tr["R"]), "left": {}, "refire": {}}
            for am, al in (r.get("am_at_kill") or {}).items():
                for g in GUARD:
                    v = (al or {}).get(g) if isinstance(al, dict) else None
                    if v:
                        ends = ts_parse(v[2])
                        pr["left"].setdefault(g, {})[am] = r1(ends - r["t_kill"]) if ends else None
            for g in GUARD:
                rf = polls[p].first(g, "firing", r["t_start"], tr["end"]) if p in polls else None
                pr["refire"][g] = r1(rf - r["t_kill"]) if rf else None
            row["procs"][p] = pr
        for g in GUARD:
            lefts = [x for pr in row["procs"].values() for x in (pr["left"].get(g) or {}).values() if x is not None]
            maxleft = max(lefts) if lefts else None
            rfs = [pr["refire"][g] for pr in row["procs"].values()]
            # unit re-fire relative to the first kill: earliest re-fire among restarted replicas
            k0 = min(r["t_kill"] for r in tr["restarts"]) if tr["restarts"] else None
            urf = None
            for r in tr["restarts"]:
                rf = polls[r["proc"]].first(g, "firing", r["t_start"], tr["end"]) if r["proc"] in polls else None
                if rf is not None and (urf is None or rf < urf):
                    urf = rf
            cl = [c for c in closures if c["unit"] == u and c["alert"] == g and c["trial"] == "%s#%d" % (tr["trial"], tr["k"])]
            row[g] = {"closed": bool(cl), "closure_rel": r1(cl[0]["t"] - tr["R"]) if cl else None,
                      "reopen_rel": r1(cl[0]["reopen_firing"] - tr["R"]) if cl and cl[0]["reopen_firing"] else None,
                      "max_left": maxleft, "unit_refire_rel_kill": r1(urf - k0) if (urf and k0) else None,
                      "margin": r1(maxleft - (urf - k0)) if (maxleft is not None and urf and k0) else None,
                      "rule_release": any(polls[p].first(g, "inactive", r["t_start"], tr["end"]) is not None
                                          and polls[p].first(g, "firing", T0 or 0, r["t_kill"]) is not None
                                          for r in tr["restarts"] for p in [r["proc"]] if p in polls)}
        rows.append(row)
    # genuine recovery
    rec = {}
    if E:
        for p in procs:
            for g in GUARD:
                if polls[p].last_state_before(g, E) == "firing":
                    t = polls[p].first(g, "inactive", E, E + STUCK_S)
                    rec.setdefault(p, {})[g] = {"release_after_E": r1(t - E) if t else None, "stuck": t is None}
        for u in units:
            for g in GUARD:
                t = next((n["t"] for n in dedup.get(u, []) if n["alert"] == g and n["status"] == "resolved"
                          and n["t"] >= E), None)
                firing_at_E = any(polls[p].last_state_before(g, E) == "firing" for p in procs if p.startswith(u + "_"))
                rec.setdefault(u, {})[g] = {"RESOLVED_after_E": r1(t - E) if t else None, "firing_at_E": firing_at_E}
    # false alarms
    fa = []
    for u in units:
        for n in dedup.get(u, []):
            if n["status"] == "firing" and ((T0 is not None and n["t"] < T0) or (E is not None and n["t"] > E + 60)):
                fa.append({"unit": u, "alert": n["alert"], "t_ist": ist(n["t"]), "rel_E": r1(n["t"] - E) if E else None})
    nf_firing = []
    if nf:
        for p in procs:
            for g in GUARD:
                t = polls[p].first(g, "firing", nf, nf + NF_OBS + 30)
                if t:
                    nf_firing.append({"proc": p, "alert": g, "rel_nf": r1(t - nf)})
    oth = {u: {} for u in units}
    for u, ns in other.items():
        for n in ns:
            k = "%s:%s" % (n["alert"], n["status"])
            oth.setdefault(u, {})[k] = oth.setdefault(u, {}).get(k, 0) + 1
    # cluster status
    clus = {}
    for u in units:
        for i in (1, 2):
            ap = jl(os.path.join(d, u, "am%d" % i, "am_polls.jsonl"))
            st = [r.get("cluster") for r in ap if r.get("cluster")]
            if st:
                clus["%s_am%d" % (u, i)] = {"polls": len(st), "ready_2peers": sum(1 for s in st if s[0] == "ready" and s[1] == 2)}
    return {"chain": chain, "T0_ist": ist(T0), "L_ist": ist(L), "E_ist": ist(E), "NF_ist": ist(nf),
            "trials_begin_ist": ist((get("trials_begin") or [{}])[0].get("t")),
            "released_event": (get("released") or get("stuck_cutoff") or [{}])[0],
            "rows": rows, "skipped": skipped, "closures": closures, "duplicates": dups, "recovery": rec,
            "false_alarm_notifications": fa, "nf_guard_firing": nf_firing, "replica_label_notifications": replica_label,
            "other_alert_notifications": oth, "cluster": clus,
            "chain_done": bool(get("chain_done")), "pre_fault_ok": (get("pre_fault") or [{}])[0].get("ok_at") is not None}


def count(rows, pred, g="paperSP_latch"):
    sel = [r for r in rows if pred(r)]
    return frac(sum(1 for r in sel if r[g]["closed"]), len(sel)), sel


def main():
    global RUNS, OUT
    import sys
    if "--runs" in sys.argv:          # used only for the pre-lock smoke check of this script
        RUNS = os.path.join(HERE, sys.argv[sys.argv.index("--runs") + 1])
        OUT = os.path.join(RUNS, "_analysis_check")
    os.makedirs(OUT, exist_ok=True)
    res = {c: analyse_chain(c) for c in ("sm", "ha")}
    S = {"chains": res, "counts": {}}
    md = ["# Drill 2d tables (generated by analyze.py)", ""]
    sm = res.get("sm")
    if sm:
        rows = sm["rows"]
        md += ["## SM chain (single monitor, M1): T0 %s, E %s, NF %s" % (sm["T0_ist"], sm["E_ist"], sm["NF_ist"]), "",
               "| unit | k | trial | R (IST) | outage (s) | endsAt left at kill latch/hold (s) | re-fire rel kill latch/hold (s) | margin latch (s) | closed latch/hold | RESOLVED rel R | re-open rel R | rule release latch/hold |",
               "|---|---|---|---|---|---|---|---|---|---|---|---|"]
        for r in rows:
            pr = list(r["procs"].values())[0] if r["procs"] else {}
            la, ho = r["paperSP_latch"], r["paperSP_latch_hold"]
            md.append("| %s | %d | %s | %s | %s | %s / %s | %s / %s | %s | %s / %s | %s | %s | %s / %s |" % (
                r["unit"], r["k"], r["trial"], r["R_ist"], pr.get("outage_s"), la["max_left"], ho["max_left"],
                la["unit_refire_rel_kill"], ho["unit_refire_rel_kill"], la["margin"],
                "yes" if la["closed"] else "no", "yes" if ho["closed"] else "no", la["closure_rel"], la["reopen_rel"],
                "yes" if la["rule_release"] else "no", "yes" if ho["rule_release"] else "no"))
        md += [""]
        cond = {}
        for D in (300, 420, 600, 900):
            for g in GUARD:
                c, sel = count(rows, lambda r, D=D: r["trial"].startswith("S%d-" % D), g)
                cond["S%d_%s" % (D, g)] = c
                for ph in "WMB":
                    c2, _ = count(rows, lambda r, D=D, ph=ph: r["trial"] == "S%d-%s" % (D, ph), g)
                    cond["S%d-%s_%s" % (D, ph, g)] = c2
                rr = [r for r in rows if r["trial"].startswith("S%d-" % D)]
                cond["S%d_%s_rule_release" % (D, g)] = frac(sum(1 for r in rr if r[g]["rule_release"]), len(rr))
        # margin rule concordance: closure iff margin < 0 (margin from measured endsAt left and re-fire)
        conc = [(r["paperSP_latch"]["margin"], r["paperSP_latch"]["closed"]) for r in rows
                if r["paperSP_latch"]["margin"] is not None]
        conc_ok = sum(1 for m, c in conc if (m < 0) == c)
        nore = [r for r in rows if r["paperSP_latch"]["unit_refire_rel_kill"] is None]
        S["counts"]["sm"] = cond
        S["counts"]["sm_margin_rule"] = {"concordant": conc_ok, "n_with_margin": len(conc),
                                         "no_refire": [(r["unit"], r["trial"], r["paperSP_latch"]["closed"]) for r in nore]}
        k300 = cond["S300_paperSP_latch"]
        S["counts"]["c_pooled"] = {
            "new_S300": k300["txt"],
            "pooled_with_2c_M1": frac(k300["k"] + DRILL2C["M1"][0], k300["n"] + DRILL2C["M1"][1])["txt"],
            "pooled_with_2c_M1_and_M1M2": frac(k300["k"] + DRILL2C["M1"][0] + DRILL2C["M1+M2"][0],
                                               k300["n"] + DRILL2C["M1"][1] + DRILL2C["M1+M2"][1])["txt"]}
        md += ["### SM counts (closures during the fault, latch / hold; exact 95 % CI)", "",
               "| outage | all phases latch | W | M | B | hold all | rule-level release latch |", "|---|---|---|---|---|---|---|"]
        for D in (300, 420, 600, 900):
            md.append("| S%d | %s | %s | %s | %s | %s | %s |" % (
                D, cond["S%d_paperSP_latch" % D]["txt"], cond["S%d-W_paperSP_latch" % D]["txt"],
                cond["S%d-M_paperSP_latch" % D]["txt"], cond["S%d-B_paperSP_latch" % D]["txt"],
                cond["S%d_paperSP_latch_hold" % D]["txt"], cond["S%d_paperSP_latch_rule_release" % D]["txt"]))
        md += ["", "Margin rule (closure iff endsAt left at kill < re-fire − kill): %d/%d concordant; trials without "
               "re-fire: %s" % (conc_ok, len(conc), S["counts"]["sm_margin_rule"]["no_refire"]),
               "", "(c) pooled: new S300 %s; with drill 2c M1 %s; with 2c M1 and M1+M2 %s" % (
                   S["counts"]["c_pooled"]["new_S300"], S["counts"]["c_pooled"]["pooled_with_2c_M1"],
                   S["counts"]["c_pooled"]["pooled_with_2c_M1_and_M1M2"]), ""]
        md += ["Skipped (time box): %s" % sm["skipped"], "", "Closures: %s" % json.dumps(sm["closures"]), "",
               "Genuine recovery: %s" % json.dumps(sm["recovery"]), "",
               "False-alarm notifications: %s; NF guard firing: %s; replica-label notifications: %d" % (
                   sm["false_alarm_notifications"], sm["nf_guard_firing"], sm["replica_label_notifications"]), "",
               "Other alert notifications: %s" % json.dumps(sm["other_alert_notifications"]), ""]
    ha = res.get("ha")
    if ha:
        rows = ha["rows"]
        md += ["## HA chain (pairs, M1, 2-peer Alertmanager cluster): T0 %s, E %s, NF %s" % (ha["T0_ist"], ha["E_ist"], ha["NF_ist"]), "",
               "| unit | k | trial | R (IST) | replica: kill rel R, outage (s) | max endsAt left at first kill latch (s) | unit re-fire rel first kill (s) | margin (s) | closed latch/hold | RESOLVED rel R | re-open rel R | rule release latch/hold |",
               "|---|---|---|---|---|---|---|---|---|---|---|---|"]
        for r in rows:
            la, ho = r["paperSP_latch"], r["paperSP_latch_hold"]
            rp = "; ".join("%s: %s, %s%s" % (p.split("_")[1], v["kill_rel"], v["outage_s"], " (TSDB wiped %s)" % (v["wiped"],) if v["wipe"] else "")
                           for p, v in sorted(r["procs"].items()))
            md.append("| %s | %d | %s | %s | %s | %s | %s | %s | %s / %s | %s | %s | %s / %s |" % (
                r["unit"], r["k"], r["trial"], r["R_ist"], rp, la["max_left"], la["unit_refire_rel_kill"], la["margin"],
                "yes" if la["closed"] else "no", "yes" if ho["closed"] else "no", la["closure_rel"], la["reopen_rel"],
                "yes" if la["rule_release"] else "no", "yes" if ho["rule_release"] else "no"))
        cond = {}
        for t in HA_TRIALS:
            for g in GUARD:
                cond["%s_%s" % (t, g)], _ = count(rows, lambda r, t=t: r["trial"] == t, g)
            rr = [r for r in rows if r["trial"] == t]
            cond["%s_rule_release_latch" % t] = frac(sum(1 for r in rr if r["paperSP_latch"]["rule_release"]), len(rr))
        S["counts"]["ha"] = cond
        md += ["", "### HA counts (closures during the fault; exact 95 % CI)", "",
               "| trial | latch | hold | rule-level release latch (any replica) |", "|---|---|---|---|"]
        for t in HA_TRIALS:
            md.append("| %s | %s | %s | %s |" % (t, cond["%s_paperSP_latch" % t]["txt"],
                                                 cond["%s_paperSP_latch_hold" % t]["txt"],
                                                 cond["%s_rule_release_latch" % t]["txt"]))
        md += ["", "Skipped (time box): %s" % ha["skipped"], "", "Closures: %s" % json.dumps(ha["closures"]), "",
               "Duplicate deliveries (two peers within %d s): %s" % (DEDUP_S, json.dumps(ha["duplicates"])), "",
               "Genuine recovery: %s" % json.dumps(ha["recovery"]), "",
               "False-alarm notifications: %s; NF guard firing: %s; replica-label notifications: %d" % (
                   ha["false_alarm_notifications"], ha["nf_guard_firing"], ha["replica_label_notifications"]), "",
               "Other alert notifications: %s" % json.dumps(ha["other_alert_notifications"]), "",
               "Cluster status polls: %s" % json.dumps(ha["cluster"]), ""]
    json.dump(S, open(os.path.join(OUT, "summary.json"), "w"), indent=1)
    H = {}
    if sm:
        for D in (300, 420, 600, 900):
            H["sm_S%d_closed_latch" % D] = "%d/%d" % (S["counts"]["sm"]["S%d_paperSP_latch" % D]["k"], S["counts"]["sm"]["S%d_paperSP_latch" % D]["n"])
            H["sm_S%d_closed_hold" % D] = "%d/%d" % (S["counts"]["sm"]["S%d_paperSP_latch_hold" % D]["k"], S["counts"]["sm"]["S%d_paperSP_latch_hold" % D]["n"])
            H["sm_S%d_rule_release_latch" % D] = "%d/%d" % (S["counts"]["sm"]["S%d_paperSP_latch_rule_release" % D]["k"], S["counts"]["sm"]["S%d_paperSP_latch_rule_release" % D]["n"])
            for ph in "WMB":
                c = S["counts"]["sm"]["S%d-%s_paperSP_latch" % (D, ph)]
                H["sm_S%d_%s_closed_latch" % (D, ph)] = "%d/%d" % (c["k"], c["n"])
        mr = S["counts"]["sm_margin_rule"]
        H["sm_margin_rule_concordant"] = "%d/%d" % (mr["concordant"], mr["n_with_margin"])
        H["c_new_S300_closed_latch"] = S["counts"]["c_pooled"]["new_S300"].split(" ")[0]
        H["c_pooled_with_2c_M1"] = S["counts"]["c_pooled"]["pooled_with_2c_M1"].split(" ")[0]
        H["c_pooled_with_2c_M1_and_M1M2"] = S["counts"]["c_pooled"]["pooled_with_2c_M1_and_M1M2"].split(" ")[0]
    for c, ch in (("sm", sm), ("ha", ha)):
        if not ch:
            continue
        H["%s_false_alarm_notifications" % c] = len(ch["false_alarm_notifications"])
        H["%s_nf_guard_firing" % c] = len(ch["nf_guard_firing"])
        H["%s_replica_label_notifications" % c] = ch["replica_label_notifications"]
        H["%s_trials_skipped" % c] = len(ch["skipped"])
        for g, short in (("paperSP_latch", "latch"), ("paperSP_latch_hold", "hold")):
            rel = [v[g]["release_after_E"] for k, v in ch["recovery"].items() if "_" in k and g in v and v[g]["release_after_E"] is not None]
            res_ = [v[g]["RESOLVED_after_E"] for k, v in ch["recovery"].items() if "_" not in k and g in v and v[g]["RESOLVED_after_E"] is not None]
            st = [1 for k, v in ch["recovery"].items() if "_" in k and g in v and v[g]["stuck"]]
            if rel:
                H["%s_%s_release_after_E_min_s" % (c, short)] = min(rel)
                H["%s_%s_release_after_E_max_s" % (c, short)] = max(rel)
            if res_:
                H["%s_%s_RESOLVED_after_E_min_s" % (c, short)] = min(res_)
                H["%s_%s_RESOLVED_after_E_max_s" % (c, short)] = max(res_)
            H["%s_%s_stuck" % (c, short)] = len(st)
    if ha:
        for t in HA_TRIALS:
            for g, short in (("paperSP_latch", "latch"), ("paperSP_latch_hold", "hold")):
                cc = S["counts"]["ha"]["%s_%s" % (t, g)]
                H["ha_%s_closed_%s" % (t, short)] = "%d/%d" % (cc["k"], cc["n"])
            cc = S["counts"]["ha"]["%s_rule_release_latch" % t]
            H["ha_%s_rule_release_latch" % t] = "%d/%d" % (cc["k"], cc["n"])
        H["ha_duplicate_deliveries"] = sum(len(v) for v in ha["duplicates"].values())
    json.dump(H, open(os.path.join(HERE if "--runs" not in __import__("sys").argv else OUT, "HEADLINE.json"), "w"),
              indent=1, sort_keys=True)
    with open(os.path.join(OUT, "tables.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(md) + "\n")
    print("\n".join(md).encode("ascii", "replace").decode("ascii"))


if __name__ == "__main__":
    main()
