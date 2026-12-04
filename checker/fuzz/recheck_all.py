"""Re-check the tier-A counterexample cases of every campaign with the current property against one checker.

    python recheck_all.py --checker live --out results/core_recheck_v14f.json

Same data and oracle as the original campaigns; the property is the current one (exact class, attrib.py).
A case that is still a tier-A counterexample is listed with its hazards.
"""
from __future__ import annotations

import argparse
import collections
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

CAMPAIGNS = ["smoke_v12", "main_v13", "core_it0", "core_it1", "core_it2", "core_it3", "core_it4", "core_it5",
             "core_it6", "final_v14_attempt1", "final_v14_attempt2", "final_v14_attempt3", "final_v14_attempt4",
             "final_v14_attempt5", "final_v14_attempt6", "final_v14"]


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--checker", default="live")
    ap.add_argument("--out", default=str(HERE / "results" / "core_recheck_v14f.json"))
    args = ap.parse_args(argv)
    from adapter import Checker
    import pipeline
    ck = Checker(args.checker)
    res = {"checker": ck.describe(), "campaigns": {}, "still_ce": []}
    tot = collections.Counter()
    kinds = collections.Counter()
    for camp in CAMPAIGNS:
        p = HERE / "results" / camp / "ces.jsonl"
        if not p.exists():
            continue
        recs = [json.loads(l) for l in open(p, encoding="utf-8")]
        cases = [pipeline.load_case(r["case"]) for r in recs]
        out = pipeline.evaluate(cases, ck, warn_cache={})
        st = collections.Counter()
        for c, (v, _p, _r, w) in zip(cases, out):
            core = not pipeline.core_tags(c)[1]
            s = v["status"] if v["status"] != "ok" or not v["hazards"] else "warned"
            if w["level"] == "unsupported":
                s = "out_of_core" if not core or any(u.startswith("out_of_core") for u in w.get("unsupported") or ())\
                    else "unsupported"
            st[s] += 1
            for h in v["hazards"]:
                if h["tier"] == "A":
                    kinds[h.get("cls_kind")] += 1
            if v["status"] == "ce":
                res["still_ce"].append({"campaign": camp, "id": c.id, "expr": c.expr_text(),
                                        "pairs": sorted(w["pairs"]),
                                        "hazards": [{k: h.get(k) for k in ("key", "m", "c", "cls_steps", "tier")}
                                                    for h in v["hazards"] if h.get("ce")]})
        res["campaigns"][camp] = {"cases": len(recs), "status": dict(st)}
        tot.update(st)
        print(camp, len(recs), dict(st), flush=True)
    res["total"] = dict(tot)
    res["tierA_class_kinds"] = dict(kinds)
    Path(args.out).write_text(json.dumps(res, indent=1), encoding="utf-8")
    print(json.dumps({"total": res["total"], "tierA_class_kinds": res["tierA_class_kinds"],
                      "still_ce": len(res["still_ce"])}, indent=1))


if __name__ == "__main__":
    main()
