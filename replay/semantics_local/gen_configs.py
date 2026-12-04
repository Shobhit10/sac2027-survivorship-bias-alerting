"""Generate every config file for the RQ1 live layer (Prometheus, rules, Grafana ini + provisioning).

Usage: python gen_configs.py
Writes into ..\\scripts (static configs) and ..\\run (mutable state: targets.json, state.json).
"""
import json
import os
from pathlib import Path

import yaml

LIVE = Path(__file__).resolve().parent.parent
SCRIPTS = LIVE / "scripts"
RUN = LIVE / "run"
TOOLS = Path(os.environ.get("PS_TOOLS", "tools"))
PROM_HOME = TOOLS / "prometheus-3.15.0.windows-amd64"
GRAFANA_HOME = TOOLS / "grafana-13.2.3"

PODS = {f"p{i}": 19100 + i for i in range(1, 7)}
DS_UID = "prom-rq1"

# ---------------------------------------------------------------- PromQL shapes (shortened G0 shapes)
ERR = 'sum(rate(http_requests_total{job="svc",code=~"5.."}[1m])) / sum(rate(http_requests_total{job="svc"}[1m]))'
ERR_BY_POD = ('sum by (pod) (rate(http_requests_total{job="svc",code=~"5.."}[1m])) / '
              'sum by (pod) (rate(http_requests_total{job="svc"}[1m]))')
MAXP99 = 'max(p99_latency_seconds{job="svc"})'
UNH_FRAC = 'count(instance_healthy{job="svc"} == 0) / count(instance_healthy{job="svc"})'
# Grafana variant: count(x == 0) is EMPTY when no pod is unhealthy, which Grafana turns into NoData in the
# healthy state (observed pre-flight, results/preflight_healthy_state.json). "or on() vector(0)" keeps the
# numerator present; the ratio is still empty when no pod reports at all (L1).
UNH_FRAC_G = '(count(instance_healthy{job="svc"} == 0) or on() vector(0)) / count(instance_healthy{job="svc"})'
REPORTERS = 'count(instance_healthy{job="svc"})'
TD_AGG = '100 * (count(up == 0) BY (cluster, job, namespace, service) / count(up) BY (cluster, job, namespace, service))'

# Verbatim kube-prometheus TargetDown (corpus/pilot/rules.jsonl, rule_id r1819239118de1b5,
# kube-prometheus@799f3d73b5adf5758c3119c9201d9f417accb6d0 manifests/kubePrometheus-prometheusRule.yaml)
TARGETDOWN_VERBATIM = {
    "alert": "TargetDown",
    "annotations": {
        "description": '{{ printf "%.4g" $value }}% of the {{ $labels.job }}/{{ $labels.service }} targets in {{ $labels.namespace }} namespace are down.',
        "runbook_url": "https://runbooks.prometheus-operator.dev/runbooks/general/targetdown",
        "summary": "One or more targets are unreachable.",
    },
    "expr": "100 * (count(up == 0) BY (cluster, job, namespace, service) / count(up) BY (cluster, job, namespace, service)) > 10",
    "for": "10m",
    "labels": {"severity": "warning"},
}

# Pre-threshold aggregates the driver queries on every poll (L3 check: does the output persist?)
AGGREGATES = {
    "agg_ErrRatio": ERR,
    "agg_ErrRatio_by_pod": ERR_BY_POD,
    "agg_MaxP99": MAXP99,
    "agg_Unhealthy_frac": UNH_FRAC,
    "agg_Unhealthy_frac_grafana": UNH_FRAC_G,
    "agg_Unhealthy_count": 'count(instance_healthy{job="svc"} == 0)',
    "agg_Reporters": REPORTERS,
    "agg_Unhealthy_gate_query_grafana": f"({UNH_FRAC_G}) and on() ({REPORTERS} >= 4)",
    "agg_TargetDown": TD_AGG,
    "agg_absent_http": 'absent(http_requests_total{job="svc"})',
    "agg_absent_up": 'absent(up{job="svc"})',
    "agg_http_series": 'count(http_requests_total{job="svc"})',
    "up": 'up{job="svc"}',
    "scrape_duration": 'scrape_duration_seconds{job="svc"}',
}


def prom_rules():
    f15 = "15s"
    return {
        "groups": [
            {"name": "live_err_ratio", "rules": [
                {"alert": "ErrRatio_kff0", "expr": f"{ERR} > 0.05", "for": f15, "labels": {"severity": "page"}},
                {"alert": "ErrRatio_kff1m", "expr": f"{ERR} > 0.05", "for": f15, "keep_firing_for": "1m",
                 "labels": {"severity": "page"}},
                {"alert": "SvcMetricsAbsent", "expr": 'absent(http_requests_total{job="svc"})', "for": f15,
                 "labels": {"severity": "page"}},
                {"alert": "ErrRatio_by_pod", "expr": f"{ERR_BY_POD} > 0.05", "for": f15,
                 "labels": {"severity": "page"}},
            ]},
            {"name": "live_max_latency", "rules": [
                {"alert": "MaxP99_kff0", "expr": f"{MAXP99} > 1", "for": f15, "labels": {"severity": "page"}},
            ]},
            {"name": "live_gate", "rules": [
                {"alert": "Unhealthy_gate", "expr": f"({UNH_FRAC} > 0.5) and on() ({REPORTERS} >= 4)", "for": f15,
                 "labels": {"severity": "page"}},
                {"alert": "Unhealthy_nogate", "expr": f"{UNH_FRAC} > 0.5", "for": f15,
                 "labels": {"severity": "page"}},
            ]},
            {"name": "live_up", "rules": [
                {"alert": "TargetDown_per_pod", "expr": 'up{job="svc"} == 0', "for": f15,
                 "labels": {"severity": "page"}},
                {"alert": "AllTargetsAbsent", "expr": 'absent(up{job="svc"})', "for": f15,
                 "labels": {"severity": "page"}},
            ]},
            {"name": "live_stock_kube_prometheus", "rules": [
                TARGETDOWN_VERBATIM,
                {**TARGETDOWN_VERBATIM, "alert": "TargetDown_for15s", "for": f15},
            ]},
        ]
    }


def prom_config():
    return {
        "global": {"scrape_interval": "5s", "scrape_timeout": "4s", "evaluation_interval": "5s"},
        "rule_files": [str(SCRIPTS / "rules_live.yml").replace("\\", "/")],
        "scrape_configs": [{
            "job_name": "svc",
            "file_sd_configs": [{"files": [str(RUN / "targets.json").replace("\\", "/")], "refresh_interval": "5s"}],
            "relabel_configs": [
                {"target_label": "namespace", "replacement": "rq1"},
                {"target_label": "service", "replacement": "svc"},
            ],
        }],
    }


# ---------------------------------------------------------------- Grafana rules
SHAPES = {
    # name: (list of (refId, expr)), condition builder
    "ErrRatio": {"expr": ERR, "thr": 0.05},
    "MaxP99": {"expr": MAXP99, "thr": 1},
    "UnhealthyGate": {"expr": f"({UNH_FRAC_G}) and on() ({REPORTERS} >= 4)", "thr": 0.5},
    "UnhealthyGateMath": {"math": True},
    "ErrRatioByPod": {"expr": ERR_BY_POD, "thr": 0.05},
}
# Grafana UI defaults (13.2.3 frontend: noDataState NoData, execErrState Error, "Missing series evaluations to
# resolve" empty = 2). File provisioning would default execErrState to Alerting if omitted, so set explicitly.
UI_DEFAULTS = {"noDataState": "NoData", "execErrState": "Error"}
CONFIGS = {
    "a": {"desc": "UI defaults (NoData->NoData, Error->Error, missing series evals to resolve unset = 2)",
          "instant": True, **UI_DEFAULTS},
    "b": {"desc": "noDataState=Alerting, execErrState=Alerting", "instant": True,
          "noDataState": "Alerting", "execErrState": "Alerting"},
    "c": {"desc": "UI defaults + missing_series_evals_to_resolve=6", "instant": True, **UI_DEFAULTS,
          "missing_series_evals_to_resolve": 6},
    "a_range": {"desc": "as (a) but RANGE query over 300s instead of instant (supplementary)", "instant": False,
                **UI_DEFAULTS},
}


def prom_query(ref, expr, instant):
    return {
        "refId": ref,
        "relativeTimeRange": {"from": 600 if instant else 300, "to": 0},
        "datasourceUid": DS_UID,
        "model": {
            "refId": ref, "datasource": {"type": "prometheus", "uid": DS_UID},
            "expr": expr, "editorMode": "code", "instant": instant, "range": not instant,
            "intervalMs": 1000, "maxDataPoints": 43200, "legendFormat": "__auto",
        },
    }


def expr_node(ref, model):
    return {"refId": ref, "relativeTimeRange": {"from": 0, "to": 0}, "datasourceUid": "__expr__",
            "model": {"refId": ref, "datasource": {"type": "__expr__", "uid": "__expr__"}, **model}}


def reduce_node(ref, src):
    return expr_node(ref, {"type": "reduce", "expression": src, "reducer": "last"})


def threshold_node(ref, src, thr):
    return expr_node(ref, {"type": "threshold", "expression": src, "conditions": [
        {"evaluator": {"type": "gt", "params": [thr]}, "operator": {"type": "and"},
         "query": {"params": [ref]}, "reducer": {"type": "last", "params": []}, "type": "query"}]})


def grafana_rule(shape, cfg):
    s, c = SHAPES[shape], CONFIGS[cfg]
    inst = c["instant"]
    if s.get("math"):
        data = [prom_query("A", UNH_FRAC_G, inst), prom_query("B", REPORTERS, inst),
                reduce_node("RA", "A"), reduce_node("RB", "B"),
                expr_node("C", {"type": "math", "expression": "$RA > 0.5 && $RB >= 4"})]
    else:
        data = [prom_query("A", s["expr"], inst), reduce_node("B", "A"), threshold_node("C", "B", s["thr"])]
    rule = {
        "uid": f"rq1-{shape.lower()}-{cfg.replace('_', '')}",
        "title": f"G_{shape}_{cfg}",
        "condition": "C",
        "data": data,
        "for": "15s",
        "labels": {"rq1_cfg": cfg, "rq1_shape": shape},
        "annotations": {"summary": f"{shape} / config {cfg}: {c['desc']}"},
        "isPaused": False,
    }
    for k in ("noDataState", "execErrState", "missing_series_evals_to_resolve"):
        if k in c:
            rule[k] = c[k]
    return rule


def grafana_alerting_file():
    rules = [grafana_rule(s, c) for c in CONFIGS for s in SHAPES]
    return {"apiVersion": 1, "groups": [
        {"orgId": 1, "name": "rq1_live", "folder": "RQ1", "interval": "10s", "rules": rules}]}


def grafana_datasource_file():
    return {"apiVersion": 1, "datasources": [{
        "name": "Prom-RQ1", "uid": DS_UID, "type": "prometheus", "access": "proxy",
        "url": "http://127.0.0.1:19090", "isDefault": True, "editable": False,
        "jsonData": {"timeInterval": "5s", "httpMethod": "POST", "prometheusType": "Prometheus",
                     "prometheusVersion": "3.15.0"},
    }]}


DISABLED_PLUGINS = ["elasticsearch", "grafana-postgresql-datasource", "grafana-pyroscope-datasource", "influxdb",
                    "jaeger", "loki", "mssql", "mysql", "opentsdb", "stackdriver", "tempo", "zipkin"]


def grafana_ini():
    g = RUN / "grafana"
    return f"""; RQ1 live layer Grafana config (local only)
[paths]
data = {g / 'data'}
logs = {g / 'logs'}
plugins = {g / 'plugins'}
provisioning = {SCRIPTS / 'grafana' / 'provisioning'}

[server]
protocol = http
http_addr = 127.0.0.1
http_port = 13000

[grpc_server]
; never opens a TCP port here (only used if a gRPC feature is enabled)
network = unix
address = {g / 'grpc.sock'}

[security]
admin_user = admin
admin_password = rq1local

[auth.anonymous]
enabled = true
org_role = Admin

[analytics]
reporting_enabled = false
check_for_updates = false
check_for_plugin_updates = false
feedback_links_enabled = false

[news]
news_feed_enabled = false

[plugins]
preinstall_disabled = true
preinstall_auto_update = false
plugin_admin_enabled = false
public_key_retrieval_disabled = true
disable_plugins = {",".join(DISABLED_PLUGINS)}

[unified_alerting]
enabled = true
min_interval = 10s

[unified_alerting.state_history]
enabled = true
backend = annotations

[log]
mode = file
level = info
"""


def write_yaml(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        yaml.safe_dump(obj, f, sort_keys=False, width=1000, allow_unicode=True)


def main():
    RUN.mkdir(exist_ok=True)
    (RUN / "grafana").mkdir(exist_ok=True)
    write_yaml(SCRIPTS / "prometheus.yml", prom_config())
    write_yaml(SCRIPTS / "rules_live.yml", prom_rules())
    write_yaml(SCRIPTS / "grafana" / "provisioning" / "datasources" / "prom.yaml", grafana_datasource_file())
    write_yaml(SCRIPTS / "grafana" / "provisioning" / "alerting" / "rq1_rules.yaml", grafana_alerting_file())
    for d in ("dashboards", "plugins", "notifiers"):
        (SCRIPTS / "grafana" / "provisioning" / d).mkdir(parents=True, exist_ok=True)
    (SCRIPTS / "grafana" / "grafana.ini").write_text(grafana_ini(), encoding="utf-8")
    with open(SCRIPTS / "aggregates.json", "w", encoding="utf-8") as f:
        json.dump(AGGREGATES, f, indent=1)
    print("configs written")


if __name__ == "__main__":
    main()
