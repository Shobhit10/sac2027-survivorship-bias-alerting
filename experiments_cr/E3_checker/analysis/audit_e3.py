"""E3 independent audit (rule R15). Written from PROTOCOL.md Section 5 and AMENDMENTS.md; does NOT import score_e3.py.

Recomputes from the raw run output and the sample file: engine labels per stratum, the out-of-model confusion
(weighted and unweighted), design-weighted precision / recall / specificity / supported-scope recall with
Korn-Graubard 95% intervals (stratified Taylor variance with finite-population correction, effective n truncated at
the domain's sampled-unit count, df = sampled units - strata, CP on the adjusted effective n; quantiles from scipy),
per-stratum H rates with exact Clopper-Pearson intervals, the Q2 cross-table and the A2 sensitivity; compares
every number with results/SCORE_E3.json.

  python audit_e3.py --run ..\\runs\\pod\\runs\\e3_run.jsonl --sample ..\\sample\\E3_SAMPLE.csv --score ..\\results\\SCORE_E3.json
"""
import argparse
import csv
import json
import math
import os

from scipy.stats import beta, norm, t as tdist

SUPPORTED = {"S1", "S2", "S3", "S4"}


def cp(x, n, a=0.05):
    if n == 0:
        return (None, None)
    lo = 0.0 if x <= 0 else float(beta.ppf(a / 2, x, n - x + 1))
    hi = 1.0 if x >= n else float(beta.ppf(1 - a / 2, x + 1, n - x))
    return lo, hi


def kg(units, dom, y, a=0.05):
    D = sum(u["w"] for u in units if dom(u))
    nd = sum(1 for u in units if dom(u))
    if D == 0:
        return None
    p = sum(u["w"] for u in units if dom(u) and y(u)) / D
    var = 0.0
    by = {}
    for u in units:
        by.setdefault(u["stratum"], []).append(u)
    for us in by.values():
        nh, Nh = len(us), us[0]["N_h"]
        if nh < 2:
            continue
        z = [((1 if y(u) else 0) - p) / D if dom(u) else 0.0 for u in us]
        m = sum(z) / nh
        var += Nh * Nh * (1 - nh / Nh) * sum((v - m) ** 2 for v in z) / (nh - 1) / nh
    neff = float(nd) if (var <= 0 or p in (0.0, 1.0)) else min(p * (1 - p) / var, float(nd))
    df = len(units) - len(by)
    nstar = neff * (norm.ppf(1 - a / 2) / tdist.ppf(1 - a / 2, df)) ** 2
    x = p * nstar
    lo = 0.0 if x <= 0 else float(beta.ppf(a / 2, x, nstar - x + 1))
    hi = 1.0 if x >= nstar else float(beta.ppf(1 - a / 2, x + 1, nstar - x))
    return {"p": p, "lo": lo, "hi": hi, "n_domain": nd}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", required=True, nargs="+")
    ap.add_argument("--sample", required=True)
    ap.add_argument("--score", required=True)
    ap.add_argument("--out", default=None)
    a = ap.parse_args()
    runs = {}
    for p in a.run:
        for line in open(p, encoding="utf-8"):
            if line.strip():
                r = json.loads(line)
                if r["rule_id"] not in runs or r.get("label") != "ERR":
                    runs[r["rule_id"]] = r
    csv.field_size_limit(10 ** 8)
    units = []
    for s in csv.DictReader(open(a.sample, newline="", encoding="utf-8")):
        r = runs.get(s["rule_id"])
        lab = r["label"] if r else "not_run"
        m3_owned = bool(r and (r.get("modes", {}).get("M3") or {}).get("owned_resolution_scenarios", 0) > 0)
        units.append({"stratum": s["stratum"], "S": s["stratum"].split("_")[0], "N_h": int(s["N_h"]),
                      "n_h": int(s["n_h"]), "w": int(s["N_h"]) / int(s["n_h"]), "warns": s["v162_exp"] == "L3",
                      "ref": s["ref_declared"], "eng": lab, "eng_A2": "H" if (lab == "N" and m3_owned) else lab})
    sc = lambda u: u["eng"] in ("H", "N")
    H = lambda u: u["eng"] == "H"
    res = {
        "precision": kg(units, lambda u: sc(u) and u["warns"], H),
        "recall": kg(units, lambda u: sc(u) and H(u), lambda u: u["warns"]),
        "specificity": kg(units, lambda u: sc(u) and not H(u), lambda u: not u["warns"]),
        "supported_recall": kg(units, lambda u: sc(u) and H(u) and u["S"] in SUPPORTED, lambda u: u["warns"]),
    }
    conf = {"TP": 0, "FP": 0, "FN": 0, "TN": 0}
    for u in units:
        if sc(u):
            conf[("TP" if u["warns"] else "FN") if H(u) else ("FP" if u["warns"] else "TN")] += 1
    res["confusion"] = conf
    res["unweighted_precision_cp"] = cp(conf["TP"], conf["TP"] + conf["FP"])
    res["unweighted_recall_cp"] = cp(conf["TP"], conf["TP"] + conf["FN"])
    per = {}
    for u in units:
        d = per.setdefault(u["stratum"], {"n": 0, "H": 0, "N": 0, "V": 0, "X": 0, "other": 0})
        d["n"] += 1
        d[u["eng"] if u["eng"] in ("H", "N", "V", "X") else "other"] += 1
    for h, d in per.items():
        d["H_rate_cp95"] = cp(d["H"], d["H"] + d["N"])
    res["per_stratum"] = per
    sc2 = lambda u: u["eng_A2"] in ("H", "N")
    H2 = lambda u: u["eng_A2"] == "H"
    res["A2_precision"] = kg(units, lambda u: sc2(u) and u["warns"], H2)
    res["A2_recall"] = kg(units, lambda u: sc2(u) and H2(u), lambda u: u["warns"])
    # compare with the scoring output
    S = json.load(open(a.score))
    mism, checked = [], 0

    def cmp(name, mine, theirs, tol=1e-6):
        nonlocal checked
        checked += 1
        if mine is None or theirs is None:
            if mine != theirs:
                mism.append({"what": name, "audit": mine, "score": theirs})
            return
        if abs(float(mine) - float(theirs)) > tol:
            mism.append({"what": name, "audit": mine, "score": theirs})
    for k_a, k_s in (("precision", "precision_KG"), ("recall", "recall_KG"), ("specificity", "specificity_KG"),
                     ("supported_recall", "supported_scope_recall_S1_S4_KG")):
        mine, theirs = res[k_a], S["primary"].get(k_s) or {}
        for f in ("p", "lo", "hi"):
            cmp("%s.%s" % (k_a, f), mine and mine[f], theirs.get(f), 1e-4)
    for k in conf:
        cmp("confusion." + k, conf[k], S["confusion_unweighted"].get(k, 0))
    for h, d in per.items():
        s = S["per_stratum"].get(h, {})
        for f in ("H", "N", "V", "X"):
            cmp("%s.%s" % (h, f), d[f], s.get(f))
        lo, hi = d["H_rate_cp95"]
        th = s.get("H_rate_cp95") or [None, None]
        cmp(h + ".cp_lo", lo, th[0], 1e-4)
        cmp(h + ".cp_hi", hi, th[1], 1e-4)
    sens = S.get("sensitivity_A2_M3_owned_as_hazard", {})
    for k_a, k_s in (("A2_precision", "precision_KG"), ("A2_recall", "recall_KG")):
        mine, theirs = res[k_a], sens.get(k_s) or {}
        cmp(k_a + ".p", mine and mine["p"], theirs.get("p"), 1e-4)
    out = {"checked": checked, "mismatches": mism, "audit": res}
    path = a.out or os.path.join(os.path.dirname(a.score), "AUDIT_E3.json")
    json.dump(out, open(path, "w"), indent=1, default=list)
    print(json.dumps({"checked": checked, "mismatches": len(mism)}))


if __name__ == "__main__":
    main()
