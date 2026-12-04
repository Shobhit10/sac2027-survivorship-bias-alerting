"""Drill 4: Grafana 13.2.3 config + provisioning (127.0.0.1:13100) for the partial-loss lanes P1-P4.

Shapes (instant PromQL query A -> reduce last B -> threshold C; interval 10s; for 30s), as in the RQ1 live study:
  G_P99      pooled p99 (persists)                                            > 150
  G_Empty    count(H == 0) / count(H)  (empties when the faulty pods are lost)  > 0.25
  G_GateQ    ((count(H == 0) or on() vector(0)) / count(H)) and on() (count(H) >= 4)   gate inside the query (S6)
  G_Fallback (count(H == 0) or on() vector(0)) / count(H)  (falls back to 0)    > 0.25
configs: a = UI defaults (NoData -> NoData, Error -> Error); b = NoData -> Alerting, Error -> Alerting.
"""
import os

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.normpath(os.path.join(HERE, ".."))
GDIR = os.path.join(ROOT, "grafana")
RUN = os.path.join(GDIR, "run")
LANES = [("P1", 0), ("P2", 1), ("P3", 2), ("P4", 3)]
B = ('istio_request_duration_milliseconds_bucket{destination_workload="catalogue",'
     'destination_workload_namespace="sock-shop",reporter="destination"}')
H = 'instance_healthy{job="istio-pods-by-annotation",namespace="sock-shop"}'
SHAPES = {
    "P99": ('histogram_quantile(0.99, sum by (le) (rate(%s[2m])))' % B, 150),
    "Empty": ('count(%s == 0) / count(%s)' % (H, H), 0.25),
    "GateQ": ('((count(%s == 0) or on() vector(0)) / count(%s)) and on() (count(%s) >= 4)' % (H, H, H), 0.25),
    "Fallback": ('(count(%s == 0) or on() vector(0)) / count(%s)' % (H, H), 0.25),
}
CFG = {"a": ("NoData", "Error"), "b": ("Alerting", "Alerting")}

INI = r"""; Drill 4 Grafana config (local only)
[paths]
data = {run}\data
logs = {run}\logs
plugins = {run}\plugins
provisioning = {gdir}\provisioning

[server]
protocol = http
http_addr = 127.0.0.1
http_port = 13100

[grpc_server]
network = unix
address = {run}\grpc.sock

[security]
admin_user = admin
admin_password = d4local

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
disable_plugins = elasticsearch,grafana-postgresql-datasource,grafana-pyroscope-datasource,influxdb,jaeger,loki,mssql,mysql,opentsdb,stackdriver,tempo,zipkin

[unified_alerting]
enabled = true
min_interval = 10s

[unified_alerting.state_history]
enabled = true
backend = annotations

[log]
mode = file
level = warn
"""


def q(s):
    return "'" + s.replace("'", "''") + "'"


def rule(lane, shape, cfg):
    expr, thr = SHAPES[shape]
    nd, ee = CFG[cfg]
    ds = "prom-%s" % lane.lower()
    title = "G_%s_%s_%s" % (shape, cfg, lane)
    return """  - uid: d4-{uid}
    title: {title}
    condition: C
    data:
    - refId: A
      relativeTimeRange:
        from: 600
        to: 0
      datasourceUid: {ds}
      model:
        refId: A
        datasource:
          type: prometheus
          uid: {ds}
        expr: {expr}
        editorMode: code
        instant: true
        range: false
        intervalMs: 1000
        maxDataPoints: 43200
        legendFormat: __auto
    - refId: B
      relativeTimeRange:
        from: 0
        to: 0
      datasourceUid: __expr__
      model:
        refId: B
        datasource:
          type: __expr__
          uid: __expr__
        type: reduce
        expression: A
        reducer: last
    - refId: C
      relativeTimeRange:
        from: 0
        to: 0
      datasourceUid: __expr__
      model:
        refId: C
        datasource:
          type: __expr__
          uid: __expr__
        type: threshold
        expression: B
        conditions:
        - evaluator:
            type: gt
            params:
            - {thr}
          operator:
            type: and
          query:
            params:
            - C
          reducer:
            type: last
            params: []
          type: query
    for: 30s
    labels:
      d4_lane: {lane}
      d4_shape: {shape}
      d4_cfg: {cfg}
    isPaused: false
    noDataState: {nd}
    execErrState: {ee}
""".format(uid=title.lower().replace("_", "-"), title=title, ds=ds, expr=q(expr), thr=thr, lane=lane, shape=shape,
           cfg=cfg, nd=nd, ee=ee)


def main():
    os.makedirs(os.path.join(GDIR, "provisioning", "datasources"), exist_ok=True)
    os.makedirs(os.path.join(GDIR, "provisioning", "alerting"), exist_ok=True)
    for d in ("data", "logs", "plugins"):
        os.makedirs(os.path.join(RUN, d), exist_ok=True)
    with open(os.path.join(GDIR, "grafana.ini"), "w", newline="\n") as f:
        f.write(INI.format(run=RUN, gdir=GDIR))
    ds = ["apiVersion: 1", "datasources:"]
    for lane, idx in LANES:
        ds += ["- name: Prom-%s" % lane, "  uid: prom-%s" % lane.lower(), "  type: prometheus", "  access: proxy",
               "  url: http://127.0.0.1:%d" % (18861 + idx), "  isDefault: %s" % ("true" if idx == 0 else "false"),
               "  editable: false", "  jsonData:", "    timeInterval: 5s", "    httpMethod: POST",
               "    prometheusType: Prometheus", "    prometheusVersion: 3.13.2"]
    with open(os.path.join(GDIR, "provisioning", "datasources", "prom.yaml"), "w", newline="\n") as f:
        f.write("\n".join(ds) + "\n")
    body = "apiVersion: 1\ngroups:\n"
    for lane, idx in LANES:
        body += "- orgId: 1\n  name: d4_%s\n  folder: D4\n  interval: 10s\n  rules:\n" % lane.lower()
        for shape in SHAPES:
            for cfg in CFG:
                body += rule(lane, shape, cfg)
    with open(os.path.join(GDIR, "provisioning", "alerting", "d4_rules.yaml"), "w", newline="\n") as f:
        f.write(body)
    print("grafana provisioning written:", len(LANES) * len(SHAPES) * len(CFG), "rules")


if __name__ == "__main__":
    main()
