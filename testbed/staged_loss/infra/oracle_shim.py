#!/usr/bin/env python3
"""Membership-oracle shim for the v2c live study (runs next to kube-state-metrics in pod v2c-oracle, ns ps-v2c).

It polls the co-located kube-state-metrics (KSM v2.19.1, --resources=pods, --namespaces=sock-shop,boutique) every
POLL_S seconds and serves, per application namespace, the KSM exposition filtered to that namespace:

  GET  /ns/<namespace>/metrics   scraped by that app's dedicated Prometheus as job "kube-state-metrics" (30 s)
  GET  /mode                     current mode per namespace + the mode-change log
  POST /mode  {"ns": ..., "mode": normal|lag|outage|shrink, "lag_s": L, "drop_pods": [...], "ttl_s": T}
  GET  /healthz

Modes (the oracle stress conditions O1-O3 of the protocol; `normal` everywhere else):
  normal  latest KSM snapshot (age <= POLL_S) for that namespace
  lag     the newest snapshot that is at least lag_s old (O1: the inventory lags reality by lag_s)
  outage  HTTP 503 (O2: the inventory is unavailable -> up{job="kube-state-metrics"} = 0)
  shrink  latest snapshot without every series whose pod label is in drop_pods (O3: silent shrink: the inventory
          drops pods that still exist, are Ready and serve)
Safety: every non-normal mode carries a TTL (default 1800 s, max 3600 s); when it expires the shim reverts that
namespace to `normal` by itself and logs it. A KSM fetch failure is served as 503 (never as an empty inventory).
"""
import collections
import json
import os
import sys
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

KSM = os.environ.get("KSM_URL", "http://127.0.0.1:8080/metrics")
PORT = int(os.environ.get("PORT", "9100"))
POLL_S = float(os.environ.get("POLL_S", "2"))
KEEP_S = 1200
NAMESPACES = os.environ.get("NAMESPACES", "sock-shop,boutique").split(",")
MAX_TTL = 3600

LOCK = threading.Lock()
SNAPS = collections.deque()             # (fetch_time, text or None)
MODES = {ns: {"mode": "normal"} for ns in NAMESPACES}
LOG = []


def log(ev, **kw):
    rec = {"t": round(time.time(), 3), "ev": ev, **kw}
    LOG.append(rec)
    del LOG[:-2000]
    print(json.dumps(rec), flush=True)


def poller():
    while True:
        t = time.time()
        try:
            with urllib.request.urlopen(KSM, timeout=10) as r:
                txt = r.read().decode("utf-8", "replace")
        except Exception as e:
            txt = None
            log("ksm_fetch_error", err=repr(e)[:200])
        with LOCK:
            SNAPS.append((t, txt))
            while SNAPS and SNAPS[0][0] < t - KEEP_S:
                SNAPS.popleft()
        time.sleep(max(0.2, POLL_S - (time.time() - t)))


def expire_modes():
    now = time.time()
    for ns, m in MODES.items():
        if m["mode"] != "normal" and now >= m.get("until", 0):
            log("mode_expired", ns=ns, was=m)
            MODES[ns] = {"mode": "normal"}


def label(line, key):
    i = line.find(key + '="')
    if i < 0:
        return None
    j = line.find('"', i + len(key) + 2)
    return line[i + len(key) + 2:j]


def filtered(txt, ns, drop=()):
    out, fam_lines = [], []
    for line in txt.splitlines():
        if line.startswith("#"):
            fam_lines.append(line)
            continue
        if not line.strip():
            continue
        if label(line, "namespace") != ns:
            continue
        if drop and label(line, "pod") in drop:
            continue
        name = line.split("{", 1)[0].split(" ", 1)[0]
        for h in fam_lines:
            if h.split(" ")[2:3] == [name]:
                out.append(h)
        fam_lines = [h for h in fam_lines if h.split(" ")[2:3] != [name]]
        out.append(line)
    return "\n".join(out) + "\n"


def serve_ns(ns):
    with LOCK:
        expire_modes()
        m = dict(MODES.get(ns, {"mode": "normal"}))
        snaps = list(SNAPS)
    if ns not in MODES:
        return 404, "unknown namespace\n"
    if m["mode"] == "outage":
        return 503, "oracle outage (stress mode O2)\n"
    if not snaps:
        return 503, "no snapshot yet\n"
    now = time.time()
    if m["mode"] == "lag":
        old = [s for s in snaps if s[0] <= now - m["lag_s"]]
        t, txt = old[-1] if old else snaps[0]
    else:
        t, txt = snaps[-1]
        if now - t > max(10.0, 5 * POLL_S):
            return 503, "stale snapshot\n"
    if txt is None:
        return 503, "kube-state-metrics fetch failed\n"
    drop = set(m.get("drop_pods", [])) if m["mode"] == "shrink" else ()
    return 200, filtered(txt, ns, drop)


class H(BaseHTTPRequestHandler):
    def _send(self, code, body, ctype="text/plain; version=0.0.4"):
        b = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def log_message(self, *a):
        pass

    def do_GET(self):
        p = self.path.split("?", 1)[0]
        if p == "/healthz":
            return self._send(200, "ok\n")
        if p == "/mode":
            with LOCK:
                expire_modes()
                body = json.dumps({"now": time.time(), "modes": MODES, "log": LOG[-200:],
                                   "snapshots": len(SNAPS)})
            return self._send(200, body, "application/json")
        parts = p.strip("/").split("/")
        if len(parts) == 3 and parts[0] == "ns" and parts[2] == "metrics":
            code, body = serve_ns(parts[1])
            return self._send(code, body)
        return self._send(404, "not found\n")

    def do_POST(self):
        if self.path.split("?", 1)[0] != "/mode":
            return self._send(404, "not found\n")
        try:
            n = int(self.headers.get("Content-Length", "0"))
            req = json.loads(self.rfile.read(n).decode())
            ns, mode = req["ns"], req["mode"]
            assert ns in MODES and mode in ("normal", "lag", "outage", "shrink")
            new = {"mode": mode}
            if mode != "normal":
                ttl = min(float(req.get("ttl_s", 1800)), MAX_TTL)
                new.update(since=time.time(), until=time.time() + ttl, ttl_s=ttl)
            if mode == "lag":
                new["lag_s"] = float(req["lag_s"])
                assert 0 < new["lag_s"] <= 900
            if mode == "shrink":
                new["drop_pods"] = [str(x) for x in req["drop_pods"]]
                assert new["drop_pods"]
        except Exception as e:
            return self._send(400, json.dumps({"error": repr(e)}), "application/json")
        with LOCK:
            old = MODES[ns]
            MODES[ns] = new
            log("mode_set", ns=ns, old=old, new=new, by=self.client_address[0])
            body = json.dumps({"ok": True, "ns": ns, "mode": new})
        return self._send(200, body, "application/json")


def main():
    threading.Thread(target=poller, daemon=True).start()
    log("start", ksm=KSM, port=PORT, namespaces=NAMESPACES, poll_s=POLL_S, python=sys.version.split()[0])
    ThreadingHTTPServer(("0.0.0.0", PORT), H).serve_forever()


if __name__ == "__main__":
    main()
