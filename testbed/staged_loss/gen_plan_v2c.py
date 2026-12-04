"""Seeded trial plans for the v2c live study (PROTOCOL.md section 6).

python -B gen_plan_v2c.py  ->  driver/plan_sock-shop.json, driver/plan_boutique.json
Main blocks contain {A, A, A', A', B, C, D, R1, R2}; stress blocks contain {O1, O2, O3, V, K, J, S}. Blocks are
interleaved M, S, M, S, ... and each block is shuffled with random.Random(SEED + app offset); a shuffle is redrawn
(same generator) until no condition runs twice in a row across the whole sequence. Faulty pairs are rank pairs into
the 4 Ready replicas sorted by name at trial start (6 pairs). A and A': every pair once, then 2 pairs of one perfect
matching (A and A' use different matchings) for Sock Shop; Boutique: every pair once. B, C, D, R1, R2: distinct pairs.
Stress conditions: distinct pairs.
"""
import itertools
import json
import random
from pathlib import Path

HERE = Path(__file__).resolve().parent
SEED = 20261014
PAIRS = list(itertools.combinations(range(4), 2))          # 6 pairs
MATCHINGS = [[(0, 1), (2, 3)], [(0, 2), (1, 3)], [(0, 3), (1, 2)]]
MAIN = ["A", "A", "Ap", "Ap", "B", "C", "D", "R1", "R2"]
STRESS = ["O1", "O2", "O3", "V", "K", "J", "S"]
APPS = {"sock-shop": {"prefix": "S", "n_main": 4, "n_stress": 3, "off": 0},
        "boutique": {"prefix": "B", "n_main": 3, "n_stress": 2, "off": 1000}}


def pair_lists(rng, counts):
    out = {}
    for i, (c, n) in enumerate(sorted(counts.items())):
        base = PAIRS[:]
        rng.shuffle(base)
        if n <= 6:
            out[c] = base[:n]
        else:
            extra = MATCHINGS[0 if c == "A" else 1]
            out[c] = base + extra[:n - 6]
    return out


def make(app):
    a = APPS[app]
    rng = random.Random(SEED + a["off"])
    blocks = []
    for k in range(max(a["n_main"], a["n_stress"])):
        if k < a["n_main"]:
            blocks.append(("M", MAIN[:]))
        if k < a["n_stress"]:
            blocks.append(("S", STRESS[:]))
    for attempt in range(10000):
        seq = []
        for kind, b in blocks:
            b = b[:]
            rng.shuffle(b)
            seq += [(kind, c) for c in b]
        if all(seq[i][1] != seq[i + 1][1] for i in range(len(seq) - 1)):
            break
    else:
        raise SystemExit("no valid order")
    counts = {}
    for _, c in seq:
        counts[c] = counts.get(c, 0) + 1
    pairs = pair_lists(rng, counts)
    used = {c: 0 for c in counts}
    trials = []
    bno, prev_kind, pos_in_block = 0, None, 0
    for i, (kind, c) in enumerate(seq):
        if i == 0 or (kind != prev_kind) or pos_in_block == len(MAIN if kind == "M" else STRESS):
            bno += 1
            pos_in_block = 0
        pos_in_block += 1
        prev_kind = kind
        pr = pairs[c][used[c]]
        used[c] += 1
        trials.append({"id": f"{a['prefix']}{i + 1:02d}-{c}", "cond": c, "pair": list(pr), "block": bno,
                       "block_kind": kind})
    rank_use = {r: sum(1 for t in trials if r in t["pair"]) for r in range(4)}
    return {"app": app, "seed": SEED + a["off"], "n": len(trials), "counts": counts, "order_rule":
            "no condition twice in a row", "rank_use": rank_use, "trials": trials}


def main():
    for app in APPS:
        p = make(app)
        out = HERE / "driver" / f"plan_{app}.json"
        out.write_text(json.dumps(p, indent=1) + "\n", encoding="utf-8", newline="\n")
        print(app, p["n"], p["counts"], p["rank_use"])
        print("  ", " ".join(t["id"] for t in p["trials"]))


if __name__ == "__main__":
    main()
