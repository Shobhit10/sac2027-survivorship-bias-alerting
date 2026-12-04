#!/usr/bin/env python3
"""Alertmanager webhook recorder (v2c live study). Runs in the per-app Prometheus pod next to Alertmanager.

POST /hook          Alertmanager webhook (send_resolved: true); the body is stored verbatim with the receive time
GET  /since?t=EPOCH every stored notification received at or after EPOCH, as JSON lines {"recv": t, "body": {...}}
GET  /healthz
The store is an append-only JSONL file on the pod's emptyDir (survives container restarts) plus an in-memory index.
"""
import json
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PATH = os.environ.get("STORE", "/data/notifications.jsonl")
PORT = int(os.environ.get("PORT", "9099"))
LOCK = threading.Lock()


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, code, body, ctype="application/json"):
        b = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_POST(self):
        if not self.path.startswith("/hook"):
            return self._send(404, "{}")
        n = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(n).decode("utf-8", "replace")
        t = time.time()
        try:
            body = json.loads(raw)
        except Exception:
            body = {"_unparsed": raw[:5000]}
        with LOCK:
            with open(PATH, "a", encoding="utf-8") as f:
                f.write(json.dumps({"recv": round(t, 3), "body": body}) + "\n")
        return self._send(200, '{"ok":true}')

    def do_GET(self):
        p, _, q = self.path.partition("?")
        if p == "/healthz":
            return self._send(200, "ok\n", "text/plain")
        if p == "/since":
            t0 = float(dict(x.split("=", 1) for x in q.split("&") if "=" in x).get("t", "0"))
            out = []
            with LOCK:
                if os.path.exists(PATH):
                    with open(PATH, encoding="utf-8") as f:
                        for line in f:
                            try:
                                if json.loads(line)["recv"] >= t0:
                                    out.append(line.rstrip("\n"))
                            except Exception:
                                pass
            return self._send(200, "\n".join(out) + ("\n" if out else ""), "application/x-ndjson")
        return self._send(404, "{}")


if __name__ == "__main__":
    os.makedirs(os.path.dirname(PATH), exist_ok=True)
    ThreadingHTTPServer(("0.0.0.0", PORT), H).serve_forever()
