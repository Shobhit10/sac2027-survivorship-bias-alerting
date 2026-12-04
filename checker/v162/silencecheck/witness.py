"""Checker v1: witness generation and promtool confirmation (CHECKER_V1_SPEC.md).

For a rule that v0 classifies as L3, build synthetic inputs (K entities, one series per entity and
label template), a deletion (staleness markers on a strict subset of entities at t_loss) and check with
Prometheus' own engine (`promtool test rules`) that:
  1. control: the alert fires and stays firing to the end;
  2. hazard: after t_loss the alert is not firing, and an instance that fired just before t_loss is not
     tied to a deleted entity (otherwise the resolution is L2, not L3);
  3. input presence: absent(<each input selector>) is empty at the probe time;
  4. subtype: the pre-threshold expression has (L3a) or has not (L3b) a sample for that instance.
A rule is confirmed only if the final witness file passes promtool (exit code 0).
"""
from __future__ import annotations

import itertools
import json
import math
import os
import re
import shutil
from dataclasses import dataclass, field

import yaml

from .analyzer import Analyzer
from .config import CMP_OPS, DEFAULT_IDENTITY_LABELS, HISTOGRAM_FNS, SCRAPER_BOTH, SCRAPER_SYNTHETIC, SET_OPS
from .promtool_io import (compress, duration_min, fnum, full, nonmatching, parse_failures,
                          parse_labels, run_promtool, sample_regex)
from .tree import walk

F_START = 11          # fault starts (minute)
DEFAULT_LOSS = 30     # default t_loss
DEFAULT_END = 60
MAX_END = 3 * 1440    # longest timeline we generate (minutes)
MAX_CANDIDATES = 30
COUNTER_FNS = {"rate", "irate", "increase", "resets", "deriv", "delta", "idelta", "predict_linear",
               "changes"}
SLOPE_FNS = {"deriv", "delta", "idelta", "predict_linear"}
COUNTER_SUFFIXES = ("_total",)
GROUP_CONST = "g"
REASONS = ("regex", "time_function", "join_cardinality", "histogram", "threshold_from_series",
           "for_too_long", "search_exhausted", "parse", "other")


class Unsupported(Exception):
    def __init__(self, reason, detail=""):
        super().__init__(f"{reason}: {detail}")
        self.reason, self.detail = reason, detail


def strip(n):
    while n.kind == "paren":
        n = n.expr
    return n


def kids(n):
    k = n.kind
    if k in ("paren", "neg", "subq"):
        return [n.expr]
    if k == "matrix":
        return [n.sel]
    if k == "agg":
        return ([n.param] if n.param is not None else []) + [n.expr]
    if k == "bin":
        return [n.lhs, n.rhs]
    if k == "call":
        return list(n.args)
    return []


def walk_alert(n):
    """Walk the alert's own tree (recording-rule references are opaque)."""
    yield n
    for c in kids(n):
        yield from walk_alert(c)


def is_filter_cmp(n):
    return n.kind == "bin" and n.op in CMP_OPS and not n.return_bool


def _dur(seconds):
    s = int(round(seconds))
    return f"{s // 60}m" if s % 60 == 0 and s else f"{s}s"


def _sel_text(sel):
    body = ",".join(f"{l}{_MOP_TXT[op]}{json.dumps(v)}" for l, op, v in sel.matchers)
    return (sel.name or "") + "{" + body + "}"


_MOP_TXT = {"Equal": "=", "NotEqual": "!=", "Re": "=~", "NotRe": "!~"}


def render(n):
    """PromQL text of a converted (alert-level) node with correct string escaping.

    promql-parser's Display does not re-escape backslashes in matcher values, so its text is not always
    valid PromQL; recording-rule references are rendered as the selector the rule wrote."""
    k = n.kind
    if k == "num":
        v = n.val
        return "NaN" if v != v else ("Inf" if v == math.inf else ("-Inf" if v == -math.inf else fnum(v)))
    if k == "str":
        return json.dumps(n.val)
    if k == "sel":
        return _sel_text(n) + (f" offset {_dur(n.offset_s)}" if getattr(n, "offset_s", 0) else "")
    if k == "rec":
        return render(n.sel)
    if k == "matrix":
        sel = n.sel.sel if n.sel.kind == "rec" else n.sel
        off = getattr(sel, "offset_s", 0)
        return f"{_sel_text(sel)}[{_dur(n.range_s)}]" + (f" offset {_dur(off)}" if off else "")
    if k == "paren":
        return f"({render(n.expr)})"
    if k == "neg":
        return f"-({render(n.expr)})"
    if k == "call":
        return f"{n.fname}({', '.join(render(a) for a in n.args)})"
    if k == "agg":
        grp = f" {n.grouping[0]} ({', '.join(n.grouping[1])})" if n.grouping is not None else ""
        inner = (render(n.param) + ", " if n.param is not None else "") + render(n.expr)
        return f"{n.op}{grp} ({inner})"
    if k == "bin":
        mod = " bool" if n.return_bool else ""
        if n.matching is not None:
            mod += f" {n.matching[0]}({', '.join(n.matching[1])})"
        if n.card == "many_to_one":
            mod += f" group_left({', '.join(n.include)})"
        elif n.card == "one_to_many":
            mod += f" group_right({', '.join(n.include)})"
        return f"({render(n.lhs)}) {n.op}{mod} ({render(n.rhs)})"
    raise ValueError(f"cannot render {k}")


# =================================================================================== model =========
@dataclass
class Template:
    tid: int
    metric: str
    labels: dict           # without entity labels
    kind: str              # gauge | counter | slope | time | bucket | hcount | hsum
    leaves: set = field(default_factory=set)   # ids of matched leaf Sel nodes
    family: str | None = None
    le: str | None = None

    def series(self, entity_labels, eid, split_labels=(), bad=False, override=None):
        labs = dict(self.labels)
        for l in entity_labels:
            labs[l] = eid
        for l in split_labels:
            if l in labs:
                labs[l] = f"b{eid}" if bad else "a"
        if override:
            labs.update(override)
        if self.le is not None:
            labs["le"] = self.le
        body = ",".join(f"{k}={json.dumps(v)}" for k, v in sorted(labs.items()))
        return f"{self.metric}{{{body}}}"


class RuleModel:
    """Everything the generator needs about one rule."""

    def __init__(self, rule, index=None, identity=DEFAULT_IDENTITY_LABELS):
        self.rule = rule
        self.identity = frozenset(identity)
        self.an = Analyzer(identity, index)
        self.v0 = self.an.analyze(rule["expr"], rule.get("source_key"), rule.get("source_repo"),
                                  rule.get("file_path"))
        self.root, self.res, self.conv = self.an.last
        self.alert = "W" + str(rule.get("rule_id") or "rule")
        self.for_min = duration_min(rule.get("for")) or 0.0
        self.kff_min = duration_min(rule.get("keep_firing_for")) or 0.0
        self.parents = {}
        for n in walk_alert(self.root):
            for c in kids(n):
                self.parents[id(c)] = n
        self._collect_leaves()
        self._collect_labels()
        self._timeline()
        self._recording_defs()
        self._templates()
        self.scrape = ("scrape_failure_modelled" in (self.v0.get("domain_flags") or [])
                       and any(t.metric in SCRAPER_SYNTHETIC for t in self.templates))
        # the "one" side of a group_left/right matched without a pinning label must be unique per key: a variant
        # puts its series on one (never deleted) entity only
        leaf = set()
        for x in walk(self.root):
            if x.kind == "bin" and x.card in ("many_to_one", "one_to_many"):
                one = x.rhs if x.card == "many_to_one" else x.lhs
                if self.an._unpinned(x, self.an.av(one)):
                    for y in walk(one):
                        if y.kind == "sel":
                            leaf.add(id(y))
                        elif y.kind == "rec" and not y.defs:
                            leaf.add(id(y.sel))
        self.one_tids = frozenset(t.tid for t in self.templates if t.leaves and set(t.leaves) <= leaf)

    # --- leaves --------------------------------------------------------------------------------
    def _collect_leaves(self):
        self.leaves = []            # list of (Sel node, flags)
        self.leaf_extra = {}        # id(sel) -> matchers pushed down from recording-rule references
        self.has_time = False
        self.windows = [0.0]
        self.ranges = []
        extra_stack = [[]]

        def visit(n, flags):
            k = n.kind
            if k == "sel":
                self.leaves.append((n, flags))
                self.leaf_extra[id(n)] = list(extra_stack[-1])
                self.windows.append(getattr(n, "offset_s", 0.0) / 60.0)
                return
            if k == "rec":
                if n.defs:
                    for d in n.defs:
                        push = [(l, op, v) for (l, op, v) in n.sel.matchers
                                if l != "__name__" and l not in d.labels]
                        extra_stack.append(extra_stack[-1] + push)
                        visit(d.node, flags)
                        extra_stack.pop()
                else:
                    self.leaves.append((n.sel, flags | {"unresolved_rec"}))
                    self.leaf_extra[id(n.sel)] = list(extra_stack[-1])
                return
            if k == "matrix":
                self.windows.append(n.range_s / 60.0 + getattr(n.sel, "offset_s", 0.0) / 60.0
                                    if n.sel.kind == "sel" else n.range_s / 60.0)
                self.ranges.append(n.range_s)
                visit(n.sel, flags)
                return
            if k == "subq":
                self.windows.append(getattr(n, "range_s", 0.0) / 60.0)
            if k == "call":
                if n.fname in ("time", "timestamp"):
                    self.has_time = True
                f2 = flags | ({"counter"} if n.fname in COUNTER_FNS else set()) | \
                    ({"slope"} if n.fname in SLOPE_FNS else set()) | \
                    ({"hq"} if n.fname in HISTOGRAM_FNS else set())
                for a in n.args:
                    visit(a, f2)
                return
            if k == "bin" and n.op == "unless":
                visit(n.lhs, flags)
                if not any(is_filter_cmp(x) for x in walk(n.rhs)):
                    visit(n.rhs, (flags - {"time"}) | {"excl"})
                else:
                    visit(n.rhs, flags - {"time"})
                return
            if k == "bin" and n.op == "and":
                visit(n.lhs, flags)
                visit(n.rhs, flags - {"time"})   # gate operands do not carry the value
                return
            if k == "bin" and n.op == "-" and (self._has_time(n.lhs) or self._has_time(n.rhs)):
                visit(n.lhs, flags | ({"time"} if self._has_time(n.rhs) else set()))
                visit(n.rhs, flags | ({"time"} if self._has_time(n.lhs) else set()))
                return
            for c in kids(n):
                visit(c, flags)

        visit(self.root, frozenset())
        self.window_min = max(self.windows)
        # Prometheus 3 range selectors are left-open: rate() over a window shorter than two sample
        # intervals sees one sample and returns nothing, so short windows need a finer interval.
        self.step_s = 15 if (self.ranges and min(self.ranges) < 120) else 60

    @staticmethod
    def _has_time(n):
        return any(x.kind == "call" and x.fname in ("time", "timestamp") for x in walk(n))

    # --- labels ----------------------------------------------------------------------------------
    def _collect_labels(self):
        mentioned = set()
        primary = "instance"
        for n in walk(self.root):
            if n.kind == "agg" and n.grouping is not None:
                mentioned |= set(n.grouping[1])
                if n.grouping[0] == "without":
                    w = set(n.grouping[1]) & self.identity
                    if w and "instance" not in n.grouping[1]:
                        primary = sorted(w)[0]
            elif n.kind == "bin":
                if n.matching is not None:
                    mentioned |= set(n.matching[1])
                mentioned |= set(n.include)
        mentioned -= {"__name__", "le"}
        # D51: non-pinning identity labels (container, endpoint) are shared by several targets: constant
        nonpin = set(self.an.nonpin) - {primary}
        ident = (mentioned & self.identity) - nonpin
        if primary != "instance":
            wl = set()
            for n in walk(self.root):
                if n.kind == "agg" and n.grouping and n.grouping[0] == "without" and primary in n.grouping[1]:
                    wl |= set(n.grouping[1]) & self.identity
            ident = ident & wl
        self.entity_labels = sorted({primary} | ident)
        self.group_labels = sorted((mentioned - self.identity) | (mentioned & nonpin))
        matching = set()
        for n in walk(self.root):
            if n.kind == "bin" and n.matching is not None:
                matching |= set(n.matching[1])
        split = set()
        for outer in walk(self.root):
            if outer.kind != "agg":
                continue
            for inner in walk(outer.expr):
                if inner.kind == "agg" and inner.grouping and inner.grouping[0] == "by":
                    for l in inner.grouping[1]:
                        if outer.grouping is None or (outer.grouping[0] == "by" and l not in outer.grouping[1]) \
                                or (outer.grouping[0] == "without" and l in outer.grouping[1]):
                            split.add(l)
        self.split_labels = sorted(split - self.identity - matching - {"__name__", "le"})

    # --- timeline --------------------------------------------------------------------------------
    def _timeline(self):
        w = int(math.ceil(self.window_min))
        f = int(math.ceil(self.for_min))
        kff = int(math.ceil(self.kff_min))
        self.t_loss = max(DEFAULT_LOSS, F_START + f + w + 6)
        if self.has_time:
            # `time() - ts > thr` with positive timestamps needs time() > thr before t_loss
            need = 0.0
            for n in walk_alert(self.root):
                if not is_filter_cmp(n):
                    continue
                a, b = self.an.av(n.lhs), self.an.av(n.rhs)
                x, y = (n.rhs, a) if (a.is_scalar and not b.is_scalar) else (n.lhs, b)
                op = n.op if x is n.lhs else {">": "<", "<": ">", ">=": "<=", "<=": ">="}.get(n.op, n.op)
                # only `time() - ts > thr` needs time() itself to exceed thr (`ts - time() < thr` does not)
                if op in (">", ">=") and y.const and y.val is not None and y.val > 0 and self._has_time(x):
                    sc = value_scale(self, x)
                    if sc and math.isfinite(sc):
                        need = max(need, abs(y.val / sc) / 60.0)
            if need:
                self.t_loss = max(self.t_loss, int(math.ceil(need)) + f + w + 8)
                if self.t_loss + kff + w + 13 > MAX_END:
                    raise Unsupported("time_function", f"time threshold of {need:.0f} min exceeds the timeline")
        self.t_check = self.t_loss + kff + w + 3
        self.t_end = max(DEFAULT_END, self.t_check + 10)
        if self.t_end > MAX_END:
            if f > MAX_END / 2:
                raise Unsupported("for_too_long", f"for={self.rule.get('for')}")
            raise Unsupported("other", f"window/offset too long ({w} min)")
        span = self.t_end - F_START
        step = max(1, int(math.ceil(span / 150)))
        mins = set(range(F_START, self.t_end + 1, step))
        mins |= set(range(self.t_loss - 2, min(self.t_check + 1, self.t_end + 1)))
        mins |= {self.t_end, self.t_loss - 1, self.t_check}
        self.check_minutes = sorted(m for m in mins if F_START <= m <= self.t_end)

    # --- recording rules -------------------------------------------------------------------------
    def _recording_defs(self):
        order, seen = [], set()

        def visit(n):
            for c in kids(n):
                visit(c)
            if n.kind == "rec":
                for d in n.defs:
                    visit(d.node)
                    key = d.rule_id or (d.record, d.expr)
                    if key not in seen:
                        seen.add(key)
                        order.append(d)

        visit(self.root)
        self.rec_defs = order   # dependencies first

    # --- templates -------------------------------------------------------------------------------
    def _templates(self):
        self.leaf_flags = {}
        by_metric = {}
        for sel, flags in self.leaves:
            name = sel.name or self._name_from_matchers(sel)
            if name is None:
                raise Unsupported("regex", f"cannot generate a metric name for {sel.text()}")
            self.leaf_flags[id(sel)] = flags
            by_metric.setdefault(name, []).append(sel)
        self.leaf_by_id = {id(s): s for s, _ in self.leaves}
        self.templates = []
        self.hist = {}
        self.hist_params = {}
        self.hist_t = self._hist_threshold()
        bucket_bases = set()
        for name, sels in by_metric.items():
            if name.endswith("_bucket") and any(
                    ("hq" in self.leaf_flags[id(s)]) or any(l == "le" for l, _, _ in s.matchers)
                    or self._le_grouped() for s in sels):
                bucket_bases.add(name[: -len("_bucket")])
        for name, sels in sorted(by_metric.items()):
            base = None
            kind = "gauge"
            if name.endswith("_bucket") and name[:-7] in bucket_bases:
                base, kind = name[:-7], "bucket"
            elif name.endswith("_count") and name[:-6] in bucket_bases:
                base, kind = name[:-6], "hcount"
            elif name.endswith("_sum") and name[:-4] in bucket_bases:
                base, kind = name[:-4], "hsum"
            protos = {}
            for s in sels:
                labs = self._labels_for(s)
                key = tuple(sorted((k, v) for k, v in labs.items() if k != "le"))
                protos.setdefault(key, (labs, s))
            for key, (labs, s) in protos.items():
                flags = self.leaf_flags[id(s)]
                if kind == "bucket":
                    self._les(base, sels)
                    les, v_fast, v_slow = self.hist_les(base, self.hist_t)
                    self.hist_params[base] = (les, v_fast, v_slow)
                    for le in sorted(les, key=lambda x: math.inf if x == "+Inf" else float(x)):
                        self._add_template(name, {k: v for k, v in labs.items() if k != "le"}, "bucket",
                                           base, le)
                    continue
                k2 = kind
                if kind == "gauge":
                    if "time" in flags:
                        k2 = "time"
                    elif "slope" in flags:
                        k2 = "slope"
                    elif "counter" in flags or name.endswith(COUNTER_SUFFIXES):
                        k2 = "counter"
                self._add_template(name, labs, k2, base, None)
        # histogram consistency: every label set of a family gets its full bucket set and, if the rule
        # reads them, its _count/_sum series, so that _count == bucket{le="+Inf"} per label set
        for base in bucket_bases:
            fam = [t for t in self.templates if t.family == base]
            label_sets = []
            for t in fam:
                if t.labels not in label_sets:
                    label_sets.append(dict(t.labels))
            les = self.hist_params.get(base, (None,))[0]
            for labs in label_sets:
                if les:
                    for le in sorted(les, key=lambda x: math.inf if x == "+Inf" else float(x)):
                        self._add_template(base + "_bucket", labs, "bucket", base, le)
                for suffix, kind in (("_count", "hcount"), ("_sum", "hsum")):
                    if (base + suffix) in by_metric:
                        self._add_template(base + suffix, labs, kind, base, None)
        # leaf -> template matching
        for t in self.templates:
            full_labels = dict(t.labels)
            for l in self.entity_labels:
                full_labels[l] = "e1"
            if t.le is not None:
                full_labels["le"] = t.le
            for sel, _ in self.leaves:
                if self._matches(sel, t.metric, full_labels):
                    t.leaves.add(id(sel))
        for sel, flags in self.leaves:
            if not any(id(sel) in t.leaves for t in self.templates):
                raise Unsupported("regex", f"no generated series matches {sel.text()}")
        self.hist_bases = bucket_bases

    def _hist_threshold(self):
        for n in walk_alert(self.root):
            if not is_filter_cmp(n):
                continue
            a, b = self.an.av(n.lhs), self.an.av(n.rhs)
            x, y = (n.rhs, a) if (a.is_scalar and not b.is_scalar) else (n.lhs, b)
            if y.const and y.val is not None and any(
                    z.kind == "call" and z.fname in HISTOGRAM_FNS for z in walk(x)):
                return y.val
        return None

    def _le_grouped(self):
        return any(n.kind == "agg" and n.grouping and "le" in n.grouping[1] for n in walk(self.root))

    def _add_template(self, metric, labels, kind, family, le):
        for t in self.templates:
            if t.metric == metric and t.labels == labels and t.le == le:
                return t
        t = Template(len(self.templates), metric, dict(labels), kind, family=family, le=le)
        self.templates.append(t)
        return t

    def _name_from_matchers(self, sel):
        for l, op, v in sel.matchers:
            if l == "__name__":
                if op == "Equal":
                    return v
                if op == "Re":
                    return sample_regex(v)
        return None

    def _labels_for(self, sel):
        labs = {g: GROUP_CONST for g in self.group_labels}
        for l, op, v in list(sel.matchers) + self.leaf_extra.get(id(sel), []):
            if l == "__name__":
                continue
            if l in self.entity_labels:
                if not self._entity_ok(op, v):
                    raise Unsupported("regex", f"matcher on entity label {l}{op}{v!r}")
                continue
            cur = labs.get(l)
            if op == "Equal":
                if v == "":
                    labs.pop(l, None)
                else:
                    labs[l] = v
            elif op == "NotEqual":
                if cur is not None and cur != v:
                    continue
                if v == "" or cur == v:
                    labs[l] = "x1" if v != "x1" else "x2"
            elif op == "Re":
                if cur is not None and full(v, cur):
                    continue
                if cur is None and full(v, ""):
                    continue
                s = sample_regex(v, avoid=("",))
                if s is None:
                    raise Unsupported("regex", f"{l}=~{v!r}")
                labs[l] = s
            elif op == "NotRe":
                if cur is not None and full(v, cur) is False:
                    continue
                if cur is None and full(v, "") is False:
                    continue
                s = nonmatching(v)
                if s is None:
                    raise Unsupported("regex", f"{l}!~{v!r}")
                labs[l] = s
        return labs

    def _entity_ok(self, op, v):
        return all(self._mop(op, v, f"e{i}") for i in range(1, 9))

    @staticmethod
    def _mop(op, v, val):
        if op == "Equal":
            return val == v
        if op == "NotEqual":
            return val != v
        if op == "Re":
            return bool(full(v, val))
        if op == "NotRe":
            return full(v, val) is False
        return False

    def _matches(self, sel, metric, labels):
        name_ok = (sel.name == metric) if sel.name else True
        if not name_ok:
            return False
        for l, op, v in list(sel.matchers) + self.leaf_extra.get(id(sel), []):
            val = metric if l == "__name__" else labels.get(l, "")
            if not self._mop(op, v, val):
                return False
        return True

    def _les(self, base, sels):
        les = set()
        for s in sels:
            for l, op, v in s.matchers:
                if l == "le":
                    if op == "Equal":
                        les.add(v)
                    elif op == "Re":
                        x = sample_regex(v, avoid=("",))
                        if x is not None:
                            les.add(x)
        self.hist.setdefault(base, {})["matcher_les"] = sorted(les)
        return les  # completed per candidate (depends on the threshold) in hist_les()

    def hist_les(self, base, t):
        fin = []
        for x in self.hist.get(base, {}).get("matcher_les", []):
            try:
                v = float(x)
                if math.isfinite(v):
                    fin.append(v)
            except ValueError:
                pass
        if t is not None and t > 0:
            v_fast, v_slow = t / 10.0, 10.0 * t
            ladder = [t / 10.0, t / 2.0, t, 2 * t, 10 * t]
        elif fin:
            v_fast, v_slow = min(fin) / 2.0, max(fin) * 2.0
            ladder = [v_fast, v_slow]
        else:
            v_fast, v_slow = 0.05, 10.0
            ladder = [0.05, 0.1, 1, 5, 10]
        les = {fnum(x) for x in ladder} | set(self.hist.get(base, {}).get("matcher_les", [])) | {"+Inf"}
        return les, v_fast, v_slow

    # --- pre-threshold & input selectors ---------------------------------------------------------
    def pre_node(self, target):
        n = strip(self.root)
        while True:
            if n.kind == "rec" and len(n.defs) == 1:
                n = strip(n.defs[0].node)      # D56: the comparison can sit inside the recording rule
                continue
            if n.kind == "bin" and n.op in ("and", "unless"):
                n = strip(n.lhs)
                continue
            if n.kind == "bin" and n.op == "or":
                n = strip(n.rhs) if self._contains(n.rhs, target) else strip(n.lhs)
                continue
            if is_filter_cmp(n):
                a = self.an.av(n.lhs)
                n = strip(n.rhs) if (a.is_scalar and not self.an.av(n.rhs).is_scalar) else strip(n.lhs)
                return n
            return n

    def _contains(self, sub, target):
        return any(x is target for x in walk_alert(sub))

    def input_selectors(self):
        out = []
        for sel, flags in self.leaves:
            if "excl" in flags:
                continue
            body = ",".join(f"{l}{_MOP[op]}{json.dumps(v)}" for l, op, v in sel.matchers)
            txt = (sel.name or "") + "{" + body + "}"
            if txt not in out:
                out.append(txt)
        return out


_MOP = {"Equal": "=", "NotEqual": "!=", "Re": "=~", "NotRe": "!~"}


# =================================================================================== polarity ======
class Polarity:
    """Sign of each leaf's influence on a value: +1/-1, ('eq', c), ('ne', c), '?' or 'free'."""

    def __init__(self, model):
        self.m = model
        self.out = {}

    def add(self, sel, c):
        self.out.setdefault(id(sel), set()).add(c)

    def sg(self, n):
        a = self.m.an.av(n)
        return -1 if (a.const and a.val is not None and a.val < 0) else 1

    def pol(self, n, s):
        k = n.kind
        if k == "paren":
            return self.pol(n.expr, s)
        if k == "neg":
            return self.pol(n.expr, -s if s in (1, -1) else s)
        if k == "sel":
            return self.add(n, s)
        if k == "rec":
            if n.defs:
                for d in n.defs:
                    self.pol(d.node, s)
            else:
                self.add(n.sel, s)
            return
        if k == "matrix":
            return self.pol(n.sel, s)
        if k == "subq":
            return self.pol(n.expr, s)
        if k in ("num", "str"):
            return
        if k == "agg":
            if n.op in ("count", "group", "count_values"):
                return self.member(n.expr, s)
            if n.op in ("stddev", "stdvar"):
                return self.pol(n.expr, "?")
            return self.pol(n.expr, s)
        if k == "call":
            f = n.fname
            if f in ("absent", "absent_over_time", "timestamp", "time", "pi"):
                return
            if f in ("abs", "sgn") or f.startswith(("sin", "cos", "tan", "asin", "acos", "atan")) \
                    or f in ("day_of_month", "day_of_week", "day_of_year", "days_in_month", "hour",
                             "minute", "month", "year"):
                for a in n.args:
                    if a.kind not in ("num", "str"):
                        self.pol(a, "?")
                return
            if f in HISTOGRAM_FNS:
                return self.pol(n.args[-1], s)
            for a in n.args:
                if a.kind not in ("num", "str") and not self.m.an.av(a).is_scalar:
                    self.pol(a, s)
            return
        if k == "bin":
            op = n.op
            if op == "and":
                self.pol(n.lhs, s)
                return self.member(n.rhs, 1)
            if op == "unless":
                return self.pol(n.lhs, s)
            if op == "or":
                self.pol(n.lhs, s)
                return self.pol(n.rhs, s)
            if op in CMP_OPS:
                if n.return_bool:
                    o = 1 if op in (">", ">=") else (-1 if op in ("<", "<=") else None)
                    if o is None and s in (1, -1) and self._bool_eq(n, s):
                        return
                    if o is None or s not in (1, -1):
                        self.pol(n.lhs, "?")
                        return self.pol(n.rhs, "?")
                    self.pol(n.lhs, s * o)
                    return self.pol(n.rhs, -s * o)
                a = self.m.an.av(n.lhs)
                value = n.rhs if a.is_scalar else n.lhs
                self.pol(value, s)
                return self.member(n, s)
            if op == "+":
                self.pol(n.lhs, s)
                return self.pol(n.rhs, s)
            if op == "-":
                self.pol(n.lhs, s)
                return self.pol(n.rhs, -s if s in (1, -1) else s)
            if op == "*":
                self.pol(n.lhs, s * self.sg(n.rhs) if s in (1, -1) else s)
                return self.pol(n.rhs, s * self.sg(n.lhs) if s in (1, -1) else s)
            if op == "/":
                self.pol(n.lhs, s * self.sg(n.rhs) if s in (1, -1) else s)
                return self.pol(n.rhs, -s * self.sg(n.lhs) if s in (1, -1) else s)
            self.pol(n.lhs, "?")
            return self.pol(n.rhs, "?")

    def member(self, n, s):
        """Leaves that decide whether elements exist (count/group contexts, filters)."""
        k = n.kind
        if k == "paren":
            return self.member(n.expr, s)
        if k in ("sel",):
            return self.add(n, "free")
        if k == "rec":
            if n.defs:
                for d in n.defs:
                    self.member(d.node, s)
            else:
                self.add(n.sel, "free")
            return
        if k in ("matrix", "subq", "neg"):
            return self.member(n.sel if k == "matrix" else n.expr, s)
        if k == "call":
            for a in n.args:
                if a.kind not in ("num", "str"):
                    self.member(a, s)
            return
        if k == "agg":
            return self.member(n.expr, s)
        if k == "bin":
            op = n.op
            if op in CMP_OPS and not n.return_bool:
                a, b = self.m.an.av(n.lhs), self.m.an.av(n.rhs)
                if a.is_scalar and not b.is_scalar:
                    value, thr, opn = n.rhs, a, {">": "<", "<": ">", ">=": "<=", "<=": ">=", "==": "==",
                                                  "!=": "!="}[op]
                else:
                    value, thr, opn = n.lhs, b, op
                if s not in (1, -1):
                    self.pol(value, "?")
                elif opn in (">", ">="):
                    self.pol(value, s)
                elif opn in ("<", "<="):
                    self.pol(value, -s)
                else:
                    leaf = self._direct_leaf(value)
                    if leaf is not None and thr.const and thr.val is not None:
                        c = thr.val
                        want_eq = (s == 1) == (opn == "==")
                        self.add(leaf, ("eq", c) if want_eq else ("ne", c))
                    else:
                        self.pol(value, "?")
                if not thr.const:
                    self.pol(n.rhs if value is n.lhs else n.lhs,
                             (-s if opn in (">", ">=") else s) if s in (1, -1) else "?")
                return
            if op == "unless":
                self.member(n.lhs, s)
                return self.member(n.rhs, -s if s in (1, -1) else s)
            self.member(n.lhs, s)
            return self.member(n.rhs, s)

    def _bool_eq(self, n, s):
        """`x == bool c` / `x != bool c` on a direct leaf: the value rises when x equals (differs from) c,
        so the leaf gets an ('eq', c) / ('ne', c) role, as for the filter form (D46)."""
        a, b = self.m.an.av(n.lhs), self.m.an.av(n.rhs)
        value, thr = (n.rhs, a) if (a.is_scalar and not b.is_scalar) else (n.lhs, b)
        leaf = self._direct_leaf(value)
        if leaf is None or not thr.const or thr.val is None:
            return False
        want_eq = (s == 1) == (n.op == "==")
        self.add(leaf, ("eq", thr.val) if want_eq else ("ne", thr.val))
        return True

    def _direct_leaf(self, n):
        n = strip(n)
        while n.kind in ("call", "matrix", "rec"):
            if n.kind == "call":
                vec = [a for a in n.args if a.kind not in ("num", "str")]
                if len(vec) != 1:
                    return None
                n = strip(vec[0])
            elif n.kind == "matrix":
                n = n.sel
            else:
                if n.defs:
                    return None
                return n.sel
        return n if n.kind == "sel" else None


def combine(cs):
    """Combine the constraints of the leaves a template matches into one base role."""
    eqs = [c for c in cs if isinstance(c, tuple) and c[0] == "eq"]
    nes = [c for c in cs if isinstance(c, tuple) and c[0] == "ne"]
    signs = {c for c in cs if c in (1, -1)}
    if eqs:
        return eqs[0]
    if nes:
        return nes[0]
    if signs == {1}:
        return ("sig", 1)
    if signs == {-1}:
        return ("sig", -1)
    if signs == {1, -1}:
        return ("mixed",)
    if "?" in cs:
        return ("unknown",)
    return ("free",)


# =================================================================================== targets =======
@dataclass
class Target:
    node: object
    kind: str            # cmp | agg
    gate: str | None     # None | and | unless
    cls: str
    subtypes: set
    v: int = 1           # violation orientation of the target value
    t: float | None = None
    X: object = None
    Y: object = None
    path: list = field(default_factory=list)  # [(setop node, side)] from root
    partners: tuple = ()  # D47: (matching node, partner side) pairs from v0's hazard


def output_targets(model):
    """Generic targets: filter comparisons on the output path and pooled aggregations used as output."""
    out = []

    def visit(n, under_cmp, gate):
        n0 = n
        n = strip(n)
        k = n.kind
        if k == "bin" and n.op in SET_OPS:
            visit(n.lhs, under_cmp, gate)
            visit(n.rhs, False, n.op if n.op != "or" else gate)
            return
        if is_filter_cmp(n):
            out.append(Target(n, "cmp", gate, "H3", set()))
            for side in (n.lhs, n.rhs):
                if not model.an.av(side).is_scalar:
                    visit(side, True, gate)
            return
        if k == "bin":
            for side in (n.lhs, n.rhs):
                if not model.an.av(side).is_scalar:
                    visit(side, under_cmp, gate)
            return
        if k == "agg" and not under_cmp:
            if model.an.av(n).pooled:
                out.append(Target(n, "agg", gate, "H3", set()))
            visit(n.expr, False, gate)
            return
        if k == "call" and n.args and not under_cmp:
            for a in n.args:
                if a.kind not in ("num", "str"):
                    visit(a, under_cmp, gate)
        _ = n0

    visit(model.root, False, None)
    return out


def build_targets(model, use_v0=True):
    targets = []
    seen = set()
    if use_v0:
        by_node = {}
        for h in model.res.hazards:
            if h.node is None:
                continue
            if h.node.kind != "agg" and not is_filter_cmp(strip(h.node)):
                continue    # D47 join/gate hazards on non-comparison nodes: generic targets cover them
            if id(h.node) in by_node:
                by_node[id(h.node)].subtypes |= set(h.subtypes)
                by_node[id(h.node)].partners += tuple(h.partners)
                continue
            seen.add(id(h.node))
            kind = "agg" if h.node.kind == "agg" else "cmp"
            tg = Target(h.node, kind, h.gate, h.cls, set(h.subtypes), partners=tuple(h.partners))
            by_node[id(h.node)] = tg
            targets.append(tg)
    for t in output_targets(model):
        if id(t.node) not in seen:
            seen.add(id(t.node))
            targets.append(t)
    for t in targets:
        _finish_target(model, t)
    return targets


def _finish_target(model, t, flip_unless=True):
    # path from root to target through set operators
    path, n = [], t.node
    while id(n) in model.parents:
        p = model.parents[id(n)]
        if p.kind == "bin" and p.op in SET_OPS:
            path.append((p, "lhs" if p.lhs is n else "rhs"))
        n = p
    t.path = list(reversed(path))
    if t.kind == "cmp":
        n = t.node
        a, b = model.an.av(n.lhs), model.an.av(n.rhs)
        if a.is_scalar and not b.is_scalar:
            t.X, t.Y = n.rhs, n.lhs
            op = {">": "<", "<": ">", ">=": "<=", "<=": ">=", "==": "==", "!=": "!="}[n.op]
        else:
            t.X, t.Y, op = n.lhs, n.rhs, n.op
        t.op = op
        t.v = -1 if op in ("<", "<=") else 1
        y = model.an.av(t.Y)
        t.t = y.val if (y.const and y.val is not None) else None
        t.y_vector = not y.is_scalar and not y.const
        if flip_unless and (t.gate == "unless" or any(p.op == "unless" and side == "rhs" for p, side in t.path)):
            t.v = -t.v          # B must be absent in the control and appear after the deletion
    else:
        t.op, t.v, t.t, t.y_vector = None, 1, None, False


def count_bound(model, cmp_node):
    """K needed for `count(...) >= c` / `> c` to hold in the control."""
    n = cmp_node
    a, b = model.an.av(n.lhs), model.an.av(n.rhs)
    if a.is_scalar and not b.is_scalar:
        x, y, op = n.rhs, a, {">": "<", "<": ">", ">=": "<=", "<=": ">=", "==": "==", "!=": "!="}[n.op]
    else:
        x, y, op = n.lhs, b, n.op
    x = strip(x)
    if x.kind == "agg" and x.op == "count" and y.const and y.val is not None and op in (">", ">="):
        c = y.val
        k = int(math.floor(c)) + 1 if op == ">" else int(math.ceil(c))
        if 2 <= k <= 64:
            return k
    return None


# =================================================================================== candidates ====
@dataclass
class Candidate:
    idx: int
    target: Target
    K: int
    nbad: int
    ndel: int
    variant: int
    mag: tuple
    roles: dict          # tid -> role
    hist_slow_bad: dict  # family -> bool
    split: bool = False  # vary model.split_labels between bad and good entities
    desc: str = ""
    partner: frozenset = frozenset()   # D47: templates present only on the deleted entities
    spare: tuple = ()                  # D47: (label, value) of a spare entity that keeps them present
    scrape: bool = False               # D52: the loss is a scrape failure (`up` and scrape_* keep reporting)
    single: frozenset = frozenset()    # templates present only on the last (never deleted) entity


def magnitudes(t, counters):
    """(lo, hi) leaf levels. All levels are >= 0 (v0 §3 domain; D46): a negative threshold is reached
    through subtraction or a negative factor, never through negative samples."""
    if t is None:
        ms = [(0.0, 1.0), (0.0, 10.0), (0.0, 100.0), (0.5, 5.0)]
    elif t == 0:
        ms = [(0.0, 1.0), (0.5, 5.0), (0.0, 10.0), (0.0, 100.0), (1.0, 10.0)]
    else:
        a = abs(t)
        ms = [(0.0, 10 * a), (0.0, 2 * a), (0.0, 100 * a), (a / 10, 10 * a), (0.0, 1000 * a), (a / 2, 2 * a),
              (0.0, 10000 * a)]
    if counters:
        for p in [(0.0, 1.0), (0.0, 10.0), (0.0, 100.0), (0.0, 1000.0)]:
            if p not in ms:
                ms.append(p)
    return ms


def value_scale(model, n):
    """Product of constant factors between a value and its leaves (x*100, x/65280, increase over w)."""
    n = strip(n)
    k = n.kind
    if k == "bin" and n.op in ("*", "/"):
        a, b = model.an.av(n.lhs), model.an.av(n.rhs)
        if b.const and b.val not in (None, 0.0) and not a.const:
            return value_scale(model, n.lhs) * (b.val if n.op == "*" else 1.0 / b.val)
        if a.const and a.val not in (None, 0.0) and not b.const and n.op == "*":
            return a.val * value_scale(model, n.rhs)
        return 1.0
    if k == "bin" and n.op in ("+", "-"):
        a = model.an.av(n.lhs)
        return value_scale(model, n.rhs if a.const else n.lhs)
    if k == "agg" and n.op in ("sum", "max", "min", "avg"):
        return value_scale(model, n.expr)
    if k == "call" and n.args:
        arg = [a for a in n.args if a.kind not in ("num", "str")]
        if not arg:
            return 1.0
        sc = value_scale(model, arg[0])
        if n.fname == "increase" and arg[0].kind == "matrix":
            sc *= arg[0].range_s
        return sc
    if k in ("matrix",):
        return value_scale(model, n.sel)
    return 1.0


def target_mags(model, tg, counters):
    base = magnitudes(tg.t, counters)
    if tg.kind != "cmp" or tg.t in (None, 0.0):
        return base
    sc = value_scale(model, tg.X)
    if sc in (0.0, 1.0) or not math.isfinite(sc):
        return base
    alt = magnitudes(tg.t / sc, counters)
    out = []
    for a, b in itertools.zip_longest(base, alt):
        for m in (a, b):
            if m is not None and m not in out:
                out.append(m)
    return out[:10]


def target_roles(model, target):
    """Base role per template for the target's value (before variants)."""
    P = Polarity(model)
    if target.kind == "cmp":
        # bad entities push the target value towards its violated side (orientation v)
        P.pol(target.X, target.v)
        if target.y_vector:
            P.pol(target.Y, -target.v)
    else:
        P.pol(target.node, 1)
    roles = {}
    for tpl in model.templates:
        cs = set()
        for lid in tpl.leaves:
            cs |= P.out.get(lid, set())
        if cs:
            roles[tpl.tid] = combine(cs)
    return roles


def context_roles(model, target):
    """Uniform roles for leaves outside the target (gates must hold, siblings must stay quiet)."""
    roles = {}
    for node, side in target.path:
        other = node.rhs if side == "lhs" else node.lhs
        if node.op == "and":
            want = "bad"
        elif node.op == "unless":
            want = "bad" if side == "rhs" else "good"
        else:
            want = "good"
        comps = [x for x in output_targets_from(model, other) if x.kind == "cmp"]
        if node.op == "unless" and side == "lhs" and not comps:
            for tpl in model.templates:
                if all("excl" in model.leaf_flags.get(l, ()) for l in tpl.leaves):
                    roles.setdefault(tpl.tid, ("omit",))
            continue
        for c in comps:
            _finish_target(model, c, flip_unless=False)
            P = Polarity(model)
            P.pol(c.X, c.v)
            if c.y_vector:
                P.pol(c.Y, -c.v)
            lo, hi = target_mags(model, c, False)[0]
            for tpl in model.templates:
                cs = set()
                for lid in tpl.leaves:
                    cs |= P.out.get(lid, set())
                if not cs:
                    continue
                r = combine(cs)
                if c.op in ("==", "!=") and c.t is not None and r[0] in ("sig", "mixed", "unknown"):
                    holds_ = (want == "bad") == (c.op == "==")
                    roles.setdefault(tpl.tid, ("fix", c.t if holds_ else c.t + 1.0))
                    continue
                fv = _fixed_value(r, 1, want, lo, hi)
                if fv is not None:
                    roles.setdefault(tpl.tid, ("fix", fv))
    return roles


def output_targets_from(model, sub):
    saved = model.root
    try:
        model.root = sub
        return output_targets(model)
    finally:
        model.root = saved


def _fixed_value(r, v, want, lo, hi):
    if r[0] == "eq":
        return r[1] if want == "bad" else (0.0 if r[1] != 0 else 1.0)
    if r[0] == "ne":
        return (0.0 if r[1] != 0 else 1.0) if want == "bad" else r[1]
    if r[0] == "free":
        return None
    s = r[1] if r[0] == "sig" else 1
    eff = s * v * (1 if want == "bad" else -1)
    return hi if eff > 0 else lo


def variants(base):
    """Role assignments: 0 primary, 1 flipped, 2/3 alternative choice for mixed polarity."""
    def conv(r, flip, mixed_sign):
        if r[0] == "sig":
            return ("sig", -r[1] if flip else r[1])
        if r[0] == "mixed":
            s = mixed_sign
            return ("sig", -s if flip else s)
        if r[0] == "unknown":
            return ("sig", -1 if flip else 1)
        if r[0] == "eq":
            return ("ne", r[1]) if flip else r
        if r[0] == "ne":
            return ("eq", r[1]) if flip else r
        return r
    out = []
    has_mixed = any(r[0] == "mixed" for r in base.values())
    combos = [(False, 1), (True, 1)] + ([(False, -1), (True, -1)] if has_mixed else [])
    for flip, ms in combos:
        roles = {tid: conv(r, flip, ms) for tid, r in base.items()}
        if roles not in [o[1] for o in out]:
            out.append((flip, roles))
    # one-sided variants: leaves pushing one way are held neutral, so a pooled ratio is not capped at
    # (#bad / #good) and can exceed thresholds above 1
    prim = out[0][1] if out else {}
    signs = {r[1] for r in prim.values() if r[0] == "sig"}
    if signs == {1, -1}:
        for keep in (1, -1):
            roles = {tid: (r if r[0] != "sig" or r[1] == keep else ("free",)) for tid, r in prim.items()}
            if roles not in [o[1] for o in out]:
                out.append((False, roles))
    return out


def plans(Ks, prefer_partial):
    out = []
    for K in Ks:
        full_ = [(K, 1, 1)] + ([(K, K - 1, K - 1)] if K - 1 > 1 else [])
        part = []
        if K >= 3:
            part += [(K, K - 1, K - 2), (K, K - 1, 1)]
        if K >= 4:
            part.append((K, 2, 1))
        seq = (part + full_) if prefer_partial else (full_ + part)
        for p in seq:
            if p not in out and p[2] >= 1 and p[2] < p[0] and p[1] >= p[2]:
                out.append(p)
    return out


def generate_candidates(model, targets, max_n=MAX_CANDIDATES, partial_first=True):
    per_target = []
    counters = any(t.kind in ("counter", "slope") for t in model.templates)
    for ti, tg in enumerate(targets):
        k_req = []
        for node, side in tg.path:
            if node.op == "and":
                other = node.rhs if side == "lhs" else node.lhs
                for c in output_targets_from(model, other):
                    if c.kind == "cmp":
                        kb = count_bound(model, c.node)
                        if kb:
                            k_req.append(kb)
        kb_t = count_bound(model, tg.node) if tg.kind == "cmp" else None
        if kb_t:
            k_req.append(kb_t)
        k0 = max([3] + k_req)
        Ks = [k0] + [k for k in (2, 3, 4) + tuple(k_req) if k != k0 and k >= max(k_req or [2])]
        Ks = list(dict.fromkeys(Ks))
        prefer_partial = partial_first and ("L3a" in tg.subtypes and "L3b" in tg.subtypes)
        base = target_roles(model, tg)
        ctx = context_roles(model, tg)
        vs = variants(base)
        if model.split_labels:   # count-of-groups shapes need a label that differs between entities
            vs = [(f, r, sp) for (f, r) in vs for sp in (False, True)]
        else:
            vs = [(f, r, False) for (f, r) in vs]
        mags = target_mags(model, tg, counters)
        ptids, spare = partner_setup(model, tg)
        # D52: rules whose `up`/`scrape_*` series move under a scrape failure also get scrape-failure plans
        scr = (False, True) if model.scrape else (False,)
        sgl = (False, True) if model.one_tids else (False,)
        items = []
        for pi, pl in enumerate(plans(Ks, prefer_partial)):
            for vi, (flip, roles, sp) in enumerate(vs):
                for mi, mag in enumerate(mags):
                    for sc in scr:
                        for sg in sgl:
                            items.append((pi + vi + mi + (1 if ptids else 0), pi, vi, mi, pl, flip, roles, mag,
                                          sp, False, sc, sg))
        if ptids:
            # D47: the partner exists only on the deleted entity; survivors are faulty and lose it
            pplans = [p for p in plans(Ks, False) if p[1] > p[2]] + [p for p in plans(Ks, False) if p[1] <= p[2]]
            for pi, pl in enumerate(pplans):
                for vi, (flip, roles, sp) in enumerate(vs):
                    for mi, mag in enumerate(mags):
                        items.append((pi + vi + mi, pi, vi, mi, pl, flip, roles, mag, sp, True, False, False))
        items.sort(key=lambda x: x[:4])
        per_target.append((ti, tg, ctx, items, ptids, spare))
    merged = []
    for ti, tg, ctx, items, ptids, spare in per_target:
        for it in items:
            merged.append((it[0], ti, it, tg, ctx, ptids, spare))
    merged.sort(key=lambda x: (x[0], x[1], x[2][1], x[2][2], x[2][3]))
    cands = []
    for rank, ti, it, tg, ctx, ptids, spare in merged:
        if len(cands) >= max_n:
            break
        _, pi, vi, mi, (K, nbad, ndel), flip, roles, mag, sp, po, sc, sg = it
        full_roles = dict(ctx)
        for tid, r in roles.items():
            if r[0] != "free" or tid not in full_roles:
                full_roles[tid] = r
        if not in_domain(model, full_roles, mag):
            continue
        hsb = {}
        for base_ in model.hist_bases:
            slow = tg.v > 0 if tg.kind == "cmp" else True
            hsb[base_] = (not slow) if flip else slow
        cands.append(Candidate(len(cands), tg, K, nbad, ndel, vi, mag, full_roles, hsb, split=sp,
                               desc=f"target={_short(tg)} | K={K} bad={nbad} deleted={ndel} variant={vi}"
                                    f"{' split' if sp else ''} mag=({fnum(mag[0])},{fnum(mag[1])})"
                                    f"{' partner-on-deleted' if po else ''}{' scrape-failure' if sc else ''}"
                                    f"{' one-side-single' if sg else ''}",
                               partner=ptids if po else frozenset(), spare=spare if po else (), scrape=sc,
                               single=model.one_tids if sg else frozenset()))
    return cands


def partner_setup(model, tg):
    """D47: templates of the unpinned partner side, and a spare entity whose different match key keeps
    the partner's selectors non-empty after the deletion (input presence)."""
    if not tg.partners:
        return frozenset(), ()
    leafids = set()
    for _, side in tg.partners:
        for x in walk(side):
            if x.kind == "sel":
                leafids.add(id(x))
            elif x.kind == "rec" and not x.defs:
                leafids.add(id(x.sel))
    ptids = frozenset(t.tid for t in model.templates if t.leaves and set(t.leaves) <= leafids)
    if not ptids:
        return frozenset(), ()
    tpls = [t for t in model.templates if t.tid in ptids]
    for node, _ in tg.partners:
        m = node.matching
        if m is not None and m[0] == "on":
            labs = [l for l in m[1] if l in model.group_labels]
        elif m is not None and m[0] == "ignoring":
            labs = [l for l in model.group_labels if l not in m[1]]
        else:
            labs = list(model.group_labels)     # plain matching (e.g. an `or` substitution, D53): any key label
        for l in labs:
            if all(t.labels.get(l) == "g" for t in tpls):
                return ptids, ((l, "h"),)
    return ptids, ()


def _short(tg):
    src = getattr(tg.node, "src", None) or tg.kind
    return (src[:80] + "...") if len(src) > 80 else src


def in_domain(model, roles, mag):
    """D46: every gauge level and counter rate of a candidate is >= 0 (so counters never decrease).
    Timestamp offsets and histogram templates are exempt (generated positive/monotone by construction)."""
    kinds = {t.tid: t.kind for t in model.templates}
    for tid, r in roles.items():
        if kinds.get(tid) in ("time", "bucket", "hcount", "hsum"):
            continue
        for x in role_values(r, mag, kinds.get(tid)):
            if x is not None and x < 0:
                return False
    return True


# =================================================================================== series ========
def role_values(role, mag, kind):
    """(bad, good) level for a role; None = neutral."""
    lo, hi = mag
    r = role[0]
    if r == "sig":
        return (hi, lo) if role[1] > 0 else (lo, hi)
    if r == "eq":
        c = role[1]
        return (c, 0.0 if c != 0 else 1.0)
    if r == "ne":
        c = role[1]
        return (0.0 if c != 0 else 1.0, c)
    if r == "fix":
        v = role[1]
        return (v, v)
    return (None, None)


def series_values(model, tpl, cand, bad, deleted):
    """Values per sample (sample interval model.step_s) for one template and entity."""
    step = model.step_s
    n_samples = int(model.t_end * 60 // step)
    loss_i = int(model.t_loss * 60 // step)
    role = cand.roles.get(tpl.tid, ("free",))
    if role[0] == "omit":
        return None
    hist = tpl.kind in ("bucket", "hcount", "hsum")
    if hist:
        slow_bad = cand.hist_slow_bad.get(tpl.family, True)
        les, v_fast, v_slow = model.hist_params.get(tpl.family) or model.hist_les(tpl.family, model.hist_t)
    else:
        b, g = role_values(role, cand.mag, tpl.kind)
        M = max(abs(cand.mag[0]), abs(cand.mag[1]), 60.0)
    vals, c = [], 0.0
    synth = cand.scrape and deleted and tpl.metric in SCRAPER_SYNTHETIC
    for i in range(n_samples + 1):
        if synth and i >= loss_i:
            # D52: scrape failure: the target stays discovered; `up`/scrape_* report 0, duration keeps its value
            vals.append(vals[-1] if (tpl.metric in SCRAPER_BOTH and vals) else 0.0)
            continue
        if deleted and i == loss_i:
            vals.append("stale")
            continue
        if deleted and i > loss_i:
            vals.append(None)
            continue
        t_min = i * step / 60.0
        faulty = bad and t_min >= F_START
        if hist:
            if i > 0:
                slow = slow_bad if faulty else (not slow_bad)
                obs = v_slow if slow else v_fast
                per_s = 1.0
                if tpl.kind == "bucket":
                    le = math.inf if tpl.le == "+Inf" else float(tpl.le)
                    inc = per_s * step if obs <= le else 0.0
                elif tpl.kind == "hcount":
                    inc = per_s * step
                else:
                    inc = per_s * step * obs
                c += inc
            vals.append(c)
            continue
        lvl = b if faulty else g
        if lvl is None:
            lvl = 1.0
        if tpl.kind == "gauge":
            vals.append(float(lvl))
        elif tpl.kind in ("counter", "slope"):
            if i > 0:
                c += step * float(lvl)
            vals.append(c)
        elif tpl.kind == "time":
            if role[0] == "sig" and b != g:
                off = M if lvl == max(b, g) else -M
            elif role[0] == "fix":
                off = float(lvl)
            else:
                off = 0.0
            # timestamps are positive: an "old" timestamp is clipped at the epoch start
            vals.append(max(1.0, 60.0 * t_min + off))
        else:
            vals.append(float(lvl))
    return vals


def all_series(model, cand, control):
    out = []
    split = model.split_labels if cand.split else ()
    for i in range(1, cand.K + 1):
        eid = f"e{i}"
        bad = i <= cand.nbad
        deleted = (not control) and i <= cand.ndel
        for tpl in model.templates:
            if tpl.tid in cand.partner and i > cand.ndel:
                continue
            if tpl.tid in cand.single and i != cand.K:
                continue
            tb = True if tpl.tid in cand.single else bad    # the shared one side carries the fault values
            v = series_values(model, tpl, cand, tb, deleted)
            if v is None:
                continue
            out.append({"series": tpl.series(model.entity_labels, eid, split, bad), "values": compress(v)})
    if cand.spare:
        for tpl in model.templates:
            if tpl.tid in cand.partner:
                # the spare key must not fire on its own (it can be an output, e.g. an `or` branch, D53)
                v = series_values(model, tpl, cand, False, False)
                if v is not None:
                    out.append({"series": tpl.series(model.entity_labels, "es", split, True,
                                                     override=dict(cand.spare)),
                                "values": compress(v)})
    return out


# =================================================================================== files =========
def rules_doc(model):
    rules = []
    for d in model.rec_defs:
        r = {"record": d.record, "expr": d.expr}
        if d.labels:
            r["labels"] = {k: str(v) for k, v in d.labels.items()}
        rules.append(r)
    a = {"alert": model.alert, "expr": model.rule["expr"]}
    if model.rule.get("for"):
        a["for"] = str(model.rule["for"])
    if model.rule.get("keep_firing_for"):
        a["keep_firing_for"] = str(model.rule["keep_firing_for"])
    rules.append(a)
    return {"groups": [{"name": "witness", "rules": rules}]}


def dump(doc, path):
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        yaml.safe_dump(doc, fh, sort_keys=False, default_flow_style=False, width=10 ** 9, allow_unicode=True)


def search_doc(model, cands, rules_name):
    tests = []
    for c in cands:
        for control in (True, False):
            tests.append({
                "name": f"c{c.idx}_{'ctl' if control else 'haz'}",
                "interval": f"{model.step_s}s",
                "input_series": all_series(model, c, control),
                "alert_rule_test": [{"eval_time": f"{m}m", "alertname": model.alert, "exp_alerts": []}
                                    for m in model.check_minutes],
            })
    return {"rule_files": [rules_name], "evaluation_interval": "1m", "tests": tests}


def states_from(alerts, test, alert, minutes):
    return {m: alerts.get((test, alert, m), []) for m in minutes}


def evaluate(model, c, st_ctl, st_haz):
    """Check criteria 1-2 (+ L3 instance) on parsed states. Returns (ok, info)."""
    mins = model.check_minutes
    firing_ctl = [m for m in mins if st_ctl[m]]
    if not firing_ctl:
        return False, "control never fires"
    f0 = firing_ctl[0]
    if f0 >= model.t_loss - 1 or any(not st_ctl[m] for m in mins if m >= f0):
        return False, "control does not stay firing"
    pre = st_haz.get(model.t_loss - 1, [])
    if not pre:
        return False, "hazard not firing before t_loss"
    after = [m for m in mins if m >= model.t_check]
    if any(st_haz[m] for m in after):
        return False, "hazard still firing after t_loss"
    deleted = {f"e{i}" for i in range(1, c.ndel + 1)}
    l3 = [labs for labs in pre if not (set(labs.values()) & deleted)]
    if not l3:
        return False, "only instances of deleted entities resolved (L2)"
    t_res = None
    for m in mins:
        if m >= model.t_loss and all(not st_haz[x] for x in mins if x >= m):
            t_res = m
            break
    return True, {"f0": f0, "t_resolve": t_res, "l3_instance": l3[0]}


def witness_tests(model, c, st_ctl, st_haz, f0, exprs):
    def checks(st):
        out = []
        for m in model.check_minutes:
            if m < f0:
                continue
            exp = [{"exp_labels": {k: v for k, v in sorted(l.items()) if k != "alertname"}} for l in st[m]]
            out.append({"eval_time": f"{m}m", "alertname": model.alert, "exp_alerts": exp})
        return out
    ctl = {"name": "control", "interval": f"{model.step_s}s", "input_series": all_series(model, c, True),
           "alert_rule_test": checks(st_ctl)}
    haz = {"name": "hazard", "interval": f"{model.step_s}s", "input_series": all_series(model, c, False),
           "alert_rule_test": checks(st_haz)}
    if exprs:
        haz["promql_expr_test"] = exprs
    return [ctl, haz]


# =================================================================================== driver ========
def witness_rule(rule, index=None, workdir=None, outdir=None, identity=DEFAULT_IDENTITY_LABELS,
                 use_v0=True, max_candidates=MAX_CANDIDATES, keep=False):
    rid = rule.get("rule_id") or "rule"
    res = {"rule_id": rid, "source": rule.get("source_key"), "alert_name": rule.get("alert_name"),
           "confirmed": False, "observed_subtype": None, "entities_deleted": [], "t_resolve": None,
           "attempts": 0, "reason_unconfirmed": None, "reason_detail": None}
    try:
        model = RuleModel(rule, index, identity)
    except Unsupported as u:
        res.update(reason_unconfirmed=u.reason, reason_detail=u.detail)
        return res
    except Exception as exc:  # pragma: no cover
        res.update(reason_unconfirmed="parse", reason_detail=f"{type(exc).__name__}: {exc}")
        return res
    v0 = model.v0
    res.update(v0_level=v0["level"], v0_classes=v0["classes"], v0_subtype=v0["l3_subtype"],
               timeline={"fault": F_START, "t_loss": model.t_loss, "t_check": model.t_check,
                         "end": model.t_end})
    try:
        targets = build_targets(model, use_v0=use_v0)
        if not targets:
            res.update(reason_unconfirmed="other", reason_detail="no comparison or pooled output to target")
            return res
        cands = generate_candidates(model, targets, max_candidates)
    except Unsupported as u:
        res.update(reason_unconfirmed=u.reason, reason_detail=u.detail)
        return res
    if not cands:
        res.update(reason_unconfirmed="search_exhausted", reason_detail="no candidates")
        return res
    work = os.path.join(workdir, rid)
    os.makedirs(work, exist_ok=True)
    rules_name = "rules.yml"
    dump(rules_doc(model), os.path.join(work, rules_name))
    fails, tried, outs = {}, 0, []
    batches = [("search.yml", cands)]
    pno = 0
    while pno < len(batches):
        fname, batch = batches[pno]
        pno += 1
        dump(search_doc(model, batch, rules_name), os.path.join(work, fname))
        code, out = run_promtool(fname, work)
        alerts, _, other = parse_failures(out)
        bad_run = (code == -1 and out == "TIMEOUT") or code not in (0, 1) or _load_error(out, alerts)
        if pno == 1:
            res["attempts"] = len(batch)
            if code == -1 and out == "TIMEOUT":
                res.update(reason_unconfirmed="other", reason_detail="promtool timeout (900 s) on the search file")
                _cleanup(work, keep)
                return res
            if bad_run:
                res.update(reason_unconfirmed="parse", reason_detail=_first_error(out))
                _cleanup(work, keep)
                return res
        elif bad_run:
            break           # an unusable second pass keeps the first pass's diagnosis
        outs.append(out)
        for c in batch:
            st_c = states_from(alerts, f"c{c.idx}_ctl", model.alert, model.check_minutes)
            st_h = states_from(alerts, f"c{c.idx}_haz", model.alert, model.check_minutes)
            ok, info = evaluate(model, c, st_c, st_h)
            if not ok:
                fails[info] = fails.get(info, 0) + 1
                continue
            fin = _finalize(model, c, st_c, st_h, info, work, rules_name, outdir)
            if fin.get("confirmed"):
                res.update(fin)
                res["attempts"] = tried + c.idx + 1
                res["candidates_in_search"] = tried + len(batch)
                res["search_pass"] = pno
                res["candidate"] = c.desc
                res["target_class"] = c.target.cls
                res["target_gate"] = c.target.gate
                _cleanup(work, keep)
                return res
            fails[fin.get("why", "final replay failed")] = fails.get(fin.get("why", "final replay failed"), 0) + 1
        tried += len(batch)
        if pno == 1:
            alt = second_pass_candidates(model, targets, max_candidates, {c.desc for c in batch})
            if alt:
                batches.append(("search2.yml", alt))
    res["attempts"] = tried
    reason, detail = _diagnose(model, targets, fails, "\n".join(outs))
    res.update(reason_unconfirmed=reason, reason_detail=detail, candidate_failures=fails)
    _cleanup(work, keep)
    return res


def second_pass_candidates(model, targets, max_n, tried):
    """D65: the plan order is a heuristic. A target predicted L3a+L3b tries partial deletions first, so under the
    MAX_CANDIDATES cap some full-first candidates are never tried. When the first search finds no witness, the
    full-first order (the order used for single-subtype targets) is searched as well, without the candidates
    already tried. Targets with a single predicted subtype have the same order in both passes: no second pass."""
    if not any("L3a" in t.subtypes and "L3b" in t.subtypes for t in targets):
        return []
    alt = [c for c in generate_candidates(model, targets, max_n, partial_first=False) if c.desc not in tried]
    for i, c in enumerate(alt):
        c.idx = i
    return alt


def _finalize(model, c, st_c, st_h, info, work, rules_name, outdir):
    pre = model.pre_node(c.target.node)
    try:
        pre_txt = render(pre)
    except Exception:
        pre_txt = getattr(pre, "src", None)
    sels = model.input_selectors()
    exprs = []
    tags = {}
    if pre_txt:
        tags["pre"] = f"{pre_txt} # __wq0__"
        exprs.append({"expr": tags["pre"], "eval_time": f"{model.t_check}m", "exp_samples": []})
    for i, s in enumerate(sels, 1):
        e = f"absent({s}) # __wq{i}__"
        tags[f"sel{i}"] = e
        exprs.append({"expr": e, "eval_time": f"{model.t_check}m", "exp_samples": []})
    probe = {"rule_files": [rules_name], "evaluation_interval": "1m",
             "tests": [{"name": "probe", "interval": f"{model.step_s}s", "input_series": all_series(model, c, False),
                        "promql_expr_test": exprs}]}
    dump(probe, os.path.join(work, "probe.yml"))
    code, out = run_promtool("probe.yml", work)
    _, got, _ = parse_failures(out)
    by_tag = {}
    for (expr, minute), samples in got.items():
        m = re.search(r"__wq(\d+)__", expr)
        if m:
            by_tag[int(m.group(1))] = samples
    missing = [sels[i - 1] for i in range(1, len(sels) + 1) if by_tag.get(i)]
    if missing:
        return {"confirmed": False, "why": "input selector absent after deletion"}
    pre_samples = by_tag.get(0, []) if pre_txt else []
    inst = {k: v for k, v in info["l3_instance"].items() if k != "alertname"}
    observed = "L3b"
    for labs, _ in pre_samples:
        pl = {k: v for k, v in parse_labels(labs).items() if k != "__name__"}
        if pl == inst:
            observed = "L3a"
            break
    final_exprs = [{"expr": tags[f"sel{i}"], "eval_time": f"{model.t_check}m", "exp_samples": []}
                   for i in range(1, len(sels) + 1)]
    if pre_txt:
        finite = all(_finite(v) for _, v in pre_samples)
        if finite:
            final_exprs.append({"expr": tags["pre"], "eval_time": f"{model.t_check}m",
                                "exp_samples": [{"labels": l, "value": float(v)} for l, v in pre_samples]})
        else:
            final_exprs.append({"expr": f"count({pre_txt}) # __wq0c__", "eval_time": f"{model.t_check}m",
                                "exp_samples": [{"labels": "{}", "value": float(len(pre_samples))}]})
    doc = {"rule_files": [rules_name], "evaluation_interval": "1m",
           "tests": witness_tests(model, c, st_c, st_h, info["f0"], final_exprs)}
    dump(doc, os.path.join(work, "witness.yml"))
    code, out = run_promtool("witness.yml", work)
    if code != 0:
        return {"confirmed": False, "why": "final witness file did not pass promtool"}
    wfile = None
    if outdir:
        os.makedirs(outdir, exist_ok=True)
        rid = model.rule.get("rule_id") or "rule"
        rn = f"{rid}.rules.yml"
        doc["rule_files"] = [rn]
        header = (f"# Witness for {model.rule.get('alert_name')} ({rid}); replay: promtool test rules {rid}.yml\n"
                  f"# Alert renamed to {model.alert}; labels/annotations dropped. Candidate: {c.desc}\n")
        shutil.copyfile(os.path.join(work, rules_name), os.path.join(outdir, rn))
        wfile = os.path.join(outdir, f"{rid}.yml")
        with open(wfile, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(header)
            yaml.safe_dump(doc, fh, sort_keys=False, default_flow_style=False, width=10 ** 9, allow_unicode=True)
        code2, out2 = run_promtool(f"{rid}.yml", outdir)
        if code2 != 0:
            return {"confirmed": False, "why": "witness artifact did not replay"}
    return {"confirmed": True, "observed_subtype": observed,
            "entities_deleted": [f"e{i}" for i in range(1, c.ndel + 1)], "K": c.K,
            "entities_bad": [f"e{i}" for i in range(1, c.nbad + 1)],
            "t_loss": model.t_loss, "t_resolve": info["t_resolve"], "first_firing": info["f0"],
            "pre_expr": pre_txt, "pre_samples": [[l, v] for l, v in pre_samples],
            "l3_instance": inst, "witness_file": wfile, "promtool_exit": 0,
            "values": _values_desc(model, c)}


def _values_desc(model, c):
    out = []
    for tpl in model.templates:
        role = c.roles.get(tpl.tid, ("free",))
        if tpl.kind in ("bucket", "hcount", "hsum"):
            out.append(f"{tpl.metric}{{le={tpl.le}}}: histogram, bad={'slow' if c.hist_slow_bad.get(tpl.family, True) else 'fast'}")
            continue
        b, g = role_values(role, c.mag, tpl.kind)
        unit = "/s" if tpl.kind in ("counter", "slope") else ""
        out.append(f"{tpl.series(model.entity_labels, 'e*')} [{tpl.kind}] bad={fnum(b) if b is not None else '1'}{unit} "
                   f"good={fnum(g) if g is not None else '1'}{unit}")
    return out


def _finite(v):
    try:
        return math.isfinite(float(v))
    except ValueError:
        return False


def _load_error(out, alerts):
    low = out.lower()
    return (not alerts) and ("could not" in low or "error" in low or "parse" in low) and "failed" in low


def _first_error(out):
    for line in out.splitlines():
        if any(w in line.lower() for w in ("error", "could not", "parse", "invalid")):
            return line.strip()[:300]
    return out.strip()[:300]


def _diagnose(model, targets, fails, out):
    detail = "; ".join(f"{k}: {v}" for k, v in sorted(fails.items(), key=lambda x: -x[1]))
    low = out.lower()
    if "many-to-many" in low or "duplicate series" in low or "multiple matches" in low:
        return "join_cardinality", detail
    if model.has_time:
        return "time_function", detail
    if _risky_join(model):
        return "join_cardinality", detail
    if model.hist_bases:
        return "histogram", detail
    if any(t.kind == "cmp" and t.y_vector for t in targets[:1]):
        return "threshold_from_series", detail
    if any("unresolved_rec" in f for _, f in model.leaves):
        return "other", "unresolved recording-rule name treated as a raw series; " + detail
    return "search_exhausted", detail


def _risky_join(model):
    ent = set(model.entity_labels)
    for n in walk_alert(model.root):
        if n.kind == "bin" and n.op not in SET_OPS and n.matching is not None:
            a, b = model.an.av(n.lhs), model.an.av(n.rhs)
            if a.is_scalar or b.is_scalar:
                continue
            labs = set(n.matching[1])
            keeps_entity = (labs & ent) if n.matching[0] == "on" else not (labs & ent)
            one = b if n.card in ("one_to_one", "many_to_one") else a
            if not keeps_entity and one.ids:
                return True
    return False


def _cleanup(work, keep):
    if not keep:
        shutil.rmtree(work, ignore_errors=True)

