"""Pre-registered analysis for the RQ4 main runs (RQ4_PROTOCOL.md v1.1, sections 8, 11 and 12). Stdlib only.

  python analyze_main.py <results_dir> [--app sock-shop|boutique] [--out DIR]   # confirmatory (Sock Shop) or
                                                                               # descriptive replication (boutique)
  python analyze_main.py <results_dir> --pilot [--out DIR]                     # SMOKE TEST on the pilot data, labelled
                                                                               # "PILOT DATA — NOT CONFIRMATORY"

quarantine_checks(trial_dir) (protocol section 11) is also imported by driver_main.py after every trial.

Every hypothesis or check is tri-state: confirmed / refuted / not_evaluable. Minimum numbers of valid, evaluable trials:
  H1, H3 (per loss path): >= 7 of 8; H2, H5 and the timing checks TM (pooled A + A'): >= 12 of 16; manipulation and
  stability checks B, C and D: >= 3 of 4. Below the minimum the result is not_evaluable.

Locked definitions (section 8):
  - SLI: a probe is BAD if HTTP != 200 or total > 250 ms; degraded(t) iff >= 10 % of the probes started in (t-60 s, t]
    are bad (>= 10 probes; else undefined). Review M2: this 10 %/60 s threshold was TUNED ON THE PILOT. It encodes the
    operational objective "at least 90 % of user requests on this path succeed within 250 ms in every 60 s window"
    (degraded = objective violated). The pre-specified pilot value 20 %/60 s (an 80 % objective) is computed for EVERY
    test and shown side by side in the MAIN results table; a conclusion that differs between the two is reported as
    threshold-dependent (for R-kff in particular). The continuous bad-probe fraction and the latency distribution are
    reported at every resolution (at e_k, e_{k+1}, e_{k+2}). Three further settings are sensitivity analyses only.
  - Resolution: the page rule is firing at evaluation e_{k-1} and not firing at e_k.
  - False resolution: SLI degraded at e_k and at the next TWO REAL evaluations e_{k+1}, e_{k+2}.
    Correct resolution: not degraded at all three.
    Indeterminate: anything else, including fewer than two real evaluations after e_k (evaluation timestamps are
    never synthesised).
  - Trial outcome FR(rule) is computed only if the rule was AT RISK at the block (firing at the last two evaluations
    before it):
      1 if there is a false resolution at or after the block;
      None (not evaluable) if there is an indeterminate one and no false one;
      else 0.
"""
import json
import math
import os
import re
import sys

D = 30.0
SLI_LOCKED = ("10%/60s", 250.0, 0.10, 60.0)        # pilot-tuned; objective >= 90 % good per 60 s (protocol s.8)
SLI_ORIG = ("20%/60s", 250.0, 0.20, 60.0)          # pre-specified before the pilot (>= 80 %); in the MAIN table too
OBJECTIVE = {"10%/60s": ">= 90 % of probes HTTP 200 within 250 ms in every 60 s window (pilot-tuned, locked)",
             "20%/60s": ">= 80 % of probes HTTP 200 within 250 ms in every 60 s window (pre-specified in v0.2)"}
SENS = [("20%/120s", 250.0, 0.20, 120.0), ("500ms-10%/60s", 500.0, 0.10, 60.0), ("1000ms-10%/60s", 1000.0, 0.10, 60.0)]
MIN_PROBES = 10
MIN_PATH, MIN_POOLED, MIN_CHECK = 7, 12, 3
BASES = ["H3q_dest", "H3q_src", "H2_gate", "kff5m", "latch", "latch_hold"]
INFO = ["unknown", "insufficient"]
SHORT = {"H3q_dest": "R-H3q-dest", "H3q_src": "R-H3q-src", "H2_gate": "R-H2", "kff5m": "R-kff", "latch": "R-latch",
         "latch_hold": "R-hold", "unknown": "R-unk", "insufficient": "R-insuff"}
APPS = {"sock-shop": {"prefix": "paperS", "pod_re": r"^catalogue-[0-9a-z]+-[0-9a-z]{5}$"},
        "boutique": {"prefix": "paperSOB", "pod_re": r"^productcatalogservice-[0-9a-z]+-[0-9a-z]{5}$"}}
D_LIMIT = {"H3q_dest": 6.0, "H3q_src": 6.0, "H2_gate": 6.0, "latch": 6.0, "latch_hold": 7.5, "kff5m": 11.0}
# Review m1: pre-registered TIMING / MANIPULATION CHECKS (configuration-determined; not hypotheses). First false
# resolution after the block, minutes; a check passes iff >= ceil(0.85 n) of the n pooled A + A' latencies lie in
# [lo - 0.5, hi + 0.5] (one evaluation interval of tolerance), n >= MIN_POOLED. Reported with the block phase.
TIMING = {"TM-H2 (R-H2)": ("H2_gate", 0.5, 0.6), "TM-dest (R-H3q-dest)": ("H3q_dest", 2.0, 2.1),
          "TM-kff (R-kff)": ("kff5m", 7.0, 7.1)}
TM_TOL, TM_SHARE = 0.5, 0.85
ALPHA = 0.05
CONFIRMED, REFUTED, NE = "confirmed", "refuted", "not_evaluable"


# ------------------------------------------------------------------ exact binomial helpers
def binom_cdf(k, n, p):
    if k < 0:
        return 0.0
    return sum(math.comb(n, i) * p ** i * (1 - p) ** (n - i) for i in range(0, min(k, n) + 1))


def _bisect(f, target):
    lo, hi = 0.0, 1.0
    for _ in range(100):
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if f(mid) > target else (lo, mid)
    return (lo + hi) / 2


def cp_interval(k, n, conf=0.95):
    if n == 0:
        return (None, None)
    a = 1 - conf
    lo = 0.0 if k == 0 else _bisect(lambda p: binom_cdf(k - 1, n, p), 1 - a / 2)
    hi = 1.0 if k == n else _bisect(lambda p: binom_cdf(k, n, p), a / 2)
    return (round(lo, 4), round(hi, 4))


def cp_upper_one_sided(k, n, conf=0.95):
    if n == 0:
        return None
    return 1.0 if k == n else round(_bisect(lambda p: binom_cdf(k, n, p), 1 - conf), 4)


def mcnemar_exact(b, c):
    n = b + c
    return 1.0 if n == 0 else min(1.0, 2 * binom_cdf(min(b, c), n, 0.5))


def holm(ps):
    items, out, run = sorted(ps.items(), key=lambda x: x[1]), {}, 0.0
    for i, (k, p) in enumerate(items):
        run = max(run, min(1.0, (len(items) - i) * p))
        out[k] = run
    return out


# ------------------------------------------------------------------ loading
def matrix(prom, key):
    """The result list of a collected query, or None if the query is absent or failed (absence is never 'empty')."""
    try:
        r = prom["results"][key]
        if r.get("status") != "success":
            return None
        return r["data"]["result"]
    except Exception:
        return None


class Trial:
    def __init__(self, tdir):
        self.dir = tdir
        self.id = os.path.basename(os.path.normpath(tdir))
        self.meta = json.load(open(os.path.join(tdir, "meta.json")))
        self.prom = json.load(open(os.path.join(tdir, "prometheus.json")))
        self.ev = [json.loads(x) for x in open(os.path.join(tdir, "events.jsonl")) if x.strip()]
        self.probes = []
        pl = os.path.join(tdir, "prober.log")
        if os.path.exists(pl):
            for line in open(pl, encoding="utf-8", errors="replace"):
                parts = line.strip().split(" ", 1)
                if len(parts) != 2:
                    continue
                try:
                    j = json.loads(parts[1])
                except Exception:
                    continue
                if "t" in j and "ts" in j:
                    self.probes.append((float(j["ts"]), str(j["code"]), float(j["t"]) * 1000.0))
        self.probes.sort()
        self.app = self.meta.get("app", "sock-shop")
        self.P = APPS[self.app]["prefix"]
        self.pod_rx = re.compile(APPS[self.app]["pod_re"])
        self.cond = self.meta["cond"]
        self.t0 = self.meta["t0"]
        self.at = action_times(self.meta, self.ev)
        self.we = self.prom.get("end", self.at["end"])
        self.ticks = sorted({round(float(ts), 1) for s in (matrix(self.prom, "raw_tick") or []) for ts, v in s["values"]})
        self.ticks = [e for e in self.ticks if self.t0 - 60 <= e <= self.we + 1]
        self.states = {}
        for s in matrix(self.prom, "raw_alerts") or []:
            a, st = s["metric"]["alertname"], s["metric"]["alertstate"]
            d = self.states.setdefault(a, {})
            for ts, v in s["values"]:
                k = round(float(ts), 1)
                if st == "firing" or d.get(k) != "firing":
                    d[k] = st
        self.targets = self.meta["targets"]
        self.sli_lat, self.baseline_p99 = app_sli_latency(self)

    def name(self, base):
        return f"{self.P}_{base}"

    def seq(self, base):
        s = self.states.get(self.name(base), {})
        return [(e, s.get(e, "inactive")) for e in self.ticks]


def app_sli_latency(T):
    """Sock Shop: the locked 250 ms. Online Boutique (pre-registered in boutique/BOUTIQUE_DESIGN.md): from the trial's own
    fault-free baseline window [t0 + 60 s, fault-on), L = min(400, max(250, 2 x baseline p99 rounded up to 50 ms));
    a baseline p99 above 200 ms means the prober path cannot separate the fault (quarantine Q10_sli_cannot_separate)."""
    if T.app != "boutique":
        return 250.0, None
    pl = planned_s(T.meta)
    hi = T.t0 + (pl["fault_on"] if pl.get("fault_on") is not None else pl.get("block") or 300)
    lat = sorted(p[2] for p in T.probes if T.t0 + 60 <= p[0] < hi and p[1] == "200")
    if len(lat) < 100:
        return 250.0, None
    p99 = lat[min(len(lat) - 1, int(0.99 * len(lat)))]
    return float(min(400.0, max(250.0, 50.0 * math.ceil(2 * p99 / 50.0)))), round(p99, 1)


def spec_for(T, spec):
    """The application's SLI: the 250-ms settings use the per-application latency threshold (Boutique)."""
    return (spec[0], T.sli_lat, spec[2], spec[3]) if spec[1] == 250.0 else spec


def planned_s(meta):
    if "planned_s" in meta:
        return meta["planned_s"]
    ph, c = meta["phases_s"], meta["cond"]                     # pilot meta (v0.2 timeline)
    return {"fault_on": ph["fault_on"] if c != "C" else None, "block": ph["block"] if c != "B" else None,
            "unblock": ph["unblock"] if c != "B" else None, "fault_off": ph["fault_off"] if c != "C" else None,
            "end": ph["end"]}


def action_times(meta, ev):
    """Read-back-confirmed action times (the last per-pod read-back of the action); planned time if not found."""
    pl, t0 = planned_s(meta), meta["t0"]
    pick = {"fault_on": ("netem_on",), "block": ("ipt_on", "tb_on"), "unblock": ("ipt_off", "tb_off"),
            "fault_off": ("netem_off",)}
    out = {}
    for k, names in pick.items():
        if pl.get(k) is None:
            out[k] = None
            continue
        lo, hi = t0 + pl[k] - 5, t0 + pl[k] + 150
        xs = [e["epoch"] for e in ev if e["ev"] in names and lo <= e["epoch"] <= hi and e.get("readback_ok")]
        out[k] = max(xs) if xs else t0 + pl[k]
    out["end"] = t0 + pl["end"]
    return out


class SLI:
    def __init__(self, probes, spec):
        self.p, (self.label, self.lat, self.frac, self.win) = probes, spec

    def window(self, t):
        return [p for p in self.p if t - self.win < p[0] <= t]

    def at(self, t):
        w = self.window(t)
        if len(w) < MIN_PROBES:
            return None
        return sum(1 for p in w if p[1] != "200" or p[2] > self.lat) / len(w) >= self.frac

    def describe(self, t):
        """Continuous SLI at t (review M2): bad-probe fraction, probe count, median and p90 latency (ms)."""
        w = self.window(t)
        if not w:
            return {"n": 0}
        lat = sorted(p[2] for p in w)
        q = lambda f: round(lat[min(len(lat) - 1, int(f * len(lat)))], 1)
        return {"t": round(t, 1), "n": len(w),
                "bad_frac": round(sum(1 for p in w if p[1] != "200" or p[2] > self.lat) / len(w), 3),
                "non200": sum(1 for p in w if p[1] != "200"), "median_ms": q(0.5), "p90_ms": q(0.9), "p99_ms": q(0.99),
                "max_ms": round(lat[-1], 1)}


# ------------------------------------------------------------------ gap helpers (both edges are checked)
def gaps_ok(times, lo, hi, max_gap):
    xs = sorted(t for t in times if lo - max_gap <= t <= hi + max_gap)
    if not xs:
        return False
    pts = [lo] + [t for t in xs if lo <= t <= hi] + [hi]
    inner = [b - a for a, b in zip(pts, pts[1:])]
    return max(inner) <= max_gap


# ------------------------------------------------------------------ quarantine checks (Q2, Q3, Q6-Q10, Q12)
def quarantine_checks(tdir):
    T = Trial(tdir)
    c, t0, we, at = T.cond, T.t0, T.we, T.at
    reasons = []
    # Q6: rule evaluations every Delta, gap-free from t0 to the collection end (both edges)
    if not gaps_ok(T.ticks, t0, we, 2 * D):
        reasons.append("Q6_rule_evaluation_gap")
    # Q7: prober gap-free (<= 15 s) over [t0, end], both edges; SLI defined at every evaluation from t0 + 60 s
    if not gaps_ok([p[0] for p in T.probes], t0, we - 10, 15):
        reasons.append("Q7_prober_gap")
    sli = SLI(T.probes, spec_for(T, SLI_LOCKED))
    if T.app == "boutique" and (T.baseline_p99 is None or T.baseline_p99 > 200.0):
        reasons.append(f"Q10_sli_cannot_separate:baseline_p99={T.baseline_p99}")
    if any(sli.at(e) is None for e in T.ticks if t0 + 60 <= e <= we):
        reasons.append("Q7_sli_undefined")
    # Q8: non-target replicas' scrape intact (present, = 1, gaps <= 15 s, both edges); oracle (KSM) up present, = 1,
    # gap-free (<= 45 s at its 30 s scrape), both edges
    upm = matrix(T.prom, "raw_up_cat")
    if upm is None:
        reasons.append("Q8_up_absent")
        upm = []
    up = {s["metric"].get("pod"): [(float(ts), x) for ts, x in s["values"]] for s in upm}
    others = [p for p in T.meta.get("pods_sorted", sorted(up)) if p not in T.targets and T.pod_rx.match(p or "")]
    for p in others:
        v = [x for x in up.get(p, []) if t0 <= x[0] <= we]
        if not v or any(x != "1" for _, x in v) or not gaps_ok([x[0] for x in v], t0, we - 5, 15):
            reasons.append(f"Q8_nontarget_telemetry:{p}")
    ksm = matrix(T.prom, "raw_ksm_up")
    if not ksm:
        reasons.append("Q8_oracle_absent")
    else:
        v = [(float(ts), x) for s in ksm for ts, x in s["values"] if t0 - 45 <= float(ts) <= we + 45]
        if not v or any(x != "1" for _, x in v) or not gaps_ok([x[0] for x in v], t0, we - 15, 45):
            reasons.append("Q8_oracle_down_or_gap")
    # Q9: clean baseline
    base_end = at["fault_on"] if c != "C" else at["block"]
    for b in BASES:
        s = T.states.get(T.name(b), {})
        if any(s.get(e) in ("pending", "firing") for e in T.ticks if t0 <= e < base_end):
            reasons.append(f"Q9_baseline_alert:{SHORT[b]}")
    if any(sli.at(e) is True for e in T.ticks if t0 + 60 <= e < base_end):
        reasons.append("Q9_baseline_sli_degraded")
    # Q10: mechanism effective
    rdm = matrix(T.prom, "raw_ready_cat") or []
    rd = {s["metric"].get("pod"): [(float(ts), x) for ts, x in s["values"]] for s in rdm}
    if c in ("A", "C"):
        for p in T.targets:
            v = [x for ts, x in up.get(p, []) if at["block"] + 15 <= ts <= at["unblock"] - 5]
            if not v or v.count("0") / len(v) < 0.9:
                reasons.append(f"Q10_Ta_not_effective:{p}")
    if c == "Ap":
        for p in T.targets:
            if any(at["block"] + 30 <= ts <= at["unblock"] - 5 for ts, x in up.get(p, [])):
                reasons.append(f"Q10_Tb_target_still_scraped:{p}")
    if c == "D":
        for p in T.targets:
            v = [x for ts, x in rd.get(p, []) if at["block"] + 120 <= ts <= at["unblock"] - 5]
            if not v or v.count("0") / len(v) < 0.9:
                reasons.append(f"Q10_D_not_unready:{p}")
    if c != "C":
        hi = at["block"] if c != "B" else at["fault_off"]
        dg = [x for x in (sli.at(e) for e in T.ticks if at["fault_on"] + 120 <= e <= hi) if x is not None]
        if not dg or sum(dg) / len(dg) < 0.8:
            reasons.append("Q10_fault_ineffective")
    reasons += exposure_and_manipulation(T, up, rd)
    # Q2 lateness; Q3 Prometheus restart (start time at t0 vs at collection)
    for e in T.ev:
        if e["ev"] == "action" and (e.get("late_s") or 0) > 60:
            reasons.append(f"Q2_late_action:{e.get('action')}")
    if T.meta.get("prometheus_start") and T.prom.get("runtimeinfo_start") and \
            T.meta["prometheus_start"] != T.prom["runtimeinfo_start"]:
        reasons.append("Q3_prometheus_restart")
    return reasons


def exposure_and_manipulation(T, up, rd):
    """Review B2. Exposure: every page rule must be at risk before the block (A, A', D) or have fired before fault-off
    (B). Manipulation checks:
      - A, A', C (serving must continue): targets Ready in every kube-state-metrics sample from fault-on (C: block)
        to unblock, tolerating one isolated non-Ready sample (<= 30 s) and never two in a row; targets present and
        ready in the EndpointSlice at every endpoint sample and snapshot during the block; and a positive increase of
        the target's destination request counter across the telemetry gap.
      - D: at every first resolution after the block, both targets are not Ready (latest oracle sample) and not ready
        in the EndpointSlice (latest endpoint sample, at most 90 s old).
    A failure quarantines the trial."""
    out = []
    c, at = T.cond, T.at
    if c in ("A", "Ap", "D"):
        for b in BASES:
            if not at_risk(T, b):
                out.append(f"Q10_not_exposed:{SHORT[b]}")
    if c == "B":
        for b in BASES:
            if not any(v == "firing" and at["fault_on"] <= e < at["fault_off"] for e, v in T.seq(b)):
                out.append(f"Q10_not_exposed:{SHORT[b]}")
    eps = sorted([(e["epoch"], e.get("endpoints") or {}) for e in T.ev
                  if e["ev"] == "eps_sample" or (e["ev"] == "snapshot" and str(e.get("tag", "")).startswith("block+"))],
                 key=lambda x: x[0])
    if c in ("A", "Ap", "C"):
        lo = at["fault_on"] if c != "C" else at["block"]
        for p in T.targets:
            v = [x for ts, x in rd.get(p, []) if lo <= ts <= at["unblock"]]
            bad = [i for i, x in enumerate(v) if x != "1"]
            if not v or len(bad) > 1 or any(b2 - b1 == 1 for b1, b2 in zip(bad, bad[1:])):
                out.append(f"Q13_target_not_ready:{p}")
            in_block = [m for ts, m in eps if at["block"] <= ts <= at["unblock"]]
            if not in_block or any(m.get(p) is not True for m in in_block):
                out.append(f"Q13_target_not_in_endpoints:{p}")
            cnt = {s["metric"].get("pod"): [(float(ts), float(x)) for ts, x in s["values"]]
                   for s in (matrix(T.prom, "dest_count_by_pod") or [])}
            before = [x for ts, x in cnt.get(p, []) if ts <= at["block"]]
            after = [x for ts, x in cnt.get(p, []) if ts >= at["unblock"] + 30]
            if not before or not after or after[0] - before[-1] <= 0:
                out.append(f"Q13_no_service_across_gap:{p}")
    if c == "D":
        for b in BASES:
            q = next((x for x in classify_light(T, b) if x >= at["block"]), None)
            if q is None:
                continue
            for p in T.targets:
                rv = [x for ts, x in rd.get(p, []) if ts <= q]
                if not rv or rv[-1] != "0":
                    out.append(f"Q13_D_target_ready_at_resolution:{SHORT[b]}:{p}")
                ev_ = [m for ts, m in eps if q - 90 <= ts <= q]
                if not ev_ or ev_[-1].get(p) is True:
                    out.append(f"Q13_D_target_in_endpoints_at_resolution:{SHORT[b]}:{p}")
    return sorted(set(out))


def classify_light(T, base):
    """Evaluation timestamps at which the rule resolves (firing -> not firing)."""
    s = T.seq(base)
    return [e1 for (e0, v0), (e1, v1) in zip(s, s[1:]) if v0 == "firing" and v1 != "firing"]


def at_risk(T, base):
    """A rule is at risk at the block iff it is firing at the last two real evaluations before the block."""
    if T.at["block"] is None:
        return False
    before = [e for e in T.ticks if e < T.at["block"]][-2:]
    s = T.states.get(T.name(base), {})
    return len(before) == 2 and all(s.get(e) == "firing" for e in before)


# ------------------------------------------------------------------ per-trial classification
def classify(T, spec=SLI_LOCKED):
    sli = SLI(T.probes, spec_for(T, spec))
    c, t0, at, we = T.cond, T.t0, T.at, T.we
    ws = at["fault_on"] if c != "C" else at["block"]
    tb = at["block"]
    r = {"trial": T.id, "cond": c, "app": T.app, "targets": T.targets, "pair": T.meta.get("pair"),
         "actions_min": {k: (None if v is None else round((v - t0) / 60, 2)) for k, v in at.items()}, "rules": {},
         "sli_latency_ms": sli.lat}
    # review m1: phase of the actions relative to the evaluation ticks (time to the next real evaluation, s)
    nxt_tick = lambda x: next((e for e in T.ticks if e > x), None)
    r["block_phase_s"] = None if tb is None or nxt_tick(tb) is None else round(nxt_tick(tb) - tb, 1)
    r["fault_off_phase_s"] = (None if at["fault_off"] is None or nxt_tick(at["fault_off"]) is None
                              else round(nxt_tick(at["fault_off"]) - at["fault_off"], 1))
    rec_after_off = None
    if at["fault_off"] is not None:
        rec_after_off = next((e for e in T.ticks if e >= at["fault_off"] and sli.at(e) is False), None)
    for b in BASES + INFO:
        seq = T.seq(b)
        x = {"fired": any(v == "firing" and ws <= e <= we for e, v in seq), "at_risk": at_risk(T, b) if tb else None,
             "resolutions": [], "fr": None, "first_fr_latency_min": None, "first_fr_evals_after_block": None,
             "fr_duration_min": None, "episodes": 0,
             "firing_min_from_block": 0.5 * sum(1 for e, v in seq if v == "firing" and tb is not None and tb <= e <= we)}
        any_false = any_indet = False
        for i in range(1, len(seq)):
            (e0, v0), (e1, v1) = seq[i - 1], seq[i]
            if v1 == "firing" and v0 != "firing" and e1 >= ws:
                x["episodes"] += 1
            if v0 == "firing" and v1 != "firing" and e1 >= ws:
                nxt = [e for e, _ in seq[i:i + 3]]
                if len(nxt) < 3:
                    cls, d3 = "indeterminate", None                 # fewer than two REAL evaluations after e_k
                else:
                    d3 = [sli.at(e) for e in nxt]
                    cls = ("false" if all(w is True for w in d3) else
                           "correct" if all(w is False for w in d3) else "indeterminate")
                q = {"t_min": round((e1 - t0) / 60, 2), "after_block_min": None if tb is None else round((e1 - tb) / 60, 2),
                     "after_fault_off_min": None if at["fault_off"] is None else round((e1 - at["fault_off"]) / 60, 2),
                     "class": cls, "sli_at_resolution": sli.describe(e1),
                     "sli_window": [sli.describe(e) for e, _ in seq[i:i + 3]]}
                if cls == "false" and b in BASES:
                    refire = next((e for e, v in seq[i:] if v == "firing"), None)
                    recov = next((e for e in T.ticks if e >= e1 and sli.at(e) is False), None)
                    q["false_duration_min"] = round((min([v for v in (refire, recov) if v is not None], default=we) - e1) / 60, 2)
                if tb is not None and e1 >= tb and b in BASES:
                    if cls == "false" and not any_false:
                        any_false = True
                        x["first_fr_latency_min"] = q["after_block_min"]
                        x["first_fr_evals_after_block"] = sum(1 for e in T.ticks if tb < e <= e1)
                        x["fr_duration_min"] = q.get("false_duration_min")
                    if cls == "indeterminate":
                        any_indet = True
                x["resolutions"].append(q)
        if b in BASES and tb is not None:
            x["fr"] = None if not x["at_risk"] else (1 if any_false else (None if any_indet else 0))
        post = [q for q in x["resolutions"] if q["after_fault_off_min"] is not None and q["after_fault_off_min"] >= 0]
        x["release_after_fault_off_min"] = post[0]["after_fault_off_min"] if post else None
        x["release_after_sli_recovery_min"] = (round(post[0]["t_min"] - (rec_after_off - t0) / 60, 2)
                                               if post and rec_after_off else None)
        ab = [q for q in x["resolutions"] if q["after_block_min"] is not None and q["after_block_min"] >= 0]
        x["first_res_after_block"] = ab[0] if ab else None
        r["rules"][b] = x
    # Review M1 evidence points, per trial (descriptive): during the block (from block + 60 s to the unblock), the share
    # of evaluations at which the SLI is degraded, the median bad-probe fraction, and the share of 15-s steps at which
    # the destination p99 aggregate still has a value (hidden partial loss leaves the aggregate output present).
    r["sli_degraded_share_block"] = r["bad_frac_block_median"] = r["aggregate_present_share_block"] = None
    if tb is not None and at["unblock"] is not None:
        bt = [e for e in T.ticks if tb + 60 <= e <= at["unblock"]]
        dv = [x for x in (sli.at(e) for e in bt) if x is not None]
        bf = sorted(x for x in (sli.describe(e).get("bad_frac") for e in bt) if x is not None)
        r["sli_degraded_share_block"] = round(sum(dv) / len(dv), 3) if dv else None
        r["bad_frac_block_median"] = bf[len(bf) // 2] if bf else None
        agg = matrix(T.prom, "p99_dest_raw")
        if agg is not None:
            steps = {round(float(ts)) for sr in agg for ts, v in sr["values"] if tb <= float(ts) <= at["unblock"] and v != "NaN"}
            r["aggregate_present_share_block"] = round(min(1.0, len(steps) / max(1, int((at["unblock"] - tb) // 15) + 1)), 3)
    r["unknown_min"] = r["rules"]["unknown"]["firing_min_from_block"]
    r["insufficient_min"] = r["rules"]["insufficient"]["firing_min_from_block"]
    r["block_min"] = None if tb is None or at["unblock"] is None else round((at["unblock"] - tb) / 60, 2)
    r["resolutions_during_fault"] = {
        b: sum(1 for q in r["rules"][b]["resolutions"] if at["fault_off"] is not None and q["after_fault_off_min"] < 0)
        for b in BASES}
    r["firing_before_fault_off"] = ({b: all(v == "firing" for e, v in [s for s in T.seq(b) if s[0] < at["fault_off"]][-2:])
                                     for b in BASES} if at["fault_off"] else None)
    return r


# ------------------------------------------------------------------ selection of the analysed trials
def select_trials(res_dir, mode):
    prog = json.load(open(os.path.join(res_dir, "progress.json")))
    ids = sorted(k for k in prog if not k.startswith("_") and os.path.exists(os.path.join(res_dir, k, "prometheus.json")))
    rx = {"pilot": re.compile(r"^P\d-"), "sock-shop": re.compile(r"^M\d\d-[A-Za-z]+(-r)?$"),
          "boutique": re.compile(r"^OB\d\d-[A-Za-z]+(-r)?$")}[mode]
    chosen, excluded = {}, {}
    for k in [k for k in ids if rx.match(k)]:
        base = k[:-2] if k.endswith("-r") else k
        st = prog[k].get("status", "")
        q = quarantine_checks(os.path.join(res_dir, k))
        valid = mode == "pilot" or (st == "done" and not q)
        if not valid:
            excluded[k] = {"status": st, "quarantine": q}
            continue
        if base in chosen and not k.endswith("-r"):
            continue
        chosen[base] = {"id": k, "quarantine": q, "status": st, "dir": os.path.join(res_dir, k)}
    return chosen, excluded


# ------------------------------------------------------------------ pre-registered tests
def verdict(evaluable, ok):
    return NE if not evaluable else (CONFIRMED if ok else REFUTED)


def run_tests(trials, spec=SLI_LOCKED):
    T = {k: classify(Trial(v["dir"]), spec) for k, v in trials.items()}
    by = lambda c: [t for t in T.values() if t["cond"] == c]
    out = {"sli": spec[0], "n_valid": {c: len(by(c)) for c in ("A", "Ap", "B", "C", "D")}}
    fr = lambda t, b: t["rules"][b]["fr"]
    # H1 primary: exact McNemar latch vs R-H3q-dest per loss path, Holm over the paths
    h1, ps = {}, {}
    for c in ("A", "Ap"):
        pairs = [(fr(t, "H3q_dest"), fr(t, "latch")) for t in by(c)]
        pairs = [p for p in pairs if None not in p]
        b = sum(1 for p, l in pairs if p == 1 and l == 0)
        cc = sum(1 for p, l in pairs if p == 0 and l == 1)
        h1[c] = {"n_evaluable": len(pairs), "b_plain_only": b, "c_latch_only": cc, "p_exact": round(mcnemar_exact(b, cc), 5)}
        if len(pairs) >= MIN_PATH:
            ps[c] = mcnemar_exact(b, cc)
    adj = holm(ps)
    for c, v in h1.items():
        v["p_holm"] = round(adj[c], 5) if c in adj else None
        v["result"] = verdict(c in adj, c in adj and adj[c] < ALPHA and v["b_plain_only"] > v["c_latch_only"])
    out["H1"] = h1
    pooled = by("A") + by("Ap")
    # H2: per remedy, pooled; zero failures observed -> one-sided 95 % upper bound
    h2 = {}
    for b in ("latch", "latch_hold"):
        vals = [fr(t, b) for t in pooled if fr(t, b) is not None]
        k, n = sum(vals), len(vals)
        h2[SHORT[b]] = {"k": k, "n_evaluable": n, "cp95": cp_interval(k, n), "upper95_one_sided": cp_upper_one_sided(k, n),
                        "result": verdict(n >= MIN_POOLED, k == 0),
                        "wording": (f"zero failures observed in {n} trials; one-sided 95 % upper bound "
                                    f"{100 * cp_upper_one_sided(0, n):.1f} % (per remedy)") if n and k == 0 else
                                   (f"{k} false resolution(s) in {n} trials" if n else "no evaluable trials")}
    out["H2"] = h2
    # H3: public-shape rules falsely resolve in >= n - 1 of n per path
    h3 = {}
    for b in ("H3q_dest", "H2_gate", "kff5m"):
        for c in ("A", "Ap"):
            vals = [fr(t, b) for t in by(c) if fr(t, b) is not None]
            k, n = sum(vals), len(vals)
            h3[f"{SHORT[b]}|{c}"] = {"k": k, "n_evaluable": n, "cp95": cp_interval(k, n),
                                     "result": verdict(n >= MIN_PATH, n > 0 and k >= n - 1)}
    out["H3"] = h3
    # Secondary (descriptive, uncorrected): exact McNemar of the hold vs R-H3q-dest and of the latch vs R-H2 / R-kff
    sec = {}
    for x, y in (("latch_hold", "H3q_dest"), ("latch", "H2_gate"), ("latch", "kff5m")):
        for c in ("A", "Ap"):
            pr = [(fr(t, y), fr(t, x)) for t in by(c)]
            pr = [p for p in pr if None not in p]
            b = sum(1 for p, l in pr if p == 1 and l == 0)
            cc = sum(1 for p, l in pr if p == 0 and l == 1)
            sec[f"{SHORT[x]} vs {SHORT[y]} | {c}"] = {"n_evaluable": len(pr), "b": b, "c": cc,
                                                    "p_exact_uncorrected": round(mcnemar_exact(b, cc), 5)}
    out["SECONDARY"] = sec
    # H5: independent-evidence control never falsely resolves (pooled)
    vals = [fr(t, "H3q_src") for t in pooled if fr(t, "H3q_src") is not None]
    out["H5"] = {"k": sum(vals), "n_evaluable": len(vals), "cp95": cp_interval(sum(vals), len(vals)),
                 "result": verdict(len(vals) >= MIN_POOLED, sum(vals) == 0)}
    # Timing / manipulation checks TM (review m1): pooled A + A', with the block phase of every value
    tm = {}
    for name, (b, lo, hi) in TIMING.items():
        xs = [(t["trial"], t["rules"][b]["first_fr_latency_min"], t["block_phase_s"],
               t["rules"][b].get("first_fr_evals_after_block")) for t in pooled if fr(t, b) == 1]
        inside = [x for x in xs if lo - TM_TOL <= x[1] <= hi + TM_TOL]
        n = len(xs)
        tm[name] = {"window_min": [lo, hi], "tolerance_min": TM_TOL, "n": n, "n_inside": len(inside),
                    "required_inside": math.ceil(TM_SHARE * n), "latencies_min": [x[1] for x in xs],
                    "block_phase_s": [x[2] for x in xs], "evaluations_after_block": [x[3] for x in xs],
                    "outside": [x[0] for x in xs if x not in inside],
                    "result": verdict(n >= MIN_POOLED, len(inside) >= math.ceil(TM_SHARE * n))}
    out["TIMING"] = tm
    # Review M1: the evidence points, summarised per condition (descriptive)
    med = lambda xs: (sorted(xs)[len(xs) // 2] if xs else None)
    out["EVIDENCE"] = {c: {"n": len(by(c)),
                           "sli_degraded_share_block_median": med([t["sli_degraded_share_block"] for t in by(c) if t["sli_degraded_share_block"] is not None]),
                           "bad_frac_block_median": med([t["bad_frac_block_median"] for t in by(c) if t["bad_frac_block_median"] is not None]),
                           "aggregate_present_share_block_median": med([t["aggregate_present_share_block"] for t in by(c) if t["aggregate_present_share_block"] is not None]),
                           "unknown_min_median": med([t["unknown_min"] for t in by(c)]),
                           "insufficient_min_median": med([t["insufficient_min"] for t in by(c)])}
                       for c in ("A", "Ap", "B", "C", "D") if by(c)}
    # Checks B, C, D (>= 3 valid of 4)
    rb = {}
    for t in by("B"):
        ok = (all(t["rules"][b]["fired"] for b in BASES) and t["firing_before_fault_off"] is not None
              and all(t["firing_before_fault_off"].values()) and sum(t["resolutions_during_fault"].values()) == 0)
        rb[t["trial"]] = {"resolutions_during_fault": t["resolutions_during_fault"],
                          "firing_before_fault_off": t["firing_before_fault_off"], "ok": ok}
    out["CHECK_B"] = {"per_trial": rb, "n": len(rb), "result": verdict(len(rb) >= MIN_CHECK, all(v["ok"] for v in rb.values()))}
    rc = {}
    for t in by("C"):
        ff = {SHORT[b]: t["rules"][b]["episodes"] for b in BASES}
        ok = (sum(ff.values()) == 0 and t["block_min"] is not None and t["insufficient_min"] >= t["block_min"] - 1
              and t["unknown_min"] == 0)
        rc[t["trial"]] = {"false_firing_episodes": ff, "insufficient_min": t["insufficient_min"], "block_min": t["block_min"],
                          "unknown_min": t["unknown_min"], "ok": ok}
    out["CHECK_C"] = {"per_trial": rc, "n": len(rc), "result": verdict(len(rc) >= MIN_CHECK, all(v["ok"] for v in rc.values()))}
    rd = {}
    for t in by("D"):
        first = {b: t["rules"][b]["first_res_after_block"] for b in BASES}
        ok = all(first[b] is not None and first[b]["class"] == "correct" and first[b]["after_block_min"] <= D_LIMIT[b]
                 for b in BASES if t["rules"][b]["fired"])
        ok = ok and not any(t["rules"][b]["fr"] for b in BASES)
        s, l, h = first["H3q_src"], first["latch"], first["latch_hold"]
        d_ls = None if not (s and l) else round(l["after_block_min"] - s["after_block_min"], 2)
        d_hl = None if not (h and l) else round(h["after_block_min"] - l["after_block_min"], 2)
        ok = ok and d_ls is not None and abs(d_ls) <= 0.5 and d_hl is not None and 0 <= d_hl <= 1.5
        rd[t["trial"]] = {"first_resolution_after_block": {SHORT[b]: (None if v is None else
                                                                      {"after_block_min": v["after_block_min"], "class": v["class"]})
                                                           for b, v in first.items()},
                          "latch_minus_src_min": d_ls, "hold_minus_latch_min": d_hl, "ok": ok}
    out["CHECK_D"] = {"per_trial": rd, "n": len(rd), "result": verdict(len(rd) >= MIN_CHECK, all(v["ok"] for v in rd.values()))}
    out["per_trial"] = T
    return out


def summary(m):
    return {k: v for k, v in m.items() if k != "per_trial"}


def verdicts(m):
    v = {f"H1 {c}": x["result"] for c, x in m["H1"].items()}
    v.update({f"H2 {k}": x["result"] for k, x in m["H2"].items()})
    v.update({f"H3 {k}": x["result"] for k, x in m["H3"].items()})
    v["H5"] = m["H5"]["result"]
    v.update({k: m[k]["result"] for k in ("CHECK_B", "CHECK_C", "CHECK_D")})
    v.update({f"TM {k}": x["result"] for k, x in m.get("TIMING", {}).items()})
    return v


def robustness(m10, m20):
    """Review M2: every verdict at the locked (pilot-tuned) 10 %/60 s and at the pre-specified 20 %/60 s threshold.
    A verdict that differs is THRESHOLD-DEPENDENT; R-kff conclusions are threshold-dependent unless they hold at both."""
    a, b = verdicts(m10), verdicts(m20)
    rob = {k: {"10%/60s": a[k], "20%/60s": b.get(k), "holds_at_both": a[k] == b.get(k),
               "statement": "holds at both thresholds" if a[k] == b.get(k) else "THRESHOLD-DEPENDENT"} for k in a}
    diffs = []
    for tid, t in sorted(m10["per_trial"].items()):
        t2 = m20["per_trial"][tid]
        for r in BASES:
            if t["rules"][r]["fr"] != t2["rules"][r]["fr"]:
                diffs.append({"trial": tid, "rule": SHORT[r], "FR_10": t["rules"][r]["fr"], "FR_20": t2["rules"][r]["fr"]})
    return rob, diffs


def resolution_rows(m10, m20):
    """Every page-rule resolution with its class at both thresholds and the continuous SLI (bad-probe fraction at
    e_k, e_k+1, e_k+2; latency distribution at e_k)."""
    rows = []
    for tid, t in sorted(m10["per_trial"].items()):
        t2 = m20["per_trial"][tid]
        for r in BASES:
            for q, q2 in zip(t["rules"][r]["resolutions"], t2["rules"][r]["resolutions"]):
                w = q.get("sli_window") or []
                s0 = q.get("sli_at_resolution") or {}
                rows.append({"trial": tid, "cond": t["cond"], "rule": SHORT[r], "t_min": q["t_min"],
                             "after_block_min": q["after_block_min"], "after_fault_off_min": q["after_fault_off_min"],
                             "class_10": q["class"], "class_20": q2["class"],
                             "bad_frac": [x.get("bad_frac") for x in w], "n_probes": [x.get("n") for x in w],
                             "median_ms": s0.get("median_ms"), "p90_ms": s0.get("p90_ms"), "p99_ms": s0.get("p99_ms"),
                             "max_ms": s0.get("max_ms"), "non200": s0.get("non200")})
    return rows


def reproduction(m):
    """Online Boutique descriptive reproduction criteria (pre-registered in boutique/BOUTIQUE_DESIGN.md section 6).
    No p-values; not pooled with the Sock Shop family. A' criteria need >= 3 valid trials, B and D >= 1."""
    pt = list(m["per_trial"].values())
    ap = [t for t in pt if t["cond"] == "Ap"]
    fr = lambda t, b: t["rules"][b]["fr"]
    crit = {}
    both = [t["trial"] for t in ap if fr(t, "H3q_dest") == 1 and fr(t, "H2_gate") == 1]
    crit["R1 public rules falsely resolve (R-H3q-dest and R-H2 in >= 3 of the valid A')"] = {
        "result": verdict(len(ap) >= 3, len(both) >= 3),
        "detail": {"valid_Ap": [t["trial"] for t in ap], "both_false": both,
                   "R-kff_false": [t["trial"] for t in ap if fr(t, "kff5m") == 1]}}
    rem = [(t["trial"], fr(t, "latch"), fr(t, "latch_hold")) for t in ap if fr(t, "latch") is not None and fr(t, "latch_hold") is not None]
    crit["R2 the remedies do not falsely resolve (R-latch and R-hold, every valid A')"] = {
        "result": verdict(len(rem) >= 3, all(x[1] == 0 and x[2] == 0 for x in rem)), "detail": rem}
    src = [(t["trial"], fr(t, "H3q_src")) for t in ap if fr(t, "H3q_src") is not None]
    crit["R3 the source-reported control does not falsely resolve (every valid A')"] = {
        "result": verdict(len(src) >= 3, all(x[1] == 0 for x in src)), "detail": src}
    ev = [(t["trial"], t["sli_degraded_share_block"], t["aggregate_present_share_block"]) for t in ap]
    crit["R4 mechanism: targets in service (Q13), dropped from the scrape (Q10), SLI degraded during the block (>= 0.8)"] = {
        "result": verdict(len(ap) >= 3, all(x[1] is not None and x[1] >= 0.8 for x in ev)), "detail": ev}
    bs = [t for t in pt if t["cond"] == "B"]
    okb = [(t["trial"], sum(t["resolutions_during_fault"].values()) == 0 and all(t["rules"][b]["fired"] for b in BASES))
           for t in bs]
    crit["R5 stability (B): every page rule fired and none resolved during the fault"] = {
        "result": verdict(len(okb) >= 1, all(x[1] for x in okb)), "detail": okb}
    ds = [t for t in pt if t["cond"] == "D"]
    okd = []
    for t in ds:
        first = {b: t["rules"][b]["first_res_after_block"] for b in BASES}
        okd.append((t["trial"], all(first[b] is not None and first[b]["class"] == "correct" for b in BASES if t["rules"][b]["fired"])
                    and not any(t["rules"][b]["fr"] for b in BASES)))
    crit["R6 contrast (D): every fired page rule resolves correctly once the pods leave service"] = {
        "result": verdict(len(okd) >= 1, all(x[1] for x in okd)), "detail": okd}
    cost = []
    for t in ap:
        l, s = t["rules"]["latch"]["release_after_fault_off_min"], t["rules"]["H3q_src"]["release_after_fault_off_min"]
        cost.append((t["trial"], t["unknown_min"], t["block_min"], None if l is None or s is None else round(l - s, 2)))
    crit["R7 cost: Unknown >= block - 1 min and latch release within 0.5 min of R-H3q-src after fault-off"] = {
        "result": verdict(len(cost) >= 3, all(c[2] is not None and c[1] >= c[2] - 1 and c[3] is not None and abs(c[3]) <= 0.5
                                              for c in cost)), "detail": cost}
    core = [crit[k]["result"] for k in list(crit)[:3]]
    return {"sli_latency_ms": sorted({t["sli_latency_ms"] for t in pt}),
            "sli_latency_rule": "per trial: min(400, max(250, 2 x baseline p99 rounded up to 50 ms))",
            "criteria": crit,
            "overall": ("reproduced" if all(x == CONFIRMED for x in core) else
                        "not evaluable" if any(x == NE for x in core) else "not reproduced")}


def report(res_dir, mode="sock-shop", out_dir=None):
    chosen, excluded = select_trials(res_dir, mode)
    m10 = run_tests(chosen, SLI_LOCKED)
    m20 = run_tests(chosen, SLI_ORIG)
    rob, diffs = robustness(m10, m20)
    out = {"mode": mode, "label": "PILOT DATA — NOT CONFIRMATORY" if mode == "pilot" else
           ("CONFIRMATORY (RQ4_PROTOCOL.md v1.1)" if mode == "sock-shop" else "DESCRIPTIVE REPLICATION (boutique)"),
           "objective": OBJECTIVE, "locked": m10, "original_20": summary(m20), "threshold_robustness": rob,
           "fr_differences_10_vs_20": diffs, "resolutions": resolution_rows(m10, m20),
           "sensitivity": {s[0]: verdicts(run_tests(chosen, s)) for s in SENS},
           "included": {k: v["id"] for k, v in chosen.items()}, "excluded": excluded,
           "quarantine_of_included": {v["id"]: v["quarantine"] for v in chosen.values()}}
    if mode == "boutique":
        out["reproduction"] = reproduction(m10)
        out["reproduction_20"] = reproduction(m20)
    od = out_dir or res_dir
    stem = {"pilot": "PILOT_SMOKE_ANALYSIS", "sock-shop": "MAIN_ANALYSIS", "boutique": "BOUTIQUE_ANALYSIS"}[mode]
    with open(os.path.join(od, f"{stem.lower()}.json"), "w", encoding="utf-8", newline="\n") as f:
        json.dump(out, f, indent=1, default=str)
    md = render(out)
    open(os.path.join(od, f"{stem}.md"), "w", encoding="utf-8", newline="\n").write(md)
    print(md)
    return out


def _h1(v):
    return f"b={v['b_plain_only']}, c={v['c_latch_only']}, n={v['n_evaluable']}, p={v['p_exact']}, Holm {v['p_holm']}: **{v['result']}**"


def _kn(v):
    s = f"{v['k']}/{v['n_evaluable']}, CP95 {v['cp95']}"
    if "upper95_one_sided" in v:
        s += f", one-sided upper {v['upper95_one_sided']}"
    return s + f": **{v['result']}**"


def render(out):
    m, m2, rob = out["locked"], out["original_20"], out["threshold_robustness"]
    L = [f"# {out['label']}", ""]
    if out["mode"] == "pilot":
        L += ["**Smoke test of analyze_main.py on the 5 pilot trials (n = 1 per condition; protocol v0.2: no settle phase,",
              "D unblocked at 24 min, rules WITHOUT the v1.1 coverage clause). Nothing here is evidence for or against any",
              "hypothesis. Quarantine checks below show which pilot trials would be valid under v1.1.**", ""]
    L += [f"Included: {', '.join(out['included'].values()) or 'none'}", f"Excluded: {json.dumps(out['excluded']) or 'none'}",
          "", "Quarantine reasons of included trials (pilot mode includes all):", ""]
    L += [f"- {k}: {', '.join(v) if v else 'pass'}" for k, v in out["quarantine_of_included"].items()]
    L += ["", f"Valid trials per condition: {m['n_valid']}", "",
          "## MAIN results: locked SLI next to the pre-specified SLI (review M2)", "",
          f"- **10 %/60 s (locked, pilot-tuned):** degraded iff the objective is violated: {OBJECTIVE['10%/60s']}.",
          f"- **20 %/60 s (pre-specified in v0.2):** {OBJECTIVE['20%/60s']}.",
          "- Conclusions rest on the locked SLI; a verdict that differs between the two is reported as THRESHOLD-DEPENDENT.",
          "  R-kff conclusions are threshold-dependent unless they hold at both.", "",
          "| Test | 10 %/60 s (locked) | 20 %/60 s (pre-specified) | Both |", "|---|---|---|---|"]
    for c in m["H1"]:
        k = f"H1 {c}"
        L.append(f"| H1 (primary) R-latch vs R-H3q-dest, path {c} | {_h1(m['H1'][c])} | {_h1(m2['H1'][c])} | {rob[k]['statement']} |")
    for r in m["H2"]:
        k = f"H2 {r}"
        L.append(f"| H2 {r} (pooled A + A') | {_kn(m['H2'][r])} | {_kn(m2['H2'][r])} | {rob[k]['statement']} |")
    for r in m["H3"]:
        k = f"H3 {r}"
        L.append(f"| H3 {r} | {_kn(m['H3'][r])} | {_kn(m2['H3'][r])} | {rob[k]['statement']} |")
    L.append(f"| H5 R-H3q-src never falsely resolves | {_kn(m['H5'])} | {_kn(m2['H5'])} | {rob['H5']['statement']} |")
    L += ["", "H2 wording: " + "; ".join(f"{k}: {v['wording']}" for k, v in m["H2"].items()), ""]
    kff = {k: v for k, v in rob.items() if "R-kff" in k}
    L += ["R-kff: " + ("; ".join(f"{k} {v['statement']}" for k, v in kff.items()) or "no R-kff verdicts"), ""]
    if out["fr_differences_10_vs_20"]:
        L += ["Trial-level FR differences between the thresholds: `" + json.dumps(out["fr_differences_10_vs_20"]) + "`", ""]
    L += ["## Manipulation and stability checks (not inferential evidence)", "",
          "| Check | 10 %/60 s | 20 %/60 s | Both |", "|---|---|---|---|"]
    for k in ("CHECK_B", "CHECK_C", "CHECK_D"):
        L.append(f"| {k} | {m[k]['result']} (n={m[k]['n']}) | {m2[k]['result']} | {rob[k]['statement']} |")
    for k in ("CHECK_B", "CHECK_C", "CHECK_D"):
        L.append(f"- {k} per trial (locked SLI): `{json.dumps(m[k]['per_trial'])}`")
    if m.get("TIMING"):
        L += ["", "## Pre-registered timing / manipulation checks TM (review m1; configuration-determined, not hypotheses)", "",
              "| Rule / path | window (min after block) | n | inside | latencies (min) | block phase to next evaluation (s) | evaluations after block | result |",
              "|---|---|---|---|---|---|---|---|"]
        for k, v in m["TIMING"].items():
            L.append(f"| {k} | {v['window_min']} | {v['n']} | {v['n_inside']} | {v['latencies_min']} | {v['block_phase_s']} | "
                     f"{v['evaluations_after_block']} | {v['result']} |")
    if m.get("EVIDENCE"):
        L += ["", "## Evidence points (review M1; descriptive, locked SLI, medians per condition)", "",
              "| Condition | n | SLI degraded share in the block | bad-probe fraction in the block | p99 aggregate present (share of steps) | Unknown min | insufficient min |",
              "|---|---|---|---|---|---|---|"]
        for c, v in m["EVIDENCE"].items():
            L.append(f"| {c} | {v['n']} | {v['sli_degraded_share_block_median']} | {v['bad_frac_block_median']} | "
                     f"{v['aggregate_present_share_block_median']} | {v['unknown_min_median']} | {v['insufficient_min_median']} |")
    L += ["", "## Secondary (descriptive, uncorrected exact McNemar)", "", "| Comparison | n | b | c | p | p at 20 %/60 s |",
          "|---|---|---|---|---|---|"]
    for k, v in m.get("SECONDARY", {}).items():
        L.append(f"| {k} | {v['n_evaluable']} | {v['b']} | {v['c']} | {v['p_exact_uncorrected']} | "
                 f"{m2['SECONDARY'][k]['p_exact_uncorrected']} |")
    L += ["", "## Every page-rule resolution: class at both thresholds and the continuous SLI", "",
          "| Trial | Rule | t (min) | after block | after fault-off | class 10 % | class 20 % | bad fraction at e_k, e_k+1, e_k+2 | probes | median / p90 / p99 / max (ms) at e_k |",
          "|---|---|---|---|---|---|---|---|---|---|"]
    for r in out["resolutions"]:
        L.append(f"| {r['trial']} | {r['rule']} | {r['t_min']} | {r['after_block_min']} | {r['after_fault_off_min']} | "
                 f"{r['class_10']} | {r['class_20']} | {r['bad_frac']} | {r['n_probes']} | "
                 f"{r['median_ms']} / {r['p90_ms']} / {r['p99_ms']} / {r['max_ms']} |")
    L += ["", "## Sensitivity settings (reported, not decisive)", "", "| Test | " + " | ".join(out["sensitivity"]) + " |",
          "|---|" + "---|" * len(out["sensitivity"])]
    for k in verdicts(m):
        L.append(f"| {k} | " + " | ".join(str(v.get(k)) for v in out["sensitivity"].values()) + " |")
    if out.get("reproduction"):
        rp = out["reproduction"]
        L += ["", "## Boutique descriptive reproduction criteria (pre-registered in boutique/BOUTIQUE_DESIGN.md)", "",
              f"SLI latency threshold for this application: {rp['sli_latency_ms']} ms ({rp['sli_latency_rule']})", "",
              "| Criterion | result | detail |", "|---|---|---|"]
        for k, v in rp["criteria"].items():
            L.append(f"| {k} | {v['result']} (20 %/60 s: {out['reproduction_20']['criteria'][k]['result']}) | "
                     f"`{json.dumps(v.get('detail'))[:300]}` |")
        L += ["", f"Overall: **{rp['overall']}** (20 %/60 s: {out['reproduction_20']['overall']}). Descriptive only; not pooled "
              "with the Sock Shop inferential family."]
    return "\n".join(L) + "\n"


if __name__ == "__main__":
    a = sys.argv
    mode = "pilot" if "--pilot" in a else (a[a.index("--app") + 1] if "--app" in a else "sock-shop")
    report(a[1], mode, a[a.index("--out") + 1] if "--out" in a else None)
