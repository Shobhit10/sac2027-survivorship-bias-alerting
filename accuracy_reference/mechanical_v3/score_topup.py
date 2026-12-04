"""Scoring of the C1 top-up (PROTOCOL.md §6): v1.6.2 (declared contract) against the declared-contract reference on
the combined sample (locked mechanical_v2 phase 1, 350 units + this top-up).

    python -B score_topup.py              -> results/score_topup.json, results/PER_UNIT_TOPUP.csv,
                                             results/FN_TOPUP.csv, results/v162_topup_verdicts.jsonl,
                                             results/FROZEN_VERIFY_TOPUP.json
    python -B score_topup.py --phase1-only   harness check: no top-up rows; must reproduce mechanical_v2 exactly

Estimators: the LOCKED mechanical_v2 score.py (byte-identical copy, imported; nothing in it is edited): unit-level
design weights N_h / n_h with the final n_h, Korn-Graubard 95 % (primary interval), stratified and repository-
clustered bootstrap (B = 10,000, same seeds), rule level, corpus post-stratification, SA1b, SA3, SA4, SA5, SA8,
supported scope, shares. Zero-count-aware bounds: bounds.py (§5).
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import importlib.util
import json
import os
import sys
from pathlib import Path

import numpy as np

sys.dont_write_bytecode = True
import bounds as BD          # noqa: E402
import score as SC           # noqa: E402  (locked v2 estimators, byte-identical copy)
import stats2 as S2          # noqa: E402
import topup_frame as TF     # noqa: E402

HERE = TF.HERE
RES = HERE / "results"
V162 = TF.ROOT / "checker" / "v162"
MANIFEST_SHA = "125ef7ca25afc53ede2199a086ffc8163d27820318be68d1dad062e550c119de"


def sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def verify_frozen():
    man = V162 / "FROZEN_v1.6.2.txt"
    n, bad = 0, []
    for line in man.read_text(encoding="utf-8").splitlines():
        parts = line.split("  ", 1)
        if len(parts) == 2 and len(parts[0]) == 64:
            n += 1
            p = TF.ROOT / parts[1]
            if not p.exists() or sha(p) != parts[0]:
                bad.append(parts[1])
    return {"manifest_sha256": sha(man), "manifest_sha256_expected": MANIFEST_SHA, "hashes": n, "changed": bad}


def load_alias(alias, path):
    spec = importlib.util.spec_from_file_location(alias, os.path.join(path, "__init__.py"),
                                                  submodule_search_locations=[str(path)])
    mod = importlib.util.module_from_spec(spec)
    sys.modules[alias] = mod
    spec.loader.exec_module(mod)
    return mod


def run_v162(units):
    """Frozen v1.6.2 under contract "exp" on the given units (as checker/v162/release/b2_v162.py calls it)."""
    fv = verify_frozen()
    if fv["changed"] or fv["manifest_sha256"] != MANIFEST_SHA:
        (RES / "FROZEN_VERIFY_TOPUP.json").write_text(json.dumps(fv, indent=1), encoding="utf-8")
        raise SystemExit("frozen v1.6.2 manifest does not verify; not scoring")
    S = load_alias("silencecheck162", V162 / "silencecheck")
    assert S.__version__ == "0.1.6.2", S.__version__
    API = sys.modules["silencecheck162.api"]
    rules, recs = {}, {}
    for c in ("pilot", "pilot_mixins", "github"):
        rules[c] = {r["rule_id"]: r for r in SC.rj(TF.ROOT / "corpus" / c / "rules.jsonl")}
        recs[c] = S.RecordingIndex(SC.rj(TF.ROOT / "corpus" / c / "recording_rules.jsonl"))
    b2 = {}
    for line in open(V162 / "release" / "results" / "b2_v162_rules.jsonl", encoding="utf-8"):
        r = json.loads(line)
        b2[r["key"]] = r
    ver, mism = {}, []
    with open(RES / "v162_topup_verdicts.jsonl", "w", encoding="utf-8") as fh:
        for u in units:
            r = API.classify_rule(rules[u["corpus"]][u["rule_id"]], recs[u["corpus"]], None, contract="exp",
                                  with_assurance=True)
            row = {"key": u["key"], "unit_id": u["unit_id"], "level": r["level"],
                   "pairs": sorted({tuple(x) for x in r["warn_pairs"]}), "assurance": r["assurance"]}
            ver[u["key"]] = row
            fh.write(json.dumps(row, default=list) + "\n")
            s = b2[u["key"]]["V162-DECL"]
            if (row["level"], [list(p) for p in row["pairs"]], row["assurance"]) != \
                    (s["level"], [list(p) for p in s["pairs"]], s["assurance"]):
                mism.append({"key": u["key"], "run": row["level"], "stored": s["level"]})
    fv["topup_verdicts_vs_stored_b2"] = {"compared": len(ver), "mismatches": mism}
    fv["package_version"] = S.__version__
    fv["after_run_changed"] = verify_frozen()["changed"]
    (RES / "FROZEN_VERIFY_TOPUP.json").write_text(json.dumps(fv, indent=1), encoding="utf-8")
    return ver, b2, fv


def stratum_rates(units, lab, warn, tag):
    out = {}
    for h in TF.STRATA:
        us = [u for u in units if u["stratum"] == h]
        if not us:
            continue
        n = len(us)
        x = sum(lab[u["key"]] == "H" for u in us)
        inm = sum(lab[u["key"]] != "OOM" for u in us)
        fn = sum(lab[u["key"]] == "H" and not warn[u["key"]] for u in us)
        out[h] = {"set": tag, "n": n, "H": x, "N": sum(lab[u["key"]] == "N" for u in us),
                  "OOM": n - inm, "unwarned_H": fn,
                  "H_share": x / n, "H_share_cp95": list(S2.cp(x, n)),
                  "H_share_one_sided_upper_95": BD.cp_upper(x, n, 0.95),
                  "H_share_one_sided_upper_97.5": BD.cp_upper(x, n, 0.975),
                  "H_share_in_model": (x / inm) if inm else None,
                  "H_share_in_model_cp95": list(S2.cp(x, inm)) if inm else None}
    return out


def main():
    global RES
    ap = argparse.ArgumentParser()
    ap.add_argument("--phase1-only", action="store_true")
    ap.add_argument("--noboot", action="store_true")
    ap.add_argument("--topup-sample", default=str(HERE / "sample" / "TOPUP.jsonl"))
    ap.add_argument("--topup-ref", default=str(RES / "ref_declared_topup.jsonl"))
    ap.add_argument("--outdir", default=None, help="development only (default results/)")
    a = ap.parse_args()
    if a.outdir:
        RES = Path(a.outdir)
    RES.mkdir(exist_ok=True)
    by_st, frules = TF.frame()
    units1 = SC.rj(TF.V2 / "sample" / "SAMPLE.jsonl")
    units2 = [] if a.phase1_only else SC.rj(a.topup_sample)
    ref1 = {r["rule_id"]: r for r in SC.rj(TF.V2 / "results" / "ref_declared.jsonl")}
    ref2 = {} if a.phase1_only else {r["rule_id"]: r for r in SC.rj(a.topup_ref)}
    if units2:
        missing = [u["rule_id"] for u in units2 if u["rule_id"] not in ref2]
        if missing:
            raise SystemExit(f"top-up reference incomplete: {len(missing)} rules without a row")
    allu = units1 + units2
    keys = [u["key"] for u in allu]
    assert len(set(keys)) == len(keys) and len({u["unit_id"] for u in allu}) == len(allu), "units not disjoint"
    facts = {u["key"]: SC.ref_facts((ref1 if u["phase"] == 1 else ref2)[u["rule_id"]]) for u in allu}
    # systems: stored v1.6.1 declared (union file) for all units; v1.6.2 declared = stored B2 (phase 1, verified
    # 350/350 by mechanical_v2 A7) and a fresh frozen run for the top-up units (checked against the stored B2)
    sysd = SC.systems_for(keys)
    b2 = {}
    for line in open(V162 / "release" / "results" / "b2_v162_rules.jsonl", encoding="utf-8"):
        r = json.loads(line)
        if r["key"] in sysd:
            b2[r["key"]] = r
    fv = None
    if units2:
        ver, _, fv = run_v162(units2)
        if fv["topup_verdicts_vs_stored_b2"]["mismatches"]:
            raise SystemExit("frozen run differs from the stored B2 outputs; stop and report")
    for k in keys:
        lv = b2[k]["V162-DECL"]["level"]
        sysd[k]["v162_exp"] = {"warn": lv == "L3", "abstain": lv == "unsupported", "level": lv}
    for u in allu:
        u["N_units_stratum"] = len(by_st[u["stratum"]])
    SC.SYSTEMS = ("v162_exp", "v161_exp")
    cells_def = [("v162_exp", "declared", "primary (v1.6.2 declared x declared reference)"),
                 ("v161_exp", "declared", "v1.6.1 declared (identical verdicts expected)")]
    truth = np.array([facts[k]["label"] for k in keys])
    designs = {wt: SC.Design(allu, wt, corpus_counts=None) for wt in ("unit", "rule")}
    SC.HERE = TF.V2                      # corpus_counts_rules reads the v2 frame summary and frame.py (read-only)
    cc = SC.corpus_counts_rules()
    SC.HERE = HERE
    designs["corpus"] = SC.Design(allu, "corpus", corpus_counts=cc)
    out = {"phase1_only": a.phase1_only, "n_units": len(allu),
           "n_by_stratum": {h: sum(1 for u in allu if u["stratum"] == h) for h in TF.STRATA},
           "n_topup_by_stratum": {h: sum(1 for u in units2 if u["stratum"] == h) for h in TF.STRATA},
           "frozen_v162": fv, "cells": {}}
    out["labels_by_stratum"] = {h: {l: int(sum(1 for u in allu if u["stratum"] == h and facts[u["key"]]["label"] == l))
                                    for l in ("H", "N", "OOM")} for h in TF.STRATA}
    gh = np.array([u["source_key"] == "github" for u in allu])
    for sysn, ref, kind in cells_def:
        pred = np.array([sysd[k][sysn]["warn"] for k in keys])
        ab = np.array([sysd[k][sysn]["abstain"] for k in keys])
        d = {"kind": kind}
        for scope in ("all_in_model", "system_supported"):
            d[scope] = SC.cell_metrics(designs["unit"], pred, ab, truth, scope, boot=not a.noboot)
        for wt in ("rule", "corpus"):
            d[f"all_in_model|{wt}"] = SC.cell_metrics(designs[wt], pred, ab, truth, "all_in_model", boot=False)
        for sa in ("SA1b", "SA3", "SA4", "SA5"):
            t2 = np.array([SC.transform(facts[k], "declared", sa) for k in keys])
            d[f"all_in_model|{sa}"] = SC.cell_metrics(designs["unit"], pred, ab, t2, "all_in_model", boot=False)
        sub = [u for u, g in zip(allu, gh) if g]
        d["all_in_model|SA8_github_only"] = SC.cell_metrics(SC.Design(sub, "unit"), pred[gh], ab[gh], truth[gh],
                                                            "all_in_model", boot=False)
        out["cells"][f"{sysn}|{ref}"] = d
    sh = SC.shares(designs["unit"], sysd, {"declared": truth}, keys)
    out["shares"] = {k: v for k, v in sh.items() if "v162_exp" in k or k.startswith(("oom_share", "hazard_share"))}
    lab = {k: facts[k]["label"] for k in keys}
    warn = {k: sysd[k]["v162_exp"]["warn"] for k in keys}
    pw = {}
    # zero-count-aware bounds (§5): population warn status from the stored v1.6.2 declared verdicts of every member
    allb2 = {}
    for line in open(V162 / "release" / "results" / "b2_v162_rules.jsonl", encoding="utf-8"):
        r = json.loads(line)
        allb2[r["key"]] = r["V162-DECL"]["level"]
    cells = {}
    for h in TF.STRATA:
        us = [u for u in allu if u["stratum"] == h]
        popw = sum(1 for u in by_st[h] if allb2[TF.member(u)] == "L3")
        mixed = [u["unit_id"] for u in by_st[h] if len({allb2[m] == "L3" for m in u["members"]}) > 1]
        pw[h] = {"warned_units": popw, "units_with_mixed_member_warn_status": mixed}
        cells[h] = {"N": len(by_st[h]), "n": len(us), "tp": sum(lab[u["key"]] == "H" and warn[u["key"]] for u in us),
                    "fn": sum(lab[u["key"]] == "H" and not warn[u["key"]] for u in us),
                    "pop_warned": popw, "pop_unwarned": len(by_st[h]) - popw}
    out["population_warn_status_v162_declared"] = pw
    out["bound_cells"] = cells
    out["zero_count_bounds"] = BD.recall_bounds(cells)
    out["targets"] = {"T1_R_Z95_ge_0.95": out["zero_count_bounds"]["R_Z95"]["value"] >= 0.95,
                      "T2_R_SIM_ge_0.92": out["zero_count_bounds"]["R_SIM"]["value"] >= 0.92}
    out["stratum_rates_combined"] = stratum_rates(allu, lab, warn, "combined")
    out["stratum_rates_topup_only"] = stratum_rates(units2, lab, warn, "top-up") if units2 else {}
    out["stratum_rates_phase1"] = stratum_rates(units1, lab, warn, "phase 1")
    # harness check: phase-1-only numbers must equal the locked v2 outputs
    if a.phase1_only:
        old = json.loads((TF.V2 / "results" / "score.json").read_text(encoding="utf-8"))["phase1"]["cells"]
        o162 = json.loads((TF.V2 / "results" / "v162" / "score_v162.json").read_text(encoding="utf-8"))["phase1"]["cells"]
        chk = {}
        for mine, theirs in (("v161_exp|declared", old["v161_exp|declared"]),
                             ("v162_exp|declared", o162["v162_exp|declared"])):
            A, B = out["cells"][mine], theirs
            ok = True
            for sc in ("all_in_model", "system_supported", "all_in_model|rule", "all_in_model|corpus",
                       "all_in_model|SA1b", "all_in_model|SA3", "all_in_model|SA4", "all_in_model|SA5",
                       "all_in_model|SA8_github_only"):
                for m in ("precision", "recall", "specificity"):
                    x, y = A[sc][m], B[sc][m]
                    same = (x["est"] == y["est"] or abs(x["est"] - y["est"]) < 1e-12) and \
                        all(abs(p - q) < 1e-12 for p, q in zip(x["kg"], y["kg"]))
                    if sc in ("all_in_model", "system_supported") and not a.noboot:
                        same = same and x.get("boot_strat") == y.get("boot_strat") and x.get("boot_repo") == y.get("boot_repo")
                    ok = ok and same
            chk[mine] = ok
        out["harness_check_vs_mechanical_v2"] = chk
        print("harness check vs mechanical_v2:", chk)
    name = "score_phase1_harness.json" if a.phase1_only else "score_topup.json"
    (RES / name).write_text(json.dumps(out, indent=1, default=str), encoding="utf-8")
    if not a.phase1_only:
        exprs = {}
        for c in ("pilot", "pilot_mixins", "github"):
            for r in SC.rj(TF.ROOT / "corpus" / c / "rules.jsonl"):
                exprs.setdefault(f"{c}/{r['rule_id']}", r["expr"])
        with open(RES / "PER_UNIT_TOPUP.csv", "w", encoding="utf-8", newline="") as fh:
            w = csv.writer(fh)
            w.writerow(["unit_id", "phase", "stratum", "rank_in_stratum", "key", "repo_unit", "m_unit", "N_h",
                        "ref_declared", "reason", "worlds", "fired", "first_tierA_world", "wdiff", "v162_exp",
                        "v161_exp", "expr"])
            for u in units2:
                f = facts[u["key"]]
                w.writerow([u["unit_id"], u["phase"], u["stratum"], u["rank_in_stratum"], u["key"], u["repo_unit"],
                            u["m_unit"], u["N_units_stratum"], f["label"],
                            f["oom_reason"] or ("vacuous" if f["vacuous"] else ""), f["worlds"], f["fired"],
                            f["first_tierA_world"], f["wdiff"], sysd[u["key"]]["v162_exp"]["level"],
                            sysd[u["key"]]["v161_exp"]["level"], exprs.get(u["key"], "")[:300].replace("\n", " ")])
        with open(RES / "FN_TOPUP.csv", "w", encoding="utf-8", newline="") as fh:
            w = csv.writer(fh)
            w.writerow(["unit_id", "stratum", "key", "v162_exp_level", "assurance", "first_tierA_world", "hidden",
                        "c3", "wdiff", "witness_key", "m", "expr"])
            for u in allu:
                k = u["key"]
                if lab[k] == "H" and not warn[k]:
                    f = facts[k]
                    w.writerow([u["unit_id"], u["stratum"], k, sysd[k]["v162_exp"]["level"],
                                b2[k]["V162-DECL"]["assurance"], f["first_tierA_world"], f["hidden"], f["c3"],
                                f["wdiff"], json.dumps(f["key"]), f["m"], exprs.get(k, "")[:300].replace("\n", " ")])
    c = out["cells"]["v162_exp|declared"]["all_in_model"]
    cf = c["confusion"]
    print(f"units {len(allu)} {out['n_by_stratum']}")
    print(f"v162_exp x declared: TP {cf['TP'][1]} FP {cf['FP'][1]} FN {cf['FN'][1]} TN {cf['TN'][1]} | "
          f"P {SC.fmt(c['precision'])} R {SC.fmt(c['recall'])}")
    zb = out["zero_count_bounds"]
    print({k: round(zb[k]["value"], 4) for k in ("R_Z95", "R_Z975", "R_Z95_FPC", "R_SIM")}, "targets", out["targets"])
    for h, r in out["stratum_rates_combined"].items():
        print(f"  {h:24s} n {r['n']:3d} H {r['H']:3d} N {r['N']:3d} OOM {r['OOM']:3d} "
              f"H share {r['H_share']:.4f} upper95 {r['H_share_one_sided_upper_95']:.4f}")


if __name__ == "__main__":
    main()
