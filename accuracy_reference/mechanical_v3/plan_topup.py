"""Sample-size planning of the C1 top-up (PROTOCOL.md §3). Uses only the locked phase-1 results of mechanical_v2
(reference labels of the 350 units, known before this protocol) and planning assumptions for the top-up units;
it reads no top-up outcome (none exists when it runs).

    python -B plan_topup.py      -> plan/PLAN_TOPUP.json (+ printed table)
"""
from __future__ import annotations

import json
import statistics

import numpy as np

import bounds as BD
import score as SC          # locked mechanical_v2 estimators (byte-identical copy)
import topup_frame as TF

ALPHA_NOTE = "planning values: S3/S4 top-up units all non-hazard; S5 top-up units with the phase-1 S5 label mix"


def b2_decl():
    out = {}
    for line in open(TF.ROOT / "checker" / "v162" / "release" / "results" / "b2_v162_rules.jsonl", encoding="utf-8"):
        r = json.loads(line)
        out[r["key"]] = r["V162-DECL"]["level"]
    return out


def main():
    by_st, rules = TF.frame()
    lev = b2_decl()
    units1 = TF.rj(TF.V2 / "sample" / "SAMPLE.jsonl")
    ref = {r["rule_id"]: r for r in TF.rj(TF.V2 / "results" / "ref_declared.jsonl")}
    lab1 = {u["key"]: SC.label_of(ref[u["rule_id"]]) for u in units1}
    N = {h: len(by_st[h]) for h in TF.STRATA}
    popw = {h: sum(1 for u in by_st[h] if lev[TF.member(u)] == "L3") for h in TF.STRATA}
    # phase-1 per-stratum counts (v1.6.2 declared = stored verdicts; L3 = warn)
    ph1 = {}
    for h in TF.STRATA:
        us = [u for u in units1 if u["stratum"] == h]
        ph1[h] = {"n": len(us), "H": sum(lab1[u["key"]] == "H" for u in us), "N": sum(lab1[u["key"]] == "N" for u in us),
                  "OOM": sum(lab1[u["key"]] == "OOM" for u in us),
                  "tp": sum(lab1[u["key"]] == "H" and lev[u["key"]] == "L3" for u in us),
                  "fn": sum(lab1[u["key"]] == "H" and lev[u["key"]] != "L3" for u in us)}
    s5_mix = {k: ph1["S5_unsupported"][k] / ph1["S5_unsupported"]["n"] for k in ("H", "N", "OOM")}

    def cells_for(n3, n4, n5, s5_h=s5_mix["H"], x3=0, x4=0):
        c = {}
        for h in TF.STRATA:
            p = ph1[h]
            c[h] = {"N": N[h], "n": p["n"], "tp": p["tp"], "fn": p["fn"], "pop_warned": popw[h],
                    "pop_unwarned": N[h] - popw[h]}
        c["S3_conditional"].update(n=n3, fn=x3)
        c["S4_not_flagged"].update(n=n4, fn=x4)
        c["S5_unsupported"].update(n=n5, fn=ph1["S5_unsupported"]["fn"] + (n5 - 20) * s5_h)
        return c

    # compute cost from the mechanical_v2 declared run (seconds per rule, one oracle worker)
    samp = {u["rule_id"]: u for u in units1}
    secs = {}
    for rid, r in ref.items():
        secs.setdefault((samp[rid]["stratum"], SC.label_of(r)), []).append(r.get("seconds", 0.0))
    mean = {k: statistics.mean(v) for k, v in secs.items()}

    def cost(n3, n4, n5):
        s = (n3 - 25) * mean[("S3_conditional", "N")] + (n4 - 145) * mean[("S4_not_flagged", "N")]
        s += (n5 - 20) * sum(s5_mix[l] * mean[("S5_unsupported", l)] for l in ("H", "N", "OOM"))
        return s

    grid = []
    for n3 in (25, 60, 100, 145):
        for n4 in (145, 200, 245, 300, 345, 400, 450, 500):
            for n5 in (20, 60, 100, 170):
                b = BD.recall_bounds(cells_for(n3, n4, n5))
                grid.append({"n3": n3, "n4": n4, "n5": n5, "new_units": n3 - 25 + n4 - 145 + n5 - 20,
                             "R_Z95": b["R_Z95"]["value"], "R_Z975": b["R_Z975"]["value"],
                             "R_Z95_FPC": b["R_Z95_FPC"]["value"], "R_SIM": b["R_SIM"]["value"],
                             "cpu_seconds_est": cost(n3, n4, n5)})
    F = TF.FINAL
    chosen = BD.recall_bounds(cells_for(F["S3_conditional"], F["S4_not_flagged"], F["S5_unsupported"]))
    sens = {}
    for s5h in (0.10, 0.15, 0.20, 0.25, 0.30):
        b = BD.recall_bounds(cells_for(145, 400, 170, s5_h=s5h))
        sens[f"S5_H_share_{s5h}"] = {k: b[k]["value"] for k in ("R_Z95", "R_SIM")} | {"recall_point": b["recall_point"]}
    for x4 in (1, 2, 3):
        b = BD.recall_bounds(cells_for(145, 400, 170, x4=x4))
        sens[f"S4_hazards_{x4}"] = {k: b[k]["value"] for k in ("R_Z95", "R_SIM")} | {"recall_point": b["recall_point"]}
    b = BD.recall_bounds(cells_for(145, 400, 170, x3=1))
    sens["S3_hazards_1"] = {k: b[k]["value"] for k in ("R_Z95", "R_SIM")} | {"recall_point": b["recall_point"]}
    phase1 = BD.recall_bounds(cells_for(25, 145, 20))

    # planned Korn-Graubard recall on the combined sample (synthetic completion with the planning values)
    units = [dict(u) for u in units1]
    lab = dict(lab1)
    for h in ("S3_conditional", "S4_not_flagged", "S5_unsupported"):
        _, perm = TF.permutation(by_st, h)
        add = perm[TF.PHASE1[h]:F[h]]
        if h == "S5_unsupported":
            nH = int(round(len(add) * s5_mix["H"]))
            nN = int(round(len(add) * s5_mix["N"]))
            labs = ["H"] * nH + ["N"] * nN + ["OOM"] * (len(add) - nH - nN)
        else:
            labs = ["N"] * len(add)
        for u, l in zip(add, labs):
            k = TF.member(u)
            units.append({"key": k, "stratum": h, "m_unit": u["m"], "repo_unit": rules[k]["repo_unit"]})
            lab[k] = l
    for u in units:
        u["N_units_stratum"] = N[u["stratum"]]
    d = SC.Design(units, "unit")
    truth = np.array([lab[u["key"]] for u in units])
    warn = np.array([lev[u["key"]] == "L3" for u in units])
    H = truth == "H"
    kg_plan = d.kg(H, H & warn)
    d1 = SC.Design([dict(u, N_units_stratum=N[u["stratum"]]) for u in units1], "unit")
    t1 = np.array([lab1[u["key"]] for u in units1])
    w1 = np.array([lev[u["key"]] == "L3" for u in units1])
    kg1 = d1.kg(t1 == "H", (t1 == "H") & w1)

    out = {"note": ALPHA_NOTE, "N_h": N, "population_warned_units_v162_declared": popw, "phase1_counts": ph1,
           "phase1_bounds": phase1, "chosen_final_n": F, "chosen_new_units": {h: F[h] - TF.PHASE1[h] for h in F},
           "chosen_bounds_if_zero_in_S3_S4": chosen, "chosen_sensitivity": sens,
           "kg_recall_phase1": kg1, "kg_recall_planned_combined": kg_plan,
           "cpu_seconds_per_rule_v2_declared": {f"{k[0]}|{k[1]}": v for k, v in mean.items()},
           "chosen_cpu_seconds_est": cost(F["S3_conditional"], F["S4_not_flagged"], F["S5_unsupported"]),
           "grid": grid}
    (TF.HERE / "plan").mkdir(exist_ok=True)
    (TF.HERE / "plan" / "PLAN_TOPUP.json").write_text(json.dumps(out, indent=1, default=float), encoding="utf-8")
    print("phase 1:", {k: round(phase1[k]["value"], 4) for k in ("R_Z95", "R_Z975", "R_Z95_FPC", "R_SIM")},
          "point", round(phase1["recall_point"], 4), "KG", [round(x, 4) for x in kg1["kg"]])
    print("chosen", F, {k: round(chosen[k]["value"], 4) for k in ("R_Z95", "R_Z975", "R_Z95_FPC", "R_SIM")},
          "KG planned", [round(x, 4) for x in kg_plan["kg"]], "cpu s", round(out["chosen_cpu_seconds_est"]))
    for k, v in sens.items():
        print("  sens", k, {a: round(b, 4) for a, b in v.items()})
    print("n3  n4  n5  new  R_Z95  R_Z975 R_Z95FPC R_SIM  cpu_s")
    for g in grid:
        if g["n5"] in (20, 170) and g["n3"] in (25, 145):
            print(f"{g['n3']:3d} {g['n4']:3d} {g['n5']:3d} {g['new_units']:4d}  {g['R_Z95']:.4f} {g['R_Z975']:.4f} "
                  f"{g['R_Z95_FPC']:.4f}  {g['R_SIM']:.4f} {g['cpu_seconds_est']:7.0f}")


if __name__ == "__main__":
    main()
