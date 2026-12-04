"""Exact class of a resolved alert key: H2 (gate class) or H3 (survivorship class).

FORMAL_MODEL §2.3: "H3: the resolution path goes through a value change of a pooled aggregate; H2: it goes through
a gate conjunct". This module makes "the resolution path" operational with the oracle as ground truth: every
vector sub-expression of the rule (recording rules expanded) is evaluated at the resolving evaluation t_r in the
control world C and the loss world L (oracle pass 3), and a deterministic, outermost-first walk follows the
resolved key's element from the root down to the first node that explains the change.

Walk, mode LOST (node n, element labels e; e is output by n in C at t and absent or changed in L):
  V  e is output by n in L with a different value                                           => H3 (value change)
  absent in L:
  G1 `A and B`, `A unless B`: A's element e is still output in L (B's match closed / appeared)  => H2
     otherwise                                                                          => LOST(A, e)
  G2 vector-vector `A op B` (arithmetic or comparison; carrier = the "many" side: lhs, or rhs for group_right;
     the partner = the other side), e produced in C by carrier element c matched with partner element p:
     c is output in L and a partner element with p's matching signature is output in L
     (the comparison failed or the value changed)                                         => H3
     c is output in L and no partner element matches in L (the match failed, A29)         => LOST*(partner, p):
        the class of the partner's loss, where an own-series loss of the partner (a per-entity partner, D47
        "entity") is a presence gate => H2, and a pooled partner group that vanished is S => H3
     c is not output in L                                                                => LOST(carrier, c)
  O  `A or B`: e from A in C => LOST(A, e); e from B in C: B still outputs e in L (A's new element masks it)
     => H2, else LOST(B, e)
  S  pooled aggregation group (no grouping; or the group key carries no pinning identity label (instance, pod);
     or `without (L)` removes an identity label its members carry: the checker's notion, C1b/D51)  => H3
                                                                         (survivorship: the pooled group vanished)
     any other (entity-local) group => union of LOST(arg, m) over its changed members
  T  transparent: parentheses, vector-scalar operators (incl. filter comparisons with a constant), element
     functions, range functions over a recorded series, recording-rule references (definition evaluated at the
     referenced time, static labels applied)                                              => LOST(operand, ...)
     histogram_quantile: union of LOST(buckets, b) over the changed buckets of the group
  A  absent(X) / absent_over_time(X): APPEARED(X, x) for every element x of X in L
  R  a raw selector (or a range function over one)                                       => "own" (the element's
                                                                                        own series was lost)
Mode APPEARED (e absent in C, output in L) is the dual: `A and B` / `A unless B` with the carrier already in C
=> H2; a vector match with the carrier already in C => APPEARED(partner); a filter comparison or vector
comparison whose operand elements were all in C => H3 (value change);
an `or` whose rhs element was masked in C => H2; absent(X) appeared => LOST(X, x) for every x of X in C;
otherwise descend into the operand that gained the element.

The class set of a hazard is the union over the walk's end points. "own" (raw own-series loss reached without a
gate or a pooled aggregate) and "?" (the walk cannot be completed) are not classes: such hazards, and hazards whose
set is {H2, H3}, require the checker to warn BOTH classes with the observed manifestation (prop.covered_exact).
"""
from __future__ import annotations

import math

from gen import PINNING
from oracle_client import by_step, case_json, run_batch
from promql_ast import children, render, typ

ABSENCE = ("absent", "absent_over_time")
CMP = ("==", "!=", ">", "<", ">=", "<=")
HIST = ("histogram_quantile", "histogram_fraction")
NOVEC = ("vector", "time", "scalar", "pi")


def _step(case, t):
    return (t // case.eval_ms) * case.eval_ms


def needs(case, times):
    """{t_ms: [expression texts]}: every vector node of the rule at t (recording rules at their referenced time)."""
    need = {}

    def add(t, n):
        need.setdefault(t, {})[render(n)] = None

    def visit(n, t, depth=0):
        if depth > 60:
            return
        k = n.kind
        if k == "num":
            return
        if k == "msel":
            if n.inner.kind == "rec":
                visit(n.inner, t, depth + 1)
            return
        if typ(n) == "scalar":
            return
        add(t, n)
        if k == "rec":
            d = case.recs.get(n.name)
            if d is not None:
                visit(d.expr, _step(case, t - n.offset * 1000), depth + 1)
            return
        for c in children(n):
            visit(c, t, depth + 1)
    for t in times:
        visit(case.expr, t)
    return {t: list(v) for t, v in need.items()}


def items_for(case, times):
    """Oracle items (one per evaluation time) and their owners."""
    out = []
    for t, exprs in sorted(needs(case, times).items()):
        if t < 0 or t > case.end_ms:
            continue
        out.append(((case.id, t, exprs), case_json(case, exprs, (), q_range=(t, t))))
    return out


def collect(results):
    """[(owner, oracle result)] -> {t: {world: {text: {labels: [values]} or None}}}."""
    data = {}
    for (cid, t, exprs), r in results:
        slot = data.setdefault(t, {"control": {}, "loss": {}})
        for w in ("control", "loss"):
            wr = (r.get("worlds") or {}).get(w) if not r.get("err") else None
            ers = (wr or {}).get("exprs") or []
            for i, text in enumerate(exprs):
                er = ers[i] if i < len(ers) else None
                if wr is None or wr.get("rec_err") or er is None or er.get("err"):
                    slot[w][text] = None
                    continue
                d = {}
                for lab, _full, val in by_step(er).get(0, ()):
                    d.setdefault(lab, []).append(val)
                slot[w][text] = d
    return data


def _same(a, b):
    if len(a) != len(b):
        return False
    for x, y in zip(sorted(a, key=repr), sorted(b, key=repr)):
        if math.isnan(x) and math.isnan(y):
            continue
        if math.isnan(x) or math.isnan(y) or x != y:      # exact: both worlds come from the same engine
            return False
    return True


class _Fail(Exception):
    pass


class Walk:
    def __init__(self, case, data):
        self.case = case
        self.data = data
        self.steps = []

    # ------------------------------------------------------------------------------------- access ---
    def E(self, n, t, w):
        slot = self.data.get(t)
        if slot is None:
            raise _Fail(f"no evaluation at {t}")
        d = slot[w].get(render(n), "missing")
        if d == "missing":
            raise _Fail(f"not evaluated: {render(n)[:80]}")
        if d is None:
            raise _Fail(f"evaluation error: {render(n)[:80]}")
        return d

    def end(self, cls, why, n):
        self.steps.append(f"{cls}:{why}@{render(n)[:120]}")
        return {cls}

    # ------------------------------------------------------------------------------- vector match ---
    @staticmethod
    def _card(n):
        if n.group is None:
            return "one_to_one", ()
        return ("many_to_one" if n.group[0] == "left" else "one_to_many"), tuple(n.group[1])

    @staticmethod
    def _sig(n, e):
        m = n.match
        if m is None:
            return e
        d = dict(e)
        if m[0] == "on":
            return tuple((l, d.get(l, "")) for l in m[1])
        return frozenset((l, v) for l, v in e if l not in m[1])

    @staticmethod
    def _result(n, card, inc, em, eo):
        d = dict(em)
        if card == "one_to_one" and n.match is not None:
            if n.match[0] == "on":
                d = {l: v for l, v in d.items() if l in n.match[1]}
            else:
                d = {l: v for l, v in d.items() if l not in n.match[1]}
        do = dict(eo)
        for l in inc:
            if do.get(l, ""):
                d[l] = do[l]
            else:
                d.pop(l, None)
        return frozenset(d.items())

    def _pairs(self, n, t, w):
        """{output labels: (many-side element, one-side element)} of a vector-vector operator in world w."""
        card, inc = self._card(n)
        many, one = (n.rhs, n.lhs) if card == "one_to_many" else (n.lhs, n.rhs)
        M, O = self.E(many, t, w), self.E(one, t, w)
        osig = {}
        for eo in O:
            osig.setdefault(self._sig(n, eo), []).append(eo)
        out = {}
        for em in M:
            ps = osig.get(self._sig(n, em), [])
            if len(ps) != 1:
                continue
            r = self._result(n, card, inc, em, ps[0])
            out.setdefault(r, []).append((em, ps[0]))
        return out, many, one

    def _has_sig(self, n, side, sig, t, w):
        return any(self._sig(n, e) == sig for e in self.E(side, t, w))

    # ------------------------------------------------------------------------------------- groups ---
    @staticmethod
    def _proj(n, e):
        if n.grouping is None:
            return frozenset()
        if n.grouping == "by":
            return frozenset((l, v) for l, v in e if l in n.labels)
        return frozenset((l, v) for l, v in e if l not in n.labels)

    def _pooled(self, n, e, members):
        """A pooled aggregate group (the checker's syntactic notion, C1b/D51): no grouping; or the group key carries
        no pinning identity label; or `without` removes an identity label that its members carry."""
        if n.grouping is None or not any(l in PINNING for l, v in e):
            return True
        if n.grouping == "without":
            ident = set(self.case.identity()["identity"])
            present = {l for m in members for l, v in m}
            return bool(set(n.labels) & ident & present)
        return False

    def _rec(self, n, e, t, w):
        """(definition node, definition element, time) behind recorded element e of reference n in world w."""
        d = self.case.recs.get(n.name)
        if d is None:
            raise _Fail(f"unknown recording rule {n.name}")
        t2 = _step(self.case, t - n.offset * 1000)
        found = []
        for de in self.E(d.expr, t2, w):
            dd = dict(de)
            for l, v in d.labels:
                if v:
                    dd[l] = v
                else:
                    dd.pop(l, None)
            if frozenset(dd.items()) == e:
                found.append(de)
        if len(found) != 1:
            raise _Fail(f"recording rule {n.name}: {len(found)} definition elements for {sorted(e)}")
        return d.expr, found[0], t2

    # ---------------------------------------------------------------------------------------- LOST ---
    def lost(self, n, e, t, depth=0, partner=False):
        """partner=True below the conjunct side of a vector match: an own-series loss there is the loss of an
        entity's matching partner, a presence gate (H2)."""
        if depth > 80:
            raise _Fail("depth")
        k = n.kind
        own = ("H2", "entity partner series lost") if partner else ("own", "raw series lost")
        if k == "num":
            raise _Fail("constant changed")
        if k == "msel":
            if n.inner.kind == "sel":
                return self.end(own[0], own[1], n)
            return self.lost(n.inner, e, t, depth + 1, partner)
        C, L = self.E(n, t, "control"), self.E(n, t, "loss")
        if e not in C:
            raise _Fail(f"element not in control: {render(n)[:80]}")
        if e in L:
            if _same(C[e], L[e]):
                raise _Fail(f"element unchanged: {render(n)[:80]}")
            return self.end("H3", "value change", n)
        if k == "paren":
            return self.lost(n.expr, e, t, depth + 1, partner)
        if k == "sel":
            return self.end(own[0], own[1], n)
        if k == "rec":
            dn, de, t2 = self._rec(n, e, t, "control")
            return self.lost(dn, de, t2, depth + 1, partner)
        if k == "call":
            f = n.fn
            if f in ABSENCE:
                a = n.args[0]
                base = a.inner if a.kind == "msel" else a
                if base.kind == "sel":
                    raise _Fail("raw series appeared under absent")
                new = list(self.E(base, t, "loss"))
                if not new:
                    raise _Fail("absent: argument empty in loss")
                out = set()
                for x in new:
                    out |= self.appeared(base, x, t, depth + 1)
                return out
            if f in NOVEC or not n.args:
                raise _Fail("constant function changed")
            if f in HIST:
                B = n.args[-1]
                CB, LB = self.E(B, t, "control"), self.E(B, t, "loss")
                out = set()
                for b in CB:
                    if frozenset((l, v) for l, v in b if l != "le") == e and \
                            not (b in LB and _same(CB[b], LB[b])):
                        out |= self.lost(B, b, t, depth + 1, partner)
                if not out:
                    raise _Fail("histogram: no changed bucket")
                return out
            return self.lost(n.args[0], e, t, depth + 1, partner)
        if k == "agg":
            CA, LA = self.E(n.expr, t, "control"), self.E(n.expr, t, "loss")
            if self._pooled(n, e, [m for m in CA if self._proj(n, m) == e]):
                return self.end("H3", "pooled group vanished", n)
            out = set()
            for m in CA:
                if self._proj(n, m) == e and not (m in LA and _same(CA[m], LA[m])):
                    out |= self.lost(n.expr, m, t, depth + 1, partner)
            if not out:
                raise _Fail("aggregation: no changed member")
            return out
        if k == "bin":
            tl, tr = typ(n.lhs), typ(n.rhs)
            if tl == "scalar" and tr == "scalar":
                raise _Fail("scalar changed")
            if tl == "scalar" or tr == "scalar":
                return self.lost(n.rhs if tl == "scalar" else n.lhs, e, t, depth + 1, partner)
            if n.op in ("and", "unless"):
                if e in self.E(n.lhs, t, "loss"):
                    return self.end("H2", f"{n.op} conjunct", n)
                return self.lost(n.lhs, e, t, depth + 1, partner)
            if n.op == "or":
                if e in self.E(n.lhs, t, "control"):
                    return self.lost(n.lhs, e, t, depth + 1, partner)
                if e in self.E(n.rhs, t, "loss"):
                    return self.end("H2", "or: masked by the other branch", n)
                return self.lost(n.rhs, e, t, depth + 1, partner)
            pc, many, one = self._pairs(n, t, "control")
            cand = pc.get(e, [])
            if len(cand) != 1:
                raise _Fail(f"vector match: {len(cand)} carriers")
            em, eo = cand[0]
            if em in self.E(many, t, "loss"):
                if self._has_sig(n, one, self._sig(n, em), t, "loss"):
                    return self.end("H3", "comparison/value with both operands present", n)
                # the matching partner is missing: the class of its loss (an entity's own partner series: H2)
                self.steps.append(f"partner@{render(n)[:120]}")
                return self.lost(one, eo, t, depth + 1, True)
            return self.lost(many, em, t, depth + 1, partner)
        raise _Fail(f"node kind {k}")

    # ------------------------------------------------------------------------------------ APPEARED ---
    def appeared(self, n, e, t, depth=0):
        if depth > 80:
            raise _Fail("depth")
        k = n.kind
        if k in ("num", "sel"):
            raise _Fail("constant or raw series appeared")
        if k == "msel":
            if n.inner.kind == "sel":
                raise _Fail("raw series appeared")
            return self.appeared(n.inner, e, t, depth + 1)
        C, L = self.E(n, t, "control"), self.E(n, t, "loss")
        if e not in L or e in C:
            raise _Fail(f"element did not appear: {render(n)[:80]}")
        if k == "paren":
            return self.appeared(n.expr, e, t, depth + 1)
        if k == "rec":
            dn, de, t2 = self._rec(n, e, t, "loss")
            return self.appeared(dn, de, t2, depth + 1)
        if k == "call":
            f = n.fn
            if f in ABSENCE:
                a = n.args[0]
                base = a.inner if a.kind == "msel" else a
                old = list(self.E(base, t, "control"))
                if not old:
                    raise _Fail("absent: argument empty in control")
                if base.kind == "sel":
                    return self.end("own", "raw series lost (absent)", n)
                out = set()
                for x in old:
                    if x not in self.E(base, t, "loss"):
                        out |= self.lost(base, x, t, depth + 1)
                if not out:
                    raise _Fail("absent: no lost element")
                return out
            if f in NOVEC or not n.args:
                raise _Fail("constant function appeared")
            if f in HIST:
                B = n.args[-1]
                CB, LB = self.E(B, t, "control"), self.E(B, t, "loss")
                out = set()
                for b in LB:
                    if frozenset((l, v) for l, v in b if l != "le") == e and b not in CB:
                        out |= self.appeared(B, b, t, depth + 1)
                if not out:
                    raise _Fail("histogram: no appeared bucket")
                return out
            return self.appeared(n.args[0], e, t, depth + 1)
        if k == "agg":
            CA, LA = self.E(n.expr, t, "control"), self.E(n.expr, t, "loss")
            out = set()
            for m in LA:
                if self._proj(n, m) == e and m not in CA:
                    out |= self.appeared(n.expr, m, t, depth + 1)
            if not out:
                raise _Fail("aggregation: no appeared member")
            return out
        if k == "bin":
            tl, tr = typ(n.lhs), typ(n.rhs)
            if tl == "scalar" and tr == "scalar":
                raise _Fail("scalar appeared")
            if tl == "scalar" or tr == "scalar":
                v = n.rhs if tl == "scalar" else n.lhs
                if n.op in CMP and not n.bool_ and e in self.E(v, t, "control"):
                    return self.end("H3", "filter comparison became true", n)
                return self.appeared(v, e, t, depth + 1)
            if n.op in ("and", "unless"):
                if e in self.E(n.lhs, t, "control"):
                    return self.end("H2", f"{n.op} conjunct", n)
                return self.appeared(n.lhs, e, t, depth + 1)
            if n.op == "or":
                if e in self.E(n.lhs, t, "loss"):
                    return self.appeared(n.lhs, e, t, depth + 1)
                if e in self.E(n.rhs, t, "control"):
                    return self.end("H2", "or: unmasked by the other branch", n)
                return self.appeared(n.rhs, e, t, depth + 1)
            pl, many, one = self._pairs(n, t, "loss")
            cand = pl.get(e, [])
            if len(cand) != 1:
                raise _Fail(f"vector match: {len(cand)} carriers")
            em, eo = cand[0]
            if em in self.E(many, t, "control"):
                if self._has_sig(n, one, self._sig(n, em), t, "control"):
                    return self.end("H3", "comparison became true", n)
                # the matching partner appeared: the class of its appearance
                self.steps.append(f"partner@{render(n)[:120]}")
                return self.appeared(one, eo, t, depth + 1)
            return self.appeared(many, em, t, depth + 1)
        raise _Fail(f"node kind {k}")


def classify(case, data, key, t):
    """(class set, steps, failure) of resolved key `key` (frozenset of labels) at t_r = t."""
    w = Walk(case, data)
    try:
        cls = w.lost(case.expr, key, t)
        return frozenset(cls), w.steps, None
    except _Fail as exc:
        return frozenset({"?"}), w.steps, str(exc)
    except RecursionError:
        return frozenset({"?"}), w.steps, "recursion"


def attribute(cases, verdicts, workers=2):
    """Pass 3: evaluate every vector node at each hazard's t_r; set hz["cls"], hz["cls_steps"], hz["cls_fail"]."""
    owners, items = [], []
    for i, (c, v) in enumerate(zip(cases, verdicts)):
        hz = v.get("hazards") or []
        if not hz:
            continue
        for own, it in items_for(c, sorted({h["t_r_ms"] for h in hz})):
            owners.append((i, own))
            items.append(it)
    res = run_batch(items, workers=workers) if items else []
    per = {}
    for (i, own), r in zip(owners, res):
        # keyed by position, not case id: the shrinker gives all candidates of a chunk the same id (D108)
        per.setdefault(i, []).append((own, r))
    for i, (c, v) in enumerate(zip(cases, verdicts)):
        hz = v.get("hazards") or []
        if not hz:
            continue
        data = collect(per.get(i, []))
        for h in hz:
            key = frozenset(h["key"].items())
            cls, steps, fail = classify(c, data, key, h["t_r_ms"])
            h["cls"] = sorted(cls)
            h["cls_steps"] = steps[:6]
            h["cls_fail"] = fail
