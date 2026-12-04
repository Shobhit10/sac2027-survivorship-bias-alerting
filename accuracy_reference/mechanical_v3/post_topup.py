"""Descriptive post-run facts of the top-up reference (not pre-specified in detail; reads results only).

    python -B post_topup.py     -> results/POST_TOPUP.json
"""
from __future__ import annotations

import json
import statistics
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent


def rj(p):
    return [json.loads(x) for x in open(p, encoding="utf-8") if x.strip()]


def main():
    sample = {u["rule_id"]: u for u in rj(HERE / "sample" / "TOPUP.jsonl")}
    rows = rj(HERE / "results" / "ref_declared_topup.jsonl")
    out = {"by_stratum": {}}
    for h in ("S3_conditional", "S4_not_flagged", "S5_unsupported"):
        rs = [r for r in rows if sample[r["rule_id"]]["stratum"] == h]
        N = [r for r in rs if r["status"] == "NONE-WITHIN-BOUND"]
        H = [r for r in rs if r["status"] == "HAZARD-WITNESSED"]
        d = {"units": len(rs), "status": dict(Counter(r["status"] for r in rs)),
             "oom_reasons": dict(Counter(r.get("oom_reason") for r in rs if r["status"] == "OUT-OF-MODEL")),
             "N_vacuous": sum((r.get("stats") or {}).get("fired", 0) == 0 for r in N),
             "N_truncated": sum(bool(r.get("truncated")) for r in N),
             "N_worlds_min_median": [min((r["stats"]["worlds"] for r in N), default=None),
                                     statistics.median([r["stats"]["worlds"] for r in N]) if N else None],
             "N_tierB_worlds_total": sum((r.get("stats") or {}).get("tierB", 0) for r in N),
             "N_rules_with_tierB": sum((r.get("stats") or {}).get("tierB", 0) > 0 for r in N),
             "N_rules_with_L1_fallback": sum((r.get("stats") or {}).get("L1_fallback", 0) > 0 for r in N),
             "seconds_total": round(sum(r.get("seconds", 0) for r in rs), 1),
             "seconds_max": max((r.get("seconds", 0) for r in rs), default=0),
             "witnesses": []}
        for r in H:
            w = r["witness"]
            f = w.get("facts") or {}
            d["witnesses"].append({
                "rule_id": r["rule_id"], "unit_id": r["unit_id"], "first_tierA_world": r["stats"].get("first_tierA_world"),
                "hidden": w.get("selector_hidden"), "c3": w.get("c3_admissible"), "m": w.get("m"),
                "key": w.get("key"), "loss_event": (w.get("loss") or {}).get("event"),
                "job_mode": next((n.split("=", 1)[1] for n in w.get("notes", []) if n.startswith("job_mode=")), None),
                "instance_collision_in_world": bool(f.get("instance_collisions")),
                "loss_splits_a_collision": f.get("loss_splits_a_collision"),
                "W_dup": f.get("collisions_identical_copies(W-dup)")})
        out["by_stratum"][h] = d
    # unsupported features of every false negative (all are v1.6.2 abstentions; stored v1.6.1-declared outputs carry
    # the feature list, and v1.6.2-declared verdicts are identical on every frame rule)
    import csv
    root = HERE.parents[2]
    fn = list(csv.DictReader(open(HERE / "results" / "FN_TOPUP.csv", encoding="utf-8")))
    keys = {r["key"] for r in fn}
    feats = {}
    for x in open(root / "checker" / "v161" / "deltas" / "results" / "union_v161_exp.jsonl", encoding="utf-8"):
        r = json.loads(x)
        if r["key"] in keys:
            feats[r["key"]] = r.get("unsupported_features")
    out["false_negatives"] = {"n": len(fn), "levels": dict(Counter(r["v162_exp_level"] for r in fn)),
                              "strata": dict(Counter(r["stratum"] for r in fn)),
                              "unsupported_features": dict(Counter(";".join(feats.get(r["key"]) or []) for r in fn)),
                              "per_unit": {r["key"]: feats.get(r["key"]) for r in fn}}
    (HERE / "results" / "POST_TOPUP.json").write_text(json.dumps(out, indent=1, default=str), encoding="utf-8")
    for h, d in out["by_stratum"].items():
        print(h, d["units"], d["status"], "vacuous", d["N_vacuous"], "trunc", d["N_truncated"],
              "N worlds", d["N_worlds_min_median"], "tierB rules", d["N_rules_with_tierB"], "s", d["seconds_total"])


if __name__ == "__main__":
    main()
