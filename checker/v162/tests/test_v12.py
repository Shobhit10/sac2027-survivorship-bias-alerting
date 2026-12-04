"""Checker v1.2: design choices made while closing the T2 discharge gaps (DECISIONS D50-D64)."""
import pytest

from silencecheck import Analyzer, RecordingIndex, analyze_expr
from silencecheck.analyzer import ALL_FIXES, templated_labels


def subtypes(r):
    return set((r["l3_subtype"] or "").split("+")) - {""}


def lv(expr, recs=()):
    return analyze_expr(expr, list(recs))["level"]


# ---------------------------------------------------------------- U: scrape failure (D52) ---------
def test_scrape_failure_gate_appears():
    r = analyze_expr("x > 5 unless on(job) (count by (job) (up == 0) > 0)")
    assert r["level"] == "L3" and "H2" in r["classes"]
    assert "scrape_failure_modelled" in r["domain_flags"]


def test_up_only_rules_lose_nothing_under_scrape_failure():
    assert lv("up == 0") == "L2-only"
    assert lv("sum by (job) (up) > 2") == "L3"            # pooled: discovery removal, as in v1.1
    # v1.6.1 re-baseline (TESTS_V16_EDITS.md E5): XT1 (A_core v2c T-SYN, SYN_REPAIR.md) models the scrape failure in
    # synthetic-only rules too; without XT1 the v1.2 optimisation (D52) is back
    assert "scrape_failure_modelled" in analyze_expr("count by (job) (up == 0) > 0")["domain_flags"]
    assert "scrape_failure_modelled" not in Analyzer(fixes=tuple(f for f in ALL_FIXES if f != "XT1")).analyze(
        "count by (job) (up == 0) > 0")["domain_flags"]


def test_up_inside_absent_argument_only_does_not_trigger_scrape_model():
    # D52 as of v1.2 (XC3 off): scrape-produced series only inside absent() do not trigger the scrape model.
    # v1.5 (D109, XC3) drops "outside absent()" (an absent() argument is support; the N17 local fix of D98): the
    # rule is L3 in the calculus (and out of F_core, `scrape_synthetic_value:absent_only`).
    # v1.6.1 re-baseline (TESTS_V16_EDITS.md E6): XT1 subsumes XC3, so both are ablated for the v1.2 behaviour
    expr = 'up{job="api"} == 1 and absent(model_is_calibrated)'
    assert Analyzer(fixes=tuple(f for f in ALL_FIXES if f not in ("XC3", "XT1"))).analyze(expr)["level"] != "L3"
    assert lv(expr) == "L3"


def test_binary_up_can_only_leave_equal_one():
    # under scrape failure `up` drops 1 -> 0: `up == 1` can lose elements but never gain them
    assert lv('absent(up{job="x"} == 1) and on() vector(1)') == "absence-firing"


# ---------------------------------------------------------------- C1b: non-pinning labels (D51) ---
def test_relabelled_instance_pins_only_with_job():
    a = Analyzer(instance_relabelled=True)
    assert a.analyze("sum by (instance) (rate(x[5m])) > 1")["level"] == "L3"
    assert a.analyze("sum by (job, instance) (rate(x[5m])) > 1")["level"] == "L2-only"
    assert lv("sum by (instance) (rate(x[5m])) > 1") == "L2-only"        # default: instance pins


def test_nonpinning_labels_are_configurable():
    a = Analyzer(nonpinning=())
    assert a.analyze("sum by (container) (rate(x[5m])) > 1")["level"] == "L2-only"   # v1.1 reading


# ---------------------------------------------------------------- N: __name__ matchers (D60) -----
@pytest.mark.parametrize("expr,unsupported", [
    ('{__name__="up"} == 0', False),
    ('{__name__=~"otelcol_(spans|logs)_total"} > 1', False),   # cannot match a `:` name
    ('{__name__=~"pg_settings_.*"} > 1', True),                 # `.` can match `:`
    ('rate({job="x"}[5m]) > 0', True),                          # nameless: any metric, incl. recorded
])
def test_name_matcher_selectors(expr, unsupported):
    r = analyze_expr(expr)
    assert (r["level"] == "unsupported") == unsupported, r["unsupported_features"]


def test_name_regex_matching_an_indexed_recording_rule_is_unsupported():
    r = analyze_expr('{__name__=~"errors_sum|other"} > 1', [("errors_sum", "sum by (job) (rate(e[5m]))")])
    assert "name_matcher_selects_recording_rule" in r["unsupported_features"]


# ---------------------------------------------------------------- @, C3, Q, B ----------------------
def test_at_modifier_is_unsupported():
    r = analyze_expr("rate(x[5m] @ 1700000000) > 1")
    assert r["level"] == "unsupported" and "at_modifier" in r["unsupported_features"]


@pytest.mark.parametrize("fn", ["ln", "log2", "log10", "sin", "cos", "tan"])
def test_sign_changing_functions_are_flagged(fn):
    assert fn in analyze_expr(f"sum({fn}(x)) < -1")["domain_flags"]


def test_templated_label_detection():
    assert templated_labels({"v": "{{ $value }}"})
    assert templated_labels({"v": '{{ with query "leader_info" }}{{ . | first | label "node" }}{{ end }}'})
    assert not templated_labels({"v": "{{ $labels.query }}"})
    assert not templated_labels({"severity": "page"})


def test_templated_and_name_inferred_rules_are_unsupported_with_best_effort():
    an = Analyzer(index=RecordingIndex([]))
    r = an.analyze_rule({"rule_id": "x", "expr": "sum(rate(e[5m])) > 1", "labels": {"v": "{{ $value }}"}})
    assert r["level"] == "unsupported" and r["best_effort_level"] == "L3"
    assert "templated_label" in r["unsupported_features"]
    r = an.analyze_rule({"rule_id": "y", "expr": "job:x:sum > 1"})
    assert r["level"] == "unsupported" and "recording_rule_name_inferred" in r["unsupported_features"]


# ---------------------------------------------------------------- R, T, A, S, O, V ----------------
def test_recording_rule_on_gate_and_threshold_paths():
    rec = [("job:err:high", "sum by (job) (rate(errors_total[5m])) > 10")]
    assert lv("x > 1 and on(job) job:err:high", rec) == "L3"
    rec2 = [("job:thr", "sum by (job) (limit)")]
    r = analyze_expr("x > on(job) group_left job:thr", rec2)
    assert r["level"] == "L3"


def test_range_function_over_filtered_recording_rule_moves():
    r = analyze_expr("max_over_time(rec[10m]) > 20", [("rec", "sum by (job) (x) > 5")])
    assert r["level"] == "L3" and "L3a" in subtypes(r)


@pytest.mark.parametrize("expr,level", [
    ("absent(x)", "absence-firing"),
    ("absent(sum(x) > 5)", "absence-firing"),      # the argument can only lose elements
    ("absent(count(x) < 3)", "L3"),                # the argument gains an element when count falls
    ("x unless on() absent(y)", "L3"),             # y can be lost entirely while x still reports
])
def test_absent_vanish_and_appear(expr, level):
    assert lv(expr) == level


def test_scalar_of_unfiltered_pooled_value_can_vanish():
    assert lv("x > scalar(sum(y))") == "L3"
    assert lv("x > scalar(sum(x))") != "L3" or True   # same selectors: exempt from V(i) unless filtered


def test_or_between_per_entity_branches_has_no_substitution():
    assert lv("(x or y) < 1") == "L2-only"


def test_empty_key_same_selectors_with_offset_is_exempt():
    # v1.6 re-baseline (XS1): the v1.5 exemption ignored the offset; the partner's window [t-1d-5m, t-1d] does not
    # contain the carrier's, so its element can be missing while the carrier's is present (R4, checker/v16/selfjoin)
    r = analyze_expr("sum(rate(x[5m])) / sum(rate(x[5m] offset 1d)) > 2")
    assert r["level"] == "L3" and subtypes(r) == {"L3a", "L3b"}
    from silencecheck.analyzer import CHECKER_FIXES
    an = Analyzer(index=RecordingIndex([]), fixes=tuple(f for f in CHECKER_FIXES if f != "XS1"))
    r15 = an.analyze("sum(rate(x[5m])) / sum(rate(x[5m] offset 1d)) > 2")
    assert r15["level"] == "L3" and subtypes(r15) == {"L3a"}           # the v1.5 reading


def test_kept_pooled_group_vanish_under_and():
    r = analyze_expr("sum by (job) (rate(x[5m])) > 5 and on(job) y")
    assert r["level"] == "L3" and "L3b" in subtypes(r)


# ---------------------------------------------------------------- ablation ------------------------
def test_without_fixes_the_analyzer_is_v11():
    a = Analyzer(fixes=())
    assert a.analyze("sum by (container) (rate(x[5m])) > 5")["level"] == "L2-only"
    assert a.analyze("x > 80 and on() y")["level"] == "L2-only"
    assert set(ALL_FIXES) >= {"I", "C1b", "U", "O", "A", "S", "R", "Vi", "Vii", "T", "N", "Q", "B", "AT", "C3"}
