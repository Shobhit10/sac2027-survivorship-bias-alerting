"""quick progress view: python -B peek.py"""
import json
import os
import time

RUNS = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "runs"))
G = ["paperS_latch", "paperS_latch_hold", "paperSP_latch", "paperSP_latch_hold", "paperS_unknown", "paperSP_unknown",
     "Bl_cov_latch", "paperS_H3q_dest"]
for c in ("c1", "c2", "c3"):
    d = os.path.join(RUNS, c)
    ev = [json.loads(l) for l in open(os.path.join(d, "events.jsonl"))]
    for e in ev[-4:]:
        s = {k: v for k, v in e.items() if k not in ("t", "event", "pre", "v", "alerts", "pre_alerts", "sha", "argv")}
        print(c, time.strftime("%H:%M:%S", time.localtime(e["t"])), e["event"], json.dumps(s)[:170])
    p = json.loads(open(os.path.join(d, "polls.jsonl")).readlines()[-1])
    if p.get("up"):
        v = p.get("v", {})
        print("   now p99=%.0f suff=%s/%s S=%s H=%s | %s" % (
            v.get("paperS:catalogue_p99_dest_ms", -1), v.get("paperS:catalogue_suff"), v.get("paperSP:catalogue_suff"),
            v.get("paperSP:latch_state"), v.get("paperSP:hold_state"),
            " ".join("%s=%s" % (g, (p["alerts"].get(g) or ["?"])[0][:4]) for g in G)))
    else:
        print("   now DOWN", p.get("err", "")[:80])
