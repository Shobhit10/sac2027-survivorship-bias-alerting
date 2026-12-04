"""E3 scoring (PROTOCOL.md Section 5), standard library only.

Reads the run output(s) (one JSON line per rule from harness/run_e3.py) and sample/E3_SAMPLE.csv.
- Out-of-model confusion on units with engine label H or N (warns = v162_exp "L3"; "unsupported" = no warning):
  TP warns&H, FP warns&N, FN no-warning&H, TN no-warning&N; V and X (and not-run / harness-error) units are
  excluded and counted per stratum.
- Primary: design-weighted (w = N_h / n_h) precision and recall with Korn-Graubard 95 % intervals as defined in
  mechanical_v2/PROTOCOL.md 6.4 (implemented here from that text): Clopper-Pearson with the effective sample size
  from the stratified Taylor-linearised variance with finite-population correction, truncated at the domain's
  sampled-unit count and set to it when the variance is 0, df-adjusted with df = sampled units - strata.
  Domain estimation: every sampled unit enters the variance (linearised value 0 outside the domain).
- Per stratum: H rate among H+N units with exact Clopper-Pearson 95 % (one-sided upper limit when 0).
- Unweighted counts with Clopper-Pearson (descriptive). Supported-scope recall (S1-S4).
- Q2: in-model ref_declared (H/N/OOM) x engine label, unweighted, with P(engine H | in-model H) and
  P(engine H | in-model N) and Clopper-Pearson intervals.
- Per-mode shares of hazards (M1, M2, M3); disagreement list (FP, FN) with mechanism category left blank.
- D4: strata with V + X above 30 % of their units are flagged "low coverage".
- A2 (AMENDMENTS.md, pre-declared sensitivity, labelled as such): M3 owned resolutions counted as hazards.
- A3: truncated rule-modes (30-min wall-clock cap per rule and mode) counted and listed.

  python score_e3.py --run ..\\runs\\e3_run.jsonl [--run more.jsonl] [--sample ..\\sample\\E3_SAMPLE.csv]
                     [--out-dir ..\\results] [--prefix E3]
  python score_e3.py --selftest
"""
import argparse
import csv
import json
import math
import os
import sys
from collections import Counter, OrderedDict
from statistics import NormalDist

HERE = os.path.dirname(os.path.abspath(__file__))
E3 = os.path.dirname(HERE)
ALPHA = 0.05
SUPPORTED = ("S1", "S2", "S3", "S4")


# =============================================================================================
# Distributions (regularized incomplete beta by Lentz's continued fraction; quantiles by bisection)
def _betacf(a, b, x):
    tiny, eps = 1e-300, 3e-16
    qab, qap, qam = a + b, a + 1.0, a - 1.0
    c, d = 1.0, 1.0 - qab * x / qap
    d = 1.0 / (d if abs(d) > tiny else tiny)
    h = d
    for m in range(1, 10000):
        m2 = 2 * m
        aa = m * (b - m) * x / ((qam + m2) * (a + m2))
        d = 1.0 + aa * d
        d = 1.0 / (d if abs(d) > tiny else tiny)
        c = 1.0 + aa / c
        c = c if abs(c) > tiny else tiny
        h *= d * c
        aa = -(a + m) * (qab + m) * x / ((a + m2) * (qap + m2))
        d = 1.0 + aa * d
        d = 1.0 / (d if abs(d) > tiny else tiny)
        c = 1.0 + aa / c
        c = c if abs(c) > tiny else tiny
        de = d * c
        h *= de
        if abs(de - 1.0) < eps:
            break
    return h


def betainc(a, b, x):
    """Regularized incomplete beta I_x(a, b) for a, b > 0."""
    if x <= 0:
        return 0.0
    if x >= 1:
        return 1.0
    lbt = math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b) + a * math.log(x) + b * math.log1p(-x)
    if x < (a + 1) / (a + b + 2):
        return math.exp(lbt) * _betacf(a, b, x) / a
    return 1.0 - math.exp(lbt) * _betacf(b, a, 1 - x) / b


def _bisect(f, target, lo, hi, iters=200):
    for _ in range(iters):
        mid = (lo + hi) / 2
        if f(mid) < target:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2


def beta_ppf(q, a, b):
    return _bisect(lambda x: betainc(a, b, x), q, 0.0, 1.0)


def t_cdf(t, df):
    x = df / (df + t * t)
    tail = 0.5 * betainc(df / 2, 0.5, x)
    return 1 - tail if t > 0 else tail


def t_ppf(q, df):
    return _bisect(lambda t: t_cdf(t, df), q, -1e3, 1e3)


def cp(x, n, alpha=ALPHA):
    """Two-sided Clopper-Pearson (works for non-integer x, n as used by Korn-Graubard)."""
    if n <= 0:
        return (None, None)
    lo = 0.0 if x <= 0 else beta_ppf(alpha / 2, x, n - x + 1)
    hi = 1.0 if x >= n else beta_ppf(1 - alpha / 2, x + 1, n - x)
    return (lo, hi)


def cp_upper_one_sided(x, n, alpha=ALPHA):
    if n <= 0:
        return None
    return 1.0 if x >= n else beta_ppf(1 - alpha, x + 1, n - x)


# =============================================================================================
def korn_graubard(units, dom, y, alpha=ALPHA):
    """Domain proportion p = sum w*d*y / sum w*d over a stratified SRS with KG interval.
    units: list of dicts with stratum, N_h, n_h, weight; dom/y: callables unit -> 0/1."""
    D = sum(u["weight"] * dom(u) for u in units)
    n_dom = sum(dom(u) for u in units)
    if D == 0 or n_dom == 0:
        return {"p": None, "lo": None, "hi": None, "n_domain": 0}
    p = sum(u["weight"] * dom(u) * y(u) for u in units) / D
    var = 0.0
    strata = {}
    for u in units:
        strata.setdefault(u["stratum"], []).append(u)
    for h, us in strata.items():
        n_h, N_h = us[0]["n_h"], us[0]["N_h"]
        if len(us) != n_h:
            raise ValueError(f"stratum {h}: {len(us)} sampled units but n_h = {n_h}")
        if n_h < 2:
            continue
        z = [dom(u) * (y(u) - p) / D for u in us]
        zbar = sum(z) / n_h
        s2 = sum((zi - zbar) ** 2 for zi in z) / (n_h - 1)
        var += N_h ** 2 * (1 - n_h / N_h) * s2 / n_h
    if var <= 0 or p in (0.0, 1.0):
        n_eff = float(n_dom)
    else:
        n_eff = min(p * (1 - p) / var, float(n_dom))
    df = len(units) - len(strata)
    zq = NormalDist().inv_cdf(1 - alpha / 2)
    n_star = n_eff * (zq / t_ppf(1 - alpha / 2, df)) ** 2 if df > 0 else n_eff
    lo, hi = cp(p * n_star, n_star, alpha)
    return {"p": p, "lo": lo, "hi": hi, "n_domain": n_dom, "se": math.sqrt(var), "n_eff": n_eff,
            "n_star": n_star, "df": df, "weighted_domain_size": D}


# =============================================================================================
def load_runs(paths):
    """rule_id -> last row; a harness-error row (ERR) never replaces a protocol label."""
    rows = {}
    for p in paths:
        with open(p, encoding="utf-8") as f:
            for line in f:
                if not line.strip():
                    continue
                r = json.loads(line)
                old = rows.get(r["rule_id"])
                if old is None or r.get("label") != "ERR" or old.get("label") == "ERR":
                    rows[r["rule_id"]] = r
    return rows


def load_sample(path):
    csv.field_size_limit(10 ** 8)
    with open(path, newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    for r in rows:
        r["N_h"] = int(r["N_h"])
        r["n_h"] = int(r["n_h"])
        r["weight"] = r["N_h"] / r["n_h"]
        r["S"] = r["stratum"].split("_", 1)[0]
        r["warns"] = 1 if r["v162_exp"] == "L3" else 0
    return rows


def fmt_ci(d):
    if d is None or d.get("p") is None:
        return "n/a"
    return f"{d['p']:.3f} [{d['lo']:.3f}, {d['hi']:.3f}]"


def score(sample, runs):
    units = []
    for s in sample:
        r = runs.get(s["rule_id"])
        u = dict(s)
        u["engine"] = r["label"] if r else "not_run"
        u["run"] = r
        u["modes"] = {m: v.get("label") for m, v in (r or {}).get("modes", {}).items()}
        units.append(u)
    scored = lambda u: 1 if u["engine"] in ("H", "N") else 0
    isH = lambda u: 1 if u["engine"] == "H" else 0
    out = OrderedDict()
    conf = Counter()
    wconf = Counter()
    for u in units:
        if scored(u):
            cell = ("TP" if u["warns"] else "FN") if isH(u) else ("FP" if u["warns"] else "TN")
            u["cell"] = cell
            conf[cell] += 1
            wconf[cell] += u["weight"]
        else:
            u["cell"] = None
    out["confusion_unweighted"] = dict(conf)
    out["confusion_weighted"] = {k: round(v, 3) for k, v in wconf.items()}
    prec = korn_graubard(units, lambda u: scored(u) * u["warns"], isH)
    rec = korn_graubard(units, lambda u: scored(u) * isH(u), lambda u: u["warns"])
    spec = korn_graubard(units, lambda u: scored(u) * (1 - isH(u)), lambda u: 1 - u["warns"])
    rec_sup = korn_graubard(units, lambda u: scored(u) * isH(u) * (u["S"] in SUPPORTED), lambda u: u["warns"])
    out["primary"] = {"precision_KG": prec, "recall_KG": rec, "specificity_KG": spec,
                      "supported_scope_recall_S1_S4_KG": rec_sup,
                      "label": "out-of-model: real Prometheus rule engine, independent scenario generator, bounded search"}
    tp, fp, fn, tn = conf["TP"], conf["FP"], conf["FN"], conf["TN"]
    out["unweighted"] = {
        "precision": {"x": tp, "n": tp + fp, "p": tp / (tp + fp) if tp + fp else None, "cp": cp(tp, tp + fp)},
        "recall": {"x": tp, "n": tp + fn, "p": tp / (tp + fn) if tp + fn else None, "cp": cp(tp, tp + fn)},
        "supported_scope_recall": (lambda a, b: {"x": a, "n": a + b, "p": a / (a + b) if a + b else None,
                                                 "cp": cp(a, a + b)})(
            sum(1 for u in units if u["cell"] == "TP" and u["S"] in SUPPORTED),
            sum(1 for u in units if u["cell"] == "FN" and u["S"] in SUPPORTED))}
    # Per stratum.
    per = OrderedDict()
    for h in sorted({u["stratum"] for u in units}):
        us = [u for u in units if u["stratum"] == h]
        c = Counter(u["engine"] for u in us)
        nH, nN = c["H"], c["N"]
        n_hn = nH + nN
        vx = c["V"] + c["X"]
        per[h] = {"N_h": us[0]["N_h"], "n_h": us[0]["n_h"], "weight": us[0]["weight"],
                  "labels": dict(c), "H": nH, "N": nN, "V": c["V"], "X": c["X"],
                  "not_run": c["not_run"], "ERR": c["ERR"],
                  "H_rate_among_HN": nH / n_hn if n_hn else None, "H_rate_cp95": cp(nH, n_hn) if n_hn else None,
                  "H_rate_upper_one_sided95": cp_upper_one_sided(nH, n_hn) if n_hn and nH == 0 else None,
                  "H_share_of_sampled": nH / len(us), "H_share_of_sampled_cp95": cp(nH, len(us)),
                  "V_plus_X_share": vx / len(us), "low_coverage_D4": vx / len(us) > 0.30,
                  "X_reasons": dict(Counter(u["run"].get("reason") for u in us if u["engine"] == "X")),
                  "cells": dict(Counter(u["cell"] for u in us if u["cell"]))}
    out["per_stratum"] = per
    # Q2 cross-table.
    xt = Counter((u["ref_declared"], u["engine"]) for u in units)
    out["q2_crosstab"] = {f"{a}|{b}": n for (a, b), n in sorted(xt.items())}
    q2 = {}
    for ref in ("H", "N"):
        sub = [u for u in units if u["ref_declared"] == ref]
        sub_hn = [u for u in sub if u["engine"] in ("H", "N")]
        x = sum(isH(u) for u in sub_hn)
        q2[f"P(engine H | in-model {ref})"] = {"x": x, "n": len(sub_hn), "p": x / len(sub_hn) if sub_hn else None,
                                               "cp95": cp(x, len(sub_hn)) if sub_hn else None,
                                               "denominator": "engine label H or N"}
        xa = sum(isH(u) for u in sub)
        q2[f"P(engine H | in-model {ref}) all units"] = {"x": xa, "n": len(sub), "p": xa / len(sub) if sub else None,
                                                          "cp95": cp(xa, len(sub)) if sub else None,
                                                          "denominator": "all units with this in-model label"}
    out["q2"] = q2
    # Per-mode shares among engine-H units.
    hs = [u for u in units if u["engine"] == "H"]
    out["per_mode"] = {"H_units": len(hs)}
    for m in ("M1", "M2", "M3"):
        k = sum(1 for u in hs if u["modes"].get(m) == "H")
        only = sum(1 for u in hs if u["modes"].get(m) == "H" and sum(v == "H" for v in u["modes"].values()) == 1)
        out["per_mode"][m] = {"H": k, "share": k / len(hs) if hs else None, "only_this_mode": only,
                              "NA_units": sum(1 for u in units if u["modes"].get(m) == "NA")}
    # Disagreements.
    dis = []
    for u in units:
        if u["cell"] not in ("FP", "FN"):
            continue
        r = u["run"]
        modes = r.get("modes", {})
        d = {"cell": u["cell"], "stratum": u["stratum"], "unit_id": u["unit_id"], "key": u["key"],
             "v162_exp": u["v162_exp"], "ref_declared": u["ref_declared"], "engine": u["engine"],
             "expr": u["expr"], "hazard_modes": ",".join(m for m, v in modes.items() if v.get("label") == "H"),
             "witnesses": ";".join(v["hazard"]["witness"]["dir"] for v in modes.values()
                                   if v.get("hazard") and v["hazard"].get("witness")),
             "valid_scenarios": ";".join(f"{m}:{v.get('valid')}/{v.get('scenarios')}" for m, v in modes.items()),
             "mode_labels": ";".join(f"{m}:{v.get('label')}" for m, v in modes.items()),
             "mechanism_category": ""}
        dis.append(d)
    out["disagreements"] = dis
    out["d4_low_coverage_strata"] = [h for h, v in per.items() if v["low_coverage_D4"]]
    # A3: truncated rule-modes (wall-clock cap per rule and mode), counted and listed.
    trunc = []
    for u in units:
        for m, v in ((u["run"] or {}).get("modes") or {}).items():
            if v.get("truncated"):
                trunc.append({"unit_id": u["unit_id"], "stratum": u["stratum"], "key": u["key"], "mode": m,
                              "mode_label": v.get("label"), "rule_label": u["engine"],
                              "scenarios_tried": v.get("scenarios_tried", v.get("scenarios")),
                              "valid": v.get("valid")})
    out["truncated_rule_modes"] = {"count": len(trunc), "rules": len({t["unit_id"] for t in trunc}),
                                   "by_mode": dict(Counter(t["mode"] for t in trunc)), "list": trunc}
    out["sensitivity_A2_M3_owned_as_hazard"] = sensitivity_m3_owned(units)
    out["units_total"] = len(units)
    out["engine_labels"] = dict(Counter(u["engine"] for u in units))
    return out, units


def sensitivity_m3_owned(units):
    """AMENDMENTS.md A2 (pre-declared sensitivity, not the primary analysis): an M3 owned resolution (a key carrying a
    target-label value only the k partially-lost replicas carry) counts as a hazard. A rule is H under the
    sensitivity if it is H, or if its M3 search recorded at least one owned resolution."""
    def eng(u):
        m3 = ((u["run"] or {}).get("modes") or {}).get("M3") or {}
        if u["engine"] == "N" and (m3.get("owned_resolution_scenarios") or 0) > 0:
            return "H"
        return u["engine"]
    scored = lambda u: 1 if eng(u) in ("H", "N") else 0
    isH = lambda u: 1 if eng(u) == "H" else 0
    conf = Counter()
    for u in units:
        if scored(u):
            conf[("TP" if u["warns"] else "FN") if isH(u) else ("FP" if u["warns"] else "TN")] += 1
    per = {}
    for h in sorted({u["stratum"] for u in units}):
        us = [u for u in units if u["stratum"] == h]
        nH = sum(isH(u) for u in us)
        n_hn = sum(scored(u) for u in us)
        per[h] = {"H": nH, "N": n_hn - nH, "H_rate_among_HN": nH / n_hn if n_hn else None,
                  "H_rate_cp95": cp(nH, n_hn) if n_hn else None,
                  "H_rate_upper_one_sided95": cp_upper_one_sided(nH, n_hn) if n_hn and nH == 0 else None}
    changed = [{"unit_id": u["unit_id"], "stratum": u["stratum"], "key": u["key"], "v162_exp": u["v162_exp"],
                "m3_owned_resolution_scenarios": u["run"]["modes"]["M3"]["owned_resolution_scenarios"],
                "m3_first_owned": u["run"]["modes"]["M3"].get("first_owned")}
               for u in units if eng(u) != u["engine"]]
    return {"label": "SENSITIVITY (AMENDMENTS.md A2): M3 owned resolutions counted as hazards; not the primary analysis",
            "confusion_unweighted": dict(conf),
            "precision_KG": korn_graubard(units, lambda u: scored(u) * u["warns"], isH),
            "recall_KG": korn_graubard(units, lambda u: scored(u) * isH(u), lambda u: u["warns"]),
            "supported_scope_recall_S1_S4_KG": korn_graubard(
                units, lambda u: scored(u) * isH(u) * (u["S"] in SUPPORTED), lambda u: u["warns"]),
            "per_stratum": per, "units_changed_N_to_H": changed}


def write_outputs(res, units, out_dir, prefix):
    os.makedirs(out_dir, exist_ok=True)
    with open(os.path.join(out_dir, f"SCORE_{prefix}.json"), "w", encoding="utf-8") as f:
        json.dump(res, f, indent=1, default=list)
    cols = ["unit_id", "stratum", "N_h", "n_h", "weight", "key", "v162_exp", "warns", "ref_declared", "engine",
            "cell", "M1", "M2", "M3", "reason"]
    with open(os.path.join(out_dir, f"PER_UNIT_{prefix}.csv"), "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=cols)
        w.writeheader()
        for u in units:
            w.writerow({"unit_id": u["unit_id"], "stratum": u["stratum"], "N_h": u["N_h"], "n_h": u["n_h"],
                        "weight": round(u["weight"], 6), "key": u["key"], "v162_exp": u["v162_exp"],
                        "warns": u["warns"], "ref_declared": u["ref_declared"], "engine": u["engine"],
                        "cell": u["cell"] or "", "M1": u["modes"].get("M1", ""), "M2": u["modes"].get("M2", ""),
                        "M3": u["modes"].get("M3", ""), "reason": (u["run"] or {}).get("reason") or ""})
    dcols = ["cell", "stratum", "unit_id", "key", "v162_exp", "ref_declared", "engine", "hazard_modes", "witnesses",
             "valid_scenarios", "mode_labels", "mechanism_category", "expr"]
    with open(os.path.join(out_dir, f"DISAGREEMENTS_{prefix}.csv"), "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=dcols)
        w.writeheader()
        w.writerows(res["disagreements"])
    p = res["primary"]
    md = [f"# {prefix} scoring summary", "",
          f"Label: {p['label']}.", "",
          "| quantity | estimate [Korn-Graubard 95 %] | domain units |", "|---|---|---:|",
          f"| precision | {fmt_ci(p['precision_KG'])} | {p['precision_KG']['n_domain']} |",
          f"| recall | {fmt_ci(p['recall_KG'])} | {p['recall_KG']['n_domain']} |",
          f"| specificity | {fmt_ci(p['specificity_KG'])} | {p['specificity_KG']['n_domain']} |",
          f"| supported-scope recall (S1-S4) | {fmt_ci(p['supported_scope_recall_S1_S4_KG'])} | "
          f"{p['supported_scope_recall_S1_S4_KG']['n_domain']} |", "",
          f"Unweighted confusion: {res['confusion_unweighted']}; engine labels: {res['engine_labels']}.", "",
          "| stratum | n_h | H | N | V | X | not run | H rate among H+N [CP 95 %] | one-sided upper (if 0) | V+X share | D4 |",
          "|---|---:|---:|---:|---:|---:|---:|---|---:|---:|---|"]
    for h, v in res["per_stratum"].items():
        ci = v["H_rate_cp95"]
        rate = f"{v['H_rate_among_HN']:.3f} [{ci[0]:.3f}, {ci[1]:.3f}]" if ci else "n/a"
        up = f"{v['H_rate_upper_one_sided95']:.4f}" if v["H_rate_upper_one_sided95"] is not None else ""
        md.append(f"| {h} | {v['n_h']} | {v['H']} | {v['N']} | {v['V']} | {v['X']} | {v['not_run']} | {rate} | {up} | "
                  f"{v['V_plus_X_share']:.2f} | {'low coverage' if v['low_coverage_D4'] else ''} |")
    md += ["", "Q2 (unweighted): " + json.dumps(res["q2_crosstab"]), "",
           "Per mode: " + json.dumps(res["per_mode"]), "",
           f"Disagreements: {len(res['disagreements'])} (DISAGREEMENTS_{prefix}.csv)", "",
           f"Truncated rule-modes (A3, wall-clock cap): {res['truncated_rule_modes']['count']} in "
           f"{res['truncated_rule_modes']['rules']} rules {res['truncated_rule_modes']['by_mode']} "
           f"(listed in SCORE_{prefix}.json)", ""]
    s = res["sensitivity_A2_M3_owned_as_hazard"]
    md += [f"**{s['label']}**", "",
           "| quantity | estimate [Korn-Graubard 95 %] | domain units |", "|---|---|---:|",
           f"| precision | {fmt_ci(s['precision_KG'])} | {s['precision_KG']['n_domain']} |",
           f"| recall | {fmt_ci(s['recall_KG'])} | {s['recall_KG']['n_domain']} |",
           f"| supported-scope recall (S1-S4) | {fmt_ci(s['supported_scope_recall_S1_S4_KG'])} | "
           f"{s['supported_scope_recall_S1_S4_KG']['n_domain']} |", "",
           f"Sensitivity confusion: {s['confusion_unweighted']}; units N -> H: {len(s['units_changed_N_to_H'])}."]
    with open(os.path.join(out_dir, f"SCORE_{prefix}.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(md) + "\n")
    return md


def selftest():
    """Distribution functions against known values (tolerance 1e-3)."""
    checks = {
        "cp(0,10) upper = 1-0.025^(1/10)": (cp(0, 10)[1], 1 - 0.025 ** 0.1),
        "cp(5,10) lower": (cp(5, 10)[0], 0.18708602),
        "cp(5,10) upper": (cp(5, 10)[1], 0.81291398),
        "cp(98,100) lower": (cp(98, 100)[0], 0.92961),
        "one-sided upper(0,400) = 1-0.05^(1/400)": (cp_upper_one_sided(0, 400), 1 - 0.05 ** (1 / 400)),
        "one-sided upper(0,145) (mechanical_v3: 0.0204)": (cp_upper_one_sided(0, 145), 0.0204),
        "t_ppf(0.975, 10)": (t_ppf(0.975, 10), 2.228139),
        "t_ppf(0.975, 145) (Cornish-Fisher 1.976459)": (t_ppf(0.975, 145), 1.976459),
        "betainc(2,3,0.4)": (betainc(2, 3, 0.4), 0.5248),
    }
    ok = True
    for k, (got, want) in checks.items():
        good = abs(got - want) < 1e-3
        ok &= good
        print(f"{'ok ' if good else 'BAD'} {k}: {got:.6f} (want {want:.6f})")
    return ok


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", action="append", default=[])
    ap.add_argument("--sample", default=os.path.join(E3, "sample", "E3_SAMPLE.csv"))
    ap.add_argument("--out-dir", default=os.path.join(E3, "results"))
    ap.add_argument("--prefix", default="E3")
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args(argv)
    if a.selftest:
        return 0 if selftest() else 1
    if not a.run:
        ap.error("--run is required")
    sample = load_sample(a.sample)
    runs = load_runs(a.run)
    res, units = score(sample, runs)
    md = write_outputs(res, units, a.out_dir, a.prefix)
    print("\n".join(md))
    return 0


if __name__ == "__main__":
    sys.exit(main())
