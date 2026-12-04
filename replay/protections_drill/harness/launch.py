"""Drill 4 launcher: Grafana (for P1-P4) + eight lanes in parallel (P1-P4 partial, T1-T4 total).

  python launch.py            # the locked drill
Writes logs\\launch.jsonl, logs\\<lane>\\..., logs\\grafana_history.json; stops Grafana at the end.
"""
import json
import os
import random
import subprocess
import sys
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.normpath(os.path.join(HERE, ".."))
LOGS = os.path.join(ROOT, "logs")
GHOME = os.environ.get("GRAFANA_HOME", os.path.join(os.environ.get("PS_TOOLS", "tools"), "grafana-13.2.3"))
GRAF = "http://127.0.0.1:13100"
LANES = [("P1", "partial", 4101, 0), ("P2", "partial", 4102, 1), ("P3", "partial", 4103, 2), ("P4", "partial", 4104, 3),
         ("T1", "total", 4201, 4), ("T2", "total", 4202, 5), ("T3", "total", 4203, 6), ("T4", "total", 4204, 7)]


def log(ev_name, **kw):
    rec = {"ev": ev_name, "t": time.time(), **kw}
    with open(os.path.join(LOGS, "launch.jsonl"), "a") as f:
        f.write(json.dumps(rec) + "\n")
    print(ev_name, json.dumps(kw)[:300], flush=True)


def get(url, timeout=10):
    with urllib.request.urlopen(url, timeout=timeout) as r:
        return json.loads(r.read())


def main():
    os.makedirs(LOGS, exist_ok=True)
    rng = random.Random(4000)
    subprocess.check_call([sys.executable, "-B", os.path.join(HERE, "make_grafana.py")])
    glog = open(os.path.join(LOGS, "grafana.out.log"), "ab")
    graf = subprocess.Popen([os.path.join(GHOME, "bin", "grafana.exe"), "server", "--homepath=" + GHOME,
                             "--config=" + os.path.join(ROOT, "grafana", "grafana.ini")],
                            stdout=glog, stderr=subprocess.STDOUT, cwd=GHOME)
    ok = False
    for _ in range(120):
        try:
            h = get(GRAF + "/api/health", 3)
            ok = h.get("database") == "ok"
            if ok:
                break
        except Exception:
            pass
        time.sleep(1)
    log("grafana_up", ok=ok, pid=graf.pid)
    t_start = time.time()
    procs = {}
    for name, kind, seed, idx in LANES:
        out = os.path.join(LOGS, name)
        lf = open(os.path.join(LOGS, name + ".out.log"), "ab")
        procs[name] = subprocess.Popen([sys.executable, "-B", os.path.join(HERE, "lane.py"), "--lane", name, "--kind",
                                        kind, "--seed", str(seed), "--idx", str(idx), "--out", out],
                                       stdout=lf, stderr=subprocess.STDOUT)
        log("lane_started", lane=name, kind=kind, seed=seed, pid=procs[name].pid)
        time.sleep(rng.uniform(2, 20))
    while any(p.poll() is None for p in procs.values()):
        time.sleep(10)
    log("lanes_done", rc={k: p.returncode for k, p in procs.items()})
    hist = {}
    try:
        hist["annotations"] = get(GRAF + "/api/annotations?type=alert&limit=10000&from=%d&to=%d"
                                  % (int(t_start * 1000) - 600000, int(time.time() * 1000)), 30)
    except Exception as e:
        hist["annotations_err"] = repr(e)[:300]
    try:
        hist["rules_final"] = get(GRAF + "/api/prometheus/grafana/api/v1/rules", 30)
    except Exception as e:
        hist["rules_err"] = repr(e)[:300]
    with open(os.path.join(LOGS, "grafana_history.json"), "w") as f:
        json.dump(hist, f)
    log("grafana_history_dumped", n=len(hist.get("annotations", [])) if isinstance(hist.get("annotations"), list) else -1)
    graf.kill()
    try:
        graf.wait(30)
    except Exception:
        pass
    log("grafana_stopped")
    time.sleep(3)
    import shutil
    shutil.rmtree(os.path.join(ROOT, "grafana", "run"), ignore_errors=True)
    log("grafana_data_deleted", ok=not os.path.exists(os.path.join(ROOT, "grafana", "run")))


if __name__ == "__main__":
    main()
