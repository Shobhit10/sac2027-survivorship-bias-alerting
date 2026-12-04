#!/usr/bin/env python3
"""Evaluation-pause helper for condition S (container in the per-app Prometheus pod; shareProcessNamespace: true;
same UID as Prometheus, so no capability is needed to signal it).

The driver writes an absolute epoch into /pause/until through GET /pause?until=EPOCH on this helper's port (9098).
While now < until the Prometheus process is kept SIGSTOPped (no scrapes, no rule evaluations); otherwise it is
SIGCONTed every second. Self-limiting: a pause ending more than MAX_S (300 s) in the future is refused, and the
loop resumes Prometheus as soon as the deadline passes even if the driver is gone. GET /state reports the log.
"""
import json
import os
import signal
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

MAX_S = 300
UNTIL = {"t": 0.0}
LOG = []
LOCK = threading.Lock()


def log(ev, **kw):
    rec = {"t": round(time.time(), 3), "ev": ev, **kw}
    with LOCK:
        LOG.append(rec)
        del LOG[:-500]
    print(json.dumps(rec), flush=True)


def prom_pid():
    for d in os.listdir("/proc"):
        if not d.isdigit():
            continue
        try:
            with open(f"/proc/{d}/cmdline", "rb") as f:
                argv = f.read().split(b"\0")
        except OSError:
            continue
        if argv and argv[0].endswith(b"prometheus") and any(a.startswith(b"--config.file") for a in argv):
            return int(d)
    return None


def loop():
    stopped = None
    while True:
        pid = prom_pid()
        now = time.time()
        with LOCK:
            until = UNTIL["t"]
        if pid and now < until:
            if stopped != pid:
                os.kill(pid, signal.SIGSTOP)
                stopped = pid
                log("stopped", pid=pid, until=until)
        else:
            if pid:
                try:
                    os.kill(pid, signal.SIGCONT)
                except OSError:
                    pass
            if stopped:
                log("continued", pid=pid)
                stopped = None
                with LOCK:
                    UNTIL["t"] = 0.0
        time.sleep(0.5)


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, code, obj):
        b = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        p, _, q = self.path.partition("?")
        args = dict(x.split("=", 1) for x in q.split("&") if "=" in x)
        if p == "/pause":
            try:
                until = float(args["until"])
            except Exception:
                return self._send(400, {"error": "until"})
            now = time.time()
            if until > now + MAX_S:
                log("pause_refused", until=until)
                return self._send(400, {"error": "too long", "max_s": MAX_S})
            with LOCK:
                UNTIL["t"] = until
            log("pause_set", until=until, from_=self.client_address[0])
            return self._send(200, {"ok": True, "until": until})
        if p == "/state":
            with LOCK:
                return self._send(200, {"now": time.time(), "until": UNTIL["t"], "log": LOG[-100:],
                                        "prom_pid": prom_pid()})
        if p == "/healthz":
            return self._send(200, {"ok": True})
        return self._send(404, {})


if __name__ == "__main__":
    threading.Thread(target=loop, daemon=True).start()
    log("pauser_start", max_s=MAX_S)
    ThreadingHTTPServer(("0.0.0.0", int(os.environ.get("PORT", "9098"))), H).serve_forever()
