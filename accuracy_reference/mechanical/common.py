"""Shared loaders for the mechanical-truth analysis (Task G-mech). Read-only access to frozen inputs."""
from __future__ import annotations

import os

import csv
import json
import pathlib

ROOT = pathlib.Path(__file__).resolve().parents[2]
EVAL = ROOT / "corpus" / "evalset"
MECH = EVAL / "mechanical"
CHK = ROOT / "checker" / "results"
CORPORA = ("pilot", "pilot_mixins", "github")
PROMTOOL = os.environ.get("PROMTOOL", "promtool")
ORACLE = ROOT / "checker" / "fuzz" / "oracle" / "oracle.exe"


def read_jsonl(p):
    return [json.loads(x) for x in open(p, encoding="utf-8") if x.strip()]


def key():
    return {d["sample_id"]: d for d in json.load(open(EVAL / "_SAMPLE_KEY_HIDDEN_from_coders.json", encoding="utf-8"))}


def final_labels():
    return {r["sample_id"]: r for r in csv.DictReader(open(EVAL / "results" / "FINAL_LABELS.csv", encoding="utf-8"))}


def coding_sheet():
    return {r["sample_id"]: r for r in csv.DictReader(open(EVAL / "CODING_SHEET_v1.csv", encoding="utf-8"))}


def rules_by_id():
    """rule_id -> (corpus, rule record). First corpus wins (pilot, mixins, github) as in the union."""
    out = {}
    for c in CORPORA:
        for r in read_jsonl(ROOT / "corpus" / c / "rules.jsonl"):
            out.setdefault(r["rule_id"], (c, r))
    return out


def recording_rules():
    out = []
    for c in CORPORA:
        for r in read_jsonl(ROOT / "corpus" / c / "recording_rules.jsonl"):
            r = dict(r)
            r["_corpus"] = c
            out.append(r)
    return out


def checker_v15():
    """rule_id -> checker v1.5 row (checker/results/*_checker.jsonl, frozen v1.5 outputs)."""
    out = {}
    for c in CORPORA:
        for r in read_jsonl(CHK / f"{c}_checker.jsonl"):
            out.setdefault(r["rule_id"], r)
    return out


def witnesses():
    """rule_id -> witness row (checker/results/*_witness.jsonl)."""
    out = {}
    for c in CORPORA:
        for r in read_jsonl(CHK / f"{c}_witness.jsonl"):
            out.setdefault(r["rule_id"], r)
    return out


def _dir(path):
    p = str(path or "").replace("\\", "/")
    return p.rsplit("/", 1)[0] if "/" in p else ""


class RecIndex:
    """Recording-rule lookup with the corpus convention (same file, then same directory, then same repository)."""

    def __init__(self, recs):
        self.f, self.d, self.r = {}, {}, {}
        for x in recs:
            repo = x.get("source_repo") or x.get("source_key")
            self.f.setdefault((x.get("source_key"), x.get("file_path"), x["record"]), []).append(x)
            self.d.setdefault((repo, _dir(x.get("file_path")), x["record"]), []).append(x)
            self.r.setdefault((repo, x["record"]), []).append(x)

    def lookup(self, name, rule):
        repo = rule.get("source_repo") or rule.get("source_key")
        for scope, k, tab in (("same_file", (rule.get("source_key"), rule.get("file_path"), name), self.f),
                              ("same_dir", (repo, _dir(rule.get("file_path")), name), self.d),
                              ("same_repo", (repo, name), self.r)):
            if k in tab:
                return scope, tab[k]
        return None, []
