"""E2 telemetry sidecar: Istio-shaped series for ITS OWN pod, counters accumulated since this process started.

Renders exactly the per-pod series of the C7 exporter (rq5_remedies/costs_v2c/harness/exporter.py, render_pod for a
catalogue pod): destination-side istio_request_duration_milliseconds_{bucket,sum,count} and istio_requests_total for
the combinations (front-end,200), (front-end,503), (orders,200) with the 20-bucket Istio layout, a combination's series
appearing with its first request, plus envoy_server_live / envoy_server_uptime. Latency model as C7: healthy log-normal
(median 8 ms, sigma 0.8), faulty (median 300 ms, sigma 0.5); per-pod rate U[1,3] req/s from the pod name; error share
e = 0.1 % of the front-end traffic; counts = floor(rate x share x CDF(le) x exposure + phase).

Differences from C7 (on purpose, PROTOCOL.md section 2): the pod is a real Kubernetes pod; exposure starts 15 s after
THIS process starts (so a container restart restarts every counter from 0, like an Envoy restart); the phase is drawn
anew at every process start; fault and loss come from the driver's control endpoint, polled every 2 s.

Endpoints: GET /stats/prometheus (503 during a loss), GET /healthz, POST /quitquitquit (exit 0 -> kubelet restart).
Env: POD_NAME, POD_NAMESPACE, CONTROL_URL (e.g. http://driver.sac-e2-sys.svc:8080/control/<ns>), PORT (15090).
"""
import http.server
import json
import math
import os
import random
import socketserver
import threading
import time
import urllib.request
import zlib

ISTIO19 = [0.5, 1, 5, 10, 25, 50, 100, 250, 500, 1000, 2500, 5000, 10000, 30000, 60000, 300000, 600000, 1800000,
           3600000]
LES = [("%g" % x) for x in ISTIO19] + ["+Inf"]
LEF = [float(x) for x in ISTIO19] + [float("inf")]
HEALTHY, FAULTY = (8.0, 0.8), (300.0, 0.5)
MEAN = {k: v[0] * math.exp(v[1] ** 2 / 2) for k, v in (("h", HEALTHY), ("f", FAULTY))}
ERR = 0.001
RD = 15.0
IST = ('connection_security_policy="{csp}",destination_app="{dapp}",destination_canonical_revision="latest",'
       'destination_canonical_service="{dapp}",destination_cluster="Kubernetes",destination_principal='
       '"spiffe://cluster.local/ns/sock-shop/sa/default",destination_service="catalogue.sock-shop.svc.cluster.local",'
       'destination_service_name="catalogue",destination_service_namespace="sock-shop",destination_version="unknown",'
       'destination_workload="catalogue",destination_workload_namespace="sock-shop",grpc_response_status="",'
       'reporter="{rep}",request_protocol="http",response_code="{code}",response_flags="-",source_app="{src}",'
       'source_canonical_revision="latest",source_canonical_service="{src}",source_cluster="Kubernetes",'
       'source_principal="spiffe://cluster.local/ns/sock-shop/sa/default",source_version="unknown",'
       'source_workload="{src}",source_workload_namespace="sock-shop"')
COMBOS = (("front-end", "200", None), ("front-end", "503", None), ("orders", "200", 0.2))


def lncdf(x, med, sig):
    if x == float("inf"):
        return 1.0
    return 0.5 * math.erfc(-(math.log(x) - math.log(med)) / (sig * math.sqrt(2)))


F = {k: [lncdf(x, *p) for x in LEF] for k, p in (("h", HEALTHY), ("f", FAULTY))}

POD = os.environ.get("POD_NAME", "catalogue-local-aaaaa")
NS = os.environ.get("POD_NAMESPACE", "local")
CTL_URL = os.environ.get("CONTROL_URL", "")
PORT = int(os.environ.get("PORT", "15090"))
T_START = time.time()
RATE = random.Random(zlib.crc32(POD.encode())).uniform(1.0, 3.0)      # stable per pod (as C7: one rate per pod)
PHASE = random.Random(os.urandom(8)).random()                         # new at every process start
STATE = {"faults": [], "losses": [], "ctl_ok": 0, "ctl_err": 0, "ctl_t": None}
LOCK = threading.Lock()


def poll_control():
    while True:
        if CTL_URL:
            try:
                with urllib.request.urlopen(CTL_URL, timeout=3) as r:
                    c = json.loads(r.read().decode())
                with LOCK:
                    STATE["faults"] = [x for x in c.get("faults", []) if POD in x.get("pods", [])]
                    STATE["losses"] = [x for x in c.get("losses", []) if POD in x.get("pods", [])]
                    STATE["ctl_ok"] += 1
                    STATE["ctl_t"] = time.time()
            except Exception:
                with LOCK:
                    STATE["ctl_err"] += 1
        time.sleep(2.0)


def exposure(t):
    a, b = T_START + RD, t
    if b <= a:
        return 0.0, 0.0
    ef = 0.0
    with LOCK:
        faults = list(STATE["faults"])
    for fe in faults:
        fa, fb = fe["start"], fe["end"] if fe.get("end") is not None else t
        ef += max(0.0, min(b, fb) - max(a, fa))
    return (b - a) - ef, ef


def lost(t):
    with LOCK:
        losses = list(STATE["losses"])
    for lo in losses:
        if lo["start"] <= t and (lo.get("end") is None or t < lo["end"]):
            return True
    return False


def render(t):
    out = ['envoy_server_live 1\n', 'envoy_server_uptime %d\n' % max(0, int(t - T_START))]
    eh, ef = exposure(t)
    for src, code, share in COMBOS:
        if share is None:
            share = 0.8 * (ERR if code == "503" else (1 - ERR))
        rate = RATE * share
        lab = IST.format(csp="mutual_tls", dapp="catalogue", rep="destination", code=code, src=src)
        tot = math.floor(rate * (eh + ef) + PHASE)
        if tot < 1:
            continue
        for le, fh, ff in zip(LES, F["h"], F["f"]):
            out.append('istio_request_duration_milliseconds_bucket{%s,le="%s"} %d\n'
                       % (lab, le, math.floor(rate * (fh * eh + ff * ef) + PHASE)))
        out.append('istio_request_duration_milliseconds_sum{%s} %.3f\n' % (lab, rate * (MEAN["h"] * eh + MEAN["f"] * ef)))
        out.append('istio_request_duration_milliseconds_count{%s} %d\n' % (lab, tot))
        out.append('istio_requests_total{%s} %d\n' % (lab, tot))
    return "".join(out)


class Server(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True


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
        if self.path.startswith("/stats/prometheus") or self.path.startswith("/metrics"):
            if lost(t):
                return self._send(503, "telemetry loss episode\n")
            return self._send(200, render(t))
        if self.path == "/healthz":
            with LOCK:
                info = {"pod": POD, "start": T_START, "phase": PHASE, "rate": RATE, "ctl_ok": STATE["ctl_ok"],
                        "ctl_err": STATE["ctl_err"], "faults": STATE["faults"], "losses": STATE["losses"]}
            return self._send(200, json.dumps(info) + "\n", "application/json")
        return self._send(404, "not found\n")

    def do_POST(self):
        if self.path == "/quitquitquit":
            self._send(200, "OK\n")
            threading.Timer(0.2, lambda: os._exit(0)).start()
            return
        return self._send(404, "not found\n")

    def log_message(self, *args):
        pass


def main():
    threading.Thread(target=poll_control, daemon=True).start()
    print(json.dumps({"podexp": POD, "ns": NS, "start": T_START, "rate": RATE, "phase": PHASE}), flush=True)
    Server(("0.0.0.0", PORT), H).serve_forever()


if __name__ == "__main__":
    main()
