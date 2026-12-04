"""Render the E2 testbed manifests (PROTOCOL.md section 2) as one multi-document YAML stream of JSON objects.

  python render_e2.py --out ..\\k8s\\e2_all.yaml [--units q01,...] [--smoke]

Objects: namespace sac-e2-sys (kube-state-metrics, driver + its volume and service) and one namespace per unit
(sac-e2-<unit>) with: application Deployment `catalogue` (4 replicas: pause + telemetry sidecar `proxy`), Prometheus
StatefulSet `prom` (1 replica, 4 GiB volume, scrape/evaluation 30 s, frozen rules), Alertmanager StatefulSet `am`
(1 replica, 4 GiB volume), headless services, namespace Roles only (no ClusterRole). Every pod tolerates only the
pool taint track=sac:NoSchedule and selects sacpool=sace2.
"""
import argparse
import hashlib
import json
import os

HERE = os.path.dirname(os.path.abspath(__file__))
IMG = {
    "prom": "quay.io/prometheus/prometheus:v3.13.2-distroless@sha256:64f71bb84e03c855948418b0fc5dea53e9543d8e3fc9931598f583805507f05e",
    "am": "quay.io/prometheus/alertmanager:v0.33.1@sha256:9e082985f56f4c8c9f724e18f2288c6708f472e56a5286b8863d080434ea065d",
    "ksm": "registry.k8s.io/kube-state-metrics/kube-state-metrics:v2.20.0@sha256:42cfe3723a5f058171c627537fb57a3ea0f26e4380fa18555a95cb1a1b4cfc5b",
    "pause": "registry.k8s.io/pause:3.10@sha256:ee6521f290b2168b6e0935a181d4cff9be1ac3f505666ef0e3c98fae8199917a",
    "py": "python:3.12-slim@sha256:a6e34c598f2467ed0e9a8d349809fcd8b5c603269512df273a0bb1784edc11b1",
}
RULE_SHA = {"public.rules.yml": "058CF4D8D1406D22", "v2c_persist.rules.yml": "E3859DC72693F6B1"}
SYS = "sac-e2-sys"
PART = {"app.kubernetes.io/part-of": "sac-cr-e2"}
TOL = [{"key": "track", "operator": "Equal", "value": "sac", "effect": "NoSchedule"}]
NSEL = {"sacpool": "sace2"}
M1_FLAGS = ["--rules.alert.resend-delay=3m", "--rules.alert.for-grace-period=1m"]
UNITS_ALL = [("q%02d" % i, "M1") for i in range(1, 11)] + [("r01", "REF"), ("r02", "REF")]


def rd(name):
    with open(os.path.join(HERE, name), "rb") as f:
        return f.read()


def rules():
    out = {}
    for fn, pre in RULE_SHA.items():
        b = rd(os.path.join("rules", fn))
        h = hashlib.sha256(b).hexdigest().upper()
        assert h.startswith(pre), (fn, h)
        out[fn] = b.decode()
    return out


def meta(name, ns=None, labels=None):
    m = {"name": name, "labels": dict(PART, **(labels or {}))}
    if ns:
        m["namespace"] = ns
    return m


def podspec(containers, sa=None, extra=None, token=False):
    s = {"tolerations": TOL, "nodeSelector": NSEL, "containers": containers,
         "automountServiceAccountToken": token, "terminationGracePeriodSeconds": 30}
    if sa:
        s["serviceAccountName"] = sa
    s.update(extra or {})
    return s


def role(name, ns, rules_):
    return {"apiVersion": "rbac.authorization.k8s.io/v1", "kind": "Role", "metadata": meta(name, ns), "rules": rules_}


def binding(name, ns, role_name, sa, sa_ns):
    return {"apiVersion": "rbac.authorization.k8s.io/v1", "kind": "RoleBinding", "metadata": meta(name, ns),
            "roleRef": {"apiGroup": "rbac.authorization.k8s.io", "kind": "Role", "name": role_name},
            "subjects": [{"kind": "ServiceAccount", "name": sa, "namespace": sa_ns}]}


def headless(name, ns, port, sel):
    return {"apiVersion": "v1", "kind": "Service", "metadata": meta(name, ns),
            "spec": {"clusterIP": "None", "selector": sel, "ports": [{"name": "http", "port": port}]}}


def prom_cfg(u, ns):
    return "\n".join([
        "global:", "  scrape_interval: 30s", "  scrape_timeout: 10s", "  evaluation_interval: 30s",
        "  external_labels:", "    drill_unit: %s" % u,
        "alerting:", "  alertmanagers:", "  - static_configs:",
        "    - targets: ['am-0.am.%s.svc.cluster.local:9093']" % ns,
        "rule_files:", "  - /etc/prom/public.rules.yml", "  - /etc/prom/v2c_persist.rules.yml",
        "scrape_configs:",
        "- job_name: istio-pods-by-annotation",
        "  kubernetes_sd_configs:", "  - role: pod", "    namespaces:", "      names: [%s]" % ns,
        "  relabel_configs:",
        "  - {source_labels: [__meta_kubernetes_pod_label_app], regex: catalogue, action: keep}",
        "  - {source_labels: [__meta_kubernetes_pod_container_port_number], regex: '15090', action: keep}",
        "  - {target_label: __metrics_path__, replacement: /stats/prometheus}",
        "  - {target_label: namespace, replacement: sock-shop}",
        "  - {source_labels: [__meta_kubernetes_pod_name], target_label: pod}",
        "- job_name: kube-state-metrics",
        "  honor_labels: true",
        "  static_configs:", "  - targets: ['ksm.%s.svc.cluster.local:8080']" % SYS,
        "  metric_relabel_configs:",
        "  - {source_labels: [namespace], regex: %s, action: keep}" % ns,
        "  - {target_label: namespace, replacement: sock-shop}",
        ""])


def am_cfg(u):
    return "\n".join([
        "route:", "  receiver: hook", "  group_by: [alertname]", "  group_wait: 10s", "  group_interval: 30s",
        "  repeat_interval: 4h",
        "receivers:", "- name: hook", "  webhook_configs:",
        "  - url: http://driver.%s.svc.cluster.local:8080/hook/%s" % (SYS, u), "    send_resolved: true", ""])


def unit_objs(u, arm, R):
    ns = "sac-e2-%s" % u
    o = [{"apiVersion": "v1", "kind": "Namespace", "metadata": meta(ns, labels={"sac-e2-arm": arm})}]
    # RBAC: Prometheus discovery, kube-state-metrics, driver
    o.append({"apiVersion": "v1", "kind": "ServiceAccount", "metadata": meta("prom", ns)})
    o.append(role("prom-sd", ns, [{"apiGroups": [""], "resources": ["pods"], "verbs": ["get", "list", "watch"]}]))
    o.append(binding("prom-sd", ns, "prom-sd", "prom", ns))
    o.append(role("ksm-read", ns, [{"apiGroups": [""], "resources": ["pods"], "verbs": ["get", "list", "watch"]}]))
    o.append(binding("ksm-read", ns, "ksm-read", "ksm", SYS))
    o.append(role("driver-act", ns, [
        {"apiGroups": [""], "resources": ["pods"], "verbs": ["get", "list", "watch", "delete"]},
        {"apiGroups": ["apps"], "resources": ["statefulsets", "deployments"], "verbs": ["get", "list"]},
        {"apiGroups": ["apps"], "resources": ["statefulsets/scale"], "verbs": ["get", "patch", "update"]}]))
    o.append(binding("driver-act", ns, "driver-act", "driver", SYS))
    # config
    data = {"prometheus.yml": prom_cfg(u, ns)}
    data.update(R)
    o.append({"apiVersion": "v1", "kind": "ConfigMap", "metadata": meta("prom-config", ns), "data": data})
    o.append({"apiVersion": "v1", "kind": "ConfigMap", "metadata": meta("am-config", ns),
              "data": {"alertmanager.yml": am_cfg(u)}})
    o.append({"apiVersion": "v1", "kind": "ConfigMap", "metadata": meta("podexp", ns),
              "data": {"podexp.py": rd("podexp.py").decode()}})
    # application
    proxy = {"name": "proxy", "image": IMG["py"], "command": ["python3", "-u", "-B", "/code/podexp.py"],
             "env": [{"name": "POD_NAME", "valueFrom": {"fieldRef": {"fieldPath": "metadata.name"}}},
                     {"name": "POD_NAMESPACE", "valueFrom": {"fieldRef": {"fieldPath": "metadata.namespace"}}},
                     {"name": "CONTROL_URL", "value": "http://driver.%s.svc.cluster.local:8080/control/%s" % (SYS, ns)},
                     {"name": "PORT", "value": "15090"}],
             "ports": [{"containerPort": 15090, "name": "http-envoy-prom"}],
             "readinessProbe": {"httpGet": {"path": "/healthz", "port": 15090}, "periodSeconds": 5,
                                "failureThreshold": 2},
             "resources": {"requests": {"cpu": "20m", "memory": "40Mi"}, "limits": {"cpu": "500m", "memory": "128Mi"}},
             "securityContext": {"allowPrivilegeEscalation": False, "capabilities": {"drop": ["ALL"]}},
             "volumeMounts": [{"name": "code", "mountPath": "/code"}]}
    app = {"name": "app", "image": IMG["pause"],
           "resources": {"requests": {"cpu": "5m", "memory": "8Mi"}, "limits": {"cpu": "50m", "memory": "32Mi"}},
           "securityContext": {"allowPrivilegeEscalation": False, "capabilities": {"drop": ["ALL"]}}}
    o.append({"apiVersion": "apps/v1", "kind": "Deployment", "metadata": meta("catalogue", ns),
              "spec": {"replicas": 4, "selector": {"matchLabels": {"app": "catalogue"}},
                       "template": {"metadata": {"labels": dict(PART, app="catalogue"),
                                                 "annotations": {"sidecar.istio.io/inject": "false"}},
                                    "spec": podspec([app, proxy], extra={
                                        "securityContext": {"runAsNonRoot": True, "runAsUser": 1000,
                                                            "runAsGroup": 1000},
                                        "volumes": [{"name": "code", "configMap": {"name": "podexp"}}]})}}})
    # Prometheus
    args = ["--config.file=/etc/prom/prometheus.yml", "--storage.tsdb.path=/prometheus",
            "--storage.tsdb.retention.time=2d", "--web.listen-address=:9090", "--web.enable-lifecycle"]
    if arm == "M1":
        args += M1_FLAGS
    prom = {"name": "prometheus", "image": IMG["prom"], "args": args,
            "ports": [{"containerPort": 9090, "name": "http"}],
            "readinessProbe": {"httpGet": {"path": "/-/ready", "port": 9090}, "periodSeconds": 5},
            "resources": {"requests": {"cpu": "100m", "memory": "256Mi"}, "limits": {"cpu": "1", "memory": "1Gi"}},
            "securityContext": {"allowPrivilegeEscalation": False, "capabilities": {"drop": ["ALL"]}},
            "volumeMounts": [{"name": "config", "mountPath": "/etc/prom"}, {"name": "data", "mountPath": "/prometheus"}]}
    o.append(headless("prom", ns, 9090, {"app": "prom"}))
    o.append({"apiVersion": "apps/v1", "kind": "StatefulSet", "metadata": meta("prom", ns),
              "spec": {"serviceName": "prom", "replicas": 1, "selector": {"matchLabels": {"app": "prom"}},
                       "template": {"metadata": {"labels": dict(PART, app="prom"),
                                                 "annotations": {"sidecar.istio.io/inject": "false"}},
                                    "spec": podspec([prom], sa="prom", token=True, extra={
                                        "securityContext": {"runAsNonRoot": True, "runAsUser": 65534,
                                                            "runAsGroup": 65534, "fsGroup": 65534},
                                        "volumes": [{"name": "config", "configMap": {"name": "prom-config"}}]})},
                       "volumeClaimTemplates": [{"metadata": {"name": "data"}, "spec": {
                           "accessModes": ["ReadWriteOnce"], "resources": {"requests": {"storage": "4Gi"}}}}]}})
    # Alertmanager
    am = {"name": "alertmanager", "image": IMG["am"],
          "args": ["--config.file=/etc/am/alertmanager.yml", "--storage.path=/alertmanager",
                   "--cluster.listen-address=", "--web.listen-address=:9093",
                   "--web.external-url=http://am-0.am.%s:9093" % ns],
          "ports": [{"containerPort": 9093, "name": "http"}],
          "readinessProbe": {"httpGet": {"path": "/-/ready", "port": 9093}, "periodSeconds": 5},
          "resources": {"requests": {"cpu": "20m", "memory": "48Mi"}, "limits": {"cpu": "500m", "memory": "256Mi"}},
          "securityContext": {"allowPrivilegeEscalation": False, "capabilities": {"drop": ["ALL"]}},
          "volumeMounts": [{"name": "config", "mountPath": "/etc/am"}, {"name": "data", "mountPath": "/alertmanager"}]}
    o.append(headless("am", ns, 9093, {"app": "am"}))
    o.append({"apiVersion": "apps/v1", "kind": "StatefulSet", "metadata": meta("am", ns),
              "spec": {"serviceName": "am", "replicas": 1, "selector": {"matchLabels": {"app": "am"}},
                       "template": {"metadata": {"labels": dict(PART, app="am"),
                                                 "annotations": {"sidecar.istio.io/inject": "false"}},
                                    "spec": podspec([am], extra={
                                        "securityContext": {"runAsNonRoot": True, "runAsUser": 65534,
                                                            "runAsGroup": 65534, "fsGroup": 65534},
                                        "volumes": [{"name": "config", "configMap": {"name": "am-config"}}]})},
                       "volumeClaimTemplates": [{"metadata": {"name": "data"}, "spec": {
                           "accessModes": ["ReadWriteOnce"], "resources": {"requests": {"storage": "4Gi"}}}}]}})
    return o


def sys_objs(units):
    ns = SYS
    o = [{"apiVersion": "v1", "kind": "Namespace", "metadata": meta(ns)}]
    o.append({"apiVersion": "v1", "kind": "ServiceAccount", "metadata": meta("ksm", ns)})
    o.append({"apiVersion": "v1", "kind": "ServiceAccount", "metadata": meta("driver", ns)})
    o.append(role("driver-sys", ns, [{"apiGroups": [""], "resources": ["pods"], "verbs": ["get", "list"]}]))
    o.append(binding("driver-sys", ns, "driver-sys", "driver", ns))
    nss = ",".join("sac-e2-%s" % u for u, _ in units)
    ksm = {"name": "ksm", "image": IMG["ksm"],
           "args": ["--resources=pods", "--namespaces=%s" % nss,
                    "--metric-allowlist=kube_pod_status_ready,kube_pod_status_phase,kube_pod_info",
                    "--port=8080", "--telemetry-port=8081"],
           "ports": [{"containerPort": 8080, "name": "http"}],
           "readinessProbe": {"httpGet": {"path": "/healthz", "port": 8080}, "periodSeconds": 5},
           "resources": {"requests": {"cpu": "50m", "memory": "64Mi"}, "limits": {"cpu": "500m", "memory": "256Mi"}},
           "securityContext": {"allowPrivilegeEscalation": False, "capabilities": {"drop": ["ALL"]},
                               "runAsNonRoot": True, "runAsUser": 65534}}
    o.append({"apiVersion": "apps/v1", "kind": "Deployment", "metadata": meta("ksm", ns),
              "spec": {"replicas": 1, "selector": {"matchLabels": {"app": "ksm"}},
                       "template": {"metadata": {"labels": dict(PART, app="ksm"),
                                                 "annotations": {"sidecar.istio.io/inject": "false"}},
                                    "spec": podspec([ksm], sa="ksm", token=True)}}})
    o.append({"apiVersion": "v1", "kind": "Service", "metadata": meta("ksm", ns),
              "spec": {"selector": {"app": "ksm"}, "ports": [{"name": "http", "port": 8080}]}})
    o.append({"apiVersion": "v1", "kind": "ConfigMap", "metadata": meta("driver-code", ns),
              "data": {"driver_e2.py": rd("driver_e2.py").decode(),
                       "units.json": json.dumps([{"u": u, "ns": "sac-e2-%s" % u, "arm": a} for u, a in units])}})
    o.append({"apiVersion": "v1", "kind": "PersistentVolumeClaim", "metadata": meta("driver-data", ns),
              "spec": {"accessModes": ["ReadWriteOnce"], "resources": {"requests": {"storage": "8Gi"}}}})
    drv = {"name": "driver", "image": IMG["py"],
           "command": ["python3", "-u", "-B", "/code/driver_e2.py", "--units", "/code/units.json", "--data", "/data"],
           "env": [{"name": "HOME", "value": "/tmp"}],
           "ports": [{"containerPort": 8080, "name": "http"}],
           "resources": {"requests": {"cpu": "300m", "memory": "256Mi"}, "limits": {"cpu": "2", "memory": "1Gi"}},
           "securityContext": {"allowPrivilegeEscalation": False, "capabilities": {"drop": ["ALL"]}},
           "volumeMounts": [{"name": "code", "mountPath": "/code"}, {"name": "data", "mountPath": "/data"}]}
    o.append({"apiVersion": "v1", "kind": "Pod", "metadata": meta("driver", ns, {"app": "driver"}),
              "spec": podspec([drv], sa="driver", token=True, extra={
                  "restartPolicy": "Never",
                  "securityContext": {"runAsNonRoot": True, "runAsUser": 1000, "runAsGroup": 1000, "fsGroup": 1000},
                  "volumes": [{"name": "code", "configMap": {"name": "driver-code"}},
                              {"name": "data", "persistentVolumeClaim": {"claimName": "driver-data"}}]})})
    o.append({"apiVersion": "v1", "kind": "Service", "metadata": meta("driver", ns),
              "spec": {"selector": {"app": "driver"}, "ports": [{"name": "http", "port": 8080}]}})
    return o


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--units", default="")
    a = ap.parse_args()
    units = UNITS_ALL if not a.units else [x for x in UNITS_ALL if x[0] in a.units.split(",")]
    R = rules()
    objs = sys_objs(units)
    for u, arm in units:
        objs += unit_objs(u, arm, R)
    with open(a.out, "w", newline="\n", encoding="utf-8") as f:
        f.write("\n---\n".join(json.dumps(x, indent=1) for x in objs) + "\n")
    print(json.dumps({"objects": len(objs), "units": [u for u, _ in units],
                      "sha256": hashlib.sha256(open(a.out, "rb").read()).hexdigest().upper()}))


if __name__ == "__main__":
    main()
