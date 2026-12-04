"""Draw the C1 sample (PROTOCOL.md §3.4). Run only after PROTOCOL.sha256 is written.

    python -B draw_sample.py            # phase 1 -> sample/SAMPLE.jsonl, sample/SAMPLE_UNITS.csv
    python -B draw_sample.py --phase2   # pre-specified S4 top-up (PROTOCOL §3.5) -> sample/SAMPLE_PHASE2.jsonl

Within each stratum the units (sorted by unit_id) are permuted with random.Random("c1-sample-20261014:<stratum>");
phase 1 takes the first n_h; phase 2 the next 100 units of S4. One member rule per unit:
random.Random("c1-member-20261014:<unit_id>").choice(sorted(members)).
"""
from __future__ import annotations

import argparse
import csv
import json
import random
from pathlib import Path

HERE = Path(__file__).resolve().parent
ALLOC = {"S1_flagged_witnessed": 100, "S2_flagged_unconfirmed": 60, "S3_conditional": 25, "S4_not_flagged": 145,
         "S5_unsupported": 20}
PHASE2 = {"S4_not_flagged": 100}


def rj(p):
    return [json.loads(x) for x in open(p, encoding="utf-8") if x.strip()]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--phase2", action="store_true")
    a = ap.parse_args()
    if not (HERE / "PROTOCOL.sha256").exists():
        raise SystemExit("protocol not locked")
    units = rj(HERE / "frame" / "FRAME_UNITS.jsonl")
    rules = {r["key"]: r for r in rj(HERE / "frame" / "FRAME_RULES.jsonl")}
    by_st = {}
    for u in units:
        by_st.setdefault(u["stratum"], []).append(u)
    out = []
    for st in ALLOC:
        us = sorted(by_st[st], key=lambda u: u["unit_id"])
        perm = list(us)
        random.Random(f"c1-sample-20261014:{st}").shuffle(perm)
        lo, hi = (0, ALLOC[st]) if not a.phase2 else (ALLOC[st], ALLOC[st] + PHASE2.get(st, 0))
        for rank, u in enumerate(perm[lo:hi], start=lo + 1):
            mk = random.Random(f"c1-member-20261014:{u['unit_id']}").choice(sorted(u["members"]))
            r = rules[mk]
            N, n = len(us), ALLOC[st] + (PHASE2.get(st, 0) if a.phase2 else 0)
            out.append({"unit_id": u["unit_id"], "stratum": st, "rank_in_stratum": rank, "phase": 2 if a.phase2 else 1,
                        "N_units_stratum": N, "n_units_stratum_cum": n, "m_unit": u["m"], "key": mk,
                        "rule_id": r["rule_id"],
                        "corpus": r["corpus"], "source_key": r["source_key"], "repo": r["repo"],
                        "repo_unit": r["repo_unit"], "F1": u["F1"]})
    d = HERE / "sample"
    d.mkdir(exist_ok=True)
    name = "SAMPLE_PHASE2" if a.phase2 else "SAMPLE"
    if (d / f"{name}.jsonl").exists():
        raise SystemExit(f"{name}.jsonl exists; the draw is not repeated")
    with open(d / f"{name}.jsonl", "w", encoding="utf-8") as fh:
        for r in out:
            fh.write(json.dumps(r) + "\n")
    with open(d / f"{name}_UNITS.csv", "w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(out[0]))
        w.writeheader()
        w.writerows(out)
    print(len(out), {st: sum(1 for r in out if r["stratum"] == st) for st in ALLOC})


if __name__ == "__main__":
    main()
