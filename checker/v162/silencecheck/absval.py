"""Abstract values for the T1 direction calculus.

A direction set maps each direction ("up", "down") to the set of *causes* that make it reachable
under an admissible deletion: "pool" (a pooled aggregation over a changing set of entities) or
"fallback" (an `or <constant>` branch replacing a vanished operand).
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace

UP, DOWN = "up", "down"
POOL, FALLBACK = "pool", "fallback"
NOCAUSE = frozenset()


def D(up=(), down=()):
    return {UP: frozenset(up), DOWN: frozenset(down)}


EMPTY = D()


def d_union(*ds):
    up, down = set(), set()
    for d in ds:
        up |= d[UP]
        down |= d[DOWN]
    return {UP: frozenset(up), DOWN: frozenset(down)}


def d_flip(d):
    return {UP: d[DOWN], DOWN: d[UP]}


def d_causes(d):
    return d[UP] | d[DOWN]


def d_both(causes):
    c = frozenset(causes)
    return {UP: c, DOWN: c}


def d_add(d, direction, causes):
    out = dict(d)
    out[direction] = out[direction] | frozenset(causes)
    return out


def d_empty(d):
    return not d[UP] and not d[DOWN]


def d_str(d):
    parts = [x for x in (UP, DOWN) if d[x]]
    return "{" + ",".join(parts) + "}"


# Lower bound on the value of every existing element: (value, strict) or None (unbounded).
# Domain assumption (spec 3): sample values are >= 0, so selectors start at (0.0, False).
NONNEG = (0.0, False)


def lo_max(a, b):
    if a is None:
        return b
    if b is None:
        return a
    if a[0] != b[0]:
        return a if a[0] > b[0] else b
    return (a[0], a[1] or b[1])


def lo_min(a, b):
    if a is None or b is None:
        return None
    if a[0] != b[0]:
        return a if a[0] < b[0] else b
    return (a[0], a[1] and b[1])


def lo_positive(a):
    return a is not None and (a[0] > 0 or (a[0] == 0 and a[1]))


@dataclass
class AV:
    """Abstract value of a PromQL sub-expression under admissible deletions."""
    is_scalar: bool = False
    const: bool = False            # no selector underneath: value independent of telemetry
    val: float | None = None       # known constant value
    ids: frozenset = frozenset()   # identity labels still present on output series
    dirs: dict = field(default_factory=lambda: EMPTY)
    pooled: bool = False           # value derived from a pooled aggregation
    vloss: frozenset = NOCAUSE     # elements may vanish because a (pooled) filter/gate flips
    gain: frozenset = NOCAUSE      # elements may appear under deletion
    filt: bool = False             # membership depends on a value filter / gate (per element)
    empt: bool = False             # a pooled value can vanish while inputs still return data (L3b)
    absence: bool = False          # value comes from absent()/absent_over_time()
    fallback: object = None        # value when the primary operand vanished (float | "unknown")
    fb_idiom: bool = False         # an `or <constant>` fallback feeds this value
    lo: object = NONNEG            # lower bound of existing element values
    families: frozenset = frozenset()
    ksm: bool = False              # kube-state-metrics object series underneath
    nolab: bool = False            # output elements carry no labels at all (empty match key)
    jloss: frozenset = NOCAUSE     # element may vanish because an unpinned join partner vanishes (D47)
    bin01: bool = False            # values are 0/1 and can only drop (raw `up` under scrape failure, D52)
    sfn: bool = False              # value of scalar(v) over a non-constant vector (NaN unless one element, D55)
    fb_partial: bool = False       # `fallback` is reached only when every fallback operand is active; one can be
                                   # active alone (D88, FN8)
    ext: frozenset = frozenset()   # v1.6 XL1: the element's value comes partly from an unpinned vector-match partner
                                   # (other entities can supply it); tokens (partner group signature, same leaves)
    pin: object = None             # v1.6 XP1: every element comes from one target (equality matchers on pinning
                                   # labels); a frozenset of the (label, value) matchers, or None
    desc: str = ""

    def with_(self, **kw):
        return replace(self, **kw)

    @property
    def vector(self):
        return not self.is_scalar


def merge(avs, desc=None):
    """Union of alternatives (multiple recording definitions)."""
    avs = list(avs)
    a0 = avs[0]
    ids = a0.ids
    lo = a0.lo
    for a in avs[1:]:
        ids = ids & a.ids
        lo = lo_min(lo, a.lo)
    return AV(
        is_scalar=all(a.is_scalar for a in avs),
        const=all(a.const for a in avs),
        val=a0.val if len({a.val for a in avs}) == 1 else None,
        ids=ids,
        dirs=d_union(*[a.dirs for a in avs]),
        pooled=any(a.pooled for a in avs),
        vloss=frozenset().union(*[a.vloss for a in avs]),
        gain=frozenset().union(*[a.gain for a in avs]),
        filt=any(a.filt for a in avs),
        empt=any(a.empt for a in avs),
        absence=any(a.absence for a in avs),
        fallback=None,
        fb_idiom=any(a.fb_idiom for a in avs),
        lo=lo,
        families=frozenset().union(*[a.families for a in avs]),
        ksm=any(a.ksm for a in avs),
        nolab=all(a.nolab for a in avs),
        jloss=frozenset().union(*[a.jloss for a in avs]),
        bin01=all(a.bin01 for a in avs),
        sfn=any(a.sfn for a in avs),
        fb_partial=any(a.fb_partial for a in avs),
        ext=frozenset().union(*[a.ext for a in avs]),
        pin=a0.pin if all(a.pin == a0.pin for a in avs) else None,
        desc=desc or " | ".join(a.desc for a in avs),
    )
