"""Mechanical (execution-based) hazard search for real alerting rules (Task G-mech, Paper S).

For one rule (alert expression + the recording rules it references, from the frozen corpus), draw seeded synthetic
worlds inside a pre-registered bound (PREREG.md §2), evaluate each world with the Prometheus 3.15.0 engine (the fuzz
oracle, `checker/fuzz/oracle`) in a control world and a loss world, and decide with the fuzz harness's property code
(`checker/fuzz/prop.py` + `support.py`, FORMAL_MODEL §2) whether a firing alert key is resolved, post-drain, by a
hidden partial loss (level L3 on the value path = tier A). A world that shows such a hazard is exported to a promtool
rule-unit test that uses the ORIGINAL rule text, and the rule counts as HAZARD-WITNESSED only if promtool 3.15.0
passes it.

Independence: nothing here imports or calls the checker (`checker/silencecheck`), and no annotator label is read. The fuzz
harness modules are imported read-only (they are the oracle-side property of the T2 holdouts, not the checker).
"""
from __future__ import annotations

import hashlib
import json
import math
import random
import re
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
FUZZ = HERE.parents[1] / "checker" / "fuzz"
sys.path.insert(0, str(FUZZ))

import promql_parser as pp  # noqa: E402

import promtool_export as PE  # noqa: E402
from gen import Case, Target, wstar  # noqa: E402
from oracle_client import by_step, case_json, run_batch  # noqa: E402
from prop import Plan, check  # noqa: E402
from promql_ast import Agg, Bin, Call, MSel, Num, Paren, Rec, RecDef, Sel, render, walk  # noqa: E402
from support import Support, series_lost  # noqa: E402

# ------------------------------------------------------------------------------- pre-registered bound ---
PREREG_SEED = "gmech-20261013"
EXT = False      # amendment A2 switch (run_mech.py --ext); False reproduces the pre-registered bound exactly
K_CHOICES = (2, 3, 4, 5, 6)                 # contributors (scrape targets) per world: <= 6
PINNING = ("instance", "pod", "node", "kubernetes_node", "nodename", "host", "hostname", "target",
           "job_instance", "pod_name")       # declared default schema (checker/silencecheck/config.py, C1b)
SCHEMAS = {"default": PINNING, "instance_only": ("instance",)}
GAUGE_BASE = (0, 0.5, 1, 2, 5, 10, 50, 100, 1000)
RATE_BASE = (0, 0.01, 0.1, 0.5, 1, 2, 10, 100)
LE = ("0.001", "0.01", "0.1", "0.5", "1", "2.5", "5", "10", "60", "100", "1000", "10000", "100000", "+Inf")
COUNTER_FNS = {"rate", "irate", "increase", "resets"}
RAMP_FNS = {"deriv", "delta", "idelta", "predict_linear", "changes", "double_exponential_smoothing",
            "holt_winters"}
SYNTH = {"up": "up", "scrape_samples_scraped": "zero", "scrape_samples_post_metric_relabeling": "zero",
         "scrape_series_added": "zero", "scrape_body_size_bytes": "zero"}


class OutOfModel(Exception):
    def __init__(self, reason, detail=""):
        super().__init__(f"{reason}: {detail}")
        self.reason, self.detail = reason, detail


# ------------------------------------------------------------------------------------- conversion ---
_MOP = {"MatchOp.Equal": "=", "MatchOp.NotEqual": "!=", "MatchOp.Re": "=~", "MatchOp.NotRe": "!~"}


def _secs(td):
    if td is None:
        return 0
    s = td.total_seconds()
    if s < 0:
        raise OutOfModel("negative_offset")
    if s != int(s):
        raise OutOfModel("subsecond_duration")
    return int(s)


def pp_children(node):
    t = type(node).__name__
    if t == "BinaryExpr":
        return [node.lhs, node.rhs]
    if t == "AggregateExpr":
        return ([node.param] if node.param is not None else []) + [node.expr]
    if t == "Call":
        return list(node.args)
    if t in ("ParenExpr", "UnaryExpr", "SubqueryExpr"):
        return [node.expr]
    if t == "MatrixSelector":
        return [node.vector_selector]
    return []


def pp_walk(node):
    yield node
    for c in pp_children(node):
        yield from pp_walk(c)


def convert(node, recnames):
    """promql_parser AST -> fuzz promql_ast (checker/fuzz/promql_ast.py). Raises OutOfModel outside the grammar."""
    t = type(node).__name__
    if t == "ParenExpr":
        return Paren(convert(node.expr, recnames))
    if t == "NumberLiteral":
        return Num(float(node.val))
    if t == "StringLiteral":
        raise OutOfModel("string_literal")
    if t == "UnaryExpr":
        return Paren(Bin("-", Num(0.0), convert(node.expr, recnames)))
    if t == "VectorSelector":
        if getattr(node, "at", None) is not None:
            raise OutOfModel("at_modifier")
        ms = []
        for m in node.matchers.matchers:
            if m.name == "__name__":
                raise OutOfModel("name_matcher")
            ms.append((m.name, _MOP[repr(m.op)], m.value))
        if not node.name:
            raise OutOfModel("name_matcher")
        off = _secs(node.offset)
        return (Rec if node.name in recnames else Sel)(node.name, tuple(ms), off)
    if t == "MatrixSelector":
        return MSel(convert(node.vector_selector, recnames), _secs(node.range))
    if t == "SubqueryExpr":
        raise OutOfModel("subquery")
    if t == "Call":
        fn = node.func.name
        if fn in ("label_replace", "label_join", "info", "sort_by_label", "sort_by_label_desc"):
            raise OutOfModel("label_function", fn)
        return Call(fn, tuple(convert(a, recnames) for a in node.args))
    if t == "AggregateExpr":
        op = str(node.op)
        if node.param is not None:
            raise OutOfModel("aggregation_with_parameter", op)
        md = node.modifier
        if md is None:
            return Agg(op, None, (), convert(node.expr, recnames))
        return Agg(op, "by" if "By" in repr(md.type) else "without", tuple(md.labels), convert(node.expr, recnames))
    if t == "BinaryExpr":
        op = str(node.op)
        m = node.modifier
        bool_, match, group = False, None, None
        if m is not None:
            bool_ = bool(m.return_bool)
            fv = getattr(m, "fill_values", None)
            if fv is not None and any(getattr(fv, a, None) is not None for a in ("lhs", "rhs")):
                raise OutOfModel("fill_modifier")
            if m.matching is not None:
                match = ("on" if "Include" in repr(m.matching.type) else "ignoring", tuple(m.matching.labels))
            card = repr(m.card)
            if "ManyToOne" in card:
                group = ("left", tuple(m.group_labels or ()))
            elif "OneToMany" in card:
                group = ("right", tuple(m.group_labels or ()))
        return Bin(op, convert(node.lhs, recnames), convert(node.rhs, recnames), bool_, match, group)
    raise OutOfModel("node_type", t)


def _names(node):
    return {x.name for x in pp_walk(node) if type(x).__name__ == "VectorSelector" and x.name}


class RuleSpec:
    """A rule with its recording-rule closure, converted to the fuzz AST, plus the facts the world builder needs."""

    def __init__(self, rule, recindex):
        self.rule = rule
        self.rid = rule["rule_id"]
        self.text = rule["expr"]
        self.recs_text = []          # [(record, expr text, labels dict)] in dependency order
        try:
            root = pp.parse(self.text)
        except Exception as exc:
            raise OutOfModel("parse_error", str(exc)[:200])
        defs, order, seen = {}, [], set()

        def visit(names, depth=0):
            if depth > 8:
                raise OutOfModel("recording_depth")
            for nm in sorted(names):
                if nm in seen:
                    continue
                scope, ds = recindex.lookup(nm, rule)
                if not ds:
                    if ":" in nm:
                        raise OutOfModel("undefined_recording_rule", nm)
                    continue
                keys = {(d["expr"].strip(), json.dumps(d.get("labels") or {}, sort_keys=True)) for d in ds}
                if len(keys) > 1:
                    raise OutOfModel("multiple_recording_definitions", nm)
                d = ds[0]
                seen.add(nm)
                try:
                    ast = pp.parse(d["expr"])
                except Exception as exc:
                    raise OutOfModel("recording_parse_error", f"{nm}: {exc}"[:200])
                defs[nm] = (d, ast)
                visit(_names(ast), depth + 1)
                order.append(nm)
        visit(_names(root))
        recnames = set(defs)
        self.recs = {}
        for nm in order:
            d, ast = defs[nm]
            labels = tuple(sorted((d.get("labels") or {}).items()))
            self.recs[nm] = RecDef(nm, convert(ast, recnames), labels)
            self.recs_text.append((nm, d["expr"], dict(d.get("labels") or {})))
        self.expr = convert(root, recnames)
        self.text_rendered = render(self.expr)
        self._analyse()

    def _analyse(self):
        roots = [self.expr] + [d.expr for d in self.recs.values()]
        self.sels = [x for r in roots for x in walk(r) if x.kind == "sel"]
        if not self.sels:
            raise OutOfModel("no_raw_selector")
        self.kind, self.ranges, self.consts = {}, [], set()
        self.fam_struct = {}
        rank = {"gauge": 0, "ramp": 1, "counter": 2, "bucket": 3}

        def mark(n, ctx, labs, seen_recs):
            k = n.kind
            if k == "paren":
                return mark(n.expr, ctx, labs, seen_recs)
            if k == "call":
                for a in n.args:
                    mark(a, ctx | {n.fn}, labs, seen_recs)
                return
            if k == "msel":
                self.ranges.append(n.rng)
                return mark(n.inner, ctx, labs, seen_recs)
            if k == "rec":
                if n.name in self.recs and n.name not in seen_recs:
                    mark(self.recs[n.name].expr, ctx, labs | {l for l, op, v in n.matchers}, seen_recs | {n.name})
                return
            if k == "sel":
                if n.name.endswith("_bucket") and "histogram_quantile" in ctx:
                    new = "bucket"
                elif ctx & COUNTER_FNS:
                    new = "counter"
                elif ctx & RAMP_FNS:
                    new = "ramp"
                else:
                    new = "gauge"
                cur = self.kind.get(n.name, "gauge")
                self.kind[n.name] = new if rank[new] > rank[cur] else cur
                self.fam_struct.setdefault(n.name, set()).update(labs)
                return
            if k == "num":
                if math.isfinite(n.v):
                    self.consts.add(abs(n.v))
                return
            if k == "agg":
                return mark(n.expr, ctx, labs | set(n.labels), seen_recs)
            if k == "bin":
                ml = set(n.match[1]) if n.match else set()
                inc = set(n.group[1]) if n.group else set()
                lhs_l, rhs_l = labs | ml, labs | ml
                if n.group and n.group[0] == "left":
                    rhs_l = rhs_l | inc
                elif n.group:
                    lhs_l = lhs_l | inc
                mark(n.lhs, ctx, lhs_l, seen_recs)
                mark(n.rhs, ctx, rhs_l, seen_recs)
        mark(self.expr, frozenset(), set(), frozenset())
        for r in self.recs.values():          # definitions reached only through range selectors etc.
            mark(r.expr, frozenset(), set(), frozenset({r.name}))
        self.families = sorted({s.name for s in self.sels})
        if EXT:                               # amendment A2 (post-hoc, disclosed): constant folding + time() floor
            def cval(n):
                if n.kind == "num":
                    return n.v
                if n.kind == "paren":
                    return cval(n.expr)
                if n.kind == "bin" and n.op in ("+", "-", "*", "/", "^", "%"):
                    a, b = cval(n.lhs), cval(n.rhs)
                    if a is None or b is None:
                        return None
                    try:
                        if n.op == "+":
                            return a + b
                        if n.op == "-":
                            return a - b
                        if n.op == "*":
                            return a * b
                        if n.op == "/":
                            return a / b if b else None
                        if n.op == "^":
                            return float(a) ** b
                        return math.fmod(a, b) if b else None
                    except (OverflowError, ValueError, ZeroDivisionError):
                        return None
                return None

            def scale(n):
                """Product of constant factors between a value and its selectors (x / 1024 / 1024 -> 1/1048576)."""
                if n.kind == "paren":
                    return scale(n.expr)
                if n.kind == "bin" and n.op in ("*", "/"):
                    a, b = cval(n.lhs), cval(n.rhs)
                    if b is not None and a is None and b != 0:
                        s = scale(n.lhs)
                        return None if s is None else (s * b if n.op == "*" else s / b)
                    if a is not None and b is None and n.op == "*":
                        s = scale(n.rhs)
                        return None if s is None else s * a
                    return None
                if n.kind in ("agg",):
                    return scale(n.expr)
                if n.kind == "call" and n.args:
                    return scale(n.args[0]) if n.fn not in ("histogram_quantile",) else None
                if n.kind in ("sel", "rec", "msel"):
                    return 1.0
                return None
            for r in roots:
                for x in walk(r):
                    if x.kind in ("bin", "paren"):
                        v = cval(x)
                        if v is not None and math.isfinite(v):
                            self.consts.add(abs(v))
                    if x.kind == "bin" and x.op in (">", "<", ">=", "<=", "==", "!="):
                        for side, other in ((x.lhs, x.rhs), (x.rhs, x.lhs)):
                            c, s = cval(other), scale(side)
                            if c is not None and s not in (None, 0) and math.isfinite(c / s):
                                self.consts.add(abs(c / s))
            uses_time = any(x.kind == "call" and x.fn == "time" for r in roots for x in walk(r))
            big = [c for c in self.consts if c > 1800]
            self.time_floor = int(min(max(big) + 1200, 8 * 86400)) if (uses_time and big) else 0
        for f in self.families:
            self.fam_struct.setdefault(f, set()).discard("__name__")
        self.max_range = max(self.ranges or [0])
        self.min_range = min(self.ranges) if self.ranges else None
        # templates per family: each selector's matcher set, plus one complement per constraint (a series that a
        # constrained selector does not select but an unconstrained one does)
        self.templates = {}
        for f in self.families:
            ts = []
            for s in self.sels:
                if s.name != f:
                    continue
                m = tuple(sorted(s.matchers))
                if m not in ts:
                    ts.append(m)
                for (l, op, v) in s.matchers:
                    comp = _complement(l, op, v)
                    if comp is not None and comp not in ts:
                        ts.append(comp)
            self.templates[f] = ts


def _complement(l, op, v):
    if op == "=":
        return ((l, "=", "zz"),) if v != "zz" else ((l, "=", "zy"),)
    if op == "!=":
        return ((l, "=", v),) if v != "" else None
    if op == "=~":
        x = nonmatching(v)
        return ((l, "=", x),) if x is not None else None
    if op == "!~":
        xs = regex_samples(v, 1)
        return ((l, "=", xs[0]),) if xs and xs[0] != "" else None
    return None


# ------------------------------------------------------------------------------- regex sampling ----
def _clean(alt):
    a = alt.strip("^$")
    a = re.sub(r"\\d\+?|\[0-9\][+*]?", "0", a)
    a = re.sub(r"\[\^?([^\]]*)\][+*?]?", lambda m: (m.group(1)[:1] if m.group(1)[:1] not in "^\\" else "x"), a)
    a = a.replace(".*", "x").replace(".+", "x").replace("\\.", ".").replace("\\-", "-").replace("\\", "")
    return re.sub(r"[()?*+{}]", "", a)


def _re_full(rx, s):
    try:
        return re.fullmatch(rx, s) is not None
    except re.error:
        return False


def regex_samples(rx, n=3):
    """Strings that fully match the RE2-style regex `rx` (Prometheus anchors matchers)."""
    depth, cur, alts = 0, "", []
    for ch in rx:
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        if ch == "|" and depth == 0:
            alts.append(cur)
            cur = ""
        else:
            cur += ch
    alts.append(cur)
    cands = []
    for a in alts:
        cands.append(_clean(a))
        for grp in re.findall(r"\(([^()]*)\)", a):
            for g in grp.split("|"):
                cands.append(_clean(a.replace("(" + grp + ")", g)))
    cands += ["x", "a", "0", "500", "5xx", "1", "true", "e1", "default", "prod", ""]
    out = []
    for c in cands:
        if c not in out and _re_full(rx, c):
            out.append(c)
        if len(out) >= n:
            break
    return out


def nonmatching(rx):
    for c in ("zz", "other", "x9", "none", "0z"):
        if not _re_full(rx, c):
            return c
    return None


# ---------------------------------------------------------------------------------- world build ---
def _grid(spec, kind):
    base = list(GAUGE_BASE if kind in ("gauge", "ramp") else RATE_BASE)
    for c in sorted(spec.consts):
        if c == 0:
            continue
        xs = [c, c / 2, 2 * c, 10 * c, c / 10, c + 1] + ([c - 1] if c > 1 else [])
        if kind == "counter":
            for w in set(spec.ranges or [300]):
                xs.append(c / max(w, 1))
        base.extend(xs)
    return sorted({round(x, 12) for x in base if x >= 0 and math.isfinite(x)})


def _ok(c, pos, neg):
    s = "" if c is None else c
    for op, v in pos:
        if (op == "=" and s != v) or (op == "=~" and not _re_full(v, s)):
            return False
    for op, v in neg:
        if (op == "!=" and s == v) or (op == "!~" and _re_full(v, s)):
            return False
    return True


def label_value(label, constraints, i, pattern, pinned, structural):
    """Value of `label` for target i under template constraints [(op, value)]; None = the series lacks the label."""
    pos = [(op, v) for op, v in constraints if op in ("=", "=~")]
    neg = [(op, v) for op, v in constraints if op in ("!=", "!~")]
    eqs = [v for op, v in pos if op == "="]
    if eqs:
        if _ok(eqs[0], pos, neg) and eqs[0] != "":
            return eqs[0]
        if _ok(None, pos, neg) and eqs[0] == "":
            return None
        raise OutOfModel("unsatisfiable_matchers", f"{label} {constraints}")
    samples = regex_samples(pos[0][1], 4) if pos else []
    if pinned:
        cands = [f"e{i}"] + [f"{s}{i}" for s in samples] + [f"{i}{s}" for s in samples] + \
                [f"e{i}{s}" for s in samples]
    elif pos:
        cands = [s for s in samples if s != ""] or samples
        if pattern == "split" and len(cands) > 1:
            cands = [cands[i % 2]] + cands
        if not cands:
            raise OutOfModel("regex_unsampled", f"{label}=~{pos[0][1]}")
    elif structural or label == "job":
        pref = "a" if (pattern == "shared" or i % 2 == 1) else "b"
        cands = [pref, "a", "b", "c", "zz"] if label != "job" or structural else ["j", "a", "zz"]
    else:
        cands = [None, "zz", "other", "a"]
    for c in cands:
        if _ok(c, pos, neg):
            return c
    raise OutOfModel("unsatisfiable_matchers", f"{label} {constraints}")


def build_world(spec, rng, schema="default", widx=0):
    pin_labels = SCHEMAS[schema]
    K = rng.choice(K_CHOICES)
    nbad = rng.randint(1, K - 1)
    bad = {f"e{i}" for i in range(1, nbad + 1)}
    all_struct = set().union(*spec.fam_struct.values()) | {"job"}
    patterns = {lab: ("shared" if rng.random() < 0.75 else "split") for lab in sorted(all_struct)}
    targets = [Target(id=f"e{i}", job="j", pod=f"e{i}") for i in range(1, K + 1)]
    ws0 = wstar(spec.expr, spec.recs, 30)
    tmin = getattr(spec, "time_floor", 0) if EXT else 0
    total = 2 * ws0 + max(1800, tmin)
    eval_s = max(30, int(math.ceil(total / 1000 / 30.0)) * 30)
    scrape_s = min(eval_s // 2, (spec.min_range // 4) if spec.min_range else eval_s // 2)
    scrape_s = max(15, (scrape_s // 15) * 15)
    ws = wstar(spec.expr, spec.recs, eval_s)
    tau_s = int(math.ceil(max(1800, ws + 600, tmin) / scrape_s)) * scrape_s
    end_s = int(math.ceil((tau_s + ws + 6 * eval_s) / eval_s)) * eval_s
    series = []

    def add(labels, tg, kind, v0, slope, synthetic=""):
        series.append({"labels": labels, "target": tg, "synthetic": synthetic, "start_ms": 0, "v0": float(v0),
                       "slope": float(slope), "family": labels["__name__"], "kind": kind})

    grids = {k: _grid(spec, k) for k in ("gauge", "counter", "ramp")}
    ids = [t.id for t in targets]
    for fam in spec.families:
        kind = spec.kind[fam]
        syn = SYNTH.get(fam, "")
        struct = spec.fam_struct.get(fam, set())
        for tmpl in spec.templates[fam]:
            cons = {}
            for l, op, v in tmpl:
                cons.setdefault(l, []).append((op, v))
            r = rng.random()
            if syn or r < 0.6:
                present = list(ids)
            elif r < 0.7:
                present = sorted(bad)
            elif r < 0.8:
                present = [x for x in ids if x not in bad]
            else:
                present = [x for x in ids if rng.random() < 0.6] or [rng.choice(ids)]
            if any(op == "=" for l in cons if l in pin_labels for op, _ in cons[l]):
                present = present[:1]            # an equality on a pinning label: one target owns the series
            labsets = {}
            for tid in present:
                i = int(tid[1:])
                labs = {"__name__": fam}
                for lab in sorted(set(cons) | struct | {"job", "instance"}):
                    if lab == "le" and kind == "bucket":
                        continue
                    v = label_value(lab, cons.get(lab, []), i, patterns.get(lab, "shared"), lab in pin_labels,
                                    lab in struct)
                    if v is not None:
                        labs[lab] = v
                labsets[tid] = labs
            if kind == "bucket":
                lec = cons.get("le", [])
                les = [x for x in LE if _ok(x, [c for c in lec if c[0] in ("=", "=~")],
                                            [c for c in lec if c[0] in ("!=", "!~")])]
                les += [v for op, v in lec if op == "=" and v not in les]
                if not les:
                    raise OutOfModel("bucket_le_unsatisfiable")
                prof = {b: rng.randrange(len(LE)) for b in (True, False)}
                rate = {b: rng.choice([x for x in grids["counter"] if x > 0] or [1.0]) for b in (True, False)}
                for tid, labs in labsets.items():
                    isbad = tid in bad
                    for le in les:
                        idx = LE.index(le) if le in LE else len(LE) - 1
                        add({**labs, "le": le}, tid, "counter", 0, rate[isbad] if idx >= prof[isbad] else 0.0)
                continue
            vals = {}
            for b in (True, False):
                if syn == "up":
                    vals[b] = (rng.choice((0, 1)), 0.0)
                elif syn:
                    vals[b] = (rng.choice(grids["gauge"]), 0.0)
                elif kind == "counter":
                    vals[b] = (rng.choice((0, 1000)), rng.choice(grids["counter"]))
                elif kind == "ramp":
                    sl = rng.choice(grids["counter"]) * rng.choice((1, -1))
                    v0 = rng.choice(grids["ramp"])
                    if sl < 0:
                        v0 = max(v0, -sl * end_s)     # a falling gauge that stays >= 0 to the end
                    vals[b] = (v0, sl)
                elif rng.random() < 0.08:
                    vals[b] = (0.0, 1.0)          # a timestamp gauge that tracks time()
                else:
                    vals[b] = (rng.choice(grids["gauge"]), 0.0)
            for tid, labs in labsets.items():
                v0, sl = vals[tid in bad]
                add(labs, tid, "counter" if kind == "counter" else "gauge", v0, sl, syn)
    seen, uniq = set(), []
    for s in series:
        k = tuple(sorted(s["labels"].items()))
        if k not in seen:
            seen.add(k)
            uniq.append(s)
    series = uniq
    if not series:
        raise OutOfModel("no_series")
    for i, s in enumerate(series):
        s["sid"] = i
    ev_targets = sorted({s["target"] for s in series if not s["synthetic"]}, key=lambda x: int(x[1:]))
    if len(ev_targets) < 2:
        ev_targets = sorted({s["target"] for s in series}, key=lambda x: int(x[1:]))
    if len(ev_targets) < 2:
        raise OutOfModel("single_target_world")
    lost = sorted(x for x in bad if x in ev_targets) if rng.random() < 0.6 else []
    if not lost or len(lost) >= len(ev_targets):
        lost = sorted(rng.sample(ev_targets, rng.randint(1, len(ev_targets) - 1)))
    event = rng.choice(("removal", "scrape_failure"))
    c = Case(id=f"{spec.rid}:{schema}:{widx}", seed=widx, expr=spec.expr, recs=dict(spec.recs),
             rec_mode="referenced" if spec.recs else "none", targets=targets, series=series,
             scrape_ms=scrape_s * 1000, eval_ms=eval_s * 1000, tau_ms=tau_s * 1000, end_ms=end_s * 1000,
             wstar_ms=ws * 1000, loss={"targets": lost, "event": event, "at_ms": tau_s * 1000},
             schema_b=False, template="real")
    c.notes = [f"K={K}", f"bad={sorted(bad)}", f"split={sorted(k for k, v in patterns.items() if v == 'split')}"]
    return c


def selector_hidden(case, spec):
    """Every raw selector of the rule keeps >= 1 series after the loss (absent(<selector>) stays empty)."""
    sp = Support(case.series, case.recs, case.scrape_ms)
    return all(any(not series_lost(x, case.loss) for x in sp.sel_series(s)) for s in spec.sels)


def stays_resolved(case, res, key):
    """First post-drain evaluation at which `key` is gone from the loss world, if it stays gone to the end."""
    E = by_step(res["worlds"]["loss"]["exprs"][0])
    em = case.eval_ms
    first = None
    for s in range(case.t_pre_ms // em, case.end_ms // em + 1):
        if s * em <= case.tau_ms + case.wstar_ms:
            continue
        present = any(e[0] == key for e in E.get(s, ()))
        if not present and first is None:
            first = s
        if present and first is not None:
            return None
    return first


def c3_admissible(plan, res):
    for w in ("control", "loss"):
        for i, sf in enumerate(res["worlds"][w].get("sub") or ()):
            if sf.get("err"):
                continue
            if sf["neg"] or sf["inf"] or (sf["nan"] and not plan.sub_scalar[i]):
                return False
    return True


# --------------------------------------------------------------------------------------- search ---
def search(spec, n_worlds, schema="default", batch=100, workers=8, budget_s=1200):
    """Seeded worlds 0..n_worlds-1 (stops at the first selector-hidden, C3-admissible witness)."""
    t0 = time.time()
    st = {"worlds": 0, "excluded": {}, "fired": 0, "tierA": 0, "tierA_hidden": 0, "tierA_hidden_c3": 0,
          "tierB": 0, "L1_fallback": 0, "nonhazard": {}, "build_errors": {}, "c3_violations": 0}
    best = None
    i = 0
    while i < n_worlds:
        cases = []
        for j in range(i, min(i + batch, n_worlds)):
            rng = random.Random(f"{PREREG_SEED}:{schema}:{spec.rid}:{j}")
            try:
                cases.append(build_world(spec, rng, schema, j))
            except OutOfModel as oom:
                st["build_errors"][oom.reason] = st["build_errors"].get(oom.reason, 0) + 1
        i += batch
        if not cases:
            continue
        plans = [Plan(c) for c in cases]
        res = run_batch([case_json(c, p.exprs, p.subs) for c, p in zip(cases, plans)], workers=workers)
        for c, p, r in zip(cases, plans, res):
            st["worlds"] += 1
            c3 = (not r.get("err")) and c3_admissible(p, r)
            if not r.get("err"):
                st["c3_violations"] += int(not c3)
                for w in ("control", "loss"):
                    r["worlds"][w]["sub"] = []      # the hazard question does not assume C3 (PREREG §2.5)
            v = check(c, p, r, None)
            if v["status"] == "excluded":
                st["excluded"][v["excl"]] = st["excluded"].get(v["excl"], 0) + 1
                continue
            st["fired"] += int(bool(v["firing"]))
            for k2, n2 in v["nonhazard"].items():
                st["nonhazard"][k2] = st["nonhazard"].get(k2, 0) + n2
            for h in v["hazards"]:
                if h["level"] == "L1":
                    st["L1_fallback"] += 1
                    continue
                if h["tier"] != "A":
                    st["tierB"] += 1
                    continue
                key = frozenset(h["key"].items())
                tr = stays_resolved(c, r, key)
                if tr is None:
                    continue
                st["tierA"] += 1
                hid = selector_hidden(c, spec)
                st["tierA_hidden"] += int(hid)
                st["tierA_hidden_c3"] += int(hid and c3)
                rank = (hid, c3)
                if best is None or rank > best[0]:
                    best = (rank, c, r, h, tr)
        if best is not None and best[0] == (True, True):
            break
        if time.time() - t0 > budget_s:
            st["budget_exhausted_at"] = st["worlds"]
            break
    st["seconds"] = round(time.time() - t0, 1)
    return best, st


# --------------------------------------------------------------------------------------- export ---
def export_and_confirm(spec, best, outdir, name):
    """promtool rule-unit test with the ORIGINAL rule text (alert renamed A, for = 0), control + hazard."""
    import yaml
    (hid, c3), c, r, h, tr = best
    em = c.eval_ms
    sp = c.t_pre_ms // em
    last = c.end_ms // em
    steps = sorted({sp, tr, last, (sp + tr) // 2})
    outdir = Path(outdir)
    outdir.mkdir(parents=True, exist_ok=True)
    rules = [{"record": nm, "expr": ex, **({"labels": lb} if lb else {})} for nm, ex, lb in spec.recs_text]
    rules.append({"alert": "A", "expr": spec.text})
    (outdir / f"{name}.rules.yml").write_text(
        yaml.safe_dump({"groups": [{"name": "gmech", "interval": PE._dur(em), "rules": rules}]}, sort_keys=False,
                       width=200), encoding="utf-8")
    tests = PE.build_test(c, steps, oracle_res=r)
    for t in tests:                          # amendment A1: promtool writes a falling ramp as "a-bxn", not "a+-bxn"
        for s in t["input_series"]:
            s["values"] = s["values"].replace("+-", "-")
    header = [f"G-mech witness for rule {spec.rid} (original rule text; alert renamed A; for = 0)",
              f"loss {c.loss}; key {h['key']}; level {h['level']} tier {h['tier']} m {h['m']}; "
              f"selector-hidden {hid}; C3-admissible {c3}; {' '.join(c.notes)}",
              f"replay: promtool test rules {name}.yml"]
    doc = {"rule_files": [f"{name}.rules.yml"], "evaluation_interval": PE._dur(em), "tests": tests}
    p = outdir / f"{name}.yml"
    p.write_text("".join(f"# {x}\n" for x in header) + yaml.safe_dump(doc, sort_keys=False, width=200),
                 encoding="utf-8")
    code, out = PE.run_promtool(p)
    return code == 0, out[-600:], {"loss": c.loss, "key": h["key"], "m": h["m"], "c_heuristic": h["c_heuristic"],
                                   "selector_hidden": hid, "c3_admissible": c3, "notes": c.notes,
                                   "t_resolve_s": tr * em / 1000, "tau_s": c.tau_ms / 1000,
                                   "wstar_s": c.wstar_ms / 1000, "eval_s": em / 1000,
                                   "scrape_s": c.scrape_ms / 1000, "file": p.name,
                                   "families": sorted({s["family"] for s in c.series}),
                                   "n_series": len(c.series)}


def converter_check(spec, workers=4):
    """Round trip: the rendered AST and the original text give identical outputs on 3 seeded worlds."""
    cases = []
    for j in range(6):
        try:
            cases.append(build_world(spec, random.Random(f"{PREREG_SEED}:conv:{spec.rid}:{j}"), "default", j))
        except OutOfModel:
            pass
        if len(cases) == 3:
            break
    if not cases:
        return "no_world"
    items = []
    for c in cases:
        d = case_json(c, [spec.text_rendered, spec.text], ())
        d["rec"] = [{"record": nm, "expr": ex, "labels": lb} for nm, ex, lb in spec.recs_text]
        items.append(d)
    res = run_batch(items, workers=workers)

    def norm(e):
        return sorted((tuple(sorted(s["l"].items())), tuple(s["s"]), tuple(map(str, s["v"]))) for s in e.get("r") or ())
    for r in res:
        if r.get("err"):
            return f"oracle_error: {r['err'][:120]}"
        for w in ("control", "loss"):
            a, b = r["worlds"][w]["exprs"][0], r["worlds"][w]["exprs"][1]
            if a.get("err") or b.get("err"):
                if bool(a.get("err")) != bool(b.get("err")):
                    return "error_mismatch"
                continue
            if norm(a) != norm(b):
                return "output_mismatch"
    return "ok"


def file_sha256(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()
