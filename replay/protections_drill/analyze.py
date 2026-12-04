"""Drill 4 (Table 2 cells) analysis. Run offline from the drill folder root:

    python -B analyze.py

Reads logs/<lane>/{events.jsonl, polls.jsonl[.gz], raw_dump.json[.gz]} for every lane directory whose name matches
P<k> (partial loss) or T<k> (total loss). Writes analysis/summary.json, analysis/tables.md and HEADLINE.json.
Deterministic: only times relative to the lane's loss onset L / end E are written; no wall-clock or absolute paths.
Definitions: PROTOCOL.md section 5.
"""
import gzip
import json
import os
import re
from collections import defaultdict

ROOT = os.path.dirname(os.path.abspath(__file__))
LOGS = os.path.join(ROOT, "logs")
OUT = os.path.join(ROOT, "analysis")

SHAPES = ["P99", "Unh", "UnhFB", "Slow", "SlowFB"]
KFF = ["0", "1m", "5m", "15m"]
KFF_S = {"0": 0, "1m": 60, "5m": 300, "15m": 900}
LOSS_KIND = {"P99": "persists", "Unh": "empties", "UnhFB": "fallback", "Slow": "empties", "SlowFB": "fallback"}
COMPANION = {"P99": "D4_AbsentIn_Bucket", "Slow": "D4_AbsentIn_Bucket", "SlowFB": "D4_AbsentIn_Bucket",
             "Unh": "D4_AbsentIn_Health", "UnhFB": "D4_AbsentIn_Health"}
GUARD = ["paperS_latch", "paperS_latch_hold"]
GUARD_EXTRA = ["paperS_unknown", "paperS_insufficient", "paperS_H3q_dest", "paperS_kff5m", "paperS_H2_gate"]
TRANSPLANT = {"D4T_Unh_v2clatch": "empties", "D4T_UnhFB_v2clatch": "fallback"}
ABSENT = ["D4_AbsentIn_Bucket", "D4_AbsentIn_Health", "D4_AbsentOut_P99", "D4_AbsentOut_Unh", "D4_AbsentOut_UnhFB"]
GSHAPES = {"P99": "persists", "Empty": "empties", "GateQ": "empties (gate inside query)", "Fallback": "fallback"}
GCFGS = ["a", "b"]
DRAIN = 180.0   # s after L: the 2m rate window plus one evaluation and slack


def r1(x):
    return None if x is None else round(x, 1)


def open_any(base):
    if os.path.exists(base):
        return open(base, "rt", encoding="utf-8")
    if os.path.exists(base + ".gz"):
        return gzip.open(base + ".gz", "rt", encoding="utf-8")
    return None


def load_lane(d):
    ev = {}
    with open_any(os.path.join(d, "events.jsonl")) as f:
        for line in f:
            r = json.loads(line)
            ev.setdefault(r["ev"], r)
    polls = []
    f = open_any(os.path.join(d, "polls.jsonl"))
    if f:
        with f:
            for line in f:
                line = line.strip()
                if line:
                    polls.append(json.loads(line))
    f = open_any(os.path.join(d, "raw_dump.json"))
    raw = json.load(f)["raw"] if f else {}
    if f:
        f.close()
    return ev, polls, raw


def ts_set(raw, name, pred=None):
    out = set()
    res = raw.get(name)
    if not isinstance(res, list):
        return out
    for s in res:
        if pred and not pred(s["metric"]):
            continue
        for t, v in s["values"]:
            out.add(round(float(t), 3))
    return out


def ts_vals(raw, name):
    out = {}
    res = raw.get(name)
    if not isinstance(res, list):
        return out
    for s in res:
        for t, v in s["values"]:
            out[round(float(t), 3)] = float(v)
    return out


def tick_name(alert):
    if alert.startswith("paperS_"):
        return "paperS:eval_tick"
    if alert.startswith("D4T_"):
        return "d4t:eval_tick"
    return "d4:eval_tick"


def track(ticks, firing, L, E):
    before = [t for t in ticks if t <= L]
    at_L = bool(before) and before[-1] in firing
    during = [t for t in ticks if L < t < E]
    first_off = next((t for t in during if t not in firing), None)
    first_on = next((t for t in during if t in firing), None)
    on_during = sum(1 for t in during if t in firing)
    refire = first_off is not None and any(t in firing for t in during if t > first_off)
    last_before_E = during[-1] in firing if during else None
    post = [t for t in ticks if t >= E]
    rel = next((t for t in post if t not in firing), None)
    at_E = bool(post) and post[0] in firing
    return {"firing_at_L": at_L, "ticks_during": len(during), "firing_ticks_during": on_during,
            "first_off_s": r1(first_off - L) if first_off is not None else None,
            "first_on_s": r1(first_on - L) if first_on is not None else None,
            "refired_before_E": refire, "firing_last_tick_before_E": last_before_E, "firing_first_tick_at_or_after_E": at_E,
            "release_after_E_s": r1(rel - E) if (rel is not None and at_E) else None}


def alert_outcome(tr):
    if not tr["firing_at_L"]:
        return "not_firing_at_L"
    if tr["ticks_during"] == 0:
        return "no_data"
    if tr["first_off_s"] is None:
        return "held"
    return "resolved_during_fault"


def presence(raw, rec, tick, a, b):
    ticks = sorted(t for t in ts_set(raw, tick) if a <= t < b)
    vals = ts_vals(raw, rec)
    pres = [vals[t] for t in ticks if t in vals]
    return {"ticks": len(ticks), "present": len(pres),
            "min": None if not pres else round(min(pres), 4), "max": None if not pres else round(max(pres), 4)}


def gclass(rule):
    if rule is None:
        return "unlisted"
    sts = [(a[0] or "") for a in rule.get("alerts", [])]
    if any(("NoData" in s) or ("Error" in s) for s in sts):
        return "missing_data"
    if any(s.startswith("Alerting") for s in sts):
        return "alerting"
    if any(s.startswith("Pending") for s in sts):
        return "pending"
    return "normal"


def graf_track(polls, title, L, E):
    seq = [(p["t"], gclass(p["graf"].get(title))) for p in polls if "graf" in p]
    before = [c for t, c in seq if t <= L]
    at_L = before[-1] if before else None
    during = [(t, c) for t, c in seq if L < t < E]
    first_md = next((t for t, c in during if c == "missing_data"), None)
    first_normal = next((t for t, c in during if c == "normal"), None)
    states = sorted(set(c for t, c in during))
    nonnormal_after_md = None
    if first_md is not None:
        aft = [c for t, c in during if t >= first_md]
        nonnormal_after_md = "%d/%d" % (sum(1 for c in aft if c != "normal"), len(aft))
    if at_L != "alerting":
        out = "not_alerting_at_L"
    elif first_md is not None:
        out = "noticed_missing_data"
    elif first_normal is not None:
        out = "unnoticed_normal"
    elif during and all(c == "alerting" for t, c in during):
        out = "stays_alerting"
    else:
        out = "other"
    post = [(t, c) for t, c in seq if t >= E]
    back = next((t for t, c in post if c == "normal"), None)
    return {"state_at_L": at_L, "outcome": out, "polls_during": len(during), "states_during": states,
            "first_missing_data_s": r1(first_md - L) if first_md is not None else None,
            "first_normal_s": r1(first_normal - L) if first_normal is not None else None,
            "nonnormal_polls_after_first_missing_data": nonnormal_after_md,
            "normal_after_E_s": r1(back - E) if back is not None else None}


def analyze_lane(name, d):
    ev, polls, raw = load_lane(d)
    plan = ev.get("plan", {})
    kind = plan.get("kind")
    out = {"lane": name, "kind": kind, "complete": all(k in ev for k in ("fault_start", "loss_start", "end", "dumped"))}
    if not out["complete"]:
        out["events"] = sorted(ev)
        return out
    T0, L, E = ev["fault_start"]["T0"], ev["loss_start"]["L"], ev["end"]["E"]
    out["timing"] = {"pre_ok_after_setup_s": r1(ev["pre_ok"]["t"] - ev["setup"]["t"]), "j1_s": r1(plan["j1"]),
                     "j2_s": r1(plan["j2"]), "fault_to_all_firing_s": r1(ev["all_firing"]["t"] - T0),
                     "all_firing_ok": ev["all_firing"].get("ok"), "not_firing_at_check": ev["all_firing"].get("not_firing"),
                     "fault_to_loss_s": r1(L - T0), "loss_to_end_s": r1(E - L),
                     "settled_ok": ev.get("settled", {}).get("ok"), "n_lost": len(plan.get("lost", [])),
                     "n_faulty": len(plan.get("faulty", []))}
    alerts = defaultdict(set)
    for s in (raw.get("ALERTS") or []):
        if s["metric"].get("alertstate") == "firing":
            for t, v in s["values"]:
                alerts[s["metric"]["alertname"]].add(round(float(t), 3))
    ticks = {k: sorted(ts_set(raw, k)) for k in ("paperS:eval_tick", "d4:eval_tick", "d4t:eval_tick")}
    names = ["D4_%s_kff%s" % (s, k) for s in SHAPES for k in KFF] + GUARD + GUARD_EXTRA + list(TRANSPLANT) + ABSENT
    res = {}
    for n in names:
        tr = track(ticks[tick_name(n)], alerts.get(n, set()), L, E)
        tr["outcome"] = alert_outcome(tr)
        res[n] = tr
    out["alerts"] = res
    wit = {}
    for rec, tick in (("paperS:catalogue_p99_dest_ms", "paperS:eval_tick"), ("paperS:catalogue_suff", "paperS:eval_tick"),
                      ("paperS:catalogue_missing_count", "paperS:eval_tick"), ("d4:agg_P99", "d4:eval_tick"),
                      ("d4:agg_Unh", "d4:eval_tick"), ("d4:agg_UnhFB", "d4:eval_tick"), ("d4:agg_Slow", "d4:eval_tick"),
                      ("d4:agg_SlowFB", "d4:eval_tick"), ("d4:inputs_bucket_series", "d4:eval_tick"),
                      ("d4:inputs_health_series", "d4:eval_tick")):
        wit[rec] = {"pre_loss_60s": presence(raw, rec, tick, L - 60, L), "loss_all": presence(raw, rec, tick, L, E),
                    "loss_after_drain": presence(raw, rec, tick, L + DRAIN, E)}
    out["witness"] = wit
    if kind == "partial":
        g = {}
        for gs in GSHAPES:
            for c in GCFGS:
                title = "G_%s_%s_%s" % (gs, c, name)
                g[title] = graf_track(polls, title, L, E)
        out["grafana"] = g
        out["grafana_polls"] = sum(1 for p in polls if "graf" in p)
    return out


def kn(xs):
    return "%d/%d" % (sum(1 for x in xs if x), len(xs))


def cells(lanes):
    C = {}
    by = defaultdict(list)
    for ln in lanes:
        if ln.get("complete"):
            by[ln["kind"]].append(ln)
    cols = {"total": ("total", None), "persists": ("partial", ["P99"]), "empties": ("partial", ["Unh", "Slow"]),
            "fallback": ("partial", ["UnhFB", "SlowFB"])}
    for col, (kind, shapes) in cols.items():
        L = by.get(kind, [])
        sh = shapes or SHAPES
        # for + kff
        for k in KFF:
            obs = []
            for ln in L:
                for s in sh:
                    tr = ln["alerts"]["D4_%s_kff%s" % (s, k)]
                    if tr["outcome"] in ("held", "resolved_during_fault"):
                        obs.append((ln["lane"], s, tr))
            res = [o[2]["outcome"] == "resolved_during_fault" for o in obs]
            delays = []
            for lane, s, tr in obs:
                base = next(x for x in L if x["lane"] == lane)["alerts"]["D4_%s_kff0" % s]
                if tr["first_off_s"] is not None and base["first_off_s"] is not None:
                    delays.append(round(tr["first_off_s"] - base["first_off_s"], 1))
            C["kff%s|%s" % (k, col)] = {
                "resolved_during_fault": kn(res), "n_lanes": len(L), "shapes": sh,
                "resolve_after_L_s": sorted(o[2]["first_off_s"] for o in obs if o[2]["first_off_s"] is not None),
                "extra_delay_vs_kff0_s": sorted(delays),
                "not_firing_at_L": sum(1 for ln in L for s in sh
                                       if ln["alerts"]["D4_%s_kff%s" % (s, k)]["outcome"] == "not_firing_at_L")}
        # absent() input companions, judged only where the shape's plain rule was firing at L
        obs = {}
        for ln in L:
            for s in sh:
                if ln["alerts"]["D4_%s_kff0" % s]["firing_at_L"]:
                    tr = ln["alerts"][COMPANION[s]]
                    obs[(ln["lane"], COMPANION[s])] = (tr["first_on_s"] is not None, tr["first_on_s"])
        obs = [obs[k] for k in sorted(obs)]
        C["absent_in|%s" % col] = {"fired_during_fault": kn([o[0] for o in obs]),
                                   "onset_after_L_s": sorted(o[1] for o in obs if o[1] is not None),
                                   "companions": sorted(set(COMPANION[s] for s in sh))}
        # guard v2c (shipped): its own trigger is the pooled p99, so only total and persists are its loss kinds
        # (empties / fallback: N/A by construction; witness below)
        for gname in (GUARD if col in ("total", "persists") else []):
            trs = [ln["alerts"][gname] for ln in L]
            C["%s|%s" % (gname, col)] = {"held": kn([t["outcome"] == "held" for t in trs]),
                                         "firing_at_L": kn([t["firing_at_L"] for t in trs]),
                                         "release_after_E_s": sorted(t["release_after_E_s"] for t in trs
                                                                     if t["release_after_E_s"] is not None)}
        trs = [ln["alerts"]["paperS_unknown"] for ln in L] if col in ("total", "persists") else []
        if trs:
            C["paperS_unknown|%s" % col] = {"fired_during_fault": kn([t["first_on_s"] is not None for t in trs]),
                                            "onset_after_L_s": sorted(t["first_on_s"] for t in trs
                                                                      if t["first_on_s"] is not None)}
    # exploratory transplant (partial lanes)
    for s in SHAPES:
        for k in KFF:
            for kind in ("partial", "total"):
                trs = [ln["alerts"]["D4_%s_kff%s" % (s, k)] for ln in by.get(kind, [])]
                v = [t for t in trs if t["outcome"] in ("held", "resolved_during_fault")]
                C["kff%s|shape:%s|%s" % (k, s, kind)] = {
                    "resolved_during_fault": kn([t["outcome"] == "resolved_during_fault" for t in v]),
                    "resolve_after_L_s": sorted(t["first_off_s"] for t in v if t["first_off_s"] is not None)}
    for n, col in TRANSPLANT.items():
        trs = [ln["alerts"][n] for ln in by.get("partial", [])]
        C["%s|%s" % (n, col)] = {"held": kn([t["outcome"] == "held" for t in trs]),
                                 "firing_at_L": kn([t["firing_at_L"] for t in trs]),
                                 "release_after_E_s": sorted(t["release_after_E_s"] for t in trs
                                                             if t["release_after_E_s"] is not None)}
    for n in list(TRANSPLANT):
        trs = [ln["alerts"][n] for ln in by.get("total", [])]
        C["%s|total" % n] = {"held": kn([t["outcome"] == "held" for t in trs]),
                             "firing_at_L": kn([t["firing_at_L"] for t in trs])}
    # output-level absent (diagnostic)
    for n in ("D4_AbsentOut_P99", "D4_AbsentOut_Unh", "D4_AbsentOut_UnhFB"):
        for kind in ("partial", "total"):
            trs = [ln["alerts"][n] for ln in by.get(kind, [])]
            C["%s|%s" % (n, kind)] = {"fired_during_fault": kn([t["first_on_s"] is not None for t in trs]),
                                      "firing_at_L": kn([t["firing_at_L"] for t in trs])}
    # v2c trigger witness: does the shipped guard's own trigger aggregate persist, empty or fall back?
    for kind in ("partial", "total"):
        ws = [ln["witness"]["paperS:catalogue_p99_dest_ms"]["loss_after_drain"] for ln in by.get(kind, [])]
        C["v2c_trigger_witness|%s" % kind] = {
            "present_ticks": "%d/%d" % (sum(w["present"] for w in ws), sum(w["ticks"] for w in ws)),
            "max_value_ms": max([w["max"] for w in ws if w["max"] is not None], default=None)}
        ss = [ln["witness"]["paperS:catalogue_suff"]["loss_all"] for ln in by.get(kind, [])]
        C["v2c_suff_witness|%s" % kind] = {
            "present_ticks": "%d/%d" % (sum(w["present"] for w in ss), sum(w["ticks"] for w in ss)),
            "max_value": max([w["max"] for w in ss if w["max"] is not None], default=None)}
    # Grafana (partial lanes)
    for gs, col in GSHAPES.items():
        for c in GCFGS:
            trs = [ln["grafana"]["G_%s_%s_%s" % (gs, c, ln["lane"])] for ln in by.get("partial", []) if "grafana" in ln]
            valid = [t for t in trs if t["state_at_L"] == "alerting"]
            C["grafana_%s_%s" % (gs, c)] = {
                "column": col, "alerting_at_L": "%d/%d" % (len(valid), len(trs)),
                "noticed_missing_data": kn([t["outcome"] == "noticed_missing_data" for t in valid]),
                "unnoticed_normal": kn([t["outcome"] == "unnoticed_normal" for t in valid]),
                "stays_alerting": kn([t["outcome"] == "stays_alerting" for t in valid]),
                "first_missing_data_s": sorted(t["first_missing_data_s"] for t in valid if t["first_missing_data_s"] is not None),
                "first_normal_s": sorted(t["first_normal_s"] for t in valid if t["first_normal_s"] is not None)}
    return C


def headline(C):
    H = {}
    for col in ("total", "persists", "empties", "fallback"):
        for k in ("1m", "5m", "15m"):
            H["kff%s_%s_resolved_during_fault" % (k, col)] = C["kff%s|%s" % (k, col)]["resolved_during_fault"]
        H["kff0_%s_resolved_during_fault" % col] = C["kff0|%s" % col]["resolved_during_fault"]
        H["absent_in_%s_fired" % col] = C["absent_in|%s" % col]["fired_during_fault"]
        if col in ("total", "persists"):
            H["v2c_latch_%s_held" % col] = C["paperS_latch|%s" % col]["held"]
            H["v2c_hold_%s_held" % col] = C["paperS_latch_hold|%s" % col]["held"]
    H["v2c_trigger_present_after_drain_partial"] = C["v2c_trigger_witness|partial"]["present_ticks"]
    for s in SHAPES:
        for k in KFF:
            for kind in ("partial", "total"):
                H["kff%s_%s_%s_resolved_during_fault" % (k, s, kind)] = \
                    C["kff%s|shape:%s|%s" % (k, s, kind)]["resolved_during_fault"]
    H["v2c_trigger_present_after_drain_total"] = C["v2c_trigger_witness|total"]["present_ticks"]
    H["v2c_suff_present_during_loss_partial"] = C["v2c_suff_witness|partial"]["present_ticks"]
    H["v2c_suff_present_during_loss_total"] = C["v2c_suff_witness|total"]["present_ticks"]
    for n, col in TRANSPLANT.items():
        H["transplant_%s_held" % col] = C["%s|%s" % (n, col)]["held"]
    for gs in GSHAPES:
        for c in GCFGS:
            g = C["grafana_%s_%s" % (gs, c)]
            H["grafana_%s_%s_noticed" % (gs, c)] = g["noticed_missing_data"]
            H["grafana_%s_%s_unnoticed" % (gs, c)] = g["unnoticed_normal"]
    for col in ("total", "persists"):
        rel = C["paperS_latch|%s" % col]["release_after_E_s"]
        if rel:
            H["v2c_latch_%s_release_after_E_max_s" % col] = max(rel)
        rel = C["paperS_latch_hold|%s" % col]["release_after_E_s"]
        if rel:
            H["v2c_hold_%s_release_after_E_max_s" % col] = max(rel)
    return H


def fmt(v):
    return "–" if v is None else (", ".join(str(x) for x in v) if isinstance(v, list) else str(v))


def tables(lanes, C):
    T = ["# Drill 4 tables (generated by `python -B analyze.py`; local drill, not live)", ""]
    T.append("## Lanes")
    T.append("| lane | kind | complete | fault→all firing s | J2 s | loss→end s | lost | settled |")
    T.append("|---|---|---|---|---|---|---|---|")
    for ln in lanes:
        tm = ln.get("timing", {})
        T.append("| %s | %s | %s | %s | %s | %s | %s | %s |" % (ln["lane"], ln["kind"], ln["complete"],
                 fmt(tm.get("fault_to_all_firing_s")), fmt(tm.get("j2_s")), fmt(tm.get("loss_to_end_s")),
                 fmt(tm.get("n_lost")), fmt(tm.get("settled_ok"))))
    T += ["", "## Cells (per protection × loss column)", "", "| key | result |", "|---|---|"]
    for k in sorted(C):
        T.append("| %s | %s |" % (k, json.dumps(C[k], sort_keys=True).replace("|", "/")))
    T += ["", "## Per lane, per alert (times in s after L; release in s after E)", ""]
    for ln in lanes:
        if not ln.get("complete"):
            continue
        T.append("### %s (%s)" % (ln["lane"], ln["kind"]))
        T.append("| alert | outcome | firing at L | first off s | first on s | refired | release after E s |")
        T.append("|---|---|---|---|---|---|---|")
        for n in sorted(ln["alerts"]):
            a = ln["alerts"][n]
            T.append("| %s | %s | %s | %s | %s | %s | %s |" % (n, a["outcome"], a["firing_at_L"], fmt(a["first_off_s"]),
                     fmt(a["first_on_s"]), a["refired_before_E"], fmt(a["release_after_E_s"])))
        T.append("")
        T.append("| record | pre-loss 60 s present/ticks [min,max] | loss all | after drain (L+180 s) |")
        T.append("|---|---|---|---|")
        for r in sorted(ln["witness"]):
            w = ln["witness"][r]
            T.append("| %s | %s | %s | %s |" % (r, *["%d/%d [%s, %s]" % (w[x]["present"], w[x]["ticks"], fmt(w[x]["min"]),
                                                                         fmt(w[x]["max"]))
                                                   for x in ("pre_loss_60s", "loss_all", "loss_after_drain")]))
        if "grafana" in ln:
            T.append("")
            T.append("| Grafana rule | state at L | outcome | first missing-data s | first normal s | non-normal after md | normal after E s |")
            T.append("|---|---|---|---|---|---|---|")
            for n in sorted(ln["grafana"]):
                g = ln["grafana"][n]
                T.append("| %s | %s | %s | %s | %s | %s | %s |" % (n, g["state_at_L"], g["outcome"],
                         fmt(g["first_missing_data_s"]), fmt(g["first_normal_s"]),
                         fmt(g["nonnormal_polls_after_first_missing_data"]), fmt(g["normal_after_E_s"])))
        T.append("")
    return "\n".join(T) + "\n"


def main():
    import argparse
    global LOGS, OUT
    ap = argparse.ArgumentParser()
    ap.add_argument("--logs", default=None, help="test only (shakedown); default logs/")
    ap.add_argument("--out", default=None, help="test only; default analysis/ and HEADLINE.json in the folder root")
    a = ap.parse_args()
    head_dir = ROOT
    if a.logs:
        LOGS = a.logs
    if a.out:
        OUT = head_dir = a.out
    names = sorted(n for n in os.listdir(LOGS) if re.fullmatch(r"[PT]\d+", n) and os.path.isdir(os.path.join(LOGS, n)))
    lanes = [analyze_lane(n, os.path.join(LOGS, n)) for n in names]
    C = cells(lanes)
    H = headline(C)
    os.makedirs(OUT, exist_ok=True)
    with open(os.path.join(OUT, "summary.json"), "w", newline="\n") as f:
        json.dump({"lanes": lanes, "cells": C}, f, indent=1, sort_keys=True)
    with open(os.path.join(OUT, "tables.md"), "w", newline="\n", encoding="utf-8") as f:
        f.write(tables(lanes, C))
    with open(os.path.join(head_dir, "HEADLINE.json"), "w", newline="\n") as f:
        json.dump(H, f, indent=1, sort_keys=True)
    print(json.dumps(H, indent=1, sort_keys=True))


if __name__ == "__main__":
    main()
