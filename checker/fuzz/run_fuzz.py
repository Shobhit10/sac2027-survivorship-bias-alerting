"""Differential fuzzing campaign: T2 counterexample search against a checker version.

    python run_fuzz.py --checker v1.2 --name smoke_v12 --seed-base 1000000 --cases 50000
    python run_fuzz.py --checker v1.3 --name main_v13 --seed-base 2000000 --cases 200000 --minutes 120

Case i uses generator seed `seed_base + i` (gen.gen_case is deterministic in its seed; data thresholds are
derived from the oracle, which is deterministic too). The campaign stops at --cases or --minutes, whichever
comes first. Outputs in results/<name>/: summary.json, ces.jsonl (tier A counterexamples),
ces_tierB.jsonl (tier B: partner-only survival, see prop.py), progress.log.
"""
from __future__ import annotations

import argparse
import collections
import json
import multiprocessing as mp
import os
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

_CK = None


def _init(spec):
    global _CK
    sys.path.insert(0, str(HERE))
    from adapter import Checker
    _CK = Checker(spec)


def _batch(args):
    start, n, oracle_workers, keep_b, core, hunt = args
    import pipeline
    t0 = time.time()
    cases, gen_err = pipeline.make_cases(range(start, start + n), workers=oracle_workers, core=core, hunt=hunt)
    out = pipeline.evaluate(cases, _CK, workers=oracle_workers, warn_cache={})
    agg = {k: collections.Counter() for k in ("status", "excl", "level", "hz", "nonhazard", "cov_gen",
                                               "cov_valid", "cov_firing", "cov_hazard", "cov_ce", "cov_ceB",
                                               "template", "event", "misc", "core_gen", "core_valid",
                                               "core_firing", "core_hazard", "core_ce", "core_tierB")}
    ces, ces_b, excl_ex = [], [], []
    oracle_ms = 0.0
    for (v, plan, res, w), c in zip(out, cases):
        oracle_ms += res.get("ms", 0.0)
        cons = pipeline.constructs(c)
        ctags, oc = pipeline.core_tags(c)
        in_core = not oc
        agg["misc"]["in_core_generated" if in_core else "out_of_core_generated"] += 1
        agg["core_gen"].update(ctags)
        agg["status"][v["status"]] += 1
        agg["template"][c.template] += 1
        agg["event"][c.loss["event"]] += 1
        agg["cov_gen"].update(cons)
        if v["excl"]:
            agg["excl"][v["excl"]] += 1
            if v["excl"] in ("oracle_error", "engine_error", "dup_key") and len(excl_ex) < 5:
                excl_ex.append([c.id, v["excl"], (v.get("detail") or "")[:200], c.expr_text()[:200]])
            continue
        if v["status"] == "unsupported":
            agg["misc"]["unsupported:" + (v.get("detail") or "")[:60]] += 1
            continue
        agg["level"][w["level"]] += 1
        agg["cov_valid"].update(cons)
        agg["core_valid"].update(ctags)
        if in_core:
            agg["misc"]["in_core_valid"] += 1
        if v["firing"]:
            agg["core_firing"].update(ctags)
            agg["cov_firing"].update(cons)
            agg["misc"]["cases_with_firing_key"] += 1
        agg["misc"]["transients"] += v["transients"]
        for k, cnt in v["nonhazard"].items():
            agg["nonhazard"][k] += cnt
        if any(h["tier"] == "A" for h in v["hazards"]):
            # per-construct hazard counts (tier A; tier B is L2 by FORMAL_MODEL A28)
            agg["core_hazard"].update(ctags)
            agg["misc"]["cases_with_hazard_tierA"] += 1
        if v["hazards"]:
            agg["cov_hazard"].update(cons)
            agg["misc"]["cases_with_hazard"] += 1
        elif w["level"] == "L3" and v["firing"]:
            agg["misc"]["warn_without_hazard_found"] += 1
        for h in v["hazards"]:
            agg["hz"][f"{h['tier']}|{h['level']}|{h['c']}|{h['m']}|ce={h['ce']}"] += 1
            if h["defdiff_m_fallback"]:
                agg["misc"]["defdiff_m_fallback_under_aggregation"] += 1
            if h.get("defdiff_nan_as_vanish"):
                agg["misc"]["defdiff_nan_pre_threshold_as_vanish"] += 1
            if h.get("defdiff_inner_filter"):
                agg["misc"]["defdiff_inner_filter_condition"] += 1
            if h.get("defdiff_threshold_vanished"):
                agg["misc"]["defdiff_threshold_vanished_not_fallback"] += 1
            if h["ce"] and not h["ce_row"]:
                agg["misc"]["ce_per_hazard_but_not_row"] += 1
            # exact class (attrib.py): exact / both / unresolved, per tier; heuristic agreement
            agg["misc"][f"cls_{h['tier']}_{h.get('cls_kind')}"] += 1
            if h.get("cls_fail"):
                agg["misc"][f"cls_fail_{h['tier']}:" + h["cls_fail"].split(":")[0][:40]] += 1
            if h.get("cls_kind") == "exact":
                agg["misc"][f"cls_{h['tier']}_heur_{h['c_heuristic']}_exact_{h['c']}"] += 1
        if v["status"] in ("ce", "ce_own"):
            rec = {"id": c.id, "seed": c.seed, "template": c.template, "expr": c.expr_text(), "recs": c.rec_list(),
                   "loss": c.loss, "identity": c.identity(), "checker_version": w["version"],
                   "warn": {"level": w["level"], "classes": w["classes"], "subtype": w["subtype"],
                            "pairs": sorted(w["pairs"])},
                   "hazards": v["hazards"], "case": pipeline.dump_case(c)}
            rec["core_tags"] = sorted(ctags)
            rec["out_of_core"] = oc
            if v["status"] == "ce":
                agg["cov_ce"].update(cons)
                agg["core_ce"].update(ctags)
                ces.append(rec)
            else:
                agg["cov_ceB"].update(cons)
                agg["core_tierB"].update(ctags)
                if keep_b:
                    ces_b.append(rec)
    return {"n": len(cases), "gen_err": gen_err, "agg": agg, "ces": ces, "ces_b": ces_b, "excl_ex": excl_ex,
            "wall": time.time() - t0, "oracle_ms": oracle_ms}


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--checker", default="v1.2")
    ap.add_argument("--name", required=True)
    ap.add_argument("--seed-base", type=int, default=1000000)
    ap.add_argument("--cases", type=int, default=10000)
    ap.add_argument("--minutes", type=float, default=0)
    ap.add_argument("--batch", type=int, default=250)
    ap.add_argument("--procs", type=int, default=max(1, (os.cpu_count() or 2) - 2))
    ap.add_argument("--oracle-workers", type=int, default=2)
    ap.add_argument("--keep-tier-b", type=int, default=3000, help="max tier-B records stored")
    ap.add_argument("--core", action="store_true", help="F_core mode of the generator (rq2_theory/F_CORE.md)")
    ap.add_argument("--hunt", type=int, nargs="?", const=1, default=0,
                    help="bug-hunt idioms, iteration 1 or 2 (D108); never for campaigns or holdouts")
    ap.add_argument("--quiet", action="store_true", help="progress only in progress.log (no console lines)")
    args = ap.parse_args(argv)

    out = HERE / "results" / args.name
    out.mkdir(parents=True, exist_ok=True)
    from adapter import Checker
    ck_desc = None
    ctx = mp.get_context("spawn")
    total = {k: collections.Counter() for k in ("status", "excl", "level", "hz", "nonhazard", "cov_gen",
                                                 "cov_valid", "cov_firing", "cov_hazard", "cov_ce", "cov_ceB",
                                                 "template", "event", "misc", "core_gen", "core_valid",
                                                 "core_firing", "core_hazard", "core_ce", "core_tierB")}
    n_done, gen_errs, n_ce, n_b, oracle_ms, excl_examples = 0, [], 0, 0, 0.0, []
    t0 = time.time()
    deadline = t0 + args.minutes * 60 if args.minutes else None
    starts = list(range(args.seed_base, args.seed_base + args.cases, args.batch))
    fce = open(out / "ces.jsonl", "w", encoding="utf-8")
    fb = open(out / "ces_tierB.jsonl", "w", encoding="utf-8")
    flog = open(out / "progress.log", "w", encoding="utf-8")
    with ctx.Pool(args.procs, initializer=_init, initargs=(args.checker,)) as pool:
        tasks = [(s, min(args.batch, args.seed_base + args.cases - s), args.oracle_workers, True, args.core, args.hunt)
                 for s in starts]
        it = pool.imap(_batch, tasks)
        for i, r in enumerate(it):
            n_done += r["n"]
            gen_errs += r["gen_err"]
            excl_examples += r["excl_ex"][: max(0, 60 - len(excl_examples))]
            oracle_ms += r["oracle_ms"]
            for k, c in r["agg"].items():
                total[k].update(c)
            for rec in r["ces"]:
                fce.write(json.dumps(rec) + "\n")
                fce.flush()
                n_ce += 1
            for rec in r["ces_b"]:
                if n_b < args.keep_tier_b:
                    fb.write(json.dumps(rec) + "\n")
                n_b += 1
            if ck_desc is None and r["ces"]:
                ck_desc = r["ces"][0]["checker_version"]
            el = time.time() - t0
            line = (f"{time.strftime('%H:%M:%S')} cases={n_done} {n_done / el:.1f}/s ce={n_ce} tierB={n_b} "
                    f"hazard_cases={total['misc']['cases_with_hazard']} excl={sum(total['excl'].values())}")
            flog.write(line + "\n")
            flog.flush()
            if i % 10 == 0 and not args.quiet:
                print(line, flush=True)
            if deadline and time.time() > deadline:
                pool.terminate()
                break
    fce.close()
    fb.close()
    el = time.time() - t0
    ck = Checker(args.checker)
    summary = {
        "name": args.name, "checker": ck.describe(), "seed_base": args.seed_base, "core": args.core, "hunt": args.hunt,
        "seeds": [args.seed_base, args.seed_base + n_done - 1], "cases": n_done, "wall_s": round(el, 1),
        "cases_per_s": round(n_done / el, 1), "procs": args.procs, "oracle_workers": args.oracle_workers,
        "oracle_ms_per_case": round(oracle_ms / max(1, n_done), 2), "generator_errors": len(gen_errs),
        "generator_error_examples": gen_errs[:5], "ces_tierA": n_ce, "ces_tierB": n_b,
        "exclusion_examples": excl_examples,
        **{k: dict(v.most_common()) for k, v in total.items()},
    }
    (out / "summary.json").write_text(json.dumps(summary, indent=1), encoding="utf-8")
    print(json.dumps({k: summary[k] for k in ("cases", "cases_per_s", "ces_tierA", "ces_tierB", "status", "excl")},
                     indent=1))


if __name__ == "__main__":
    main()
