"""Shrink and promtool-check the holdout counterexamples for reporting only (HOLDOUT_PREREG.md §5).

    python report_holdout_ces.py --checker v1.4 --campaign holdout_v14

Same procedure as shrink.py, with one difference: every candidate gets its own case id. attrib.attribute groups the
oracle pass-3 results by case id, and shrink.py gives all candidates of a chunk the id of the current case, which
mixes their class attributions (campaigns are unaffected: their case ids are unique seeds). No frozen file is
changed.
"""
from __future__ import annotations

import argparse
import copy
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import pipeline  # noqa: E402
import promtool_export as pe  # noqa: E402
from promql_ast import render  # noqa: E402
from shrink import candidates, cleanup, skeleton, weight  # noqa: E402


def still(v, m):
    return [h for h in v["hazards"] if h.get("ce") and h["tier"] == "A" and h["m"] == m]


def shrink(c, ck, m, max_rounds=80):
    cur = cleanup(copy.deepcopy(c))
    if not still(pipeline.evaluate([cur], ck)[0][0], m):
        return None
    for _ in range(max_rounds):
        cands = sorted([(k, d) for k, d in candidates(cur) if weight(d) < weight(cur)], key=lambda kd: weight(kd[1]))
        if not cands:
            break
        accepted = None
        for i in range(0, len(cands), 60):
            chunk = cands[i:i + 60]
            for j, (_k, d) in enumerate(chunk):
                d.id = f"{c.id}_c{i + j}"
            try:
                res = pipeline.evaluate([d for _k, d in chunk], ck)
            except Exception:
                continue
            for (_k, d), (v, *_r) in zip(chunk, res):
                if still(v, m):
                    accepted = d
                    break
            if accepted:
                break
        if not accepted:
            break
        cur = accepted
    cur.id = c.id
    return cur


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--checker", default="v1.4")
    ap.add_argument("--campaign", default="holdout_v14")
    args = ap.parse_args(argv)
    from adapter import Checker
    ck = Checker(args.checker)
    recs = [json.loads(l) for l in open(HERE / "results" / args.campaign / "ces.jsonl", encoding="utf-8")]
    outdir = HERE / "counterexamples" / args.campaign
    outdir.mkdir(parents=True, exist_ok=True)
    index = []
    for i, r in enumerate(recs):
        h0 = next(h for h in r["hazards"] if h.get("ce") and h["tier"] == "A")
        c0 = pipeline.load_case(r["case"])
        mc = shrink(c0, ck, h0["m"]) or cleanup(copy.deepcopy(c0))
        v, plan, res, w = pipeline.evaluate([mc], ck)[0]
        hs = still(v, h0["m"])
        if not hs:     # not reproducible after shrinking: report the original case
            mc = c0
            v, plan, res, w = pipeline.evaluate([mc], ck)[0]
            hs = still(v, h0["m"])
        hz = hs[0]
        name = f"ceH{i + 1:02d}"
        sp, tr, last = mc.t_pre_ms // mc.eval_ms, hz["t_r_ms"] // mc.eval_ms, mc.end_ms // mc.eval_ms
        leaf = next((d for d in plan.leaves if d["pre_text"] == hz["pre"]), plan.leaves[0])
        probes = [(leaf["pre_text"], tr)]
        if leaf["leaf_text"] != render(mc.expr):
            probes.append((leaf["leaf_text"], tr))
        header = [f"{name}: pre-registered holdout counterexample to T2 against the frozen checker {w['version']} "
                  f"({args.checker})",
                  f"source case {r['id']} (generator seed {r['seed']}, template {r['template']})",
                  f"loss: {mc.loss['event']} of {mc.loss['targets']} at {mc.loss['at_ms'] // 1000}s; post-drain after "
                  f"{(mc.tau_ms + mc.wstar_ms) // 1000}s",
                  f"resolved key {hz['key']} at {hz['t_r_ms'] // 1000}s: level {hz['level']}, exact class {hz['c']}, "
                  f"manifestation {hz['m']}; walk {hz.get('cls_steps')}",
                  f"checker: level {w['level']}, Warn(r) = {sorted(w['pairs'])}"]
        path = pe.write_scenario(mc, outdir, name, sorted({sp, tr, last}), probes, header=header)
        code, out = pe.run_promtool(path)
        index.append({"name": name, "source": r["id"], "seed": r["seed"], "expr_original": r["expr"],
                      "expr": render(mc.expr),
                      "recs": [{"record": x.name, "expr": render(x.expr), "labels": dict(x.labels)}
                               for x in mc.recs.values()],
                      "loss": mc.loss, "identity": mc.identity(), "key": hz["key"], "level": hz["level"],
                      "class": hz["c"], "class_steps": hz.get("cls_steps"), "m": hz["m"],
                      "warn_level": w["level"], "warn_pairs": sorted(w["pairs"]), "checker_version": w["version"],
                      "skeleton": skeleton(mc), "series": len(mc.series), "targets": len(mc.targets),
                      "promtool_pass": code == 0, "promtool_output": out.strip()[-800:], "file": path.name})
        print(f"{name}: promtool {'PASS' if code == 0 else 'FAIL'} | {render(mc.expr)} | {w['level']} "
              f"{sorted(w['pairs'])} | {hz['c']} {hz['m']} | series {len(c0.series)}->{len(mc.series)}", flush=True)
    (outdir / "index.json").write_text(json.dumps({"campaign": args.campaign, "checker": ck.describe(),
                                                   "items": index}, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
