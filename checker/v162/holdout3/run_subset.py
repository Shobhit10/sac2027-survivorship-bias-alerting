"""v1.6.1 holdout-3 SUBSET runner (PREREG_V161 section 5.4 + Amendment A1): copy of checker/v16/holdout3/run_holdout3.py
with v1.6.1 and the default-contract variants (v16c, v161c) added (dual.checkers(contract_variants=True)).

Original docstring: Holdout 3 runner (checker/v16/HOLDOUT3_PREREG.md): v1.5 (frozen) and v1.6 (frozen) on the same cases.

  python run_holdout3.py --gen fuzz|gformal|mmA --seed-base S --cases N --name NAME [--procs 6] [--block 500]

Generators (all frozen, read-only):
  fuzz     checker/fuzz/gen.py gen_case(seed, core=False)  (the full fuzz grammar, default draws), pass-1 thresholds
  gformal  checker/fuzz/gen.py gen_case(seed, core=True)   (F_core mode: the G-formal / holdout-2 generator)
  mmA      checker/metamorphic/families.py family A, kept only if the drawn corpus template is held out
           (meta.held_out; the others are discarded before evaluation), metamorphic thresholds.fill
Property: frozen prop.check / attrib.attribute / prop.finalize (A28, tier A = counterexample), one oracle pass per case
(dual.evaluate2), attribution pinning = the case's declared pinning labels.
Resumable: blocks already in results/<NAME>/blocks.jsonl are skipped.
"""
from __future__ import annotations

import argparse
import base64
import json
import multiprocessing as mp
import os
import pickle
import sys
import time
import traceback

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
RESULTS = os.path.join(HERE, "results")
_CH = None
_OW = 1


def _init(ow, gen):
    global _CH, _OW
    sys.path.insert(0, HERE)
    import dual
    if gen == "mmA" and dual.MM not in sys.path:
        sys.path.insert(1, dual.MM)
    _OW = ow
    _CH = dual.checkers(contract_variants=True)


def _make(gen, seeds):
    import pipeline
    if gen in ("fuzz", "gformal"):
        cases, errs = pipeline.make_cases(seeds, workers=_OW, core=(gen == "gformal"))
        return cases, errs, 0
    import families
    import oracle_client
    import thresholds
    from mm_common import FROZEN_ORACLE
    oracle_client.ORACLE = FROZEN_ORACLE
    cases, errs = families.make_cases(seeds, "A")
    kept = [c for c in cases if c.meta.get("held_out")]
    for c in kept:
        assert not c.needs_mm_oracle()
    thresholds.fill(kept, workers=_OW)
    return kept, errs, len(cases) - len(kept)


def _hz(v):
    return [[h["tier"], h["m"], h.get("c"), bool(h.get("ce"))] for h in v["hazards"]]


def task(args):
    gen, lo, hi = args
    import dual
    t0 = time.time()
    try:
        cases, errs, discarded = _make(gen, range(lo, hi))
        out, _plans, _res = dual.evaluate2(cases, _CH, workers=_OW)
        recs, ces = [], []
        for i, c in enumerate(cases):
            rec = {"id": c.id, "seed": c.seed}
            if gen == "mmA":
                rec["ident_mode"] = c.meta.get("ident_mode")
            for name in ("v15", "v16", "v161", "v16c", "v161c"):
                v, w = out[name][i]
                rec[name] = {"status": v["status"], "excl": v.get("excl"), "level": w["level"],
                             "pairs": sorted(w["pairs"]), "hz": _hz(v)}
                for h in v["hazards"]:
                    if h.get("ce"):
                        ces.append({"checker": name, "gen": gen, "id": c.id, "seed": c.seed, "tier": h["tier"],
                                    "key": h["key"], "m": h["m"], "cls": h.get("cls"), "c": h.get("c"),
                                    "warn": sorted(w["pairs"]), "level": w["level"], "expr": c.expr_text(),
                                    "recs": c.rec_list(), "identity": c.identity(),
                                    "case": None})
            if (rec["v16"]["level"], rec["v16"]["pairs"]) != (rec["v161"]["level"], rec["v161"]["pairs"]):
                rec["expr"], rec["recs"], rec["identity"] = c.expr_text(), c.rec_list(), c.identity()
            recs.append(rec)
        return {"lo": lo, "hi": hi, "gen_errors": [[s, e] for s, e in errs], "discarded": discarded,
                "recs": recs, "ces": ces, "sec": round(time.time() - t0, 1)}
    except Exception as exc:
        return {"lo": lo, "hi": hi, "error": f"{type(exc).__name__}: {exc}", "tb": traceback.format_exc()[-3000:]}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--gen", required=True, choices=("fuzz", "gformal", "mmA"))
    ap.add_argument("--seed-base", type=int, required=True)
    ap.add_argument("--cases", type=int, required=True)
    ap.add_argument("--name", required=True)
    ap.add_argument("--procs", type=int, default=6)
    ap.add_argument("--block", type=int, default=500)
    a = ap.parse_args()
    d = os.path.join(RESULTS, a.name)
    os.makedirs(d, exist_ok=True)
    done = set()
    bp = os.path.join(d, "blocks.jsonl")
    if os.path.exists(bp):
        for line in open(bp, encoding="utf-8"):
            r = json.loads(line)
            if "error" not in r:
                done.add(r["lo"])
    jobs = [(a.gen, lo, min(lo + a.block, a.seed_base + a.cases))
            for lo in range(a.seed_base, a.seed_base + a.cases, a.block) if lo not in done]
    print(f"{a.name}: {len(jobs)} blocks to run ({len(done)} done)", flush=True)
    t0 = time.time()
    with mp.get_context("spawn").Pool(a.procs, initializer=_init, initargs=(1, a.gen)) as pool, \
            open(bp, "a", encoding="utf-8") as fb, \
            open(os.path.join(d, "cases.jsonl"), "a", encoding="utf-8") as fc, \
            open(os.path.join(d, "ces.jsonl"), "a", encoding="utf-8") as fe:
        for k, r in enumerate(pool.imap_unordered(task, jobs)):
            if "error" in r:
                fb.write(json.dumps({"lo": r["lo"], "hi": r["hi"], "error": r["error"], "tb": r["tb"]}) + "\n")
                fb.flush()
                print("BLOCK ERROR", r["lo"], r["error"], flush=True)
                continue
            for rec in r["recs"]:
                fc.write(json.dumps(rec) + "\n")
            for ce in r["ces"]:
                fe.write(json.dumps(ce, default=str) + "\n")
            fb.write(json.dumps({"lo": r["lo"], "hi": r["hi"], "n": len(r["recs"]), "discarded": r["discarded"],
                                 "gen_errors": r["gen_errors"], "sec": r["sec"]}) + "\n")
            fc.flush(), fe.flush(), fb.flush()
            if k % 20 == 0:
                print(f"{k + 1}/{len(jobs)} blocks, {time.time() - t0:.0f} s", flush=True)
    print(f"done {a.name} in {time.time() - t0:.0f} s", flush=True)


if __name__ == "__main__":
    main()
