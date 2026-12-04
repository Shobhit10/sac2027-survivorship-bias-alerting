"""v1.5 (holdout 1 of the pre-registered fuzzing protocol; DECISIONS D106-D108).

- D106 (fuzz harness, ceH01): the support of a group_x(I) on(L) join's "many" side is restricted through the
  copied labels I (FORMAL_MODEL §2.1; T2_DISCHARGE §11.2 VSupp). ceH01 is L2, not a hazard.
- D107 (XC2, ceH02): XC1 tests the aggregation's own pooling, not the pooled flag inherited from its input.
- D109 (XC3) / D110 (XC4), bug hunt 2: the scrape-failure model also counts scrape-produced series inside absent();
  an element that appears because an `and` gate side gained its match is gate class (H2).
- D111 (bug hunt 2, at the cap): `unless`/`or` between scraper-synthetic and scrape-produced sides inside an
  absent() argument is out of F_core.
"""
from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

HERE = Path(__file__).resolve().parent
CHECKER = HERE.parent
sys.path.insert(0, str(CHECKER))
sys.path.insert(0, str(CHECKER.parent / "fuzz"))

from silencecheck import RecordingIndex  # noqa: E402
from silencecheck.analyzer import ALL_FIXES, CHECKER_FIXES, V15_FIXES, Analyzer  # noqa: E402
from silencecheck.api import classify, warn_pairs  # noqa: E402

IDS = ["instance", "pod"]


# --------------------------------------------------------------------------------------- D107 (XC2) ---
XC2_CASES = [
    # holdout 1 ceH02 (minimised) and the discharge's minimal variants (_discharge_tests/v14_holdout.py)
    "sum by (pod) ((increase(req_total[5m]) / on(job) group_left() count by (job) (irate(x_total[5m]))) and on(job) "
    "rate(lat_bucket[10m] offset 1m))",
    "(sum by (pod) ((increase(req_total[5m]) / on(job) group_left() count by (job) (irate(x_total[5m]))) and on(job) "
    "(min_over_time(up{job=\"db\"}[1m]) / on(job) group_left() histogram_quantile(0.5, sum by (le, job) "
    "(rate(lat_bucket[10m] offset 1m))))) or vector(1)) > 1350",
    "sum by (pod) ((rate(req_total[5m]) / on(job) group_left() count by (job) (x)) and on(job) y)",
    "sum by (pod) ((rate(req_total[5m]) / on(job) group_left() count by (job) (x)) and on(job) y) > 0",
]


@pytest.mark.parametrize("expr", XC2_CASES)
def test_xc2_gate_in_entity_local_aggregation_over_pooled_partner(expr):
    r = classify(expr, None, IDS)
    p = {tuple(x) for x in r["warn_pairs"]}
    assert r["level"] == "L3" and ("H2", "M-vanish") in p, (r["level"], sorted(p))


def test_xc2_is_needed():
    # v1.6 re-baseline: the ablation is against the v1.5 fix set (XB1 also yields this pair off the spine)
    from silencecheck.analyzer import V16_FIXES
    base = tuple(f for f in CHECKER_FIXES if f not in V16_FIXES)
    expr = XC2_CASES[2]
    for fixes, want in ((base, True), (tuple(f for f in base if f != "XC2"), False)):
        an = Analyzer(IDS, RecordingIndex([]), nonpinning=(), fixes=fixes)
        row = an.analyze(expr)
        assert (("H2", "M-vanish") in {tuple(x) for x in warn_pairs(an, row)}) is want


def test_v15_fix_ids():
    assert V15_FIXES == ("XC2", "XC3", "XC4") and set(V15_FIXES) <= set(ALL_FIXES)
    assert CHECKER_FIXES == ALL_FIXES + ("CORE",)


# --------------------------------------------------------------------- D109-D111 (bug hunt 2) ---
HUNT2 = [
    # hunt2 s30301997, s30329598, s30361074, s30373778, s30375986, s30398574, s30401057
    "absent(max by (instance) ((rate(err_total[2m]) / on(job) group_left() max by (job) (irate(y_total[2m]))) and "
    "on(job) (round(up) < 1)))",
    "absent(max by (job) ((rate(y_total[5m]) / on(job) group_left() avg by (job) (up)) and on(job) (sqrt(up) < 1)))",
    "absent(sum by (instance) (irate(y_total[5m]) and on(job) (round(up) < 1)))",
    "absent(max by (instance) ((increase(x_total[10m]) / on(job) group_left() min by (job) "
    "(increase(req_total{code!=\"500\"}[10m] offset 1m))) and on(job) (round(up) == 0)))",
    "absent(sum by (job) ((g / on(job) group_left() avg by (job) (irate(x_total[5m]))) and on(job) (sgn(up) < 1)))",
    "absent(sum by (job) (increase(err_total[5m]) and on(job) (sqrt(up) != 1)))",
    "absent(rate(x_total[5m]) and on(job) (max by (job) (g) < 1))",
]


@pytest.mark.parametrize("expr", HUNT2)
def test_xc3_xc4_absent_of_gate(expr):
    r = classify(expr, None, IDS)
    p = {tuple(x) for x in r["warn_pairs"]}
    assert r["level"] == "L3" and ("H2", "M-vanish") in p, (r["level"], sorted(p))


@pytest.mark.parametrize("fix, expr", [("XC3", HUNT2[2]), ("XC4", HUNT2[6])])
def test_xc3_xc4_are_needed(fix, expr):
    # v1.6.1 re-baseline (TESTS_V16_EDITS.md E7): XT1 (unconditional T-SYN) subsumes XC3, so XC3 is ablated with XT1
    drop = {fix} | ({"XT1"} if fix == "XC3" else set())
    for fixes, want in ((CHECKER_FIXES, True), (tuple(f for f in CHECKER_FIXES if f not in drop), False)):
        an = Analyzer(IDS, RecordingIndex([]), nonpinning=(), fixes=fixes)
        row = an.analyze(expr)
        assert (("H2", "M-vanish") in {tuple(x) for x in warn_pairs(an, row)}) is want


@pytest.mark.parametrize("expr", [
    "absent(sum by (job) (scrape_samples_scraped unless on(instance) g offset 1m))",       # hunt2 s30492714
    "absent(max by (instance) (up{job=\"api\"} unless on(instance) rate(lat_bucket[5m])))",   # hunt2 s30539503
    "absent(rate(x_total[5m]) or up)",
])
def test_d111_absent_arg_synthetic_vs_scraped_is_out_of_core(expr):
    r = classify(expr, None, IDS)
    assert r["level"] == "unsupported" and "absent_arg:synthetic_vs_scraped" in r["out_of_core"]


@pytest.mark.parametrize("expr", ["absent(up{job=\"a\"})", "absent(foo and on(job) bar)", HUNT2[2]])
def test_d111_controls_stay_in_core(expr):
    assert not classify(expr, None, IDS)["out_of_core"]


# ---------------------------------------------------------------------------------- D106 (harness) ---
def _hist_series():
    out, sid = [], 0
    for tgt, job, pod, cont in (("e1", "api", "p1", "side"), ("e2", "db", "p2", "app")):
        for le in ("0.1", "1", "+Inf"):
            out.append({"sid": sid, "target": tgt, "labels": {"__name__": "lat_bucket", "job": job, "instance": tgt,
                                                              "pod": pod, "container": cont, "le": le}})
            sid += 1
    return out


def _ceH01_expr(rhs_matchers=()):
    from promql_ast import Agg, Bin, Call, MSel, Num, Sel
    lhs = Call("histogram_quantile", (Num(0.99), Agg("sum", "by", ("le", "instance"),
                                                       Call("rate", (MSel(Sel("lat_bucket"), 120),)))))
    rhs = Call("histogram_quantile", (Num(0.5), Call("rate", (MSel(Sel("lat_bucket", tuple(rhs_matchers)), 300),))))
    return Agg("sum", "without", ("instance",), Bin("+", lhs, rhs, match=("on", ("instance",)),
                                                    group=("left", ("container",))))


@pytest.mark.parametrize("restrict, want", [(True, {"e1"}), (False, {"e1", "e2"})])
def test_d106_many_side_restricted_through_copied_labels(restrict, want):
    import support
    old = support.MANY_SIDE_INCLUDE_RESTRICT
    support.MANY_SIDE_INCLUDE_RESTRICT = restrict
    try:
        series = _hist_series()
        sp = support.Support(series, {}, 15000)
        S = sp.supp(_ceH01_expr(), support.Con({"container": "side"}, exact=True, exempt={"__name__"}))
        assert {series[i]["target"] for i in S} == want
        case = SimpleNamespace(series=series, recs={}, scrape_ms=15000, expr=_ceH01_expr(),
                               loss={"targets": ["e1"], "event": "scrape_failure", "at_ms": 0})
        assert support.level(case, {"container": "side"})[0] == ("L2" if restrict else "L3")
    finally:
        support.MANY_SIDE_INCLUDE_RESTRICT = old


def test_d106_unmatched_element_carries_no_copied_label():
    """The rhs reads job="api" only, so e2 (job db) has no "one" partner: its failed match is a filter, and without a
    partner it carries no `container`. It is support only for keys without `container` (here the group of e3, whose
    partner has no `container` label), never for `{container="side"}`."""
    import support
    series = _hist_series()
    for le in ("0.1", "1", "+Inf"):
        series.append({"sid": len(series), "target": "e3", "labels": {"__name__": "lat_bucket", "job": "api",
                                                                     "instance": "e3", "pod": "p3", "le": le}})
    sp = support.Support(series, {}, 15000)
    expr = _ceH01_expr((("job", "=", "api"),))
    S = sp.supp(expr, support.Con({"container": "side"}, exact=True, exempt={"__name__"}))
    assert {series[i]["target"] for i in S} == {"e1"}
    S0 = sp.supp(expr, support.Con({}, exact=True, exempt={"__name__"}))
    assert {series[i]["target"] for i in S0} == {"e2", "e3"}
