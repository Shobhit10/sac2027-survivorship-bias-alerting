"""RQ1 offline semantics matrix (exact, promtool 3.15.0).

Generates promtool unit tests for rule shapes x disappearance variants, asserting "firing" at every minute
from 12m to 55m, runs promtool, and reads the failure list back to recover the per-minute firing state.
A minute counts as FIRING iff its assertion passed or promtool reported a non-empty 'got' (label mismatch).

Timeline (1m samples): healthy t=0..10, service fault from t=11 on the failing entities, telemetry loss at
t=26 on the deleted entities, optional return of the deleted entities at t=40 (healthy, fault over).
"""
import os
import json, re, subprocess
from pathlib import Path

HERE = Path(__file__).resolve().parent
PROMTOOL = os.environ.get("PROMTOOL", "promtool")
N = 4          # entities (pods)
T_END = 60     # last sample minute
LOSS = 26      # telemetry loss minute
BACK = 40      # recovery minute (variant 'recover')
CHECK = range(12, 56)

RULES = {
 "ErrRatio":      ('sum(rate(http_requests_total{job="svc",code=~"5.."}[5m])) / sum(rate(http_requests_total{job="svc"}[5m])) > 0.05', None),
 "ErrRatio_kff5": ('sum(rate(http_requests_total{job="svc",code=~"5.."}[5m])) / sum(rate(http_requests_total{job="svc"}[5m])) > 0.05', "5m"),
 "ErrRatio_kff15":('sum(rate(http_requests_total{job="svc",code=~"5.."}[5m])) / sum(rate(http_requests_total{job="svc"}[5m])) > 0.05', "15m"),
 "ErrSum":        ('sum(rate(http_requests_total{job="svc",code=~"5.."}[5m])) > 5', None),
 "ErrRatioFallback": ('(sum(rate(http_requests_total{job="svc",code=~"5.."}[5m])) or vector(0)) / (sum(rate(http_requests_total{job="svc"}[5m])) or vector(1)) > 0.05', None),
 "AbsentReq":     ('absent(http_requests_total{job="svc"})', None),
 "MaxLat":        ('max(p99_latency_seconds{job="svc"}) > 1', None),
 "AvgLat":        ('avg(p99_latency_seconds{job="svc"}) > 1', None),
 "AbsentLat":     ('absent(p99_latency_seconds{job="svc"})', None),
 "MinLat_safe":   ('min(p99_latency_seconds{job="svc"}) > 1', None),
 "HistQ":         ('histogram_quantile(0.99, sum by (le) (rate(request_duration_seconds_bucket{job="svc"}[5m]))) > 1', None),
 "Gate":          ('(count(instance_healthy{job="svc"} == 0) / count(instance_healthy{job="svc"}) > 0.5) and on() (count(instance_healthy{job="svc"}) >= 3)', None),
 "Fraction":      ('count(instance_healthy{job="svc"} == 0) / count(instance_healthy{job="svc"}) > 0.5', None),
 "TargetDownStock": ('100 * (count(up == 0) BY (cluster, job, namespace, service) / count(up) BY (cluster, job, namespace, service)) > 10', None),
}
FOR = {"AbsentReq": "1m", "AbsentLat": "1m"}
LABELS = {"TargetDownStock": {"cluster": "c1", "job": "svc", "namespace": "ns", "service": "svc"},
          "AbsentReq": {"job": "svc"}, "AbsentLat": {"job": "svc"}}
FAMILY = {"ErrRatio": "http", "ErrRatio_kff5": "http", "ErrRatio_kff15": "http", "ErrSum": "http",
          "ErrRatioFallback": "http", "AbsentReq": "http", "MaxLat": "lat", "AvgLat": "lat", "AbsentLat": "lat",
          "MinLat_safe": "lat_all", "HistQ": "hist", "Gate": "health", "Fraction": "health", "TargetDownStock": "up"}
VARIANTS = ["control", "stale_k1", "stale_half", "stale_mixed", "stale_n-1", "gap_half", "stale_all", "gap_all", "recover_half"]


def seq(values):
    return " ".join(str(v) for v in values)


def counter(inc, alive, stale_at=None):
    out, c = [], 0
    for t in range(T_END + 1):
        if t > 0:
            c += inc(t)
        if stale_at is not None and t == stale_at:
            out.append("stale")
        elif alive(t):
            out.append(c)
        else:
            out.append("_")
    return seq(out)


def gauge(val, alive, stale_at=None):
    out = []
    for t in range(T_END + 1):
        if stale_at is not None and t == stale_at:
            out.append("stale")
        elif alive(t):
            out.append(val(t))
        else:
            out.append("_")
    return seq(out)


def variant_spec(v, family):
    pods = [f"p{i}" for i in range(1, N + 1)]
    failing_default = pods if family == "lat_all" else (pods[:3] if family == "health" else pods[:2])
    spec = {
        "control": (failing_default, [], True, False),
        "stale_k1": (failing_default, pods[:1], True, False),
        "stale_half": (failing_default, pods[:2], True, False),
        "stale_mixed": (failing_default, [pods[0], pods[-1]], True, False),
        "stale_n-1": (pods if family == "lat_all" else (pods[:3]), pods[:3], True, False),
        "gap_half": (failing_default, pods[:2], False, False),
        "stale_all": (failing_default, pods, True, False),
        "gap_all": (failing_default, pods, False, False),
        "recover_half": (failing_default, pods[:2], True, True),
    }
    return spec[v]


def build_series(family, v):
    failing, deleted, use_stale, recover = variant_spec(v, family)
    out = []
    for i in range(1, N + 1):
        p = f"p{i}"
        fail, dele = p in failing, p in deleted

        def alive(t, dele=dele):
            if not dele or t < LOSS:
                return True
            return recover and t >= BACK

        stale_at = LOSS if (dele and use_stale) else None

        def faulty(t, fail=fail):
            return fail and t >= 11 and not (recover and t >= BACK)

        if family == "http":
            out.append((f'http_requests_total{{job="svc",pod="{p}",code="200"}}', counter(lambda t, f=faulty: 0 if f(t) else 600, alive, stale_at)))
            out.append((f'http_requests_total{{job="svc",pod="{p}",code="500"}}', counter(lambda t, f=faulty: 600 if f(t) else 0, alive, stale_at)))
        elif family in ("lat", "lat_all"):
            out.append((f'p99_latency_seconds{{job="svc",pod="{p}"}}', gauge(lambda t, f=faulty: 3 if f(t) else 0.2, alive, stale_at)))
        elif family == "hist":
            out.append((f'request_duration_seconds_bucket{{job="svc",pod="{p}",le="1"}}', counter(lambda t, f=faulty: 0 if f(t) else 600, alive, stale_at)))
            out.append((f'request_duration_seconds_bucket{{job="svc",pod="{p}",le="5"}}', counter(lambda t: 600, alive, stale_at)))
            out.append((f'request_duration_seconds_bucket{{job="svc",pod="{p}",le="+Inf"}}', counter(lambda t: 600, alive, stale_at)))
        elif family == "health":
            out.append((f'instance_healthy{{job="svc",pod="{p}"}}', gauge(lambda t, f=faulty: 0 if f(t) else 1, alive, stale_at)))
        elif family == "up":
            out.append((f'up{{cluster="c1",job="svc",namespace="ns",service="svc",pod="{p}"}}', gauge(lambda t, f=faulty: 0 if f(t) else 1, alive, stale_at)))
    return out


def yq(s):
    return "'" + str(s).replace("'", "''") + "'"


def write_files():
    rl = ["groups:", "  - name: rq1_offline", "    rules:"]
    for name, (expr, kff) in RULES.items():
        rl += [f"      - alert: {name}", f"        expr: {yq(expr)}", f"        for: {FOR.get(name, '2m')}"]
        if kff:
            rl.append(f"        keep_firing_for: {kff}")
        rl.append("        labels: {severity: page}")
    (HERE / "rules_rq1.yml").write_text("\n".join(rl) + "\n", encoding="utf-8")
    tl = ["rule_files:", "  - rules_rq1.yml", "evaluation_interval: 1m", "tests:"]
    for family in sorted(set(FAMILY.values())):
        for v in VARIANTS:
            tl += [f"  - name: {family}__{v}", "    interval: 1m", "    input_series:"]
            for s, vals in build_series(family, v):
                tl += [f"      - series: {yq(s)}", f"        values: {yq(vals)}"]
            tl.append("    alert_rule_test:")
            for name in RULES:
                if FAMILY[name] != family:
                    continue
                labs = dict(LABELS.get(name, {}))
                labs["severity"] = "page"
                lab = "{" + ", ".join(f"{k}: {yq(x)}" for k, x in labs.items()) + "}"
                for t in CHECK:
                    tl.append(f"      - {{eval_time: {t}m, alertname: {name}, exp_alerts: [{{exp_labels: {lab}}}]}}")
    (HERE / "tests_rq1.yml").write_text("\n".join(tl) + "\n", encoding="utf-8")


FAIL_RE = re.compile(r"name:\s*(\S+?),\s*\n\s*alertname:\s*(\S+?),\s*time:\s*(\d+)m,\s*\n\s*exp:\[(.*?)\],\s*\n\s*got:\[(.*?)\]", re.S)


def run_and_parse():
    p = subprocess.run([PROMTOOL, "test", "rules", "tests_rq1.yml"], cwd=HERE, capture_output=True, text=True)
    out = p.stdout + p.stderr
    (HERE / "promtool_rq1.log").write_text(out, encoding="utf-8")
    notfiring, mismatch = set(), set()
    for m in FAIL_RE.finditer(out):
        test, alert, t, exp, got = m.groups()
        (notfiring if got.strip() == "" else mismatch).add((test, alert, int(t)))
    return out, notfiring, mismatch


def summarise(notfiring, mismatch):
    rows = []
    for family in sorted(set(FAMILY.values())):
        for v in VARIANTS:
            test = f"{family}__{v}"
            for name in RULES:
                if FAMILY[name] != family:
                    continue
                st = {t: ((test, name, t) not in notfiring) for t in CHECK}
                trans, prev = [], None
                for t in CHECK:
                    if prev is not None and st[t] != prev:
                        trans.append(f"{'on' if st[t] else 'off'}@{t}")
                    prev = st[t]
                rows.append({"family": family, "variant": v, "rule": name,
                             "first_firing": next((t for t in CHECK if st[t]), None),
                             "transitions": trans,
                             "state": {str(t): st[t] for t in CHECK},
                             "label_mismatch": any((test, name, t) in mismatch for t in CHECK)})
    return rows


if __name__ == "__main__":
    write_files()
    out, nf, mm = run_and_parse()
    rows = summarise(nf, mm)
    (HERE / "rq1_offline_states.json").write_text(json.dumps(rows, indent=1), encoding="utf-8")
    print("assertions not firing:", len(nf), "label mismatches:", len(mm), "| promtool log head:", out.strip().splitlines()[:1])
    marks = (25, 28, 30, 33, 40, 45, 50, 55)
    print("family  variant       rule              first trans   " + " ".join(str(m) for m in marks))
    for r in rows:
        s = " ".join(" F" if r["state"][str(m)] else " ." for m in marks)
        print(f"{r['family']:7s} {r['variant']:13s} {r['rule']:17s} {str(r['first_firing']):5s} {' '.join(r['transitions']) or '-':24s} {s}{' MISMATCH' if r['label_mismatch'] else ''}")
