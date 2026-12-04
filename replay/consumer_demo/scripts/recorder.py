"""Capture every Alertmanager webhook notification (second webhook_config of the same receiver as Alerta).

Appends {"recv": epoch, "payload": <Alertmanager webhook JSON>} per POST to the output JSONL file.
"""
import json
import os
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import PORTS  # noqa: E402

out_path = sys.argv[1]


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_POST(self):
        t = time.time()
        n = int(self.headers.get("Content-Length", "0") or 0)
        body = self.rfile.read(n)
        try:
            payload = json.loads(body)
        except ValueError:
            payload = {"raw": body.decode("utf-8", "replace")}
        with open(out_path, "a", encoding="utf-8") as f:
            f.write(json.dumps({"recv": round(t, 3), "path": self.path, "payload": payload}) + "\n")
        self.send_response(200)
        self.send_header("Content-Length", "0")
        self.end_headers()


if __name__ == "__main__":
    ThreadingHTTPServer(("127.0.0.1", PORTS["recorder"]), H).serve_forever()
