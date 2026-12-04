"""Conversion of promql-parser ASTs into plain Python nodes, with recording-rule expansion.

The PyO3 bindings return fresh wrapper objects on every attribute access, so analysis results
cannot be memoised on them; this module converts the AST once into small Python objects.
Recording-rule references are expanded here (recursively, cycle-safe).
"""
from __future__ import annotations

import re

import promql_parser as pp

from .config import SET_OPS


class Node:
    kind = "node"


class Num(Node):
    kind = "num"

    def __init__(self, val):
        self.val = float(val)


class Str(Node):
    kind = "str"

    def __init__(self, val):
        self.val = val


class Sel(Node):
    kind = "sel"

    def __init__(self, name, matchers, offset, at):
        self.name = name
        self.matchers = matchers  # list of (label, op, value), op in Equal/NotEqual/Re/NotRe
        self.offset = offset
        self.at = at

    def eq_matchers(self):
        return {l: v for (l, op, v) in self.matchers if op == "Equal"}

    def text(self):
        return self.name or "{" + ",".join(f"{l}{_MOP.get(o, o)}{v!r}" for l, o, v in self.matchers) + "}"


_MOP = {"Equal": "=", "NotEqual": "!=", "Re": "=~", "NotRe": "!~"}


class Matrix(Node):
    kind = "matrix"

    def __init__(self, sel, range_s):
        self.sel = sel
        self.range_s = range_s


class Subq(Node):
    kind = "subq"

    def __init__(self, expr):
        self.expr = expr


class Agg(Node):
    kind = "agg"

    def __init__(self, op, grouping, param, expr, via):
        self.op = op
        self.grouping = grouping  # None | ("by", labels) | ("without", labels)
        self.param = param
        self.expr = expr
        self.via = via  # tuple of recording-rule names this node was expanded from

    def grouping_text(self):
        if self.grouping is None:
            return ""
        return f" {self.grouping[0]}({','.join(self.grouping[1])})"


class Bin(Node):
    kind = "bin"

    def __init__(self, op, lhs, rhs, return_bool, card, matching, include):
        self.op = op
        self.lhs = lhs
        self.rhs = rhs
        self.return_bool = return_bool
        self.card = card  # one_to_one | many_to_one | one_to_many | many_to_many
        self.matching = matching  # None | ("on", labels) | ("ignoring", labels)
        self.include = include  # group_left/group_right labels

    def modifier_text(self):
        s = ""
        if self.return_bool:
            s += " bool"
        if self.matching is not None:
            s += f" {self.matching[0]}({','.join(self.matching[1])})"
        if self.card == "many_to_one":
            s += " group_left" + (f"({','.join(self.include)})" if self.include else "")
        elif self.card == "one_to_many":
            s += " group_right" + (f"({','.join(self.include)})" if self.include else "")
        return s


class Call(Node):
    kind = "call"

    def __init__(self, fname, args):
        self.fname = fname
        self.args = args


class Paren(Node):
    kind = "paren"

    def __init__(self, expr):
        self.expr = expr


class Neg(Node):
    kind = "neg"

    def __init__(self, expr):
        self.expr = expr


class RecDef:
    def __init__(self, rec, node):
        self.rule_id = rec.get("rule_id")
        self.record = rec["record"]
        self.labels = dict(rec.get("labels") or {})
        self.file_path = rec.get("file_path")
        self.expr = rec.get("expr")
        self.rec = rec
        self.node = node


class Rec(Node):
    """A selector naming a recording rule. scope: same_file | same_repo | unresolved | cycle."""
    kind = "rec"

    def __init__(self, name, sel, defs, scope, assumed_ids=frozenset(), n_dropped=0, note=None):
        self.name = name
        self.sel = sel
        self.defs = defs
        self.scope = scope
        self.assumed_ids = assumed_ids
        self.n_dropped = n_dropped
        self.note = note


def _enum(x):
    return str(x).split(".")[-1]


CARD = {"OneToOne": "one_to_one", "ManyToOne": "many_to_one", "OneToMany": "one_to_many",
        "ManyToMany": "many_to_many"}


class Converter:
    """Converts one rule's AST; logs recording-rule expansions in `self.expansions`."""

    def __init__(self, index=None, identity=(), source_key=None, source_repo=None, file_path=None,
                 max_depth=12, name_matchers=True, name_regex_strict=True):
        self.index = index
        self.identity = tuple(identity)
        self.ctx = (source_key, source_repo, file_path)
        self.max_depth = max_depth
        self.name_matchers = name_matchers
        self.name_regex_strict = name_regex_strict
        self.expansions = []

    def convert(self, pn, stack=(), ctx=None):
        node = self._convert(pn, stack, ctx)
        if not stack:
            # PromQL text of the alert's own sub-expressions (used by v1 to probe pre-threshold values)
            node.src = str(pn)
        return node

    def _convert(self, pn, stack=(), ctx=None):
        ctx = ctx or self.ctx
        t = type(pn).__name__
        if t == "NumberLiteral":
            return Num(pn.val)
        if t == "StringLiteral":
            return Str(pn.val)
        if t == "ParenExpr":
            return Paren(self.convert(pn.expr, stack, ctx))
        if t == "UnaryExpr":
            return Neg(self.convert(pn.expr, stack, ctx))
        if t == "VectorSelector":
            matchers = [(m.name, _enum(m.op), m.value) for m in pn.matchers.matchers]
            for group in (pn.matchers.or_matchers or []):
                matchers += [(m.name, _enum(m.op), m.value) for m in group]
            sel = Sel(pn.name, matchers, pn.offset is not None, pn.at is not None)
            sel.offset_s = pn.offset.total_seconds() if pn.offset is not None else 0.0
            return self._maybe_rec(sel, stack, ctx)
        if t == "MatrixSelector":
            return Matrix(self.convert(pn.vector_selector, stack, ctx), pn.range.total_seconds())
        if t == "SubqueryExpr":
            sq = Subq(self.convert(pn.expr, stack, ctx))
            sq.range_s = pn.range.total_seconds() if pn.range is not None else 0.0
            return sq
        if t == "AggregateExpr":
            m = pn.modifier
            grouping = None
            if m is not None:
                grouping = ("by" if _enum(m.type) == "By" else "without", tuple(m.labels or ()))
            param = self.convert(pn.param, stack, ctx) if pn.param is not None else None
            return Agg(str(pn.op).lower(), grouping, param, self.convert(pn.expr, stack, ctx), stack)
        if t == "BinaryExpr":
            op = str(pn.op).lower()
            m = pn.modifier
            if m is None:
                card = "many_to_many" if op in SET_OPS else "one_to_one"
                return Bin(op, self.convert(pn.lhs, stack, ctx), self.convert(pn.rhs, stack, ctx),
                           False, card, None, ())
            matching = None
            if m.matching is not None:
                matching = ("on" if _enum(m.matching.type) == "Include" else "ignoring",
                            tuple(m.matching.labels or ()))
            return Bin(op, self.convert(pn.lhs, stack, ctx), self.convert(pn.rhs, stack, ctx),
                       bool(m.return_bool), CARD.get(_enum(m.card), "one_to_one"), matching,
                       tuple(m.group_labels or ()))
        if t == "Call":
            return Call(pn.func.name, [self.convert(a, stack, ctx) for a in pn.args])
        raise ValueError(f"unknown AST node type {t}")

    # --- recording rules ---------------------------------------------------------------------
    def _maybe_rec(self, sel, stack, ctx):
        name = sel.name
        if not name:
            if not self.name_matchers:
                return sel
            # D60 (gap N): a selector named only by `__name__` matchers can select a recording rule
            nm = [(op, v) for (l, op, v) in sel.matchers if l == "__name__"]
            eqs = [v for (op, v) in nm if op == "Equal"]
            if eqs:
                sel.name = eqs[0]
                sel.matchers = [m for m in sel.matchers if not (m[0] == "__name__" and m[1] == "Equal")]
                return self._maybe_rec(sel, stack, ctx)
            alts = None
            for op, v in nm:
                if op == "Re" and not _regex_may_match_colon(v or "", self.name_regex_strict):
                    alts = v
            if alts is None:
                # no positive `__name__` regex, or one that can match a `level:metric:op` name
                sel.name_unsupported = "name_matcher_may_select_recording_rule"
            elif self.index is not None and _any_fullmatch(alts, self.index.names):
                sel.name_unsupported = "name_matcher_selects_recording_rule"
            return sel
        scope, defs = (None, [])
        if self.index is not None:
            scope, defs = self.index.lookup(name, *ctx)
        if not defs:
            if ":" not in name:
                return sel
            assumed = prefix_identity(name, self.identity)
            self.expansions.append({"name": name, "scope": "unresolved", "n_defs": 0,
                                    "assumed_identity_labels": sorted(assumed)})
            return Rec(name, sel, [], "unresolved", assumed)
        if name in stack or len(stack) >= self.max_depth:
            assumed = prefix_identity(name, self.identity)
            self.expansions.append({"name": name, "scope": "cycle", "n_defs": len(defs),
                                    "assumed_identity_labels": sorted(assumed)})
            return Rec(name, sel, [], "cycle", assumed, note="recursion stopped (cycle or depth)")
        # keep definitions whose static labels do not contradict the selector's equality matchers
        eq = sel.eq_matchers()
        kept = [d for d in defs
                if all(d.get("labels", {}).get(k, v) == v for k, v in eq.items())]
        dropped = len(defs) - len(kept)
        note = None
        if not kept:
            kept, dropped, note = defs, 0, "no definition matched the selector's labels; all kept"
        rdefs = []
        for d in kept:
            ast = self.index.ast(d)
            if ast is None:
                continue
            dctx = (d.get("source_key"), d.get("source_repo"), d.get("file_path"))
            rdefs.append(RecDef(d, self.convert(ast, stack + (name,), dctx)))
        self.expansions.append({"name": name, "scope": scope, "n_defs": len(defs), "n_used": len(rdefs),
                                "depth": len(stack) + 1,
                                "selector_matchers_ignored": [f"{l}{_MOP.get(o, o)}{v}" for l, o, v in
                                                              sel.matchers if l != "__name__"]})
        if not rdefs:
            assumed = prefix_identity(name, self.identity)
            return Rec(name, sel, [], "unresolved", assumed, note="definitions failed to parse")
        return Rec(name, sel, rdefs, scope, n_dropped=dropped, note=note)


def _any_fullmatch(pattern, names):
    try:
        return any(re.fullmatch(pattern, x) for x in names)
    except re.error:
        return True


def _regex_may_match_colon(pattern, strict=True):
    """Conservative: can this RE2 pattern fully match a name containing ':'? True if it has a literal ':', an
    unescaped '.', a negated class, a shorthand class that admits ':' (\\S, \\W, \\D, \\p, \\P), or a class
    with ':'. Unparseable patterns count as True.

    strict (D79, N2; T2_DISCHARGE §10.4): also True for a class range that spans ':' (`[0-z]`), a hex or
    octal escape (`\\x3a`, `\\072`) and `\\C` (any byte)."""
    i, n = 0, len(pattern)
    while i < n:
        c = pattern[i]
        if c == "\\":
            nxt = pattern[i + 1:i + 2]
            if nxt in ("S", "W", "D", "p", "P", ":"):
                return True
            if strict and (nxt in ("x", "C") or nxt.isdigit()):
                return True
            i += 2
            continue
        if c in ".:":
            return True
        if c == "[":
            j = pattern.find("]", i + 2)
            if j < 0:
                return True
            body = pattern[i + 1:j]
            if body.startswith("^") or ":" in body or "\\S" in body or "\\W" in body or "\\D" in body:
                return True
            if strict and (_class_spans_colon(body) or re.search(r"\\(x|[0-7]|C|p|P)", body)):
                return True
            i = j + 1
            continue
        i += 1
    return False


def _class_spans_colon(body):
    """A range `a-b` inside a character class with a <= ':' <= b."""
    for m in re.finditer(r"(\\?.)-(\\?.)", body):
        lo, hi = m.group(1)[-1], m.group(2)[-1]
        if lo <= ":" <= hi:
            return True
    return False


def prefix_identity(name, identity):
    """Identity labels named in a recording rule's level prefix (`level:metric:ops`).

    The level is split on '_' and an identity label matches when its own '_'-separated tokens
    occur contiguously (so `pod_name` and `kubernetes_node` are recognised)."""
    level = name.split(":")[0]
    toks = [t for t in level.split("_") if t]
    out = set()
    for lab in identity:
        lt = lab.split("_")
        for i in range(len(toks) - len(lt) + 1):
            if toks[i:i + len(lt)] == lt:
                out.add(lab)
                break
    return frozenset(out)


def parse(expr):
    return pp.parse(expr)


def walk(node):
    """Yield every node, descending into recording-rule definitions."""
    yield node
    k = node.kind
    if k in ("paren", "neg", "subq"):
        yield from walk(node.expr)
    elif k == "matrix":
        yield from walk(node.sel)
    elif k == "agg":
        if node.param is not None:
            yield from walk(node.param)
        yield from walk(node.expr)
    elif k == "bin":
        yield from walk(node.lhs)
        yield from walk(node.rhs)
    elif k == "call":
        for a in node.args:
            yield from walk(a)
    elif k == "rec":
        for d in node.defs:
            yield from walk(d.node)


def walk_local(node):
    """Like walk() but treats recording-rule references as opaque series."""
    yield node
    k = node.kind
    if k in ("paren", "neg", "subq"):
        yield from walk_local(node.expr)
    elif k == "matrix":
        yield from walk_local(node.sel)
    elif k == "agg":
        if node.param is not None:
            yield from walk_local(node.param)
        yield from walk_local(node.expr)
    elif k == "bin":
        yield from walk_local(node.lhs)
        yield from walk_local(node.rhs)
    elif k == "call":
        for a in node.args:
            yield from walk_local(a)
