"""Regression families of PREREG_V161.md section 3: rules, expectations and engine worlds (fuzz oracle format).

Each case: id, family, expr, recs [(record, expr)], expect ("R": L3; "C": not safe-under-declared-schema, i.e. L3 or
conditional/target-key), world (series + removed target + a survivor expression that must keep reporting).
"""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
ORACLE = ROOT / "checker" / "fuzz" / "oracle" / "oracle.exe"
E = "shared:80"


def s(name, target, v0=0.0, slope=0.0, **labels):
    return {"labels": {"__name__": name, **labels}, "target": target, "interval_ms": 15000, "v0": v0, "slope": slope}


CASES = [
    {"id": "MJ-1", "family": "multi-job", "expect": "R",
     "expr": '(x{job="a"} > 1) and on(instance) (y{job="b"} > 0)',
     "series": [s("x", "a", 2, job="a", instance=E), s("y", "b", 1, job="b", instance=E)],
     "remove": "b", "survivor": 'x{job="a"}'},
    {"id": "MJ-2", "family": "multi-job", "expect": "R",
     "expr": 'x{job="a"} * on(instance) group_left() y{job="b"} > 1',
     "series": [s("x", "a", 2, job="a", instance=E), s("y", "b", 1, job="b", instance=E)],
     "remove": "b", "survivor": 'x{job="a"}'},
    {"id": "MJ-3", "family": "multi-job (family prefix)", "expect": "R",
     "expr": "sum by (instance) (node_load1) > 4",
     "series": [s("node_load1", "node", 3, job="node", instance="192.0.2.1:9100"),
                s("node_load1", "ne", 3, job="node-exporter", instance="192.0.2.1:9100")],
     "remove": "ne", "survivor": 'node_load1{job="node"}'},
    {"id": "MP-1", "family": "multi-path", "expect": "C",
     "expr": 'kubelet_running_pods{job="kubelet"} > 0 and on(instance) '
             'container_memory_working_set_bytes{job="kubelet"} > 0',
     "series": [s("kubelet_running_pods", "kl-metrics", 5, job="kubelet", instance="node1:10250",
                  metrics_path="/metrics"),
                s("container_memory_working_set_bytes", "kl-cadvisor", 100, job="kubelet", instance="node1:10250",
                  metrics_path="/metrics/cadvisor", namespace="ns", pod="p", container="c")],
     "remove": "kl-cadvisor", "survivor": "kubelet_running_pods"},
    {"id": "MP-2", "family": "multi-path", "expect": "R",
     "expr": "kubelet_running_pods > 0 and on(instance) container_memory_working_set_bytes > 0",
     "series": [s("kubelet_running_pods", "kl-metrics", 5, job="kubelet", instance="node1:10250",
                  metrics_path="/metrics"),
                s("container_memory_working_set_bytes", "kl-cadvisor", 100, job="kubelet", instance="node1:10250",
                  metrics_path="/metrics/cadvisor", namespace="ns", pod="p", container="c")],
     "remove": "kl-cadvisor", "survivor": "kubelet_running_pods"},
    {"id": "FED-1", "family": "federation / honor_labels", "expect": "C",
     "expr": 'prometheus_tsdb_head_series{job="prometheus"} > 1 and on(instance) '
             'prometheus_ready{job="prometheus"} > 0',
     "series": [s("prometheus_tsdb_head_series", "fedA", 1000, job="prometheus", instance="localhost:9090",
                  cluster="A"),
                s("prometheus_ready", "fedB", 1, job="prometheus", instance="localhost:9090", cluster="B")],
     "remove": "fedB", "survivor": "prometheus_tsdb_head_series"},
    {"id": "FED-2", "family": "federation / honor_labels", "expect": "C",
     "expr": 'sum by (job, instance) (rate(http_requests_total{job="api"}[5m])) > 10',
     "series": [s("http_requests_total", "fedA", 0, 6, job="api", instance="192.0.2.5:8080", cluster="A"),
                s("http_requests_total", "fedB", 0, 6, job="api", instance="192.0.2.5:8080", cluster="B")],
     "remove": "fedB", "survivor": 'http_requests_total{cluster="A"}'},
    {"id": "MIX-1", "family": "mixed families", "expect": "R",
     "expr": "(node_memory_MemAvailable_bytes < 1e9) and on(instance) (kubelet_running_pods > 100)",
     "series": [s("node_memory_MemAvailable_bytes", "ne", 5e8, job="node-exporter", instance="node1"),
                s("kubelet_running_pods", "kl", 150, job="kubelet", instance="node1")],
     "remove": "kl", "survivor": "node_memory_MemAvailable_bytes"},
    {"id": "RI-1", "family": "relabelled instance", "expect": "R",
     "expr": 'rate(app_errors_total{job="app"}[5m]) > 1 and on(instance) node_load1 > 2',
     "series": [s("app_errors_total", "app", 0, 2, job="app", instance="host1"),
                s("node_load1", "node", 3, job="node", instance="host1")],
     "remove": "node", "survivor": "app_errors_total"},
    {"id": "RI-2", "family": "relabelled instance", "expect": "C",
     "expr": 'sum by (job, instance) (rate(app_requests_total{job="app"}[5m])) > 100',
     "series": [s("app_requests_total", "p1", 0, 60, job="app", instance="host1", port="8080"),
                s("app_requests_total", "p2", 0, 60, job="app", instance="host1", port="8081")],
     "remove": "p2", "survivor": 'app_requests_total{port="8080"}'},
    {"id": "REC-1", "family": "recording-rule indirection", "expect": "R",
     "recs": [("a:x", 'x{job="a"}'), ("b:y", 'y{job="b"}')],
     "expr": "a:x > 1 and on(instance) b:y > 0",
     "series": [s("x", "a", 2, job="a", instance=E), s("y", "b", 1, job="b", instance=E)],
     "remove": "b", "survivor": 'x{job="a"}'},
    {"id": "REC-2", "family": "recording-rule indirection", "expect": "R",
     "recs": [("r:x", 'x{job="a"}'), ("r:x", 'x{job="b"}')],
     "expr": 'r:x > 1 and on(instance) y{job="a"} > 0',
     "series": [s("x", "b", 2, job="b", instance=E), s("y", "a", 1, job="a", instance=E)],
     "remove": "a", "survivor": 'x{job="b"}'},
]

# Guards (precision / scope). G-1's world violates the declared key (two paths of job a): the engine hazard is real,
# which is why the verdict must be conditional (target-key), not safe.
GUARDS = [
    {"id": "G-1", "expr": 'x{job="a"} > 1 and on(instance) y{job="a"} > 0', "level_not": "L3",
     "assurance": "conditional", "conditions": ["target-key"],
     "series": [s("x", "a1", 2, job="a", instance=E, metrics_path="/m1"),
                s("y", "a2", 1, job="a", instance=E, metrics_path="/m2")],
     "remove": "a2", "survivor": "x"},
    {"id": "G-2", "expr": "x > 5", "level_not": "L3", "assurance": "safe-under-declared-schema"},
    {"id": "G-3", "expr": 'a:x > 1 and on(instance) y{job="a"} > 0', "ownership_reason": "unresolved-recording-rule"},
]


def rec_index(case):
    return [{"record": r, "expr": e, "rule_id": f"rec{i}", "source_key": None, "source_repo": None,
             "file_path": None} for i, (r, e) in enumerate(case.get("recs") or [])]


def engine(case):
    """Oracle replay: removal of `remove` at 5 min; post-drain queries 15-20 min. Returns the hazard verdict."""
    q = {"id": case["id"], "scrape_ms": 15000, "eval_ms": 30000, "start_ms": 0, "end_ms": 1200000,
         "q_start_ms": 900000, "series": case["series"],
         "rec": [{"record": r, "expr": e} for r, e in (case.get("recs") or [])],
         "loss": {"targets": [case["remove"]], "event": "removal", "at_ms": 300000},
         "exprs": [case["expr"], case["survivor"]], "worlds": ["control", "loss"]}
    p = subprocess.run([str(ORACLE), "-workers", "1"], input=json.dumps(q) + "\n", text=True, capture_output=True,
                       check=True)
    out = json.loads(p.stdout)
    assert not out.get("err"), out
    w = out["worlds"]
    for world in w.values():
        assert not world.get("rec_err"), world
        assert all(not e.get("err") for e in world["exprs"]), world

    def keys(world, i):
        return {json.dumps({k: v for k, v in r["l"].items() if k != "__name__"}, sort_keys=True): len(r["s"])
                for r in w[world]["exprs"][i]["r"]}

    ctl, loss = keys("control", 0), keys("loss", 0)
    n_steps = max(ctl.values()) if ctl else 0
    lost = sorted(k for k, n in ctl.items() if n == n_steps and k not in loss)
    surv = keys("loss", 1)
    return {"control_keys": sorted(ctl), "loss_keys": sorted(loss), "lost_keys": lost,
            "survivor_reports": bool(surv) and max(surv.values()) == n_steps,
            "hazard": bool(lost) and bool(surv) and max(surv.values()) == n_steps}
