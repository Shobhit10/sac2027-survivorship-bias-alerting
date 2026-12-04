"""Self-join shortcut (R4) scenario builder: writes rules.yml + tests.yml and runs promtool 3.15.0.

The v1.5 shortcut in Analyzer._partners skips a join partner that reads the same unfiltered selector as the kept
side ("post-drain, offsets do not matter"); it ignores ranges, offsets and sample requirements. Scenarios here put
the two sides on different windows / sample needs and a survivor scraped more slowly than a lost target.
"""
import json, os, subprocess, sys
HERE = os.path.dirname(os.path.abspath(__file__))
PROMTOOL = os.environ.get("SILENCECHECK_PROMTOOL", "promtool")
N = 280                         # 15 s slots = 70 min

def slow(v, every=8, n=N):      # one sample every `every` slots (2 min at 15 s)
    out = []
    while len(out) < n:
        out += [str(v)] + ["_"] * (every - 1)
    return " ".join(out[:n])

def counter(step, n=N, stop=None):
    vals = [str(i * step) for i in range(n if stop is None else stop)]
    return " ".join(vals + ["_"] * (n - len(vals)))

RULES = {
    "SelfJoinRate": "max_over_time(q[5m]) > on(namespace) group_left() min by (namespace) (rate(q[1m]))",
    "SelfJoinOffset": "max_over_time(q[5m] offset 1m) > on(namespace) group_left() min by (namespace) (rate(q[1m]))",
    # partner inside the pre-threshold value: its vanish is (H3, M-vanish), the pair v1.5 does not warn
    "SelfJoinMul": "max_over_time(q[5m]) * on(namespace) group_left() min by (namespace) (rate(q[1m])) > 0",
}
CASES = {
    # i1: job fast (15 s scrape, counter); i2: job slow (2 min scrape). Loss: i1's samples stop at 20 m (gap).
    "control": {"i1": counter(30), "i2": slow(1000)},
    "loss": {"i1": counter(30, stop=80), "i2": slow(1000)},
}

def series(vals):
    return [{"series": 'q{instance="i1",job="fast",namespace="n"}', "values": vals["i1"]},
            {"series": 'q{instance="i2",job="slow",namespace="n"}', "values": vals["i2"]}]

def main():
    import yaml
    rules = {"groups": [{"name": "selfjoin", "interval": "1m",
                         "rules": [{"alert": a, "expr": e} for a, e in RULES.items()]}]}
    with open(os.path.join(HERE, "rules.yml"), "w", encoding="utf-8") as fh:
        yaml.safe_dump(rules, fh, sort_keys=False, width=200)
    tests = []
    i2 = {"instance": "i2", "job": "slow", "namespace": "n"}
    i1 = {"instance": "i1", "job": "fast", "namespace": "n"}
    for a in RULES:
        tests.append({"name": f"{a}_control", "interval": "15s", "input_series": series(CASES["control"]),
                      "alert_rule_test": [{"eval_time": "15m", "alertname": a,
                                           "exp_alerts": [{"exp_labels": i1}, {"exp_labels": i2}]},
                                          {"eval_time": "60m", "alertname": a,
                                           "exp_alerts": [{"exp_labels": i1}, {"exp_labels": i2}]}]})
        tests.append({"name": f"{a}_loss", "interval": "15s", "input_series": series(CASES["loss"]),
                      "alert_rule_test": [{"eval_time": "15m", "alertname": a,
                                           "exp_alerts": [{"exp_labels": i1}, {"exp_labels": i2}]},
                                          # post-drain: i1 lost (own key gone, A34); i2 still reports every 2 min
                                          {"eval_time": "60m", "alertname": a, "exp_alerts": []}],
                      # i2 (the surviving target) still reports, in the lhs window and at the instant
                      "promql_expr_test": [{"expr": 'q{instance="i2"}', "eval_time": "60m",
                                            "exp_samples": [{"labels": 'q{instance="i2",job="slow",namespace="n"}',
                                                             "value": 1000}]},
                                           {"expr": 'count(max_over_time(q[5m]))', "eval_time": "60m",
                                            "exp_samples": [{"labels": "{}", "value": 1}]},
                                           {"expr": 'count(rate(q[1m])) or vector(0)', "eval_time": "60m",
                                            "exp_samples": [{"labels": "{}", "value": 0}]}]})
    doc = {"rule_files": ["rules.yml"], "evaluation_interval": "1m", "tests": tests}
    with open(os.path.join(HERE, "tests.yml"), "w", encoding="utf-8") as fh:
        yaml.safe_dump(doc, fh, sort_keys=False, width=100000)
    p = subprocess.run([PROMTOOL, "test", "rules", "tests.yml"], cwd=HERE, capture_output=True, text=True)
    out = (p.stdout + p.stderr)
    with open(os.path.join(HERE, "promtool_out.txt"), "w", encoding="utf-8") as fh:
        fh.write(f"exit={p.returncode}\n{out}")
    print("promtool exit", p.returncode)
    print(out[-3000:])

if __name__ == "__main__":
    main()
