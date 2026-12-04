"""Drill 2c chain driver (mitigations M1, M2), copied from drill2b_alertmanager\\harness\\chain2b.py with the changes
listed in PROTOCOL.md: three real Prometheus 3.13.2 processes (P1 defaults; P2, P3 = M1 flags), each loading
v2c-persist (paperSP_*) and v2c-persist-M2 (paperSQ_*), each with its own real Alertmanager 0.33.1, and one webhook receiver. One held incident with a sequence of restart trials, then the
genuine recovery. Everything binds to 127.0.0.1. Derived from drill2_restart\\harness\\chain.py (ts_parse with A1 fix,
poller, validity, slot alignment, incident start/loss/R logic are copied).

  python -B chain2b.py --out ..\\runs\\c1 --tsdb ..\\tsdb --lock ..\\PROTOCOL.sha256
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
AM = os.environ.get("DRILL_ALERTMANAGER") or os.path.normpath(os.path.join(HERE, "..", "..", "drill2b_alertmanager", "tools", "alertmanager-0.33.1.windows-amd64", "alertmanager.exe"))
RULES = os.path.normpath(os.path.join(HERE, "..", "rules"))
RULE_FILES = ["public.rules.yml", "v2c_persist.rules.yml", "v2c_persist_m2.rules.yml"]
GUARD = ["paperSP_latch", "paperSP_latch_hold", "paperSQ_latch", "paperSQ_latch_hold"]
PERSIST = ["paperSP_latch", "paperSP_latch_hold"]
V2C_GROUP = "paper-s-v2c-persist"
POLL = 5.0
SETTLE = 200.0
EXP_PORT = 19432
HOOK_PORT = 19442
SEED = 311
# proc -> (prom port, am port, extra flags, trial kinds); trials run at common instants R_k (A1's v2c slot + 25 s)
M1F = "--rules.alert.for-grace-period=1m --rules.alert.resend-delay=3m"
PROCS = {
    "P1": (19531, 19461, "", ["S120", "PD", "S300", "TL", "NF"]),
    "P2": (19532, 19462, M1F, ["S120", "PD", "S300", "TL", "NF"]),
    "P3": (19533, 19463, M1F, ["S120", "PD", "S300", "TL", "NF"]),
}
KINDS = {  # kind -> list of (offset from R, downtime s, wipe TSDB)
    "S120": [(0, 120, False)], "PD": [(0, 3, False), (120, 15, False)], "S300": [(0, 300, False)],
    "TL": [(0, 15, True)], "NF": [(0, 15, True)]}
WMIN = [260.0, 300.0, 450.0]          # minimum length of trials 1-3 (then: all non-released guard alerts firing + 45 s)
WCAP = [420.0, 420.0, 600.0]
TL_OBS = 300.0                        # E = R4 + 300 s
NF_OBS = 330.0                        # no-fault TSDB-loss control observed for 330 s
REC_Q = ('{__name__=~"paperS[PQ]:catalogue_(p99_dest_ms|suff|ok_suff)|paperS[PQ]:latch_state|paperS[PQ]:hold_state"}')
STATE_Q = ('label_replace(last_over_time(paperSP:latch_state[15m]),"s","P_latch","","") or '
           'label_replace(last_over_time(paperSP:hold_state[15m]),"s","P_hold","","") or '
           'label_replace(last_over_time(paperSQ:latch_state[15m]),"s","Q_latch","","") or '
           'label_replace(last_over_time(paperSQ:hold_state[15m]),"s","Q_hold","","")')
AM_CFG = ("route:\n  receiver: rec\n  group_by: [alertname]\n  group_wait: 10s\n  group_interval: 30s\n"
          "  repeat_interval: 4h\nreceivers:\n- name: rec\n  webhook_configs:\n"
          "  - url: http://127.0.0.1:%d/hook/%s\n    send_resolved: true\n")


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


class Proc:
    def __init__(self, chain, name):
        self.c = chain
        self.name = name
        self.port, self.am_port, self.flags, self.plan = PROCS[name]
        self.dir = os.path.join(chain.out, name)
        self.tsdb = os.path.join(chain.tsdb, name)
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
        rdir = os.path.join(self.dir, "rules")
        os.makedirs(rdir, exist_ok=True)
        for f in RULE_FILES:
            shutil.copy(os.path.join(RULES, f), os.path.join(rdir, f))
        amd = os.path.join(self.dir, "am")
        os.makedirs(os.path.join(amd, "data"), exist_ok=True)
        amcfg = os.path.join(amd, "alertmanager.yml")
        with open(amcfg, "w", newline="\n") as f:
            f.write(AM_CFG % (HOOK_PORT, self.name))
        self.am_log = open(os.path.join(amd, "alertmanager.log"), "ab")
        self.am_argv = [AM, "--config.file=" + amcfg, "--storage.path=" + os.path.join(amd, "data"),
                        "--web.listen-address=127.0.0.1:%d" % self.am_port, "--cluster.listen-address=",
                        "--log.level=info"]
        self.am = subprocess.Popen(self.am_argv, stdout=self.am_log, stderr=subprocess.STDOUT)
        cfg = ["global:", "  scrape_interval: 30s", "  scrape_timeout: 10s", "  evaluation_interval: 30s",
               "  external_labels:", "    drill_proc: %s" % self.name, "alerting:", "  alertmanagers:",
               "    - static_configs:", "        - targets: ['127.0.0.1:%d']" % self.am_port, "rule_files:"]
        cfg += ["  - %s" % os.path.join(rdir, f).replace("\\", "/") for f in RULE_FILES]
        cfg += ["scrape_configs:", "  - job_name: istio-pods-by-annotation", "    scrape_interval: 30s",
                "    scrape_timeout: 10s", "    http_sd_configs:",
                "      - url: http://127.0.0.1:%d/sd" % EXP_PORT, "        refresh_interval: 5s",
                "  - job_name: kube-state-metrics", "    scrape_interval: 30s", "    scrape_timeout: 10s",
                "    honor_labels: true", "    metrics_path: /ksm", "    static_configs:",
                "      - targets: ['127.0.0.1:%d']" % EXP_PORT]
        self.cfg_path = os.path.join(self.dir, "prometheus.yml")
        with open(self.cfg_path, "w", newline="\n") as f:
            f.write("\n".join(cfg) + "\n")
        self.argv = [PROM, "--config.file=" + self.cfg_path, "--storage.tsdb.path=" + self.tsdb,
                     "--storage.tsdb.retention.time=2d", "--web.listen-address=127.0.0.1:%d" % self.port,
                     "--web.enable-lifecycle", "--log.level=info"] + (self.flags.split() if self.flags else [])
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

    def restart(self, downtime, wipe):
        t_kill = now()
        old = self.prom.pid
        self.prom.kill()                  # TerminateProcess (no graceful shutdown), as drill 2
        self.prom.wait(timeout=30)
        t_dead = now()
        wiped = None
        if wipe:
            for _ in range(50):
                try:
                    shutil.rmtree(self.tsdb)
                    break
                except Exception as e:
                    wiped = repr(e)[:120]
                    time.sleep(0.1)
            os.makedirs(self.tsdb, exist_ok=True)
            wiped = (len(os.listdir(self.tsdb)) == 0, wiped)
        while now() < t_kill + downtime:
            time.sleep(0.05)
        t_start = now()
        self.start_prom()
        t_ready = self.wait_ready()
        r = {"proc": self.name, "t_kill": t_kill, "t_dead": t_dead, "t_start": t_start, "t_ready": t_ready,
             "old_pid": old, "new_pid": self.prom.pid, "downtime_req": downtime, "wipe": wipe, "wiped": wiped,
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
        try:
            _, b = http("http://127.0.0.1:%d/api/v2/alerts" % self.am_port, 3)
            rec["am"] = {a["labels"].get("alertname"): [a.get("status", {}).get("state"), a.get("startsAt"),
                                                        a.get("endsAt")] for a in json.loads(b)}
            rec["am_up"] = True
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

    def evaluated(self, s):
        if not s.get("up"):
            return False
        g = s.get("groups", {})
        return all((g.get(n) or 0) >= (s.get("pstart") or 0) for n in (V2C_GROUP, V2C_GROUP + "-m2"))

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
        for p in (self.prom, getattr(self, 'am', None)):
            try:
                p.kill()
                p.wait(timeout=30)
            except Exception:
                pass


class Chain:
    def __init__(self, a):
        self.a = a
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
        self.procs = {n: Proc(self, n) for n in PROCS}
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
        self.hook = subprocess.Popen([sys.executable, "-B", os.path.join(HERE, "webhook.py"), "--port", str(HOOK_PORT),
                                      "--log", os.path.join(self.out, "webhook.jsonl")],
                                     stdout=self.hook_log, stderr=subprocess.STDOUT)
        self.exp_log = open(os.path.join(self.out, "exporter.log"), "ab")
        self.exp = subprocess.Popen([sys.executable, "-B", os.path.join(HERE, "exporter_local.py"), "--cell",
                                     self.cell_path, "--control", self.ctl_path, "--shard", "0", "--nshards", "1",
                                     "--port-base", str(EXP_PORT), "--events",
                                     os.path.join(self.out, "world_events.jsonl")],
                                    stdout=self.exp_log, stderr=subprocess.STDOUT)
        t = now()
        while now() - t < 30:
            try:
                if http("http://127.0.0.1:%d/healthz" % EXP_PORT, 2)[0] == 200:
                    break
            except Exception:
                time.sleep(0.3)
        for p in self.procs.values():
            p.setup()
        for p in self.procs.values():
            p.wait_ready()
        self.t_setup = now()
        self.event("setup", cell=cell, procs={n: {"argv": p.argv, "am_argv": p.am_argv, "plan": p.plan,
                                                  "prom_pid": p.prom.pid, "am_pid": p.am.pid}
                                              for n, p in self.procs.items()},
                   exp_pid=self.exp.pid, hook_pid=self.hook.pid)

    def poller(self):
        nxt = now()
        while not self.stop_flag:
            ths = [threading.Thread(target=p.poll_once) for p in self.procs.values()]
            for th in ths:
                th.start()
            for th in ths:
                th.join()
            if self.inc_on:
                for n, p in self.procs.items():
                    s = p.cur()
                    if not p.evaluated(s):
                        continue
                    for g in GUARD:
                        st = p.state(s, g)
                        if st == "firing":
                            self.first_fired.setdefault((n, g), s["t"])
                        elif st == "inactive" and (n, g) in self.first_fired:
                            self.released.add((n, g))
            nxt += POLL
            time.sleep(max(0.0, nxt - now()))

    def all_ok(self, pred):
        for p in self.procs.values():
            s = p.cur()
            if not s or not pred(p, s):
                return False
        return True

    def wait_until(self, pred, timeout):
        t = now()
        while now() - t < timeout:
            if self.all_ok(pred):
                return now()
            time.sleep(1.0)
        return None

    def slot_phase_time(self, earliest, phase=25.0):
        s = self.procs["P1"].cur()
        last = (s.get("groups") or {}).get(V2C_GROUP)
        if last is None:
            return earliest
        k = (earliest - last - phase) / 30.0
        k = int(k) + (1 if k > int(k) else 0)
        return last + phase + 30.0 * max(k, 0)

    def sleep_until(self, t):
        while now() < t:
            time.sleep(min(0.2, max(0.0, t - now())))

    def alive_firing(self, p, s):
        """every guard alert of this process that has not been released is live-firing (valid poll)"""
        if not p.evaluated(s):
            return False
        return all(p.state(s, g) == "firing" for g in GUARD if (p.name, g) not in self.released)

    def run_trial(self, k, R):
        ths, rs = [], []
        for n, p in self.procs.items():
            kind = p.plan[k]
            for off, down, wipe in KINDS[kind]:
                def go(p=p, off=off, down=down, wipe=wipe):
                    self.sleep_until(R + off)
                    rs.append(p.restart(down, wipe))
                th = threading.Thread(target=go)
                th.start()
                ths.append(th)
        return ths, rs

    def incident(self):
        name = "01_held"
        def pre(p, s):
            v = s.get("v", {})
            return (p.evaluated(s) and v.get("paperSP:catalogue_suff") == 1 and v.get("paperSQ:catalogue_suff") == 1
                    and all(p.state(s, g) == "inactive" for g in GUARD))
        self.pre_ok = self.wait_until(pre, 300)
        self.event("pre_fault", ok_at=self.pre_ok)
        world = json.loads(http("http://127.0.0.1:%d/world" % EXP_PORT, 5)[1])
        pods = sorted(p[0] for p in world["pods"] if p[1] == "catalogue")[:2]
        T0 = now()
        fault = {"start": T0, "end": None, "pods": pods, "ep": name}
        self.ctl["faults"].append(fault)
        self.write_ctl()
        self.inc_on = True
        self.event("fault_on", T0=T0, pods=pods, pre={n: p.cur().get("v") for n, p in self.procs.items()})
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
            return (p.evaluated(s) and v.get("paperSQ:catalogue_p99_dest_ms", 1e9) <= 150
                    and v.get("paperSP:catalogue_p99_dest_ms", 1e9) <= 150
                    and p.state(s, "paperS_H3q_dest") == "inactive")
        self.sleep_until(L + 105)
        t = self.wait_until(p99ok, 135)
        ok = t is not None
        trials = []
        earliest = now() + 1.0
        for k in range(4):
            R = self.slot_phase_time(earliest)
            self.sleep_until(R)
            kinds = {n: p.plan[k] for n, p in self.procs.items()}
            self.event("trial_start", k=k + 1, R=R, kinds=kinds, released=sorted(map(list, self.released)),
                       a1_v2c_last_eval=(self.procs["P1"].cur().get("groups") or {}).get(V2C_GROUP))
            ths, rs = self.run_trial(k, R)
            if k < 3:
                for th in ths:
                    th.join()
                self.sleep_until(R + WMIN[k])
                t_all = self.wait_until(self.alive_firing, max(0.0, R + WCAP[k] - 45.0 - now()))
                end = (t_all + 45.0) if t_all is not None else now()
                self.sleep_until(end)
                self.event("trial_end", k=k + 1, R=R, all_refired_at=t_all, end=end)
                trials.append({"k": k + 1, "R": R, "kinds": kinds, "restarts": rs, "all_refired_at": t_all,
                               "end": end})
                earliest = end
            else:
                E = R + TL_OBS
                for th in ths:
                    th.join()
                self.sleep_until(E)
                trials.append({"k": k + 1, "R": R, "kinds": kinds, "restarts": rs, "end": E})
        fault["end"] = E
        loss["end"] = E
        self.write_ctl()
        self.inc_on = False
        self.event("recovery", E=E, alerts={n: {g: p.state(p.cur(), g) for g in GUARD}
                                            for n, p in self.procs.items()})
        t = self.wait_until(lambda p, s: p.evaluated(s) and all(p.state(s, g) == "inactive" for g in GUARD), 360)
        tend = t if t is not None else now()
        self.event("released" if t is not None else "stuck_cutoff", t=tend, dt=tend - E)
        self.sleep_until(tend + 75.0)       # let Alertmanager flush resolved notifications (group_interval 30 s)
        # no-fault control: TSDB-loss restart of every process with no fault and no loss (M2 noise)
        def nf_ok(p, s):
            v = s.get("v", {})
            return (p.evaluated(s) and v.get("paperSP:catalogue_suff") == 1 and v.get("paperSQ:catalogue_suff") == 1
                    and all(p.state(s, g) == "inactive" for g in GUARD))
        t_nf_ok = self.wait_until(nf_ok, 240)
        RNF = self.slot_phase_time(now() + 1.0)
        self.sleep_until(RNF)
        self.event("nf_start", R=RNF, ready_ok=t_nf_ok, kinds={n: p.plan[4] for n, p in self.procs.items()})
        ths, rs = self.run_trial(4, RNF)
        for th in ths:
            th.join()
        self.sleep_until(RNF + NF_OBS)
        self.event("nf_end", R=RNF, end=now())
        trials.append({"k": 5, "R": RNF, "kinds": {n: p.plan[4] for n, p in self.procs.items()}, "restarts": rs,
                       "end": RNF + NF_OBS, "nf_ready_ok": t_nf_ok})
        for p in self.procs.values():
            p.dump(T0 - 60, now(), name)
        inc = {"name": name, "T0": T0, "L": L, "E": E, "all_fired": fired, "p99_ok": ok, "trials": trials,
               "all_released_at": t, "pods": pods, "released_before_E": sorted(map(list, self.released)),
               "pre_fault_ok": self.pre_ok}
        with open(os.path.join(self.out, "incidents.jsonl"), "a") as f:
            f.write(json.dumps(inc) + "\n")

    def run(self):
        try:
            self.setup()
            threading.Thread(target=self.poller, daemon=True).start()
            self.sleep_until(self.t_setup + SETTLE)
            self.event("settle_end", v={n: p.cur().get("v") for n, p in self.procs.items()},
                       alerts={n: p.cur().get("alerts") for n, p in self.procs.items()})
            if self.a.lock:
                self.event("waiting_for_lock", path=self.a.lock)
                while not os.path.exists(self.a.lock):
                    time.sleep(1.0)
                self.event("lock_seen", sha=open(self.a.lock).read()[:600])
            self.incident()
            self.event("chain_done")
        finally:
            self.stop_flag = True
            time.sleep(0.5)
            for p in self.procs.values():
                p.stop()
            for q in (self.exp, self.hook):
                try:
                    q.kill()
                    q.wait(timeout=30)
                except Exception:
                    pass
            self.event("stopped")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--tsdb", required=True)
    ap.add_argument("--lock", default=None)
    a = ap.parse_args()
    Chain(a).run()


if __name__ == "__main__":
    main()
