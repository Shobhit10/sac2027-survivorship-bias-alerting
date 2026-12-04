"""RQ1 live-layer scenario driver (resumable).

  python driver.py run [--only S0,S1] [--smoke]   # runs scenarios sequentially with a reset before each
  python driver.py status

Each scenario run writes, incrementally:
  results\\<run>.csv            long-format timeline (one row per observed item per 5 s poll)
  results\\raw\\<run>.jsonl      every raw API response (audit trail)
  results\\raw\\<run>_end.json   Grafana state history + alert annotations + Prometheus query_range (5 s step)
and appends the run to results\\progress.json only when it completed. A crashed run is re-run from scratch.
"""
import csv
import json
import os
import sys
import time
import traceback
from datetime import datetime, timezone
from pathlib import Path

import requests

LIVE = Path(__file__).resolve().parent.parent
SCRIPTS, RUN, RES = LIVE / "scripts", LIVE / "run", LIVE / "results"
RAW = RES / "raw"
PROM, GRAF = "http://127.0.0.1:19090", "http://127.0.0.1:13000"
GAUTH = ("admin", "rq1local")
PODS = [f"p{i}" for i in range(1, 7)]
PORTS = {p: 19100 + i for i, p in enumerate(PODS, 1)}
POLL = 5.0
AGGS = json.loads((SCRIPTS / "aggregates.json").read_text())
SESSION = requests.Session()


def F(*pods, **kw):  # helper: action setting pods
    return {"pods": {p: dict(kw) for p in pods}}


# offset (s from scenario start, after reset), action, label, mark
FAULT12 = (60, F("p1", "p2", fault=True), "fault p1,p2 (error_values)", "fault")
SCENARIOS = {
    "SMOKE": {"end": 130, "steps": [(20, F("p1", "p2", fault=True), "fault p1,p2", "fault"),
                                    (70, F("p1", "p2", telemetry="metrics_500"), "p1,p2 metrics_500", "loss")]},
    "S0": {"end": 360, "steps": [FAULT12, (180, {}, "no action (reference = would-be loss moment)", "loss")]},
    "S1": {"end": 420, "steps": [FAULT12, (180, F(*PODS, telemetry="down"), "all pods down", "loss")]},
    "S2_S8": {"end": 600, "steps": [FAULT12,
                                    (180, F("p1", "p2", telemetry="metrics_500"), "p1,p2 metrics_500", "loss"),
                                    (420, F("p1", "p2", fault=False, telemetry="ok"),
                                     "S8: p1,p2 -> ok (telemetry back, fault gone)", "recovery")]},
    "S3": {"end": 420, "steps": [FAULT12, (180, F("p1", "p2", telemetry="metrics_hang"), "p1,p2 metrics_hang", "loss")]},
    "S4": {"end": 420, "steps": [FAULT12, (180, F("p1", "p2", telemetry="down"), "p1,p2 down", "loss")]},
    "S5": {"end": 420, "steps": [FAULT12, (180, {"sd_remove": ["p1", "p2"]}, "p1,p2 removed from file_sd", "loss")]},
    "S6": {"end": 420, "steps": [(60, F("p1", "p2", "p3", "p4", fault=True), "fault p1..p4 (unhealthy)", "fault"),
                                 (180, F("p1", "p2", "p5", telemetry="metrics_500"), "p1,p2,p5 metrics_500", "loss")]},
    "S7a": {"end": 420, "steps": [(60, F("p1", fault=True), "fault p1", "fault"),
                                  (180, F("p1", telemetry="down"), "p1 down (target kept in SD)", "loss")]},
    "S7b": {"end": 420, "steps": [(60, F("p1", fault=True), "fault p1", "fault"),
                                  (180, {"sd_remove": ["p1"]}, "p1 removed from file_sd", "loss")]},
}
ORDER = ["S0", "S1", "S2_S8", "S3", "S4", "S5", "S6", "S7a", "S7b"]


def utcnow():
    return datetime.now(timezone.utc)


def iso(dt):
    return dt.strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def log(msg):
    line = f"{iso(utcnow())} {msg}"
    print(line, flush=True)
    with open(RES / "driver.log", "a", encoding="utf-8") as f:
        f.write(line + "\n")


# ------------------------------------------------------------------ control of the simulated world
def read_state():
    return json.loads((RUN / "state.json").read_text())["pods"]


def safe_replace(tmp, dst, tries=200):
    """os.replace with retries: on Windows the destination can be briefly open (Prometheus file_sd reads it)."""
    for i in range(tries):
        try:
            os.replace(tmp, dst)
            return
        except PermissionError:
            time.sleep(0.02)
    os.replace(tmp, dst)


def write_state(pods):
    tmp = RUN / "state.json.tmp"
    tmp.write_text(json.dumps({"pods": pods}, indent=1), encoding="utf-8")
    safe_replace(tmp, RUN / "state.json")


def write_targets(pods):
    tgts = [{"targets": [f"127.0.0.1:{PORTS[p]}"], "labels": {"pod": p}} for p in sorted(pods)]
    tmp = RUN / "targets.json.tmp"
    tmp.write_text(json.dumps(tgts, indent=1), encoding="utf-8")
    safe_replace(tmp, RUN / "targets.json")


def current_sd():
    return [t["labels"]["pod"] for t in json.loads((RUN / "targets.json").read_text())]


def apply(action):
    if "pods" in action:
        st = read_state()
        for p, kv in action["pods"].items():
            st[p].update(kv)
        write_state(st)
    if "sd_remove" in action:
        write_targets([p for p in current_sd() if p not in action["sd_remove"]])


def reset_world():
    write_state({p: {"fault": False, "telemetry": "ok"} for p in PODS})
    write_targets(PODS)


# ------------------------------------------------------------------ observation
def getj(url, **kw):
    try:
        r = SESSION.get(url, timeout=4, **kw)
        return r.json() if r.headers.get("Content-Type", "").startswith("application/json") else {"_status": r.status_code, "_text": r.text[:500]}
    except Exception as e:
        return {"_error": repr(e)}


def pq(expr):
    return getj(f"{PROM}/api/v1/query", params={"query": expr})


def lbl(d, drop=("alertname", "severity", "grafana_folder", "rq1_cfg", "rq1_shape", "__name__", "job",
                 "namespace", "service", "instance", "alertstate")):
    return ",".join(f"{k}={v}" for k, v in sorted(d.items()) if k not in drop)


def split_state(s):
    """Grafana states look like 'Normal', 'Alerting (NoData)', 'Normal (MissingSeries)'."""
    if s and "(" in s and s.endswith(")"):
        a, b = s.split("(", 1)
        return a.strip(), b[:-1].strip()
    return s, ""


def poll_once():
    snap = {"ts": iso(utcnow())}
    snap["prom_rules"] = getj(f"{PROM}/api/v1/rules", params={"type": "alert"})
    snap["prom_alerts"] = getj(f"{PROM}/api/v1/alerts")
    snap["prom_ALERTS"] = pq("ALERTS")
    snap["prom_ALERTS_FOR_STATE"] = pq("ALERTS_FOR_STATE")
    snap["prom_aggs"] = {k: pq(v) for k, v in AGGS.items()}
    g = getj(f"{GRAF}/api/prometheus/grafana/api/v1/rules", auth=GAUTH)
    for grp in g.get("data", {}).get("groups", []):
        for r in grp.get("rules", []):
            r.pop("query", None)
    snap["graf_rules"] = g
    snap["graf_alerts"] = getj(f"{GRAF}/api/prometheus/grafana/api/v1/alerts", auth=GAUTH)
    return snap


def rows_from(snap, t_rel, phase, run):
    base = {"ts_utc": snap["ts"], "t_rel_s": f"{t_rel:.1f}", "phase": phase, "run": run}
    out = []

    def add(**kw):
        out.append({**base, "source": "", "rule": "", "cfg": "", "instance": "", "state": "", "reason": "",
                    "value": "", "detail": "", **kw})

    # Prometheus rules (rule-level and instance-level)
    for grp in snap["prom_rules"].get("data", {}).get("groups", []):
        for r in grp["rules"]:
            add(source="prom_rule", rule=r["name"], cfg="prom", state=r.get("state", ""),
                detail=f"health={r.get('health')};lastError={r.get('lastError', '')}")
            for a in r.get("alerts", []):
                add(source="prom_alert", rule=r["name"], cfg="prom", instance=lbl(a["labels"]), state=a["state"],
                    value=a.get("value", ""),
                    detail=f"activeAt={a.get('activeAt')};keepFiringSince={a.get('keepFiringSince', '')}")
    for key, src in (("prom_ALERTS", "prom_ALERTS"), ("prom_ALERTS_FOR_STATE", "prom_AFS")):
        for s in snap[key].get("data", {}).get("result", []):
            m = s["metric"]
            add(source=src, rule=m.get("alertname", ""), cfg="prom", instance=lbl(m),
                state=m.get("alertstate", ""), value=s["value"][1])
    for name, res in snap["prom_aggs"].items():
        rr = res.get("data", {}).get("result", None)
        if rr is None:
            add(source="prom_agg", rule=name, state="query_error", detail=json.dumps(res)[:200])
        elif not rr:
            add(source="prom_agg", rule=name, state="empty")
        else:
            for s in rr:
                add(source="prom_agg", rule=name, instance=lbl(s["metric"], drop=("job", "namespace", "service", "instance")),
                    state="sample", value=s["value"][1])
    # Grafana
    gd = snap["graf_rules"]
    if "data" not in gd:
        add(source="graf_rule", rule="_api", state="api_error", detail=json.dumps(gd)[:200])
    for grp in gd.get("data", {}).get("groups", []):
        for r in grp.get("rules", []):
            cfg = r.get("labels", {}).get("rq1_cfg", "")
            add(source="graf_rule", rule=r["name"], cfg=cfg, state=r.get("state", ""),
                detail=f"health={r.get('health')};lastEvaluation={r.get('lastEvaluation')};lastError={r.get('lastError', '')};totals={json.dumps(r.get('totals', {}))}")
            for a in r.get("alerts", []):
                st, reason = split_state(a.get("state", ""))
                add(source="graf_alert", rule=r["name"], cfg=cfg, instance=lbl(a["labels"]), state=st,
                    reason=reason, value=a.get("value", ""), detail=f"activeAt={a.get('activeAt')}")
    return out


FIELDS = ["ts_utc", "t_rel_s", "phase", "run", "source", "rule", "cfg", "instance", "state", "reason", "value", "detail"]


# ------------------------------------------------------------------ reset
def is_clean():
    pa = getj(f"{PROM}/api/v1/alerts").get("data", {}).get("alerts", None)
    if pa is None or pa:
        return False, f"prom alerts={None if pa is None else [(a['labels']['alertname'], a['state']) for a in pa]}"
    up = pq('up{job="svc"}').get("data", {}).get("result", [])
    if len(up) != 6 or any(s["value"][1] != "1" for s in up):
        return False, f"up={[(s['metric'].get('pod'), s['value'][1]) for s in up]}"
    er = pq(AGGS["agg_ErrRatio"]).get("data", {}).get("result", [])
    if len(er) != 1 or float(er[0]["value"][1]) != 0.0:
        return False, f"errratio={er}"
    gd = getj(f"{GRAF}/api/prometheus/grafana/api/v1/rules", auth=GAUTH)
    if "data" not in gd:
        return False, "grafana api error"
    bad = []
    for grp in gd["data"]["groups"]:
        for r in grp["rules"]:
            for a in r.get("alerts", []):
                st, reason = split_state(a.get("state", ""))
                if st != "Normal" or reason not in ("", "MissingSeries"):
                    bad.append((r["name"], a["state"]))
            if r.get("health") != "ok":
                bad.append((r["name"], r.get("health")))
    if bad:
        return False, f"grafana not normal: {bad[:6]}"
    return True, "clean"


def reset(min_wait=20, max_wait=300):
    reset_world()
    t0 = time.time()
    log("reset: all pods ok, all 6 in SD; waiting for clean state")
    why = ""
    while time.time() - t0 < max_wait:
        time.sleep(5)
        if time.time() - t0 < min_wait:
            continue
        ok, why = is_clean()
        if ok:
            log(f"reset: clean after {time.time() - t0:.0f}s")
            return True
    log(f"reset: WARNING not clean after {max_wait}s ({why}); continuing")
    return False


# ------------------------------------------------------------------ scenario execution
def run_scenario(run):
    spec = SCENARIOS[run]
    RAW.mkdir(parents=True, exist_ok=True)
    clean = reset()
    csv_path, raw_path = RES / f"{run}.csv", RAW / f"{run}.jsonl"
    for p in (csv_path, raw_path):
        p.unlink(missing_ok=True)
    start = time.time()
    start_dt = utcnow()
    marks = {"start": iso(start_dt)}
    log(f"=== {run} start (reset clean={clean})")
    steps = sorted(spec["steps"], key=lambda s: s[0])
    si = 0
    loss_epoch = start + next((s[0] for s in steps if s[3] == "loss"), 0)
    next_poll = start
    phase = "warmup"
    with open(csv_path, "w", newline="", encoding="utf-8") as fc, open(raw_path, "w", encoding="utf-8") as fr:
        w = csv.DictWriter(fc, fieldnames=FIELDS)
        w.writeheader()
        last_iter = time.time()
        while True:
            now = time.time()
            if now - last_iter > 15:
                raise RuntimeError(f"time jump of {now - last_iter:.0f}s inside {run} (host sleep?); run invalid")
            last_iter = now
            if now - start >= spec["end"]:
                break
            if si < len(steps) and now - start >= steps[si][0]:
                off, action, label, mark = steps[si]
                apply(action)
                t_act = utcnow()
                if mark == "loss":
                    loss_epoch = t_act.timestamp()
                marks[mark] = iso(t_act)
                phase = mark
                ev = {"ts_utc": iso(t_act), "t_rel_s": f"{time.time() - loss_epoch:.1f}", "phase": phase, "run": run,
                      "source": "driver", "rule": "event", "cfg": "", "instance": "", "state": mark, "reason": "",
                      "value": "", "detail": f"{label}; action={json.dumps(action)}"}
                w.writerow(ev)
                fc.flush()
                log(f"{run} t={now - start:.1f}s {mark}: {label}")
                si += 1
                continue
            if now >= next_poll:
                snap = poll_once()
                t_rel = time.time() - loss_epoch
                snap["t_rel_s"] = round(t_rel, 2)
                snap["phase"] = phase
                fr.write(json.dumps(snap) + "\n")
                for row in rows_from(snap, t_rel, phase, run):
                    w.writerow(row)
                fc.flush()
                fr.flush()
                next_poll += POLL
                continue
            nxt = min(next_poll, start + steps[si][0] if si < len(steps) else next_poll, start + spec["end"])
            time.sleep(max(0.05, min(0.5, nxt - time.time())))
    end_dt = utcnow()
    marks["end"] = iso(end_dt)
    end_dump(run, start_dt, end_dt)
    prog = load_progress()
    prog["completed"][run] = {**marks, "reset_clean": clean, "csv": csv_path.name}
    save_progress(prog)
    log(f"=== {run} done")


def end_dump(run, start_dt, end_dt):
    s, e = start_dt.timestamp() - 5, end_dt.timestamp() + 5
    out = {"window": [iso(start_dt), iso(end_dt)]}
    out["grafana_annotations"] = getj(f"{GRAF}/api/annotations",
                                      params={"type": "alert", "from": int(s * 1000), "to": int(e * 1000), "limit": 10000},
                                      auth=GAUTH)
    hist = {}
    rules = getj(f"{GRAF}/api/v1/provisioning/alert-rules", auth=GAUTH)
    for r in rules if isinstance(rules, list) else []:
        hist[r["title"]] = getj(f"{GRAF}/api/v1/rules/history",
                                params={"ruleUID": r["uid"], "from": int(s), "to": int(e), "limit": 1000}, auth=GAUTH)
    out["grafana_state_history"] = hist
    rng = {}
    for name, expr in [("ALERTS", "ALERTS"), ("ALERTS_FOR_STATE", "ALERTS_FOR_STATE")] + list(AGGS.items()):
        rng[name] = getj(f"{PROM}/api/v1/query_range", params={"query": expr, "start": s, "end": e, "step": "5s"})
    out["prom_query_range_5s"] = rng
    (RAW / f"{run}_end.json").write_text(json.dumps(out), encoding="utf-8")


def load_progress():
    p = RES / "progress.json"
    return json.loads(p.read_text()) if p.exists() else {"completed": {}}


def save_progress(prog):
    tmp = RES / "progress.json.tmp"
    tmp.write_text(json.dumps(prog, indent=1))
    os.replace(tmp, RES / "progress.json")


def keep_awake():
    """Ask Windows not to idle-sleep while the driver runs (the first full run lost S5 to a host sleep)."""
    try:
        import ctypes
        ES_CONTINUOUS, ES_SYSTEM_REQUIRED = 0x80000000, 0x00000001
        ok = ctypes.windll.kernel32.SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM_REQUIRED)
        log(f"SetThreadExecutionState(ES_CONTINUOUS|ES_SYSTEM_REQUIRED) -> {ok}")
    except Exception as e:
        log(f"keep_awake failed: {e!r}")


def main():
    RES.mkdir(exist_ok=True)
    keep_awake()
    cmd = sys.argv[1] if len(sys.argv) > 1 else "status"
    if cmd == "status":
        print(json.dumps(load_progress(), indent=1))
        return
    if cmd == "run":
        if "--smoke" in sys.argv:
            todo = ["SMOKE"]
        elif "--only" in sys.argv:
            todo = sys.argv[sys.argv.index("--only") + 1].split(",")
        else:
            todo = ORDER
        done = load_progress()["completed"]
        for run in todo:
            if run in done and "--force" not in sys.argv:
                log(f"skip {run} (already completed)")
                continue
            for attempt in range(2):
                try:
                    run_scenario(run)
                    break
                except Exception:
                    log(f"ERROR in {run} attempt {attempt}: {traceback.format_exc()}")
        reset_world()
        log("all requested scenarios processed; world reset to healthy")


if __name__ == "__main__":
    main()
