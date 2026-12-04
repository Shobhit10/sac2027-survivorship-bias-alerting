"""Independent ground-truth probe: synthetic users calling the 4 catalogue replicas (client-side measurement).

Sends RATE requests/s, round-robin over the pods' /work endpoints (each request in its own worker thread),
and appends one JSON line per completed request: {"t": send epoch, "pod", "ms": client-observed latency, "ok"}.
It never talks to Prometheus, Alertmanager or Alerta; it measures the user-facing SLI directly.
"""
import http.client
import json
import os
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import PODS  # noqa: E402

RATE = 8.0           # requests per second in total (2 per pod)
TIMEOUT_S = 5.0

out_path = sys.argv[1]
lock = threading.Lock()
buf = []


def one(pod, port):
    t = time.time()
    t0 = time.perf_counter()
    ok = False
    try:
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=TIMEOUT_S)
        c.request("GET", "/work")
        r = c.getresponse()
        r.read()
        ok = r.status == 200
        c.close()
    except Exception:
        ok = False
    ms = (time.perf_counter() - t0) * 1000.0
    with lock:
        buf.append({"t": round(t, 3), "pod": pod, "ms": round(ms, 2), "ok": ok})


def flusher():
    while True:
        time.sleep(1.0)
        with lock:
            items = buf[:]
            buf.clear()
        if items:
            with open(out_path, "a", encoding="utf-8") as f:
                for it in items:
                    f.write(json.dumps(it) + "\n")


if __name__ == "__main__":
    threading.Thread(target=flusher, daemon=True).start()
    pods = list(PODS.items())
    ex = ThreadPoolExecutor(max_workers=64)
    i = 0
    nxt = time.perf_counter()
    while True:
        pod, port = pods[i % len(pods)]
        ex.submit(one, pod, port)
        i += 1
        nxt += 1.0 / RATE
        d = nxt - time.perf_counter()
        if d > 0:
            time.sleep(d)
        else:
            nxt = time.perf_counter()
