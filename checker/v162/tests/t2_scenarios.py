"""promtool scenarios for the T2 discharge gaps (T2_DISCHARGE.md); copied from _discharge_tests/ (v1.2 regression).

Each scenario is one rule file plus one test file in `promtool/` (one test file per scenario, because
promtool prints expression-test failures without the test name). Every test file has:
- `control`: no loss; the alert fires and keeps firing;
- `hazard`: the loss event of FORMAL_MODEL 1.2 at 20m (discovery removal = stale marker on every
  series of the lost entity; scrape failure = the same for scrape-produced series, while `up` goes
  1 -> 0); the alert is not firing post-drain, and probes show that surviving support still reports.

A scenario *passing* promtool confirms the hazard (the counterexample is real in Prometheus 3.15.0).
The matching analyzer verdicts are asserted, and expected to fail, in `gaps_t2.py`.

Usage (from checker/):  python _discharge_tests/promtool_scenarios.py
Writes promtool/*.yml, runs promtool on each test file, writes promtool_results.json.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
OUT = HERE / "_t2_promtool"   # tests set this to a temporary directory
sys.path.insert(0, str(HERE.parent))
from silencecheck.promtool_io import PROMTOOL as _PT  # noqa: E402
PROMTOOL = Path(_PT)


def g(v):
    """Gauge present at every minute 0..60."""
    return f"{v}x60"


def g_lost(v):
    """Gauge lost at 20m (stale marker, no samples after)."""
    return f"{v}x19 stale"


def c(per_min):
    """Counter increasing by per_min every minute, 0..60."""
    return f"0+{per_min}x60"


def c_lost(per_min):
    return f"0+{per_min}x19 stale"


def alert_checks(alertname, checks):
    out = []
    for t, alerts in checks:
        out.append({"eval_time": f"{t}m", "alertname": alertname,
                    "exp_alerts": [{"exp_labels": dict(a)} for a in alerts]})
    return out


def expr_checks(checks):
    out = []
    for expr, t, samples in checks:
        out.append({"expr": expr, "eval_time": f"{t}m",
                    "exp_samples": [{"labels": lab, "value": val} for lab, val in samples]})
    return out


def scenario(name, gap, rules, control_series, hazard_series, alertname, control_alerts, hazard_alerts,
             probes=(), extra_tests=(), note=""):
    return dict(name=name, gap=gap, rules=rules, control_series=control_series, hazard_series=hazard_series,
                alertname=alertname, control_alerts=control_alerts, hazard_alerts=hazard_alerts,
                probes=list(probes), extra_tests=list(extra_tests), note=note)


A = "A"


def alert_rule(expr, labels=None, for_="2m"):
    r = {"alert": A, "expr": expr, "for": for_}
    if labels:
        r["labels"] = labels
    return r


SCENARIOS = [
    scenario(
        "l1_include_label", "Lemma 1 GAP I: group_left included identity label treated as pinning",
        [alert_rule("sum by (node) (rate(x_total[5m]) * on() group_left(node) leader_info) > 10")],
        {'x_total{instance="e1",job="a",node="n1"}': c(360), 'x_total{instance="e2",job="a",node="n2"}': c(360),
         'leader_info{instance="e3",job="b",node="n3"}': g(1)},
        {'x_total{instance="e1",job="a",node="n1"}': c_lost(360), 'x_total{instance="e2",job="a",node="n2"}': c(360),
         'leader_info{instance="e3",job="b",node="n3"}': g(1)},
        A, [(15, [{"node": "n3"}]), (40, [{"node": "n3"}])], [(15, [{"node": "n3"}]), (40, [])],
        probes=[("count(rate(x_total[5m]))", 40, [("{}", 1)]), ("count(leader_info)", 40, [("{}", 1)]),
                ("sum by (node) (rate(x_total[5m]) * on() group_left(node) leader_info)", 40,
                 [('{node="n3"}', 6)])],
        note="key {node=n3} is owned by e3, which is not lost; the pooled sum persists at 6 (M-persist)"),
    scenario(
        "l1_weak_identity", "Lemma 1 condition C1b fails for the default label `container` (D10)",
        [alert_rule("sum by (container) (rate(errors_total[5m])) > 5")],
        {'errors_total{container="app",instance="e1",job="a"}': c(180),
         'errors_total{container="app",instance="e2",job="a"}': c(180)},
        {'errors_total{container="app",instance="e1",job="a"}': c_lost(180),
         'errors_total{container="app",instance="e2",job="a"}': c(180)},
        A, [(15, [{"container": "app"}]), (40, [{"container": "app"}])], [(15, [{"container": "app"}]), (40, [])],
        probes=[("count(rate(errors_total[5m]))", 40, [("{}", 1)]),
                ("sum by (container) (rate(errors_total[5m]))", 40, [('{container="app"}', 3)])]),
    scenario(
        "l2_up_scrape_failure", "Lemma 2 GAP U: `up` 1->0 under scrape failure (P1 base table) not modelled",
        [alert_rule("min by (job) (queue_depth) > 10 unless on(job) (count by (job) (up == 0) > 0)")],
        {'queue_depth{instance="e1",job="a"}': g(20), 'queue_depth{instance="e2",job="a"}': g(30),
         'up{instance="e1",job="a"}': g(1), 'up{instance="e2",job="a"}': g(1)},
        {'queue_depth{instance="e1",job="a"}': g(20), 'queue_depth{instance="e2",job="a"}': g_lost(30),
         'up{instance="e1",job="a"}': g(1), 'up{instance="e2",job="a"}': "1x19 0x40"},
        A, [(15, [{"job": "a"}]), (40, [{"job": "a"}])], [(15, [{"job": "a"}]), (40, [])],
        probes=[("min by (job) (queue_depth)", 40, [('{job="a"}', 20)]), ("count(up)", 40, [("{}", 2)]),
                ("count by (job) (up == 0)", 40, [('{job="a"}', 1)])],
        extra_tests=[("discovery_removal",
                      {'queue_depth{instance="e1",job="a"}': g(20), 'queue_depth{instance="e2",job="a"}': g_lost(30),
                       'up{instance="e1",job="a"}': g(1), 'up{instance="e2",job="a"}': g_lost(1)},
                      [(15, [{"job": "a"}]), (40, [{"job": "a"}])])],
        note="scrape failure of e2 resolves the alert; discovery removal of e2 (the checker's only loss model, D29) "
             "does not; the pre-threshold min stays at 20 > 10 (M-persist via the unless gate, class H2)"),
    scenario(
        "l2_or_substitute", "Lemma 2 GAP O: `or` substitution between telemetry branches not modelled",
        [alert_rule("(sum by (job) (rate(a_total[5m])) or sum by (job) (rate(b_total[5m]))) < 1")],
        {'a_total{instance="e1",job="j"}': c(30), 'a_total{instance="e3",job="k"}': c(300),
         'b_total{instance="e2",job="j"}': c(300)},
        {'a_total{instance="e1",job="j"}': c_lost(30), 'a_total{instance="e3",job="k"}': c(300),
         'b_total{instance="e2",job="j"}': c(300)},
        A, [(15, [{"job": "j"}]), (40, [{"job": "j"}])], [(15, [{"job": "j"}]), (40, [])],
        probes=[("count(rate(a_total[5m]))", 40, [("{}", 1)]), ("count(rate(b_total[5m]))", 40, [("{}", 1)]),
                ("sum by (job) (rate(a_total[5m])) or sum by (job) (rate(b_total[5m]))", 40,
                 [('{job="j"}', 5), ('{job="k"}', 5)])],
        note="key {job=j} persists; its value is substituted 0.5 -> 5 (M-fallback without a constant)"),
    scenario(
        "l2_absent_vanish", "Lemma 2 GAP A: absent(e) vanishes when e becomes non-empty; not modelled",
        [alert_rule("absent(a unless on(job) b)")],
        {'a{instance="e1",job="j"}': g(1), 'b{instance="e2",job="j"}': g(1), 'b{instance="e3",job="k"}': g(1)},
        {'a{instance="e1",job="j"}': g(1), 'b{instance="e2",job="j"}': g_lost(1), 'b{instance="e3",job="k"}': g(1)},
        A, [(15, [{}]), (40, [{}])], [(15, [{}]), (40, [])],
        probes=[("count(a)", 40, [("{}", 1)]), ("count(b)", 40, [("{}", 1)]),
                ("a unless on(job) b", 40, [('a{instance="e1",job="j"}', 1)])]),
    scenario(
        "l2_recording_output_path", "Lemma 2/6 GAP R: output-path walk does not enter recording rules",
        [{"record": "job:err:high", "expr": "sum by (job) (rate(errors_total[5m])) > 10"},
         alert_rule("job:err:high")],
        {'errors_total{instance="e1",job="a"}': c(360), 'errors_total{instance="e2",job="a"}': c(360)},
        {'errors_total{instance="e1",job="a"}': c_lost(360), 'errors_total{instance="e2",job="a"}': c(360)},
        A, [(15, [{"job": "a"}]), (40, [{"job": "a"}])], [(15, [{"job": "a"}]), (40, [])],
        probes=[("sum by (job) (rate(errors_total[5m]))", 40, [('{job="a"}', 6)]),
                ("count(rate(errors_total[5m]))", 40, [("{}", 1)])]),
    scenario(
        "l2_scalar_nan", "Lemma 2 GAP S: scalar() of an emptied vector is NaN; not modelled (P1 has no rule)",
        [alert_rule("x > scalar(count(y > 5))")],
        {'x{instance="e1",job="a"}': g(10), 'y{instance="e2",job="a"}': g(6), 'y{instance="e3",job="a"}': g(1)},
        {'x{instance="e1",job="a"}': g(10), 'y{instance="e2",job="a"}': g_lost(6), 'y{instance="e3",job="a"}': g(1)},
        A, [(15, [{"instance": "e1", "job": "a"}]), (40, [{"instance": "e1", "job": "a"}])],
        [(15, [{"instance": "e1", "job": "a"}]), (40, [])],
        probes=[("x", 40, [('x{instance="e1",job="a"}', 10)]), ("count(y)", 40, [("{}", 1)]),
                ("count(x > scalar(count(y > 5)))", 40, [])]),
    scenario(
        "l2_kept_side_vanish", "Lemma 2 GAP V(ii): kept-side pooled group vanish (group_left) has no L3b",
        [alert_rule("sum by (job) (rate(x_total[5m])) > on(job) group_left y")],
        {'x_total{instance="e1",job="j"}': c(360), 'x_total{instance="e3",job="k"}': c(360),
         'y{instance="e2",job="j"}': g(1), 'y{instance="e4",job="k"}': g(100)},
        {'x_total{instance="e1",job="j"}': c_lost(360), 'x_total{instance="e3",job="k"}': c(360),
         'y{instance="e2",job="j"}': g(1), 'y{instance="e4",job="k"}': g(100)},
        A, [(15, [{"job": "j"}]), (40, [{"job": "j"}])], [(15, [{"job": "j"}]), (40, [])],
        probes=[("count(rate(x_total[5m]))", 40, [("{}", 1)]), ("count(y)", 40, [("{}", 2)]),
                ("sum by (job) (rate(x_total[5m]))", 40, [('{job="k"}', 6)])],
        note="pre-threshold group {job=j} vanished (M-vanish) while y{job=j} (e2) and x of job k still report"),
    scenario(
        "t2_empty_key_ratio", "T2 / D47 note: empty-key pooled numerator emptied by partial loss (M-vanish)",
        [alert_rule('sum(rate(http_requests_total{code=~"5.."}[5m])) / sum(rate(http_requests_total[5m])) > 0.05')],
        {'http_requests_total{code="500",instance="e1",job="a"}': c(120),
         'http_requests_total{code="200",instance="e1",job="a"}': c(600),
         'http_requests_total{code="200",instance="e2",job="a"}': c(600)},
        {'http_requests_total{code="500",instance="e1",job="a"}': c_lost(120),
         'http_requests_total{code="200",instance="e1",job="a"}': c_lost(600),
         'http_requests_total{code="200",instance="e2",job="a"}': c(600)},
        A, [(15, [{}]), (40, [{}])], [(15, [{}]), (40, [])],
        probes=[("count(rate(http_requests_total[5m]))", 40, [("{}", 1)]),
                ('absent(http_requests_total{code=~"5.."})', 40, [('{}', 1)]),
                ('sum(rate(http_requests_total{code=~"5.."}[5m])) / sum(rate(http_requests_total[5m]))', 40, [])],
        note="the 5xx series exist only on e1 (lazily created); losing e1 empties the numerator while e2's "
             "requests still report: formal L3 (Supp-based), manifestation M-vanish; the numerator selector "
             "itself is absent, so the checker's input-presence criterion excludes it"),
    scenario(
        "t2_empty_key_level", "T2 / D47 note: empty-key family reaching the level (deletion-safe in v1.1)",
        [alert_rule('count(http_requests_total{code="500"}) > 0 and on() count(http_requests_total) > 0')],
        {'http_requests_total{code="500",instance="e1",job="a"}': c(60),
         'http_requests_total{code="200",instance="e1",job="a"}': c(600),
         'http_requests_total{code="200",instance="e2",job="a"}': c(600)},
        {'http_requests_total{code="500",instance="e1",job="a"}': c_lost(60),
         'http_requests_total{code="200",instance="e1",job="a"}': c_lost(600),
         'http_requests_total{code="200",instance="e2",job="a"}': c(600)},
        A, [(15, [{}]), (40, [{}])], [(15, [{}]), (40, [])],
        probes=[("count(http_requests_total)", 40, [("{}", 1)]),
                ('count(http_requests_total{code="500"})', 40, [])]),
    scenario(
        "l5_name_matcher", "Lemma 5 GAP N: recording rule referenced through a __name__ matcher is read as raw",
        [{"record": "job:errors:sum", "expr": "sum by (job) (rate(errors_total[5m]))"},
         alert_rule('{__name__="job:errors:sum"} > 10')],
        {'errors_total{instance="e1",job="a"}': c(360), 'errors_total{instance="e2",job="a"}': c(360)},
        {'errors_total{instance="e1",job="a"}': c_lost(360), 'errors_total{instance="e2",job="a"}': c(360)},
        A, [(15, [{"job": "a"}]), (40, [{"job": "a"}])], [(15, [{"job": "a"}]), (40, [])],
        probes=[('{__name__="job:errors:sum"}', 40, [('job:errors:sum{job="a"}', 6)]),
                ("count(rate(errors_total[5m]))", 40, [("{}", 1)])]),
    scenario(
        "l5_query_label", "Lemma 5 GAP Q: label templated with `query` (S-key violated) is not flagged",
        [alert_rule("rate(errors_total[5m]) > 1",
                    labels={"leader": '{{ with query "leader_info" }}{{ . | first | label "node" }}{{ end }}'},
                    for_="10m")],
        {'errors_total{instance="e1",job="a"}': c(120), 'leader_info{instance="e3",job="b",node="n3"}': g(1)},
        {'errors_total{instance="e1",job="a"}': c(120), 'leader_info{instance="e3",job="b",node="n3"}': g_lost(1)},
        A,
        [(15, [{"instance": "e1", "job": "a", "leader": "n3"}]), (25, [{"instance": "e1", "job": "a", "leader": "n3"}]),
         (40, [{"instance": "e1", "job": "a", "leader": "n3"}])],
        [(15, [{"instance": "e1", "job": "a", "leader": "n3"}]), (25, []),
         (40, [{"instance": "e1", "job": "a"}])],
        probes=[("rate(errors_total[5m])", 25, [('{instance="e1",job="a"}', 2)]), ("count(leader_info)", 25, [])],
        note="loss of e3 (not in the expression) re-keys the alert: the old key resolves at 20m while errors "
             "persist; the new key fires again only after `for`"),
]


def build(s):
    rules_name = f"{s['name']}.rules.yml"
    test_name = f"{s['name']}.yml"
    rules = {"groups": [{"name": "discharge", "interval": "1m", "rules": s["rules"]}]}
    tests = []
    tests.append({"name": "control", "interval": "1m",
                  "input_series": [{"series": k, "values": v} for k, v in s["control_series"].items()],
                  "alert_rule_test": alert_checks(s["alertname"], s["control_alerts"])})
    tests.append({"name": "hazard", "interval": "1m",
                  "input_series": [{"series": k, "values": v} for k, v in s["hazard_series"].items()],
                  "alert_rule_test": alert_checks(s["alertname"], s["hazard_alerts"]),
                  "promql_expr_test": expr_checks(s["probes"])})
    for tname, series, alerts in s["extra_tests"]:
        tests.append({"name": tname, "interval": "1m",
                      "input_series": [{"series": k, "values": v} for k, v in series.items()],
                      "alert_rule_test": alert_checks(s["alertname"], alerts)})
    test = {"rule_files": [rules_name], "evaluation_interval": "1m", "tests": tests}
    head = f"# {s['gap']}\n# {s['note']}\n" if s["note"] else f"# {s['gap']}\n"
    (OUT / rules_name).write_text(yaml.safe_dump(rules, sort_keys=False, width=200), encoding="utf-8")
    (OUT / test_name).write_text(head + yaml.safe_dump(test, sort_keys=False, width=200), encoding="utf-8")
    return test_name


def run(test_name, timeout=300):
    p = subprocess.run([str(PROMTOOL), "test", "rules", test_name], cwd=OUT, capture_output=True, text=True,
                       timeout=timeout)
    return p.returncode, (p.stdout + p.stderr).strip()


def main():
    OUT.mkdir(exist_ok=True)
    results = []
    for s in SCENARIOS:
        tn = build(s)
        code, out = run(tn)
        results.append({"scenario": s["name"], "gap": s["gap"], "test_file": f"promtool/{tn}",
                        "promtool_exit": code, "passed": code == 0, "output": out[-2000:]})
        print(f"{'PASS' if code == 0 else 'FAIL'}  {s['name']}")
        if code != 0:
            print(out[-1500:])
    (HERE / "promtool_results.json").write_text(json.dumps(results, indent=1), encoding="utf-8")
    return 0 if all(r["passed"] for r in results) else 1


if __name__ == "__main__":
    sys.exit(main())
