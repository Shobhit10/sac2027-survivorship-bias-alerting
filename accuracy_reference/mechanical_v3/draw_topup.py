"""Draw the C1 top-up (PROTOCOL.md §3). Runs only after PROTOCOL.sha256 exists; never redraws.

    python -B draw_topup.py      -> sample/TOPUP.jsonl, sample/TOPUP_UNITS.csv, sample/DRAW_CHECK.json

Same frame, permutation and member choice as mechanical_v2/draw_sample.py; the top-up takes ranks
n_phase1 + 1 .. n_final of each permutation: S3 26-145 (census), S4 146-400, S5 21-170 (census). The script first
re-derives phase 1 (ranks 1 .. n_phase1) and requires it to equal mechanical_v2/sample/SAMPLE.jsonl unit by unit
(unit, member rule, rank), so the top-up is disjoint from the 350 locked units by construction.
Row order: units interleaved across strata by relative rank (balanced shards; within a stratum, rank order).
"""
from __future__ import annotations

import csv
import json

import topup_frame as TF


def main():
    if not (TF.HERE / "PROTOCOL.sha256").exists():
        raise SystemExit("protocol not locked")
    d = TF.HERE / "sample"
    d.mkdir(exist_ok=True)
    if (d / "TOPUP.jsonl").exists():
        raise SystemExit("TOPUP.jsonl exists; the draw is not repeated")
    by_st, rules = TF.frame()
    v2 = TF.rj(TF.V2 / "sample" / "SAMPLE.jsonl")
    check = {"phase1_rederived_equal": True, "per_stratum": {}}
    out = []
    for st in TF.STRATA:
        us, perm = TF.permutation(by_st, st)
        n1, nf = TF.PHASE1[st], TF.FINAL[st]
        mine = [(u["unit_id"], TF.member(u), r) for r, u in enumerate(perm[:n1], start=1)]
        theirs = [(x["unit_id"], x["key"], x["rank_in_stratum"]) for x in v2 if x["stratum"] == st]
        same = sorted(mine, key=lambda t: t[2]) == sorted(theirs, key=lambda t: t[2])
        check["phase1_rederived_equal"] &= same
        add = perm[n1:nf]
        check["per_stratum"][st] = {"N_units": len(us), "phase1": n1, "final": nf, "topup": len(add),
                                    "phase1_equal": same}
        for rank, u in enumerate(add, start=n1 + 1):
            mk = TF.member(u)
            r = rules[mk]
            out.append({"unit_id": u["unit_id"], "stratum": st, "rank_in_stratum": rank, "phase": "T",
                        "N_units_stratum": len(us), "n_units_stratum_cum": nf, "m_unit": u["m"], "key": mk,
                        "rule_id": r["rule_id"], "corpus": r["corpus"], "source_key": r["source_key"],
                        "repo": r["repo"], "repo_unit": r["repo_unit"], "F1": u["F1"],
                        "_order": (rank - n1 - 0.5) / len(add)})
    if not check["phase1_rederived_equal"]:
        (d / "DRAW_CHECK.json").write_text(json.dumps(check, indent=1), encoding="utf-8")
        raise SystemExit("phase 1 does not re-derive; not drawing")
    ids1 = {x["unit_id"] for x in v2}
    keys1 = {x["key"] for x in v2}
    check["disjoint_units"] = not any(x["unit_id"] in ids1 for x in out)
    check["disjoint_rules"] = not any(x["key"] in keys1 for x in out)
    check["topup_units"] = len(out)
    check["topup_unique_units"] = len({x["unit_id"] for x in out})
    assert check["disjoint_units"] and check["disjoint_rules"] and check["topup_unique_units"] == len(out)
    out.sort(key=lambda x: (x["_order"], TF.STRATA.index(x["stratum"])))
    for x in out:
        x.pop("_order")
    with open(d / "TOPUP.jsonl", "w", encoding="utf-8") as fh:
        for r in out:
            fh.write(json.dumps(r) + "\n")
    with open(d / "TOPUP_UNITS.csv", "w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(out[0]))
        w.writeheader()
        w.writerows(out)
    check["repo_units_in_topup"] = len({x["repo_unit"] for x in out})
    (d / "DRAW_CHECK.json").write_text(json.dumps(check, indent=1), encoding="utf-8")
    print(json.dumps(check, indent=1))


if __name__ == "__main__":
    main()
