"""Tests of the direction calculus, identity tracking, gates, recording rules and flags."""
import pytest

from silencecheck import Analyzer, RecordingIndex, analyze_expr
from silencecheck.analyzer import ALL_FIXES


def lv(expr, **kw):
    return analyze_expr(expr, **kw)["level"]


def c1a(expr):
    """v1.6.2 (release/TESTS_V162_EDITS.md R8): the legacy calculus under premise C1a (every series carries every
    default identity label), i.e. without D132/XA1; the pre-v1.6.2 expectations below hold exactly for it."""
    return Analyzer(index=RecordingIndex([]), fixes=tuple(f for f in ALL_FIXES if f != "XA1")).analyze(
        expr, "test", "test", "test.yaml")


# ------------------------------------------------------------------ direction table (spec 3) ---
@pytest.mark.parametrize("expr,level", [
    ("sum(x) > 5", "L3"),             # sum pooled {down}
    ("sum(x) < 5", "deletion-safe"),
    ("count(x) > 5", "L3"),           # count pooled {down}
    ("count(x) < 5", "deletion-safe"),
    ("max(x) > 5", "L3"),             # max pooled {down}
    ("max(x) < 5", "deletion-safe"),
    ("min(x) > 5", "deletion-safe"),  # min pooled {up}
    ("min(x) < 5", "L3"),
    ("avg(x) > 5", "L3"),             # avg pooled {up,down}
    ("avg(x) < 5", "L3"),
    ("stddev(x) > 5", "L3"),
    ("group(x) > 0", "deletion-safe"),  # group: constant 1
    ("histogram_quantile(0.99, sum by (le) (rate(h_bucket[5m]))) > 1", "L3"),
    ("histogram_quantile(0.99, sum by (le) (rate(h_bucket[5m]))) < 1", "L3"),
    ("histogram_quantile(0.99, sum by (instance, le) (rate(h_bucket[5m]))) > 1", "L2-only"),
    ("sum(a) / sum(b) > 0.1", "L3"),
    ("sum(a) / sum(b) < 0.1", "L3"),
    ("sum(a) - sum(b) > 1", "L3"),
    ("time() - max(ts) > 600", "deletion-safe"),   # max {down} -> time()-max {up}
    ("time() - min(ts) > 600", "L3"),
    ("rate(x[5m]) > 1", "L2-only"),
    ("deriv(x[5m]) > 1", "L2-only"),
    ("clamp_min(sum(x), 1) > 5", "L3"),
    ("abs(sum(x)) < 5", "L3"),
    ("vector(1)", "L2-only"),
])
def test_direction_table(expr, level):
    assert lv(expr) == level


def test_share_of_total_moves_up():
    # per-entity value divided by a pooled total: deletion of others raises the share
    assert lv("x / ignoring(instance) group_left sum without(instance) (x) > 0.5") == "deletion-safe"
    assert lv("x / ignoring(instance) group_left sum without(instance) (x) < 0.1") == "L3"


def test_vector_vs_vector_comparison_uses_both_operands():
    r = analyze_expr("max_over_time(members[5m]) < on(service) group_left count by (service) (members)")
    assert r["level"] == "L3"


def test_negative_constant_flips_direction():
    assert lv("sum(x) * -1 < -5") == "L3"
    assert "negative_constant" in analyze_expr("sum(x) * -1 < -5")["domain_flags"]


def test_equality_respects_lower_bound():
    assert lv("sum by (job) (up) == 0") == "deletion-safe"   # cannot leave 0 by deleting
    assert lv("max(x) == 0") == "deletion-safe"
    assert lv("stdvar(x) != 0") == "L3"
    assert lv("count(x) % 2 == 0") == "L3"


# ------------------------------------------------------------------ pooling / identity labels ---
@pytest.mark.parametrize("expr,level", [
    ("sum by (job) (x) > 1", "L3"),
    ("sum by (pod) (x) > 1", "L2-only"),
    ("sum by (node, job) (x) > 1", "L2-only"),
    ("sum without (instance) (x) > 1", "L3"),
    ("sum without (cpu, mode) (x) > 1", "L2-only"),
    ("max by (job) (sum by (instance) (x)) > 1", "L3"),          # instance present, then dropped
    ("max without (pod) (sum by (instance) (x)) > 1", "L2-only"),  # pod already gone: no pooling
    ("sum without (status) (sum by (job, status) (x)) > 1", "L3"),  # input already pooled
])
def test_pooling(expr, level):
    # v1.6.2 R8: `level` is the C1a reading's (unchanged); D132 (XA1) adds the reading in which the series lack the
    # grouping identity label, where `by (pod)` / `by (node, job)` is one label-less pooled group
    assert c1a(expr)["level"] == level
    assert lv(expr) == {"sum by (pod) (x) > 1": "L3", "sum by (node, job) (x) > 1": "L3"}.get(expr, level)


def test_join_brings_identity_label_back():
    e = "sum by (node) (x * on(namespace, pod) group_left(node) kube_pod_info) > 1"
    assert c1a(e)["level"] == "L2-only"     # v1.6.2 R8: the C1a reading
    assert lv(e) == "L3"                    # D132: `node`/`pod` need not be on the series


def test_one_to_one_on_keeps_only_matching_labels():
    # after `on(job)` the output has only `job`, so a later `sum by (job)` pools (spec rule)
    assert lv("sum by (job) (a / on(job) b) > 1") == "L3"


def test_without_that_keeps_instance_is_flagged():
    r = analyze_expr("sum without (endpoint) (x) > 1")
    assert r["level"] == "L3"
    assert "without_pools_but_keeps_instance" in r["domain_flags"]
    assert "without_pools_but_keeps_instance" not in analyze_expr("sum without (instance, pod) (x) > 1")["domain_flags"]


def test_grouping_by_weak_identity_label_is_flagged():
    # v1.2 (D51, condition C1b): `container`/`endpoint` do not pin a series to one target, so this pools
    r = analyze_expr("sum by (container) (rate(x[5m])) > 1")
    assert r["level"] == "L3"
    assert "weak_identity_grouping" in r["domain_flags"]
    assert c1a("sum by (pod, container) (rate(x[5m])) > 1")["level"] == "L2-only"     # v1.6.2 R8: C1a reading
    assert analyze_expr("sum by (pod, container) (rate(x[5m])) > 1")["level"] == "L3"  # D132


# ------------------------------------------------------------------ gates ----------------------------
def test_per_entity_guard_is_L2():
    assert lv("rate(err[5m]) / rate(tot[5m]) > 0.1 and rate(tot[5m]) > 0") == "L2-only"


def test_pooled_count_gate_is_H2():
    r = analyze_expr("rate(err[5m]) > 1 and on() count(up) >= 3")
    assert r["level"] == "L3" and r["classes"] == ["H2"] and r["gate_ops"] == ["and"]


def test_pooled_gate_that_cannot_close_is_deletion_safe():
    # the gate is over the gated selectors themselves, so it cannot vanish while the gated element survives
    r = analyze_expr("rate(err[5m]) > 1 and on() count(rate(err[5m])) < 30")
    assert r["level"] == "deletion-safe"
    # v1.2 (D57, gap V(i)): over other selectors the empty-key gate can vanish with all of them
    assert analyze_expr("rate(err[5m]) > 1 and on() count(up) < 30")["level"] == "L3"


def test_unless_gate_with_pooled_comparison_is_H2():
    r = analyze_expr("up == 0 unless on(job) (sum by (job) (up) == 0)")
    assert r["level"] == "L3" and r["classes"] == ["H2"] and r["gate_ops"] == ["unless"]


def test_unless_exclusion_list_is_L2():
    assert lv("x > 1 unless on(namespace) kube_namespace_labels{excluded=\"true\"}") == "L2-only"


def test_unless_on_presence_is_absence_firing():
    e = "count by (cluster) (kube_node_info) unless on(cluster) count by (cluster) (up{job=\"kubelet\"} == 1)"
    assert lv(e) == "absence-firing"
    assert lv("count by (instance) (build_info offset 2h) unless count by (instance) (build_info)") == "absence-firing"


def test_or_branches_and_absent():
    assert lv("x == 0 or absent(x)") == "absence-firing"
    assert lv("absent(x) or sum(rate(e[5m])) / sum(rate(t[5m])) > 0.1") == "L3"


def test_fallback_that_fires_on_absence():
    r = analyze_expr("(count(redis_instance_info{role=\"master\"}) or vector(0)) < 1")
    assert r["level"] == "absence-firing"
    assert r["fallback_masks_L1"] is True and r["fallback_value_side"] == "violated"


def test_fallback_with_labelled_operand_is_flagged_but_not_H3_fallback():
    r = analyze_expr("(sum by (instance) (rate(e[5m])) or vector(0)) > 5")
    assert r["fallback_masks_L1"] is True
    assert "H3-fallback" not in r["classes"]
    assert r["level"] == "L2-only"


def test_bool_comparison_inside_aggregation():
    e = "sum(up{job=\"etcd\"} == bool 1) without (instance) < ((count(up{job=\"etcd\"}) without (instance) + 1) / 2)"
    r = analyze_expr(e)
    assert r["level"] == "L3"
    assert "bool_comparison" in r["domain_flags"]


# ------------------------------------------------------------------ recording rules -----------------
GRAFANA_REC = ("namespace_job_handler_statuscode:grafana_http_request_duration_seconds_count:rate5m",
               "sum by (namespace, job, handler, status_code) (rate(grafana_http_request_duration_seconds_count[5m]))")
GRAFANA_ALERT = ('100 * sum without (status_code) (namespace_job_handler_statuscode:grafana_http_request_duration_seconds_count:rate5m{status_code=~"5.."}) '
                 '/ sum without (status_code) (namespace_job_handler_statuscode:grafana_http_request_duration_seconds_count:rate5m) > 50')


def test_recording_rule_expansion():
    r = analyze_expr(GRAFANA_ALERT, recording_rules=[GRAFANA_REC])
    assert r["level"] == "L3"
    assert r["recording_rules_expanded"][0]["scope"] == "same_file"
    assert any(p["via"] == GRAFANA_REC[0] for p in r["pooled_aggs"])
    assert "recording_rule_unresolved" not in r["domain_flags"]


def test_unresolved_recording_rule_uses_level_prefix():
    # v1.2 (D62): the level-prefix heuristic is kept as best effort; the level is unsupported (outside F)
    r = analyze_expr(GRAFANA_ALERT)
    assert r["level"] == "unsupported" and r["best_effort_level"] == "L3"
    assert "recording_rule_name_inferred" in r["unsupported_features"]
    assert "recording_rule_unresolved" in r["domain_flags"]
    r2 = analyze_expr("instance:node_cpu_utilisation:rate5m > 0.9")
    assert r2["level"] == "unsupported" and r2["best_effort_level"] == "L2-only"
    assert r2["recording_rules_expanded"][0]["assumed_identity_labels"] == ["instance"]
    r3 = analyze_expr("node_namespace_pod_container:container_cpu:sum > 1")
    assert r3["recording_rules_expanded"][0]["assumed_identity_labels"] == ["container", "node", "pod"]


def test_recursive_recording_rules():
    recs = [("level1:x:sum", "sum by (job) (x)"), ("level2:x:ratio", "level1:x:sum / level1:x:sum offset 1h")]
    r = analyze_expr("level2:x:ratio > 2", recording_rules=recs)
    assert r["level"] == "L3"
    assert {e["name"] for e in r["recording_rules_expanded"]} == {"level1:x:sum", "level2:x:ratio"}


def test_recording_rule_cycle_is_safe():
    recs = [("a:x:sum", "sum(b:x:sum)"), ("b:x:sum", "a:x:sum + 1")]
    r = analyze_expr("a:x:sum > 1", recording_rules=recs)
    assert r["level"] == "unsupported"                                   # v1.2 (D62)
    assert r["best_effort_level"] in ("L3", "deletion-safe", "L2-only")
    assert any(e["scope"] == "cycle" for e in r["recording_rules_expanded"])


def test_recording_definitions_filtered_by_selector_labels():
    recs = [{"record": "q:lat:hq", "expr": "histogram_quantile(0.99, sum by (instance, le) (rate(h_bucket[5m])))",
             "labels": {"quantile": "0.99"}},
            {"record": "q:lat:hq", "expr": "histogram_quantile(0.5, sum by (le) (rate(h_bucket[5m])))",
             "labels": {"quantile": "0.5"}}]
    assert lv('q:lat:hq{quantile="0.99"} > 1', recording_rules=recs) == "L2-only"
    assert lv('q:lat:hq{quantile="0.5"} > 1', recording_rules=recs) == "L3"


def test_same_file_definition_preferred_over_same_repo():
    from silencecheck import Analyzer, RecordingIndex
    recs = [{"record": "job:x:sum", "expr": "sum by (instance) (x)", "rule_id": "a", "source_key": "s",
             "source_repo": "r", "file_path": "dir1/f1.yaml"},
            {"record": "job:x:sum", "expr": "sum by (job) (x)", "rule_id": "b", "source_key": "s",
             "source_repo": "r", "file_path": "dir2/f2.yaml"}]
    an = Analyzer(index=RecordingIndex(recs))
    assert an.analyze("job:x:sum > 1", "s", "r", "dir1/f1.yaml")["level"] == "L2-only"
    assert an.analyze("job:x:sum > 1", "s", "r", "dir2/f2.yaml")["level"] == "L3"
    assert an.analyze("job:x:sum > 1", "s", "r", "dir2/other.yaml")["recording_rules_expanded"][0]["scope"] == "same_dir"


# ------------------------------------------------------------------ unsupported / flags --------------
@pytest.mark.parametrize("expr,feature", [
    ("topk(3, x) > 1", "topk"),
    ("count(count_values(\"v\", x)) > 1", "count_values"),
    ("label_replace(sum(x), \"a\", \"$1\", \"b\", \"(.*)\") > 1", "label_replace"),
    ("max_over_time(rate(x[5m])[1h:5m]) > 1", "subquery"),
    ("quantile_over_time(0.5, x[1h]) > 1", "quantile_over_time"),
    ("quantile(0.9, x) > 1", "quantile"),
])
def test_unsupported(expr, feature):
    r = analyze_expr(expr)
    assert r["level"] == "unsupported"
    assert any(f.startswith(feature) for f in r["unsupported_features"])
    assert r["best_effort_level"] in ("L3", "L2-only", "deletion-safe", "absence-firing")


def test_domain_flags():
    assert "subtraction" in analyze_expr("sum(a) - sum(b) > 1")["domain_flags"]
    assert "deriv" in analyze_expr("deriv(x[5m]) > 1")["domain_flags"]
    assert "delta" in analyze_expr("sum(delta(x[5m])) > 1")["domain_flags"]
    assert "ksm_object_entities" in analyze_expr("sum by (namespace) (kube_pod_info) > 10")["domain_flags"]
    assert "offset" in analyze_expr("x offset 1h > 1")["domain_flags"]


def test_output_fields_present():
    r = analyze_expr("sum(x) > 1")
    for k in ("level", "l3_subtype", "classes", "comparator", "pooled_aggs", "direction_path",
              "domain_flags", "recording_rules_expanded", "notes", "fallback_masks_L1"):
        assert k in r
    assert r["comparator"] == "> 1"
    assert r["pooled_aggs"][0]["op"] == "sum"
