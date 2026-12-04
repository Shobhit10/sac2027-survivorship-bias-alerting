"""Plans of the live within-pod study (seed 20261016). python -B driver/gen_plan.py dev <dN_candidate> | final <dN>

final: per stream (a, b) 12 trials = 4 blocks of {W, W, N}, order shuffled within each block, faulty pair = rank pair
into the 4 Ready replicas sorted by name, the 6 pairs dealt twice per stream in shuffled order. Hard stop 20:00 UTC.
"""
import json
import random
import sys
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
HARD_STOP = int(datetime(2026, 10, 16, 20, 0, 0, tzinfo=timezone.utc).timestamp())   # 20:00 UTC 17 Oct
PAIRS = [[0, 1], [0, 2], [0, 3], [1, 2], [1, 3], [2, 3]]
D_STRONG = 400


def final(dn):
    rng = random.Random(20261016)
    for x in ("a", "b"):
        pairs = PAIRS[:] * 3
        rng.shuffle(pairs)
        trials = []
        for blk in range(3):
            arms = ["W", "W", "W", "N", "N"]
            rng.shuffle(arms)
            for arm in arms:
                k = len(trials) + 1
                trials.append({"id": f"W{x.upper()}{k:02d}-{arm}", "cond": arm, "arm": arm, "block": blk + 1,
                               "pair": pairs[k - 1], "delay_ms": D_STRONG if arm == "W" else dn})
        plan = {"app": "sock-shop", "study": "live_withinpod", "stream": x, "seed": 20261016,
                "hard_stop_epoch": HARD_STOP, "trials": trials}
        (HERE / f"plan_{x}.json").write_text(json.dumps(plan, indent=1), encoding="utf-8", newline="\n")
        print(x, [(t["id"], t["pair"], t["delay_ms"]) for t in trials])


def dev(dn):
    for x, t in (("a", {"id": "DA1-W", "cond": "W", "arm": "W", "pair": [0, 1], "delay_ms": D_STRONG}),
                 ("b", {"id": f"DB1-N{dn}", "cond": "N", "arm": "N", "pair": [0, 1], "delay_ms": dn})):
        plan = {"app": "sock-shop", "study": "live_withinpod-dev (NON-CONFIRMATORY)", "stream": x,
                "hard_stop_epoch": HARD_STOP, "trials": [t]}
        (HERE / f"plan_dev_{x}.json").write_text(json.dumps(plan, indent=1), encoding="utf-8", newline="\n")
        print(x, t)


if __name__ == "__main__":
    {"dev": dev, "final": final}[sys.argv[1]](int(sys.argv[2]))
