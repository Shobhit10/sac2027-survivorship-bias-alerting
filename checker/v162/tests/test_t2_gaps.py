"""Regression tests for the T2 discharge gaps (rq2_theory/T2_DISCHARGE.md §5), moved from
_discharge_tests/gaps_t2.py into the main suite for checker v1.2.

Every `test_gap_*` failed on v1.1 and passes since v1.2 (DECISIONS D50-D64: one decision per gap ID). The
`test_control_*` tests show the inline/sound variant; the `test_promtool_*` tests show that each hazard is real
in Prometheus 3.15.0 (scenario files are generated into a temporary directory).
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
CHECKER = HERE.parent
sys.path.insert(0, str(CHECKER))
sys.path.insert(0, str(HERE))

from silencecheck import analyze_expr  # noqa: E402
from silencecheck.report import formal_v2_section  # noqa: E402

import run_checker  # noqa: E402
import t2_scenarios as ps  # noqa: E402

REC_HIGH = [("job:err:high", "sum by (job) (rate(errors_total[5m])) > 10")]
REC_SUM = [("job:errors:sum", "sum by (job) (rate(errors_total[5m]))")]


def lv(expr, recs=()):
    return analyze_expr(expr, list(recs))


# ---------------------------------------------------------------- Lemma 1 -------------------------
def test_gap_l1_include_label_from_unpinned_partner():
    """[fixed in v1.2, D50 (I)] analyzer.py:433 adds group_left labels as identity labels even when the match is unpinned (on())."""
    r = lv("sum by (node) (rate(x_total[5m]) * on() group_left(node) leader_info) > 10")
    assert r["level"] == "L3", r["direction_path"]


def test_control_l1_include_label_nonempty_key():
    r = lv("sum by (node) (rate(x_total[5m]) * on(job) group_left(node) leader_info) > 10")
    assert r["level"] == "L3"


def test_gap_l1_weak_identity_container_pools_targets():
    """[fixed in v1.2, D51 (C1b)] Condition C1b fails for `container` in the default identity list (D10): grouping by it pools."""
    r = lv("sum by (container) (rate(errors_total[5m])) > 5")
    assert r["level"] == "L3", r["domain_flags"]


# ---------------------------------------------------------------- Lemma 2 -------------------------
def test_gap_l2_up_scrape_failure_down_direction():
    """[fixed in v1.2, D52 (U)] P1 base table: `up` under scrape failure has dir {down}; analyzer.py:300-308 gives it dir {}."""
    r = lv("min by (job) (queue_depth) > 10 unless on(job) (count by (job) (up == 0) > 0)")
    assert r["level"] == "L3" and "H2" in r["classes"], r["level"]


def test_gap_l2_or_substitution_between_telemetry_branches():
    """[fixed in v1.2, D53 (O)] P1 `or` rule: {up, down} when e1's key can vanish while e2 has it; analyzer.py:697-704 only for constants."""
    r = lv("(sum by (job) (rate(a_total[5m])) or sum by (job) (rate(b_total[5m]))) < 1")
    assert r["level"] == "L3", r["level"]


@pytest.mark.parametrize("expr", ["absent(a unless on(job) b)", "x unless on() absent(y > 5)"])
def test_gap_l2_absent_vanish(expr):
    """[fixed in v1.2, D54 (A)] P1 absent rule: vanish if e1 can become non-empty; analyzer.py:729-732 and :864-865 drop it."""
    r = lv(expr)
    assert r["level"] == "L3", r["level"]


def test_control_l2_unless_equivalent_of_absent_gate():
    assert lv("x and on() (y > 5)")["level"] == "L3"


@pytest.mark.parametrize("expr,recs", [
    ("job:err:high", REC_HIGH),
    ("job:x_high:count", [("job:x_high:count", "count by (job) (x > 5)")]),
    ("max_over_time(job:x_high:count[10m])", [("job:x_high:count", "count by (job) (x > 5)")]),
    ("up == 0 unless on(job) job:up:zero", [("job:up:zero", "sum by (job) (up) == 0")]),
])
def test_gap_l2_recording_rule_on_output_path(expr, recs):
    """[fixed in v1.2, D56 (R)] resolve() (analyzer.py:827-876) and _appear() (analyzer.py:1030-1056) treat a `rec` node as opaque:
    hazards inside the definition are lost; resolve() also stops at range functions (analyzer.py:875)."""
    r = lv(expr, recs)
    assert r["level"] == "L3", r["level"]


@pytest.mark.parametrize("expr", ["sum by (job) (rate(errors_total[5m])) > 10", "count by (job) (x > 5)",
                                  "up == 0 unless on(job) (sum by (job) (up) == 0)"])
def test_control_l2_inline_definition(expr):
    assert lv(expr)["level"] == "L3"


def test_gap_l2_scalar_of_emptied_vector_is_nan():
    """[fixed in v1.2, D55 (S)] scalar() (analyzer.py:726-728) keeps the argument's value; an emptied argument gives NaN."""
    r = lv("x > scalar(count(y > 5))")
    assert r["level"] == "L3", r["level"]


def test_control_l2_scalar_equivalent_join():
    assert lv("x > on() group_left count(y > 5)")["level"] == "L3"


def test_gap_l2_kept_side_pooled_group_vanish_manifestation():
    """[fixed in v1.2, D58 (V(ii))] One-to-one gets L3b from a pooled partner (D47); the group_left kept side does not."""
    r = lv("sum by (job) (rate(x_total[5m])) > on(job) group_left y")
    assert "L3b" in (r["l3_subtype"] or ""), r["l3_subtype"]


def test_control_one_to_one_pooled_partner_has_l3b():
    r = lv("sum by (job) (rate(x_total[5m])) > on(job) y")
    assert "L3b" in (r["l3_subtype"] or "")


def test_gap_l2_count_over_time_membership_loss_is_m_persist():
    """[fixed in v1.2, D59 (T)] Range functions over a recorded series that loses samples (analyzer.py:733-753): count_over_time
    falls while it persists (M-persist); only L3b is reported."""
    r = lv("count_over_time(rec[30m]) > 20", [("rec", "sum by (job) (x) > 5")])
    assert "L3a" in (r["l3_subtype"] or ""), r["l3_subtype"]


# ---------------------------------------------------------------- T2 / D47 note ------------------
def test_gap_t2_empty_key_pooled_numerator_m_vanish():
    """[fixed in v1.2, D57 (V(i))] DECISIONS D47 'Not a gap closed here': formal L3/M-vanish when the numerator's series are lost."""
    r = lv('sum(rate(http_requests_total{code=~"5.."}[5m])) / sum(rate(http_requests_total[5m])) > 0.05')
    assert r["level"] == "L3"
    assert "L3b" in (r["l3_subtype"] or ""), r["l3_subtype"]


def test_gap_t2_empty_key_family_reaches_level():
    """[fixed in v1.2, D57 (V(i))]"""
    r = lv('count(http_requests_total{code="500"}) > 0 and on() count(http_requests_total) > 0')
    assert r["level"] == "L3", r["level"]


# ---------------------------------------------------------------- Lemma 5 -------------------------
def test_gap_l5_recording_rule_via_name_matcher():
    """[fixed in v1.2, D60 (N)] tree.py:232-233 returns a raw selector when the name is given only as a __name__ matcher."""
    r = lv('{__name__="job:errors:sum"} > 10', REC_SUM)
    assert r["level"] in ("L3", "unsupported"), r["level"]


def test_control_l5_recording_rule_by_name():
    assert lv("job:errors:sum > 10", REC_SUM)["level"] == "L3"


def test_gap_l5_query_templated_label_is_flagged():
    """[fixed in v1.2, D61 (Q)] run_checker.py:113 flags only `$value`/`.Value`; a `query` template also breaks S-key."""
    rule = {"labels": {"leader": '{{ with query "leader_info" }}{{ . | first | label "node" }}{{ end }}'}}
    row = {"l3_subtype": None, "classes": [], "recording_rules_expanded": []}
    run_checker.add_v2_fields(row, rule)
    assert row["value_templated_labels"] is True


def test_gap_report_t2_view_excludes_value_templated_l3():
    """[fixed in v1.2, D62 (B)] report.py:220 counts a value-templated L3 rule as 'L3 inside F' and also as 'unsupported for T2'."""
    rows = [{"source": "s", "level": "L3", "manifestation": "M-persist", "value_templated_labels": True,
             "name_inferred_recording": False}]
    lines = formal_v2_section(rows)
    i = next(k for k, s in enumerate(lines) if s.startswith("T2 view"))
    all_row = next(s for s in lines[i:] if s.startswith("| ALL |"))
    cells = [x.strip() for x in all_row.strip("|").split("|")]
    assert cells[2].startswith("0 "), all_row


# ---------------------------------------------------------------- promtool ------------------------
@pytest.mark.skipif(not ps.PROMTOOL.exists(), reason="promtool not available")
@pytest.mark.parametrize("name", [s["name"] for s in ps.SCENARIOS])
def test_promtool_scenario_confirms_hazard(name, tmp_path):
    s = next(x for x in ps.SCENARIOS if x["name"] == name)
    ps.OUT = tmp_path
    tn = ps.build(s)
    code, out = ps.run(tn)
    assert code == 0, out
