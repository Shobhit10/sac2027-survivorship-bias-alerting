"""Construct tags of a rule and the core fragment F_core (rq2_theory/F_CORE.md; DECISIONS D83).

`constructs(root)` returns the set of construct tags of a converted rule tree (recording rules expanded). The
same tags drive the corpus census (`../fcore_usage.py`) and the v1.4 `out_of_core:<construct>` check
(`out_of_core(root)`), so the definition of F_core and its enforcement cannot drift apart.
"""
from __future__ import annotations

from .config import ABSENCE_FNS, CMP_OPS, DEFAULT_IDENTITY_LABELS, SCRAPER_SYNTHETIC, SET_OPS, TIME_OF_FNS

PARAM_FNS = {"clamp", "clamp_min", "clamp_max", "round"}
FULL = "FULL"
HIST_ARG_FNS = ("histogram_quantile", "histogram_fraction")

# D103 (third T2 review): F_core admits exactly the functions and aggregation operators with valid coverage in the
# final differential-fuzzing campaign (fuzz/results/final_v14; rq2_theory/F_CORE.md "Decision procedure"). Any other
# function or aggregation operator is out of core (`out_of_core:fn:<name>` / `out_of_core:agg:<name>`).
CORE_FNS = frozenset({
    # range functions
    "rate", "irate", "increase", "delta", "idelta", "deriv", "predict_linear", "changes", "resets",
    "avg_over_time", "min_over_time", "max_over_time", "sum_over_time", "count_over_time", "last_over_time",
    "stddev_over_time", "stdvar_over_time", "present_over_time",
    # absence
    "absent", "absent_over_time",
    # element functions
    "abs", "ceil", "floor", "round", "sqrt", "exp", "ln", "log2", "log10", "sgn", "clamp", "clamp_min", "clamp_max",
    "sort", "sort_desc", "timestamp",
    # time-of functions (with an argument; the no-argument form is excluded below)
    "hour", "minute", "month", "year", "day_of_month", "day_of_week", "day_of_year", "days_in_month",
    # constants and conversion
    "time", "vector",
    # classic histograms
    "histogram_quantile",
})
CORE_AGGS = frozenset({"sum", "count", "min", "max", "avg", "stddev", "stdvar", "group"})
_AGG_SHAPE_TAGS = frozenset({"agg:by", "agg:without", "agg:no_grouping", "agg:nested"})


def vtype(n):
    k = n.kind
    if k == "num":
        return "scalar"
    if k == "str":
        return "string"
    if k in ("paren", "neg"):
        return vtype(n.expr)
    if k in ("matrix", "subq"):
        return "matrix"
    if k == "call":
        return "scalar" if n.fname in ("scalar", "time", "pi") else "vector"
    if k == "bin":
        if n.op in SET_OPS:
            return "vector"
        return "scalar" if vtype(n.lhs) == "scalar" and vtype(n.rhs) == "scalar" else "vector"
    return "vector"


def strip(n):
    while n.kind == "paren":
        n = n.expr
    return n


def is_const(n):
    """No selector anywhere below (numbers, vector(c), time())."""
    from .tree import walk
    return not any(x.kind in ("sel", "rec") for x in walk(n))


def shape(n):
    """Coarse output label shape: a frozenset of labels, or FULL (the selector's own labels)."""
    k = n.kind
    if k in ("paren", "neg"):
        return shape(n.expr)
    if k in ("sel", "rec", "matrix", "subq"):
        return FULL
    if k == "agg":
        if n.grouping is None:
            return frozenset()
        if n.grouping[0] == "by":
            return frozenset(n.grouping[1])
        return FULL
    if k == "call":
        if n.fname == "vector":
            return frozenset()
        if n.fname in ("absent", "absent_over_time"):
            return "ABSENT"
        if n.fname == "histogram_quantile" and len(n.args) > 1:
            s = shape(n.args[1])
            return s - {"le"} if isinstance(s, frozenset) else s
        vec = [a for a in n.args if vtype(a) in ("vector", "matrix")]
        return shape(vec[0]) if vec else frozenset()
    if k == "bin":
        tl, tr = vtype(n.lhs), vtype(n.rhs)
        if n.op in ("and", "unless"):
            return shape(n.lhs)
        if n.op == "or":
            a, b = shape(n.lhs), shape(n.rhs)
            return a if a == b else FULL
        if tl == "scalar":
            return shape(n.rhs)
        if tr == "scalar":
            return shape(n.lhs)
        if n.card == "one_to_many":
            s = shape(n.rhs)
        else:
            s = shape(n.lhs)
        if n.card == "one_to_one" and n.matching and n.matching[0] == "on":
            return frozenset(n.matching[1])
        if n.include and isinstance(s, frozenset):
            return s | frozenset(n.include)
        return s
    return FULL


def out_labels(n):
    """Label names n's output elements can carry: (True, U) at most U, or (False, E) any labels except E
    (mirrors `Analyzer._out_labels`, D89)."""
    k = n.kind
    ALL = (False, frozenset())
    if k in ("paren", "neg"):
        return out_labels(n.expr)
    if k in ("num", "str"):
        return (True, frozenset())
    if k in ("sel", "matrix", "subq"):
        return ALL
    if k == "rec":
        if not n.defs:
            return ALL
        res = None
        for d in n.defs:
            o = _lab_union(out_labels(d.node), (True, frozenset(d.labels or ())))
            res = o if res is None else _lab_union(res, o)
        return res
    if k == "agg":
        known, x = out_labels(n.expr)
        if n.op in ("topk", "bottomk", "limitk", "limit_ratio"):
            return (known, x)
        if n.grouping is None:
            return (True, frozenset())
        labs = frozenset(n.grouping[1])
        if n.grouping[0] == "by":
            return (True, labs & x) if known else (True, labs - x)
        return (True, x - labs) if known else (False, x | labs)
    if k == "call":
        f = n.fname
        if f in ("vector", "scalar", "time", "pi") or not n.args:
            return (True, frozenset())
        if f in ("histogram_quantile", "histogram_fraction"):
            known, x = out_labels(n.args[-1])
            return (True, x - {"le"}) if known else (False, x | {"le"})
        if f in ("absent", "absent_over_time"):
            return ALL
        a0 = n.args[0]
        if a0.kind == "matrix":
            return out_labels(a0.sel) if a0.sel.kind == "rec" else ALL
        return out_labels(a0)
    if k == "bin":
        tl, tr = vtype(n.lhs), vtype(n.rhs)
        if not (tl == "vector" and tr == "vector"):
            return out_labels(n.lhs if tl == "vector" else n.rhs)
        if n.op in ("and", "unless"):
            return out_labels(n.lhs)
        if n.op == "or":
            return _lab_union(out_labels(n.lhs), out_labels(n.rhs))
        if n.card == "one_to_one":
            known, x = out_labels(n.lhs)
            m = n.matching
            if m is not None and m[0] == "on":
                labs = frozenset(m[1])
                return (True, labs & x) if known else (True, labs - x)
            if m is not None and m[0] == "ignoring":
                labs = frozenset(m[1])
                return (True, x - labs) if known else (False, x | labs)
            return (known, x)
        base = out_labels(n.rhs if n.card == "one_to_many" else n.lhs)
        return _lab_union(base, (True, frozenset(n.include)))
    return ALL


def _lab_union(a, b):
    (ka, xa), (kb, xb) = a, b
    if ka and kb:
        return (True, xa | xb)
    if ka:
        return (False, xb - xa)
    if kb:
        return (False, xa - xb)
    return (False, xa & xb)


def _has_filter(n):
    from .tree import walk
    return any(x.kind == "bin" and (x.op in CMP_OPS and not x.return_bool or x.op in ("and", "unless"))
               for x in walk(n))


def constructs(root, identity=DEFAULT_IDENTITY_LABELS):
    tags = set()
    ident = set(identity)

    def visit(n, ctx):
        k = n.kind
        if k in ("paren", "neg"):
            if k == "neg":
                tags.add("unary_minus")
            visit(n.expr, ctx)
            return
        if k == "sel":
            tags.add("selector")
            if n.offset:
                tags.add("offset")
                if getattr(n, "offset_s", 0.0) < 0:
                    tags.add("offset:negative")
            if n.at:
                tags.add("at_modifier")
            if any(op in ("Re", "NotRe") for l, op, v in n.matchers if l != "__name__"):
                tags.add("regex_matcher")
            if not n.name:
                tags.add("name_matcher_only")
            return
        if k == "rec":
            tags.add("recording_rule_ref")
            if n.sel.offset:
                tags.add("offset")
                if getattr(n.sel, "offset_s", 0.0) < 0:
                    tags.add("offset:negative")
            if not n.defs:
                tags.add("recording_rule_unresolved")
            for d in n.defs:
                if d.labels:
                    tags.add("rec_static_labels")
                    if set(d.labels) & ident:
                        tags.add("rec_static_identity_label")
                        if _has_filter(d.node):
                            tags.add("rec_static_identity_label_over_condition")
                visit(d.node, ctx)
            return
        if k == "matrix":
            inner = n.sel
            if inner.kind == "rec":
                tags.add("range_over_recorded")
            visit(inner, ctx)
            return
        if k == "subq":
            tags.add("subquery")
            visit(n.expr, ctx)
            return
        if k in ("num", "str"):
            return
        if k == "agg":
            tags.add(f"agg:{n.op}")
            tags.add("agg:" + ("no_grouping" if n.grouping is None else n.grouping[0]))
            if ctx.get("under_agg"):
                tags.add("agg:nested")
            if n.param is not None:
                visit(n.param, ctx)
            visit(n.expr, {**ctx, "under_agg": True})
            return
        if k == "call":
            f = n.fname
            tags.add(f"fn:{f}")
            args = n.args
            if f in HIST_ARG_FNS and args and _gated(args[-1]):
                # D103 (discharge GAP-H): the bucket argument's membership can change through a gate, a filter or
                # a vector match; no fuzz coverage
                tags.add("hist_arg:gated")
            if f in PARAM_FNS and len(args) > 1 and not all(strip(a).kind == "num" for a in args[1:]):
                tags.add("param_nonconst:" + ("round" if f == "round" else "clamp"))
            if f in TIME_OF_FNS:
                if not args:
                    tags.add("time_fn:no_arg")
                elif _has_filter(args[0]):
                    tags.add("time_fn:over_condition")
                else:
                    tags.add("time_fn:over_value")
            if f == "predict_linear":
                tags.add("predict_linear:gate" if ctx.get("in_gate") else "predict_linear:value")
            if f == "scalar":
                pos = ctx.get("scalar_pos", "other")
                tags.add(f"scalar:{pos}")
                if args and is_const(args[0]):
                    tags.add("scalar:of_constant")
            if f in ("absent", "absent_over_time"):
                a = strip(args[0]) if args else None
                base = a.sel if a is not None and a.kind == "matrix" else a
                tags.add("absent:of_selector" if base is not None and base.kind in ("sel", "rec")
                         else "absent:of_expression")
                tags.add("absent:in_gate" if ctx.get("in_gate") else "absent:on_output")
            for i, a in enumerate(args):
                sub = {**ctx}
                if f == "scalar":
                    sub["scalar_pos"] = "other"
                elif vtype(a) == "scalar" and strip(a).kind == "call" and strip(a).fname == "scalar":
                    sub["scalar_pos"] = "function_parameter"
                visit(a, sub)
            return
        if k == "bin":
            op = n.op
            tl, tr = vtype(n.lhs), vtype(n.rhs)
            vv = tl == "vector" and tr == "vector"
            m = n.matching
            mtag = None
            if m is not None:
                mtag = "on()" if (m[0] == "on" and not m[1]) else ("on" if m[0] == "on" else "ignoring")
            if op in SET_OPS:
                tags.add(f"set:{op}")
                if mtag:
                    tags.add(f"set:{op}:{mtag}")
                if op == "or":
                    if is_const(n.rhs):
                        ls = shape(n.lhs)
                        keyed = ls == FULL or (isinstance(ls, frozenset) and ls)
                        tags.add("or:const_fallback" + (":keyed" if keyed else ":unkeyed"))
                        known, lab = out_labels(n.lhs)
                        if not known and set(identity) <= lab:
                            # every identity label is dropped and the rest is unknown: the operand's elements may
                            # or may not carry labels (N20)
                            tags.add("or:const_fallback:maybe_unlabelled")
                        if mtag == "on()":
                            tags.add("or:const_fallback:on()")
                        if any(_is_const_fallback(y) for y in _walk_all(n.lhs)):
                            tags.add("or:const_fallback:nested")
                    elif is_const(n.lhs):
                        tags.add("or:const_lhs")
                    else:
                        if mtag == "on()":
                            tags.add("or:on()")
                        elif mtag is not None:
                            tags.add(f"or:{mtag}")
                        elif shape(n.lhs) != shape(n.rhs):
                            tags.add("or:label_different")
                        else:
                            tags.add("or:telemetry_same_labels")
                visit(n.lhs, ctx)
                visit(n.rhs, {**ctx, "in_gate": ctx.get("in_gate") or op in ("and", "unless")})
                return
            is_cmp = op in CMP_OPS
            if is_cmp:
                tags.add("cmp:bool" if n.return_bool else "cmp:filter")
                if not n.return_bool:
                    if vv:
                        tags.add("cmp:vector_threshold")
                        if _has_filter(n.rhs):
                            tags.add("cmp:vector_threshold:filtered")
                    elif is_const(n.lhs if tl == "scalar" else n.rhs):
                        tags.add("cmp:constant_threshold")
                    else:
                        tags.add("cmp:scalar_expr_threshold")
            else:
                tags.add(f"arith:{op}")
                tags.add("arith:vector_vector" if vv else ("arith:vector_scalar" if tl != tr else "arith:scalar_scalar"))
            if vv:
                tags.add("match:" + (mtag or "default") + ("" if n.card in ("one_to_one", "many_to_many")
                                                             else ""))
                if n.card == "many_to_one":
                    tags.add("match:group_left")
                elif n.card == "one_to_many":
                    tags.add("match:group_right")
                if ctx.get("under_agg") and not is_cmp:
                    tags.add("join_under_aggregation")
            for side in (n.lhs, n.rhs):
                sub = dict(ctx)
                s = strip(side)
                if s.kind == "call" and s.fname == "scalar":
                    sub["scalar_pos"] = "threshold" if is_cmp else "arithmetic"
                elif vtype(side) == "scalar" and s.kind == "bin" and any(
                        x.kind == "call" and x.fname == "scalar" for x in _walk_shallow(s)):
                    sub["scalar_pos"] = "arithmetic"
                visit(side, sub)
            return

    visit(root, {})
    from .tree import walk
    inside = {id(y) for x in walk(root) if x.kind == "call" and x.fname in ABSENCE_FNS for y in walk(x)}
    sels = [x for x in walk(root) if x.kind == "sel"]
    out = [x.name for x in sels if id(x) not in inside]
    if out and all(nm in SCRAPER_SYNTHETIC for nm in out) and \
            any(x.name not in SCRAPER_SYNTHETIC for x in sels if id(x) in inside):
        # only scraper-synthetic series (up, scrape_*) outside absent(); scrape-produced ones only inside it
        tags.add("scrape_synthetic_value:absent_only")
    if _cond_under_join(root, False):
        tags.add("cond_under_join:no_cmp_above")
    if _cond_under_or_under_op(root, False, False):
        tags.add("cond_under_or_under_op:no_cmp_above")
    for g in walk(root):
        if g.kind != "bin" or g.op not in ("and", "unless"):
            continue
        for x in walk(g.rhs):
            if x.kind == "bin" and x.op in ("and", "unless"):
                a, b = _present_names(x.lhs), _present_names(x.rhs)
                if a and b and ((a <= SCRAPER_SYNTHETIC and not b & SCRAPER_SYNTHETIC) or
                                (b <= SCRAPER_SYNTHETIC and not a & SCRAPER_SYNTHETIC)):
                    # inside a gate, a set operator between a scraper-synthetic-only side and a scrape-produced
                    # side: a scrape failure changes the gate's elements while the synthetic series survive (N22)
                    tags.add("set:synthetic_vs_scraped")
    for x in walk(root):
        if x.kind == "call" and x.fname in ABSENCE_FNS and x.args:
            for y in walk(x.args[0]):
                if y.kind == "bin" and y.op in ("unless", "or"):
                    a, b = _present_names(y.lhs), _present_names(y.rhs)
                    if a and b and ((a <= SCRAPER_SYNTHETIC and not b & SCRAPER_SYNTHETIC) or
                                    (b <= SCRAPER_SYNTHETIC and not a & SCRAPER_SYNTHETIC)):
                        # D111 (bug hunt 2, cap): inside an absent() argument, `unless`/`or` between a
                        # scraper-synthetic-only side and a scrape-produced side (N22 inside absent): the
                        # argument can gain an element when the produced side of a target goes and its
                        # synthetic side survives (`and` gains are handled by XC3/XC4)
                        tags.add("absent_arg:synthetic_vs_scraped")
    for x in walk(root):
        if x.kind == "agg":
            for y in walk(x.expr):
                if y.kind == "bin" and y.op not in SET_OPS and vtype(y.lhs) == "vector" and \
                        vtype(y.rhs) == "vector" and _leaves(y.lhs) == _leaves(y.rhs) and \
                        (strip(y.lhs).kind == "agg") != (strip(y.rhs).kind == "agg"):
                    # a self-join with a pooled partner below a pooling aggregation (N23)
                    tags.add("join_under_aggregation:same_leaves_pooled_partner")
    return tags


def _gated(n):
    """n (recording rules expanded) contains a set operator, a filter comparison or a vector-vector operator."""
    from .tree import walk
    for x in walk(n):
        if x.kind == "bin" and (x.op in SET_OPS or (x.op in CMP_OPS and not x.return_bool) or
                                (vtype(x.lhs) == "vector" and vtype(x.rhs) == "vector")):
            return True
    return False


def _present_names(n):
    from .tree import walk
    inside = {id(y) for x in walk(n) if x.kind == "call" and x.fname in ABSENCE_FNS for y in walk(x)}
    return {x.name for x in walk(n) if x.kind == "sel" and id(x) not in inside}


def _leaves(n):
    """Selector keys (name, matchers) below n, recording rules expanded; offsets ignored (post-drain)."""
    from .tree import walk
    return frozenset((x.name, tuple(sorted(tuple(m) for m in x.matchers))) for x in walk(n) if x.kind == "sel")


def _cond_under_or_under_op(n, op, or_below):
    """On the output path (no filter comparison above), a filter comparison or gate below an `or` that is itself
    below arithmetic or a function: the output element vanishes when the condition drops the branch's element
    (N21)."""
    k = n.kind
    if k in ("paren", "neg"):
        return _cond_under_or_under_op(n.expr, op, or_below)
    if k == "rec":
        return any(_cond_under_or_under_op(d.node, op, or_below) for d in n.defs)
    if k == "matrix":
        return _cond_under_or_under_op(n.sel, op, or_below)
    if k == "bin":
        if _is_cond(n):
            return (op and or_below) or (n.op in ("and", "unless") and _cond_under_or_under_op(n.lhs, op, or_below))
        if n.op == "or":
            return any(_cond_under_or_under_op(x, op, op or or_below) for x in (n.lhs, n.rhs))
        return any(_cond_under_or_under_op(x, True, or_below) for x in (n.lhs, n.rhs) if vtype(x) == "vector")
    if k == "call":
        if n.fname in ("absent", "absent_over_time"):
            return False
        return any(_cond_under_or_under_op(a, True, or_below) for a in n.args
                   if a.kind not in ("num", "str") and vtype(a) == "vector")
    return False


def _is_cond(x):
    return x.kind == "bin" and ((x.op in CMP_OPS and not x.return_bool) or x.op in ("and", "unless"))


def _cond_under_join(n, below):
    """On the output path (no filter comparison above), a filter comparison or an `and`/`unless` gate below a
    vector-vector arithmetic operator: the output element vanishes when the condition drops the element (N19)."""
    k = n.kind
    if k in ("paren", "neg"):
        return _cond_under_join(n.expr, below)
    if k == "rec":
        return any(_cond_under_join(d.node, below) for d in n.defs)
    if k == "matrix":
        return _cond_under_join(n.sel, below)
    if k == "bin":
        if _is_cond(n):
            # a gate above the arithmetic keeps its left side on the output path (no comparison above yet)
            return below or (n.op in ("and", "unless") and _cond_under_join(n.lhs, below))
        if n.op == "or":
            return _cond_under_join(n.lhs, below) or _cond_under_join(n.rhs, below)
        vv = vtype(n.lhs) == "vector" and vtype(n.rhs) == "vector"
        return any(_cond_under_join(x, below or vv) for x in (n.lhs, n.rhs) if vtype(x) == "vector")
    if k == "call":
        if n.fname in ("absent", "absent_over_time"):
            return False
        return any(_cond_under_join(a, below) for a in n.args if a.kind not in ("num", "str") and vtype(a) == "vector")
    return False


def _is_const_fallback(x):
    return x.kind == "bin" and x.op == "or" and is_const(x.rhs) and not is_const(x.lhs)


def _walk_all(n):
    from .tree import walk
    return walk(n)


def _walk_shallow(n):
    """Nodes of a scalar expression (no descent into scalar()'s vector argument)."""
    yield n
    if n.kind in ("paren", "neg"):
        yield from _walk_shallow(n.expr)
    elif n.kind == "bin":
        yield from _walk_shallow(n.lhs)
        yield from _walk_shallow(n.rhs)


# ------------------------------------------------------------------------------------------- F_core ---
# Constructs outside F_core (rq2_theory/F_CORE.md; DECISIONS D83). Each is rare in the corpus (< 0.5 % of the
# in-F union rules) AND implicated in a mechanism the differential fuzzer found against v1.2/v1.3
# (checker/fuzz/FUZZ_REPORT.md §4-§5). Value: (short reason, mechanisms).
CORE_EXCLUDED = {
    "or:label_different": ("`or` between branches with different output label sets", "N5"),
    "or:on()": ("`or on()` between telemetry branches", "N5"),
    "or:on": ("`or on(L)` between telemetry branches", "N5"),
    "or:ignoring": ("`or ignoring(L)` between telemetry branches", "N5"),
    "param_nonconst:clamp": ("non-constant clamp/clamp_min/clamp_max bound", "K6, N2"),
    "param_nonconst:round": ("non-constant round(x, to_nearest)", "K6, N2"),
    "fn:scalar": ("scalar() of a vector, in any position", "K5, K5 residual, N3 (NaN threshold), N2 (NaN bound)"),
    "time_fn:over_condition": ("time-of function over a filtered expression", "K11"),
    "predict_linear:gate": ("predict_linear inside an and/unless gate", "N7; C3 (negative predictions)"),
    "match:on()": ("arithmetic/comparison matched on() (empty key)", "K1, N3, N8"),
    "set:and:on()": ("`and on()` gate (empty key)", "K1, N7"),
    "set:unless:on()": ("`unless on()` gate (empty key)", "N10"),
    "rec_static_identity_label": ("recording-rule static label that sets an identity label", "K8, K8 residual"),
    # added after the cap of the convergence loop (fuzz/FUZZ_REPORT.md "Convergence", core_it6; DECISIONS D98)
    "scrape_synthetic_value:absent_only": ("only scraper-synthetic series (`up`, `scrape_*`) outside `absent()`, "
                                           "scrape-produced series only inside it", "N17 (D52 reading)"),
    "cmp:vector_threshold:filtered": ("vector threshold whose side contains a comparison filter, `and` or `unless`",
                                      "N18 (threshold vanishes through its own filter: labelled M-vanish only)"),
    "cond_under_join:no_cmp_above": ("a filter comparison or `and`/`unless` gate below vector-vector arithmetic on the "
                                     "output path, with no comparison above", "N19 (the gate's M-persist reading "
                                     "although the output element vanishes)"),
    "or:const_fallback:maybe_unlabelled": ("constant `or` fallback whose operand dropped every identity label and "
                                           "keeps unknown others (e.g. `sum without (job) (min without (instance) "
                                           "(x)) or vector(0)`)", "N20 (M-fallback missed: the operand may be "
                                           "label-less)"),
    "cond_under_or_under_op:no_cmp_above": ("a filter comparison or gate below an `or` below arithmetic or a function "
                                            "on the output path, with no comparison above (e.g. `((x < 4) or "
                                            "vector(0)) * 100`)", "N21 (the inner condition's M-persist reading "
                                            "although the output element vanishes)"),
    "set:synthetic_vs_scraped": ("inside the gate side of `and`/`unless`, a set operator between a side that reads "
                                 "only scraper-synthetic series (`up`, `scrape_*`) and a side that reads only "
                                 "scrape-produced series",
                                 "N22 (a scrape failure removes the scrape-produced side of the same target while "
                                 "the synthetic side survives)"),
    "or:const_fallback:on()": ("constant fallback `x or on() vector(c)` (present only while x is empty)",
                               "N24 (with FN13, FN14, FN16: the fallback element appears and disappears with x)"),
    "or:const_fallback:nested": ("a constant `or` fallback whose operand contains another constant fallback",
                                 "N24 (the inner fallback's element reaches the outer `or` through an aggregation)"),
    # D103 (third T2 review): constructs with no valid case in the final campaign (and not a trivial variant of a
    # covered one); functions and aggregation operators outside CORE_FNS / CORE_AGGS are out of core as well
    "unary_minus": ("unary minus `-x`", "no fuzz coverage (generator); C3 (negative values)"),
    "name_matcher_only": ("selector without a metric name or `__name__=` matcher (`{__name__=~\"...\"}`, "
                          "`{job=\"x\"}`)", "no fuzz coverage"),
    "time_fn:no_arg": ("time-of function without an argument (`hour()`)", "no fuzz coverage"),
    "or:const_lhs": ("`or` whose left operand is constant (`vector(0) or x`)", "no fuzz coverage"),
    "offset:negative": ("a negative `offset` (reads later samples)", "no fuzz coverage"),
    # D111 (v1.5 bug hunt, at its cap of 2 iterations)
    "absent_arg:synthetic_vs_scraped": ("inside an absent()/absent_over_time() argument, `unless` or `or` between a "
                                        "side that reads only scraper-synthetic series and a side that reads only "
                                        "scrape-produced series (e.g. `absent(max by (instance) (up unless on("
                                        "instance) rate(x[5m])))`)",
                                        "N22 inside absent (bug hunt 2): a scrape failure removes the scrape-produced "
                                        "side of a target while its synthetic side survives, so the argument gains "
                                        "an element; D54 assumes both sides of a pinned match vanish together"),
    "hist_arg:gated": ("histogram_quantile/histogram_fraction whose bucket argument contains a set operator, a "
                       "filter comparison or a vector-vector operator (recording rules expanded)",
                       "GAP-H (T2 discharge): bucket membership changes of a non-pooled argument; no fuzz coverage"),
    "join_under_aggregation:same_leaves_pooled_partner": ("below a pooling aggregation, a vector join of the same "
                                                          "selectors where exactly one side is aggregated (e.g. "
                                                          "`min by (c) (x / on(job) group_left() count by (job) (x))`)",
                                                          "N23 (the self-join exemption of D57/FN1 misses the pooled "
                                                          "partner's other series)"),
}


def out_of_core(root, identity=DEFAULT_IDENTITY_LABELS, excluded=None):
    excluded = CORE_EXCLUDED if excluded is None else excluded
    return sorted(t for t in constructs(root, identity) if t in excluded or _outside_whitelist(t))


def _outside_whitelist(t):
    """D103: a function or aggregation operator outside CORE_FNS / CORE_AGGS."""
    if t.startswith("fn:"):
        return t[3:] not in CORE_FNS and t != "fn:scalar"      # scalar() has its own CORE_EXCLUDED entry
    if t.startswith("agg:") and t not in _AGG_SHAPE_TAGS:
        return t[4:] not in CORE_AGGS
    return False
