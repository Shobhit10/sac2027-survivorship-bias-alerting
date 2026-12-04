"""Drill 2 chain driver: one exporter + one real Prometheus 3.13.2 process (TSDB on local disk), a sequence of held
incidents, each with one restart condition. Everything binds to 127.0.0.1.

  python -B chain.py --chain c1 --seed 301 --prom-port 19511 --exp-port 19421 --order C,P3,PD,P15,P120 \
      --out ..\\runs\\c1 --tsdb ..\\tsdb\\c1 [--lock ..\\PROTOCOL.sha256] [--flags "--rules.alert.for-grace-period=1m"]

Per incident (PROTOCOL.md section 4): T0 fault on 2 of 4 catalogue pods -> L = all four guard alerts (v2c latch/hold,
v2c-persist latch/hold) live-firing + 15 s: telemetry loss on the 2 faulty pods -> R = first instant >= L + 105 s with
both p99 records <= 150 and the plain alert inactive, aligned to v2c-group slot + 25 s -> restart condition ->
E = R + 300 s: fault and loss end (true recovery) -> wait until the four alerts are released or E + 300 s -> +30 s.
"""
import argparse
import datetime as dt
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
PROM = __import__("os").environ.get("DRILL_PROMETHEUS", "prometheus")  # Prometheus 3.13.2 server binary (replay/README.md)
RULES = os.path.normpath(os.path.join(HERE, "..", "rules"))
RULE_FILES = ["public.rules.yml", "v2c.rules.yml", "v2c_persist.rules.yml", "baselines.rules.yml"]
GUARD = ["paperS_latch", "paperS_latch_hold", "paperSP_latch", "paperSP_latch_hold"]
V2C_GROUP = "paper-s-v2c"
POLL = 5.0
SETTLE = 240.0
CONDS = {  # name -> list of (offset from R, downtime s)
    "C": [], "P3": [(0, 3)], "P15": [(0, 15)], "P120": [(0, 120)], "PD": [(0, 3), (120, 15)]}
REC_Q = ('{__name__=~"paperS:catalogue_(p99_dest_ms|suff|ok_suff)|paperSP:catalogue_(p99_dest_ms|suff|ok_suff)'
         '|paperSP:latch_state|paperSP:hold_state"}')
STATE_Q = ('label_replace(last_over_time(paperSP:latch_state[15m]),"s","latch","","") or '
           'label_replace(last_over_time(paperSP:hold_state[15m]),"s","hold","","")')


def now():
    return time.time()


def http(url, timeout=5.0):
    with urllib.request.urlopen(url, timeout=timeout) as r:
        return r.status, r.read()


def ts_parse(s):
    """RFC 3339 from the Prometheus API; lastEvaluation comes in local time with an offset (+05:30 here), activeAt in
    UTC 'Z' (amendment A1: the first version dropped the offset)."""
    if not s or s.startswith("0001"):
        return None
    m = re.match(r"^(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)(\.\d+)?(Z|[+-]\d\d:\d\d)?$", s)
    if not m:
        return None
    base, frac, tz = m.groups()
    t = dt.datetime.fromisoformat(base).replace(tzinfo=dt.timezone.utc).timestamp()
    if frac:
        t += float("0" + frac)
    if tz and tz != "Z":
        sign = 1 if tz[0] == "+" else -1
        t -= sign * (int(tz[1:3]) * 3600 + int(tz[4:6]) * 60)
    return t


class Chain:
    def __init__(self, a):
        self.a = a
        self.out = os.path.abspath(a.out)
        self.tsdb = os.path.abspath(a.tsdb)
        os.makedirs(self.out, exist_ok=True)
        if os.path.exists(self.tsdb):
            shutil.rmtree(self.tsdb)
        os.makedirs(self.tsdb)
        self.ev = open(os.path.join(self.out, "events.jsonl"), "a")
        self.pf = open(os.path.join(self.out, "polls.jsonl"), "a")
        self.lock = threading.Lock()
        self.snap = {}
        self.prom = None
        self.prom_start = None
        self.stop_flag = False
        self.ctl = {"faults": [], "losses": [], "churn_off": []}
        self.ctl_path = os.path.join(self.out, "control.json")
        self.write_ctl()

    def event(self, kind, **kw):
        rec = {"t": now(), "event": kind, **kw}
        with self.lock:
            self.ev.write(json.dumps(rec) + "\n")
            self.ev.flush()
        print("[%s %s] %s %s" % (self.a.chain, time.strftime("%H:%M:%S"), kind, json.dumps(kw)[:240]), flush=True)

    def write_ctl(self):
        tmp = self.ctl_path + ".tmp"
        json.dump(self.ctl, open(tmp, "w"))
        os.replace(tmp, self.ctl_path)

    # ------------------------------------------------------------------ processes
    def setup(self):
        a = self.a
        cell = {"N": 4, "B": 20, "churn": 0.0, "rd": 15, "od": 0, "grace": 20, "err": 0.0, "seed": a.seed, "S": 4,
                "t0": now()}
        self.cell_path = os.path.join(self.out, "cell.json")
        json.dump(cell, open(self.cell_path, "w"))
        rdir = os.path.join(self.out, "rules")
        os.makedirs(rdir, exist_ok=True)
        for f in RULE_FILES:
            shutil.copy(os.path.join(RULES, f), os.path.join(rdir, f))
        cfg = ["global:", "  scrape_interval: 30s", "  scrape_timeout: 10s", "  evaluation_interval: 30s",
               "  external_labels:", "    drill_chain: %s" % a.chain, "rule_files:"]
        cfg += ["  - %s" % os.path.join(rdir, f).replace("\\", "/") for f in RULE_FILES]
        cfg += ["scrape_configs:", "  - job_name: istio-pods-by-annotation", "    scrape_interval: 30s",
                "    scrape_timeout: 10s", "    http_sd_configs:",
                "      - url: http://127.0.0.1:%d/sd" % a.exp_port, "        refresh_interval: 5s",
                "  - job_name: kube-state-metrics", "    scrape_interval: 30s", "    scrape_timeout: 10s",
                "    honor_labels: true", "    metrics_path: /ksm", "    static_configs:",
                "      - targets: ['127.0.0.1:%d']" % a.exp_port]
        self.cfg_path = os.path.join(self.out, "prometheus.yml")
        with open(self.cfg_path, "w", newline="\n") as f:
            f.write("\n".join(cfg) + "\n")
        self.exp_log = open(os.path.join(self.out, "exporter.log"), "ab")
        self.exp = subprocess.Popen([sys.executable, "-B", os.path.join(HERE, "exporter_local.py"), "--cell",
                                     self.cell_path, "--control", self.ctl_path, "--shard", "0", "--nshards", "1",
                                     "--port-base", str(a.exp_port), "--events",
                                     os.path.join(self.out, "world_events.jsonl")],
                                    stdout=self.exp_log, stderr=subprocess.STDOUT)
        t = now()
        while now() - t < 30:
            try:
                if http("http://127.0.0.1:%d/healthz" % a.exp_port, 2)[0] == 200:
                    break
            except Exception:
                time.sleep(0.3)
        self.argv = [PROM, "--config.file=" + self.cfg_path, "--storage.tsdb.path=" + self.tsdb,
                     "--storage.tsdb.retention.time=2d", "--web.listen-address=127.0.0.1:%d" % a.prom_port,
                     "--web.enable-lifecycle", "--log.level=info"] + (a.flags.split() if a.flags else [])
        self.prom_log = open(os.path.join(self.out, "prometheus.log"), "ab")
        self.start_prom()
        self.wait_ready()
        self.event("setup", cell=cell, argv=self.argv, exp_pid=self.exp.pid, prom_pid=self.prom.pid)

    def start_prom(self):
        self.prom = subprocess.Popen(self.argv, stdout=self.prom_log, stderr=subprocess.STDOUT)
        self.prom_start = now()

    def wait_ready(self, timeout=300):
        t = now()
        while now() - t < timeout:
            try:
                if http("http://127.0.0.1:%d/-/ready" % self.a.prom_port, 1)[0] == 200:
                    return now()
            except Exception:
                pass
            time.sleep(0.1)
        return None

    def kill_prom(self):
        pid = self.prom.pid
        self.prom.kill()                      # TerminateProcess: no graceful shutdown (cf. SIGKILL in the cost study)
        self.prom.wait(timeout=30)
        return pid

    # ------------------------------------------------------------------ polling
    def poll_once(self):
        t = now()
        rec = {"t": t, "pid": self.prom.pid if self.prom else None, "pstart": self.prom_start}
        try:
            _, b = http("http://127.0.0.1:%d/api/v1/rules" % self.a.prom_port, 3)
            d = json.loads(b)["data"]["groups"]
            groups, alerts = {}, {}
            for g in d:
                groups[g["name"]] = ts_parse(g.get("lastEvaluation"))
                for r in g["rules"]:
                    if r.get("type") == "alerting":
                        alerts[r["name"]] = [r.get("state"), [ts_parse(x.get("activeAt")) for x in r.get("alerts", [])]]
                    if r.get("health") not in (None, "ok", "unknown"):
                        rec.setdefault("unhealthy", {})[r["name"]] = r.get("lastError", "")[:200]
            rec["groups"], rec["alerts"] = groups, alerts
            vals = {}
            for q in (REC_Q, STATE_Q):
                _, b = http("http://127.0.0.1:%d/api/v1/query?%s" % (self.a.prom_port, urllib.parse.urlencode(
                    {"query": q, "time": "%.3f" % t})), 3)
                for s in json.loads(b)["data"]["result"]:
                    m = s["metric"]
                    k = m.get("__name__") or ("last_" + m.get("s", "?"))
                    vals[k] = float(s["value"][1])
            rec["v"] = vals
            rec["up"] = True
        except Exception as e:
            rec["up"] = False
            rec["err"] = repr(e)[:120]
        with self.lock:
            self.snap = rec
            self.pf.write(json.dumps(rec) + "\n")
            self.pf.flush()

    def poller(self):
        nxt = now()
        while not self.stop_flag:
            self.poll_once()
            nxt += POLL
            time.sleep(max(0.0, nxt - now()))

    def cur(self):
        with self.lock:
            return dict(self.snap)

    def evaluated(self, s):
        """the v2c and persist groups have evaluated since the current process started"""
        if not s.get("up"):
            return False
        g = s.get("groups", {})
        return all((g.get(n) or 0) >= (s.get("pstart") or 0) for n in (V2C_GROUP, V2C_GROUP + "-persist"))

    def state(self, s, name):
        return (s.get("alerts", {}).get(name) or [None])[0]

    def wait_until(self, pred, timeout):
        t = now()
        while now() - t < timeout:
            s = self.cur()
            if s and pred(s):
                return now()
            time.sleep(1.0)
        return None

    def slot_phase_time(self, earliest, phase=25.0):
        s = self.cur()
        last = (s.get("groups") or {}).get(V2C_GROUP)
        if last is None:
            return earliest
        k = (earliest - last - phase) / 30.0
        k = int(k) + (1 if k > int(k) else 0)
        return last + phase + 30.0 * max(k, 0)

    def sleep_until(self, t):
        while now() < t:
            time.sleep(min(0.2, max(0.0, t - now())))

    def dump(self, t_a, t_b, name):
        out = {}
        for q in ('ALERTS', 'ALERTS_FOR_STATE', REC_Q, 'up{job="istio-pods-by-annotation"}'):
            try:
                _, b = http("http://127.0.0.1:%d/api/v1/query_range?%s" % (self.a.prom_port, urllib.parse.urlencode(
                    {"query": q, "start": "%.3f" % t_a, "end": "%.3f" % t_b, "step": "5s"})), 60)
                out[q] = json.loads(b)["data"]["result"]
            except Exception as e:
                out[q] = {"error": repr(e)[:200]}
        json.dump(out, open(os.path.join(self.out, "tsdb_%s.json" % name), "w"))

    # ------------------------------------------------------------------ incidents
    def restart(self, downtime):
        t_kill = now()
        old = self.kill_prom()
        t_dead = now()
        self.sleep_until(t_kill + downtime)
        t_start = now()
        self.start_prom()
        t_ready = self.wait_ready()
        r = {"t_kill": t_kill, "t_dead": t_dead, "t_start": t_start, "t_ready": t_ready, "old_pid": old,
             "new_pid": self.prom.pid, "downtime_req": downtime,
             "outage_s": (t_ready - t_kill) if t_ready else None}
        self.event("restart", **r)
        return r

    def incident(self, k, cond, T0):
        name = "%02d_%s" % (k, cond)
        self.sleep_until(T0)
        try:
            world = json.loads(http("http://127.0.0.1:%d/world" % self.a.exp_port, 5)[1])
            pods = sorted(p[0] for p in world["pods"] if p[1] == "catalogue")[:2]
        except Exception as e:
            self.event("world_error", err=repr(e))
            raise
        s0 = self.cur()
        T0 = now()
        fault = {"start": T0, "end": None, "pods": pods, "ep": name}
        self.ctl["faults"].append(fault)
        self.write_ctl()
        self.event("fault_on", inc=name, cond=cond, T0=T0, pods=pods, pre=s0.get("v"),
                   pre_alerts={g: self.state(s0, g) for g in GUARD})
        t = self.wait_until(lambda s: self.evaluated(s) and all(self.state(s, g) == "firing" for g in GUARD), 330)
        fired = t is not None
        L = (t + 15.0) if fired else now()
        self.sleep_until(L)
        loss = {"start": now(), "end": None, "pods": pods, "ep": name}
        L = loss["start"]
        self.ctl["losses"].append(loss)
        self.write_ctl()
        self.event("loss_on", inc=name, L=L, all_fired=fired, fired_at=t)

        def p99ok(s):
            v = s.get("v", {})
            return (self.evaluated(s) and v.get("paperS:catalogue_p99_dest_ms", 1e9) <= 150
                    and v.get("paperSP:catalogue_p99_dest_ms", 1e9) <= 150
                    and self.state(s, "paperS_H3q_dest") == "inactive")
        self.sleep_until(L + 105)
        t = self.wait_until(p99ok, 135)
        ok = t is not None
        R = self.slot_phase_time(now() + 1.0)
        self.sleep_until(R)
        sR = self.cur()
        self.event("restart_point", inc=name, R=R, p99_ok=ok, v=sR.get("v"),
                   alerts={g: self.state(sR, g) for g in GUARD + ["paperS_H3q_dest"]},
                   v2c_last_eval=(sR.get("groups") or {}).get(V2C_GROUP))
        rs = []
        for off, down in CONDS[cond]:
            self.sleep_until(R + off)
            rs.append(self.restart(down))
        E = R + 300.0
        self.sleep_until(E)
        fault["end"] = E
        loss["end"] = E
        self.write_ctl()
        sE = self.cur()
        self.event("recovery", inc=name, E=E, alerts={g: self.state(sE, g) for g in GUARD})
        t = self.wait_until(lambda s: self.evaluated(s) and all(self.state(s, g) == "inactive" for g in GUARD), 300)
        tend = (t if t is not None else now())
        self.event("released" if t is not None else "stuck_cutoff", inc=name, t=tend, dt=tend - E)
        self.dump(T0 - 60, now(), name)
        inc = {"name": name, "cond": cond, "T0": T0, "L": L, "R": R, "E": E, "all_fired": fired, "p99_ok": ok,
               "restarts": rs, "all_released_at": t, "pods": pods}
        with open(os.path.join(self.out, "incidents.jsonl"), "a") as f:
            f.write(json.dumps(inc) + "\n")
        return tend + 30.0

    def run(self):
        self.setup()
        threading.Thread(target=self.poller, daemon=True).start()
        T0 = self.prom_start + SETTLE
        self.sleep_until(T0)
        s = self.cur()
        self.event("settle_end", v=s.get("v"), alerts=s.get("alerts"), unhealthy=s.get("unhealthy"))
        if self.a.lock:
            self.event("waiting_for_lock", path=self.a.lock)
            while not os.path.exists(self.a.lock):
                time.sleep(1.0)
            self.event("lock_seen", sha=open(self.a.lock).read()[:400])
            T0 = now() + 5.0
        try:
            for k, cond in enumerate(self.a.order.split(","), 1):
                T0 = self.incident(k, cond, T0)
            self.sleep_until(T0)
            self.event("chain_done")
        finally:
            self.stop_flag = True
            time.sleep(0.5)
            try:
                self.prom.kill()
                self.prom.wait(timeout=30)
            except Exception:
                pass
            try:
                self.exp.kill()
                self.exp.wait(timeout=30)
            except Exception:
                pass
            self.event("stopped")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--chain", required=True)
    ap.add_argument("--seed", type=int, required=True)
    ap.add_argument("--prom-port", type=int, required=True)
    ap.add_argument("--exp-port", type=int, required=True)
    ap.add_argument("--order", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--tsdb", required=True)
    ap.add_argument("--lock", default=None)
    ap.add_argument("--flags", default="")
    a = ap.parse_args()
    for c in a.order.split(","):
        assert c in CONDS, c
    Chain(a).run()


if __name__ == "__main__":
    main()
