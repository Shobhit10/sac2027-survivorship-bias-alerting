#!/usr/bin/env python3
"""C6 otel-stack in-cluster driver (Paper S). Runs the locked plan in namespace ps-otel only.

  python3 driver_otel.py run        # run / resume the plan (progress.json on the results volume)
  python3 driver_otel.py clean      # revert every injection on every replica, verify, reap

Reduced form of testbed/main/driver_main.py (protocol v1.1), adapted to the push pipeline (PROTOCOL.md).
Every kubectl call is scope-checked (check_scope): namespace ps-otel only; verbs get/logs, exec into the pod-local
injector container `paper-inj` with an allowed op, label pod (paper-s-telemetry only). HTTP is read-only: the ps-otel
Prometheus and, for guards only, the cluster monitoring Prometheus.
"""
import datetime
import hashlib
import json
import os
import re
import signal
import subprocess
import sys
import time
import traceback
import urllib.parse
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import analyze_otel  # noqa: E402

NS = "ps-otel"
KUBECTL = os.environ.get("KUBECTL", "/tools/kubectl")
PROM = os.environ.get("PROM_URL", "http://prometheus:9090")
MON = os.environ.get("MON_PROM_URL", "http://prometheus-kube-prometheus-prometheus.monitoring.svc:9090")
RES = os.environ.get("RESULTS", "/results")
PLAN = os.environ.get("PLAN", "/cfg/plan.json")
INJ = os.environ.get("INJ", "/cfg/inj_otel.sh")
THRESH = float(os.environ.get("THRESH_S", "0.15"))
N_RULES = int(os.environ.get("N_RULES", "20"))
PROM_VERSION = os.environ.get("PROM_VERSION", "3.13.2")
MY_NODES = set(os.environ.get("OWN_NODES", "node-08").split())
POD_RE = re.compile(r"^shipping-[0-9a-z]+-[0-9a-z]{5}$")
LABEL = "paper-s-telemetry"
OPS = {"state", "netem_on", "netem_off", "ipt_on", "ipt_off", "reap"}
KINDS = {"otlp", "ready"}
TL_SCALE = float(os.environ.get("TL_SCALE", "1.0"))   # 1.0 for the locked run; <1 only for smoke tests
TL = {k: v * TL_SCALE for k, v in {"fault_on": 5, "block_on": 12, "block_off": 24, "fault_off": 26, "end": 28}.items()}
WD = {"netem": 31 * 60, "otlp": 22 * 60, "ready": 24 * 60}                       # watchdog seconds
SETTLE_MAX, TAIL, LATE = 480, 75, 60
MAX_RERUNS = 4
SRV = ('http_server_request_duration_seconds_count{job="ps-otel/shipping",http_route="/get-quote",'
       'server_address="shipping"}')
# (planned event, mechanism, on/off); D's readiness block is reverted right after fault-off (as in the main study)
ACTIONS = {
    "A_a": [("fault_on", "netem", 1), ("block_on", "otlp", 1), ("block_off", "otlp", 0), ("fault_off", "netem", 0)],
    "A_b": [("fault_on", "netem", 1), ("block_on", "label", 1), ("block_off", "label", 0), ("fault_off", "netem", 0)],
    "B": [("fault_on", "netem", 1), ("fault_off", "netem", 0)],
    "C": [("block_on", "otlp", 1), ("block_off", "otlp", 0)],
    "D": [("fault_on", "netem", 1), ("block_on", "ready", 1), ("fault_off", "netem", 0), ("fault_off", "ready", 0)],
}


class Stop(Exception):
    pass


def now():
    return time.time()


def utc(t=None):
    return datetime.datetime.fromtimestamp(t if t is not None else now(), datetime.timezone.utc).strftime(
        "%Y-%m-%dT%H:%M:%S.%fZ")


LOGF = None


def log(msg):
    line = f"{utc()} {msg}"
    print(line, flush=True)
    if LOGF:
        LOGF.write(line + "\n")
        LOGF.flush()


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        h.update(f.read())
    return h.hexdigest()


# ---------------------------------------------------------------- scope-checked kubectl
REPLICAS = set()


def check_scope(args):
    a = list(args)
    if "-n" not in a or a[a.index("-n") + 1] != NS:
        raise Stop(f"S8 scope: namespace missing/other: {a}")
    verb = a[0]
    if verb in ("get", "logs"):
        return
    if verb == "exec":
        pod = a[a.index("-n") + 2]
        if pod not in REPLICAS or a[a.index("-c") + 1] != "paper-inj":
            raise Stop(f"S8 scope: exec target {a}")
        tail = a[a.index("--") + 1:]
        if tail[:3] != ["sh", "-s", "--"] or tail[3] not in OPS or tail[4] != pod:
            raise Stop(f"S8 scope: exec op {a}")
        if tail[3] in ("ipt_on", "ipt_off") and tail[5] not in KINDS:
            raise Stop(f"S8 scope: ipt kind {a}")
        return
    if verb == "label":
        if a[1] != "pod" or a[2] not in REPLICAS or a[5] not in (f"{LABEL}=drop", f"{LABEL}-"):
            raise Stop(f"S8 scope: label {a}")
        return
    raise Stop(f"S8 scope: verb {verb}")


def kubectl(args, stdin=None, timeout=90, check=True):
    check_scope(args)
    p = subprocess.run([KUBECTL] + list(args), input=stdin, capture_output=True, text=True, timeout=timeout)
    if check and p.returncode != 0:
        raise RuntimeError(f"kubectl {' '.join(args[:6])} rc={p.returncode}: {p.stderr.strip()[:500]}")
    return p


def kget_json(args, tries=3):
    for i in range(tries):
        try:
            return json.loads(kubectl(list(args) + ["-o", "json"]).stdout)
        except Stop:
            raise
        except Exception as ex:  # noqa: BLE001
            if i == tries - 1:
                raise
            log(f"WARN kget retry {args}: {ex}")
            time.sleep(3)


def inj(pod, op, *args):
    p = kubectl(["exec", "-i", "-n", NS, pod, "-c", "paper-inj", "--", "sh", "-s", "--", op, pod]
                + [str(x) for x in args], stdin=open(INJ).read(), timeout=120, check=False)
    return p.returncode, p.stdout + p.stderr


def rb_vals(out):
    v = {}
    for line in out.splitlines():
        if line.startswith("RB_"):
            k, _, rest = line.partition(":")
            v[k] = rest.strip()
    return v


def strict_clean(out):
    v = rb_vals(out)
    q = v.get("RB_QDISC", "")
    ok = (q.startswith("qdisc noqueue 0: root") and "netem" not in q and "prio" not in q
          and v.get("RB_FILTERS") == "0" and v.get("RB_IPT") == "" and v.get("RB_TOKENS") == ""
          and v.get("RB_SLEEPERS") == "" and v.get("RB_FAILMARKS") == "")
    return ok, v


# ---------------------------------------------------------------- Prometheus (read-only)
def http_json(base, path, params, timeout=60):
    url = base + path + ("?" + urllib.parse.urlencode(params, doseq=True) if params else "")
    with urllib.request.urlopen(url, timeout=timeout) as r:
        d = json.load(r)
    if d.get("status") != "success":
        raise RuntimeError(f"prom error {d}")
    return d["data"]


def pq(expr, t=None, base=PROM):
    p = {"query": expr}
    if t is not None:
        p["time"] = t
    return http_json(base, "/api/v1/query", p, timeout=120)["result"]


def pscalar(expr, default=None, base=PROM):
    try:
        r = pq(expr, base=base)
        if r and not isinstance(r[0], dict):      # scalar result: [timestamp, "value"]
            return float(r[1])
        return float(r[0]["value"][1]) if r else default
    except Exception as ex:  # noqa: BLE001
        log(f"WARN query failed {expr[:80]}: {ex}")
        return default


def prom_start():
    try:
        return http_json(PROM, "/api/v1/status/runtimeinfo", None)["startTime"]
    except Exception as ex:  # noqa: BLE001
        log(f"WARN runtimeinfo {ex}")
        return None


# ---------------------------------------------------------------- cluster state (read-only)
def replicas():
    d = kget_json(["get", "pods", "-n", NS, "-l", "app=shipping"])
    out = []
    for p in d["items"]:
        n = p["metadata"]["name"]
        if not POD_RE.match(n) or p["metadata"].get("deletionTimestamp"):
            continue
        ready = any(c["type"] == "Ready" and c["status"] == "True" for c in p["status"].get("conditions", []))
        inj_ok = any(e["name"] == "paper-inj" and "running" in e.get("state", {})
                     for e in p["status"].get("ephemeralContainerStatuses", []))
        restarts = sum(c.get("restartCount", 0) for c in p["status"].get("containerStatuses", []))
        out.append({"name": n, "node": p["spec"].get("nodeName"), "ready": ready, "inj": inj_ok,
                    "phase": p["status"].get("phase"), "restarts": restarts,
                    "label": p["metadata"].get("labels", {}).get(LABEL), "uid": p["metadata"]["uid"]})
    return sorted(out, key=lambda x: x["name"])


def eps_sample():
    d = kget_json(["get", "endpointslices", "-n", NS, "-l", "kubernetes.io/service-name=shipping"])
    out = {}
    for s in d["items"]:
        for e in s.get("endpoints") or []:
            n = (e.get("targetRef") or {}).get("name")
            if n:
                c = e.get("conditions", {})
                out[n] = {"ready": c.get("ready"), "serving": c.get("serving"), "terminating": c.get("terminating")}
    return out


def ns_placement():
    """node of every non-terminating ps-otel pod (record + precondition P6)."""
    d = kget_json(["get", "pods", "-n", NS])
    return {p["metadata"]["name"]: p["spec"].get("nodeName") for p in d["items"]
            if not p["metadata"].get("deletionTimestamp") and p["status"].get("phase") in ("Pending", "Running")}


def ns_restarts():
    d = kget_json(["get", "pods", "-n", NS])
    return {p["metadata"]["name"]: sum(c.get("restartCount", 0) for c in p["status"].get("containerStatuses", []))
            for p in d["items"] if p["status"].get("phase") == "Running"}


def guards():
    g = {"t": now(), "node_mem": {}}
    try:
        r = pq('max by (nodename) ((1 - node_memory_MemAvailable_bytes / node_memory_MemTotal_bytes) '
               '* on(instance) group_left(nodename) node_uname_info)', base=MON)
        g["node_mem"] = {s["metric"].get("nodename"): round(float(s["value"][1]), 4) for s in r}
    except Exception as ex:  # noqa: BLE001
        g["node_mem_err"] = str(ex)[:200]
    try:
        r = pq('kube_node_status_condition{condition="Ready",status="true"} == 0', base=MON)
        g["nodes_not_ready"] = [s["metric"].get("node") for s in r]
    except Exception as ex:  # noqa: BLE001
        g["nodes_not_ready_err"] = str(ex)[:200]
    try:
        r = pq('kube_pod_info{namespace="sock-shop",pod=~"catalogue-[0-9a-z]+-[0-9a-z]{5}"} '
               'or kube_pod_info{namespace="boutique",pod=~"productcatalogservice-.*"}', base=MON)
        g["reserved_nodes"] = sorted({s["metric"].get("node") for s in r if s["metric"].get("node")})
    except Exception as ex:  # noqa: BLE001
        g["reserved_nodes_err"] = str(ex)[:200]
    g["eval_tick_age"] = pscalar("time() - timestamp(paperSO:eval_tick)")
    g["prom_start"] = prom_start()
    return g


def revert_all(reps, ev=None):
    """Idempotent: remove every mechanism from every replica, then verify strict-clean and reap."""
    ok_all = True
    for r in reps:
        n = r["name"]
        if r.get("label"):
            kubectl(["label", "pod", n, "-n", NS, f"{LABEL}-"], check=False)
        if r.get("inj", True):
            outs = [inj(n, "netem_off"), inj(n, "ipt_off", "otlp"), inj(n, "ipt_off", "ready")]
            rc, out = inj(n, "state")
            ok, v = strict_clean(out)
            if ok:
                inj(n, "reap")
            ok_all &= ok
            if ev:
                ev("revert_all", pod=n, ok=ok, state=v, rcs=[o[0] for o in outs])
    for r in replicas():
        if r["label"]:
            ok_all = False
    return ok_all


# ---------------------------------------------------------------- trial
class Trial:
    def __init__(self, tr, rb_count):
        self.tr = tr
        self.id, self.cond, self.pair = tr["id"], tr["cond"], tr["pair"]
        self.dir = os.path.join(RES, self.id)
        os.makedirs(self.dir, exist_ok=True)
        self.evf = open(os.path.join(self.dir, "events.jsonl"), "a")
        self.active = []
        self.rb_count = rb_count
        self.meta = {"id": self.id, "cond": self.cond, "pair": self.pair, "thresh_s": THRESH, "confirmed": {},
                     "per_pod": {}, "planned": {}, "late_actions": [], "readback_failures": [],
                     "restarts_during": [], "status": "running", "warnings": []}
        self.mem_hi_count = 0

    def ev(self, kind, **kw):
        rec = {"ev": kind, "t": now(), "utc": utc(), **kw}
        self.evf.write(json.dumps(rec, default=str) + "\n")
        self.evf.flush()

    def save(self):
        json.dump(self.meta, open(os.path.join(self.dir, "meta.json"), "w"), indent=1, default=str)

    def preconditions(self):
        deadline = now() + 600
        reverted = False
        while True:
            why = []
            reps = replicas()
            REPLICAS.clear()
            REPLICAS.update(r["name"] for r in reps)
            if len(reps) != 4 or not all(r["ready"] and r["phase"] == "Running" for r in reps):
                why.append(f"P1 replicas {[(r['name'], r['ready']) for r in reps]}")
            if not all(r["inj"] for r in reps):
                why.append("P1 injector container not running on every replica")
            if any(r["node"] not in MY_NODES for r in reps):
                why.append("P1 replica on unexpected node")
            p2 = False
            for r in reps:
                if r["label"]:
                    why.append(f"P2 label {r['name']}={r['label']}")
                    p2 = True
                if r["inj"]:
                    rc, out = inj(r["name"], "state")
                    ok, v = strict_clean(out)
                    if not ok:
                        why.append(f"P2 residue {r['name']} {v}")
                        p2 = True
                        if v.get("RB_FAILMARKS"):
                            raise Stop(f"S3 failure marker on {r['name']}: {v.get('RB_FAILMARKS')}")
            if p2 and not reverted:
                log(f"P2 residue: one automatic revert ({why})")
                revert_all(reps, self.ev)
                reverted = True
                continue
            p = kubectl(["logs", "-n", NS, "paper-s-prober", "--tail=1"], check=False)
            try:
                last = json.loads(p.stdout.strip().splitlines()[-1])["ts"]
                if now() - last > 15:
                    why.append(f"P3 prober stale {now() - last:.0f}s")
            except Exception:  # noqa: BLE001
                why.append("P3 prober log unreadable")
            try:
                groups = http_json(PROM, "/api/v1/rules", None)["groups"]
                g = [x for x in groups if x["name"] == "paper-s-otel"]
                n_ok = sum(1 for r in g[0]["rules"] if r.get("health") == "ok") if g else 0
                if n_ok != N_RULES:
                    why.append(f"P4 rules healthy {n_ok}/{N_RULES}")
            except Exception as ex:  # noqa: BLE001
                why.append(f"P4 rules {ex}")
            if pscalar("paperSO:shipping_suff") != 1:
                why.append("P4 suff != 1")
            if pscalar("paperSO:shipping_expected_count") != 4:
                why.append("P4 expected != 4")
            p99 = pscalar("paperSO:shipping_p99_srv_s")
            if p99 is None or p99 >= THRESH:
                why.append(f"P4 p99 {p99}")
            try:
                act = pq('ALERTS{alertname=~"paperSO_.*"}')
            except Exception as ex:  # noqa: BLE001
                act = [{"metric": {"alertname": f"query error {ex}"}}]
            if act:
                why.append(f"P4 alerts active {sorted({a['metric']['alertname'] for a in act})}")
            g = guards()
            hi = max([v for n, v in g["node_mem"].items() if n in MY_NODES] or [0])
            if hi >= 0.90:
                why.append(f"P5 node memory {hi}")
            # P6 placement: every ps-otel pod on an own node; no sock-shop catalogue / boutique productcatalogservice
            # pod on an own node at trial start (else wait; S5 after 10 min -> operator moves the stack, then resumes)
            place = ns_placement()
            off = sorted(n for n, nd in place.items() if nd not in MY_NODES)
            if off:
                why.append(f"P6 ps-otel pods off own nodes {off}")
            if "reserved_nodes" not in g:
                why.append(f"P6 reserved-workload placement unknown ({g.get('reserved_nodes_err', '')[:80]})")
            elif set(g["reserved_nodes"]) & MY_NODES:
                why.append(f"P6 reserved workload on own node {sorted(set(g['reserved_nodes']) & MY_NODES)}")
            if not why:
                self.meta["placement_start"] = place
                self.meta["reserved_nodes_start"] = g.get("reserved_nodes")
                self.ev("preconditions_ok", replicas=reps, guards=g, placement=place)
                return reps, g
            if now() > deadline:
                raise Stop(f"S5 preconditions not met: {why}")
            log(f"waiting for preconditions: {why}")
            time.sleep(15)

    # ---------------- mechanisms
    def apply(self, pod, mech, nonce):
        if mech == "netem":
            rc, out = inj(pod, "netem_on", nonce, WD["netem"], 400)
            v = rb_vals(out)
            ok = rc == 0 and "delay 400ms" in v.get("RB_QDISC", "") and v.get("RB_FILTERS") == "2"
        elif mech in ("otlp", "ready"):
            rc, out = inj(pod, "ipt_on", mech, nonce, WD[mech])
            ok = rc == 0 and f"paperS-{nonce}" in rb_vals(out).get("RB_IPT", "")
        elif mech == "label":
            p = kubectl(["label", "pod", pod, "-n", NS, f"{LABEL}=drop", "--overwrite"], check=False)
            rc, out = p.returncode, p.stdout + p.stderr
            lab = kget_json(["get", "pod", "-n", NS, pod])["metadata"].get("labels", {}).get(LABEL)
            ok = lab == "drop"
            out += f" readback label={lab}"
        else:
            raise Stop(f"unknown mech {mech}")
        self.ev("apply", pod=pod, mech=mech, rc=rc, ok=ok, out=out[-1200:])
        if not ok:
            self.meta["readback_failures"].append(f"{mech}_on {pod}")
            self.save()
            raise Stop(f"Q4 read-back failure {mech}_on {pod}" + (" -> S4" if self.rb_count + 1 >= 2 else ""))
        self.active.append((pod, mech))

    def revert(self, pod, mech):
        for i in range(3):
            if mech == "netem":
                rc, out = inj(pod, "netem_off")
                q = rb_vals(out).get("RB_QDISC", "")
                ok = rc == 0 and "netem" not in q and "prio" not in q
            elif mech in ("otlp", "ready"):
                rc, out = inj(pod, "ipt_off", mech)
                port = "--dport 4318" if mech == "otlp" else "--dport 8080"
                ok = rc == 0 and port not in rb_vals(out).get("RB_IPT", "")
            else:
                p = kubectl(["label", "pod", pod, "-n", NS, f"{LABEL}-"], check=False)
                rc, out = p.returncode, p.stdout + p.stderr
                lab = kget_json(["get", "pod", "-n", NS, pod])["metadata"].get("labels", {}).get(LABEL)
                ok = lab is None
                out += f" readback label={lab}"
            self.ev("revert", pod=pod, mech=mech, rc=rc, ok=ok, attempt=i + 1, out=out[-1200:])
            if ok:
                if (pod, mech) in self.active:
                    self.active.remove((pod, mech))
                return
            time.sleep(5)
        self.meta["readback_failures"].append(f"{mech}_off {pod}")
        self.save()
        raise Stop(f"S3 cannot revert {mech} on {pod}")

    def revert_active(self):
        for pod, mech in list(reversed(self.active)):
            try:
                self.revert(pod, mech)
            except Exception as ex:  # noqa: BLE001
                log(f"ERROR revert_active {pod} {mech}: {ex}")

    # ---------------- guards during the trial
    def guard_step(self, start_restarts):
        g = guards()
        self.ev("guard", **g)
        hi = max([v for n, v in g["node_mem"].items() if n in MY_NODES] or [0])
        self.mem_hi_count = self.mem_hi_count + 1 if hi >= 0.90 else 0
        if self.mem_hi_count >= 2:
            raise Stop(f"S2 node memory {hi} on own node at 2 consecutive checks")
        if set(g.get("nodes_not_ready") or []) & MY_NODES:
            raise Stop(f"S1 own node NotReady {g.get('nodes_not_ready')}")
        overlap = set(g.get("reserved_nodes") or []) & MY_NODES
        if overlap:
            w = f"reserved workload now on own node {sorted(overlap)}"
            if w not in self.meta["warnings"]:
                self.meta["warnings"].append(w)
        if g["eval_tick_age"] is not None and g["eval_tick_age"] > 90:
            raise Stop(f"S6 rule group not evaluating (age {g['eval_tick_age']})")
        if g["prom_start"] and g["prom_start"] != self.meta.get("prom_start_begin"):
            self.meta["prom_start_end"] = g["prom_start"]
        try:
            cur = ns_restarts()
            for n, c in cur.items():
                if c > start_restarts.get(n, c) and n not in self.meta["restarts_during"]:
                    self.meta["restarts_during"].append(n)
        except Exception as ex:  # noqa: BLE001
            log(f"WARN restarts {ex}")

    # ---------------- run
    def run(self):
        reps, g0 = self.preconditions()
        names = [r["name"] for r in reps]
        i, j = self.pair
        targets = [names[i], names[j]]
        self.meta.update({"targets": targets, "nontargets": [n for n in names if n not in targets],
                          "nodes": {r["name"]: r["node"] for r in reps},
                          "uids": {r["name"]: r["uid"] for r in reps},
                          "prom_start_begin": g0["prom_start"], "prom_start_end": g0["prom_start"]})
        start_restarts = ns_restarts()
        t0 = now()
        self.meta["t0"] = t0
        self.meta["t0_utc"] = utc(t0)
        self.meta["planned"] = {k: t0 + v * 60 for k, v in TL.items()}
        self.save()
        nonce = f"{self.id.replace('-', '')}{int(t0)}"
        sched = [(self.meta["planned"][e], e, m, on) for e, m, on in ACTIONS[self.cond]]
        done = set()
        next_guard, next_eps = t0, 0.0
        log(f"{self.id} {self.cond} targets={targets} t0={utc(t0)}")
        end = self.meta["planned"]["end"]
        while now() < end:
            for k, (pt, e, m, on) in enumerate(sched):
                if k in done or now() < pt:
                    continue
                per = {}
                for pod in targets:
                    if on:
                        self.apply(pod, m, nonce)
                    else:
                        self.revert(pod, m)
                    per[pod] = now()
                key = e if not (self.cond == "D" and m == "ready" and not on) else "ready_off"
                self.meta["confirmed"][key] = max(per.values())
                self.meta["per_pod"][key] = per
                if self.meta["confirmed"][key] - pt > LATE:
                    self.meta["late_actions"].append(key)
                done.add(k)
                self.save()
                log(f"{self.id} {key} {m} {'on' if on else 'off'} confirmed {utc(self.meta['confirmed'][key])}")
            if now() >= next_guard:
                self.guard_step(start_restarts)
                next_guard += 60
            b_on = self.meta["confirmed"].get("block_on")
            b_end = self.meta["confirmed"].get("block_off") or end
            if b_on and now() >= next_eps and now() <= b_end + 30:
                try:
                    self.ev("eps_sample", eps=eps_sample())
                except Exception as ex:  # noqa: BLE001
                    log(f"WARN eps {ex}")
                next_eps = now() + 60
            time.sleep(1)
        # settle: no paperSO alert pending or firing, at most 8 min (guards stay active)
        s0 = now()
        self.meta["settle_timeout"] = False
        while True:
            try:
                act = pq('ALERTS{alertname=~"paperSO_.*"}')
            except Exception as ex:  # noqa: BLE001
                log(f"WARN settle query {ex}")
                act = [1]
            if not act:
                break
            if now() - s0 > SETTLE_MAX:
                self.meta["settle_timeout"] = True
                break
            if now() >= next_guard:
                self.guard_step(start_restarts)
                next_guard += 60
            time.sleep(15)
        self.meta["settle_end"] = now()
        time.sleep(TAIL)
        self.collect(t0 - 60, now() - 5)
        self.meta["status"] = "done"
        self.save()

    def collect(self, a, b):
        self.meta["collect_end"] = b
        dur = int(b - a) + 1
        q = {
            "eval_tick": "paperSO:eval_tick",
            "alerts": 'ALERTS{alertname=~"paperSO_.*"}',
            "rec": '{__name__=~"paperSO:shipping_.*"}',
            "srv_count": SRV,
            "target_info": 'target_info{job="ps-otel/shipping"}',
            "ready": 'kube_pod_status_ready{namespace="ps-otel",pod=~"shipping-.*",condition="true"}',
            "ksm_up": 'up{job="kube-state-metrics"}',
            "otelcol_filtered": '{__name__="otelcol_processor_filter_datapoints.filtered"}',
            "otelcol_accepted": "otelcol_receiver_accepted_metric_points",
            "otelcol_send_failed": "otelcol_exporter_send_failed_metric_points",
            "prom_ooo": "prometheus_tsdb_out_of_order_samples_total",
            "prom_otlp_req": 'prometheus_http_requests_total{handler="/api/v1/otlp/v1/metrics"}',
        }
        raw = {}
        for k, e in q.items():
            try:
                raw[k] = pq(f"{e}[{dur}s]", t=b)
            except Exception as ex:  # noqa: BLE001
                raw[k] = []
                self.meta.setdefault("collect_errors", []).append(f"{k}: {ex}")
        for s in raw.pop("rec", []):
            name = s["metric"]["__name__"].replace("paperSO:shipping_", "")
            raw.setdefault(name, []).append(s)
        try:
            raw["perpod_p99_15s"] = http_json(PROM, "/api/v1/query_range", {
                "query": 'histogram_quantile(0.99, sum by (le, k8s_pod_name) (rate(http_server_request_duration_seconds_bucket'
                         '{job="ps-otel/shipping",http_route="/get-quote"}[2m])))', "start": a, "end": b, "step": 15},
                timeout=120)["result"]
        except Exception as ex:  # noqa: BLE001
            self.meta.setdefault("collect_errors", []).append(f"perpod: {ex}")
        json.dump(raw, open(os.path.join(self.dir, "prom_raw.json"), "w"))
        p = kubectl(["logs", "-n", NS, "paper-s-prober", "--timestamps", f"--since-time={utc(a - 60)[:19]}Z"],
                    check=False, timeout=120)
        open(os.path.join(self.dir, "prober.log"), "w").write(p.stdout)
        try:
            json.dump(replicas(), open(os.path.join(self.dir, "pods_end.json"), "w"), indent=1)
            self.meta["placement_end"] = ns_placement()
        except Exception as ex:  # noqa: BLE001
            log(f"WARN pods_end {ex}")


# ---------------------------------------------------------------- run control
def load_progress():
    p = os.path.join(RES, "progress.json")
    if os.path.exists(p):
        return json.load(open(p))
    plan = json.load(open(PLAN))
    return {"plan": plan["trials"], "status": {}, "reruns": [], "quarantine": {}, "stop": None}


def save_progress(pr):
    tmp = os.path.join(RES, "progress.json.tmp")
    json.dump(pr, open(tmp, "w"), indent=1)
    os.replace(tmp, os.path.join(RES, "progress.json"))


def manifest():
    files = []
    for root, _, fs in os.walk(RES):
        for f in fs:
            if f.endswith(".tmp") or f == "results_manifest.json":
                continue
            p = os.path.join(root, f)
            files.append({"path": os.path.relpath(p, RES), "bytes": os.path.getsize(p), "sha256": sha256(p)})
    json.dump({"generated_utc": utc(), "files": sorted(files, key=lambda x: x["path"])},
              open(os.path.join(RES, "results_manifest.json"), "w"), indent=1)


def run_info():
    info = {"utc": utc(), "driver_clock_minus_prom_s": None}
    for k, path in (("buildinfo", "/api/v1/status/buildinfo"), ("runtimeinfo", "/api/v1/status/runtimeinfo"),
                    ("flags", "/api/v1/status/flags")):
        try:
            info[k] = http_json(PROM, path, None)
        except Exception as ex:  # noqa: BLE001
            info[k] = f"ERR {ex}"
    try:
        info["rules"] = http_json(PROM, "/api/v1/rules", None)
    except Exception as ex:  # noqa: BLE001
        info["rules"] = f"ERR {ex}"
    pt = pscalar("time()")
    if pt:
        info["driver_clock_minus_prom_s"] = now() - pt
    d = kget_json(["get", "pods", "-n", NS])
    info["pods"] = [{"name": p["metadata"]["name"], "node": p["spec"].get("nodeName"),
                     "images": [(c["name"], c.get("image"), c.get("imageID"))
                                for c in p["status"].get("containerStatuses", [])
                                + p["status"].get("ephemeralContainerStatuses", [])]} for p in d["items"]]
    info["sha256"] = {os.path.basename(f): sha256(f) for f in (os.path.abspath(__file__), analyze_otel.__file__, INJ, PLAN)}
    info["env"] = {k: os.environ.get(k) for k in ("THRESH_S", "N_RULES", "PROM_URL", "PROM_VERSION", "TL_SCALE", "OWN_NODES")}
    json.dump(info, open(os.path.join(RES, "run_info.json"), "w"), indent=1, default=str)
    v = info.get("buildinfo", {}).get("version") if isinstance(info.get("buildinfo"), dict) else None
    if v != PROM_VERSION:
        raise Stop(f"S10 Prometheus version {v} != {PROM_VERSION}")


STOPPING = {"flag": False}


def on_term(signum, frame):  # noqa: ARG001
    STOPPING["flag"] = True
    raise Stop(f"S9 signal {signum}")


def cmd_run():
    global LOGF
    os.makedirs(RES, exist_ok=True)
    LOGF = open(os.path.join(RES, "driver.log"), "a")
    signal.signal(signal.SIGTERM, on_term)
    pr = load_progress()
    if pr.get("stop"):
        clr = os.environ.get("CLEAR_STOP", "").strip()
        if not clr:
            log(f"previous STOP recorded: {pr['stop']}; refusing to continue (operator must review)")
            return 2
        # operator reviewed the stop and resumes (reason in CLEAR_STOP); the history is kept in progress.json
        pr.setdefault("stops_cleared", []).append({"stop": pr["stop"], "cleared_utc": utc(), "operator_note": clr})
        log(f"previous STOP {pr['stop']!r} cleared by operator: {clr}")
        pr["stop"] = None
    REPLICAS.update(r["name"] for r in replicas())
    run_info()
    for tid, st in list(pr["status"].items()):
        if st not in ("running", "aborted"):
            continue
        mp = os.path.join(RES, tid, "meta.json")
        started = os.path.exists(mp) and json.load(open(mp)).get("t0") is not None
        if not started:
            # stopped before t0 (preconditions): nothing was executed -> back into the queue, not a re-run
            pr.setdefault("requeued_not_started", []).append({"id": tid, "was": st, "utc": utc()})
            del pr["status"][tid]
            pr["quarantine"].pop(tid, None)
            continue
        pr["status"][tid] = "interrupted"
        pr["quarantine"][tid] = ["Q5 driver interrupted"]
        if not tid.endswith("-r") and len(pr["reruns"]) < MAX_RERUNS:
            base = next(t for t in pr["plan"] if t["id"] == tid)
            pr["reruns"].append({**base, "id": tid + "-r"})
    save_progress(pr)
    rc = 0
    trial = None
    try:
        while True:
            queue = [t for t in pr["plan"] + pr["reruns"] if t["id"] not in pr["status"]]
            if not queue:
                break
            tr = queue[0]
            rbc = sum(len(json.load(open(os.path.join(RES, d, "meta.json"))).get("readback_failures", []))
                      for d in os.listdir(RES) if os.path.exists(os.path.join(RES, d, "meta.json")))
            pr["status"][tr["id"]] = "running"
            save_progress(pr)
            trial = Trial(tr, rbc)
            try:
                trial.run()
            except Stop as ex:
                trial.meta["status"] = "aborted"
                trial.meta["abort"] = str(ex)
                trial.save()
                raise
            finally:
                trial.revert_active()
            res = analyze_otel.analyse(trial.dir)
            json.dump(res, open(os.path.join(trial.dir, "analysis.json"), "w"), indent=1, default=str)
            qr = res.get("quarantine", [])
            pr["status"][tr["id"]] = "quarantined" if qr else "valid"
            pr["quarantine"][tr["id"]] = qr
            if qr and not tr["id"].endswith("-r"):
                if len(pr["reruns"]) < MAX_RERUNS:
                    pr["reruns"].append({**tr, "id": tr["id"] + "-r"})
                else:
                    pr["stop"] = "S7 more re-runs needed than allowed"
                    save_progress(pr)
                    raise Stop("S7")
            save_progress(pr)
            manifest()
            log(f"{tr['id']} -> {pr['status'][tr['id']]} {qr}")
            trial = None
    except Stop as ex:
        log(f"STOP {ex}")
        pr["stop"] = str(ex)
        if trial is not None:
            pr["status"][trial.id] = "aborted"
        save_progress(pr)
        rc = 2
    except Exception as ex:  # noqa: BLE001
        log(f"ERROR {ex}\n{traceback.format_exc()}")
        pr["stop"] = f"ERROR {ex}"
        save_progress(pr)
        rc = 3
    finally:
        try:
            reps = replicas()
            REPLICAS.update(r["name"] for r in reps)
            ok = revert_all(reps)
            log(f"final revert_all clean={ok}")
        except Exception as ex:  # noqa: BLE001
            log(f"ERROR final revert {ex}")
        manifest()
    log(f"driver exit rc={rc}")
    return rc


def cmd_clean():
    reps = replicas()
    REPLICAS.update(r["name"] for r in reps)
    ok = revert_all(reps, lambda k, **kw: print(json.dumps({"ev": k, **kw}, default=str)))
    print("clean", ok)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit({"run": cmd_run, "clean": cmd_clean}[sys.argv[1]]())
