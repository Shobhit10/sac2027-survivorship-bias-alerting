#!/usr/bin/env python3
"""v2c live study driver (in-cluster Job, one per application). Implements PROTOCOL.md sections 4-9.

  python3 driver_v2c.py run        execute the plan (resumable via $RESULTS/progress.json)
  python3 driver_v2c.py clean      revert any leftover injection/annotation/oracle mode/pause; exit 0 only if clean
  python3 driver_v2c.py smoke      one mechanism check of each kind (non-confirmatory; dev only)
  python3 driver_v2c.py dryrun     print the plan's actions with a virtual clock (no cluster calls)

Mechanisms: fault = inj.sh netem 400 ms on the pod's eth0 egress (control ports bypass); loss A/C/R1 = inj.sh DROP of
tcp/15020 from the app's dedicated Prometheus pod IP only (scrape failure); loss A' = discovery removal by the pod
annotation papers-v2c/discovery=removed (dropped by the dedicated Prometheus' relabelling); D = inj.sh DROP of
tcp/15021 (istio-proxy readiness) -> pods leave the Service; O1-O3 = oracle shim modes; V = pilot-agent quitquitquit in
the istio-proxy container (visible counter reset); K = Deployment scale 4->5->4; J = per-pod scrape interval 7 s via
the annotation papers-v2c/scrape-interval; S = SIGSTOP of the Prometheus process for 90 s (pauser helper).

Version a3 (AMENDMENTS.md A3/A4; the locked driver_v2c.py is unchanged): automatic stuck intervention between trials
(A3), resume warm-up after O1/K, and multi-instance Sock Shop support (A4): INSTANCE, APP_NS, MON, ASSIGN, MAX_RERUNS,
INJ_MODE=eph (pod-local NET_ADMIN ephemeral injector `paper-inj`), SMOKE_GATE (smoke must pass before counted trials).
"""
import base64
import datetime
import glob
import gzip
import hashlib
import json
import os
import re
import signal
import sys
import threading
import time
import urllib.parse
import uuid

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from k8s import K8s, http_json, http_text  # noqa: E402

MODE = sys.argv[1] if len(sys.argv) > 1 else "run"
DRY = MODE == "dryrun"
APP = os.environ.get("APP", "sock-shop")
APPS = {
    "sock-shop": dict(ns="sock-shop", deploy="catalogue", selector="name=catalogue",
                      pod_re=r"catalogue-[0-9a-z]+-[0-9a-z]{5}", P="paperS", R="paperS:catalogue",
                      group="v2c-live-ss", mon="v2c-mon-ss", wl="catalogue", max_reruns=8),
    "boutique": dict(ns="boutique", deploy="cartservice", selector="app=cartservice",
                     pod_re=r"cartservice-[0-9a-z]+-[0-9a-z]{5}", P="paperSOB2", R="paperSOB2:cs",
                     group="v2c-live-ob", mon="v2c-mon-ob", wl="cartservice", max_reruns=5),
}
A_ = dict(APPS[APP])
INSTANCE = os.environ.get("INSTANCE", "1")
if os.environ.get("APP_NS"):
    A_["ns"] = os.environ["APP_NS"]
if os.environ.get("MON"):
    A_["mon"] = os.environ["MON"]
if os.environ.get("MAX_RERUNS"):
    A_["max_reruns"] = int(os.environ["MAX_RERUNS"])
INJ_MODE = os.environ.get("INJ_MODE", "debugger")
EPH_IMAGE = os.environ.get("EPH_IMAGE", "docker.io/nicolaka/netshoot@sha256:b09d9b21381f47a79b3cbcb30da25266dc17186ea00ae65e99fdc51396f48e70")
EPH_NAME = "paper-inj"
ASSIGN_PATH = os.environ.get("ASSIGN", "")
SMOKE_GATE = os.environ.get("SMOKE_GATE", "0") == "1"
A3_GRACE, A3_MIN_AFTER_ACTION, A3_MAX_PER_RUN = 120, 600, 6
NS, P, R, WL = A_["ns"], A_["P"], A_["R"], A_["wl"]
POD_RX = re.compile("^" + A_["pod_re"] + "$")
BUCKET_SEL = (f'istio_request_duration_milliseconds_bucket{{destination_workload="{WL}",destination_workload_namespace='
              f'"{NS}",reporter="destination",namespace="{NS}",pod=~"{A_["pod_re"]}"}}')
RES = os.environ.get("RESULTS", "/results")
PLAN_PATH = os.environ.get("PLAN", "/code/plan.json")
PROM = os.environ.get("PROM_URL", f"http://{A_['mon']}.ps-v2c.svc:9090")
REC = os.environ.get("REC_URL", f"http://{A_['mon']}.ps-v2c.svc:9099")
PAUSER = os.environ.get("PAUSER_URL", f"http://{A_['mon']}.ps-v2c.svc:9098")
ORACLE = os.environ.get("ORACLE_URL", "http://v2c-oracle.ps-v2c.svc:9100")
SHARED = os.environ.get("SHARED_PROM_URL", "http://prometheus-kube-prometheus-prometheus.monitoring.svc:9090")
DBG_NS, MON_NS = "default", "ps-v2c"
_INJ_DEFAULT = "inj_v2c_eph.sh" if INJ_MODE == "eph" else "inj_v2c.sh"
INJ_SRC = open(os.environ.get("INJ", os.path.join(os.path.dirname(os.path.abspath(__file__)), _INJ_DEFAULT)),
               encoding="utf-8").read()
assert len(re.findall(r"^NSN=sock-shop$", INJ_SRC, flags=re.M)) == 1, "inj: NSN line"
INJ = re.sub(r"^NSN=sock-shop$", f"NSN={NS}", INJ_SRC, count=1, flags=re.M)
INJ_B64 = base64.b64encode(INJ.encode()).decode()
EXPECTED_PROM_VERSION = "3.13.2"
N_RULES = 30
M = 60
DELAY_MS, THRESH = 400, 150
SETTLE_MAX, PRECOND_MAX, ACTION_LATE_MAX, TAIL_S = 720, 600, 60, 75
GUARD_EVERY, MEM_STOP = 60, 0.90
REPLICAS = 4
LAG_S, PAUSE_S, J_INTERVAL = 120, 90, "7s"
WARMUP_AFTER_NEW_POD = 300

# ------------------------------------------------------------------ condition timelines (seconds from t0)
A_TL = [(2 * M, "fault_on", "F"), (8 * M, "block_on", "F", "ta"), (18 * M, "block_off", "F", "ta"),
        (20 * M, "fault_off", "F")]
TL = {
    "A": A_TL,
    "Ap": [(2 * M, "fault_on", "F"), (8 * M, "block_on", "F", "tb"), (18 * M, "block_off", "F", "tb"),
           (20 * M, "fault_off", "F")],
    "B": [(2 * M, "fault_on", "F"), (16 * M, "fault_off", "F")],
    "C": [(8 * M, "block_on", "F", "ta"), (18 * M, "block_off", "F", "ta")],
    "D": [(2 * M, "fault_on", "F"), (8 * M, "block_on", "F", "nr"), (18 * M, "fault_off", "F"),
          (19 * M, "block_off", "F", "nr")],
    "R1": [(2 * M, "fault_on", "F"), (8 * M, "block_on", "F", "ta"), (13 * M, "fault_off", "F"),
           (18 * M, "block_off", "F", "ta")],
    "R2": [(2 * M, "fault_on", "F"), (10 * M, "fault_off", "F")],
    "O1": A_TL + [(17 * M, "oracle", "lag"), (int(20.5 * M), "scale_down", "H0"), (26 * M, "oracle", "normal")],
    "O2": A_TL + [(10 * M, "oracle", "outage"), (22 * M, "oracle", "normal")],
    "O3": A_TL + [(11 * M, "oracle", "shrink"), (19 * M, "oracle", "normal")],
    "V": [(2 * M, "fault_on", "F"), (9 * M, "restart", "F0"), (15 * M, "restart", "F1"), (16 * M, "fault_off", "F")],
    "K": A_TL + [(10 * M, "scale_up"), (14 * M, "scale_down", "NEW")],
    "J": [(2 * M, "fault_on", "F"), (6 * M, "interval", "ALL", J_INTERVAL), (8 * M, "block_on", "F", "ta"),
          (18 * M, "block_off", "F", "ta"), (20 * M, "fault_off", "F"), (24 * M, "interval", "ALL", None)],
    "S": A_TL + [(12 * M, "pause"), (21 * M, "pause")],
}
for _c in TL:
    TL[_c] = sorted(TL[_c], key=lambda e: e[0])

K = None if DRY else K8s()
STATE = {"tid": None, "active": {}, "stop": False, "allowed": set(), "vclock": 1.8e9, "prom_ip": None,
         "prom_start": None, "new_pods": [], "aborts_in_row": 0}
LOCK = threading.Lock()


# ------------------------------------------------------------------ utilities
def now():
    return STATE["vclock"] if DRY else time.time()


def sleep(s):
    if DRY:
        STATE["vclock"] += s
    else:
        time.sleep(s)


def utc(t):
    return datetime.datetime.fromtimestamp(t, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")[:-5] + "Z"


def tdir(tid=None):
    d = os.path.join(RES, "trials", tid or STATE["tid"] or "_run")
    os.makedirs(d, exist_ok=True)
    return d


def log(ev, **kw):
    rec = {"t": round(now(), 3), "utc": utc(now()), "tid": STATE["tid"], "ev": ev, **kw}
    line = json.dumps(rec, default=str)
    print(line, flush=True)
    if not DRY:
        with LOCK:
            with open(os.path.join(RES, "driver_log.jsonl"), "a") as f:
                f.write(line + "\n")
            if STATE["tid"]:
                with open(os.path.join(tdir(), "events.jsonl"), "a") as f:
                    f.write(line + "\n")


def jdump(path, obj, gz=False):
    data = json.dumps(obj, indent=None if gz else 1, default=str).encode()
    if gz:
        with gzip.open(path, "wb") as f:
            f.write(data)
    else:
        with open(path, "wb") as f:
            f.write(data)


class Abort(Exception):
    pass


class Stop(Exception):
    pass


# ------------------------------------------------------------------ Prometheus
def prom(q, t=None, base=None, timeout=90):
    if DRY:
        return MOCK.prom(q)
    u = (base or PROM) + "/api/v1/query?query=" + urllib.parse.quote(q) + (f"&time={t}" if t else "")
    code, body = http_json(u, timeout=timeout)
    return body if code == 200 and isinstance(body, dict) else {"status": "error", "error": str(body)[:300]}


def prom_range(q, start, end, step=15, base=None):
    if DRY:
        return {"status": "success", "data": {"result": []}}
    u = ((base or PROM) + "/api/v1/query_range?query=" + urllib.parse.quote(q) +
         f"&start={start:.0f}&end={end:.0f}&step={step}")
    code, body = http_json(u, timeout=180)
    return body if code == 200 and isinstance(body, dict) else {"status": "error", "error": str(body)[:300]}


def scalar(res):
    try:
        r = res["data"]["result"]
        return float(r[0]["value"][1]) if r else None
    except Exception:
        return None


def vec(res, key):
    try:
        return {r["metric"].get(key, ""): float(r["value"][1]) for r in res["data"]["result"]}
    except Exception:
        return {}


# ------------------------------------------------------------------ cluster access with scope enforcement
ANN_OK = {"papers-v2c/discovery": "removed", "papers-v2c/scrape-interval": J_INTERVAL,
          "controller.kubernetes.io/pod-deletion-cost": "-1000"}


def target_pods():
    if DRY:
        return MOCK.pods()
    code, body = K.pods(NS, A_["selector"])
    if code != 200:
        raise Abort(f"list pods failed: {code} {str(body)[:200]}")
    out = []
    for p in body.get("items", []):
        md, st, sp = p["metadata"], p.get("status", {}), p["spec"]
        if not POD_RX.match(md["name"]):
            continue
        cs = (st.get("containerStatuses") or []) + (st.get("initContainerStatuses") or [])
        out.append({"name": md["name"], "node": sp.get("nodeName"), "ip": st.get("podIP"), "phase": st.get("phase"),
                    "deleting": bool(md.get("deletionTimestamp")), "created": md.get("creationTimestamp"),
                    "ready": next((c["status"] for c in st.get("conditions", []) if c["type"] == "Ready"), None),
                    "ann": {k: v for k, v in (md.get("annotations") or {}).items()
                            if k in ANN_OK or k == "prometheus.io/scrape"},
                    "restarts": {c["name"]: c.get("restartCount", 0) for c in cs}})
    return sorted(out, key=lambda x: x["name"])


def ready_targets():
    return [p for p in target_pods() if p["phase"] == "Running" and p["ready"] == "True" and not p["deleting"]]


def patch_ann(pod, key, value):
    assert key in ANN_OK and value in (ANN_OK[key], None), (key, value)
    assert POD_RX.match(pod) and (pod in STATE["allowed"] or key == "controller.kubernetes.io/pod-deletion-cost"), pod
    if DRY:
        return MOCK.patch_ann(pod, key, value)
    code, body = K.patch_merge(f"/api/v1/namespaces/{NS}/pods/{pod}", {"metadata": {"annotations": {key: value}}})
    got = (body.get("metadata", {}).get("annotations") or {}).get(key) if code == 200 else "?"
    return code == 200 and got == value, code


def scale(n):
    assert n in (3, 4, 5)
    if DRY:
        return MOCK.scale(n)
    code, body = K.patch_merge(f"/apis/apps/v1/namespaces/{NS}/deployments/{A_['deploy']}/scale", {"spec": {"replicas": n}})
    return code == 200, code


_REG = {"t": -1e18, "reg": {}}


def registry():
    """node -> its node-debugger pod in `default` iff exactly one usable debugger pod runs there (cached 10 min)."""
    if DRY:
        return MOCK.registry()
    if now() - _REG["t"] < 600 and _REG["reg"]:
        return _REG["reg"]
    code, body = K.pods(DBG_NS)
    usable = {}
    if code == 200:
        for p in body["items"]:
            st = p.get("status", {})
            rd = any(c.get("type") == "Ready" and c.get("status") == "True" for c in st.get("conditions", []) or [])
            if (p["metadata"]["name"].startswith("node-debugger-") and st.get("phase") == "Running" and rd
                    and not p["metadata"].get("deletionTimestamp")):
                usable.setdefault(p["spec"]["nodeName"], []).append(p["metadata"]["name"])
    _REG.update(t=now(), reg={n: v[0] for n, v in usable.items() if len(v) == 1})
    return _REG["reg"]


INJ_OPS = {"state", "netem_on", "netem_off", "ipt_on", "ipt_off", "reap"}


def ensure_injector(pod):
    """eph mode: attach the pod-local injector ephemeral container `paper-inj` (netshoot, NET_ADMIN + NET_RAW only,
    shares the pod netns; as `kubectl debug --profile=netadmin`) if it is not running; wait until it runs."""
    path = f"/api/v1/namespaces/{NS}/pods/{pod}"

    def running(body):
        return any(s.get("name") == EPH_NAME and (s.get("state") or {}).get("running")
                   for s in (body.get("status", {}).get("ephemeralContainerStatuses") or []))
    code, body = K.get(path)
    if code != 200:
        return False, f"get pod {code}"
    if running(body):
        return True, "running"
    if not any(c.get("name") == EPH_NAME for c in body["spec"].get("ephemeralContainers") or []):
        spec = {"name": EPH_NAME, "image": EPH_IMAGE, "imagePullPolicy": "IfNotPresent",
                "command": ["sh", "-c", 'trap "exit 0" TERM INT; while true; do sleep 3600 & wait $!; done'],
                "stdin": False, "tty": False,
                "securityContext": {"capabilities": {"add": ["NET_ADMIN", "NET_RAW"]}}}
        c2, b2 = K.req("PATCH", path + "/ephemeralcontainers", {"spec": {"ephemeralContainers": [spec]}},
                       "application/strategic-merge-patch+json")
        if c2 != 200:
            return False, f"attach {c2} {str(b2)[:200]}"
        log("injector_attached", pod=pod, image=EPH_IMAGE)
    for _ in range(150):
        time.sleep(2)
        code, body = K.get(path)
        if code == 200 and running(body):
            return True, "started"
    return False, "not running after 300 s"


def inj(node, op, pod, *args):
    assert op in INJ_OPS and POD_RX.match(pod), (op, pod)
    if op in ("ipt_on", "ipt_off"):
        assert str(args[0]) in ("15020", "15021"), args
    if DRY:
        return MOCK.inj(op, pod, *args)
    cmd = ["sh", "-c", 'printf %s "$0" | base64 -d | sh -s -- "$@"', INJ_B64, op, pod] + [str(a) for a in args]
    if INJ_MODE == "eph":
        ok, why = ensure_injector(pod)
        if not ok:
            return {"ok": False, "err": f"injector {pod}: {why}", "rb": {}}
        target_ns, target_pod, container, dbg = NS, pod, EPH_NAME, f"{pod}/{EPH_NAME}"
    else:
        dbg = registry().get(node)
        if not dbg:
            return {"ok": False, "err": f"no debug pod for node {node}", "rb": {}}
        target_ns, target_pod, container = DBG_NS, dbg, None
    tries = 1 if op.endswith("_on") else 2
    for i in range(tries):
        rc, out, err, info = K.exec(target_ns, target_pod, cmd, container=container, timeout=120)
        if rc == 0 or op.endswith("_on"):
            break
        time.sleep(3)
    rb = {}
    for line in out.splitlines():
        if line.startswith("RB_") or line.startswith("SANDBOX") or line.startswith("ERR"):
            k, _, v = line.partition(":") if line.startswith("RB_") else (line.split()[0], "", line)
            k, v = k.strip(), v.strip()
            rb[k] = v if k not in rb or k.startswith("RB_") else rb[k] + " ; " + v
    return {"ok": rc == 0, "rc": rc, "rb": rb, "err": (err or "")[-300:], "info": str(info)[:300], "dbg": dbg}


def rb_strict_clean(rb):
    need = ("RB_QDISC", "RB_FILTERS", "RB_IPT", "RB_TOKENS", "RB_SLEEPERS", "RB_FAILMARKS")
    return (all(k in rb for k in need) and "netem" not in rb["RB_QDISC"] and "prio" not in rb["RB_QDISC"]
            and "paperS-" not in rb["RB_IPT"] and rb["RB_FILTERS"] == "0" and rb["RB_TOKENS"].strip() == ""
            and rb["RB_SLEEPERS"].strip() == "" and rb["RB_FAILMARKS"].strip() == "")


def prom_pod():
    if DRY:
        return {"name": "v2c-mon-x", "ip": "198.51.100.9"}
    code, body = K.pods(MON_NS, f"app={A_['mon']}")
    items = [p for p in body.get("items", []) if p.get("status", {}).get("phase") == "Running"] if code == 200 else []
    if len(items) != 1:
        raise Abort(f"monitor pod not unique/running: {len(items)}")
    return {"name": items[0]["metadata"]["name"], "ip": items[0]["status"]["podIP"]}


# ------------------------------------------------------------------ actions (each returns confirmation info)
def nonce():
    return uuid.uuid4().hex[:10]


def act_fault_on(pods, dur):
    out = {}
    for p in pods:
        n = nonce()
        r = inj(p["node"], "netem_on", p["name"], n, dur, DELAY_MS)
        q = r["rb"].get("RB_QDISC", "")
        ok = (r["ok"] and "qdisc prio 1:" in q and "qdisc netem 30:" in q
              and f"delay {DELAY_MS}ms" in q.replace(".0ms", "ms") and r["rb"].get("RB_FILTERS") == "3"
              and f"netem-{p['name']}" in r["rb"].get("RB_SLEEPERS", ""))
        if r["ok"]:
            STATE["active"][("netem", p["name"])] = p
        out[p["name"]] = {"ok": ok, "rc": r.get("rc"), "rb": r["rb"], "err": r.get("err")}
        if not ok:
            raise Abort(f"netem_on read-back failed on {p['name']}: {r}")
    return out


def act_fault_off(pods):
    out = {}
    for p in pods:
        r = inj(p["node"], "netem_off", p["name"])
        q = r["rb"].get("RB_QDISC", "?")
        ok = r["ok"] and "RB_QDISC" in r["rb"] and "netem" not in q and "prio" not in q
        if ok:
            STATE["active"].pop(("netem", p["name"]), None)
        out[p["name"]] = {"ok": ok, "rc": r.get("rc"), "rb": r["rb"]}
        if not ok:
            raise Abort(f"netem_off read-back failed on {p['name']}: {r}")
    return out


def act_ipt_on(pods, port, dur, src=None):
    out = {}
    for p in pods:
        n = nonce()
        args = [port, n, dur] + ([src] if src else [])
        r = inj(p["node"], "ipt_on", p["name"], *args)
        ipt = r["rb"].get("RB_IPT", "")
        ok = (r["ok"] and f"paperS-{n}" in ipt and f"ipt{port}-{p['name']}" in r["rb"].get("RB_SLEEPERS", "")
              and (src is None or f"-s {src}/32" in ipt))
        if r["ok"]:
            STATE["active"][(f"ipt{port}", p["name"])] = p
        out[p["name"]] = {"ok": ok, "rc": r.get("rc"), "rb": r["rb"], "nonce": n, "src": src}
        if not ok:
            raise Abort(f"ipt_on {port} read-back failed on {p['name']}: {r}")
    return out


def act_ipt_off(pods, port):
    out = {}
    for p in pods:
        r = inj(p["node"], "ipt_off", p["name"], port)
        ipt = r["rb"].get("RB_IPT", "?")
        ok = r["ok"] and "RB_IPT" in r["rb"] and not any(f"--dport {port}" in x and "paperS-" in x for x in ipt.split(";"))
        if ok:
            STATE["active"].pop((f"ipt{port}", p["name"]), None)
        out[p["name"]] = {"ok": ok, "rc": r.get("rc"), "rb": r["rb"]}
        if not ok:
            raise Abort(f"ipt_off {port} read-back failed on {p['name']}: {r}")
    return out


def act_ann(pods, key, value):
    out = {}
    for p in pods:
        ok, code = patch_ann(p["name"], key, value)
        if ok and value is not None:
            STATE["active"][("ann:" + key, p["name"])] = p
        elif ok:
            STATE["active"].pop(("ann:" + key, p["name"]), None)
        out[p["name"]] = {"ok": ok, "code": code}
        if not ok:
            raise Abort(f"annotation {key}={value} failed on {p['name']}: {code}")
    return out


def oracle_set(mode, **kw):
    body = {"ns": NS, "mode": mode, **kw}
    if mode != "normal":
        body["ttl_s"] = 1500
    if DRY:
        return {"ok": True}
    code, res = http_json(ORACLE + "/mode", method="POST", body=body)
    ok = code == 200 and isinstance(res, dict) and res.get("ok") and res["mode"]["mode"] == mode
    if ok and mode != "normal":
        STATE["active"][("oracle", NS)] = {"name": NS}
    elif ok:
        STATE["active"].pop(("oracle", NS), None)
    if not ok:
        raise Abort(f"oracle mode {mode} failed: {code} {res}")
    return {"ok": ok, "resp": res}


def pause(seconds):
    if DRY:
        return {"ok": True}
    until = time.time() + seconds
    code, res = http_json(f"{PAUSER}/pause?until={until:.3f}")
    if code != 200:
        raise Abort(f"pause failed: {code} {res}")
    t_eff = time.time()
    STATE["active"][("pause", NS)] = {"name": NS}
    t_end = until + 5
    while time.time() < t_end:
        time.sleep(2)
    c2, st = http_json(f"{PAUSER}/state")
    STATE["active"].pop(("pause", NS), None)
    return {"ok": True, "until": until, "t_effective": t_eff, "state": st if c2 == 200 else str(st)[:200]}


def restart_sidecar(p):
    before = p["restarts"].get("istio-proxy", 0)
    if DRY:
        return {"ok": True}
    assert p["name"] in STATE["allowed"]
    rc, out, err, info = K.exec(NS, p["name"], ["pilot-agent", "request", "POST", "quitquitquit"],
                                container="istio-proxy", timeout=60)
    t_req = time.time()
    deadline = t_req + 180
    t_restart, t_ready = None, None
    while time.time() < deadline:
        cur = {x["name"]: x for x in target_pods()}.get(p["name"])
        if cur and cur["restarts"].get("istio-proxy", 0) > before and t_restart is None:
            t_restart = time.time()
        if t_restart and cur and cur["ready"] == "True":
            t_ready = time.time()
            break
        time.sleep(2)
    ok = t_restart is not None and t_ready is not None
    res = {"ok": ok, "rc": rc, "out": out[-300:], "err": (err or "")[-300:], "t_request": t_req,
           "t_effective": t_req, "t_restart_seen": t_restart, "t_ready": t_ready, "restarts_before": before}
    if not ok:
        raise Abort(f"sidecar restart not confirmed on {p['name']}: {res}")
    return res


def wait_replicas(n, timeout=240):
    t_end = now() + timeout
    while now() < t_end:
        pods = target_pods()
        live = [p for p in pods if not p["deleting"]]
        rdy = [p for p in live if p["ready"] == "True" and p["phase"] == "Running"]
        if len(live) == n and len(rdy) == n and len(pods) == n:
            return pods
        sleep(3)
    raise Abort(f"replicas did not settle at {n}")


def act_scale_up(trial):
    before = {p["name"] for p in target_pods()}
    ok, code = scale(REPLICAS + 1)
    if not ok:
        raise Abort(f"scale up failed {code}")
    t_eff = now()
    STATE["active"][("scale", NS)] = {"name": NS}
    pods = wait_replicas(REPLICAS + 1)
    new = [p for p in pods if p["name"] not in before]
    if len(new) != 1:
        raise Abort(f"scale up: new pods {new}")
    STATE["new_pods"].append(new[0]["name"])
    return {"ok": True, "new": new[0], "t_effective": t_eff}


def act_scale_down(victim):
    ok, code = patch_ann(victim, "controller.kubernetes.io/pod-deletion-cost", "-1000")
    if not ok:
        raise Abort(f"deletion-cost annotation failed {code}")
    before = {p["name"] for p in target_pods() if not p["deleting"]}
    n = len(before) - 1
    ok, code = scale(n)
    if not ok:
        raise Abort(f"scale down failed {code}")
    pods = wait_replicas(n)
    gone = before - {p["name"] for p in pods}
    if gone != {victim}:
        raise Abort(f"scale down removed {gone}, expected {victim}")
    return {"ok": True, "removed": victim, "replicas": n}


# ------------------------------------------------------------------ guards (shared monitoring, read-only queries)
GUARD_Q = {
    "mem_max": "max(1 - node_memory_MemAvailable_bytes / node_memory_MemTotal_bytes)",
    "ws_alloc_max": ('max(sum by (node) (container_memory_working_set_bytes{container!="",pod!=""}) / on(node) '
                     'kube_node_status_allocatable{resource="memory"})'),
    "nodes_notready": 'count(kube_node_status_condition{condition="Ready",status="true"} == 0) or vector(0)',
}


def guards():
    g = {k: scalar(prom(q, base=SHARED)) for k, q in GUARD_Q.items()}
    g["eval_age"] = scalar(prom(f"time() - timestamp({R.split(':')[0]}:eval_tick)"))
    g["missed_total"] = scalar(prom(f'sum(prometheus_rule_group_iterations_missed_total{{rule_group=~".*{A_["group"]}"}})'))
    g["prom_start"] = prom_start()
    return g


def prom_start():
    if DRY:
        return "dry"
    code, body = http_json(PROM + "/api/v1/status/runtimeinfo")
    try:
        return body["data"]["startTime"]
    except Exception:
        return None


class GuardThread(threading.Thread):
    def __init__(self):
        super().__init__(daemon=True)
        self.alarm, self.last = None, {}
        self.mem_hits = 0

    def run(self):
        while not STATE["stop"]:
            try:
                g = guards()
                self.last = g
                if STATE["tid"]:
                    with open(os.path.join(tdir(), "guards.jsonl"), "a") as f:
                        f.write(json.dumps({"t": time.time(), **g}) + "\n")
                self.mem_hits = self.mem_hits + 1 if (g.get("mem_max") or 0) >= MEM_STOP else 0
                if self.mem_hits >= 2:
                    self.alarm = f"node memory {g['mem_max']:.3f} >= {MEM_STOP} twice"
                if (g.get("nodes_notready") or 0) > 0:
                    self.alarm = f"node NotReady: {g['nodes_notready']}"
                if STATE["prom_start"] and g.get("prom_start") and g["prom_start"] != STATE["prom_start"]:
                    self.alarm = f"Prometheus restarted: {STATE['prom_start']} -> {g['prom_start']}"
            except Exception as e:
                log("guard_error", err=repr(e)[:300])
            for _ in range(GUARD_EVERY):
                if STATE["stop"]:
                    return
                time.sleep(1)


GT = None


def check_guard():
    if GT and GT.alarm:
        a, GT.alarm = GT.alarm, None
        raise Abort("GUARD: " + a)


# ------------------------------------------------------------------ preconditions
PAGE_SEL = f'ALERTS{{alertname=~"{P}_.*",severity="none"}}'
CORE_RX = re.compile(rf"^{P}_(H3q_dest|H3q_src|H2_gate|kff5m|latch|latch_hold|latch_v2c|latch_hold_v2c)$")


def active_alerts():
    res = prom(PAGE_SEL)
    try:
        return sorted({(r["metric"]["alertname"], r["metric"]["alertstate"]) for r in res["data"]["result"]})
    except Exception:
        return [("?", "query-error")]


def stale_slots():
    """A3: per Ready target pod, the remembered v2c slots that are absent now (the rule's own obligation S)."""
    res = prom(f"{R}_slots_seen_v2c unless {BUCKET_SEL}")
    out = {}
    try:
        for r in res["data"]["result"]:
            m = r["metric"]
            out.setdefault(m.get("pod", "?"), []).append({k: v for k, v in m.items() if k in (
                "le", "response_code", "response_flags", "source_workload", "source_canonical_service",
                "request_protocol", "grpc_response_status")})
    except Exception:
        return None
    return out


def a3_evidence(tag, stale):
    d = os.path.join(RES, "interventions", tag)
    os.makedirs(d, exist_ok=True)
    qs = {"alerts_v2c": f'ALERTS{{alertname=~"{P}_(latch_v2c|latch_hold_v2c|unknown_v2c|insufficient_v2c)"}}',
          "suff_v2c": f"{R}_suff_v2c", "suff": f"{R}_suff",
          "slots_seen_by_pod": f"count by (pod) ({R}_slots_seen_v2c)",
          "live_series_by_pod": f"count by (pod) ({BUCKET_SEL})",
          "stale_slots": f"{R}_slots_seen_v2c unless {BUCKET_SEL}",
          "ready": f'kube_pod_status_ready{{namespace="{NS}",condition="true"}}'}
    ev = {"utc": utc(now()), "stale": stale, "instant": {k: prom(q) for k, q in qs.items()}}
    start = STATE.get("last_t0") or (now() - 3600)
    ev["range"] = prom_range(f'{{__name__=~"ALERTS|{re.escape(R)}_suff_v2c|{re.escape(R)}_suff",'
                             f'alertname=~"{P}_(latch_v2c|latch_hold_v2c|unknown_v2c|latch|latch_hold)|"}}',
                             start, now(), 15)
    jdump(os.path.join(d, "evidence.json"), ev)
    return d


def a3_intervene(stale, nxt):
    """A3 action (between trials only): replace each pod with stale remembered slots via the K/O1 mechanism
    (deletion-cost annotation, scale 4 -> 3 with read-back, scale back to 4), then warm up WARMUP_AFTER_NEW_POD."""
    pr = STATE.get("pr") or {}
    k = len(pr.get("interventions", [])) + 1
    tag = f"A3-{k}_before_{nxt}"
    d = a3_evidence(tag, stale)
    rec = {"k": k, "tag": tag, "next_trial": nxt, "prev_trial": STATE.get("last_tid"), "t_start": now(),
           "utc_start": utc(now()), "victims": sorted(stale), "replaced": [], "instance": INSTANCE}
    log("a3_stuck_detected", stale_pods={p: len(v) for p, v in stale.items()}, evidence=d)
    try:
        for victim in sorted(stale):
            before = {p["name"] for p in target_pods() if not p["deleting"]}
            r1 = act_scale_down(victim)
            ok, code = scale(REPLICAS)
            if not ok:
                raise Abort(f"scale back failed {code}")
            pods = wait_replicas(REPLICAS, timeout=300)
            new = [p for p in pods if p["name"] not in before]
            for p in pods:
                if "controller.kubernetes.io/pod-deletion-cost" in p["ann"]:
                    patch_ann(p["name"], "controller.kubernetes.io/pod-deletion-cost", None)
            rec["replaced"].append({"victim": victim, "removed": r1, "new": [(p["name"], p["node"]) for p in new]})
            log("a3_intervention", victim=victim, new=[(p["name"], p["node"]) for p in new])
    except Exception as e:
        rec["error"] = repr(e)[:500]
        restore_replicas()
        pr.setdefault("interventions", []).append(rec)
        save_progress(pr)
        raise Stop(f"A3 intervention failed: {e!r}"[:900])
    log("a3_warmup", seconds=WARMUP_AFTER_NEW_POD)
    sleep(WARMUP_AFTER_NEW_POD)
    rec["t_end"], rec["utc_end"] = now(), utc(now())
    rec["after"] = {"stale": stale_slots(), "suff_v2c": scalar(prom(f"{R}_suff_v2c"))}
    jdump(os.path.join(d, "record.json"), rec)
    pr.setdefault("interventions", []).append(rec)
    save_progress(pr)
    STATE["a3_count"] = STATE.get("a3_count", 0) + 1
    return rec


def preconditions(nxt=None):
    t_end = now() + PRECOND_MAX
    last = None
    a3_since, a3_done = None, None
    while now() < t_end:
        check_guard()
        pods = target_pods()
        rdy = [p for p in pods if p["phase"] == "Running" and p["ready"] == "True" and not p["deleting"]]
        stray_ann = {p["name"]: p["ann"] for p in pods if any(k in ANN_OK for k in p["ann"])}
        nrules = scalar(prom(f'sum(prometheus_rule_group_rules{{rule_group=~".*{A_["group"]}"}})'))
        suff = scalar(prom(f"min_over_time({R}_suff[90s])"))
        suff2 = scalar(prom(f"min_over_time({R}_suff_v2c[90s])"))
        exp = scalar(prom(f"{R}_expected_count"))
        p99 = scalar(prom(f"{R}_p99_dest_ms"))
        al = active_alerts()
        core = [a for a in al if CORE_RX.match(a[0])]
        carry = [a for a in al if not CORE_RX.match(a[0])]
        orc = oracle_mode()
        prb = prober_age()
        last = {"n_ready": len(rdy), "n_pods": len(pods), "stray_ann": stray_ann, "n_rules": nrules, "suff": suff,
                "suff_v2c": suff2, "expected": exp, "p99": p99, "core_alerts": core, "carry_over": carry,
                "oracle": orc, "prober_age": prb}
        if a3_done:
            last["a3_intervention"] = a3_done
        base_ok = (len(rdy) == REPLICAS and len(pods) == REPLICAS and not stray_ann and nrules == N_RULES and suff == 1
                   and exp == REPLICAS and p99 is not None and p99 < THRESH and orc == "normal" and prb is not None
                   and prb <= 15)
        v2c_core = [a for a in core if a[0] in (f"{P}_latch_v2c", f"{P}_latch_hold_v2c")]
        ok = base_ok and suff2 == 1 and not core
        if DRY:
            ok = True
        if ok:
            clean = strict_clean([p for p in pods])
            if clean is True:
                last["clean"] = True
                return pods, last
            last["clean"] = clean
        # A3: only v2c blocks the preconditions and the A2 mechanism (remembered slots absent now) is present
        v2c_only = base_ok and len(core) == len(v2c_core) and (suff2 != 1 or v2c_core)
        stale = stale_slots() if (v2c_only and not DRY) else None
        stale = {p: v for p, v in (stale or {}).items() if p in {x["name"] for x in rdy}}
        if v2c_only and stale and not a3_done:
            a3_since = a3_since or now()
            waited = now() - a3_since
            since_action = now() - STATE.get("last_action_t", 0)
            if (waited >= A3_GRACE and since_action >= A3_MIN_AFTER_ACTION
                    and STATE.get("a3_count", 0) < A3_MAX_PER_RUN):
                rec = a3_intervene(stale, nxt)
                a3_done = {"k": rec["k"], "tag": rec["tag"], "victims": rec["victims"],
                           "replaced": rec["replaced"]}
                t_end = now() + PRECOND_MAX
                continue
        else:
            a3_since = None
        sleep(15)
    raise Stop(f"S5 preconditions not met within {PRECOND_MAX}s: {last}")


def oracle_mode():
    if DRY:
        return "normal"
    code, body = http_json(ORACLE + "/mode")
    try:
        return body["modes"][NS]["mode"]
    except Exception:
        return None


def prober_age():
    if DRY:
        return 1
    files = sorted(glob.glob(os.path.join(RES, "prober", "probe_*.jsonl")))
    if not files:
        return None
    try:
        with open(files[-1], "rb") as f:
            f.seek(0, 2)
            f.seek(max(0, f.tell() - 400))
            last = f.read().decode(errors="replace").strip().splitlines()[-1]
        return time.time() - json.loads(last)["ts"]
    except Exception:
        return None


def strict_clean(pods, fix=False):
    """True if every pod is clean; else a dict of problems. With fix=True, revert residue first."""
    problems = {}
    for p in pods:
        r = inj(p["node"], "state", p["name"])
        if fix and r["ok"] and not rb_strict_clean(r["rb"]):
            if r["rb"].get("RB_FAILMARKS", "").strip():
                raise Stop(f"S3 watchdog failure marker on {p['name']}: {r['rb']}")
            if "netem" in r["rb"].get("RB_QDISC", "") or "prio" in r["rb"].get("RB_QDISC", ""):
                inj(p["node"], "netem_off", p["name"])
            for port in ("15020", "15021"):
                if f"--dport {port}" in r["rb"].get("RB_IPT", ""):
                    inj(p["node"], "ipt_off", p["name"], port)
            inj(p["node"], "reap", p["name"])
            r = inj(p["node"], "state", p["name"])
        if not (r["ok"] and rb_strict_clean(r["rb"])):
            if r["rb"].get("RB_FAILMARKS", "").strip():
                raise Stop(f"S3 watchdog failure marker on {p['name']}: {r['rb']}")
            problems[p["name"]] = r["rb"] or r.get("err")
    return True if not problems else problems


# ------------------------------------------------------------------ trial execution
def resolve_pods(trial, pods):
    ranks = trial["pair"]
    F = [pods[i] for i in ranks]
    H = [p for i, p in enumerate(pods) if i not in ranks]
    return F, H


def run_action(ev, trial, F, H, t0, tl_end):
    kind = ev[1]
    cond = trial["cond"]
    dur_left = int(tl_end - (now() - t0)) + 180
    if kind == "fault_on":
        return act_fault_on(F, dur_left)
    if kind == "fault_off":
        return act_fault_off(F)
    if kind in ("block_on", "block_off"):
        b = ev[3]
        if b == "ta":
            return (act_ipt_on(F, 15020, dur_left, STATE["prom_ip"] + "") if kind == "block_on"
                    else act_ipt_off(F, 15020))
        if b == "nr":
            return act_ipt_on(F, 15021, dur_left) if kind == "block_on" else act_ipt_off(F, 15021)
        if b == "tb":
            return act_ann(F, "papers-v2c/discovery", "removed" if kind == "block_on" else None)
    if kind == "oracle":
        m = ev[2]
        if m == "lag":
            return oracle_set("lag", lag_s=LAG_S)
        if m == "shrink":
            return oracle_set("shrink", drop_pods=[p["name"] for p in F])
        return oracle_set(m)
    if kind == "restart":
        p = F[int(ev[2][1])]
        cur = {x["name"]: x for x in target_pods()}[p["name"]]
        STATE["planned_restarts"].add(p["name"])
        return restart_sidecar(cur)
    if kind == "interval":
        return act_ann(F + H, "papers-v2c/scrape-interval", ev[3])
    if kind == "pause":
        return pause(PAUSE_S)
    if kind == "scale_up":
        return act_scale_up(trial)
    if kind == "scale_down":
        victim = H[0]["name"] if ev[2] == "H0" else STATE["new_pods"][-1]
        return act_scale_down(victim)
    raise Abort(f"unknown action {ev}")


def revert_all(reason):
    """Revert every active manipulation (best effort, each step independently); log what remains."""
    log("revert_all", reason=reason, active=[list(k) for k in STATE["active"]])
    for (kind, name), p in list(STATE["active"].items()):
        try:
            if kind == "netem":
                act_fault_off([p])
            elif kind.startswith("ipt"):
                act_ipt_off([p], int(kind[3:]))
            elif kind.startswith("ann:"):
                act_ann([p], kind[4:], None)
            elif kind == "oracle":
                oracle_set("normal")
            elif kind == "pause":
                http_json(f"{PAUSER}/pause?until=0")
                STATE["active"].pop((kind, name), None)
            elif kind == "scale":
                STATE["active"].pop((kind, name), None)
        except Exception as e:
            log("revert_error", kind=kind, name=name, err=repr(e)[:300])
    restore_replicas()
    return dict(STATE["active"])


def restore_replicas():
    try:
        pods = target_pods()
        live = [p for p in pods if not p["deleting"]]
        for p in live:
            if "controller.kubernetes.io/pod-deletion-cost" in p["ann"]:
                patch_ann(p["name"], "controller.kubernetes.io/pod-deletion-cost", None)
        if len(live) != REPLICAS:
            scale(REPLICAS)
            wait_replicas(REPLICAS, timeout=300)
            log("replicas_restored", n=REPLICAS)
            return True
    except Exception as e:
        log("restore_replicas_error", err=repr(e)[:300])
    return False


def sample_eps():
    if DRY:
        return {}
    code, body = K.get(f"/apis/discovery.k8s.io/v1/namespaces/{NS}/endpointslices?labelSelector="
                       + urllib.parse.quote(f"kubernetes.io/service-name={A_['deploy']}"))
    eps = {}
    if code == 200:
        for s in body.get("items", []):
            for e in s.get("endpoints") or []:
                eps[(e.get("targetRef") or {}).get("name", "?")] = (e.get("conditions") or {}).get("ready")
    return eps


def wait_until(t_target, t0):
    """Sleep until t_target, sampling EndpointSlices every 60 s and checking guards."""
    while True:
        check_guard()
        if STATE["stop"]:
            raise Abort("SIGTERM")
        dt = t_target - now()
        if dt <= 0:
            return
        if not DRY and now() - STATE.get("last_eps", 0) >= 60:
            STATE["last_eps"] = now()
            with open(os.path.join(tdir(), "eps.jsonl"), "a") as f:
                f.write(json.dumps({"t": now(), "eps": sample_eps()}) + "\n")
        sleep(min(dt, 5))


def settle(t0, ignore=()):
    """Wait until no CORE page alert (public shapes, src, locked and v2c guards) is pending/firing, then keep waiting
    for the baselines while the overall budget lasts. A timeout is a liveness observation (censoring), never a
    reason to re-run: the alert states are in the collected data. Baseline alerts that were already active at t0
    (carry-over from an earlier trial, `ignore`) are not waited for: nothing of this trial can be measured on them."""
    t_end = now() + SETTLE_MAX
    res = {"core_cleared_after_s": None, "all_cleared_after_s": None, "still_active": None,
           "ignored_carry_over": sorted(ignore)}
    while now() < t_end:
        check_guard()
        al = active_alerts()
        core = [a for a in al if CORE_RX.match(a[0])]
        if not core and res["core_cleared_after_s"] is None:
            res["core_cleared_after_s"] = round(now() - t0)
        if not [a for a in al if a[0] not in ignore or CORE_RX.match(a[0])]:
            res["all_cleared_after_s"] = round(now() - t0)
            log("settled", **res)
            return res
        if not DRY and now() - STATE.get("last_eps", 0) >= 60:
            STATE["last_eps"] = now()
            with open(os.path.join(tdir(), "eps.jsonl"), "a") as f:
                f.write(json.dumps({"t": now(), "eps": sample_eps()}) + "\n")
        sleep(15)
    res["still_active"] = active_alerts()
    log("settle_timeout", **res)
    return res


def run_trial(trial):
    tid = trial["id"]
    STATE["tid"] = tid
    STATE["planned_restarts"] = set()
    STATE["new_pods"] = []
    cond = trial["cond"]
    pods, pre = preconditions(tid)
    pp = prom_pod()
    STATE["prom_ip"] = pp["ip"]
    STATE["prom_start"] = prom_start()
    STATE["allowed"] = {p["name"] for p in pods}
    F, H = resolve_pods(trial, pods)
    tl = TL[cond]
    tl_end = tl[-1][0]
    t0 = now()
    STATE["last_t0"], STATE["last_tid"] = t0, tid
    meta = {"id": tid, "cond": cond, "app": APP, "block": trial.get("block"), "pair": trial["pair"],
            "pods": pods, "faulty": [p["name"] for p in F], "others": [p["name"] for p in H],
            "nodes": {p["name"]: p["node"] for p in pods}, "prom_pod": pp, "prom_start": STATE["prom_start"],
            "t0": t0, "t0_utc": utc(t0), "pre": pre, "timeline": tl, "rerun_of": trial.get("rerun_of"),
            "instance": "SS" + INSTANCE if APP == "sock-shop" else "OB" + INSTANCE, "ns": NS, "inj_mode": INJ_MODE,
            "driver_version": "a3"}
    jdump(os.path.join(tdir(), "meta.json"), meta)
    log("trial_start", cond=cond, faulty=meta["faulty"], others=meta["others"], prom_ip=pp["ip"])
    actions, status = [], "ok"
    try:
        for ev in tl:
            wait_until(t0 + ev[0], t0)
            t_plan = t0 + ev[0]
            t_start = now()
            res = run_action(ev, trial, F, H, t0, tl_end)
            t_conf = now()
            STATE["last_action_t"] = t_conf
            # lateness of the manipulation itself: blocking actions (pause 90 s, sidecar restart until Ready, scale-up
            # until the new pod is Ready) report when they took effect, not when the driver returned
            t_eff = res.get("t_effective", t_conf) if isinstance(res, dict) else t_conf
            late = t_eff - t_plan
            actions.append({"ev": list(ev), "t_plan": t_plan, "t_start": t_start, "t_conf": t_conf,
                            "late_s": round(late, 1), "dur_s": round(t_conf - t_start, 1), "res": res})
            log("action", action=list(ev), late_s=round(late, 1), dur_s=round(t_conf - t_start, 1), ok=True)
            if late > ACTION_LATE_MAX:
                status = "late"
        settle_res = settle(t0, ignore={a[0] for a in pre.get("carry_over", [])})
        meta["settle"] = settle_res
        sleep(TAIL_S)
    except Abort as e:
        status = "aborted"
        log("trial_abort", err=str(e)[:500])
        meta["abort"] = str(e)[:2000]
        revert_all("abort: " + str(e)[:200])
    t_end = now()
    if cond in ("O1", "K") or STATE["new_pods"]:
        restore_replicas()
    meta.update(actions=actions, status=status, t_end=t_end, t_end_utc=utc(t_end),
                planned_restarts=sorted(STATE["planned_restarts"]))
    jdump(os.path.join(tdir(), "meta.json"), meta)
    collect(tid, t0 - 60, t_end - 5, meta)
    left = revert_all("end of trial") if STATE["active"] else {}
    if left:
        raise Stop(f"active manipulations remain after the trial: {list(left)}")
    after = target_pods()
    unexpected = {p["name"]: p["restarts"] for p in after if p["name"] in STATE["allowed"]
                  and p["name"] not in STATE["planned_restarts"]
                  and any(v > next((x["restarts"].get(k, 0) for x in pods if x["name"] == p["name"]), 0)
                          for k, v in p["restarts"].items())}
    if unexpected:
        log("unexpected_restart", pods=unexpected)
        meta["unexpected_restarts"] = unexpected
        jdump(os.path.join(tdir(), "meta.json"), meta)
    manifest(tid)
    STATE["tid"] = None
    return status


# ------------------------------------------------------------------ collection
def collect(tid, start, end, meta):
    if DRY:
        return
    d = tdir(tid)
    W = int(end - start) + 1
    raw = {
        "records": (f'{{__name__=~"{re.escape(P)}:.*"}}[{W}s]', False),
        "alerts": (f'ALERTS{{alertname=~"{P}_.*"}}[{W}s]', False),
        "alerts_for_state": (f'ALERTS_FOR_STATE{{alertname=~"{P}_.*"}}[{W}s]', False),
        "up": (f"up[{W}s]", False),
        "ready": (f'kube_pod_status_ready{{namespace="{NS}"}}[{W}s]', False),
        "dest_buckets": (f'istio_request_duration_milliseconds_bucket{{destination_workload="{WL}",reporter="destination"}}[{W}s]', True),
        "src_buckets": (f'istio_request_duration_milliseconds_bucket{{destination_workload="{WL}",reporter="source"}}[{W}s]', True),
        "requests": (f'istio_requests_total{{destination_workload="{WL}"}}[{W}s]', True),
        "rule_group": (f'{{__name__=~"prometheus_rule_group_.*",rule_group=~".*{A_["group"]}"}}[{W}s]', False),
    }
    out = {}
    for k, (q, gz) in raw.items():
        r = prom(q, t=f"{end:.3f}", timeout=180)
        jdump(os.path.join(d, f"prom_{k}.json" + (".gz" if gz else "")), r, gz=gz)
        out[k] = r.get("status")
    shared = {
        "dstar_p99": (f'histogram_quantile(0.99, sum by (le) (rate(istio_request_duration_milliseconds_bucket{{'
                      f'destination_workload="{WL}",destination_workload_namespace="{NS}",reporter="destination"}}[2m])))'),
        "dstar_rate_by_pod": (f'sum by (pod) (rate(istio_requests_total{{reporter="destination",destination_workload="{WL}",'
                              f'namespace="{NS}"}}[1m]))'),
        "dstar_p99_by_pod": (f'histogram_quantile(0.99, sum by (pod, le) (rate(istio_request_duration_milliseconds_bucket{{'
                             f'reporter="destination",destination_workload="{WL}",namespace="{NS}"}}[1m])))'),
        "shared_up_targets": f'up{{namespace="{NS}",pod=~"{A_["pod_re"]}"}}',
        "node_mem": "1 - node_memory_MemAvailable_bytes / node_memory_MemTotal_bytes",
        "src_p99_shared": (f'histogram_quantile(0.99, sum by (le) (rate(istio_request_duration_milliseconds_bucket{{'
                           f'destination_workload="{WL}",destination_workload_namespace="{NS}",reporter="source"}}[2m])))'),
    }
    for k, q in shared.items():
        jdump(os.path.join(d, f"shared_{k}.json"), prom_range(q, start, end, 15, base=SHARED))
    c, txt = http_text(f"{REC}/since?t={start:.3f}")
    with open(os.path.join(d, "notifications.jsonl"), "w") as f:
        f.write(txt if c == 200 else "")
    c, body = http_json(ORACLE + "/mode")
    jdump(os.path.join(d, "oracle.json"), body)
    c, body = http_json(f"{PAUSER}/state")
    jdump(os.path.join(d, "pauser.json"), body)
    lines = []
    for fn in sorted(glob.glob(os.path.join(RES, "prober", "probe_*.jsonl"))):
        hour = os.path.basename(fn)[6:16]
        try:
            ht = datetime.datetime.strptime(hour, "%Y%m%d%H").replace(tzinfo=datetime.timezone.utc).timestamp()
        except ValueError:
            continue
        if ht + 3600 < start or ht > end:
            continue
        with open(fn, encoding="utf-8", errors="replace") as f:
            for ln in f:
                try:
                    if start <= json.loads(ln)["ts"] <= end:
                        lines.append(ln)
                except Exception:
                    pass
    with open(os.path.join(d, "prober.jsonl"), "w") as f:
        f.writelines(lines)
    log("collected", window=[utc(start), utc(end)], prom=out, probes=len(lines))


def manifest(tid):
    d = tdir(tid)
    m = {}
    for fn in sorted(os.listdir(d)):
        if fn == "MANIFEST.json":
            continue
        with open(os.path.join(d, fn), "rb") as f:
            b = f.read()
        m[fn] = {"bytes": len(b), "sha256": hashlib.sha256(b).hexdigest()}
    jdump(os.path.join(d, "MANIFEST.json"), m)


# ------------------------------------------------------------------ run
def run_info():
    info = {"app": APP, "utc": utc(now()), "driver_sha256": hashlib.sha256(open(__file__, "rb").read()).hexdigest(),
            "inj_sha256": hashlib.sha256(INJ_SRC.encode()).hexdigest(),
            "plan_sha256": hashlib.sha256(open(PLAN_PATH, "rb").read()).hexdigest()}
    if not DRY:
        for k, path in (("buildinfo", "/api/v1/status/buildinfo"), ("runtimeinfo", "/api/v1/status/runtimeinfo"),
                        ("flags", "/api/v1/status/flags")):
            info[k] = http_json(PROM + path)[1]
        info["istio_build"] = prom("istio_build", base=SHARED)
        info["ksm_build"] = prom("kube_state_metrics_build_info", base=SHARED)
        info["shared_prom_build"] = http_json(SHARED + "/api/v1/status/buildinfo")[1]
        code, body = K.pods(NS)
        info["app_pods"] = [{"name": p["metadata"]["name"], "node": p["spec"].get("nodeName"),
                             "images": [(c.get("image"), c.get("imageID")) for c in
                                        (p["status"].get("containerStatuses") or [])
                                        + (p["status"].get("initContainerStatuses") or [])]}
                            for p in body.get("items", [])] if code == 200 else code
        code, body = K.pods(MON_NS)
        info["ps_v2c_pods"] = [{"name": p["metadata"]["name"], "node": p["spec"].get("nodeName"),
                                "images": [(c.get("image"), c.get("imageID")) for c in
                                           (p["status"].get("containerStatuses") or [])
                                           + (p["status"].get("initContainerStatuses") or [])]}
                               for p in body.get("items", [])] if code == 200 else code
        try:
            v = info["buildinfo"]["data"]["version"]
        except Exception:
            v = None
        if v != EXPECTED_PROM_VERSION:
            raise Stop(f"S10 Prometheus version {v} != {EXPECTED_PROM_VERSION}")
    return info


def load_progress():
    p = os.path.join(RES, "progress.json")
    if os.path.exists(p):
        return json.load(open(p))
    return {"done": {}, "reruns": [], "runs": []}


def save_progress(pr):
    tmp = os.path.join(RES, "progress.json.tmp")
    jdump(tmp, pr)
    os.replace(tmp, os.path.join(RES, "progress.json"))


def on_signal(sig, frm):
    STATE["stop"] = True
    log("signal", sig=sig)


def run():
    global GT
    os.makedirs(os.path.join(RES, "trials"), exist_ok=True)
    plan = json.load(open(PLAN_PATH))
    assert plan["app"] == APP, (plan["app"], APP)
    assign = None
    if ASSIGN_PATH:
        assign = json.load(open(ASSIGN_PATH))
        mine = assign["instances"][INSTANCE]
        full = plan["trials"]
        plan = {**plan, "trials": [t for t in full if t["id"] in set(mine)]}
        # A7: re-runs of another instance's trials assigned to this instance run after its plan trials
        for x in mine:
            if x.endswith("-r") and x[:-2] in {t["id"] for t in full}:
                orig = next(t for t in full if t["id"] == x[:-2])
                plan["trials"].append({**orig, "id": x, "rerun_of": x[:-2], "imported": True})
    pr = load_progress()
    STATE["pr"] = pr
    if SMOKE_GATE and not DRY:
        t_w = now() + 1800
        while now() < t_w:
            code, body = http_json(PROM + "/api/v1/status/buildinfo")
            if code == 200:
                break
            log("waiting_for_monitor", code=code)
            sleep(20)
    info = run_info()
    info.update(instance=INSTANCE, ns=NS, mon=A_["mon"], inj_mode=INJ_MODE, assign=assign,
                max_reruns=A_["max_reruns"], driver_version="a3")
    pr["runs"].append({"start": now(), "info_utc": info["utc"], "driver_sha256": info["driver_sha256"],
                       "instance": INSTANCE})
    jdump(os.path.join(RES, f"run_info_{int(now())}.json"), info)
    save_progress(pr)
    if SMOKE_GATE and not DRY:
        sp = os.path.join(RES, "smoke_pass.json")
        if not os.path.exists(sp):
            log("smoke_gate", state="waiting for 4 Ready targets and 10 min of monitor evaluations")
            t_w = now() + 1800
            while now() < t_w:
                try:
                    nrdy = len(ready_targets())
                except Abort:
                    nrdy = -1
                ticks = scalar(prom(f"count_over_time({P}:eval_tick[10m])")) or 0
                if nrdy == REPLICAS and len(target_pods()) == REPLICAS and ticks >= 18:
                    break
                sleep(20)
            log("smoke_gate", state="running smoke before counted trials")
            rc = smoke(gate=True)
            if rc != 0 or not os.path.exists(sp):
                log("STOP", reason="smoke gate failed")
                pr.setdefault("stops", []).append({"t": now(), "reason": "smoke gate failed"})
                save_progress(pr)
                return 2
    if not DRY:
        GT = GuardThread()
        GT.start()
        signal.signal(signal.SIGTERM, on_signal)
        signal.signal(signal.SIGHUP, on_signal)
    # an interrupted trial (status "running") is re-run once at the end
    for tid, st in list(pr["done"].items()):
        if st.get("status") == "running":
            st["status"] = "interrupted"
            if not any(r["rerun_of"] == tid for r in pr["reruns"]):
                orig = next(t for t in json.load(open(PLAN_PATH))["trials"] if t["id"] == tid.split("-r")[0])
                pr["reruns"].append({**orig, "id": tid + "-r", "rerun_of": tid})
    save_progress(pr)
    # resume warm-up (A3): the locked driver skipped the post-O1/K warm-up for the first trial after a restart
    ends = [(v.get("end", 0), k) for k, v in pr["done"].items() if v.get("status") in ("ok", "late", "aborted")]
    if ends and not DRY:
        t_last, k_last = max(ends)
        c_last = next((t["cond"] for t in json.load(open(PLAN_PATH))["trials"] + pr["reruns"]
                       if t["id"] == k_last), None)
        STATE["last_action_t"] = t_last
        if c_last in ("O1", "K") and now() - t_last < WARMUP_AFTER_NEW_POD:
            log("resume_warmup", after=k_last, seconds=round(WARMUP_AFTER_NEW_POD - (now() - t_last)))
            sleep(WARMUP_AFTER_NEW_POD - (now() - t_last))
    first = True
    try:
        if not DRY:
            pods = target_pods()
            STATE["allowed"] = {p["name"] for p in pods}
            if strict_clean(pods, fix=True) is not True:
                raise Stop("S2 residue on target pods at run start could not be cleaned")
            # residue of an interrupted earlier run (Job restart): study annotations, oracle mode, pause, replicas
            for p in pods:
                for k in ANN_OK:
                    if k in p["ann"]:
                        patch_ann(p["name"], k, None)
                        log("startup_clean_annotation", pod=p["name"], key=k)
            if oracle_mode() != "normal":
                oracle_set("normal")
                log("startup_clean_oracle")
            http_json(f"{PAUSER}/pause?until=0")
            revert_all("run start")
        queue = plan["trials"] + pr["reruns"]
        i = 0
        while i < len(queue):
            t = queue[i]
            i += 1
            if t["id"] in pr["done"] and pr["done"][t["id"]].get("status") not in ("running",):
                continue
            if STATE["stop"]:
                raise Stop("SIGTERM")
            if not first and t.get("after_new_pod_warmup"):
                sleep(WARMUP_AFTER_NEW_POD)
            first = False
            pr["done"][t["id"]] = {"status": "running", "start": now()}
            save_progress(pr)
            status = run_trial(t)
            pr["done"][t["id"]] = {"status": status, "end": now()}
            if status in ("aborted", "late"):
                STATE["aborts_in_row"] = STATE["aborts_in_row"] + 1 if status == "aborted" else 0
                n_rr = len(pr["reruns"])
                if n_rr >= A_["max_reruns"]:
                    save_progress(pr)
                    raise Stop(f"S7 re-runs exhausted ({n_rr})")
                if not t.get("rerun_of"):
                    rr = {**t, "id": t["id"] + "-r", "rerun_of": t["id"]}
                    pr["reruns"].append(rr)
                    queue.append(rr)
                if STATE["aborts_in_row"] >= 2:
                    save_progress(pr)
                    raise Stop("S4 two consecutive aborted trials")
            else:
                STATE["aborts_in_row"] = 0
            save_progress(pr)
            if t["cond"] in ("O1", "K"):
                queue_insert_warmup = True
                if i < len(queue):
                    queue[i] = {**queue[i], "after_new_pod_warmup": queue_insert_warmup}
        log("plan_complete", trials=len(pr["done"]))
        return 0
    except Stop as e:
        log("STOP", reason=str(e)[:1000])
        pr.setdefault("stops", []).append({"t": now(), "reason": str(e)[:1000]})
        save_progress(pr)
        return 2
    finally:
        STATE["stop"] = True
        if STATE["active"]:
            revert_all("run exit")
        STATE["tid"] = None


def clean():
    pods = target_pods()
    STATE["allowed"] = {p["name"] for p in pods}
    res = strict_clean(pods, fix=True)
    for p in pods:
        for k in ANN_OK:
            if k in p["ann"]:
                patch_ann(p["name"], k, None)
    if oracle_mode() != "normal":
        oracle_set("normal")
    http_json(f"{PAUSER}/pause?until=0")
    restore_replicas()
    pods2 = target_pods()
    left_ann = {p["name"]: p["ann"] for p in pods2 if any(k in ANN_OK for k in p["ann"])}
    res2 = strict_clean(pods2)
    ok = res2 is True and not left_ann and oracle_mode() == "normal" and len(pods2) == REPLICAS
    print(json.dumps({"clean": ok, "netns": res2, "annotations": left_ann, "oracle": oracle_mode(),
                      "replicas": len(pods2)}, default=str))
    return 0 if ok else 1


# ------------------------------------------------------------------ dry run (virtual clock, mock cluster)
class Mock:
    def __init__(self):
        self.n = REPLICAS
        self.victim = None
        self.fresh = 0
        self.names = [f"{A_['wl']}-abc123def-{x}" for x in ("aaaaa", "bbbbb", "ccccc", "ddddd", "eeeee", "fffff")]

    def pods(self):
        return [{"name": n, "node": f"node{i}", "ip": f"10.1.0.{i}", "phase": "Running", "deleting": False,
                 "created": "x", "ready": "True", "ann": {}, "restarts": {"istio-proxy": 0}}
                for i, n in enumerate(self.names[:self.n])]

    def scale(self, n):
        if n < self.n and self.victim in self.names[:self.n]:
            self.names.remove(self.victim)
            self.fresh += 1
            self.names.append(f"{A_['wl']}-abc123def-z{self.fresh:04d}")
        self.n = n
        self.victim = None
        return True, 200

    def patch_ann(self, pod, k, v):
        if k == "controller.kubernetes.io/pod-deletion-cost" and v:
            self.victim = pod
        return True, 200

    def registry(self):
        return {f"node{i}": f"node-debugger-node{i}-x" for i in range(6)}

    def inj(self, op, pod, *args):
        rb = {"RB_QDISC": "qdisc noqueue 0: root", "RB_FILTERS": "0", "RB_IPT": "-P INPUT ACCEPT;",
              "RB_TOKENS": "", "RB_SLEEPERS": "", "RB_FAILMARKS": ""}
        if op == "netem_on":
            rb.update(RB_QDISC=f"qdisc prio 1: root;qdisc netem 30: parent 1:3 delay {DELAY_MS}ms",
                      RB_FILTERS="3", RB_SLEEPERS=f"paperS-sleeper-netem-{pod} {args[0]}")
        if op == "ipt_on":
            src = f"-s {args[3]}/32 " if len(args) > 3 else ""
            rb.update(RB_IPT=f"-A INPUT {src}-i eth0 -p tcp --dport {args[0]} -m comment --comment paperS-{args[1]} -j DROP",
                      RB_SLEEPERS=f"paperS-sleeper-ipt{args[0]}-{pod} {args[1]}")
        print(f"   [dry] inj {op} {pod} {' '.join(map(str, args))}")
        return {"ok": True, "rc": 0, "rb": rb, "err": ""}

    def prom(self, q):
        return {"status": "success", "data": {"resultType": "vector", "result": []}}


MOCK = Mock() if DRY else None


def dryrun():
    plan = json.load(open(PLAN_PATH))
    t_start = now()
    for t in plan["trials"]:
        STATE["tid"] = t["id"]
        print(f"== {t['id']} {t['cond']} pair={t['pair']} t={utc(now())}")
        st = run_trial(t)
        print(f"   status={st} duration={(now() - t_start) / 3600:.2f} h cumulative")
    print(f"TOTAL virtual duration {(now() - t_start) / 3600:.2f} h for {len(plan['trials'])} trials")


def smoke(gate=False):
    """Mechanism checks (NOT confirmatory): each manipulation on/off once with read-back. With gate=True (A4 smoke gate
    of a new instance) the effects are also checked, a 15021 readiness block is added, a health check follows, and
    smoke_pass.json is written only if every check passes."""
    pods = ready_targets()
    STATE["allowed"] = {p["name"] for p in pods}
    STATE["tid"] = "SMOKE-" + str(int(now()))
    pp = prom_pod()
    STATE["prom_ip"] = pp["ip"]
    p = pods[0]
    res = {"instance": INSTANCE, "ns": NS, "inj_mode": INJ_MODE, "pods": pods}
    try:
        res["netem_on"] = act_fault_on([p], 300)
        res["netem_off"] = act_fault_off([p])
        res["ipt_on_src"] = act_ipt_on([p], 15020, 300, pp["ip"])
        time.sleep(20)
        res["up_during_block"] = vec(prom(f'up{{job="istio-pods-by-annotation",pod="{p["name"]}"}}'), "pod")
        res["shared_up_during_block"] = vec(prom(f'up{{pod="{p["name"]}"}}', base=SHARED), "job")
        res["ipt_off"] = act_ipt_off([p], 15020)
        res["ann_on"] = act_ann([p], "papers-v2c/discovery", "removed")
        time.sleep(20)
        res["up_after_ann"] = vec(prom(f'up{{job="istio-pods-by-annotation",pod="{p["name"]}"}}'), "pod")
        res["ann_off"] = act_ann([p], "papers-v2c/discovery", None)
        res["interval_on"] = act_ann([p], "papers-v2c/scrape-interval", J_INTERVAL)
        time.sleep(40)
        res["interval_samples_30s"] = scalar(prom(f'count_over_time(up{{job="istio-pods-by-annotation",pod="{p["name"]}"}}[35s])'))
        res["interval_off"] = act_ann([p], "papers-v2c/scrape-interval", None)
        res["oracle_outage"] = oracle_set("outage")
        res["oracle_normal"] = oracle_set("normal")
        if gate:
            res["ipt_on_ready"] = act_ipt_on([p], 15021, 300)
            t_end = time.time() + 180
            while time.time() < t_end:
                cur = {x["name"]: x for x in target_pods()}.get(p["name"])
                if cur and cur["ready"] != "True":
                    break
                time.sleep(3)
            res["ready_during_15021"] = cur["ready"] if cur else None
            res["ipt_off_ready"] = act_ipt_off([p], 15021)
            t_end = time.time() + 120
            while time.time() < t_end:
                cur = {x["name"]: x for x in target_pods()}.get(p["name"])
                if cur and cur["ready"] == "True":
                    break
                time.sleep(3)
            res["ready_after_15021"] = cur["ready"] if cur else None
        res["clean"] = strict_clean(pods)
    except Exception as e:
        res["error"] = repr(e)
        revert_all("smoke error")
    if gate and "error" not in res:
        try:
            q_src = res["ipt_on_src"][p["name"]]["rb"].get("RB_IPT", "")
            chk = {
                "netem_readback": res["netem_on"][p["name"]]["ok"],
                "src_drop_readback": f"-s {pp['ip']}/32" in q_src and "--dport 15020" in q_src and "-j DROP" in q_src,
                "own_up_0_under_drop": res["up_during_block"].get(p["name"]) == 0.0,
                "shared_up_1_under_drop": res["shared_up_during_block"].get("istio-pods-by-annotation") == 1.0,
                "discovery_removed": not res["up_after_ann"],
                "interval_7s": res["interval_samples_30s"] in (4.0, 5.0, 6.0),
                "notready_under_15021": res.get("ready_during_15021") == "False",
                "ready_after_15021": res.get("ready_after_15021") == "True",
                "clean": res["clean"] is True,
            }
            res["checks"] = chk
            if all(chk.values()):
                pods_h, pre = preconditions("SMOKE-HEALTH")
                res["health_pre"] = pre
                res["eval_ticks_10m"] = scalar(prom(f"count_over_time({P}:eval_tick[10m])"))
                rate = vec(prom(f'sum by (pod) (rate(istio_requests_total{{reporter="destination",'
                                f'destination_workload="{WL}",namespace="{NS}"}}[2m]))', base=SHARED), "pod")
                res["shared_rate_by_pod"] = rate
                chk["health_10m"] = (res["eval_ticks_10m"] or 0) >= 18
                chk["complete_world_rate_4_pods"] = sum(1 for v in rate.values() if v > 0) >= REPLICAS
        except Exception as e:
            res["error"] = "gate: " + repr(e)
    passed = gate and "error" not in res and all(res.get("checks", {"x": False}).values())
    res["passed"] = passed
    print(json.dumps(res, indent=1, default=str))
    jdump(os.path.join(tdir(), "smoke.json"), res)
    if passed:
        jdump(os.path.join(RES, "smoke_pass.json"), {"utc": utc(now()), "smoke_dir": tdir(), "checks": res["checks"]})
    STATE["tid"] = None
    if gate:
        return 0 if passed else 1
    return 0 if "error" not in res else 1


if __name__ == "__main__":
    if MODE == "run":
        sys.exit(run())
    if MODE == "clean":
        sys.exit(clean())
    if MODE == "dryrun":
        dryrun()
        sys.exit(0)
    if MODE == "smoke":
        sys.exit(smoke())
    print(__doc__)
    sys.exit(4)
