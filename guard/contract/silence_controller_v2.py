"""G-guard v2 copy of the silence-safe controller (original: ../controller/silence_controller.py, unchanged).

Only change: (b) below reads sufficiency and condition in one query at one pinned instant (cfg settle_s).

Silence-safe external recovery controller (Paper S, RQ5 prototype; report: CONTROLLER_REPORT.md).

Closes the gaps of the in-rule PromQL latch (../live/LATCH_LIVE_REPORT.md L9, L10c, L12; FORMAL_MODEL.md §0c
A25-A27): the latch state lives in a durable file, not in the TSDB lookback; keys are alertname + key labels
(no rule-group name, no ALERTS series); HA replicas are merged. Per poll and per watched rule:
  (a) firing keys are read from every Prometheus (/api/v1/alerts) and optional Alertmanager (/api/v2/alerts)
      source; a key that fired at ANY source is HELD (HA merge = union, durable);
  (b) the rule's sufficiency expression (explicit 0/1 per key) and its condition are evaluated on every
      Prometheus through /api/v1/query; an unreachable replica abstains;
  (c) ok = (some replica: suff == 1 and not cond) and (no replica: cond true or alert firing); a held key is
      released only after ok held at every poll for hold_s = M*D with no sampling gap > max_gap_s and no
      backward clock step (window coverage); otherwise the countdown restarts;
  (d) while held and no replica is sufficient, <alertname>_unknown (severity=info) is asserted;
  (e) held keys are re-asserted to every target Alertmanager (POST /api/v2/alerts, the source's labels, endsAt =
      AM time + ttl_s, AM time from the HTTP Date header). An alert that another writer resolved while our own
      assertion was still valid is not re-opened ("yield"; emit_as mode, where the controller is the sole writer,
      always re-opens). On release an explicit resolve is sent.
  python silence_controller.py --config cfg.json [--once | --release KEY]
"""
import argparse
import email.utils
import json
import os
import threading
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

MARK = "silence_controller"


def iso(t):
    return datetime.fromtimestamp(t, timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def fp(labels):
    return tuple(sorted(labels.items()))


class HttpTransport:
    def _do(self, req, timeout):
        with urllib.request.urlopen(req, timeout=timeout) as r:
            body = r.read()
            return (json.loads(body) if body.strip() else None), dict(r.headers)

    def get(self, url, params=None, timeout=4.0):
        return self._do(urllib.request.Request(url + ("?" + urllib.parse.urlencode(params) if params else "")), timeout)

    def post(self, url, body, timeout=4.0):
        return self._do(urllib.request.Request(url, data=json.dumps(body).encode(), method="POST",
                                               headers={"Content-Type": "application/json"}), timeout)


class Controller:
    def __init__(self, cfg, transport=None, clock=time.time):
        self.cfg, self.http, self.clock = cfg, transport or HttpTransport(), clock
        self.poll_s = cfg.get("poll_s", 5.0)
        self.max_gap = cfg.get("max_gap_s", 3 * self.poll_s)
        self.ttl = cfg.get("ttl_s", 120.0)
        self.settle = cfg.get("settle_s", 5.0)
        self.rules = {r["alertname"]: r for r in cfg["rules"]}
        self.offset = {}                      # Alertmanager clock - local clock, per Alertmanager
        self.lock = threading.Lock()
        try:
            with open(cfg["state_file"], encoding="utf-8") as f:
                self.state = json.load(f)
        except FileNotFoundError:
            self.state = {"keys": {}, "sources": {}, "last_poll": None}

    # ---------------------------------------------------------------- persistence and log
    def _save(self):
        path = self.cfg["state_file"]
        for i in range(20):                   # Windows: a reader may hold the target open for a moment
            try:
                with open(path + ".tmp", "w", encoding="utf-8") as f:
                    json.dump(self.state, f, indent=1, sort_keys=True)
                    f.flush()
                    os.fsync(f.fileno())
                os.replace(path + ".tmp", path)
                return
            except PermissionError:
                time.sleep(0.05 * (i + 1))
        raise RuntimeError("state file not writable")

    def _log(self, ev, **kw):
        if self.cfg.get("log_file"):
            with open(self.cfg["log_file"], "a", encoding="utf-8") as f:
                f.write(json.dumps({"t": round(self.clock(), 3), "ev": ev, **kw}) + "\n")

    # ---------------------------------------------------------------- sources
    def key_of(self, rule, labels):
        return rule["alertname"] + "|" + ",".join(f"{k}={labels.get(k, '')}" for k in rule["key"])

    def _query(self, url, expr, at=None):
        params = {"query": expr}
        if at is not None:
            params["time"] = f"{at:.3f}"
        r, _ = self.http.get(url + "/api/v1/query", params)
        if not r or r.get("status") != "success":
            raise RuntimeError(f"query failed: {r}")
        return r["data"]["result"]

    def _read_prom(self, url, rule):
        try:
            alerts, _ = self.http.get(url + "/api/v1/alerts")
            firing = {self.key_of(rule, a["labels"]): a for a in alerts["data"]["alerts"]
                      if a["labels"].get("alertname") == rule["alertname"] and a.get("state") == "firing"}
            # v2 (G-guard): sufficiency and condition in ONE query at ONE pinned instant T of one replica.
            # T = now - settle, settle >= scrape timeout + rule-eval slack, so samples stamped <= T are committed.
            at = self.clock() - self.settle
            both = (f'label_replace(({rule["suff"]}), "gq", "s", "", "") '
                    f'or label_replace(({rule["cond"]}), "gq", "c", "", "")')
            res = self._query(url, both, at)
            suff = {self.key_of(rule, s["metric"]): float(s["value"][1]) for s in res if s["metric"].get("gq") == "s"}
            cond = {self.key_of(rule, s["metric"]) for s in res if s["metric"].get("gq") == "c"}
            if any(abs(float(s["value"][0]) - at) > 0.002 for s in res):
                raise RuntimeError("answer not evaluated at the pinned instant")
            return {"src": url, "up": True, "firing": firing, "suff": suff, "cond": cond, "at": at}
        except Exception as e:  # unreachable, restarting or failing replica: abstains
            return {"src": url, "up": False, "firing": {}, "suff": {}, "cond": set(), "err": repr(e)[:200]}

    def _read_am(self, url, rule):
        try:
            items, _ = self.http.get(url + "/api/v2/alerts", {"filter": f'alertname="{rule["alertname"]}"'})
            return {"src": url, "up": True, "suff": {}, "cond": set(),
                    "firing": {self.key_of(rule, a["labels"]): a for a in items      # never feed on our own posts
                               if a["labels"].get("alertname") == rule["alertname"]
                               and MARK not in (a.get("annotations") or {})}}
        except Exception as e:
            return {"src": url, "up": False, "firing": {}, "suff": {}, "cond": set(), "err": repr(e)[:200]}

    # ---------------------------------------------------------------- Alertmanager side
    def _skew(self, am, headers, t0):
        d = (headers or {}).get("Date") or (headers or {}).get("date")
        if d:
            off = email.utils.parsedate_to_datetime(d).timestamp() - (t0 + self.clock()) / 2
            self.offset[am] = off if abs(off) > 2 else 0.0   # Date has 1 s resolution

    def _am_active(self, am):
        t0 = self.clock()
        try:
            items, h = self.http.get(am + "/api/v2/alerts")
            self._skew(am, h, t0)
            return {fp(a["labels"]) for a in items}
        except Exception as e:
            self._log("am_error", am=am, err=repr(e)[:200])
            return None

    def _post(self, am, body):
        t0 = self.clock()
        try:
            _, h = self.http.post(am + "/api/v2/alerts", body)
            self._skew(am, h, t0)
            return True
        except Exception as e:
            self._log("post_error", am=am, err=repr(e)[:200])
            return False

    def _labels(self, ks, unknown=False):
        rule = self.rules[ks["rule"]]
        if unknown:
            lb = {k: ks["labels"].get(k, "") for k in rule["key"]}
            lb.update(alertname=rule.get("unknown_as", rule["alertname"] + "_unknown"), severity="info")
            return lb
        return dict(ks["labels"], **({"alertname": rule["emit_as"]} if rule.get("emit_as") else {}))

    def _body(self, am, labels, ks, end, status):
        off = self.offset.get(am, 0.0)
        return {"labels": labels, "annotations": dict(ks.get("annotations", {}), **{MARK: status}),
                "startsAt": iso(ks["held_since"] + off), "endsAt": iso(end + off)}

    def _emit(self, k, ks, active, now):
        rule = self.rules[ks["rule"]]
        for am, act in active.items():
            body, lb = [], self._labels(ks)
            last = ks["posted"].get(am)
            may_open = bool(rule.get("emit_as")) or (am not in ks["yielded"] and
                                                     (last is None or now - last >= self.ttl - self.poll_s))
            if act is None or fp(lb) in act or may_open:
                body.append(self._body(am, lb, ks, now + self.ttl, ks["status"]))
                ks["yielded"].pop(am, None)
            elif am not in ks["yielded"]:
                ks["yielded"][am] = now
                self._log("yield", key=k, am=am, why="resolved by another writer while our assertion was valid")
            if ks["status"] == "unknown" or ks["unknown_posted"]:
                end = now + self.ttl if ks["status"] == "unknown" else now
                body.append(self._body(am, self._labels(ks, True), ks, end, ks["status"]))
            if body and self._post(am, body) and any(b["labels"] == lb for b in body):
                ks["posted"][am] = now
        ks["unknown_posted"] = ks["status"] == "unknown"

    def release(self, k, why="operator"):
        ks, now = self.state["keys"].pop(k), self.clock()
        for am in self.cfg.get("alertmanagers", []):
            self._am_active(am)
            self._post(am, [self._body(am, self._labels(ks, u), ks, now, "released")
                            for u in ([False, True] if ks["unknown_posted"] else [False])])
        self._log("released", key=k, why=why, held_s=round(now - ks["held_since"], 1))

    # ---------------------------------------------------------------- one poll
    def poll(self):
        with self.lock:
            now = self.clock()
            for rule in self.cfg["rules"]:
                self._poll_rule(rule, now)
            self.state["last_poll"] = now
            self._save()

    def _poll_rule(self, rule, now):
        keys, name = self.state["keys"], rule["alertname"]
        views = [self._read_prom(u, rule) for u in self.cfg.get("prometheus", [])]
        srcs = views + [self._read_am(u, rule) for u in self.cfg.get("alert_sources_am", [])]
        for v in srcs:
            if self.state["sources"].get(v["src"]) != int(v["up"]):
                self._log("source_up" if v["up"] else "source_down", src=v["src"], err=v.get("err"))
            self.state["sources"][v["src"]] = int(v["up"])
            for k, a in v["firing"].items():
                if k not in keys:
                    keys[k] = {"rule": name, "labels": a["labels"], "annotations": a.get("annotations") or {},
                               "held_since": now, "ok_since": None, "last_t": None, "status": "firing",
                               "unknown_posted": False, "posted": {}, "yielded": {}, "disagree": False}
                    self._log("held", key=k, src=v["src"])
        held = [k for k, ks in keys.items() if ks["rule"] == name]
        if not held:
            return
        up = [v for v in views if v["up"]]
        active = {am: self._am_active(am) for am in self.cfg.get("alertmanagers", [])}
        for k in held:
            ks = keys[k]
            firing_at = [v["src"] for v in srcs if k in v["firing"]]
            suff = any(v["suff"].get(k) == 1 for v in up)
            ok = suff and not firing_at and not any(k in v["cond"] for v in up)
            gap = ks["last_t"] is None or not 0 <= now - ks["last_t"] <= self.max_gap
            if not ok:
                ks["ok_since"] = None
            elif ks["ok_since"] is None or gap:
                ks["ok_since"] = now
            ks["last_t"] = now
            dis = bool(firing_at) and any(k not in v["firing"] for v in up)
            if dis != ks["disagree"]:
                self._log("disagreement" if dis else "agreement", key=k, firing_at=firing_at)
            ks["disagree"] = dis
            if ok and now - ks["ok_since"] >= rule.get("hold_s", 90):
                self.release(k, "guarded: ok for hold_s with coverage")
                continue
            status = "countdown" if ok else ("unknown" if not suff else "firing")
            if status != ks["status"]:
                self._log("status", key=k, old=ks["status"], new=status)
            ks["status"] = status
            self._emit(k, ks, active, now)

    # ---------------------------------------------------------------- self-monitoring
    def metrics(self):
        with self.lock:
            out = [f"silence_controller_last_poll_timestamp_seconds {self.state.get('last_poll') or 0}"]
            out += [f'silence_controller_source_up{{source="{s}"}} {u}' for s, u in self.state["sources"].items()]
            for ks in self.state["keys"].values():
                lab = ",".join(f'{k}="{ks["labels"].get(k, "")}"' for k in ["alertname"] + self.rules[ks["rule"]]["key"])
                out += [f"silence_controller_held{{{lab}}} 1",
                        f"silence_controller_unknown{{{lab}}} {int(ks['status'] == 'unknown')}",
                        f"silence_controller_disagreement{{{lab}}} {int(ks['disagree'])}"]
        return "\n".join(out) + "\n"


def serve_metrics(ctl, listen):
    host, port = listen.rsplit(":", 1)

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            body = ctl.metrics().encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; version=0.0.4")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    srv = ThreadingHTTPServer((host, int(port)), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", required=True)
    ap.add_argument("--once", action="store_true")
    ap.add_argument("--release", help="operator reset of one held key (posts a resolve)")
    a = ap.parse_args()
    with open(a.config, encoding="utf-8") as f:
        ctl = Controller(json.load(f))
    if a.release:
        ctl.release(a.release)
        return ctl._save()
    if a.once:
        return ctl.poll()
    if ctl.cfg.get("listen"):
        serve_metrics(ctl, ctl.cfg["listen"])
    ctl._log("start", pid=os.getpid(), held=sorted(ctl.state["keys"]))
    while True:
        t0 = time.time()
        try:
            ctl.poll()
        except Exception as e:
            ctl._log("poll_error", err=repr(e)[:300])
        time.sleep(max(0.1, ctl.poll_s - (time.time() - t0)))


if __name__ == "__main__":
    main()
