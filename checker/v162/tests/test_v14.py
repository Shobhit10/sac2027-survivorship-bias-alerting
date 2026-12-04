"""v1.4 regression tests: the core fragment F_core and the fixes of the convergence loop against the differential
fuzzer (rq2_theory/F_CORE.md; checker/fuzz/FUZZ_REPORT.md "Convergence"; DECISIONS D83-D92).

Part 1: every minimised fuzzer counterexample (counterexamples/<campaign>/index.json, campaigns in REGRESSION) is
warned with its (class, manifestation) by the checker entry point, or is outside F_core (unsupported,
`out_of_core:<construct>`); its promtool scenario still confirms the hazard. Part 2: hand-written reproducers,
one per fix, fail without that fix (ablation). Part 3: the F_core boundary.
"""
from __future__ import annotations

import os

import json
import subprocess
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
CHECKER = HERE.parent
sys.path.insert(0, str(CHECKER))

from silencecheck import Analyzer, RecordingIndex, classify  # noqa: E402
from silencecheck.analyzer import ALL_FIXES, CHECKER_FIXES, V14_FIXES  # noqa: E402
from silencecheck.core import CORE_EXCLUDED  # noqa: E402

FUZZ = CHECKER.parent / "fuzz"
CE_DIR = FUZZ / "counterexamples"
PROMTOOL = Path(os.environ.get("SILENCECHECK_PROMTOOL", "promtool"))
# the v1.2 smoke and v1.3 main campaigns and the F_core iterations (FUZZ_REPORT.md "Convergence")
REGRESSION = ["smoke_v12", "main_v13", "core_it0", "core_it1", "core_it2", "core_it3", "core_it4", "core_it5", "core_it6",
              "final_v14_attempt1_shrink", "final_v14_attempt2",
              "final_v14_attempt3", "final_v14_attempt4", "final_v14_attempt5", "final_v14_attempt6",
              "final_v14"]


def _items():
    out = []
    for camp in REGRESSION:
        idx = CE_DIR / camp / "index.json"
        if not idx.exists():
            continue
        for it in json.loads(idx.read_text(encoding="utf-8"))["items"]:
            out.append((camp, it))
    return out


ITEMS = _items()


def _identity(camp, it):
    text = (CE_DIR / camp / it["file"]).read_text(encoding="utf-8")
    if 'container="' in text:
        return {"identity": ["instance", "pod", "container"], "nonpinning": ["container"]}
    return {"identity": ["instance", "pod"], "nonpinning": []}


def _recs(it):
    return [{"record": r["record"], "expr": r["expr"], **({"labels": r["labels"]} if r.get("labels") else {})}
            for r in it.get("recs") or []]


# --------------------------------------------------------- part 1: the minimised counterexamples ---
@pytest.mark.parametrize("camp, it", ITEMS, ids=[f"{c}-{it['name']}" for c, it in ITEMS])
def test_fuzzer_counterexample_is_warned_or_out_of_core(camp, it):
    r = classify(it["expr"], _recs(it), _identity(camp, it))
    if r["out_of_core"]:
        assert r["level"] == "unsupported"
        assert {f"out_of_core:{t}" for t in r["out_of_core"]} <= set(r["unsupported_features"])
        return
    pairs = {tuple(p) for p in r["warn_pairs"]}
    want = [p for p in pairs if p[1] == it["m"] and it["class"] in ("?", p[0])]
    assert want, (it["expr"], it["class"], it["m"], r["level"], sorted(pairs))


@pytest.mark.skipif(not PROMTOOL.exists(), reason="promtool not available")
@pytest.mark.parametrize("camp, it", ITEMS, ids=[f"{c}-{it['name']}" for c, it in ITEMS])
def test_fuzzer_counterexample_promtool_scenario_confirms(camp, it):
    p = subprocess.run([str(PROMTOOL), "test", "rules", it["file"]], cwd=CE_DIR / camp, capture_output=True,
                       text=True, timeout=120)
    assert p.returncode == 0, p.stdout[-600:] + p.stderr[-600:]


# ------------------------------------------------------------ part 2: one reproducer per fix (ablation) ---
def run(expr, recs=(), fixes=ALL_FIXES, identity=("instance", "pod")):
    recs = [dict(r, rule_id=f"rec{i}", source_key="test", source_repo="test", file_path="test.yaml")
            for i, r in enumerate(recs)]
    an = Analyzer(identity, RecordingIndex(recs), nonpinning=(), fixes=fixes)
    row = an.analyze(expr, "test", "test", "test.yaml")
    from silencecheck.api import warn_pairs
    return row, {tuple(p) for p in warn_pairs(an, row)}


FIX_CASES = [
    # FN1 (D86, A29): a failed vector match is a filter; the pooled group can vanish (M-vanish)
    ("FN1", "max (g + rate(x_total[1m]))", ("H3", "M-vanish")),
    ("FN1", "sum (q{job!=\"db\"} / q)", ("H3", "M-vanish")),
    ("FN1", "count by (job) (rate(y_total[5m]) / on(instance) group_left() g offset 5m)", ("H3", "M-vanish")),
    # FN2 (D87): clamp_max/clamp bound the value from above; round(x, t) rounds down to a multiple of t
    ("FN2", "sum by (job) (clamp_max(rate(x_total[5m]) + 2, 0.05)) > 0.09", ("H3", "M-persist")),
    ("FN2", "sum by (job) (clamp(rate(x_total[5m]) + 2, 1, 1.5)) > 1.9", ("H3", "M-persist")),
    ("FN2", "sum by (job) (round(rate(x_total[5m]) + 3, 10)) > 2", ("H3", "M-persist")),
    # FN3 (D88): a partner in the vector threshold makes the output vanish while X persists (M-persist)
    ("FN3", "max by (job) (rate(y_total[5m])) < on(job) group_left() min by (job) (q)", ("H3", "M-persist")),
    # FK2 (D89): a keyed operand's key vanishes; the label-less fallback is another element (M-vanish)
    ("FK2", "(sum by (job) (rate(x_total[5m]) >= 0.05) or vector(1)) > 3.5", ("H3", "M-vanish")),
    ("FK2", "(sum by (job) ((rate(x_total[5m]) / 100) >= 0.09) or vector(0)) < 0.3", ("H3", "M-vanish")),
    # FN6 (D90): the fallback does not hide the operand's identity labels from a pooling aggregation
    ("FN6", "(count without (instance, pod) (g or vector(0)) * 5) > 10", ("H3", "M-persist")),
    # FN8 (D91): the divisor's fallback alone is active while the numerator survives (M-fallback)
    ("FN8", "((sum by () (rate(x_total[5m])) or vector(0)) / (sum by () (rate(y_total[5m])) or vector(1))) < 0.012",
     ("H3", "M-fallback")),
    # FN11 (D92): a gate side with an unpinned join partner closes the gate (H2)
    ("FN11", "scrape_samples_scraped and (rate(y_total[5m] offset 1m) / on(job) group_left() rate(req_total[5m]))",
     ("H2", "M-persist")),
    # FN12 (D93): a per-target group is the output; an unpinned gate removes its elements (M-vanish)
    ("FN12", "max by (pod) (present_over_time(g[5m]) and on(job) rate(lat_bucket[5m]))", ("H3", "M-vanish")),
    # FN13 (D94): the fallback element of the `unless` side appears when its branch empties (H2)
    ("FN13", "histogram_quantile(0.99, sum by (le) (rate(lat_bucket[5m]))) unless "
             "(rate(x_total{job=\"api\"}[10m]) or on() vector(0))", ("H2", "M-persist")),
    # FN14 (D95): the constant element of `or on()` is dropped when the gated branch gains one (smoke_v12 ceA58)
    ("FN14", "(avg_over_time(scrape_samples_scraped[5m]) unless on(instance, job, pod) q) or on() vector(1)",
     ("H2", "M-persist")),
    ("FN14", "(((rate(y_total[1m]) or on() vector(0)) unless on(job) rate(lat_bucket[5m])) or on() vector(1)) > 0.5",
     ("H3", "M-persist")),
    # FN15 (D96): the inner fallback (0) always provides the element; the outer one (1) never applies
    ("FN15", "((histogram_quantile(0.9, sum by (le) (rate(lat_bucket[2m]))) or vector(0)) or vector(1)) > 0.9",
     ("H3", "M-fallback")),
    # FN16 (D97): the `or on()` constant appears in the pooled group when the keyed branch empties (M-persist)
    ("FN16", "min without (pod) (sum by (pod) (increase(lat_count[2m]) > 60) or on() vector(0)) >= 108",
     ("H3", "M-persist")),
]


@pytest.mark.parametrize("fix, expr, pair", FIX_CASES, ids=[f"{f}-{i}" for i, (f, _e, _p) in enumerate(FIX_CASES)])
def test_fix_warns_and_is_needed(fix, expr, pair):
    """The fixes are calculus fixes: tested without CORE (some reproducers left F_core later at the cap, D98)."""
    row, pairs = run(expr)
    assert row["best_effort_level"] == "L3" and pair in pairs, (row["level"], sorted(pairs), row["direction_path"])
    _row, without = run(expr, fixes=tuple(f for f in ALL_FIXES if f != fix))
    assert pair not in without


@pytest.mark.parametrize("expr", [
    "(histogram_quantile(0.99, sum by (le) (rate(lat_bucket[10m]))) or vector(1)) < 0.826",
    "(sum by (job) (sum by (le) (rate(lat_bucket[5m]))) or vector(0)) > 1.87",
    "(sum by (job) (avg by (instance) (rate(err_total[5m]))) or vector(0)) > 0.075",
    "(sum by (job) (max without (job) (last_over_time(q[5m]))) or vector(0)) > 1",
    "(sum by (instance) (avg without (instance) (min without (pod) (rate(x_total[5m])))) or vector(1)) > 2.5",
])
def test_fk2_label_less_operands_keep_m_fallback(expr):
    """D89: the fallback stands in where the operand's elements carry no labels (core_it1, core_it2)."""
    row, pairs = run(expr)
    assert ("H3", "M-fallback") in pairs, (row["level"], sorted(pairs))


def test_v14_fix_ids():
    assert set(V14_FIXES) == {"FN1", "FN2", "FN3", "FK2", "FN6", "FN8", "FN11", "FN12", "FN13", "FN14", "FN15", "FN16"} | set(V14_FIXES)
    assert CHECKER_FIXES == ALL_FIXES + ("CORE",) and "CORE" not in ALL_FIXES


@pytest.mark.parametrize("expr", [
    # v1.6 re-baseline (XS1): `sum(rate(x_total[5m]) / rate(x_total[5m] offset 5m)) > 1` moved to test_v16.py: the
    # offset window does not contain the current one, so the match of the same selector can fail (R4)
    "sum(rate(x_total[5m]) / rate(x_total[5m]) * 2) > 1",             # same selectors and windows: no failed match
    "max(rate(x_total[5m]))",                                       # no join, no filter: total loss only
    "sum by (job) (clamp_max(rate(x_total[5m]), 5)) < 0",           # nothing below 0 (C3)
])
def test_fix_controls_stay_quiet(expr):
    row, pairs = run(expr)
    assert ("H3", "M-vanish") not in pairs, (row["level"], sorted(pairs))


# ------------------------------------------------------------------------ part 3: the F_core boundary ---
OUT_OF_CORE = [
    ("x > 1 and on() y", [], "set:and:on()"),
    ("x > 1 unless on() y", [], "set:unless:on()"),
    ("x * on() group_left y > 1", [], "match:on()"),
    ("x > scalar(sum(y))", [], "fn:scalar"),
    ("clamp_max(x, scalar(sum(y))) > 1", [], "param_nonconst:clamp"),
    ("round(x, scalar(sum(y))) > 1", [], "param_nonconst:round"),
    ("(sum(a) or sum by (job) (b)) > 1", [], "or:label_different"),
    ("absent(up{job=\"a\"}) or up{job=\"a\"} == 0", [], "or:label_different"),
    ("(a or on(job) b) > 1", [], "or:on"),
    ("(a or on() b) > 1", [], "or:on()"),
    ("(a or ignoring(code) b) > 1", [], "or:ignoring"),
    ("hour(x > 1)", [], "time_fn:over_condition"),
    ("x / y < 0.1 and predict_linear(y[1h], 3600) < 0", [], "predict_linear:gate"),
    ("sum by (pod) (x:rate) > 10", [{"record": "x:rate", "expr": "rate(x_total[5m])", "labels": {"pod": "all"}}],
     "rec_static_identity_label"),
    # moved out of F_core at the cap of the convergence loop (core_it6 ceA01, D98)
    ("(min (up) > 0.75) unless absent(req_total)", [], "scrape_synthetic_value:absent_only"),
    # moved out of F_core at the cap (first final campaign, D98)
    ("rate(y_total[5m]) < on(pod) group_left() min by (pod) (rate(req_total[5m]) and on(job) q)", [],
     "cmp:vector_threshold:filtered"),
    # moved out of F_core at the cap (second final campaign, D98)
    ("clamp_max(rate(x_total[5m]) and on(job) histogram_quantile(0.5, sum by (le, job) (rate(lat_bucket[5m]))), 5) "
     "/ q offset 5m", [], "cond_under_join:no_cmp_above"),
    ("(node_hwmon_temp_alarm != 0) * on (instance) group_left (nodename) node_uname_info", [],
     "cond_under_join:no_cmp_above"),
    ("(max_over_time(q[5m]) + (g and on(job) rate(lat_bucket[5m]))) unless on(instance, pod) increase(err_total[10m])",
     [], "cond_under_join:no_cmp_above"),          # under a gate at the top (fourth final campaign)
    # moved out of F_core at the cap (third final campaign, D98); identity = {instance, pod}
    ("(sum without (job) (min without (instance, pod) (increase(y_total[5m]))) or vector(0)) > 10", [],
     "or:const_fallback:maybe_unlabelled"),
    ("((avg by (job) (rate(err_total{job=\"api\"}[2m] offset 1m)) < 4.39) or vector(0)) * 100", [],
     "cond_under_or_under_op:no_cmp_above"),
    # moved out of F_core at the cap (fifth final campaign, D98)
    ("count by (job) (rate(x_total[2m])) unless on(job) (stddev_over_time(up{job=\"api\"}[10m]) unless on(instance) "
     "changes(req_total[5m]))", [], "set:synthetic_vs_scraped"),
    ("min by (container) (max_over_time(g[2m]) / on(job) group_left() count by (job) (g))", [],
     "join_under_aggregation:same_leaves_pooled_partner"),
    # moved out of F_core at the cap (sixth final campaign, D98)
    ("(sum by (job, instance) ((g > 0.5) or on() vector(0)) or vector(1)) > 0.9", [], "or:const_fallback:on()"),
    ("rate(x_total[5m]) > 1 or on() vector(0)", [], "or:const_fallback:on()"),
    ("((histogram_quantile(0.9, sum by (le) (rate(lat_bucket[2m]))) or vector(0)) or vector(1)) > 0.9", [],
     "or:const_fallback:nested"),
]


# B1 (release v1.6.1): the entry-point verdict under each identity contract, explicitly (before: under the
# environment's contract, with the "def"-only exception `or tag == "or:const_fallback:maybe_unlabelled"`). Every
# (tag, contract) is out of F_core (unsupported, `out_of_core:<tag>`) except the two listed here, which are in F_core:
# - "def" + or:const_fallback:maybe_unlabelled: the tag needs every identity label dropped; under "def" `node`,
#   `container`, ... remain after `without (instance, pod)` / `without (job)`;
# - "exp" + rec_static_identity_label: the static label `pod` is not an identity label of contract (iii)
#   (I = {instance, job}); `sum by (pod)` pools all targets of x:rate, an L3 rule (H3, M-persist).
IN_CORE_UNDER = {("def", "or:const_fallback:maybe_unlabelled"): None,
                 ("exp", "rec_static_identity_label"): ("L3", [["H3", "M-persist"]])}


@pytest.mark.parametrize("contract", ["def", "exp"])
@pytest.mark.parametrize("expr, recs, tag", OUT_OF_CORE, ids=[t for _e, _r, t in OUT_OF_CORE])
def test_out_of_core_is_unsupported(expr, recs, tag, contract):
    assert tag in CORE_EXCLUDED
    r = classify(expr, recs, ("instance", "pod"))
    assert r["level"] == "unsupported" and f"out_of_core:{tag}" in r["unsupported_features"], r["unsupported_features"]
    assert r["warn_pairs"] == []
    # the calculus still analyses the rule (best effort, D84)
    assert tag in run(expr, recs, fixes=ALL_FIXES)[0]["out_of_core"]
    rc = classify(expr, recs, contract=contract)
    if (contract, tag) in IN_CORE_UNDER:
        assert rc["level"] != "unsupported" and rc["out_of_core"] == [], rc["unsupported_features"]
        want = IN_CORE_UNDER[(contract, tag)]
        if want is not None:
            assert (rc["level"], rc["warn_pairs"]) == want
    else:
        assert rc["level"] == "unsupported" and f"out_of_core:{tag}" in rc["unsupported_features"], \
            (contract, rc["unsupported_features"])


# B1 (release v1.6.1): K8 (recording-rule static identity label) follows the contract's identity set, so the
# construct keeps entry-point coverage under contract (iii) too ("job"/"instance" are identity labels there).
@pytest.mark.parametrize("contract, lab, want", [
    ("def", "pod", "unsupported"), ("exp", "pod", "L3"),
    ("def", "instance", "unsupported"), ("exp", "instance", "unsupported"),
    ("def", "job", "L3"), ("exp", "job", "unsupported"),
])
def test_rec_static_identity_label_follows_the_contract(contract, lab, want):
    recs = [{"record": "x:rate", "expr": "rate(x_total[5m])", "labels": {lab: "all"}}]
    r = classify(f"sum by ({lab}) (x:rate) > 10", recs, contract=contract)
    assert r["level"] == want, (r["level"], r["unsupported_features"])
    tagged = "out_of_core:rec_static_identity_label" in r["unsupported_features"]
    assert tagged == (want == "unsupported"), r["unsupported_features"]
    if want == "L3":
        assert r["warn_pairs"] == [["H3", "M-persist"]]


@pytest.mark.parametrize("contract", ["def", "exp"])
@pytest.mark.parametrize("expr, recs", [
    ("sum by (job) (rate(x_total[5m])) / on(job) group_left sum by (job) (rate(y_total[5m])) > 0.1", []),
    ("(sum(rate(x_total[5m])) or vector(0)) > 1", []),
    ("(sum by (job) (rate(x_total[5m])) or vector(0)) > 1", []),
    ("x > 1 and on(job) y", []),
    ("x > 1 unless on(job) (round(up) == 1)", []),
    ("(sum by (job) (rate(a_total[5m])) or sum by (job) (rate(b_total[5m]))) < 1", []),
    ("hour(x) > 3", []),
    ("time() - max by (job) (timestamp(x)) > 300", []),
    ("predict_linear(x[1h], 3600) < 10", []),
    ("clamp_max(rate(x_total[5m]), 2) > 1", []),
    ("sum by (pod) (x:rate) > 10", [{"record": "x:rate", "expr": "rate(x_total[5m])", "labels": {"team": "a"}}]),
    ("(x and on(job) y) / q > 5", []),
    ("(x > 5) * 2", []),
])
def test_in_core_stays_supported(expr, recs, contract):
    # B1 (release v1.6.1): explicit contract (before: the environment's); `sum by (pod) (x:rate)` with the static
    # label `team` is L2-only under "def" and L3 under "exp", in F_core under both
    r = classify(expr, recs, contract=contract)
    assert r["level"] != "unsupported" and r["out_of_core"] == [], r["unsupported_features"]
