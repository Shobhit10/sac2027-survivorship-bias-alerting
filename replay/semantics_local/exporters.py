"""Fake per-pod exporters for the RQ1 live layer.

One process serves pods p1..p6 on 127.0.0.1:19101..19106 (one HTTP server per pod).
Each pod has two independent state variables, read from a JSON control file:
  fault     : bool  -> the *service* fault (5xx counters grow, p99 high, instance_healthy 0)
  telemetry : ok | metrics_500 | metrics_hang | down  -> the *telemetry path* only
The simulated serving path keeps running whatever the telemetry state is ("telemetry fails,
serving continues"), so counters keep growing while a pod cannot be scraped.

Spec mode names map onto these variables (see README): ok = no fault + telemetry ok;
error_values = fault + telemetry ok; metrics_500 / metrics_hang / down change telemetry only.
"""
import json
import os
import socket
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PODS = {f"p{i}": 19100 + i for i in range(1, 7)}
REQ_PER_S = 10          # simulated requests per second per pod
ERR_FRACTION = 0.3      # share of 5xx while faulty
P99_OK, P99_FAULT = 0.2, 2.5
HANG_SECONDS = 8        # > scrape_timeout (4s)

state_file = sys.argv[1]
log_file = sys.argv[2] if len(sys.argv) > 2 else None
lock = threading.Lock()
state = {p: {"fault": False, "telemetry": "ok"} for p in PODS}
counters = {p: {"200": 0.0, "500": 0.0} for p in PODS}
servers = {}


def log(msg):
    line = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()) + " " + msg
    if log_file:
        with open(log_file, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    else:
        print(line, flush=True)


def make_handler(pod):
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            with lock:
                st = dict(state[pod])
                c = dict(counters[pod])
            if self.path.startswith("/metrics"):
                if st["telemetry"] == "metrics_500":
                    body = b"metrics endpoint failure (simulated)\n"
                    self.send_response(500)
                    self.send_header("Content-Type", "text/plain")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                if st["telemetry"] == "metrics_hang":
                    time.sleep(HANG_SECONDS)
                faulty = st["fault"]
                body = (
                    "# HELP http_requests_total Simulated served requests.\n"
                    "# TYPE http_requests_total counter\n"
                    f'http_requests_total{{code="200"}} {c["200"]:.0f}\n'
                    f'http_requests_total{{code="500"}} {c["500"]:.0f}\n'
                    "# HELP p99_latency_seconds Simulated p99 latency.\n"
                    "# TYPE p99_latency_seconds gauge\n"
                    f"p99_latency_seconds {P99_FAULT if faulty else P99_OK}\n"
                    "# HELP instance_healthy Simulated health (1 healthy, 0 unhealthy).\n"
                    "# TYPE instance_healthy gauge\n"
                    f"instance_healthy {0 if faulty else 1}\n"
                ).encode()
                try:
                    self.send_response(200)
                    self.send_header("Content-Type", "text/plain; version=0.0.4")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                    pass
            elif self.path.startswith("/state"):
                body = json.dumps({"pod": pod, **st, "counters": c}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            else:
                self.send_response(404)
                self.end_headers()

    return H


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False


def start_server(pod):
    port = PODS[pod]
    for attempt in range(40):
        try:
            srv = Server(("127.0.0.1", port), make_handler(pod))
            break
        except OSError as e:
            time.sleep(0.25)
    else:
        log(f"{pod}: could not bind {port}")
        return
    t = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.2}, daemon=True)
    t.start()
    servers[pod] = srv
    log(f"{pod}: listening on 127.0.0.1:{port}")


def stop_server(pod):
    srv = servers.pop(pod, None)
    if srv is not None:
        srv.shutdown()
        srv.server_close()
        log(f"{pod}: port {PODS[pod]} closed")


def serving_loop():
    last = time.time()
    while True:
        time.sleep(0.5)
        now = time.time()
        dt = now - last
        last = now
        with lock:
            for p in PODS:
                n = REQ_PER_S * dt
                if state[p]["fault"]:
                    counters[p]["500"] += n * ERR_FRACTION
                    counters[p]["200"] += n * (1 - ERR_FRACTION)
                else:
                    counters[p]["200"] += n


def control_loop():
    last_raw = None
    while True:
        try:
            with open(state_file, "r", encoding="utf-8") as f:
                raw = f.read()
            if raw != last_raw:
                new = json.loads(raw)["pods"]
                last_raw = raw
                for p in PODS:
                    ns = {"fault": bool(new[p]["fault"]), "telemetry": new[p]["telemetry"]}
                    with lock:
                        old = dict(state[p])
                        state[p] = ns
                    if ns != old:
                        log(f"{p}: {old} -> {ns}")
                    if ns["telemetry"] == "down" and p in servers:
                        stop_server(p)
                    elif ns["telemetry"] != "down" and p not in servers:
                        start_server(p)
        except (OSError, ValueError, KeyError) as e:
            pass
        time.sleep(0.2)


if __name__ == "__main__":
    log(f"exporters starting, pid={os.getpid()}, state_file={state_file}")
    threading.Thread(target=serving_loop, daemon=True).start()
    control_loop()
