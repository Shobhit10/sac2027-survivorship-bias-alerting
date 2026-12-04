"""Variant input for the pint promql/fragile structural run: the same rule files with `for` removed from the alert.

    python scripts\\make_nofor.py

promql/fragile's "arithmetic between two aggregations" branch is skipped whenever the alert has `for > 0`
(internal/checks/promql_fragile.go @ v0.89.2, checkPartialData). Removing `for` exposes the structural detector
itself, i.e. the upper bound of what that branch could ever flag. Output: raw/rulefiles_nofor/<corpus>/<rule_id>.yml
"""
from __future__ import annotations

import json
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
BASE = HERE.parent


def main():
    rows = [json.loads(x) for x in open(BASE / "raw" / "corpus" / "union_rules.jsonl", encoding="utf-8")]
    n = 0
    for r in rows:
        src = BASE / "raw" / r["rulefile"]
        doc = yaml.safe_load(src.read_text(encoding="utf-8"))
        for g in doc["groups"]:
            for rule in g["rules"]:
                if "alert" in rule and "for" in rule:
                    del rule["for"]
                    n += 1
        dst = BASE / "raw" / "rulefiles_nofor" / r["rulefile"].split("/", 1)[1]
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_text(yaml.safe_dump(doc, sort_keys=False, allow_unicode=True, width=10_000), encoding="utf-8",
                       newline="\n")
    print(f"files={len(rows)} for_removed={n}")


if __name__ == "__main__":
    main()
