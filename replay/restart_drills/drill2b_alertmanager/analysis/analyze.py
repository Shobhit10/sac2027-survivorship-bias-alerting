"""Drill 2b analysis: per process/trial/alert measures (a)-(f) from polls, events and the webhook log.

  python -B analyze.py ..\\runs\\c1  -> summary.json, tables.md (in this folder)
"""
import json
import math
import os
import sys

sys.path.insert(0, os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "harness")))
from chain2b import ts_parse  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
GUARD = ["paperS_latch", "paperS_latch_hold", "paperSP_latch", "paperSP_latch_hold"]
UNK = ["paperS_unknown", "paperSP_unknown"]
GROUP = {"paperS": "paper-s-v2c", "paperSP": "paper-s-v2c-persist"}
VARIANT = {("A1", "paperS"): "v2c", ("X1", "paperS"): "v2c", ("A1", "paperSP"): "persist-default",
           ("X1", "paperSP"): "persist-default", ("B1", "paperSP"): "persist-1m", ("B1", "paperS"): "v2c-1m (expl.)"}


def grp(alert):
    return GROUP[alert.split("_")[0]]


def load(path):
    if not os.path.exists(path):
        return []
    out = []
    for line in open(path):
        line = line.strip()
        if line:
            try:
                out.append(json.loads(line))
            except Exception:
                pass
    return out


def binom_cdf(k, n, p):
    return sum(math.comb(n, i) * p ** i * (1 - p) ** (n - i) for i in range(0, k + 1))


def cp(k, n):
    if n == 0:
        return (None, None)

    def bis(f, lo=0.0, hi=1.0):
        for _ in range(80):
            m = (lo + hi) / 2
            if f(m):
                hi = m
            else:
                lo = m
        return (lo + hi) / 2
    lo = 0.0 if k == 0 else bis(lambda p: 1 - binom_cdf(k - 1, n, p) >= 0.025)
    hi = 1.0 if k == n else bis(lambda p: binom_cdf(k, n, p) <= 0.025)
    return (round(lo, 3), round(hi, 3))


def valid(s):
    if not s.get("up"):
        return False
    g = s.get("groups", {})
    return all((g.get(n) or 0) >= (s.get("pstart") or 0) for n in GROUP.values())


def st(s, a):
    return (s.get("alerts", {}).get(a) or [None])[0]


def main(run):
    ev = load(os.path.join(run, "events.jsonl"))
    inc = load(os.path.join(run, "incidents.jsonl"))
    hooks = load(os.path.join(run, "webhook.jsonl"))
    tstart = [e for e in ev if e["event"] == "trial_start"]
    restarts = [e for e in ev if e["event"] == "restart"]
    fault = [e for e in ev if e["event"] == "fault_on"]
    loss = [e for e in ev if e["event"] == "loss_on"]
    rec = [e for e in ev if e["event"] == "recovery"]
    T0 = fault[0]["T0"] if fault else None
    L = loss[0]["L"] if loss else None
    E = rec[0]["E"] if rec else (inc[0]["E"] if inc else None)
    Rs = [t["R"] for t in tstart]
    kinds = [t["kinds"] for t in tstart]
    bounds = Rs + [E if E else 1e18]
    out = {"T0": T0, "L": L, "E": E, "R": Rs, "kinds": kinds, "valid": None, "procs": {}}
    if inc:
        out["valid"] = {"all_fired": inc[0]["all_fired"], "p99_ok": inc[0]["p99_ok"]}

    def trial_of(t):
        for k in range(len(Rs)):
            if bounds[k] <= t < bounds[k + 1]:
                return k + 1
        return 0 if (Rs and t < Rs[0]) else None

    for proc in ("A1", "B1", "X1"):
        polls = load(os.path.join(run, proc, "polls.jsonl"))
        P = {"alerts": {}, "trials": {}, "restarts": [], "hooks": []}
        rs = [r for r in restarts if r["proc"] == proc]
        P["restarts"] = [{"k": trial_of(r["t_kill"]), "t_kill_rel_R": round(r["t_kill"] - Rs[trial_of(r["t_kill"]) - 1], 1)
                          if trial_of(r["t_kill"]) else None, "outage_s": round(r["outage_s"], 1) if r["outage_s"] else None,
                          "wipe": r["wipe"], "wiped": r.get("wiped")} for r in rs]
        vp = [s for s in polls if T0 and s["t"] >= T0]
        for a in GUARD + UNK:
            g = grp(a)
            first = None
            fr = None
            for s in vp:
                if not valid(s) or (E and s["t"] >= E):
                    continue
                x = st(s, a)
                if x == "firing" and first is None:
                    first = s["groups"][g]
                elif x == "inactive" and first is not None and fr is None:
                    fr = s["groups"][g]
            rel = None
            stuck = None
            if E:
                for s in vp:
                    if s["t"] >= E and valid(s) and s["groups"][g] >= E and st(s, a) == "inactive":
                        rel = s["groups"][g] - E
                        break
                last_t = vp[-1]["t"] if vp else None
                stuck = rel is None or rel > 300
            A = {"first_firing_rel_T0": round(first - T0, 1) if first else None,
                 "FR": fr is not None, "FR_rel_trial": None, "release_delay_s": round(rel, 1) if rel is not None else None,
                 "stuck": stuck}
            if fr is not None:
                k = trial_of(fr)
                A["FR_trial"] = k
                A["FR_rel_R"] = round(fr - Rs[k - 1], 1) if k else None
            P["alerts"][a] = A
        # per trial / restart gaps
        for k in range(len(Rs)):
            R, nxt = Rs[k], bounds[k + 1]
            kind = kinds[k][proc]
            T = {"kind": kind, "alerts": {}}
            kills = [r for r in rs if R - 1 <= r["t_kill"] < nxt]
            for a in GUARD + (["paperSP_unknown"] if kind == "TL" else []):
                g = grp(a)
                if not kills:
                    seq = [s for s in vp if R <= s["t"] < nxt]
                    nf = sum(1 for s in seq if not (valid(s) and st(s, a) == "firing"))
                    T["alerts"][a] = {"no_restart": True, "polls_not_firing": nf, "polls": len(seq)}
                    continue
                k0 = kills[0]["t_kill"]
                before = [s for s in vp if s["t"] < k0 and valid(s) and st(s, a) == "firing"]
                last_before = before[-1]["t"] if before else None
                before_last = [s for s in vp if s["t"] < kills[-1]["t_kill"] and valid(s) and st(s, a) == "firing"]
                if before_last and last_before and before_last[-1]["t"] > k0:
                    last_before = before_last[-1]["t"]   # re-fired between two restarts: gap of the last one
                after = [s for s in vp if s["t"] > kills[-1]["t_kill"] and s["t"] < nxt]
                refire = next((s for s in after if valid(s) and st(s, a) == "firing"), None)
                # pending / inactive time after the first kill (valid polls), until re-fire or end of trial
                seq = [s for s in vp if s["t"] > k0 and s["t"] < (refire["t"] if refire else nxt)]
                pend = sum(1 for s in seq if valid(s) and st(s, a) == "pending") * 5
                inact = sum(1 for s in seq if valid(s) and st(s, a) == "inactive") * 5
                T["alerts"][a] = {
                    "last_firing_poll_rel_R": round(last_before - R, 1) if last_before else None,
                    "firing_between_restarts": (any(valid(s) and st(s, a) == "firing" for s in vp
                                                    if k0 < s["t"] < kills[-1]["t_kill"]) if len(kills) > 1 else None),
                    "refire_eval_rel_R": round(refire["groups"][g] - R, 1) if refire else None,
                    "refire_eval_minus_last_kill_s": round(refire["groups"][g] - kills[-1]["t_kill"], 1) if refire else None,
                    "not_firing_gap_s": round(refire["t"] - last_before, 1) if (refire and last_before) else None,
                    "refired_in_trial": refire is not None,
                    "pending_s_valid_polls": pend, "inactive_s_valid_polls": inact}
                if kind == "TL" and a == "paperSP_unknown":
                    post = [s for s in after if valid(s)]
                    T["alerts"][a]["unknown_valid_polls_after_restart"] = len(post)
                    T["alerts"][a]["unknown_not_firing_polls_after_restart"] = sum(
                        1 for s in post if st(s, a) != "firing")
                    T["alerts"][a]["first_valid_poll_rel_R"] = round(post[0]["t"] - R, 1) if post else None
            # Alertmanager API view: polls in which the alert is absent from /api/v2/alerts
            amv = [s for s in vp if R <= s["t"] < nxt and s.get("am_up")]
            T["am_absent_s"] = {a: 5 * sum(1 for s in amv if a not in (s.get("am") or {})) for a in GUARD}
            if kills:
                pre = [s for s in vp if s["t"] < kills[0]["t_kill"] and s.get("am_up")]
                T["am_endsAt_at_kill_rel_R"] = {}
                for a in GUARD:
                    x = (pre[-1].get("am") or {}).get(a) if pre else None
                    T["am_endsAt_at_kill_rel_R"][a] = round(ts_parse(x[2]) - R, 1) if x else None
            P["trials"][k + 1] = T
        # webhook notifications for this process
        hk = [h for h in hooks if h["path"].rstrip("/").endswith("/" + proc)]
        first_fire_note = {}
        for h in hk:
            for al in h["alerts"]:
                a = al["alertname"]
                if a not in GUARD + UNK:
                    continue
                if al["status"] == "firing":
                    first_fire_note.setdefault(a, h["t"])
                P["hooks"].append({"t": h["t"], "rel_T0": round(h["t"] - T0, 1) if T0 else None,
                                   "trial": trial_of(h["t"]) if T0 and h["t"] >= T0 else None,
                                   "rel_R": (round(h["t"] - Rs[trial_of(h["t"]) - 1], 1)
                                             if T0 and h["t"] >= T0 and trial_of(h["t"]) else None),
                                   "after_E": bool(E and h["t"] >= E), "alertname": a, "status": al["status"],
                                   "group_status": h["status"]})
        fc = {}
        for a in GUARD:
            ff = first_fire_note.get(a)
            res = [x for x in P["hooks"] if x["alertname"] == a and x["status"] == "resolved" and ff
                   and x["t"] > ff and not x["after_E"] and T0 and x["t"] >= T0]
            fc[a] = [{"trial": x["trial"], "rel_R": x["rel_R"]} for x in res]
        P["false_closures"] = fc
        out["procs"][proc] = P
    json.dump(out, open(os.path.join(HERE, "summary.json"), "w"), indent=1)
    return out


if __name__ == "__main__":
    o = main(sys.argv[1])
    print(json.dumps({p: {"FC": v["false_closures"], "FR": {a: v["alerts"][a]["FR"] for a in GUARD}}
                      for p, v in o["procs"].items()}, indent=0)[:3000])
