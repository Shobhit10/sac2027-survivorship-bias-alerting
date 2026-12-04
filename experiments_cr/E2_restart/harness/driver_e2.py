"""E2 driver (PROTOCOL.md sections 2-4, AMENDMENTS.md): runs in a pod in sac-e2-sys.

One process: (1) HTTP server on :8080 -- GET /control/<ns> (fault/loss state for the telemetry sidecars),
POST /hook/<unit> (Alertmanager webhook; every notification logged with its receive time), GET /status;
(2) a poller -- every 5 s, for every unit: Prometheus /api/v1/rules (alert states, group last evaluations),
paperSP:catalogue_suff and paperSP:latch_state, runtime start time; Alertmanager /api/v2/alerts; the Prometheus and
Alertmanager pod status from the Kubernetes API; (3) a command loop -- executes command files dropped into
<data>/cmd/ (JSON {"id": ..., "episodes": [[cond, block], ...], "fast": false}) one after the other, writing
<data>/done_<id>.json at the end. Episodes follow PROTOCOL.md section 3 exactly; every action and wait outcome is an
event in <data>/events.jsonl. Raw logs: events.jsonl, polls.jsonl, hooks.jsonl, kpods.jsonl.

  python3 -u -B driver_e2.py --units /code/units.json --data /data
"""
import argparse
import concurrent.futures as cf
import datetime
import json
import os
import ssl
import sys
import threading
import time
import traceback
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

API = "https://kubernetes.default.svc"
SA = "/var/run/secrets/kubernetes.io/serviceaccount"
V = {"M1": 720.0, "REF": 240.0}         # endsAt - last send (drills 2c/2d)
P = {"M1": 210.0, "REF": 90.0}          # re-send period
GUARDS = ("paperSP_latch", "paperSP_latch_hold")
PLAIN = "paperS_H3q_dest"
WATCH = GUARDS + (PLAIN, "paperSP_unknown", "paperSP_insufficient")
POLL = 5.0

UNITS = []
DATA = "/data"
LOCK = threading.Lock()
CTL = {}                 # ns -> {"faults": [...], "losses": [...]}
LATEST = {}              # unit -> latest poll record
STATUS = {"state": "idle", "cmd": None, "episode": None, "t": None}


def now():
    return time.time()


def iso2t(s):
    if not s:
        return None
    s = s.replace("Z", "+00:00")
    if "." in s:
        head, rest = s.split(".", 1)
        frac = "".join(ch for ch in rest if ch.isdigit())
        tz = rest[len(frac):]
        s = head + "." + (frac[:6] if frac else "0") + tz
    return datetime.datetime.fromisoformat(s).timestamp()


class JL:
    def __init__(self, name):
        self.path = os.path.join(DATA, name)
        self.lock = threading.Lock()

    def w(self, rec):
        line = json.dumps(rec, separators=(",", ":")) + "\n"
        with self.lock:
            with open(self.path, "a") as f:
                f.write(line)


EV = POLLS = HOOKS = KP = None


def event(kind, **kw):
    rec = {"t": now(), "ev": kind}
    rec.update(kw)
    EV.w(rec)
    print(json.dumps(rec)[:400], flush=True)


# ---------------------------------------------------------------- Kubernetes API (namespace Roles only)
class K8s:
    def __init__(self):
        self.ctx = ssl.create_default_context(cafile=os.path.join(SA, "ca.crt"))

    def req(self, method, path, body=None, ctype="application/json", timeout=10):
        tok = open(os.path.join(SA, "token")).read().strip()
        data = json.dumps(body).encode() if body is not None else None
        r = urllib.request.Request(API + path, data=data, method=method,
                                   headers={"Authorization": "Bearer " + tok, "Content-Type": ctype,
                                            "Accept": "application/json"})
        try:
            with urllib.request.urlopen(r, context=self.ctx, timeout=timeout) as resp:
                return resp.status, json.loads(resp.read().decode() or "{}")
        except urllib.error.HTTPError as e:
            try:
                return e.code, json.loads(e.read().decode() or "{}")
            except Exception:
                return e.code, {}

    def pod(self, ns, name):
        c, d = self.req("GET", "/api/v1/namespaces/%s/pods/%s" % (ns, name))
        return d if c == 200 else None

    def pods(self, ns, sel):
        c, d = self.req("GET", "/api/v1/namespaces/%s/pods?labelSelector=%s" % (ns, sel))
        return d.get("items", []) if c == 200 else []

    def delete(self, ns, name):
        return self.req("DELETE", "/api/v1/namespaces/%s/pods/%s" % (ns, name))[0]

    def scale(self, ns, sts, n):
        return self.req("PATCH", "/apis/apps/v1/namespaces/%s/statefulsets/%s/scale" % (ns, sts),
                        {"spec": {"replicas": n}}, ctype="application/merge-patch+json")[0]


K = None


def pod_brief(p):
    if not p:
        return None
    st = p.get("status", {})
    ready = any(c.get("type") == "Ready" and c.get("status") == "True" for c in st.get("conditions", []))
    cs = {c["name"]: {"restarts": c.get("restartCount", 0), "ready": c.get("ready"),
                      "started": (c.get("state", {}).get("running") or {}).get("startedAt")}
          for c in st.get("containerStatuses", []) or []}
    return {"uid": p["metadata"]["uid"], "ip": st.get("podIP"), "ready": ready, "phase": st.get("phase"),
            "node": p.get("spec", {}).get("nodeName"), "deleting": bool(p["metadata"].get("deletionTimestamp")),
            "cs": cs}


# ---------------------------------------------------------------- HTTP: control, hooks, status
class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def _send(self, code, obj):
        b = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        if self.path.startswith("/control/"):
            ns = self.path[len("/control/"):].strip("/")
            with LOCK:
                c = CTL.get(ns, {"faults": [], "losses": []})
                return self._send(200, c)
        if self.path == "/status":
            with LOCK:
                return self._send(200, {"status": STATUS, "latest": LATEST})
        return self._send(404, {})

    def do_POST(self):
        t = now()
        n = int(self.headers.get("Content-Length", "0") or 0)
        body = self.rfile.read(n)
        if self.path.startswith("/hook/"):
            u = self.path[len("/hook/"):].strip("/")
            try:
                d = json.loads(body)
                rec = {"t": t, "u": u, "status": d.get("status"),
                       "alerts": [{"alertname": a.get("labels", {}).get("alertname"), "status": a.get("status"),
                                   "startsAt": a.get("startsAt"), "endsAt": a.get("endsAt"),
                                   "unit": a.get("labels", {}).get("drill_unit"),
                                   "fp": a.get("fingerprint")} for a in d.get("alerts", [])]}
            except Exception as e:
                rec = {"t": t, "u": u, "parse_error": repr(e), "raw": body[:300].decode("utf-8", "replace")}
            HOOKS.w(rec)
            return self._send(200, {"ok": True})
        return self._send(404, {})

    def log_message(self, *a):
        pass


# ---------------------------------------------------------------- poller
def http_json(url, timeout=3.0):
    with urllib.request.urlopen(url, timeout=timeout) as r:
        return json.loads(r.read().decode())


def poll_unit(U):
    u, ns = U["u"], U["ns"]
    t = now()
    rec = {"t": t, "u": u}
    pp = pod_brief(K.pod(ns, "prom-0"))
    ap = pod_brief(K.pod(ns, "am-0"))
    rec["pp"] = pp and {k: pp[k] for k in ("uid", "ready", "deleting", "node")}
    rec["ap"] = ap and {k: ap[k] for k in ("uid", "ready", "deleting", "node")}
    if pp and pp.get("ip"):
        base = "http://%s:9090" % pp["ip"]
        try:
            d = http_json(base + "/api/v1/rules?type=alert")
            st, ev, act = {}, {}, {}
            for g in d["data"]["groups"]:
                ev[g["name"]] = iso2t(g.get("lastEvaluation"))
                for r in g["rules"]:
                    if r["name"] in WATCH:
                        st[r["name"]] = r.get("state")
                        al = r.get("alerts") or []
                        act[r["name"]] = iso2t(al[0].get("activeAt")) if al else None
            rec["st"], rec["ev"], rec["act"] = st, ev, act
            for q, k in (("paperSP:catalogue_suff", "suff"), ("paperSP:latch_state", "ls")):
                r = http_json(base + "/api/v1/query?query=" + q)["data"]["result"]
                rec[k] = float(r[0]["value"][1]) if r else None
            prev = LATEST.get(u, {})
            if prev.get("puid") == pp["uid"] and prev.get("pstart"):
                rec["pstart"] = prev["pstart"]
            else:
                rec["pstart"] = iso2t(http_json(base + "/api/v1/status/runtimeinfo")["data"]["startTime"])
            rec["puid"] = pp["uid"]
            rec["prom_ok"] = True
        except Exception as e:
            rec["prom_ok"] = False
            rec["prom_err"] = repr(e)[:120]
    else:
        rec["prom_ok"] = False
    if ap and ap.get("ip"):
        try:
            d = http_json("http://%s:9093/api/v2/alerts?active=true&silenced=true&inhibited=true" % ap["ip"])
            am = {}
            for a in d:
                n = a.get("labels", {}).get("alertname")
                if n in WATCH:
                    am[n] = {"endsAt": iso2t(a.get("endsAt")), "startsAt": iso2t(a.get("startsAt")),
                             "updatedAt": iso2t(a.get("updatedAt")), "state": (a.get("status") or {}).get("state")}
            rec["am"] = am
            rec["am_ok"] = True
        except Exception as e:
            rec["am_ok"] = False
            rec["am_err"] = repr(e)[:120]
    else:
        rec["am_ok"] = False
    return rec


def poller():
    ex = cf.ThreadPoolExecutor(max_workers=max(4, len(UNITS)))
    while True:
        t0 = now()
        futs = {ex.submit(poll_unit, U): U["u"] for U in UNITS}
        for f in cf.as_completed(futs):
            u = futs[f]
            try:
                rec = f.result()
            except Exception as e:
                rec = {"t": now(), "u": u, "poll_error": repr(e)[:200]}
            with LOCK:
                LATEST[u] = rec
            POLLS.w(rec)
        time.sleep(max(0.2, POLL - (now() - t0)))


# ---------------------------------------------------------------- helpers for the schedule
def latest(u):
    with LOCK:
        return dict(LATEST.get(u, {}))


def wait_until(pred, timeout, step=2.0):
    end = now() + timeout
    while now() < end:
        if pred():
            return True
        time.sleep(step)
    return pred()


def all_units(fn):
    return all(fn(U) for U in UNITS)


def state(u, name):
    return (latest(u).get("st") or {}).get(name)


def cat_pods(ns):
    ps = [p for p in K.pods(ns, "app%3Dcatalogue") if p["status"].get("phase") == "Running"
          and not p["metadata"].get("deletionTimestamp")]
    return sorted(ps, key=lambda p: p["metadata"]["name"])


def set_ctl(ns, kind, pods, start, end=None):
    with LOCK:
        c = CTL.setdefault(ns, {"faults": [], "losses": []})
        c[kind].append({"pods": pods, "start": start, "end": end})


def end_all_ctl(t):
    with LOCK:
        for ns, c in CTL.items():
            for k in ("faults", "losses"):
                for x in c[k]:
                    if x["end"] is None:
                        x["end"] = t


def wait_new_ready(ns, name, old_uid, timeout=900):
    t_end = now() + timeout
    while now() < t_end:
        b = pod_brief(K.pod(ns, name))
        if b and b["uid"] != old_uid and b["ready"] and not b["deleting"]:
            return now(), b
        time.sleep(2.0)
    return None, None


def adverse_R(U, phi, fallback_from):
    """R = last send + phi + j*P (first >= now + 5 s); last send = AM endsAt(paperSP_latch) - V."""
    arm = U["arm"]
    am = (latest(U["u"]).get("am") or {}).get("paperSP_latch")
    if not am or not am.get("endsAt"):
        return fallback_from + 25.0, None, "fallback"
    last = am["endsAt"] - V[arm]
    R = last + phi
    while R < now() + 5.0:
        R += P[arm]
    return R, am["endsAt"], "endsAt"


def sleep_until(t):
    while True:
        d = t - now()
        if d <= 0:
            return
        time.sleep(min(d, 1.0))


def refine_R(U, phi, R):
    """20 s before R, re-read endsAt and recompute (a re-send may have moved the phase)."""
    sleep_until(R - 20.0)
    R2, ends, how = adverse_R(U, phi, now())
    if how == "endsAt" and abs(R2 - R) > 3.0 and R2 >= now() + 5.0:
        return R2, ends
    return R, ends


# ---------------------------------------------------------------- per-unit actions
def act(U, cond, ep, ctx, fast):
    u, ns, arm = U["u"], U["ns"], U["arm"]
    out = {"u": u, "arm": arm, "cond": cond}
    try:
        if cond in ("C1", "C2", "C3"):
            R, ends, how = adverse_R(U, P[arm] - 10.0, now())
            if how == "endsAt":
                R, ends = refine_R(U, P[arm] - 10.0, R)
        elif cond == "C4":
            R, ends, how = adverse_R(U, 10.0, now())
            if how == "endsAt":
                R, ends = refine_R(U, 10.0, R)
        elif cond == "C5":
            R, ends, how = ctx["TL"] + (60.0 if fast else 180.0), None, "loss+180"
        else:  # NF
            R, ends, how = now() + 25.0, None, "now+25"
        out.update({"R": R, "endsAt_at_plan": ends, "R_how": how})
        sleep_until(R)
        am = (latest(u).get("am") or {}).get("paperSP_latch")
        out["endsAt_at_R"] = am.get("endsAt") if am else None
        if cond in ("C1", "C3", "NF"):
            old = pod_brief(K.pod(ns, "prom-0"))
            out["t_del1"] = now()
            out["del1"] = K.delete(ns, "prom-0")
            t_r, b = wait_new_ready(ns, "prom-0", old and old["uid"])
            out.update({"t_ready1": t_r, "node1": b and b["node"], "uid1": b and b["uid"]})
            if cond == "C3" and t_r:
                time.sleep(20.0)
                out["t_del2"] = now()
                out["del2"] = K.delete(ns, "prom-0")
                t_r2, b2 = wait_new_ready(ns, "prom-0", b["uid"])
                out.update({"t_ready2": t_r2, "node2": b2 and b2["node"], "uid2": b2 and b2["uid"]})
            last_ready = out.get("t_ready2") or out.get("t_ready1")
            out["trial_end"] = (last_ready or now()) + (420.0 if cond == "NF" else 180.0)
        elif cond == "C2":
            old = pod_brief(K.pod(ns, "prom-0"))
            out["t_scale0"] = now()
            out["scale0"] = K.scale(ns, "prom", 0)
            gone = wait_until(lambda: K.pod(ns, "prom-0") is None, 300, 2.0)
            out["t_gone"] = now() if gone else None
            sleep_until(R + (60.0 if fast else 300.0))
            out["t_scale1"] = now()
            out["scale1"] = K.scale(ns, "prom", 1)
            t_r, b = wait_new_ready(ns, "prom-0", old and old["uid"])
            out.update({"t_ready1": t_r, "node1": b and b["node"], "uid1": b and b["uid"]})
            out["trial_end"] = (t_r or now()) + 180.0
        elif cond == "C4":
            old = pod_brief(K.pod(ns, "am-0"))
            out["t_del1"] = now()
            out["del1"] = K.delete(ns, "am-0")
            t_r, b = wait_new_ready(ns, "am-0", old and old["uid"])
            out.update({"t_ready1": t_r, "node1": b and b["node"], "uid1": b and b["uid"]})
            out["trial_end"] = (t_r or now()) + 240.0
        elif cond == "C5":
            target = ctx["faulty"][ns][0]
            pb = pod_brief(K.pod(ns, target))
            out["sidecar_pod"] = target
            out["restarts_before"] = pb and pb["cs"].get("proxy", {}).get("restarts")
            out["t_quit"] = now()
            try:
                req = urllib.request.Request("http://%s:15090/quitquitquit" % pb["ip"], data=b"", method="POST")
                with urllib.request.urlopen(req, timeout=3) as r:
                    out["quit"] = r.status
            except Exception as e:
                out["quit"] = repr(e)[:120]

            def restarted():
                b = pod_brief(K.pod(ns, target))
                return b and b["cs"].get("proxy", {}).get("restarts", 0) > (out["restarts_before"] or 0)
            ok = wait_until(restarted, 120, 1.0)
            out["t_restart_seen"] = now() if ok else None
            out["trial_end"] = R + (60.0 if fast else 120.0)
        sleep_until(out["trial_end"])
    except Exception as e:
        out["error"] = repr(e)[:300]
        out["tb"] = traceback.format_exc()[-800:]
        out.setdefault("trial_end", now())
    event("unit_trial", ep=ep, **out)
    return out


# ---------------------------------------------------------------- episodes
def pre_check(ep, fast):
    def up_long():
        for U in UNITS:
            L = latest(U["u"])
            if not L.get("prom_ok") or not L.get("pstart") or now() - L["pstart"] < (60.0 if fast else 300.0):
                return False
        return True

    def quiet():
        for U in UNITS:
            st = latest(U["u"]).get("st") or {}
            if any(st.get(n) not in ("inactive",) for n in GUARDS + (PLAIN,)):
                return False
        return True
    a = wait_until(up_long, 1200)
    b = wait_until(quiet, 900)
    c = wait_until(lambda: all_units(lambda U: latest(U["u"]).get("suff") == 1.0), 120 if fast else 600)
    event("pre_check", ep=ep, up_long=a, quiet=b, suff_all=c,
          suff={U["u"]: latest(U["u"]).get("suff") for U in UNITS},
          states={U["u"]: latest(U["u"]).get("st") for U in UNITS})


def episode(cond, block, fast):
    ep = "b%d_%s" % (block, cond)
    with LOCK:
        STATUS.update({"state": "running", "episode": ep, "t": now()})
    event("episode_start", ep=ep, cond=cond, block=block, fast=fast)
    pre_check(ep, fast)
    ctx = {}
    if cond != "NF":
        T0 = now()
        ctx["faulty"] = {}
        for U in UNITS:
            ps = [p["metadata"]["name"] for p in cat_pods(U["ns"])][:2]
            ctx["faulty"][U["ns"]] = ps
            set_ctl(U["ns"], "faults", ps, T0)
        event("T0_fault", ep=ep, T0=T0, faulty=ctx["faulty"])

        def all_fired():
            for U in UNITS:
                L = latest(U["u"])
                st = L.get("st") or {}
                if st.get("paperSP_latch") != "firing" or st.get("paperSP_latch_hold") != "firing":
                    return False
                if "paperSP_latch" not in (L.get("am") or {}):
                    return False
            return True
        ok = wait_until(all_fired, 420)
        event("fired", ep=ep, ok=ok, states={U["u"]: latest(U["u"]).get("st") for U in UNITS})
        time.sleep(15.0)
        TL = now()
        ctx["TL"] = TL
        for U in UNITS:
            set_ctl(U["ns"], "losses", ctx["faulty"][U["ns"]], TL)
        event("TL_loss", ep=ep, TL=TL)
        time.sleep(105.0)
        ok = wait_until(lambda: all_units(lambda U: state(U["u"], PLAIN) == "inactive"), 195)
        event("plain_resolved", ep=ep, ok=ok, plain={U["u"]: state(U["u"], PLAIN) for U in UNITS})
    event("action_phase", ep=ep)
    with cf.ThreadPoolExecutor(max_workers=len(UNITS)) as ex:
        outs = list(ex.map(lambda U: act(U, cond, ep, ctx, fast), UNITS))
    if cond != "NF":
        E = now()
        end_all_ctl(E)
        event("E_recovery", ep=ep, E=E)
        ok = wait_until(lambda: all_units(lambda U: state(U["u"], "paperSP_latch") == "inactive"
                                          and state(U["u"], "paperSP_latch_hold") == "inactive"),
                        300 if fast else 900, 5.0)
        event("released", ep=ep, ok=ok, states={U["u"]: latest(U["u"]).get("st") for U in UNITS})
        t_c = now()
        ok = wait_until(lambda: all_units(lambda U: not any(n in (latest(U["u"]).get("am") or {}) for n in GUARDS)),
                        300, 5.0)
        sleep_until(t_c + (30.0 if fast else 120.0))
        event("cooldown", ep=ep, am_clear=ok)
    event("episode_end", ep=ep, n_units=len(outs))


def command_loop():
    cdir = os.path.join(DATA, "cmd")
    os.makedirs(cdir, exist_ok=True)
    while True:
        files = sorted(f for f in os.listdir(cdir) if f.endswith(".json"))
        for fn in files:
            p = os.path.join(cdir, fn)
            try:
                cmd = json.load(open(p))
            except Exception:
                continue
            os.rename(p, p + ".taken")
            cid = cmd.get("id", fn)
            with LOCK:
                STATUS.update({"state": "running", "cmd": cid, "t": now()})
            event("cmd_start", cmd=cmd)
            done = []
            for cond, block in cmd.get("episodes", []):
                try:
                    episode(cond, int(block), bool(cmd.get("fast")))
                    done.append([cond, block, "ok"])
                except Exception as e:
                    event("episode_error", cond=cond, block=block, err=repr(e)[:300], tb=traceback.format_exc()[-800:])
                    done.append([cond, block, "error"])
            json.dump({"id": cid, "done": done, "t": now()}, open(os.path.join(DATA, "done_%s.json" % cid), "w"))
            event("cmd_end", cmd=cid, done=done)
            with LOCK:
                STATUS.update({"state": "idle", "cmd": None, "episode": None, "t": now()})
        time.sleep(3.0)


def main():
    global UNITS, DATA, EV, POLLS, HOOKS, K
    ap = argparse.ArgumentParser()
    ap.add_argument("--units", required=True)
    ap.add_argument("--data", required=True)
    a = ap.parse_args()
    UNITS = json.load(open(a.units))
    DATA = a.data
    os.makedirs(DATA, exist_ok=True)
    EV, POLLS, HOOKS = JL("events.jsonl"), JL("polls.jsonl"), JL("hooks.jsonl")
    K = K8s()
    for U in UNITS:
        CTL[U["ns"]] = {"faults": [], "losses": []}
    event("driver_start", units=UNITS, pid=os.getpid())
    srv = ThreadingHTTPServer(("0.0.0.0", 8080), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    threading.Thread(target=poller, daemon=True).start()
    command_loop()


if __name__ == "__main__":
    main()
