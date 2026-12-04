"""Start / verify / stop the local RQ1 stack (exporters, Prometheus 3.15.0, Grafana OSS).

  python stack.py up        # starts everything, writes run\\pids.json, supervises until run\\STOP exists
  python stack.py verify    # health checks (targets, rules, datasource, Grafana rules evaluating, ports)
  python stack.py stop      # creates run\\STOP; the supervisor stops only the processes it started

Only 127.0.0.1 and ports 19090, 13000, 19101-19106 are configured.
"""
import json
import os
import shutil
import signal
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import psutil
import requests

LIVE = Path(__file__).resolve().parent.parent
SCRIPTS = LIVE / "scripts"
RUN = LIVE / "run"
TOOLS = Path(os.environ.get("PS_TOOLS", "tools"))
PROM_HOME = TOOLS / "prometheus-3.15.0.windows-amd64"
GRAFANA_HOME = TOOLS / "grafana-13.2.3"
PROM = "http://127.0.0.1:19090"
GRAF = "http://127.0.0.1:13000"
GAUTH = ("admin", "rq1local")
PODS = {f"p{i}": 19100 + i for i in range(1, 7)}
ALLOWED_PORTS = {19090, 13000, *PODS.values()}


def now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")[:-4] + "Z"


def log(msg):
    line = f"{now()} {msg}"
    print(line, flush=True)
    with open(RUN / "stack.log", "a", encoding="utf-8") as f:
        f.write(line + "\n")


def safe_replace(tmp, dst, tries=200):
    """os.replace with retries: on Windows the destination can be briefly open (Prometheus file_sd reads it)."""
    for i in range(tries):
        try:
            os.replace(tmp, dst)
            return
        except PermissionError:
            time.sleep(0.02)
    os.replace(tmp, dst)


def write_state(pods_state):
    tmp = RUN / "state.json.tmp"
    tmp.write_text(json.dumps({"pods": pods_state}, indent=1), encoding="utf-8")
    safe_replace(tmp, RUN / "state.json")


def write_targets(pods):
    tgts = [{"targets": [f"127.0.0.1:{PODS[p]}"], "labels": {"pod": p}} for p in sorted(pods)]
    tmp = RUN / "targets.json.tmp"
    tmp.write_text(json.dumps(tgts, indent=1), encoding="utf-8")
    safe_replace(tmp, RUN / "targets.json")


def up():
    RUN.mkdir(exist_ok=True)
    (RUN / "STOP").unlink(missing_ok=True)
    # fresh data dirs each start
    for d in (RUN / "prom_data", RUN / "grafana" / "data", RUN / "grafana" / "logs"):
        shutil.rmtree(d, ignore_errors=True)
    (RUN / "grafana").mkdir(exist_ok=True)
    for d in ("data", "logs", "plugins"):
        (RUN / "grafana" / d).mkdir(parents=True, exist_ok=True)
    subprocess.run([sys.executable, str(SCRIPTS / "gen_configs.py")], check=True)
    write_state({p: {"fault": False, "telemetry": "ok"} for p in PODS})
    write_targets(PODS)
    flags = subprocess.CREATE_NEW_PROCESS_GROUP
    procs = {}
    out = lambda n: open(RUN / f"{n}.out.log", "w", encoding="utf-8")
    procs["exporters"] = subprocess.Popen(
        [sys.executable, str(SCRIPTS / "exporters.py"), str(RUN / "state.json"), str(RUN / "exporters.log")],
        stdout=out("exporters"), stderr=subprocess.STDOUT, creationflags=flags)
    procs["prometheus"] = subprocess.Popen(
        [str(PROM_HOME / "prometheus.exe"), f"--config.file={SCRIPTS / 'prometheus.yml'}",
         f"--storage.tsdb.path={RUN / 'prom_data'}", "--web.listen-address=127.0.0.1:19090",
         "--storage.tsdb.retention.time=1d", "--log.level=info"],
        stdout=out("prometheus"), stderr=subprocess.STDOUT, creationflags=flags, cwd=str(RUN))
    procs["grafana"] = subprocess.Popen(
        [str(GRAFANA_HOME / "bin" / "grafana.exe"), "server", f"--homepath={GRAFANA_HOME}",
         f"--config={SCRIPTS / 'grafana' / 'grafana.ini'}"],
        stdout=out("grafana"), stderr=subprocess.STDOUT, creationflags=flags, cwd=str(GRAFANA_HOME))
    pids = {k: p.pid for k, p in procs.items()}
    (RUN / "pids.json").write_text(json.dumps({"started": now(), "pids": pids, "children": {}}, indent=1))
    log(f"started {pids}")
    dead = set()
    try:
        while not (RUN / "STOP").exists():
            time.sleep(2)
            # record child processes (e.g. Grafana backend plugin processes) so they can be stopped too
            children = {}
            for k, p in procs.items():
                try:
                    children[k] = [c.pid for c in psutil.Process(p.pid).children(recursive=True)]
                except psutil.Error:
                    children[k] = []
                if p.poll() is not None and k not in dead:
                    dead.add(k)
                    log(f"WARNING {k} exited with {p.returncode}")
            d = json.loads((RUN / "pids.json").read_text())
            d["children"] = children
            (RUN / "pids.json").write_text(json.dumps(d, indent=1))
    except KeyboardInterrupt:
        pass
    shutdown(procs)


def shutdown(procs):
    log("stopping")
    tree = {}
    for k, p in procs.items():
        try:
            tree[k] = [c.pid for c in psutil.Process(p.pid).children(recursive=True)]
        except psutil.Error:
            tree[k] = []
    for k in ("grafana", "prometheus", "exporters"):
        p = procs[k]
        if p.poll() is None:
            try:
                os.kill(p.pid, signal.CTRL_BREAK_EVENT)
            except OSError:
                pass
    deadline = time.time() + 20
    for k, p in procs.items():
        try:
            p.wait(timeout=max(0.1, deadline - time.time()))
        except subprocess.TimeoutExpired:
            log(f"{k} did not exit on CTRL_BREAK; terminating pid {p.pid}")
            p.terminate()
    for k, kids in tree.items():
        for pid in kids:
            try:
                psutil.Process(pid).terminate()
                log(f"terminated leftover child {pid} of {k}")
            except psutil.Error:
                pass
    log("stopped")


def listening_ports_of_tree():
    d = json.loads((RUN / "pids.json").read_text())
    pids = set(d["pids"].values())
    for v in d.get("children", {}).values():
        pids.update(v)
    res = []
    for c in psutil.net_connections(kind="inet"):
        if c.status == psutil.CONN_LISTEN and c.pid in pids:
            res.append((c.pid, c.laddr.ip, c.laddr.port))
    for proto in ("udp",):
        for c in psutil.net_connections(kind=proto):
            if c.pid in pids:
                res.append((c.pid, c.laddr.ip, c.laddr.port, "udp"))
    return sorted(set(res)), pids


def verify(quiet=False):
    ok = True
    rep = {}

    def chk(name, cond, detail=""):
        nonlocal ok
        ok &= bool(cond)
        rep[name] = {"ok": bool(cond), "detail": detail}
        if not quiet:
            print(f"[{'OK' if cond else 'FAIL'}] {name}: {detail}")

    try:
        r = requests.get(f"{PROM}/-/ready", timeout=3)
        chk("prometheus_ready", r.status_code == 200, r.text.strip())
        bi = requests.get(f"{PROM}/api/v1/status/buildinfo", timeout=3).json()["data"]
        chk("prometheus_version", bi["version"] == "3.15.0", f"{bi['version']} rev {bi['revision']}")
        t = requests.get(f"{PROM}/api/v1/targets", timeout=3).json()["data"]["activeTargets"]
        health = {x["labels"].get("pod"): x["health"] for x in t}
        chk("prometheus_targets_up", len(t) == 6 and all(h == "up" for h in health.values()), json.dumps(health))
        g = requests.get(f"{PROM}/api/v1/rules", timeout=3).json()["data"]["groups"]
        rules = [r for gg in g for r in gg["rules"]]
        bad = [r["name"] for r in rules if r.get("health") != "ok"]
        chk("prometheus_rules_loaded", len(rules) == 11 and not bad, f"{len(rules)} rules, unhealthy={bad}")
    except Exception as e:
        chk("prometheus", False, repr(e))
    try:
        h = requests.get(f"{GRAF}/api/health", timeout=3).json()
        chk("grafana_health", h.get("database") == "ok", json.dumps(h))
        ds = requests.get(f"{GRAF}/api/datasources/uid/prom-rq1/health", auth=GAUTH, timeout=10)
        chk("grafana_datasource_health", ds.status_code == 200 and ds.json().get("status") == "OK", ds.text[:200])
        pr = requests.get(f"{GRAF}/api/v1/provisioning/alert-rules", auth=GAUTH, timeout=5).json()
        summ = {x["title"]: (x.get("noDataState"), x.get("execErrState"), x.get("missingSeriesEvalsToResolve"),
                             x.get("for"), x.get("provenance")) for x in pr}
        chk("grafana_rules_provisioned", len(pr) == 20, json.dumps(summ))
        rr = requests.get(f"{GRAF}/api/prometheus/grafana/api/v1/rules", auth=GAUTH, timeout=5).json()
        grules = [r for gg in rr["data"]["groups"] for r in gg["rules"]]
        ev = {r["name"]: (r.get("health"), r.get("lastEvaluation"), r.get("lastError", "")) for r in grules}
        evaluating = all(v[1] and not v[1].startswith("0001") for v in ev.values()) and len(ev) == 20
        chk("grafana_rules_evaluating", evaluating and all(v[0] == "ok" for v in ev.values()), json.dumps(ev))
    except Exception as e:
        chk("grafana", False, repr(e))
    try:
        ports, pids = listening_ports_of_tree()
        extra = [p for p in ports if p[2] not in ALLOWED_PORTS]
        chk("listening_ports", all(p[1] == "127.0.0.1" for p in ports), json.dumps(ports) + f" non-spec-ports={extra}")
        rep["listening_ports"]["extra"] = extra
    except Exception as e:
        chk("listening_ports", False, repr(e))
    rep["_all_ok"] = ok
    return ok, rep


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "verify"
    if cmd == "up":
        up()
    elif cmd == "verify":
        ok, rep = verify()
        (RUN / "verify_last.json").write_text(json.dumps(rep, indent=1))
        sys.exit(0 if ok else 1)
    elif cmd == "stop":
        (RUN / "STOP").write_text(now())
        print("STOP requested")
