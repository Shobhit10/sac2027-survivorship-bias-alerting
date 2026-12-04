"""ADDITIONAL ANALYSIS (AMENDMENTS A7): score the v1.6.2 RELEASE CANDIDATE on the locked C1 reference.

    python -B score_v162.py            -> results/v162/{FROZEN_VERIFY.json, verdicts_v162.jsonl, score_v162.json,
                                          PER_UNIT_DIFF_v162.csv, DISAGREEMENTS_v162.csv}

1. Verifies every SHA-256 in checker/v162/FROZEN_v1.6.2.txt (and records the manifest's own hash) BEFORE loading.
2. Runs the frozen package (checker/v162/silencecheck, __version__ 0.1.6.2) on the 350 sampled rules under contract
   "exp" (declared) and "def" (original/legacy), exactly as checker/v162/release/b2_v162.py calls it
   (API.classify_rule(rule, RecordingIndex(corpus recording rules), None, contract=..., with_assurance=True)), and
   checks the verdicts against the RC's stored B2 outputs (release/results/b2_v162_rules.jsonl).
3. Scores with the LOCKED score.py estimators unchanged (imported; only its module-level CELLS/SYSTEMS lists are
   extended in memory): same unit weights, Korn-Graubard, stratified and repository-clustered bootstrap (same seeds),
   rule/corpus weighting, SA1b-SA5, SA8, supported scope, shares. The v1.6.1 cells are recomputed alongside as a
   harness check (must equal results/score.json).
4. Per-unit diff v1.6.1 -> v1.6.2 (level, pairs, assurance) per contract, joined with the RC's own attribution
   (release/results/b2_v162_changes.csv: tags, mechanism) and the reference labels.
The reference labels are not touched.
"""
from __future__ import annotations

import csv
import hashlib
import importlib.util
import json
import os
import sys
from pathlib import Path

import numpy as np

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
ROOT = Path(__file__).resolve().parents[2]
V162 = ROOT / "checker" / "v162"
OUT = HERE / "results" / "v162"
sys.path.insert(0, str(HERE))
import score as SC  # noqa: E402  (locked; not edited)


def sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def verify_frozen():
    man = V162 / "FROZEN_v1.6.2.txt"
    n, bad = 0, []
    for line in man.read_text(encoding="utf-8").splitlines():
        parts = line.split("  ", 1)
        if len(parts) == 2 and len(parts[0]) == 64:
            n += 1
            p = ROOT / parts[1]
            if not p.exists() or sha(p) != parts[0]:
                bad.append(parts[1])
    return {"manifest": str(man.relative_to(ROOT)), "manifest_sha256": sha(man), "hashes": n, "changed": bad,
            "first_line": man.read_text(encoding="utf-8").splitlines()[0]}


def load_alias(alias, path):
    spec = importlib.util.spec_from_file_location(alias, os.path.join(path, "__init__.py"),
                                                  submodule_search_locations=[str(path)])
    mod = importlib.util.module_from_spec(spec)
    sys.modules[alias] = mod
    spec.loader.exec_module(mod)
    return mod


def pairset(p):
    return sorted({tuple(x) for x in p})


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    fv = verify_frozen()
    print("frozen manifest:", fv["hashes"], "hashes,", len(fv["changed"]), "changed; manifest sha256", fv["manifest_sha256"])
    if fv["changed"]:
        (OUT / "FROZEN_VERIFY.json").write_text(json.dumps(fv, indent=1), encoding="utf-8")
        raise SystemExit("frozen hashes do not match; not scoring")
    S = load_alias("silencecheck162", V162 / "silencecheck")
    assert S.__version__ == "0.1.6.2", S.__version__
    API = sys.modules["silencecheck162.api"]
    fv["package_version"] = S.__version__

    units = SC.rj(HERE / "sample" / "SAMPLE.jsonl")
    keys = [u["key"] for u in units]
    rules, recs = {}, {}
    for c in ("pilot", "pilot_mixins", "github"):
        rules[c] = {r["rule_id"]: r for r in SC.rj(ROOT / "corpus" / c / "rules.jsonl")}
        recs[c] = S.RecordingIndex(SC.rj(ROOT / "corpus" / c / "recording_rules.jsonl"))
    ver = {}
    with open(OUT / "verdicts_v162.jsonl", "w", encoding="utf-8") as fh:
        for u in units:
            rule = rules[u["corpus"]][u["rule_id"]]
            row = {"key": u["key"], "unit_id": u["unit_id"]}
            for con in ("exp", "def"):
                r = API.classify_rule(rule, recs[u["corpus"]], None, contract=con, with_assurance=True)
                row[con] = {"level": r["level"], "pairs": pairset(r["warn_pairs"]), "assurance": r["assurance"],
                            "conditions": r["conditions"] or [], "unsupported_features": r.get("unsupported_features")}
            ver[u["key"]] = row
            fh.write(json.dumps(row, default=list) + "\n")
    # consistency with the RC's stored B2 outputs (same frozen package)
    b2 = {}
    for line in open(V162 / "release" / "results" / "b2_v162_rules.jsonl", encoding="utf-8"):
        r = json.loads(line)
        if r["key"] in ver:
            b2[r["key"]] = r
    mism = []
    for k, v in ver.items():
        for con, cell in (("exp", "V162-DECL"), ("def", "V162-ORIG")):
            s = b2[k][cell]
            if (v[con]["level"], [list(p) for p in v[con]["pairs"]], v[con]["assurance"]) != \
                    (s["level"], [list(p) for p in s["pairs"]], s["assurance"]):
                mism.append({"key": k, "contract": con, "run": v[con]["level"], "stored": s["level"]})
    fv["sample_verdicts_vs_stored_b2"] = {"compared": 2 * len(ver), "mismatches": mism}
    # stored v1.6.1 (used by the primary scoring) vs the B2 file's v1.6.1 columns (sanity)
    sysd = SC.systems_for(keys)
    m161 = [k for k in keys for s, cell in (("v161_exp", "V161-DECL"), ("v161_def", "V161-ORIG"))
            if sysd[k][s]["level"] != b2[k][cell]["level"]]
    fv["v161_union_vs_b2_v161_levels_mismatch"] = m161
    after = verify_frozen()
    fv["after_run_changed"] = after["changed"]
    (OUT / "FROZEN_VERIFY.json").write_text(json.dumps(fv, indent=1), encoding="utf-8")
    print("run vs stored B2 mismatches:", len(mism), "| v1.6.1 sanity mismatches:", len(m161),
          "| frozen files changed by the run:", len(after["changed"]))

    # systems
    for k in keys:
        for s, con in (("v162_exp", "exp"), ("v162_def", "def")):
            lv = ver[k][con]["level"]
            sysd[k][s] = {"warn": lv == "L3", "abstain": lv == "unsupported", "level": lv}
    SC.SYSTEMS = ("v161_exp", "v161_def", "v162_exp", "v162_def")
    SC.CELLS = [("v161_exp", "declared", "matched (primary, v1.6.1)"), ("v161_def", "original", "matched (v1.6.1)"),
                ("v162_exp", "declared", "additional: v1.6.2 RC matched"),
                ("v162_def", "original", "additional: v1.6.2 RC matched"),
                ("v162_exp", "original", "cross (diagnostic)"), ("v162_def", "declared", "cross (diagnostic)")]
    facts = {}
    for ref in ("declared", "original"):
        rows = {r["rule_id"]: r for r in SC.rj(HERE / "results" / f"ref_{ref}.jsonl")}
        facts[ref] = {u["key"]: SC.ref_facts(rows[u["rule_id"]]) for u in units}
    cc = SC.corpus_counts_rules()
    res = SC.analyse(units, sysd, facts, cc, boot=True)
    rl = SC.shares(SC.Design(units, "rule", corpus_counts=cc), sysd,
                   {r: np.array([facts[r][k]["label"] for k in keys]) for r in ("declared", "original")}, keys)
    res["shares_rule_level_v162"] = {k: v for k, v in rl.items() if "v162" in k and
                                     k.startswith(("unsupported_share", "unresolved_among_warned"))}
    # harness check: v1.6.1 cells must equal the locked primary output
    old = json.loads((HERE / "results" / "score.json").read_text(encoding="utf-8"))["phase1"]["cells"]
    chk = {}
    for c in ("v161_exp|declared", "v161_def|original"):
        a, b = res["cells"][c]["all_in_model"], old[c]["all_in_model"]
        chk[c] = all(abs(a[m]["est"] - b[m]["est"]) < 1e-12 and a[m]["kg"] == b[m]["kg"] and
                     a[m]["boot_repo"] == b[m]["boot_repo"] and a[m]["boot_strat"] == b[m]["boot_strat"]
                     for m in ("precision", "recall", "specificity"))
    res["harness_check_v161_equals_locked_score"] = chk
    (OUT / "score_v162.json").write_text(json.dumps({"frozen": fv, "phase1": res}, indent=1, default=str),
                                         encoding="utf-8")

    # disagreements of the v1.6.2 matched cells
    exprs = {k: rules[k.split("/")[0]][k.split("/")[1]]["expr"] for k in keys}
    dis = [d for d in SC.disagreements(units, sysd, facts, exprs) if d["cell"].startswith("v162")]
    with open(OUT / "DISAGREEMENTS_v162.csv", "w", encoding="utf-8", newline="") as fh:
        if dis:
            w = csv.DictWriter(fh, fieldnames=list(dis[0]))
            w.writeheader()
            w.writerows(dis)

    # per-unit diff v1.6.1 -> v1.6.2: v1.6.1 (level, pairs, assurance) from the RC's B2 file (its V161 columns; the
    # union files used by the primary scoring carry no assurance under "def"; levels and pairs are checked equal)
    chg = {}
    for r in csv.DictReader(open(V162 / "release" / "results" / "b2_v162_changes.csv", encoding="utf-8")):
        chg[(r["key"], r["contract"])] = r
    old161 = {"exp": {}, "def": {}}
    pair_mism = []
    for k in keys:
        for con, cell, s in (("exp", "V161-DECL", "union_v161_exp.jsonl"), ("def", "V161-ORIG", "union_v161_def.jsonl")):
            old161[con][k] = b2[k][cell]
    for con, f in (("exp", "union_v161_exp.jsonl"), ("def", "union_v161_def.jsonl")):
        for r in SC.rj(ROOT / "checker" / "v161" / "deltas" / "results" / f):
            if r["key"] in old161[con] and (r["level"], pairset(r["warn_pairs"])) != \
                    (old161[con][r["key"]]["level"], pairset(old161[con][r["key"]]["pairs"])):
                pair_mism.append({"key": r["key"], "contract": con})
    fv["v161_union_vs_b2_v161_level_pairs_mismatch"] = pair_mism
    (OUT / "FROZEN_VERIFY.json").write_text(json.dumps(fv, indent=1), encoding="utf-8")
    print("v1.6.1 union vs B2 (level, pairs) mismatches:", len(pair_mism))
    diff = []
    for u in units:
        k = u["key"]
        for con, ref in (("exp", "declared"), ("def", "original")):
            o, n = old161[con][k], ver[k][con]
            po, pn = pairset(o["pairs"]), n["pairs"]
            if (o["level"], po, o.get("assurance")) == (n["level"], pn, n["assurance"]):
                continue
            lab = facts[ref][k]["label"]
            wo, wn = o["level"] == "L3", n["level"] == "L3"
            eff = ("no rule-level change" if wo == wn else
                   ("new warning: " + {"H": "FN -> TP", "N": "TN -> FP", "OOM": "OOM (not scored)"}[lab]) if wn else
                   ("warning dropped: " + {"H": "TP -> FN", "N": "FP -> TN", "OOM": "OOM (not scored)"}[lab]))
            c = chg.get((k, con), {})
            diff.append({"unit_id": u["unit_id"], "stratum": u["stratum"], "key": k, "contract": con,
                         "v161_level": o["level"], "v162_level": n["level"], "v161_assurance": o.get("assurance"),
                         "v162_assurance": n["assurance"],
                         "pairs_added": json.dumps([p for p in pn if p not in po]),
                         "pairs_removed": json.dumps([p for p in po if p not in pn]),
                         "rc_tags": c.get("tags", "(not in RC change list)"), "rc_mechanism": c.get("mechanism", ""),
                         "reference": ref, "ref_label": lab, "other_ref_label": facts["original" if ref == "declared"
                                                                                       else "declared"][k]["label"],
                         "scoring_effect": eff, "expr": exprs[k][:300].replace("\n", " ")})
    with open(OUT / "PER_UNIT_DIFF_v162.csv", "w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(diff[0]) if diff else ["unit_id"])
        w.writeheader()
        w.writerows(diff)
    for c, d in res["cells"].items():
        a = d["all_in_model"]
        cf = a["confusion"]
        print(f"{c:22s} TP {cf['TP'][1]:3d} FP {cf['FP'][1]:3d} FN {cf['FN'][1]:3d} TN {cf['TN'][1]:3d} | "
              f"P {SC.fmt(a['precision'])} R {SC.fmt(a['recall'])}")
    print("harness check:", chk)
    print("per-unit changes:", len(diff))
    for d in diff:
        print(" ", d["unit_id"], d["stratum"][:2], d["key"], d["contract"], d["v161_level"], "->", d["v162_level"],
              d["pairs_added"], d["pairs_removed"], d["rc_tags"], "|", d["ref_label"], "|", d["scoring_effect"])


if __name__ == "__main__":
    main()
