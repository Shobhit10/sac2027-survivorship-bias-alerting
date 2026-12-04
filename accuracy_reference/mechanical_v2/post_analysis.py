"""Post-run descriptive analysis for C1 (written after the runs; reads results, sample and stored outputs only).

    python -B post_analysis.py         -> results/POST_ANALYSIS.json (+ printed summary)

Contents: declared x original reference cross-tab; witness facts per contract (selector-hidden, C3, manifestation,
instance collisions, W-dup/W-diff, first tier-A world); NONE-WITHIN-BOUND facts (vacuous, buildable worlds);
warned x label per stratum for the matched cells; D1/D2 syntactic exposure scan of every sampled rule (rule text and
the recording rules it uses); a supplementary (NOT pre-specified) zero-count bound on recall; v1.5/v1.6.1
unsupported features of the false negatives.
"""
from __future__ import annotations

import csv
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = Path(__file__).resolve().parents[2]
STRATA = ("S1_flagged_witnessed", "S2_flagged_unconfirmed", "S3_conditional", "S4_not_flagged", "S5_unsupported")

sys.path.insert(0, str(HERE))
import stats2 as S2  # noqa: E402


def rj(p):
    return [json.loads(x) for x in open(p, encoding="utf-8") if x.strip()]


def lab(r):
    return {"HAZARD-WITNESSED": "H", "NONE-WITHIN-BOUND": "N"}.get(r["status"], "OOM")


D1_FALLBACK = re.compile(r"\bor\s*(on\s*\(\s*\)\s*)?\(?\s*vector\s*\(", re.I)
D1_BY = re.compile(r"\b(sum|min|max|avg|group|count|stddev|stdvar)\s*(by\s*\(([^)]*)\))?\s*\(", re.I)
D2_WITHOUT = re.compile(r"without\s*\(\s*([^)]*)\)", re.I)
DEF_ID = {"instance", "pod", "node", "kubernetes_node", "nodename", "host", "hostname", "target", "job_instance",
          "pod_name"}


def main():
    sample = rj(HERE / "sample" / "SAMPLE.jsonl")
    ref = {c: {r["rule_id"]: r for r in rj(HERE / "results" / f"ref_{c}.jsonl")} for c in ("declared", "original")}
    per_unit = {r["unit_id"]: r for r in csv.DictReader(open(HERE / "results" / "PER_UNIT.csv", encoding="utf-8"))}
    out = {}

    # 1. reference cross-tab
    ct = Counter((lab(ref["declared"][u["rule_id"]]), lab(ref["original"][u["rule_id"]])) for u in sample)
    out["crosstab_declared_x_original"] = {f"{a}|{b}": n for (a, b), n in sorted(ct.items())}
    out["crosstab_by_stratum"] = {h: {f"{a}|{b}": n for (a, b), n in sorted(Counter(
        (lab(ref["declared"][u["rule_id"]]), lab(ref["original"][u["rule_id"]])) for u in sample
        if u["stratum"] == h).items())} for h in STRATA}

    # 2. witness and N facts per contract
    for c in ("declared", "original"):
        H = [r for r in ref[c].values() if r["status"] == "HAZARD-WITNESSED"]
        Nn = [r for r in ref[c].values() if r["status"] == "NONE-WITHIN-BOUND"]
        f = {"H": len(H), "N": len(Nn)}
        f["m"] = dict(Counter(r["witness"]["m"] for r in H))
        f["c_heuristic"] = dict(Counter(r["witness"].get("c_heuristic") for r in H))
        f["selector_hidden"] = sum(bool(r["witness"]["selector_hidden"]) for r in H)
        f["c3_admissible"] = sum(bool(r["witness"]["c3_admissible"]) for r in H)
        f["not_hidden_or_not_c3"] = [r["rule_id"] for r in H if not (r["witness"]["selector_hidden"]
                                                                       and r["witness"]["c3_admissible"])]
        f["loss_event"] = dict(Counter(r["witness"]["loss"]["event"] for r in H))
        fta = sorted(x for x in (r["stats"].get("first_tierA_world") for r in H) if x is not None)
        f["first_tierA_world"] = {"recorded": len(fta), "max": fta[-1] if fta else None,
                                  "ge_2000": sum(1 for x in fta if x >= 2000), "ge_1000": sum(1 for x in fta if x >= 1000),
                                  "median": fta[len(fta) // 2] if fta else None}
        bw_h = sorted(r["stats"]["worlds"] for r in H)
        f["H_worlds_searched"] = {"median": bw_h[len(bw_h) // 2], "max": bw_h[-1]}
        if c == "declared":
            fa = [r["witness"]["facts"] for r in H]
            f["witness_world_has_instance_collision"] = sum(bool(x.get("instance_collisions")) for x in fa)
            f["key_instance_collides"] = sum(bool(x.get("key_instance_collides")) for x in fa)
            f["loss_splits_a_collision"] = sum(bool(x.get("loss_splits_a_collision")) for x in fa)
            f["W_dup"] = sum(1 for x in fa if x.get("loss_splits_a_collision") and x.get("collisions_identical_copies(W-dup)") is True)
            f["W_diff"] = sum(1 for x in fa if x.get("loss_splits_a_collision") and x.get("collisions_identical_copies(W-dup)") is False)
            jm = Counter()
            for r in H:
                for n in r["witness"]["notes"]:
                    if n.startswith("job_mode="):
                        jm[n.split("=")[1]] += 1
            f["witness_job_mode"] = dict(jm)
            f["W_diff_rules"] = [r["rule_id"] for r, x in zip(H, fa) if x.get("loss_splits_a_collision")
                                 and x.get("collisions_identical_copies(W-dup)") is False]
        bw = sorted(r["stats"]["worlds"] for r in Nn)
        f["N_vacuous"] = sum(1 for r in Nn if r["stats"].get("fired", 0) == 0)
        f["N_truncated"] = sum(1 for r in Nn if r.get("truncated"))
        f["N_buildable_worlds"] = {"min": bw[0], "p10": bw[len(bw) // 10], "median": bw[len(bw) // 2],
                                   "lt_half_bound": sum(1 for x in bw if x < (2000 if c == "declared" else 1000))}
        f["N_with_engine_error_exclusions"] = sum(1 for r in Nn if r["stats"].get("excluded"))
        f["N_tierB_only"] = sum(1 for r in Nn if r["stats"].get("tierB", 0) > 0)
        f["oom_reasons"] = dict(Counter(r.get("oom_reason") for r in ref[c].values() if r["status"] == "OUT-OF-MODEL"))
        f["seconds_total"] = round(sum(r.get("seconds", 0) for r in ref[c].values()), 1)
        out[f"facts_{c}"] = f

    # 3. declared-only hazards (schema effect) and the reverse
    dec_only = [u for u in sample if lab(ref["declared"][u["rule_id"]]) == "H" and lab(ref["original"][u["rule_id"]]) != "H"]
    out["declared_only_H"] = [{"unit_id": u["unit_id"], "stratum": u["stratum"], "key": u["key"],
                               "v161_exp": per_unit[u["unit_id"]]["v161_exp"], "v161_def": per_unit[u["unit_id"]]["v161_def"],
                               "m": ref["declared"][u["rule_id"]]["witness"]["m"],
                               "job_mode": [n for n in ref["declared"][u["rule_id"]]["witness"]["notes"] if n.startswith("job_mode")],
                               "collision": bool(ref["declared"][u["rule_id"]]["witness"]["facts"].get("loss_splits_a_collision")),
                               "wdup": ref["declared"][u["rule_id"]]["witness"]["facts"].get("collisions_identical_copies(W-dup)")}
                              for u in dec_only]
    out["original_only_H"] = [u["key"] for u in sample if lab(ref["original"][u["rule_id"]]) == "H"
                              and lab(ref["declared"][u["rule_id"]]) != "H"]

    # 4. warned x label per stratum (matched cells)
    tab = {}
    for sysn, c in (("v161_exp", "declared"), ("v161_def", "original"), ("v15", "original")):
        t = defaultdict(Counter)
        for u in sample:
            pu = per_unit[u["unit_id"]]
            w = pu[sysn] == "L3"
            t[u["stratum"]][("warn" if w else ("abstain" if pu[sysn] == "unsupported" else "silent")) + "|" +
                            lab(ref[c][u["rule_id"]])] += 1
        tab[f"{sysn}|{c}"] = {h: dict(t[h]) for h in STRATA}
    out["warned_x_label_by_stratum"] = tab

    # 5. D1 / D2 exposure scan (rule text + recording rules used, via the harness's own index)
    sys.path.insert(0, str(ROOT / "corpus" / "evalset" / "mechanical"))
    import common as C  # noqa: E402
    import mechsearch as M  # noqa: E402
    rules = C.rules_by_id()
    idx = C.RecIndex(C.recording_rules())
    scan = []
    for u in sample:
        rid = u["rule_id"]
        text = rules[rid][1]["expr"] if isinstance(rules[rid][1], dict) else str(rules[rid][1])
        recs = []
        try:
            spec = M.RuleSpec(rules[rid][1], idx)
            recs = [ex for _, ex, _ in spec.recs_text]
        except Exception:
            pass
        alltext = "\n".join([text] + recs)
        d1 = bool(D1_FALLBACK.search(alltext))
        wo = [g.strip() for g in D2_WITHOUT.findall(alltext)]
        d2 = [w for w in wo if {x.strip() for x in w.split(",")} & DEF_ID]
        if d1 or d2:
            byl = sorted({m.group(3).strip() for m in D1_BY.finditer(alltext) if m.group(3)})
            pu = per_unit[u["unit_id"]]
            scan.append({"unit_id": u["unit_id"], "stratum": u["stratum"], "key": u["key"], "d1_fallback": d1,
                         "by_lists": byl, "d2_without_identity": d2, "uses_recording_rules": len(recs),
                         "ref_declared": pu["ref_declared"], "ref_original": pu["ref_original"],
                         "v161_exp": pu["v161_exp"], "v161_def": pu["v161_def"], "v15": pu["v15"],
                         "text": alltext[:600]})
    out["d1_d2_scan"] = scan

    # 6. supplementary zero-count bound on recall (NOT pre-specified): S3/S4 hazard rates at their one-sided 97.5 %
    #    Clopper-Pearson upper limits (all unwarned), primary cell
    pu_rows = list(per_unit.values())
    n_h = Counter(r["stratum"] for r in pu_rows)
    N_h = {r["stratum"]: int(r["N_h"]) for r in pu_rows}
    w = {h: N_h[h] / n_h[h] for h in STRATA}
    tp = sum(w[r["stratum"]] for r in pu_rows if r["ref_declared"] == "H" and r["v161_exp"] == "L3")
    fn = sum(w[r["stratum"]] for r in pu_rows if r["ref_declared"] == "H" and r["v161_exp"] != "L3")
    extra = {}
    for h in ("S3_conditional", "S4_not_flagged"):
        k = sum(1 for r in pu_rows if r["stratum"] == h and r["ref_declared"] == "H")
        ub = S2.cp(k, n_h[h])[1]
        extra[h] = {"H": k, "n": n_h[h], "N_h": N_h[h], "cp_upper_97.5": ub, "units_at_upper": ub * N_h[h]}
    out["supplementary_zero_count_recall_bound"] = {
        "weighted_TP": tp, "weighted_FN": fn, "recall_point": tp / (tp + fn), "strata": extra,
        "recall_if_S4_at_upper": tp / (tp + fn + extra["S4_not_flagged"]["units_at_upper"]),
        "recall_if_S3_S4_at_upper": tp / (tp + fn + sum(e["units_at_upper"] for e in extra.values()))}

    # 7. features of the false negatives (stored checker outputs)
    exp = {r["key"]: r for r in rj(ROOT / "checker" / "v161" / "deltas" / "results" / "union_v161_exp.jsonl")}
    fnk = [r["key"] for r in pu_rows if r["ref_declared"] == "H" and r["v161_exp"] != "L3"]
    out["fn_unsupported_features_v161_exp"] = {k: exp[k].get("unsupported_features") for k in fnk}

    (HERE / "results" / "POST_ANALYSIS.json").write_text(json.dumps(out, indent=1, default=str), encoding="utf-8")
    print(json.dumps({k: v for k, v in out.items() if k not in ("d1_d2_scan", "declared_only_H", "warned_x_label_by_stratum")},
                     indent=1, default=str)[:6000])
    print("D1/D2 scan hits:", len(scan))
    for s in scan:
        print(" ", s["unit_id"], s["stratum"][:2], s["key"], "D1" if s["d1_fallback"] else "", s["d2_without_identity"],
              s["by_lists"], s["ref_declared"], s["ref_original"], s["v161_exp"], s["v161_def"], s["v15"])


if __name__ == "__main__":
    main()
