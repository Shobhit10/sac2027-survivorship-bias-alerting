"""E1 copy of the C7 exporter (exporter_e1.py; one additive loss mode, see E1 PROTOCOL.md section 7).

C7 synthetic workload: Istio-shaped histogram/counter targets, HTTP service discovery and a KSM-like inventory.

One process per shard (stdlib only). Every shard computes the same deterministic world from the cell file (pods,
churn schedule, traffic) and the control file (fault, loss and churn-pause episodes written by the supervisor), so the
shards, the service discovery and the inventory agree without communication.

Endpoints (shard 0 serves /sd and /ksm; every shard serves /t/<pod>/metrics for its own pods; /healthz):
  /sd                 http_sd target groups: one group per pod (catalogue + front-end) with __metrics_path__,
                      namespace, pod labels; pods are listed from creation until deletion.
  /t/<pod>/metrics    istio-proxy-like exposition (25 Istio labels): destination-side
                      istio_request_duration_milliseconds_{bucket,sum,count} and istio_requests_total for the
                      combinations (front-end,200), (front-end,503), (orders,200); a combination's series appear with
                      its first request (Istio behaviour); two envoy gauges always. Front-end pods expose the
                      source-side histograms for destination catalogue. 404 for unknown pods, 503 during a loss episode.
  /ksm                kube-state-metrics-like pod family, 32 series per pod (kube_pod_status_ready{condition=
                      true|false|unknown} + phase, scheduled, info, owner, labels, created, start_time and per-container
                      series for 2 containers).
World model (PROTOCOL.md section 3.2): N catalogue pods + 4 front-end pods; initial pod ages U[1 h, 24 h]; per-pod rate
U[1, 3] req/s; latency log-normal (healthy median 8 ms, sigma 0.8, p99 51 ms; faulty median 300 ms, sigma 0.5);
error fraction e on the front-end combination; counts = floor(rate x share x CDF(le) x exposure + phase) with one
phase per pod (monotone in le and in time). Churn: one replacement every 60/(c N) s (deterministic spacing, slot drawn
from a seeded RNG); the old pod stops traffic, stays Ready and scraped for `grace` s, then disappears from SD and
inventory together; the new pod is in SD at creation, gets traffic at creation + rd (ready) and is listed Ready by the
inventory at creation + rd + od.

  python exporter.py --cell cell.json --control control.json --shard 0 --nshards 2 --port-base 19400
"""
import argparse
import bisect
import http.server
import json
import math
import os
import random
import socketserver
import sys
import threading
import time
import zlib

ALPH = "bcdfghjklmnpqrstvwxz2456789"
ISTIO19 = [0.5, 1, 5, 10, 25, 50, 100, 250, 500, 1000, 2500, 5000, 10000, 30000, 60000, 300000, 600000, 1800000,
           3600000]


def layout(b):
    if b == 20:
        les = ISTIO19
    elif b == 10:
        les = [1, 5, 10, 25, 50, 100, 250, 500, 1000]
    elif b == 40:
        les = [0.25]
        for x, y in zip(ISTIO19, ISTIO19[1:]):
            les += [x, float("%.3g" % math.sqrt(x * y))]
        les += [ISTIO19[-1], 7200000]
    elif b == 13:
        les = [1, 5, 10, 25, 50, 100, 250, 500, 1000, 2500, 5000, 10000]
    else:
        raise ValueError(b)
    assert len(les) + 1 == b, (b, len(les))
    return [("%g" % x) for x in les] + ["+Inf"], [float(x) for x in les] + [float("inf")]


def lncdf(x, med, sig):
    if x == float("inf"):
        return 1.0
    return 0.5 * math.erfc(-(math.log(x) - math.log(med)) / (sig * math.sqrt(2)))


HEALTHY, FAULTY = (8.0, 0.8), (300.0, 0.5)
MEAN = {k: v[0] * math.exp(v[1] ** 2 / 2) for k, v in (("h", HEALTHY), ("f", FAULTY))}

IST = ('connection_security_policy="{csp}",destination_app="{dapp}",destination_canonical_revision="latest",'
       'destination_canonical_service="{dapp}",destination_cluster="Kubernetes",destination_principal='
       '"spiffe://cluster.local/ns/sock-shop/sa/default",destination_service="catalogue.sock-shop.svc.cluster.local",'
       'destination_service_name="catalogue",destination_service_namespace="sock-shop",destination_version="unknown",'
       'destination_workload="catalogue",destination_workload_namespace="sock-shop",grpc_response_status="",'
       'reporter="{rep}",request_protocol="http",response_code="{code}",response_flags="-",source_app="{src}",'
       'source_canonical_revision="latest",source_canonical_service="{src}",source_cluster="Kubernetes",'
       'source_principal="spiffe://cluster.local/ns/sock-shop/sa/default",source_version="unknown",'
       'source_workload="{src}",source_workload_namespace="sock-shop"')
# (source workload, code, share of the pod's traffic); 503 share is e * 0.8
COMBOS = (("front-end", "200", None), ("front-end", "503", None), ("orders", "200", 0.2))


class Pod:
    __slots__ = ("name", "kind", "created", "ready", "listed", "term", "deleted", "rate", "phase", "uid", "shard")

    def __init__(self, name, kind, created, rd, od, rate, phase, nshards):
        self.name, self.kind, self.created = name, kind, created
        self.ready, self.listed = created + rd, created + rd + od
        self.term = self.deleted = None
        self.rate, self.phase = rate, phase
        self.uid = "%08x-0000-4000-8000-%012x" % (zlib.crc32(name.encode()), zlib.crc32((name + "u").encode()))
        self.shard = zlib.crc32(name.encode()) % nshards


class World:
    def __init__(self, cell, nshards):
        self.c = cell
        self.nshards = nshards
        self.t0 = cell["t0"]
        self.les, self.lef = layout(cell["B"])
        self.F = {k: [lncdf(x, *p) for x in self.lef] for k, p in (("h", HEALTHY), ("f", FAULTY))}
        self.rng = random.Random(cell["seed"])
        self.rd, self.od, self.grace = cell["rd"], cell["od"], cell["grace"]
        self.e = cell["err"]
        self.lock = threading.Lock()
        self.pods = {}         # name -> Pod (in SD: created <= t < deleted)
        self.slots = []        # catalogue pod names by slot
        self.names = set()
        n = cell["N"]
        for i in range(n):
            p = self._new("catalogue", self.t0 - self.rng.uniform(3600, 86400), 0, 0)
            self.slots.append(p.name)
        self.src = []
        for i in range(cell.get("S", 4)):
            p = self._new("front-end", self.t0 - self.rng.uniform(3600, 86400), 0, 0)
            self.src.append(p.name)
        self.cpm = cell["churn"] * n          # replacements per minute
        self.dt = 60.0 / self.cpm if self.cpm > 0 else None
        self.k = 0                            # next replacement index
        self.ctl = {"faults": [], "losses": [], "churn_off": []}
        self.ctl_mtime = None
        self.term_q = []
        self.events = None      # shard 0: file object for replacement events (jsonl)

    def _name(self, kind):
        rs = "6d7f9c8b4" if kind == "catalogue" else "5c9b8d7f6"
        while True:
            nm = "%s-%s-%s" % (kind, rs, "".join(self.rng.choice(ALPH) for _ in range(5)))
            if nm not in self.names:
                self.names.add(nm)
                return nm

    def _new(self, kind, created, rd, od):
        p = Pod(self._name(kind), kind, created, rd, od, self.rng.uniform(1.0, 3.0), self.rng.random(), self.nshards)
        self.pods[p.name] = p
        return p

    def churn_off(self, t):
        for a, b in self.ctl["churn_off"]:
            if a <= t and (b is None or t < b):
                return True
        return False

    def advance(self, now):
        with self.lock:
            if self.dt is not None:
                while self.t0 + (self.k + 1) * self.dt <= now:
                    tk = self.t0 + (self.k + 1) * self.dt
                    slot = self.rng.randrange(len(self.slots))
                    nm = self._name("catalogue")       # drawn even when paused (keeps the RNG stream identical)
                    rate, phase = self.rng.uniform(1.0, 3.0), self.rng.random()
                    self.k += 1
                    if self.churn_off(tk):
                        self.names.discard(nm)
                        continue
                    old = self.pods[self.slots[slot]]
                    old.term, old.deleted = tk, tk + self.grace
                    self.term_q.append(old.name)
                    p = Pod(nm, "catalogue", tk, self.rd, self.od, rate, phase, self.nshards)
                    self.pods[nm] = p
                    self.slots[slot] = nm
                    if self.events is not None:
                        self.events.write(json.dumps({"k": self.k, "t": tk, "old": old.name, "new": nm}) + "\n")
                        self.events.flush()
            keep = []
            for nm in self.term_q:
                p = self.pods.get(nm)
                if p is not None and p.deleted <= now:
                    del self.pods[nm]
                else:
                    keep.append(nm)
            self.term_q = keep

    def load_ctl(self, path):
        try:
            m = os.path.getmtime(path)
        except OSError:
            return
        if m != self.ctl_mtime:
            try:
                with open(path) as f:
                    c = json.load(f)
                with self.lock:
                    self.ctl = {"faults": c.get("faults", []), "losses": c.get("losses", []),
                                "churn_off": c.get("churn_off", [])}
                self.ctl_mtime = m
            except (OSError, ValueError):
                pass

    # exposure (traffic seconds) of pod p up to t, split healthy / faulty
    def exposure(self, p, t):
        a, b = p.ready, min(t, p.term) if p.term is not None else t
        if b <= a:
            return 0.0, 0.0
        ef = 0.0
        for fe in self.ctl["faults"]:
            if p.name in fe["pods"]:
                fa, fb = fe["start"], fe["end"] if fe["end"] is not None else t
                ef += max(0.0, min(b, fb) - max(a, fa))
        return (b - a) - ef, ef

    def src_exposure(self, p, t):
        """front-end view: faulty share q(t) of catalogue traffic (pod-count fraction of the fault episode)."""
        a, b = max(p.ready, p.created), t
        ef = 0.0
        n = max(1, self.c["N"])
        for fe in self.ctl["faults"]:
            fa, fb = fe["start"], fe["end"] if fe["end"] is not None else t
            ef += max(0.0, min(b, fb) - max(a, fa)) * min(1.0, len(fe["pods"]) / n)
        return (b - a) - ef, ef

    def lost(self, name, t):
        for lo in self.ctl["losses"]:
            if lo.get("mode", "503") != "503":
                continue
            if name in lo["pods"] and lo["start"] <= t and (lo["end"] is None or t < lo["end"]):
                return True
        return False

    def drop_le(self, name, t):
        """E1 SP loss: bucket series with le > threshold (incl. +Inf) are omitted from the pod's exposition."""
        for lo in self.ctl["losses"]:
            if lo.get("mode") != "drop_le_gt":
                continue
            if name in lo["pods"] and lo["start"] <= t and (lo["end"] is None or t < lo["end"]):
                return float(lo["le"])
        return None


def hist_lines(out, w, lab, ph, rate, eh, ef, drop=None):
    """append bucket/sum/count/requests lines for one combination; returns nothing if no request yet."""
    tot = math.floor(rate * (eh + ef) + ph)
    if tot < 1:
        return
    Fh, Ff = w.F["h"], w.F["f"]
    for le, fh, ff in zip(w.les, Fh, Ff):
        if drop is not None and float(le) > drop:
            continue
        out.append('istio_request_duration_milliseconds_bucket{%s,le="%s"} %d\n'
                   % (lab, le, math.floor(rate * (fh * eh + ff * ef) + ph)))
    out.append('istio_request_duration_milliseconds_sum{%s} %.3f\n' % (lab, rate * (MEAN["h"] * eh + MEAN["f"] * ef)))
    out.append('istio_request_duration_milliseconds_count{%s} %d\n' % (lab, tot))
    out.append('istio_requests_total{%s} %d\n' % (lab, tot))


def render_pod(w, p, t):
    out = ['envoy_server_live 1\n', 'envoy_server_uptime %d\n' % max(0, int(t - p.created))]
    if p.kind == "catalogue":
        eh, ef = w.exposure(p, t)
        drop = w.drop_le(p.name, t)
        for src, code, share in COMBOS:
            if share is None:
                share = 0.8 * (w.e if code == "503" else (1 - w.e))
            lab = IST.format(csp="mutual_tls", dapp="catalogue", rep="destination", code=code, src=src)
            hist_lines(out, w, lab, p.phase, p.rate * share, eh, ef, drop)
    else:
        eh, ef = w.src_exposure(p, t)
        n = w.c["N"]
        rate = 0.8 * 2.0 * n / max(1, len(w.src))
        for code, share in (("200", 1 - w.e), ("503", w.e)):
            lab = IST.format(csp="unknown", dapp="catalogue", rep="source", code=code, src="front-end")
            hist_lines(out, w, lab, p.phase, rate * share, eh, ef)
    return "".join(out)


def render_ksm(w, t):
    out = []
    for p in list(w.pods.values()):
        ns, pod, uid = "sock-shop", p.name, p.uid
        rdy = 1 if t >= p.listed else 0
        base = 'namespace="%s",pod="%s",uid="%s"' % (ns, pod, uid)
        for cond, v in (("true", rdy), ("false", 1 - rdy), ("unknown", 0)):
            out.append('kube_pod_status_ready{%s,condition="%s"} %d\n' % (base, cond, v))
        for ph in ("Pending", "Running", "Succeeded", "Failed", "Unknown"):
            out.append('kube_pod_status_phase{%s,phase="%s"} %d\n' % (base, ph, 1 if ph == "Running" else 0))
        for cond in ("true", "false", "unknown"):
            out.append('kube_pod_status_scheduled{%s,condition="%s"} %d\n' % (base, cond, 1 if cond == "true" else 0))
        out.append('kube_pod_info{%s,host_ip="192.0.2.9",pod_ip="198.51.100.1",node="node-0",'
                   'created_by_kind="ReplicaSet",created_by_name="%s",priority_class="",host_network="false"} 1\n'
                   % (base, pod.rsplit("-", 1)[0]))
        out.append('kube_pod_owner{%s,owner_kind="ReplicaSet",owner_name="%s",owner_is_controller="true"} 1\n'
                   % (base, pod.rsplit("-", 1)[0]))
        out.append('kube_pod_labels{%s,label_name="%s"} 1\n' % (base, p.kind))
        out.append('kube_pod_created{%s} %d\n' % (base, int(p.created)))
        out.append('kube_pod_start_time{%s} %d\n' % (base, int(p.created)))
        for ct in (p.kind, "istio-proxy"):
            cb = '%s,container="%s"' % (base, ct)
            out.append('kube_pod_container_info{%s,image="img",image_id="id",container_id="cid"} 1\n' % cb)
            out.append('kube_pod_container_status_ready{%s} %d\n' % (cb, rdy))
            out.append('kube_pod_container_status_running{%s} 1\n' % cb)
            out.append('kube_pod_container_status_restarts_total{%s} 0\n' % cb)
            for res, v in (("cpu", 0.1), ("memory", 134217728)):
                out.append('kube_pod_container_resource_requests{%s,resource="%s",unit="%s"} %g\n'
                           % (cb, res, "core" if res == "cpu" else "byte", v))
                out.append('kube_pod_container_resource_limits{%s,resource="%s",unit="%s"} %g\n'
                           % (cb, res, "core" if res == "cpu" else "byte", v * 2))
    return "".join(out)


def sd_json(w, port_base):
    groups = []
    for p in list(w.pods.values()):
        groups.append({"targets": ["127.0.0.1:%d" % (port_base + p.shard)],
                       "labels": {"__metrics_path__": "/t/%s/metrics" % p.name, "namespace": "sock-shop",
                                  "pod": p.name, "app": p.kind}})
    return json.dumps(groups)


class Server(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    request_queue_size = 512
    conn_errors = 0

    def handle_error(self, request, client_address):     # client went away (e.g. a Prometheus restart); count only
        Server.conn_errors += 1


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--cell", required=True)
    ap.add_argument("--control", required=True)
    ap.add_argument("--shard", type=int, default=0)
    ap.add_argument("--nshards", type=int, default=1)
    ap.add_argument("--port-base", type=int, default=19400)
    ap.add_argument("--events", default=None)
    a = ap.parse_args()
    cell = json.load(open(a.cell))
    w = World(cell, a.nshards)
    if a.shard == 0 and a.events:
        w.events = open(a.events, "a")
        w.events.write(json.dumps({"init": True, "t0": w.t0, "pods": sorted(w.pods)}) + "\n")
        w.events.flush()
    stats = {"req": 0, "t404": 0, "t503": 0}

    def loop():
        while True:
            w.load_ctl(a.control)
            w.advance(time.time())
            time.sleep(0.2)
    w.load_ctl(a.control)
    w.advance(time.time())
    threading.Thread(target=loop, daemon=True).start()

    class H(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def _send(self, code, body, ctype="text/plain; version=0.0.4; charset=utf-8"):
            b = body.encode()
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(b)))
            self.end_headers()
            self.wfile.write(b)

        def do_GET(self):
            t = time.time()
            stats["req"] += 1
            path = self.path
            if path.startswith("/t/"):
                nm = path[3:].split("/", 1)[0]
                with w.lock:
                    p = w.pods.get(nm)
                if p is None or p.shard != a.shard:
                    stats["t404"] += 1
                    return self._send(404, "unknown target\n")
                if w.lost(nm, t):
                    stats["t503"] += 1
                    return self._send(503, "telemetry loss episode\n")
                return self._send(200, render_pod(w, p, t))
            if path == "/sd" and a.shard == 0:
                with w.lock:
                    body = sd_json(w, a.port_base)
                return self._send(200, body, "application/json")
            if path == "/ksm" and a.shard == 0:
                with w.lock:
                    body = render_ksm(w, t)
                return self._send(200, body)
            if path == "/healthz":
                with w.lock:
                    info = {"pods": len(w.pods), "k": w.k, "conn_errors": Server.conn_errors, **stats}
                    try:
                        tms = os.times()
                        info["cpu_s"] = tms.user + tms.system
                    except Exception:
                        pass
                return self._send(200, json.dumps(info) + "\n", "application/json")
            if path == "/world" and a.shard == 0:
                with w.lock:
                    body = json.dumps({"t": t, "k": w.k, "pods": [
                        [p.name, p.kind, p.created, p.ready, p.listed, p.term, p.deleted] for p in w.pods.values()]})
                return self._send(200, body, "application/json")
            return self._send(404, "not found\n")

        def log_message(self, *args):
            pass

    srv = Server(("0.0.0.0", a.port_base + a.shard), H)
    print("exporter shard %d/%d on %d: N=%d B=%d churn=%g rd=%g od=%g" % (
        a.shard, a.nshards, a.port_base + a.shard, cell["N"], cell["B"], cell["churn"], cell["rd"], cell["od"]),
        flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
