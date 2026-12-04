"""v1.6.2 regression tests (release candidate; checker/v162/DECISIONS_v162.md D128-D130): the B4 defects D1-D3 of
checker/v161_release (DEFECTS.md and B4 rules 71011518, 71017357). Per defect: the minimal reproducer under both
identity contracts, at least three near-variants, a guard that must stay unwarned, the single-fix ablation (removing the
tag gives back the v1.6.1 verdict) and the promtool confirmation (scenarios/v162/*, promtool 3.15.0).
"""
import os
import subprocess
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
V162 = HERE.parent
CHECKER = V162.parent
sys.path.insert(0, str(V162))

from silencecheck import classify  # noqa: E402
from silencecheck.analyzer import ALL_FIXES, CHECKER_FIXES, V162_FIXES, Analyzer  # noqa: E402
from silencecheck.api import recording_index, warn_pairs  # noqa: E402

PROMTOOL = Path(os.environ.get("SILENCECHECK_PROMTOOL", "promtool"))
SCEN = V162 / "scenarios" / "v162"
BOTH = ("def", "exp")
GEN = {"identity": ["instance", "pod"], "nonpinning": []}       # the fuzz generator's explicit identity (B4 "gen")
FB_H3, FB_H2 = ("H3", "M-fallback"), ("H2", "M-fallback")
NO_XA1 = ("XA1",)   # D132 subsumes D2 under "def": the D2 tests isolate XW1 by also removing XA1


def run(expr, contract=None, identity=None, drop=()):
    """(level, warn pairs) through the API configuration, optionally with fix tags removed (ablation)."""
    r = classify(expr, None, identity, contract=contract, with_assurance=False)
    if not drop:
        return r["level"], {tuple(p) for p in r["warn_pairs"]}
    cfg = r["identity_config"]
    an = Analyzer(cfg["identity"], recording_index(None, {}), nonpinning=cfg["nonpinning"],
                  instance_relabelled=cfg["instance_relabelled"], fixes=tuple(f for f in CHECKER_FIXES if f not in drop),
                  composite=cfg["composite"] or None)
    row = an.analyze_rule({"expr": expr, "labels": {}})
    return row["level"], {tuple(p) for p in warn_pairs(an, row)}


def test_fix_tags():
    assert V162_FIXES[:3] == ("XG1", "XW1", "XV1") and ALL_FIXES[-len(V162_FIXES):] == V162_FIXES
    assert CHECKER_FIXES == ALL_FIXES + ("CORE",)


# ------------------------------------------- D1 / XG1: fallback over a group by non-guaranteed labels ---
D1_REPRO = "(sum by (team) (q) or vector(0)) > 1"
D1_GROUP = "(group by (team) (q) or vector(0)) > 0.5"           # v1.6.1: deletion-safe (rule-level miss)
D1_GATE = "(sum by (team) (x) or vector(0)) < 5 and sum(y) > 5"  # R5 shape with a grouping


@pytest.mark.parametrize("contract", BOTH)
def test_d1_minimal_reproducers(contract):
    lv, p = run(D1_REPRO, contract)
    assert lv == "L3" and {FB_H3, ("H3", "M-persist")} <= p, (lv, p)
    lv, p = run(D1_GROUP, contract)
    assert lv == "L3" and FB_H3 in p, (lv, p)
    lv, p = run(D1_GATE, contract)
    assert lv == "L3" and {FB_H2, ("H2", "M-persist")} <= p, (lv, p)


@pytest.mark.parametrize("contract", BOTH)
@pytest.mark.parametrize("expr, want", [
    # other grouping labels that need not be present
    ("(sum by (code) (rate(req_total[5m])) or vector(0)) > 1", FB_H3),
    ("(max by (cluster, team) (q) or vector(0)) > 1", FB_H3),
    ("(count by (team) (q) or vector(0)) > 0.5", FB_H3),
    # other constants and comparison directions: the fallback value violates the comparison
    ("(sum by (team) (q) or vector(2)) > 3", FB_H3),
    ("(sum by (team) (q) or vector(1)) < 0.5", FB_H3),
    ("(sum by (team) (q) or vector(0)) >= 1", FB_H3),
])
def test_d1_variants_warn_m_fallback(expr, want, contract):
    lv, p = run(expr, contract)
    assert lv == "L3" and want in p, (lv, p)


@pytest.mark.parametrize("contract", BOTH)
@pytest.mark.parametrize("expr", [
    "(sum by (team) (q) or vector(5)) > 1",          # the fallback value satisfies the comparison: no resolution
    "(sum by (job) (q) or vector(0)) > 1",           # `job` is on every scraped series: keyed
    "(sum by (instance) (q) or vector(0)) > 1",      # an identity label of both contracts: keyed
])
def test_d1_guards_no_m_fallback(expr, contract):
    _lv, p = run(expr, contract)
    assert FB_H3 not in p and FB_H2 not in p, p


def test_d1_pod_follows_the_contract():
    """`pod` is an identity label of the original contract only. Under the C1a reading of "def" (XA1 removed) it is
    guaranteed, so XG1 keeps the group keyed; v1.6.2 D132 (XA1) adds the reading in which the series lack `pod`
    (conformance_v2 CV-1/CV-3), so "def" now warns (H3, M-fallback) as contract (iii) does."""
    assert run("(sum by (pod) (q) or vector(0)) > 1", "def", drop=NO_XA1) == ("L2-only", set())
    for con in BOTH:
        lv, p = run("(sum by (pod) (q) or vector(0)) > 1", con)
        assert lv == "L3" and FB_H3 in p


@pytest.mark.parametrize("contract", BOTH)
@pytest.mark.parametrize("expr", [
    # added at resume: other aggregations, `!=`, and a negative constant with `>` (v1.6.1: deletion-safe)
    "(avg by (team) (q) or vector(0)) > 1",
    "(sum by (team) (q) or vector(0)) != 0",
    "(min by (code) (q) or vector(-5)) > -1",
])
def test_d1_more_variants(expr, contract):
    lv, p = run(expr, contract)
    assert lv == "L3" and FB_H3 in p, (lv, p)
    assert FB_H3 not in run(expr, contract, drop=("XG1",))[1]                # v1.6.1 missed it


@pytest.mark.parametrize("contract", BOTH)
def test_d1_without_form_and_absence_consequence(contract):
    # `without` counterpart: the output keeps `job` (on every scraped series), so it is keyed; XG1 does not apply
    w = "(sum without (instance, pod) (q) or vector(0)) > 1"
    assert run(w, contract) == run(w, contract, drop=("XG1",)) and FB_H3 not in run(w, contract)[1]
    # documented consequence (D128): the label-less reading fires on total absence through the fallback
    a = "(sum by (team) (q) or vector(0)) < 1"
    assert run(a, contract) == ("absence-firing", set())
    assert run(a, contract, drop=("XG1",)) == ("deletion-safe", set())          # the v1.6.1 verdict


@pytest.mark.parametrize("contract", BOTH)
def test_d1_ablation_and_controls(contract):
    assert run(D1_GROUP, contract, drop=("XG1",)) == ("deletion-safe", set())        # the v1.6.1 verdict
    assert FB_H3 not in run(D1_REPRO, contract, drop=("XG1",))[1]
    assert FB_H2 not in run(D1_GATE, contract, drop=("XG1",))[1]
    for ctl in ("(sum(q) or vector(0)) > 1", "(group(q) or vector(0)) > 0.5"):        # unchanged controls
        assert run(ctl, contract) == run(ctl, contract, drop=("XG1",)) and FB_H3 in run(ctl, contract)[1]


# ---------------------------------------- D2 / XW1: `without (instance, pod)` partner, original contract ---
D2_REPRO = "(x + on(job) group_left() max without (instance, pod) (g)) > 1"


def test_d2_minimal_reproducer_both_contracts():
    lv, p = run(D2_REPRO, "def")
    assert lv == "L3" and {("H3", "M-vanish"), ("H2", "M-vanish"), ("H3", "M-persist")} <= p, p
    lv, p = run(D2_REPRO, "exp")              # contract (iii) and the generator identity were already right
    assert lv == "L3" and {("H3", "M-vanish"), ("H3", "M-persist")} <= p, p
    assert {("H3", "M-vanish"), ("H3", "M-persist")} <= run(D2_REPRO, identity=GEN)[1]


@pytest.mark.parametrize("expr, want", [
    ("x > on(job) group_left() sum without (instance, pod) (y)", ("H3", "M-persist")),
    ("(x / on(job) group_left() avg without (instance, pod, container) (g)) > 1", ("H3", "M-vanish")),
    ("(x + on(job) group_left() floor(sum without (instance, pod) (g))) > 1", ("H3", "M-vanish")),
    ("(rate(x_total[5m]) * on(job) group_left() (max without (instance, pod) (g) * 2)) > 1", ("H3", "M-vanish")),
])
def test_d2_variants_original_contract(expr, want):
    lv, p = run(expr, "def")
    assert lv == "L3" and want in p, (lv, p)
    assert want in run(expr, "def", drop=NO_XA1)[1]                       # XW1 alone (D129)
    assert want in run(expr, "def", drop=("XW1",))[1]                     # XA1 alone (D132) covers it too
    assert want not in run(expr, "def", drop=("XW1",) + NO_XA1)[1]        # v1.6.1 missed it


def test_d2_without_matches_by_partner():
    """The H3 pairs of a `without (instance, pod)` partner equal those of the same partner written `by (job)`."""
    by = "(x + on(job) group_left() max by (job) (g)) > 1"
    h3 = lambda p: {q for q in p if q[0] == "H3"}  # noqa: E731
    assert h3(run(D2_REPRO, "def")[1]) == h3(run(by, "def")[1])


D2_MORE = [  # added at resume: other `without` label sets, other constants and comparison directions
    ("(x - on(job) group_left() max without (instance, pod) (g)) < 0.5", ("H3", "M-vanish")),
    ("(x + on(job) group_left() max without (instance) (g)) > 1", ("H3", "M-vanish")),
    ("(x * on(job) group_left() min without (instance, pod) (g)) >= 10", ("H3", "M-vanish")),
]


@pytest.mark.parametrize("expr, want", D2_MORE)
def test_d2_more_variants_original_contract(expr, want):
    lv, p = run(expr, "def")
    assert lv == "L3" and want in p, (lv, p)
    assert want in run(expr, "def", drop=NO_XA1)[1] and want in run(expr, "def", drop=("XW1",))[1]
    assert want not in run(expr, "def", drop=("XW1",) + NO_XA1)[1]        # v1.6.1 missed it


@pytest.mark.parametrize("expr, want", D2_MORE + [
    ("x > on(job) group_left() sum without (instance, pod) (y)", ("H3", "M-persist")),
    ("(x + on(job) group_left() floor(sum without (instance, pod) (g))) > 1", ("H3", "M-vanish"))])
def test_d2_variants_declared_contract_unchanged(expr, want):
    """Contract (iii) already read these partners as pooled: XW1 changes nothing there."""
    lv, p = run(expr, "exp")
    assert lv == "L3" and want in p and run(expr, "exp") == run(expr, "exp", drop=("XW1",)), (lv, p)


@pytest.mark.parametrize("without, by", [
    ("x > on(job) group_left() sum without (instance, pod) (y)", "x > on(job) group_left() sum by (job) (y)"),
    ("(x * on(job) group_left() min without (instance, pod) (g)) >= 10",
     "(x * on(job) group_left() min by (job) (g)) >= 10"),
])
def test_d2_more_without_matches_by_partner(without, by):
    h3 = lambda p: {q for q in p if q[0] == "H3"}  # noqa: E731
    assert h3(run(without, "def")[1]) == h3(run(by, "def")[1])
    assert run(by, "def") == run(by, "def", drop=("XW1",))                  # `by (job)` partners are unaffected


@pytest.mark.parametrize("contract", BOTH)
@pytest.mark.parametrize("expr", [
    # added at resume (XW1 refinement after B2): a `without` partner or kept side that still carries `instance`
    # (attached to every scraped series) is per-target; XW1 must not add the pooled reading (corpus shape of the
    # kube-prometheus client-certificate alerts, and two reductions)
    'histogram_quantile(0.01, sum without (namespace, service, endpoint) (rate(apiserver_client_certificate_expiration_'
    'seconds_bucket{job="apiserver"}[5m]))) < 604800 and on(job, cluster, instance) '
    'apiserver_client_certificate_expiration_seconds_count{job="apiserver"} > 0',
    "sum without (endpoint) (x) > 1 and on(instance) y > 0",
    "(x + on(job) group_left() max without (pod) (g)) > 1",
])
def test_d2_guard_output_keeps_instance(expr, contract):
    # XW1 itself (XA1 removed, which adds the reading without C1a under "def" on its own: D132 tests below)
    assert run(expr, contract, drop=NO_XA1) == run(expr, contract, drop=("XW1",) + NO_XA1)
    assert ("H3", "M-vanish") not in run(expr, contract, drop=NO_XA1)[1]


@pytest.mark.parametrize("contract", BOTH)
@pytest.mark.parametrize("expr", [
    # gated / "many" (kept) sides are not changed by XW1 (B4 re-run at resume: A_core v2c reads them as pinned too)
    '(avg without (instance) (rate(req_total{code=~"5.."}[5m])) > 5) and on(job) (g < 1)',
    "(sum without (instance, job) (count_over_time(up[2m])) > 1) and on(pod) rate(err_total[10m])",
])
def test_d2_kept_side_unchanged(expr, contract):
    assert run(expr, contract) == run(expr, contract, drop=("XW1",))


def test_d2_ablation_and_guard():
    assert run(D2_REPRO, "def", drop=("XW1",) + NO_XA1) == ("L3", {("H2", "M-vanish"), ("H3", "M-persist")})  # v1.6.1
    # guard: a partner pinned to the carrier's target (match on `instance`) stays a per-target partner only
    g = "(x + on(instance) group_left() max without (pod) (g)) > 1"
    assert run(g, "def") == run(g, "def", drop=("XW1",))
    assert run(g, "def", drop=NO_XA1) == run(g, "def", drop=("XW1",) + NO_XA1)


# ----------------------------------- D3 / XV1: fallback-held operand against a vector threshold ---
D3_REPRO = "(sum(x) or vector(0)) < sum(y)"
B4_RULES = [  # the two unresolved E2 rules of B4 (seeds 71011518, 71017357), verbatim (generator identity)
    "(histogram_quantile(0.99, sum by (le) (rate(lat_bucket[5m] offset 1m))) or vector(0)) < on(job) group_left() "
    "(avg by (job) (min (increase(y_total[10m]))) * 1)",
    "(sum by (pod) (10 * max (histogram_quantile(0.9, sum by (le) (rate(lat_bucket[5m]))))) or vector(0)) < on(pod) "
    "group_left() max by (pod) (sum by () (increase(y_total[10m])))",
]


@pytest.mark.parametrize("contract", BOTH)
def test_d3_minimal_reproducer(contract):
    lv, p = run(D3_REPRO, contract)
    assert lv == "L3" and {FB_H3, ("H3", "M-persist")} <= p, p
    assert FB_H3 not in run(D3_REPRO, contract, drop=("XV1",))[1]          # v1.6.1 missed it


@pytest.mark.parametrize("expr", B4_RULES)
def test_d3_b4_rules_now_warn_m_fallback(expr):
    assert FB_H3 in run(expr, identity=GEN)[1]
    assert FB_H3 not in run(expr, identity=GEN, drop=("XV1",))[1]


@pytest.mark.parametrize("contract", BOTH)
@pytest.mark.parametrize("expr, warn", [
    ("(sum by (job) (x) or vector(0)) < on(job) sum by (job) (y)", False),   # keyed operand: no fallback element
    ("(sum(x) or vector(0)) <= sum(y)", False),     # 0 <= y >= 0 always holds: no resolution through the fallback
    ("(sum(x) or vector(0)) < 5", False),            # constant threshold: the fallback keeps it firing
    ("(sum(rate(x_total[5m])) or vector(0)) < sum(rate(y_total[5m]))", True),
    ("(max(x) or vector(0)) < max(y)", True),
    ("(sum(x) or vector(0)) != sum(y)", True),
])
def test_d3_variants(expr, warn, contract):
    assert (FB_H3 in run(expr, contract)[1]) == warn, run(expr, contract)


@pytest.mark.parametrize("contract", BOTH)
def test_d3_unchanged_where_v161_already_warned(contract):
    for e in ("(sum(x) or vector(1)) < sum(y)", "(sum(x) or vector(0)) > sum(y)"):
        assert run(e, contract) == run(e, contract, drop=("XV1",)) and FB_H3 in run(e, contract)[1]


# ------------- D132 / XA1: the legacy contract without premise C1a (conformance_v2 CV-3; CV-1 and CV-2 under def) ---
def test_xa1_tag():
    assert V162_FIXES[3] == "XA1"


# the 25 promtool-confirmed minimised examples of conformance_v2 PH1-PH3 (checker/conformance_v2/c2/results/
# ph_strict_sel/promtool_sel_minimised_M00.jsonl; tag, expr, manifestation, required classes under def / exp);
# their promtool scenarios are copied to scenarios/v162/ph/<tag>/ (test_promtool_confirms_ph below)
PH = [
    ("PH1-9000008_def_m_miss_M-fallback_M00", "((sum by (team) (app_y) or vector(1)) >= 45.5)", "M-fallback", ('H3',), ('H3',)),
    ("PH1-9000008_exp_m_miss_M-fallback_M00", "((sum by (team) (app_y) or vector(1)) >= 45.5)", "M-fallback", ('H3',), ('H3',)),
    ("PH2-9000005_def_pair_ownkey_H2_M-vanish_M00", "(app_z + on(job) group_left() sum by (job) (app_x))", "M-vanish", ('H2', 'H3'), ('H2', 'H3')),
    ("PH2-9000005_exp_pair_ownkey_H2_M-vanish_M00", "(app_z + on(job) group_left() sum by (job) (app_x))", "M-vanish", ('H2', 'H3'), ('H2', 'H3')),
    ("PH2-9000014_def_pair_ownkey_H3_M-vanish_M00", "(app_y * on(job) group_left() app_z)", "M-vanish", ('H2', 'H3'), ('H2', 'H3')),
    ("PH2-9000014_exp_pair_ownkey_H2_M-vanish_M00", "(app_y * on(job) group_left() sum without (instance) (app_z))", "M-vanish", ('H2', 'H3'), ('H2', 'H3')),
    ("PH2-9000020_def_m_miss_M-vanish_M00", "((sum without (instance, pod) (app_y) / sum without (instance, pod) (app_x)) >= 1.625)", "M-vanish", ('H3',), ('H3',)),
    ("PH2-9000039_def_pair_miss_H3_M-persist_M00", "(app_y <= on(job) group_left() min without (instance, pod) (app_x))", "M-persist", ('H3',), ('H3',)),
    ("PH3-9000007_def_rule_miss_M00", "(sum by (pod) (app_z) > 185)", "M-persist", ('H3',), ('H3',)),
    ("PH3-9000018_def_rule_miss_M00", "(sum by (pod) (app_y) >= 150)", "M-persist", ('H3',), ('H3',)),
    ("PH3-9000020_def_rule_miss_M00", "(sum by (pod) (app_z) > 160)", "M-persist", ('H3',), ('H3',)),
    ("PH1-9000043_def_rule_miss_M00", "(sum by (pod) (app_x) > 45)", "M-persist", ('H3',), ('H3',)),
    ("PH1-9000055_def_m_miss_M-fallback_M00", "(((sum by (pod) (app_x) or vector(0)) > 0.5) and sum (app_z))", "M-fallback", ('H3',), ('H3',)),
    ("PH1-9000055_exp_m_miss_M-fallback_M00", "((sum by (pod) (app_x) or vector(0)) > 0.5)", "M-fallback", ('H3',), ('H3',)),
    ("PH1-9000090_exp_m_miss_M-fallback_M00", "((sum by (pod) (app_x) or vector(0)) > 20)", "M-fallback", ('H3',), ('H3',)),
    ("PH1-9000100_def_rule_miss_M00", "(count by (pod) (app_y) >= 1.5)", "M-persist", ('H3',), ('H3',)),
    ("PH1-9000104_def_m_miss_M-fallback_M00", "((sum by (team) (app_x) or vector(0)) >= 0.5)", "M-fallback", ('H3',), ('H3',)),
    ("PH1-9000104_exp_m_miss_M-fallback_M00", "((sum by (team) (app_x) or vector(0)) >= 0.5)", "M-fallback", ('H3',), ('H3',)),
    ("PH1-9000157_def_m_miss_M-fallback_M00", "((sum by (team) (app_x) or vector(0)) > 75)", "M-fallback", ('H3',), ('H3',)),
    ("PH1-9000157_exp_m_miss_M-fallback_M00", "((sum by (team) (app_x) or vector(0)) > 75)", "M-fallback", ('H3',), ('H3',)),
    ("PH2-9000191_def_pair_miss_H3_M-vanish_M00", "(app_y - on(job) group_left() sum without (instance, pod) (app_x))", "M-vanish", ('H3',), ('H3',)),
    ("PH1-9000244_def_rule_miss_M00", "((min by (team) (app_y) or vector(0)) >= 10)", "M-fallback", ('H3',), ('H3',)),
    ("PH1-9000244_exp_rule_miss_M00", "((min by (team) (app_y) or vector(0)) >= 10)", "M-fallback", ('H3',), ('H3',)),
    ("PH1-9000373_exp_m_miss_M-fallback_M00", "((sum by (pod) (app_x) or vector(0)) >= 0.5)", "M-fallback", ('H3',), ('H3',)),
    ("PH1-9000511_exp_rule_miss_M00", "((min by (pod) (app_x) or vector(0)) > 20)", "M-fallback", ('H3',), ('H3',)),
]


@pytest.mark.parametrize("contract", BOTH)
@pytest.mark.parametrize("tag, expr, m, req_def, req_exp", PH, ids=[p[0] for p in PH])
def test_ph_minimised_examples_are_warned(tag, expr, m, req_def, req_exp, contract):
    """Every PH1-PH3 example warns its manifestation with a class the conformance study requires, both contracts."""
    lv, p = run(expr, contract)
    req = req_def if contract == "def" else req_exp
    assert lv == "L3" and any((c, m) in p for c in req), (tag, contract, lv, p)


CV3 = [  # CV-3 reproducers and near-variants: other aggregations, other default identity labels, directions
    ("sum by (pod) (app_y) >= 150", ("H3", "M-persist")),
    ("max by (pod) (x) > 5", ("H3", "M-persist")),
    ("avg by (node) (x) > 1", ("H3", "M-persist")),
    ("count by (host) (x) >= 2", ("H3", "M-persist")),
    ("min by (kubernetes_node) (x) <= 3", ("H3", "M-persist")),
    ("sum by (pod, namespace) (x) > 1", ("H3", "M-persist")),
    ("sum by (pod) (a) / sum by (pod) (b) > 1", ("H3", "M-vanish")),
    ("x and on(pod) y", ("H2", "M-persist")),
    ("(x > 1) and on(node) (y > 0)", ("H2", "M-persist")),
]


@pytest.mark.parametrize("expr, want", CV3)
def test_cv3_original_contract_warns_like_declared(expr, want):
    lv, p = run(expr, "def")
    assert lv == "L3" and want in p, (lv, p)
    assert want not in run(expr, "def", drop=NO_XA1)[1]                   # v1.6.1 (C1a reading only) missed it
    lv_e, p_e = run(expr, "exp")
    assert lv_e == "L3" and want in p_e and run(expr, "exp") == run(expr, "exp", drop=NO_XA1)   # exp: no change


def test_cv2_ratio_form_needs_xa1():
    """CV-2's one-to-one ratio: both `without (instance, pod)` sides keep only labels the series may lack, so the
    denominator's group can vanish while the numerator's series report (M-vanish). Fixed by D132 (XA1); D129's
    partner rule (XW1) does not apply to one-to-one matching, so with XA1 removed the miss returns."""
    e = "(sum without (instance, pod) (app_y) / sum without (instance, pod) (app_x)) >= 1.625"
    assert ("H3", "M-vanish") in run(e, "def")[1] and ("H3", "M-vanish") in run(e, "exp")[1]
    assert ("H3", "M-vanish") not in run(e, "def", drop=NO_XA1)[1]
    assert ("H3", "M-vanish") in run("(sum without (instance) (a) / sum without (instance) (b)) > 1", "def")[1]


@pytest.mark.parametrize("expr, want", [
    ("(min by (team) (app_y) or vector(0)) >= 10", FB_H3), ("(max by (team) (app_y) or vector(0)) >= 10", FB_H3),
    ("(count by (team) (app_y) or vector(0)) >= 1", FB_H3), ("(max by (team) (app_y) or vector(100)) <= 50", FB_H3),
    ("(avg by (code) (app_y) or vector(0)) >= 2", FB_H3), ("(min by (pod) (app_x) or vector(0)) > 20", FB_H3),
])
@pytest.mark.parametrize("contract", BOTH)
def test_cv1_aggregations_and_directions(expr, want, contract):
    """CV-1 = D1: min/max/avg/count groupings and `>=`/`<=` comparisons (XG1; `by (pod)` under def needs XA1)."""
    lv, p = run(expr, contract)
    assert lv == "L3" and want in p, (lv, p)
    assert want not in run(expr, contract, drop=("XG1", "XA1"))[1]


@pytest.mark.parametrize("contract", BOTH)
@pytest.mark.parametrize("expr", [
    "sum by (instance) (x) > 5",                   # `instance` is on every scraped series
    'sum by (pod) (x{pod!=""}) >= 150',            # a matcher forces `pod` on every selector
    'sum by (pod) (x{pod=~"p.+"}) >= 150',
    'sum by (pod) (x{pod="p1"}) >= 150',
    "x > 5", "rate(x_total[5m]) > 1", "up == 0",   # raw series keep `instance`
    "(min by (team) (app_y) or vector(0)) <= 10",  # the fallback value satisfies `<=`: no M-fallback either way
])
def test_xa1_guards_unchanged(expr, contract):
    assert run(expr, contract) == run(expr, contract, drop=NO_XA1)


def test_xa1_only_for_the_legacy_identity_set():
    """Explicit identity configurations keep C1a as their declared premise (V162_REPORT.md section 1)."""
    for e in ("sum by (pod) (app_y) >= 150", "(sum by (pod) (q) or vector(0)) > 1"):
        assert run(e, identity=GEN) == run(e, identity=GEN, drop=NO_XA1)
        # the 12 default labels with another non-pinning set are an explicit configuration too
        assert run(e, identity={"nonpinning": []}) == run(e, identity={"nonpinning": []}, drop=NO_XA1)


# ------------------------------------------------------------------------------------- promtool confirmations ---
@pytest.mark.skipif(not PROMTOOL.exists(), reason="promtool not available")
@pytest.mark.parametrize("tag", [p[0] for p in PH])
def test_promtool_confirms_ph(tag):
    p = subprocess.run([str(PROMTOOL), "test", "rules", "tests.yml"], cwd=SCEN / "ph" / tag, capture_output=True,
                       text=True, timeout=180)
    assert p.returncode == 0 and "SUCCESS" in p.stdout, p.stdout + p.stderr


# ------------------------------------------------------------------------------------- promtool confirmations ---
@pytest.mark.skipif(not PROMTOOL.exists(), reason="promtool not available")
@pytest.mark.parametrize("scenario", ["fb_absent_label", "without_partner_def", "fb_vector_threshold"])
def test_promtool_confirms(scenario):
    p = subprocess.run([str(PROMTOOL), "test", "rules", "tests.yml"], cwd=SCEN / scenario, capture_output=True,
                       text=True, timeout=180)
    assert p.returncode == 0 and "SUCCESS" in p.stdout, p.stdout + p.stderr
