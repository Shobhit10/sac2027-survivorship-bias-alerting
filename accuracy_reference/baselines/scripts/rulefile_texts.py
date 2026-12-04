"""Regenerate the 8,311 linter input rule files IN MEMORY (no per-file reads) and verify them byte-for-byte.

    from rulefile_texts import regenerate; texts = regenerate()   # {"rulefiles/<c>/<id>.yml": text}

Same construction as scripts/build_corpus.py (recording deps of the alert, then the alert, in one group), built
from the big corpus/checker JSONL files only. Every text is checked against raw/corpus/rulefiles.sha256, so
the analysis provably sees the exact files the linters were run on. (Reading 8,311 small files one by one is
very slow on this host; see BASELINE_LINTERS.md, Reproduction.)
"""
from __future__ import annotations

import collections
import hashlib
import json
import posixpath
from pathlib import Path

import build_corpus as bc


def regenerate():
    union = [u for u in bc.read_jsonl(bc.CORPUS / "github" / "combined_union.jsonl") if u["kept_in_union"]]
    rules = {c: {r["rule_id"]: r for r in bc.read_jsonl(bc.CORPUS / c / "rules.jsonl")} for c in bc.CORPORA}
    recs = {c: bc.read_jsonl(bc.CORPUS / c / "recording_rules.jsonl") for c in bc.CORPORA}
    chk = {c: {r["rule_id"]: r for r in bc.read_jsonl(bc.RESULTS / f"{c}_checker.jsonl")} for c in bc.CORPORA}
    rec_index = collections.defaultdict(list)
    for c in bc.CORPORA:
        for r in recs[c]:
            rec_index[(c, r.get("source_repo") or r.get("repo"), r["record"])].append(r)
    expected = {}
    for line in (bc.OUT / "corpus" / "rulefiles.sha256").read_text(encoding="utf-8").splitlines():
        if line.strip():
            h, p = line.split("  ", 1)
            expected[p] = h
    texts = {}
    for u in union:
        c = u["corpus"]
        r = rules[c][u["rule_id"]]
        k = chk[c][u["rule_id"]]
        repo = r.get("source_repo") or r.get("repo")
        deps, seen = [], set()
        for d in k.get("recording_rules_expanded") or []:
            if d["scope"] not in ("same_file", "same_dir"):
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
                g["labels"] = bc.as_str_map(rr["labels"])
            group_rules.append(g)
        alert = {"alert": r["alert_name"], "expr": r["expr"]}
        if r.get("for"):
            alert["for"] = str(r["for"])
        if r.get("keep_firing_for"):
            alert["keep_firing_for"] = str(r["keep_firing_for"])
        if r.get("labels"):
            alert["labels"] = bc.as_str_map(r["labels"])
        if r.get("annotations"):
            alert["annotations"] = bc.as_str_map(r["annotations"])
        group_rules.append(alert)
        group = {"name": u["rule_id"]}
        if r.get("group_interval"):
            group["interval"] = str(r["group_interval"])
        group["rules"] = group_rules
        text = bc.safe_dump({"groups": [group]})
        rel = f"rulefiles/{c}/{u['rule_id']}.yml"
        if hashlib.sha256(text.encode("utf-8")).hexdigest() != expected.get(rel):
            raise SystemExit(f"regenerated {rel} does not match rulefiles.sha256")
        texts[rel] = text
    if set(texts) != set(expected):
        raise SystemExit("regenerated set differs from rulefiles.sha256")
    return texts


if __name__ == "__main__":
    t = regenerate()
    print(json.dumps({"files": len(t), "verified": True}))
