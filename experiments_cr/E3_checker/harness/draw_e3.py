"""E3 sample draw (PROTOCOL.md Section 2).

Within each stratum, the units of the combined 875-unit in-model sample (phase 1 350 + top-up 525) are
sorted by unit_id, shuffled with random.Random("e3-oom-20261124:<stratum>") (stratum string exactly as in
the CSVs) and the first n_h are taken: S1 30, S2 25, S3 20, S4 50, S5 25. The member rule is the unit's
rule of the in-model study (column `key`). Design weight N_h / n_h.

Inputs (read-only):
  mechanical_v2/results/PER_UNIT.csv          phase 1 (ref_declared, v161_exp; no v162_exp column)
  mechanical_v2/results/v162/verdicts_v162.jsonl  stored v1.6.2 verdicts of the 350 phase-1 units
  mechanical_v3/results/PER_UNIT_TOPUP.csv    top-up (ref_declared, v162_exp)
  mechanical_v3/results/v162_topup_verdicts.jsonl  (cross-check of the top-up v162_exp column)
  mechanical_v2/frame/FRAME_UNITS.jsonl, FRAME_RULES.jsonl  (membership and N_h cross-checks)
  corpus/<corpus>/rules.jsonl                 full rule text
Outputs: sample/E3_SAMPLE.csv, sample/DRAW_CHECK.json
"""
import csv
import json
import os
import random
import sys
from collections import Counter, defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
E3 = os.path.dirname(HERE)
PAPER = os.path.abspath(os.path.join(E3, "..", ".."))
EVAL = os.path.join(PAPER, "corpus", "evalset")
CORPUS = os.path.join(PAPER, "corpus")

N_E3 = {"S1_flagged_witnessed": 30, "S2_flagged_unconfirmed": 25, "S3_conditional": 20,
        "S4_not_flagged": 50, "S5_unsupported": 25}
COMBINED_EXPECTED = {"S1_flagged_witnessed": 100, "S2_flagged_unconfirmed": 60, "S3_conditional": 145,
                     "S4_not_flagged": 400, "S5_unsupported": 170}
N_FRAME_EXPECTED = {"S1_flagged_witnessed": 937, "S2_flagged_unconfirmed": 226, "S3_conditional": 145,
                    "S4_not_flagged": 2778, "S5_unsupported": 170}
SEED_FMT = "e3-oom-20261124:{stratum}"

COLUMNS = ["unit_id", "stratum", "N_h", "n_h", "weight", "key", "corpus", "rule_id", "ref_declared",
           "v162_exp", "expr", "phase", "e3_rank"]


def read_csv(path):
    csv.field_size_limit(10 ** 8)
    with open(path, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def read_jsonl(path):
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def load_rules(corpora):
    """rule_id -> rule record for the given corpora (alerting rules only)."""
    out = {}
    for c in corpora:
        with open(os.path.join(CORPUS, c, "rules.jsonl"), encoding="utf-8") as f:
            for line in f:
                r = json.loads(line)
                out[(c, r["rule_id"])] = r
    return out


def main():
    p1 = read_csv(os.path.join(EVAL, "mechanical_v2", "results", "PER_UNIT.csv"))
    tu = read_csv(os.path.join(EVAL, "mechanical_v3", "results", "PER_UNIT_TOPUP.csv"))
    v162_p1 = {r["unit_id"]: r for r in read_jsonl(
        os.path.join(EVAL, "mechanical_v2", "results", "v162", "verdicts_v162.jsonl"))}
    v162_tu = {r["unit_id"]: r for r in read_jsonl(
        os.path.join(EVAL, "mechanical_v3", "results", "v162_topup_verdicts.jsonl"))}
    frame_units = {u["unit_id"]: u for u in read_jsonl(
        os.path.join(EVAL, "mechanical_v2", "frame", "FRAME_UNITS.jsonl"))}
    frame_rules = {r["key"]: r for r in read_jsonl(
        os.path.join(EVAL, "mechanical_v2", "frame", "FRAME_RULES.jsonl"))}

    check = {"inputs": {
        "phase1": "corpus/evalset/mechanical_v2/results/PER_UNIT.csv",
        "phase1_v162": "corpus/evalset/mechanical_v2/results/v162/verdicts_v162.jsonl (exp.level)",
        "topup": "corpus/evalset/mechanical_v3/results/PER_UNIT_TOPUP.csv (column v162_exp)",
        "topup_v162_crosscheck": "corpus/evalset/mechanical_v3/results/v162_topup_verdicts.jsonl (level)",
        "frame": "corpus/evalset/mechanical_v2/frame/FRAME_UNITS.jsonl, FRAME_RULES.jsonl"},
        "problems": []}
    problems = check["problems"]
    check["phase1_has_v162_exp_column"] = "v162_exp" in (p1[0].keys() if p1 else [])

    units = []
    # Phase 1: v1.6.2 declared verdict from the stored v1.6.2 outputs; cross-checked against v1.6.1
    # (mechanical_v3 RESULTS.md: v1.6.2-declared verdicts equal v1.6.1's on all 5,221 frame rules).
    p1_v161_mismatch = []
    for r in p1:
        v = v162_p1.get(r["unit_id"])
        if v is None or v["key"] != r["key"]:
            problems.append(f"phase1 unit {r['unit_id']}: no stored v1.6.2 verdict with the same key")
            lvl = None
        else:
            lvl = v["exp"]["level"]
        if lvl != r["v161_exp"] or lvl != frame_rules.get(r["key"], {}).get("v161_exp"):
            p1_v161_mismatch.append(r["unit_id"])
        units.append({"unit_id": r["unit_id"], "stratum": r["stratum"], "key": r["key"], "N_h": int(r["N_h"]),
                      "ref_declared": r["ref_declared"], "v162_exp": lvl, "phase": "1", "csv_expr": r["expr"]})
    check["phase1_v162_vs_v161_mismatches"] = p1_v161_mismatch
    tu_mismatch = []
    for r in tu:
        v = v162_tu.get(r["unit_id"])
        if v is None or v["key"] != r["key"] or v["level"] != r["v162_exp"]:
            tu_mismatch.append(r["unit_id"])
        units.append({"unit_id": r["unit_id"], "stratum": r["stratum"], "key": r["key"], "N_h": int(r["N_h"]),
                      "ref_declared": r["ref_declared"], "v162_exp": r["v162_exp"], "phase": "T",
                      "csv_expr": r["expr"]})
    check["topup_v162_column_vs_verdict_file_mismatches"] = tu_mismatch

    # Combined-sample checks.
    ids = [u["unit_id"] for u in units]
    keys = [u["key"] for u in units]
    check["combined_units"] = len(units)
    check["combined_unique_unit_ids"] = len(set(ids))
    check["combined_unique_keys"] = len(set(keys))
    by_stratum = defaultdict(list)
    for u in units:
        by_stratum[u["stratum"]].append(u)
        fu = frame_units.get(u["unit_id"])
        if fu is None:
            problems.append(f"{u['unit_id']} not in FRAME_UNITS")
        else:
            if fu["stratum"] != u["stratum"]:
                problems.append(f"{u['unit_id']}: stratum differs from frame")
            if u["key"] not in fu["members"]:
                problems.append(f"{u['unit_id']}: member {u['key']} not in the frame unit")
    frame_N = Counter(u["stratum"] for u in frame_units.values())
    per = {}
    for s in sorted(N_E3):
        lst = by_stratum.get(s, [])
        Ns = {u["N_h"] for u in lst}
        per[s] = {"combined_units": len(lst), "combined_expected": COMBINED_EXPECTED[s],
                  "combined_match": len(lst) == COMBINED_EXPECTED[s],
                  "phase1_units": sum(1 for u in lst if u["phase"] == "1"),
                  "topup_units": sum(1 for u in lst if u["phase"] == "T"),
                  "N_h_in_csv": sorted(Ns), "N_h_frame_units": frame_N.get(s, 0),
                  "N_h_expected": N_FRAME_EXPECTED[s],
                  "N_h_match": Ns == {N_FRAME_EXPECTED[s]} and frame_N.get(s, 0) == N_FRAME_EXPECTED[s],
                  "e3_n_h": N_E3[s]}
        if not per[s]["combined_match"] or not per[s]["N_h_match"]:
            problems.append(f"{s}: combined or N_h mismatch")
    if set(by_stratum) - set(N_E3):
        problems.append(f"unexpected strata {sorted(set(by_stratum) - set(N_E3))}")

    # Full rule text from the corpus.
    rules = load_rules(sorted({k.split("/", 1)[0] for k in keys}))

    rows = []
    for s in sorted(N_E3):
        lst = sorted(by_stratum[s], key=lambda u: u["unit_id"])
        rng = random.Random(SEED_FMT.format(stratum=s))
        rng.shuffle(lst)
        chosen = lst[:N_E3[s]]
        n_h = N_E3[s]
        per[s]["e3_unit_ids"] = [u["unit_id"] for u in chosen]
        per[s]["e3_phase_counts"] = dict(Counter(u["phase"] for u in chosen))
        per[s]["e3_ref_declared_counts"] = dict(Counter(u["ref_declared"] for u in chosen))
        per[s]["e3_v162_counts"] = dict(Counter(u["v162_exp"] for u in chosen))
        for rank, u in enumerate(chosen):
            corpus, rule_id = u["key"].split("/", 1)
            rule = rules.get((corpus, rule_id))
            if rule is None:
                problems.append(f"{u['key']}: rule not found in corpus/{corpus}/rules.jsonl")
                expr = u["csv_expr"]
            else:
                expr = rule["expr"]
                if expr != u["csv_expr"]:
                    per[s].setdefault("csv_expr_differs_from_corpus", []).append(u["unit_id"])
            rows.append({"unit_id": u["unit_id"], "stratum": s, "N_h": u["N_h"], "n_h": n_h,
                         "weight": repr(u["N_h"] / n_h), "key": u["key"], "corpus": corpus, "rule_id": rule_id,
                         "ref_declared": u["ref_declared"], "v162_exp": u["v162_exp"], "expr": expr,
                         "phase": u["phase"], "e3_rank": rank})
    check["per_stratum"] = per
    check["e3_units"] = len(rows)
    check["e3_unique_rule_ids"] = len({r["rule_id"] for r in rows})
    check["seed_format"] = SEED_FMT
    check["ok"] = not problems and not p1_v161_mismatch and not tu_mismatch and len(rows) == 150

    os.makedirs(os.path.join(E3, "sample"), exist_ok=True)
    out_csv = os.path.join(E3, "sample", "E3_SAMPLE.csv")
    with open(out_csv, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=COLUMNS)
        w.writeheader()
        w.writerows(rows)
    with open(os.path.join(E3, "sample", "DRAW_CHECK.json"), "w", encoding="utf-8") as f:
        json.dump(check, f, indent=1)
    print(json.dumps({"ok": check["ok"], "e3_units": len(rows), "problems": problems[:10],
                      "per_stratum": {s: {k: per[s][k] for k in ("combined_units", "combined_match",
                                                                 "N_h_match", "e3_n_h")} for s in per}},
                     indent=1))
    return 0 if check["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
