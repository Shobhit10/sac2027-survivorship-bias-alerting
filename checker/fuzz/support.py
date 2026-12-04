"""Static support scope Supp(a) of an alert key (FORMAL_MODEL §2.1) and the level of a loss (§2.2-2.3).

Supp is computed over the case's database (all series, all times: generated series span the whole timeline),
by propagating a label constraint from the key down the expression tree:
- aggregations: the whole group, including elements a filter below removes (values are ignored);
- joins and set operators: both sides, restricted to the matching labels (match / exclusion witnesses); for a
  group_left/right join on(L), an element of the "one" side counts when it is matched with an element of the
  key's group, or when no element of the "many" side has its match key at all (a failed match is a filter,
  FORMAL_MODEL A29); it does not count when it is matched only into other groups (A28, convergence loop);
  symmetrically (D106), when the join copies labels I from the "one" side (group_x(I), I non-empty), an element of
  the "many" side counts only when its match key has a "one" element that can supply the key's values of I, or,
  when the key has none of the labels I, no "one" element at all (a failed match is a filter, and an unmatched
  element carries no copied label; T2_DISCHARGE §11.2 VSupp): the copied labels decide its group;
- `absent`, `scalar`, `vector`: the whole argument;
- recording-rule references: through the definition, with static labels taken into account (K8).
Label semantics follow promql/engine.go resultMetric (v3.15.0): one-to-one `on(L)` keeps only L, one-to-one
`ignoring(L)` drops L, group_x(I) copies I from the "one" side; aggregations keep `by` labels / drop `without`.
The metric name is ignored throughout (alert keys drop it).
"""
from __future__ import annotations

import re

from promql_ast import strip, typ

_RE_CACHE = {}
# functions that need two samples in the window; with a window no longer than the scrape interval they never
# output anything, so the series under them feed no value (dead support; A28 "series that feed the value")
TWO_SAMPLE_FNS = frozenset({"rate", "irate", "increase", "delta", "idelta", "deriv", "predict_linear"})
# D106 (holdout 1, ceH01): restrict the "many" side of a group_x(I) on(L) join through the copied labels I. False
# reproduces the frozen v1.4 harness (used only to re-classify holdout 1).
MANY_SIDE_INCLUDE_RESTRICT = True


def _re(p):
    r = _RE_CACHE.get(p)
    if r is None:
        r = _RE_CACHE[p] = re.compile(p)
    return r


class Con:
    __slots__ = ("req", "exact", "exempt")

    def __init__(self, req=None, exact=False, exempt=frozenset()):
        self.req = dict(req or {})
        self.exact = exact
        self.exempt = frozenset(exempt)

    def matches(self, labels):
        for l, v in self.req.items():
            if l in self.exempt:
                continue
            if labels.get(l, "") != v:
                return False
        if self.exact:
            for l, v in labels.items():
                if l == "__name__" or l in self.exempt or v == "":
                    continue
                if l not in self.req:
                    return False
        return True

    def restrict(self, L):
        """Constraint on the labels L only (a match key or `by` labels)."""
        req = {}
        for l in L:
            if l in self.exempt:
                continue
            if l in self.req:
                req[l] = self.req[l]
            elif self.exact:
                req[l] = ""
        return Con(req, False)

    def drop(self, W):
        """Labels W become free (without / ignoring / copied labels); exactness is kept on the others."""
        return Con({l: v for l, v in self.req.items() if l not in W}, self.exact, self.exempt | set(W))

    def add(self, l, v):
        if l in self.req and self.req[l] != v:
            return None
        c = Con(self.req, self.exact, self.exempt)
        c.req[l] = v
        return c


TOP = Con()


class Support:
    """supp(n, con) -> set of series ids; poss(n, con) -> can n output an element satisfying con at all.
    A partner's support (a scalar operand, a function parameter, the other side of a join or set operator)
    counts only when the side that carries the element can produce it (FORMAL_MODEL §2.1: "both sides restricted
    to the matching labels")."""

    def __init__(self, series, recs, scrape_ms=None):
        self.series = series
        self.recs = recs
        self.scrape_ms = scrape_ms
        self.by_name = {}
        self._poss = {}
        self._vals = {}
        for s in series:
            self.by_name.setdefault(s["labels"]["__name__"], []).append(s)
            for l, v in s["labels"].items():
                self._vals.setdefault(l, {""}).add(v)

    def poss(self, n, con):
        if con is None:
            return False
        key = (id(n), tuple(sorted(con.req.items())), con.exact, con.exempt)
        r = self._poss.get(key)
        if r is None:
            r = self._poss[key] = self._possible(n, con)
        return r

    def _possible(self, n, con):
        k = n.kind
        if k == "paren":
            return self.poss(n.expr, con)
        if k == "num":
            return True
        if k == "sel":
            return any(con.matches(s["labels"]) for s in self.sel_series(n))
        if k == "msel":
            return self.poss(n.inner, con)
        if k == "rec":
            c = self._rec_con(n, con)
            return c is not None and self.poss(self.recs[n.name].expr, c)
        if k == "call":
            f, a = n.fn, n.args
            if self._dead(n):
                return False
            if f == "vector":
                return con.matches({})
            if f in ("absent", "absent_over_time"):
                inner = a[0].inner if a[0].kind == "msel" else strip(a[0])
                labs = {l: v for l, op, v in getattr(inner, "matchers", ()) if op == "="}
                return con.matches(labs)
            if f in ("scalar", "time", "pi") or not a:
                return True
            if f == "histogram_quantile":
                return self.poss(a[1], con.drop({"le"}))
            return self.poss(a[0], con)
        if k == "agg":
            if n.grouping == "by":
                return self.poss(n.expr, con.restrict(n.labels))
            if n.grouping == "without":
                return self.poss(n.expr, con.drop(set(n.labels)))
            return con.matches({}) and self.poss(n.expr, TOP)
        if k == "bin":
            tl, tr = typ(n.lhs), typ(n.rhs)
            if tl == "scalar" and tr == "scalar":
                return True
            if tl == "scalar":
                return self.poss(n.rhs, con)
            if tr == "scalar":
                return self.poss(n.lhs, con)
            mk = self._mkey(n, con)
            if n.op in ("and", "unless"):
                return self.poss(n.lhs, con)
            if n.op == "or":
                return self.poss(n.lhs, con) or self.poss(n.rhs, con)
            cm, co, many, one = self._join_cons(n, con)
            return self.poss(many, cm) and self.poss(one, co)
        return True

    def _dead(self, n):
        """A two-sample range function whose window holds at most one sample (window <= scrape interval)."""
        if not self.scrape_ms or n.fn not in TWO_SAMPLE_FNS or not n.args:
            return False
        a = strip(n.args[0])
        return a.kind == "msel" and a.inner.kind == "sel" and a.rng * 1000 <= self.scrape_ms

    @staticmethod
    def _mkey(n, c):
        m = n.match
        if m and m[0] == "on":
            return c.restrict(m[1])
        if m and m[0] == "ignoring":
            return c.drop(set(m[1]))
        return c

    def _join_cons(self, n, con):
        m = n.match
        if not n.group:
            c = self._mkey(n, con)
            return c, c, n.lhs, n.rhs
        side, inc = n.group
        many, one = (n.lhs, n.rhs) if side == "left" else (n.rhs, n.lhs)
        if m and m[0] == "on":
            cm = con.drop(set(inc))
            co = con.restrict(set(m[1]) | set(inc))
        else:
            L = set(m[1]) if m else set()
            cm = con.drop(set(inc) & L) if L else con
            co = con.drop(L)
        return cm, co, many, one

    def _rec_con(self, n, con):
        d = self.recs.get(n.name)
        if d is None:
            return None
        c = con
        for l, op, v in n.matchers:
            if op == "=" and c is not None:
                c = c.add(l, v)
        if c is None:
            return None
        for l, v in d.labels:
            if l in c.req and l not in c.exempt and c.req[l] != v:
                return None
            c = c.drop({l})
        return c

    def sel_series(self, sel):
        out = []
        for s in self.by_name.get(sel.name, ()):
            ok = True
            for l, op, v in sel.matchers:
                x = s["labels"].get(l, "")
                if op == "=":
                    ok = x == v
                elif op == "!=":
                    ok = x != v
                elif op == "=~":
                    ok = _re(v).fullmatch(x) is not None
                elif op == "!~":
                    ok = _re(v).fullmatch(x) is None
                if not ok:
                    break
            if ok:
                out.append(s)
        return out

    def supp(self, n, con):
        if con is None or not self.poss(n, con):
            return set()
        k = n.kind
        if k == "paren":
            return self.supp(n.expr, con)
        if k == "num":
            return set()
        if k == "sel":
            return {s["sid"] for s in self.sel_series(n) if con.matches(s["labels"])}
        if k == "msel":
            return self.supp(n.inner, con)
        if k == "rec":
            return self.supp(self.recs[n.name].expr, self._rec_con(n, con))
        if k == "call":
            f, a = n.fn, n.args
            if self._dead(n):
                return set()
            if f in ("absent", "absent_over_time", "scalar", "vector"):
                return self.supp(a[0], TOP) if a else set()
            if not a:
                return set()
            if f == "histogram_quantile":
                return self.supp(a[0], TOP) | self.supp(a[1], con.drop({"le"}))
            out = self.supp(a[0], con)
            for x in a[1:]:
                out |= self.supp(x, TOP)
            return out
        if k == "agg":
            if n.grouping == "by":
                return self.supp(n.expr, con.restrict(n.labels))
            if n.grouping == "without":
                return self.supp(n.expr, con.drop(set(n.labels)))
            return self.supp(n.expr, TOP)
        if k == "bin":
            tl, tr = typ(n.lhs), typ(n.rhs)
            if tl == "scalar" and tr == "scalar":
                return self.supp(n.lhs, TOP) | self.supp(n.rhs, TOP)
            if tl == "scalar":
                return self.supp(n.lhs, TOP) | self.supp(n.rhs, con)
            if tr == "scalar":
                return self.supp(n.lhs, con) | self.supp(n.rhs, TOP)
            if n.op in ("and", "unless"):
                return self.supp(n.lhs, con) | self.supp(n.rhs, self._mkey(n, con))
            if n.op == "or":
                # the element comes from one side; the other side's elements with the same match key are its
                # exclusion witnesses
                mk = self._mkey(n, con)
                out = set()
                if self.poss(n.lhs, con):
                    out |= self.supp(n.lhs, con) | self.supp(n.rhs, mk)
                if self.poss(n.rhs, con):
                    out |= self.supp(n.rhs, con) | self.supp(n.lhs, mk)
                return out
            cm, co, many, one = self._join_cons(n, con)
            if n.group and n.match and n.match[0] == "on" and n.match[1]:
                part = self._one_supp(n, cm, co, many, one)
                mpart = self._many_supp(n, cm, co, many, one) \
                    if (n.group[1] and MANY_SIDE_INCLUDE_RESTRICT) else None
                if mpart is None:
                    mpart = self.supp(many, cm)
                if part is not None:
                    return mpart | part
                return mpart | self.supp(one, co)
            return self.supp(many, cm) | self.supp(one, co)
        raise ValueError(k)

    def _one_supp(self, n, cm, co, many, one, limit=512):
        """Support of the "one" side of a group_x join on(L): match keys (values of L from the case's series)
        under which a many-side element of the key's group exists, or no many-side element exists at all."""
        import itertools
        L = list(n.match[1])
        doms = [sorted(self._vals.get(l, {""})) for l in L]
        size = 1
        for d in doms:
            size *= len(d)
        if size > limit:
            return None
        out = set()
        for vals in itertools.product(*doms):
            c_one, c_many = co, cm
            for l, v in zip(L, vals):
                # the match key binds l even where an enclosing `without` freed it
                c_one = Con(c_one.req, c_one.exact, c_one.exempt - {l}).add(l, v) if c_one is not None else None
                c_many = Con(c_many.req, c_many.exact, c_many.exempt - {l}).add(l, v) if c_many is not None else None
            if c_one is None:
                continue
            if (c_many is not None and self.poss(many, c_many)) or not self.poss(many, Con(dict(zip(L, vals)))):
                out |= self.supp(one, c_one)
        return out

    def _many_supp(self, n, cm, co, many, one, limit=512):
        """D106: support of the "many" side of a group_x(I) join on(L), I non-empty: the elements whose match key
        (values of L) has a "one" element satisfying the key's constraint on L and I; or, if the key's constraint
        allows every label of I to be absent, no "one" element at all (a failed match is a filter, A29, and an
        unmatched element carries no copied label). An element matched only with "one" elements that carry other
        values of I belongs to other groups (its output labels take I from its partner) and is not support."""
        import itertools
        L = list(n.match[1])
        doms = [sorted(self._vals.get(l, {""})) for l in L]
        size = 1
        for d in doms:
            size *= len(d)
        if size > limit:
            return None
        inc_absent_ok = co is not None and all(co.req.get(l, "") == "" for l in n.group[1] if l not in co.exempt)
        out = set()
        for vals in itertools.product(*doms):
            c_one, c_many = co, cm
            for l, v in zip(L, vals):
                c_one = Con(c_one.req, c_one.exact, c_one.exempt - {l}).add(l, v) if c_one is not None else None
                c_many = Con(c_many.req, c_many.exact, c_many.exempt - {l}).add(l, v) if c_many is not None else None
            if c_many is None:
                continue
            if (c_one is not None and self.poss(one, c_one)) or \
                    (inc_absent_ok and not self.poss(one, Con(dict(zip(L, vals))))):
                out |= self.supp(many, c_many)
        return out


def series_lost(s, loss):
    if s["target"] not in loss["targets"]:
        return False
    if loss["event"] == "scrape_failure" and s.get("synthetic") in ("up", "zero", "duration"):
        return False     # scraper-synthetic series survive a scrape failure (with value 0)
    return True


def level(case, key):
    """('L1'|'L2'|'L3'|'L0', details) of the case's loss for alert key `key` (labels without __name__).
    L0: nothing of the key's support is lost (not a hazard under any level)."""
    sp = Support(case.series, case.recs, case.scrape_ms)
    S = sp.supp(case.expr, Con(key, exact=True, exempt={"__name__"}))
    Ev = sp.supp(case.expr, TOP)
    by_sid = {s["sid"]: s for s in case.series}
    lost = {sid for sid in (S | Ev) if series_lost(by_sid[sid], case.loss)}
    surv = S - lost
    det = {"supp": len(S), "supp_lost": len(S & lost), "ev": len(Ev), "ev_lost": len(Ev & lost)}
    if Ev and not (Ev - lost):
        return "L1", det
    if not (S & lost):
        return "L0", det
    if surv:
        return "L3", det
    return "L2", det
