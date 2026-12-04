"""Drill 4 (Table 2 cells): writes rules/d4_baseline.rules.yml and rules/d4_transplant.rules.yml.

The shipped guard (rules/v2c_paper-s-rq4.rules.yml) is copied byte-identical from the artifact and is NOT generated here.
Shapes (all on the catalogue replicas of the synthetic sock-shop world):
  P99     pooled p99 (persists under hidden partial loss)        histogram_quantile(0.99, sum by (le)(rate(B[2m]))) > 150
  Unh     filter-then-count on a per-pod health gauge (empties)  count(H == 0) / count(H) > 0.25
  UnhFB   the same with the fallback idiom (falls back to 0)     (count(H == 0) or on() vector(0)) / count(H) > 0.25
  Slow    filter-then-count on per-pod p99 (empties, range fn)   count(podp99 > 400) / count(podp99) > 0.25
  SlowFB  the same with the fallback idiom                       (count(podp99 > 400) or on() vector(0)) / count(podp99) > 0.25
each with for: 2m and keep_firing_for 0 / 1m / 5m / 15m; absent() companions on the inputs (for: 1m) and, as a
secondary diagnostic, on the rules' own pre-threshold aggregates.
"""
import os

HERE = os.path.dirname(os.path.abspath(__file__))
RULES = os.path.normpath(os.path.join(HERE, "..", "rules"))

B = ('istio_request_duration_milliseconds_bucket{destination_workload="catalogue",'
     'destination_workload_namespace="sock-shop",reporter="destination"}')
H = 'instance_healthy{job="istio-pods-by-annotation",namespace="sock-shop"}'
P99 = 'histogram_quantile(0.99, sum by (le) (rate(%s[2m])))' % B
PODP99 = 'histogram_quantile(0.99, sum by (pod, le) (rate(%s[2m])))' % B
AGG = {
    "P99": P99,
    "Unh": 'count(%s == 0) / count(%s)' % (H, H),
    "UnhFB": '(count(%s == 0) or on() vector(0)) / count(%s)' % (H, H),
    "Slow": 'count(%s > 400) / count(%s)' % (PODP99, PODP99),
    "SlowFB": '(count(%s > 400) or on() vector(0)) / count(%s)' % (PODP99, PODP99),
}
THR = {"P99": 150, "Unh": 0.25, "UnhFB": 0.25, "Slow": 0.25, "SlowFB": 0.25}
KFF = [("0", None), ("1m", "1m"), ("5m", "5m"), ("15m", "15m")]


def q(s):
    return "'" + s.replace("'", "''") + "'"


def baseline():
    L = ["# Drill 4 baseline rules (make_rules.py). Not part of the shipped guard.", "groups:",
         "- name: d4-baseline", "  interval: 30s", "  rules:",
         "  - record: d4:eval_tick", "    expr: vector(1)"]
    for k, e in AGG.items():
        L += ["  - record: d4:agg_%s" % k, "    expr: %s" % q(e)]
    L += ["  - record: d4:inputs_bucket_series", "    expr: %s" % q("count(%s)" % B),
          "  - record: d4:inputs_health_series", "    expr: %s" % q("count(%s)" % H)]
    for k, e in AGG.items():
        for tag, kff in KFF:
            L += ["  - alert: D4_%s_kff%s" % (k, tag), "    expr: %s" % q("(%s) > %g" % (e, THR[k])), "    for: 2m"]
            if kff:
                L += ["    keep_firing_for: %s" % kff]
            L += ["    labels:", "      d4_shape: %s" % k, "      d4_kff: '%s'" % tag]
    absent = [("D4_AbsentIn_Bucket", "absent(%s)" % B), ("D4_AbsentIn_Health", "absent(%s)" % H),
              ("D4_AbsentOut_P99", "absent(%s)" % AGG["P99"]), ("D4_AbsentOut_Unh", "absent(%s)" % AGG["Unh"]),
              ("D4_AbsentOut_UnhFB", "absent(%s)" % AGG["UnhFB"])]
    for n, e in absent:
        L += ["  - alert: %s" % n, "    expr: %s" % q(e), "    for: 1m", "    labels:", "      d4_shape: absent"]
    return "\n".join(L) + "\n"


def transplant():
    # The shipped latch reads paperS:catalogue_suff evaluated earlier in the SAME group. A rule in another group would
    # read a value up to one interval old (shakedown: the transplant read the pre-loss suff = 1 and resolved), so the
    # transplant group evaluates its own copy of the shipped suff expression (verbatim) just before its alerts.
    import yaml
    shipped = yaml.safe_load(open(os.path.join(RULES, "v2c_paper-s-rq4.rules.yml")))
    suff = [r["expr"] for g in shipped["groups"] for r in g["rules"] if r.get("record") == "paperS:catalogue_suff"][0]
    L = ["# Drill 4 EXPLORATORY: v2c's latch clause (as in paperS_latch) on emptying / fallback triggers.",
         "# NOT the shipped guard; d4t:catalogue_suff = the shipped paperS:catalogue_suff expression, verbatim.",
         "groups:", "- name: d4-v2c-transplant", "  interval: 30s", "  rules:",
         "  - record: d4t:eval_tick", "    expr: vector(1)",
         "  - record: d4t:catalogue_suff", "    expr: |-"] + ["      " + x for x in suff.split("\n")]
    for k in ("Unh", "UnhFB"):
        n = "D4T_%s_v2clatch" % k
        e = ('((%s) > %g)\nor on() (\n  max(ALERTS{alertname="%s",alertstate="firing"})\n'
             '  unless on() (d4t:catalogue_suff == 1)\n)') % (AGG[k], THR[k], n)
        L += ["  - alert: %s" % n, "    expr: |-"] + ["      " + x for x in e.split("\n")]
        L += ["    for: 2m", "    labels:", "      d4_shape: %s" % k]
    return "\n".join(L) + "\n"


if __name__ == "__main__":
    os.makedirs(RULES, exist_ok=True)
    for fn, body in (("d4_baseline.rules.yml", baseline()), ("d4_transplant.rules.yml", transplant())):
        with open(os.path.join(RULES, fn), "w", newline="\n") as f:
            f.write(body)
        print("wrote", fn)
