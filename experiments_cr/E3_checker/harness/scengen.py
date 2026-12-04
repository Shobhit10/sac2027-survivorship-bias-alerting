"""E3 scenario generator (PROTOCOL.md Sections 4.1-4.2).

A scenario is one deployment of a replicated service drawn from random.Random("e3oom-20261124:<rule_id>:<mode>:<j>"):
archetype (pods 0.7 / hosts 0.3), R in {2,3,4,6} replicas, k in [1, R-1] degraded replicas, matcher-satisfying
label values, one series per replica for every raw selector of the rule and of its recording rules, data labels
(one shared value or two values split over the replicas, drawn per family), histogram layouts, counter/gauge
typing, healthy/degraded levels from the value grid (per selector template, AMENDMENTS.md A1), the timeline (T_f = 10 min, T_l, T_end, checkpoints) and the
loss of mode M1/M2/M3 applied at T_l to the k degraded replicas. Each scenario has a control world (no loss) and a
loss world (identical before T_l). Output: promtool rule-test YAML groups plus a JSON sidecar.

Nothing here is imported or copied from the checker or from the in-model reference; the only inputs are the rule
texts and the parse information of the official Prometheus parser (selx).
"""
import itertools
import math
import random
import re

try:  # sre_parse is deprecated since 3.11 but still shipped; re._parser is the same module
    import re._parser as sre_parse
    from re import _constants as sre_c
except ImportError:  # pragma: no cover
    import sre_parse
    import sre_constants as sre_c

from e3util import fmt_duration, fmt_num, key_of, parse_duration, series_string, to_yaml

SEED_FMT = "e3oom-20261124:{rule_id}:{mode}:{j}"
MODES = ("M1", "M2", "M3")
ALERT_NAME = "E3_ALERT"
STEP = 30                     # scrape and evaluation interval (s)
T_F = 600                     # fault start (s)
P_PODS = 0.7
R_CHOICES = (2, 3, 4, 6)
GRID = (0, 0.001, 0.01, 0.1, 0.5, 0.9, 0.99, 1, 2, 5, 10, 50, 100, 1000, 1e6)
DEFAULT_BUCKETS = (0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10)   # client default, seconds
HIST_SIGMA = 0.5              # log-normal shape of histogram latencies (not fixed by the protocol)
P_SPLIT = 0.5                 # data label: two values split over the replicas (else one shared value)
LONG_W = 7200                 # W > 2 h -> checkpoints every 5 min
# Healthy/degraded levels are drawn per series template, i.e. per distinct selector matcher set within a family
# (one template = the whole family when it is read without matchers): AMENDMENTS.md A1. "family" = the literal
# reading of protocol 4.1 before A1.
LEVELS_PER = "template"

COUNTER_SUFFIXES = ("_total", "_count", "_sum", "_bucket")
COUNTER_FUNCS = {"rate", "irate", "increase", "resets"}
SCRAPE_SYNTH = {"up", "scrape_duration_seconds", "scrape_samples_scraped",
                "scrape_samples_post_metric_relabeling", "scrape_series_added"}
SCRAPE_ZERO_ON_FAIL = {"scrape_samples_scraped", "scrape_samples_post_metric_relabeling", "scrape_series_added"}
POD_LABELS = ("job", "instance", "namespace", "pod", "container", "service", "endpoint", "node")
HOST_LABELS = ("job", "instance")
UNIQUE_LABELS = {"instance", "pod"}
NAME_RE = re.compile(r"[a-zA-Z_:][a-zA-Z0-9_:]*")


# =============================================================================================
# Label matchers and a small regex-string generator
def matcher_ok(value, m):
    """Prometheus semantics: an absent label has value ""; regexes are fully anchored."""
    name, typ, pat = m
    if typ == "=":
        return value == pat
    if typ == "!=":
        return value != pat
    try:
        hit = re.fullmatch(pat, value, flags=re.S) is not None
    except re.error:
        return False
    return hit if typ == "=~" else not hit


def all_ok(value, ms):
    return all(matcher_ok(value, m) for m in ms)


_POOL = "abcdefghijklmnopqrstuvwxyz0123456789"


def _gen(tree, rng, groups):
    out = []
    for op, av in tree:
        if op is sre_c.LITERAL:
            out.append(chr(av))
        elif op is sre_c.NOT_LITERAL:
            out.append(rng.choice([c for c in _POOL if ord(c) != av]))
        elif op is sre_c.ANY:
            out.append(rng.choice(_POOL))
        elif op is sre_c.IN:
            out.append(_gen_in(av, rng))
        elif op is sre_c.BRANCH:
            out.append(_gen(rng.choice(av[1]), rng, groups))
        elif op is sre_c.SUBPATTERN:
            gid, _add, _del, sub = av
            s = _gen(sub, rng, groups)
            if gid is not None:
                groups[gid] = s
            out.append(s)
        elif op in (sre_c.MAX_REPEAT, sre_c.MIN_REPEAT) or op.name == "POSSESSIVE_REPEAT":
            lo, hi, sub = av
            hi = lo + 3 if hi is sre_c.MAXREPEAT or hi > lo + 3 else hi
            n = rng.randint(max(lo, 1 if hi >= 1 else 0), hi) if rng.random() < 0.85 else rng.randint(lo, hi)
            out.append("".join(_gen(sub, rng, groups) for _ in range(n)))
        elif op.name == "ATOMIC_GROUP":
            out.append(_gen(av, rng, groups))
        elif op is sre_c.GROUPREF:
            out.append(groups.get(av, ""))
        elif op is sre_c.CATEGORY:
            out.append(_cat(av, rng))
        elif op in (sre_c.AT, sre_c.ASSERT, sre_c.ASSERT_NOT):
            pass
        else:
            raise ValueError(f"unsupported regex op {op}")
    return "".join(out)


def _cat(cat, rng):
    n = cat.name
    if "NOT_DIGIT" in n or "NOT_SPACE" in n:
        return rng.choice("abcxyz")
    if "DIGIT" in n:
        return rng.choice("0123456789")
    if "NOT_WORD" in n:
        return rng.choice("-.:/")
    if "WORD" in n:
        return rng.choice("abcxyz019_")
    if "SPACE" in n:
        return " "
    return "a"


def _gen_in(items, rng):
    neg = any(op is sre_c.NEGATE for op, _ in items)
    pos = [(op, av) for op, av in items if op is not sre_c.NEGATE]
    if neg:
        cands = [c for c in _POOL + "-_.:/" if not _in_set(c, pos)]
        return rng.choice(cands) if cands else "~"
    op, av = rng.choice(pos)
    if op is sre_c.LITERAL:
        return chr(av)
    if op is sre_c.RANGE:
        return chr(rng.randint(av[0], av[1]))
    if op is sre_c.CATEGORY:
        return _cat(av, rng)
    return "a"


def _in_set(c, items):
    o = ord(c)
    for op, av in items:
        if op is sre_c.LITERAL and o == av:
            return True
        if op is sre_c.RANGE and av[0] <= o <= av[1]:
            return True
        if op is sre_c.CATEGORY:
            n = av.name
            hit = (("DIGIT" in n and c.isdigit()) or ("WORD" in n and (c.isalnum() or c == "_"))
                   or ("SPACE" in n and c.isspace()))
            if "NOT_" in n:
                hit = not hit
            if hit:
                return True
    return False


def regex_samples(pattern, rng, n=8, tries=60):
    """Up to n distinct strings s with re.fullmatch(pattern, s); non-empty strings first."""
    try:
        tree = sre_parse.parse(pattern)
        re.compile(pattern)
    except (re.error, ValueError, TypeError, OverflowError):
        return []
    found = []
    for _ in range(tries):
        try:
            s = _gen(tree, rng, {})
        except (ValueError, RecursionError):
            return found
        if s not in found and re.fullmatch(pattern, s, flags=re.S):
            found.append(s)
            if len(found) >= n:
                break
    found.sort(key=lambda s: (s == "", 0))
    return found


def satisfying_values(ms, rng, n=8, default=None):
    """Distinct values satisfying all matchers in ms (same label). default is tried first."""
    cands = []
    if default is not None:
        cands.append(default)
    for m in ms:
        if m[1] == "=":
            cands.append(m[2])
    for m in ms:
        if m[1] == "=~":
            cands += regex_samples(m[2], rng, n=n)
    base = default if default else "v"
    cands += [base, base + "-x", base + "1", "x" + base, "value"]
    out = []
    for c in cands:
        if c not in out and all_ok(c, ms):
            out.append(c)
            if len(out) >= n:
                break
    return out


# =============================================================================================
# Rule model (from a bundle record)
def ceil_step(x):
    return int(math.ceil(x / STEP - 1e-9)) * STEP


def selector_family(sel, rng=None):
    """Metric name read by a selector: its name, a __name__ equality or a sample of a __name__ regex."""
    if sel.get("name"):
        return sel["name"]
    for m in sel["matchers"]:
        if m["name"] == "__name__" and m["type"] == "=":
            return m["value"]
    for m in sel["matchers"]:
        if m["name"] == "__name__" and m["type"] == "=~":
            for s in regex_samples(m["value"], random.Random("e3-name:" + m["value"]), n=4):
                if NAME_RE.fullmatch(s):
                    return s
    return None


class RuleModel:
    def __init__(self, rec):
        self.rec = rec
        self.rule_id = rec["rule_id"]
        al = rec["alert"]
        self.expr = al["expr"]
        self.for_s = float(al.get("for_seconds") or 0.0)
        self.kff_s = parse_duration(al.get("keep_firing_for"))
        self.labels = {str(k): _label_str(v) for k, v in (al.get("labels") or {}).items()}
        self.rrs = rec.get("recording_rules", [])
        self.recorded = {rr["record"] for rr in self.rrs}
        self.selx_all = [rec["selx"]] + [rr["selx"] for rr in self.rrs]
        # selectors: (family, matchers excluding __name__, func, recorded?)
        self.selectors = []
        self.unsampled_names = []
        for sx in self.selx_all:
            for s in sx.get("selectors", []):
                fam = selector_family(s)
                if fam is None:
                    self.unsampled_names.append(s.get("text", ""))
                    continue
                ms = tuple(sorted((m["name"], m["type"], m["value"]) for m in s["matchers"]
                                  if m["name"] != "__name__"))
                self.selectors.append({"family": fam, "matchers": ms, "func": s.get("func", ""),
                                       "recorded": fam in self.recorded})
        self.raw = sorted({s["family"] for s in self.selectors if not s["recorded"]})
        self.templates = {f: sorted({s["matchers"] for s in self.selectors if s["family"] == f}) for f in self.raw}
        self.counter = {f: f.endswith(COUNTER_SUFFIXES) or any(
            s["func"] in COUNTER_FUNCS for s in self.selectors if s["family"] == f) for f in self.raw}
        self.clause_labels = set()
        for sx in self.selx_all:
            for a in sx.get("aggregations", []):
                self.clause_labels.update(a.get("grouping") or [])
            for b in sx.get("binops", []):
                self.clause_labels.update(b.get("matching") or [])
                self.clause_labels.update(b.get("include") or [])
        self.clause_labels.discard("__name__")
        nums = []
        for sx in self.selx_all:
            nums += [float(x) for x in sx.get("numbers", [])]
        self.literals = sorted(set(nums))
        self.W = self._lookback(self.rec["selx"], set())
        # Timeline (identical for every scenario of the rule).
        self.T_l = ceil_step(T_F + self.for_s + self.W + 300)
        self.T_end = ceil_step(self.T_l + max(self.W + 600, self.kff_s + 600, 1200))
        if self.W > LONG_W:
            cps = {self.T_l - 60, self.T_l, self.T_end} | set(range(self.T_l, self.T_end + 1, 300))
        else:
            cps = set(range(self.T_l - 60, self.T_end + 1, STEP))
        self.checkpoints = sorted(cps)
        # Families whose _bucket sibling is read: _count/_sum are derived from the same histogram.
        self.hist_bases = {f[:-len("_bucket")] for f in self.raw if f.endswith("_bucket")}

    def _lookback(self, sx, seen):
        """Longest range+offset of the rule, chained through recording rules it reads."""
        best = 0.0
        for s in sx.get("selectors", []):
            own = float(s.get("lookback_s") or 0.0)
            fam = selector_family(s)
            extra = 0.0
            if fam in self.recorded and fam not in seen:
                for rr in self.rrs:
                    if rr["record"] == fam:
                        extra = max(extra, self._lookback(rr["selx"], seen | {fam}))
            best = max(best, own + extra)
        return best

    def value_grid(self, nonneg):
        vals = set(GRID)
        for c in self.literals:
            if not math.isfinite(c):
                continue
            vals.update({c, c / 2, 2 * c, 0.9 * c, 1.1 * c, c + 1, max(c - 1, 0)})
        vals = {float(v) for v in vals if math.isfinite(v)}
        if nonneg:
            vals = {v for v in vals if v >= 0}
        return sorted(vals)

    def read_families(self):
        return list(self.raw)


def _label_str(v):
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, float) and v == int(v):
        return str(int(v))
    return str(v)


# =============================================================================================
# Scenario
class Series:
    __slots__ = ("labels", "replica", "family", "kind", "segments", "le")

    def __init__(self, labels, replica, family, kind, segments, le=None):
        self.labels, self.replica, self.family, self.kind, self.segments, self.le = \
            labels, replica, family, kind, segments, le


def _norm_cdf(z):
    return 0.5 * (1 + math.erf(z / math.sqrt(2)))


def _le_float(s):
    try:
        return float(s.replace("+Inf", "inf"))
    except ValueError:
        return None


def _le_str(x):
    if math.isinf(x):
        return "+Inf"
    return str(int(x)) if x == int(x) else repr(x)


class Scenario:
    """One deployment; generated deterministically from (rule_id, mode, j)."""

    def __init__(self, model, mode, j):
        self.model, self.mode, self.j = model, mode, j
        self.seed = SEED_FMT.format(rule_id=model.rule_id, mode=mode, j=j)
        rng = random.Random(self.seed)
        self.rng = rng
        self.notes = []
        self.archetype = "pods" if rng.random() < P_PODS else "hosts"
        self.R = rng.choice(R_CHOICES)
        self.k = rng.randint(1, self.R - 1)
        self.degraded = sorted(rng.sample(range(self.R), self.k))
        self.tlabels = POD_LABELS if self.archetype == "pods" else HOST_LABELS
        self._target_values(rng)
        self._families(rng)
        self.n_end = model.T_end // STEP
        self.l_idx = model.T_l // STEP
        self.f_idx = T_F // STEP
        self._build_series(rng)
        self._loss_plan(rng)
        self._owned_values()

    # ---------------------------------------------------------------- target labels
    def _base_values(self):
        R = self.R
        if self.archetype == "pods":
            h = "7f9c6d5b8"
            return [{"job": "app", "instance": f"10.1.{i // 200}.{10 + i % 200}:8080", "namespace": "prod",
                     "pod": f"app-{h}-{i}", "container": "app", "service": "app", "endpoint": "http",
                     "node": ("node-a", "node-b")[i % 2]} for i in range(R)]
        return [{"job": "node", "instance": f"host-{i}:9100"} for i in range(R)]

    def _target_values(self, rng):
        base = self._base_values()
        sels = self.model.selectors
        self.unsat = []
        for t in self.tlabels:
            msets = [tuple(m for m in s["matchers"] if m[0] == t) for s in sels]
            msets = [ms for ms in msets if ms]
            if not msets:
                continue
            allms = tuple(sorted(set(itertools.chain.from_iterable(msets))))
            if all(all_ok(b[t], allms) for b in base):
                continue  # the archetype's values already satisfy every matcher on t
            # pod/instance stay distinct per replica and node keeps two alternating values when the
            # matchers admit enough values; otherwise the matcher-satisfying value is shared.
            want = self.R if t in UNIQUE_LABELS else (2 if t == "node" else 1)
            vals = satisfying_values(allms, rng, n=max(want, 2), default=base[0][t])
            if not vals:  # constraints of different selectors conflict: satisfy the first selector
                vals = satisfying_values(msets[0], rng, n=max(want, 2), default=base[0][t])
            if not vals:
                self.unsat.append((t, allms))
                continue
            for i, b in enumerate(base):
                if want > 1 and len(vals) >= want:
                    b[t] = vals[i % want] if t == "node" else vals[i]
                else:
                    b[t] = vals[0]
        self.base = base

    def _target_for_template(self, t, ms, rng):
        """Per-template override of target label t when the replica value violates the template's matchers."""
        key = (t, ms)
        if key in self._tcache:
            return self._tcache[key]
        want = self.R if t in UNIQUE_LABELS else 1
        vals = satisfying_values(ms, rng, n=max(want, 2), default=self.base[0][t])
        if not vals:
            self.unsat.append((t, ms))
            res = None
        elif want > 1 and len(vals) >= want:
            res = list(vals[:want])
        else:
            res = [vals[0]] * self.R
        self._tcache[key] = res
        return res

    # ---------------------------------------------------------------- families, data labels, levels
    def _families(self, rng):
        m = self.model
        tl = set(self.tlabels)
        self.fam = {}
        all_pos = {}
        for s in m.selectors:
            for mm in s["matchers"]:
                if mm[1] in ("=", "=~"):
                    all_pos.setdefault(mm[0], []).append((s["family"], mm))
        families = list(m.raw)
        if "up" not in families:
            families.append("up")
        for f in sorted(families):
            read = f in m.raw
            temps = m.templates.get(f, [()]) or [()]
            bucket = f.endswith("_bucket")
            own = {mm[0] for t in temps for mm in t}
            D = set(own) | (m.clause_labels if read else set())
            D -= tl
            D.discard("__name__")
            if bucket:
                D.discard("le")
            info = {"read": read, "templates": temps, "bucket": bucket, "dlabels": {}}
            for d in sorted(D):
                ext = [mm for (fam, mm) in all_pos.get(d, []) if fam != f]
                sib = [mm for t in temps for mm in t if mm[0] == d and mm[1] in ("=", "=~")]
                if ext:
                    vals = satisfying_values(tuple(ext), rng, n=1) or satisfying_values((ext[0],), rng, n=1)
                    info["dlabels"][d] = {"policy": "constrained", "values": vals[:1] or [f"{d}-a"],
                                          "assign": [0] * self.R}
                    continue
                split = rng.random() < P_SPLIT and self.R >= 2
                v1, v2 = f"{d}-a", f"{d}-b"
                # Complement values: avoid satisfying a sibling template's positive matcher, so that each raw
                # selector of the family gets its own series.
                for cand in (v1, v2):
                    if any(matcher_ok(cand, mm) for mm in sib):
                        self.notes.append(f"data value {cand} satisfies a sibling matcher of {f}")
                if split:
                    assign = [rng.randint(0, 1) for _ in range(self.R)]
                    if len(set(assign)) == 1:
                        assign[rng.randrange(self.R)] = 1 - assign[0]
                    info["dlabels"][d] = {"policy": "split", "values": [v1, v2], "assign": assign}
                else:
                    info["dlabels"][d] = {"policy": "shared", "values": [v1], "assign": [0] * self.R}
            # Typing and levels.
            if f == "up":
                info["kind"] = "up"
            elif bucket:
                info["kind"] = "histogram"
            elif f.endswith(("_count", "_sum")) and f.rsplit("_", 1)[0] in m.hist_bases:
                info["kind"] = "hist_" + f.rsplit("_", 1)[1]
            else:
                info["kind"] = "counter" if m.counter.get(f) else "gauge"
            self.fam[f] = info
        # Histogram layouts and latency/rate levels (one histogram per base name).
        self.hist = {}
        for f, info in sorted(self.fam.items()):
            if info["kind"] != "histogram":
                continue
            les = []
            for t in info["templates"]:
                for mm in t:
                    if mm[0] != "le":
                        continue
                    if mm[1] == "=":
                        les.append(mm[2])
                    elif mm[1] == "=~":
                        dflt = [_le_str(x * (1000 if "milliseconds" in f else 1)) for x in DEFAULT_BUCKETS]
                        hit = [x for x in dflt if matcher_ok(x, mm)] or regex_samples(mm[2], rng, n=3)
                        les += [x for x in hit if _le_float(x) is not None]
            if les:
                layout = sorted({x for x in les if _le_float(x) is not None} | {"+Inf"}, key=_le_float)
            else:
                mult = 1000 if "milliseconds" in f else 1
                layout = [_le_str(x * mult) for x in DEFAULT_BUCKETS] + ["+Inf"]
            finite = [_le_float(x) for x in layout if math.isfinite(_le_float(x)) and _le_float(x) > 0]
            meds = finite or [1.0]
            pos = [v for v in m.value_grid(True) if v > 0]
            self.hist[f[:-len("_bucket")]] = {
                "layout": layout, "rate": (rng.choice(pos), rng.choice(pos)),
                "median": (rng.choice(meds), rng.choice(meds)), "sigma": HIST_SIGMA}
        # Levels per family (or per template).
        self.levels = {}
        for f, info in sorted(self.fam.items()):
            if info["kind"] in ("gauge", "counter"):
                grid = m.value_grid(nonneg=info["kind"] == "counter")
                if LEVELS_PER == "template":
                    for t in info["templates"]:
                        self.levels[(f, t)] = (rng.choice(grid), rng.choice(grid))
                else:
                    lv = (rng.choice(grid), rng.choice(grid))
                    for t in info["templates"]:
                        self.levels[(f, t)] = lv

    # ---------------------------------------------------------------- series and values
    def _segments(self, kind, healthy, degraded, is_deg):
        f = self.f_idx
        if kind == "gauge":
            return [(0, healthy, 0.0)] + ([(f, degraded, 0.0)] if is_deg else [])
        # counter: per-second rate -> increase per step; continuous at the fault
        segs = [(0, 0.0, healthy * STEP)]
        if is_deg:
            segs.append((f, healthy * STEP * f, degraded * STEP))
        return segs

    def _hist_segments(self, base, part, le, is_deg):
        """Cumulative bucket/_count/_sum series of the replica's histogram as rate segments."""
        h = self.hist[base]
        s = h["sigma"]

        def per_obs(phase):
            med = h["median"][phase]
            if part == "bucket":
                return 1.0 if math.isinf(le) else _norm_cdf((math.log(le) - math.log(med)) / s) if le > 0 else 0.0
            if part == "count":
                return 1.0
            return med * math.exp(s * s / 2)  # _sum: mean latency per observation

        r0 = h["rate"][0] * per_obs(0) * STEP
        segs = [(0, 0.0, r0)]
        if is_deg:
            segs.append((self.f_idx, r0 * self.f_idx, h["rate"][1] * per_obs(1) * STEP))
        return segs

    def _build_series(self, rng):
        self._tcache = {}
        self.series = []
        seen = {}
        self.collisions = 0
        deg = set(self.degraded)
        for f, info in sorted(self.fam.items()):
            for t in info["templates"]:
                tmap = {}
                for mm in t:
                    tmap.setdefault(mm[0], []).append(mm)
                for r in range(self.R):
                    lab = {"__name__": f}
                    for tl in self.tlabels:
                        v = self.base[r][tl]
                        if tl in tmap and not all_ok(v, tmap[tl]):
                            ov = self._target_for_template(tl, tuple(tmap[tl]), rng)
                            if ov is not None:
                                v = ov[r]
                        if v != "":
                            lab[tl] = v
                    for d, dl in info["dlabels"].items():
                        v = dl["values"][dl["assign"][r]]
                        if d in tmap and not all_ok(v, tmap[d]):
                            key = ("d", f, t, d)
                            if key not in self._tcache:
                                vals = satisfying_values(tuple(tmap[d]), rng, n=1, default=v)
                                self._tcache[key] = vals[0] if vals else None
                                if not vals:
                                    self.unsat.append((d, tuple(tmap[d])))
                            if self._tcache[key] is not None:
                                v = self._tcache[key]
                        if v != "":
                            lab[d] = v
                    # labels a template constrains that are neither target nor data labels of this family
                    for d, ms in tmap.items():
                        if d in lab or d in self.tlabels or d == "le" or d in info["dlabels"]:
                            continue
                        vals = satisfying_values(tuple(ms), rng, n=1)
                        if vals and vals[0] != "":
                            lab[d] = vals[0]
                    is_deg = r in deg
                    kind = info["kind"]
                    if kind == "histogram":
                        base = f[:-len("_bucket")]
                        for les in self.hist[base]["layout"]:
                            bl = dict(lab, le=les)
                            self._add(seen, Series(bl, r, f, kind, self._hist_segments(
                                base, "bucket", _le_float(les), is_deg), le=_le_float(les)))
                        continue
                    if kind.startswith("hist_"):
                        base = f.rsplit("_", 1)[0]
                        segs = self._hist_segments(base, kind[5:], None, is_deg)
                    elif kind == "up":
                        segs = [(0, 1.0, 0.0)]
                    else:
                        h, d_ = self.levels[(f, t)]
                        segs = self._segments(kind, h, d_, is_deg)
                    self._add(seen, Series(lab, r, f, kind, segs))

    def _add(self, seen, s):
        k = key_of(s.labels)
        if k in seen:  # identical label sets are one series in Prometheus; the first owner keeps it
            self.collisions += 1
            return
        seen[k] = len(self.series)
        self.series.append(s)

    # ---------------------------------------------------------------- loss of the mode
    def _loss_plan(self, rng):
        """self.plan: series index -> ("stale",) | ("zero",) ; self.na: reason or None."""
        self.plan = {}
        self.na = None
        self.m3_choice = None
        deg = set(self.degraded)
        idx_deg = [i for i, s in enumerate(self.series) if s.replica in deg]
        if self.mode == "M1":
            for i in idx_deg:
                f = self.series[i].family
                if f == "up" or f in SCRAPE_ZERO_ON_FAIL:
                    self.plan[i] = ("zero",)
                elif f == "scrape_duration_seconds":
                    continue
                else:
                    self.plan[i] = ("stale",)
            return
        if self.mode == "M2":
            for i in idx_deg:
                self.plan[i] = ("stale",)
            return
        # M3: partial loss of the degraded replicas while up stays 1.
        read = self.model.read_families()
        selectable = [f for f in read if f not in SCRAPE_SYNTH]
        if not selectable:
            self.na = "no non-scrape family read"
            return
        if len(read) >= 2:
            cands = []
            if len(selectable) <= 12:
                for n in range(1, len(selectable) + 1):
                    for S in itertools.combinations(selectable, n):
                        if len(S) < len(read):
                            cands.append(S)
                S = rng.choice(cands) if cands else None
            else:
                S = None
                for _ in range(100):
                    S = tuple(f for f in selectable if rng.random() < 0.5)
                    if S and len(S) < len(read):
                        break
            if not S:
                self.na = "no strict subset of families"
                return
            self.m3_choice = {"families": list(S)}
            for i in idx_deg:
                if self.series[i].family in S:
                    self.plan[i] = ("stale",)
            return
        f = selectable[0]
        if self.fam[f]["kind"] == "histogram":
            med = self.hist[f[:-len("_bucket")]]["median"][1]
            lost = [i for i in idx_deg if self.series[i].family == f and self.series[i].le is not None
                    and self.series[i].le > med]
            kept = [i for i in idx_deg if self.series[i].family == f and i not in lost]
            if not lost or not kept:
                self.na = "histogram: no bucket split at the degraded median"
                return
            self.m3_choice = {"family": f, "buckets_above": med}
            for i in lost:
                self.plan[i] = ("stale",)
            return
        # one non-histogram family: the series of one data-label value
        by_rep = {}
        for i in idx_deg:
            if self.series[i].family == f:
                by_rep.setdefault(self.series[i].replica, []).append(i)
        varying = set()
        for r, lst in by_rep.items():
            if len(lst) < 2:
                continue
            names = set().union(*(self.series[i].labels.keys() for i in lst)) - set(self.tlabels) - {"__name__"}
            for d in names:
                if len({self.series[i].labels.get(d, "") for i in lst}) > 1:
                    varying.add(d)
        if not varying:
            self.na = "one series per replica"
            return
        d = rng.choice(sorted(varying))
        vals = sorted({self.series[i].labels.get(d, "") for r in by_rep for i in by_rep[r]})
        v = rng.choice(vals)
        self.m3_choice = {"family": f, "label": d, "value": v}
        for r, lst in by_rep.items():
            hit = [i for i in lst if self.series[i].labels.get(d, "") == v]
            if hit and len(hit) < len(lst):
                for i in hit:
                    self.plan[i] = ("stale",)
        if not self.plan:
            self.na = "data-label value covers all series of every degraded replica"

    def _owned_values(self):
        """Target-label values that only lost (degraded) replicas carry."""
        deg = set(self.degraded)
        lost_v, kept_v = set(), set()
        for s in self.series:
            vals = {v for k, v in s.labels.items() if k in self.tlabels}
            (lost_v if s.replica in deg else kept_v).update(vals)
        self.owned = sorted(lost_v - kept_v)

    # ---------------------------------------------------------------- promtool input
    def _encode(self, segs, stale_at=None, zero_from=None):
        end = self.n_end
        parts = []
        bounds = [s[0] for s in segs[1:]] + [end + 1]
        stop = end + 1
        if stale_at is not None:
            stop = stale_at
        if zero_from is not None:
            stop = zero_from
        for (start, a, b), nxt in zip(segs, bounds):
            last = min(nxt, stop) - 1
            if last < start:
                break
            parts.append(f"{fmt_num(a)}+{fmt_num(b)}x{last - start}")
        if stale_at is not None:
            parts.append("stale")
        if zero_from is not None:
            parts.append(f"0+0x{end - zero_from}")
        return " ".join(parts)

    def input_series(self, world):
        out = []
        for i, s in enumerate(self.series):
            act = self.plan.get(i) if world == "loss" else None
            if act is None:
                vals = self._encode(s.segments)
            elif act[0] == "stale":
                vals = self._encode(s.segments, stale_at=self.l_idx)
            else:
                vals = self._encode(s.segments, zero_from=self.l_idx)
            out.append({"series": series_string(s.labels), "values": vals})
        return out

    def sidecar(self):
        m = self.model
        return {
            "seed": self.seed, "rule_id": m.rule_id, "mode": self.mode, "j": self.j,
            "archetype": self.archetype, "R": self.R, "k": self.k, "degraded_replicas": self.degraded,
            "target_labels": list(self.tlabels), "replica_target_values": self.base,
            "owned_values_lost_only": self.owned,
            "families": {f: {"kind": i["kind"], "read": i["read"], "templates": [list(map(list, t)) for t in i["templates"]],
                             "data_labels": i["dlabels"]} for f, i in self.fam.items()},
            "levels": {f"{f}|{','.join('%s%s%s' % mm for mm in t)}": list(v) for (f, t), v in self.levels.items()},
            "histograms": self.hist,
            "timeline": {"T_f": T_F, "T_l": m.T_l, "T_end": m.T_end, "W": m.W, "for": m.for_s,
                         "keep_firing_for": m.kff_s, "checkpoints": len(m.checkpoints)},
            "loss": {"mode": self.mode, "na": self.na, "m3_choice": self.m3_choice,
                     "lost_series": [series_string(self.series[i].labels) + " " + a[0] for i, a in sorted(self.plan.items())]},
            "collisions": self.collisions, "unsatisfied_matchers": [[t, list(map(list, ms))] for t, ms in self.unsat],
            "notes": self.notes, "n_series": len(self.series),
        }


# =============================================================================================
# promtool files
def rule_file_yaml(model):
    rules = []
    for rr in model.rrs:
        r = {"record": rr["record"], "expr": rr["expr"]}
        if rr.get("labels"):
            r["labels"] = {str(k): _label_str(v) for k, v in rr["labels"].items()}
        rules.append(r)
    a = {"alert": ALERT_NAME, "expr": model.expr}
    if model.for_s > 0:
        a["for"] = fmt_duration(model.for_s)
    if model.kff_s > 0:
        a["keep_firing_for"] = fmt_duration(model.kff_s)
    if model.labels:
        a["labels"] = dict(model.labels)
    rules.append(a)
    return to_yaml({"groups": [{"name": "e3", "rules": rules}]}) + "\n"


def test_group(name, input_series, checkpoints, expected=None):
    """expected: optional {t: [labels-dict without alertname]} for assertive (witness) groups."""
    tests = []
    for t in checkpoints:
        exp = []
        if expected is not None:
            exp = [{"exp_labels": dict(sorted(lab.items()))} if lab else {} for lab in expected.get(t, [])]
        tests.append({"eval_time": fmt_duration(t), "alertname": ALERT_NAME, "exp_alerts": exp})
    return {"name": name, "interval": f"{STEP}s", "input_series": input_series, "alert_rule_test": tests}


def test_file_yaml(rule_file, groups):
    return to_yaml({"rule_files": [rule_file], "evaluation_interval": f"{STEP}s", "tests": groups}) + "\n"
