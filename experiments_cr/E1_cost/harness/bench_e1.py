"""E1 bench agent (PROTOCOL.md sections 2, 4, 5, 7, 9). One Job pod = one cell (or one safety pod).

  python3 -B bench_e1.py init --plan /cfg/plan_e1.json --cell G01_center --shared /shared
  python3 -u -B bench_e1.py run  --plan /cfg/plan_e1.json --cell G01_center --shared /shared --results /results

init: renders the rule sets (gen_rules_e1.py), one prometheus.yml per instance (C7's scrape layout: http_sd job
      istio-pods-by-annotation, inventory job kube-state-metrics every 30 s with honor_labels), cell.json, control.json.
run:  starts the exporter shards (exporter_e1.py), waits for every instance, polls every 5 s through warm-up and soak
      (each instance's /metrics, /api/v1/rules, /proc), runs the end-of-cell queries (incl. the P0-SC probe when the
      cell asks for it), or, for a safety cell, runs the episodes of section 7 and dumps the raw ALERTS samples.
      Writes <results>/<cell>/DONE and then lingers so that the results can be pulled.
"""
import argparse
import gzip
import csv
import json
import os
import random
import re
import shutil
import signal
import subprocess
import sys
import time
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import gen_rules_e1 as GE  # noqa: E402

PORT = {"A": 19501, "A2": 19502, "C": 19503, "Cs": 19504, "Od": 19505, "Ob": 19506, "Oc": 19507, "Obc": 19508}
EXP_PORT = 19400
POLL = 5.0
IDLE_CFG = "global:\n  scrape_interval: 60s\n  evaluation_interval: 60s\n"
SEL = {
    "process_cpu_seconds_total", "process_resident_memory_bytes", "go_memstats_heap_inuse_bytes",
    "go_memstats_heap_alloc_bytes", "prometheus_tsdb_head_series", "prometheus_tsdb_head_chunks",
    "prometheus_tsdb_head_samples_appended_total", "prometheus_tsdb_head_series_created_total",
    "prometheus_tsdb_head_series_removed_total", "prometheus_tsdb_wal_storage_size_bytes",
    "prometheus_tsdb_head_truncations_total", "prometheus_tsdb_compactions_total",
    "prometheus_rule_group_last_duration_seconds", "prometheus_rule_group_last_evaluation_timestamp_seconds",
    "prometheus_rule_group_iterations_missed_total", "prometheus_rule_group_iterations_total",
    "prometheus_rule_evaluation_failures_total", "prometheus_rule_group_last_evaluation_samples",
    "prometheus_rule_group_interval_seconds", "prometheus_target_scrape_pool_targets",
}
LINE = re.compile(r'^([a-zA-Z_:][a-zA-Z0-9_:]*)(\{[^}]*\})?\s+(\S+)')
GUARD_INST = ("C", "Od", "Ob", "Oc", "Obc")


def now():
    return time.time()


def http(url, timeout=10.0, data=None):
    req = urllib.request.Request(url, data=data)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def api(port, path, params=None, timeout=60.0):
    q = ("?" + urllib.parse.urlencode(params)) if params else ""
    return json.loads(http("http://127.0.0.1:%d%s%s" % (port, path, q), timeout=timeout).decode())


def cell_of(plan, cid):
    d = dict(plan["defaults"])
    for c in plan["cells"]:
        if c["id"] == cid:
            d.update(c)
            return d
    raise KeyError(cid)


class GzCsv:
    def __init__(self, path, header):
        self.f = gzip.open(path, "at", newline="")
        self.w = csv.writer(self.f)
        self.w.writerow(header)

    def row(self, *r):
        self.w.writerow(r)

    def flush(self):
        self.f.flush()

    def close(self):
        self.f.close()


# ------------------------------------------------------------------------------------------------ init
def prom_cfg(c, inst, rdir):
    s, I = c["s"], c["I"]
    to = min(10, s)
    cfg = ["global:", "  scrape_interval: %ds" % s, "  scrape_timeout: %ds" % to, "  evaluation_interval: %ds" % I,
           "  external_labels:", "    e1_instance: %s" % inst, "rule_files:"]
    cfg += ["  - %s/%s" % (rdir, f) for f in GE.INSTANCES[inst]]
    cfg += ["scrape_configs:", "  - job_name: istio-pods-by-annotation", "    scrape_interval: %ds" % s,
            "    scrape_timeout: %ds" % to, "    http_sd_configs:",
            "      - url: http://127.0.0.1:%d/sd" % EXP_PORT, "        refresh_interval: 5s",
            "  - job_name: kube-state-metrics", "    scrape_interval: 30s", "    scrape_timeout: 10s",
            "    honor_labels: true", "    metrics_path: /ksm", "    static_configs:",
            "      - targets: ['127.0.0.1:%d']" % EXP_PORT]
    return "\n".join(cfg) + "\n"


def do_init(a):
    plan = json.load(open(a.plan))
    c = cell_of(plan, a.cell)
    rdir = os.path.join(a.shared, "rules")
    os.makedirs(rdir, exist_ok=True)
    info = GE.write_all(rdir, c["s"], c["I"], c["B"], c["N"])
    for inst in PORT:
        d = os.path.join(a.shared, inst)
        os.makedirs(os.path.join(d, "data"), exist_ok=True)
        cfg = prom_cfg(c, inst, rdir) if inst in c["instances"] else IDLE_CFG
        with open(os.path.join(d, "prometheus.yml"), "w", newline="\n") as f:
            f.write(cfg)
    t0 = now() + 20.0
    cellw = {"N": c["N"], "B": c["B"], "churn": c["churn"], "rd": c["rd"], "od": c["od"], "grace": c["grace"],
             "err": c["err"], "seed": c["seed"], "S": 4, "t0": t0}
    json.dump(cellw, open(os.path.join(a.shared, "cell.json"), "w"))
    json.dump({"faults": [], "losses": [], "churn_off": []}, open(os.path.join(a.shared, "control.json"), "w"))
    json.dump({"cell": c, "rules": info, "t_init": now(), "t0": t0}, open(os.path.join(a.shared, "init.json"), "w"),
              indent=1)
    print(json.dumps({"init": a.cell, "instances": c["instances"], "rules": info["hashes"]}), flush=True)


# ------------------------------------------------------------------------------------------------ run
class Run:
    def __init__(self, a):
        self.a = a
        self.plan = json.load(open(a.plan))
        self.c = cell_of(self.plan, a.cell)
        self.inst = list(self.c["instances"])
        self.dir = os.path.join(a.results, a.cell)
        os.makedirs(self.dir, exist_ok=True)
        self.ev = open(os.path.join(self.dir, "events.jsonl"), "a")
        self.ctl_path = os.path.join(a.shared, "control.json")
        self.ctl = {"faults": [], "losses": [], "churn_off": []}
        self.exporters = []
        self.seen_g, self.seen_r = set(), set()
        self.pids = {}

    def event(self, _ev, **kw):
        rec = {"t": now(), "event": _ev}
        rec.update(kw)
        self.ev.write(json.dumps(rec) + "\n")
        self.ev.flush()
        print("[%s] %s %s" % (self.a.cell, _ev, json.dumps(kw)[:300]), flush=True)

    def write_ctl(self):
        tmp = self.ctl_path + ".tmp"
        json.dump(self.ctl, open(tmp, "w"))
        os.replace(tmp, self.ctl_path)

    def start_exporters(self):
        k = self.c["shards"]
        for s in range(k):
            argv = [sys.executable, "-B", os.path.join(HERE, "exporter_e1.py"), "--cell",
                    os.path.join(self.a.shared, "cell.json"), "--control", self.ctl_path, "--shard", str(s),
                    "--nshards", str(k), "--port-base", str(EXP_PORT)]
            if s == 0:
                argv += ["--events", os.path.join(self.dir, "churn_events.jsonl")]
            log = open(os.path.join(self.dir, "exporter%d.log" % s), "a")
            self.exporters.append(subprocess.Popen(argv, stdout=log, stderr=subprocess.STDOUT))
        t = now()
        while now() - t < 60:
            try:
                for s in range(k):
                    http("http://127.0.0.1:%d/healthz" % (EXP_PORT + s), timeout=2)
                break
            except Exception:
                time.sleep(0.5)
        self.event("exporters_up", shards=k)

    def find_pids(self):
        """map instance -> Prometheus PID through /proc (shared process namespace)."""
        out = {}
        for p in os.listdir("/proc"):
            if not p.isdigit():
                continue
            try:
                cmd = open("/proc/%s/cmdline" % p, "rb").read().split(b"\0")
            except OSError:
                continue
            for inst, port in PORT.items():
                if (b"--web.listen-address=:%d" % port) in cmd:
                    out[inst] = int(p)
        self.pids = out

    def proc_stat(self, pid):
        try:
            f = open("/proc/%d/stat" % pid).read().rsplit(")", 1)[1].split()
            tck = os.sysconf("SC_CLK_TCK")
            return (int(f[11]) + int(f[12])) / tck, int(f[21]) * os.sysconf("SC_PAGE_SIZE")
        except Exception:
            return None

    def wait_ready(self, timeout=600):
        t = now()
        pending = set(self.inst)
        while pending and now() - t < timeout:
            for i in list(pending):
                try:
                    http("http://127.0.0.1:%d/-/ready" % PORT[i], timeout=2)
                    pending.discard(i)
                except Exception:
                    pass
            time.sleep(1.0)
        self.find_pids()
        self.event("instances_ready", missing=sorted(pending), pids=self.pids)
        return not pending

    def open_writers(self):
        self.wm = GzCsv(os.path.join(self.dir, "metrics.csv.gz"), ["ts", "inst", "metric", "labels", "value"])
        self.wg = GzCsv(os.path.join(self.dir, "groupevals.csv.gz"),
                        ["poll_ts", "inst", "group", "eval_ts", "duration_s", "samples", "missed_total",
                         "failures_total"])
        self.wr = GzCsv(os.path.join(self.dir, "ruleevals.csv.gz"),
                        ["poll_ts", "inst", "group", "rule", "type", "last_eval", "eval_time_s", "health", "state"])
        self.wp = GzCsv(os.path.join(self.dir, "proc.csv.gz"), ["ts", "inst", "pid", "cpu_s", "rss_b"])

    def poll_once(self, ts):
        for i in self.inst:
            try:
                text = http("http://127.0.0.1:%d/metrics" % PORT[i], timeout=4).decode()
            except Exception as e:
                self.wm.row("%.3f" % ts, i, "_poll_error", "", repr(e)[:80])
                text = ""
            grp = {}
            for line in text.split("\n"):
                if not line or line[0] == "#":
                    continue
                m = LINE.match(line)
                if not m or m.group(1) not in SEL:
                    continue
                name, lab, val = m.group(1), m.group(2) or "", m.group(3)
                self.wm.row("%.3f" % ts, i, name, lab, val)
                if name.startswith("prometheus_rule_group_") or name == "prometheus_rule_evaluation_failures_total":
                    g = re.search(r'rule_group="([^"]*)"', lab)
                    if g:
                        grp.setdefault(g.group(1), {})[name] = val
            for g, d in grp.items():
                le = d.get("prometheus_rule_group_last_evaluation_timestamp_seconds")
                if le is None or float(le) <= 0 or (i, g, le) in self.seen_g:
                    continue
                self.seen_g.add((i, g, le))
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
                        if key in self.seen_r:
                            continue
                        self.seen_r.add(key)
                        self.wr.row("%.3f" % ts, i, g["name"], r["name"], r["type"], r.get("lastEvaluation"),
                                    r.get("evaluationTime"), r.get("health"), r.get("state", ""))
            except Exception as e:
                self.wr.row("%.3f" % ts, i, "_error", repr(e)[:80], "", "", "", "", "")
            pid = self.pids.get(i)
            st = self.proc_stat(pid) if pid else None
            if st:
                self.wp.row("%.3f" % ts, i, pid, "%.2f" % st[0], st[1])
        for k, p in enumerate(self.exporters):
            st = self.proc_stat(p.pid)
            if st:
                self.wp.row("%.3f" % ts, "exp%d" % k, p.pid, "%.2f" % st[0], st[1])
        st = self.proc_stat(os.getpid())
        if st:
            self.wp.row("%.3f" % ts, "agent", os.getpid(), "%.2f" % st[0], st[1])

    def collect_until(self, t_end):
        last = now()
        while True:
            ts = now()
            if ts >= t_end:
                break
            self.poll_once(ts)
            if ts - last > 30:
                for w in (self.wm, self.wg, self.wr, self.wp):
                    w.flush()
                last = ts
            time.sleep(max(0.0, POLL - (now() - ts)))

    def end_queries(self, t_a, t_b):
        dur = int(t_b - t_a)
        for i in self.inst:
            port = PORT[i]
            out = {"inst": i, "window": [t_a, t_b]}

            def q(expr, t=t_b):
                try:
                    return api(port, "/api/v1/query", {"query": expr, "time": "%.3f" % t})["data"]["result"]
                except Exception as e:
                    return {"error": repr(e)[:200]}
            out["instant"] = {e: q(e) for e in (
                'count by (__name__) ({__name__=~"paperS:.*|pub:.*"})', 'count by (alertname, alertstate) (ALERTS)',
                'sum by (job) (scrape_samples_scraped)', 'count by (job) (up == 1)',
                'max by (job) (max_over_time(scrape_duration_seconds[%ds]))' % dur)}
            try:
                out["suff_samples"] = api(port, "/api/v1/query", {"query": "paperS:catalogue_suff[%ds]" % (dur + 60),
                                                                  "time": "%.3f" % t_b}, timeout=120)["data"]["result"]
            except Exception as e:
                out["suff_samples"] = {"error": repr(e)[:200]}
            try:
                out["tsdb_status"] = api(port, "/api/v1/status/tsdb", timeout=60)["data"]
            except Exception as e:
                out["tsdb_status"] = {"error": repr(e)[:200]}
            json.dump(out, open(os.path.join(self.dir, "end_%s.json" % i), "w"))
        if self.c.get("probe_sc") and "C" in self.inst:
            self.probe_sc(t_b)
        self.event("end_queries_done")

    def probe_sc(self, t):
        """P0-SC: does the engine skip the right operand of `and` when the left operand is empty?"""
        rules = GE.G.rule_exprs(open(os.path.join(self.a.shared, "rules", "v2c.rules.yml")).read())
        q1 = rules["paperS:catalogue_suff"]
        q2 = "(vector(1) == 0) and on() (%s)" % q1
        res = {}
        for name, ex in (("q1", q1), ("q2", q2)):
            vals = []
            for _ in range(3):
                try:
                    r = api(PORT["C"], "/api/v1/query", {"query": ex, "time": "%.3f" % t, "stats": "all"}, timeout=120)
                    vals.append([r["data"]["stats"]["samples"]["totalQueryableSamples"],
                                 r["data"]["stats"]["timings"]["evalTotalTime"]])
                except Exception as e:
                    vals.append(repr(e)[:160])
            res[name] = vals
        json.dump(res, open(os.path.join(self.dir, "probe_sc.json"), "w"), indent=1)
        self.event("probe_sc", result=res)

    # -------------------------------------------------------------------------------- safety episodes (section 7)
    def states(self):
        out = {}
        for i in self.inst:
            try:
                rj = api(PORT[i], "/api/v1/rules", {"type": "alert"}, timeout=5)
                out[i] = {r["name"]: r.get("state") for g in rj["data"]["groups"] for r in g["rules"]}
            except Exception:
                out[i] = None
        return out

    def poll_wait(self, pred, timeout):
        t_end = now() + timeout
        while now() < t_end:
            ts = now()
            self.poll_once(ts)
            if pred():
                return True
            time.sleep(max(0.0, POLL - (now() - ts)))
        return pred()

    def safety(self):
        rng = random.Random(self.c["seed"])
        world = json.loads(http("http://127.0.0.1:%d/world" % EXP_PORT).decode())
        cats = sorted(p[0] for p in world["pods"] if p[1] == "catalogue")
        prev_end = self.t_start
        for k_ep, kind in enumerate(self.c["episodes"]):
            k = rng.choice([2, 3, 4])
            pods = cats[:k]
            self.collect_until(max(prev_end + (self.c.get("ep_first", 600.0) if k_ep == 0 else self.c.get("ep_gap", 300.0)), now()))
            T0 = now()
            fault = {"pods": pods, "start": T0, "end": None}
            self.ctl["faults"].append(fault)
            self.write_ctl()
            self.event("T0_fault", ep=k_ep, kind=kind, k=k, pods=pods)

            def fired():
                st = self.states()
                return all(st.get(i) and st[i].get("paperS_latch") == "firing" for i in self.inst if i in GUARD_INST)
            ok = self.poll_wait(fired, 600)
            self.event("fired", ep=k_ep, ok=ok, states=self.states())
            self.collect_until(now() + 15.0)
            TL = now()
            loss = {"pods": pods, "start": TL, "end": None}
            if kind == "SP":
                loss.update({"mode": "drop_le_gt", "le": 150})
            self.ctl["losses"].append(loss)
            self.write_ctl()
            self.event("TL_loss", ep=k_ep, kind=kind, loss=loss)
            self.collect_until(TL + self.c.get("ep_loss", 900.0))
            E = now()
            fault["end"] = E
            loss["end"] = E
            self.write_ctl()
            self.event("E_recovery", ep=k_ep, E=E)
            self.collect_until(E + self.c.get("ep_obs", 900.0))
            prev_end = now()
            self.event("episode_end", ep=k_ep, states=self.states())

    def dump_alerts(self, t_a, t_b):
        rng_s = int(t_b - t_a) + 120
        for i in self.inst:
            out = {}
            for nm, ex in (("alerts", 'ALERTS{alertname=~"paperS_latch|paperS_latch_hold|paperS_H3q_dest|paperS_unknown"}[%ds]' % rng_s),
                           ("ticks", "paperS:eval_tick[%ds]" % rng_s), ("pub", "pub:catalogue_rps[%ds]" % rng_s),
                           ("suff", "paperS:catalogue_suff[%ds]" % rng_s)):
                try:
                    out[nm] = api(PORT[i], "/api/v1/query", {"query": ex, "time": "%.3f" % t_b}, timeout=180)["data"]["result"]
                except Exception as e:
                    out[nm] = {"error": repr(e)[:200]}
            json.dump(out, open(os.path.join(self.dir, "alerts_%s.json" % i), "w"))
        self.event("alerts_dumped")

    def main(self):
        meta = json.load(open(os.path.join(self.a.shared, "init.json")))
        for f in os.listdir(os.path.join(self.a.shared, "rules")):
            shutil.copy(os.path.join(self.a.shared, "rules", f), os.path.join(self.dir, f))
        for i in self.inst:
            shutil.copy(os.path.join(self.a.shared, i, "prometheus.yml"), os.path.join(self.dir, "prom_%s.yml" % i))
        self.event("start", cell=self.c, instances=self.inst, init=meta)
        self.start_exporters()
        if not self.wait_ready():
            self.event("instance_not_ready")
        self.open_writers()
        self.t_start = now()
        if self.c.get("episodes"):
            self.safety()
            self.dump_alerts(self.t_start, now())
        else:
            t_soak = self.t_start + self.c["warm"]
            self.collect_until(t_soak)
            self.event("soak_start", t=t_soak)
            t_end = t_soak + self.c["soak"]
            self.collect_until(t_end)
            self.event("soak_end", t=t_end)
            for w in (self.wm, self.wg, self.wr, self.wp):
                w.flush()
            self.end_queries(t_soak, t_end)
        for w in (self.wm, self.wg, self.wr, self.wp):
            w.close()
        for p in self.exporters:
            p.send_signal(signal.SIGTERM)
        open(os.path.join(self.dir, "DONE"), "w").write(json.dumps({"t": now()}))
        self.event("done")
        time.sleep(self.c.get("linger", 21600))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", choices=["init", "run"])
    ap.add_argument("--plan", required=True)
    ap.add_argument("--cell", required=True)
    ap.add_argument("--shared", required=True)
    ap.add_argument("--results", default="/results")
    a = ap.parse_args()
    if a.mode == "init":
        do_init(a)
    else:
        Run(a).main()


if __name__ == "__main__":
    main()
