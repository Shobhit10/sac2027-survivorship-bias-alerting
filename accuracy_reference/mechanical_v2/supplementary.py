"""SUPPLEMENTARY analyses (post-hoc; NOT pre-specified in PROTOCOL.md; reported separately and never replacing a
primary or pre-specified figure). Uses score.py's estimators unchanged (imported, not edited).

    python -B supplementary.py         -> results/SUPPLEMENTARY.json

X1  per-stratum warned-unit precision of v1.6.1-exp x declared (S1 witness-backed warnings vs S2 unconfirmed),
    unweighted within stratum (each stratum is a simple random sample of its units) with Clopper-Pearson.
X2  SA5' : W-diff declared witnesses -> unknown only when the original-schema reference does NOT also witness the
    rule (SA5 removes every W-diff witness even when a non-collision original-schema witness exists).
X3  T-posthoc: the 4 primary false positives with engine evidence of a hazard outside the reference's bound
    (results/POSTHOC_PROBES.json) counted as H (as the old reference's post-hoc A2 / T6 row).
X4  primary cell with the 8 never-firing rules (PromQL semantics, MECHANISMS.csv category FP-A) as unknown.
"""
from __future__ import annotations

import csv
import json
from pathlib import Path

import numpy as np

import score as SC
import stats2 as S2

HERE = Path(__file__).resolve().parent


def main():
    units = SC.rj(HERE / "sample" / "SAMPLE.jsonl")
    keys = [u["key"] for u in units]
    facts = {}
    for ref in ("declared", "original"):
        rows = {r["rule_id"]: r for r in SC.rj(HERE / "results" / f"ref_{ref}.jsonl")}
        facts[ref] = {u["key"]: SC.ref_facts(rows[u["rule_id"]]) for u in units}
    sysd = SC.systems_for(keys)
    d = SC.Design(units, "unit")
    pred = np.array([sysd[k]["v161_exp"]["warn"] for k in keys])
    ab = np.array([sysd[k]["v161_exp"]["abstain"] for k in keys])
    truth = np.array([facts["declared"][k]["label"] for k in keys])
    out = {}

    def brief(m):
        c = m["confusion"]
        return {"TP": c["TP"][1], "FP": c["FP"][1], "FN": c["FN"][1], "TN": c["TN"][1],
                "precision": [m["precision"]["est"], m["precision"]["kg"]],
                "recall": [m["recall"]["est"], m["recall"]["kg"]]}

    # X1
    x1 = {}
    for h in ("S1_flagged_witnessed", "S2_flagged_unconfirmed"):
        sel = [i for i, u in enumerate(units) if u["stratum"] == h and pred[i] and truth[i] != "OOM"]
        k = sum(1 for i in sel if truth[i] == "H")
        x1[h] = {"H": k, "warned_in_model": len(sel), "precision": k / len(sel), "cp95": list(S2.cp(k, len(sel)))}
    out["X1_per_stratum_precision_v161_exp_declared"] = x1

    # X2
    t2 = truth.copy()
    for i, k in enumerate(keys):
        f = facts["declared"][k]
        if f["label"] == "H" and f["wdiff"] and facts["original"][k]["label"] != "H":
            t2[i] = "OOM"
    out["X2_SA5prime"] = {"n_H_to_unknown": int(((truth == "H") & (t2 == "OOM")).sum()),
                          "metrics": brief(SC.cell_metrics(d, pred, ab, t2, "all_in_model", boot=False))}

    # X3
    pp = json.loads((HERE / "results" / "POSTHOC_PROBES.json").read_text(encoding="utf-8"))
    ok = {p["key"] for p in pp if p["success"]}
    t3 = truth.copy()
    for i, k in enumerate(keys):
        if k in ok and truth[i] == "N":
            t3[i] = "H"
    out["X3_T_posthoc"] = {"n_N_to_H": int(((truth == "N") & (t3 == "H")).sum()), "keys": sorted(ok),
                           "metrics": brief(SC.cell_metrics(d, pred, ab, t3, "all_in_model", boot=False))}

    # X4
    mech = list(csv.DictReader(open(HERE / "results" / "MECHANISMS.csv", encoding="utf-8")))
    nf = {m["key"] for m in mech if "v161_exp|declared:FP" in m["cells"] and m["category"] == "FP-A"}
    t4 = truth.copy()
    for i, k in enumerate(keys):
        if k in nf:
            t4[i] = "OOM"
    out["X4_never_firing_unknown"] = {"n_N_to_unknown": int(((truth == "N") & (t4 == "OOM")).sum()),
                                      "metrics": brief(SC.cell_metrics(d, pred, ab, t4, "all_in_model", boot=False))}
    (HERE / "results" / "SUPPLEMENTARY.json").write_text(json.dumps(out, indent=1, default=str), encoding="utf-8")
    print(json.dumps(out, indent=1, default=str))


if __name__ == "__main__":
    main()
