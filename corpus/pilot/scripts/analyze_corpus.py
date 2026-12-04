"""Operator/function coverage and heuristic structural screen for the pilot corpus.

Usage:
    python scripts/analyze_corpus.py [--out DIR]

Inputs : rules.jsonl, recording_rules.jsonl
Outputs: coverage.json, coverage.md, quick_structure.md, rule_screen.jsonl

Primary parser: `promql-parser` (GreptimeTeam's Rust PromQL parser, Python
bindings). A regex tokenizer (below) is used (a) as fallback for expressions
the parser rejects and (b) as an independent cross-check on parsed ones.
"""
from __future__ import annotations

import argparse
import collections
import json
import re
import sys
from pathlib import Path

import promql_parser as pp

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import PILOT_DIR, read_jsonl, sha1_hex, write_jsonl  # noqa: E402

try:
    from importlib.metadata import version as _pkg_version
    PARSER_VERSION = _pkg_version("promql-parser")
except Exception:  # pragma: no cover
    PARSER_VERSION = "unknown"

AGG_OPS = ["sum", "avg", "min", "max", "count", "count_values", "topk", "bottomk", "quantile",
           "stddev", "stdvar", "group", "limitk", "limit_ratio"]
RANGE_FNS_FIXED = {"rate", "irate", "increase", "delta", "idelta", "deriv", "predict_linear", "changes",
                   "resets", "holt_winters", "double_exponential_smoothing"}
SPOTLIGHT_FNS = ["absent", "absent_over_time", "vector", "scalar", "histogram_quantile", "label_replace",
                 "label_join", "time", "timestamp", "clamp", "clamp_min", "clamp_max"]
CMP_OPS = {"==", "!=", ">", "<", ">=", "<="}
SET_OPS = {"and", "or", "unless"}
ARITH_OPS = {"+", "-", "*", "/", "%", "^", "atan2"}
KEYWORDS = {"by", "without", "on", "ignoring", "group_left", "group_right", "bool", "offset",
            "and", "or", "unless", "atan2"}

# Labels that identify an individual scrape target / workload instance, or an
# individual Kubernetes object exposed by kube-state-metrics (one series per
# object). An aggregation whose `by` list keeps one of these is treated as
# NOT merging targets/entities.
TARGET_LABELS = {"instance", "pod", "node", "container", "host", "hostname", "nodename", "pod_name",
                 "kubernetes_pod_name", "kubernetes_node"}
K8S_OBJECT_LABELS = {"persistentvolumeclaim", "persistentvolume", "deployment", "statefulset", "daemonset",
                     "replicaset", "job_name", "cronjob", "horizontalpodautoscaler", "poddisruptionbudget"}
ENTITY_LABELS = TARGET_LABELS | K8S_OBJECT_LABELS
COLLAPSE_AGGS = {"sum", "avg", "min", "max", "count", "quantile", "stddev", "stdvar"}
PRESENCE_AGGS = {"count", "group"}
PRESENCE_FNS = {"count_over_time", "present_over_time"}
VOLUME_FNS = {"rate", "irate", "increase", "delta", "idelta"}


def is_range_fn(name: str) -> bool:
    return name in RANGE_FNS_FIXED or name.endswith("_over_time")


# ---------------------------------------------------------------------------
# AST helpers
# ---------------------------------------------------------------------------
def tname(n) -> str:
    return type(n).__name__


def op_str(n) -> str:
    return str(n.op).lower()


def children(n):
    t = tname(n)
    if t == "BinaryExpr":
        return [n.lhs, n.rhs]
    if t == "AggregateExpr":
        return [x for x in (n.param, n.expr) if x is not None]
    if t == "Call":
        return list(n.args)
    if t in ("ParenExpr", "UnaryExpr", "SubqueryExpr"):
        return [n.expr]
    if t == "MatrixSelector":
        return [n.vector_selector]
    return []


class Resolver:
    """Naive recording-rule substitution: a selector whose metric name equals a
    recording rule `record` in the corpus is replaced by that rule's expr
    (multiple definitions are combined as `(e1) or (e2) ...`). Label matchers
    on the referencing selector are ignored (hence 'naive')."""

    def __init__(self, records):
        by_name = collections.defaultdict(list)
        for r in records:
            by_name[r["record"]].append(r["expr"])
        self.texts = dict(by_name)
        self.asts, self.errors = {}, {}
        for name, exprs in by_name.items():
            text = " or ".join(f"({e})" for e in exprs)
            try:
                self.asts[name] = pp.parse(text)
            except Exception as exc:  # pragma: no cover
                self.errors[name] = str(exc)

    def target(self, n):
        t = tname(n)
        if t == "VectorSelector" and n.name in self.asts:
            return n.name
        if t == "MatrixSelector" and n.vector_selector.name in self.asts:
            return n.vector_selector.name
        return None


def iter_nodes(n, resolver=None, stack=()):
    """Depth-first walk; with a resolver, also walks into referenced recording rules."""
    yield n
    if resolver is not None:
        rec = resolver.target(n)
        if rec is not None and rec not in stack and len(stack) < 8:
            yield from iter_nodes(resolver.asts[rec], resolver, stack + (rec,))
            return
    for c in children(n):
        yield from iter_nodes(c, resolver, stack)


def ast_features(root, resolver=None):
    f = set()
    fn_names = set()
    refs = set()
    for n in iter_nodes(root, resolver):
        t = tname(n)
        if resolver is None and t in ("VectorSelector",) and n.name and n.name in REC_NAMES:
            refs.add(n.name)
        if t == "AggregateExpr":
            op = op_str(n)
            f.add("agg_any")
            f.add(f"agg:{op}")
            if n.modifier is None:
                f.add("agg_no_grouping")
                f.add(f"agg:{op}:none")
            elif str(n.modifier.type).endswith("By"):
                f.add("agg_by")
                f.add(f"agg:{op}:by")
            else:
                f.add("agg_without")
                f.add(f"agg:{op}:without")
        elif t == "Call":
            name = n.func.name
            fn_names.add(name)
            f.add(f"fn:{name}")
            if is_range_fn(name):
                f.add("range_fn_any")
        elif t == "BinaryExpr":
            op = op_str(n)
            if op in CMP_OPS:
                f.add("cmp_any")
                f.add(f"cmp:{op}")
                f.add("cmp_bool" if (n.modifier is not None and n.modifier.return_bool) else "cmp_filter")
            elif op in SET_OPS:
                f.add("set_any")
                f.add(f"set:{op}")
            elif op in ARITH_OPS:
                f.add("arith_any")
                f.add(f"arith:{op}")
            m = n.modifier
            if m is not None:
                if m.matching is not None:
                    f.add("match:on" if str(m.matching.type).endswith("Include") else "match:ignoring")
                card = str(m.card)
                if card.endswith("ManyToOne"):
                    f.add("match:group_left")
                elif card.endswith("OneToMany"):
                    f.add("match:group_right")
        elif t == "VectorSelector":
            if n.offset is not None:
                f.add("offset")
            if n.at is not None:
                f.add("at_modifier")
            for m in n.matchers.matchers:
                o = str(m.op)
                if o.endswith("Re"):
                    f.add("matcher_regex")
                if o.endswith("NotEqual") or o.endswith("NotRe"):
                    f.add("matcher_negative")
        elif t == "SubqueryExpr":
            f.add("subquery")
            if n.offset is not None:
                f.add("offset")
            if n.at is not None:
                f.add("at_modifier")
        elif t == "UnaryExpr":
            f.add("unary_minus")
    if any(x in f for x in ("match:on", "match:ignoring", "match:group_left", "match:group_right")):
        f.add("match_any")
    return f, fn_names, refs


# ---------------------------------------------------------------------------
# Fallback / cross-check tokenizer
# ---------------------------------------------------------------------------
TOKEN_RE = re.compile(r"""
    (?P<ws>\s+)
  | (?P<comment>\#[^\n]*)
  | (?P<str>"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|`[^`]*`)
  | (?P<dur>\d+(?:ms|[smhdwy])(?:\d+(?:ms|[smhdwy]))*(?![A-Za-z0-9_]))
  | (?P<num>0[xX][0-9a-fA-F]+|(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?)
  | (?P<ident>[A-Za-z_][A-Za-z0-9_:]*|:[A-Za-z_][A-Za-z0-9_:]*)
  | (?P<op>==|!=|>=|<=|=~|!~|[-+*/%^<>=,(){}\[\]:@])
""", re.X)


def tokenize(expr: str):
    toks, pos = [], 0
    while pos < len(expr):
        m = TOKEN_RE.match(expr, pos)
        if not m:
            raise ValueError(f"tokenizer: unexpected char {expr[pos]!r} at {pos}")
        kind = m.lastgroup
        if kind not in ("ws", "comment"):
            toks.append((kind, m.group()))
        pos = m.end()
    return toks


def token_features(expr: str, rec_names=frozenset()):
    toks = tokenize(expr)
    f, fn_names, refs = set(), set(), set()
    brace = bracket = 0
    n = len(toks)

    def nxt(i):
        return toks[i + 1] if i + 1 < n else (None, None)

    def match_paren(i):  # toks[i] == '('
        depth = 0
        for j in range(i, n):
            if toks[j] == ("op", "("):
                depth += 1
            elif toks[j] == ("op", ")"):
                depth -= 1
                if depth == 0:
                    return j
        return n - 1

    prev = None
    for i, (k, v) in enumerate(toks):
        if k == "op" and v == "{":
            brace += 1
        elif k == "op" and v == "}":
            brace -= 1
        elif brace > 0:
            if k == "op" and v in ("=~", "!~"):
                f.add("matcher_regex")
            if k == "op" and v in ("!=", "!~"):
                f.add("matcher_negative")
            prev = (k, v)
            continue
        elif k == "op" and v == "[":
            bracket += 1
        elif k == "op" and v == "]":
            bracket -= 1
        elif bracket > 0:
            if k == "op" and v == ":":
                f.add("subquery")
        elif k == "ident":
            low = v.lower()
            nk, nv = nxt(i)
            if low in AGG_OPS and ((nk, nv) == ("op", "(") or (nk == "ident" and nv.lower() in ("by", "without"))):
                f.update({"agg_any", f"agg:{low}"})
                if nk == "ident":
                    g = "by" if nv.lower() == "by" else "without"
                else:
                    j = match_paren(i + 1)
                    after = toks[j + 1] if j + 1 < n else (None, None)
                    if after[0] == "ident" and after[1].lower() in ("by", "without"):
                        g = "by" if after[1].lower() == "by" else "without"
                    else:
                        g = "none"
                f.add({"by": "agg_by", "without": "agg_without", "none": "agg_no_grouping"}[g])
                f.add(f"agg:{low}:{g}")
            elif low in ("by", "without"):
                pass
            elif low in ("and", "or", "unless"):
                f.update({"set_any", f"set:{low}"})
            elif low == "atan2":
                f.update({"arith_any", "arith:atan2"})
            elif low in ("on", "ignoring"):
                f.add(f"match:{low}")
            elif low in ("group_left", "group_right"):
                f.add(f"match:{low}")
            elif low == "offset":
                f.add("offset")
            elif low == "bool":
                pass
            elif (nk, nv) == ("op", "("):
                fn_names.add(v)
                f.add(f"fn:{v}")
                if is_range_fn(v):
                    f.add("range_fn_any")
            elif v in rec_names:
                refs.add(v)
        elif k == "op":
            if v in CMP_OPS:
                f.update({"cmp_any", f"cmp:{v}"})
                nk, nv = nxt(i)
                f.add("cmp_bool" if (nk == "ident" and nv.lower() == "bool") else "cmp_filter")
            elif v == "@":
                f.add("at_modifier")
            elif v in ("+", "-", "*", "/", "%", "^"):
                pk, pv = prev if prev else (None, None)
                unary = (prev is None or (pk == "op" and pv not in (")", "]", "}"))
                         or (pk == "ident" and pv.lower() in KEYWORDS - {"atan2"}))
                if unary and v in "+-":
                    nk, nv = nxt(i)
                    if v == "-" and nk not in ("num", "dur") and not (pk == "ident" and pv.lower() == "offset"):
                        f.add("unary_minus")
                else:
                    f.update({"arith_any", f"arith:{v}"})
        prev = (k, v)
    if any(x in f for x in ("match:on", "match:ignoring", "match:group_left", "match:group_right")):
        f.add("match_any")
    return f, fn_names, refs


# ---------------------------------------------------------------------------
# Heuristic structural screen (planning aid only; NOT final labels)
# ---------------------------------------------------------------------------
class Screen:
    def __init__(self, resolver=None):
        self.r = resolver

    def res(self, n, stack):
        """Strip parens and (optionally) resolve recording-rule selectors."""
        while True:
            if tname(n) == "ParenExpr":
                n = n.expr
                continue
            if self.r is not None:
                rec = self.r.target(n)
                if rec is not None and rec not in stack and len(stack) < 8:
                    stack = stack + (rec,)
                    n = self.r.asts[rec]
                    continue
            return n, stack

    def nodes(self, n, stack=()):
        n, stack = self.res(n, stack)
        yield n, stack
        for c in children(n):
            yield from self.nodes(c, stack)

    def has_selector(self, n, stack=()):
        return any(tname(x) in ("VectorSelector", "MatrixSelector") for x, _ in self.nodes(n, stack))

    def is_threshold(self, n, stack=()):
        return not self.has_selector(n, stack) and not any(
            tname(x) == "Call" and x.func.name == "vector" for x, _ in self.nodes(n, stack))

    def threshold_value(self, n, stack=()):
        n, _ = self.res(n, stack)
        if tname(n) == "NumberLiteral":
            return n.val
        if tname(n) == "UnaryExpr" and tname(n.expr) == "NumberLiteral":
            return -n.expr.val
        return None

    def collapse_kind(self, agg):
        op = op_str(agg)
        if op not in COLLAPSE_AGGS:
            return None
        m = agg.modifier
        if m is None:
            return "global"
        labels = set(m.labels or [])
        if str(m.type).endswith("By"):
            return None if labels & ENTITY_LABELS else "by_non_entity"
        return "without_entity" if labels & ENTITY_LABELS else None

    def collapses(self, n, stack=()):
        """Return a collapse kind if the value of `n` is an aggregate that merges
        several targets/entities (see ENTITY_LABELS) into one series, else None."""
        n, stack = self.res(n, stack)
        t = tname(n)
        if t == "UnaryExpr" or t == "SubqueryExpr":
            return self.collapses(n.expr, stack)
        if t == "AggregateExpr":
            if n.expr is not None and not self.has_selector(n.expr, stack):
                return None
            k = self.collapse_kind(n)
            return k if k else self.collapses(n.expr, stack)
        if t == "Call":
            if n.func.name in ("absent", "absent_over_time", "vector", "time", "scalar"):
                return None
            for a in n.args:
                if tname(a) in ("NumberLiteral", "StringLiteral"):
                    continue
                k = self.collapses(a, stack)
                if k:
                    return k
            return None
        if t == "BinaryExpr":
            op = op_str(n)
            if op in ("and", "unless"):
                return self.collapses(n.lhs, stack)
            if op == "or":
                a, b = self.collapses(n.lhs, stack), self.collapses(n.rhs, stack)
                return a if (a and b) else None
            if self.is_threshold(n.rhs, stack):
                return self.collapses(n.lhs, stack)
            if self.is_threshold(n.lhs, stack):
                return self.collapses(n.rhs, stack)
            a, b = self.collapses(n.lhs, stack), self.collapses(n.rhs, stack)
            return a if (a and b) else None
        return None

    def firing_cmps(self, n, stack=()):
        """Comparison nodes on the output path (not inside and/unless gate operands)."""
        n, stack = self.res(n, stack)
        t = tname(n)
        if t == "UnaryExpr":
            yield from self.firing_cmps(n.expr, stack)
        elif t == "BinaryExpr":
            op = op_str(n)
            if op in CMP_OPS:
                yield n, stack
            elif op in ("and", "unless"):
                yield from self.firing_cmps(n.lhs, stack)
            else:
                yield from self.firing_cmps(n.lhs, stack)
                yield from self.firing_cmps(n.rhs, stack)
        elif t == "Call" and (n.func.name in ("label_replace", "label_join", "sort", "sort_desc")
                              or n.func.name.startswith("sort_by_label")):
            if n.args:
                yield from self.firing_cmps(n.args[0], stack)
        elif t == "AggregateExpr" and n.expr is not None:
            # no comparison above the aggregation: an inner comparison acts as the firing filter
            yield from self.firing_cmps(n.expr, stack)

    def offset_unless_absence(self, root):
        """`M offset d unless M`: fires for series that existed d ago but are gone now."""
        for n, stack in self.nodes(root):
            if tname(n) == "BinaryExpr" and op_str(n) == "unless":
                past = {x.name for x, _ in self.nodes(n.lhs, stack) if tname(x) == "VectorSelector" and x.offset is not None}
                now = {x.name for x, _ in self.nodes(n.rhs, stack) if tname(x) == "VectorSelector" and x.offset is None}
                if past & now:
                    return True
        return False

    def any_collapse_agg(self, n, stack=()):
        return any(tname(x) == "AggregateExpr" and self.collapse_kind(x) and x.expr is not None
                   and self.has_selector(x.expr, s) for x, s in self.nodes(n, stack))

    def has_cmp(self, n, stack=()):
        return any(tname(x) == "BinaryExpr" and op_str(x) in CMP_OPS for x, _ in self.nodes(n, stack))

    def selector_names(self, n, stack=()):
        out = set()
        for x, _ in self.nodes(n, stack):
            if tname(x) == "VectorSelector":
                out.add(x.name or "<no-name>")
        return out

    def is_presence_gate(self, g, stack=()):
        for x, _ in self.nodes(g, stack):
            t = tname(x)
            if t == "AggregateExpr" and op_str(x) in PRESENCE_AGGS:
                return True
            if t == "Call" and x.func.name in PRESENCE_FNS:
                return True
            if t == "VectorSelector" and x.name == "up":
                return True
        return False

    def is_volume_gate(self, g, stack=()):
        g, stack = self.res(g, stack)
        if tname(g) != "BinaryExpr" or op_str(g) not in (">", ">="):
            return False
        subj = g.lhs if self.is_threshold(g.rhs, stack) else (g.rhs if self.is_threshold(g.lhs, stack) else None)
        if subj is None:
            return False
        return any(tname(x) == "Call" and x.func.name in VOLUME_FNS for x, _ in self.nodes(subj, stack))

    def is_positivity_guard(self, g, stack=()):
        """`X > 0` / `X >= 1` / `X != 0` on a series without rate-like functions."""
        g, stack = self.res(g, stack)
        if tname(g) != "BinaryExpr" or op_str(g) not in (">", ">=", "!="):
            return False
        if not self.is_threshold(g.rhs, stack):
            return False
        v = self.threshold_value(g.rhs, stack)
        if v is None or not ((op_str(g) in (">", "!=") and v == 0) or (op_str(g) == ">=" and v in (0, 1))):
            return False
        return not any(tname(x) == "Call" and x.func.name in VOLUME_FNS for x, _ in self.nodes(g.lhs, stack))

    def gates(self, root):
        """(gate operand, other operand, op): the RHS of every `and`/`unless`
        (Prometheus keeps LHS series; the RHS acts as a filter)."""
        for n, stack in self.nodes(root):
            if tname(n) == "BinaryExpr" and op_str(n) in ("and", "unless"):
                yield n.rhs, n.lhs, op_str(n), n, stack

    def down_style(self, cmp, stack, name_ok):
        thr_side_r = self.is_threshold(cmp.rhs, stack)
        subj, thr = (cmp.lhs, cmp.rhs) if thr_side_r else (cmp.rhs, cmp.lhs)
        if not (thr_side_r or self.is_threshold(cmp.lhs, stack)):
            return False
        v = self.threshold_value(thr, stack)
        if v is None:
            return False
        op = op_str(cmp)
        if not thr_side_r:
            op = {"<": ">", ">": "<", "<=": ">=", ">=": "<="}.get(op, op)
        names = self.selector_names(subj, stack)
        if not names or not all(name_ok(x) for x in names):
            return False
        return (op == "==" and v == 0) or (op == "<=" and v == 0) or (op == "<" and 0 < v <= 1) or (op == "!=" and v == 1)

    def screen(self, root):
        res = {}
        h3_kinds = set()
        for c, stack in self.firing_cmps(root):
            for subj, thr in ((c.lhs, c.rhs), (c.rhs, c.lhs)):
                if self.is_threshold(thr, stack) and not self.is_threshold(subj, stack):
                    k = self.collapses(subj, stack)
                    if k:
                        h3_kinds.add(k)
        res["h3_survivorship"] = bool(h3_kinds)
        res["h3_kinds"] = sorted(h3_kinds)
        res["h3_loose_any_collapse_agg_in_threshold_cmp"] = any(
            (self.is_threshold(c.rhs, s) and self.any_collapse_agg(c.lhs, s)) or
            (self.is_threshold(c.lhs, s) and self.any_collapse_agg(c.rhs, s))
            for c, s in ((x, s) for x, s in self.nodes(root) if tname(x) == "BinaryExpr" and op_str(x) in CMP_OPS))
        h2a, h2b, pos_guard, gate_ops = False, False, False, set()
        for gate, other, op, node, stack in self.gates(root):
            if self.is_presence_gate(gate, stack) and (self.has_cmp(other, stack) or self.has_cmp(gate, stack)):
                h2a = True
                gate_ops.add(op)
            if self.is_volume_gate(gate, stack) and self.has_cmp(other, stack):
                h2b = True
                gate_ops.add(op)
            if self.is_positivity_guard(gate, stack) and self.has_cmp(other, stack):
                pos_guard = True
        h2 = h2a or h2b
        res["h2_gate"] = h2
        res["h2a_count_presence_gate"] = h2a
        res["h2b_activity_gate"] = h2b
        res["h2_gate_ops"] = sorted(gate_ops)
        res["aux_positivity_guard"] = pos_guard
        absent_fn = any(tname(x) == "Call" and x.func.name in ("absent", "absent_over_time") for x, _ in self.nodes(root))
        up_zero = any(self.down_style(c, s, lambda x: x == "up") for c, s in self.firing_cmps(root))
        res["absence_absent_fn"] = absent_fn
        res["absence_up_zero"] = up_zero
        res["absence_offset_unless"] = self.offset_unless_absence(root)
        res["absence"] = absent_fn or up_zero or res["absence_offset_unless"]
        res["aux_health_gauge_down"] = any(self.down_style(c, s, lambda x: x != "up" and (x.endswith("_up") or x == "probe_success"))
                                           for c, s in self.firing_cmps(root))
        names_time = any(tname(x) == "Call" and x.func.name == "time" for x, _ in self.nodes(root))
        res["aux_staleness_time_minus"] = names_time and any(
            (tname(x) == "Call" and x.func.name == "timestamp") or
            (tname(x) == "VectorSelector" and x.name and ("timestamp" in x.name or "last_" in x.name))
            for x, _ in self.nodes(root))
        if res["absence"]:
            res["primary_class"] = "absence"
        elif h2:
            res["primary_class"] = "H2_gate"
        elif res["h3_survivorship"]:
            res["primary_class"] = "H3_survivorship"
        else:
            res["primary_class"] = "neither"
        return res


REC_NAMES: set = set()

CATEGORY_FEATURES = ["cmp_any", "range_fn_any", "arith_any", "agg_any", "set_any", "match_any", "over_time_any",
                     "time_or_timestamp", "clamp_any"]

FEATURE_ORDER = (["agg_any"] + [f"agg:{a}" for a in AGG_OPS] + ["agg_by", "agg_without", "agg_no_grouping",
                  "range_fn_any"]
                 + [f"fn:{x}" for x in ["rate", "irate", "increase", "delta", "idelta", "deriv", "predict_linear",
                                        "changes", "resets", "double_exponential_smoothing", "holt_winters"]]
                 + ["over_time_any"]
                 + [f"fn:{x}" for x in SPOTLIGHT_FNS]
                 + ["arith_any"] + [f"arith:{o}" for o in ["+", "-", "*", "/", "%", "^", "atan2"]]
                 + ["cmp_any", "cmp_filter", "cmp_bool"] + [f"cmp:{o}" for o in ["==", "!=", ">", "<", ">=", "<="]]
                 + ["set_any", "set:and", "set:or", "set:unless"]
                 + ["match_any", "match:on", "match:ignoring", "match:group_left", "match:group_right"]
                 + ["offset", "at_modifier", "subquery", "time_or_timestamp", "clamp_any", "unary_minus",
                    "matcher_regex", "matcher_negative", "references_recording_rule"])


def derive(f: set, fn_names: set, refs: set) -> set:
    f = set(f)
    if any(n.endswith("_over_time") for n in fn_names):
        f.add("over_time_any")
    if fn_names & {"time", "timestamp"}:
        f.add("time_or_timestamp")
    if fn_names & {"clamp", "clamp_min", "clamp_max"}:
        f.add("clamp_any")
    if refs:
        f.add("references_recording_rule")
    return f


def pct(a, b):
    return round(100.0 * a / b, 1) if b else 0.0


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(PILOT_DIR))
    args = ap.parse_args()
    out = Path(args.out)
    rules = read_jsonl(out / "rules.jsonl")
    records = read_jsonl(out / "recording_rules.jsonl")
    REC_NAMES.update(r["record"] for r in records)
    resolver = Resolver(records)
    rec_parse_fail = []
    for r in records:
        try:
            pp.parse(r["expr"])
        except Exception as exc:
            rec_parse_fail.append({"rule_id": r["rule_id"], "record": r["record"], "error": str(exc)[:300]})

    screen_raw, screen_exp = Screen(None), Screen(resolver)
    per_rule = []
    failures = []
    xcheck = collections.Counter()
    xcheck_examples = collections.defaultdict(list)
    for r in rules:
        expr = r["expr"]
        row = {"rule_id": r["rule_id"], "source_key": r["source_key"], "alert_name": r["alert_name"]}
        try:
            ast = pp.parse(expr)
            row["parser"] = "promql-parser"
        except Exception as exc:
            ast = None
            row["parser"] = "tokenizer-fallback"
            failures.append({"rule_id": r["rule_id"], "source_key": r["source_key"], "alert_name": r["alert_name"],
                             "expr": expr, "error": str(exc).splitlines()[0][:300]})
        try:
            tf, tfn, trefs = token_features(expr, frozenset(REC_NAMES))
            tok_ok = True
        except ValueError as exc:
            tf, tfn, trefs, tok_ok = set(), set(), set(), False
            row["tokenizer_error"] = str(exc)
        tok_feats = derive(tf, tfn, trefs)
        if ast is not None:
            f, fn_names, refs = ast_features(ast)
            feats = derive(f, fn_names, refs)
            fe, fn_e, _ = ast_features(ast, resolver)
            feats_exp = derive(fe, fn_e, refs)
            row["screen"] = screen_raw.screen(ast)
            row["screen_expanded"] = screen_exp.screen(ast) if refs else row["screen"]
            row["ast_canonical_key"] = sha1_hex(str(ast))
            if tok_ok:
                for feat in set(FEATURE_ORDER) | feats | tok_feats:
                    a, b = feat in feats, feat in tok_feats
                    xcheck[(feat, a, b)] += 1
                    if a != b and len(xcheck_examples[feat]) < 3:
                        xcheck_examples[feat].append({"rule_id": r["rule_id"], "ast": a, "tokenizer": b})
        else:
            fn_names, refs = tfn, trefs
            feats = tok_feats
            fe = set(tf)
            fn_e = set(tfn)
            for name in trefs:
                if name in resolver.asts:
                    sub, sub_fn, _ = ast_features(resolver.asts[name], resolver)
                    fe |= sub
                    fn_e |= sub_fn
            feats_exp = derive(fe, fn_e, trefs)
            row["screen"] = None
            row["screen_expanded"] = None
        row["features"] = sorted(feats)
        row["features_expanded"] = sorted(feats_exp)
        row["functions"] = sorted(fn_names)
        row["recording_rule_refs"] = sorted(refs)
        per_rule.append(row)

    write_jsonl(out / "rule_screen.jsonl", per_rule)
    write_coverage(out, rules, per_rule, failures, rec_parse_fail, xcheck, xcheck_examples, resolver)
    write_structure(out, rules, per_rule)


def feature_table(rows, key):
    c = collections.Counter()
    for r in rows:
        c.update(r[key])
    return c


def write_coverage(out, rules, per_rule, failures, rec_fail, xcheck, xcheck_examples, resolver):
    N = len(per_rule)
    srcs = sorted({r["source_key"] for r in per_rule})
    raw_c = feature_table(per_rule, "features")
    exp_c = feature_table(per_rule, "features_expanded")
    per_src = {s: feature_table([r for r in per_rule if r["source_key"] == s], "features") for s in srcs}
    per_src_n = {s: sum(1 for r in per_rule if r["source_key"] == s) for s in srcs}
    fn_c = collections.Counter()
    for r in per_rule:
        fn_c.update(r["functions"])
    all_feats = list(FEATURE_ORDER) + sorted(set(raw_c) - set(FEATURE_ORDER) - {f for f in raw_c if f.startswith("fn:")})
    nref = sum(1 for r in per_rule if r["recording_rule_refs"])
    # tokenizer cross-check
    agree = collections.Counter()
    total = collections.Counter()
    for (feat, a, b), v in xcheck.items():
        total[feat] += v
        if a == b:
            agree[feat] += v
    n_parsed = N - len(failures)
    disagreements = {f: total[f] - agree[f] for f in total if total[f] - agree[f] > 0}
    excluded = set(CATEGORY_FEATURES) | {"cmp_filter", "references_recording_rule", "matcher_regex", "matcher_negative"}
    top_specific = sorted(((f, raw_c[f]) for f in all_feats
                           if f not in excluded and f.count(":") < 2 and raw_c.get(f, 0) > 0),
                          key=lambda x: (-x[1], x[0]))[:10]
    cov_top = {
        "top10_specific_raw": [{"feature": f, "n": v, "pct": pct(v, N)} for f, v in top_specific],
        "categories_raw": {f: {"n": raw_c.get(f, 0), "pct": pct(raw_c.get(f, 0), N)} for f in CATEGORY_FEATURES},
    }
    cov = {
        "n_alerting_rules": N,
        "n_by_source": per_src_n,
        "parser": {"name": "promql-parser (GreptimeTeam, Rust, Python bindings)", "version": PARSER_VERSION},
        "n_parsed_by_promql_parser": n_parsed,
        "n_parse_failures": len(failures),
        "parse_failures": failures,
        "recording_rules": {"n": sum(len(v) for v in resolver.texts.values()), "distinct_names": len(resolver.texts),
                            "parse_failures": rec_fail},
        "n_alerts_referencing_recording_rules": nref,
        **cov_top,
        "feature_counts_raw": {f: {"n": raw_c.get(f, 0), "pct": pct(raw_c.get(f, 0), N)} for f in all_feats},
        "feature_counts_expanded": {f: {"n": exp_c.get(f, 0), "pct": pct(exp_c.get(f, 0), N)} for f in all_feats},
        "feature_counts_raw_by_source": {s: {f: {"n": per_src[s].get(f, 0), "pct": pct(per_src[s].get(f, 0), per_src_n[s])}
                                             for f in all_feats} for s in srcs},
        "function_counts_raw": dict(fn_c.most_common()),
        "tokenizer_crosscheck": {
            "n_rules_compared": n_parsed,
            "features_with_disagreements": disagreements,
            "examples": dict(xcheck_examples),
        },
        "notes": [
            "Each count = number of alerting rules whose expr uses the feature at least once (presence, not occurrences).",
            "expanded = naive recording-rule substitution: features of every referenced recording rule (recursively) are added to the alert's features; label matchers on the referencing selector are ignored.",
            "cmp_filter = comparison without `bool`; cmp_bool = comparison with `bool`.",
            "match:group_left/right from the parser's vector-matching cardinality; match:on/ignoring from its matching clause (incl. empty `on()`).",
            "Rules the parser rejects are counted using the tokenizer fallback (features only; no structural screen).",
        ],
    }
    (out / "coverage.json").write_text(json.dumps(cov, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    L = ["# Operator / function coverage of alerting-rule expressions (pilot)\n"]
    L.append(f"- Alerting rules: **{N}** (" + ", ".join(f"`{s}` {per_src_n[s]}" for s in srcs) + ").")
    L.append(f"- Parser: real PromQL parser `promql-parser` {PARSER_VERSION} (GreptimeTeam's Rust parser via PyO3); "
             f"pip install succeeded, so the AST is used for all expressions it accepts.")
    L.append(f"- Parse failures: **{len(failures)}** of {N} alerting exprs"
             + (" (listed below; their features come from the regex tokenizer fallback)." if failures else "."))
    L.append(f"- Recording rules available for expansion: {cov['recording_rules']['n']} ({len(resolver.texts)} distinct names); "
             f"recording-rule parse failures: {len(rec_fail)}. Alerts referencing a corpus recording rule: **{nref}**.")
    L.append(f"- Independent check: a regex tokenizer re-derived the same features for the {n_parsed} parsed exprs; "
             f"features with any AST/tokenizer disagreement: {len(disagreements)}"
             + (f" ({', '.join(f'{k}: {v}' for k, v in sorted(disagreements.items()))})" if disagreements else "") + ".")
    L.append("- Counts are *rules using the feature at least once*; percentages are of all alerting rules. "
             "`expanded` = after naive substitution of recording-rule names by their exprs (union of features, recursive).\n")
    L.append("## Top-10 specific operators / functions / modifiers (raw exprs)\n")
    L.append("Umbrella features (`*_any`, `cmp_filter`, `over_time_any`, `time_or_timestamp`, `clamp_any`) and label-matcher "
             "features are excluded here; see the category table below and the full table.\n")
    L.append("| rank | feature | rules | % |\n|---:|---|---:|---:|")
    for i, (f, v) in enumerate(top_specific, 1):
        L.append(f"| {i} | `{f}` | {v} | {pct(v, N)} |")
    L.append("")
    L.append("## Category-level usage (raw exprs)\n")
    L.append("| category | rules | % | expanded % |\n|---|---:|---:|---:|")
    for f in CATEGORY_FEATURES:
        L.append(f"| `{f}` | {raw_c.get(f, 0)} | {pct(raw_c.get(f, 0), N)} | {pct(exp_c.get(f, 0), N)} |")
    L.append("")
    L.append("## Aggregation operator × grouping (raw exprs; rules using the combination)\n")
    L.append("| aggregation | any | by(...) | without(...) | no grouping |\n|---|---:|---:|---:|---:|")
    for a in AGG_OPS:
        if raw_c.get(f"agg:{a}", 0):
            L.append(f"| `{a}` | {raw_c[f'agg:{a}']} | {raw_c.get(f'agg:{a}:by', 0)} | {raw_c.get(f'agg:{a}:without', 0)} | "
                     f"{raw_c.get(f'agg:{a}:none', 0)} |")
    L.append("")
    L.append("## Full table\n")
    hdr = "| feature | raw n | raw % | expanded n | expanded % | " + " | ".join(f"{s} % (n={per_src_n[s]})" for s in srcs) + " |"
    L.append(hdr)
    L.append("|---|---:|---:|---:|---:|" + "---:|" * len(srcs))
    for f in all_feats:
        L.append(f"| `{f}` | {raw_c.get(f, 0)} | {pct(raw_c.get(f, 0), N)} | {exp_c.get(f, 0)} | {pct(exp_c.get(f, 0), N)} | "
                 + " | ".join(str(pct(per_src[s].get(f, 0), per_src_n[s])) for s in srcs) + " |")
    L.append("")
    L.append("## All functions called (raw exprs; rules using each)\n")
    L.append("| function | rules | % |\n|---|---:|---:|")
    for name, v in fn_c.most_common():
        L.append(f"| `{name}` | {v} | {pct(v, N)} |")
    L.append("")
    if failures:
        L.append("## Parse failures\n")
        L.append("| rule_id | source | alert | parser error |\n|---|---|---|---|")
        for x in failures:
            L.append(f"| {x['rule_id']} | {x['source_key']} | {x['alert_name']} | {x['error'].replace('|', '/')} |")
        L.append("")
    L.append("## Definitions\n")
    L.append("- Aggregations: AST `AggregateExpr` op; `agg_by`/`agg_without` = modifier present; `agg_no_grouping` = no by/without.")
    L.append("- Range functions (`range_fn_any`): rate, irate, increase, delta, idelta, deriv, predict_linear, changes, resets, "
             "holt_winters/double_exponential_smoothing and every `*_over_time` (incl. absent_over_time).")
    L.append("- `arith_any`: + - * / % ^ atan2 between operands (unary minus counted separately; negative literals are not unary).")
    L.append("- `offset`/`at_modifier`: on any selector or subquery. `subquery`: `expr[range:step]`.")
    L.append("- `time_or_timestamp`: calls to time() or timestamp(); `clamp_any`: clamp/clamp_min/clamp_max.")
    (out / "coverage.md").write_text("\n".join(L) + "\n", encoding="utf-8")


def ws_collapse(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip()


def pick_examples(cands, k=10):
    by_src = collections.defaultdict(list)
    for c in sorted(cands, key=lambda c: (c["source_key"], c["rule_id"])):
        by_src[c["source_key"]].append(c)
    out, srcs = [], sorted(by_src)
    i = 0
    while len(out) < k and any(by_src.values()):
        s = srcs[i % len(srcs)]
        if by_src[s]:
            out.append(by_src[s].pop(0))
        i += 1
    return out


def write_structure(out, rules, per_rule):
    rmap = {r["rule_id"]: r for r in rules}
    N = len(per_rule)
    parsed = [r for r in per_rule if r["screen"] is not None]
    srcs = sorted({r["source_key"] for r in per_rule})

    def count(rows, key, field="screen"):
        return sum(1 for r in rows if r[field] and r[field][key])

    L = ["# Quick structural screen of alerting rules (HEURISTIC, planning only)\n"]
    L.append("> **These are cheap AST pattern screens to size later work. They are NOT labels, NOT ground truth, "
             "and will contain false positives and false negatives.** Classes overlap; a rule can be in several.\n")
    L.append(f"Screened: {len(parsed)} of {N} alerting rules (the {N - len(parsed)} unparseable exprs are not screened). "
             "`expanded` re-runs the screen after naive recording-rule substitution (only differs for rules that reference corpus recording rules).\n")
    L.append("## Screen definitions\n")
    L.append("- **Candidate H3 (survivorship):** a comparison on the alert's output path (not inside the RHS gate operand of an "
             "`and`/`unless`) compares a selector-free threshold against a subject whose value is an aggregate (`sum/avg/min/max/count`, "
             "also `quantile/stddev/stdvar`) that merges several targets/entities: no grouping (`global`), `by(...)` keeping no "
             "entity label (`by_non_entity`), or `without(...)` removing an entity label (`without_entity`). Entity labels = scrape-target "
             f"labels ({', '.join(sorted(TARGET_LABELS))}) plus kube-state-metrics object labels ({', '.join(sorted(K8S_OBJECT_LABELS))}). "
             "Arithmetic is followed through (e.g. `sum(a)/sum(b) > t`, `histogram_quantile(q, sum by (le)(...)) > t`); "
             "a ratio of a per-target vector to an aggregate is not counted. `H3 loose` = any threshold comparison whose subject "
             "contains such an aggregate anywhere.")
    L.append("- **Candidate H2 (gate):** the RHS (filter) operand of an `and`/`unless` is a gate and the other operand (or the gate) "
             "carries a condition (a comparison). Two gate kinds: **H2a count/presence gate** — the gate contains `count(...)`/`group(...)`, "
             "`count_over_time`/`present_over_time`, or the `up` series; **H2b activity gate** — the gate is a minimum-activity comparison "
             "`rate/irate/increase/delta/idelta(...) >/>= t` (typically `> 0`, i.e. 'only alert while there is traffic'). "
             "H2 = H2a ∪ H2b; use H2a alone for the strict count()/presence reading.")
    L.append("- **Absence rule:** uses `absent()`/`absent_over_time()` anywhere; or an output-path comparison on series that are all "
             "`up` against 0/1 in a down sense (`== 0`, `<= 0`, `< t` with 0<t<=1, `!= 1`), possibly through aggregation/`*_over_time` "
             "(if no comparison sits above an aggregation, the comparison inside it is treated as the firing filter); or the "
             "disappearance idiom `M offset d unless M`.")
    L.append("- Auxiliary flags (not classes): `positivity guard` = `and`/`unless` RHS `X > 0`/`X >= 1`/`X != 0` on a non-rate series "
             "(usually a division-by-zero guard); `health_gauge_down` = the absence down-test applied to exporter health gauges "
             "(`*_up`, `probe_success`); `staleness` = `time()` combined with `timestamp()` or a `*timestamp*`/`last_*` metric.")
    L.append("- **Primary class** (exclusive, for sizing only): absence > H2 > H3 > neither.\n")
    L.append("## Counts\n")
    keys = [("h3_survivorship", "Candidate H3 survivorship (strict)"),
            ("h3_loose_any_collapse_agg_in_threshold_cmp", "H3 loose (any merging aggregate inside a threshold comparison)"),
            ("h2_gate", "Candidate H2 gate (H2a ∪ H2b)"),
            ("h2a_count_presence_gate", "  H2a count()/presence gate"),
            ("h2b_activity_gate", "  H2b activity (rate>0 / min-volume) gate"),
            ("absence", "Absence rule (absent() or up==0 style)"),
            ("absence_absent_fn", "  of which absent()/absent_over_time()"),
            ("absence_up_zero", "  of which up==0 style"),
            ("absence_offset_unless", "  of which `M offset d unless M`"),
            ("aux_positivity_guard", "Aux: positivity guard (`and X > 0`)"),
            ("aux_health_gauge_down", "Aux: exporter health gauge down (*_up / probe_success)"),
            ("aux_staleness_time_minus", "Aux: staleness via time() - timestamp")]
    hdr = "| screen | raw n | raw % | expanded n | expanded % | " + " | ".join(f"{s} raw n" for s in srcs) + " |"
    L.append(hdr)
    L.append("|---|---:|---:|---:|---:|" + "---:|" * len(srcs))
    for k, label in keys:
        a, b = count(parsed, k), count(parsed, k, "screen_expanded")
        L.append(f"| {label} | {a} | {pct(a, len(parsed))} | {b} | {pct(b, len(parsed))} | "
                 + " | ".join(str(count([r for r in parsed if r['source_key'] == s], k)) for s in srcs) + " |")
    L.append("")
    pc = collections.Counter(r["screen"]["primary_class"] for r in parsed)
    pce = collections.Counter(r["screen_expanded"]["primary_class"] for r in parsed)
    L.append("### Primary (exclusive) class\n")
    L.append("| class | raw n | raw % | expanded n | expanded % |\n|---|---:|---:|---:|---:|")
    for c in ["absence", "H2_gate", "H3_survivorship", "neither"]:
        L.append(f"| {c} | {pc.get(c, 0)} | {pct(pc.get(c, 0), len(parsed))} | {pce.get(c, 0)} | {pct(pce.get(c, 0), len(parsed))} |")
    L.append("")
    kinds = collections.Counter(k for r in parsed for k in r["screen"]["h3_kinds"])
    L.append("H3 strict, by merge kind (rules may have several): " + ", ".join(f"`{k}` {v}" for k, v in kinds.most_common()) + ".")
    ops = collections.Counter(o for r in parsed for o in r["screen"]["h2_gate_ops"])
    L.append("H2 gate operator: " + ", ".join(f"`{k}` {v}" for k, v in ops.most_common()) + ".\n")
    over = collections.Counter()
    for r in parsed:
        s = r["screen"]
        over[(s["absence"], s["h2_gate"], s["h3_survivorship"])] += 1
    L.append("Overlap (raw): " + "; ".join(f"absence={a!s:5} H2={b!s:5} H3={c!s:5}: {v}" for (a, b, c), v in sorted(over.items(), key=lambda x: -x[1])) + "\n")

    for k, title in [("h3_survivorship", "Candidate H3 survivorship"),
                     ("h2a_count_presence_gate", "Candidate H2a count()/presence gate"),
                     ("h2b_activity_gate", "Candidate H2b activity gate"),
                     ("absence", "Absence rule")]:
        cands = [r for r in parsed if r["screen"][k]]
        ex = pick_examples(cands)
        L.append(f"## Examples: {title} ({len(ex)} of {len(cands)}; deterministic: sorted by source then rule_id, alternating sources)\n")
        L.append("| rule_id | source | alert_name | expr (whitespace-collapsed; verbatim in rules.jsonl) |\n|---|---|---|---|")
        for c in ex:
            e = ws_collapse(rmap[c["rule_id"]]["expr"])
            e = e if len(e) <= 400 else e[:400] + " …"
            e = e.replace("|", "\\|")
            L.append(f"| {c['rule_id']} | {c['source_key']} | {c['alert_name']} | `{e}` |")
        L.append("")
    exp_only = [r for r in parsed if r["screen_expanded"]["primary_class"] != r["screen"]["primary_class"]]
    L.append(f"## Rules whose primary class changes after recording-rule expansion: {len(exp_only)}\n")
    if exp_only:
        L.append("| rule_id | alert_name | raw class | expanded class |\n|---|---|---|---|")
        for r in exp_only[:40]:
            L.append(f"| {r['rule_id']} | {r['alert_name']} | {r['screen']['primary_class']} | {r['screen_expanded']['primary_class']} |")
        L.append("")
    L.append("Per-rule flags (raw and expanded) are in `rule_screen.jsonl`.")
    (out / "quick_structure.md").write_text("\n".join(L) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
