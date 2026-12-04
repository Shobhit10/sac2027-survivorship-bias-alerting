"""Synthetic 4-replica 'catalogue' service and a kube-state-metrics stand-in (RQ4 consumer demo).

One process serves
  4 pods  on 127.0.0.1:19124..19127  GET /work    -> simulated request (sleeps for the request latency)
                                     GET /metrics -> destination-side request-duration histogram in the Istio
                                                     metric family used by the locked RQ4 rules
  oracle  on 127.0.0.1:19128         GET /metrics -> kube_pod_status_ready{namespace,pod,condition}
State comes from a JSON control file written by driver.py:
  {"pods": {"<pod>": {"fault": false, "telemetry": "ok" | "blocked"}}, "oracle": {"<pod>": {"ready": true}}}
fault = true:  every request takes 400-900 ms instead of 20-60 ms (the serving path keeps working; no errors).
telemetry = "blocked": GET /metrics never answers within the 4 s scrape timeout (the connection is held for 8 s),
  as when a NetworkPolicy or firewall silently drops traffic to the metrics port -> up = 0, series stale-marked.
  /work is unaffected. Telemetry loss by service-discovery removal is done by the driver (file_sd), not here.
Latencies are observed server-side (wall time of the handler's sleep) into cumulative histogram buckets (ms).
"""
import json
import os
import random
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import PODS, PORTS  # noqa: E402

BUCKETS_MS = [1, 5, 10, 25, 50, 100, 250, 500, 1000, 2500, 5000, 10000]
HEALTHY_MS = (20.0, 60.0)
FAULT_MS = (400.0, 900.0)
HANG_S = 8.0
LABELS = 'destination_workload="catalogue",destination_workload_namespace="sock-shop",reporter="destination"'

state_file = sys.argv[1]
log_file = sys.argv[2] if len(sys.argv) > 2 else None
lock = threading.Lock()
state = {p: {"fault": False, "telemetry": "ok"} for p in PODS}
oracle = {p: {"ready": True} for p in PODS}
hist = {p: {"buckets": [0] * len(BUCKETS_MS), "count": 0, "sum": 0.0} for p in PODS}
rng = random.Random(4242)


def log(msg):
    line = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()) + " " + msg
    if log_file:
        with open(log_file, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    else:
        print(line, flush=True)


def send(h, code, body, ctype="text/plain; version=0.0.4"):
    try:
        h.send_response(code)
        h.send_header("Content-Type", ctype)
        h.send_header("Content-Length", str(len(body)))
        h.end_headers()
        h.wfile.write(body)
    except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
        pass


def observe(pod, ms):
    with lock:
        h = hist[pod]
        for i, le in enumerate(BUCKETS_MS):
            if ms <= le:
                h["buckets"][i] += 1
        h["count"] += 1
        h["sum"] += ms


def make_pod_handler(pod):
    class H(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.0"

        def log_message(self, *a):
            pass

        def do_GET(self):
            with lock:
                st = dict(state[pod])
            if self.path.startswith("/work"):
                lo, hi = FAULT_MS if st["fault"] else HEALTHY_MS
                with lock:
                    target = rng.uniform(lo, hi)
                t0 = time.perf_counter()
                time.sleep(target / 1000.0)
                ms = (time.perf_counter() - t0) * 1000.0
                observe(pod, ms)
                return send(self, 200, json.dumps({"pod": pod, "ms": round(ms, 2)}).encode(), "application/json")
            if self.path.startswith("/metrics"):
                if st["telemetry"] == "blocked":
                    time.sleep(HANG_S)
                    return send(self, 503, b"blocked\n", "text/plain")
                with lock:
                    h = json.loads(json.dumps(hist[pod]))
                lines = ["# HELP istio_request_duration_milliseconds Synthetic request duration (destination reporter).",
                         "# TYPE istio_request_duration_milliseconds histogram"]
                for le, c in zip(BUCKETS_MS, h["buckets"]):
                    lines.append(f'istio_request_duration_milliseconds_bucket{{{LABELS},le="{le}"}} {c}')
                lines.append(f'istio_request_duration_milliseconds_bucket{{{LABELS},le="+Inf"}} {h["count"]}')
                lines.append(f'istio_request_duration_milliseconds_sum{{{LABELS}}} {h["sum"]:.3f}')
                lines.append(f'istio_request_duration_milliseconds_count{{{LABELS}}} {h["count"]}')
                return send(self, 200, ("\n".join(lines) + "\n").encode())
            return send(self, 200, json.dumps({"pod": pod, **st}).encode(), "application/json")

    return H


class OracleHandler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        with lock:
            orc = json.loads(json.dumps(oracle))
        lines = ["# HELP kube_pod_status_ready Describes whether the pod is ready to serve requests (stand-in).",
                 "# TYPE kube_pod_status_ready gauge"]
        for p in sorted(orc):
            ready = bool(orc[p]["ready"])
            for cond, v in (("true", ready), ("false", not ready), ("unknown", False)):
                lines.append(f'kube_pod_status_ready{{namespace="sock-shop",pod="{p}",condition="{cond}"}} {int(v)}')
        send(self, 200, ("\n".join(lines) + "\n").encode())


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False
    request_queue_size = 128


def serve(port, handler):
    srv = Server(("127.0.0.1", port), handler)
    threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.2}, daemon=True).start()
    return srv


def control_loop():
    last_raw = None
    while True:
        try:
            with open(state_file, "r", encoding="utf-8") as f:
                raw = f.read()
            if raw != last_raw:
                new = json.loads(raw)
                last_raw = raw
                with lock:
                    for p in PODS:
                        ns = {"fault": bool(new["pods"][p]["fault"]), "telemetry": new["pods"][p]["telemetry"]}
                        if ns != state[p]:
                            log(f"{p}: {state[p]} -> {ns}")
                        state[p] = ns
                    oracle.clear()
                    oracle.update(new.get("oracle", {}))
        except (OSError, ValueError, KeyError):
            pass
        time.sleep(0.1)


if __name__ == "__main__":
    log(f"service starting pid={os.getpid()} state_file={state_file}")
    for pod, port in PODS.items():
        serve(port, make_pod_handler(pod))
        log(f"{pod}: listening on 127.0.0.1:{port}")
    serve(PORTS["oracle"], OracleHandler)
    log(f"oracle: listening on 127.0.0.1:{PORTS['oracle']}")
    control_loop()
