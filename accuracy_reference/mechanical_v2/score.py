"""Scoring for C1 (PROTOCOL.md §4, §6). Reads the reference rows and the stored system outputs; writes
results/score.json, results/TABLES.md, results/PER_UNIT.csv, results/DISAGREEMENTS.csv.

    python -B score.py                 # phase 1 (plus phase 2 if sample/SAMPLE_PHASE2.jsonl exists: both reported)
    python -B score.py --selftest      # synthetic labels on a synthetic sample (code check; no reference data)
"""
from __future__ import annotations

import argparse
import ast
import csv
import json
import math
import random
import sys
from pathlib import Path

import numpy as np

import stats2 as S2

HERE = Path(__file__).resolve().parent
ROOT = Path(__file__).resolve().parents[2]
RES = HERE / "results"
STRATA = ("S1_flagged_witnessed", "S2_flagged_unconfirmed", "S3_conditional", "S4_not_flagged", "S5_unsupported")
B = 10000
SYSTEMS = ("v161_exp", "v161_def", "v15", "naive", "pint")
CELLS = [  # (system, reference, kind)
    ("v161_exp", "declared", "matched (primary)"), ("v161_def", "original", "matched"), ("v15", "original", "matched"),
    ("v161_exp", "original", "cross (diagnostic)"), ("v161_def", "declared", "cross (diagnostic)"),
    ("v15", "declared", "cross (diagnostic)"),
    ("naive", "declared", "baseline"), ("naive", "original", "baseline"),
    ("pint", "declared", "baseline"), ("pint", "original", "baseline"),
]


def rj(p):
    return [json.loads(x) for x in open(p, encoding="utf-8") if x.strip()]


# ------------------------------------------------------------------------------------------- inputs ---
def systems_for(keys):
    v161 = ROOT / "checker" / "v161" / "deltas" / "results"
    exp = {r["key"]: r for r in rj(v161 / "union_v161_exp.jsonl")}
    dfn = {r["key"]: r for r in rj(v161 / "union_v161_def.jsonl")}
    v15 = {}
    for c in ("pilot", "pilot_mixins", "github"):
        for r in rj(ROOT / "checker" / "results" / f"{c}_checker.jsonl"):
            v15.setdefault(f"{c}/{r['rule_id']}", r)
    base = {}
    for r in rj(ROOT / "baselines" / "raw" / "analysis" / "per_rule.jsonl"):
        base[f"{r['corpus']}/{r['rule_id']}"] = r
    out = {}
    for k in keys:
        b = base[k]
        pint = b.get("pint") or {}
        if isinstance(pint, str):
            pint = ast.literal_eval(pint) if pint not in ("", "None") else {}   # Python-literal string
        nv = b["naive"]
        nv = nv if isinstance(nv, bool) else str(nv) == "True"

        def ck(lv):
            return {"warn": lv == "L3", "abstain": lv == "unsupported", "level": lv}
        out[k] = {"v161_exp": ck(exp[k]["level"]), "v161_def": ck(dfn[k]["level"]), "v15": ck(v15[k]["level"]),
                  "naive": {"warn": nv, "abstain": False, "level": str(nv)},
                  "pint": {"warn": any(x.startswith("promql/aggregate [keep instance]") for x in pint),
                           "abstain": False, "level": ""},
                  "v161_exp_assurance": exp[k].get("assurance")}
    return out


def label_of(row):
    s = row["status"]
    if s == "HAZARD-WITNESSED":
        return "H"
    if s == "NONE-WITHIN-BOUND":
        return "N"
    return "OOM"


def ref_facts(row):
    st = row.get("stats") or {}
    w = row.get("witness") or {}
    f = w.get("facts") or {}
    wdiff = bool(f.get("loss_splits_a_collision")) and f.get("collisions_identical_copies(W-dup)") is False
    return {"label": label_of(row), "status": row["status"], "oom_reason": row.get("oom_reason"),
            "vacuous": row["status"] == "NONE-WITHIN-BOUND" and st.get("fired", 0) == 0,
            "truncated": bool(row.get("truncated")), "first_tierA_world": st.get("first_tierA_world"),
            "hidden": w.get("selector_hidden"), "c3": w.get("c3_admissible"), "wdiff": wdiff,
            "collision_world": bool(f.get("instance_collisions")), "m": w.get("m"), "key": w.get("key"),
            "worlds": st.get("worlds"), "fired": st.get("fired")}


# ------------------------------------------------------------------------------------------ estimation ---
class Design:
    def __init__(self, units, weighting="unit", phase_n=None, corpus_counts=None):
        """units: list of dicts with stratum, N_h, m_u, repo_unit. weighting: unit | rule | corpus."""
        self.units = units
        self.n = {h: sum(1 for u in units if u["stratum"] == h) for h in STRATA}
        self.N = {}
        for u in units:
            self.N[u["stratum"]] = u["N_units_stratum"]
        self.h = np.array([STRATA.index(u["stratum"]) for u in units])
        m = np.array([u["m_unit"] for u in units], float)
        base = np.array([self.N[u["stratum"]] / self.n[u["stratum"]] for u in units])
        if weighting == "unit":
            self.mult, self.w = np.ones(len(units)), base
        else:
            self.mult, self.w = m, base * m
            if weighting == "corpus":
                for hi, h in enumerate(STRATA):
                    sel = self.h == hi
                    if sel.any():
                        self.w[sel] *= corpus_counts[h] / self.w[sel].sum()
                        self.mult[sel] = self.w[sel] * self.n[h] / self.N[h]
        self.repo = [u["repo_unit"] for u in units]

    def ratio(self, x, y):
        """Domain proportion sum w y / sum w x (y implies x); point, linearised variance, n_dom."""
        x, y = np.asarray(x, float), np.asarray(y, float)
        X = (self.w * x).sum()
        if X <= 0:
            return float("nan"), float("nan"), 0
        R = (self.w * y).sum() / X
        z = self.mult * (y - R * x)
        var = 0.0
        for hi, h in enumerate(STRATA):
            sel = self.h == hi
            nh = sel.sum()
            if nh < 2:
                continue
            Nh = self.N[h]
            var += Nh ** 2 * (1 - nh / Nh) * z[sel].var(ddof=1) / nh
        return R, var / X ** 2, int(x.sum())

    def kg(self, x, y):
        R, v, nd = self.ratio(x, y)
        df = len(self.units) - sum(1 for h in STRATA if self.n[h] > 0)
        lo, hi, ne = S2.korn_graubard(R, v, nd, df=df)
        return {"est": R, "se": math.sqrt(v) if v == v else None, "kg": [lo, hi], "n_eff": ne, "n_dom": nd}

    def boot_strat(self, x, y, seed=20261014):
        x, y = np.asarray(x, float), np.asarray(y, float)
        rng = np.random.default_rng(seed)
        num = np.zeros(B)
        den = np.zeros(B)
        for hi, h in enumerate(STRATA):
            idx = np.where(self.h == hi)[0]
            if len(idx) == 0:
                continue
            draw = idx[rng.integers(0, len(idx), size=(B, len(idx)))]
            num += (self.w[draw] * y[draw]).sum(1)
            den += (self.w[draw] * x[draw]).sum(1)
        ok = den > 0
        r = num[ok] / den[ok]
        return [float(np.percentile(r, 2.5)), float(np.percentile(r, 97.5)), int(ok.sum())] if ok.any() else [None, None, 0]

    def boot_cluster(self, x, y, seed=20261015):
        x, y = np.asarray(x, float), np.asarray(y, float)
        reps = sorted(set(self.repo))
        ri = {r: i for i, r in enumerate(reps)}
        cid = np.array([ri[r] for r in self.repo])
        cn = np.bincount(cid, weights=self.w * y, minlength=len(reps))
        cd = np.bincount(cid, weights=self.w * x, minlength=len(reps))
        rng = np.random.default_rng(seed)
        draw = rng.integers(0, len(reps), size=(B, len(reps)))
        num, den = cn[draw].sum(1), cd[draw].sum(1)
        ok = den > 0
        r = num[ok] / den[ok]
        return [float(np.percentile(r, 2.5)), float(np.percentile(r, 97.5)), int(ok.sum()), len(reps)] \
            if ok.any() else [None, None, 0, len(reps)]

    def full(self, x, y, boot=True):
        d = self.kg(x, y)
        if boot:
            d["boot_strat"] = self.boot_strat(x, y)
            d["boot_repo"] = self.boot_cluster(x, y)
        k, n = int(np.sum(np.asarray(y) > 0)), int(np.sum(np.asarray(x) > 0))
        d["unweighted"] = [k, n, list(S2.cp(k, n))]
        return d


def confusion(design, pred, truth, scope):
    """pred, truth: arrays (truth in {H, N, OOM}); scope: boolean array. Weighted and unweighted counts."""
    w = design.w
    H = (truth == "H") & scope
    Nn = (truth == "N") & scope
    out = {}
    for nm, sel in (("TP", H & pred), ("FP", Nn & pred), ("FN", H & ~pred), ("TN", Nn & ~pred)):
        out[nm] = [float(w[sel].sum()), int(sel.sum())]
    return out


def cell_metrics(design, pred, abstain, truth, scope_name, boot=True):
    scope = np.ones(len(truth), bool) if scope_name == "all_in_model" else ~abstain
    inm = (truth != "OOM") & scope
    H = (truth == "H") & scope
    Nn = (truth == "N") & scope
    res = {"confusion": confusion(design, pred, truth, scope)}
    res["precision"] = design.full(pred & inm, pred & H, boot)
    res["recall"] = design.full(H, H & pred, boot)
    res["specificity"] = design.full(Nn, Nn & ~pred, boot)
    c = res["confusion"]
    tp, fp, fn = c["TP"][0], c["FP"][0], c["FN"][0]
    res["f1"] = 2 * tp / (2 * tp + fp + fn) if (2 * tp + fp + fn) else None
    # SA1(c): all N unknown -> precision only bounded
    res["precision_bounds_N_unknown"] = [tp / (tp + fp) if tp + fp else None, 1.0]
    # SA2: OOM bounds
    oom = (truth == "OOM") & scope
    w = design.w
    wo_p, wo_u = float(w[oom & pred].sum()), float(w[oom & ~pred].sum())
    tn = c["TN"][0]
    res["sa2_oom_bounds"] = {
        "precision": [tp / (tp + fp + wo_p) if tp + fp + wo_p else None, (tp + wo_p) / (tp + fp + wo_p) if tp + fp + wo_p else None],
        "recall": [tp / (tp + fn + wo_u) if tp + fn + wo_u else None, (tp + wo_p) / (tp + fn + wo_p) if tp + fn + wo_p else None],
        "oom_warned_w": wo_p, "oom_unwarned_w": wo_u, "TN": tn}
    return res


def shares(design, sysd, truth_by_ref, keys):
    out = {}
    allu = np.ones(len(keys), bool)
    for s in SYSTEMS:
        ab = np.array([sysd[k][s]["abstain"] for k in keys])
        out[f"unsupported_share|{s}"] = design.full(allu, ab)
        wn = np.array([sysd[k][s]["warn"] for k in keys])
        for ref, t in truth_by_ref.items():
            out[f"unresolved_among_warned|{s}|{ref}"] = design.full(wn, wn & (t != "H"))
            out[f"unresolved_N_among_warned|{s}|{ref}"] = design.full(wn, wn & (t == "N"))
            out[f"unresolved_OOM_among_warned|{s}|{ref}"] = design.full(wn, wn & (t == "OOM"))
            out[f"warned_share|{s}"] = design.full(allu, wn)
    for ref, t in truth_by_ref.items():
        out[f"oom_share|{ref}"] = design.full(allu, t == "OOM")
        out[f"hazard_share|{ref}"] = design.full(allu, t == "H")
        out[f"hazard_share_in_model|{ref}"] = design.full(t != "OOM", t == "H")
    return out


# ------------------------------------------------------------------------------------------- main ---
def transform(facts, ref, sa):
    """Label under a sensitivity analysis."""
    lab = facts["label"]
    if sa == "SA1b" and lab == "N" and (facts["vacuous"] or facts["truncated"]):
        return "OOM"
    if sa == "SA3" and ref == "declared":
        if lab == "H" and (facts["first_tierA_world"] is None or facts["first_tierA_world"] >= 2000):
            return "N"
    if sa == "SA4" and lab == "H" and not (facts["hidden"] and facts["c3"]):
        return "OOM"
    if sa == "SA5" and ref == "declared" and lab == "H" and facts["wdiff"]:
        return "OOM"
    return lab


def analyse(units, sysd, facts, corpus_counts, boot=True, tag=""):
    keys = [u["key"] for u in units]
    out = {"n_units": len(units), "n_by_stratum": {h: sum(1 for u in units if u["stratum"] == h) for h in STRATA}}
    designs = {wt: Design(units, wt, corpus_counts=corpus_counts) for wt in ("unit", "rule", "corpus")}
    truth = {ref: np.array([facts[ref][k]["label"] for k in keys]) for ref in ("declared", "original")}
    out["labels_by_stratum"] = {ref: {h: {lab: int(sum(1 for u in units if u["stratum"] == h and facts[ref][u["key"]]["label"] == lab))
                                          for lab in ("H", "N", "OOM")} for h in STRATA} for ref in truth}
    out["cells"] = {}
    for sysn, ref, kind in CELLS:
        pred = np.array([sysd[k][sysn]["warn"] for k in keys])
        ab = np.array([sysd[k][sysn]["abstain"] for k in keys])
        d = {"kind": kind}
        for scope in ("all_in_model", "system_supported"):
            if scope == "system_supported" and sysn in ("naive", "pint"):
                continue
            d[scope] = cell_metrics(designs["unit"], pred, ab, truth[ref], scope, boot)
        for wt in ("rule", "corpus"):
            d[f"all_in_model|{wt}"] = cell_metrics(designs[wt], pred, ab, truth[ref], "all_in_model", boot=False)
        for sa in ("SA1b", "SA3", "SA4", "SA5"):
            if sa in ("SA3", "SA5") and ref != "declared":
                continue
            t2 = np.array([transform(facts[ref][k], ref, sa) for k in keys])
            d[f"all_in_model|{sa}"] = cell_metrics(designs["unit"], pred, ab, t2, "all_in_model", boot=False)
        gh = np.array([u["source_key"] == "github" for u in units])
        if gh.sum() > 10:
            sub = [u for u, g in zip(units, gh) if g]
            dg = Design(sub, "unit")
            d["all_in_model|SA8_github_only"] = cell_metrics(dg, pred[gh], ab[gh], truth[ref][gh], "all_in_model", boot=False)
        out["cells"][f"{sysn}|{ref}"] = d
    out["shares"] = shares(designs["unit"], sysd, truth, keys)
    out["shares_rule_level"] = {k: v for k, v in shares(designs["rule"], sysd, truth, keys).items()
                                if k.startswith(("unsupported_share", "unresolved_among_warned|v161", "oom_share"))}
    return out


def disagreements(units, sysd, facts, exprs):
    rows = []
    for sysn, ref, kind in CELLS:
        if kind.startswith("cross") or kind == "baseline":
            continue
        for u in units:
            k = u["key"]
            lab = facts[ref][k]["label"]
            wn = sysd[k][sysn]["warn"]
            if (wn and lab == "N") or (not wn and lab == "H"):
                rows.append({"cell": f"{sysn}|{ref}", "type": "FP" if wn else "FN", "unit_id": u["unit_id"],
                             "stratum": u["stratum"], "key": k, "system_level": sysd[k][sysn]["level"],
                             "assurance": sysd[k]["v161_exp_assurance"], "ref_label": lab,
                             "vacuous": facts[ref][k]["vacuous"], "fired": facts[ref][k]["fired"],
                             "other_ref_label": facts["original" if ref == "declared" else "declared"][k]["label"],
                             "expr": exprs.get(k, "")[:400]})
    return rows


def corpus_counts_rules():
    fr = json.loads((HERE / "frame" / "FRAME_SUMMARY.json").read_text(encoding="utf-8"))
    allc = fr["corpus_strata_all_8311"]
    key = json.load(open(ROOT / "corpus" / "evalset" / "_SAMPLE_KEY_HIDDEN_from_coders.json", encoding="utf-8"))
    # the 200 original evaluation rules are removed from the corpus counts (stratum from the stored v1.6.1 outputs)
    sys.path.insert(0, str(HERE))
    import frame as F
    fam, exp, _ = F.load()
    wit = F.witnessed_keys()
    ev = {f"{fam_k}" for fam_k, f in fam.items() if f["rule_id"] in {k["rule_id"] for k in key}}
    c = dict(allc)
    for k in ev:
        c[F.stratum(exp[k], k in wit)] -= 1
    return c


def selftest():
    units = rj(HERE / "frame" / "FRAME_UNITS.jsonl")
    rng = random.Random(7)
    alloc = {"S1_flagged_witnessed": 100, "S2_flagged_unconfirmed": 60, "S3_conditional": 25, "S4_not_flagged": 145,
             "S5_unsupported": 20}
    p = {"S1_flagged_witnessed": .9, "S2_flagged_unconfirmed": .5, "S3_conditional": .1, "S4_not_flagged": .02,
         "S5_unsupported": .3}
    Nh = {h: sum(1 for u in units if u["stratum"] == h) for h in STRATA}
    # population truth (synthetic) for every unit; population precision/recall of "warn = S1 or S2"
    truth = {u["unit_id"]: ("H" if rng.random() < p[u["stratum"]] else "N") for u in units}
    warn = {u["unit_id"]: u["stratum"] in ("S1_flagged_witnessed", "S2_flagged_unconfirmed") for u in units}
    tp = sum(1 for u in units if warn[u["unit_id"]] and truth[u["unit_id"]] == "H")
    fp = sum(1 for u in units if warn[u["unit_id"]] and truth[u["unit_id"]] == "N")
    fn = sum(1 for u in units if not warn[u["unit_id"]] and truth[u["unit_id"]] == "H")
    popP, popR = tp / (tp + fp), tp / (tp + fn)
    cover = {"P": 0, "R": 0}
    R = 200
    for rep in range(R):
        r2 = random.Random(1000 + rep)
        samp = []
        for h in STRATA:
            us = [u for u in units if u["stratum"] == h]
            for u in r2.sample(us, alloc[h]):
                samp.append({"stratum": h, "N_units_stratum": Nh[h], "m_unit": u["m"], "repo_unit": u["repo_units"][0],
                             "unit_id": u["unit_id"]})
        d = Design(samp, "unit")
        x = np.array([warn[s["unit_id"]] for s in samp])
        t = np.array([truth[s["unit_id"]] == "H" for s in samp])
        kp = d.kg(x, x & t)
        kr = d.kg(t, t & x)
        cover["P"] += int(kp["kg"][0] <= popP <= kp["kg"][1])
        cover["R"] += int(kr["kg"][0] <= popR <= kr["kg"][1])
    print(f"selftest: population P={popP:.3f} R={popR:.3f}; KG coverage over {R} synthetic samples: "
          f"P {cover['P'] / R:.3f}, R {cover['R'] / R:.3f}; last sample P={kp['est']:.3f} {kp['kg']}, "
          f"R={kr['est']:.3f} {kr['kg']}")


def fmt(d):
    if d is None or d.get("est") is None or d["est"] != d["est"]:
        return "n/a"
    s = f"{d['est']:.3f} [{d['kg'][0]:.3f}, {d['kg'][1]:.3f}]"
    return s


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("--noboot", action="store_true")
    a = ap.parse_args()
    if a.selftest:
        selftest()
        return
    units1 = rj(HERE / "sample" / "SAMPLE.jsonl")
    p2 = HERE / "sample" / "SAMPLE_PHASE2.jsonl"
    units2 = rj(p2) if p2.exists() else []
    facts = {}
    for ref in ("declared", "original"):
        rows = {r["rule_id"]: r for r in rj(RES / f"ref_{ref}.jsonl")}
        facts[ref] = {u["key"]: ref_facts(rows[u["rule_id"]]) for u in units1 + units2}
    allunits = units1 + units2
    sysd = systems_for([u["key"] for u in allunits])
    rules = {}
    for c in ("pilot", "pilot_mixins", "github"):
        for r in rj(ROOT / "corpus" / c / "rules.jsonl"):
            rules.setdefault(f"{c}/{r['rule_id']}", r["expr"])
    cc = corpus_counts_rules()
    out = {"corpus_counts_non_eval": cc, "phase1": analyse(units1, sysd, facts, cc, boot=not a.noboot)}
    if units2:
        n2 = {h: sum(1 for u in units1 + units2 if u["stratum"] == h) for h in STRATA}
        out["phase1+2"] = analyse(units1 + units2, sysd, facts, cc, boot=not a.noboot)
        out["phase1+2"]["n_by_stratum_check"] = n2
    RES.mkdir(exist_ok=True)
    (RES / "score.json").write_text(json.dumps(out, indent=1, default=str), encoding="utf-8")
    with open(RES / "PER_UNIT.csv", "w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["unit_id", "phase", "stratum", "key", "repo_unit", "m_unit", "N_h", "ref_declared",
                    "declared_reason", "ref_original", "original_reason", "v161_exp", "v161_exp_assurance", "v161_def",
                    "v15", "naive", "pint", "decl_first_tierA_world", "decl_wdiff", "decl_collision_world", "expr"])
        for u in allunits:
            k = u["key"]
            fd, fo = facts["declared"][k], facts["original"][k]
            w.writerow([u["unit_id"], u["phase"], u["stratum"], k, u["repo_unit"], u["m_unit"], u["N_units_stratum"],
                        fd["label"], fd["oom_reason"] or ("vacuous" if fd["vacuous"] else ""), fo["label"],
                        fo["oom_reason"] or ("vacuous" if fo["vacuous"] else ""), sysd[k]["v161_exp"]["level"],
                        sysd[k]["v161_exp_assurance"], sysd[k]["v161_def"]["level"], sysd[k]["v15"]["level"],
                        sysd[k]["naive"]["warn"], sysd[k]["pint"]["warn"], fd["first_tierA_world"], fd["wdiff"],
                        fd["collision_world"], rules.get(k, "")[:300]])
    dis = disagreements(allunits, sysd, facts, rules)
    with open(RES / "DISAGREEMENTS.csv", "w", encoding="utf-8", newline="") as fh:
        if dis:
            w = csv.DictWriter(fh, fieldnames=list(dis[0]))
            w.writeheader()
            w.writerows(dis)
    ph = out["phase1"]
    for nm, d in ph["cells"].items():
        a_ = d["all_in_model"]
        c = a_["confusion"]
        print(f"{nm:22s} TP {c['TP'][1]:3d} FP {c['FP'][1]:3d} FN {c['FN'][1]:3d} TN {c['TN'][1]:3d} | "
              f"P {fmt(a_['precision'])} R {fmt(a_['recall'])}")


if __name__ == "__main__":
    main()
