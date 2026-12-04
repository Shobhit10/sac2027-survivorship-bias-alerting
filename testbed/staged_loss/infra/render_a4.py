"""Render the A3/A4 manifests (AMENDMENTS.md A3, A4) into infra/out_a4/.

  python -B infra/render_a4.py

A3 (Boutique, SS1): ConfigMap v2c-driver-<s>-code with the extra files driver_v2c_a3.py (+ inj_v2c_eph.sh,
assign.json) and Job v2c-driver-<s> running driver_v2c_a3.py (the locked driver_v2c.py stays in the ConfigMap).
A4 (SS2, SS3): namespace ps-ssN (istio.io/rev=default), a copy of the running sock-shop application (images pinned to the
running digests; tolerations for the study pool's taint; catalogue on its 4 nodes, everything else on the support node),
namespaced RBAC, oracle v2c-oracle-ssN, monitor v2c-mon-ssN (rules = SS1 rules with the namespace substituted), driver
Job v2c-driver-ssN (eph injection, smoke gate, assignment). Inputs: snap/sockshop_{deploys,svcs,pods}.json,
snap/orders-index-patch.json (read-only kubectl snapshots of the running sock-shop namespace).
"""
import os
import copy
import hashlib
import json
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import render_infra as RI  # noqa: E402

ROOT = HERE.parent
OUT = HERE / "out_a4"
SNAP = HERE / "snap"
INST = {"2": {"cat": RI.nodes_env("PS_NODES_SS2_CATALOGUE"), "sup": os.environ.get("PS_NODE_SS2_SUPPORT")},
        "3": {"cat": RI.nodes_env("PS_NODES_SS3_CATALOGUE"), "sup": os.environ.get("PS_NODE_SS3_SUPPORT")}}
TOL = [{"key": "paper-s", "operator": "Equal", "value": "sockshop", "effect": "NoSchedule"}]
PART = RI.PART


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


def driver_files(extra):
    dr = ROOT / "driver"
    d = {"driver_v2c_a3.py": (dr / "driver_v2c_a3.py").read_text(encoding="utf-8"),
         "inj_v2c_eph.sh": (dr / "inj_v2c_eph.sh").read_text(encoding="utf-8")}
    d.update(extra)
    return d


def a3_job(app, a, env_extra, nodes=None):
    cfg, job = RI.driver_job(app, a, f"plan_{app}.json")
    cm = cfg[0]
    pvc = cfg[1]
    j = job[0]
    c = j["spec"]["template"]["spec"]["containers"][0]
    c["command"] = ["python3", "-u", "/code/driver_v2c_a3.py", "run"]
    env = {e["name"]: e for e in c["env"]}
    for k, v in env_extra.items():
        env[k] = {"name": k, "value": v}
    c["env"] = list(env.values())
    if nodes:
        place(j["spec"]["template"]["spec"], nodes)
    return cm, pvc, j


def rules_for(ns):
    src = (ROOT / "rules" / "v2c_live_sock-shop.rules.yml").read_text(encoding="utf-8")
    n = src.count('="sock-shop"')
    out = src.replace('="sock-shop"', f'="{ns}"')
    out = out.replace("# v2c live study (sock-shop):", f"# v2c live study (sock-shop, instance namespace {ns}; A4 copy, "
                                                         f"namespace selector values substituted only):", 1)
    return out, n


def image_map(pods):
    """container image by digest as running in sock-shop: {(deploy label name, container): imageID}."""
    m = {}
    for p in pods["items"]:
        lab = (p["metadata"].get("labels") or {}).get("name")
        for cs in p["status"].get("containerStatuses") or []:
            iid = cs.get("imageID", "")
            if "@sha256:" in iid:
                m.setdefault((lab, cs["name"]), iid.replace("docker-pullable://", ""))
    return m


def app_stack(n, ns):
    deps = json.loads((SNAP / "sockshop_deploys.json").read_text())
    svcs = json.loads((SNAP / "sockshop_svcs.json").read_text())
    pods = json.loads((SNAP / "sockshop_pods.json").read_text())
    cmo = json.loads((SNAP / "orders-index-patch.json").read_text())
    imgs = image_map(pods)
    I = INST[n]
    objs = [{"apiVersion": "v1", "kind": "Namespace",
             "metadata": {"name": ns, "labels": {**PART, "istio.io/rev": "default"}}},
            {"apiVersion": "v1", "kind": "ConfigMap", "metadata": {"name": cmo["metadata"]["name"], "namespace": ns,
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
        ports = [{k: v for k, v in p.items() if k != "nodePort"} for p in s["spec"]["ports"]]
        objs.append({"apiVersion": "v1", "kind": "Service",
                     "metadata": {"name": s["metadata"]["name"], "namespace": ns,
                                  "labels": {**(s["metadata"].get("labels") or {}), **PART}},
                     "spec": {"type": "ClusterIP", "selector": s["spec"]["selector"], "ports": ports}})
    return objs, report


def rbac(n, ns):
    s = f"ss{n}"
    sa = f"v2c-driver-{s}"
    rb = lambda name, nsx, role, subj: {"apiVersion": "rbac.authorization.k8s.io/v1", "kind": "RoleBinding",
                                        "metadata": RI.meta(name, nsx),
                                        "roleRef": {"apiGroup": "rbac.authorization.k8s.io", "kind": "Role", "name": role},
                                        "subjects": [{"kind": "ServiceAccount", "name": subj, "namespace": RI.NSV}]}
    deploys = ["catalogue"]
    return [
        {"apiVersion": "rbac.authorization.k8s.io/v1", "kind": "Role", "metadata": RI.meta("v2c-monitor-read", ns),
         "rules": [{"apiGroups": [""], "resources": ["pods"], "verbs": ["get", "list", "watch"]}]},
        rb("v2c-monitor-read", ns, "v2c-monitor-read", "v2c-monitor"),
        {"apiVersion": "v1", "kind": "ServiceAccount", "metadata": RI.meta(sa, RI.NSV)},
        {"apiVersion": "rbac.authorization.k8s.io/v1", "kind": "Role", "metadata": RI.meta(sa, RI.NSV),
         "rules": [{"apiGroups": [""], "resources": ["pods"], "verbs": ["get", "list"]}]},
        rb(sa, RI.NSV, sa, sa),
        {"apiVersion": "rbac.authorization.k8s.io/v1", "kind": "Role", "metadata": RI.meta(sa, ns),
         "rules": [{"apiGroups": [""], "resources": ["pods"], "verbs": ["get", "list", "watch", "patch", "delete"]},
                   {"apiGroups": [""], "resources": ["pods/exec"], "verbs": ["create", "get"]},
                   {"apiGroups": [""], "resources": ["pods/ephemeralcontainers"], "verbs": ["get", "patch"]},
                   {"apiGroups": ["apps"], "resources": ["deployments"], "verbs": ["get"], "resourceNames": deploys},
                   {"apiGroups": ["apps"], "resources": ["deployments/scale"], "verbs": ["get", "patch", "update"],
                    "resourceNames": deploys},
                   {"apiGroups": ["discovery.k8s.io"], "resources": ["endpointslices"], "verbs": ["get", "list"]}]},
        rb(sa, ns, sa, sa)]


def oracle(n, ns, node):
    cm, dep, svc = RI.oracle()
    name = f"v2c-oracle-ss{n}"
    dep = copy.deepcopy(dep)
    dep["metadata"] = RI.meta(name, RI.NSV)
    dep["spec"]["selector"] = {"matchLabels": {"app": name}}
    dep["spec"]["template"]["metadata"]["labels"] = {"app": name, **PART}
    sp = dep["spec"]["template"]["spec"]
    place(sp, [node])
    ksm, shim = sp["containers"]
    ksm["args"] = [a if not a.startswith("--namespaces=") else f"--namespaces={ns}" for a in ksm["args"]]
    shim["env"] = shim["env"] + [{"name": "NAMESPACES", "value": ns}]
    svc = copy.deepcopy(svc)
    svc["metadata"] = RI.meta(name, RI.NSV)
    svc["spec"]["selector"] = {"app": name}
    return [dep, svc]   # code ConfigMap v2c-oracle-code is shared (unchanged, already applied)


def monitor(n, ns, node, a):
    objs = RI.monitor("sock-shop", a)
    cfg, code, dep, svc = objs
    rules, nsub = rules_for(ns)
    cfg["data"]["rules.yml"] = rules
    pc = cfg["data"]["prometheus.yml"]
    assert pc.count("v2c-oracle.ps-v2c.svc:9100") == 1
    cfg["data"]["prometheus.yml"] = pc.replace("v2c-oracle.ps-v2c.svc:9100", f"v2c-oracle-ss{n}.ps-v2c.svc:9100")
    place(dep["spec"]["template"]["spec"], [node])
    return objs, nsub, hashlib.sha256(rules.encode()).hexdigest()


def y(objs):
    return RI.y(objs)


def main():
    OUT.mkdir(exist_ok=True)
    import os
    assign = (ROOT / "driver" / os.environ.get("ASSIGN_FILE", "assign_sock-shop.json")).read_text(encoding="utf-8")
    man = {"inputs": {}, "outputs": {}}
    # A3 rollout for Boutique and SS1 (same Job names/SA/PVC; the ConfigMap gains the a3 files)
    for app, extra_env, files in (("boutique", {"INSTANCE": "1"}, {}),
                                  ("sock-shop", {"INSTANCE": "1", "ASSIGN": "/code/assign.json", "MAX_RERUNS": "4"},
                                   {"assign.json": assign})):
        a = RI.APPS[app]
        cm, pvc, j = a3_job(app, a, extra_env)
        cm["data"].update(driver_files(files))
        s = a["short"]
        (OUT / f"61-driver-cfg-a3-{s}.yaml").write_text(y([cm]), newline="\n")
        (OUT / f"71-driver-job-a3-{s}.yaml").write_text(y([j]), newline="\n")
    for n, I in INST.items():
        ns = f"ps-ss{n}"
        a = dict(RI.APPS["sock-shop"])
        a.update(short=f"ss{n}", ns=ns, nodes=I["cat"], url=f"http://front-end.{ns}.svc.cluster.local/catalogue")
        stack, rep = app_stack(n, ns)
        (OUT / f"a4-10-app-ss{n}.yaml").write_text(y(stack), newline="\n")
        (OUT / f"a4-20-rbac-ss{n}.yaml").write_text(y(rbac(n, ns)), newline="\n")
        (OUT / f"a4-30-oracle-ss{n}.yaml").write_text(y(oracle(n, ns, I["sup"])), newline="\n")
        mon, nsub, rh = monitor(n, ns, I["sup"], a)
        (OUT / f"a4-40-monitor-ss{n}.yaml").write_text(y(mon), newline="\n")
        env = {"INSTANCE": n, "APP_NS": ns, "MON": f"v2c-mon-ss{n}", "ORACLE_URL": f"http://v2c-oracle-ss{n}.ps-v2c.svc:9100",
               "INJ_MODE": "eph", "INJ": "/code/inj_v2c_eph.sh", "ASSIGN": "/code/assign.json", "MAX_RERUNS": "2",
               "SMOKE_GATE": "1"}
        cm, pvc, j = a3_job("sock-shop", a, env, nodes=[I["sup"]])
        cm["data"].update(driver_files({"assign.json": assign}))
        (OUT / f"a4-50-driver-cfg-ss{n}.yaml").write_text(y([cm, pvc]), newline="\n")
        (OUT / f"a4-60-driver-job-ss{n}.yaml").write_text(y([j]), newline="\n")
        man["outputs"][ns] = {"rules_sha256": rh, "namespace_substitutions": nsub, "env_rewrites": rep,
                              "catalogue_nodes": I["cat"], "support_node": I["sup"]}
    for f in sorted(OUT.iterdir()):
        if f.suffix == ".yaml":
            man["outputs"][f.name] = hashlib.sha256(f.read_bytes()).hexdigest()
    for f in ("driver/driver_v2c_a3.py", "driver/inj_v2c_eph.sh", "driver/assign_sock-shop.json", "driver/driver_v2c.py",
              "driver/" + os.environ.get("ASSIGN_FILE", "assign_sock-shop.json")):
        man["inputs"][f] = hashlib.sha256((ROOT / f).read_bytes()).hexdigest()
    (OUT / "MANIFEST_A4.json").write_text(json.dumps(man, indent=1), newline="\n")
    print(json.dumps(man, indent=1))


if __name__ == "__main__":
    main()
