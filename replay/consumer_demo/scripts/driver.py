"""RQ4 consumer-consequence demo driver: Prometheus 3.15.0 -> Alertmanager 0.28.1 -> Alerta 9.1.0 (PostgreSQL 16.2).

  python driver.py all              # gen config, run both telemetry-loss modes, analyse (one command)
  python driver.py run <mode>       # one scenario; mode = block | sdremove
  python driver.py cleanup          # stop processes recorded by an interrupted run (pid + create-time match only)

Scenario (adaptive waits, every action time-stamped in results/<mode>/events.json):
  baseline (all 4 pods healthy, evidence sufficient) -> fault on 2 of 4 pods (p99 400-900 ms, serving continues)
  -> all five page rules fire, Alertmanager notifies, Alerta opens five incidents -> on-call ACKs them
  -> +60 s: telemetry of the 2 faulty pods is lost while they keep failing
       block:    their /metrics port silently drops scrapes (connection held past the 4 s scrape timeout; up = 0)
       sdremove: they are removed from file_sd (no scrape at all; the kube-state-metrics stand-in still lists
                 them as Ready because they are serving)
  -> wait until the plain, gate and kff incidents are closed by Alerta, +120 s
  -> telemetry restored (fault still active) -> wait for the plain incident to re-open, +30 s
  -> fault repaired -> wait until every incident is closed, +30 s.
"""
import json
import os
import shutil
import subprocess
import sys
import threading
import time

import psycopg2
import requests

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import gen_config  # noqa: E402
from common import (ALERTA_URL, AM_DIR, AM_URL, CONFIG, FAULTY, HERE, PODS, PORTS, PROM_DIR, PROM_URL,  # noqa: E402
                    RESULTS, ROOT, RUN, VENV_PY, Procs, cleanup_recorded, port_in_use, utc, write_json)

PG_BIN = ROOT / ".venv" / "Lib" / "site-packages" / "pgserver" / "pginstall" / "bin"
PAGE_RULES = ["paperS_H3q_dest", "paperS_H2_gate", "paperS_kff5m", "paperS_latch", "paperS_latch_hold"]
NON_LATCHED = ["paperS_H3q_dest", "paperS_H2_gate", "paperS_kff5m"]
INFO_RULES = ["paperS_unknown", "paperS_insufficient"]
MODES = {
    "block": "scrape blocked: the faulty pods' metrics port silently drops scrapes (up = 0, series stale)",
    "sdremove": "service-discovery removal: the faulty pods vanish from file_sd (no up series at all)",
}
S = requests.Session()


def get(url, **kw):
    r = S.get(url, timeout=kw.pop("timeout", 10), **kw)
    r.raise_for_status()
    return r.json()


def keep_awake(on=True):
    try:
        import ctypes
        ES_CONTINUOUS, ES_SYSTEM_REQUIRED = 0x80000000, 0x00000001
        ctypes.windll.kernel32.SetThreadExecutionState(ES_CONTINUOUS | (ES_SYSTEM_REQUIRED if on else 0))
    except Exception:
        pass


class Run:
    def __init__(self, mode):
        assert mode in MODES or mode == "consumer_check"
        self.mode = mode
        self.rdir = RUN / mode
        self.res = RESULTS / mode
        for d in (self.rdir, self.res):
            if d.exists():
                shutil.rmtree(d)
            d.mkdir(parents=True)
        self.procs = Procs(self.rdir / "pids.json")
        self.events = []
        self.ctrl = {"pods": {p: {"fault": False, "telemetry": "ok"} for p in PODS},
                     "oracle": {p: {"ready": True} for p in PODS}}
        self.targets = list(PODS)
        self.latest = {}
        self.stop_flag = threading.Event()
        self.poll_gaps = []
        self.logf = open(self.res / "driver.log", "a", encoding="utf-8")

    # ---------------------------------------------------------------- utilities
    def log(self, msg):
        line = f"{utc(time.time())} [{self.mode}] {msg}"
        print(line, flush=True)
        self.logf.write(line + "\n")
        self.logf.flush()

    def event(self, name, **kw):
        t = time.time()
        self.events.append({"t": t, "utc": utc(t), "event": name, **kw})
        write_json(self.res / "events.json", self.events)
        self.log(f"EVENT {name} {json.dumps(kw) if kw else ''}")

    def write_ctrl(self):
        write_json(self.rdir / "control.json", self.ctrl)

    def write_targets(self):
        write_json(self.rdir / "targets.json",
                   [{"targets": [f"127.0.0.1:{PODS[p]}"], "labels": {"namespace": "sock-shop", "pod": p}}
                    for p in self.targets])

    def q(self, expr):
        try:
            d = get(f"{PROM_URL}/api/v1/query", params={"query": expr})
            return d["data"]["result"]
        except Exception:
            return None

    def q_scalar(self, expr):
        r = self.q(expr)
        if r:
            return float(r[0]["value"][1])
        return None

    def incident(self, event):
        for a in self.latest.get("alerta", []) or []:
            if a["event"] == event:
                return a
        return None

    def inc_status(self, event):
        a = self.incident(event)
        return a["status"] if a else None

    def wait_until(self, pred, timeout, label):
        t0 = time.time()
        while time.time() - t0 < timeout:
            try:
                if pred():
                    self.log(f"wait '{label}' satisfied after {time.time() - t0:.0f} s")
                    return True
            except Exception as e:  # noqa: BLE001
                self.log(f"wait '{label}' predicate error {e!r}")
            time.sleep(1.0)
        self.log(f"wait '{label}' TIMED OUT after {timeout} s")
        self.event("timeout", wait=label)
        return False

    # ---------------------------------------------------------------- stack
    def check_ports(self):
        busy = {n: port_in_use(p) for n, p in PORTS.items()}
        busy = {n: pid for n, pid in busy.items() if pid}
        if busy:
            raise SystemExit(f"ports busy, refusing to start: {busy}")

    def start_postgres(self):
        data = self.rdir / "pgdata"
        with open(self.rdir / "pg_initdb.log", "wb") as f:
            subprocess.run([str(PG_BIN / "initdb.exe"), "-D", str(data), "-U", "alerta", "--auth=trust", "-E", "UTF8",
                            "--no-locale"], stdout=f, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, check=True)
        with open(self.rdir / "pg_ctl.log", "wb") as f:
            subprocess.run([str(PG_BIN / "pg_ctl.exe"), "-D", str(data), "-o",
                            f"-p {PORTS['postgres']} -c listen_addresses=127.0.0.1", "-l", str(self.rdir / "postgres.log"),
                            "-w", "start"], stdout=f, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, check=True)
        conn = psycopg2.connect(host="127.0.0.1", port=PORTS["postgres"], user="alerta", dbname="postgres")
        conn.autocommit = True
        with conn.cursor() as c:
            c.execute("CREATE DATABASE alerta")
            c.execute("SELECT version()")
            self.pg_version = c.fetchone()[0]
        conn.close()
        self.log(f"postgres up: {self.pg_version}")

    def stop_postgres(self):
        data = self.rdir / "pgdata"
        if (data / "postmaster.pid").exists():
            with open(self.rdir / "pg_ctl.log", "ab") as f:
                subprocess.run([str(PG_BIN / "pg_ctl.exe"), "-D", str(data), "-m", "fast", "-w", "stop"], stdout=f,
                               stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)

    def wait_http(self, url, timeout=60):
        t0 = time.time()
        while time.time() - t0 < timeout:
            try:
                if S.get(url, timeout=3).status_code == 200:
                    return True
            except requests.RequestException:
                pass
            time.sleep(0.5)
        raise SystemExit(f"{url} not ready after {timeout} s")

    def start_alerta(self):
        env = dict(os.environ, ALERTA_DEMO_LOG_FILE=str(self.rdir / "alerta_app.log"))
        self.procs.start("alerta", [str(VENV_PY), HERE / "alerta_server.py", PORTS["alerta"]], self.rdir / "alerta.log",
                         env=env)
        self.wait_http(f"{ALERTA_URL}/management/healthcheck", 240)

    def start_stack(self):
        self.check_ports()
        py = str(VENV_PY)
        self.write_ctrl()
        self.write_targets()
        self.start_postgres()
        self.start_alerta()
        self.procs.start("recorder", [py, HERE / "recorder.py", self.res / "am_notifications.jsonl"],
                         self.rdir / "recorder.log")
        self.procs.start("service", [py, HERE / "service.py", self.rdir / "control.json", self.rdir / "service.log"],
                         self.rdir / "service.out.log")
        self.wait_http(f"http://127.0.0.1:{PORTS['oracle']}/metrics", 120)
        self.procs.start("probe", [py, HERE / "probe.py", self.res / "probe.jsonl"], self.rdir / "probe.log")
        shutil.copy(CONFIG / "alertmanager.yml", self.res / "alertmanager.yml")
        self.procs.start("alertmanager", [AM_DIR / "alertmanager.exe", f"--config.file={CONFIG / 'alertmanager.yml'}",
                                          f"--storage.path={self.rdir / 'am_data'}",
                                          f"--web.listen-address=127.0.0.1:{PORTS['alertmanager']}",
                                          "--cluster.listen-address="], self.rdir / "alertmanager.log")
        self.wait_http(f"{AM_URL}/-/ready", 120)
        prom_cfg = self.rdir / "prometheus.yml"
        prom_cfg.write_text(gen_config.prometheus_yml(self.rdir / "targets.json"), encoding="utf-8")
        shutil.copy(prom_cfg, self.res / "prometheus.yml")
        shutil.copy(gen_config.RULES_OUT, self.res / gen_config.RULES_OUT.name)
        with open(self.res / "promtool.txt", "wb") as f:
            subprocess.run([str(PROM_DIR / "promtool.exe"), "check", "config", str(prom_cfg)], stdout=f,
                           stderr=subprocess.STDOUT)
        self.procs.start("prometheus", [PROM_DIR / "prometheus.exe", f"--config.file={prom_cfg}",
                                        f"--storage.tsdb.path={self.rdir / 'prom_data'}",
                                        f"--web.listen-address=127.0.0.1:{PORTS['prometheus']}",
                                        "--web.enable-lifecycle", "--storage.tsdb.retention.time=1d"],
                         self.rdir / "prometheus.log")
        self.wait_http(f"{PROM_URL}/-/ready", 300)  # 60 s was too short on a loaded host (repro attempt 13 Oct)
        self.event("stack_started", postgres=self.pg_version)

    def stop_stack(self):
        try:
            S.post(f"{PROM_URL}/-/quit", timeout=5)
            time.sleep(3)
        except requests.RequestException:
            pass
        self.procs.stop_all(["prometheus", "alertmanager", "probe", "service", "recorder", "alerta"])
        self.stop_postgres()

    # ---------------------------------------------------------------- polling
    def poll_once(self):
        t = time.time()
        rec = {"t": round(t, 3)}
        try:
            d = get(f"{PROM_URL}/api/v1/rules", params={"type": "alert"})
            rules = {}
            for g in d["data"]["groups"]:
                rec["last_eval"] = g.get("lastEvaluation")
                for r in g["rules"]:
                    rules[r["name"]] = {"state": r["state"],
                                        "activeAt": [a.get("activeAt") for a in r.get("alerts", [])]}
            rec["prom"] = rules
        except Exception as e:  # noqa: BLE001
            rec["prom_err"] = repr(e)
        try:
            rec["series"] = {k: self.q_scalar(k) for k in (
                "paperS:catalogue_p99_dest_ms", "paperS:catalogue_suff", "paperS:catalogue_up_count",
                "paperS:catalogue_expected_count", "paperS:catalogue_missing_count")}
        except Exception as e:  # noqa: BLE001
            rec["series_err"] = repr(e)
        try:
            d = get(f"{ALERTA_URL}/alerts", params={"page-size": 200})
            rec["alerta"] = [{"id": a["id"], "event": a["event"], "status": a["status"], "severity": a["severity"],
                              "duplicateCount": a.get("duplicateCount"), "lastReceiveTime": a.get("lastReceiveTime")}
                             for a in d.get("alerts", [])]
        except Exception as e:  # noqa: BLE001
            rec["alerta_err"] = repr(e)
        try:
            d = get(f"{AM_URL}/api/v2/alerts", params={"active": "true", "silenced": "false", "inhibited": "false"})
            rec["am"] = sorted(a["labels"]["alertname"] for a in d)
        except Exception as e:  # noqa: BLE001
            rec["am_err"] = repr(e)
        return rec

    def poller(self):
        last = time.monotonic()
        with open(self.res / "polls.jsonl", "a", encoding="utf-8") as f:
            while not self.stop_flag.is_set():
                now = time.monotonic()
                if now - last > 6:
                    self.poll_gaps.append(round(now - last, 2))
                last = now
                rec = self.poll_once()
                self.latest = rec
                f.write(json.dumps(rec) + "\n")
                f.flush()
                time.sleep(max(0.0, 2.0 - (time.monotonic() - now)))

    # ---------------------------------------------------------------- actions
    def set_fault(self, on):
        for p in FAULTY:
            self.ctrl["pods"][p]["fault"] = on
        self.write_ctrl()

    def lose_telemetry(self):
        if self.mode == "block":
            for p in FAULTY:
                self.ctrl["pods"][p]["telemetry"] = "blocked"
            self.write_ctrl()
        else:
            self.targets = [p for p in PODS if p not in FAULTY]
            self.write_targets()

    def restore_telemetry(self):
        if self.mode == "block":
            for p in FAULTY:
                self.ctrl["pods"][p]["telemetry"] = "ok"
            self.write_ctrl()
        else:
            self.targets = list(PODS)
            self.write_targets()

    def ack(self, events):
        out = {}
        for ev in events:
            a = self.incident(ev)
            if not a:
                out[ev] = "no incident"
                continue
            r = S.put(f"{ALERTA_URL}/alert/{a['id']}/action",
                      json={"action": "ack", "text": "on-call: acknowledged, investigating catalogue latency"},
                      timeout=10)
            out[ev] = r.status_code
        return out

    # ---------------------------------------------------------------- scenario
    def scenario(self):
        st = self.inc_status
        self.wait_until(lambda: self.q_scalar("paperS:catalogue_suff") == 1 and self.latest.get("prom", {}).get(
            "paperS_insufficient", {}).get("state") == "inactive" and st("paperS_insufficient") in (None, "closed"),
                        480, "baseline evidence sufficient")
        self.event("baseline_sufficient")
        time.sleep(60)
        self.set_fault(True)
        self.event("fault_start", pods=FAULTY, note="p99 400-900 ms on 2 of 4 pods; serving continues")
        self.wait_until(lambda: all(st(e) == "open" for e in PAGE_RULES), 600, "all five incidents open")
        self.event("all_incidents_open")
        time.sleep(5)
        self.event("operator_ack", result=self.ack(PAGE_RULES))
        time.sleep(55)
        self.lose_telemetry()
        self.event("telemetry_loss", mode=self.mode, pods=FAULTY, detail=MODES[self.mode])
        self.wait_until(lambda: all(st(e) == "closed" for e in NON_LATCHED), 900,
                        "plain, gate and kff incidents closed")
        self.event("non_latched_incidents_closed",
                   statuses={e: st(e) for e in PAGE_RULES + INFO_RULES})
        time.sleep(120)
        self.restore_telemetry()
        self.event("telemetry_restored", pods=FAULTY)
        self.wait_until(lambda: st("paperS_H3q_dest") in ("open", "ack"), 480, "plain incident re-opened")
        self.event("plain_incident_reopened", statuses={e: st(e) for e in PAGE_RULES + INFO_RULES})
        time.sleep(30)
        self.set_fault(False)
        self.event("fault_repaired", pods=FAULTY)
        # Page incidents must be explicitly "closed" (a listing taken while Alerta updates a row can transiently omit
        # it); the two informational signals may be absent if they never fired.
        self.wait_until(lambda: all(st(e) == "closed" for e in PAGE_RULES)
                        and all(st(e) in ("closed", None) for e in INFO_RULES), 720, "all incidents closed")
        self.event("all_incidents_closed", statuses={e: st(e) for e in PAGE_RULES + INFO_RULES})
        time.sleep(30)
        self.event("end")

    # ---------------------------------------------------------------- end dump
    def dump(self):
        end = time.time()
        start = self.events[0]["t"] - 60
        rng = f"{int(end - start) + 60}s"
        out = {"end": end, "range": rng}
        for key, expr in {
            "eval_tick": f"paperS:eval_tick[{rng}]",
            "alerts": f'ALERTS{{alertname=~"paperS.*"}}[{rng}]',
            "p99": f"paperS:catalogue_p99_dest_ms[{rng}]",
            "suff": f"paperS:catalogue_suff[{rng}]",
            "ok_suff": f"paperS:catalogue_ok_suff[{rng}]",
            "up_count": f"paperS:catalogue_up_count[{rng}]",
            "expected": f"paperS:catalogue_expected_count[{rng}]",
            "missing": f"paperS:catalogue_missing_count[{rng}]",
            "up": f'up{{job="istio-pods-by-annotation"}}[{rng}]',
        }.items():
            out[key] = get(f"{PROM_URL}/api/v1/query", params={"query": expr, "time": end})["data"]["result"]
        out["buildinfo"] = get(f"{PROM_URL}/api/v1/status/buildinfo")["data"]
        out["flags"] = get(f"{PROM_URL}/api/v1/status/flags")["data"]
        out["rule_groups"] = get(f"{PROM_URL}/api/v1/rules")["data"]
        write_json(self.res / "prometheus_end.json", out)
        am = {"status": get(f"{AM_URL}/api/v2/status"), "alerts": get(f"{AM_URL}/api/v2/alerts")}
        write_json(self.res / "alertmanager_end.json", am)
        al = get(f"{ALERTA_URL}/alerts", params={"page-size": 200})
        full = [get(f"{ALERTA_URL}/alert/{a['id']}")["alert"] for a in al.get("alerts", [])]
        write_json(self.res / "alerta_alerts.json",
                   {"manifest": get(f"{ALERTA_URL}/management/manifest"), "postgres": self.pg_version,
                    "alerts": full})
        self.log(f"dumped {len(full)} Alerta alerts")

    def execute(self):
        keep_awake(True)
        poll_thread = None
        try:
            self.event("run_start", mode=self.mode, detail=MODES[self.mode])
            self.start_stack()
            poll_thread = threading.Thread(target=self.poller, daemon=True)
            poll_thread.start()
            self.scenario()
            self.dump()
        finally:
            self.stop_flag.set()
            if poll_thread:
                poll_thread.join(10)
            self.event("run_stop", poll_gaps_over_6s=self.poll_gaps)
            self.stop_stack()
            keep_awake(False)


def main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else "all"
    if cmd == "cleanup":
        for m in MODES:
            print(m, cleanup_recorded(RUN / m / "pids.json"))
        return
    info = gen_config.adapt()
    gen_config.alertmanager_yml()
    write_json(CONFIG / "ADAPTATION.json", info)
    modes = list(MODES) if cmd == "all" else [sys.argv[2]]
    for m in modes:
        Run(m).execute()
    if cmd == "all":
        subprocess.run([str(VENV_PY), str(HERE / "analyze.py")], check=True)


if __name__ == "__main__":
    main()
