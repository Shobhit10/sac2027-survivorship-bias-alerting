"""Random cases for the differential fuzzer: an alerting expression in fragment F, 0-2 recording rules,
a database satisfying C1a/C1b/C3 by construction, and a loss (H-event: one event type per loss).

Deterministic: `gen_case(seed)` depends only on `seed` (random.Random(seed)).

Data model (README.md, "Generator"):
- 2-5 targets e1..eK; each has job (api|db, shared by targets), instance = eK, pod = pK; schema "B" adds a
  non-pinning identity label `container` (constant per target and family).
- families: counters x_total, y_total, err_total, req_total{code}, lat_{bucket,count,sum} (histogram with le);
  gauges g, q; info{version}; scraper-synthetic up and scrape_samples_scraped.
- sparse series: each family exists on a random non-empty subset of targets; req_total{code="500"} only on
  some of them (lazily created error counters).
- values >= 0; counters monotone with a constant rate; gauges constant or one step before the loss.
"""
from __future__ import annotations

import math
import random
from dataclasses import dataclass, field

from promql_ast import (AGG_OPS, Agg, Bin, Call, MSel, Num, Paren, Rec, RecDef, Sel, children, is_const,
                        render, selectors, strip, typ, walk)

IDENT = ("job", "instance", "pod")
PINNING = ("instance", "pod")
LAMBDA_S = 300                       # lookback delta
COUNTERS = ("x_total", "y_total", "err_total", "req_total")
GAUGES = ("g", "q")
HIST = "lat"
EXTRAS = {"req_total": {"code": ("200", "500")}, "lat_bucket": {"le": ("0.1", "0.5", "1", "2.5", "+Inf")},
          "info": {"version": ("v1", "v2")}}
SYNTH = {"up": "up", "scrape_samples_scraped": "zero"}
FAMILY_OF = {"lat_bucket": HIST, "lat_count": HIST, "lat_sum": HIST}
RATE_VALS = (0, 0.01, 0.05, 0.1, 0.2, 0.5, 1, 2, 5, 10, 50)
GAUGE_VALS = (0, 0.5, 1, 2, 3, 5, 8, 10, 20, 50, 100)
SCALE_T = {"ratio": (0.01, 0.05, 0.1, 0.25, 0.5, 0.9), "rate": (0.05, 0.1, 0.5, 1, 2, 5, 10),
           "count": (0, 1, 2, 3), "gauge": (0.5, 1, 2, 5, 10, 50), "bool": (0, 0.5, 1),
           "quantile": (0.1, 0.25, 0.5, 1, 2), "time": (30, 60, 300), "any": (0, 0.5, 1, 2, 5, 10, 100)}
PROFILES = {"fast": ((0.9, 0.98, 1, 1, 1), 0.05), "mid": ((0.3, 0.7, 0.9, 0.99, 1), 0.4),
            "slow": ((0.05, 0.2, 0.5, 0.8, 1), 1.5)}


@dataclass
class Target:
    id: str
    job: str
    pod: str
    container: dict = field(default_factory=dict)   # family -> container value (schema B)


@dataclass
class Case:
    id: str
    seed: int
    expr: object
    recs: dict                     # name -> RecDef (definition order = evaluation order)
    rec_mode: str                  # none | referenced | expanded
    targets: list
    series: list                   # oracle series specs (+ "sid", "family")
    scrape_ms: int
    eval_ms: int
    tau_ms: int
    end_ms: int
    wstar_ms: int
    loss: dict                     # {"targets": [...], "event": ..., "at_ms": ...}
    schema_b: bool
    template: str
    thresholds: list = field(default_factory=list)   # [(path, comparand AST, op)] data-driven thresholds
    notes: list = field(default_factory=list)

    @property
    def t_pre_ms(self):
        k = (self.tau_ms - 1) // self.eval_ms
        return k * self.eval_ms

    def identity(self):
        ids = list(PINNING) + (["container"] if self.schema_b else [])
        return {"identity": ids, "nonpinning": ["container"] if self.schema_b else []}

    def rec_list(self):
        return [{"record": r.name, "expr": render(r.expr), "labels": dict(r.labels)} for r in self.recs.values()]

    def expr_text(self):
        return render(self.expr)


# =================================================================================== schema typing ===
class Typer:
    """Label schema and uniqueness of generated nodes (used to build valid vector matching)."""

    def __init__(self, recs, schema_b):
        self.recs = recs
        self.schema_b = schema_b

    def base(self, name):
        s = set(IDENT) | set(EXTRAS.get(name, {}))
        if self.schema_b and name not in SYNTH:
            s.add("container")
        return frozenset(s)

    def schema(self, n):
        k = n.kind
        if k == "sel":
            return self.base(n.name)
        if k == "rec":
            d = self.recs[n.name]
            s = set(self.schema(d.expr))
            for l, v in d.labels:
                (s.add if v else s.discard)(l)
            return frozenset(s)
        if k == "msel":
            return self.schema(n.inner)
        if k == "paren":
            return self.schema(n.expr)
        if k == "num":
            return frozenset()
        if k == "call":
            f = n.fn
            if f in ("absent", "absent_over_time"):
                inner = n.args[0].inner if n.args[0].kind == "msel" else strip(n.args[0])
                if inner.kind in ("sel", "rec"):
                    return frozenset(l for l, op, v in inner.matchers if op == "=")
                return frozenset()
            if f in ("vector", "time", "scalar", "pi") or not n.args:
                return frozenset()
            if f == "histogram_quantile":
                return self.schema(n.args[1]) - {"le"}
            return self.schema(n.args[0])
        if k == "agg":
            c = self.schema(n.expr)
            if n.grouping == "by":
                return frozenset(n.labels) & c
            if n.grouping == "without":
                return c - set(n.labels)
            return frozenset()
        if k == "bin":
            tl, tr = typ(n.lhs), typ(n.rhs)
            if tl == "scalar":
                return self.schema(n.rhs)
            if tr == "scalar":
                return self.schema(n.lhs)
            if n.op == "or":
                return self.schema(n.lhs) | self.schema(n.rhs)
            if n.op in ("and", "unless"):
                return self.schema(n.lhs)
            if n.group:
                side = n.lhs if n.group[0] == "left" else n.rhs
                return self.schema(side) | set(n.group[1])
            if n.match and n.match[0] == "on":
                return self.schema(n.lhs) & set(n.match[1])
            if n.match and n.match[0] == "ignoring":
                return self.schema(n.lhs) - set(n.match[1])
            return self.schema(n.lhs)
        raise ValueError(k)

    @staticmethod
    def closure(L):
        L = set(L)
        if L & set(PINNING):
            L |= set(IDENT)
        return L

    def unique_on(self, n, L):
        L = set(L)
        k = n.kind
        if k == "sel":
            varying = set(EXTRAS.get(n.name, {})) - {l for l, op, v in n.matchers if op == "="}
            return bool(L & set(PINNING)) and varying <= L
        if k == "rec":
            d = self.recs[n.name]
            return self.unique_on(d.expr, L - {l for l, v in d.labels})
        if k in ("msel",):
            return self.unique_on(n.inner, L)
        if k == "paren":
            return self.unique_on(n.expr, L)
        if k == "num":
            return True
        if k == "call":
            if n.fn in ("absent", "absent_over_time", "vector", "time", "scalar") or not n.args:
                return True
            if n.fn == "histogram_quantile":
                return self.unique_on(n.args[1], L | {"le"})
            return self.unique_on(n.args[0], L)
        if k == "agg":
            c = self.schema(n.expr)
            if n.grouping == "by":
                return (set(n.labels) & c) <= self.closure(L)
            if n.grouping == "without":
                return (c - set(n.labels)) <= self.closure(L) or self.unique_on(n.expr, L - set(n.labels))
            return True
        if k == "bin":
            tl, tr = typ(n.lhs), typ(n.rhs)
            if tl == "scalar":
                return self.unique_on(n.rhs, L)
            if tr == "scalar":
                return self.unique_on(n.lhs, L)
            if n.op == "or":
                return self.unique_on(n.lhs, L) and self.unique_on(n.rhs, L)
            if n.op in ("and", "unless"):
                return self.unique_on(n.lhs, L)
            if n.group:
                side = n.lhs if n.group[0] == "left" else n.rhs
                return self.unique_on(side, L)
            if n.match and n.match[0] == "on":
                return (set(n.match[1]) & self.schema(n.lhs)) <= self.closure(L)
            return self.unique_on(n.lhs, L)
        return False


# ======================================================================================= generator ===
class Gen:
    def __init__(self, rnd: random.Random, schema_b: bool, max_depth: int, core: bool = False):
        self.r = rnd
        self.hunt2 = False         # second bug-hunt iteration (D108): more XC1-adjacent shapes
        self.core = core           # F_core mode (rq2_theory/F_CORE.md): no excluded construct is generated
        self.recs = {}
        self.T = Typer(self.recs, schema_b)
        self.max_depth = max_depth
        self.thresholds = []
        self.want_schema_b = False

    # ----------------------------------------------------------------------------- helpers ---
    def ch(self, seq, w=None):
        return self.r.choices(seq, weights=w, k=1)[0] if w else self.r.choice(seq)

    def p(self, x):
        return self.r.random() < x

    def win(self):
        return self.ch((60, 120, 300, 300, 300, 600))

    def off(self):
        return self.ch((0, 0, 0, 0, 0, 0, 0, 60, 300))

    def on(self, g):
        """Matching on the labels g; in F_core mode never `on()` (empty key): plain matching instead."""
        return ("on", tuple(g)) if (g or not self.core) else None

    def thr(self, scale):
        return Num(float(self.ch(SCALE_T.get(scale, SCALE_T["any"]))))

    def group_labels(self, schema, kind="by"):
        s = sorted(schema)
        if not s:
            return ()
        if kind == "by":
            opts = [("job",), (), ("job",), ("instance",), ("pod",), ("job", "code"), ("code",), ("le",),
                    ("job", "instance"), ("container",), ("version",), ("job", "le")]
        else:
            opts = [("instance",), ("pod",), ("instance", "pod"), ("code",), ("container",), ("job",),
                    ("instance", "pod", "container"), ("version",), ("le",)]
        for _ in range(4):
            o = self.ch(opts)
            if set(o) <= set(s) or (o == () and kind == "by"):
                return o
        return tuple(sorted(self.r.sample(s, k=min(len(s), self.r.randint(1, 2)))))

    # ----------------------------------------------------------------------------- leaves ---
    def gauge_sel(self):
        name = self.ch(("g", "q", "g", "q", "up", "info", "scrape_samples_scraped"), (4, 4, 1, 1, 2, 1, 1))
        m = []
        if name == "up" and self.p(0.3):
            m.append(("job", "=", self.ch(("api", "db"))))
        if name == "info" and self.p(0.3):
            m.append(("version", "=", self.ch(("v1", "v2"))))
        if self.p(0.1) and not m:
            op = self.ch(("=", "!=", "=~"))
            m.append(("job", op, self.ch(("api|db", "api", "d.*")) if op == "=~" else self.ch(("api", "db"))))
        return Sel(name, tuple(m), self.off())

    def counter_sel(self):
        name = self.ch(("x_total", "y_total", "err_total", "req_total", "lat_count"), (3, 3, 2, 3, 1))
        m = []
        if name == "req_total":
            c = self.r.random()
            if c < 0.35:
                m.append(("code", "=~", "5.."))
            elif c < 0.5:
                m.append(("code", "=", "500"))
            elif c < 0.6:
                m.append(("code", "!=", "500"))
        if self.p(0.08):
            m.append(("job", "=", self.ch(("api", "db"))))
        return Sel(name, tuple(m), self.off())

    def range_fn(self):
        if self.p(0.7):
            fn = self.ch(("rate", "increase", "irate", "rate", "rate", "resets", "changes"), (5, 2, 1, 2, 2, 0.3, 0.3))
            return Call(fn, (MSel(self.counter_sel(), self.win()),)), ("rate" if fn in ("rate", "irate") else "count")
        fn = self.ch(("avg_over_time", "max_over_time", "min_over_time", "sum_over_time", "count_over_time",
                      "last_over_time", "present_over_time", "stddev_over_time", "deriv", "delta",
                      "predict_linear", "idelta", "stdvar_over_time"), (3, 3, 3, 1, 1, 2, 1, 0.5, 0.4, 0.4, 0.3, 0.3, 0.3))
        s = self.gauge_sel()
        if fn == "predict_linear":
            return Call(fn, (MSel(s, self.win()), Num(float(self.ch((60, 300)))))), "gauge"
        return Call(fn, (MSel(s, self.win()),)), ("count" if fn in ("count_over_time", "present_over_time") else "gauge")

    def hist_q(self):
        grp = self.ch((("le",), ("le", "job"), ("le", "instance"), None), (3, 3, 1, 1))
        inner = Call("rate", (MSel(Sel("lat_bucket", (), self.off()), self.ch((120, 300, 300, 600))),))
        if grp is not None:
            inner = Agg("sum", "by", grp, inner)
        return Call("histogram_quantile", (Num(float(self.ch((0.5, 0.9, 0.99)))), inner)), "quantile"

    # ------------------------------------------------------------------------- instant vec ---
    def iv(self, d):
        """Instant vector of depth <= d. Returns (node, scale)."""
        if d <= 1:
            c = self.r.random()
            if c < 0.55:
                return self.range_fn()
            if c < 0.9:
                return self.gauge_sel(), "gauge"
            return self.hist_q()
        ops = ["leaf", "agg", "agg", "arith_s", "arith_v", "filter", "elem", "set", "fallback", "bool", "hist",
               "absent", "time", "rec", "scalar_arith"]
        w = [3, 6, 3, 2, 3, 2, 2, 2, 1, 1, 1, 0.5, 0.3, 1, 0.5]
        if self.core:
            w = [3, 6, 3, 2, 4, 2, 2, 2, 1.5, 1, 1, 0.5, 0.3, 1, 0]
        op = self.ch(ops, w)
        if op == "leaf":
            return self.iv(1)
        if op == "agg":
            child, sc = self.iv(d - 1)
            aop = self.ch(AGG_OPS, (8, 3, 3, 3, 2, 0.5, 0.5, 0.5))
            sch = self.T.schema(child)
            g = self.ch(("by", "without", None), (6, 2, 2))
            labs = self.group_labels(sch, g) if g else ()
            if g == "without" and not labs:
                g = None
            nsc = "count" if aop in ("count", "group") else sc
            return Agg(aop, g, labs, child), nsc
        if op == "arith_s":
            child, sc = self.iv(d - 1)
            aop = self.ch(("*", "/", "+", "-", "%", "^"), (5, 3, 1, 0.3, 0.2, 0.2))
            k = Num(float(self.ch((2, 10, 60, 100, 0.5, 1000))))
            if aop == "^":
                k = Num(2.0)
            if aop == "%":
                k = Num(float(self.ch((2, 3, 10))))
            if self.p(0.2) and aop in ("*", "+"):
                return Bin(aop, k, child), sc
            return Bin(aop, child, k), sc
        if op == "scalar_arith":
            child, sc = self.iv(d - 1)
            s = self.scalar(d - 1)
            return Bin(self.ch(("*", "/", "+")), child, s), sc
        if op == "arith_v":
            return self.vv_binop(d, arith=True)
        if op == "filter":
            child, sc = self.iv(d - 1)
            cop = self.ch(("<", ">", ">=", "<=", "==", "!="), (3, 3, 1, 1, 0.5, 0.5))
            t = Num(math.nan) if self.p(0.6) else self.thr(sc)
            if self.p(0.15):
                return Bin(self.ch((">", "<")), t, child), sc
            return Bin(cop, child, t), sc
        if op == "bool":
            child, sc = self.iv(d - 1)
            return Bin(self.ch((">", "<", "==", "!=")), child, self.thr(sc), bool_=True), "bool"
        if op == "elem":
            child, sc = self.iv(d - 1)
            fn = self.ch(("abs", "ceil", "floor", "round", "sqrt", "exp", "sgn", "clamp_min", "clamp_max", "clamp",
                          "ln", "log2", "log10", "sort", "sort_desc"), (1, 1, 1, 2, 1, 0.3, 0.5, 2, 2, 1, 0.2, 0.2, 0.2, 0.2, 0.2))
            if fn in ("clamp_min", "clamp_max"):
                par = self.scalar(d - 1) if self.p(0.3) else self.thr(sc)
                return Call(fn, (child, par)), sc
            if fn == "clamp":
                a, b = sorted((float(self.ch(SCALE_T.get(sc, SCALE_T["any"]))), float(self.ch(SCALE_T["any"]))))
                return Call(fn, (child, Num(a), Num(b))), sc
            if fn == "round" and self.p(0.4):
                par = self.scalar(d - 1) if self.p(0.3) else Num(float(self.ch((0.5, 1, 10))))
                return Call(fn, (child, par)), sc
            return Call(fn, (child,)), sc
        if op == "set":
            return self.set_op(d)
        if op == "fallback":
            child, sc = self.iv(d - 1)
            c = Num(float(self.ch((0, 0, 1))))
            fb = Call("vector", (c,))
            if self.p(0.2):
                return Bin("or", child, fb, match=("on", ())), sc
            return Bin("or", child, fb), sc
        if op == "hist":
            return self.hist_q()
        if op == "absent":
            s = self.ch((self.gauge_sel(), self.counter_sel()))
            if self.p(0.3):
                return Call("absent_over_time", (MSel(s, self.win()),)), "bool"
            if self.p(0.3):
                return Call("absent", (Bin("==", Sel("up", (("job", "=", self.ch(("api", "db"))),)), Num(1.0)),)), "bool"
            return Call("absent", (s,)), "bool"
        if op == "time":
            child, sc = self.iv(1) if self.core else self.iv(d - 1)
            fn = self.ch(("hour", "minute", "day_of_week", "timestamp", "day_of_month", "day_of_year", "days_in_month",
                          "month", "year"), (2, 1, 1, 2, 0.3, 0.3, 0.3, 0.3, 0.3))
            if fn == "timestamp":
                return Bin("-", Call("time", ()), Call("timestamp", (child,))), "time"
            return Call(fn, (child,)), "count"
        if op == "rec":
            child, sc = self.iv(d - 1)
            return self.make_rec(child), sc
        raise AssertionError(op)

    def scalar(self, d):
        c = self.r.random()
        if c < 0.4 or d <= 1 or self.core:
            return Num(float(self.ch(SCALE_T["any"])))
        child, sc = self.iv(d - 1)
        if self.p(0.6):
            child = Agg(self.ch(("sum", "max", "min", "count")), None, (), child)
        s = Call("scalar", (child,))
        if self.p(0.4):
            return Bin(self.ch(("*", "/", "+")), s, Num(float(self.ch((0.01, 0.1, 2, 10)))))
        return s

    def set_op(self, d):
        l, sc = self.iv(d - 1)
        r, _ = self.iv(d - 1)
        op = self.ch(("and", "unless", "or"), (4, 3, 2))
        m = None
        sl, sr = self.T.schema(l), self.T.schema(r)
        c = self.r.random()
        if self.core and op == "or" and sl != sr:
            op = self.ch(("and", "unless"))
        if sl != sr or c < 0.5:
            common = sorted(sl & sr)
            if self.core and not common:
                m = None
            elif (c < 0.2 and not self.core) or not common:
                m = ("on", ())
            elif c < 0.85:
                k = self.r.randint(1, len(common))
                m = ("on", tuple(sorted(self.r.sample(common, k))))
            else:
                extra = sorted((sl | sr) - set(IDENT))
                m = ("ignoring", tuple(extra[:1])) if extra else ("on", ("job",))
        return Bin(op, l, r, match=m), sc

    def vv_binop(self, d, arith=True, cmp_op=None):
        """Vector-vector arithmetic (or comparison) with a valid matching."""
        l, sc = self.iv(d - 1)
        r, sr_scale = self.iv(d - 1)
        op = cmp_op or self.ch(("/", "*", "+", "-", "atan2"), (5, 3, 2, 0.4, 0.2))
        sl, sr = self.T.schema(l), self.T.schema(r)
        if sl == sr and self.p(0.7):
            return Bin(op, l, r), ("ratio" if op == "/" else sc)
        common = sorted(sl & sr)
        mode = self.ch(("on1", "gl", "gr", "ign"), (3, 4, 1, 1))
        if mode == "on1" and common:
            M = tuple(sorted(self.r.sample(common, self.r.randint(1, len(common)))))
            if self.T.unique_on(l, M) and self.T.unique_on(r, M):
                return Bin(op, l, r, match=("on", M)), ("ratio" if op == "/" else sc)
        if mode == "ign":
            extra = sorted((sl ^ sr) | ((sl | sr) - set(IDENT)))
            M = tuple(extra[:2])
            if M and sl - set(M) == sr - set(M) and self.T.unique_on(l, sl - set(M)) and \
                    self.T.unique_on(r, sr - set(M)):
                return Bin(op, l, r, match=("ignoring", M)), ("ratio" if op == "/" else sc)
        if mode == "gr" and common:
            M = tuple(sorted(self.r.sample(common, self.r.randint(1, len(common)))))
            if self.T.unique_on(l, M):
                inc = tuple(sorted(set(self.r.sample(sorted(sl - set(M)), min(1, len(sl - set(M)))))
                                   - sr)) if self.p(0.3) else ()
                return Bin(op, l, r, match=("on", M), group=("right", inc)), ("ratio" if op == "/" else sc)
        # many-to-one: aggregate the right side by the matching labels if needed
        M = tuple(sorted(self.r.sample(common, self.r.randint(0, len(common))))) if common else ()
        if self.p(0.5) and "job" in sl:
            M = ("job",)
        if self.core and not M:
            if not common:
                return Bin(op, l, r), ("ratio" if op == "/" else sc)
            M = ("job",) if "job" in common else (common[0],)
        if not self.T.unique_on(r, M):
            r = Agg(self.ch(("sum", "max", "min", "avg", "count")), "by", M, r)
        inc = ()
        if self.p(0.3):
            cand = sorted(self.T.schema(r) - set(M) - sl)
            inc = tuple(cand[:1])
        return Bin(op, l, r, match=("on", M), group=("left", inc)), ("ratio" if op == "/" else sc)

    def make_rec(self, child):
        """Turn `child` into a recording rule. Returns a Rec reference (or `child` itself, expanded)."""
        if len(self.recs) >= 2 or any(x.kind == "rec" for x in walk(child)) and len(self.recs) >= 1 and self.p(0.5):
            return child
        name = f"fz:r{len(self.recs) + 1}"
        labs = ()
        c = self.r.random()
        if self.core:
            labs = (("team", "t1"),) if c < 0.15 else ()
        elif c < 0.12:
            labs = (("pod", "all"),)
        elif c < 0.2:
            labs = (("team", "t1"),)
        elif c < 0.25:
            labs = (("instance", "agg"),)
        self.recs[name] = RecDef(name, child, labs)
        ref = Rec(name)
        if self.p(0.2):
            fn = self.ch(("max_over_time", "min_over_time", "avg_over_time", "last_over_time"))
            return Call(fn, (MSel(ref, self.ch((120, 300))),))
        return ref

    # ----------------------------------------------------------------------------- alert ---
    def cond(self, d):
        """A filter comparison (the alert condition)."""
        c = self.r.random()
        if c < 0.62:
            child, sc = self.iv(d - 1)
            op = self.ch((">", "<", ">=", "<=", "==", "!="), (6, 3, 1, 1, 0.5, 0.3))
            if self.p(0.06):
                t = Num(math.nan)
                node = Bin({">": "<", "<": ">", ">=": "<=", "<=": ">="}.get(op, op), t, child)
                self.thresholds.append(("lhs", child, node.op))
                return node, sc
            node = Bin(op, child, Num(math.nan))
            self.thresholds.append(("rhs", child, op))
            return node, sc
        if c < 0.82:
            return self.vv_binop(d, cmp_op=self.ch((">", "<", ">=")))
        if c < 0.9:
            child, sc = self.iv(d - 1)
            return Bin(self.ch((">", "<")), child, self.scalar(d - 1)), sc
        child, sc = self.iv(d - 1)
        return Bin(self.ch((">", "<")), child, self.thr(sc)), sc

    def gate(self, d):
        c = self.r.random()
        if c < 0.25:
            return Bin("==", Sel("up"), Num(1.0))
        if c < 0.35:
            return Bin(">", Agg("count", "by", ("job",), Bin("==", Sel("up"), Num(0.0))), Num(0.0))
        if c < 0.75:
            child, sc = self.iv(d - 1)
            return Bin(self.ch((">", "<", ">=")), child, Num(math.nan) if self.p(0.7) else self.thr(sc))
        if c < 0.82:
            return Call("absent", (self.gauge_sel(),))
        child, _ = self.iv(d - 1)
        return child

    def alert(self):
        d = self.max_depth
        c = self.r.random()
        if c < 0.45:
            return self.cond(d)[0], "cond"
        if c < 0.60:
            cnd, _ = self.cond(d - 1)
            g = self.gate(d - 1)
            m = self.match_for(cnd, g)
            return Bin("and", cnd, g, match=m), "cond_and_gate"
        if c < 0.72:
            cnd, _ = self.cond(d - 1)
            g = self.gate(d - 1)
            m = self.match_for(cnd, g)
            return Bin("unless", cnd, g, match=m), "cond_unless_gate"
        if c < 0.78:
            a, _ = self.cond(d - 1)
            b, _ = self.cond(d - 1)
            return Bin("or", a, b), "cond_or_cond"
        if c < 0.84 and not self.core:
            g = self.gate(d - 1)
            cnd, _ = self.cond(d - 1)
            k = Call("vector", (Num(1.0),)) if self.p(0.5) else g
            return Bin("and", k, cnd, match=("on", ())), "gate_first"
        if c < 0.92:
            n, _ = self.iv(d)
            return n, "bare"
        # recording-rule layer: the condition sits inside a recording rule
        cnd, _ = self.cond(d - 1)
        ref = self.make_rec(cnd)
        return ref, "rec_cond"

    def match_for(self, a, b):
        sa, sb = self.T.schema(a), self.T.schema(b)
        if sa == sb and self.p(0.5):
            return None
        common = sorted(sa & sb)
        if self.core and not common:
            return None
        if not common or (self.p(0.25) and not self.core):
            return ("on", ())
        if "job" in common and self.p(0.5):
            return ("on", ("job",))
        return ("on", tuple(sorted(self.r.sample(common, self.r.randint(1, len(common))))))

    # ------------------------------------------------------------------------------ idioms ---
    # Constructs of real alert rules (ratios of sums, shares, gates, fallbacks, scalar thresholds, ...), with
    # random families, groupings, operators, windows and sub-expressions. None is a copy of a K scenario.
    def G(self):
        return self.ch((("job",), (), ("job",), ("instance",), ("pod",), ("job", "instance")), (5, 3, 2, 1, 1, 1))

    def num_den(self, w):
        c = self.r.random()
        if c < 0.5:
            num = Sel("req_total", (("code", self.ch(("=~", "=")), self.ch(("5..", "500"))),))
            den = Sel("req_total")
        elif c < 0.8:
            num, den = Sel("err_total"), Sel(self.ch(("req_total", "x_total")))
        else:
            num, den = Sel("x_total"), Sel("y_total")
        f = self.ch(("rate", "increase", "rate"))
        return Call(f, (MSel(num, w),)), Call(f, (MSel(den, w),))

    def ph(self):
        return Num(math.nan)

    def up_gate(self):
        inner = Sel("up")
        f = self.ch((None, None, "round", "exp", "sqrt", "ceil", "abs", "sgn", "floor"),
                    (2, 0, 2, 1, 2, 2, 1, 2, 2) if self.core else (6, 0, 1, 1, 1, 1, 1, 1, 1))
        if f:
            inner = Call(f, (inner,))
        agg = self.ch((None, "min", "max", "count", "sum", "avg"), (4, 2, 2, 1, 1, 1))
        if agg:
            inner = Agg(agg, "by", self.ch((("job",), ("instance",), ("job", "instance"))), inner)
        op, t = self.ch((("==", 1.0), ("==", 0.0), (">", 0.0), ("<", 1.0), ("!=", 1.0)))
        return Bin(op, inner, Num(t))

    def idiom(self):
        d = max(2, self.max_depth - 1)
        w = self.ch((120, 300, 300, 600))
        kinds = ("ratio", "share", "gated", "fallback", "scalar_thr", "clamp_param", "two_branch_or",
                 "time_fn", "rec_static", "without_pool", "hist_gate", "absent", "count_filter",
                 "vector_thr", "bool_avg", "kept_const", "clamp_const", "join_agg", "gate_join", "bin01_gate")
        if self.core:
            # F_core (rq2_theory/F_CORE.md): no scalar()/non-constant parameters/`and on()`; the rare in-core
            # constructs implicated in mechanisms (K7 0/1 gates, K10 `without`, joins under aggregation, vector
            # thresholds, keyed and divisor fallbacks, joins in gates, constant clamp/round bounds) get more weight
            kw = (3, 2, 3, 4, 0, 0, 2, 1, 1.5, 3, 1.5, 1, 2, 3, 1, 0, 2, 3, 2, 2)
        else:
            kw = (3, 2, 4, 3, 2, 1.5, 2, 1, 1.5, 1.5, 1.5, 1, 2, 2, 1, 1, 0, 0, 0, 0)
        kind = self.ch(kinds, kw)
        g = self.G()
        gk = (g or ("job",)) if self.core else g
        if kind == "ratio":
            num, den = self.num_den(w)
            n, dd = Agg("sum", "by", g, num), Agg("sum", "by", g, den)
            if self.p(0.3):
                n = Bin("or", n, Call("vector", (Num(0.0),)))
            if self.p(0.15):
                dd = Bin("or", dd, Call("vector", (Num(1.0),)))
            if self.core and self.p(0.25):
                dd = Bin("or", dd, Call("vector", (Num(1.0),)))
            node = Bin("/", n, dd, match=("ignoring", ("code",)) if self.p(0.1) and "code" not in g else None)
            return Bin(self.ch((">", ">", "<")), node, self.ph()), kind
        if kind == "share":
            fam = self.ch(("req_total", "lat_bucket"))
            extra = "code" if fam == "req_total" else "le"
            f = Call("rate", (MSel(Sel(fam), w),))
            f2 = Call("rate", (MSel(Sel(fam if self.p(0.6) else "x_total"), w),))
            gi = tuple(dict.fromkeys(g + (extra,)))
            if self.core:
                g, gi = gk, tuple(dict.fromkeys(gk + (extra,)))
            node = Bin("/", Agg("sum", "by", gi, f), Agg("sum", "by", g, f2), match=("on", g),
                       group=("left", ()))
            return Bin(">", node, self.ph()), kind
        if kind == "gated":
            cnd, _ = self.cond(d)
            c = self.r.random()
            if c < 0.45:
                gt = self.up_gate()
            elif c < 0.7:
                gt = Bin(">", Agg("sum", "by", g, Call("rate", (MSel(Sel(self.ch(("lat_count", "req_total"))), w),))),
                         Num(0.0))
            else:
                gt = self.gate(d - 1)
            op = self.ch(("and", "unless"))
            return Bin(op, cnd, gt, match=self.match_for(cnd, gt)), kind
        if kind == "fallback":
            x, sc = self.iv(d - 1)
            y, _ = self.iv(d - 2)
            fb = Call("vector", (Num(float(self.ch((0, 1)))),))
            c = self.r.random()
            if self.core:
                g = gk if c >= 0.35 else g
                if self.p(0.2):
                    # a gated branch backed by a constant (smoke_v12 ceA58 shape): the constant element is output
                    # only while the branch is empty
                    gt = self.gate(d - 1)
                    br = Bin(self.ch(("unless", "and")), x, gt, match=self.match_for(x, gt))
                    node = Bin("or", br, fb, match=("on", ()) if self.p(0.6) else None)
                    if self.p(0.5):
                        return node, kind
                    return Bin(self.ch((">", "<")), node, self.ph()), kind
                if self.p(0.25):
                    # keyed fallback inside a pooling aggregation (N6 shape)
                    W = self.ch((("instance", "pod"), ("instance",), ("pod",), ("instance", "pod", "container")))
                    if "container" in W:
                        self.want_schema_b = True
                    inner = Agg(self.ch(("count", "sum", "max", "min", "avg")), "without", W,
                                Bin("or", x, fb, match=("on", ()) if self.p(0.2) else None))
                    return Bin(self.ch((">", "<", ">=")), inner, self.ph()), kind
            if c < 0.35:
                return Bin(self.ch((">", "<")), Bin("or", Agg("sum", "by", g, x), fb), self.ph()), kind
            if c < 0.65:
                yy = Bin("or", Agg(self.ch(("sum", "max")), "by", g, y), fb)
                cnd = Bin(">", x, self.ph())
                return Bin("and", cnd, yy, match=("on", g)), kind
            lhs = Bin("or", Agg("sum", "by", g, x), fb)
            return Bin(self.ch((">", "<")), lhs, Agg("max", "by", g, y), match=("on", g),
                       group=("left", ())), kind
        if kind == "scalar_thr":
            x, sc = self.iv(d - 1)
            y, _ = self.iv(d - 1)
            s = Call("scalar", (Agg(self.ch(("sum", "max", "count", "min")), None, (), y) if self.p(0.7) else y,))
            if self.p(0.6):
                s = Bin(self.ch(("*", "/", "+")), s, Num(float(self.ch((0.01, 0.1, 0.5, 2)))))
            if self.p(0.25):
                return Bin(">", Bin("/", x, s), self.ph()), kind
            return Bin(self.ch((">", "<")), x, s), kind
        if kind == "clamp_param":
            x, sc = self.iv(d - 1)
            y, _ = self.iv(d - 1)
            s = Call("scalar", (Agg(self.ch(("sum", "max", "min")), None, (), y),))
            fn = self.ch(("clamp_max", "clamp_min", "round"))
            return Bin(self.ch((">", "<")), Call(fn, (x, s)), self.ph()), kind
        if kind == "two_branch_or":
            fa, fb_ = self.r.sample(("x_total", "y_total", "err_total", "req_total"), 2)
            a = Agg("sum", "by", g, Call("rate", (MSel(Sel(fa), w),)))
            b = Agg("sum", "by", g, Call("rate", (MSel(Sel(fb_), w),)))
            if self.p(0.35):
                z, _ = self.iv(1)
                a = Bin("unless", Call("rate", (MSel(Sel(fa), w),)), z, match=("on", ("job",)))
                b = Call("rate", (MSel(Sel(fb_), w),))
            return Bin(self.ch(("<", ">")), Bin("or", a, b), self.ph()), kind
        if kind == "time_fn":
            x, sc = self.iv(d - 1)
            if self.core:
                x, sc = self.iv(1)
                if self.p(0.5):
                    return Bin(">", Call(self.ch(("hour", "minute", "day_of_week")),
                                         (Agg("max", "by", g, Call("timestamp", (x,))),)), self.ph()), kind
                return Bin(">", Bin("-", Call("time", ()), Agg("max", "by", g, Call("timestamp", (x,)))),
                           self.ph()), kind
            inner = Agg("count", "by", g, Bin(">", x, self.ph()))
            if self.p(0.6):
                return Call(self.ch(("hour", "minute", "day_of_week", "month")), (inner,)), kind
            return Bin(">", Bin("-", Call("time", ()), Agg("max", "by", g, Call("timestamp", (x,)))), self.ph()), kind
        if kind == "rec_static":
            x, sc = self.iv(d - 1)
            lab = ("team", "t1") if self.core else self.ch((("pod", "all"), ("instance", "agg"), ("team", "t1")))
            name = f"fz:r{len(self.recs) + 1}"
            self.recs[name] = RecDef(name, x, (lab,))
            outer = Agg(self.ch(("sum", "max", "min", "avg", "count")), "by",
                        self.ch(((lab[0],), ("job", lab[0]), ("job",))), Rec(name))
            return Bin(self.ch((">", "<")), outer, self.ph()), kind
        if kind == "without_pool":
            fam = self.ch(("req_total", "lat_bucket", "x_total"))
            extra = {"req_total": "code", "lat_bucket": "le"}.get(fam)
            first = self.ch(("container", "job", "instance"))
            if first == "container":
                self.want_schema_b = True
            inner_g = tuple(x for x in (first, extra) if x)
            inner = Agg("sum", "by", inner_g, Call("rate", (MSel(Sel(fam), w),)))
            W = tuple(x for x in inner_g if x in (extra, "instance")) or inner_g[:1]
            return Bin(self.ch(("<", ">")), Agg(self.ch(("min", "max", "sum", "avg")), "without", W, inner),
                       self.ph()), kind
        if kind == "hist_gate":
            gq = tuple(dict.fromkeys(("le",) + g))
            hq = Call("histogram_quantile", (Num(float(self.ch((0.5, 0.9, 0.99)))),
                                             Agg("sum", "by", gq, Call("rate", (MSel(Sel("lat_bucket"), w),)))))
            gate = Bin(">", Agg("sum", "by", g, Call("rate", (MSel(Sel("lat_count"), w),))), Num(0.0))
            return Bin("and", Bin(">", hq, self.ph()), gate, match=self.on(g) if self.p(0.6) else None), kind
        if kind == "absent":
            x, sc = self.iv(1)
            if self.p(0.5):
                return Call("absent", (Bin(">", self.gauge_sel(), self.ph()),)), kind
            cnd, _ = self.cond(d)
            return Bin("and", cnd, Call("absent", (self.gauge_sel(),)), match=("on", ())), kind
        if kind == "count_filter":
            x, sc = self.iv(d - 1)
            cf = Agg("count", "by", g, Bin(self.ch((">", "<")), x, self.ph()))
            if self.p(0.4):
                return Bin(">", Bin("/", cf, Agg("count", "by", g, x)), self.ph()), kind
            return Bin(self.ch((">", ">=", "<")), cf, self.ph()), kind
        if kind == "vector_thr":
            x, sc = self.iv(d - 1)
            y, _ = self.iv(d - 1)
            g = gk
            thr = Bin("*", Agg(self.ch(("avg", "max", "sum", "min")), "by", g, y), Num(float(self.ch((1, 2, 0.5)))))
            if self.core and self.p(0.4):
                x = Agg(self.ch(("sum", "max", "min", "avg")), "by", g, x)
            return Bin(self.ch((">", "<")), x, thr, match=("on", g), group=("left", ())), kind
        if kind == "bool_avg":
            x, sc = self.iv(d - 1)
            return Bin(">", Agg(self.ch(("avg", "sum", "max")), "by", g,
                                Bin(self.ch((">", "<")), x, self.ph(), bool_=True)), self.ph()), kind
        if kind == "clamp_const":
            x, sc = self.iv(d - 1)
            if self.p(0.5):
                grp = self.ch(("by", None))
                x = Agg(self.ch(("sum", "max", "min", "count", "avg")), grp, gk if grp else (), x)
            fn = self.ch(("clamp_max", "clamp_min", "clamp", "round"), (3, 2, 2, 2))
            if fn == "clamp":
                a, b = sorted((float(self.ch(SCALE_T["any"])), float(self.ch(SCALE_T["any"]))))
                node = Call(fn, (x, Num(a), Num(b)))
            elif fn == "round":
                node = Call(fn, (x, Num(float(self.ch((0.5, 1, 10, 0.1))))))
            else:
                node = Call(fn, (x, Num(float(self.ch(SCALE_T["any"])))))
            if self.p(0.3):
                node = Bin(self.ch(("+", "*")), node, Num(float(self.ch((1, 2, 10)))))
            return Bin(self.ch((">", "<", ">=")), node, self.ph()), kind
        if kind == "join_agg":
            j, sc = self.vv_binop(d - 1, arith=True)
            labs = self.group_labels(self.T.schema(j), "by") if self.p(0.6) else ()
            a = Agg(self.ch(("sum", "max", "min", "avg", "count")), self.ch(("by", "by", None, "without")),
                    labs, j)
            if a.grouping == "without" and not labs:
                a = Agg(a.op, None, (), j)
            if self.p(0.35):
                return a, kind
            return Bin(self.ch((">", "<", ">=")), a, self.ph()), kind
        if kind == "gate_join":
            cnd, _ = self.cond(d)
            j, _ = self.vv_binop(d - 1, arith=True)
            return Bin(self.ch(("and", "unless")), cnd, j, match=self.match_for(cnd, j)), kind
        if kind == "bin01_gate":
            gg = self.ch((("job",), ("instance",), ("job", "instance")))
            cnd = Bin(self.ch((">", "<")), Agg(self.ch(("min", "max", "sum")), "by", gg,
                                              Call("rate", (MSel(Sel(self.ch(COUNTERS)), w),))), self.ph())
            ug = self.up_gate()
            if self.p(0.5):
                ug = Bin(ug.op, Agg(self.ch(("min", "max")), "by", gg, ug.lhs), ug.rhs)
            return Bin(self.ch(("unless", "and")), cnd, ug, match=("on", gg)), kind
        if kind == "kept_const":
            cnd, _ = self.cond(d)
            return Bin("and", Call("vector", (Num(1.0),)), cnd, match=("on", ())), kind
        raise AssertionError(kind)

    # ---------------------------------------------------------------------- bug-hunt idioms ---
    # v1.5 (DECISIONS D108): targeted shapes around the holdout-1 counterexamples, used only with
    # `gen_case(..., hunt=True)` (bug-hunt campaigns; never in campaigns or holdouts, whose draws are unchanged):
    # gates inside pre-threshold values, aggregation inputs with pooled partners (XC1/XC2), copied-label joins (D106).
    def _carrier(self, w):
        c = self.r.random()
        if c < 0.5:
            return Call(self.ch(("rate", "increase", "irate")), (MSel(self.counter_sel(), w),))
        if c < 0.8:
            return self.gauge_sel()
        return self.range_fn()[0]

    def _pooled(self, w, by=("job",)):
        y = self._carrier(w)
        return Agg(self.ch(("count", "sum", "max", "min", "avg")), "by", by, y)

    def _hunt_gate(self, w):
        c = self.r.random()
        if c < 0.25:
            return Call("rate", (MSel(Sel("lat_bucket", (), self.off()), w),))
        if c < 0.45:
            return Bin(self.ch((">", "<")), self._pooled(w), self.ph())
        if c < 0.6:
            return self.up_gate()
        if c < 0.8:
            return self.gauge_sel()
        return Bin(self.ch((">", "<")), self._carrier(w), self.ph())

    def _local_group(self):
        return self.ch((("by", ("pod",)), ("by", ("instance",)), ("by", ("instance", "job")), ("by", ("pod", "job")),
                        ("without", ("job",)), ("without", ("code",)), ("by", ("job",)), (None, ())),
                       (4, 4, 2, 2, 2, 1, 2, 1))

    def hunt(self):
        w = self.ch((120, 300, 300, 600))
        kind = self.ch(("agg_gate_pooled", "arith_gate", "nested_agg_gate", "rec_gate", "include_partition",
                        "unless_appear_agg", "bool_in_agg", "or_in_agg", "absent_of_gate", "partner_gated"),
                       (5, 3, 2, 2, 2, 2, 2, 2, 1, 2) if self.hunt2 else (5, 3, 2, 2, 2, 2, 0, 0, 0, 0))
        x = self._carrier(w)
        if self.p(0.6):
            x = Bin(self.ch(("/", "*", "+")), x, self._pooled(w), match=("on", ("job",)), group=("left", ()))
        gm = self.ch((("on", ("job",)), ("on", ("instance",)), ("on", ("job",)), None))
        gate = self._hunt_gate(w)
        gop = self.ch(("and", "unless"), (3, 1))
        gated = Bin(gop, x, gate, match=gm)
        if kind == "agg_gate_pooled":
            grp, labs = self._local_group()
            a = Agg(self.ch(("sum", "max", "min", "count", "avg")), grp, labs, gated)
            if self.p(0.3):
                a = Bin("or", a, Call("vector", (Num(float(self.ch((0, 1)))),)))
            return Bin(self.ch((">", "<", ">=")), a, self.ph()), "hunt:" + kind
        if kind == "arith_gate":
            c = self.r.random()
            if c < 0.4:
                node = Bin(self.ch(("*", "/", "+")), gated, Num(float(self.ch((0.5, 2, 100)))))
            elif c < 0.7:
                node = Call(self.ch(("clamp_min", "clamp_max", "round", "abs", "ceil")),
                            (gated,) + ((Num(float(self.ch((0.5, 1, 10)))),) if self.p(0.5) else ()))
                if node.fn in ("clamp_min", "clamp_max", "round") and len(node.args) == 1:
                    node = Call(node.fn, (gated, Num(1.0)))
            else:
                node = Bin("/", gated, self._pooled(w), match=("on", ("job",)), group=("left", ()))
            return Bin(self.ch((">", "<")), node, self.ph()), "hunt:" + kind
        if kind == "nested_agg_gate":
            g1, l1 = self._local_group()
            inner = Agg(self.ch(("sum", "max", "count")), g1, l1, gated)
            outer = Agg(self.ch(("sum", "max", "min", "avg")), self.ch(("by", None)), ("job",), inner)
            if outer.grouping is None:
                outer = Agg(outer.op, None, (), inner)
            return Bin(self.ch((">", "<")), outer, self.ph()), "hunt:" + kind
        if kind == "rec_gate":
            grp, labs = self._local_group()
            a = Agg(self.ch(("sum", "max", "count")), grp, labs, gated)
            name = f"fz:r{len(self.recs) + 1}"
            self.recs[name] = RecDef(name, a, ())
            ref = Rec(name)
            if self.p(0.4):
                ref = Agg(self.ch(("sum", "max", "min")), "by", ("job",), ref)
            elif self.p(0.3):
                ref = Call(self.ch(("max_over_time", "avg_over_time")), (MSel(ref, self.ch((120, 300))),))
            return Bin(self.ch((">", "<")), ref, self.ph()), "hunt:" + kind
        if kind == "include_partition":
            inc = self.ch(("container", "version"))
            if inc == "container":
                self.want_schema_b = True
                b = Agg("max", "by", ("instance", "container"), self.ch((Sel("g"), Sel("q"))))
            else:
                b = Agg("max", "by", ("instance", "version"), Sel("info"))
            a = self.ch((Agg("sum", "by", ("instance",), Call("rate", (MSel(self.counter_sel(), w),))),
                         Call("histogram_quantile", (Num(0.9), Agg("sum", "by", ("le", "instance"),
                                                                   Call("rate", (MSel(Sel("lat_bucket"), w),))))),
                         Agg("max", "by", ("instance",), self.gauge_sel())))
            j = Bin(self.ch(("+", "*", "/")), a, b, match=("on", ("instance",)), group=("left", (inc,)))
            if self.p(0.4):
                j = Bin(gop, j, gate, match=("on", ("instance",)) if self.p(0.5) else None)
            top = Agg(self.ch(("sum", "max", "min", "avg", "count")), self.ch(("without", "by")),
                      ("instance",) if self.r.random() < 0.6 else (inc,), j)
            if top.grouping == "by":
                top = Agg(top.op, "by", (inc,), j)
            return Bin(self.ch((">", "<")), top, self.ph()), "hunt:" + kind
        if kind == "bool_in_agg":
            grp, labs = self._local_group()
            a = Agg(self.ch(("sum", "max", "avg")), grp, labs, Bin(self.ch((">", "<")), gated, self.ph(), bool_=True))
            return Bin(self.ch((">", "<", ">=")), a, self.ph()), "hunt:" + kind
        if kind == "or_in_agg":
            grp, labs = self._local_group()
            other = self._carrier(w)
            a = Agg(self.ch(("sum", "max", "min")), grp, labs, Bin("or", gated, other))
            return Bin(self.ch((">", "<")), a, self.ph()), "hunt:" + kind
        if kind == "absent_of_gate":
            inner = Agg(self.ch(("sum", "max")), "by", self.ch((("job",), ("instance",))), gated)
            node = Call("absent", (inner,))
            if self.p(0.5):
                cnd = Bin(self.ch((">", "<")), self._carrier(w), self.ph())
                return Bin("unless", cnd, node), "hunt:" + kind
            return node, "hunt:" + kind
        if kind == "partner_gated":
            by = self.ch((("instance",), ("job",), ("pod",)))
            part = Agg(self.ch(("sum", "max", "count")), "by", by, gated)
            node = Bin(self.ch(("/", "*", "+")), self._carrier(w), part, match=("on", by), group=("left", ()))
            if self.p(0.4):
                node = Agg(self.ch(("sum", "max")), "by", ("job",), node)
            return Bin(self.ch((">", "<")), node, self.ph()), "hunt:" + kind
        # unless_appear_agg: the `unless` side can appear when a pooled value moves under the loss
        side = Bin(self.ch(("<", ">")), self._pooled(w), self.ph())
        grp, labs = self._local_group()
        a = Agg(self.ch(("sum", "max", "count")), grp, labs, Bin("unless", x, side, match=("on", ("job",))))
        return Bin(self.ch((">", "<")), a, self.ph()), "hunt:" + kind


def wstar(expr, recs, eval_s):
    """W*(rule) = q_A + Δ_A + W(e) (PROOFS L0), q_A = 0, recording rules in the same group (Δ_R = Δ_A)."""
    def W(n):
        best = 0
        for x in walk(n):
            if x.kind == "msel":
                inner = x.inner
                h = inner.offset + max(x.rng, LAMBDA_S)
                if inner.kind == "rec" and inner.name in recs:
                    h += eval_s + W(recs[inner.name].expr)
                best = max(best, h)
            elif x.kind in ("sel", "rec"):
                # bare selectors (an msel's inner is visited too; harmless, max(w, λ) >= λ)
                h = x.offset + LAMBDA_S
                if x.kind == "rec" and x.name in recs:
                    h += eval_s + W(recs[x.name].expr)
                best = max(best, h)
        return best
    return eval_s + W(expr)


# ========================================================================================= database ===
def gen_db(r: random.Random, case_targets, families, schema_b, scrape_ms, end_ms):
    series = []

    def add(name, tg, extra, kind, v0, slope, pieces=None, synthetic=""):
        labels = {"__name__": name, "job": tg.job, "instance": tg.id, "pod": tg.pod}
        if schema_b and not synthetic:
            fam = FAMILY_OF.get(name, name)
            labels["container"] = tg.container.setdefault(fam, r.choice(("app", "side")))
        labels.update(extra)
        s = {"labels": labels, "target": tg.id, "synthetic": synthetic, "start_ms": 0, "v0": float(v0),
             "slope": float(slope), "family": FAMILY_OF.get(name, name), "kind": kind}
        if pieces:
            s["pieces"] = pieces
        series.append(s)

    def subset():
        if r.random() < 0.55:
            return list(case_targets)
        s = [t for t in case_targets if r.random() < 0.6]
        return s or [r.choice(case_targets)]

    fams = set(families)
    for f in sorted(fams):
        if f in SYNTH or f == "lat_count" or f == "lat_sum":
            continue
        if f in ("lat_bucket", HIST):
            continue
        tgs = subset()
        for tg in tgs:
            if f in COUNTERS:
                if f == "req_total":
                    add(f, tg, {"code": "200"}, "counter", r.choice((0, 10, 1000)), r.choice(RATE_VALS))
                    if r.random() < 0.5:
                        add(f, tg, {"code": "500"}, "counter", r.choice((0, 10)), r.choice(RATE_VALS))
                else:
                    add(f, tg, {}, "counter", r.choice((0, 10, 1000)), r.choice(RATE_VALS))
            elif f in GAUGES:
                v = r.choice(GAUGE_VALS)
                pieces = None
                if r.random() < 0.12:
                    at = r.choice((5, 8, 12)) * 60000
                    pieces = [{"at_ms": at, "v0": float(r.choice(GAUGE_VALS)), "slope": 0.0}]
                add(f, tg, {}, "gauge", v, 0.0, pieces)
            elif f == "info":
                add(f, tg, {"version": r.choice(("v1", "v2"))}, "gauge", 1, 0.0)
    if fams & {"lat_bucket", "lat_count", "lat_sum", HIST}:
        for tg in subset():
            prof, mean = PROFILES[r.choice(tuple(PROFILES))]
            rate = r.choice((0.1, 0.5, 1, 2, 10))
            for le, cf in zip(EXTRAS["lat_bucket"]["le"], prof):
                add("lat_bucket", tg, {"le": le}, "counter", 0, rate * cf)
            add("lat_count", tg, {}, "counter", 0, rate)
            add("lat_sum", tg, {}, "counter", 0, rate * mean)
    # scraper-synthetic series exist on every target
    per_target = {t.id: sum(1 for s in series if s["target"] == t.id) for t in case_targets}
    if "up" in fams:
        for tg in case_targets:
            add("up", tg, {}, "gauge", 1, 0.0, synthetic="up")
    if "scrape_samples_scraped" in fams:
        for tg in case_targets:
            add("scrape_samples_scraped", tg, {}, "gauge", max(1, per_target[tg.id]), 0.0, synthetic="zero")
    for i, s in enumerate(series):
        s["sid"] = i
    return series


def gen_case(seed: int, max_depth=None, idiom_p=0.5, core=False, hunt=False) -> Case:
    """hunt: False, True (bug-hunt iteration 1) or 2 (iteration 2, more shapes); D108."""
    """The case of `seed`. With core=True (F_core mode, rq2_theory/F_CORE.md) the grammar avoids the excluded
    constructs and any remaining out-of-core case is redrawn (attempt k uses random.Random(f"{seed}:{k}")); the
    membership test is the checker's own tagger (fcore.py)."""
    if not core:
        return _gen_case(seed, seed, max_depth, idiom_p, False, hunt)
    import fcore
    for k in range(200):
        c = _gen_case(seed, seed if k == 0 else f"{seed}:{k}", max_depth, idiom_p, True, hunt)
        try:
            oc = fcore.case_tags(c)[1]
        except Exception as exc:          # unparsable for the checker: let the property check report it
            c.notes.append(f"fcore_error={type(exc).__name__}")
            return c
        if not oc:
            c.notes.append(f"core_attempts={k + 1}")
            return c
    raise RuntimeError(f"no F_core case for seed {seed}")


def _gen_case(seed, rseed, max_depth, idiom_p, core, hunt=False) -> Case:
    r = random.Random(rseed)
    schema_b = r.random() < 0.15
    md = max_depth or r.choice((3, 4, 4, 5))
    g = Gen(r, schema_b, md, core)
    if hunt and r.random() < 0.8:
        # bug-hunt mode (D108): an extra draw only in this mode, so default cases are unchanged
        g.hunt2 = hunt == 2
        expr, template = g.hunt()
    elif r.random() < idiom_p:
        expr, template = g.idiom()
        template = "idiom:" + template
    else:
        expr, template = g.alert()
    schema_b = schema_b or g.want_schema_b
    if typ(expr) != "vector":
        expr = Bin(">", Call("vector", (expr,)), Num(0.0))
    recs = dict(g.recs)
    rec_mode = "referenced" if recs else "none"
    # an "expanded" variant: inline every recording rule with probability 0.3 (the checker sees the inline form)
    if recs and r.random() < 0.3 and not any(x.kind == "msel" and x.inner.kind == "rec" for x in walk(expr)) and \
            not any(x.kind == "msel" and x.inner.kind == "rec" for d in recs.values() for x in walk(d.expr)) and \
            all(not d.labels for d in recs.values()):
        from promql_ast import expand
        expr = expand(expr, recs)
        recs = {}
        rec_mode = "expanded"
    scrape_s = r.choices((15, 30, 60), weights=(6, 4, 1))[0]
    eval_s = r.choice((30, 60, 60))
    if eval_s < scrape_s:
        eval_s = scrape_s
    k = r.randint(2, 5)
    njobs = r.choice((1, 2, 2))
    jobs = ["api", "db"][:njobs]
    targets = []
    for i in range(k):
        targets.append(Target(id=f"e{i + 1}", job=jobs[i % njobs] if i < njobs else r.choice(jobs), pod=f"p{i + 1}"))
    fams = set()
    for s in selectors(expr, recs):
        fams.add(s.name)
    if "lat_bucket" in fams or "lat_count" in fams:
        fams.add(HIST)
    ws = wstar(expr, recs, eval_s)
    tau_s = (r.randint(26 * 60, 34 * 60) // scrape_s) * scrape_s
    end_s = tau_s + ws + 6 * eval_s
    end_s = ((end_s + eval_s - 1) // eval_s) * eval_s
    series = gen_db(r, targets, fams, schema_b, scrape_s * 1000, end_s * 1000)
    # Loss (H-event: one event type). Mostly a strict, non-empty subset of the targets that own evidence of the
    # rule (L3 candidates); sometimes any subset, including all targets (L1, for M-fallback).
    ev_targets = sorted({s["target"] for s in series if not s["synthetic"]}) or [t.id for t in targets]
    if r.random() < 0.85 and len(ev_targets) >= 2:
        nlost = r.choices((1, 2, 3), weights=(6, 3, 1))[0]
        nlost = min(nlost, len(ev_targets) - 1)
        lost = sorted(r.sample(ev_targets, nlost))
    else:
        nlost = r.choices((1, 2, 3, k), weights=(4, 3, 1, 2))[0]
        lost = sorted(r.sample([t.id for t in targets], min(nlost, k)))
    event = r.choices(("removal", "scrape_failure", "gap"), weights=(4, 3.5, 2.5))[0]
    c = Case(id=f"s{seed}", seed=seed, expr=expr, recs=recs, rec_mode=rec_mode, targets=targets, series=series,
             scrape_ms=scrape_s * 1000, eval_ms=eval_s * 1000, tau_ms=tau_s * 1000, end_ms=end_s * 1000,
             wstar_ms=ws * 1000, loss={"targets": lost, "event": event, "at_ms": tau_s * 1000},
             schema_b=schema_b, template=template)
    c.thresholds = [t for t in g.thresholds]
    return c


# ================================================================================ data thresholds ===
FLIP = {">": "<", "<": ">", ">=": "<=", "<=": ">=", "==": "==", "!=": "!="}


def _is_ph(n):
    return n.kind == "num" and math.isnan(n.v)


def placeholders(case: Case):
    """(comparand, effective op) for every NaN threshold placeholder, in the alert and its recording rules."""
    out = []
    for root in [case.expr] + [d.expr for d in case.recs.values()]:
        for x in walk(root):
            if x.kind == "bin" and x.op in ("==", "!=", ">", "<", ">=", "<="):
                if _is_ph(x.rhs) and not _is_ph(x.lhs):
                    out.append((x.lhs, x.op))
                elif _is_ph(x.lhs) and not _is_ph(x.rhs):
                    out.append((x.rhs, FLIP[x.op]))
    return out


def _pick(r, op, vals):
    vals = sorted({v for v in vals if isinstance(v, (int, float)) and math.isfinite(v) and v >= 0})
    if not vals:
        return float(r.choice(SCALE_T["any"]))
    v = r.choice(vals)
    if op in (">", ">="):
        lo = max([x for x in vals if x < v], default=None)
        cands = [v * 0.5, v * 0.9, (lo + v) / 2 if lo is not None else v * 0.75]
        t = r.choice(cands)
        if op == ">=" and r.random() < 0.3:
            t = v
        return _nice(max(t, 0.0))
    if op in ("<", "<="):
        hi = min([x for x in vals if x > v], default=None)
        cands = [v * 1.5 + 0.01, v * 1.1 + 0.001, (hi + v) / 2 if hi is not None else v * 1.25 + 0.01]
        t = r.choice(cands)
        if op == "<=" and r.random() < 0.3:
            t = v
        return _nice(t)
    if op == "==":
        return v
    return _nice(v + 1)


def fill_thresholds(case: Case, values: dict, r: random.Random, only=None):
    """Replace NaN placeholders using the comparand values observed in the control world at t_pre
    (`values`: render(comparand) -> list of floats). Comparands without data get a scale-set constant.
    With `only`, just the placeholders whose comparand text is in `only` are filled."""
    from promql_ast import map_nodes
    core = any(x.startswith("core_attempts") for x in case.notes)

    def num(v):
        # F_core mode: some thresholds are written as constant scalar arithmetic, `(t * 1)` (corpus: 206 rules)
        if core and r.random() < 0.08:
            return Paren(Bin("*", Num(v), Num(1.0)))
        return Num(v)

    def f(n):
        if n.kind == "bin" and n.op in FLIP:
            if _is_ph(n.rhs) and not _is_ph(n.lhs):
                t = render(n.lhs)
                if only is None or t in only:
                    return n._replace(rhs=num(float(_pick(r, n.op, values.get(t, [])))))
                return n
            if _is_ph(n.lhs) and not _is_ph(n.rhs):
                t = render(n.rhs)
                if only is None or t in only:
                    return n._replace(lhs=num(float(_pick(r, FLIP[n.op], values.get(t, [])))))
                return n
        if _is_ph(n) and only is None:
            return Num(1.0)
        return n
    case.expr = map_nodes(case.expr, f)
    for name, d in list(case.recs.items()):
        case.recs[name] = d._replace(expr=map_nodes(d.expr, f))


def _nice(x):
    if x == 0 or not math.isfinite(x):
        return 0.0
    return float(f"{x:.3g}")
