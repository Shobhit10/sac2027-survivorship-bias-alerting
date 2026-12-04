"""G-guard scenario simulator: builds promtool unit-test input for the locked RQ4 guard (v1) and the v2 copy.

World (PREREG.md §2): 4 pods (logical replicas A-D), 2 label combinations (source_workload front-end 16 rps,
orders 4 rps), 13 Istio buckets, 5 s scrape on a 1 s promtool grid, kube-state-metrics every 30 s, Δ = 30 s.
OBS = what Prometheus stores; REF = the same request process on continuous logical replicas, never perturbed.
"""
import math
import random

LE = [1, 5, 10, 25, 50, 100, 250, 500, 1000, 2500, 5000, 10000, math.inf]
LE_S = ["1", "5", "10", "25", "50", "100", "250", "500", "1000", "2500", "5000", "10000", "+Inf"]
COMBOS = {"front-end": 16.0, "orders": 4.0}
T_END = 1200
T_FAULT = 240
T_REC = 840
THETA = 150.0
HEALTHY = {10: 0.70, 25: 0.295, 50: 0.005}
PODS0 = {"A": "catalogue-6d7f9c8b4-a1aaa", "B": "catalogue-6d7f9c8b4-b2bbb",
         "C": "catalogue-6d7f9c8b4-c3ccc", "D": "catalogue-6d7f9c8b4-d4ddd"}
NEWPOD = {"B": "catalogue-6d7f9c8b4-e5eee", "A": "catalogue-6d7f9c8b4-f6fff"}
OFFS = {"A": 1, "B": 2, "C": 3, "D": 4}
KSM_OFF = 3


def hq(q, cum):
    """Prometheus histogram_quantile on a list of (le, cumulative count)."""
    cum = sorted(cum)
    m = 0.0
    fixed = []
    for le, c in cum:
        m = max(m, c)
        fixed.append((le, m))
    tot = fixed[-1][1]
    if tot <= 0:
        return math.nan
    rank = q * tot
    prev_le, prev_c = 0.0, 0.0
    for le, c in fixed:
        if c >= rank:
            if math.isinf(le):
                return prev_le
            if le == fixed[0][0] and le <= 0:
                return le
            return prev_le + (le - prev_le) * (rank - prev_c) / (c - prev_c) if c > prev_c else le
        prev_le, prev_c = le, c
    return prev_le


def near_frac(target):
    """f_s such that the steady pooled p99 with 2 of 4 pods faulty (slow FE requests in (100,250]) equals target."""
    lo, hi = 0.0101 / 0.4, 0.5
    for _ in range(200):
        mid = (lo + hi) / 2
        if steady_p99(profile_near(mid), faulty=2) < target:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2


def profile_near(fs):
    fe = {k: v * (1 - fs) for k, v in HEALTHY.items()}
    fe[250] = fs
    return {"front-end": fe, "orders": dict(HEALTHY)}


PROFILES = {
    "strong": {"front-end": {500: 1.0}, "orders": {500: 1.0}},
    "strongFE": {"front-end": {500: 1.0}, "orders": dict(HEALTHY)},
}


def cumfrac(dist):
    out, acc = [], 0.0
    for le in LE:
        acc += sum(v for k, v in dist.items() if k == le)
        out.append(min(acc, 1.0) if not math.isinf(le) else 1.0)
    return out


def steady_p99(prof, faulty=2, weights=None):
    weights = weights or [1.0] * 4
    cum = [0.0] * len(LE)
    for i in range(4):
        for c, r in COMBOS.items():
            d = prof[c] if i < faulty else HEALTHY
            cf = cumfrac(d)
            for j in range(len(LE)):
                cum[j] += weights[i] * r * cf[j]
    return hq(0.99, list(zip(LE, cum)))


def get_profile(name):
    if name in PROFILES:
        return PROFILES[name]
    if name.startswith("near"):
        return profile_near(near_frac({"near1": 152.0, "near2": 155.0}[name]))
    raise KeyError(name)


class Pod:
    """A physical pod: serves a logical replica in [start, end); scraped every si s from its first attempt."""

    def __init__(self, name, replica, start, end=None, off=0, si=5, jitter=0, seed=0):
        self.name, self.replica, self.start, self.end = name, replica, start, end if end is not None else 10 ** 9
        self.si, self.off = si, off
        rng = random.Random(seed)
        t0 = start + ((off - start) % si) if start > 0 else off
        if start > 0 and t0 == start:
            t0 += si
        nominal = list(range(t0, T_END + 1, si))
        att = []
        for t in nominal:
            if t >= self.end + 0:
                break
            tj = t + (rng.randint(-jitter, jitter) if jitter else 0)
            tj = min(max(tj, start + 1 if start > 0 else 0), T_END)
            if att and tj <= att[-1]:
                tj = att[-1] + 1
            if tj <= T_END:
                att.append(tj)
        self.attempts = att
        self.removed_at = None
        if end is not None:
            nxt = [t for t in range(t0, T_END + 1, si) if t >= end]
            self.removed_at = nxt[0] if nxt else None


class Scenario:
    """Holds all knobs. Perturbations are callables/flags evaluated per pod, slot and attempt time."""

    def __init__(self, sid, profile="strong", recovery=False, faulty=("A", "B")):
        self.sid, self.profile_name = sid, profile
        self.prof = get_profile(profile)
        self.recovery = recovery
        self.faulty = set(faulty)
        self.pods = [Pod(PODS0[r], r, 0, off=OFFS[r]) for r in "ABCD"]
        self.fail = lambda pod, t: False                 # failed scrape attempt (up=0)
        self.expose = lambda pod, combo, le, t: True     # slot present in a successful scrape
        self.podlabel = lambda pod, t: True              # series carry the pod label
        self.restarts = {}                               # pod name -> list of (t_crash, t_back)
        self.oracle = None                               # pod name -> (t_in, t_out) override
        self.no_fault = False
        self.combos = dict(COMBOS)                       # exploratory runs may add a combination
        self.ref_end = {}                                # replica -> time it stops serving (REF and OBS)
        self.dist_override = None                        # (replica, combo, t) -> dist or None

    # ---------------------------------------------------------------- request process
    def faulty_at(self, replica, t):
        if self.no_fault or replica not in self.faulty:
            return False
        return t >= T_FAULT and not (self.recovery and t >= T_REC)

    def inc(self, replica, combo, t):
        """Requests of one second [t, t+1) per bucket (cumulative <= le)."""
        if t >= self.ref_end.get(replica, 10 ** 9):
            return [0.0] * len(LE)
        d = self.prof.get(combo, HEALTHY) if self.faulty_at(replica, t) else HEALTHY
        if self.dist_override:
            d = self.dist_override(replica, combo, t) or d
            if d == "ZERO":
                return [0.0] * len(LE)
        r = self.combos[combo]
        if r == 0:
            return [0.0] * len(LE)
        return [r * x for x in cumfrac(d)]

    def ref_counters(self):
        """REF: continuous logical replicas, sampled every 5 s at offset 0."""
        out = {}
        for rep in "ABCD":
            for combo in self.combos:
                acc = [0.0] * len(LE)
                vals = {j: [] for j in range(len(LE))}
                for t in range(T_END + 1):
                    if t % 5 == 0:
                        for j in range(len(LE)):
                            vals[j].append((t, acc[j]))
                    i = self.inc(rep, combo, t)
                    for j in range(len(LE)):
                        acc[j] += i[j]
                for j in range(len(LE)):
                    out[(rep, combo, LE_S[j])] = vals[j]
        return out

    def pod_counters(self, pod):
        """Counter value per second for one physical pod (resets at restarts; counts only while serving)."""
        acc = {(c, j): 0.0 for c in self.combos for j in range(len(LE))}
        series = {k: [0.0] * (T_END + 1) for k in acc}
        rs = self.restarts.get(pod.name, [])
        for t in range(T_END + 1):
            for k in acc:
                series[k][t] = acc[k]
            if any(tc == t for tc, _ in rs):
                for k in acc:
                    acc[k] = 0.0
            serving = pod.start <= t < pod.end and not any(tc <= t < tb for tc, tb in rs)
            if serving:
                for c in self.combos:
                    i = self.inc(pod.replica, c, t)
                    for j in range(len(LE)):
                        acc[(c, j)] += i[j]
        return series


def fmt(v):
    if v == "stale" or v == "_":
        return v
    s = f"{v:.4f}".rstrip("0").rstrip(".")
    return s if s else "0"


def compress(tokens):
    out, i = [], 0
    while i < len(tokens):
        if tokens[i] == "_":
            j = i
            while j < len(tokens) and tokens[j] == "_":
                j += 1
            n = j - i
            out.append("_" if n == 1 else f"_x{n}")
            i = j
        else:
            out.append(tokens[i])
            i += 1
    return " ".join(out)


def lbl(d):
    return "{" + ",".join(f'{k}="{v}"' for k, v in d.items()) + "}"


def build_series(sc):
    """Return list of (series selector string, values string) for one scenario instance."""
    out = []
    n = T_END + 1
    ksm_tokens = {}
    # ---------------------------------------------------------------- OBS pods
    for pod in sc.pods:
        ctr = sc.pod_counters(pod)
        up = ["_"] * n
        slot_tok = {}
        had = {}
        for t in pod.attempts:
            if pod.removed_at is not None and t >= pod.removed_at:
                break
            failed = sc.fail(pod, t) or any(tc <= t < tb for tc, tb in sc.restarts.get(pod.name, []))
            up[t] = "0" if failed else "1"
            for c in sc.combos:
                for j, les in enumerate(LE_S):
                    withpod = sc.podlabel(pod, t)
                    key = (c, les, withpod)
                    okey = (c, les, not withpod)
                    toks = slot_tok.setdefault(key, ["_"] * n)
                    if not failed and sc.expose(pod, c, LE[j], t):
                        toks[t] = fmt(ctr[(c, j)][t])
                        had[key] = True
                    elif had.get(key):
                        toks[t] = "stale"
                        had[key] = False
                    if had.get(okey):                       # identity label changed: old series goes stale
                        slot_tok.setdefault(okey, ["_"] * n)[t] = "stale"
                        had[okey] = False
        if pod.removed_at is not None and pod.removed_at <= T_END:
            t = pod.removed_at
            if up[t] == "_":
                up[t] = "stale"
            for key, toks in slot_tok.items():
                if had.get(key) and toks[t] == "_":
                    toks[t] = "stale"
        base = {"job": "istio-pods-by-annotation", "namespace": "sock-shop", "pod": pod.name,
                "instance": f"10.0.0.{ord(pod.name[-1]) % 200}:15020"}
        out.append(("up" + lbl(base), compress(up)))
        for (c, les, withpod), toks in slot_tok.items():
            if all(x == "_" for x in toks):
                continue
            d = {"destination_workload": "catalogue", "destination_workload_namespace": "sock-shop",
                 "reporter": "destination", "namespace": "sock-shop", "job": "istio-pods-by-annotation",
                 "instance": base["instance"]}
            if withpod:
                d["pod"] = pod.name
            d.update({"source_workload": c, "response_code": "200", "le": les})
            out.append(("istio_request_duration_milliseconds_bucket" + lbl(d), compress(toks)))
        # oracle view of this pod
        t_in, t_out = (sc.oracle or {}).get(pod.name, (pod.start, pod.end))
        ksm_tokens[pod.name] = (t_in, t_out)
    # ---------------------------------------------------------------- kube-state-metrics
    ksm_up = ["_"] * n
    for t in range(KSM_OFF, n, 30):
        ksm_up[t] = "1"
    out.append(('up{job="kube-state-metrics",instance="ksm:8080"}', compress(ksm_up)))
    for name, (t_in, t_out) in ksm_tokens.items():
        toks = ["_"] * n
        present = False
        for t in range(KSM_OFF, n, 30):
            if t_in <= t < t_out:
                toks[t] = "1"
                present = True
            elif present:
                toks[t] = "stale"
                present = False
        if any(x != "_" for x in toks):
            out.append(('kube_pod_status_ready{job="kube-state-metrics",namespace="sock-shop",pod="%s",'
                        'condition="true",instance="ksm:8080"}' % name, compress(toks)))
    # ---------------------------------------------------------------- REF
    for (rep, c, les), vals in sc.ref_counters().items():
        toks = ["_"] * n
        for t, v in vals:
            toks[t] = fmt(v)
        out.append(('ref_istio_request_duration_milliseconds_bucket{replica="%s",source_workload="%s",le="%s"}'
                    % (rep, c, les), compress(toks)))
    return out

def cmp_series(sc):
    """Complete world D*: the same pods, schedule, jitter and oracle as OBS, with every loss knob neutralised
    (no failed attempt, every slot exposed, identity labels kept, no exporter restart). Bucket series only."""
    import copy
    c = copy.copy(sc)
    c.fail = lambda pod, t: False
    c.expose = lambda pod, combo, le, t: True
    c.podlabel = lambda pod, t: True
    c.restarts = {}
    out = []
    for s, v in build_series(c):
        if s.startswith("istio_request_duration_milliseconds_bucket"):
            out.append(("cmp_" + s, v))
    return out
