"""v1.1 soundness fix D47 (vector matching without an entity identity label) and FORMAL_MODEL A19
(compositional aggregation directions)."""
import pytest

from silencecheck import Analyzer, RecordingIndex, analyze_expr
from silencecheck.analyzer import ALL_FIXES


def c1a(expr):
    """v1.6.2 (release/TESTS_V162_EDITS.md R9): the legacy calculus under premise C1a, i.e. without D132/XA1."""
    return Analyzer(index=RecordingIndex([]), fixes=tuple(f for f in ALL_FIXES if f != "XA1")).analyze(
        expr, "test", "test", "test.yaml")

PG_BLOAT = "pg_bloat_btree_bloat_pct > 80 and on (idxname) (pg_bloat_btree_real_size > 100000000)"


def subtypes(r):
    return set((r["l3_subtype"] or "").split("+")) - {""}


def outer_dir(r, op):
    return [p["dir"] for p in r["pooled_aggs"] if p["op"] == op and p["grouping"] == "(none)"][-1]


# ------------------------------------------------------------------ D47: set operators ------------
def test_d45_postgresql_bloat_rule_is_now_L3_H2():
    # the v0 false negative found by the v1 negative control (DECISIONS D45)
    r = analyze_expr(PG_BLOAT)
    assert r["level"] == "L3"
    assert r["classes"] == ["H2"] and r["gate_ops"] == ["and"]
    assert subtypes(r) == {"L3a"}


def test_d45_rule_from_the_corpus_is_L3():
    import json
    from pathlib import Path
    from silencecheck import Analyzer, RecordingIndex
    p = Path(__file__).resolve().parents[3] / "corpus" / "pilot" / "rules.jsonl"
    if not p.exists():
        pytest.skip("pilot corpus not present")
    rules = [json.loads(x) for x in open(p, encoding="utf-8") if x.strip()]
    hit = [r for r in rules if r["alert_name"] == "PostgresqlBloatIndexHigh(>80%)"]
    assert hit
    r = Analyzer(index=RecordingIndex([])).analyze_rule(hit[0])
    assert r["level"] == "L3" and "H2" in r["classes"]


@pytest.mark.parametrize("expr,level", [
    ("x > 80 and on (instance) (y > 1e8)", "L2-only"),     # identity label in on(): pinned
    ("x > 80 and on (instance, job) (y > 1e8)", "L2-only"),
    ("x > 80 and ignoring (idxname) (y > 1e8)", "L2-only"),  # ignoring a non-identity label: pinned
    ("x > 80 and ignoring (instance) (y > 1e8)", "L3"),      # ignoring an identity label pools (cf. without)
    ("x > 80 and on (job) y", "L3"),                         # non-empty key: other keys keep y present
    ("x > 80 and on () (y > 5)", "L3"),                      # empty key, but y loses elements to its filter
    ("x > 80 and on () y", "L3"),                            # v1.2 (D57): y can be lost entirely
    ("x > 80 and y", "L2-only"),                             # plain matching keeps identity labels
])
def test_and_gate_matching(expr, level):
    r = analyze_expr(expr)
    assert r["level"] == level, r["direction_path"]
    if level == "L3":
        assert r["classes"] == ["H2"] and r["gate_ops"] == ["and"] and subtypes(r) == {"L3a"}


def test_weak_identity_label_in_on_is_not_pinning_and_flagged():
    # v1.2 (D51, condition C1b): a weak label in on() does not pin the gate to the gated target
    r = analyze_expr("x > 5 and on (container) (y > 1)")
    assert r["level"] == "L3"
    assert "weak_identity_matching" in r["domain_flags"]
    assert c1a("x > 5 and on (pod, container) (y > 1)")["level"] == "L2-only"           # v1.6.2 R9: C1a reading
    r = analyze_expr("x > 5 and on (pod, container) (y > 1)")                           # D132: `pod` may be absent
    assert r["level"] == "L3" and r["classes"] == ["H2"]


def test_unless_and_or_are_not_resolved_by_partner_loss():
    # deleting B's suppliers can only make A's elements *appear* under unless (activation, not resolution)
    assert analyze_expr("x > 5 unless on (job) (y > 1)")["level"] != "L3"
    assert analyze_expr("x > 5 or on (job) (y > 1)")["level"] == "L2-only"


def test_absence_driven_side_with_partial_gate_is_L3():
    # v1.2 (D54, gap A): the absent element is gated by y's filtered elements; losing the passing ones
    # closes the gate while the other y series still report (formal L3)
    r = analyze_expr("absent(x) and on () (y > 5)")
    assert r["level"] == "L3" and "H2" in r["classes"]
    assert analyze_expr("absent(x) and on () vector(1)")["level"] == "absence-firing"


# ------------------------------------------------------------------ D47: joins --------------------
def test_group_left_partner_on_non_identity_label():
    # partner in the vector threshold: the output vanishes, the pre-threshold value x persists (L3a)
    r = analyze_expr("x > on (job) group_left y")
    assert r["level"] == "L3"
    assert r["classes"] == ["H2"] and r["gate_ops"] == ["join"] and subtypes(r) == {"L3a"}
    # partner inside the pre-threshold value: it vanishes (L3b)
    r = analyze_expr("x / on (job) group_left y > 0.5")
    assert r["level"] == "L3"
    assert r["classes"] == ["H2"] and r["gate_ops"] == ["join"] and subtypes(r) == {"L3b"}


def test_group_left_partner_on_identity_label_is_pinned():
    assert analyze_expr("x / on (instance) group_left y > 0.5")["level"] == "L2-only"
    e = "x / on (namespace, pod) group_left (node) kube_pod_info > 0.5"
    assert c1a(e)["level"] == "L2-only"                                   # v1.6.2 R9: C1a reading
    r = analyze_expr(e)        # D132: kube_pod_info's `pod` does not name the scraped target (kube-state-metrics)
    assert r["level"] == "L3" and r["classes"] == ["H2"]


def test_group_right_mongodb_replication_lag_from_corpus_shape():
    r = analyze_expr('(mongodb_rs_members_optimeDate{member_state="PRIMARY"} - on (set) group_right '
                     'mongodb_rs_members_optimeDate{member_state="SECONDARY"}) / 1000 > 30')
    assert r["level"] == "L3" and "join" in r["gate_ops"] and subtypes(r) == {"L3b"}


def test_bare_join_output_is_L3b():
    r = analyze_expr("x * on (job) group_left y")
    assert r["level"] == "L3" and subtypes(r) == {"L3b"} and r["gate_ops"] == ["join"]


def test_pooled_partner_group_can_vanish_when_key_is_non_empty():
    r = analyze_expr("x / on (job) group_left max by (job) (y) > 0.5")
    assert r["level"] == "L3" and subtypes(r) == {"L3b"} and r["classes"] == ["H3"]
    r = analyze_expr('sum by (job) (rate(x{code="5xx"}[5m])) / sum by (job) (rate(x[5m])) > 0.1')
    assert subtypes(r) == {"L3a", "L3b"}


def test_pooled_partner_with_empty_key():
    # v1.2 (D57, gap V(i)): sum(a)/sum(b): a's only group can vanish while b still reports (M-vanish)
    r = analyze_expr("sum(rate(err[5m])) / sum(rate(total[5m])) > 0.05")
    assert r["level"] == "L3" and subtypes(r) == {"L3a", "L3b"}
    r = analyze_expr("count(up == 0) / count(up) > 0.1")
    assert r["classes"] == ["H3"] and subtypes(r) == {"L3a", "L3b"}


def test_self_join_over_the_same_unfiltered_selector_is_exempt():
    # AlertmanagerMembersInconsistent shape: the kept element's own series feeds count by (L)
    r = analyze_expr('max_over_time(m{job="a"}[5m]) < on (namespace, service) group_left '
                     'count by (namespace, service) (max_over_time(m{job="a"}[5m]))')
    assert r["level"] == "L3" and subtypes(r) == {"L3a"} and "join" not in r["gate_ops"]


def test_pooled_aggregation_over_vanishing_join_elements():
    r = analyze_expr("sum(x * on (job) group_left y) > 5")
    assert r["level"] == "L3" and "L3b" in subtypes(r)


# ------------------------------------------------------------------ FORMAL_MODEL A19 -------------
# Reconstructed from FORMAL_MODEL.md §0b A19 and literature/notes/S3_04_notes.md §8.5 (the original
# scratch files in checker/_scratch/ were deleted by a clean-up step; see DECISIONS D48).
def test_a19_sum_over_equality_filter_of_inner_sum_goes_up_and_down():
    # Amsterdamer et al. Ex 4.4: 20 -> 40 when a target is lost
    r = analyze_expr("sum(sum by (dept) (sal) == 20)")
    assert r["level"] == "L3"
    assert outer_dir(r, "sum") == "{up,down}"
    r = analyze_expr("sum(sum by (dept) (sal) == 20) < 30")   # resolution needs the sum to go up
    assert r["level"] == "L3" and "L3a" in subtypes(r) and "H3" in r["classes"]


def test_a19_max_over_avg_goes_up_and_down():
    r = analyze_expr("max(avg by (dept) (sal)) > 10")
    assert outer_dir(r, "max") == "{up,down}"
    assert r["level"] == "L3" and subtypes(r) == {"L3a"}


def test_a19_min_over_avg_goes_up_and_down():
    r = analyze_expr("min(avg by (dept) (sal)) < 5")       # plain min would only go up
    assert outer_dir(r, "min") == "{up,down}"
    assert r["level"] == "L3" and subtypes(r) == {"L3a"}
    assert analyze_expr("min(sal) > 1")["level"] == "deletion-safe"


def test_a19_count_over_filter_on_inner_pooled_ratio_can_go_up():
    # an element can *appear* in the filter when the inner ratio moves
    r = analyze_expr("count(sum by (job) (a) / sum by (job) (b) > 0.5) < 2")
    assert outer_dir(r, "count") == "{up,down}"
    assert r["level"] == "L3" and "L3a" in subtypes(r)
