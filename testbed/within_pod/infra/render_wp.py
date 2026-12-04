"""Render the manifests of the live within-pod study (python -B infra/render_wp.py) into infra/out/.

Reuses the v2c live harness generators (../../staged_loss/infra/render_infra.py, imported read-only) with these changes:
namespace ps-wp for monitors/oracles/drivers, two Sock Shop copies ps-wpa / ps-wpb on a dedicated node pool
(A4 pattern: copy of the running sock-shop Deployments by running digest, catalogue at 4 replicas), monitor config
file moved to an emptyDir written by the cfgswitch helper (within-pod loss toggle, cfgswitch.py), a REF scrape job
(same targets, metrics renamed ref_*; read by no rule) as complete-world reference, prober image = the curl image
running in the cluster now. Rules: the locked v2c live Sock Shop group (30 rules), namespace selector values
substituted only (A4 rule).
"""
import os
import copy
import hashlib
import json
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
V2C = ROOT.parent / "staged_loss"
sys.path.insert(0, str(V2C / "infra"))
import render_infra as RI  # noqa: E402

NSV = "ps-wp"
PART = {"app.kubernetes.io/part-of": "paper-s-live-withinpod"}
RI.NSV, RI.PART = NSV, PART
RI.IMG["curl"] = "curlimages/curl:8.10.1@sha256:d9b4541e214bcd85196d6e92e2753ac6d0ea699f0af5741f8c6cccbfcf00ef4b"
OUT = HERE / "out"
SNAP = HERE / "snap"
INST = {"a": {"cat": RI.nodes_env("PS_NODES_WPA_CATALOGUE"), "sup": os.environ.get("PS_NODE_WPA_SUPPORT")},
        "b": {"cat": RI.nodes_env("PS_NODES_WPB_CATALOGUE"), "sup": os.environ.get("PS_NODE_WPB_SUPPORT")}}
TOL = [{"key": "paper-s", "operator": "Equal", "value": "sockshop", "effect": "NoSchedule"}]
MARKER = "  # WP_DROP_MARKER"


def aff(nodes):
    nodes = [n for n in nodes if n]
    if not nodes:
        return {}
    return {"nodeAffinity": {"requiredDuringSchedulingIgnoredDuringExecution": {"nodeSelectorTerms": [
        {"matchExpressions": [{"key": "kubernetes.io/hostname", "operator": "In", "values": nodes}]}]}}}


def place(podspec, nodes, spread_match=None):
    podspec["tolerations"] = TOL
    podspec["affinity"] = aff(nodes)
    if spread_match:
        podspec["affinity"]["podAntiAffinity"] = {"preferredDuringSchedulingIgnoredDuringExecution": [
            {"weight": 100, "podAffinityTerm": {"topologyKey": "kubernetes.io/hostname",
                                                "labelSelector": {"matchLabels": spread_match}}}]}
    podspec.pop("nodeSelector", None)


def image_map(pods):
    m = {}
    for p in pods["items"]:
        lab = (p["metadata"].get("labels") or {}).get("name")
        for cs in p["status"].get("containerStatuses") or []:
            iid = cs.get("imageID", "")
            if "@sha256:" in iid:
                m.setdefault((lab, cs["name"]), iid.replace("docker-pullable://", ""))
    return m


def app_stack(x, ns):
    deps = json.loads((SNAP / "sockshop_deploys.json").read_text())
    svcs = json.loads((SNAP / "sockshop_svcs.json").read_text())
    pods = json.loads((SNAP / "sockshop_pods.json").read_text())
    cms = json.loads((SNAP / "sockshop_cms.json").read_text())
    cmo = next(c for c in cms["items"] if c["metadata"]["name"] == "orders-index-patch")
    imgs = image_map(pods)
    I = INST[x]
    objs = [{"apiVersion": "v1", "kind": "Namespace",
             "metadata": {"name": ns, "labels": {**PART, "istio.io/rev": "default"}}},
            {"apiVersion": "v1", "kind": "ConfigMap", "metadata": {"name": "orders-index-patch", "namespace": ns,
                                                                   "labels": PART}, "data": cmo["data"]}]
    report = []
    for it in deps["items"]:
        name = it["metadata"]["name"]
        if name.startswith("openloop-"):
            continue
        t = copy.deepcopy(it["spec"]["template"])
        t["metadata"] = {"labels": t["metadata"].get("labels") or {},
                         "annotations": {k: v for k, v in (t["metadata"].get("annotations") or {}).items()
                                         if k != "kubectl.kubernetes.io/restartedAt"}}
        if not t["metadata"]["annotations"]:
            del t["metadata"]["annotations"]
        sp = t["spec"]
        for c in sp["containers"]:
            key = (t["metadata"]["labels"].get("name"), c["name"])
            assert key in imgs, ("no running digest for", key)
            c["image"] = imgs[key]
            c["imagePullPolicy"] = "IfNotPresent"
            js = json.dumps({k: c.get(k) for k in ("command", "args", "env")})
            if "sock-shop" in js:
                fixed = json.loads(js.replace("sock-shop.svc", f"{ns}.svc"))
                for k in ("command", "args", "env"):
                    if c.get(k) is not None:
                        c[k] = fixed[k]
                report.append(f"{name}/{c['name']}: 'sock-shop.svc' -> '{ns}.svc' in command/args/env")
                assert "sock-shop" not in json.dumps({k: c.get(k) for k in ("command", "args", "env")}), name
        if name == "catalogue":
            place(sp, I["cat"], {"name": "catalogue"})
            replicas = 4
        else:
            place(sp, [I["sup"]])
            replicas = it["spec"].get("replicas", 1) or 1
        d = {"apiVersion": "apps/v1", "kind": "Deployment",
             "metadata": {"name": name, "namespace": ns, "labels": {**(it["metadata"].get("labels") or {}), **PART}},
             "spec": {"replicas": replicas, "selector": it["spec"]["selector"], "template": t,
                      **({"strategy": it["spec"]["strategy"]} if it["spec"].get("strategy") else {})}}
        objs.append(d)
    for s in svcs["items"]:
        if s["metadata"]["name"].startswith("openloop"):
            continue
        ports = [{k: v for k, v in p.items() if k != "nodePort"} for p in s["spec"]["ports"]]
        objs.append({"apiVersion": "v1", "kind": "Service",
                     "metadata": {"name": s["metadata"]["name"], "namespace": ns,
                                  "labels": {**(s["metadata"].get("labels") or {}), **PART}},
                     "spec": {"type": "ClusterIP", "selector": s["spec"]["selector"], "ports": ports}})
    return objs, report


def rbac(x, ns):
    sa = f"wp-driver-{x}"
    rb = lambda name, nsx, role, subj: {"apiVersion": "rbac.authorization.k8s.io/v1", "kind": "RoleBinding",
                                        "metadata": RI.meta(name, nsx),
                                        "roleRef": {"apiGroup": "rbac.authorization.k8s.io", "kind": "Role", "name": role},
                                        "subjects": [{"kind": "ServiceAccount", "name": subj, "namespace": NSV}]}
    return [
        {"apiVersion": "rbac.authorization.k8s.io/v1", "kind": "Role", "metadata": RI.meta("wp-monitor-read", ns),
         "rules": [{"apiGroups": [""], "resources": ["pods"], "verbs": ["get", "list", "watch"]}]},
        rb("wp-monitor-read", ns, "wp-monitor-read", "wp-monitor"),
        {"apiVersion": "v1", "kind": "ServiceAccount", "metadata": RI.meta(sa, NSV)},
        {"apiVersion": "rbac.authorization.k8s.io/v1", "kind": "Role", "metadata": RI.meta(sa, NSV),
         "rules": [{"apiGroups": [""], "resources": ["pods"], "verbs": ["get", "list"]}]},
        rb(sa, NSV, sa, sa),
        {"apiVersion": "rbac.authorization.k8s.io/v1", "kind": "Role", "metadata": RI.meta(sa, ns),
         "rules": [{"apiGroups": [""], "resources": ["pods"], "verbs": ["get", "list", "watch", "patch", "delete"]},
                   {"apiGroups": [""], "resources": ["pods/exec"], "verbs": ["create", "get"]},
                   {"apiGroups": [""], "resources": ["pods/ephemeralcontainers"], "verbs": ["get", "patch"]},
                   {"apiGroups": ["apps"], "resources": ["deployments"], "verbs": ["get"], "resourceNames": ["catalogue"]},
                   {"apiGroups": ["apps"], "resources": ["deployments/scale"], "verbs": ["get", "patch", "update"],
                    "resourceNames": ["catalogue"]},
                   {"apiGroups": ["discovery.k8s.io"], "resources": ["endpointslices"], "verbs": ["get", "list"]}]},
        rb(sa, ns, sa, sa)]


def oracle(x, ns, node):
    cm, dep, svc = RI.oracle()
    name = f"wp-oracle-{x}"
    dep = copy.deepcopy(dep)
    dep["metadata"] = RI.meta(name, NSV)
    dep["spec"]["selector"] = {"matchLabels": {"app": name}}
    dep["spec"]["template"]["metadata"]["labels"] = {"app": name, **PART}
    sp = dep["spec"]["template"]["spec"]
    sp["serviceAccountName"] = "wp-monitor"
    place(sp, [node])
    ksm, shim = sp["containers"]
    ksm["args"] = [a if not a.startswith("--namespaces=") else f"--namespaces={ns}" for a in ksm["args"]]
    shim["env"] = shim["env"] + [{"name": "NAMESPACES", "value": ns}]
    svc = copy.deepcopy(svc)
    svc["metadata"] = RI.meta(name, NSV)
    svc["spec"]["selector"] = {"app": name}
    return cm, [dep, svc]


def rules_for(ns):
    src = (V2C / "rules" / "v2c_live_sock-shop.rules.yml").read_text(encoding="utf-8")
    n = src.count('="sock-shop"')
    out = src.replace('="sock-shop"', f'="{ns}"')
    out = out.replace("# v2c live study (sock-shop):", f"# v2c live study (sock-shop, instance namespace {ns}; live "
                                                         f"within-pod copy, namespace selector values substituted only):", 1)
    assert "sock-shop" not in out.replace("(sock-shop,", "").replace("app: sock-shop\n", ""), "residual sock-shop"
    return out, n


def prom_config(x, ns, a):
    pc = RI.prom_config("sock-shop", a)
    i0 = pc.index("- job_name: istio-pods-by-annotation")
    i1 = pc.index("- job_name: kube-state-metrics")
    job = pc[i0:i1]
    assert job.endswith("    regex: catalogue\n    action: keep\n"), job[-200:]
    ref = job.replace("- job_name: istio-pods-by-annotation", "- job_name: wp-ref", 1)
    ref += ("  - source_labels: [__name__]\n    regex: (.+)\n    target_label: __name__\n    replacement: ref_$1\n"
            "    action: replace\n")
    new = pc[:i0] + job + MARKER + "\n" + ref + pc[i1:]
    assert new.count("v2c-oracle.ps-wp.svc:9100") == 1
    new = new.replace("v2c-oracle.ps-wp.svc:9100", f"wp-oracle-{x}.{NSV}.svc:9100")
    assert new.count(MARKER) == 1 and new.count("job_name: wp-ref") == 1
    return new


def monitor(x, ns, node, a):
    cfg, code, dep, svc = RI.monitor("sock-shop", a)
    name = f"wp-mon-{x}"
    rules, nsub = rules_for(ns)
    cfg["metadata"] = RI.meta(f"{name}-cfg", NSV)
    cfg["data"]["rules.yml"] = rules
    cfg["data"]["prometheus.yml"] = prom_config(x, ns, a)
    code["metadata"] = RI.meta(f"{name}-code", NSV)
    code["data"]["cfgswitch.py"] = (HERE / "cfgswitch.py").read_text(encoding="utf-8")
    dep["metadata"] = RI.meta(name, NSV)
    dep["spec"]["selector"] = {"matchLabels": {"app": name}}
    tpl = dep["spec"]["template"]
    tpl["metadata"]["labels"] = {"app": name, **PART}
    sp = tpl["spec"]
    sp["serviceAccountName"] = "wp-monitor"
    place(sp, [node])
    cs = {c["name"]: c for c in sp["containers"]}
    pr = cs["prometheus"]
    pr["args"] = [("--config.file=/etc/prometheus/live/prometheus.yml" if s.startswith("--config.file=") else s)
                  for s in pr["args"]]
    pr["volumeMounts"].append({"name": "live", "mountPath": "/etc/prometheus/live", "readOnly": True})
    sec = cs["pauser"]["securityContext"]
    res = lambda rc, rm, lc, lm: {"requests": {"cpu": rc, "memory": rm}, "limits": {"cpu": lc, "memory": lm}}
    sp["initContainers"] = [{"name": "cfg-init", "image": RI.IMG["py"],
                             "command": ["python3", "-c", "import shutil; shutil.copyfile("
                                         "'/etc/prometheus/cfg/prometheus.yml', '/etc/prometheus/live/prometheus.yml')"],
                             "volumeMounts": [{"name": "cfg", "mountPath": "/etc/prometheus/cfg"},
                                              {"name": "live", "mountPath": "/etc/prometheus/live"}],
                             "resources": res("10m", "24Mi", "100m", "96Mi"), "securityContext": sec}]
    sp["containers"].append({"name": "cfgswitch", "image": RI.IMG["py"],
                             "command": ["python3", "-u", "/code/cfgswitch.py"],
                             "env": [{"name": "PORT", "value": "9097"}],
                             "ports": [{"containerPort": 9097, "name": "cfgsw"}],
                             "volumeMounts": [{"name": "cfg", "mountPath": "/etc/prometheus/cfg"},
                                              {"name": "live", "mountPath": "/etc/prometheus/live"},
                                              {"name": "code", "mountPath": "/code"}],
                             "resources": res("10m", "24Mi", "100m", "96Mi"), "securityContext": sec})
    for v in sp["volumes"]:
        if v["name"] == "cfg":
            v["configMap"]["name"] = f"{name}-cfg"
        if v["name"] == "code":
            v["configMap"]["name"] = f"{name}-code"
    sp["volumes"].append({"name": "live", "emptyDir": {"sizeLimit": "16Mi"}})
    svc["metadata"] = RI.meta(name, NSV)
    svc["spec"]["selector"] = {"app": name}
    svc["spec"]["ports"].append({"name": "cfgsw", "port": 9097, "targetPort": 9097})
    return [cfg, code, dep, svc], nsub, hashlib.sha256(rules.encode()).hexdigest()


WRAP = r'''import signal, subprocess, sys, time
p = subprocess.Popen([sys.executable, "-u", "/code/driver_wp.py"] + sys.argv[1:])
def fwd(s, f):
    if p.poll() is None:
        p.send_signal(signal.SIGTERM)
    else:
        sys.exit(0)
signal.signal(signal.SIGTERM, fwd)
rc = p.wait()
print("DRIVER_EXIT", rc, flush=True)
while True:
    time.sleep(3600)
'''


def driver(x, ns, node, a, plan_text, hard_stop, tag):
    dr = ROOT / "driver"
    s = f"wp-driver-{x}" if tag == "final" else f"wp-dev-{x}"
    sa = f"wp-driver-{x}"
    cm = {"apiVersion": "v1", "kind": "ConfigMap", "metadata": RI.meta(f"{s}-code", NSV),
          "data": {"driver_wp.py": (dr / "driver_wp.py").read_text(encoding="utf-8"),
                   "k8s.py": (V2C / "driver" / "k8s.py").read_text(encoding="utf-8"),
                   "inj_v2c_eph.sh": (V2C / "driver" / "inj_v2c_eph.sh").read_text(encoding="utf-8"),
                   "wrap.py": WRAP, "plan.json": plan_text}}
    pvc = {"apiVersion": "v1", "kind": "PersistentVolumeClaim", "metadata": RI.meta(f"wp-results-{x}", NSV),
           "spec": {"accessModes": ["ReadWriteOnce"], "storageClassName": "managed-csi",
                    "resources": {"requests": {"storage": "4Gi"}}}}
    _, job = RI.driver_job("sock-shop", a, "plan_sock-shop.json")
    j = job[0]
    j["metadata"] = RI.meta(s, NSV)
    j["spec"]["activeDeadlineSeconds"] = 43200
    tpl = j["spec"]["template"]
    tpl["metadata"]["labels"] = {"app": s, **PART}
    sp = tpl["spec"]
    sp["serviceAccountName"] = sa
    place(sp, [node])
    sp["volumes"] = [{"name": "code", "configMap": {"name": f"{s}-code"}},
                     {"name": "results", "persistentVolumeClaim": {"claimName": f"wp-results-{x}"}}]
    c = sp["containers"][0]
    c["command"] = ["python3", "-u", "/code/wrap.py", "run"]
    mon = f"wp-mon-{x}"
    env = {"APP": "sock-shop", "RESULTS": "/results", "PLAN": "/code/plan.json", "INJ": "/code/inj_v2c_eph.sh",
           "PYTHONDONTWRITEBYTECODE": "1", "INSTANCE": x.upper(), "APP_NS": ns, "MON": mon, "MON_NS": NSV,
           "PROM_URL": f"http://{mon}.{NSV}.svc:9090", "REC_URL": f"http://{mon}.{NSV}.svc:9099",
           "PAUSER_URL": f"http://{mon}.{NSV}.svc:9098", "CFGSW_URL": f"http://{mon}.{NSV}.svc:9097",
           "ORACLE_URL": f"http://wp-oracle-{x}.{NSV}.svc:9100", "INJ_MODE": "eph", "MAX_RERUNS": "2",
           "SMOKE_GATE": "0", "HARD_STOP_EPOCH": str(hard_stop)}
    c["env"] = [{"name": k, "value": v} for k, v in env.items()]
    pb = sp["initContainers"][0]
    assert pb["name"] == "prober"
    if tag != "final":
        for cc in (c, pb):
            for vm in cc["volumeMounts"]:
                if vm["name"] == "results":
                    vm["subPath"] = tag
    return [cm, pvc], [j]


def main():
    OUT.mkdir(exist_ok=True)
    tag = sys.argv[1] if len(sys.argv) > 1 else "final"
    pfx = "plan_" if tag == "final" else f"plan_{tag}_"
    plans = {x: (ROOT / "driver" / f"{pfx}{x}.json").read_text(encoding="utf-8") for x in INST}
    hard_stop = json.loads(plans["a"])["hard_stop_epoch"]
    man = {"inputs": {}, "outputs": {}}
    shared = [{"apiVersion": "v1", "kind": "Namespace", "metadata": RI.meta(NSV, labels={"istio-injection": "disabled"})},
              {"apiVersion": "v1", "kind": "ServiceAccount", "metadata": RI.meta("wp-monitor", NSV)}]
    ocm = None
    for x, I in INST.items():
        ns = f"ps-wp{x}"
        a = dict(RI.APPS["sock-shop"])
        a.update(short=f"wp{x}", ns=ns, nodes=I["cat"], url=f"http://front-end.{ns}.svc.cluster.local/catalogue")
        stack, rep = app_stack(x, ns)
        (OUT / f"10-app-{x}.yaml").write_text(RI.y(stack), newline="\n")
        (OUT / f"20-rbac-{x}.yaml").write_text(RI.y(rbac(x, ns)), newline="\n")
        ocm, orc = oracle(x, ns, I["sup"])
        (OUT / f"30-oracle-{x}.yaml").write_text(RI.y(orc), newline="\n")
        mon, nsub, rh = monitor(x, ns, I["sup"], a)
        (OUT / f"40-monitor-{x}.yaml").write_text(RI.y(mon), newline="\n")
        (OUT / f"prometheus-{x}.yml").write_text(mon[0]["data"]["prometheus.yml"], newline="\n")
        cfg, job = driver(x, ns, I["sup"], a, plans[x], hard_stop, tag)
        (OUT / f"50-driver-cfg-{x}-{tag}.yaml").write_text(RI.y(cfg), newline="\n")
        (OUT / f"60-driver-job-{x}-{tag}.yaml").write_text(RI.y(job), newline="\n")
        man["outputs"][ns] = {"rules_sha256": rh, "namespace_substitutions": nsub, "env_rewrites": rep,
                              "catalogue_nodes": I["cat"], "support_node": I["sup"]}
    (OUT / "00-shared.yaml").write_text(RI.y(shared + [ocm]), newline="\n")
    for f in sorted(OUT.iterdir()):
        if f.suffix in (".yaml", ".yml"):
            man["outputs"][f.name] = hashlib.sha256(f.read_bytes()).hexdigest()
    for f in [V2C / "rules" / "v2c_live_sock-shop.rules.yml", V2C / "driver" / "k8s.py",
              V2C / "driver" / "inj_v2c_eph.sh", ROOT / "driver" / "driver_wp.py", HERE / "cfgswitch.py",
              V2C / "infra" / "render_infra.py", V2C / "infra" / "oracle_shim.py", V2C / "infra" / "recorder.py",
              V2C / "infra" / "pauser.py"]:
        man["inputs"][str(f.relative_to(ROOT.parent))] = hashlib.sha256(f.read_bytes()).hexdigest()
    (OUT / f"MANIFEST_{tag}.json").write_text(json.dumps(man, indent=1), newline="\n")
    print(json.dumps(man, indent=1))


if __name__ == "__main__":
    main()
