"""Unit tests required by CHECKER_V0_SPEC.md section 5.1 and the L3a/L3b addendum."""
from pathlib import Path

import pytest
import yaml

from silencecheck import analyze_expr

ROOT = Path(__file__).resolve().parents[3]
G0 = ROOT / "replay" / "semantics_promtool" / "rules_g0.yml"
RQ1 = ROOT / "replay" / "semantics_promtool" / "rules_rq1.yml"


def subtypes(r):
    return set((r["l3_subtype"] or "").split("+")) - {""}


def load_rules(path):
    data = yaml.safe_load(open(path, encoding="utf-8"))
    return {r["alert"]: r["expr"] for g in data["groups"] for r in g["rules"] if "alert" in r}


# ---------------------------------------------------------------- spec 5.1: G0 rules -------------
@pytest.fixture(scope="module")
def g0():
    if not G0.exists():
        pytest.skip("g0_pilot/rules_g0.yml not found")
    return {name: analyze_expr(expr) for name, expr in load_rules(G0).items()}


@pytest.mark.parametrize("name", ["ErrRatio_kff0", "ErrRatio_kff10"])
def test_g0_err_ratio_is_L3_H3(g0, name):
    assert g0[name]["level"] == "L3"
    assert g0[name]["classes"] == ["H3"]


def test_g0_max_p99_is_L3_H3(g0):
    assert g0["MaxP99_kff0"]["level"] == "L3"
    assert g0["MaxP99_kff0"]["classes"] == ["H3"]


def test_g0_unhealthy_gate_is_L3_with_H2_and_H3(g0):
    r = g0["Unhealthy_gate"]
    assert r["level"] == "L3"
    assert "H2" in r["classes"] and "H3" in r["classes"]
    assert r["gate_ops"] == ["and"]


def test_g0_unhealthy_nogate_is_L3_H3(g0):
    r = g0["Unhealthy_nogate"]
    assert r["level"] == "L3"
    assert r["classes"] == ["H3"]


def test_g0_target_down_per_pod_is_L2_only(g0):
    assert g0["TargetDown_per_pod"]["level"] == "L2-only"


@pytest.mark.parametrize("name", ["SvcMetricsAbsent", "AllTargetsAbsent"])
def test_g0_absent_is_absence_firing(g0, name):
    assert g0[name]["level"] == "absence-firing"


# ---------------------------------------------------------------- spec 5.1: shapes ----------------
def test_min_by_is_deletion_safe():
    r = analyze_expr('min by (job) (p99_latency_seconds) > 1')
    assert r["level"] == "deletion-safe"
    assert r["classes"] == []


def test_sum_by_instance_is_L2_only():
    r = analyze_expr('sum by (instance) (rate(http_requests_total[5m])) > 100')
    assert r["level"] == "L2-only"


def test_sum_or_vector0_fallback_is_L3_H3_fallback():
    # PromQL precedence: `or` binds loosest, so the fallback form needs parentheses.
    r = analyze_expr('(sum(rate(errors_total[5m])) or vector(0)) > 5')
    assert r["level"] == "L3"
    assert "H3-fallback" in r["classes"]
    assert r["fallback_masks_L1"] is True


def test_unparenthesised_or_vector0_parses_as_constant_branch():
    # `sum(x) or vector(0) > t` is `sum(x) or (vector(0) > t)`; see DECISIONS D1.
    r = analyze_expr('sum(rate(errors_total[5m])) or vector(0) > 5')
    assert r["level"] == "deletion-safe"
    assert "H3-fallback" not in r["classes"]


def test_stock_kube_prometheus_target_down_is_L3_H3():
    r = analyze_expr('100 * (count(up == 0) BY (cluster, job, namespace, service) / '
                     'count(up) BY (cluster, job, namespace, service)) > 10')
    assert r["level"] == "L3"
    assert r["classes"] == ["H3"]


# ---------------------------------------------------------------- addendum: L3a / L3b ------------
@pytest.fixture(scope="module")
def rq1():
    if not RQ1.exists():
        pytest.skip("replay/semantics_promtool/rules_rq1.yml not found")
    return {name: analyze_expr(expr) for name, expr in load_rules(RQ1).items()}


def test_target_down_stock_is_L3b(rq1):
    r = rq1["TargetDownStock"]
    assert r["level"] == "L3"
    assert "L3b" in subtypes(r)


def test_min_lat_is_deletion_safe(rq1):
    assert rq1["MinLat_safe"]["level"] == "deletion-safe"


def test_err_ratio_fallback_is_L3a_and_masks_L1(rq1):
    r = rq1["ErrRatioFallback"]
    assert r["level"] == "L3"
    assert "L3a" in subtypes(r)
    assert r["fallback_masks_L1"] is True
    assert r["fallback_value_side"] == "healthy"


def test_fallback_expression_literal():
    r = analyze_expr('(sum(rate(http_requests_total{job="svc",code=~"5.."}[5m])) or vector(0)) / '
                     '(sum(rate(http_requests_total{job="svc"}[5m])) or vector(1)) > 0.05')
    assert r["level"] == "L3" and subtypes(r) == {"L3a"}
    assert r["fallback_masks_L1"] is True


# ErrRatio: v1.2 (D57, gap V(i)) adds L3b: the 5xx numerator can lose all its series (lazily created
# counters) while the denominator still reports; the RQ1 experiment exercised the L3a path
@pytest.mark.parametrize("name,sub", [("ErrRatio", {"L3a", "L3b"}), ("ErrSum", {"L3a"}), ("MaxLat", {"L3a"}),
                                      ("AvgLat", {"L3a"}), ("HistQ", {"L3a"}),
                                      ("Fraction", {"L3a", "L3b"}), ("Gate", {"L3a", "L3b"})])
def test_rq1_pooled_shapes(rq1, name, sub):
    assert rq1[name]["level"] == "L3"
    assert subtypes(rq1[name]) == sub


@pytest.mark.parametrize("name", ["AbsentReq", "AbsentLat"])
def test_rq1_absent_companions(rq1, name):
    assert rq1[name]["level"] == "absence-firing"


def test_count_of_filter_above_one_is_L3b_only():
    r = analyze_expr('count(up == 0) > 0')
    assert r["level"] == "L3" and subtypes(r) == {"L3b"}


def test_filtered_sum_inside_aggregation_is_L3b():
    r = analyze_expr('sum(errors > 5) > 100')
    assert r["level"] == "L3" and "L3b" in subtypes(r)


def test_count_of_unfiltered_above_zero_cannot_resolve():
    # admissible deletion keeps >= 1 contributor, so count >= 1 stays > 0
    assert analyze_expr('count(up) > 0')["level"] == "deletion-safe"


def test_healthy_count_below_minimum_is_L3b():
    # deleting every healthy replica empties count(up == 1): the alert output vanishes
    r = analyze_expr('count(up{job="x"} == 1) < 3')
    assert r["level"] == "L3" and subtypes(r) == {"L3b"}


def test_top_level_pooled_aggregation_of_filter_is_L3b():
    r = analyze_expr('count by (namespace) (kube_pod_container_status_restarts_total > 3)')
    assert r["level"] == "L3" and subtypes(r) == {"L3b"}
