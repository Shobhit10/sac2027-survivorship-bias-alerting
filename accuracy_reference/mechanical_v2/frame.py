"""Sampling frame, strata and units for C1 (PROTOCOL.md §2-§3). Deterministic; draws nothing.

    python -B frame.py            # -> frame/FRAME_RULES.jsonl, frame/FRAME_UNITS.jsonl, frame/FRAME_SUMMARY.json

Inputs are read-only: corpus/stats_clustered/rule_families.jsonl (repository unit = `subsource`, the curated-split
repository used by V161_REPORT §10; family = `F1_canonical`), checker/v161/deltas/results/union_v161_{exp,def}.jsonl
(stored v1.6.1 verdicts; the checker is not run), the witness campaign outputs that define "flagged-witnessed"
(same rule as checker/v161/deltas/uncertainty_v161.py, re-implemented read-only), and the original evaluation key.
"""
from __future__ import annotations

import collections
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
CHK = ROOT / "checker"
V161 = CHK / "v161"
OUT = HERE / "frame"
STRATA = ("S1_flagged_witnessed", "S2_flagged_unconfirmed", "S3_conditional", "S4_not_flagged", "S5_unsupported")


def rj(p):
    return [json.loads(x) for x in open(p, encoding="utf-8") if x.strip()]


def witnessed_keys():
    """Rules with a promtool witness from any checker witness campaign (uncertainty_v161.witnessed_keys)."""
    out = {}
    for c in ("pilot", "pilot_mixins", "github"):
        for r in rj(CHK / "results" / f"{c}_witness.jsonl"):
            if r.get("confirmed"):
                out.setdefault(f"{c}/{r['rule_id']}", "v1.5 campaign")
    for f, lab in (("witness_new_default.jsonl", "v1.6 contract-induced"), ("witness_new_fixes.jsonl", "v1.6 fixes")):
        p = CHK / "v16" / "deltas" / "results" / f
        if p.exists():
            for r in rj(p):
                if r.get("confirmed"):
                    out.setdefault(r["key"], lab)
    p = V161 / "witness_mj" / "results" / "mjw_new.jsonl"
    if p.exists():
        for r in rj(p):
            if r.get("confirmed"):
                out.setdefault(r["key"], "v1.6.1 multi-job")
    return out


def load():
    fam = {f"{r['corpus']}/{r['rule_id']}": r for r in rj(ROOT / "corpus" / "stats_clustered" / "rule_families.jsonl")}
    exp = {r["key"]: r for r in rj(V161 / "deltas" / "results" / "union_v161_exp.jsonl")}
    dfn = {r["key"]: r for r in rj(V161 / "deltas" / "results" / "union_v161_def.jsonl")}
    return fam, exp, dfn


def stratum(e, wit):
    if e["level"] == "unsupported":
        return "S5_unsupported"
    if e["level"] == "L3":
        return "S1_flagged_witnessed" if wit else "S2_flagged_unconfirmed"
    if e["assurance"] == "conditional":
        return "S3_conditional"
    if e["assurance"] == "safe-under-declared-schema":
        return "S4_not_flagged"
    raise ValueError(e)


def unit_id(st, f1):
    return "U" + hashlib.sha1(f"{st}|{f1}".encode()).hexdigest()[:10]


def main():
    fam, exp, dfn = load()
    wit = witnessed_keys()
    key = json.load(open(ROOT / "corpus" / "evalset" / "_SAMPLE_KEY_HIDDEN_from_coders.json", encoding="utf-8"))
    evalids = {k["rule_id"] for k in key}
    ev = [f for f in fam.values() if f["rule_id"] in evalids]
    ev_repo = {f["subsource"] for f in ev}
    ev_f1 = {f["F1_canonical"] for f in ev}
    excl = collections.Counter()
    rows = []
    for k, f in sorted(fam.items()):
        if f["rule_id"] in evalids:
            excl["original_evaluation_rule"] += 1
            continue
        if f["subsource"] in ev_repo:
            excl["repository_of_an_original_evaluation_rule"] += 1
            continue
        if f["F1_canonical"] in ev_f1:
            excl["F1_family_of_an_original_evaluation_rule"] += 1
            continue
        st = stratum(exp[k], k in wit)
        rows.append({"key": k, "rule_id": f["rule_id"], "corpus": f["corpus"], "source_key": f["source_key"],
                     "repo": f["repo"], "repo_unit": f["subsource"], "F1": f["F1_canonical"], "stratum": st,
                     "unit_id": unit_id(st, f["F1_canonical"]), "v161_exp": exp[k]["level"],
                     "v161_exp_assurance": exp[k]["assurance"], "v161_def": dfn[k]["level"],
                     "witness_campaign": wit.get(k)})
    units = {}
    for r in rows:
        u = units.setdefault(r["unit_id"], {"unit_id": r["unit_id"], "stratum": r["stratum"], "F1": r["F1"],
                                            "members": [], "repo_units": set()})
        u["members"].append(r["key"])
        u["repo_units"].add(r["repo_unit"])
    for u in units.values():
        u["m"] = len(u["members"])
        u["repo_units"] = sorted(u["repo_units"])
    OUT.mkdir(exist_ok=True)
    with open(OUT / "FRAME_RULES.jsonl", "w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r) + "\n")
    with open(OUT / "FRAME_UNITS.jsonl", "w", encoding="utf-8") as fh:
        for uid in sorted(units):
            fh.write(json.dumps(units[uid]) + "\n")
    summ = {"union_rules": len(fam), "excluded": dict(excl), "frame_rules": len(rows), "frame_units": len(units),
            "original_eval": {"rules": len(ev), "repo_units": len(ev_repo), "F1_families": len(ev_f1)},
            "frame_repo_units": len({r["repo_unit"] for r in rows}),
            "strata": {}}
    for st in STRATA:
        us = [u for u in units.values() if u["stratum"] == st]
        summ["strata"][st] = {"units": len(us), "rules": sum(u["m"] for u in us),
                              "max_unit_size": max((u["m"] for u in us), default=0),
                              "units_size1": sum(1 for u in us if u["m"] == 1)}
    split = collections.Counter(len({r["stratum"] for r in rows if r["F1"] == f}) for f in {r["F1"] for r in rows})
    summ["F1_families_spanning_k_strata"] = dict(split)
    summ["corpus_strata_all_8311"] = dict(collections.Counter(stratum(exp[k], k in wit) for k in fam))
    (OUT / "FRAME_SUMMARY.json").write_text(json.dumps(summ, indent=1), encoding="utf-8")
    print(json.dumps(summ, indent=1))


if __name__ == "__main__":
    main()
