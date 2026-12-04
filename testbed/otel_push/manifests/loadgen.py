"""Paced load generator for ps-otel/shipping, instrumented with the official OpenTelemetry Python SDK.

Client-side evidence (the source-reported control): opentelemetry-instrumentation-requests emits
http.client.request.duration (stable HTTP semconv via OTEL_SEMCONV_STABILITY_OPT_IN=http), pushed by OTLP/HTTP to the
same collector, from this pod (not from the shipping replicas). Each request opens a new connection (Connection: close),
so kube-proxy balances per request, as Istio LEAST_REQUEST did per request in the main study.
"""
import json
import os
import random
import sys
import threading
import time

import requests
from opentelemetry import metrics
from opentelemetry.exporter.otlp.proto.http.metric_exporter import OTLPMetricExporter
from opentelemetry.instrumentation.requests import RequestsInstrumentor
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import PeriodicExportingMetricReader
from opentelemetry.sdk.resources import Resource

URL = os.environ.get("TARGET_URL", "http://shipping:8080/get-quote")
THREADS = int(os.environ.get("THREADS", "10"))
PERIOD = float(os.environ.get("PERIOD_S", "0.5"))
BODY = {"items": [{"productId": "OLJCESPC7Z", "quantity": 2}]}

reader = PeriodicExportingMetricReader(OTLPMetricExporter())  # interval: OTEL_METRIC_EXPORT_INTERVAL
provider = MeterProvider(resource=Resource.create(), metric_readers=[reader])
metrics.set_meter_provider(provider)
RequestsInstrumentor().instrument(meter_provider=provider)

lock = threading.Lock()
stats = {}


def worker():
    nxt = time.time() + random.random() * PERIOD
    while True:
        d = nxt - time.time()
        if d > 0:
            time.sleep(d)
        nxt = max(nxt + PERIOD, time.time())
        t0 = time.time()
        try:
            r = requests.post(URL, json=BODY, timeout=10, headers={"Connection": "close"})
            k = str(r.status_code)
        except Exception as e:  # noqa: BLE001
            k = "exc:" + type(e).__name__
        dt = time.time() - t0
        with lock:
            s = stats.setdefault(k, [0, 0.0, 0.0])
            s[0] += 1
            s[1] += dt
            s[2] = max(s[2], dt)


for _ in range(THREADS):
    threading.Thread(target=worker, daemon=True).start()

print(json.dumps({"start": time.time(), "url": URL, "threads": THREADS, "period_s": PERIOD}), flush=True)
while True:
    time.sleep(30)
    with lock:
        snap = {k: {"n": v[0], "mean_s": round(v[1] / v[0], 4), "max_s": round(v[2], 4)} for k, v in stats.items()}
        stats.clear()
    print(json.dumps({"ts": round(time.time(), 1), "window_s": 30, "by_status": snap}), flush=True)
    sys.stdout.flush()
