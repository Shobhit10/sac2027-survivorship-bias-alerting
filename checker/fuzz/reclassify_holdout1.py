"""Re-classify the cases of holdout 1 (seeds 20,000,000-20,999,999) with the fixed harness (D106).

    python reclassify_holdout1.py [--procs 6]

Only cases whose rule (recording rules included) has a group_left/group_right join `on(L)` (L non-empty) that copies
labels can be affected: the D106 code path (`support.Support._many_supp`) is entered only there. Those cases are
evaluated twice against the frozen v1.4 checker (`--checker v1.4`), with the frozen harness
(`support.MANY_SIDE_INCLUDE_RESTRICT = False`) and the fixed one (True), and their verdicts are compared. As a
control, every 50th unaffected case is evaluated both ways too. Writes results/holdout_v14/reclassify_d106.json.
"""
from __future__ import annotations

import argparse
import collections
import json
import multiprocessing as mp
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

_CK = None


def _init():
    global _CK
    sys.path.insert(0, str(HERE))
    from adapter import Checker
    _CK = Checker("v1.4")


def affected(c):
    from promql_ast import walk
    roots = [c.expr] + [d.expr for d in c.recs.values()]
    return any(x.kind == "bin" and x.group and x.group[1] and x.match and x.match[0] == "on" and x.match[1]
               for r in roots for x in walk(r))


def verdict(v):
    return {"status": v["status"],
            "keys": sorted((tuple(sorted(h["key"].items())), h["level"], h["tier"], h.get("c"), h["m"], bool(h.get("ce")))
                           for h in v["hazards"]),
            "nonhazard": dict(sorted(v["nonhazard"].items()))}


def _batch(args):
    start, n = args
    import pipeline
    import support
    cases, _err = pipeline.make_cases(range(start, start + n), workers=2, core=True)
    sel = [c for i, c in enumerate(cases) if affected(c)]
    ctl = [c for i, c in enumerate(cases) if not affected(c) and (c.seed % 50 == 0)]
    out = {"n": len(cases), "affected": len(sel), "control": len(ctl), "changed": [], "control_changed": [],
           "status_old": collections.Counter(), "status_new": collections.Counter()}
    for group, key in ((sel, "changed"), (ctl, "control_changed")):
        if not group:
            continue
        res = {}
        for flag in (False, True):
            support.MANY_SIDE_INCLUDE_RESTRICT = flag
            res[flag] = [verdict(v) for v, *_r in pipeline.evaluate(group, _CK, workers=2, warn_cache={})]
        support.MANY_SIDE_INCLUDE_RESTRICT = True
        for c, a, b in zip(group, res[False], res[True]):
            if key == "changed":
                out["status_old"][a["status"]] += 1
                out["status_new"][b["status"]] += 1
            if a != b:
                out[key].append({"id": c.id, "seed": c.seed, "expr": c.expr_text(), "old": a, "new": b})
    return out


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--procs", type=int, default=6)
    ap.add_argument("--seed-base", type=int, default=20000000)
    ap.add_argument("--cases", type=int, default=1000000)
    ap.add_argument("--batch", type=int, default=500)
    args = ap.parse_args(argv)
    t0 = time.time()
    tasks = [(s, min(args.batch, args.seed_base + args.cases - s))
             for s in range(args.seed_base, args.seed_base + args.cases, args.batch)]
    tot = {"n": 0, "affected": 0, "control": 0, "changed": [], "control_changed": [],
           "status_old": collections.Counter(), "status_new": collections.Counter()}
    with mp.get_context("spawn").Pool(args.procs, initializer=_init) as pool:
        for i, r in enumerate(pool.imap_unordered(_batch, tasks)):
            for k in ("n", "affected", "control"):
                tot[k] += r[k]
            tot["changed"] += r["changed"]
            tot["control_changed"] += r["control_changed"]
            tot["status_old"].update(r["status_old"])
            tot["status_new"].update(r["status_new"])
            if i % 50 == 0:
                print(f"{time.strftime('%H:%M:%S')} cases={tot['n']} affected={tot['affected']} "
                      f"changed={len(tot['changed'])} control={tot['control']} "
                      f"control_changed={len(tot['control_changed'])}", flush=True)
    tot["status_old"], tot["status_new"] = dict(tot["status_old"]), dict(tot["status_new"])
    tot["wall_s"] = round(time.time() - t0)
    (HERE / "results" / "holdout_v14" / "reclassify_d106.json").write_text(json.dumps(tot, indent=1),
                                                                           encoding="utf-8")
    print(json.dumps({k: (v if not isinstance(v, list) else len(v)) for k, v in tot.items()}, indent=1))


if __name__ == "__main__":
    main()
