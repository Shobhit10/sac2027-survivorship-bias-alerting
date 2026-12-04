"""RQ1 offline: classify each (rule, variant) resolution as L1 / L2 / L3a / L3b.

At t=35m (after telemetry loss at 26m and after range windows have drained) we test, with promtool
promql_expr_test asserting an EMPTY result:
  - the rule's pre-threshold expression (value present -> L3a candidate; empty -> L3b/L1/L2)
  - the rule's input selector presence via absent(...) (present -> inputs still return data)
A failing assertion means "non-empty". Reuses the series generator from rq1_offline.py.
"""
import json, re, subprocess
from pathlib import Path
import rq1_offline as R

HERE = Path(__file__).resolve().parent
T = 35
PRE = {
 "ErrRatio": 'sum(rate(http_requests_total{job="svc",code=~"5.."}[5m])) / sum(rate(http_requests_total{job="svc"}[5m]))',
 "ErrSum": 'sum(rate(http_requests_total{job="svc",code=~"5.."}[5m]))',
 "ErrRatioFallback": '(sum(rate(http_requests_total{job="svc",code=~"5.."}[5m])) or vector(0)) / (sum(rate(http_requests_total{job="svc"}[5m])) or vector(1))',
 "MaxLat": 'max(p99_latency_seconds{job="svc"})',
 "AvgLat": 'avg(p99_latency_seconds{job="svc"})',
 "MinLat_safe": 'min(p99_latency_seconds{job="svc"})',
 "HistQ": 'histogram_quantile(0.99, sum by (le) (rate(request_duration_seconds_bucket{job="svc"}[5m])))',
 "Fraction": 'count(instance_healthy{job="svc"} == 0) / count(instance_healthy{job="svc"})',
 "GateCount": 'count(instance_healthy{job="svc"})',
 "TargetDownStock": '100 * (count(up == 0) BY (cluster, job, namespace, service) / count(up) BY (cluster, job, namespace, service))',
}
SEL = {"http": 'http_requests_total{job="svc"}', "lat": 'p99_latency_seconds{job="svc"}', "lat_all": 'p99_latency_seconds{job="svc"}',
       "hist": 'request_duration_seconds_bucket{job="svc"}', "health": 'instance_healthy{job="svc"}', "up": 'up{job="svc"}'}
FAM = {"ErrRatio": "http", "ErrSum": "http", "ErrRatioFallback": "http", "MaxLat": "lat", "AvgLat": "lat", "MinLat_safe": "lat_all",
       "HistQ": "hist", "Fraction": "health", "GateCount": "health", "TargetDownStock": "up"}


def main():
    rows = []
    work = HERE / "l3ab_cases"
    work.mkdir(exist_ok=True)
    for fam in sorted(set(FAM.values())):
        for v in R.VARIANTS:
            test = f"{fam}__{v}"
            exprs = [(name, e) for name, e in PRE.items() if FAM[name] == fam]
            exprs.append(("__inputs_absent__", "absent(" + SEL[fam] + ")"))
            tl = ["rule_files: []", "evaluation_interval: 1m", "tests:", f"  - name: {test}", "    interval: 1m", "    input_series:"]
            for s, vals in R.build_series(fam, v):
                tl += [f"      - series: {R.yq(s)}", f"        values: {R.yq(vals)}"]
            tl.append("    promql_expr_test:")
            for _, e in exprs:
                tl += [f"      - expr: {R.yq(e)}", f"        eval_time: {T}m", "        exp_samples: []"]
            fn = work / f"{test}.yml"
            fn.write_text("\n".join(tl) + "\n", encoding="utf-8")
            p = subprocess.run([R.PROMTOOL, "test", "rules", fn.name], cwd=work, capture_output=True, text=True)
            out = p.stdout + p.stderr
            (work / f"{test}.log").write_text(out, encoding="utf-8")
            got = {}
            for m in re.finditer(r'expr:\s*"(.*?)",\s*time:\s*\d+m,\s*\n\s*exp:.*?\n\s*got:\s*(.*?)\n', out, re.S):
                got[m.group(1).replace('\\"', '"')] = m.group(2).strip()
            inputs_absent = ("absent(" + SEL[fam] + ")") in got
            for name, e in exprs[:-1]:
                rows.append({"test": test, "rule": name, "pre_threshold_present": e in got, "pre_value": got.get(e),
                             "inputs_all_absent": inputs_absent})
    (HERE / "rq1_l3ab.json").write_text(json.dumps(rows, indent=1), encoding="utf-8")
    for r in rows:
        print(f"{r['test']:22s} {r['rule']:17s} pre_present={r['pre_threshold_present']!s:5s} value={str(r['pre_value'])[:28]:28s} inputs_all_absent={r['inputs_all_absent']}")


if __name__ == "__main__":
    main()