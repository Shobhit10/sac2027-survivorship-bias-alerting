"""Concatenate the two shard outputs of the top-up reference run in sample order (no computation).

    python -B merge_topup.py   -> results/ref_declared_topup.jsonl (refuses if a rule is missing or duplicated)
"""
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent


def rj(p):
    return [json.loads(x) for x in open(p, encoding="utf-8") if x.strip()]


def main():
    sample = rj(HERE / "sample" / "TOPUP.jsonl")
    rows = {}
    for i in (0, 1):
        for r in rj(HERE / "results" / f"ref_declared_topup_s{i}.jsonl"):
            if r["rule_id"] in rows:
                raise SystemExit(f"duplicate {r['rule_id']}")
            rows[r["rule_id"]] = r
    miss = [u["rule_id"] for u in sample if u["rule_id"] not in rows]
    if miss or len(rows) != len(sample):
        raise SystemExit(f"missing {len(miss)} / rows {len(rows)} vs sample {len(sample)}")
    with open(HERE / "results" / "ref_declared_topup.jsonl", "w", encoding="utf-8") as fh:
        for u in sample:
            fh.write(json.dumps(rows[u["rule_id"]], default=str) + "\n")
    print("merged", len(sample))


if __name__ == "__main__":
    main()
