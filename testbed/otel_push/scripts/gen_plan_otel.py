"""C6 otel-stack trial plan (offline, deterministic). Writes plan.json.

Counts (fixed): A_a 4 (fault + OTLP egress block), A_b 4 (fault + collector policy drop), B 2, C 2, D 2 = 14 trials.
Order: random.Random(20261014); a shuffle is redrawn until no condition runs more than 2 in a row and A_a/A_b each
appear in both halves of the sequence. Targets: rank pairs (i, j) into the 4 Ready replicas sorted by name at trial
start. A_a and A_b each use 4 distinct pairs (A_b's set differs from A_a's in at least 2 pairs); B, C, D 2 distinct
pairs each.
"""
import itertools
import json
import os
import random
import sys

SEED = 20261014
COUNTS = {"A_a": 4, "A_b": 4, "B": 2, "C": 2, "D": 2}


def max_run(seq):
    best, cur = 1, 1
    for a, b in zip(seq, seq[1:]):
        cur = cur + 1 if a == b else 1
        best = max(best, cur)
    return best


def main():
    rng = random.Random(SEED)
    pairs = list(itertools.combinations(range(4), 2))
    conds = [c for c, n in COUNTS.items() for _ in range(n)]
    tries = 0
    while True:
        tries += 1
        seq = conds[:]
        rng.shuffle(seq)
        h = len(seq) // 2
        if max_run(seq) <= 2 and all(c in seq[:h] and c in seq[h:] for c in ("A_a", "A_b")):
            break
    pa = rng.sample(pairs, 4)
    rest = [p for p in pairs if p not in pa]
    pb = rest + rng.sample(pa, 2)
    rng.shuffle(pb)
    pool = {"A_a": pa, "A_b": pb}
    for c in ("B", "C", "D"):
        pool[c] = rng.sample(pairs, 2)
    used = {c: 0 for c in COUNTS}
    trials = []
    for k, c in enumerate(seq, 1):
        trials.append({"id": f"O{k:02d}-{c}", "cond": c, "pair": list(pool[c][used[c]])})
        used[c] += 1
    plan = {"seed": SEED, "counts": COUNTS, "shuffle_tries": tries, "max_run": max_run(seq),
            "order": [t["id"] for t in trials], "trials": trials,
            "pairs_by_cond": {c: [list(p) for p in v] for c, v in pool.items()}}
    out = sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                                                              "plan.json")
    with open(out, "w", newline="\n") as f:
        json.dump(plan, f, indent=1)
    print(json.dumps(plan["order"]))
    print("pairs", plan["pairs_by_cond"])


if __name__ == "__main__":
    main()
