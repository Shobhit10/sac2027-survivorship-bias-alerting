"""Strata table for the paper (PROTOCOL.md Section 5, Q3 / review R2.3).

Per stratum: corpus rules (of the 8,311 union rules), frame rules, frame units N_h, in-model sample n_h
(phase 1, top-up, combined), design weight N_h / n_h (combined), in-model H / N / OOM counts (combined),
E3 n_h and weight; and the frame exclusions in order. Every number is computed from the frame and sample
files and cross-checked against the values documented in mechanical_v2/PROTOCOL.md 3.1-3.2 and
mechanical_v3/RESULTS.md Section 2; mismatches are listed in the outputs.

Outputs: results/STRATA_TABLE.csv, results/STRATA_TABLE.md
"""
import csv
import json
import os
import sys
from collections import Counter

HERE = os.path.dirname(os.path.abspath(__file__))
E3 = os.path.dirname(HERE)
PAPER = os.path.abspath(os.path.join(E3, "..", ".."))
EVAL = os.path.join(PAPER, "corpus", "evalset")

STRATA = ["S1_flagged_witnessed", "S2_flagged_unconfirmed", "S3_conditional", "S4_not_flagged",
          "S5_unsupported"]
SHORT = {s: s.split("_", 1)[0] for s in STRATA}

# Values as documented (transcribed from the cited documents, used only for the cross-check).
DOC = {
    "corpus_rules": {"S1_flagged_witnessed": 1802, "S2_flagged_unconfirmed": 440, "S3_conditional": 197,
                     "S4_not_flagged": 5186, "S5_unsupported": 686},          # mechanical_v2 PROTOCOL 3.1
    "frame_rules": {"S1_flagged_witnessed": 1112, "S2_flagged_unconfirmed": 260, "S3_conditional": 158,
                    "S4_not_flagged": 3493, "S5_unsupported": 198},           # mechanical_v2 PROTOCOL 3.1
    "N_h": {"S1_flagged_witnessed": 937, "S2_flagged_unconfirmed": 226, "S3_conditional": 145,
            "S4_not_flagged": 2778, "S5_unsupported": 170},                   # PROTOCOL 3.1; E3 PROTOCOL 2
    "n_phase1": {"S1_flagged_witnessed": 100, "S2_flagged_unconfirmed": 60, "S3_conditional": 25,
                 "S4_not_flagged": 145, "S5_unsupported": 20},                # mechanical_v2 PROTOCOL 3.2
    "n_topup": {"S1_flagged_witnessed": 0, "S2_flagged_unconfirmed": 0, "S3_conditional": 120,
                "S4_not_flagged": 255, "S5_unsupported": 150},                # mechanical_v3 RESULTS 0/2
    "n_combined": {"S1_flagged_witnessed": 100, "S2_flagged_unconfirmed": 60, "S3_conditional": 145,
                   "S4_not_flagged": 400, "S5_unsupported": 170},             # mechanical_v3 RESULTS; E3 PROTOCOL 2
    "inmodel_H": {"S1_flagged_witnessed": 98, "S2_flagged_unconfirmed": 37, "S3_conditional": 0,
                  "S4_not_flagged": 0, "S5_unsupported": 25},                 # mechanical_v3 RESULTS 2 (table)
    "inmodel_N": {"S1_flagged_witnessed": 2, "S2_flagged_unconfirmed": 21, "S3_conditional": 145,
                  "S4_not_flagged": 400, "S5_unsupported": 40},
    "inmodel_OOM": {"S1_flagged_witnessed": 0, "S2_flagged_unconfirmed": 2, "S3_conditional": 0,
                    "S4_not_flagged": 0, "S5_unsupported": 105},
    "e3_n_h": {"S1_flagged_witnessed": 30, "S2_flagged_unconfirmed": 25, "S3_conditional": 20,
               "S4_not_flagged": 50, "S5_unsupported": 25},                   # E3 PROTOCOL 2
}
DOC_EXCL = {"union_rules": 8311, "original_evaluation_rule": 200,
            "repository_of_an_original_evaluation_rule": 2491, "F1_family_of_an_original_evaluation_rule": 399,
            "frame_rules": 5221, "frame_units": 4256, "frame_repo_units": 781}


def read_csv(path):
    csv.field_size_limit(10 ** 8)
    with open(path, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def read_jsonl(path):
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def main():
    summary = json.load(open(os.path.join(EVAL, "mechanical_v2", "frame", "FRAME_SUMMARY.json"), encoding="utf-8"))
    frame_rules = read_jsonl(os.path.join(EVAL, "mechanical_v2", "frame", "FRAME_RULES.jsonl"))
    frame_units = read_jsonl(os.path.join(EVAL, "mechanical_v2", "frame", "FRAME_UNITS.jsonl"))
    p1 = read_csv(os.path.join(EVAL, "mechanical_v2", "results", "PER_UNIT.csv"))
    tu = read_csv(os.path.join(EVAL, "mechanical_v3", "results", "PER_UNIT_TOPUP.csv"))
    e3_path = os.path.join(E3, "sample", "E3_SAMPLE.csv")
    e3 = read_csv(e3_path) if os.path.exists(e3_path) else []

    fr = Counter(r["stratum"] for r in frame_rules)
    fu = Counter(u["stratum"] for u in frame_units)
    n1 = Counter(r["stratum"] for r in p1)
    nt = Counter(r["stratum"] for r in tu)
    ref = Counter((r["stratum"], r["ref_declared"]) for r in p1 + tu)
    ne3 = Counter(r["stratum"] for r in e3)

    mism = []
    rows = []
    for s in STRATA:
        comb = n1[s] + nt[s]
        row = {"stratum": s,
               "corpus_rules": summary["corpus_strata_all_8311"][s],
               "frame_rules": fr[s],
               "frame_units_N_h": fu[s],
               "n_phase1": n1[s], "n_topup": nt[s], "n_combined": comb,
               "weight_combined": round(fu[s] / comb, 4) if comb else None,
               "inmodel_H": ref[(s, "H")], "inmodel_N": ref[(s, "N")], "inmodel_OOM": ref[(s, "OOM")],
               "e3_n_h": ne3[s],
               "e3_weight": round(fu[s] / ne3[s], 4) if ne3[s] else None}
        rows.append(row)
        # Cross-checks: computed vs frame summary vs documented values.
        if summary["strata"][s]["rules"] != fr[s]:
            mism.append(f"{s}: frame rules FRAME_RULES {fr[s]} vs FRAME_SUMMARY {summary['strata'][s]['rules']}")
        if summary["strata"][s]["units"] != fu[s]:
            mism.append(f"{s}: frame units FRAME_UNITS {fu[s]} vs FRAME_SUMMARY {summary['strata'][s]['units']}")
        for k, col in [("corpus_rules", "corpus_rules"), ("frame_rules", "frame_rules"), ("N_h", "frame_units_N_h"),
                       ("n_phase1", "n_phase1"), ("n_topup", "n_topup"), ("n_combined", "n_combined"),
                       ("inmodel_H", "inmodel_H"), ("inmodel_N", "inmodel_N"), ("inmodel_OOM", "inmodel_OOM"),
                       ("e3_n_h", "e3_n_h")]:
            if DOC[k][s] != row[col]:
                mism.append(f"{s}: {col} computed {row[col]} vs documented {DOC[k][s]}")
    tot = {k: sum(r[k] for r in rows) for k in ("corpus_rules", "frame_rules", "frame_units_N_h", "n_phase1",
                                               "n_topup", "n_combined", "inmodel_H", "inmodel_N", "inmodel_OOM",
                                               "e3_n_h")}
    tot["stratum"] = "total"
    tot["weight_combined"] = None
    tot["e3_weight"] = None

    ex = summary["excluded"]
    union = summary["union_rules"]
    steps = [("union rules (lineage-deduplicated)", union, None),
             ("(a) original evaluation rules", None, ex["original_evaluation_rule"]),
             ("(b) repository-disjointness", None, ex["repository_of_an_original_evaluation_rule"]),
             ("(c) F1 family-disjointness", None, ex["F1_family_of_an_original_evaluation_rule"])]
    remaining = union
    excl_rows = [{"step": steps[0][0], "removed": "", "remaining_rules": union}]
    for name, _, removed in steps[1:]:
        remaining -= removed
        excl_rows.append({"step": name, "removed": removed, "remaining_rules": remaining})
    if remaining != summary["frame_rules"]:
        mism.append(f"exclusion arithmetic {remaining} != frame_rules {summary['frame_rules']}")
    if len(frame_rules) != summary["frame_rules"] or len(frame_units) != summary["frame_units"]:
        mism.append("frame file sizes differ from FRAME_SUMMARY")
    for k, v in DOC_EXCL.items():
        got = summary.get(k, ex.get(k))
        if got != v:
            mism.append(f"exclusions: {k} FRAME_SUMMARY {got} vs documented {v}")
    if tot["corpus_rules"] != union:
        mism.append(f"corpus rules per stratum sum {tot['corpus_rules']} != union {union}")

    out_dir = os.path.join(E3, "results")
    os.makedirs(out_dir, exist_ok=True)
    cols = ["stratum", "corpus_rules", "frame_rules", "frame_units_N_h", "n_phase1", "n_topup", "n_combined",
            "weight_combined", "inmodel_H", "inmodel_N", "inmodel_OOM", "e3_n_h", "e3_weight"]
    with open(os.path.join(out_dir, "STRATA_TABLE.csv"), "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=cols)
        w.writeheader()
        for r in rows + [tot]:
            w.writerow({c: ("" if r.get(c) is None else r[c]) for c in cols})
        f.write("\n")
        w2 = csv.DictWriter(f, fieldnames=["step", "removed", "remaining_rules"])
        w2.writeheader()
        w2.writerows(excl_rows)
        f.write(f"frame,,{summary['frame_rules']} rules; {summary['frame_units']} units; "
                f"{summary['frame_repo_units']} repository units\n")

    def fmt(v):
        if v is None or v == "":
            return ""
        if isinstance(v, float):
            return f"{v:.2f}"
        return f"{v:,}" if isinstance(v, int) else str(v)

    md = ["# E3 strata table (Q3)", "",
          "Computed by `analysis/strata_table.py` from `mechanical_v2/frame/{FRAME_SUMMARY.json, FRAME_RULES.jsonl,",
          "FRAME_UNITS.jsonl}`, `mechanical_v2/results/PER_UNIT.csv` (phase 1), `mechanical_v3/results/PER_UNIT_TOPUP.csv`",
          "(top-up) and `sample/E3_SAMPLE.csv`. Corpus rules: stratum counts over the 8,311 union rules",
          "(`FRAME_SUMMARY.json` `corpus_strata_all_8311`). Weights are N_h / n_h (unit level). In-model labels are",
          "`ref_declared` of the combined sample (declared-contract reference).", "",
          "| stratum | corpus rules | frame rules | frame units N_h | n_h phase 1 | n_h top-up | n_h combined | "
          "weight N_h/n_h | in-model H | in-model N | in-model OOM | E3 n_h | E3 weight |",
          "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|"]
    for r in rows + [tot]:
        md.append("| " + " | ".join([SHORT.get(r["stratum"], "") + (" " + r["stratum"].split("_", 1)[1].replace("_", " ")
                                                                      if r["stratum"] in SHORT else "total")]
                                    + [fmt(r[c]) for c in cols[1:]]) + " |")
    md += ["", "Frame exclusions (in order; mechanical_v2 PROTOCOL Section 2):", "",
           "| step | removed | remaining rules |", "|---|---:|---:|"]
    for e in excl_rows:
        md.append(f"| {e['step']} | {fmt(e['removed'])} | {fmt(e['remaining_rules'])} |")
    md += [f"| **frame** | | **{summary['frame_rules']:,} rules, {summary['frame_units']:,} sampling units, "
           f"{summary['frame_repo_units']} repository units** |", "",
           "## Cross-check against the documented values", ""]
    md += [f"- MISMATCH: {m}" for m in mism] if mism else [
        "All numbers equal mechanical_v2 PROTOCOL.md 3.1/3.2, mechanical_v3 RESULTS.md Section 2 and",
        "FRAME_SUMMARY.json; the exclusion arithmetic 8,311 - 200 - 2,491 - 399 = 5,221 holds."]
    with open(os.path.join(out_dir, "STRATA_TABLE.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(md) + "\n")
    print("\n".join(md))
    return 0 if not mism else 1


if __name__ == "__main__":
    sys.exit(main())
