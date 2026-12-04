"""E2 analysis (PROTOCOL.md sections 4 and 6; AMENDMENTS.md). Offline, on the raw driver logs pulled to runs/<tag>/.

  python analyze_e2.py --runs ..\\runs\\main --out ..\\results

Per unit x episode (the trial): primary closure during the fault (RESOLVED webhook notification for paperSP_latch
after the unit's first FIRING notification of the episode and before E), secondary the same for paperSP_latch_hold,
rule-level release (latch 'inactive' at a valid poll in [loss start, E) after it fired), false alarms, duplicate
FIRING notifications, genuine release delay after E, stuck (not released by E + 600 s), covariates.
Writes trials_e2.csv, summary_e2.json, tables_e2.md.
"""
import argparse
import csv
import json
import math
import os
from collections import defaultdict

GUARDS = ("paperSP_latch", "paperSP_latch_hold")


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
                except ValueError:
                    pass
    return out


# ---------------------------------------------------------------- exact binomial intervals (Clopper-Pearson)
def _bcdf(k, n, p):
    """P(X <= k) for X ~ Bin(n, p)."""
    if k < 0:
        return 0.0
    if k >= n:
        return 1.0
    s, term = 0.0, (1 - p) ** n
    for i in range(0, k + 1):
        if i > 0:
            term *= (n - i + 1) / i * (p / (1 - p)) if p < 1 else 0.0
        s += term
    return min(1.0, s)


def _solve(f, lo=0.0, hi=1.0):
    for _ in range(200):
        mid = (lo + hi) / 2
        if f(mid):
            hi = mid
        else:
            lo = mid
    return (lo + hi) / 2


def cp(k, n, alpha=0.05):
    if n == 0:
        return (None, None)
    lo = 0.0 if k == 0 else _solve(lambda p: 1 - _bcdf(k - 1, n, p) >= alpha / 2)
    hi = 1.0 if k == n else _solve(lambda p: _bcdf(k, n, p) <= alpha / 2)
    return (lo, hi)


def cp_upper1(k, n, alpha=0.05):
    if n == 0:
        return None
    return 1.0 if k == n else _solve(lambda p: _bcdf(k, n, p) <= alpha)


# ---------------------------------------------------------------- analysis
def analyze(run_dir):
    ev = jl(os.path.join(run_dir, "events.jsonl"))
    polls = jl(os.path.join(run_dir, "polls.jsonl"))
    hooks = jl(os.path.join(run_dir, "hooks.jsonl"))
    units = next((e["units"] for e in ev if e["ev"] == "driver_start"), [])
    arm = {U["u"]: U["arm"] for U in units}
    # episodes
    eps = []
    cur = None
    for e in ev:
        k = e["ev"]
        if k == "episode_start":
            cur = {"ep": e["ep"], "cond": e["cond"], "block": e["block"], "fast": e.get("fast"), "t_start": e["t"],
                   "trials": {}}
            eps.append(cur)
        elif cur is None or e.get("ep") not in (None, cur["ep"]):
            continue
        elif k == "T0_fault":
            cur["T0"] = e["T0"]
        elif k == "fired":
            cur["fired_ok"] = e["ok"]
        elif k == "TL_loss":
            cur["TL"] = e["TL"]
        elif k == "plain_resolved":
            cur["plain_ok"] = e["ok"]
        elif k == "unit_trial":
            cur["trials"][e["u"]] = e
        elif k == "E_recovery":
            cur["E"] = e["E"]
        elif k == "pre_check":
            cur["pre"] = e
        elif k == "episode_end":
            cur["t_end"] = e["t"]
    by_u = defaultdict(list)
    for p in polls:
        if "u" in p:
            by_u[p["u"]].append(p)
    for u in by_u:
        by_u[u].sort(key=lambda p: p["t"])
    hk = defaultdict(list)
    for h in hooks:
        for a in h.get("alerts", []):
            hk[h["u"]].append((h["t"], a.get("alertname"), a.get("status")))
    for u in hk:
        hk[u].sort()

    def valid(p):
        ev_ = (p.get("ev") or {}).get("paper-s-v2c-persist")
        return p.get("prom_ok") and ev_ and p.get("pstart") and ev_ > p["pstart"]

    rows = []
    for i, ep in enumerate(eps):
        t_lo = ep["t_start"]
        t_hi = ep.get("t_end") or (eps[i + 1]["t_start"] if i + 1 < len(eps) else float("inf"))
        for u, tr in sorted(ep["trials"].items()):
            r = {"ep": ep["ep"], "cond": ep["cond"], "block": ep["block"], "fast": ep.get("fast"), "u": u,
                 "arm": arm.get(u), "error": tr.get("error")}
            R = tr.get("R")
            r["R"] = R
            r["R_how"] = tr.get("R_how")
            r["endsAt_left_at_R"] = (tr["endsAt_at_R"] - R) if tr.get("endsAt_at_R") and R else None
            if ep["cond"] in ("C1", "C3", "NF"):
                r["outage1_s"] = (tr["t_ready1"] - tr["t_del1"]) if tr.get("t_ready1") and tr.get("t_del1") else None
                r["outage2_s"] = (tr["t_ready2"] - tr["t_del2"]) if tr.get("t_ready2") and tr.get("t_del2") else None
            elif ep["cond"] == "C2":
                r["outage1_s"] = (tr["t_ready1"] - tr["t_scale0"]) if tr.get("t_ready1") and tr.get("t_scale0") else None
            elif ep["cond"] == "C4":
                r["outage1_s"] = (tr["t_ready1"] - tr["t_del1"]) if tr.get("t_ready1") and tr.get("t_del1") else None
            elif ep["cond"] == "C5":
                r["quit"] = tr.get("quit")
                r["restart_seen"] = bool(tr.get("t_restart_seen"))
            r["node_change"] = (tr.get("node1") is not None and tr.get("node2") is not None and tr["node1"] != tr["node2"])
            H = [x for x in hk.get(u, []) if t_lo <= x[0] < t_hi]
            P_ = [p for p in by_u.get(u, []) if t_lo <= p["t"] < t_hi]
            if ep["cond"] == "NF":
                fa_poll = any(valid(p) and any((p.get("st") or {}).get(g) == "firing" for g in GUARDS)
                              for p in P_ if R and p["t"] >= R)
                fa_hook = [x for x in H if x[1] in GUARDS and x[2] == "firing"]
                r.update({"false_alarm": bool(fa_poll or fa_hook), "false_alarm_poll": fa_poll,
                          "false_alarm_notifications": len(fa_hook)})
                rows.append(r)
                continue
            T0, TL, E = ep.get("T0"), ep.get("TL"), ep.get("E")
            r.update({"T0": T0, "TL": TL, "E": E})
            for g, key in (("paperSP_latch", "latch"), ("paperSP_latch_hold", "hold")):
                firing = [x[0] for x in H if x[1] == g and x[2] == "firing" and T0 and x[0] >= T0 and (E is None or x[0] < E)]
                first = firing[0] if firing else None
                closures = [x[0] for x in H if x[1] == g and x[2] == "resolved" and first and x[0] > first
                            and (E is None or x[0] < E)]
                r[key + "_first_firing_notif"] = first
                r[key + "_closure"] = bool(closures)
                r[key + "_closure_t_after_R"] = (closures[0] - R) if closures and R else None
                r[key + "_firing_notifs_in_fault"] = len(firing)
                # rule-level release: inactive at a valid poll in [TL, E) after it fired
                fired_t = next((p["t"] for p in P_ if valid(p) and (p.get("st") or {}).get(g) == "firing"), None)
                rel = [p["t"] for p in P_ if TL and E and TL <= p["t"] < E and fired_t and p["t"] > fired_t
                       and valid(p) and (p.get("st") or {}).get(g) == "inactive"]
                r[key + "_rule_release"] = bool(rel)
                # genuine release after E
                if E:
                    after = [p for p in P_ if p["t"] >= E and valid(p)]
                    fe = next((p for p in after), None)
                    r[key + "_firing_at_E"] = bool(fe and (fe.get("st") or {}).get(g) == "firing")
                    relE = next((p["t"] for p in after if (p.get("st") or {}).get(g) == "inactive"), None)
                    r[key + "_release_delay_s"] = (relE - E) if relE else None
                    r[key + "_stuck"] = (relE is None or relE - E > 600.0)
                    res_notif = next((x[0] for x in H if x[1] == g and x[2] == "resolved" and x[0] >= E), None)
                    r[key + "_resolved_notif_delay_s"] = (res_notif - E) if res_notif else None
                # false alarm: FIRING notification before T0 (within the episode) or after genuine release
                pre = [x for x in H if x[1] == g and x[2] == "firing" and T0 and x[0] < T0]
                post = [x for x in H if x[1] == g and x[2] == "firing" and E and r.get(key + "_release_delay_s")
                        and x[0] > E + r[key + "_release_delay_s"] + 5.0]
                r[key + "_false_alarm_notifs"] = len(pre) + len(post)
            # re-fire after the restart and margin
            last_ready = tr.get("t_ready2") or tr.get("t_ready1")
            if last_ready and R and ep["cond"] in ("C1", "C2", "C3"):
                rf = next((p["t"] for p in P_ if p["t"] >= last_ready and valid(p)
                           and (p.get("st") or {}).get("paperSP_latch") == "firing"), None)
                r["refire_after_R_s"] = (rf - R) if rf else None
                if rf and r.get("endsAt_left_at_R") is not None:
                    r["margin_s"] = r["endsAt_left_at_R"] - (rf - R)
            rows.append(r)
    return eps, rows


def summarize(rows):
    S = {}
    for r in rows:
        key = (r["cond"], r["arm"])
        S.setdefault(key, []).append(r)
    out = []
    for (cond, arm), rs in sorted(S.items()):
        n = len(rs)
        d = {"cond": cond, "arm": arm, "n": n, "blocks": sorted({r["block"] for r in rs})}
        if cond == "NF":
            k = sum(1 for r in rs if r.get("false_alarm"))
            d.update({"false_alarms": k, "ci95": cp(k, n), "upper1_95": cp_upper1(k, n)})
        else:
            for key in ("latch", "hold"):
                k = sum(1 for r in rs if r.get(key + "_closure"))
                d[key + "_closures"] = k
                d[key + "_closure_ci95"] = cp(k, n)
                d[key + "_closure_upper1_95"] = cp_upper1(k, n)
                d[key + "_rule_releases"] = sum(1 for r in rs if r.get(key + "_rule_release"))
                st = [r for r in rs if r.get(key + "_firing_at_E")]
                d[key + "_stuck"] = sum(1 for r in st if r.get(key + "_stuck"))
                d[key + "_n_firing_at_E"] = len(st)
                dl = sorted(min(r[key + "_release_delay_s"], 900.0) if r.get(key + "_release_delay_s") is not None
                            else 900.0 for r in st)
                d[key + "_release_delay_median_s"] = (dl[len(dl) // 2] if len(dl) % 2 else
                                                      (dl[len(dl) // 2 - 1] + dl[len(dl) // 2]) / 2) if dl else None
                d[key + "_false_alarm_notifs"] = sum(r.get(key + "_false_alarm_notifs", 0) for r in rs)
            m = [r["margin_s"] for r in rs if r.get("margin_s") is not None]
            d["margin_min_s"] = min(m) if m else None
            o = [r["outage1_s"] for r in rs if r.get("outage1_s") is not None]
            d["outage1_s_range"] = [min(o), max(o)] if o else None
            d["errors"] = sum(1 for r in rs if r.get("error"))
            d["fallback_R"] = sum(1 for r in rs if r.get("R_how") == "fallback")
        out.append(d)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--tag", default="e2")
    a = ap.parse_args()
    eps, rows = analyze(a.runs)
    os.makedirs(a.out, exist_ok=True)
    keys = sorted({k for r in rows for k in r})
    with open(os.path.join(a.out, "trials_%s.csv" % a.tag), "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=keys)
        w.writeheader()
        for r in rows:
            w.writerow(r)
    summ = summarize(rows)
    by_block = {str(b): summarize([r for r in rows if r["block"] == b]) for b in sorted({r["block"] for r in rows})}
    json.dump({"episodes": [{k: v for k, v in e.items() if k != "trials"} for e in eps], "summary": summ,
               "by_block": by_block},
              open(os.path.join(a.out, "summary_%s.json" % a.tag), "w"), indent=1)
    lines = ["| cond | arm | n | latch closures [95% CI] | one-sided upper | hold closures | rule-level releases | stuck (of firing at E) | median release delay s | min margin s |",
             "|---|---|---:|---|---:|---:|---:|---|---:|---:|"]
    for d in summ:
        if d["cond"] == "NF":
            lines.append("| NF | %s | %d | false alarms %d [%.3f, %.3f] | %.3f | | | | | |" % (
                d["arm"], d["n"], d["false_alarms"], d["ci95"][0], d["ci95"][1], d["upper1_95"]))
            continue
        lo, hi = d["latch_closure_ci95"]
        lines.append("| %s | %s | %d | %d [%.3f, %.3f] | %.3f | %d | %d | %d of %d | %s | %s |" % (
            d["cond"], d["arm"], d["n"], d["latch_closures"], lo, hi, d["latch_closure_upper1_95"],
            d["hold_closures"], d["latch_rule_releases"], d["latch_stuck"], d["latch_n_firing_at_E"],
            "%.0f" % d["latch_release_delay_median_s"] if d["latch_release_delay_median_s"] is not None else "-",
            "%.0f" % d["margin_min_s"] if d["margin_min_s"] is not None else "-"))
    open(os.path.join(a.out, "tables_%s.md" % a.tag), "w").write("\n".join(lines) + "\n")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
