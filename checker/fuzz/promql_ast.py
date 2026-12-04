"""Small typed PromQL AST used by the generator, the support computation and the shrinker.

Nodes are immutable tuples (NamedTuple) so they can be hashed, compared and rebuilt by the shrinker.
`render(n)` gives PromQL text that Prometheus 3.15 and promql-parser both accept.
"""
from __future__ import annotations

import math
from typing import NamedTuple

CMP_OPS = ("==", "!=", ">", "<", ">=", "<=")
ARITH_OPS = ("+", "-", "*", "/", "%", "^")
SET_OPS = ("and", "or", "unless")

RANGE_FNS = {"rate", "irate", "increase", "delta", "idelta", "deriv", "changes", "resets",
             "avg_over_time", "min_over_time", "max_over_time", "sum_over_time", "count_over_time",
             "last_over_time", "present_over_time", "stddev_over_time", "stdvar_over_time",
             "absent_over_time", "predict_linear"}
ELEM_FNS = {"abs", "ceil", "floor", "round", "sqrt", "exp", "ln", "log2", "log10", "sgn",
            "clamp", "clamp_min", "clamp_max", "timestamp", "sort", "sort_desc"}
TIME_FNS = {"hour", "minute", "month", "year", "day_of_month", "day_of_week", "day_of_year", "days_in_month"}
AGG_OPS = ("sum", "count", "min", "max", "avg", "stddev", "stdvar", "group")


class Sel(NamedTuple):
    name: str
    matchers: tuple = ()        # ((label, op, value), ...); op in = != =~ !~
    offset: int = 0             # seconds
    kind: str = "sel"


class MSel(NamedTuple):         # range selector: inner is Sel or Rec
    inner: object
    rng: int                    # seconds
    kind: str = "msel"


class Rec(NamedTuple):          # reference to a recording rule (a selector on its name)
    name: str
    matchers: tuple = ()
    offset: int = 0
    kind: str = "rec"


class Num(NamedTuple):
    v: float
    kind: str = "num"


class Call(NamedTuple):
    fn: str
    args: tuple
    kind: str = "call"


class Agg(NamedTuple):
    op: str
    grouping: str | None        # "by" | "without" | None
    labels: tuple
    expr: object
    kind: str = "agg"


class Bin(NamedTuple):
    op: str
    lhs: object
    rhs: object
    bool_: bool = False
    match: tuple | None = None  # ("on"|"ignoring", (labels...))
    group: tuple | None = None  # ("left"|"right", (include labels...))
    kind: str = "bin"


class Paren(NamedTuple):
    expr: object
    kind: str = "paren"


class RecDef(NamedTuple):
    name: str
    expr: object
    labels: tuple = ()          # ((label, value), ...) static labels


# --------------------------------------------------------------------------------------- render ---
def dur(s):
    s = int(s)
    if s % 3600 == 0 and s >= 3600:
        return f"{s // 3600}h"
    if s % 60 == 0:
        return f"{s // 60}m"
    return f"{s}s"


def fnum(v):
    if isinstance(v, float) and math.isnan(v):
        return "NaN"
    if isinstance(v, float) and math.isinf(v):
        return "+Inf" if v > 0 else "-Inf"
    if float(v) == int(v) and abs(v) < 1e15:
        return str(int(v))
    return repr(float(v))


def _q(v):
    return '"' + str(v).replace("\\", "\\\\").replace('"', '\\"') + '"'


def _sel_text(name, matchers, offset):
    body = ",".join(f"{l}{op}{_q(v)}" for l, op, v in matchers)
    s = name + ("{" + body + "}" if matchers else "")
    return s, (f" offset {dur(offset)}" if offset else "")


def render(n):
    k = n.kind
    if k in ("sel", "rec"):
        s, off = _sel_text(n.name, n.matchers, n.offset)
        return s + off
    if k == "msel":
        s, off = _sel_text(n.inner.name, n.inner.matchers, n.inner.offset)
        return f"{s}[{dur(n.rng)}]{off}"
    if k == "num":
        return fnum(n.v)
    if k == "paren":
        return "(" + render(n.expr) + ")"
    if k == "call":
        return f"{n.fn}(" + ", ".join(render(a) for a in n.args) + ")"
    if k == "agg":
        g = ""
        if n.grouping:
            g = f" {n.grouping} (" + ", ".join(n.labels) + ")"
        return f"{n.op}{g} (" + render(n.expr) + ")"
    if k == "bin":
        mod = ""
        if n.bool_:
            mod += " bool"
        if n.match:
            mod += f" {n.match[0]}(" + ", ".join(n.match[1]) + ")"
        if n.group:
            mod += f" group_{n.group[0]}(" + ", ".join(n.group[1]) + ")"
        return f"{_operand(n.lhs)} {n.op}{mod} {_operand(n.rhs)}"
    raise ValueError(k)


def _operand(n):
    t = render(n)
    if n.kind == "bin" or (n.kind == "num" and n.v < 0):
        return "(" + t + ")"
    return t


# ---------------------------------------------------------------------------------------- walks ---
def children(n):
    k = n.kind
    if k == "msel":
        return (n.inner,)
    if k == "paren":
        return (n.expr,)
    if k == "call":
        return tuple(n.args)
    if k == "agg":
        return (n.expr,)
    if k == "bin":
        return (n.lhs, n.rhs)
    return ()


def replace_children(n, new):
    k = n.kind
    if k == "msel":
        return n._replace(inner=new[0])
    if k == "paren":
        return n._replace(expr=new[0])
    if k == "call":
        return n._replace(args=tuple(new))
    if k == "agg":
        return n._replace(expr=new[0])
    if k == "bin":
        return n._replace(lhs=new[0], rhs=new[1])
    return n


def walk(n):
    yield n
    for c in children(n):
        yield from walk(c)


def strip(n):
    while n.kind == "paren":
        n = n.expr
    return n


def size(n):
    return sum(1 for _ in walk(n))


def depth(n):
    cs = children(n)
    return 1 + (max(depth(c) for c in cs) if cs else 0)


def typ(n, recs=None):
    """'vector' | 'matrix' | 'scalar'."""
    k = n.kind
    if k in ("sel", "rec"):
        return "vector"
    if k == "msel":
        return "matrix"
    if k == "num":
        return "scalar"
    if k == "paren":
        return typ(n.expr)
    if k == "agg":
        return "vector"
    if k == "call":
        if n.fn in ("scalar", "time", "pi"):
            return "scalar"
        return "vector"
    if k == "bin":
        if n.op in SET_OPS:
            return "vector"
        if typ(n.lhs) == "scalar" and typ(n.rhs) == "scalar":
            return "scalar"
        return "vector"
    raise ValueError(k)


def is_filter_cmp(n):
    return n.kind == "bin" and n.op in CMP_OPS and not n.bool_


def has_selector(n, recs=None):
    return any(x.kind in ("sel", "rec") for x in walk(n))


def is_const(n):
    """No selector anywhere (vector(c), numbers, time())."""
    return not has_selector(n)


def expand(n, recs):
    """Inline recording-rule references (static labels are lost; used only where labels do not matter)."""
    if n.kind == "rec" and n.name in recs:
        return Paren(expand(recs[n.name].expr, recs))
    if n.kind == "msel" and n.inner.kind == "rec":
        return n     # a range over a recorded series cannot be inlined without subqueries
    cs = children(n)
    if not cs:
        return n
    return replace_children(n, [expand(c, recs) for c in cs])


def map_nodes(n, f):
    """Bottom-up rebuild with f applied to every node."""
    cs = children(n)
    if cs:
        n = replace_children(n, [map_nodes(c, f) for c in cs])
    return f(n)


def selectors(n, recs=None, seen=None):
    """Raw selectors (Sel) reachable from n, through recording-rule definitions."""
    out = []
    seen = set() if seen is None else seen
    for x in walk(n):
        if x.kind == "sel":
            out.append(x)
        elif x.kind == "rec" and recs and x.name in recs and x.name not in seen:
            seen.add(x.name)
            out.extend(selectors(recs[x.name].expr, recs, seen))
    return out
