"""Tests for checker v1 (witness generation + promtool confirmation), CHECKER_V1_SPEC.md section 4.2."""
import concurrent.futures as cf
import os
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

from silencecheck import RecordingIndex
from silencecheck.promtool_io import (PROMTOOL, compress, duration_s, expand, parse_failures,
                                      sample_regex, nonmatching)
from silencecheck.witness import witness_rule

ROOT = Path(__file__).resolve().parents[3]
G0 = ROOT / "replay" / "semantics_promtool" / "rules_g0.yml"
RQ1 = ROOT / "replay" / "semantics_promtool" / "rules_rq1.yml"
HAVE_PROMTOOL = os.path.exists(PROMTOOL)

# Subtype observed by the exact promtool experiments (G0_REPORT.md, RQ1_OFFLINE_REPORT.md).
EXPECTED = {
    "ErrRatio_kff0": "L3a", "ErrRatio_kff10": "L3a", "MaxP99_kff0": "L3a", "Unhealthy_gate": "L3a",
    "Unhealthy_nogate": "L3a",
    "ErrRatio": "L3a", "ErrRatio_kff5": "L3a", "ErrRatio_kff15": "L3a", "ErrSum": "L3a",
    "ErrRatioFallback": "L3a", "MaxLat": "L3a", "AvgLat": "L3a", "HistQ": "L3a", "Gate": "L3a",
    "Fraction": "L3a", "TargetDownStock": "L3b",
}
NO_WITNESS = ["MinLat_safe", "TargetDown_per_pod"]


# ------------------------------------------------------------------------------- pure helpers ----
def test_compress_roundtrip():
    vals = [0.0, 60.0, 120.0, "stale", None, None, 5.0, 5.0, 0.1, 0.2, -3.0, -6.0]
    out = expand(compress(vals))
    assert len(out) == len(vals)
    for a, b in zip(out, vals):
        assert a == b or (isinstance(a, float) and abs(a - b) < 1e-9)


@pytest.mark.parametrize("text,sec", [("20m", 1200), ("1h", 3600), ("1h5m", 3900), ("2h30m", 9000),
                                       ("1h0m0s", 3600), ("90s", 90), ("0s", 0)])
def test_go_durations(text, sec):
    assert duration_s(text) == sec


def test_parse_failures_handles_hour_durations_and_exprs():
    out = """FAILED:

    name: c0_haz,
    alertname: A, time: 1h1m,
        exp:[],
        got:[
            0:
              Labels:{alertname="A", job="j"}
              Annotations:{}
            ]
    expr: "sum(x) # __wq0__", time: 2h30m,
        exp: nil
        got: {instance="e1", job="j"} 5.5E+00, {instance="e2", job="j"} 1E+00
"""
    alerts, exprs, _ = parse_failures(out)
    assert alerts[("c0_haz", "A", 61)] == [{"alertname": "A", "job": "j"}]
    assert exprs[("sum(x) # __wq0__", 150)] == [('{instance="e1", job="j"}', "5.5E+00"),
                                               ('{instance="e2", job="j"}', "1E+00")]


@pytest.mark.parametrize("pattern", ["5..", "LIST|GET", ".*thanos-compact.*", "1(\\.0)?", "[0-9]+",
                                     "otelcol_exporter_send_failed_(spans|metric_points|log_records)_total"])
def test_regex_sampler(pattern):
    import re
    s = sample_regex(pattern, avoid=("",))
    assert s and re.fullmatch(pattern, s)
    n = nonmatching(pattern)
    assert n is not None and not re.fullmatch(pattern, n)


@pytest.mark.parametrize("expr", [
    'max_over_time(x{a="b"}[5m]) < on (namespace,service) group_left count by (namespace,service) (y)',
    'a / ignoring(x) group_left b > 2',
    'sum(rate(r{grpc_response_status=~"[1-9]\\\\d*"}[5m])) > 1',
    'time() - max by (job) (ts offset 5m) > 600 unless on(job) excl',
    'histogram_quantile(0.99, sum by (le) (rate(h_bucket[5m]))) > -1',
])
def test_render_round_trips(expr):
    # promql-parser's own Display does not escape backslashes; the witness renderer must
    import re
    import promql_parser as pp
    from silencecheck.tree import Converter
    from silencecheck.witness import render
    txt = render(Converter().convert(pp.parse(expr)))
    norm = lambda s: re.sub(r"[()\s]", "", str(pp.parse(s)))  # noqa: E731
    assert norm(txt) == norm(expr)


# ------------------------------------------------------------------------------- promtool runs ---
def _load(path):
    d = yaml.safe_load(open(path, encoding="utf-8"))
    return [{"rule_id": "t_" + r["alert"], "alert_name": r["alert"], "expr": r["expr"], "for": r.get("for"),
             "keep_firing_for": r.get("keep_firing_for"), "source_key": "test"}
            for g in d["groups"] for r in g["rules"] if "alert" in r]


@pytest.fixture(scope="module")
def runs(tmp_path_factory):
    if not HAVE_PROMTOOL:
        pytest.skip("promtool not available")
    if not (G0.exists() and RQ1.exists()):
        pytest.skip("G0/RQ1 rule files not found")
    work = tmp_path_factory.mktemp("work")
    wit = tmp_path_factory.mktemp("witnesses")
    rules = [r for r in _load(G0) + _load(RQ1) if r["alert_name"] in EXPECTED or r["alert_name"] in NO_WITNESS]
    with cf.ThreadPoolExecutor(8) as ex:
        res = list(ex.map(lambda r: witness_rule(r, RecordingIndex([]), str(work), str(wit)), rules))
    yield {r["alert_name"]: x for r, x in zip(rules, res)}, wit
    shutil.rmtree(work, ignore_errors=True)


@pytest.mark.parametrize("name", sorted(EXPECTED))
def test_g0_and_rq1_rules_confirmed_with_expected_subtype(runs, name):
    res, _ = runs
    r = res[name]
    assert r["confirmed"], r.get("reason_detail")
    assert r["observed_subtype"] == EXPECTED[name]
    assert r["observed_subtype"] in r["v0_subtype"].split("+")
    assert r["promtool_exit"] == 0


@pytest.mark.parametrize("name", NO_WITNESS)
def test_no_witness_for_safe_and_per_entity_rules(runs, name):
    res, _ = runs
    assert not res[name]["confirmed"]


def test_per_entity_resolution_is_rejected_as_L2(runs):
    res, _ = runs
    fails = res["TargetDown_per_pod"].get("candidate_failures", {})
    assert any("L2" in k for k in fails)


def test_witness_files_replay(runs):
    res, wit = runs
    files = sorted(p for p in Path(wit).glob("*.yml") if not p.name.endswith(".rules.yml"))
    assert len(files) == len(EXPECTED)
    for f in files:
        p = subprocess.run([PROMTOOL, "test", "rules", f.name], cwd=f.parent, capture_output=True, text=True)
        assert p.returncode == 0, p.stdout + p.stderr


def test_resolution_times_match_rq1(runs):
    res, _ = runs
    # loss at 30m: instant selectors resolve at the next evaluation; [5m] rate windows ~3 min later;
    # keep_firing_for adds exactly its hold (RQ1 Result 3).
    assert res["MaxLat"]["t_resolve"] == 30
    assert res["ErrRatio"]["t_resolve"] == 33
    assert res["ErrRatio_kff5"]["t_resolve"] == 38
    assert res["ErrRatio_kff15"]["t_resolve"] == 48


def test_witness_files_stay_in_domain(runs):
    # D46: no negative input sample in any generated witness
    _, wit = runs
    for f in sorted(p for p in Path(wit).glob("*.yml") if not p.name.endswith(".rules.yml")):
        doc = yaml.safe_load(open(f, encoding="utf-8"))
        for t in doc["tests"]:
            for s in t["input_series"]:
                assert all(not isinstance(v, float) or v >= 0 for v in expand(str(s["values"]))), f.name


# ------------------------------------------------------------------------------- value domain (D46) -
@pytest.mark.parametrize("t", [None, 0.0, 5.0, -5.0, 0.01, -3600.0])
@pytest.mark.parametrize("counters", [False, True])
def test_magnitudes_are_non_negative(t, counters):
    from silencecheck.witness import magnitudes
    ms = magnitudes(t, counters)
    assert ms and all(lo >= 0 and hi >= 0 for lo, hi in ms)


def _model(expr):
    from silencecheck.witness import RuleModel
    return RuleModel({"rule_id": "t", "alert_name": "T", "expr": expr, "source_key": "test"},
                     RecordingIndex([]))


def test_candidates_are_in_domain_for_threshold_zero_and_negative():
    from silencecheck.witness import build_targets, generate_candidates, role_values
    for expr in ["count without (instance) (x) - sum without (instance) (x) - 1 > 0",
                 "avg(a) - avg(b) < -10",
                 "max(sum without (instance) (up == bool 0)) > 0"]:
        m = _model(expr)
        cands = generate_candidates(m, build_targets(m))
        assert cands, expr
        for c in cands:
            for tid, r in c.roles.items():
                assert all(v is None or v >= 0 for v in role_values(r, c.mag, None)), (expr, c.desc)


def test_bool_equality_gets_eq_role():
    from silencecheck.witness import Polarity, build_targets
    m = _model("max(sum without (instance) (up == bool 0)) > 0")
    tg = build_targets(m)[0]
    P = Polarity(m)
    P.pol(tg.X, tg.v)
    assert ("eq", 0.0) in set().union(*P.out.values())

# ------------------------------------------------------------------------------- D47 witnesses ---
D47 = {
    "D47_and_filtered": ("pg_bloat_btree_bloat_pct > 80 and on (idxname) (pg_bloat_btree_real_size > 100000000)",
                         "L3a"),
    "D47_and_raw": ("x > 80 and on (job) y", "L3a"),
    "D47_join_left": ("x / on (job) group_left y > 0.5", "L3b"),
    "D47_join_right": ('(m{state="P"} - on (set) group_right m{state="S"}) / 1000 > 30', "L3b"),
}


@pytest.fixture(scope="module")
def d47_runs(tmp_path_factory):
    if not HAVE_PROMTOOL:
        pytest.skip("promtool not available")
    work = tmp_path_factory.mktemp("work47")
    wit = tmp_path_factory.mktemp("wit47")
    rules = [{"rule_id": "t_" + k, "alert_name": k, "expr": e, "source_key": "test"} for k, (e, _) in D47.items()]
    with cf.ThreadPoolExecutor(4) as ex:
        res = list(ex.map(lambda r: witness_rule(r, RecordingIndex([]), str(work), str(wit)), rules))
    yield {r["alert_name"]: x for r, x in zip(rules, res)}
    shutil.rmtree(work, ignore_errors=True)


@pytest.mark.parametrize("name", sorted(D47))
def test_d47_hazards_are_confirmed_by_promtool(d47_runs, name):
    r = d47_runs[name]
    assert r["confirmed"], r.get("reason_detail")
    assert r["promtool_exit"] == 0
    assert r["observed_subtype"] == D47[name][1]
    assert r["v0_level"] == "L3"

# ------------------------------------------------------------------------------- v1.2 witnesses ---
V12 = {
    "V12_U": ("min by (job) (queue_depth) > 10 unless on(job) (count by (job) (up == 0) > 0)", "L3a", "scrape-failure"),
    "V12_C1b": ("sum by (container) (rate(errors_total[5m])) > 5", "L3a", None),
    "V12_I": ("sum by (node) (rate(x_total[5m]) * on() group_left(node) leader_info) > 10", "L3a", "one-side-single"),
    "V12_O": ("(sum by (job) (rate(a_total[5m])) or sum by (job) (rate(b_total[5m]))) < 1", "L3a",
              "partner-on-deleted"),
    "V12_Vi": ("x > 80 and on() (y > 5)", "L3a", None),
}


@pytest.fixture(scope="module")
def v12_runs(tmp_path_factory):
    if not HAVE_PROMTOOL:
        pytest.skip("promtool not available")
    work = tmp_path_factory.mktemp("work12")
    wit = tmp_path_factory.mktemp("wit12")
    rules = [{"rule_id": "t_" + k, "alert_name": k, "expr": e, "source_key": "test"} for k, (e, _, _) in V12.items()]
    with cf.ThreadPoolExecutor(5) as ex:
        res = list(ex.map(lambda r: witness_rule(r, RecordingIndex([]), str(work), str(wit)), rules))
    yield {r["alert_name"]: x for r, x in zip(rules, res)}
    shutil.rmtree(work, ignore_errors=True)


@pytest.mark.parametrize("name", sorted(V12))
def test_v12_gap_hazards_are_confirmed_by_promtool(v12_runs, name):
    r = v12_runs[name]
    assert r["confirmed"], r.get("reason_detail")
    assert r["observed_subtype"] == V12[name][1]
    if V12[name][2]:
        assert V12[name][2] in r["candidate"]


def test_v12_recording_rule_output_path_witness(tmp_path):
    if not HAVE_PROMTOOL:
        pytest.skip("promtool not available")
    rec = {"record": "job:err:high", "expr": "sum by (job) (rate(errors_total[5m])) > 10", "rule_id": "r1",
           "source_key": "test", "file_path": "f"}
    r = witness_rule({"rule_id": "t_R", "alert_name": "R", "expr": "job:err:high", "source_key": "test",
                      "file_path": "f"}, RecordingIndex([rec]), str(tmp_path / "w"), None)
    assert r["confirmed"] and r["observed_subtype"] == "L3a"     # pre-threshold read inside the definition


# ----------------------------------------------------------------------- D65 second search pass ---
MEMLOAD = ("(sum(node_memory_MemTotal_bytes) - sum(node_memory_MemFree_bytes + node_memory_Buffers_bytes "
           "+ node_memory_Cached_bytes)) / sum(node_memory_MemTotal_bytes) * 100 > 85")


def test_second_pass_covers_the_full_first_order():
    from silencecheck.witness import (MAX_CANDIDATES, build_targets, generate_candidates,
                                      second_pass_candidates)
    m = _model(MEMLOAD)
    tgs = build_targets(m)
    assert any({"L3a", "L3b"} <= t.subtypes for t in tgs)        # V(i): L3a+L3b, partial deletions first
    first = generate_candidates(m, tgs)
    second = second_pass_candidates(m, tgs, MAX_CANDIDATES, {c.desc for c in first})
    full_first = generate_candidates(m, tgs, partial_first=False)
    assert second and not ({c.desc for c in second} & {c.desc for c in first})
    assert {c.desc for c in full_first} <= {c.desc for c in first} | {c.desc for c in second}
    assert [c.idx for c in second] == list(range(len(second)))


def test_no_second_pass_for_single_subtype_targets():
    from silencecheck.witness import MAX_CANDIDATES, build_targets, generate_candidates, second_pass_candidates
    m = _model("avg(x) > 80")
    tgs = build_targets(m)
    first = generate_candidates(m, tgs)
    assert not second_pass_candidates(m, tgs, MAX_CANDIDATES, {c.desc for c in first})


def test_second_pass_confirms_memory_load_rule(tmp_path):
    if not HAVE_PROMTOOL:
        pytest.skip("promtool not available")
    r = witness_rule({"rule_id": "t_mem", "alert_name": "HighMemoryLoad", "expr": MEMLOAD, "source_key": "test"},
                     RecordingIndex([]), str(tmp_path / "w"), None)
    assert r["confirmed"], r.get("reason_detail")
    assert r["observed_subtype"] == "L3a" and r["search_pass"] == 2
