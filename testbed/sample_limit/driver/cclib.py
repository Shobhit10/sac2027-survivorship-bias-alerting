"""Shared standard-library helpers for the C5 common-cause study (ps-cc). Runs inside the cluster (python:3.12-slim).

Kubernetes API (service-account token, namespace ps-cc ONLY), the study's own Prometheus, the in-pod DB proxy
(toxiproxy) API of the catalogue replicas, and a read-only "shadow scrape" of a replica's Istio exposition
(15020 /stats/prometheus, the same endpoint and Accept header as Prometheus 3, filtered by the same keep istio_.*).
"""
import json
import os
import re
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request

NS = "ps-cc"
PROM = os.environ.get("CC_PROM", "http://cc-prometheus.ps-cc.svc.cluster.local:9090")
API = "https://kubernetes.default.svc"
SA = "/var/run/secrets/kubernetes.io/serviceaccount"
ACCEPT = ("application/openmetrics-text;version=1.0.0;escaping=allow-utf-8;q=0.5,"
          "application/openmetrics-text;version=0.0.1;q=0.4,text/plain;version=1.0.0;escaping=allow-utf-8;q=0.3,"
          "text/plain;version=0.0.4;q=0.2,*/*;q=0.1")
KEEP = re.compile(r"^istio_.*$")
CAT_RX = re.compile(r"^catalogue-[0-9a-z]+-[0-9a-z]{5}$")


class ScopeError(Exception):
    pass


def _ctx():
    return ssl.create_default_context(cafile=os.path.join(SA, "ca.crt"))


def _tok():
    return open(os.path.join(SA, "token")).read().strip()


def _check_path(path, write):
    """Scope guard: only ps-cc; writes only to the two objects the protocol allows."""
    if f"/namespaces/{NS}/" not in path:
        raise ScopeError(path)
    if write and not (path.endswith(f"/namespaces/{NS}/configmaps/cc-prom-config")
                      or path.endswith(f"/namespaces/{NS}/deployments/catalogue")):
        raise ScopeError("write " + path)


def k8s(path, method="GET", body=None, ctype="application/json", timeout=30, raw=False):
    _check_path(path, method != "GET")
    data = None if body is None else (body if isinstance(body, bytes) else json.dumps(body).encode())
    req = urllib.request.Request(API + path, data=data, method=method,
                                 headers={"Authorization": "Bearer " + _tok(), "Content-Type": ctype})
    with urllib.request.urlopen(req, context=_ctx(), timeout=timeout) as r:
        b = r.read()
    return b.decode("utf-8", "replace") if raw else json.loads(b)


def pods(selector=None):
    q = "" if not selector else "?labelSelector=" + urllib.parse.quote(selector)
    return k8s(f"/api/v1/namespaces/{NS}/pods{q}")["items"]


def catalogue_pods():
    """Catalogue replicas (not catalogue-db), sorted by name: [(name, ip, node, ready, phase)]."""
    out = []
    for p in pods("name=catalogue"):
        n = p["metadata"]["name"]
        if not CAT_RX.match(n) or p["metadata"].get("deletionTimestamp"):
            continue
        ready = any(c["type"] == "Ready" and c["status"] == "True" for c in p["status"].get("conditions", []))
        out.append((n, p["status"].get("podIP"), p["spec"].get("nodeName"), ready, p["status"].get("phase")))
    return sorted(out)


def endpointslice_ready():
    """{pod name: ready?} from the EndpointSlices of Service catalogue."""
    q = urllib.parse.quote("kubernetes.io/service-name=catalogue")
    res = {}
    for s in k8s(f"/apis/discovery.k8s.io/v1/namespaces/{NS}/endpointslices?labelSelector={q}")["items"]:
        for e in s.get("endpoints") or []:
            tr = e.get("targetRef") or {}
            if tr.get("kind") == "Pod":
                res[tr["name"]] = bool((e.get("conditions") or {}).get("ready"))
    return res


def pod_log(name, container=None, since_time=None):
    q = {"timestamps": "true"}
    if container:
        q["container"] = container
    if since_time:
        q["sinceTime"] = since_time
    return k8s(f"/api/v1/namespaces/{NS}/pods/{name}/log?" + urllib.parse.urlencode(q), raw=True, timeout=120)


def set_prom_config(text):
    k8s(f"/api/v1/namespaces/{NS}/configmaps/cc-prom-config", method="PATCH",
        body={"data": {"prometheus.yml": text}}, ctype="application/merge-patch+json")


def restart_catalogue(tag):
    body = {"spec": {"template": {"metadata": {"annotations": {"paper-s-cc/restart": str(tag)}}}}}
    k8s(f"/apis/apps/v1/namespaces/{NS}/deployments/catalogue", method="PATCH", body=body,
        ctype="application/strategic-merge-patch+json")


# ---------------------------------------------------------------------------------------------------- Prometheus
def _http(url, method="GET", data=None, timeout=30, headers=None):
    req = urllib.request.Request(url, data=data, method=method, headers=headers or {})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.status, r.read()


def pq(q, t=None):
    p = {"query": q}
    if t is not None:
        p["time"] = f"{t:.3f}"
    st, b = _http(PROM + "/api/v1/query?" + urllib.parse.urlencode(p), timeout=60)
    return json.loads(b)


def pr(q, start, end, step=5):
    p = {"query": q, "start": f"{start:.3f}", "end": f"{end:.3f}", "step": str(step)}
    st, b = _http(PROM + "/api/v1/query_range?" + urllib.parse.urlencode(p), timeout=120)
    return json.loads(b)


def pvec(q, t=None):
    """{frozen label tuple: float} of an instant query (empty dict on no data)."""
    d = pq(q, t)
    return {tuple(sorted(r["metric"].items())): float(r["value"][1]) for r in d["data"]["result"]}


def prom_reload():
    st, b = _http(PROM + "/-/reload", method="POST", data=b"", timeout=60)
    return st


def prom_config_text():
    st, b = _http(PROM + "/api/v1/status/config", timeout=30)
    return json.loads(b)["data"]["yaml"]


def prom_targets():
    st, b = _http(PROM + "/api/v1/targets?state=active", timeout=60)
    return json.loads(b)["data"]["activeTargets"]


def apply_prom_config(text, rev, timeout=420):
    """Write the ConfigMap, then POST /-/reload until the loaded config carries cc_config_rev=<rev>."""
    set_prom_config(text)
    t0 = time.time()
    while time.time() - t0 < timeout:
        try:
            prom_reload()
            if f"cc_config_rev: \"{rev}\"" in prom_config_text() or f"cc_config_rev: {rev}\n" in prom_config_text():
                return round(time.time() - t0, 1)
        except Exception:
            pass
        time.sleep(10)
    raise RuntimeError(f"config rev {rev} not loaded within {timeout}s")


# ---------------------------------------------------------------------------------------------------- toxiproxy
def toxi(ip, method="GET", path="/proxies", body=None, timeout=10):
    data = None if body is None else json.dumps(body).encode()
    st, b = _http(f"http://{ip}:8474{path}", method=method, data=data, timeout=timeout,
                  headers={"Content-Type": "application/json", "User-Agent": "paper-s-cc"})
    return st, (json.loads(b) if b.strip() else None)


def toxics(ip, proxy="catalogue-db"):
    return toxi(ip, path=f"/proxies/{proxy}/toxics")[1]


def add_toxic(ip, name, ttype, attrs, stream="downstream", toxicity=1.0, proxy="catalogue-db"):
    return toxi(ip, "POST", f"/proxies/{proxy}/toxics",
                {"name": name, "type": ttype, "stream": stream, "toxicity": toxicity, "attributes": attrs})


def del_toxic(ip, name, proxy="catalogue-db"):
    try:
        return toxi(ip, "DELETE", f"/proxies/{proxy}/toxics/{name}")
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return 404, None
        raise


def set_ready(ip, ready):
    """D-cc withdrawal control: delete / re-create the dummy proxy 'ready' that the toxiproxy readiness probe reads."""
    if ready:
        try:
            return toxi(ip, "POST", "/proxies", {"name": "ready", "listen": "127.0.0.1:3399", "upstream": "127.0.0.1:1",
                                                "enabled": True})
        except urllib.error.HTTPError as e:
            if e.code == 409:
                return 409, None
            raise
    try:
        return toxi(ip, "DELETE", "/proxies/ready")
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return 404, None
        raise


# ---------------------------------------------------------------------------------------------------- shadow scrape
_LINE = re.compile(r'^([a-zA-Z_:][a-zA-Z0-9_:]*)(\{(.*)\})?\s+(\S+)(\s+\S+)?$')
_LBL = re.compile(r'([a-zA-Z_][a-zA-Z0-9_]*)="((?:[^"\\]|\\.)*)"')


def parse_expo(text):
    out = []
    for line in text.splitlines():
        if not line or line.startswith("#"):
            continue
        m = _LINE.match(line)
        if not m:
            continue
        labels = dict(_LBL.findall(m.group(3) or ""))
        try:
            v = float(m.group(4))
        except ValueError:
            v = float("nan")
        out.append((m.group(1), labels, v))
    return out


def shadow(ip, timeout=5):
    """Read-only GET of the replica's Istio exposition; returns dict(n_kept, n_all, samples=[...kept...], ms)."""
    t = time.time()
    st, b = _http(f"http://{ip}:15020/stats/prometheus", timeout=timeout, headers={"Accept": ACCEPT})
    smp = parse_expo(b.decode("utf-8", "replace"))
    kept = [s for s in smp if KEEP.match(s[0])]
    return {"status": st, "n_all": len(smp), "n_kept": len(kept), "samples": kept, "ms": round(1000 * (time.time() - t))}


def combos(samples):
    """Label combinations of the Istio standard metrics (one combination = counter + 3 classic histograms)."""
    http = sorted({(l.get("reporter"), l.get("source_workload"), l.get("destination_workload"), l.get("response_code"),
                    l.get("response_flags"), l.get("connection_security_policy"), l.get("request_protocol"))
                   for n, l, v in samples if n == "istio_requests_total"})
    tcp = sorted({(l.get("reporter"), l.get("source_workload"), l.get("destination_workload"),
                   l.get("response_flags"), l.get("connection_security_policy"))
                  for n, l, v in samples if n == "istio_tcp_connections_opened_total"})
    req = {}
    for n, l, v in samples:
        if n == "istio_requests_total" and l.get("reporter") == "destination":
            req[l.get("response_code")] = req.get(l.get("response_code"), 0) + v
    return {"http": http, "tcp": tcp, "dest_requests_by_code": req}


def series_keys(samples):
    return sorted(n + "{" + ",".join(f"{k}={v}" for k, v in sorted(l.items())) + "}" for n, l, v in samples)


def utc(t=None):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t if t is not None else time.time()))
