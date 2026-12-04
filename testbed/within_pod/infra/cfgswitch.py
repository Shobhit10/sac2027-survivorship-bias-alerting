#!/usr/bin/env python3
"""cfgswitch: toggles the within-pod loss on the STUDY Prometheus (live within-pod study, PROTOCOL.md section 4).

Runs as a helper container in the monitor pod. The Prometheus config file is /etc/prometheus/live/prometheus.yml
(emptyDir, written only by this helper and by the init container); BASE is the ConfigMap copy. The loss is an
ingestion-time metric_relabel `drop` of the slow (faulty) pods' destination-reported bucket series with le > 150 ms,
inserted at the marker line of the istio job's metric_relabel_configs, activated by POST /-/reload (lifecycle API).

  POST /drop    {"pods": [..], "ttl_s": N, "nonce": ".."}  -> write drop config, reload, verify via /api/v1/status/config
  POST /restore {}                                          -> write BASE, reload, verify the drop rule is gone
  GET  /state                                               -> mode, pods, since, sha256 of the live file, history
Self-limiting: an active drop is restored automatically after ttl_s (default 1200 s, max 3600 s).
"""
import hashlib
import http.server
import json
import os
import re
import threading
import time
import urllib.request

BASE = os.environ.get("BASE", "/etc/prometheus/cfg/prometheus.yml")
LIVE = os.environ.get("LIVE", "/etc/prometheus/live/prometheus.yml")
PROM = os.environ.get("PROM", "http://127.0.0.1:9090")
PORT = int(os.environ.get("PORT", "9097"))
MARKER = "  # WP_DROP_MARKER"
LE_RX = os.environ.get("LE_RX", r"(250|500|1000|2500|5000|10000|30000|60000|300000|600000|1800000|3600000)(\.0)?"
                                r"|1\.8e\+06|3\.6e\+06|\+Inf")
POD_RX = re.compile(r"^[a-z0-9]([-a-z0-9]*[a-z0-9])?$")
LOCK = threading.Lock()
STATE = {"mode": "base", "pods": [], "since": time.time(), "nonce": None, "ttl_until": None, "history": []}


def sha(b):
    return hashlib.sha256(b).hexdigest()


def drop_rule(pods):
    return ("  - source_labels: [__name__, pod, le]\n"
            f"    regex: 'istio_request_duration_milliseconds_bucket;({'|'.join(pods)});({LE_RX})'\n"
            "    action: drop\n")


def render(pods):
    base = open(BASE, encoding="utf-8").read()
    assert base.count(MARKER + "\n") == 1, "marker"
    if not pods:
        return base
    return base.replace(MARKER + "\n", MARKER + "\n" + drop_rule(pods), 1)


def call(method, url, timeout=30):
    req = urllib.request.Request(url, method=method, data=b"" if method == "POST" else None)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read().decode(errors="replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode(errors="replace")
    except Exception as e:  # noqa: BLE001
        return -1, repr(e)


def apply(pods, nonce=None, ttl_s=None):
    text = render(pods)
    t_write = time.time()
    tmp = LIVE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, LIVE)
    code, body = call("POST", PROM + "/-/reload")
    t_reload = time.time()
    c2, cfg = call("GET", PROM + "/api/v1/status/config")
    try:
        yml = json.loads(cfg)["data"]["yaml"]
    except Exception:  # noqa: BLE001
        yml = ""
    present = all(p in yml for p in pods) and "istio_request_duration_milliseconds_bucket;(" in yml
    absent = "istio_request_duration_milliseconds_bucket;(" not in yml
    ok = code == 200 and (present if pods else absent)
    rec = {"t_write": t_write, "t_reload_ok": t_reload, "reload_code": code, "reload_body": body[:300],
           "mode": "drop" if pods else "base", "pods": list(pods), "nonce": nonce, "ttl_s": ttl_s,
           "live_sha256": sha(text.encode()), "verified_in_running_config": ok, "config_code": c2}
    if ok:
        STATE.update(mode=rec["mode"], pods=list(pods), since=t_reload, nonce=nonce,
                     ttl_until=(t_reload + ttl_s) if pods else None)
    STATE["history"] = (STATE["history"] + [rec])[-200:]
    print(json.dumps(rec), flush=True)
    return ok, rec


def watchdog():
    while True:
        time.sleep(5)
        with LOCK:
            if STATE["mode"] == "drop" and STATE["ttl_until"] and time.time() > STATE["ttl_until"]:
                ok, rec = apply([], nonce="ttl-expired")
                rec["watchdog"] = True


class H(http.server.BaseHTTPRequestHandler):
    def _send(self, code, obj):
        b = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def log_message(self, *a):
        pass

    def do_GET(self):
        if self.path.startswith("/healthz"):
            return self._send(200, {"ok": True})
        if self.path.startswith("/state"):
            with LOCK:
                live = open(LIVE, "rb").read() if os.path.exists(LIVE) else b""
                return self._send(200, {**STATE, "live_sha256": sha(live), "base_sha256": sha(open(BASE, "rb").read()),
                                        "now": time.time()})
        self._send(404, {"error": "not found"})

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        try:
            body = json.loads(self.rfile.read(n) or b"{}")
        except Exception:  # noqa: BLE001
            return self._send(400, {"error": "bad json"})
        with LOCK:
            if self.path.startswith("/drop"):
                pods = body.get("pods") or []
                if not (1 <= len(pods) <= 4 and all(isinstance(p, str) and POD_RX.match(p) for p in pods)):
                    return self._send(400, {"error": "pods"})
                ttl = max(60, min(3600, int(body.get("ttl_s") or 1200)))
                ok, rec = apply(sorted(pods), nonce=body.get("nonce"), ttl_s=ttl)
                return self._send(200 if ok else 500, {"ok": ok, **rec})
            if self.path.startswith("/restore"):
                ok, rec = apply([], nonce=body.get("nonce"))
                return self._send(200 if ok else 500, {"ok": ok, **rec})
        self._send(404, {"error": "not found"})


def main():
    if not os.path.exists(LIVE):
        with open(LIVE, "w", encoding="utf-8") as f:
            f.write(render([]))
    elif open(LIVE, "rb").read() != render([]).encode():
        apply([], nonce="startup-restore")      # helper restarted while a drop was active: fail safe to BASE
    threading.Thread(target=watchdog, daemon=True).start()
    http.server.ThreadingHTTPServer(("0.0.0.0", PORT), H).serve_forever()


if __name__ == "__main__":
    main()
