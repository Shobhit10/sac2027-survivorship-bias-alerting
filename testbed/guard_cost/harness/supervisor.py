"""C7 supervisor (harness process): runs the protocol-locked cells, collects measurements, guards memory.

Two backends for the Prometheus instances A0, A, B, C, D (PROTOCOL.md section 2):
  container (in-cluster): one Job pod; this script runs in the `agent` container (python:3.12-slim, already running in
      the cluster) together with the exporter shards; each Prometheus instance is its own container running the
      cluster's Prometheus v3.13.2-distroless image with fixed args (--config.file=/shared/<i>/prometheus.yml,
      --storage.tsdb.path=/shared/<i>/data, --web.listen-address=:<port>, --web.enable-lifecycle). The supervisor switches
      an instance by rewriting its config, re-pointing the data symlink to a fresh directory and sending SIGKILL to the
      process (shared process namespace, same UID); the kubelet restarts the container (restartPolicy OnFailure).
      Unused instances run an idle config (no scrape, no rules).
  local (laptop smoke only): Prometheus processes started by this script.
For every cell: render rules (gen_rules.py) and configs, start the exporter shards, (re)start the instances, poll every
POLL s through warm-up and soak, run the end-of-cell queries, switch everything to idle and record the cell as done
(resumable through progress.json). The long-soak cell carries the state-continuity probe (PROTOCOL.md section 6).

Outputs per run in RESULTS/<run>/: meta.json, events.jsonl, metrics.csv.gz, groupevals.csv.gz, ruleevals.csv.gz,
proc.csv.gz, end_<inst>.json, churn_events.jsonl, probe_*.json, exporter logs, rule and config files.

  python supervisor.py init --plan plan.json ...        (init container: idle configs + data symlinks)
  python supervisor.py run  --plan plan.json --results /results --work /work --shared /shared
  python supervisor.py plan --plan plan.json ...        (print the pre-stated fit decisions)
  python supervisor.py run ... --local --tools DIR      (laptop smoke)
"""
import argparse
import csv
import gzip
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import gen_rules  # noqa: E402

INSTANCES = {  # name -> (rule files, scrape the inventory)
    "A0": (["public.rules.yml"], False),
    "A": (["public.rules.yml"], True),
    "B": (["public.rules.yml", "locked.rules.yml"], True),
    "C": (["public.rules.yml", "v2c.rules.yml"], True),
    "D": (["public.rules.yml", "baselines.rules.yml"], True),
}
ORDER = ["A0", "A", "B", "C", "D"]
DROP_ORDER = ["A0", "D", "B"]          # pre-stated (PROTOCOL.md 4.4)
SLOTS = ["S1", "S2", "S3", "S4", "S5"]  # AMENDMENTS A2: generic Prometheus containers; a run maps its instances to S1..Sk
SLOT_PORT = {s: 19501 + k for k, s in enumerate(SLOTS)}
PORT = {}                              # instance -> port of its slot in the current run
EXP_PORT = 19400
POLL = 5.0
HEAD_SPAN = 3 * 3600                   # churned series stay in the head at most ~1.5 block ranges (PROTOCOL.md 4.4)
IDLE_RSS = 75 * 2**20                  # allowance per idle slot (AMENDMENTS A2: measured in P0, was 40 MiB)
SEL = {
    "process_cpu_seconds_total", "process_resident_memory_bytes", "go_memstats_heap_inuse_bytes",
    "go_memstats_heap_alloc_bytes", "go_memstats_sys_bytes", "go_memstats_next_gc_bytes",
    "prometheus_tsdb_head_series", "prometheus_tsdb_head_chunks", "prometheus_tsdb_head_samples_appended_total",
    "prometheus_tsdb_head_series_created_total", "prometheus_tsdb_head_series_removed_total",
    "prometheus_tsdb_wal_storage_size_bytes", "prometheus_tsdb_storage_blocks_bytes",
    "prometheus_tsdb_head_chunks_storage_size_bytes", "prometheus_tsdb_compactions_total",
    "prometheus_tsdb_head_truncations_total", "prometheus_tsdb_wal_truncations_total",
    "prometheus_rule_group_last_duration_seconds", "prometheus_rule_group_last_evaluation_timestamp_seconds",
    "prometheus_rule_group_iterations_missed_total", "prometheus_rule_group_iterations_total",
    "prometheus_rule_evaluation_failures_total", "prometheus_rule_evaluations_total",
    "prometheus_rule_group_last_evaluation_samples", "prometheus_rule_group_interval_seconds",
    "prometheus_rule_evaluation_duration_seconds", "prometheus_rule_group_duration_seconds",
    "prometheus_sd_http_failures_total", "prometheus_target_scrape_pool_targets",
    "prometheus_target_interval_length_seconds", "prometheus_target_scrapes_exceeded_sample_limit_total",
    "prometheus_engine_query_duration_seconds", "prometheus_target_scrape_pool_sync_total",
}
LINE = re.compile(r'^([a-zA-Z_:][a-zA-Z0-9_:]*)(\{[^}]*\})?\s+(\S+)')
IDLE_CFG = "global:\n  scrape_interval: 60s\n  evaluation_interval: 60s\n"
BROKEN_CFG = "global: [this config is deliberately invalid for the E3 outage, PROTOCOL.md 6]\n"


def now():
    return time.time()


def http(url, data=None, timeout=10.0):
    req = urllib.request.Request(url, data=data)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def api(port, path, params=None, timeout=60.0):
    body = urllib.parse.urlencode(params).encode() if params else None
    return json.loads(http("http://127.0.0.1:%d%s" % (port, path), body, timeout))


def ready(port):
    try:
        http("http://127.0.0.1:%d/-/ready" % port, timeout=2)
        return True
    except Exception:
        return False


class GzCsv:
    def __init__(self, path, header):
        new = not os.path.exists(path)
        self.f = gzip.open(path, "at", newline="")
        self.w = csv.writer(self.f)
        if new:
            self.w.writerow(header)

    def row(self, *r):
        self.w.writerow(r)

    def flush(self):
        self.f.flush()

    def close(self):
        self.f.close()


def proc_stat(pid):
    """(cpu seconds, rss bytes) from /proc; None off Linux."""
    try:
        with open("/proc/%d/stat" % pid) as f:
            parts = f.read().rsplit(")", 1)[1].split()
        ticks = int(parts[11]) + int(parts[12])
        rss = 0
        with open("/proc/%d/status" % pid) as f:
            for l in f:
                if l.startswith("VmRSS:"):
                    rss = int(l.split()[1]) * 1024
        return ticks / os.sysconf("SC_CLK_TCK"), rss
    except (OSError, ValueError, AttributeError, IndexError):
        return None


def parse_metrics(text):
    out = []
    for l in text.split("\n"):
        if not l or l[0] == "#":
            continue
        m = LINE.match(l)
        if m and m.group(1) in SEL:
            out.append((m.group(1), m.group(2) or "", m.group(3)))
    return out


def du(path):
    out = {}
    if not os.path.isdir(path):
        return out
    for e in os.listdir(path):
        p = os.path.join(path, e)
        tot = 0
        if os.path.isdir(p):
            for r, _, fs in os.walk(p):
                for f in fs:
                    try:
                        tot += os.path.getsize(os.path.join(r, f))
                    except OSError:
                        pass
        else:
            tot = os.path.getsize(p)
        out[e] = tot
    return out


def series_estimate(c, inst, n=None):
    """analytic peak head series of one instance (PROTOCOL.md 4.4)."""
    n = c["N"] if n is None else n
    b = c["B"]
    pod = 3 * b + 16                      # 3 combinations x (B + sum + count) + 3 requests_total + 2 envoy + 5 scrape meta
    src = 4 * (2 * b + 13)
    ksm = 32 * (n + 4) + 5
    created = c["churn"] * n / 60.0 * min(c["warm"] + c["soak"], HEAD_SPAN)
    s = n * pod + src + created * pod
    if INSTANCES[inst][1]:
        s += ksm + created * 32
    if inst == "C":
        s += 3 * b * (n + created)          # slots_seen
    return s + 50


# ------------------------------------------------------------------------------------------------ backends
class Proc:
    def __init__(self, name, argv, log):
        self.name, self.argv, self.log_path = name, argv, log
        self.p = None
        self.start()

    def start(self):
        self.logf = open(self.log_path, "ab")
        self.p = subprocess.Popen(self.argv, stdout=self.logf, stderr=subprocess.STDOUT)

    def alive(self):
        return self.p is not None and self.p.poll() is None

    def stop(self, timeout=60, kill=False):
        if not self.alive():
            return None
        t = now()
        try:
            if kill:
                self.p.kill()
            else:
                self.p.send_signal(signal.SIGTERM)
            self.p.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            self.p.kill()
            self.p.wait()
        self.logf.close()
        return now() - t


class LocalBackend:
    """laptop smoke: Prometheus processes started here (one per slot)."""
    def __init__(self, tools, shared):
        ext = ".exe" if os.name == "nt" else ""
        self.bin = os.path.join(tools, "prometheus" + ext)
        self.shared = shared
        self.procs = {}
        self.data = {}
        self.slot_of = {}

    def slot(self, k):
        return k if k in SLOTS else self.slot_of[k]

    def dir(self, k):
        return os.path.join(self.shared, self.slot(k))

    def configure(self, k, cfg_text, run_id):
        d = self.dir(k)
        os.makedirs(os.path.join(d, "runs", run_id), exist_ok=True)
        with open(os.path.join(d, "prometheus.yml"), "w", newline="\n") as f:
            f.write(cfg_text)
        self.data[self.slot(k)] = os.path.join(d, "runs", run_id)

    def restart(self, k, logdir):
        s = self.slot(k)
        p = self.procs.get(s)
        if p is not None and p.alive():
            p.stop()
        argv = [self.bin, "--config.file=" + os.path.join(self.dir(s), "prometheus.yml"),
                "--storage.tsdb.path=" + self.data[s], "--storage.tsdb.retention.time=2d",
                "--web.listen-address=127.0.0.1:%d" % SLOT_PORT[s], "--web.enable-lifecycle", "--log.level=info"]
        self.procs[s] = Proc(s, argv, os.path.join(logdir, "prom_%s.log" % k))

    def crash(self, k):
        p = self.procs.get(self.slot(k))
        if p is not None:
            p.stop(kill=True)

    def resume(self, k, logdir):          # after crash(): bring it back (the kubelet does this in-cluster)
        self.procs[self.slot(k)].start()

    def stop(self, k):
        p = self.procs.get(self.slot(k))
        if p is not None:
            p.stop()

    def pid(self, k):
        p = self.procs.get(self.slot(k))
        return p.p.pid if p is not None and p.alive() else None

    def retire(self, s):
        self.stop(s)

    def shutdown(self, slots=SLOTS):
        for p in self.procs.values():
            p.stop()


class ContainerBackend:
    """in-cluster: one container per slot; switch by config rewrite + data symlink + SIGKILL."""
    def __init__(self, shared):
        self.shared = shared
        self.slot_of = {}

    def slot(self, k):
        return k if k in SLOTS else self.slot_of[k]

    def dir(self, k):
        return os.path.join(self.shared, self.slot(k))

    def configure(self, k, cfg_text, run_id):
        d = self.dir(k)
        run = os.path.join(d, "runs", run_id)
        os.makedirs(run, exist_ok=True)
        tmp = os.path.join(d, "prometheus.yml.tmp")
        with open(tmp, "w", newline="\n") as f:
            f.write(cfg_text)
        os.replace(tmp, os.path.join(d, "prometheus.yml"))
        link = os.path.join(d, "data")
        tl = link + ".tmp"
        if os.path.lexists(tl):
            os.remove(tl)
        os.symlink(run, tl)
        os.replace(tl, link)

    def pid(self, k):
        key = ("--web.listen-address=:%d" % SLOT_PORT[self.slot(k)]).encode()
        for e in os.listdir("/proc"):
            if not e.isdigit():
                continue
            try:
                with open("/proc/%s/cmdline" % e, "rb") as f:
                    if key in f.read():
                        return int(e)
            except OSError:
                continue
        return None

    def crash(self, k):
        p = self.pid(k)
        if p:
            try:
                os.kill(p, signal.SIGKILL)
            except OSError:
                pass
        return p

    def restart(self, k, logdir):
        old = self.crash(k)
        t = now()
        while now() - t < 30 and self.pid(k) == old and old is not None:
            time.sleep(0.1)

    def resume(self, k, logdir):          # the kubelet restarts the container; nothing to do
        pass

    def terminate(self, k):
        p = self.pid(k)
        if p:
            os.kill(p, signal.SIGTERM)

    def retire(self, s):                  # SIGTERM -> exit 0 -> not restarted (restartPolicy OnFailure)
        self.configure(s, IDLE_CFG, "retired")
        self.terminate(s)

    def shutdown(self, slots=SLOTS):
        for s in slots:
            self.retire(s)


# ------------------------------------------------------------------------------------------------ cell
class Cell:
    def __init__(self, sup, c):
        self.sup, self.c = sup, c
        self.be = sup.backend
        self.id = c["id"]
        self.dir = os.path.join(sup.results, self.id)
        self.work = os.path.join(sup.work, self.id)
        self.exporters = []
        self.dropped = {}
        self.restarting = set()
        self.missing = set()
        self.seen_group = set()
        self.seen_rule = set()
        self.ev = None

    def event(self, kind, **kw):
        rec = {"t": now(), "event": kind, **kw}
        with self.sup.lock:
            self.ev.write(json.dumps(rec) + "\n")
            self.ev.flush()
        print("[%s] %s %s" % (self.id, kind, json.dumps(kw)[:300]), flush=True)

    def prom_cfg(self, i):
        cc = self.cc
        files, ksm = INSTANCES[i]
        to = min(10, cc["s"])
        rdir = os.path.join(self.be.dir(i), "rules", self.id)
        cfg = ["global:", "  scrape_interval: %ds" % cc["s"], "  scrape_timeout: %ds" % to,
               "  evaluation_interval: %ds" % cc["I"], "  external_labels:", "    c7_instance: %s" % i,
               "rule_files:"] + ["  - %s" % os.path.join(rdir, f).replace("\\", "/") for f in files] + [
               "scrape_configs:", "  - job_name: istio-pods-by-annotation", "    scrape_interval: %ds" % cc["s"],
               "    scrape_timeout: %ds" % to, "    http_sd_configs:",
               "      - url: http://127.0.0.1:%d/sd" % EXP_PORT, "        refresh_interval: 5s"]
        if ksm:
            cfg += ["  - job_name: kube-state-metrics", "    scrape_interval: 30s", "    scrape_timeout: 10s",
                    "    honor_labels: true", "    metrics_path: /ksm", "    static_configs:",
                    "      - targets: ['127.0.0.1:%d']" % EXP_PORT]
        os.makedirs(rdir, exist_ok=True)
        for f in files:
            shutil.copy(os.path.join(self.work, f), os.path.join(rdir, f))
        return "\n".join(cfg) + "\n"

    def setup(self):
        c = self.c
        if os.path.exists(os.path.join(self.dir, "meta.json")):      # an earlier, unfinished attempt: keep it aside
            os.rename(self.dir, self.dir + ".attempt-%d" % int(now()))
        os.makedirs(self.dir, exist_ok=True)
        if os.path.exists(self.work):
            shutil.rmtree(self.work, ignore_errors=True)
        os.makedirs(self.work)
        self.ev = open(os.path.join(self.dir, "events.jsonl"), "a")
        self.inst = list(c["_inst"])
        live = [s for s in SLOTS if s not in self.sup.retired]
        if len(live) < len(self.inst):
            raise RuntimeError("not enough live slots (%d) for %s" % (len(live), self.inst))
        self.slot_of = {i: live[k] for k, i in enumerate(self.inst)}
        self.idle_slots = live[len(self.inst):]
        self.be.slot_of = dict(self.slot_of)
        PORT.clear()
        PORT.update({i: SLOT_PORT[s] for i, s in self.slot_of.items()})
        self.cc = cc = dict(c)
        self.event("plan", instances=self.inst, N_requested=c.get("N_requested", c["N"]), N_run=cc["N"],
                   predicted_rss_mib={k: round(v / 2**20, 1) for k, v in c.get("_pred", {}).items()},
                   notes=c.get("_notes", []), budget_mib=round(self.sup.prom_budget() / 2**20),
                   slots=self.slot_of, idle_slots=self.idle_slots, retired=sorted(self.sup.retired))
        self.rules = gen_rules.write_all(self.work, cc["s"], cc["I"], cc["B"], cc["N"])
        self.t0 = now()
        cellw = {"N": cc["N"], "B": cc["B"], "churn": cc["churn"], "rd": cc["rd"], "od": cc["od"], "grace": cc["grace"],
                 "err": cc["err"], "seed": cc["seed"], "S": 4, "t0": self.t0}
        self.cell_json = os.path.join(self.work, "cell.json")
        json.dump(cellw, open(self.cell_json, "w"))
        self.ctl_path = os.path.join(self.work, "control.json")
        self.ctl = {"faults": [], "losses": [], "churn_off": []}
        self.write_ctl()
        self.cfg = {i: self.prom_cfg(i) for i in self.inst}
        for i in self.inst:
            with open(os.path.join(self.dir, "prom_%s.yml" % i), "w", newline="\n") as f:
                f.write(self.cfg[i])
        for f in ("public.rules.yml", "locked.rules.yml", "v2c.rules.yml", "baselines.rules.yml", "cell.json"):
            shutil.copy(os.path.join(self.work, f), os.path.join(self.dir, f))
        self.meta = {"cell": {k: v for k, v in c.items() if not k.startswith("_")}, "instances": self.inst,
                     "rules": self.rules, "t0": self.t0, "versions": self.sup.versions,
                     "host": self.sup.host_info(), "dropped": {}}
        self.save_meta()

    def save_meta(self):
        json.dump(self.meta, open(os.path.join(self.dir, "meta.json"), "w"), indent=1)

    def write_ctl(self):
        tmp = self.ctl_path + ".tmp"
        json.dump(self.ctl, open(tmp, "w"))
        os.replace(tmp, self.ctl_path)

    def start_exporters(self):
        k = self.cc["shards"]
        for s in range(k):
            argv = [sys.executable, "-B", os.path.join(HERE, "exporter.py"), "--cell", self.cell_json, "--control",
                    self.ctl_path, "--shard", str(s), "--nshards", str(k), "--port-base", str(EXP_PORT)]
            if s == 0:
                argv += ["--events", os.path.join(self.dir, "churn_events.jsonl")]
            self.exporters.append(Proc("exp%d" % s, argv, os.path.join(self.dir, "exporter%d.log" % s)))
        t = now()
        while now() - t < 30:
            try:
                if all(json.loads(http("http://127.0.0.1:%d/healthz" % (EXP_PORT + s), timeout=2)) for s in range(k)):
                    break
            except Exception:
                time.sleep(0.2)
        self.event("exporters_up", shards=k)

    def wait_ready(self, i, timeout=900, after=None):
        t = now()
        while now() - t < timeout:
            if (after is None or (self.be.pid(i) not in (None, after))) and ready(PORT[i]):
                return now()
            time.sleep(0.25)
        return None

    def start_instances(self):
        olds = {}
        for i in self.inst:
            self.be.configure(i, self.cfg[i], self.id)
            olds[i] = self.be.pid(i)
            self.be.restart(i, self.dir)
        for i in self.inst:
            tr = self.wait_ready(i, after=olds[i] if isinstance(self.be, ContainerBackend) else None)
            self.event("ready", inst=i, ready_s=(tr - self.t0) if tr else None, pid=self.be.pid(i))
            if tr is None:
                raise RuntimeError("instance %s not ready" % i)

    def to_idle(self):
        for i in self.inst:
            old = self.be.pid(i)
            if isinstance(self.be, ContainerBackend):
                self.be.configure(i, IDLE_CFG, "idle-" + self.id)
                self.be.restart(i, self.dir)
                tr = self.wait_ready(i, timeout=300, after=old)
                self.event("idle", inst=i, ok=tr is not None)
            else:
                self.be.stop(i)
        for p in self.exporters:
            p.stop(timeout=10)
        for i in self.inst:
            shutil.rmtree(os.path.join(self.be.dir(i), "runs", self.id), ignore_errors=True)

    # ---------------------------------------------------------------- collection
    def open_writers(self):
        self.wm = GzCsv(os.path.join(self.dir, "metrics.csv.gz"), ["ts", "inst", "metric", "labels", "value"])
        self.wg = GzCsv(os.path.join(self.dir, "groupevals.csv.gz"),
                        ["poll_ts", "inst", "group", "eval_ts", "duration_s", "samples", "iterations_missed_total",
                         "failures_total"])
        self.wr = GzCsv(os.path.join(self.dir, "ruleevals.csv.gz"),
                        ["poll_ts", "inst", "group", "rule", "type", "last_eval", "eval_time_s", "health", "state"])
        self.wp = GzCsv(os.path.join(self.dir, "proc.csv.gz"), ["ts", "proc", "pid", "cpu_s", "rss_b"])

    def close_writers(self):
        for w in (self.wm, self.wg, self.wr, self.wp):
            w.close()

    def poll_once(self, ts):
        rss_total = 0
        for i in self.inst:
            if i in self.dropped or i in self.restarting:
                continue
            try:
                rows = parse_metrics(http("http://127.0.0.1:%d/metrics" % PORT[i], timeout=4).decode())
            except Exception as e:
                self.wm.row("%.3f" % ts, i, "_poll_error", "", repr(e)[:80])
                rows = []
            grp = {}
            for name, lab, val in rows:
                self.wm.row("%.3f" % ts, i, name, lab, val)
                if name.startswith("prometheus_rule_group_") or name == "prometheus_rule_evaluation_failures_total":
                    g = re.search(r'rule_group="([^"]*)"', lab)
                    if g:
                        grp.setdefault(g.group(1), {})[name] = val
            for g, d in grp.items():
                le = d.get("prometheus_rule_group_last_evaluation_timestamp_seconds")
                if le is None or float(le) <= 0:
                    continue
                key = (i, g, le)
                if key not in self.seen_group:
                    self.seen_group.add(key)
                    self.wg.row("%.3f" % ts, i, g.rsplit(";", 1)[-1], le,
                                d.get("prometheus_rule_group_last_duration_seconds", ""),
                                d.get("prometheus_rule_group_last_evaluation_samples", ""),
                                d.get("prometheus_rule_group_iterations_missed_total", ""),
                                d.get("prometheus_rule_evaluation_failures_total", ""))
            try:
                rj = api(PORT[i], "/api/v1/rules", timeout=5)
                for g in rj["data"]["groups"]:
                    for r in g["rules"]:
                        key = (i, g["name"], r["name"], r.get("lastEvaluation"))
                        if key in self.seen_rule:
                            continue
                        self.seen_rule.add(key)
                        self.wr.row("%.3f" % ts, i, g["name"], r["name"], r["type"], r.get("lastEvaluation"),
                                    r.get("evaluationTime"), r.get("health"), r.get("state", ""))
            except Exception as e:
                self.wr.row("%.3f" % ts, i, "_error", repr(e)[:80], "", "", "", "", "")
            pid = self.be.pid(i)
            st = proc_stat(pid) if pid else None
            if st:
                self.wp.row("%.3f" % ts, i, pid, "%.2f" % st[0], st[1])
                rss_total += st[1]
        for s in self.idle_slots:            # idle slots (container backend): count their memory too
            if not isinstance(self.be, ContainerBackend):
                continue
            pid = self.be.pid(s)
            st = proc_stat(pid) if pid else None
            if st:
                self.wp.row("%.3f" % ts, "idle_" + s, pid, "%.2f" % st[0], st[1])
                rss_total += st[1]
        for p in self.exporters:
            st = proc_stat(p.p.pid) if p.alive() else None
            if st:
                self.wp.row("%.3f" % ts, p.name, p.p.pid, "%.2f" % st[0], st[1])
                rss_total += st[1]
        st = proc_stat(os.getpid())
        if st:
            self.wp.row("%.3f" % ts, "agent", os.getpid(), "%.2f" % st[0], st[1])
            rss_total += st[1]
        return rss_total

    def guard(self, ts, rss_total):
        """pre-stated memory guard (PROTOCOL.md 4.4): drop instances in DROP_ORDER (switch them to idle)."""
        if not rss_total or rss_total <= self.sup.limit_frac * self.sup.mem_limit:
            return
        reason = "pod RSS %.0f MiB > %.0f%% of %.0f MiB" % (rss_total / 2**20, 100 * self.sup.limit_frac,
                                                            self.sup.mem_limit / 2**20)
        drop = next((i for i in DROP_ORDER if i in self.inst and i not in self.dropped), None)
        if drop is None:
            self.event("guard_abort", reason=reason)
            raise RuntimeError("memory guard: nothing left to drop: " + reason)
        old = self.be.pid(drop)
        if isinstance(self.be, ContainerBackend):
            self.be.configure(drop, IDLE_CFG, "idle-drop-" + self.id)
            self.be.restart(drop, self.dir)
        else:
            self.be.stop(drop)
        self.dropped[drop] = {"t": ts, "reason": reason, "pid": old}
        self.meta["dropped"] = self.dropped
        self.save_meta()
        self.event("guard_drop", inst=drop, reason=reason)

    def collect_until(self, t_end, actions=None):
        actions = sorted(actions or [], key=lambda x: x[0])
        last_flush = now()
        while True:
            ts = now()
            while actions and actions[0][0] <= ts:
                _, fn = actions.pop(0)
                fn()
            if ts >= t_end:
                break
            rss = self.poll_once(ts)
            self.guard(ts, rss)
            for i in self.inst:
                if i not in self.dropped and i not in self.restarting and self.be.pid(i) is None \
                        and i not in self.missing:
                    self.missing.add(i)
                    self.event("instance_missing", inst=i)
            if ts - last_flush > 30:
                for w in (self.wm, self.wg, self.wr, self.wp):
                    w.flush()
                last_flush = ts
            time.sleep(max(0.0, POLL - (now() - ts)))

    # ---------------------------------------------------------------- end of cell
    def end_queries(self, t_a, t_b):
        step = self.cc["I"]
        dur = int(t_b - t_a)
        for i in self.inst:
            if i in self.dropped:
                continue
            port = PORT[i]
            out = {"inst": i, "window": [t_a, t_b]}

            def q(expr, t=t_b):
                try:
                    return api(port, "/api/v1/query", {"query": expr, "time": "%.3f" % t})["data"]["result"]
                except Exception as e:
                    return {"error": repr(e)[:200]}

            def qr(expr, st=step):
                try:
                    return api(port, "/api/v1/query_range", {"query": expr, "start": "%.3f" % t_a, "end": "%.3f" % t_b,
                                                              "step": "%gs" % st}, timeout=180)["data"]["result"]
                except Exception as e:
                    return {"error": repr(e)[:200]}
            out["instant"] = {e: q(e) for e in (
                'sum by (job) (scrape_samples_scraped)', 'count by (job) (up == 1)', 'count by (job) (up)',
                'max by (job) (quantile_over_time(0.95, scrape_duration_seconds[%ds]))' % dur,
                'max by (job) (max_over_time(scrape_duration_seconds[%ds]))' % dur,
                'sum by (job) (sum_over_time(scrape_series_added[%ds]))' % dur,
                'count by (__name__) ({__name__=~"paperS:.*|pub:.*"})', 'count by (alertname, alertstate) (ALERTS)')}
            out["range"] = {e: qr(e) for e in (
                'paperS:catalogue_suff', 'count by (alertname, alertstate) (ALERTS)',
                'paperS:catalogue_expected_count', 'paperS:catalogue_up_count', 'paperS:catalogue_missing_count',
                'paperS:catalogue_p99_dest_ms')}
            try:
                out["tsdb_status"] = api(port, "/api/v1/status/tsdb", timeout=60)["data"]
            except Exception as e:
                out["tsdb_status"] = {"error": repr(e)[:200]}
            out["du"] = du(os.path.join(self.be.dir(i), "runs", self.id))
            # AMENDMENTS A1: samples read per rule (engine count, /api/v1/query?stats=all) at the soak end, 3 repeats
            sr = {}
            for f in INSTANCES[i][0]:
                for name, ex in gen_rules.rule_exprs(open(os.path.join(self.work, f)).read()).items():
                    vals = []
                    for _ in range(3):
                        try:
                            r = api(port, "/api/v1/query", {"query": ex, "time": "%.3f" % t_b, "stats": "all"},
                                    timeout=120)
                            vals.append([r["data"]["stats"]["samples"]["totalQueryableSamples"],
                                         r["data"]["stats"]["timings"]["evalTotalTime"]])
                        except Exception as e:
                            vals.append(repr(e)[:120])
                    sr[f + ":" + name] = vals
            out["samples_read"] = sr
            json.dump(out, open(os.path.join(self.dir, "end_%s.json" % i), "w"))
        self.event("end_queries_done")

    # ---------------------------------------------------------------- probe (PROTOCOL.md 6)
    def probe_restart(self, insts, outage):
        rec = {}
        for i in insts:
            if i not in self.inst or i in self.dropped:
                continue
            self.restarting.add(i)
            rec[i] = {"t_kill": now(), "old_pid": self.be.pid(i), "outage_req": outage}
            if outage > 0 and isinstance(self.be, ContainerBackend):
                with open(os.path.join(self.be.dir(i), "prometheus.yml"), "w") as f:
                    f.write(BROKEN_CFG)
            self.be.crash(i)
        self.event("probe_kill", insts=list(rec), outage_s=outage)

        def back():
            for i in rec:
                if isinstance(self.be, ContainerBackend):
                    with open(os.path.join(self.be.dir(i), "prometheus.yml"), "w", newline="\n") as f:
                        f.write(self.cfg[i])
                else:
                    self.be.resume(i, self.dir)
                rec[i]["t_restore"] = now()

            def wait():
                for i in rec:
                    tr = self.wait_ready(i, timeout=900, after=rec[i]["old_pid"])
                    rec[i].update({"t_ready": tr, "outage_s": (tr - rec[i]["t_kill"]) if tr else None,
                                   "new_pid": self.be.pid(i)})
                    self.restarting.discard(i)
                self.event("probe_back", restarts=rec)
            threading.Thread(target=wait, daemon=True).start()
        return back

    def probe(self, t_start):
        n = self.cc["N"]
        k = max(1, int(round(0.1 * n)))
        sc = float(self.cc.get("probe_scale", 1.0))   # 1.0 in the protocol; < 1 only for the laptop mechanics smoke
        self.ctl["churn_off"].append([t_start, None])
        self.write_ctl()
        self.event("probe_begin", churn_off_from=t_start, scale=sc)
        acts, plan = [], []
        t = t_start + 300 * sc
        for name, length, fault_end, loss, restarts in (
                ("E1", 18 * 60, 600, None, []),
                ("E2", 24 * 60, 840, (300, 960), [(480, 0), (600, 0)]),
                ("E3", 30 * 60, 1080, (300, 1200), [(420, 390)])):
            loss = (loss[0] * sc, loss[1] * sc) if loss else None
            plan.append((name, t, length * sc, fault_end * sc, loss, [(a * sc, o * sc) for a, o in restarts]))
            t += length * sc
        t_end = t

        def mk_episode(name, T, fault_end, loss, restarts):
            def go():
                try:
                    world = json.loads(http("http://127.0.0.1:%d/world" % EXP_PORT, timeout=5))
                    pods = sorted(p[0] for p in world["pods"] if p[1] == "catalogue" and p[5] is None)[:k]
                except Exception as e:
                    self.event("probe_world_error", err=repr(e))
                    return
                self.ctl["faults"].append({"start": T, "end": T + fault_end, "pods": pods, "ep": name})
                if loss:
                    self.ctl["losses"].append({"start": T + loss[0], "end": T + loss[1], "pods": pods, "ep": name})
                self.write_ctl()
                self.event("episode", name=name, T=T, fault=[T, T + fault_end],
                           loss=[T + loss[0], T + loss[1]] if loss else None, restarts=restarts, pods=pods)
            return go
        for name, T, length, fault_end, loss, restarts in plan:
            acts.append((T, mk_episode(name, T, fault_end, loss, restarts)))
            for at, outage in restarts:
                holder = {}

                def do_kill(outage=outage, holder=holder):
                    holder["fn"] = self.probe_restart(["B", "C"], outage)

                def do_back(holder=holder):
                    if "fn" in holder:
                        holder["fn"]()
                acts.append((T + at, do_kill))
                acts.append((T + at + outage + 0.01, do_back))
        self.collect_until(t_end, acts)
        self.event("probe_end")
        json.dump({"plan": plan, "control": self.ctl, "k": k}, open(os.path.join(self.dir, "probe_plan.json"), "w"),
                  indent=1)
        for i in self.inst:
            if i in self.dropped:
                continue
            out = {}
            for e in ('ALERTS', 'paperS:catalogue_suff', 'paperS:catalogue_p99_dest_ms',
                      'count(paperS:catalogue_slots_seen)', 'paperS:catalogue_up_count',
                      'paperS:catalogue_expected_count'):
                try:
                    out[e] = api(PORT[i], "/api/v1/query_range", {"query": e, "start": "%.3f" % t_start,
                                                                   "end": "%.3f" % t_end, "step": "5s"},
                                 timeout=180)["data"]["result"]
                except Exception as ex:
                    out[e] = {"error": repr(ex)[:200]}
            json.dump(out, open(os.path.join(self.dir, "probe_%s.json" % i), "w"))

    # ---------------------------------------------------------------- run
    def run(self):
        self.setup()
        self.open_writers()
        try:
            self.start_exporters()
            self.start_instances()
            t_w = now() + self.cc["warm"]
            self.event("warmup_begin", until=t_w)
            self.collect_until(t_w)
            t_s = now() + self.cc["soak"]
            self.event("soak_begin", t=t_w, until=t_s)
            self.meta["soak"] = [t_w, t_s]
            self.save_meta()
            self.collect_until(t_s)
            self.event("soak_end")
            self.end_queries(t_w, t_s)
            if self.cc.get("probe"):
                self.probe(now())
        finally:
            try:
                self.close_writers()
            finally:
                self.to_idle()
                self.event("cell_done", dropped=self.dropped)
                self.ev.close()


# ------------------------------------------------------------------------------------------------ supervisor
class Supervisor:
    def __init__(self, a):
        self.plan = json.load(open(a.plan))
        self.results, self.work = os.path.abspath(a.results), os.path.abspath(a.work)
        self.shared = os.path.abspath(a.shared)
        for d in (self.results, self.work, self.shared):
            os.makedirs(d, exist_ok=True)
        g = self.plan["global"]
        self.mem_limit = g["mem_limit_mib"] * 2**20
        self.reserve = g["reserve_mib"] * 2**20
        self.safety = g["safety"]
        self.limit_frac = g["limit_frac"]
        self.cal = g["calibration"]
        self.only = a.only.split(",") if a.only else None
        self.lock = threading.Lock()
        if a.local:
            self.backend = LocalBackend(a.tools, self.shared)
            ver = subprocess.run([self.backend.bin, "--version"], capture_output=True, text=True).stdout.strip()
        else:
            self.backend = ContainerBackend(self.shared)
            ver = os.environ.get("PROM_IMAGE", "")
        self.versions = {"prometheus": ver, "python": sys.version, "harness_sha256": {
            f: gen_rules.sha(open(os.path.join(HERE, f), "rb").read()) for f in
            ("gen_rules.py", "exporter.py", "supervisor.py")}}

    def host_info(self):
        return {"node": os.environ.get("NODE_NAME"), "node_ip": os.environ.get("NODE_IP"),
                "pod": os.environ.get("POD_NAME"), "cpus": os.cpu_count()}

    def prom_budget(self):
        return self.mem_limit - self.reserve

    def predict(self, c, inst, n):
        """predicted peak RSS (bytes): a + b * series + q_inst * bucket series (PROTOCOL.md 4.4)."""
        cal = self.cal
        bucket_series = 3 * c["B"] * n * (1 + c["churn"] * min(c["warm"] + c["soak"], HEAD_SPAN) / 60.0)
        return cal["a"] + cal["b"] * series_estimate(c, inst, n) + cal.get("q", {}).get(inst, 0.0) * bucket_series

    def expand(self, c, maxlater=0):
        """pre-stated fit rule (PROTOCOL.md 4.4) -> list of runs (dicts with _inst, N, id).
        1) all requested instances concurrently; 2) drop A0, then D; 3) split into sub-runs {A,C} then {A,B}
        (not for no_split cells: keep {A,C}); 4) halve N (repeat) until {A,C} fits.
        A run fits if safety * sum(predicted RSS of its instances) + IDLE_RSS * (#idle live slots) <= budget, where
        the live slots during a run are max(its instances, the largest later run) (AMENDMENTS A2)."""
        budget = self.prom_budget()
        req = [i for i in ORDER if i in c.get("instances", ORDER)]
        want = list(req)
        notes = []
        safety = c.get("safety", self.safety)

        def fits(insts, n):
            idle = max(0, maxlater - len(insts))
            tot = safety * sum(self.predict(c, i, n) for i in insts) + IDLE_RSS * idle
            return tot <= budget, tot

        def mk(cid, insts, n, extra):
            return dict(c, id=cid, N=n, N_requested=c["N"], _inst=insts, _notes=notes + extra,
                        _pred={i: self.predict(c, i, n) for i in insts})
        n = c["N"]
        if c.get("force"):                   # shakedown only (PROTOCOL.md 4.3): no fit rule, the runtime guard still acts
            return [mk(c["id"], want, n, ["forced (shakedown): %.0f MiB predicted" % (fits(want, n)[1] / 2**20)])]
        while True:
            ok, tot = fits(want, n)
            if ok:
                return [mk(c["id"], want, n, ["fits: %.0f MiB <= %.0f MiB" % (tot / 2**20, budget / 2**20)])]
            nxt = next((i for i in ("A0", "D") if i in want), None)
            if nxt:
                want = [i for i in want if i != nxt]
                notes.append("drop %s: %.0f MiB > %.0f MiB" % (nxt, tot / 2**20, budget / 2**20))
                continue
            if "B" in want and "A" in want and "C" in want:
                ok1, _ = fits(["A", "C"], n)
                ok2, _ = fits(["A", "B"], n)
                if ok1 and ok2 and not c.get("no_split"):
                    notes.append("split into sub-runs {A,C} then {A,B}: %.0f MiB > %.0f MiB" % (tot / 2**20, budget / 2**20))
                    return [mk(c["id"] + "__s1", ["A", "C"], n, []), mk(c["id"] + "__s2", ["A", "B"], n, [])]
                if ok1:
                    want = ["A", "C"]
                    notes.append("drop B: %.0f MiB > %.0f MiB" % (tot / 2**20, budget / 2**20))
                    continue
            notes.append("{A,C} does not fit at N=%d; halve N -> %d" % (n, n // 2))
            n //= 2
            want = list(req)
            if n < 10:
                raise RuntimeError("cell %s does not fit at N >= 10" % c["id"])

    def expand_all(self):
        """reverse pass: each cell's fit knows how many slots later runs keep alive; returns runs in plan order,
        each with _live = slots alive during it (= max instances over it and every later run)."""
        cells = [{**self.plan["defaults"], **c0} for c0 in self.plan["cells"]]
        out, maxlater = [], 0
        for c in reversed(cells):
            try:
                rs = self.expand(c, maxlater)
            except Exception as e:
                rs = [dict(c, _error=repr(e))]
            out.append(rs)
            maxlater = max([maxlater] + [len(r["_inst"]) for r in rs if "_inst" in r])
        runs = [r for rs in reversed(out) for r in rs]
        live = 0
        for r in reversed(runs):
            live = max(live, len(r.get("_inst", [])))
            r["_live"] = live
        return runs

    def live_slots(self):
        return [s for s in SLOTS if s not in self.retired]

    def idle_all(self):
        if not isinstance(self.backend, ContainerBackend):
            return
        olds = {}
        for s in self.live_slots():
            olds[s] = self.backend.pid(s)
            self.backend.configure(s, IDLE_CFG, "idle-start-%d" % int(now()))
            self.backend.restart(s, self.results)
        for s in self.live_slots():
            t = now()
            ok = False
            while now() - t < 300:
                if self.backend.pid(s) not in (None, olds[s]) and ready(SLOT_PORT[s]):
                    ok = True
                    break
                time.sleep(0.5)
            print("idle", s, ok, flush=True)
        for s in SLOTS:
            runs = os.path.join(self.backend.dir(s), "runs")
            cur = os.path.realpath(os.path.join(self.backend.dir(s), "data"))
            for r in os.listdir(runs) if os.path.isdir(runs) else []:
                if os.path.realpath(os.path.join(runs, r)) != cur:
                    shutil.rmtree(os.path.join(runs, r), ignore_errors=True)

    def retire_to(self, live, prog, prog_path):
        """AMENDMENTS A2: slots beyond `live` are never needed again -> SIGTERM (exit 0, not restarted)."""
        for s in SLOTS[live:]:
            if s not in self.retired:
                self.backend.retire(s)
                self.retired.add(s)
                print("retired", s, flush=True)
        prog["retired"] = sorted(self.retired)
        json.dump(prog, open(prog_path, "w"), indent=1)

    def attempt(self, c, prog, prog_path):
        t = now()
        ok = True
        try:
            Cell(self, c).run()
            prog["done"].append(c["id"])
        except Exception as e:
            import traceback
            traceback.print_exc()
            prog["failed"].append({"id": c["id"], "err": repr(e)[:500], "t": t})
            ok = False
            self.idle_all()
        json.dump(prog, open(prog_path, "w"), indent=1)
        return ok

    def run(self):
        prog_path = os.path.join(self.results, "progress.json")
        prog = json.load(open(prog_path)) if os.path.exists(prog_path) else {"done": [], "failed": []}
        self.retired = set(prog.get("retired", []))
        runs = self.expand_all()
        json.dump([{k: v for k, v in r.items() if k != "_pred"} for r in runs],
                  open(os.path.join(self.results, "expanded_plan.json"), "w"), indent=1, default=str)
        self.idle_all()
        retry = []
        for c in runs:
            if self.only and not any(c["id"].split("__")[0] == o for o in self.only):
                continue
            if "_error" in c:
                prog["failed"].append({"id": c["id"], "err": c["_error"][:500], "t": now()})
                json.dump(prog, open(prog_path, "w"), indent=1)
                continue
            if c["id"] in prog["done"]:
                continue
            self.retire_to(c["_live"], prog, prog_path)
            if self.attempt(c, prog, prog_path) is False:
                retry.append(c)
        for c in retry:                      # one repeat at the end of the plan (PROTOCOL.md 4.5)
            if len(self.live_slots()) >= len(c["_inst"]):
                self.attempt(c, prog, prog_path)
        print("plan finished", json.dumps(prog), flush=True)
        self.backend.shutdown(self.live_slots())
        linger = self.plan["global"].get("linger_s", 0)
        if linger:
            print("lingering %d s for result retrieval" % linger, flush=True)
            time.sleep(linger)


def init(a):
    """init container: idle config + data symlink for every slot."""
    be = ContainerBackend(os.path.abspath(a.shared))
    for s in SLOTS:
        be.configure(s, IDLE_CFG, "idle-init")
    print("init done", flush=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["run", "plan", "init"])
    ap.add_argument("--plan", required=True)
    ap.add_argument("--results", default="results")
    ap.add_argument("--work", default="work")
    ap.add_argument("--shared", default="shared")
    ap.add_argument("--tools", default="")
    ap.add_argument("--only", default=None)
    ap.add_argument("--local", action="store_true")
    a = ap.parse_args()
    if a.cmd == "init":
        return init(a)
    s = Supervisor(a)
    if a.cmd == "plan":
        s.retired = set()
        for r in s.expand_all():
            if "_error" in r:
                print(r["id"], "ERROR", r["_error"])
                continue
            print("%-20s N=%-5d inst=%-12s live=%d pred(MiB)=%s | %s" % (
                r["id"], r["N"], ",".join(r["_inst"]), r["_live"],
                {k: round(v / 2**20) for k, v in r["_pred"].items()}, "; ".join(r["_notes"])))
        return
    s.run()


if __name__ == "__main__":
    main()
