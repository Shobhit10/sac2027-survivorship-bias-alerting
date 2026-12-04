"""Shared sampling helpers of the C1 top-up: the locked mechanical_v2 frame and permutations (read-only).

The permutation and member choice are exactly mechanical_v2/draw_sample.py's (PROTOCOL v2 §3.4):
units of a stratum sorted by unit_id, shuffled with random.Random("c1-sample-20261014:<stratum>");
member rule random.Random("c1-member-20261014:<unit_id>").choice(sorted(members)).
"""
from __future__ import annotations

import json
import random
from pathlib import Path

HERE = Path(__file__).resolve().parent
V2 = HERE.parent / "mechanical_v2"
ROOT = HERE.parents[2]
STRATA = ("S1_flagged_witnessed", "S2_flagged_unconfirmed", "S3_conditional", "S4_not_flagged", "S5_unsupported")
PHASE1 = {"S1_flagged_witnessed": 100, "S2_flagged_unconfirmed": 60, "S3_conditional": 25, "S4_not_flagged": 145,
          "S5_unsupported": 20}
# final sample sizes after the top-up (PROTOCOL.md §3): S3 and S5 census, S4 400 units
FINAL = {"S1_flagged_witnessed": 100, "S2_flagged_unconfirmed": 60, "S3_conditional": 145, "S4_not_flagged": 400,
         "S5_unsupported": 170}


def rj(p):
    return [json.loads(x) for x in open(p, encoding="utf-8") if x.strip()]


def frame():
    units = rj(V2 / "frame" / "FRAME_UNITS.jsonl")
    rules = {r["key"]: r for r in rj(V2 / "frame" / "FRAME_RULES.jsonl")}
    by_st = {}
    for u in units:
        by_st.setdefault(u["stratum"], []).append(u)
    return by_st, rules


def permutation(by_st, st):
    us = sorted(by_st[st], key=lambda u: u["unit_id"])
    perm = list(us)
    random.Random(f"c1-sample-20261014:{st}").shuffle(perm)
    return us, perm


def member(u):
    return random.Random(f"c1-member-20261014:{u['unit_id']}").choice(sorted(u["members"]))
