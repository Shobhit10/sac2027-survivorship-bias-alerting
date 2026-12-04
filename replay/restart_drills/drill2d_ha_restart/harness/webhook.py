"""Drill 2b webhook receiver: logs every Alertmanager notification (receipt time, receiver path, group status, and
per alert: alertname, status, startsAt, endsAt, drill_proc). 127.0.0.1 only.

  python -B webhook.py --port 19441 --log ..\\runs\\webhook.jsonl
"""
import argparse
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

LOCK = threading.Lock()


def make_handler(log_path):
    class H(BaseHTTPRequestHandler):
        def do_POST(self):
            t = time.time()
            n = int(self.headers.get("Content-Length", "0") or 0)
            body = self.rfile.read(n)
            try:
                d = json.loads(body)
            except Exception as e:
                d = {"parse_error": repr(e), "raw": body[:500].decode("utf-8", "replace")}
            rec = {"t": t, "path": self.path, "status": d.get("status"), "groupKey": d.get("groupKey"),
                   "groupLabels": d.get("groupLabels"), "externalURL": d.get("externalURL"),
                   "alerts": [{"alertname": a.get("labels", {}).get("alertname"), "status": a.get("status"),
                               "startsAt": a.get("startsAt"), "endsAt": a.get("endsAt"),
                               "unit": a.get("labels", {}).get("drill_unit"),
                               "replica": a.get("labels", {}).get("replica"),
                               "fingerprint": a.get("fingerprint")} for a in d.get("alerts", [])]}
            with LOCK:
                with open(log_path, "a") as f:
                    f.write(json.dumps(rec) + "\n")
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"ok")

        def do_GET(self):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"ok")

        def log_message(self, *a):
            pass
    return H


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, required=True)
    ap.add_argument("--log", required=True)
    a = ap.parse_args()
    ThreadingHTTPServer(("127.0.0.1", a.port), make_handler(a.log)).serve_forever()


if __name__ == "__main__":
    main()
