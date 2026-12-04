"""Re-check the tier-A counterexample cases of one campaign against another checker version.

    python recheck.py --campaign smoke_v12 --checker v1.3

Re-evaluates every case of results/<campaign>/ces.jsonl (same data, same oracle) with the property check against
--checker, and reports, per hand-checked mechanism of the campaign's minimised counterexamples
(counterexamples/<campaign>/mechanisms.json), how many source cases are still tier-A counterexamples.
Writes results/<campaign>_recheck_<checker>.json.
"""
from __future__ import annotations

import argparse
import collections
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--campaign", required=True)
    ap.add_argument("--checker", required=True)
    args = ap.parse_args(argv)
    from adapter import Checker
    import pipeline
    ck = Checker(args.checker)
    recs = [json.loads(l) for l in open(HERE / "results" / args.campaign / "ces.jsonl", encoding="utf-8")]
    cases = [pipeline.load_case(r["case"]) for r in recs]
    out = pipeline.evaluate(cases, ck)
    st = collections.Counter(v["status"] for v, *_ in out)
    idx = json.loads((HERE / "counterexamples" / args.campaign / "index.json").read_text(encoding="utf-8"))
    mech = json.loads((HERE / "counterexamples" / args.campaign / "mechanisms.json").read_text(encoding="utf-8"))
    by_id = {r["id"]: v for r, (v, *_) in zip(recs, out)}
    per = collections.defaultdict(lambda: [0, 0])
    rows = []
    for it in idx["items"]:
        still = any(by_id[s]["status"] == "ce" for s in it["sources"] if s in by_id)
        per[mech[it["name"]]][0] += 1
        per[mech[it["name"]]][1] += still
        rows.append((it["name"], mech[it["name"]], still))
    res = {"campaign": args.campaign, "checker": ck.describe(), "cases": len(recs), "recheck_status": dict(st),
           "per_mechanism": {k: {"distinct": v[0], "source_still_ce": v[1]} for k, v in sorted(per.items())},
           "rows": rows}
    path = HERE / "results" / f"{args.campaign}_recheck_{args.checker.replace('.', '')}.json"
    path.write_text(json.dumps(res, indent=1), encoding="utf-8")
    print(json.dumps({k: res[k] for k in ("cases", "recheck_status", "per_mechanism")}, indent=1))


if __name__ == "__main__":
    main()
