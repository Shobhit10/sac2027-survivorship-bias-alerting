"""Third T2 review (DECISIONS D100-D105): F_core decision procedure, zero-coverage exclusions, exact class.

- D101 (XC1): an `and`/`unless` gate below a comparison or an entity-local aggregation is inside the pre-threshold
  value: the checker warns (H2, M-vanish) as well as (H2, M-persist). Reproducers: dev campaigns of the exact-class
  property oracle (fuzz/attrib.py), dev_cls2 and dev_cls4.
- D103: functions / aggregations outside the covered whitelist, the zero-coverage constructs and GAP-H
  (`hist_arg:gated`, T2 discharge) are out of F_core.
- D104 (GAP-S2, T2 discharge): the extra scrape metrics of Prometheus 3.15 are scraper-synthetic.
"""
from __future__ import annotations

import os

import subprocess
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
CHECKER = HERE.parent
sys.path.insert(0, str(CHECKER))

from silencecheck.analyzer import ALL_FIXES, CHECKER_FIXES, V14_FIXES  # noqa: E402
from silencecheck.api import classify  # noqa: E402
from silencecheck.config import SCRAPER_BOTH, SCRAPER_DOWN, SCRAPER_SYNTHETIC  # noqa: E402
from silencecheck.core import CORE_AGGS, CORE_EXCLUDED, CORE_FNS  # noqa: E402

IDS = ["instance", "pod"]
PROMTOOL = Path(os.environ.get("SILENCECHECK_PROMTOOL", "promtool"))
DISCHARGE = CHECKER.parent / "_discharge_tests" / "promtool"


def pairs(expr, recs=None, identity=IDS):
    r = classify(expr, recs, identity)
    return r, {tuple(p) for p in r["warn_pairs"]}


# ------------------------------------------------------------------------------------ D101 (XC1) ---
XC1_CASES = [
    # dev_cls2 s12020865: a gate below arithmetic below the comparison (through a recording rule)
    ("fz:r1", [{"record": "fz:r1", "expr": "((q and on(job) count_over_time(g[5m])) * 0.5) > 0.45"}]),
    ("((q and on(job) count_over_time(g[5m])) * 0.5) > 0.45", None),
    # dev_cls4 s12198100: a gate inside an entity-local aggregation below a comparison
    ('(count by (instance) (up and on(job) changes(req_total{code=~"5.."}[10m])) <= 1) and on(instance) '
     '(increase(x_total[2m]) >= 6)', None),
    ("max by (instance) (rate(x_total[5m]) and on(job) g) > 1", None),
    ("(rate(x_total[5m]) unless on(job) (max by (job) (g) < 3)) > 0.5", None),
]


@pytest.mark.parametrize("expr, recs", XC1_CASES)
def test_xc1_gate_inside_pre_threshold_value_warns_h2_m_vanish(expr, recs):
    r, p = pairs(expr, recs)
    assert r["level"] == "L3" and ("H2", "M-vanish") in p, (r["level"], sorted(p))


def test_xc1_is_needed():
    from silencecheck import RecordingIndex
    from silencecheck.analyzer import Analyzer
    from silencecheck.api import warn_pairs
    expr = "((q and on(job) count_over_time(g[5m])) * 0.5) > 0.45"
    for fixes, want in ((CHECKER_FIXES, True), (tuple(f for f in CHECKER_FIXES if f != "XC1"), False)):
        an = Analyzer(IDS, RecordingIndex([]), nonpinning=(), fixes=fixes)
        row = an.analyze(expr)
        assert (("H2", "M-vanish") in {tuple(x) for x in warn_pairs(an, row)}) is want


def test_xc1_in_fix_ids():
    assert "XC1" in V14_FIXES and "XC1" in ALL_FIXES and CHECKER_FIXES == ALL_FIXES + ("CORE",)


# ---------------------------------------------------------------------------------------- D103 ---
OUT = [
    # GAP-H (T2 discharge v14_final.py), incl. the two variants the discharge asked for
    ("histogram_quantile(0.9, rate(lat_bucket[5m]) unless on(le) drop_bucket) > 0.8", None, "hist_arg:gated"),
    ("histogram_quantile(0.9, rate(lat_bucket[5m]) and on(le) keep_bucket) > 0.8", None, "hist_arg:gated"),
    ("histogram_quantile(0.9, rate(r_bucket[5m])) > 1",
     [{"record": "r_bucket", "expr": "x_bucket and on(le) y"}], "hist_arg:gated"),
    ("histogram_quantile(0.9, sum by (instance, job, le) (rate(x_bucket[5m]) and on(le) y)) > 1", None,
     "hist_arg:gated"),
    ("histogram_quantile(0.9, sum by (le) (rate(x_bucket[5m]) * on(instance) group_left(node) node_info)) > 1",
     None, "hist_arg:gated"),
    # functions and aggregations outside the whitelist (no valid final-campaign case)
    ("histogram_count(rate(x[5m])) > 1", None, "fn:histogram_count"),
    ("histogram_fraction(0, 0.5, rate(x_bucket[5m])) > 0.1", None, "fn:histogram_fraction"),
    ("sin(x) > 0", None, "fn:sin"),
    ("mad_over_time(x[5m]) > 1", None, "fn:mad_over_time"),
    ("sort_by_label(x, \"job\") > 1", None, "fn:sort_by_label"),
    ("first_over_time(x[5m]) > 1", None, "fn:first_over_time"),
    # zero-coverage constructs
    ("-deriv(x[5m]) > 1", None, "unary_minus"),
    ('{__name__=~"x|y"} > 1', None, "name_matcher_only"),
    ("hour() > 3", None, "time_fn:no_arg"),
    ("(vector(0) or x) > 1", None, "or:const_lhs"),
    ("x offset -5m > 1", None, "offset:negative"),
]


@pytest.mark.parametrize("expr, recs, tag", OUT)
def test_zero_coverage_constructs_are_out_of_core(expr, recs, tag):
    r = classify(expr, recs, IDS)
    assert r["level"] == "unsupported" and tag in r["out_of_core"], (r["level"], r["out_of_core"])
    assert f"out_of_core:{tag}" in r["unsupported_features"]


@pytest.mark.parametrize("expr", [
    "histogram_quantile(0.9, sum by (le) (rate(lat_bucket[5m]))) > 1",
    "histogram_quantile(0.9, rate(lat_bucket[5m])) > 1",
    'rate(x_total{code!~"5.."}[5m]) > 1',                 # `!~`: trivial variant of `!=` / `=~` (D103)
    "x > -1",                                              # a negative literal is a number, not unary minus
    "(x or y) > 1", "x > 1 or y > 1",                      # telemetry `or` with equal shape (D100)
    "hour(timestamp(up)) > 3", "x offset 5m > 1", '{__name__="x"} > 1',
])
def test_in_core_controls(expr):
    r = classify(expr, None, IDS)
    assert r["level"] != "unsupported" and not r["out_of_core"], (r["level"], r["out_of_core"])


def test_whitelists_are_the_final_campaign_coverage():
    assert len(CORE_FNS) == 47 and "scalar" not in CORE_FNS and "histogram_fraction" not in CORE_FNS
    assert CORE_AGGS == {"sum", "count", "min", "max", "avg", "stddev", "stdvar", "group"}
    for t in ("unary_minus", "name_matcher_only", "time_fn:no_arg", "or:const_lhs", "offset:negative",
              "hist_arg:gated"):
        assert t in CORE_EXCLUDED


# ---------------------------------------------------------------------------------- D104 (GAP-S2) ---
BODY_OR = "min by (job) (scrape_body_size_bytes or rate(req_total[5m])) > 100"


def test_gap_s2_extra_scrape_metrics_are_scraper_synthetic():
    assert "scrape_body_size_bytes" in SCRAPER_DOWN
    assert {"scrape_timeout_seconds", "scrape_sample_limit"} <= SCRAPER_BOTH
    assert {"up", "scrape_body_size_bytes", "scrape_timeout_seconds", "scrape_sample_limit"} <= SCRAPER_SYNTHETIC
    r, p = pairs(BODY_OR)
    assert r["level"] == "L3" and ("H3", "M-persist") in p, (r["level"], sorted(p))


@pytest.mark.skipif(not (PROMTOOL.exists() and (DISCHARGE / "v14_scrape_body_size_or.yml").exists()),
                    reason="promtool or the discharge scenario not available")
def test_gap_s2_discharge_scenario_confirms():
    p = subprocess.run([str(PROMTOOL), "test", "rules", "v14_scrape_body_size_or.yml"], cwd=DISCHARGE,
                       capture_output=True, text=True, timeout=120)
    assert p.returncode == 0, p.stdout[-600:] + p.stderr[-600:]
