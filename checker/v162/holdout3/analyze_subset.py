"""Analyse the holdout-3 subset (PREREG_V161 §5.4 + Amendment A1): results/H3s_G{1,2,3}/cases.jsonl.

Primary: tier-A counterexamples of v1.6.1 under the cases' explicit identities (must be 0); every per-case
difference from v1.6 with its attribution (XT1/XF1 single-fix ablation). Secondary (informational): the default
contract inference (v16c, v161c): tier-A hazard cases where the checker is not L3, and pair mismatches.

    python -B analyze_subset.py      # -> results/HOLDOUT3_SUBSET_V161.json
"""
from __future__ import annotations

import collections
import json
import os
import sys

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
V161 = os.path.dirname(HERE)
sys.path.insert(0, V161)
sys.path.insert(0, os.path.join(os.path.dirname(V161), "v16", "holdout3"))

from analyze_holdout3 import cp_upper  # noqa: E402
from silencecheck import RecordingIndex  # noqa: E402
from silencecheck.analyzer import CHECKER_FIXES, Analyzer  # noqa: E402
from silencecheck.api import warn_pairs  # noqa: E402

NAMES = ("v15", "v16", "v161", "v16c", "v161c")
SRC = {"source_key": "fuzz", "source_repo": "fuzz", "file_path": "fuzz/rules.yml"}


def attribute(rec, want):
    ident = rec["identity"]
    rr = RecordingIndex([{"record": r["record"], "expr": r["expr"], "rule_id": f"rec{i}", **SRC,
                          **({"labels": r["labels"]} if r.get("labels") else {})} for i, r in enumerate(rec["recs"])])
    why = []
    for fx in ("XT1", "XF1"):
        an = Analyzer(tuple(ident["identity"]), rr, nonpinning=tuple(ident.get("nonpinning") or ()),
                      instance_relabelled=False, fixes=tuple(f for f in CHECKER_FIXES if f != fx))
        row = an.analyze_rule({"expr": rec["expr"], "labels": {}, "rule_id": "fuzz", **SRC})
        got = (row["level"], sorted(tuple(p) for p in warn_pairs(an, row)))
        if got == want:
            why.append(fx)
    return why or ["(combined)"]


def main():
    out = {"generators": {}}
    tot = collections.Counter()
    diffs = []
    for g in ("H3s_G1", "H3s_G2", "H3s_G3"):
        p = os.path.join(HERE, "results", g, "cases.jsonl")
        if not os.path.exists(p):
            continue
        st = collections.Counter()
        for line in open(p, encoding="utf-8"):
            rec = json.loads(line)
            st["cases"] += 1
            st["valid"] += rec["v161"]["status"] == "ok"
            tierA = [h for h in rec["v161"]["hz"] if h[0] == "A"]
            st["tierA_keys_v161"] += len(tierA)
            st["tierA_cases_v161"] += bool(tierA)
            for n in NAMES:
                hz = rec[n]["hz"]
                st[f"ce_{n}"] += sum(1 for h in hz if h[0] == "A" and h[3])
                st[f"unsupported_{n}"] += rec[n]["status"] == "unsupported"
                if any(h[0] == "A" for h in hz) and rec[n]["level"] != "L3":
                    st[f"tierA_case_not_L3_{n}"] += 1
            if (rec["v16"]["level"], rec["v16"]["pairs"]) != (rec["v161"]["level"], rec["v161"]["pairs"]):
                st["v16_v161_differ"] += 1
                want = (rec["v16"]["level"], sorted(tuple(x) for x in rec["v16"]["pairs"]))
                d = {"gen": g, "id": rec["id"], "v16": [rec["v16"]["level"], rec["v16"]["pairs"]],
                     "v161": [rec["v161"]["level"], rec["v161"]["pairs"]], "expr": rec.get("expr")}
                d["fix"] = attribute(rec, want) if rec.get("expr") else ["(no expr stored)"]
                diffs.append(d)
        out["generators"][g] = dict(st)
        tot.update(st)
    out["pooled"] = dict(tot)
    nvalid = tot["valid"]
    out["pooled"]["bound_per_valid_case_v161"] = cp_upper(tot["ce_v161"], nvalid, 0.95) if nvalid else None
    out["v16_v161_differences_by_fix"] = dict(collections.Counter(
        (d["v16"][0] + " -> " + d["v161"][0], "+".join(d["fix"])) for d in diffs).most_common()) if diffs else {}
    out["v16_v161_differences_by_fix"] = {f"{a} | {b}": n for (a, b), n in collections.Counter(
        (d["v16"][0] + " -> " + d["v161"][0], "+".join(d["fix"])) for d in diffs).items()}
    out["differences"] = diffs[:200]
    json.dump(out, open(os.path.join(HERE, "results", "HOLDOUT3_SUBSET_V161.json"), "w", encoding="utf-8"),
              indent=1, default=str)
    print(json.dumps({k: v for k, v in out.items() if k != "differences"}, indent=1, default=str))


if __name__ == "__main__":
    main()
