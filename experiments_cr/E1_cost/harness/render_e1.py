"""Render E1 Jobs (PROTOCOL.md section 2): one Job per cell; the ConfigMap e1-harness holds the harness files.

  python render_e1.py --cells G01_center,G02_N10 --out ..\\k8s\\jobs_batch1.yaml
  python render_e1.py --configmap --out ..\\k8s\\cm_e1.yaml
"""
import argparse
import hashlib
import json
import os

HERE = os.path.dirname(os.path.abspath(__file__))
NS = "sac-e1"
PROM = "quay.io/prometheus/prometheus:v3.13.2-distroless@sha256:64f71bb84e03c855948418b0fc5dea53e9543d8e3fc9931598f583805507f05e"
PY = "python:3.12-slim@sha256:a6e34c598f2467ed0e9a8d349809fcd8b5c603269512df273a0bb1784edc11b1"
PORT = {"A": 19501, "A2": 19502, "C": 19503, "Cs": 19504, "Od": 19505, "Ob": 19506, "Oc": 19507, "Obc": 19508}
FILES = ["gen_rules.py", "gen_rules_e1.py", "exporter_e1.py", "bench_e1.py", "plan_e1.json",
         "src_rules/v2c_paper-s-rq4.rules.yml", "src_rules/locked_v1.1_paper-s-rq4.rules.yml"]
PART = {"app.kubernetes.io/part-of": "sac-cr-e1"}
SEC = {"allowPrivilegeEscalation": False, "capabilities": {"drop": ["ALL"]}}


def configmap():
    data = {os.path.basename(f): open(os.path.join(HERE, f), encoding="utf-8").read() for f in FILES}
    return {"apiVersion": "v1", "kind": "ConfigMap", "metadata": {"name": "e1-harness", "namespace": NS, "labels": PART},
            "data": data}


def job(cell, plan):
    c = dict(plan["defaults"])
    c.update(next(x for x in plan["cells"] if x["id"] == cell))
    name = "e1-" + cell.lower().replace("_", "-")
    mounts = [{"name": "cfg", "mountPath": "/cfg"}, {"name": "shared", "mountPath": "/shared"},
              {"name": "results", "mountPath": "/results"}]
    env = [{"name": "C7_SRC_RULES", "value": "/cfg"}, {"name": "HOME", "value": "/tmp"}]
    cmd = ["python3", "-B", "/cfg/bench_e1.py"]
    args = ["--plan", "/cfg/plan_e1.json", "--cell", cell, "--shared", "/shared"]
    containers = [{"name": "agent", "image": PY, "command": cmd + ["run"] + args + ["--results", "/results"],
                   "env": env, "volumeMounts": mounts, "securityContext": SEC,
                   "resources": {"requests": {"cpu": "300m", "memory": "256Mi"},
                                 "limits": {"cpu": "1", "memory": "1Gi"}}}]
    for inst in c["instances"]:
        containers.append({
            "name": "prom-" + inst.lower(), "image": PROM,
            "args": ["--config.file=/shared/%s/prometheus.yml" % inst, "--storage.tsdb.path=/shared/%s/data" % inst,
                     "--storage.tsdb.retention.time=2d", "--web.listen-address=:%d" % PORT[inst],
                     "--web.enable-lifecycle"],
            "volumeMounts": [{"name": "shared", "mountPath": "/shared"}], "securityContext": SEC,
            "resources": {"requests": {"cpu": "250m", "memory": "512Mi"},
                          "limits": {"cpu": "1500m", "memory": "1536Mi"}}})
    spec = {"restartPolicy": "Never", "shareProcessNamespace": True, "automountServiceAccountToken": False,
            "terminationGracePeriodSeconds": 30,
            "tolerations": [{"key": "track", "operator": "Equal", "value": "sac", "effect": "NoSchedule"}],
            "nodeSelector": {"sacpool": "sace1"},
            "securityContext": {"runAsNonRoot": True, "runAsUser": 65534, "runAsGroup": 65534, "fsGroup": 65534},
            "initContainers": [{"name": "init", "image": PY, "command": cmd + ["init"] + args, "env": env,
                                "volumeMounts": mounts, "securityContext": SEC,
                                "resources": {"requests": {"cpu": "100m", "memory": "64Mi"}}}],
            "containers": containers,
            "volumes": [{"name": "cfg", "configMap": {"name": "e1-harness"}},
                        {"name": "shared", "emptyDir": {"sizeLimit": "8Gi"}},
                        {"name": "results", "emptyDir": {"sizeLimit": "4Gi"}}]}
    lab = dict(PART, **{"e1-cell": cell.lower().replace("_", "-")})
    return {"apiVersion": "batch/v1", "kind": "Job", "metadata": {"name": name, "namespace": NS, "labels": lab},
            "spec": {"backoffLimit": 0, "activeDeadlineSeconds": 36000,
                     "template": {"metadata": {"labels": lab, "annotations": {"sidecar.istio.io/inject": "false"}},
                                  "spec": spec}}}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--cells", default="")
    ap.add_argument("--configmap", action="store_true")
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    plan = json.load(open(os.path.join(HERE, "plan_e1.json")))
    objs = []
    if a.configmap:
        objs.append({"apiVersion": "v1", "kind": "Namespace", "metadata": {"name": NS, "labels": PART}})
        objs.append(configmap())
    for cell in [x for x in a.cells.split(",") if x]:
        objs.append(job(cell, plan))
    with open(a.out, "w", newline="\n", encoding="utf-8") as f:
        f.write("\n---\n".join(json.dumps(o, indent=1) for o in objs) + "\n")
    print(json.dumps({"objects": len(objs), "sha256": hashlib.sha256(open(a.out, "rb").read()).hexdigest().upper()}))


if __name__ == "__main__":
    main()
