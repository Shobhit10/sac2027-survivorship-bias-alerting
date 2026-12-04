"""Adversarial rules for the v1.2 re-discharge (T2_DISCHARGE.md §10); copied from _discharge_tests/
(v1.3 regression; the scenario writer is tests/t2_scenarios.py, which writes to a temporary directory).

Fourteen rules in fragment F, none a variant of the 12 discharge scenarios of `promtool_scenarios.py`.
For each rule this file holds:
- the checker input (expression, recording rules) and the sound verdict it should get;
- one promtool scenario (one test file): `control` (no loss) and `hazard` (loss at 20m), with probes.

A scenario that passes promtool shows a real post-drain resolution under a loss of FORMAL_MODEL §1.2.
A rule whose checker verdict is below the sound verdict is then a false negative of checker v1.2.

Used by tests/test_v13_gaps.py (the runner `main()` of the original is left out).
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
CHECKER = HERE.parent
sys.path.insert(0, str(CHECKER))
sys.path.insert(0, str(HERE))

from silencecheck import analyze_expr  # noqa: E402
import t2_scenarios as ps  # noqa: E402
from t2_scenarios import alert_rule, c, c_lost, g, g_lost, scenario  # noqa: E402

E1A = {"instance": "e1", "job": "a"}


def adv(name, mechanism, expr, recs, sound, scen, gap=None):
    """sound: 'L3' (level must be L3), 'L3b' (L3 with M-vanish), 'L3+H2', or 'unsupported|L3'."""
    return dict(name=name, mechanism=mechanism, expr=expr, recs=recs, sound=sound, scen=scen, gap=gap)


def verdict_ok(row, sound):
    lvl, sub, cls = row["level"], row["l3_subtype"] or "", row["classes"]
    if sound == "L3":
        return lvl == "L3"
    if sound == "L3b":
        return lvl == "L3" and "L3b" in sub
    if sound == "L3+H2":
        return lvl == "L3" and "H2" in cls
    if sound == "unsupported|L3":
        return lvl in ("unsupported", "L3")
    raise ValueError(sound)


ADV = [
    adv("v12_or_reverse", "`or` substitution in reverse: the lhs element appears over the rhs value",
        "((rate(x_total[5m]) unless on(job) z) or rate(y_total[5m])) < 50", [], "L3",
        scenario("v12_or_reverse", "K4: reverse `or` substitution",
                 [alert_rule("((rate(x_total[5m]) unless on(job) z) or rate(y_total[5m])) < 50")],
                 {'x_total{instance="e1",job="a"}': c(12000), 'y_total{instance="e1",job="a"}': c(1800),
                  'z{instance="e3",job="a"}': g(1), 'z{instance="e4",job="b"}': g(1)},
                 {'x_total{instance="e1",job="a"}': c(12000), 'y_total{instance="e1",job="a"}': c(1800),
                  'z{instance="e3",job="a"}': g_lost(1), 'z{instance="e4",job="b"}': g(1)},
                 "A", [(15, [E1A]), (40, [E1A])], [(15, [E1A]), (40, [])],
                 probes=[("count(z)", 40, [("{}", 1)]),
                         ("(rate(x_total[5m]) unless on(job) z) or rate(y_total[5m])", 40,
                          [('{instance="e1",job="a"}', 200)])],
                 note="losing e3 removes z{job=a}; x's 200/s replaces y's 30/s under the same key"),
        gap="K4"),
    adv("v12_kept_const_gate", "`and` gate on a filtered per-target series, kept side a constant",
        "vector(1) and on() (x > 5)", [], "L3",
        scenario("v12_kept_const_gate", "K1: V(i) exemption `keep.const` (regression from v1.1)",
                 [alert_rule("vector(1) and on() (x > 5)")],
                 {'x{instance="e1",job="a"}': g(10), 'x{instance="e2",job="a"}': g(1)},
                 {'x{instance="e1",job="a"}': g_lost(10), 'x{instance="e2",job="a"}': g(1)},
                 "A", [(15, [{}]), (40, [{}])], [(15, [{}]), (40, [])],
                 probes=[("count(x)", 40, [("{}", 1)]), ("x > 5", 40, [])]),
        gap="K1"),
    adv("v12_fallback_partner_key", "gate with an `or vector(c)` fallback whose element cannot match the key",
        "rate(x_total[5m]) > 1 and on(job) (sum by (job) (rate(y_total[5m])) or vector(1))", [], "L3",
        scenario("v12_fallback_partner_key", "K2: V(i) exemption `S.fallback` with a non-empty key (regression)",
                 [alert_rule("rate(x_total[5m]) > 1 and on(job) (sum by (job) (rate(y_total[5m])) or vector(1))")],
                 {'x_total{instance="e1",job="a"}': c(120), 'y_total{instance="e2",job="a"}': c(60),
                  'y_total{instance="e3",job="b"}': c(60)},
                 {'x_total{instance="e1",job="a"}': c(120), 'y_total{instance="e2",job="a"}': c_lost(60),
                  'y_total{instance="e3",job="b"}': c(60)},
                 "A", [(15, [E1A]), (40, [E1A])], [(15, [E1A]), (40, [])],
                 probes=[("count(rate(y_total[5m]))", 40, [("{}", 1)]),
                         ("sum by (job) (rate(y_total[5m])) or vector(1)", 40, [('{job="b"}', 1), ("{}", 1)])]),
        gap="K2"),
    adv("v12_fallback_kept_key", "kept side with an `or vector(c)` fallback and a non-empty key (M-vanish)",
        "(sum by (job) (rate(x_total[5m])) or vector(0)) > on(job) group_left y", [], "L3b",
        scenario("v12_fallback_kept_key", "K2: kept side `S.fallback` exemption (manifestation)",
                 [alert_rule("(sum by (job) (rate(x_total[5m])) or vector(0)) > on(job) group_left y")],
                 {'x_total{instance="e1",job="j"}': c(360), 'x_total{instance="e3",job="k"}': c(360),
                  'y{instance="e2",job="j"}': g(1), 'y{instance="e4",job="k"}': g(100)},
                 {'x_total{instance="e1",job="j"}': c_lost(360), 'x_total{instance="e3",job="k"}': c(360),
                  'y{instance="e2",job="j"}': g(1), 'y{instance="e4",job="k"}': g(100)},
                 "A", [(15, [{"job": "j"}]), (40, [{"job": "j"}])], [(15, [{"job": "j"}]), (40, [])],
                 probes=[("count(y)", 40, [("{}", 2)]),
                         ("sum by (job) (rate(x_total[5m])) or vector(0)", 40, [('{job="k"}', 6), ("{}", 0)])],
                 note="the pre-threshold element {job=j} vanishes (M-vanish); v1.2 reports L3a only"),
        gap="K2"),
    adv("v12_scalar_arith_nan", "NaN of scalar() through scalar arithmetic",
        "rate(errors_total[5m]) > scalar(sum(rate(requests_total[5m]))) * 0.01", [], "L3",
        scenario("v12_scalar_arith_nan", "K5: sfn (D55) not propagated through scalar arithmetic",
                 [alert_rule("rate(errors_total[5m]) > scalar(sum(rate(requests_total[5m]))) * 0.01")],
                 {'errors_total{instance="e1",job="api"}': c(120), 'requests_total{instance="lb",job="lb"}': c(6000)},
                 {'errors_total{instance="e1",job="api"}': c(120),
                  'requests_total{instance="lb",job="lb"}': c_lost(6000)},
                 "A", [(15, [{"instance": "e1", "job": "api"}]), (40, [{"instance": "e1", "job": "api"}])],
                 [(15, [{"instance": "e1", "job": "api"}]), (40, [])],
                 probes=[("rate(errors_total[5m])", 40, [('{instance="e1",job="api"}', 2)])]),
        gap="K5"),
    adv("v12_param_arg", "non-constant parameter argument of an element function",
        "clamp_max(rate(x_total[5m]), scalar(sum(rate(cap_total[5m])))) > 1", [], "L3",
        scenario("v12_param_arg", "K6: parameter arguments of clamp*/round ignored",
                 [alert_rule("clamp_max(rate(x_total[5m]), scalar(sum(rate(cap_total[5m])))) > 1")],
                 {'x_total{instance="e1",job="a"}': c(300), 'cap_total{instance="e2",job="c"}': c(30),
                  'cap_total{instance="e3",job="c"}': c(36)},
                 {'x_total{instance="e1",job="a"}': c(300), 'cap_total{instance="e2",job="c"}': c(30),
                  'cap_total{instance="e3",job="c"}': c_lost(36)},
                 "A", [(15, [E1A]), (40, [E1A])], [(15, [E1A]), (40, [])],
                 probes=[("clamp_max(rate(x_total[5m]), scalar(sum(rate(cap_total[5m]))))", 40,
                          [('{instance="e1",job="a"}', 0.5)]),
                         ("count(rate(cap_total[5m]))", 40, [("{}", 1)])],
                 note="the cap falls from 1.1 to 0.5 when e3 is lost; the clamped value persists (M-persist)"),
        gap="K6"),
    adv("v12_bin01_exp", "0/1 refinement of `up` (D52) through exp(): exp(0) = 1 enters `== 1`",
        "min by (job) (rate(x_total[5m])) > 1 unless on(job) (exp(up) == 1)", [], "L3",
        scenario("v12_bin01_exp", "K7: bin01 kept through exp (scrape failure)",
                 [alert_rule("min by (job) (rate(x_total[5m])) > 1 unless on(job) (exp(up) == 1)")],
                 {'x_total{instance="e1",job="a"}': c(120), 'x_total{instance="e2",job="a"}': c(180),
                  'up{instance="e1",job="a"}': g(1), 'up{instance="e2",job="a"}': g(1)},
                 {'x_total{instance="e1",job="a"}': c(120), 'x_total{instance="e2",job="a"}': c_lost(180),
                  'up{instance="e1",job="a"}': g(1), 'up{instance="e2",job="a"}': "1x19 0x40"},
                 "A", [(15, [{"job": "a"}]), (40, [{"job": "a"}])], [(15, [{"job": "a"}]), (40, [])],
                 probes=[("min by (job) (rate(x_total[5m]))", 40, [('{job="a"}', 2)]),
                         ("exp(up) == 1", 40, [('{instance="e2",job="a"}', 1)])],
                 note="scrape failure of e2: x_e2 goes stale, up_e2 = 0, exp(0) = 1 suppresses the alert"),
        gap="K7"),
    adv("v12_rec_static_label", "recording rule whose static label overwrites an identity label",
        "sum by (pod) (x:rate) > 10", [{"record": "x:rate", "expr": "rate(x_total[5m])", "labels": {"pod": "all"}}],
        "L3",
        scenario("v12_rec_static_label", "K8: static labels of recording rules ignored for pinning",
                 [{"record": "x:rate", "expr": "rate(x_total[5m])", "labels": {"pod": "all"}},
                  alert_rule("sum by (pod) (x:rate) > 10")],
                 {'x_total{instance="e1",job="a",pod="p1"}': c(360), 'x_total{instance="e2",job="a",pod="p2"}': c(360)},
                 {'x_total{instance="e1",job="a",pod="p1"}': c_lost(360),
                  'x_total{instance="e2",job="a",pod="p2"}': c(360)},
                 "A", [(15, [{"pod": "all"}]), (40, [{"pod": "all"}])], [(15, [{"pod": "all"}]), (40, [])],
                 probes=[("x:rate", 40, [('x:rate{instance="e2",job="a",pod="all"}', 6)])]),
        gap="K8"),
    adv("v12_kept_same_leaves", "kept side grouped more finely than its partner over the same selectors",
        "sum by (job, code) (rate(r_total[5m])) / on(job) group_left sum by (job) (rate(r_total[5m])) > 0.1", [],
        "L3b",
        scenario("v12_kept_same_leaves", "K3: V(ii) same-leaves exemption (manifestation)",
                 [alert_rule("sum by (job, code) (rate(r_total[5m])) / on(job) group_left "
                             "sum by (job) (rate(r_total[5m])) > 0.1")],
                 {'r_total{code="500",instance="e1",job="a"}': c(360), 'r_total{code="200",instance="e1",job="a"}': c(360),
                  'r_total{code="200",instance="e2",job="a"}': c(600)},
                 {'r_total{code="500",instance="e1",job="a"}': c_lost(360),
                  'r_total{code="200",instance="e1",job="a"}': c_lost(360),
                  'r_total{code="200",instance="e2",job="a"}': c(600)},
                 "A", [(15, [{"code": "200", "job": "a"}, {"code": "500", "job": "a"}]),
                       (40, [{"code": "200", "job": "a"}, {"code": "500", "job": "a"}])],
                 [(15, [{"code": "200", "job": "a"}, {"code": "500", "job": "a"}]), (40, [{"code": "200", "job": "a"}])],
                 probes=[("sum by (job, code) (rate(r_total[5m]))", 40, [('{code="200",job="a"}', 10)])],
                 note="key {code=500} loses its whole group (M-vanish) while the job's total still reports"),
        gap="K3"),
    adv("v12_alerts_inhibition", "inhibition through ALERTS of another rule that the loss makes fire",
        'rate(errors_total[5m]) > 1 unless on(job) ALERTS{alertname="TargetDown",alertstate="firing"}', [],
        "unsupported|L3",
        scenario("v12_alerts_inhibition", "K9: ALERTS read as a scraped series (D13), not outside F",
                 [{"alert": "TargetDown", "expr": "count by (job) (up) < 3", "for": "0m"},
                  alert_rule('rate(errors_total[5m]) > 1 unless on(job) ALERTS{alertname="TargetDown",alertstate="firing"}')],
                 {'errors_total{instance="e1",job="a"}': c(120), 'up{instance="e1",job="a"}': g(1),
                  'up{instance="e2",job="a"}': g(1), 'up{instance="e3",job="a"}': g(1)},
                 {'errors_total{instance="e1",job="a"}': c(120), 'up{instance="e1",job="a"}': g(1),
                  'up{instance="e2",job="a"}': g(1), 'up{instance="e3",job="a"}': g_lost(1)},
                 "A", [(15, [E1A]), (40, [E1A])], [(15, [E1A]), (40, [])],
                 probes=[("rate(errors_total[5m])", 40, [('{instance="e1",job="a"}', 2)]),
                         ('ALERTS{alertname="TargetDown"}', 40,
                          [('ALERTS{alertname="TargetDown",alertstate="firing",job="a"}', 1)])],
                 note="losing e3 fires TargetDown; its ALERTS series suppresses A for e1, whose errors persist"),
        gap="K9"),
    adv("v12_d11_nonpinning", "`without` over an input pooled on non-pinning labels only (D11 with C1b)",
        "min without (code) (sum by (container, code) (rate(x_total[5m]))) < 1", [], "L3",
        scenario("v12_d11_nonpinning", "K10: D11 tests `not ids` instead of `not strong(ids)`",
                 [alert_rule("min without (code) (sum by (container, code) (rate(x_total[5m]))) < 1")],
                 {'x_total{code="500",container="app",instance="e1",job="a"}': c(30),
                  'x_total{code="200",container="app",instance="e2",job="a"}': c(600)},
                 {'x_total{code="500",container="app",instance="e1",job="a"}': c_lost(30),
                  'x_total{code="200",container="app",instance="e2",job="a"}': c(600)},
                 "A", [(15, [{"container": "app"}]), (40, [{"container": "app"}])],
                 [(15, [{"container": "app"}]), (40, [])],
                 probes=[("min without (code) (sum by (container, code) (rate(x_total[5m])))", 40,
                          [('{container="app"}', 10)])]),
        gap="K10"),
    adv("v12_time_fn_output", "time-of function on the output path over a vanishing pooled group",
        "hour(count by (job) (x > 5))", [], "L3",
        scenario("v12_time_fn_output", "K11: resolve() does not descend into time-of functions",
                 [alert_rule("hour(count by (job) (x > 5))")],
                 {'x{instance="e1",job="a"}': g(10), 'x{instance="e2",job="a"}': g(1)},
                 {'x{instance="e1",job="a"}': g_lost(10), 'x{instance="e2",job="a"}': g(1)},
                 "A", [(15, [{"job": "a"}]), (40, [{"job": "a"}])], [(15, [{"job": "a"}]), (40, [])],
                 probes=[("count(x)", 40, [("{}", 1)]), ("count by (job) (x > 5)", 40, [])]),
        gap="K11"),
    adv("v12_scrape_samples_gate", "gate on scrape_samples_scraped, which drops to 0 under scrape failure",
        "sum by (job) (rate(x_total[5m])) > 1 and on(job) (min by (job) (scrape_samples_scraped) > 0)", [], "L3+H2",
        scenario("v12_scrape_samples_gate", "control: U fix on another scraper-synthetic series",
                 [alert_rule("sum by (job) (rate(x_total[5m])) > 1 and on(job) (min by (job) (scrape_samples_scraped) > 0)")],
                 {'x_total{instance="e1",job="a"}': c(120), 'x_total{instance="e2",job="a"}': c(0),
                  'scrape_samples_scraped{instance="e1",job="a"}': g(100),
                  'scrape_samples_scraped{instance="e2",job="a"}': g(100)},
                 {'x_total{instance="e1",job="a"}': c(120), 'x_total{instance="e2",job="a"}': c_lost(0),
                  'scrape_samples_scraped{instance="e1",job="a"}': g(100),
                  'scrape_samples_scraped{instance="e2",job="a"}': "100x19 0x40"},
                 "A", [(15, [{"job": "a"}]), (40, [{"job": "a"}])], [(15, [{"job": "a"}]), (40, [])],
                 probes=[("sum by (job) (rate(x_total[5m]))", 40, [('{job="a"}', 2)])])),
    adv("v12_or_reverse_pooled", "reverse `or` substitution with a pooled lhs",
        "((sum by (job) (rate(x_total[5m])) unless on(job) z) or sum by (job) (rate(y_total[5m]))) < 50", [], "L3",
        scenario("v12_or_reverse_pooled", "control: D53 covers an unpinned lhs",
                 [alert_rule("((sum by (job) (rate(x_total[5m])) unless on(job) z) or sum by (job) (rate(y_total[5m]))) < 50")],
                 {'x_total{instance="e1",job="a"}': c(12000), 'y_total{instance="e2",job="a"}': c(1800),
                  'z{instance="e3",job="a"}': g(1), 'z{instance="e4",job="b"}': g(1)},
                 {'x_total{instance="e1",job="a"}': c(12000), 'y_total{instance="e2",job="a"}': c(1800),
                  'z{instance="e3",job="a"}': g_lost(1), 'z{instance="e4",job="b"}': g(1)},
                 "A", [(15, [{"job": "a"}]), (40, [{"job": "a"}])], [(15, [{"job": "a"}]), (40, [])],
                 probes=[("count(z)", 40, [("{}", 1)])])),
]


def checker_row(a):
    return analyze_expr(a["expr"], a["recs"])
