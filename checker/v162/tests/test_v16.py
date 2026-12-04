"""v1.6: regression tests for every confirmed v1.5 counterexample / miss (checker/v16/INVENTORY.md), the identity
contract (iii) default, the composite (namespace, pod) key, and the promtool confirmations of the minimised cases.

Each soundness fix has (a) the minimised case warned by v1.6, (b) an ablation showing the fix is what adds the pair,
(c) a control that must stay as in v1.5. Scenario files: checker/v16/scenarios/, checker/v16/selfjoin/.
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
V16 = HERE.parent
CHECKER = V16.parent
sys.path.insert(0, str(V16))

from silencecheck import RecordingIndex, __version__  # noqa: E402
from silencecheck.analyzer import ALL_FIXES, CHECKER_FIXES, V15_FIXES, V16_FIXES, Analyzer  # noqa: E402
from silencecheck.api import classify, warn_pairs  # noqa: E402
from silencecheck.contract import exp_config  # noqa: E402

PROMTOOL = Path(os.environ.get("SILENCECHECK_PROMTOOL", "promtool"))
FZ = {"identity": ["instance", "pod"], "nonpinning": []}
FZB = {"identity": ["instance", "pod", "container"], "nonpinning": ["container"]}
INST = {"identity": ["instance"], "nonpinning": []}


def pairs(expr, ident, recs=None, contract=None):
    r = classify(expr, recs, ident, contract=contract)
    return r, {tuple(p) for p in r["warn_pairs"]}


def ablated(expr, ident, fix, recs=()):
    """warn pairs with CHECKER_FIXES minus `fix` (a tag or a tuple of tags; explicit identity)."""
    fix = (fix,) if isinstance(fix, str) else tuple(fix)
    an = Analyzer(ident["identity"], RecordingIndex([{"record": a, "expr": b, "rule_id": f"r{i}", "source_key": None,
                                                       "source_repo": None, "file_path": None}
                                                      for i, (a, b) in enumerate(recs)]),
                  nonpinning=ident["nonpinning"], fixes=tuple(f for f in CHECKER_FIXES if f not in fix))
    row = an.analyze(expr)
    return row["level"], {tuple(p) for p in warn_pairs(an, row)}


def test_version_and_fix_ids():
    from silencecheck.analyzer import V162_FIXES
    assert __version__ == "0.1.6.2"      # v1.6.2 re-baseline (release/TESTS_V162_EDITS.md R1); v1.6.1: E1
    assert V16_FIXES == ("XL1", "XL2", "XB1", "XS1", "XP1", "XU1")
    k = len(V162_FIXES)                  # v1.6.2 re-baseline R1: the v1.6.2 tags follow the v1.6.1 ones
    assert set(V15_FIXES) <= set(ALL_FIXES) and ALL_FIXES[-len(V16_FIXES) - 2 - k:-2 - k] == V16_FIXES
    assert ALL_FIXES[-2 - k:-k] == ("XT1", "XF1")    # v1.6.1 re-baseline (TESTS_V16_EDITS.md E1)
    assert ALL_FIXES[-k:] == V162_FIXES and V162_FIXES[:3] == ("XG1", "XW1", "XV1")
    assert CHECKER_FIXES == ALL_FIXES + ("CORE",)


# ------------------------------------------------------------------ XL1: lost carrier under pooling ---
E3B = ("sum without (instance, pod) (fz:r1 + on(job) group_left() round(histogram_quantile(0.99, sum by (le, job) "
       "(rate(lat_bucket[2m]))), 1)) < 16.5")
E3B_RECS = [("fz:r1", "histogram_quantile(0.99, rate(lat_bucket[2m]))")]
E3B_MIN = "sum without (instance, pod) (x + on(job) group_left() round(sum by (job) (x), 1)) < 16.5"


@pytest.mark.parametrize("expr, recs, fixes", [(E3B, E3B_RECS, ("XL1", "XS1")), (E3B_MIN, [], ("XL1",))])
def test_xl1_lost_carrier_under_pooling(expr, recs, fixes):
    """G-formal E3b (s73021953): v1.5 warned (H3, M-persist) only; the group {container, job} loses all its carriers
    while the per-job partner (other targets) survives: (H3, M-vanish). In the original case the recorded series
    fz:r1 also has no known window, so XS1 alone already drops the self-join exemption; the minimised case needs XL1."""
    r, p = pairs(expr, FZB, recs)
    assert r["level"] == "L3" and ("H3", "M-vanish") in p, (r["level"], sorted(p))
    _lv, p15 = ablated(expr, FZB, fixes, recs)
    assert ("H3", "M-vanish") not in p15


def test_xl1_control_partner_inside_the_group():
    """Same selector, partner groups at least as fine as the aggregation's: the partner's support is inside the
    group, so losing the group loses the partner (no XL1 vanish)."""
    r, p = pairs("sum by (job) (x + on(job) group_left() round(sum by (job) (x), 1)) < 16.5", FZB)
    assert ("H3", "M-vanish") not in p, (r["level"], sorted(p))


# --------------------------------------------------------- XL2: own carrier of an unpinned 1:1 match ---
@pytest.mark.parametrize("expr", ["x * on(namespace) y > 1", "x * on(namespace) y"])
def test_xl2_own_carrier_both_classes(expr):
    """G-formal E5 (c): losing x's target removes the key {namespace} while y still reports; the walk ends at the
    carrier's own series ("own"): both (H2, M-vanish) and (H3, M-vanish)."""
    r, p = pairs(expr, FZ)
    assert r["level"] == "L3" and {("H2", "M-vanish"), ("H3", "M-vanish")} <= p, sorted(p)
    _lv, p15 = ablated(expr, FZ, "XL2")
    assert ("H3", "M-vanish") not in p15


@pytest.mark.parametrize("expr", ["x * on(instance) y > 1", "x * ignoring(pod) y > 1"])
def test_xl2_control_pinned_key(expr):
    """The output key keeps a pinning label: the carrier's own loss names the lost target (A34): no 'own' pair."""
    _r, p = pairs(expr, FZ)
    assert ("H3", "M-vanish") not in p


def test_xl2_own_in_threshold_side_is_a_gate():
    """An own loss inside the vector threshold is a presence gate for the compared element (H2, M-persist)."""
    r, p = pairs("z > on(namespace) group_left() (x * on(namespace) y)", FZ)
    assert ("H2", "M-persist") in p, sorted(p)


# ------------------------------------------------------------ XB1: gate off the spine (bool, arith) ---
E5B = "(clamp_min(rate(err_total[5m] offset 5m), 0.5) and on(job) sum by (job) (rate(y_total[10m]))) > bool 1"


@pytest.mark.parametrize("expr", [E5B, "(clamp_min(rate(err_total[5m]), 0.5) and on(job) sum by (job) "
                                       "(rate(y_total[10m]))) * 2"])
def test_xb1_gate_below_bool_or_arithmetic(expr):
    """G-formal E5 (b): the gate below a top-level `bool` comparison (or arithmetic) removes the compared element:
    (H2, M-vanish); v1.5 warned (H2, M-persist) only."""
    r, p = pairs(expr, FZ)
    assert r["level"] == "L3" and ("H2", "M-vanish") in p, sorted(p)
    _lv, p15 = ablated(expr, FZ, "XB1")
    assert ("H2", "M-vanish") not in p15


def test_xb1_control_gate_on_the_spine():
    """A top-level gate keeps the D14 reading (the gated element persists): M-persist only."""
    _r, p = pairs("clamp_min(rate(err_total[5m]), 0.5) and on(job) sum by (job) (rate(y_total[10m]))", FZ)
    assert p == {("H2", "M-persist")}


# ------------------------------------------------------------------ XS1: self-join window coverage ---
R4 = "max_over_time(q[5m]) * on(namespace) group_left() min by (namespace) (rate(q[1m])) > 0"


def test_xs1_self_join_needs_window_coverage():
    """R4 (checker/v16/selfjoin, promtool-confirmed): rate(q[1m]) needs two samples in 1 m; a survivor scraped
    every 2 m reports in the 5 m window but never in the partner's, so the partner vanishes with the fast target.
    v1.5 called the rule deletion-safe."""
    r, p = pairs(R4, INST)
    assert r["level"] == "L3" and ("H3", "M-vanish") in p, (r["level"], sorted(p))
    lv, p15 = ablated(R4, INST, "XS1")
    assert lv == "deletion-safe" and not p15


@pytest.mark.parametrize("expr", [
    "rate(q[1m]) * on(namespace) group_left() min by (namespace) (rate(q[1m])) > 0",          # identical windows
    "max_over_time(q[5m]) * on(namespace) group_left() min by (namespace) (max_over_time(q[10m])) > 0",  # covers
])
def test_xs1_control_covered_windows_keep_the_exemption(expr):
    r, p = pairs(expr, INST)
    assert ("H3", "M-vanish") not in p, (r["level"], sorted(p))


def test_xs1_offset_self_join_can_fail_to_match():
    """Moved from test_v14 (controls): the offset window does not contain the current one (FN1 now applies)."""
    _r, p = pairs("sum(rate(x_total[5m]) / rate(x_total[5m] offset 5m)) > 1", FZ)
    assert ("H3", "M-vanish") in p


# ------------------------------------------------------------- XP1: one target by equality matchers ---
E031 = 'avg(increase(aptos_state_sync_version{chain="mainnet", instance="aptos.lavenderfive.com:9101"}[1m])) < 1'


def test_xp1_equality_on_pinning_label_does_not_pool():
    """Evalset E031 (mechanical truth: none within bound): under the "def" contract `instance` pins alone, so the
    selector reads one target and `avg` does not pool. v1.5: L3 (a false positive)."""
    r = classify(E031, contract="def")
    assert r["level"] == "L2-only", r["level"]
    an = Analyzer(index=RecordingIndex([]), fixes=tuple(f for f in CHECKER_FIXES if f != "XP1"))
    assert an.analyze(E031)["level"] == "L3"


def test_xp1_controls():
    # under contract (iii) `instance` pins only with `job` for an unlisted family: the warning stays (sound)
    assert classify(E031, contract="exp")["level"] == "L3"
    # a regex matcher does not pin
    assert classify('avg(x{instance=~"a:9101"}) < 1', contract="def")["level"] == "L3"
    # with a job equality matcher `instance` pins under (iii) as well
    assert classify('avg(x{instance="a:9101", job="j"}) < 1', contract="exp")["level"] == "L2-only"


# ------------------------------------------------- XU1: composite keys pin a series that carries them ---
def test_xu1_filtered_gate_with_shared_instance():
    """Found in the deltas (contract (iii)): one host:port scraped by two jobs; the gate `x > 0` of job a's element is
    supplied by job b's target (job a's own series is filtered out). Losing job b closes the gate while job a still
    reports (promtool: scenarios/filtered_gate_tests.yml). v1.5 (and v1.6 without XU1) under (iii): L2-only."""
    expr = "(x == 0) and on(instance) (x > 0)"
    r = classify(expr, contract="exp")
    assert r["level"] == "L3" and ("H2", "M-persist") in {tuple(p) for p in r["warn_pairs"]}
    cfg = r["identity_config"]
    an = Analyzer(cfg["identity"], RecordingIndex([]), nonpinning=cfg["nonpinning"],
                  instance_relabelled=cfg["instance_relabelled"], fixes=tuple(f for f in CHECKER_FIXES if f != "XU1"))
    assert an.analyze(expr)["level"] == "L2-only"
    assert classify(expr, contract="def")["level"] == "L2-only"           # instance pins alone: one target


def test_xu1_per_target_partner_is_a_presence_gate():
    """A raw partner matched on `instance` alone under (iii) is a per-target series: its loss is H2 (attrib: an
    own-series loss of a per-entity partner), not the H3 of a pooled group."""
    _r, p = pairs("x * on(instance) group_left() y > 1", None, contract="exp")
    assert ("H2", "M-vanish") in p, sorted(p)


def test_xu1_control_full_key_pins():
    for expr in ("(x == 0) and on(instance, job) (x > 0)", "x * on(instance, job) group_left() y > 1"):
        assert classify(expr, contract="exp")["level"] == "L2-only"


# ------------------------------------------------------------------- identity contract (iii) default ---
@pytest.mark.parametrize("expr", [
    'sum by (node) (kube_pod_status_phase{phase="Running"}) > 1',                             # metamorphic P2
    'sum by (host) (netdata_system_cpu_percentage_average{dimension!~"idle"}) > 25.5',       # metamorphic P2
    "sum by (node) (x) > 1",                                                                 # applicability §3
])
def test_contract_exp_warns_shared_node_like_labels(expr):
    """The metamorphic P2 misses (node/host shared by two targets, C1b violated under the 12-label default) are
    warned under contract (iii), which does not treat node/host as identity labels. v1.6.2 (TESTS_V162_EDITS R11):
    the miss is kept for the C1a reading of "def" (XA1 removed); with D132/XA1 "def" warns them too."""
    from silencecheck.config import DEFAULT_IDENTITY_LABELS, DEFAULT_NONPINNING_LABELS
    legacy = {"identity": list(DEFAULT_IDENTITY_LABELS), "nonpinning": list(DEFAULT_NONPINNING_LABELS)}
    assert ablated(expr, legacy, "XA1")[0] == "L2-only"
    for con in ("def", "exp"):
        r = classify(expr, contract=con)
        assert r["level"] == "L3" and ("H3", "M-persist") in {tuple(p) for p in r["warn_pairs"]}


def test_shipped_default_contract_is_exp():
    env = {k: v for k, v in os.environ.items() if k != "SILENCECHECK_CONTRACT"}
    code = ("import sys; sys.path.insert(0, r'%s'); from silencecheck.api import classify; "
            "r = classify('sum by (node) (x) > 1'); print(r['identity_contract'], r['level'])" % V16)
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=env, timeout=60)
    assert out.stdout.split() == ["exp", "L3"], out.stdout + out.stderr


def test_contract_def_equals_v15_default_analyzer():
    expr = "sum by (pod) (rate(x_total[5m])) > 1"
    r = classify(expr, contract="def")
    an = Analyzer(index=RecordingIndex([]), fixes=CHECKER_FIXES)
    assert r["level"] == an.analyze(expr)["level"] and r["identity_contract"] == "def"


def test_contract_exp_families():
    # v1.6.1 re-baseline (TESTS_V16_EDITS.md E2): a single-job family no longer makes `instance` pin alone (F1); the
    # v1.6 inference is kept as `legacy=True` / contract "exp-v16"
    cfg, fams = exp_config([{"name": "kube_pod_info", "job": None, "job_eq": False}])
    assert fams == ["kube-state-metrics"] and cfg["identity"] == ("instance", "job") and cfg["instance_relabelled"]
    cfg, _ = exp_config([{"name": "kube_pod_info", "job": None, "job_eq": False}], legacy=True)
    assert not cfg["instance_relabelled"]
    cfg, fams = exp_config([{"name": "up", "job": "j", "job_eq": True}])
    assert fams == ["scraper"] and cfg["instance_relabelled"]            # multi-path jobs: never alone for up
    cfg, fams = exp_config([{"name": "my_metric", "job": "j", "job_eq": True}])
    assert fams == ["unknown"] and not cfg["instance_relabelled"]
    r = classify("sum by (instance) (rate(my_metric[5m])) > 1", contract="exp")
    assert r["identity_config"]["instance_relabelled"] is True and r["level"] == "L3"


def test_composite_namespace_pod():
    """`exp-nspod`: (namespace, pod) pins as a composite key for kube-state-metrics / cAdvisor rules (option only)."""
    expr = "sum by (namespace, pod) (kube_pod_container_status_restarts_total) > 1"
    assert classify(expr, contract="exp")["level"] == "L3"
    assert classify(expr, contract="exp-nspod")["level"] == "L2-only"
    assert classify("sum by (pod) (kube_pod_container_status_restarts_total) > 1", contract="exp-nspod")["level"] == "L3"
    # explicit configuration: pod pins only with namespace
    ident = {"identity": ["instance", "pod"], "nonpinning": [], "composite": {"pod": ["namespace"]}}
    assert classify("sum by (pod) (x) > 1", None, ident)["level"] == "L3"
    assert classify("sum by (namespace, pod) (x) > 1", None, ident)["level"] == "L2-only"


def test_instance_relabelled_is_the_job_composite():
    for expr, want in (("sum by (instance) (x) > 1", "L3"), ("sum by (instance, job) (x) > 1", "L2-only")):
        a = classify(expr, None, {"identity": ["instance"], "nonpinning": [], "instance_relabelled": True})["level"]
        b = classify(expr, None, {"identity": ["instance"], "nonpinning": [],
                                  "composite": {"instance": ["job"]}})["level"]
        assert a == b == want


# ------------------------------------------------------------------------ promtool confirmations ---
def _promtool(cwd, f):
    p = subprocess.run([str(PROMTOOL), "test", "rules", f], cwd=cwd, capture_output=True, text=True, timeout=180)
    assert p.returncode == 0, p.stdout[-800:] + p.stderr[-800:]


@pytest.mark.skipif(not PROMTOOL.exists(), reason="promtool not available")
@pytest.mark.parametrize("cwd, f", [(V16 / "scenarios", "lost_carrier_tests.yml"),
                                    (V16 / "scenarios" / "e5", "tests.yml"),
                                    (V16 / "scenarios", "filtered_gate_tests.yml"),
                                    (V16 / "selfjoin", "tests.yml")])
def test_promtool_confirms_the_minimised_hazards(cwd, f):
    _promtool(cwd, f)


# --------------------------------------------------------------- engine: the E3b case by its seed ---
@pytest.mark.skipif(not (CHECKER / "fuzz" / "oracle" / "oracle.exe").exists(), reason="oracle not built")
@pytest.mark.skipif(not (CHECKER / "v16" / "silencecheck").exists(), reason="frozen v1.5/v1.6 releases not included")
def test_engine_e3b_seed_is_no_longer_a_counterexample():
    # v1.6.1 re-baseline (TESTS_V16_EDITS.md E3): checker/v161/holdout3/dual.py adds v1.6.1; v1.6.1 must be "ok"
    code = ("import sys; sys.path.insert(0, r'%s'); import dual, pipeline; ch = dual.checkers(); "
            "cs, _ = pipeline.make_cases([73021953], workers=1, core=True); "
            "out, _p, _r = dual.evaluate2(cs, ch, workers=1); "
            "print(out['v15'][0][0]['status'], out['v161'][0][0]['status'])" % (V16 / "holdout3"))
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    p = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=600, env=env)
    assert p.stdout.split()[-2:] == ["ce", "ok"], p.stdout[-500:] + p.stderr[-1500:]
