"""Drill 2d chain driver (HA pair, longer outages, larger n for M1), derived from drill2c_mitigation\\harness\\chain2c.py
(ts_parse, poller, validity, slot alignment, incident start/loss/p99 logic, restart with TerminateProcess are copied).
Changes are listed in PROTOCOL.md §1: units (single-monitor M1 processes with their own Alertmanager, or HA pairs of two
Prometheus replicas sending to a 2-peer Alertmanager cluster), per-unit trial schedules, phase-targeted kills (SM),
no M2 rule file, time box. Everything binds to 127.0.0.1.

  python -B chain2d.py --chain sm --out ..\\runs\\sm --tsdb ..\\tsdb\\sm --lock ..\\LOCK.md --deadline <epoch>
  python -B chain2d.py --chain ha --out ..\\runs\\ha --tsdb ..\\tsdb\\ha --lock ..\\LOCK.md --deadline <epoch>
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
PROM = __import__("os").environ.get("DRILL_PROMETHEUS", "prometheus")
AM = os.environ.get("DRILL_ALERTMANAGER") or os.path.normpath(os.path.join(HERE, "..", "..", "drill2b_alertmanager", "tools", "alertmanager-0.33.1.windows-amd64", "alertmanager.exe"))
RULES = os.path.normpath(os.path.join(HERE, "..", "rules"))
RULE_FILES = ["public.rules.yml", "v2c_persist.rules.yml"]
GUARD = ["paperSP_latch", "paperSP_latch_hold"]
V2C_GROUP = "paper-s-v2c-persist"
POLL = 5.0
SETTLE = 200.0
SEED = 311
M1F = ["--rules.alert.for-grace-period=1m", "--rules.alert.resend-delay=3m"]
RESEND = 210.0          # observed resend period under resend-delay 3m and 30-s evaluation (drill 2c)
VALID = 720.0           # endsAt = evaluation time + 4 x 3m
PHASE = {"W": 200.0, "M": 105.0, "B": 10.0}   # seconds since the last send at the kill -> endsAt left 520 / 615 / 710 s
POST_MIN, POST_CAP = 100.0, 180.0             # trial end: >= ready + 100 s; all live guard alerts firing + 45 s; cap ready + 180 s
TL_OBS = 300.0
NF_OBS = 300.0
REC_Q = '{__name__=~"paperSP:catalogue_(p99_dest_ms|suff|ok_suff)|paperSP:latch_state|paperSP:hold_state"}'
STATE_Q = ('label_replace(last_over_time(paperSP:latch_state[15m]),"s","P_latch","","") or '
           'label_replace(last_over_time(paperSP:hold_state[15m]),"s","P_hold","","")')
AM_CFG = ("route:\n  receiver: rec\n  group_by: [alertname]\n  group_wait: 10s\n  group_interval: 30s\n"
          "  repeat_interval: 4h\nreceivers:\n- name: rec\n  webhook_configs:\n"
          "  - url: http://127.0.0.1:%d/hook/%s\n    send_resolved: true\n")

SM_SCHED = {
    "Q1": [(300, "W"), (420, "M"), (600, "B"), (420, "W"), (600, "W"), (900, "W")],
    "Q2": [(300, "M"), (420, "B"), (600, "W"), (420, "W"), (600, "M"), (900, "M")],
    "Q3": [(300, "B"), (420, "W"), (600, "M"), (420, "W"), (600, "B"), (900, "B")],
    "Q4": [(300, "W"), (300, "M"), (300, "B"), (420, "W"), (600, "B"), (300, "W"), (420, "M")],
    "Q5": [(300, "M"), (300, "B"), (300, "W"), (420, "W"), (600, "W"), (300, "M"), (420, "B")],
    "Q6": [(300, "B"), (300, "W"), (300, "M"), (420, "W"), (600, "M"), (300, "B"), (420, "M")],
}
# HA trial: (name, [(replica, offset s from R or "afterA", downtime s, wipe TSDB)])
HA_COMMON = [
    ("H_one600", [("A", 0, 600, False)]),
    ("H_roll300", [("A", 0, 300, False), ("B", "afterA", 300, False)]),
    ("H_both300", [("A", 0, 300, False), ("B", 0, 300, False)]),
    ("H_both600", [("A", 0, 600, False), ("B", 0, 600, False)]),
    ("H_both600", [("A", 0, 600, False), ("B", 0, 600, False)]),
]
HA_SCHED = HA_COMMON + [("H_TL", [("A", 0, 15, True)])]
HA4_SCHED = HA_COMMON + [("H_one900", [("B", 0, 900, False)])]
CHAINS = {
    "sm": {"exp": 19633, "hook": 19643, "units": {
        q: {"type": "sm", "prom": {"S": 19731 + i}, "am": [(19741 + i, None)], "sched": SM_SCHED[q]}
        for i, q in enumerate(sorted(SM_SCHED))}},
    "ha": {"exp": 19632, "hook": 19642, "units": {
        "H%d" % (k + 1): {"type": "ha", "prom": {"A": 19701 + 2 * k, "B": 19702 + 2 * k},
                          "am": [(19711 + 2 * k, 19721 + 2 * k), (19712 + 2 * k, 19722 + 2 * k)],
                          "sched": HA_SCHED if k < 3 else HA4_SCHED}
        for k in range(4)}},
}


def now():
    return time.time()


def http(url, timeout=5.0):
    with urllib.request.urlopen(url, timeout=timeout) as r:
        return r.status, r.read()


def ts_parse(s):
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


def am_alerts(port):
    _, b = http("http://127.0.0.1:%d/api/v2/alerts" % port, 3)
    return {a["labels"].get("alertname"): [a.get("status", {}).get("state"), a.get("startsAt"), a.get("endsAt"),
                                           a.get("updatedAt")] for a in json.loads(b)}


class AMProc:
    def __init__(self, chain, unit, idx, web, clus, peer):
        self.c, self.unit, self.idx = chain, unit, idx
        self.name = "%s_am%d" % (unit, idx)
        self.web, self.clus, self.peer = web, clus, peer
        self.dir = os.path.join(chain.out, unit, "am%d" % idx)
        os.makedirs(os.path.join(self.dir, "data"), exist_ok=True)
        self.pf = open(os.path.join(self.dir, "am_polls.jsonl"), "a")
        self.lock = threading.Lock()
        self.snap = {}

    def setup(self):
        cfg = os.path.join(self.dir, "alertmanager.yml")
        with open(cfg, "w", newline="\n") as f:
            f.write(AM_CFG % (self.c.hook_port, self.unit))
        self.log = open(os.path.join(self.dir, "alertmanager.log"), "ab")
        argv = [AM, "--config.file=" + cfg, "--storage.path=" + os.path.join(self.dir, "data"),
                "--web.listen-address=127.0.0.1:%d" % self.web, "--web.external-url=http://127.0.0.1:%d" % self.web,
                "--log.level=info"]
        if self.clus:
            argv += ["--cluster.listen-address=127.0.0.1:%d" % self.clus,
                     "--cluster.advertise-address=127.0.0.1:%d" % self.clus,
                     "--cluster.peer=127.0.0.1:%d" % self.peer]
        else:
            argv += ["--cluster.listen-address="]
        self.argv = argv
        self.p = subprocess.Popen(argv, stdout=self.log, stderr=subprocess.STDOUT)

    def poll_once(self):
        rec = {"t": now()}
        try:
            rec["am"] = am_alerts(self.web)
            rec["am_up"] = True
            if self.clus:
                _, b = http("http://127.0.0.1:%d/api/v2/status" % self.web, 3)
                cl = json.loads(b).get("cluster", {})
                rec["cluster"] = [cl.get("status"), len(cl.get("peers") or [])]
        except Exception as e:
            rec["am_up"] = False
            rec["am_err"] = repr(e)[:120]
        with self.lock:
            self.snap = rec
            self.pf.write(json.dumps(rec) + "\n")
            self.pf.flush()

    def cur(self):
        with self.lock:
            return dict(self.snap)

    def stop(self):
        try:
            self.p.kill()
            self.p.wait(timeout=30)
        except Exception:
            pass


class Proc:
    def __init__(self, chain, unit, rep, port, ams, ha):
        self.c, self.unit, self.rep, self.port, self.ams, self.ha = chain, unit, rep, port, ams, ha
        self.name = "%s_%s" % (unit, rep)
        self.dir = os.path.join(chain.out, unit, rep)
        self.tsdb = os.path.join(chain.tsdb, unit, rep)
        os.makedirs(self.dir, exist_ok=True)
        if os.path.exists(self.tsdb):
            shutil.rmtree(self.tsdb)
        os.makedirs(self.tsdb)
        self.pf = open(os.path.join(self.dir, "polls.jsonl"), "a")
        self.lock = threading.Lock()
        self.snap = {}
        self.prom = None
        self.prom_start = None

    def setup(self):
        rdir = os.path.join(self.c.out, self.unit, "rules")    # one rules path per unit: identical files for a pair
        os.makedirs(rdir, exist_ok=True)
        for f in RULE_FILES:
            if not os.path.exists(os.path.join(rdir, f)):
                shutil.copy(os.path.join(RULES, f), os.path.join(rdir, f))
        cfg = ["global:", "  scrape_interval: 30s", "  scrape_timeout: 10s", "  evaluation_interval: 30s",
               "  external_labels:", "    drill_unit: %s" % self.unit]
        if self.ha:
            cfg += ["    replica: %s" % self.rep]
        cfg += ["alerting:"]
        if self.ha:
            cfg += ["  alert_relabel_configs:", "    - action: labeldrop", "      regex: replica"]
        cfg += ["  alertmanagers:", "    - static_configs:",
                "        - targets: [%s]" % ", ".join("'127.0.0.1:%d'" % a.web for a in self.ams), "rule_files:"]
        cfg += ["  - %s" % os.path.join(rdir, f).replace("\\", "/") for f in RULE_FILES]
        exp = self.c.exp_port
        cfg += ["scrape_configs:", "  - job_name: istio-pods-by-annotation", "    scrape_interval: 30s",
                "    scrape_timeout: 10s", "    http_sd_configs:",
                "      - url: http://127.0.0.1:%d/sd" % exp, "        refresh_interval: 5s",
                "  - job_name: kube-state-metrics", "    scrape_interval: 30s", "    scrape_timeout: 10s",
                "    honor_labels: true", "    metrics_path: /ksm", "    static_configs:",
                "      - targets: ['127.0.0.1:%d']" % exp]
        self.cfg_path = os.path.join(self.dir, "prometheus.yml")
        with open(self.cfg_path, "w", newline="\n") as f:
            f.write("\n".join(cfg) + "\n")
        self.argv = [PROM, "--config.file=" + self.cfg_path, "--storage.tsdb.path=" + self.tsdb,
                     "--storage.tsdb.retention.time=2d", "--web.listen-address=127.0.0.1:%d" % self.port,
                     "--web.enable-lifecycle", "--log.level=info"] + M1F
        self.prom_log = open(os.path.join(self.dir, "prometheus.log"), "ab")
        self.start_prom()

    def start_prom(self):
        self.prom = subprocess.Popen(self.argv, stdout=self.prom_log, stderr=subprocess.STDOUT)
        self.prom_start = now()

    def wait_ready(self, timeout=300):
        t = now()
        while now() - t < timeout:
            try:
                if http("http://127.0.0.1:%d/-/ready" % self.port, 1)[0] == 200:
                    return now()
            except Exception:
                pass
            time.sleep(0.1)
        return None

    def restart(self, downtime, wipe, trial, ready_evt=None):
        am_at_kill = {}
        for a in self.ams:
            try:
                al = am_alerts(a.web)
                am_at_kill[a.name] = {g: al.get(g) for g in GUARD}
            except Exception as e:
                am_at_kill[a.name] = {"err": repr(e)[:120]}
        t_kill = now()
        old = self.prom.pid
        self.prom.kill()                  # TerminateProcess (no graceful shutdown), as drills 2-2c
        self.prom.wait(timeout=30)
        t_dead = now()
        wiped = None
        if wipe:
            err = None
            for _ in range(50):
                try:
                    shutil.rmtree(self.tsdb)
                    break
                except Exception as e:
                    err = repr(e)[:120]
                    time.sleep(0.1)
            os.makedirs(self.tsdb, exist_ok=True)
            wiped = (len(os.listdir(self.tsdb)) == 0, err)
        while now() < t_kill + downtime:
            time.sleep(0.05)
        t_start = now()
        self.start_prom()
        t_ready = self.wait_ready()
        if ready_evt is not None:
            ready_evt.set()
        r = {"unit": self.unit, "proc": self.name, "trial": trial, "t_kill": t_kill, "t_dead": t_dead,
             "t_start": t_start, "t_ready": t_ready, "old_pid": old, "new_pid": self.prom.pid,
             "downtime_req": downtime, "wipe": wipe, "wiped": wiped, "am_at_kill": am_at_kill,
             "outage_s": (t_ready - t_kill) if t_ready else None}
        self.c.event("restart", **r)
        return r

    def poll_once(self):
        t = now()
        rec = {"t": t, "pid": self.prom.pid if self.prom else None, "pstart": self.prom_start}
        try:
            _, b = http("http://127.0.0.1:%d/api/v1/rules" % self.port, 3)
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
                _, b = http("http://127.0.0.1:%d/api/v1/query?%s" % (self.port, urllib.parse.urlencode(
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

    def cur(self):
        with self.lock:
            return dict(self.snap)

    def evaluated(self, s):
        if not s.get("up"):
            return False
        g = s.get("groups", {})
        return (g.get(V2C_GROUP) or 0) >= (s.get("pstart") or 0)

    def state(self, s, name):
        return (s.get("alerts", {}).get(name) or [None])[0]

    def dump(self, t_a, t_b, tag):
        out = {}
        for q in ('ALERTS', 'ALERTS_FOR_STATE', REC_Q):
            try:
                _, b = http("http://127.0.0.1:%d/api/v1/query_range?%s" % (self.port, urllib.parse.urlencode(
                    {"query": q, "start": "%.3f" % t_a, "end": "%.3f" % t_b, "step": "5s"})), 60)
                out[q] = json.loads(b)["data"]["result"]
            except Exception as e:
                out[q] = {"error": repr(e)[:200]}
        json.dump(out, open(os.path.join(self.dir, "tsdb_%s.json" % tag), "w"))

    def stop(self):
        try:
            self.prom.kill()
            self.prom.wait(timeout=30)
        except Exception:
            pass


class Chain:
    def __init__(self, a):
        self.a = a
        spec = CHAINS[a.chain]
        self.exp_port, self.hook_port = spec["exp"], spec["hook"]
        self.out = os.path.abspath(a.out)
        self.tsdb = os.path.abspath(a.tsdb)
        os.makedirs(self.out, exist_ok=True)
        os.makedirs(self.tsdb, exist_ok=True)
        self.ev = open(os.path.join(self.out, "events.jsonl"), "a")
        self.elock = threading.Lock()
        self.stop_flag = False
        self.ctl = {"faults": [], "losses": [], "churn_off": []}
        self.ctl_path = os.path.join(self.out, "control.json")
        self.write_ctl()
        self.units = {}
        self.procs, self.amps = [], []
        for u, us in spec["units"].items():
            ams = [AMProc(self, u, i + 1, w, c, (us["am"][1 - i][1] if c else None)) for i, (w, c) in enumerate(us["am"])]
            ps = {r: Proc(self, u, r, port, ams, us["type"] == "ha") for r, port in us["prom"].items()}
            self.units[u] = {"type": us["type"], "procs": ps, "ams": ams, "sched": us["sched"]}
            self.procs += list(ps.values())
            self.amps += ams
        self.released = set()           # (proc, alert) seen inactive at a valid poll after first firing, before E
        self.first_fired = {}
        self.inc_on = False

    def event(self, kind, **kw):
        rec = {"t": now(), "event": kind, **kw}
        with self.elock:
            self.ev.write(json.dumps(rec) + "\n")
            self.ev.flush()
        print("[%s] %s %s" % (time.strftime("%H:%M:%S"), kind, json.dumps(kw)[:240]), flush=True)

    def write_ctl(self):
        tmp = self.ctl_path + ".tmp"
        json.dump(self.ctl, open(tmp, "w"))
        os.replace(tmp, self.ctl_path)

    def setup(self):
        cell = {"N": 4, "B": 20, "churn": 0.0, "rd": 15, "od": 0, "grace": 20, "err": 0.0, "seed": SEED, "S": 4,
                "t0": now()}
        self.cell_path = os.path.join(self.out, "cell.json")
        json.dump(cell, open(self.cell_path, "w"))
        self.hook_log = open(os.path.join(self.out, "webhook.out"), "ab")
        self.hook = subprocess.Popen([sys.executable, "-B", os.path.join(HERE, "webhook.py"), "--port",
                                      str(self.hook_port), "--log", os.path.join(self.out, "webhook.jsonl")],
                                     stdout=self.hook_log, stderr=subprocess.STDOUT)
        self.exp_log = open(os.path.join(self.out, "exporter.log"), "ab")
        self.exp = subprocess.Popen([sys.executable, "-B", os.path.join(HERE, "exporter_local.py"), "--cell",
                                     self.cell_path, "--control", self.ctl_path, "--shard", "0", "--nshards", "1",
                                     "--port-base", str(self.exp_port), "--events",
                                     os.path.join(self.out, "world_events.jsonl")],
                                    stdout=self.exp_log, stderr=subprocess.STDOUT)
        t = now()
        while now() - t < 30:
            try:
                if http("http://127.0.0.1:%d/healthz" % self.exp_port, 2)[0] == 200:
                    break
            except Exception:
                time.sleep(0.3)
        for a in self.amps:
            a.setup()
        time.sleep(2.0)
        for p in self.procs:
            p.setup()
        for p in self.procs:
            p.wait_ready()
        self.t_setup = now()
        self.event("setup", chain=self.a.chain, cell=cell,
                   procs={p.name: {"argv": p.argv, "pid": p.prom.pid} for p in self.procs},
                   ams={a.name: {"argv": a.argv, "pid": a.p.pid} for a in self.amps},
                   sched={u: us["sched"] for u, us in self.units.items()},
                   exp_pid=self.exp.pid, hook_pid=self.hook.pid)

    def poller(self):
        nxt = now()
        while not self.stop_flag:
            ths = [threading.Thread(target=x.poll_once) for x in self.procs + self.amps]
            for th in ths:
                th.start()
            for th in ths:
                th.join()
            if self.inc_on:
                for p in self.procs:
                    s = p.cur()
                    if not p.evaluated(s):
                        continue
                    for g in GUARD:
                        st = p.state(s, g)
                        if st == "firing":
                            self.first_fired.setdefault((p.name, g), s["t"])
                        elif st == "inactive" and (p.name, g) in self.first_fired:
                            self.released.add((p.name, g))
            nxt += POLL
            time.sleep(max(0.0, nxt - now()))

    def all_ok(self, pred, procs=None):
        for p in (procs if procs is not None else self.procs):
            s = p.cur()
            if not s or not pred(p, s):
                return False
        return True

    def wait_until(self, pred, timeout, procs=None):
        t = now()
        while now() - t < timeout:
            if self.all_ok(pred, procs):
                return now()
            time.sleep(1.0)
        return None

    def slot_phase_time(self, p, earliest, phase=25.0):
        last = (p.cur().get("groups") or {}).get(V2C_GROUP)
        if last is None:
            return earliest
        k = (earliest - last - phase) / 30.0
        k = int(k) + (1 if k > int(k) else 0)
        return last + phase + 30.0 * max(k, 0)

    def phase_time(self, unit, earliest, phi):
        """kill time = last send of the unit's latch (AM endsAt - 720 s) + 210 s * m + phi, the first >= earliest"""
        try:
            al = am_alerts(unit["ams"][0].web)
            ends = ts_parse((al.get("paperSP_latch") or [None, None, None])[2])
        except Exception:
            ends = None
        if ends is None:
            return None, None
        last = ends - VALID
        m = max(0, int((earliest - last - phi) // RESEND) + (1 if (earliest - last - phi) % RESEND > 0 else 0))
        return last + RESEND * m + phi, last

    def sleep_until(self, t):
        while now() < t:
            time.sleep(min(0.2, max(0.0, t - now())))

    def alive_firing(self, p, s):
        """every guard alert of this process that has not been released is live-firing (valid poll)"""
        if not p.evaluated(s):
            return False
        return all(p.state(s, g) == "firing" for g in GUARD if (p.name, g) not in self.released)

    def run_unit(self, u, earliest, results):
        unit = self.units[u]
        procs = list(unit["procs"].values())
        trials = []
        for k, item in enumerate(unit["sched"]):
            if unit["type"] == "sm":
                D, ph = item
                name = "S%d-%s" % (D, ph)
                spec = [("S", 0, D, False)]
                R, last = self.phase_time(unit, earliest, PHASE[ph])
                how = "phase"
                if R is None:
                    R, last, how = self.slot_phase_time(procs[0], earliest), None, "slot_fallback"
            else:
                name, spec = item
                R, last, how = self.slot_phase_time(unit["procs"]["A"], earliest), None, "slot"
            dmax = max(d for _, _, d, _ in spec) + (300.0 if any(o == "afterA" for _, o, _, _ in spec) else 0.0)
            if name != "H_TL" and R + dmax + POST_CAP + 60.0 > self.a.deadline:
                self.event("trial_skipped_timebox", unit=u, k=k + 1, trial=name, R=R)
                trials.append({"k": k + 1, "name": name, "skipped": "timebox"})
                continue
            self.sleep_until(R)
            self.event("trial_start", unit=u, k=k + 1, trial=name, R=R, how=how, last_send=last,
                       released=sorted(map(list, self.released)))
            rs, ths = [], []
            ready_a = threading.Event()
            for rep, off, down, wipe in spec:
                p = unit["procs"][rep]

                def go(p=p, off=off, down=down, wipe=wipe, rep=rep):
                    if off == "afterA":
                        ready_a.wait(timeout=1200)
                        self.event("roll_next", unit=u, proc=p.name)
                    else:
                        self.sleep_until(R + off)
                    rs.append(p.restart(down, wipe, name, ready_evt=ready_a if rep == "A" else None))
                th = threading.Thread(target=go)
                th.start()
                ths.append(th)
            for th in ths:
                th.join()
            if name == "H_TL":
                trials.append({"k": k + 1, "name": name, "R": R, "restarts": rs, "end": R + TL_OBS})
                self.sleep_until(R + TL_OBS)
                break
            base = max((r["t_ready"] or now()) for r in rs)
            self.sleep_until(base + POST_MIN)
            t_all = self.wait_until(self.alive_firing, max(0.0, base + POST_CAP - 45.0 - now()), procs)
            end = (t_all + 45.0) if t_all is not None else now()
            self.sleep_until(end)
            self.event("trial_end", unit=u, k=k + 1, trial=name, R=R, all_refired_at=t_all, end=end)
            trials.append({"k": k + 1, "name": name, "R": R, "how": how, "last_send": last, "restarts": rs,
                           "all_refired_at": t_all, "end": end})
            earliest = end
        results[u] = trials
        self.event("unit_done", unit=u, t=now())

    def incident(self):
        name = "01_held"

        def pre(p, s):
            v = s.get("v", {})
            return p.evaluated(s) and v.get("paperSP:catalogue_suff") == 1 and all(p.state(s, g) == "inactive" for g in GUARD)
        self.pre_ok = self.wait_until(pre, 300)
        self.event("pre_fault", ok_at=self.pre_ok)
        world = json.loads(http("http://127.0.0.1:%d/world" % self.exp_port, 5)[1])
        pods = sorted(p[0] for p in world["pods"] if p[1] == "catalogue")[:2]
        T0 = now()
        fault = {"start": T0, "end": None, "pods": pods, "ep": name}
        self.ctl["faults"].append(fault)
        self.write_ctl()
        self.inc_on = True
        self.event("fault_on", T0=T0, pods=pods)
        t = self.wait_until(lambda p, s: p.evaluated(s) and all(p.state(s, g) == "firing" for g in GUARD), 360)
        fired = t is not None
        L = (t + 15.0) if fired else now()
        self.sleep_until(L)
        loss = {"start": now(), "end": None, "pods": pods, "ep": name}
        L = loss["start"]
        self.ctl["losses"].append(loss)
        self.write_ctl()
        self.event("loss_on", L=L, all_fired=fired, fired_at=t)

        def p99ok(p, s):
            v = s.get("v", {})
            return (p.evaluated(s) and v.get("paperSP:catalogue_p99_dest_ms", 1e9) <= 150
                    and p.state(s, "paperS_H3q_dest") == "inactive")
        self.sleep_until(L + 105)
        t = self.wait_until(p99ok, 135)
        ok = t is not None
        self.event("trials_begin", p99_ok=ok, t=now())
        results, ths = {}, []
        earliest = now() + 1.0
        for u in self.units:
            th = threading.Thread(target=self.run_unit, args=(u, earliest, results))
            th.start()
            ths.append(th)
        for th in ths:
            th.join()
        E = now()
        fault["end"] = E
        loss["end"] = E
        self.write_ctl()
        self.inc_on = False
        self.event("recovery", E=E, alerts={p.name: {g: p.state(p.cur(), g) for g in GUARD} for p in self.procs},
                   released=sorted(map(list, self.released)))
        t = self.wait_until(lambda p, s: p.evaluated(s) and all(p.state(s, g) == "inactive" for g in GUARD), 420)
        tend = t if t is not None else now()
        self.event("released" if t is not None else "stuck_cutoff", t=tend, dt=tend - E)
        self.sleep_until(tend + 75.0)

        def nf_ok(p, s):
            v = s.get("v", {})
            return p.evaluated(s) and v.get("paperSP:catalogue_suff") == 1 and all(p.state(s, g) == "inactive" for g in GUARD)
        t_nf_ok = self.wait_until(nf_ok, 240)
        RNF = self.slot_phase_time(self.procs[0], now() + 1.0)
        self.sleep_until(RNF)
        self.event("nf_start", R=RNF, ready_ok=t_nf_ok)
        rs, ths = [], []
        for p in self.procs:
            def go(p=p):
                self.sleep_until(RNF)
                rs.append(p.restart(15, False, "NF"))
            th = threading.Thread(target=go)
            th.start()
            ths.append(th)
        for th in ths:
            th.join()
        self.sleep_until(RNF + NF_OBS)
        self.event("nf_end", R=RNF, end=now())
        for p in self.procs:
            p.dump(T0 - 60, now(), name)
        inc = {"name": name, "chain": self.a.chain, "T0": T0, "L": L, "E": E, "all_fired": fired, "p99_ok": ok,
               "units": results, "all_released_at": t, "pods": pods, "nf": {"R": RNF, "restarts": rs,
                                                                          "ready_ok": t_nf_ok, "end": RNF + NF_OBS},
               "released_before_E": sorted(map(list, self.released)), "pre_fault_ok": self.pre_ok}
        with open(os.path.join(self.out, "incidents.jsonl"), "a") as f:
            f.write(json.dumps(inc) + "\n")

    def run(self):
        try:
            self.setup()
            threading.Thread(target=self.poller, daemon=True).start()
            self.sleep_until(self.t_setup + (70.0 if self.a.smoke else SETTLE))
            self.event("settle_end", v={p.name: p.cur().get("v") for p in self.procs},
                       cluster={a.name: a.cur().get("cluster") for a in self.amps})
            if self.a.smoke:
                p = self.procs[0]
                p.restart(5, False, "SMOKE")
                time.sleep(40)
                self.event("smoke_done", v=p.cur().get("v"), am={a.name: a.cur() for a in self.amps[:2]})
                return
            if self.a.lock:
                self.event("waiting_for_lock", path=self.a.lock)
                while not os.path.exists(self.a.lock):
                    time.sleep(1.0)
                self.event("lock_seen", sha=open(self.a.lock, encoding="utf-8").read()[:800])
            self.incident()
            self.event("chain_done")
        finally:
            self.stop_flag = True
            time.sleep(0.5)
            for p in self.procs:
                p.stop()
            for a in self.amps:
                a.stop()
            for q in (self.exp, self.hook):
                try:
                    q.kill()
                    q.wait(timeout=30)
                except Exception:
                    pass
            self.event("stopped")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--chain", required=True, choices=sorted(CHAINS))
    ap.add_argument("--out", required=True)
    ap.add_argument("--tsdb", required=True)
    ap.add_argument("--lock", default=None)
    ap.add_argument("--deadline", type=float, default=1e12, help="epoch; a trial that cannot end by then is skipped")
    ap.add_argument("--smoke", action="store_true", help="harness smoke test: setup, settle, one restart, no fault")
    a = ap.parse_args()
    Chain(a).run()


if __name__ == "__main__":
    main()
