"""Pre-declared long-loss plan (LONGLOSS_PROTOCOL.md §4): 3 x L per stream (+ 1 optional L' that runs only if it
fits before the hard stop). Faulty pairs drawn once with a fixed seed. python gen_plan_ll.py  (from driver/)"""
import json
import os
import random

HERE = os.path.dirname(os.path.abspath(__file__))
SEED = 20261015
rng = random.Random(SEED)
pairs = [sorted(rng.sample(range(4), 2)) for _ in range(8)]
streams = {"2": ["L01-L", "L03-L", "L05-L", "L07-Lp"], "3": ["L02-L", "L04-L", "L06-L", "L08-Lp"]}
k = 0
allp = {}
for inst in ("2", "3"):
    trials = []
    for tid in streams[inst]:
        num = int(tid[1:3])
        trials.append({"id": tid, "cond": tid.split("-")[1], "pair": pairs[num - 1], "block": 100, "block_kind": "LL",
                       **({"optional": True} if tid.endswith("-Lp") else {})})
    plan = {"app": "sock-shop", "seed": SEED, "study": "LONGLOSS (additional protocol-locked study)",
            "instance": "SS" + inst, "trials": trials}
    p = os.path.join(HERE, f"plan_ll_ss{inst}.json")
    json.dump(plan, open(p, "w", encoding="utf-8", newline="\n"), indent=1)
    allp[inst] = trials
    print(p, [(t["id"], t["pair"]) for t in trials])
