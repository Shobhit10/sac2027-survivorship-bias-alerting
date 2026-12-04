"""Replay the live Alertmanager notifications of each trial into unmodified Alerta 9.1.0 (rq4_consumer venv,
PostgreSQL from the pgserver wheel) and record Alerta's lifecycle per page rule (PROTOCOL.md section 8.6).

python replay_alerta.py <results_dir> [<results_dir> ...] --out <dir>     (run with rq4_consumer\\.venv python)

Alerta's state machine is event-driven (its only timer, ALERT_TIMEOUT = 86400 s, never fires within a trial), so
replaying the recorded webhook bodies in their receive order reproduces the transitions; the times reported are the
live receive times. Operator model as in the RQ4 consumer demo: the on-call acknowledges an incident as soon as it is
open. Between rules/trials every alert is deleted through the API (state reset, no code change). Read-only use of
rq4_consumer (its venv and alerta_server.py); everything is written under v2c_live/consumer/.
"""
import argparse
import json
import os
import subprocess
import time
from pathlib import Path

import requests

HERE = Path(__file__).resolve().parent
CONSUMER = HERE.parent.parent.parent / "rq4_consumer"
VENV_PY = CONSUMER / ".venv" / "Scripts" / "python.exe"
PG_BIN = CONSUMER / ".venv" / "Lib" / "site-packages" / "pgserver" / "pginstall" / "bin"
ALERTA_SERVER = CONSUMER / "scripts" / "alerta_server.py"
PORT_ALERTA, PORT_PG = 19122, 19123          # fixed by rq4_consumer/scripts/alerta_settings.py
URL = f"http://127.0.0.1:{PORT_ALERTA}"
PAGE = ["H3q_dest", "H2_gate", "kff5m", "H3q_src", "latch", "latch_hold", "latch_v2c", "latch_hold_v2c",
        "B_availhold", "B_cstar", "B_lot1h"]
S = requests.Session()


def start(run):
    run.mkdir(parents=True, exist_ok=True)
    data = run / "pgdata"
    if not data.exists():
        subprocess.run([str(PG_BIN / "initdb.exe"), "-D", str(data), "-U", "alerta", "--auth=trust", "-E", "UTF8",
                        "--no-locale"], check=True, stdout=open(run / "initdb.log", "wb"), stderr=subprocess.STDOUT)
    subprocess.run([str(PG_BIN / "pg_ctl.exe"), "-D", str(data), "-o", f"-p {PORT_PG} -c listen_addresses=127.0.0.1",
                    "-l", str(run / "postgres.log"), "-w", "start"], check=True, stdout=open(run / "pgctl.log", "ab"),
                   stderr=subprocess.STDOUT)
    import psycopg2
    c = psycopg2.connect(host="127.0.0.1", port=PORT_PG, user="alerta", dbname="postgres")
    c.autocommit = True
    with c.cursor() as cur:
        cur.execute("SELECT 1 FROM pg_database WHERE datname='alerta'")
        if not cur.fetchone():
            cur.execute("CREATE DATABASE alerta")
    c.close()
    env = dict(os.environ, ALERTA_DEMO_LOG_FILE=str(run / "alerta_app.log"))
    p = subprocess.Popen([str(VENV_PY), str(ALERTA_SERVER), str(PORT_ALERTA)], cwd=str(run), env=env,
                         stdout=open(run / "alerta.log", "ab"), stderr=subprocess.STDOUT)
    for _ in range(240):
        try:
            if S.get(f"{URL}/management/healthcheck", timeout=3).status_code == 200:
                return p
        except requests.RequestException:
            pass
        time.sleep(1)
    raise SystemExit("alerta not ready")


def stop(run, p):
    p.terminate()
    try:
        p.wait(20)
    except Exception:
        p.kill()
    subprocess.run([str(PG_BIN / "pg_ctl.exe"), "-D", str(run / "pgdata"), "-m", "fast", "-w", "stop"],
                   stdout=open(run / "pgctl.log", "ab"), stderr=subprocess.STDOUT)


def reset():
    for a in S.get(f"{URL}/alerts?page-size=1000", timeout=20).json().get("alerts", []):
        S.delete(f"{URL}/alert/{a['id']}", timeout=20)


def adapt(body):
    """The only adaptation (as rq4_consumer config/ADAPTATION.json): the study's page rules carry severity 'none'
    (RQ4 null-route convention), which Alerta rejects as an unknown severity; map it to 'critical'."""
    b = json.loads(json.dumps(body))
    for al in b.get("alerts", []):
        if al.get("labels", {}).get("severity") == "none":
            al["labels"]["severity"] = "critical"
    if b.get("commonLabels", {}).get("severity") == "none":
        b["commonLabels"]["severity"] = "critical"
    return b


def replay_trial(d, P):
    meta = json.load(open(d / "meta.json"))
    P = {"sock-shop": "paperS", "boutique": "paperSOB2"}.get(meta.get("app"), P)
    acts = {a["ev"][1]: a["t_conf"] for a in meta.get("actions", [])}
    fault_on, fault_off = acts.get("fault_on"), acts.get("fault_off")
    notes = [json.loads(x) for x in open(d / "notifications.jsonl", encoding="utf-8") if x.strip()]
    notes.sort(key=lambda x: x["recv"])
    out = {}
    for rule in PAGE:
        an = f"{P}_{rule}"
        seq = [n for n in notes if n["body"].get("groupLabels", {}).get("alertname") == an]
        if not seq:
            continue
        reset()
        trans, last = [], None
        for n in seq:
            r = S.post(f"{URL}/webhooks/prometheus", json=adapt(n["body"]), timeout=20)
            al = S.get(f"{URL}/alerts?event={an}", timeout=20).json().get("alerts", [])
            st = al[0]["status"] if al else None
            if st == "open":
                S.put(f"{URL}/alert/{al[0]['id']}/action", json={"action": "ack", "text": "on-call ack (replay)"},
                      timeout=20)
                st2 = S.get(f"{URL}/alert/{al[0]['id']}", timeout=20).json()["alert"]["status"]
            else:
                st2 = st
            trans.append({"recv": n["recv"], "am_status": n["body"].get("status"), "http": r.status_code,
                          "alerta_status": st, "after_ack": st2})
            last = st2
        closures = []
        for i, x in enumerate(trans):
            if x["alerta_status"] == "closed" and (i == 0 or trans[i - 1]["after_ack"] != "closed"):
                reopen = next((y["recv"] for y in trans[i + 1:] if y["alerta_status"] in ("open", "ack")), None)
                fa = bool(fault_on and fault_on <= x["recv"] < (fault_off or 9e18))
                end = min(v for v in (reopen, fault_off) if v) if fa else None
                closures.append({"t": x["recv"], "fault_active": fa,
                                 "closed_while_fault_s": round(end - x["recv"], 1) if end else None,
                                 "reopened_at": reopen})
        out[rule] = {"transitions": trans, "closures": closures, "final": last}
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("dirs", nargs="+")
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    run = HERE / "run"
    p = start(run)
    res = {}
    try:
        res["_alerta_manifest"] = S.get(f"{URL}/management/manifest", timeout=10).json()
        for rd in a.dirs:
            P = "paperSOB2" if ("boutique" in rd or rd.rstrip("/\\").endswith("ob")) else "paperS"
            for td in sorted((Path(rd) / "trials").iterdir()):
                if (td / "notifications.jsonl").exists() and (td / "meta.json").exists():
                    res[td.name] = replay_trial(td, P)
                    print(td.name, {k: len(v["closures"]) for k, v in res[td.name].items()}, flush=True)
    finally:
        stop(run, p)
    Path(a.out).mkdir(parents=True, exist_ok=True)
    (Path(a.out) / "alerta_replay.json").write_text(json.dumps(res, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
