"""Shared paths, ports and process helpers for the RQ4 consumer demo (127.0.0.1 only, ports 19120-19139)."""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import psutil

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent                                   # replay/consumer_demo
PAPER = ROOT.parent                                  # replay/
TOOLS = Path(os.environ["PS_TOOLS"]) if "PS_TOOLS" in os.environ else ROOT / "tools"  # Prometheus and Alertmanager binaries
PROM_DIR = TOOLS / "prometheus-3.15.0.windows-amd64"
AM_DIR = TOOLS / "alertmanager-0.28.1.windows-amd64"
LOCKED_RULES = PAPER / "testbed" / "main" / "locked" / "paper-s-rq4.rules.yml"
VENV_PY = ROOT / ".venv" / "Scripts" / "python.exe"
CONFIG = ROOT / "config"
RUN = ROOT / "run"
RESULTS = ROOT / "results"

PORTS = {
    "prometheus": 19120,
    "alertmanager": 19121,
    "alerta": 19122,
    "postgres": 19123,
    "pod1": 19124, "pod2": 19125, "pod3": 19126, "pod4": 19127,
    "oracle": 19128,
    "recorder": 19129,
}
assert all(19120 <= p <= 19139 for p in PORTS.values())

# Pod names follow the Deployment naming pattern that the locked RQ4 rules select (catalogue-<rs-hash>-<5 chars>).
PODS = {
    "catalogue-7c9f8d6b5-a1b2c": PORTS["pod1"],
    "catalogue-7c9f8d6b5-k8s9x": PORTS["pod2"],
    "catalogue-7c9f8d6b5-m4n7p": PORTS["pod3"],
    "catalogue-7c9f8d6b5-q2w5z": PORTS["pod4"],
}
FAULTY = list(PODS)[:2]

PROM_URL = f"http://127.0.0.1:{PORTS['prometheus']}"
AM_URL = f"http://127.0.0.1:{PORTS['alertmanager']}"
ALERTA_URL = f"http://127.0.0.1:{PORTS['alerta']}"


def port_in_use(port):
    for c in psutil.net_connections(kind="tcp"):
        if c.laddr and c.laddr.port == port and c.status == psutil.CONN_LISTEN:
            return c.pid or -1
    return None


def write_json(path, obj):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, indent=1)
    # On Windows os.replace fails with "Access is denied" while another process (Prometheus' file_sd watcher, the
    # service's control loop) has the target open; retry briefly.
    for i in range(100):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            if i == 99:
                raise
            time.sleep(0.05)


def utc(ts):
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(ts)) + f".{int((ts % 1) * 1000):03d}Z"


class Procs:
    """Starts processes and remembers (pid, create_time) so that only our own processes are ever stopped."""

    def __init__(self, record_file):
        self.record_file = Path(record_file)
        self.items = {}

    def start(self, name, args, log_path, cwd=None, env=None):
        log = open(log_path, "ab")
        flags = subprocess.CREATE_NEW_PROCESS_GROUP if sys.platform == "win32" else 0
        p = subprocess.Popen([str(a) for a in args], stdout=log, stderr=subprocess.STDOUT, cwd=cwd, env=env,
                             creationflags=flags)
        self.items[name] = {"pid": p.pid, "create_time": psutil.Process(p.pid).create_time(),
                            "args": [str(a) for a in args], "popen": p}
        self._save()
        return p

    def _save(self):
        write_json(self.record_file,
                   {k: {kk: vv for kk, vv in v.items() if kk != "popen"} for k, v in self.items.items()})

    def alive(self, name):
        it = self.items.get(name)
        if not it:
            return False
        try:
            pr = psutil.Process(it["pid"])
            return abs(pr.create_time() - it["create_time"]) < 1 and pr.is_running()
        except psutil.NoSuchProcess:
            return False

    def stop(self, name, timeout=15):
        it = self.items.get(name)
        if not it or not self.alive(name):
            return
        pr = psutil.Process(it["pid"])
        for ch in pr.children(recursive=True):
            try:
                ch.terminate()
            except psutil.NoSuchProcess:
                pass
        pr.terminate()
        try:
            pr.wait(timeout)
        except psutil.TimeoutExpired:
            pr.kill()

    def stop_all(self, order=None):
        for name in (order or list(self.items)[::-1]):
            self.stop(name)


def cleanup_recorded(record_file):
    """Stop processes listed in a pids file of an interrupted run (only if pid and create time still match)."""
    record_file = Path(record_file)
    if not record_file.exists():
        return []
    stopped = []
    for name, it in json.load(open(record_file, encoding="utf-8")).items():
        try:
            pr = psutil.Process(it["pid"])
            if abs(pr.create_time() - it["create_time"]) < 1:
                pr.terminate()
                try:
                    pr.wait(10)
                except psutil.TimeoutExpired:
                    pr.kill()
                stopped.append(name)
        except psutil.NoSuchProcess:
            pass
    return stopped
