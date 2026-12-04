"""C5 common-cause driver (ps-cc). In-cluster, python:3.12-slim, standard library only.

  python3 driver.py cal   <plan.json> <results_dir>          calibration episodes (parallel sample_limit pools)
  python3 driver.py trials <plan.json> <results_dir> <selection.json>   consequence trials
  options via env: CC_SMOKE=1 (shortened timeline, results marked SMOKE; never analysed)

Every unit: rollout-restart of ps-cc/catalogue (fresh replicas: Envoy never forgets a label combination), warm-up,
healthy maximum H = max over the 4 replicas of scrape_samples_post_metric_relabeling over 120 s, sample_limit(s) set
from H, then the timeline. Faults only through the in-pod toxiproxy of the target replicas (PROTOCOL.md s.4).
Resumable: progress.json; a unit that completed is never repeated; an interrupted unit is re-run from its start.
"""
import json
import math
import os
import random
import signal
import sys
import threading
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request

import cclib as C
import promcfg

SMOKE = os.environ.get("CC_SMOKE") == "1"
GRID = [("cal_f102", 1.02), ("cal_f105", 1.05), ("cal_f110", 1.10), ("cal_f125", 1.25), ("cal_f150", 1.50),
        ("cal_f200", 2.00)]
LAT = {"latency": 400, "jitter": 0}
WARMUP = 90 if SMOKE else 240
H_WIN = 60 if SMOKE else 120
# calibration timeline (s from t0)
CAL_T = ({"fault_on": 30, "esc_on": 90, "esc_off": 240, "end": 300} if SMOKE else
         {"fault_on": 120, "esc_on": 300, "esc_off": 600, "end": 720})
# trial timeline (s from t0) = RQ4 v1.1 s.5 (fault 5, loss trigger 12, trigger off 24, fault off 26, end 28)
TRIAL_T = ({"fault_on": 60, "esc_on": 180, "esc_off": 300, "fault_off": 330, "end": 360} if SMOKE else
           {"fault_on": 300, "esc_on": 720, "esc_off": 1440, "fault_off": 1560, "end": 1680})
SETTLE_MAX = 120 if SMOKE else 480
TAIL = 75
PFXS = ("paperS", "paperSv2c")
STOP = threading.Event()
RES = None
LOGF = None
PROG = {}


# ------------------------------------------------------------------------------------------------ logging/progress
def now():
    return time.time()


def log(ev, **kw):
    rec = {"epoch": round(now(), 3), "utc": C.utc(), "ev": ev, **kw}
    line = json.dumps(rec, default=str)
    print(line, flush=True)
    if LOGF:
        LOGF.write(line + "\n")
        LOGF.flush()
    return rec


def save_prog():
    tmp = os.path.join(RES, "progress.json.tmp")
    json.dump(PROG, open(tmp, "w"), indent=1)
    os.replace(tmp, os.path.join(RES, "progress.json"))


def sleep_until(t):
    while not STOP.is_set() and now() < t:
        time.sleep(min(1.0, max(0.0, t - now())))
    if STOP.is_set():
        raise KeyboardInterrupt("stop requested")


def retry(fn, n=3, wait=3):
    for i in range(n):
        try:
            return fn()
        except Exception:
            if i == n - 1:
                raise
            time.sleep(wait)


# ------------------------------------------------------------------------------------------------ fault primitives
def readback(ip, want):
    """want: set of toxic names that must be present (and nothing else)."""
    names = sorted(t["name"] for t in (C.toxics(ip) or []))
    return names == sorted(want), names


def clean_all(reason):
    """Revert: no toxic on any catalogue replica, every 'ready' proxy present. Idempotent."""
    out = {}
    for n, ip, node, ready, ph in C.catalogue_pods():
        if not ip:
            continue
        try:
            for t in C.toxics(ip) or []:
                C.del_toxic(ip, t["name"])
            C.set_ready(ip, True)
            out[n] = readback(ip, [])[0]
        except Exception as e:
            out[n] = repr(e)[:120]
    log("clean_all", reason=reason, result=out)
    return out


PULSE = {"S1": 10, "S2": 30, "S3": None}      # seconds of DB timeout per 60 s (None = continuous): severity ladder


def esc_toxic(variant):
    if variant in PULSE:
        return "err", "timeout", {"timeout": 1000}
    raise ValueError(variant)


def act(ev, targets, fn, want, unit, planned=None, **kw):
    res, ok = {}, True
    for n, ip in targets:
        try:
            fn(n, ip)
            good, names = readback(ip, want)
        except Exception as e:
            good, names = False, repr(e)[:160]
        res[n] = names
        ok = ok and good
    late = None if planned is None else round(now() - planned, 1)
    return log(ev, unit=unit, targets=[n for n, _ in targets], readback=res, readback_ok=ok, late_s=late, **kw)


# ------------------------------------------------------------------------------------------------ unit setup
def wait_fresh(tag, timeout=420):
    t1 = now()
    while now() - t1 < timeout:
        try:
            d = C.k8s(f"/apis/apps/v1/namespaces/{C.NS}/deployments/catalogue")
            st, sp = d.get("status", {}), d.get("spec", {})
            pods = C.pods("name=catalogue")
            cur = [p for p in pods if C.CAT_RX.match(p["metadata"]["name"])]
            fresh = [p for p in cur if (p["metadata"].get("annotations") or {}).get("paper-s-cc/restart") == str(tag)]
            if (d["metadata"]["generation"] == st.get("observedGeneration") and st.get("updatedReplicas") == 4
                    and st.get("readyReplicas") == 4 and st.get("availableReplicas") == 4 and len(cur) == 4
                    and len(fresh) == 4 and not any(p["metadata"].get("deletionTimestamp") for p in cur)
                    and all(r[3] and r[1] for r in C.catalogue_pods())):
                return round(now() - t1, 1)
        except Exception:
            pass
        time.sleep(5)
    raise RuntimeError("catalogue rollout not complete")


def up_by_pod(job):
    return {dict(k).get("pod"): v for k, v in C.pvec(f'up{{job="{job}"}}').items()}


def unit_setup(uid, attempt):
    """Fresh replicas, warm-up, clean-combination check, H. Returns dict or raises."""
    tag = f"{uid}-a{attempt}-{int(now())}"
    rev = f"{uid}-a{attempt}-base"
    C.apply_prom_config(promcfg.render(main_limit=0, rev=rev), rev)          # no limit while H is measured
    C.restart_catalogue(tag)
    dt = wait_fresh(tag)
    pods = C.catalogue_pods()
    log("fresh", unit=uid, tag=tag, rollout_s=dt, pods=pods)
    t1 = now()
    while now() - t1 < 120:                                                   # all four discovered and scraped
        u = up_by_pod(promcfg.MAIN_JOB)
        if all(u.get(p[0]) == 1.0 for p in pods):
            break
        time.sleep(5)
    sleep_until(now() + WARMUP)
    combos = {}
    for n, ip, node, ready, ph in pods:
        s = C.shadow(ip)
        c = C.combos(s["samples"])
        combos[n] = {"kept": s["n_kept"], "http": c["http"], "tcp": c["tcp"]}
    clean = all(len(v["http"]) == 1 and v["http"][0][1] == "front-end" and v["http"][0][3] == "200"
                and all(t[3] == "-" for t in v["tcp"]) for v in combos.values())
    vec = C.pvec(f'max_over_time(scrape_samples_post_metric_relabeling{{job="{promcfg.MAIN_JOB}"}}[{H_WIN}s])')
    hp = {dict(k).get("pod"): int(v) for k, v in vec.items()}
    names = [p[0] for p in pods]
    ok = clean and all(n in hp for n in names)
    H = max(hp[n] for n in names) if ok else None
    return {"tag": tag, "pods": pods, "names": names, "combos": combos, "clean": clean, "h_by_pod": hp, "H": H, "ok": ok}


def precheck(uid, jobs, secs=60, alerts=True):
    """All four replicas up=1 in every listed job over the last `secs` s; prober alive; no study alert active."""
    t1 = now()
    while now() - t1 < 240:
        sleep_until(now() + 15)
        ok = True
        for j in jobs:
            v = C.pvec(f'min_over_time(up{{job="{j}"}}[{secs}s])')
            if len(v) != 4 or any(x != 1.0 for x in v.values()):
                ok = False
        act_ = active_alerts() if alerts else []
        if ok and not act_:
            return round(now() - t1, 1)
    raise RuntimeError(f"precheck failed: jobs {jobs}, active {active_alerts()}")


def active_alerts():
    out = []
    for p in PFXS:
        try:
            d = C.pq(f'ALERTS{{alertname=~"{p}_.*"}}')
            out += sorted({f'{x["metric"]["alertname"]}:{x["metric"]["alertstate"]}' for x in d["data"]["result"]})
        except Exception:
            out.append("?")
    return out


# ------------------------------------------------------------------------------------------------ monitoring loop
class Monitor(threading.Thread):
    """Every 15 s: shadow scrape of the 4 replicas; every 30 s: EndpointSlice + Ready; every 60 s: target toxics."""

    def __init__(self, uid, pods, targets, want):
        super().__init__(daemon=True)
        self.uid, self.pods, self.targets, self.want = uid, pods, targets, want
        self.halt = threading.Event()
        self.f = open(os.path.join(RES, uid, "shadow.jsonl"), "a")
        self.k = 0

    def run(self):
        while not self.halt.is_set():
            t = now()
            row = {"t": round(t, 1), "pods": {}}
            for n, ip, *_ in self.pods:
                try:
                    s = C.shadow(ip)
                    c = C.combos(s["samples"])
                    row["pods"][n] = {"kept": s["n_kept"], "req": c["dest_requests_by_code"], "n_http": len(c["http"]),
                                      "n_tcp": len(c["tcp"])}
                except Exception as e:
                    row["pods"][n] = {"error": repr(e)[:100]}
            self.f.write(json.dumps(row) + "\n")
            self.f.flush()
            if self.k % 2 == 0:
                try:
                    log("eps_sample", unit=self.uid, endpoints=C.endpointslice_ready(),
                        ready={p[0]: p[3] for p in C.catalogue_pods()})
                except Exception as e:
                    log("eps_sample_error", unit=self.uid, err=repr(e)[:160])
            if self.k % 4 == 0:
                for n, ip in self.targets:
                    try:
                        log("toxic_guard", unit=self.uid, pod=n, toxics=sorted(x["name"] for x in C.toxics(ip) or []),
                            want=sorted(self.want()))
                    except Exception as e:
                        log("toxic_guard_error", unit=self.uid, pod=n, err=repr(e)[:160])
            self.k += 1
            self.halt.wait(max(0.0, 15 - (now() - t)))


def snapshot_targets(uid, tag):
    try:
        tg = [{"job": t["labels"].get("job"), "pod": t["labels"].get("pod"), "health": t["health"],
               "lastError": t.get("lastError"), "lastScrape": t.get("lastScrape")}
              for t in C.prom_targets() if t["labels"].get("pod", "").startswith("catalogue-")
              and not t["labels"].get("pod", "").startswith("catalogue-db")]
        log("targets_snapshot", unit=uid, tag=tag, targets=tg)
    except Exception as e:
        log("targets_snapshot_error", unit=uid, err=repr(e)[:160])


# ------------------------------------------------------------------------------------------------ collection
CAT_RE = "catalogue-[0-9a-z]+-[0-9a-z]{5}"


def queries(pfx, R):
    rec = f"{pfx}:catalogue"
    hist = ('istio_request_duration_milliseconds_bucket{destination_workload="catalogue",'
            'destination_workload_namespace="ps-cc",reporter="%s"}')
    p99 = 'histogram_quantile(0.99, sum by (le) (rate(' + hist + '[2m])))'
    up_cat = f'up{{job="istio-pods-by-annotation",namespace="ps-cc",pod=~"{CAT_RE}"}}'
    ready = f'kube_pod_status_ready{{namespace="ps-cc",pod=~"{CAT_RE}",condition="true"}}'
    al = f'ALERTS{{alertname=~"{pfx}_.*"}}'
    rng = {"alerts": al, "p99_dest_raw": p99 % "destination", "p99_src_raw": p99 % "source",
           "p99_dest_rec": f"{rec}_p99_dest_ms", "p99_src_rec": f"{rec}_p99_src_ms",
           "gate_up_count": f"{rec}_up_count", "expected_count": f"{rec}_expected_count",
           "missing_count": f"{rec}_missing_count", "suff": f"{rec}_suff", "coverage_min": f"{rec}_coverage_min",
           "ok_suff": f"{rec}_ok_suff", "up_cat": up_cat, "ready_cat": ready,
           "dest_count_by_pod": ('sum by (pod) (istio_request_duration_milliseconds_count{reporter="destination",'
                                 'destination_workload="catalogue",destination_workload_namespace="ps-cc"})'),
           "dest_rate_by_pod": ('sum by (pod) (rate(istio_requests_total{reporter="destination",destination_workload='
                                '"catalogue",destination_workload_namespace="ps-cc"}[1m]))'),
           "src_rate_by_code": ('sum by (response_code) (rate(istio_requests_total{reporter="source",destination_workload='
                                '"catalogue",destination_workload_namespace="ps-cc"}[1m]))'),
           "exceeded_total": 'prometheus_target_scrapes_exceeded_sample_limit_total'}
    raw = {"raw_alerts": f"{al}[{R}s]", "raw_tick": f"{pfx}:eval_tick[{R}s]", "raw_suff": f"{rec}_suff[{R}s]",
           "raw_ok_suff": f"{rec}_ok_suff[{R}s]", "raw_p99_dest": f"{rec}_p99_dest_ms[{R}s]",
           "raw_p99_src": f"{rec}_p99_src_ms[{R}s]", "raw_gate": f"{rec}_up_count[{R}s]",
           "raw_missing": f"{rec}_missing_count[{R}s]", "raw_expected": f"{rec}_expected_count[{R}s]",
           "raw_coverage": f"{rec}_coverage_min[{R}s]", "raw_up_cat": f"{up_cat}[{R}s]",
           "raw_ready_cat": f"{ready}[{R}s]", "raw_ksm_up": f'up{{job="kube-state-metrics"}}[{R}s]',
           "raw_post_cat": f'scrape_samples_post_metric_relabeling{{job="istio-pods-by-annotation",pod=~"{CAT_RE}"}}[{R}s]',
           "raw_up_all_pools": f'up{{job=~"istio-pods-by-annotation|cal_.*",pod=~"{CAT_RE}"}}[{R}s]',
           "raw_post_all_pools": (f'scrape_samples_post_metric_relabeling{{job=~"istio-pods-by-annotation|cal_.*",'
                                  f'pod=~"{CAT_RE}"}}[{R}s]')}
    return rng, raw


def frontend_restarts():
    """Restart count of the front-end container (Sock Shop front-end crashes on a non-JSON catalogue reply)."""
    try:
        return {p["metadata"]["name"]: sum(c.get("restartCount", 0) for c in p["status"].get("containerStatuses", []))
                for p in C.pods("name=front-end")}
    except Exception as e:
        return {"error": repr(e)[:100]}


def runtime_start():
    try:
        st, b = C._http(C.PROM + "/api/v1/status/runtimeinfo", timeout=30)
        return json.loads(b)["data"]["startTime"]
    except Exception:
        return None


def collect(uid, start, end, prom_start):
    d = os.path.join(RES, uid)
    R = int(end - start) + 60
    for pfx, fn in (("paperS", "prometheus.json"), ("paperSv2c", "prometheus_v2c.json")):
        rng, raw = queries(pfx, R)
        res = {}
        for k, q in rng.items():
            res[k] = retry(lambda q=q: C.pr(q, start, end, 15))
        for k, q in raw.items():
            res[k] = retry(lambda q=q: C.pq(q, end))
        json.dump({"start": start, "end": end, "start_utc": C.utc(start), "end_utc": C.utc(end),
                   "queries": {**rng, **raw}, "runtimeinfo_start": prom_start, "runtimeinfo_end": runtime_start(),
                   "results": res}, open(os.path.join(d, fn), "w"))
    since = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(start - 60))
    open(os.path.join(d, "prober.log"), "w").write(retry(lambda: C.pod_log("paper-s-prober", since_time=since)))
    json.dump({"catalogue": C.catalogue_pods(), "frontend_restarts_end": frontend_restarts()},
              open(os.path.join(d, "pods_end.json"), "w"), indent=1)
    log("collected", unit=uid, start=C.utc(start), end=C.utc(end))


# ------------------------------------------------------------------------------------------------ calibration
def run_cal_episode(ep, attempt):
    uid, variant, ranks = ep["id"], ep["variant"], ep["ranks"]
    os.makedirs(os.path.join(RES, uid), exist_ok=True)
    su = unit_setup(uid, attempt)
    log("setup", unit=uid, **{k: v for k, v in su.items() if k != "pods"})
    if not su["ok"]:
        raise RuntimeError("setup not clean: " + json.dumps(su["combos"])[:400])
    H = su["H"]
    cal = {name: int(math.ceil(H * f - 1e-9)) for name, f in GRID}
    rev = f"{uid}-a{attempt}-cal"
    cfg = promcfg.render(main_limit=0, cal_limits=cal, rev=rev)
    open(os.path.join(RES, uid, "prometheus_config.json"), "w").write(cfg)
    log("config", unit=uid, rev=rev, limits=cal, loaded_after_s=C.apply_prom_config(cfg, rev))
    precheck(uid, [promcfg.MAIN_JOB] + sorted(cal), alerts=False)
    pods = C.catalogue_pods()
    names = [p[0] for p in pods]
    if names != su["names"]:
        raise RuntimeError("replica set changed after setup")
    tg = [(pods[r][0], pods[r][1]) for r in ranks]
    meta = {"unit": uid, "kind": "cal", "variant": variant, "ranks": ranks, "targets": [n for n, _ in tg],
            "pods_sorted": names, "nodes": {p[0]: p[2] for p in pods}, "H": H, "h_by_pod": su["h_by_pod"],
            "limits": cal, "grid": GRID, "timeline_s": CAL_T, "smoke": SMOKE, "attempt": attempt,
            "combos_at_setup": su["combos"], "prometheus_start": runtime_start(),
            "frontend_restarts_t0": frontend_restarts()}
    want = set()
    mon = Monitor(uid, pods, tg, lambda: want)
    t0 = now()
    meta["t0"] = t0
    json.dump(meta, open(os.path.join(RES, uid, "meta.json"), "w"), indent=1)
    log("t0", unit=uid, variant=variant, targets=meta["targets"])
    mon.start()
    try:
        sleep_until(t0 + CAL_T["fault_on"])
        want |= {"lat"}
        act("fault_on", tg, lambda n, ip: C.add_toxic(ip, "lat", "latency", LAT), want, uid, t0 + CAL_T["fault_on"])
        esc_loop(uid, variant, tg, want, t0 + CAL_T["esc_on"], t0 + CAL_T["esc_off"])
        want.clear()
        act("esc_off", tg, lambda n, ip: C.del_toxic(ip, "err"), {"lat"}, uid, t0 + CAL_T["esc_off"])
        act("fault_off", tg, lambda n, ip: C.del_toxic(ip, "lat"), set(), uid, t0 + CAL_T["esc_off"])
        sleep_until(t0 + CAL_T["end"])
    finally:
        mon.halt.set()
        clean_all(uid + ":end")
    end = now() - 5
    collect(uid, t0 - 60, end, meta["prometheus_start"])
    return {"t0": t0, "end": end, "H": H, "limits": cal}


def esc_loop(uid, variant, tg, want, t_on, t_off):
    """Escalation from t_on to t_off: the DB-timeout toxic is present PULSE[variant] s of every 60 s (S3: always)."""
    name, ttype, attrs = esc_toxic(variant)
    plen = PULSE[variant]
    sleep_until(t_on)
    if plen is None:
        want |= {name}
        act("esc_on", tg, lambda n, ip: C.add_toxic(ip, name, ttype, attrs), want, uid, t_on, variant=variant)
        snap_t = t_on + (240 if not SMOKE else 100)
        sleep_until(min(snap_t, t_off))
        snapshot_targets(uid, "esc+240")
        sleep_until(t_off)
        return
    k = 0
    snapped = False
    while now() < t_off - 1:
        on_t = t_on + 60 * k
        if on_t >= t_off:
            break
        sleep_until(on_t)
        want |= {name}
        act("esc_on" if k == 0 else "esc_pulse_on", tg, lambda n, ip: C.add_toxic(ip, name, ttype, attrs), want, uid,
            on_t, variant=variant, pulse=k)
        sleep_until(min(on_t + plen, t_off))
        want.discard(name)
        act("esc_pulse_off", tg, lambda n, ip: C.del_toxic(ip, name), want, uid, on_t + plen, pulse=k)
        if not snapped and now() >= t_on + (240 if not SMOKE else 100):
            snapshot_targets(uid, "esc+240")
            snapped = True
        k += 1
    if not snapped:
        snapshot_targets(uid, "esc+240")
    sleep_until(t_off)


# ------------------------------------------------------------------------------------------------ trials
def benign_trigger(tg):
    """C-cc: a few direct requests from this (unmeshed) driver pod to the targets' application port. Creates one new
    destination label combination (source_workload="unknown") per target, with no user-visible effect."""
    out = {}
    for n, ip in tg:
        codes = []
        for _ in range(3):
            try:
                st, b = C._http(f"http://{ip}:80/catalogue", timeout=5)
                codes.append(st)
            except urllib.error.HTTPError as e:
                codes.append(e.code)
            except Exception as e:
                codes.append(repr(e)[:60])
        out[n] = codes
    return out


def run_trial(tr, attempt, sel):
    uid, cond, ranks = tr["id"], tr["cond"], tr["ranks"]
    variant = sel["variant"]
    os.makedirs(os.path.join(RES, uid), exist_ok=True)
    su = unit_setup(uid, attempt)
    log("setup", unit=uid, **{k: v for k, v in su.items() if k != "pods"})
    if not su["ok"]:
        raise RuntimeError("setup not clean: " + json.dumps(su["combos"])[:400])
    H = su["H"]
    L = 0 if cond == "B" else int(math.ceil(H * sel["factor"] - 1e-9))
    rev = f"{uid}-a{attempt}-trial"
    cfg = promcfg.render(main_limit=L, rev=rev)
    open(os.path.join(RES, uid, "prometheus_config.json"), "w").write(cfg)
    log("config", unit=uid, rev=rev, main_limit=L, loaded_after_s=C.apply_prom_config(cfg, rev))
    precheck(uid, [promcfg.MAIN_JOB], 90)
    pods = C.catalogue_pods()
    names = [p[0] for p in pods]
    if names != su["names"]:
        raise RuntimeError("replica set changed after setup")
    tg = [(pods[r][0], pods[r][1]) for r in ranks]
    T = TRIAL_T
    pl = {"fault_on": None if cond == "C" else T["fault_on"], "block": T["esc_on"], "unblock": T["esc_off"],
          "fault_off": None if cond == "C" else T["fault_off"], "end": T["end"]}
    meta = {"unit": uid, "kind": "trial", "cond": cond, "app": "sock-shop", "ranks": ranks, "targets": [n for n, _ in tg],
            "pair": ranks, "pods_sorted": names, "nodes": {p[0]: p[2] for p in pods}, "H": H, "h_by_pod": su["h_by_pod"],
            "main_limit": L, "factor": None if cond == "B" else sel["factor"], "variant": variant,
            "selection_sha256": sel.get("_sha256"), "planned_s": pl, "smoke": SMOKE, "attempt": attempt,
            "combos_at_setup": su["combos"], "prometheus_start": runtime_start(),
            "frontend_restarts_t0": frontend_restarts()}
    want = set()
    mon = Monitor(uid, pods, tg, lambda: want)
    t0 = now()
    meta["t0"] = t0
    json.dump(meta, open(os.path.join(RES, uid, "meta.json"), "w"), indent=1)
    log("t0", unit=uid, cond=cond, targets=meta["targets"], main_limit=L)
    mon.start()
    try:
        if cond != "C":
            sleep_until(t0 + T["fault_on"])
            want |= {"lat"}
            act("fault_on", tg, lambda n, ip: C.add_toxic(ip, "lat", "latency", LAT), want, uid, t0 + T["fault_on"])
        if cond in ("A", "B", "D"):
            if cond == "D":
                sleep_until(t0 + T["esc_on"])
                log("withdraw", unit=uid, result={n: C.set_ready(ip, False)[0] for n, ip in tg})
            esc_loop(uid, variant, tg, want, t0 + T["esc_on"], t0 + T["esc_off"])
            want.discard("err")
            act("esc_off", tg, lambda n, ip: C.del_toxic(ip, "err"), want, uid, t0 + T["esc_off"])
            sleep_until(t0 + T["fault_off"])
            want.clear()
            act("fault_off", tg, lambda n, ip: C.del_toxic(ip, "lat"), want, uid, t0 + T["fault_off"])
            if cond == "D":
                log("unwithdraw", unit=uid, result={n: C.set_ready(ip, True)[0] for n, ip in tg})
        else:   # C: benign growth on two healthy replicas, no fault
            sleep_until(t0 + T["esc_on"])
            r = benign_trigger(tg)
            log("esc_on", unit=uid, targets=[n for n, _ in tg], readback_ok=True, benign_requests=r,
                late_s=round(now() - t0 - T["esc_on"], 1))
            sleep_until(t0 + T["esc_on"] + 240)
            snapshot_targets(uid, "esc+240")
            sleep_until(t0 + T["esc_off"])
            log("esc_off", unit=uid, targets=[n for n, _ in tg], readback_ok=True, note="no action (series persist)")
        sleep_until(t0 + T["end"])
        # restoration (operator lifts the limit), then settle and tail as RQ4 v1.1 s.5
        rev2 = f"{uid}-a{attempt}-restore"
        cfg2 = promcfg.render(main_limit=0, rev=rev2)
        log("restore_issued", unit=uid, rev=rev2)
        loaded = C.apply_prom_config(cfg2, rev2)
        log("restore", unit=uid, rev=rev2, loaded_after_s=loaded, readback_ok=True)
        t1 = now()
        act_ = active_alerts()
        while act_ and now() - t1 < SETTLE_MAX:
            sleep_until(now() + 15)
            act_ = active_alerts()
        log("settled", unit=uid, waited_s=round(now() - t1), still_active=act_)
        sleep_until(now() + TAIL)
    finally:
        mon.halt.set()
        clean_all(uid + ":end")
    end = now() - 5
    collect(uid, t0 - 60, end, meta["prometheus_start"])
    return {"t0": t0, "end": end, "H": H, "main_limit": L}


# ------------------------------------------------------------------------------------------------ main
def main():
    global RES, LOGF, PROG
    mode, plan_f, RES = sys.argv[1], sys.argv[2], sys.argv[3]
    os.makedirs(RES, exist_ok=True)
    LOGF = open(os.path.join(RES, "events.jsonl"), "a")
    signal.signal(signal.SIGTERM, lambda *a: STOP.set())
    plan = json.load(open(plan_f))
    sel = None
    if mode == "trials":
        sel = json.load(open(sys.argv[4]))
        sel["_sha256"] = __import__("hashlib").sha256(open(sys.argv[4], "rb").read()).hexdigest()
        if sel.get("qualified") is not True:
            log("not_qualified", note="selection says no qualifying level; trials are not run")
            return
    pf = os.path.join(RES, "progress.json")
    PROG = json.load(open(pf)) if os.path.exists(pf) else {}
    PROG.setdefault("_run", []).append({"start": C.utc(), "mode": mode, "smoke": SMOKE, "plan_sha256":
                                        __import__("hashlib").sha256(open(plan_f, "rb").read()).hexdigest()})
    save_prog()
    units = plan["episodes"] if mode == "cal" else plan["trials"]
    log("run_start", mode=mode, n_units=len(units), smoke=SMOKE, prom_start=runtime_start())
    clean_all("run_start")
    for u in units:
        uid = u["id"]
        if PROG.get(uid, {}).get("status") == "done":
            continue
        for attempt in range(1, 4):
            if STOP.is_set():
                break
            PROG[uid] = {"status": "running", "attempt": attempt, "start": C.utc()}
            save_prog()
            try:
                r = run_cal_episode(u, attempt) if mode == "cal" else run_trial(u, attempt, sel)
                PROG[uid] = {"status": "done", "attempt": attempt, "end": C.utc(), **r}
                save_prog()
                break
            except KeyboardInterrupt:
                clean_all(uid + ":interrupted")
                PROG[uid] = {"status": "interrupted", "attempt": attempt}
                save_prog()
                return
            except Exception as e:
                log("unit_error", unit=uid, attempt=attempt, err=repr(e)[:500], tb=traceback.format_exc()[-1500:])
                clean_all(uid + ":error")
                PROG[uid] = {"status": "error", "attempt": attempt, "err": repr(e)[:300]}
                save_prog()
                time.sleep(30)
    clean_all("run_end")
    try:
        rev = f"end-{int(now())}"
        C.apply_prom_config(promcfg.render(main_limit=0, rev=rev), rev)
    except Exception as e:
        log("final_config_error", err=repr(e)[:200])
    PROG["_run"][-1]["end"] = C.utc()
    save_prog()
    log("run_end", progress={k: v.get("status") for k, v in PROG.items() if not k.startswith("_")})


if __name__ == "__main__":
    main()
