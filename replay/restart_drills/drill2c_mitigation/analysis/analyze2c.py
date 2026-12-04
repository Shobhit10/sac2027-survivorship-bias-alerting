"""Drill 2c analysis: per process/variant/trial/alert measures (a)-(e) of PROTOCOL.md section 3.

  python -B analyze2c.py ..\\runs\\c1  -> summary.json, tables.md (in this folder)
"""
import json
import math
import os
import sys

sys.path.insert(0, os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "harness")))
from chain2c import ts_parse  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
PROCS = ["P1", "P2", "P3"]
GUARD = ["paperSP_latch", "paperSP_latch_hold", "paperSQ_latch", "paperSQ_latch_hold"]
UNK = ["paperSP_unknown", "paperSQ_unknown"]
GROUPS = ["paper-s-v2c-persist", "paper-s-v2c-persist-m2"]
GROUP = {"paperSP": "paper-s-v2c-persist", "paperSQ": "paper-s-v2c-persist-m2"}
VARIANT = {("P1", "paperSP"): "REF", ("P1", "paperSQ"): "M2-only (expl.)", ("P2", "paperSP"): "M1",
           ("P3", "paperSP"): "M1", ("P2", "paperSQ"): "M1+M2", ("P3", "paperSQ"): "M1+M2"}
KIND = {1: "S120", 2: "PD", 3: "S300", 4: "TL"}


def load(path):
    out = []
    if os.path.exists(path):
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
    return all((g.get(n) or 0) >= (s.get("pstart") or 0) for n in GROUPS)


def st(s, a):
    return (s.get("alerts", {}).get(a) or [None])[0]


def ev_time(s, a):
    return (s.get("groups") or {}).get(GROUP[a.split("_")[0]]) or s["t"]


def r1(x):
    return None if x is None else round(x, 1)


def main(run):
    events = load(os.path.join(run, "events.jsonl"))
    incs = load(os.path.join(run, "incidents.jsonl"))
    if incs:
        inc = incs[0]
    else:  # partial (in-progress) analysis for debugging only
        import time
        ts = [e for e in events if e["event"] == "trial_start"]
        fo = next(e for e in events if e["event"] == "fault_on")
        inc = {"T0": fo["T0"], "E": time.time(), "trials": [{"R": e["R"]} for e in ts], "all_fired": None,
               "p99_ok": None, "released_before_E": []}
        while len(inc["trials"]) < 5:
            inc["trials"].append({"R": inc["E"] + 1e6})
    hook = load(os.path.join(run, "webhook.jsonl"))
    polls = {p: load(os.path.join(run, p, "polls.jsonl")) for p in PROCS}
    T0, E = inc["T0"], inc["E"]
    trials = inc["trials"]
    Rs = [t["R"] for t in trials]
    restarts = [e for e in events if e["event"] == "restart"]
    notes = []
    for h in hook:
        p = h["path"].rsplit("/", 1)[-1]
        for a in h["alerts"]:
            notes.append({"t": h["t"], "proc": p, "alert": a["alertname"], "status": a["status"],
                          "startsAt": a["startsAt"], "endsAt": a["endsAt"]})
    notes.sort(key=lambda x: x["t"])

    def first_fire_note(p, a):
        for n in notes:
            if n["proc"] == p and n["alert"] == a and n["status"] == "firing" and n["t"] >= T0:
                return n["t"]
        return None

    rows, rec_rows, nf_rows, startup_rows = [], [], [], []
    for p in PROCS:
        ps = polls[p]
        vps = [s for s in ps if valid(s)]
        for a in GUARD:
            pref = a.split("_")[0]
            var = VARIANT[(p, pref)]
            ff_note = first_fire_note(p, a)
            ff_poll = next((s["t"] for s in vps if s["t"] >= T0 and st(s, a) == "firing"), None)
            for k in range(1, 5):
                R = Rs[k - 1]
                end = Rs[k] if k < 4 else E
                rs = sorted([r for r in restarts if r["proc"] == p and R - 1 <= r["t_kill"] < end],
                            key=lambda r: r["t_kill"])
                kill = rs[0]["t_kill"] if rs else None
                last_start = rs[-1]["t_start"] if rs else None
                pre = [s for s in ps if kill and s["t"] < kill and s.get("am_up")]
                am_ends = None
                if pre:
                    am_ends = ts_parse(((pre[-1].get("am") or {}).get(a) or [None, None, None])[2])
                win = [s for s in vps if R <= s["t"] < end]
                refire = next((ev_time(s, a) for s in win if last_start and s["t"] >= last_start
                               and st(s, a) == "firing"), None)
                between = None
                if KIND[k] == "PD" and len(rs) == 2:
                    between = any(st(s, a) == "firing" for s in win if rs[0]["t_start"] <= s["t"] < rs[1]["t_kill"])
                fr = next((ev_time(s, a) for s in win if st(s, a) == "inactive" and ff_poll and s["t"] > ff_poll), None)
                pend = sum(5 for s in win if st(s, a) == "pending")
                inact = sum(5 for s in win if st(s, a) == "inactive")
                res = [n["t"] for n in notes if n["proc"] == p and n["alert"] == a and n["status"] == "resolved"
                       and R <= n["t"] < end and n["t"] < E and ff_note and n["t"] > ff_note]
                refire_note = None
                if res:
                    refire_note = next((n["t"] for n in notes if n["proc"] == p and n["alert"] == a
                                        and n["status"] == "firing" and n["t"] > res[0]), None)
                censored = None
                if k == 4 and not res and fr is not None:
                    later = [n["t"] for n in notes if n["proc"] == p and n["alert"] == a and n["status"] == "resolved"
                             and n["t"] >= E]
                    censored = r1(later[0] - R) if later else "not observed"
                absent = sum(5 for s in ps if R <= s["t"] < end and s.get("am_up") and a not in (s.get("am") or {}))
                rows.append({"proc": p, "variant": var, "alert": "hold" if a.endswith("hold") else "latch",
                             "alertname": a, "trial": k, "kind": KIND[k],
                             "outage_s": [r1(r["outage_s"]) for r in rs],
                             "am_endsAt_at_kill_relR": r1(am_ends - R) if am_ends else None,
                             "refire_relR": r1(refire - R) if refire else None, "fired_between_PD": between,
                             "pending_s": pend, "inactive_s": inact,
                             "rule_FR_relR": r1(fr - R) if fr else None,
                             "AM_RESOLVED_relR": r1(res[0] - R) if res else None, "n_resolved": len(res),
                             "AM_FIRING_again_relR": r1(refire_note - R) if refire_note else None,
                             "absent_from_AM_s": absent, "TL_resolved_after_E_relR": censored})
            # genuine recovery
            before = [s for s in vps if s["t"] < E]
            st_E = st(before[-1], a) if before else None
            rel = next((ev_time(s, a) for s in vps if s["t"] >= E and st(s, a) == "inactive"), None)
            resn = next((n["t"] for n in notes if n["proc"] == p and n["alert"] == a and n["status"] == "resolved"
                         and n["t"] >= E), None)
            rec_rows.append({"proc": p, "variant": var, "alertname": a, "state_at_E": st_E,
                             "release_delay_s": r1(rel - E) if rel else None,
                             "resolved_note_after_E_s": r1(resn - E) if resn else None,
                             "resolved_minus_release_s": r1(resn - rel) if (resn and rel) else None,
                             "stuck": (st_E == "firing" and (rel is None or rel - E > 360))})
        # no-fault control and startup (exploratory)
        RNF = Rs[4]
        nfr = [r for r in restarts if r["proc"] == p and r["t_kill"] >= RNF - 1]
        t_start = nfr[0]["t_start"] if nfr else RNF
        pre_fault = next((e["t"] for e in events if e["event"] == "pre_fault"), T0)
        for label, a0, b0 in (("NF", t_start, RNF + 400), ("startup", ps[0]["pstart"] if ps else 0, pre_fault)):
            win = [s for s in vps if a0 <= s["t"] <= b0]
            suff1 = {pref: next((s["t"] - a0 for s in win if s.get("v", {}).get(pref + ":catalogue_suff") == 1), None)
                     for pref in ("paperSP", "paperSQ")}
            first_eval = next((ev_time(s, "paperSQ_latch") - a0 for s in win), None)
            for a in GUARD + UNK:
                pref = a.split("_")[0]
                fir = [s for s in win if st(s, a) == "firing"]
                fn = [n for n in notes if n["proc"] == p and n["alert"] == a and a0 <= n["t"] <= b0 + 60]
                (nf_rows if label == "NF" else startup_rows).append({
                    "proc": p, "variant": VARIANT[(p, pref)], "alertname": a,
                    "first_eval_rel_start": r1(first_eval), "suff1_rel_start": r1(suff1[pref]),
                    "pending_s": sum(5 for s in win if st(s, a) == "pending"),
                    "firing_polls": len(fir), "firing_s": 5 * len(fir),
                    "first_firing_rel_start": r1(ev_time(fir[0], a) - a0) if fir else None,
                    "last_firing_rel_start": r1(ev_time(fir[-1], a) - a0) if fir else None,
                    "FIRING_notes": sum(1 for n in fn if n["status"] == "firing"),
                    "RESOLVED_notes": sum(1 for n in fn if n["status"] == "resolved"),
                    "first_FIRING_note_rel_start": r1(next((n["t"] - a0 for n in fn if n["status"] == "firing"), None)),
                    "first_RESOLVED_note_rel_start": r1(next((n["t"] - a0 for n in fn if n["status"] == "resolved"),
                                                             None))})
    # resend period / endsAt under each flag set (during the held incident, before R1)
    resend = {}
    for p in PROCS:
        for a in ("paperSP_latch", "paperSQ_latch"):
            seen, prev = [], None
            for s in polls[p]:
                if not (T0 <= s["t"] < E) or not s.get("am_up"):
                    continue
                x = (s.get("am") or {}).get(a)
                if not x or x[0] != "active":
                    continue
                e = ts_parse(x[2])
                if prev is None or abs(e - prev) > 1:
                    seen.append((s["t"], e))
                    prev = e
            per = [round(seen[i][1] - seen[i - 1][1], 1) for i in range(1, len(seen))]
            lead = [round(e - t, 1) for t, e in seen]
            resend[p + ":" + a] = {"endsAt_increments_s": per, "endsAt_minus_first_seen_s": lead}
    # pre-trial RESOLVED notifications (T0..R1) for guard alerts
    pre_res = [n for n in notes if n["alert"] in GUARD and n["status"] == "resolved" and T0 <= n["t"] < Rs[0]]
    # counts
    counts = []
    for var in ("REF", "M1", "M1+M2", "M2-only (expl.)"):
        for al in ("latch", "hold"):
            for kind in ("S120", "PD", "S300", "TL", "S120+PD+S300"):
                kinds = kind.split("+")
                rr = [r for r in rows if r["variant"] == var and r["alert"] == al and r["kind"] in kinds]
                n = len(rr)
                ka = sum(1 for r in rr if r["AM_RESOLVED_relR"] is not None)
                kb = sum(1 for r in rr if r["rule_FR_relR"] is not None)
                counts.append({"variant": var, "alert": al, "cond": kind, "n": n, "AM_resolved": ka,
                               "AM_ci": cp(ka, n), "rule_FR": kb, "FR_ci": cp(kb, n)})
    nfc = []
    for var in ("REF", "M1", "M1+M2", "M2-only (expl.)", "M2 (all flags)"):
        for al in ("latch", "hold"):
            vv = ["M1+M2", "M2-only (expl.)"] if var == "M2 (all flags)" else [var]
            rr = [r for r in nf_rows if r["variant"] in vv and r["alertname"].endswith("_latch" if al == "latch"
                                                                                      else "_latch_hold")]
            k = sum(1 for r in rr if r["firing_polls"] > 0)
            kn = sum(1 for r in rr if r["FIRING_notes"] > 0)
            nfc.append({"variant": var, "alert": al, "n": len(rr), "false_firing": k, "ci": cp(k, len(rr)),
                        "FIRING_note": kn, "ci_note": cp(kn, len(rr))})
    out = {"run": run, "T0": T0, "E": E, "R": Rs, "trials": trials, "rows": rows, "recovery": rec_rows,
           "nf": nf_rows, "startup": startup_rows, "resend": resend, "pre_trial_resolved": pre_res,
           "counts": counts, "nf_counts": nfc, "pre_fault_ok": inc.get("pre_fault_ok"), "all_fired": inc["all_fired"],
           "p99_ok": inc["p99_ok"], "released_before_E": inc["released_before_E"],
           "restarts": [{k: r1(v) if isinstance(v, float) and k in ("outage_s",) else v for k, v in r.items()
                         if k in ("proc", "t_kill", "outage_s", "downtime_req", "wipe", "wiped")} for r in restarts]}
    json.dump(out, open(os.path.join(HERE, "summary.json"), "w"), indent=1)

    L = ["# Drill 2c tables (generated by analyze2c.py)", "",
         "T0=%.1f E=%.1f; R_k rel T0: %s; all_fired=%s p99_ok=%s pre_fault_ok=%s" % (
             T0, E, [round(r - T0, 1) for r in Rs], inc["all_fired"], inc["p99_ok"], inc.get("pre_fault_ok")), "",
         "Restart outages: " + "; ".join("%s k%s %s %.1fs%s" % (r["proc"], i, r["downtime_req"], r["outage_s"] or -1,
                                                                  " wipe=%s" % (r["wiped"],) if r["wipe"] else "")
                                         for i, r in enumerate(restarts)), "",
         "Pre-trial RESOLVED (T0..R1) guard notifications: %d" % len(pre_res), "",
         "## Per trial", "",
         "| proc | variant | alert | trial | kind | outage(s) | AM endsAt at kill (rel R) | re-fire (rel R) | fired between PD | pending s | inactive s | rule FR (rel R) | AM RESOLVED (rel R) | AM FIRING again | absent from AM (s) | TL RESOLVED after E (rel R) |",
         "|" + "---|" * 16]
    for r in rows:
        L.append("| %s | %s | %s | %d | %s | %s | %s | %s | %s | %d | %d | %s | %s | %s | %d | %s |" % (
            r["proc"], r["variant"], r["alert"], r["trial"], r["kind"], ",".join(str(x) for x in r["outage_s"]),
            r["am_endsAt_at_kill_relR"], r["refire_relR"], r["fired_between_PD"], r["pending_s"], r["inactive_s"],
            r["rule_FR_relR"], r["AM_RESOLVED_relR"], r["AM_FIRING_again_relR"], r["absent_from_AM_s"],
            r["TL_resolved_after_E_relR"]))
    L += ["", "## Counts (exact 95% CIs)", "", "| variant | alert | condition | n | AM RESOLVED while fault persists | rule FR |",
          "|---|---|---|---|---|---|"]
    for c in counts:
        L.append("| %s | %s | %s | %d | %d/%d %s | %d/%d %s |" % (c["variant"], c["alert"], c["cond"], c["n"],
                                                               c["AM_resolved"], c["n"], list(c["AM_ci"]),
                                                               c["rule_FR"], c["n"], list(c["FR_ci"])))
    L += ["", "## Genuine recovery", "", "| proc | variant | alert | state at E | release delay (s) | RESOLVED note after E (s) | RESOLVED - release (s) | stuck |",
          "|---|---|---|---|---|---|---|---|"]
    for r in rec_rows:
        L.append("| %s | %s | %s | %s | %s | %s | %s | %s |" % (r["proc"], r["variant"], r["alertname"], r["state_at_E"],
                                                              r["release_delay_s"], r["resolved_note_after_E_s"],
                                                              r["resolved_minus_release_s"], r["stuck"]))
    for label, rr in (("No-fault TSDB-loss control (NF)", nf_rows), ("Startup with empty TSDB (exploratory, pre-lock)",
                                                                    startup_rows)):
        L += ["", "## " + label, "", "| proc | variant | alert | first eval (s) | suff=1 (s) | pending s | firing s | first firing (s) | last firing (s) | FIRING notes | RESOLVED notes | first FIRING note (s) | first RESOLVED note (s) |",
              "|" + "---|" * 13]
        for r in rr:
            L.append("| %s | %s | %s | %s | %s | %d | %d | %s | %s | %d | %d | %s | %s |" % (
                r["proc"], r["variant"], r["alertname"], r["first_eval_rel_start"], r["suff1_rel_start"],
                r["pending_s"], r["firing_s"], r["first_firing_rel_start"], r["last_firing_rel_start"],
                r["FIRING_notes"], r["RESOLVED_notes"], r["first_FIRING_note_rel_start"],
                r["first_RESOLVED_note_rel_start"]))
    L += ["", "## NF counts", "", "| variant | alert | n | false firing (rule) | FIRING notification |", "|---|---|---|---|---|"]
    for c in nfc:
        L.append("| %s | %s | %d | %d/%d %s | %d/%d %s |" % (c["variant"], c["alert"], c["n"], c["false_firing"], c["n"],
                                                            list(c["ci"]), c["FIRING_note"], c["n"], list(c["ci_note"])))
    L += ["", "## Resend / endsAt in Alertmanager (T0..E; distinct endsAt values while active)", ""]
    for k, v in resend.items():
        L.append("- %s: endsAt increments %s; endsAt - first seen %s" % (k, v["endsAt_increments_s"],
                                                                         v["endsAt_minus_first_seen_s"]))
    open(os.path.join(HERE, "tables.md"), "w", encoding="utf-8").write("\n".join(L) + "\n")
    print("\n".join(L))


if __name__ == "__main__":
    main(sys.argv[1])
