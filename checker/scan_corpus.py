#!/usr/bin/env python3
"""Run checker v1.6.2 over the union corpus (8,311 alerting rules) and compare every verdict with the stored one.

    python corpus/unpack_corpus.py                 # once: unpack the corpus files
    python checker/scan_corpus.py                  # about 1-2 minutes
    python checker/scan_corpus.py --out verdicts.jsonl --contract exp

The stored verdicts are data/checker_corpus/verdicts_v162.jsonl (the authors' corpus run, B2). Rules whose text is
withheld for licence reasons (corpus/LICENCES.md) are skipped unless corpus/refetch_corpus.py has restored them; a rule
that uses a withheld recording rule is reported separately, because its recording rule cannot be expanded.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE / "v162"))

from silencecheck import RecordingIndex, __version__  # noqa: E402
from silencecheck.api import classify_rule  # noqa: E402

CORPORA = ("pilot", "pilot_mixins", "github")


def read_jsonl(p):
    with open(p, encoding="utf-8") as fh:
        return [json.loads(x) for x in fh if x.strip()]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--contract", default="exp", choices=("exp", "def"),
                    help="exp = declared identity contract (paper), def = legacy contract")
    ap.add_argument("--out", default=None, help="write the per-rule verdicts here (JSONL)")
    a = ap.parse_args()
    cdir = ROOT / "corpus"
    if not (cdir / "github" / "combined_union.jsonl").exists():
        raise SystemExit("corpus not unpacked: run  python corpus/unpack_corpus.py  first")
    union = [u for u in read_jsonl(cdir / "github" / "combined_union.jsonl") if u["kept_in_union"]]
    rules, recs, withheld_rec = {}, {}, {}
    for c in CORPORA:
        rules[c] = {r["rule_id"]: r for r in read_jsonl(cdir / c / "rules.jsonl")}
        rr = read_jsonl(cdir / c / "recording_rules.jsonl")
        withheld_rec[c] = {r.get("record") or r.get("name") for r in rr if r.get("text_withheld")}
        recs[c] = RecordingIndex([r for r in rr if not r.get("text_withheld")])
    stored = {r["key"]: r for r in read_jsonl(ROOT / "data" / "checker_corpus" / "verdicts_v162.jsonl")}
    lab = "declared" if a.contract == "exp" else "legacy"
    t0 = time.time()
    cnt = Counter()
    mism = []
    out = open(a.out, "w", encoding="utf-8", newline="\n") if a.out else None
    for u in union:
        key = f"{u['corpus']}/{u['rule_id']}"
        rule = rules[u["corpus"]][u["rule_id"]]
        if rule.get("expr") is None:
            cnt["text withheld (skipped)"] += 1
            continue
        r = classify_rule(rule, recs[u["corpus"]], None, contract=a.contract, with_assurance=True)
        want = stored[key][lab]
        same = r["level"] == want["level"] and r["assurance"] == want["assurance"]
        uses_withheld = any(n and n in rule["expr"] for n in withheld_rec[u["corpus"]])
        if same:
            cnt["same verdict"] += 1
        elif uses_withheld:
            cnt["differs: uses a withheld recording rule"] += 1
        else:
            cnt["DIFFERS"] += 1
            mism.append((key, r["level"], want["level"]))
        cnt[f"level {r['level']}"] += 1
        if out:
            out.write(json.dumps({"key": key, "level": r["level"], "assurance": r["assurance"],
                                  "conditions": r["conditions"] or []}) + "\n")
    if out:
        out.close()
    print(f"checker {__version__}, contract {a.contract}: {len(union)} union rules, {time.time() - t0:.0f} s")
    for k, v in sorted(cnt.items()):
        print(f"  {k}: {v}")
    flagged = sum(1 for k, v in stored.items() if v[lab]["level"] == "L3")
    print(f"stored verdicts ({lab}): {flagged} of {len(stored)} rules flagged (L3) = {100 * flagged / len(stored):.1f} %")
    for m in mism[:20]:
        print("  mismatch", *m)
    return 1 if mism else 0


if __name__ == "__main__":
    sys.exit(main())
