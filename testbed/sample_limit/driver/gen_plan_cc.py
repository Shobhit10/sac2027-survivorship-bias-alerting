"""C5 plan generator (deterministic). python gen_plan_cc.py -> plan_cal.json, plan_trials.json

Calibration: 3 error-severity levels (S1 10 s, S2 30 s of DB timeout per 60 s, S3 continuous) x 2 replicate episodes = 6 episodes, order and target rank pairs drawn with
random.Random(20261014); the two episodes of a variant use disjoint rank pairs.
Trials: A-cc x6, B-cc x2, C-cc x2, D-cc x2 = 12, two blocks of {A, A, A, B, C, D}, each shuffled with
random.Random(20261015) and redrawn until no condition runs more than 2 in a row over the sequence; A-cc uses all six
rank pairs once; B, C, D each use two disjoint pairs.
"""
import itertools
import json
import os
import random

HERE = os.path.dirname(os.path.abspath(__file__))
PAIRS = list(itertools.combinations(range(4), 2))          # 6 pairs of ranks into the 4 replicas sorted by name
MATCHINGS = [[(0, 1), (2, 3)], [(0, 2), (1, 3)], [(0, 3), (1, 2)]]


def cal_plan():
    rng = random.Random(20261014)
    variants = ["S1", "S2", "S3"]
    ms = MATCHINGS[:]
    rng.shuffle(ms)
    eps = [{"variant": v, "ranks": list(ms[i][k])} for i, v in enumerate(variants) for k in range(2)]
    rng.shuffle(eps)
    for i, e in enumerate(eps):
        e["id"] = f"CAL{i + 1:02d}-{e['variant']}"
    return {"rule": "3 variants x 2 episodes; Random(20261014); disjoint pairs within a variant", "episodes": eps}


def max_run(seq):
    best = run = 1
    for a, b in zip(seq, seq[1:]):
        run = run + 1 if a == b else 1
        best = max(best, run)
    return best


def trial_plan():
    rng = random.Random(20261015)
    while True:
        seq = []
        for _ in range(2):
            blk = ["A", "A", "A", "B", "C", "D"]
            rng.shuffle(blk)
            seq += blk
        if max_run(seq) <= 2:
            break
    a_pairs = PAIRS[:]
    rng.shuffle(a_pairs)
    ms = MATCHINGS[:]
    rng.shuffle(ms)
    other = {"B": ms[0], "C": ms[1], "D": ms[2]}
    cnt = {"A": 0, "B": 0, "C": 0, "D": 0}
    trials = []
    for i, c in enumerate(seq):
        pr = a_pairs[cnt[c]] if c == "A" else other[c][cnt[c]]
        cnt[c] += 1
        trials.append({"id": f"CC{i + 1:02d}-{c}", "cond": c, "ranks": list(pr)})
    return {"rule": "blocks {A,A,A,B,C,D} x2, Random(20261015), max run 2; A: 6 distinct pairs; B/C/D: one matching each",
            "max_run": max_run(seq), "trials": trials}


if __name__ == "__main__":
    c, t = cal_plan(), trial_plan()
    json.dump(c, open(os.path.join(HERE, "plan_cal.json"), "w"), indent=1)
    json.dump(t, open(os.path.join(HERE, "plan_trials.json"), "w"), indent=1)
    print(json.dumps(c["episodes"]))
    print(t["max_run"], [(x["id"], x["ranks"]) for x in t["trials"]])
