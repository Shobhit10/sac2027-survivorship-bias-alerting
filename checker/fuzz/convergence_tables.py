"""Tables of FUZZ_REPORT.md "Convergence" (checker v1.4 on F_core).

    python convergence_tables.py > results\\convergence_tables.md      # set PYTHONIOENCODING=utf-8

Reads results/core_it*/summary.json, results/final_v14/summary.json, counterexamples/core_it*/index.json and
../results/fcore_usage.json (the corpus census of rq2_theory/F_CORE.md).
"""
from __future__ import annotations

import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
ITER = ["core_it0", "core_it1", "core_it2", "core_it3", "core_it4", "core_it5", "core_it6", "final_v14_attempt2",
        "final_v14_attempt3", "final_v14_attempt5", "final_v14_attempt6"]


def load(p):
    return json.loads(Path(p).read_text(encoding="utf-8")) if Path(p).exists() else None


def campaign_row(name):
    s = load(HERE / "results" / name / "summary.json")
    if s is None:
        return None
    idx = load(HERE / "counterexamples" / name / "index.json")
    excl = sum(s["excl"].values())
    return {"name": name, "checker": s["checker"]["spec"], "seeds": s["seeds"], "cases": s["cases"],
            "cps": s["cases_per_s"], "excl": excl, "ce": s["ces_tierA"], "tierB": s["ces_tierB"],
            "distinct": idx["distinct"] if idx else 0, "promtool": sum(1 for it in idx["items"] if it["promtool_pass"])
            if idx else 0, "misc": s["misc"], "s": s}


def main():
    rows = [r for r in (campaign_row(n) for n in ITER + ["final_v14"]) if r]
    L = ["### Campaigns", "",
         "| campaign | checker | seeds | cases | cases/s | excluded (C3, engine) | tier-A CE cases | distinct (promtool pass) "
         "| tier B (= L2, A28) | in-core valid cases |",
         "|---|---|---|---:|---:|---:|---:|---:|---:|---:|"]
    for r in rows:
        L.append(f"| {r['name']} | {r['checker']} | {r['seeds'][0]}–{r['seeds'][1]} | {r['cases']:,} | {r['cps']} | "
                 f"{r['excl']:,} ({100 * r['excl'] / r['cases']:.1f}%) | {r['ce']} | {r['distinct']} ({r['promtool']}) | "
                 f"{r['tierB']:,} | {r['misc'].get('in_core_valid', 0):,} |")
    L.append("")
    fin = rows[-1]["s"] if rows and rows[-1]["name"] == "final_v14" else None
    if fin is None:
        print("\n".join(L))
        return
    cen = load(HERE.parent / "results" / "fcore_usage.json")
    excl = set(cen["excluded"])
    # corpus counts over the union rules in F_core (in F and no excluded construct)
    union = [json.loads(x) for x in open(HERE.parent.parent / "corpus" / "github" / "combined_union.jsonl",
                                         encoding="utf-8") if x.strip()]
    corp = {}
    for u in union:
        if not u["kept_in_union"]:
            continue
        r = cen["rules"][u["corpus"]].get(u["rule_id"])
        if not r or r["level_v13"] == "unsupported" or set(r["tags"]) & excl:
            continue
        for t in r["tags"]:
            corp.setdefault(t, {"union": 0})["union"] += 1
    tags = sorted((set(corp) | set(fin["core_valid"])) - excl,
                  key=lambda t: (-corp.get(t, {}).get("union", 0), -fin["core_valid"].get(t, 0), t))
    L += ["### Construct coverage and per-construct hazard counts of the final campaign", "",
          "Cases of the final campaign (valid = not excluded by C3/engine errors) that use each F_core construct "
          "(`silencecheck/core.py` tags, the vocabulary of F_CORE.md); *firing*: a key fired before the loss and "
          "kept firing in the control world; *hazard*: a tier-A hazard (L3 by A28) was found and checked against "
          "Warn(r); *tier B*: a resolution that is L2 by A28. *corpus*: union rules in F_core using the construct.", "",
          "| construct | corpus (union) | valid cases | firing | hazard (tier A) | tier B (L2) |",
          "|---|---:|---:|---:|---:|---:|"]
    zero = []
    for t in tags:
        v = fin["core_valid"].get(t, 0)
        if v == 0:
            zero.append((t, corp.get(t, {}).get("union", 0)))
            continue
        L.append(f"| `{t}` | {corp.get(t, {}).get('union', 0):,} | {v:,} | {fin['core_firing'].get(t, 0):,} | "
                 f"{fin['core_hazard'].get(t, 0):,} | {fin['core_tierB'].get(t, 0):,} |")
    L.append("")
    L.append("In-core constructs with corpus rules that no valid case used: " +
             (", ".join(f"`{t}` ({n} rules)" for t, n in zero if n) or "none") + ".")
    gen_only = [t for t in tags if not corp.get(t, {}).get("union", 0) and fin["core_valid"].get(t, 0)]
    L.append("")
    L.append("Generated constructs with no corpus rule: " + ", ".join(f"`{t}`" for t in gen_only) + ".")
    print("\n".join(L))


if __name__ == "__main__":
    main()
