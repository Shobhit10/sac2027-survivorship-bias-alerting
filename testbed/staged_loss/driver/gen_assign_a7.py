"""A7 plan re-split (AMENDMENTS.md A7): SS1 paused under PROTOCOL §6.6 after S17-Ap; its not-yet-started trials are dealt
alternately to SS2 and SS3 in plan order (S20 -> SS2, S23 -> SS3, ...); SS1's two re-runs (S13-O1-r, S14-J-r) go to SS3.
Each instance runs its trials in plan order (own + received interleaved), then the received re-runs.
Writes assign_sock-shop_a7.json (assign_sock-shop.json = the A4 split, kept)."""
import json
import os

HERE = os.path.dirname(os.path.abspath(__file__))
a4 = json.load(open(os.path.join(HERE, "assign_sock-shop.json")))
plan = json.load(open(os.path.join(HERE, "plan_sock-shop.json")))
order = [t["id"] for t in plan["trials"]]
ss1_done = [x for x in a4["instances"]["1"] if int(x[1:3]) <= 17]
moved = [x for x in a4["instances"]["1"] if int(x[1:3]) > 17]
inst = {"1": ss1_done, "2": list(a4["instances"]["2"]), "3": list(a4["instances"]["3"])}
for k, x in enumerate(moved):
    inst["2" if k % 2 == 0 else "3"].append(x)
for s in ("2", "3"):
    inst[s] = sorted(inst[s], key=order.index)
inst["3"] += ["S13-O1-r", "S14-J-r"]
out = {"rule": "A7: SS1 paused after S17-Ap (PROTOCOL 6.6); SS1's remaining plan trials alternate SS2, SS3 in plan order; "
               "SS1 re-runs S13-O1-r, S14-J-r to SS3; order within a stream = plan order",
       "instances": inst, "moved_from_ss1": moved, "max_reruns": {"1": 4, "2": 2, "3": 2}}
json.dump(out, open(os.path.join(HERE, "assign_sock-shop_a7.json"), "w"), indent=1)
cond = {t["id"]: t["cond"] for t in plan["trials"]}
allp = sorted(x for v in inst.values() for x in v if not x.endswith("-r"))
assert allp == sorted(order), "not a partition"
for s, ids in inst.items():
    rest = [i for i in ids if i.endswith("-r") or int(i[1:3]) >= 18]
    rep = sum(1 for a, b in zip(rest, rest[1:]) if cond[a[:6].rstrip('-')] == cond[b[:6].rstrip('-')]) if rest else 0
    print(f"SS{s}: {len(ids)} total; from S18: {' '.join(rest)}")
