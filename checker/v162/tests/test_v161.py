"""v1.6.1 regression tests (checker/v161/PREREG_V161.md): R1 finding N2 (cross-job identity inference) and the
assurance field. One test per pre-registered family (classification, v1.6 contrast through the legacy `exp-v16`
inference, engine replay through the fuzz oracle), the guards, and unit tests of F1 (ownership) and F2 (stress).
"""
from __future__ import annotations

import os

import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
V161 = HERE.parent
CHECKER = V161.parent
sys.path.insert(0, str(V161))
sys.path.insert(0, str(V161 / "regression"))

from families import CASES, GUARDS, ORACLE, engine, rec_index  # noqa: E402
from silencecheck.api import classify as _classify  # noqa: E402
from silencecheck.config import HIDDEN_KEY_LABEL  # noqa: E402
from silencecheck.contract import exp_config, ownership, stress_config  # noqa: E402

BY_ID = {c["id"]: c for c in CASES}
FAMILIES = sorted({c["family"] for c in CASES})


def classify(expr, recs=None, ident=None, **kw):
    """The shipped default contract ("exp"): conftest.py sets SILENCECHECK_CONTRACT=def for the v1.5 tests."""
    kw.setdefault("contract", "exp")
    return _classify(expr, recs, ident, **kw)


def _ok(case, r):
    if case["expect"] == "R":
        return r["level"] == "L3"
    return r["level"] == "L3" or (r["assurance"] == "conditional" and "target-key" in r["conditions"])


@pytest.mark.parametrize("cid", [c["id"] for c in CASES])
def test_family_case_is_not_silently_safe(cid):
    c = BY_ID[cid]
    r = classify(c["expr"], rec_index(c))
    assert _ok(c, r), (r["level"], r["assurance"], r["conditions"])
    assert r["assurance"] != "safe-under-declared-schema"
    # the v1.6 inference (frozen v1.6 default) gave a silent non-L3 verdict on every regression case
    assert classify(c["expr"], rec_index(c), contract="exp-v16", with_assurance=False)["level"] != "L3"


def test_every_prereg_family_is_covered():
    assert {f.split(" (")[0] for f in FAMILIES} >= {"multi-job", "multi-path", "federation / honor_labels",
                                                    "mixed families", "relabelled instance",
                                                    "recording-rule indirection"}


@pytest.mark.skipif(not ORACLE.exists(), reason="oracle not built")
@pytest.mark.parametrize("cid", [c["id"] for c in CASES])
def test_family_world_is_an_engine_hazard(cid):
    e = engine(BY_ID[cid])
    assert e["hazard"], e


def test_n2_exact_review_case():
    r = classify('(x{job="a"} > 1) and on(instance) (y{job="b"} > 0)')
    assert r["level"] == "L3" and ["H2", "M-persist"] in r["warn_pairs"]
    assert r["identity_config"]["instance_relabelled"] is True
    assert r["ownership"] == {"established": False, "job": None, "reason": "different-job-values"}


@pytest.mark.parametrize("g", GUARDS, ids=[g["id"] for g in GUARDS])
def test_guards(g):
    r = classify(g["expr"])
    if "level_not" in g:
        assert r["level"] != g["level_not"]
    if "assurance" in g:
        assert r["assurance"] == g["assurance"]
    if "conditions" in g:
        assert r["conditions"] == g["conditions"]
    if "ownership_reason" in g:
        assert r["ownership"]["reason"] == g["ownership_reason"]
        assert r["identity_config"]["instance_relabelled"] is True


def test_ownership_rule_f1():
    sel = lambda n, j: {"name": n, "job": j, "job_eq": j is not None}  # noqa: E731
    assert ownership([sel("x", "a"), sel("y", "a")]) == {"established": True, "job": "a", "reason": "one-job-value"}
    assert ownership([sel("x", "a"), sel("y", "b")])["reason"] == "different-job-values"
    assert ownership([sel("x", "a"), sel("node_load1", None)])["reason"] == "selector-without-job-value"
    assert ownership([sel("node_load1", None)])["reason"] == "selector-without-job-value"
    assert ownership([sel("up", "a"), sel("x", "a")])["reason"] == "scraper-family"
    assert ownership([])["reason"] == "no-selector"
    assert ownership([{"name": "a:x", "job": None, "job_eq": False, "unresolved_rec": True}])["reason"] == \
        "unresolved-recording-rule"
    # the legacy (v1.6) inference takes job matcher flags and family prefixes as ownership
    assert not exp_config([sel("x", "a"), sel("y", "b")], legacy=True)[0]["instance_relabelled"]
    assert exp_config([sel("x", "a"), sel("y", "b")])[0]["instance_relabelled"]


def test_job_value_read_from_the_matcher():
    r = classify('x{job="a"} > 1 and on(instance) y{job="a"} > 0')
    assert r["ownership"]["job"] == "a" and r["identity_config"]["instance_relabelled"] is False
    for expr in ('x{job=~"a"} > 1 and on(instance) y{job="a"} > 0', 'x{job!="a"} > 1 and on(instance) y{job="a"} > 0',
                 'x{job=""} > 1 and on(instance) y{job=""} > 0'):
        assert classify(expr)["identity_config"]["instance_relabelled"] is True, expr


def test_recorded_series_matchers_and_static_labels_do_not_establish_ownership():
    recs = [{"record": "agg:x", "expr": "sum by (instance) (x)", "labels": {"job": "agg"}}]
    r = classify('agg:x{job="agg"} > 1 and on(instance) y{job="agg"} > 0', recs)
    assert r["ownership"]["reason"] == "selector-without-job-value" and r["identity_config"]["instance_relabelled"]


def test_stress_config_f2():
    ids, nonpin, rel, comp = stress_config(("instance", "job"), ("job",), True, {})
    assert HIDDEN_KEY_LABEL in ids and HIDDEN_KEY_LABEL in nonpin and rel is False
    assert set(comp["instance"]) == {"job", HIDDEN_KEY_LABEL}
    ids, nonpin, rel, comp = stress_config(("instance", "job"), ("job",), False, {})
    assert set(comp["instance"]) == {HIDDEN_KEY_LABEL}
    ids, nonpin, rel, comp = stress_config(("instance", "job", "pod"), ("job",), False, {"pod": ("namespace",)})
    assert set(comp["pod"]) == {"namespace", HIDDEN_KEY_LABEL} and set(comp["instance"]) == {HIDDEN_KEY_LABEL}


def test_assurance_fields_and_closed_world():
    r = classify("x > 5")
    assert r["assurance"] == "safe-under-declared-schema" and r["conditions"] == [] and r["stress_level"] == "L2-only"
    r = classify("job:x > 5", [("job:x", "rate(x[5m])")])
    assert r["level"] != "L3" and r["assurance"] == "conditional" and r["conditions"] == ["closed-world"]
    r = classify("topk(3, x) > 1")
    assert r["level"] == "unsupported" and r["assurance"] == "unknown"
    r = classify('(x{job="a"} > 1) and on(instance) (y{job="b"} > 0)')
    assert r["assurance"] == "warn" and r["stress_level"] is None
    assert "assurance" not in classify("x > 5", with_assurance=False)
    assert all(a != "validated" for a in (classify(c["expr"], rec_index(c))["assurance"] for c in CASES))


def test_stress_never_changes_the_verdict():
    for c in CASES:
        a = classify(c["expr"], rec_index(c))
        b = classify(c["expr"], rec_index(c), with_assurance=False)
        assert (a["level"], a["warn_pairs"]) == (b["level"], b["warn_pairs"])


@pytest.mark.skipif(not (CHECKER / "v16" / "silencecheck").exists(), reason="frozen v1.6 release not included")
def test_explicit_identity_unchanged_from_v16():
    """Holdout/fuzz path: an explicit identity configuration gives v1.6's verdict (F1 touches only the contract)."""
    import importlib.util
    pkg = CHECKER / "v16" / "silencecheck"
    if "silencecheck16" not in sys.modules:
        spec = importlib.util.spec_from_file_location("silencecheck16", pkg / "__init__.py",
                                                      submodule_search_locations=[str(pkg)])
        mod = importlib.util.module_from_spec(spec)
        sys.modules["silencecheck16"] = mod
        spec.loader.exec_module(mod)
    api16 = sys.modules["silencecheck16.api"]
    ident = {"identity": ["instance", "job"], "nonpinning": ["job"], "instance_relabelled": True}
    for c in CASES:
        a = classify(c["expr"], rec_index(c), ident)
        b = api16.classify(c["expr"], rec_index(c), ident)
        assert (a["level"], a["warn_pairs"]) == (b["level"], b["warn_pairs"]), c["id"]


# ------------------------------------------------- Amendment A1: XT1 (T-SYN) and XF1 (gate over fallback) ---
SYN_FAMILIES = {
    "SYN-1": ("((up * 1 == 1) or (scrape_samples_scraped * 1)) > 0.5", ("H3", "M-fallback"), "XT1"),     # R1
    "SYN-2": ("(sum(up == 1) or vector(0)) >= 0 and absent(up == 0)", ("H2", "M-fallback"), "XT1"),      # R2
    "GFB-1": ("(sum(x) or vector(0)) < 5 and sum(y) > 5", ("H2", "M-fallback"), "XF1"),                  # R5
}
E5B = CHECKER.parent / "rq2_theory" / "v2" / "e5b"
PROMTOOL = Path(os.environ.get("SILENCECHECK_PROMTOOL", "promtool"))


def _ablated_pairs(expr, fix, contract):
    from silencecheck import RecordingIndex
    from silencecheck.analyzer import CHECKER_FIXES, Analyzer
    from silencecheck.api import warn_pairs
    from silencecheck.contract import def_config
    d = def_config() if contract == "def" else {"identity": ("instance", "job"), "nonpinning": ("job",),
                                                 "instance_relabelled": True}
    an = Analyzer(d["identity"], RecordingIndex([]), nonpinning=d["nonpinning"],
                  instance_relabelled=d["instance_relabelled"], fixes=tuple(f for f in CHECKER_FIXES if f != fix))
    row = an.analyze_rule({"expr": expr, "labels": {}})
    return {tuple(p) for p in warn_pairs(an, row)}


@pytest.mark.parametrize("contract", ["exp", "def"])
@pytest.mark.parametrize("fid", sorted(SYN_FAMILIES))
def test_r1_r2_r5_required_pair(fid, contract):
    expr, pair, fix = SYN_FAMILIES[fid]
    r = classify(expr, contract=contract)
    assert r["level"] == "L3" and list(pair) in r["warn_pairs"], r["warn_pairs"]
    assert pair not in _ablated_pairs(expr, fix, contract)                 # the fix is what adds the pair


@pytest.mark.skipif(not (CHECKER / "v16" / "silencecheck").exists(), reason="frozen v1.6 release not included")
def test_r1_r2_r5_missed_by_frozen_v16():
    import importlib.util
    pkg = CHECKER / "v16" / "silencecheck"
    if "silencecheck16" not in sys.modules:
        spec = importlib.util.spec_from_file_location("silencecheck16", pkg / "__init__.py",
                                                      submodule_search_locations=[str(pkg)])
        mod = importlib.util.module_from_spec(spec)
        sys.modules["silencecheck16"] = mod
        spec.loader.exec_module(mod)
    api16 = sys.modules["silencecheck16.api"]
    for expr, pair, _fix in SYN_FAMILIES.values():
        for con in ("exp", "def"):
            assert list(pair) not in api16.classify(expr, contract=con)["warn_pairs"]


def test_xt1_guard_up_eq_0_and_mixed_rules_unchanged():
    assert classify("up == 0")["level"] != "L3"                           # 0/1 value that only drops enters `== 0`
    # rules whose scrape-failure switch was already on (mixed; scrape-produced only inside absent): XT1 changes nothing
    for e in ("up > 0.5 and on(instance) rate(x_total[5m]) > 0", "up == 1 unless on(instance) absent(x_total)"):
        assert {tuple(p) for p in classify(e)["warn_pairs"]} == _ablated_pairs(e, "XT1", "exp"), e


def test_xf1_needs_a_satisfying_fallback_and_a_closing_gate():
    # fallback value violates the leaf (0 < 5 is false for `> 5`): the H3-fallback case, not XF1
    assert ["H2", "M-fallback"] not in classify("(sum(x) or vector(0)) > 5 and sum(y) > 5")["warn_pairs"]
    # no fallback in the leaf
    assert ["H2", "M-fallback"] not in classify("sum(x) < 5 and sum(y) > 5")["warn_pairs"]
    # gate that cannot close (constant)
    assert ["H2", "M-fallback"] not in classify("(sum(x) or vector(0)) < 5 and vector(1) > 0")["warn_pairs"]


@pytest.mark.skipif(not PROMTOOL.exists() or not (E5B / "tests.yml").exists(), reason="promtool or e5b missing")
def test_promtool_confirms_r1_r2_r5():
    import subprocess
    p = subprocess.run([str(PROMTOOL), "test", "rules", "tests.yml"], cwd=E5B, capture_output=True, text=True,
                       timeout=180)
    assert p.returncode == 0 and "SUCCESS" in p.stdout, p.stdout[-800:] + p.stderr[-800:]
