"""Drill 4 POST-HOC supplementary checks (written after the runs; not locked; not headline numbers).

    python -B posthoc.py      -> analysis/posthoc.json

1. Output-level absent() on the emptying aggregate (D4_AbsentOut_Unh): does it also fire in the healthy state
   (before T0, and after E once the guard has released)?
2. Grafana G_Empty / G_GateQ after recovery: state class at the last poll of each lane (healthy again).
3. Source-side pooled p99 (shipped paperS_H3q_src, front-end reporters, not lost): firing during the partial loss?
"""
import gzip
import json
import os

ROOT = os.path.dirname(os.path.abspath(__file__))
LOGS = os.path.join(ROOT, "logs")
LANES = ["P1", "P2", "P3", "P4", "T1", "T2", "T3", "T4"]


def rd(p):
    if os.path.exists(p):
        return open(p, "rt", encoding="utf-8")
    return gzip.open(p + ".gz", "rt", encoding="utf-8")


def main():
    out = {}
    for ln in LANES:
        d = os.path.join(LOGS, ln)
        ev = {}
        for line in rd(os.path.join(d, "events.jsonl")):
            r = json.loads(line)
            ev.setdefault(r["ev"], r)
        raw = json.load(rd(os.path.join(d, "raw_dump.json")))["raw"]
        T0, L, E = ev["fault_start"]["T0"], ev["loss_start"]["L"], ev["end"]["E"]
        S = ev["settled"]["t"]
        ticks = sorted(round(float(t), 3) for s in raw["d4:eval_tick"] for t, v in s["values"])
        ticks_p = sorted(round(float(t), 3) for s in raw["paperS:eval_tick"] for t, v in s["values"])
        fir = {}
        for s in raw["ALERTS"]:
            if s["metric"].get("alertstate") == "firing":
                fir.setdefault(s["metric"]["alertname"], set()).update(round(float(t), 3) for t, v in s["values"])
        au = fir.get("D4_AbsentOut_Unh", set())
        pre = [t for t in ticks if t < T0]
        post = [t for t in ticks if t >= S]
        src = fir.get("paperS_H3q_src", set())
        during_p = [t for t in ticks_p if L < t < E]
        rec = {"absentout_unh_firing_ticks_before_T0": "%d/%d" % (sum(t in au for t in pre), len(pre)),
               "absentout_unh_firing_ticks_after_settle": "%d/%d" % (sum(t in au for t in post), len(post)),
               "H3q_src_firing_ticks_during_loss": "%d/%d" % (sum(t in src for t in during_p), len(during_p))}
        if ln.startswith("P"):
            last = None
            for line in rd(os.path.join(d, "polls.jsonl")):
                p = json.loads(line)
                if "graf" in p:
                    last = p
            for g in ("Empty", "GateQ", "Fallback"):
                for c in ("a", "b"):
                    r = last["graf"].get("G_%s_%s_%s" % (g, c, ln))
                    rec["G_%s_%s_last_poll_states" % (g, c)] = sorted(set((a[0] or "") for a in r["alerts"])) if r else []
            rec["last_grafana_poll_after_E_s"] = round(last["t"] - E, 1)
        out[ln] = rec
    os.makedirs(os.path.join(ROOT, "analysis"), exist_ok=True)
    with open(os.path.join(ROOT, "analysis", "posthoc.json"), "w", newline="\n") as f:
        json.dump(out, f, indent=1, sort_keys=True)
    print(json.dumps(out, indent=1, sort_keys=True))


if __name__ == "__main__":
    main()
