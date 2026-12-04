"""v1.3 regression tests: gaps K1-K12 of the v1.2 re-discharge (rq2_theory/T2_DISCHARGE.md §10.2; DECISIONS
D67-D79).

Part 1 is `_discharge_tests/gaps_v12.py` with unchanged assertions (its promtool scenarios write to a temporary
directory). Part 2 shows that each fix is needed (ablation), part 3 that no fix exempts more than intended
(controls), part 4 that v1.3 only adds warnings to v1.2 on the corpora.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
CHECKER = HERE.parent
sys.path.insert(0, str(CHECKER))
sys.path.insert(0, str(HERE))

from silencecheck import Analyzer, RecordingIndex, analyze_expr, classify  # noqa: E402
from silencecheck.analyzer import ALL_FIXES, V12_FIXES, V13_FIXES, V14_FIXES, V15_FIXES  # noqa: E402

import run_checker  # noqa: E402
import t2_scenarios as ps  # noqa: E402
import v13_adversarial as va  # noqa: E402

GAPS = [a for a in va.ADV if a["gap"]]
CONTROLS = [a for a in va.ADV if not a["gap"]]
K12_EXPR = "(sum by (job) (rate(a_total[5m])) or sum by (job) (rate(b_total[5m]))) < 1"
# v1.4 fixes that generalise a v1.3 fix (DECISIONS D89): the ablation drops both. v1.6.2 (release/TESTS_V162_EDITS.md
# R10): D132/XA1 generalises K8 and K10 for the legacy configuration (it adds the reading without C1a, which warns
# those gaps by itself), so their ablations drop XA1 too
SUCCESSORS = {"K2": ("FK2",), "K8": ("XA1",), "K10": ("XA1",)}
C1A = tuple(f for f in ALL_FIXES if f != "XA1")     # v1.6.2 R10: the legacy calculus under premise C1a


def run(expr, recs=(), fixes=ALL_FIXES):
    recs = [dict(r, rule_id=f"rec{i}", source_key="test", source_repo="test", file_path="test.yaml")
            for i, r in enumerate(recs)]
    return Analyzer(index=RecordingIndex(recs), fixes=fixes).analyze(expr, "test", "test", "test.yaml")


# ------------------------------------------------------------------- part 1: gaps_v12.py, unchanged ---
@pytest.mark.parametrize("a", GAPS, ids=[f"{a['gap']}-{a['name']}" for a in GAPS])
def test_gap_v12_checker_verdict_is_sound(a):
    row = analyze_expr(a["expr"], a["recs"])
    assert va.verdict_ok(row, a["sound"]), (a["mechanism"], row["level"], row["l3_subtype"], row["classes"])


@pytest.mark.parametrize("a", CONTROLS, ids=[a["name"] for a in CONTROLS])
def test_control_v12_checker_verdict(a):
    row = analyze_expr(a["expr"], a["recs"])
    assert va.verdict_ok(row, a["sound"])


def test_gap_v12_K12_or_substitution_carries_m_fallback():
    """PROOFS T2 lemma 6: a substitute at the top is M-fallback. D53 labels it H3/L3a (M-persist) only."""
    row = analyze_expr(K12_EXPR)
    m = run_checker.manifestation(row["l3_subtype"], row["classes"]) or ""
    assert "M-fallback" in m, m


@pytest.mark.skipif(not ps.PROMTOOL.exists(), reason="promtool not available")
@pytest.mark.parametrize("a", va.ADV, ids=[a["name"] for a in va.ADV])
def test_promtool_v12_scenario_confirms_hazard(a, tmp_path):
    ps.OUT = tmp_path
    tn = ps.build(a["scen"])
    code, out = ps.run(tn)
    assert code == 0, out


# ---------------------------------------------------------------- part 2: each fix is needed (ablation) ---
@pytest.mark.parametrize("a", GAPS, ids=[f"{a['gap']}-{a['name']}" for a in GAPS])
def test_each_gap_fails_without_its_fix_and_in_v12(a):
    drop = {a["gap"], *SUCCESSORS.get(a["gap"], ())}
    without = tuple(f for f in ALL_FIXES if f not in drop)
    assert not va.verdict_ok(run(a["expr"], a["recs"], without), a["sound"])
    assert not va.verdict_ok(run(a["expr"], a["recs"], V12_FIXES), a["sound"])


def test_k12_label_needs_its_fix():
    assert "H3-fallback" not in run(K12_EXPR, fixes=tuple(f for f in ALL_FIXES if f != "K12"))["classes"]
    assert classify(K12_EXPR)["manifestations"] == ["M-persist", "M-fallback"]


def test_fix_ids():
    # v1.6 re-baseline: V16_FIXES appended (checker/v16/DECISIONS_v16.md); v1.6.1 re-baseline (TESTS_V16_EDITS.md E4);
    # v1.6.2 re-baseline (release/TESTS_V162_EDITS.md R2): V162_FIXES appended
    from silencecheck.analyzer import V16_FIXES, V161_FIXES, V162_FIXES
    assert ALL_FIXES == V12_FIXES + V13_FIXES + V14_FIXES + V15_FIXES + V16_FIXES + V161_FIXES + V162_FIXES
    assert set(V13_FIXES) == {f"K{i}" for i in range(1, 13)} | {"N2"}
    assert {a["gap"] for a in GAPS} == {f"K{i}" for i in range(1, 12)}      # K12 has its own test


# --------------------------------------------------------- part 3: the fixes do not exempt elsewhere ---
@pytest.mark.parametrize("expr, level, subtype", [
    # K1 (D67): an unfiltered partner of a constant loses its element only with all its support
    ("vector(1) and on() x", "L2-only", None),
    ("vector(1) and on() (sum(x) > 5)", "L3", "L3a"),
    # K2 (D68): with an empty key the fallback element stands in for the lost group
    ("rate(x_total[5m]) > 1 and on() (sum(rate(y_total[5m])) or vector(1))", "deletion-safe", None),
    ("(sum(rate(x_total[5m])) or vector(0)) > on() group_left y", "L3", "L3a"),
    # K3 (D69): same selectors and the same output labels: the partner's group vanishes with the kept one
    ("sum by (job) (rate(r_total[5m])) / on(job) group_left sum by (job) (rate(r_total[5m])) > 0.1", "L3", "L3a"),
    ("histogram_quantile(0.99, sum by (job, le) (rate(b_bucket[5m]))) > 40 and sum by (job) (rate(b_bucket[5m])) > 0",
     "L3", "L3a"),
    # K4 (D70): a pinned lhs without gain does not substitute
    ("(rate(x_total[5m]) or rate(y_total[5m])) < 50", "L2-only", None),
    # K5 (D71): scalar over the same selectors as the compared side, no membership change: NaN only on total loss
    ("rate(errors_total[5m]) > scalar(sum(rate(errors_total[5m]))) * 0.01", "deletion-safe", None),
    # K6 (D72): constant parameters change nothing; any non-constant parameter moves the value
    ("clamp_max(rate(x_total[5m]), 2) > 1", "L2-only", None),
    ("round(rate(x_total[5m]), scalar(sum(rate(cap_total[5m])))) > 1", "L3", "L3a"),
    ("clamp_min(rate(x_total[5m]), scalar(sum(rate(floor_total[5m])))) < 1", "L3", "L3a"),
    # K7 (D73): round/floor/ceil/sqrt/sgn keep the 0/1 refinement of `up`
    ("min by (job) (rate(x_total[5m])) > 1 unless on(job) (round(up) == 1)", "deletion-safe", None),
    ("min by (job) (rate(x_total[5m])) > 1 unless on(job) (up == 1)", "deletion-safe", None),
    ("min by (job) (rate(x_total[5m])) > 1 unless on(job) (ln(up) == 0)", "L3", "L3a"),
    # K10 (D76): a pinning label left after the inner aggregation keeps D11 off
    ("min without (code) (sum by (pod, code) (rate(x_total[5m]))) < 1", "L2-only", None),
    # K11 (D77): a time-of function over a per-target series stays per target
    ("hour(x)", "L2-only", None),
    ("hour(timestamp(x)) > 3", "L2-only", None),
])
def test_controls(expr, level, subtype):
    # v1.6.2 R10: (level, subtype) is the C1a reading's (unchanged); with D132/XA1 the K10 control's `pod` need not
    # be on the series, and its inner group is then pooled
    r = run(expr, fixes=C1A)
    assert (r["level"], r["l3_subtype"]) == (level, subtype), r["direction_path"]
    r = run(expr)
    want = {"min without (code) (sum by (pod, code) (rate(x_total[5m]))) < 1": ("L3", "L3a")}.get(expr, (level, subtype))
    assert (r["level"], r["l3_subtype"]) == want, r["direction_path"]


def test_k8_static_labels_only_matter_when_they_set_an_identity_label():
    defn = "rate(x_total[5m])"
    # v1.6.2 R10: the three original assertions hold for the C1a reading; with D132/XA1 all three are L3
    assert run("sum by (pod) (x:rate) > 10", [{"record": "x:rate", "expr": defn}], C1A)["level"] == "L2-only"
    assert run("sum by (pod) (x:rate) > 10", [{"record": "x:rate", "expr": defn, "labels": {"team": "a"}}],
               C1A)["level"] == "L2-only"
    assert run("sum by (pod) (x:rate) > 10", [{"record": "x:rate", "expr": defn, "labels": {"pod": "all"}}],
               C1A)["level"] == "L3"
    for labs in ({}, {"team": "a"}, {"pod": "all"}):
        assert run("sum by (pod) (x:rate) > 10", [{"record": "x:rate", "expr": defn, "labels": labs}])["level"] == "L3"


@pytest.mark.parametrize("expr, recs", [
    ('x > 1 unless on(job) ALERTS{alertname="A"}', []),
    ('x > 1 unless on(job) ALERTS_FOR_STATE', []),
    ('x > 1 unless on(job) {__name__="ALERTS", alertname="A"}', []),
    ('x > 1 unless on(job) {__name__=~"ALERTS|foo"}', []),
    ("job:alerts:count > 0", [{"record": "job:alerts:count", "expr": 'count by (job) (ALERTS{alertstate="firing"})'}]),
])
def test_k9_alert_series_are_unsupported(expr, recs):
    r = run(expr, recs)
    assert r["level"] == "unsupported" and "alerts_series" in r["unsupported_features"]


def test_k9_names_that_only_look_like_alerts_stay_supported():
    for expr in ("alerts_sent_total > 1", "ALERTS_count > 1", 'x > 1 unless on(job) {__name__=~"alerts_.*_total"}'):
        assert "alerts_series" not in run(expr)["unsupported_features"], expr


def test_k12_label_only_for_an_unaggregated_substitute():
    assert "H3-fallback" not in run("sum(rate(a_total[5m]) or rate(b_total[5m])) < 1")["classes"]
    assert "H3-fallback" not in run("sum by (job) (sum by (job) (rate(a_total[5m])) or sum by (job) "
                                    "(rate(b_total[5m]))) < 1")["classes"]
    r = run("100 * ((max(a) or max(b)) / (max(c) or max(d))) > 85")
    assert "H3-fallback" in r["classes"]
    assert "H3-fallback" in run("(sum(rate(a_total[5m])) or vector(0)) > 1")["classes"]   # constant, unchanged


@pytest.mark.parametrize("pattern, unsupported", [
    ("[0-z]+", True),            # a class range spanning ':'
    ("foo_\\\\x3abar", True),    # hex escape of ':'
    ("foo_\\\\072bar", True),    # octal escape
    ("[a-c]oo", False),
    ("foo_(a|b)_total", False),
])
def test_n2_regex_name_matchers(pattern, unsupported):
    r = run('{__name__=~"%s"} > 1' % pattern)
    assert (r["level"] == "unsupported") == unsupported, r["unsupported_features"]


# ------------------------------------------------ part 4: v1.3 only adds warnings to v1.2 (corpora) ---
def _pairs(r):
    if r["level"] != "L3":
        return set()
    return {(c, s) for c in r["classes"] for s in (r["l3_subtype"] or "").split("+")}


@pytest.mark.parametrize("corpus", ["pilot", "pilot_mixins"])
def test_v13_never_drops_a_v12_warning(corpus):
    root = CHECKER.parent.parent / "corpus" / corpus
    rules = [json.loads(x) for x in open(root / "rules.jsonl", encoding="utf-8") if x.strip()]
    idx = RecordingIndex([json.loads(x) for x in open(root / "recording_rules.jsonl", encoding="utf-8")
                          if x.strip()])
    new, old = Analyzer(index=idx), Analyzer(index=idx, fixes=V12_FIXES)
    for rule in rules:
        a, b = new.analyze_rule(rule), old.analyze_rule(rule)
        if a["level"] == "unsupported":
            continue
        assert b["level"] != "L3" or a["level"] == "L3", rule["alert_name"]
        subs = lambda r: set((r["l3_subtype"] or "").split("+")) - {""}  # noqa: E731
        assert subs(b) <= subs(a) and {c for c, _ in _pairs(b)} <= {c for c, _ in _pairs(a)}, rule["alert_name"]
