"""A4 plan split (pre-declared in AMENDMENTS.md A4): S01-S16 stay on SS1 (done / running / rest of block 2); from S17
on, plan order dealt round-robin by trial position SS1, SS2, SS3. Writes assign_sock-shop.json; prints per-stream
sequences and same-condition-in-a-row counts."""
import json
import os

HERE = os.path.dirname(os.path.abspath(__file__))
plan = json.load(open(os.path.join(HERE, "plan_sock-shop.json")))
inst = {"1": [], "2": [], "3": []}
k = 0
for t in plan["trials"]:
    n = int(t["id"][1:3])
    if n <= 16:
        inst["1"].append(t["id"])
    else:
        inst[str(k % 3 + 1)].append(t["id"])
        k += 1
out = {"rule": "A4: S01-S16 on SS1; from S17 round-robin by plan position SS1,SS2,SS3; order within a stream unchanged",
       "instances": inst, "max_reruns": {"1": 4, "2": 2, "3": 2}}
json.dump(out, open(os.path.join(HERE, "assign_sock-shop.json"), "w"), indent=1)
cond = {t["id"]: t["cond"] for t in plan["trials"]}
for s, ids in inst.items():
    rest = [i for i in ids if int(i[1:3]) >= 15]
    rep = sum(1 for a, b in zip(rest, rest[1:]) if cond[a] == cond[b])
    print(f"SS{s}: {len(rest)} from S15: {' '.join(rest)} | same condition twice in a row: {rep}")
