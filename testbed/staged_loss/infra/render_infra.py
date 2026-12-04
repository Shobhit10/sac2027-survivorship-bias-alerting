"""Render the Kubernetes manifests of the v2c live study (python -B render_infra.py [--rbac <app> <pods.json>]).

Outputs into infra/out/. Images: only images already running in the cluster (same digest) or MCR (low-profile rules).
No ClusterRole/ClusterRoleBinding; no privileged/host* pods; ClusterIP services only.
"""
import json
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
OUT = HERE / "out"
NSV = "ps-v2c"
PART = {"app.kubernetes.io/part-of": "paper-s-v2c-live"}
IMG = {
    "prom": "quay.io/prometheus/prometheus:v3.13.2-distroless@sha256:64f71bb84e03c855948418b0fc5dea53e9543d8e3fc9931598f583805507f05e",
    "am": "quay.io/prometheus/alertmanager:v0.33.1@sha256:9e082985f56f4c8c9f724e18f2288c6708f472e56a5286b8863d080434ea065d",
    "ksm": "registry.k8s.io/kube-state-metrics/kube-state-metrics:v2.19.1@sha256:85108987d044b18a098126732f98602df408888c0f7d456241f5abefb9744bc1",
    "py": "python:3.12-slim",
    "curl": "curlimages/curl:8.11.1@sha256:c1fe1679c34d9784c1b0d1e5f62ac0a79fca01fb6377cdd33e90473c6f9f9a69",
}
def nodes_env(var, default=()):
    """Node names for node affinity from a comma-separated environment variable; empty means no node pinning.
    The study pinned each application's target replicas and the infrastructure pods to fixed nodes."""
    v = os.environ.get(var)
    return [x.strip() for x in v.split(",") if x.strip()] if v else list(default)


AVOID = nodes_env("PS_AVOID_NODES")   # nodes the infrastructure pods must avoid (the study avoided two busy nodes)
APPS = {
    "sock-shop": {"short": "ss", "ns": "sock-shop", "deploy": "catalogue", "match": {"name": "catalogue"},
                  "keep_label": "__meta_kubernetes_pod_label_name", "keep_rx": "catalogue|front-end",
                  "wl": "catalogue", "nodes": nodes_env("PS_NODES_SOCKSHOP"),
                  "url": "http://front-end.sock-shop.svc.cluster.local/catalogue"},
    "boutique": {"short": "ob", "ns": "boutique", "deploy": "cartservice", "match": {"app": "cartservice"},
                 "keep_label": "__meta_kubernetes_pod_label_app", "keep_rx": "cartservice|frontend",
                 "wl": "cartservice", "nodes": nodes_env("PS_NODES_BOUTIQUE"),
                 "url": "http://frontend.boutique.svc.cluster.local/product/OLJCESPC7Z"},
}
SEC = {"allowPrivilegeEscalation": False, "runAsNonRoot": True, "capabilities": {"drop": ["ALL"]},
       "seccompProfile": {"type": "RuntimeDefault"}}
INFRA_AFF = {"nodeAffinity": {"requiredDuringSchedulingIgnoredDuringExecution": {"nodeSelectorTerms": [
    {"matchExpressions": [{"key": "kubernetes.io/hostname", "operator": "NotIn", "values": AVOID}]}]}}} if AVOID else {}


def y(objs):
    return "\n---\n".join(json.dumps(o, indent=1) for o in objs) + "\n"   # JSON is valid YAML


def meta(name, ns=None, labels=None):
    m = {"name": name, "labels": {**PART, **(labels or {})}}
    if ns:
        m["namespace"] = ns
    return m


def ns_obj():
    return [{"apiVersion": "v1", "kind": "Namespace",
             "metadata": meta(NSV, labels={"istio-injection": "disabled"})}]


def rbac_monitor():
    objs = [{"apiVersion": "v1", "kind": "ServiceAccount", "metadata": meta("v2c-monitor", NSV)}]
    for a in APPS.values():
        objs.append({"apiVersion": "rbac.authorization.k8s.io/v1", "kind": "Role",
                     "metadata": meta("v2c-monitor-read", a["ns"]),
                     "rules": [{"apiGroups": [""], "resources": ["pods"], "verbs": ["get", "list", "watch"]}]})
        objs.append({"apiVersion": "rbac.authorization.k8s.io/v1", "kind": "RoleBinding",
                     "metadata": meta("v2c-monitor-read", a["ns"]),
                     "roleRef": {"apiGroup": "rbac.authorization.k8s.io", "kind": "Role", "name": "v2c-monitor-read"},
                     "subjects": [{"kind": "ServiceAccount", "name": "v2c-monitor", "namespace": NSV}]})
    return objs


def oracle():
    code = (HERE / "oracle_shim.py").read_text(encoding="utf-8")
    cm = {"apiVersion": "v1", "kind": "ConfigMap", "metadata": meta("v2c-oracle-code", NSV),
          "data": {"oracle_shim.py": code}}
    dep = {"apiVersion": "apps/v1", "kind": "Deployment", "metadata": meta("v2c-oracle", NSV),
           "spec": {"replicas": 1, "selector": {"matchLabels": {"app": "v2c-oracle"}},
                    "template": {"metadata": {"labels": {"app": "v2c-oracle", **PART},
                                              "annotations": {"sidecar.istio.io/inject": "false"}},
                                 "spec": {"serviceAccountName": "v2c-monitor", "affinity": INFRA_AFF,
                                          "securityContext": {"runAsUser": 65534, "runAsGroup": 65534,
                                                              "fsGroup": 65534},
                                          "containers": [
                                              {"name": "ksm", "image": IMG["ksm"],
                                               "args": ["--namespaces=sock-shop,boutique", "--resources=pods",
                                                        "--metric-allowlist=kube_pod_status_ready,kube_pod_info",
                                                        "--host=127.0.0.1", "--port=8080",
                                                        "--telemetry-host=127.0.0.1", "--telemetry-port=8081"],
                                               "resources": {"requests": {"cpu": "20m", "memory": "48Mi"},
                                                             "limits": {"cpu": "200m", "memory": "192Mi"}},
                                               "securityContext": {**SEC, "readOnlyRootFilesystem": True}},
                                              {"name": "shim", "image": IMG["py"],
                                               "command": ["python3", "-u", "/code/oracle_shim.py"],
                                               "env": [{"name": "PORT", "value": "9100"}],
                                               "ports": [{"containerPort": 9100, "name": "http"}],
                                               "readinessProbe": {"httpGet": {"path": "/healthz", "port": 9100},
                                                                  "periodSeconds": 10},
                                               "volumeMounts": [{"name": "code", "mountPath": "/code"}],
                                               "resources": {"requests": {"cpu": "20m", "memory": "48Mi"},
                                                             "limits": {"cpu": "300m", "memory": "160Mi"}},
                                               "securityContext": {**SEC, "readOnlyRootFilesystem": True}}],
                                          "volumes": [{"name": "code", "configMap": {"name": "v2c-oracle-code"}}]}}}}
    svc = {"apiVersion": "v1", "kind": "Service", "metadata": meta("v2c-oracle", NSV),
           "spec": {"type": "ClusterIP", "selector": {"app": "v2c-oracle"},
                    "ports": [{"name": "http", "port": 9100, "targetPort": 9100}]}}
    return [cm, dep, svc]


def prom_config(app, a):
    ns = a["ns"]
    return f"""global:
  scrape_interval: 15s
  evaluation_interval: 30s
  external_labels: {{v2c_app: {ns}}}
rule_files: [/etc/prometheus/cfg/rules.yml]
alerting:
  alertmanagers:
  - static_configs: [{{targets: ["127.0.0.1:9093"]}}]
scrape_configs:
- job_name: istio-pods-by-annotation
  scrape_interval: 5s
  scrape_timeout: 5s
  metrics_path: /metrics
  kubernetes_sd_configs:
  - role: pod
    namespaces: {{names: [{ns}]}}
  relabel_configs:
  - source_labels: [__meta_kubernetes_pod_annotation_prometheus_io_scrape]
    regex: "true"
    action: keep
  - source_labels: [{a['keep_label']}]
    regex: "{a['keep_rx']}"
    action: keep
  - source_labels: [__meta_kubernetes_pod_annotation_papers_v2c_discovery]
    regex: removed
    action: drop
  - source_labels: [__meta_kubernetes_pod_annotation_prometheus_io_path]
    regex: (.+)
    target_label: __metrics_path__
    replacement: $1
    action: replace
  - source_labels: [__address__, __meta_kubernetes_pod_annotation_prometheus_io_port]
    regex: ([^:]+)(?::\\d+)?;(\\d+)
    target_label: __address__
    replacement: $1:$2
    action: replace
  - source_labels: [__meta_kubernetes_pod_annotation_papers_v2c_scrape_interval]
    regex: (.+)
    target_label: __scrape_interval__
    replacement: $1
    action: replace
  - regex: __meta_kubernetes_pod_label_(.+)
    replacement: $1
    action: labelmap
  - source_labels: [__meta_kubernetes_namespace]
    target_label: namespace
    replacement: $1
    action: replace
  - source_labels: [__meta_kubernetes_pod_name]
    target_label: pod
    replacement: $1
    action: replace
  metric_relabel_configs:
  - source_labels: [__name__]
    regex: istio_request_duration_milliseconds_bucket|istio_requests_total
    action: keep
  - source_labels: [destination_workload]
    regex: {a['wl']}
    action: keep
- job_name: kube-state-metrics
  honor_labels: true
  scrape_interval: 30s
  scrape_timeout: 10s
  metrics_path: /ns/{ns}/metrics
  static_configs: [{{targets: ["v2c-oracle.{NSV}.svc:9100"]}}]
- job_name: prometheus
  scrape_interval: 15s
  static_configs: [{{targets: ["127.0.0.1:9090"]}}]
"""


AM_CONFIG = """route:
  receiver: rec
  group_by: [alertname]
  group_wait: 10s
  group_interval: 30s
  repeat_interval: 4h
receivers:
- name: rec
  webhook_configs:
  - url: http://127.0.0.1:9099/hook
    send_resolved: true
"""


def monitor(app, a):
    s = a["short"]
    name = f"v2c-mon-{s}"
    rules = (ROOT / "rules" / f"v2c_live_{app}.rules.yml").read_text(encoding="utf-8")
    cfg = {"apiVersion": "v1", "kind": "ConfigMap", "metadata": meta(f"{name}-cfg", NSV),
           "data": {"prometheus.yml": prom_config(app, a), "rules.yml": rules, "alertmanager.yml": AM_CONFIG}}
    code = {"apiVersion": "v1", "kind": "ConfigMap", "metadata": meta(f"{name}-code", NSV),
            "data": {"recorder.py": (HERE / "recorder.py").read_text(encoding="utf-8"),
                     "pauser.py": (HERE / "pauser.py").read_text(encoding="utf-8")}}
    res = lambda rc, rm, lc, lm: {"requests": {"cpu": rc, "memory": rm}, "limits": {"cpu": lc, "memory": lm}}
    dep = {"apiVersion": "apps/v1", "kind": "Deployment", "metadata": meta(name, NSV),
           "spec": {"replicas": 1, "strategy": {"type": "Recreate"}, "selector": {"matchLabels": {"app": name}},
                    "template": {"metadata": {"labels": {"app": name, **PART},
                                              "annotations": {"sidecar.istio.io/inject": "false"}},
                                 "spec": {"serviceAccountName": "v2c-monitor", "shareProcessNamespace": True,
                                          "affinity": INFRA_AFF, "terminationGracePeriodSeconds": 30,
                                          "securityContext": {"runAsUser": 65534, "runAsGroup": 65534,
                                                              "fsGroup": 65534},
                                          "containers": [
                                              {"name": "prometheus", "image": IMG["prom"],
                                               "args": ["--config.file=/etc/prometheus/cfg/prometheus.yml",
                                                        "--storage.tsdb.path=/prometheus",
                                                        "--storage.tsdb.retention.time=4d",
                                                        "--web.enable-lifecycle", "--web.listen-address=:9090"],
                                               "ports": [{"containerPort": 9090, "name": "web"}],
                                               "readinessProbe": {"httpGet": {"path": "/-/ready", "port": 9090},
                                                                  "periodSeconds": 10},
                                               "volumeMounts": [{"name": "cfg", "mountPath": "/etc/prometheus/cfg"},
                                                                {"name": "tsdb", "mountPath": "/prometheus"}],
                                               "resources": res("150m", "384Mi", "1", "1Gi"),
                                               "securityContext": {**SEC, "readOnlyRootFilesystem": True}},
                                              {"name": "alertmanager", "image": IMG["am"],
                                               "args": ["--config.file=/etc/alertmanager/cfg/alertmanager.yml",
                                                        "--storage.path=/alertmanager", "--cluster.listen-address=",
                                                        "--web.listen-address=:9093"],
                                               "ports": [{"containerPort": 9093, "name": "am"}],
                                               "volumeMounts": [{"name": "cfg", "mountPath": "/etc/alertmanager/cfg"},
                                                                {"name": "amdata", "mountPath": "/alertmanager"}],
                                               "resources": res("10m", "32Mi", "200m", "128Mi"),
                                               "securityContext": {**SEC, "readOnlyRootFilesystem": True}},
                                              {"name": "recorder", "image": IMG["py"],
                                               "command": ["python3", "-u", "/code/recorder.py"],
                                               "env": [{"name": "STORE", "value": "/data/notifications.jsonl"}],
                                               "ports": [{"containerPort": 9099, "name": "rec"}],
                                               "volumeMounts": [{"name": "code", "mountPath": "/code"},
                                                                {"name": "recdata", "mountPath": "/data"}],
                                               "resources": res("10m", "32Mi", "200m", "128Mi"),
                                               "securityContext": {**SEC, "readOnlyRootFilesystem": True}},
                                              {"name": "pauser", "image": IMG["py"],
                                               "command": ["python3", "-u", "/code/pauser.py"],
                                               "ports": [{"containerPort": 9098, "name": "pause"}],
                                               "volumeMounts": [{"name": "code", "mountPath": "/code"}],
                                               "resources": res("10m", "24Mi", "100m", "96Mi"),
                                               "securityContext": {**SEC, "readOnlyRootFilesystem": True}}],
                                          "volumes": [{"name": "cfg", "configMap": {"name": f"{name}-cfg"}},
                                                      {"name": "code", "configMap": {"name": f"{name}-code"}},
                                                      {"name": "tsdb", "emptyDir": {"sizeLimit": "6Gi"}},
                                                      {"name": "amdata", "emptyDir": {"sizeLimit": "256Mi"}},
                                                      {"name": "recdata", "emptyDir": {"sizeLimit": "256Mi"}}]}}}}
    svc = {"apiVersion": "v1", "kind": "Service", "metadata": meta(name, NSV),
           "spec": {"type": "ClusterIP", "selector": {"app": name},
                    "ports": [{"name": "web", "port": 9090, "targetPort": 9090},
                              {"name": "am", "port": 9093, "targetPort": 9093},
                              {"name": "rec", "port": 9099, "targetPort": 9099},
                              {"name": "pause", "port": 9098, "targetPort": 9098}]}}
    return [cfg, code, dep, svc]


def target_patch(app, a):
    """Strategic-merge patch for the target Deployment: pin replicas to the app's node set, spread them."""
    aff = {"podAntiAffinity": {"preferredDuringSchedulingIgnoredDuringExecution": [
        {"weight": 100, "podAffinityTerm": {"topologyKey": "kubernetes.io/hostname",
                                            "labelSelector": {"matchLabels": a["match"]}}}]}}
    if a["nodes"]:
        aff["nodeAffinity"] = {"requiredDuringSchedulingIgnoredDuringExecution": {"nodeSelectorTerms": [
            {"matchExpressions": [{"key": "kubernetes.io/hostname", "operator": "In", "values": a["nodes"]}]}]}}
    return {"spec": {"template": {"spec": {"affinity": aff}}}}


def driver_rbac(app, a, debuggers):
    s = a["short"]
    sa = f"v2c-driver-{s}"
    rb = lambda name, ns, role: {"apiVersion": "rbac.authorization.k8s.io/v1", "kind": "RoleBinding",
                                 "metadata": meta(name, ns),
                                 "roleRef": {"apiGroup": "rbac.authorization.k8s.io", "kind": "Role", "name": role},
                                 "subjects": [{"kind": "ServiceAccount", "name": sa, "namespace": NSV}]}
    objs = [{"apiVersion": "v1", "kind": "ServiceAccount", "metadata": meta(sa, NSV)},
            {"apiVersion": "rbac.authorization.k8s.io/v1", "kind": "Role", "metadata": meta(sa, NSV),
             "rules": [{"apiGroups": [""], "resources": ["pods"], "verbs": ["get", "list"]}]},
            rb(sa, NSV, sa),
            {"apiVersion": "rbac.authorization.k8s.io/v1", "kind": "Role", "metadata": meta(sa, a["ns"]),
             "rules": [{"apiGroups": [""], "resources": ["pods"], "verbs": ["get", "list", "watch", "patch"]},
                       {"apiGroups": [""], "resources": ["pods/exec"], "verbs": ["create", "get"]},
                       {"apiGroups": ["apps"], "resources": ["deployments"], "verbs": ["get"],
                        "resourceNames": [a["deploy"]]},
                       {"apiGroups": ["apps"], "resources": ["deployments/scale"], "verbs": ["get", "patch", "update"],
                        "resourceNames": [a["deploy"]]},
                       {"apiGroups": ["discovery.k8s.io"], "resources": ["endpointslices"], "verbs": ["get", "list"]}]},
            rb(sa, a["ns"], sa),
            # same shape as the RQ4 harness Role paper-s-rq4-debugexec (testbed/main/00-rbac.template.yaml)
            {"apiVersion": "rbac.authorization.k8s.io/v1", "kind": "Role",
             "metadata": meta(f"paper-s-v2c-debugexec-{s}", "default"),
             "rules": [{"apiGroups": [""], "resources": ["pods"], "verbs": ["get", "list"]},
                       {"apiGroups": [""], "resources": ["pods/exec"], "verbs": ["create", "get"],
                        "resourceNames": sorted(debuggers)}]},
            rb(f"paper-s-v2c-debugexec-{s}", "default", f"paper-s-v2c-debugexec-{s}")]
    return objs


def driver_job(app, a, plan_name):
    s = a["short"]
    dr = ROOT / "driver"
    code = {"apiVersion": "v1", "kind": "ConfigMap", "metadata": meta(f"v2c-driver-{s}-code", NSV),
            "data": {"driver_v2c.py": (dr / "driver_v2c.py").read_text(encoding="utf-8"),
                     "k8s.py": (dr / "k8s.py").read_text(encoding="utf-8"),
                     "inj_v2c.sh": (dr / "inj_v2c.sh").read_text(encoding="utf-8"),
                     "plan.json": (dr / plan_name).read_text(encoding="utf-8")}}
    pvc = {"apiVersion": "v1", "kind": "PersistentVolumeClaim", "metadata": meta(f"v2c-results-{s}", NSV),
           "spec": {"accessModes": ["ReadWriteOnce"], "storageClassName": "managed-csi",
                    "resources": {"requests": {"storage": "4Gi"}}}}
    probe = ('URL="%s"; mkdir -p /results/prober; '
             'while true; do s=$(date +%%s); '
             'r=$(curl -s -o /dev/null -m 10 -w "%%{http_code} %%{time_total} %%{time_starttransfer}" "$URL"); '
             '[ -z "$r" ] && r="000 -1 -1"; set -- $r; '
             'echo "{\\"ts\\":$s,\\"code\\":\\"$1\\",\\"t\\":$2,\\"ttfb\\":$3}" >> /results/prober/probe_$(date -u +%%Y%%m%%d%%H).jsonl; '
             'sleep 1; done') % a["url"]
    env = [{"name": "APP", "value": app}, {"name": "RESULTS", "value": "/results"},
           {"name": "PLAN", "value": "/code/plan.json"}, {"name": "INJ", "value": "/code/inj_v2c.sh"},
           {"name": "PYTHONDONTWRITEBYTECODE", "value": "1"}]
    job = {"apiVersion": "batch/v1", "kind": "Job", "metadata": meta(f"v2c-driver-{s}", NSV),
           "spec": {"backoffLimit": 0, "activeDeadlineSeconds": 172800, "ttlSecondsAfterFinished": 604800,
                    "template": {"metadata": {"labels": {"app": f"v2c-driver-{s}", **PART},
                                              "annotations": {"sidecar.istio.io/inject": "false"}},
                                 "spec": {"serviceAccountName": f"v2c-driver-{s}", "restartPolicy": "Never",
                                          "terminationGracePeriodSeconds": 120, "affinity": INFRA_AFF,
                                          "securityContext": {"runAsUser": 1000, "runAsGroup": 1000, "fsGroup": 1000},
                                          "initContainers": [
                                              {"name": "prober", "image": IMG["curl"], "restartPolicy": "Always",
                                               "command": ["/bin/sh", "-c", probe],
                                               "volumeMounts": [{"name": "results", "mountPath": "/results"}],
                                               "resources": {"requests": {"cpu": "10m", "memory": "16Mi"},
                                                             "limits": {"cpu": "200m", "memory": "64Mi"}},
                                               "securityContext": {**SEC, "readOnlyRootFilesystem": True}}],
                                          "containers": [
                                              {"name": "driver", "image": IMG["py"],
                                               "command": ["python3", "-u", "/code/driver_v2c.py", "run"],
                                               "env": env,
                                               "volumeMounts": [{"name": "code", "mountPath": "/code"},
                                                                {"name": "results", "mountPath": "/results"}],
                                               "resources": {"requests": {"cpu": "50m", "memory": "96Mi"},
                                                             "limits": {"cpu": "1", "memory": "512Mi"}},
                                               "securityContext": {**SEC, "readOnlyRootFilesystem": True}}],
                                          "volumes": [{"name": "code", "configMap": {"name": f"v2c-driver-{s}-code"}},
                                                      {"name": "results",
                                                       "persistentVolumeClaim": {"claimName": f"v2c-results-{s}"}}]}}}}
    return [code, pvc], [job]


def main():
    OUT.mkdir(exist_ok=True)
    if len(sys.argv) > 1 and sys.argv[1] == "--rbac":
        app, dbg = sys.argv[2], json.loads(Path(sys.argv[3]).read_text())
        (OUT / f"50-driver-rbac-{APPS[app]['short']}.yaml").write_text(y(driver_rbac(app, APPS[app], dbg)), newline="\n")
        return
    (OUT / "00-ns.yaml").write_text(y(ns_obj()), newline="\n")
    (OUT / "10-rbac-monitor.yaml").write_text(y(rbac_monitor()), newline="\n")
    (OUT / "20-oracle.yaml").write_text(y(oracle()), newline="\n")
    for app, a in APPS.items():
        s = a["short"]
        (OUT / f"30-monitor-{s}.yaml").write_text(y(monitor(app, a)), newline="\n")
        (OUT / f"40-target-patch-{s}.json").write_text(json.dumps(target_patch(app, a)), newline="\n")
        cfg, job = driver_job(app, a, f"plan_{app}.json")
        (OUT / f"60-driver-cfg-{s}.yaml").write_text(y(cfg), newline="\n")
        (OUT / f"70-driver-job-{s}.yaml").write_text(y(job), newline="\n")
        (OUT / f"prometheus-{s}.yml").write_text(prom_config(app, a), newline="\n")
    print("rendered", sorted(p.name for p in OUT.iterdir()))


if __name__ == "__main__":
    main()
