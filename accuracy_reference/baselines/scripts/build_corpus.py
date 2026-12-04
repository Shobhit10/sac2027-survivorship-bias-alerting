"""Build the linter input corpus: all 8,311 distinct (lineage-deduplicated) alerting rules of the union.

    python scripts\\build_corpus.py

Inputs (read-only):
  corpus/github/combined_union.jsonl   union membership (kept_in_union; first occurrence wins)
  corpus/<c>/rules.jsonl               rule text (expr, for, keep_firing_for, labels, annotations, group interval)
  corpus/<c>/recording_rules.jsonl     recording rules the alert depends on (scope same_file / same_dir)
  checker/results/<c>_checker.jsonl    checker v1.5 classification (byte-identical to results/v14f; v14f->v15: 0 changes)
  checker/results/v14/<c>_checker.jsonl v1.4 (convergence) classification (the 1,710-L3 snapshot)
  checker/results/<c>_witness.jsonl    promtool witness outcomes

Outputs:
  raw/corpus/union_rules.jsonl         one row per union rule with the checker labels
  raw/rulefiles/<corpus>/<rule_id>.yml one Prometheus rule file per rule: group `<rule_id>` holding the recording
                                       rules the alert depends on (if any, in source order) and then the alert
  raw/corpus/rulefiles.sha256          SHA-256 of every generated rule file
"""
from __future__ import annotations

import collections
import hashlib
import json
import posixpath
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
BASE = HERE.parent
ROOT = BASE.parent
CORPUS = ROOT / "corpus"
RESULTS = ROOT / "checker" / "results"
OUT = BASE / "raw"
CORPORA = ("pilot", "pilot_mixins", "github")


def read_jsonl(p):
    return [json.loads(x) for x in open(p, encoding="utf-8") if x.strip()]


class _Dumper(yaml.SafeDumper):
    pass


def _str_rep(dumper, data):
    if "\n" in data:
        return dumper.represent_scalar("tag:yaml.org,2002:str", data, style="|")
    return dumper.represent_scalar("tag:yaml.org,2002:str", data)


_Dumper.add_representer(str, _str_rep)


def safe_dump(doc):
    text = yaml.dump(doc, Dumper=_Dumper, sort_keys=False, allow_unicode=True, width=10_000)
    # round-trip guard: the literal style must reproduce the exact strings
    if yaml.safe_load(text) != doc:
        text = yaml.safe_dump(doc, sort_keys=False, allow_unicode=True, width=10_000)
        assert yaml.safe_load(text) == doc
    return text


def as_str_map(m):
    return {str(k): ("" if v is None else str(v)) for k, v in (m or {}).items()}


def main():
    union = [u for u in read_jsonl(CORPUS / "github" / "combined_union.jsonl") if u["kept_in_union"]]
    rules = {c: {r["rule_id"]: r for r in read_jsonl(CORPUS / c / "rules.jsonl")} for c in CORPORA}
    recs = {c: read_jsonl(CORPUS / c / "recording_rules.jsonl") for c in CORPORA}
    chk = {c: {r["rule_id"]: r for r in read_jsonl(RESULTS / f"{c}_checker.jsonl")} for c in CORPORA}
    chk14 = {c: {r["rule_id"]: r for r in read_jsonl(RESULTS / "v14" / f"{c}_checker.jsonl")} for c in CORPORA}
    wit = {}
    for c in CORPORA:
        p = RESULTS / f"{c}_witness.jsonl"
        for r in read_jsonl(p):
            wit[(c, r["rule_id"])] = r

    rec_index = collections.defaultdict(list)
    for c in CORPORA:
        for r in recs[c]:
            rec_index[(c, r.get("source_repo") or r.get("repo"), r["record"])].append(r)

    (OUT / "corpus").mkdir(parents=True, exist_ok=True)
    rows, hashes = [], []
    stats = collections.Counter()
    for u in union:
        c = u["corpus"]
        r = rules[c][u["rule_id"]]
        k = chk[c][u["rule_id"]]
        k14 = chk14[c][u["rule_id"]]
        repo = r.get("source_repo") or r.get("repo")
        deps, seen = [], set()
        for d in k.get("recording_rules_expanded") or []:
            if d["scope"] not in ("same_file", "same_dir"):
                stats["rr_unresolved_ref"] += 1
                continue
            for rr in rec_index.get((c, repo, d["name"]), []):
                if d["scope"] == "same_file" and rr["file_path"] != r["file_path"]:
                    continue
                if d["scope"] == "same_dir" and posixpath.dirname(rr["file_path"]) != posixpath.dirname(r["file_path"]):
                    continue
                if rr["rule_id"] in seen:
                    continue
                seen.add(rr["rule_id"])
                deps.append(rr)
        deps.sort(key=lambda x: (x["file_path"], x.get("group_index") or 0, x.get("rule_index") or 0))
        group_rules = []
        for rr in deps:
            g = {"record": rr["record"], "expr": rr["expr"]}
            if rr.get("labels"):
                g["labels"] = as_str_map(rr["labels"])
            group_rules.append(g)
        alert = {"alert": r["alert_name"], "expr": r["expr"]}
        if r.get("for"):
            alert["for"] = str(r["for"])
        if r.get("keep_firing_for"):
            alert["keep_firing_for"] = str(r["keep_firing_for"])
        if r.get("labels"):
            alert["labels"] = as_str_map(r["labels"])
        if r.get("annotations"):
            alert["annotations"] = as_str_map(r["annotations"])
        group_rules.append(alert)
        group = {"name": u["rule_id"]}
        if r.get("group_interval"):
            group["interval"] = str(r["group_interval"])
        group["rules"] = group_rules
        doc = {"groups": [group]}
        text = safe_dump(doc)
        path = OUT / "rulefiles" / c / f"{u['rule_id']}.yml"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")
        hashes.append(f"{hashlib.sha256(text.encode('utf-8')).hexdigest()}  rulefiles/{c}/{u['rule_id']}.yml")
        w = wit.get((c, u["rule_id"]))
        rows.append({
            "rule_id": u["rule_id"], "corpus": c, "source_key": u["source_key"], "repo": repo,
            "stars": r.get("stars"), "alert_name": r["alert_name"], "file_path": r["file_path"],
            "source_url": r.get("source_url"), "for": r.get("for"), "keep_firing_for": r.get("keep_firing_for"),
            "level": k["level"], "l3_subtype": k.get("l3_subtype"), "classes": k.get("classes") or [],
            "manifestation": k.get("manifestation"), "gate_ops": k.get("gate_ops") or [],
            "fallback_masks_L1": bool(k.get("fallback_masks_L1")),
            "unsupported_features": k.get("unsupported_features") or [],
            "level_v14conv": k14["level"],
            "n_recording_deps": len(deps),
            "witness_run": w is not None, "witness_confirmed": bool(w and w.get("confirmed")),
            "witness_observed_manifestation": (w or {}).get("observed_manifestation"),
            "rulefile": f"rulefiles/{c}/{u['rule_id']}.yml",
            "expr": r["expr"],
        })
        stats["rules"] += 1
        stats["with_rr_deps"] += bool(deps)
    with open(OUT / "corpus" / "union_rules.jsonl", "w", encoding="utf-8", newline="\n") as fh:
        for x in rows:
            fh.write(json.dumps(x, ensure_ascii=False) + "\n")
    (OUT / "corpus" / "rulefiles.sha256").write_text("\n".join(hashes) + "\n", encoding="utf-8", newline="\n")
    lv = collections.Counter(x["level"] for x in rows)
    lv14 = collections.Counter(x["level_v14conv"] for x in rows)
    print(json.dumps({"stats": stats, "levels_v15": lv, "levels_v14conv": lv14,
                      "L3_either": sum(1 for x in rows if "L3" in (x["level"], x["level_v14conv"]))}, indent=1))


if __name__ == "__main__":
    main()
