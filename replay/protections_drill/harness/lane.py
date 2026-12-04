"""Drill 4 lane: one exporter + one Prometheus 3.13.2 (127.0.0.1 only) running one incident.

  python lane.py --lane P1 --kind partial --seed 4101 --idx 0 --out ..\\logs\\P1
  python lane.py --lane P1 --plumbing  (start, wait until suff = 1 and alerts inactive, stop; no fault, no loss)

Incident (PROTOCOL.md section 3): wait until paperS:catalogue_suff == 1 and all watched alerts inactive; + J1;
T0 fault on catalogue slots 0,1 (latency); wait until every must-fire alert is firing (cap T0 + 8 min); + J2;
L loss (HTTP 503 on /metrics) on the 2 faulty pods (partial) or on all 4 catalogue pods (total), fault continues;
E = L + D: fault and loss end together (targets return healthy); observe until the guard and absent alerts are
inactive (cap E + 12 min) + 60 s; dump raw ALERTS / recording-rule samples; stop; delete the TSDB.
"""
import argparse
import json
import os
import random
import shutil
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.normpath(os.path.join(HERE, ".."))
PROM = __import__("os").environ.get("DRILL_PROMETHEUS", "prometheus")
RULE_FILES = ["v2c_paper-s-rq4.rules.yml", "d4_baseline.rules.yml", "d4_transplant.rules.yml"]
GRAF = "http://127.0.0.1:13100"

SHAPES = ["P99", "Unh", "UnhFB", "Slow", "SlowFB"]
KFF = ["0", "1m", "5m", "15m"]
MUST_FIRE = (["D4_%s_kff%s" % (s, k) for s in SHAPES for k in KFF] +
             ["paperS_H3q_dest", "paperS_kff5m", "paperS_latch", "paperS_latch_hold",
              "D4T_Unh_v2clatch", "D4T_UnhFB_v2clatch"])
SETTLE = ["paperS_latch", "paperS_latch_hold", "paperS_unknown", "D4T_Unh_v2clatch", "D4T_UnhFB_v2clatch",
          "D4_AbsentIn_Bucket", "D4_AbsentIn_Health", "D4_AbsentOut_P99"]
PRE_INACTIVE = MUST_FIRE + ["paperS_unknown", "D4_AbsentIn_Bucket", "D4_AbsentIn_Health", "D4_AbsentOut_P99",
                            "D4_AbsentOut_UnhFB"]
QUERIES = {
    "suff": "paperS:catalogue_suff",
    "p99_guard": "paperS:catalogue_p99_dest_ms",
    "missing": "paperS:catalogue_missing_count",
    "agg_P99": "d4:agg_P99", "agg_Unh": "d4:agg_Unh", "agg_UnhFB": "d4:agg_UnhFB",
    "agg_Slow": "d4:agg_Slow", "agg_SlowFB": "d4:agg_SlowFB",
    "in_bucket": "d4:inputs_bucket_series", "in_health": "d4:inputs_health_series",
    "up_cat": 'count(up{job="istio-pods-by-annotation",pod=~"catalogue-.*"} == 1)',
}
RAW = ["ALERTS", "d4:eval_tick", "d4t:eval_tick", "paperS:eval_tick", "paperS:catalogue_suff",
       "paperS:catalogue_p99_dest_ms", "paperS:catalogue_missing_count", "d4:agg_P99", "d4:agg_Unh", "d4:agg_UnhFB",
       "d4:agg_Slow", "d4:agg_SlowFB", "d4:inputs_bucket_series", "d4:inputs_health_series",
       'up{job="istio-pods-by-annotation"}']


def now():
    return time.time()


def http(url, timeout=5.0, data=None):
    req = urllib.request.Request(url, data=data)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.status, r.read()


class Lane:
    def __init__(self, a):
        self.a = a
        self.name = a.lane
        self.out = os.path.abspath(a.out)
        os.makedirs(self.out, exist_ok=True)
        self.exp_port = 18851 + a.idx
        self.port = 18861 + a.idx
        self.rng = random.Random(a.seed)
        self.ev = open(os.path.join(self.out, "events.jsonl"), "a")
        self.polls = open(os.path.join(self.out, "polls.jsonl"), "a")
        self.cur = None
        self.stop_poll = False
        self.ctl = {"faults": [], "losses": [], "churn_off": []}
        self.ctl_path = os.path.join(self.out, "control.json")
        self.grafana = a.kind == "partial" and not a.plumbing

    def event(self, ev_name, **kw):
        rec = {"ev": ev_name, "t": now(), "lane": self.name, **kw}
        self.ev.write(json.dumps(rec) + "\n")
        self.ev.flush()
        print(self.name, ev_name, json.dumps(kw)[:200], flush=True)
        return rec["t"]

    def write_ctl(self):
        tmp = self.ctl_path + ".tmp"
        with open(tmp, "w") as f:
            json.dump(self.ctl, f)
        os.replace(tmp, self.ctl_path)

    def setup(self):
        self.write_ctl()
        cell = {"N": 4, "B": 13, "churn": 0.0, "rd": 15, "od": 0, "grace": 20, "err": 0.0, "seed": self.a.seed,
                "S": 4, "t0": now()}
        self.cell_path = os.path.join(self.out, "cell.json")
        json.dump(cell, open(self.cell_path, "w"))
        self.exp_log = open(os.path.join(self.out, "exporter.log"), "ab")
        self.exp = subprocess.Popen([sys.executable, "-B", os.path.join(HERE, "exporter_d4.py"), "--cell",
                                     self.cell_path, "--control", self.ctl_path, "--shard", "0", "--nshards", "1",
                                     "--port-base", str(self.exp_port)], stdout=self.exp_log, stderr=subprocess.STDOUT)
        t = now()
        while now() - t < 30:
            try:
                if http("http://127.0.0.1:%d/healthz" % self.exp_port, 2)[0] == 200:
                    break
            except Exception:
                time.sleep(0.5)
        world = json.loads(http("http://127.0.0.1:%d/world" % self.exp_port)[1])
        time.sleep(1.5)
        if self.exp.poll() is not None:
            self.event("not_our_process", exp_rc=self.exp.poll())
            raise SystemExit("port clash: exporter")
        self.cat = sorted([p[0] for p in world["pods"] if p[1] == "catalogue"])
        # slot order = exporter creation order; faulty = slots 0,1 (stable from the cell seed)
        self.slots = [p[0] for p in world["pods"] if p[1] == "catalogue"]
        rdir = os.path.join(self.out, "rules")
        os.makedirs(rdir, exist_ok=True)
        for f in RULE_FILES:
            shutil.copyfile(os.path.join(ROOT, "rules", f), os.path.join(rdir, f))
        self.tsdb = os.path.join(self.out, "tsdb")
        cfg = ["global:", "  scrape_interval: 5s", "  scrape_timeout: 4s", "  evaluation_interval: 30s",
               "  external_labels:", "    d4_lane: %s" % self.name, "rule_files:"]
        cfg += ["  - %s" % os.path.join(rdir, f).replace("\\", "/") for f in RULE_FILES]
        cfg += ["scrape_configs:", "  - job_name: istio-pods-by-annotation", "    http_sd_configs:",
                "      - url: http://127.0.0.1:%d/sd" % self.exp_port, "        refresh_interval: 5s",
                "  - job_name: kube-state-metrics", "    honor_labels: true", "    metrics_path: /ksm",
                "    static_configs:", "      - targets: ['127.0.0.1:%d']" % self.exp_port]
        self.cfg_path = os.path.join(self.out, "prometheus.yml")
        with open(self.cfg_path, "w", newline="\n") as f:
            f.write("\n".join(cfg) + "\n")
        self.argv = [PROM, "--config.file=" + self.cfg_path, "--storage.tsdb.path=" + self.tsdb,
                     "--storage.tsdb.retention.time=1d", "--web.listen-address=127.0.0.1:%d" % self.port,
                     "--log.level=warn"]
        self.prom_log = open(os.path.join(self.out, "prometheus.log"), "ab")
        self.prom = subprocess.Popen(self.argv, stdout=self.prom_log, stderr=subprocess.STDOUT)
        t = now()
        while now() - t < 120:
            try:
                if http("http://127.0.0.1:%d/-/ready" % self.port, 2)[0] == 200:
                    break
            except Exception:
                time.sleep(0.5)
        # shared machine: make sure the exporter and the Prometheus on our ports are ours
        flags = self.api("/api/v1/status/flags")["data"]
        if self.exp.poll() is not None or self.prom.poll() is not None or \
                os.path.normcase(os.path.abspath(flags.get("config.file", ""))) != os.path.normcase(self.cfg_path):
            self.event("not_our_process", exp_rc=self.exp.poll(), prom_rc=self.prom.poll(),
                       config_file=flags.get("config.file"))
            raise SystemExit("port clash: not our exporter/Prometheus")
        self.event("setup", cell=cell, slots=self.slots, prom_port=self.port, exp_port=self.exp_port,
                   argv=self.argv, rule_files=RULE_FILES)
        threading.Thread(target=self.poller, daemon=True).start()

    def api(self, path, **params):
        url = "http://127.0.0.1:%d%s" % (self.port, path)
        if params:
            url += "?" + urllib.parse.urlencode(params)
        return json.loads(http(url, 10)[1])

    def poll_once(self):
        rec = {"t": now()}
        try:
            rules = self.api("/api/v1/rules", type="alert")
            st = {}
            for g in rules["data"]["groups"]:
                for r in g["rules"]:
                    st[r["name"]] = {"state": r["state"], "lastEval": r.get("lastEvaluation"),
                                     "health": r.get("health"),
                                     "alerts": [[x["state"], x.get("activeAt"), x.get("keepFiringSince")]
                                                for x in r.get("alerts", [])]}
            rec["rules"] = st
        except Exception as e:
            rec["err"] = repr(e)[:160]
        q = {}
        for k, expr in QUERIES.items():
            try:
                res = self.api("/api/v1/query", query=expr)["data"]["result"]
                q[k] = [float(x["value"][1]) for x in res] if res else None
            except Exception as e:
                q[k] = "err"
        rec["q"] = q
        if self.grafana:
            try:
                g = json.loads(http(GRAF + "/api/prometheus/grafana/api/v1/rules", 8)[1])
                gs = {}
                for grp in g["data"]["groups"]:
                    for r in grp["rules"]:
                        if r.get("labels", {}).get("d4_lane") != self.name:
                            continue
                        gs[r["name"]] = {"state": r.get("state"), "health": r.get("health"),
                                         "alerts": [[x.get("state"), x.get("activeAt"), x.get("value"),
                                                     x.get("labels", {}).get("alertname"),
                                                     x.get("labels", {}).get("datasource_uid")]
                                                    for x in r.get("alerts", [])]}
                rec["graf"] = gs
            except Exception as e:
                rec["graf_err"] = repr(e)[:160]
        return rec

    def poller(self):
        while not self.stop_poll:
            t = now()
            rec = self.poll_once()
            self.cur = rec
            self.polls.write(json.dumps(rec) + "\n")
            self.polls.flush()
            time.sleep(max(0.0, 5.0 - (now() - t)))

    def state(self, name):
        c = self.cur
        if not c or "rules" not in c or name not in c["rules"]:
            return None
        return c["rules"][name]["state"]

    def wait_until(self, pred, timeout, step=1.0):
        t = now()
        while now() - t < timeout:
            if self.cur and pred():
                return True
            time.sleep(step)
        return False

    def sleep_until(self, t):
        while now() < t:
            time.sleep(min(1.0, max(0.0, t - now())))

    def pre_ok(self):
        c = self.cur
        suff = c["q"].get("suff")
        if not suff or suff[0] != 1.0:
            return False
        return all(self.state(n) == "inactive" for n in PRE_INACTIVE)

    def run(self):
        a = self.a
        self.setup()
        ok = self.wait_until(self.pre_ok, 900)
        self.event("pre_ok", ok=ok, q=self.cur["q"] if self.cur else None)
        if a.plumbing:
            self.finish(time.time() - 1200)
            return
        j1 = self.rng.uniform(0, 30)
        j2 = self.rng.uniform(0, 60)
        dur = self.rng.uniform(1110, 1170)
        if a.smoke:
            dur = 150.0
        faulty = self.slots[:2]
        lost = faulty if a.kind == "partial" else list(self.slots)
        self.event("plan", j1=j1, j2=j2, D=dur, faulty=faulty, lost=lost, kind=a.kind)
        time.sleep(j1)
        t0 = now()
        self.ctl["faults"] = [{"pods": faulty, "start": t0, "end": None}]
        self.write_ctl()
        self.event("fault_start", T0=t0)
        okf = self.wait_until(lambda: all(self.state(n) == "firing" for n in MUST_FIRE), 480)
        notf = [n for n in MUST_FIRE if self.state(n) != "firing"]
        self.event("all_firing", ok=okf, not_firing=notf,
                   graf=self.cur.get("graf") if self.cur else None)
        time.sleep(j2)
        tl = now()
        self.ctl["losses"] = [{"pods": lost, "start": tl, "end": None}]
        self.write_ctl()
        self.event("loss_start", L=tl, lost=lost)
        te = tl + dur
        self.sleep_until(te)
        te = now()
        self.ctl["faults"][0]["end"] = te
        self.ctl["losses"][0]["end"] = te
        self.write_ctl()
        self.event("end", E=te)
        settled = self.wait_until(lambda: all(self.state(n) == "inactive" for n in SETTLE), 720)
        self.event("settled", ok=settled, still=[n for n in SETTLE if self.state(n) != "inactive"])
        time.sleep(60)
        self.finish(t0 - 600)

    def finish(self, t_from):
        t_to = now()
        dump = {"t_from": t_from, "t_to": t_to, "raw": {}}
        rng = int(t_to - t_from) + 60
        for expr in RAW:
            try:
                res = self.api("/api/v1/query", query="%s[%ds]" % (expr, rng), time="%.3f" % t_to)
                dump["raw"][expr] = res["data"]["result"]
            except Exception as e:
                dump["raw"][expr] = {"error": repr(e)[:200]}
        with open(os.path.join(self.out, "raw_dump.json"), "w") as f:
            json.dump(dump, f)
        self.event("dumped", n={k: (len(v) if isinstance(v, list) else -1) for k, v in dump["raw"].items()})
        self.stop_poll = True
        time.sleep(6)
        for p in (self.prom, self.exp):
            try:
                p.kill()
                p.wait(20)
            except Exception:
                pass
        time.sleep(2)
        shutil.rmtree(self.tsdb, ignore_errors=True)
        self.event("stopped", tsdb_deleted=not os.path.exists(self.tsdb))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--lane", required=True)
    ap.add_argument("--kind", choices=["partial", "total"], default="partial")
    ap.add_argument("--seed", type=int, required=True)
    ap.add_argument("--idx", type=int, required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--plumbing", action="store_true")
    ap.add_argument("--smoke", action="store_true", help="shakedown only: loss phase 150 s; excluded from results")
    a = ap.parse_args()
    lane = Lane(a)
    try:
        lane.run()
    except Exception as e:
        lane.event("crash", err=repr(e)[:400])
        try:
            lane.finish(now() - 3600)
        except Exception:
            pass
        raise


if __name__ == "__main__":
    main()
