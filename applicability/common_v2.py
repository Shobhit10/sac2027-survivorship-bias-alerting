"""Shared read-only loaders for corpus/applicability_v2 (B5, C4). Reads frozen inputs; writes nothing outside this folder."""
from __future__ import annotations

import os

import json
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
HERE = ROOT / "applicability"
MECH = ROOT / "accuracy_reference" / "mechanical"
CHK = ROOT / "checker"
V161 = CHK / "v161"
CORPORA = ("pilot", "pilot_mixins", "github")
PROMTOOL = os.environ.get("PROMTOOL", "promtool")
PERMISSIVE = {"0BSD", "Apache-2.0", "BSD-2-Clause", "BSD-3-Clause", "CC-BY-4.0", "CC0-1.0", "ISC", "MIT", "Unlicense",
              "WTFPL"}

sys.path.insert(0, str(MECH))
import stats_util as S  # noqa: E402,F401  (reused, read-only)


def read_jsonl(p):
    return [json.loads(x) for x in open(p, encoding="utf-8") if x.strip()]


def rules():
    """'corpus/rule_id' -> rule record (first corpus wins, as in the union)."""
    out = {}
    for c in CORPORA:
        for r in read_jsonl(ROOT / "corpus" / c / "rules.jsonl"):
            out.setdefault(f"{c}/{r['rule_id']}", dict(r, _corpus=c))
    return out


def licence_of(rule):
    """Licence per corpus/LICENCES.md policy."""
    c = rule["_corpus"]
    if c == "pilot":
        return "Apache-2.0" if rule["source_key"] == "kube-prometheus" else "CC-BY-4.0"
    if c == "github":
        return rule.get("licence") or "none"
    return rule.get("_mixin_licence") or "unknown"


def mixin_licences():
    src = json.load(open(ROOT / "corpus" / "pilot_mixins" / "sources.json", encoding="utf-8"))
    return src


def witnessed_keys():
    """Same logic as checker/v161/deltas/uncertainty_v161.py witnessed_keys() (read-only re-implementation)."""
    out = {}
    for c in CORPORA:
        for r in read_jsonl(CHK / "results" / f"{c}_witness.jsonl"):
            if r.get("confirmed"):
                out.setdefault(f"{c}/{r['rule_id']}", ("v1.5", r))
    for f, lab in (("witness_new_default.jsonl", "v1.6-contract"), ("witness_new_fixes.jsonl", "v1.6-fixes")):
        p = CHK / "v16" / "deltas" / "results" / f
        if p.exists():
            for r in read_jsonl(p):
                if r.get("confirmed"):
                    out.setdefault(r["key"], (lab, r))
    p = V161 / "witness_mj" / "results" / "mjw_new.jsonl"
    for r in read_jsonl(p):
        if r.get("confirmed"):
            out.setdefault(r["key"], ("v1.6.1-mj-" + ("W-dup" if r["phase"] == "dup" else "W-diff"), r))
    return out


def union_v161():
    return {r["key"]: r for r in read_jsonl(V161 / "deltas" / "results" / "union_v161_exp.jsonl")}


def families():
    return {f"{r['corpus']}/{r['rule_id']}": r for r in read_jsonl(ROOT / "corpus" / "stats_clustered" /
                                                                   "rule_families.jsonl")}


def n2_keys():
    """The 172 F1 (N2) L2-only -> L3 additions of v1.6.1 (default contract)."""
    return {c["key"] for c in read_jsonl(V161 / "deltas" / "results" / "union_changes_v161.jsonl")
            if c["contract"] == "exp" and c["fix"] == ["F1"] and c["v16"] == "L2-only" and c["v161"] == "L3"}


def shape(expr):
    """Deterministic aggregation-shape stratum (PROTOCOL_C4 §2): quantile > ratio > avg > count > sum > other."""
    e = re.sub(r"#[^\n]*", "", expr or "")
    e = re.sub(r'"(?:[^"\\]|\\.)*"', '""', e)
    e = re.sub(r"'(?:[^'\\]|\\.)*'", "''", e)
    e = re.sub(r"`[^`]*`", "``", e)
    e = re.sub(r"\[[^\]]*\]", "[]", e)
    e = re.sub(r"\s+", " ", e)
    if re.search(r"\b(histogram_quantile|quantile|quantile_over_time)\s*\(", e):
        return "quantile"
    for m in re.finditer(r"/", e):
        rest = e[m.end():].lstrip()
        if rest.startswith("("):
            depth, j = 0, 0
            for j, ch in enumerate(rest):
                depth += (ch == "(") - (ch == ")")
                if depth == 0:
                    break
            if re.fullmatch(r"[\d.\s*+\-/e()]+", rest[:j + 1]):
                continue
        if not re.match(r"[\d.]+(?:e[+-]?\d+)?\s*(?:[)><=!*+\-/%^]|$|and\b|or\b|unless\b|offset\b)", rest):
            return "ratio"
    if re.search(r"\bavg\s*(\(|by\b|without\b)", e):
        return "avg"
    if re.search(r"\bcount\s*(\(|by\b|without\b)", e):
        return "count"
    if re.search(r"\bsum\s*(\(|by\b|without\b)", e):
        return "sum"
    return "other"


def family_of_source(rule):
    sk = rule["source_key"]
    if sk == "kube-prometheus":
        return "kube-prometheus"
    if sk == "awesome-prometheus-alerts":
        return "awesome-prometheus-alerts"
    if sk == "monitoring-mixins-site":
        return "monitoring-mixins"
    return "github"
