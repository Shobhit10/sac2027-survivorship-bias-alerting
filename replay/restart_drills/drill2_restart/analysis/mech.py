"""Mechanism trace per incident from the query_range dumps (descriptive, post hoc):
ActiveAt values the restarted Prometheus wrote to ALERTS_FOR_STATE (s after R) and the end of visibility of the
pre-crash firing sample.  python -B mech.py -> analysis\\mech.json + printed table"""
import glob
import json
import os

HERE = os.path.dirname(os.path.abspath(__file__))
RUNS = os.path.normpath(os.path.join(HERE, "..", "runs"))
out = []
for cdir in sorted(glob.glob(os.path.join(RUNS, "c*"))):
    if not os.path.isdir(cdir):
        continue
    for l in open(os.path.join(cdir, "incidents.jsonl")):
        inc = json.loads(l)
        p = os.path.join(cdir, "tsdb_%s.json" % inc["name"])
        if not os.path.exists(p):
            continue
        d = json.load(open(p))
        R = inc["R"]
        rec = {"chain": os.path.basename(cdir), "incident": inc["name"], "cond": inc["cond"]}
        for a in ("paperS_latch", "paperSP_latch"):
            act = []
            for s in d.get("ALERTS_FOR_STATE", []):
                if s["metric"].get("alertname") == a:
                    for t, v in s["values"]:
                        v = round(float(v) - R)
                        if not act or act[-1] != v:
                            act.append(v)
            rec[a + "_activeAt_rel_R"] = act
        out.append(rec)
json.dump(out, open(os.path.join(HERE, "mech.json"), "w"), indent=1)
for r in out:
    print(r["chain"], r["incident"], "v2c activeAt", r["paperS_latch_activeAt_rel_R"], "| persist activeAt",
          r["paperSP_latch_activeAt_rel_R"])
