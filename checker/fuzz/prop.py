"""Property check of one case: T2's Haz_F(r, c, m) => (c, m) in Warn(r), with the oracle as ground truth.

For a case (rule r, database D, loss X at tau):
1. Exclusions (hypotheses violated or no evaluation): oracle/engine errors, duplicate alert keys
   (ErrDuplicateAlertLabelSet), C3 (a sub-expression is negative or infinite, or NaN not caused by scalar(),
   in either world at any evaluation).
2. Firing keys a: active at t_pre (last evaluation before tau) and at every later evaluation of the control.
3. Resolution: a is not active at some post-drain evaluation t > tau + W* of the loss world (PROOFS L0 / T2;
   for = 0 and keep_firing_for = 0, so active == firing). Resolutions only inside (tau, tau + W*] are
   transients and are counted, not checked.
4. Level from the support scope (support.py): Haz_F needs L3, or L1 with m = M-fallback.
5. Manifestation at the first resolving post-drain evaluation t_r, mirroring witness.py (pre_node, D38):
   - the pre-threshold expression P of the branch that holds a (spine: strip and/unless to the lhs; `or` to
     the branch that outputs a in the control; the outermost filter comparison to its vector operand);
   - M-vanish: P has no element compatible with a; M-fallback: P has one, but P with every constant `or`
     fallback removed has none, or P with every `or` replaced by its lhs had one in the control and has none
     now (forward substitution, K12 / lemma 6); else M-persist.
   M-persist therefore means: the pre-threshold element persists and either its comparison becomes false or an
   enclosing gate / matching conjunct closes while the value persists (FORMAL_MODEL §2.3, D14).
   Class (exact, attrib.py, oracle pass 3 at t_r): H2 (gate class) when the resolution path, followed top-down
   from the root, ends at an `and`/`unless` conjunct or an `or` mask whose carrier element persists, or at the
   per-entity partner of a failed vector match; H3 (survivorship class) when it ends at a value change (a pooled
   aggregate, an `or` substitution, a comparison with both operands present) or at a pooled aggregate group
   that vanished. `c_heuristic` keeps the old syntactic reading (H2 / H3 / '?') for comparison only.
6. Counterexample (finalize): some required pair (c, m) is not in Warn(r), where the required classes are the
   attributed class set; a set with both classes, an own-series end point ("own") or an incomplete walk ("?")
   requires BOTH (H2, m) and (H3, m). No '?' passes on its own.
   Tier B (FORMAL_MODEL A28: the value path's own support is entirely lost, i.e. L2) is counted separately and is
   not a counterexample; its count under the old all-support definition is the A28 sensitivity figure.
"""
from __future__ import annotations

import math

from oracle_client import by_step
from promql_ast import (Bin, Call, children, is_const, is_filter_cmp, map_nodes, render, replace_children, strip,
                        typ, walk, expand)
from support import level as support_level

GATE_FNS = ("absent", "absent_over_time", "scalar")


# ======================================================================================== planning ===
def _contains_or(n):
    return any(x.kind == "bin" and x.op == "or" for x in walk(n))


def _inline_or_recs(n, recs):
    """Inline recording-rule references whose definitions contain `or` (outside range selectors)."""
    from promql_ast import Paren, replace_children
    if n.kind == "msel":
        return n
    if n.kind == "rec" and n.name in recs and _contains_or(recs[n.name].expr):
        return Paren(_inline_or_recs(recs[n.name].expr, recs))
    cs = children(n)
    if not cs:
        return n
    return replace_children(n, [_inline_or_recs(c, recs) for c in cs])


def no_fallback(n, top=True):
    """Remove constant `or` fallbacks. top=True (D78): only those on the value path, i.e. reached from the root
    without passing an aggregation or the gate side of and/unless; top=False: everywhere."""
    def rec(x):
        if x.kind == "msel" or (top and x.kind == "agg"):
            return x
        if top and x.kind == "bin" and x.op in ("and", "unless"):
            return x._replace(lhs=rec(x.lhs))
        if x.kind == "bin" and x.op == "or" and is_const(x.rhs):
            return rec(x.lhs)
        cs = children(x)
        return replace_children(x, [rec(c) for c in cs]) if cs else x
    return rec(n)


def lhs_only(n, top=True):
    """Replace `or` by its lhs (substitution detection), with the same `top` meaning as no_fallback."""
    def rec(x):
        if x.kind == "msel" or (top and x.kind == "agg"):
            return x
        if top and x.kind == "bin" and x.op in ("and", "unless"):
            return x._replace(lhs=rec(x.lhs))
        if x.kind == "bin" and x.op == "or":
            return rec(x.lhs)
        cs = children(x)
        return replace_children(x, [rec(c) for c in cs]) if cs else x
    return rec(n)


def gate_like(n, recs, seen=None):
    seen = set() if seen is None else seen
    for x in walk(n):
        if x.kind == "bin" and x.op in ("and", "unless"):
            return True
        if x.kind == "bin" and x.op != "or" and typ(x.lhs) == "vector" and typ(x.rhs) == "vector":
            return True
        if x.kind == "call" and x.fn in GATE_FNS and not is_const(x):
            return True
        if x.kind == "rec" and x.name in recs and x.name not in seen:
            seen.add(x.name)
            if gate_like(recs[x.name].expr, recs, seen):
                return True
    return False


def spine(n, recs, gated=False, free=frozenset(), branch=None):
    """Leaves of the top-level set-operator chain: [(leaf node, gated, free labels, or-branch)]. Descending into a
    recording rule at the top frees its static labels (the definition's output does not carry them). The or-branch
    is the operand of the top-level `or` chain that holds the leaf (None without `or`): a gated leaf holds an
    output key only if its branch outputs it too."""
    n = strip(n)
    if n.kind == "rec" and n.name in recs and not n.matchers:
        return spine(recs[n.name].expr, recs, gated, free | {l for l, v in recs[n.name].labels}, branch)
    if n.kind == "bin" and n.op in ("and", "unless"):
        return spine(n.lhs, recs, True, free, branch)
    if n.kind == "bin" and n.op == "or":
        return spine(n.lhs, recs, gated, free, strip(n.lhs)) + spine(n.rhs, recs, gated, free, strip(n.rhs))
    return [(n, gated, free, branch)]


def pre_of(leaf):
    if is_filter_cmp(leaf):
        if typ(leaf.lhs) == "scalar" and typ(leaf.rhs) == "vector":
            return strip(leaf.rhs)
        return strip(leaf.lhs)
    return leaf


ELEMENTWISE = {"abs", "ceil", "floor", "round", "sqrt", "exp", "ln", "log2", "log10", "sgn", "clamp", "clamp_min",
               "clamp_max", "sort", "sort_desc", "timestamp", "hour", "minute", "month", "year", "day_of_month",
               "day_of_week", "day_of_year", "days_in_month"}


def inner_filter(leaf, recs=None):
    """A filter comparison reached from a non-comparison leaf through label-preserving wrappers (vector-scalar
    arithmetic, `bool` comparisons with a scalar, element functions, and range functions over a recorded
    series whose definition is reached the same way): the checker reads it as the condition (`resolve`
    descends through arithmetic, functions and recording rules, D56), while witness.pre_node keeps the whole
    leaf. Returns (filter node, static labels freed on the way) or None."""
    n = strip(leaf)
    seen = False
    free = set()
    while True:
        if seen and (is_filter_cmp(n) or (n.kind == "bin" and n.op in ("and", "unless"))):
            return n, frozenset(free)
        if n.kind == "bin" and n.op not in ("and", "or", "unless") and (typ(n.lhs) == "scalar") != (typ(n.rhs) == "scalar"):
            if is_filter_cmp(n):
                return None
            n = strip(n.rhs if typ(n.lhs) == "scalar" else n.lhs)
            seen = True
            continue
        if n.kind == "call" and n.fn in ELEMENTWISE and n.args and typ(n.args[0]) == "vector":
            n = strip(n.args[0])
            seen = True
            continue
        if n.kind == "call" and n.args and n.args[0].kind == "msel" and n.args[0].inner.kind == "rec" and recs and \
                n.args[0].inner.name in recs and n.fn not in ("absent_over_time", "count_over_time",
                                                              "present_over_time", "changes", "resets"):
            d = recs[n.args[0].inner.name]
            free |= {l for l, v in d.labels}
            n = strip(d.expr)
            seen = True
            continue
        if n.kind == "rec" and recs and n.name in recs and seen:
            d = recs[n.name]
            free |= {l for l, v in d.labels}
            n = strip(d.expr)
            continue
        return None


def thr_mode(leaf):
    """How an element of the vector threshold corresponds to an output key: through the match labels."""
    m = leaf.match
    if m and m[0] == "on":
        return ("on", tuple(m[1]))
    if m and m[0] == "ignoring":
        return ("drop", tuple(m[1]) + tuple(leaf.group[1] if leaf.group else ()))
    return ("exact", ())


def pre_mode(leaf):
    """How an element of the pre-threshold expression corresponds to an output key (engine.go resultMetric)."""
    if not is_filter_cmp(leaf) or typ(leaf.lhs) != "vector" or typ(leaf.rhs) != "vector":
        return ("exact", ())
    m = leaf.match
    if leaf.group:
        side, inc = leaf.group
        if side == "left":
            return ("drop", tuple(inc))
        if m and m[0] == "on":
            return ("on", tuple(m[1]))
        return ("drop", tuple(m[1] if m else ()) + tuple(inc))
    if m and m[0] == "on":
        return ("on", tuple(m[1]))
    if m and m[0] == "ignoring":
        return ("drop", tuple(m[1]))
    return ("exact", ())


def has_scalar(n, recs):
    for x in walk(n):
        if x.kind == "call" and x.fn == "scalar":
            return True
        if x.kind == "rec" and x.name in recs and has_scalar(recs[x.name].expr, recs):
            return True
    return False


class Plan:
    def __init__(self, case, max_sub=40):
        self.exprs = [render(case.expr)]
        idx = {self.exprs[0]: 0}

        def add(t):
            if t not in idx:
                idx[t] = len(self.exprs)
                self.exprs.append(t)
            return idx[t]
        self.leaves = []
        for leaf, gated, free, branch in spine(case.expr, case.recs):
            P = pre_of(leaf)
            d = {"leaf": add(render(leaf)), "pre": add(render(P)), "gated": gated, "cmp": is_filter_cmp(leaf),
                 "gate_like": gate_like(leaf, case.recs), "nofb": None, "lhs": None, "leaf_text": render(leaf),
                 "pre_text": render(P), "free": frozenset(free), "mode": pre_mode(leaf), "pre_node": P,
                 "alt_pre": None, "alt_mode": None, "alt_free": None, "vv_sel": False, "thr": None,
                 "thr_mode": None,
                 "branch": add(render(branch)) if (branch is not None and gated and branch is not leaf) else None}
            if is_filter_cmp(leaf) and typ(leaf.lhs) == "vector" and typ(leaf.rhs) == "vector":
                other = leaf.rhs if strip(leaf.lhs) is P or render(strip(leaf.lhs)) == render(P) else leaf.lhs
                d["vv_sel"] = not is_const(other)
                if d["vv_sel"]:
                    d["thr"], d["thr_mode"] = add(render(strip(other))), thr_mode(leaf)
            alt = None if is_filter_cmp(leaf) else inner_filter(leaf, case.recs)
            if alt is not None:
                inner = alt[0]
                if inner.kind == "bin" and inner.op in ("and", "unless"):     # inner gate: D14 reads it as H2/L3a
                    d["alt_pre"], d["alt_mode"] = add(render(strip(inner.lhs))), ("exact", ())
                else:
                    d["alt_pre"], d["alt_mode"] = add(render(pre_of(inner))), pre_mode(inner)
                d["alt_free"] = d["free"] | alt[1]
            Pi = _inline_or_recs(P, case.recs)
            if _contains_or(Pi):
                for tag, top in (("", True), ("_any", False)):
                    nf = no_fallback(Pi, top)
                    d["nofb" + tag] = add(render(nf)) if render(nf) != render(Pi) else None
                    lo = lhs_only(Pi, top)
                    d["lhs" + tag] = add(render(lo)) if render(lo) != render(Pi) else None
            else:
                d["nofb_any"] = d["lhs_any"] = None
            self.leaves.append(d)
        subs, scal = [], []
        for root in [case.expr] + [r.expr for r in case.recs.values()]:
            for x in walk(root):
                if x.kind in ("call", "agg", "bin") and typ(x) != "matrix":
                    t = render(x)
                    if t not in subs:
                        subs.append(t)
                        scal.append(has_scalar(x, case.recs))
        self.subs = subs[:max_sub]
        self.sub_scalar = scal[:max_sub]


# ========================================================================================= checking ===
def _proj(labs, mode, free):
    d = dict(labs)
    kind, L = mode
    if kind == "on":
        return frozenset((l, d.get(l, "")) for l in L)
    drop = set(free) | (set(L) if kind == "drop" else set())
    return frozenset((k, v) for k, v in d.items() if k not in drop and v != "")


def corresponds(key, labs, mode=("exact", ()), free=frozenset()):
    """Element labels `labs` (frozenset of (k, v), no __name__) correspond to the alert key `key`."""
    return _proj(labs, mode, free) == _proj(key, mode, free)


def has_corr(key, elems, mode=("exact", ()), free=frozenset()):
    return any(corresponds(key, e[0], mode, free) for e in elems)


def own_lost(case, key):
    """D37's operational L2 test: the key carries a pinning identity value of a lost target."""
    lost = set(case.loss["targets"])
    kd = dict(key)
    pods = {t.pod for t in case.targets if t.id in lost}
    return kd.get("instance") in lost or kd.get("pod") in pods


def check(case, plan, res, warn):
    v = {"id": case.id, "status": "ok", "excl": None, "firing": 0, "hazards": [], "transients": 0,
         "nonhazard": {}, "warn_level": warn["level"] if warn else None}
    if res.get("err"):
        v.update(status="excluded", excl="oracle_error", detail=res["err"][:300])
        return v
    W = res["worlds"]
    for w in ("control", "loss"):
        wr = W.get(w) or {}
        if wr.get("rec_err"):
            v.update(status="excluded", excl="engine_error", detail=wr["rec_err"][:300])
            return v
        if wr["exprs"][0].get("err"):
            v.update(status="excluded", excl="engine_error", detail=wr["exprs"][0]["err"][:300])
            return v
    # C3 (A0, A0') in both worlds, on every sub-expression
    for w in ("control", "loss"):
        for i, sf in enumerate(W[w].get("sub") or ()):
            if sf.get("err"):
                continue                     # sub-expressions of a valid rule can still fail alone (rare)
            if sf["neg"] or sf["inf"] or (sf["nan"] and not plan.sub_scalar[i]):
                v.update(status="excluded", excl="C3", detail=f"{w}: {plan.subs[i]} neg={sf['neg']} "
                                                             f"inf={sf['inf']} nan={sf['nan']}")
                return v
    E = {w: by_step(W[w]["exprs"][0]) for w in ("control", "loss")}
    for w in ("control", "loss"):
        for st, els in E[w].items():
            keys = [e[0] for e in els]
            if len(set(keys)) != len(keys):
                v.update(status="excluded", excl="dup_key", detail=f"{w} step {st}")
                return v
    if warn and warn["level"] == "unsupported":
        v.update(status="unsupported", detail=",".join(warn["unsupported"]))
        return v
    em = case.eval_ms
    sp = case.t_pre_ms // em
    last = case.end_ms // em
    post = [s for s in range(sp, last + 1) if s * em > case.tau_ms + case.wstar_ms]
    drain = [s for s in range(sp, last + 1) if case.tau_ms < s * em <= case.tau_ms + case.wstar_ms]
    if not post:
        v.update(status="excluded", excl="no_post_drain")
        return v
    ctl_sets = {s: {e[0] for e in E["control"].get(s, ())} for s in range(sp, last + 1)}
    loss_sets = {s: {e[0] for e in E["loss"].get(s, ())} for s in range(sp, last + 1)}
    firing = [k for k in ctl_sets[sp] if all(k in ctl_sets[s] for s in range(sp, last + 1))]
    v["firing"] = len(firing)
    if not firing:
        return v
    aux = {}

    def A(i, w):
        if i is None:
            return None
        if (i, w) not in aux:
            aux[(i, w)] = by_step(W[w]["exprs"][i])
        return aux[(i, w)]
    for key in sorted(firing, key=lambda k: sorted(k)):
        if key not in loss_sets[sp]:
            continue
        res_steps = [s for s in post if key not in loss_sets[s]]
        if not res_steps:
            if any(key not in loss_sets[s] for s in drain):
                v["transients"] += 1
            continue
        tr = res_steps[0]
        lvl, det = support_level(case, dict(key))
        # leaf holding the key in the control (its output element is the alert element itself)
        leaf = None
        for d in plan.leaves:
            if has_corr(key, A(d["leaf"], "control").get(sp, ()), free=d["free"]) and (
                    d["branch"] is None or has_corr(key, A(d["branch"], "control").get(sp, ()), free=d["free"])):
                leaf = d
                break
        m, c, m_any, nan_pre, thr_gone = "?", "?", "?", False, False
        if leaf is not None:
            mode, free = leaf["mode"], leaf["free"]
            P_loss = A(leaf["pre"], "loss").get(tr, ())

            def fb(nf, lo):
                # M-fallback: the element exists only through a fallback / substitute that took over after the loss
                if nf is not None and has_corr(key, A(nf, "control").get(tr, ()), mode, free) and \
                        not has_corr(key, A(nf, "loss").get(tr, ()), mode, free):
                    return True
                return lo is not None and has_corr(key, A(lo, "control").get(tr, ()), mode, free) \
                    and not has_corr(key, A(lo, "loss").get(tr, ()), mode, free)
            if not has_corr(key, P_loss, mode, free):
                m = m_any = "M-vanish"
            else:
                m = "M-fallback" if fb(leaf["nofb"], leaf["lhs"]) else "M-persist"          # D78 reading
                m_any = "M-fallback" if fb(leaf["nofb_any"], leaf["lhs_any"]) else "M-persist"  # any depth
                nan_pre = all(math.isnan(e[2]) for e in P_loss if corresponds(key, e[0], mode, free))
                if "M-fallback" in (m, m_any) and leaf["thr"] is not None and \
                        has_corr(key, A(leaf["thr"], "control").get(tr, ()), leaf["thr_mode"]) and \
                        not has_corr(key, A(leaf["thr"], "loss").get(tr, ()), leaf["thr_mode"]):
                    # the vector threshold lost its element: the output goes while the pre-threshold value persists
                    # (here through a fallback); D47/D88 read this as M-persist, the fallback does not resolve it
                    m = m_any = "M-persist"
                    thr_gone = True
            if has_corr(key, A(leaf["leaf"], "loss").get(tr, ()), free=free):
                c = "H2"           # the condition still holds; a gate above closed (D14)
            elif not leaf["gate_like"]:
                c = "H3"
        hz = {"key": dict(key), "level": lvl, "m": m, "m_any_depth": m_any, "c_heuristic": c, "t_r_ms": tr * em,
              "support": det, "own_lost": own_lost(case, key),
              "pre_support_lost": pre_support_lost(case, leaf, key) if (leaf and m == "M-vanish") else False,
              "leaf": leaf["leaf_text"] if leaf else None, "pre": leaf["pre_text"] if leaf else None,
              "defdiff_threshold_vanished": thr_gone, "nan_pre": nan_pre}
        if lvl == "L1" and m == "M-fallback" and leaf is not None and leaf["vv_sel"]:
            # the vector threshold is lost too (L1): the output vanishes; the fallback does not cause the resolution
            v["nonhazard"]["L1_vector_threshold_lost"] = v["nonhazard"].get("L1_vector_threshold_lost", 0) + 1
            continue
        if lvl == "L1" and m == "M-fallback" and c == "H2":
            # the condition still holds on the fallback value; a gate whose support is entirely lost (L1) closed:
            # total loss, not a fallback resolution (convergence loop, core_it2 ceA05)
            v["nonhazard"]["L1_gate_lost"] = v["nonhazard"].get("L1_gate_lost", 0) + 1
            continue
        if not (lvl == "L3" or (lvl == "L1" and m == "M-fallback")):
            v["nonhazard"][lvl] = v["nonhazard"].get(lvl, 0) + 1
            continue
        if leaf is not None and leaf["alt_pre"] is not None:
            # a filter below label-preserving wrappers ((x > c) * 2): the checker reads the inner filter as the
            # condition; its manifestation is accepted too (finalize)
            hz["m_inner_filter"] = "M-persist" if has_corr(key, A(leaf["alt_pre"], "loss").get(tr, ()),
                                                           leaf["alt_mode"], leaf["alt_free"]) else "M-vanish"
        # tier B ("own-support vanish"): the pre-threshold element vanished because all of its own support was
        # lost; only partner support (gates, thresholds, scalar(), joins outside it) survives. L2 by FORMAL_MODEL
        # A28 (the level is decided on the value path); kept for the A28 sensitivity count.
        hz["tier"] = "B" if (hz["own_lost"] or hz["pre_support_lost"]) else "A"
        v["hazards"].append(hz)
    if not warn:
        for h in v["hazards"]:
            h["ce"] = h["ce_row"] = None
    return v


def required_classes(cls):
    """The classes the checker must warn for a hazard with attributed class set `cls` (attrib.py): the set itself
    when it is a non-empty subset of {H2, H3}; both classes when the walk ended at an own-series loss ("own") or
    could not be completed ("?"). A '?' never passes on its own."""
    s = set(cls or ())
    if s and s <= {"H2", "H3"}:
        return frozenset(s)
    return frozenset({"H2", "H3"})


def covered_exact(pairs, cls, m):
    """Every required (class, m) pair is warned. m == '?' (no spine leaf holds the key) requires the pair for
    some manifestation of each required class."""
    if not pairs:
        return False
    req = required_classes(cls)
    if m == "?":
        return all(any(c2 == c for c2, _m2 in pairs) for c in req)
    return all((c, m) in pairs for c in req)


def finalize(v, warn):
    """Counterexample decision after class attribution (attrib.attribute sets h["cls"])."""
    if warn:
        for h in v["hazards"]:
            cls = h.get("cls") or ["?"]
            h["c"] = "+".join(cls)
            h["cls_kind"] = ("exact" if len(cls) == 1 and cls[0] in ("H2", "H3") else
                             "both" if set(cls) == {"H2", "H3"} else "unresolved")
            m = h["m"]
            for f, pairs in (("ce", warn["pairs"]), ("ce_row", warn["pairs_row"])):
                ok = covered_exact(pairs, cls, m)
                if not ok and h.get("m_inner_filter") and covered_exact(pairs, cls, h["m_inner_filter"]):
                    ok = True
                    if f == "ce":
                        h["defdiff_inner_filter"] = True
                if not ok and h["nan_pre"] and covered_exact(pairs, cls, "M-vanish"):
                    # a pre-threshold element that persists with value NaN is M-persist literally (§2.3) and
                    # "acts as vanish" for the checker (T2_DISCHARGE §10.5, D55); either label is accepted
                    ok = True
                    if f == "ce":
                        h["defdiff_nan_as_vanish"] = True
                h[f] = not ok
            # definitional difference (D78): M-fallback under an aggregation counts as M-persist for the checker
            h["defdiff_m_fallback"] = h["m_any_depth"] == "M-fallback" and m != "M-fallback" and \
                not covered_exact(warn["pairs"], cls, "M-fallback")
    else:
        for h in v["hazards"]:
            h.setdefault("defdiff_m_fallback", False)
    if any(h.get("ce") and h["tier"] == "A" for h in v["hazards"]):
        v["status"] = "ce"
    elif any(h.get("ce") for h in v["hazards"]):
        v["status"] = "ce_own"
    return v


def pre_support_lost(case, leaf, key):
    """Every scrape-produced series on the value path of the pre-threshold element is lost (support through
    scalar()/function parameters, and/unless gates and scraper-synthetic survivors is not counted)."""
    from support import Con, Support, series_lost

    class Primary(Support):
        def supp(self, n, con):
            if con is None:
                return set()
            if n.kind == "call" and n.args and n.fn not in ("absent", "absent_over_time"):
                if n.fn in ("scalar", "vector") or self._dead(n):
                    return set()
                i = 1 if n.fn == "histogram_quantile" else 0
                return self.supp(n.args[i], con.drop({"le"}) if i else con)
            if n.kind == "bin":
                tl, tr = typ(n.lhs), typ(n.rhs)
                if tl == "scalar" and tr == "scalar":
                    return set()
                if tl == "scalar":
                    return self.supp(n.rhs, con)
                if tr == "scalar":
                    return self.supp(n.lhs, con)
                if n.op in ("and", "unless"):
                    return self.supp(n.lhs, con)
            return Support.supp(self, n, con)
    kind, L = leaf["mode"]
    free = set(leaf["free"])
    kd = {k: v for k, v in key}
    if kind == "on":
        con = Con({l: kd.get(l, "") for l in L}, False)
    else:
        drop = free | (set(L) if kind == "drop" else set())
        con = Con({k: v for k, v in kd.items() if k not in drop}, True, {"__name__"} | drop)
    sp = Primary(case.series, case.recs, case.scrape_ms)
    S = sp.supp(leaf["pre_node"], con)
    by_sid = {s["sid"]: s for s in case.series}
    S = [by_sid[i] for i in S]
    lost = [series_lost(s, case.loss) for s in S]
    # scraper-synthetic survivors (up / scrape_* under a scrape failure) do not count as surviving own support
    return bool(S) and any(lost) and all(l or s.get("synthetic") for s, l in zip(S, lost))


def covered(pairs, c, m):
    """Legacy wildcard test ('?' matches any class); used only for the heuristic comparison column."""
    if not pairs:
        return False
    for c2, m2 in pairs:
        if m != "?" and m2 != m:
            continue
        if c != "?" and c2 != c:
            continue
        return True
    return False
