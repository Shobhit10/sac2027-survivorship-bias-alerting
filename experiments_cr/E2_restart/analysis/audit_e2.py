"""E2 independent audit (rule R15). Written from PROTOCOL.md; does NOT import analyze_e2.py.

Recounts, from the raw driver logs, per condition and arm: trials, closures during the fault (latch, hold), rule-level
releases, NF false alarms, stuck after recovery; recomputes the exact Clopper-Pearson intervals with the beta-quantile
form (scipy), a different method from the analysis's binomial bisection; compares with results/summary_<tag>.json.

  python audit_e2.py --runs ..\\runs\\main --results ..\\results --tag e2
"""
import argparse
import json
import os

from scipy.stats import beta


def load(path):
    if not os.path.exists(path):
        return []
    return [json.loads(x) for x in open(path) if x.strip()]


def cp_beta(k, n, a=0.05):
    lo = 0.0 if k == 0 else beta.ppf(a / 2, k, n - k + 1)
    hi = 1.0 if k == n else beta.ppf(1 - a / 2, k + 1, n - k)
    return lo, hi


def up1(k, n, a=0.05):
    return 1.0 if k == n else beta.ppf(1 - a, k + 1, n - k)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs", required=True)
    ap.add_argument("--results", required=True)
    ap.add_argument("--tag", default="e2")
    a = ap.parse_args()
    ev = load(os.path.join(a.runs, "events.jsonl"))
    hooks = load(os.path.join(a.runs, "hooks.jsonl"))
    polls = load(os.path.join(a.runs, "polls.jsonl"))
    arm = {}
    for e in ev:
        if e["ev"] == "driver_start":
            arm = {U["u"]: U["arm"] for U in e["units"]}
    # episode windows straight from the event stream
    windows = []
    for e in ev:
        if e["ev"] == "episode_start":
            windows.append({"ep": e["ep"], "cond": e["cond"], "t0": e["t"], "trials": []})
        elif windows and e.get("ep") == windows[-1]["ep"]:
            w = windows[-1]
            if e["ev"] == "T0_fault":
                w["T0"] = e["T0"]
            elif e["ev"] == "TL_loss":
                w["TL"] = e["TL"]
            elif e["ev"] == "E_recovery":
                w["E"] = e["E"]
            elif e["ev"] == "unit_trial":
                w["trials"].append(e)
            elif e["ev"] == "episode_end":
                w["t1"] = e["t"]
    counts = {}
    for w in windows:
        for tr in w["trials"]:
            u = tr["u"]
            key = "%s|%s" % (w["cond"], arm[u])
            c = counts.setdefault(key, {"n": 0, "latch": 0, "hold": 0, "rule_release": 0, "false_alarm": 0,
                                        "stuck": 0, "firing_at_E": 0})
            c["n"] += 1
            t_end = w.get("t1", 1e18)
            if w["cond"] == "NF":
                fa = any(h["t"] >= tr["R"] and h["t"] < t_end and a_["alertname"] in ("paperSP_latch", "paperSP_latch_hold")
                         and a_["status"] == "firing" for h in hooks if h.get("u") == u for a_ in h.get("alerts", []))
                fa = fa or any(p["t"] >= tr["R"] and p["t"] < t_end and p.get("prom_ok") and p.get("pstart")
                               and (p.get("ev") or {}).get("paper-s-v2c-persist", 0) > p["pstart"]
                               and (p.get("st") or {}).get(g) == "firing"
                               for p in polls if p.get("u") == u for g in ("paperSP_latch", "paperSP_latch_hold"))
                c["false_alarm"] += int(fa)
                continue
            T0, TL, E = w.get("T0"), w.get("TL"), w.get("E")
            for g, k in (("paperSP_latch", "latch"), ("paperSP_latch_hold", "hold")):
                notes = sorted((h["t"], a_["status"]) for h in hooks if h.get("u") == u and T0 <= h["t"] < E
                               for a_ in h.get("alerts", []) if a_["alertname"] == g)
                first_f = next((t for t, s in notes if s == "firing"), None)
                if first_f is not None and any(s == "resolved" and t > first_f for t, s in notes):
                    c[k] += 1
            up = [p for p in polls if p.get("u") == u and T0 <= p["t"] < t_end and p.get("prom_ok") and p.get("pstart")
                  and (p.get("ev") or {}).get("paper-s-v2c-persist", 0) > p["pstart"]]
            fired = next((p["t"] for p in up if (p.get("st") or {}).get("paperSP_latch") == "firing"), None)
            if fired and any(TL <= p["t"] < E and p["t"] > fired and (p.get("st") or {}).get("paperSP_latch") == "inactive"
                             for p in up):
                c["rule_release"] += 1
            after = [p for p in up if p["t"] >= E]
            if after and (after[0].get("st") or {}).get("paperSP_latch") == "firing":
                c["firing_at_E"] += 1
                rel = next((p["t"] for p in after if (p.get("st") or {}).get("paperSP_latch") == "inactive"), None)
                if rel is None or rel - E > 600:
                    c["stuck"] += 1
    for key, c in counts.items():
        k = c["false_alarm"] if key.startswith("NF|") else c["latch"]
        c["ci95"] = list(cp_beta(k, c["n"]))
        c["upper1_95"] = up1(k, c["n"])
    # compare
    summ = json.load(open(os.path.join(a.results, "summary_%s.json" % a.tag)))["summary"]
    mism, checked = [], 0
    for d in summ:
        key = "%s|%s" % (d["cond"], d["arm"])
        c = counts.get(key)
        if c is None:
            mism.append({"key": key, "what": "missing in audit"})
            continue
        pairs = [("n", c["n"], d["n"])]
        if d["cond"] == "NF":
            pairs += [("false_alarms", c["false_alarm"], d["false_alarms"]),
                      ("ci_lo", c["ci95"][0], d["ci95"][0]), ("ci_hi", c["ci95"][1], d["ci95"][1]),
                      ("upper1", c["upper1_95"], d["upper1_95"])]
        else:
            pairs += [("latch_closures", c["latch"], d["latch_closures"]), ("hold_closures", c["hold"], d["hold_closures"]),
                      ("rule_releases", c["rule_release"], d["latch_rule_releases"]),
                      ("stuck", c["stuck"], d["latch_stuck"]), ("firing_at_E", c["firing_at_E"], d["latch_n_firing_at_E"]),
                      ("ci_lo", c["ci95"][0], d["latch_closure_ci95"][0]), ("ci_hi", c["ci95"][1], d["latch_closure_ci95"][1]),
                      ("upper1", c["upper1_95"], d["latch_closure_upper1_95"])]
        for name, x, y in pairs:
            checked += 1
            if (isinstance(x, float) or isinstance(y, float)) and x is not None and y is not None:
                ok = abs(x - y) <= 1e-4
            else:
                ok = x == y
            if not ok:
                mism.append({"key": key, "what": name, "audit": x, "analysis": y})
    out = {"checked": checked, "mismatches": mism, "audit_counts": counts}
    json.dump(out, open(os.path.join(a.results, "AUDIT_%s.json" % a.tag.upper()), "w"), indent=1)
    print(json.dumps({"checked": checked, "mismatches": len(mism)}))


if __name__ == "__main__":
    main()
