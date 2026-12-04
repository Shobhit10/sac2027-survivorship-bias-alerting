r"""(b) P6 certain-resolution conditions per aggregate (slot model), machine-checked with Z3.

Encoded definitions (quoted from rq2_theory/v2/PROOFS_v2.md §P6, the normative version cited by the paper's
Table tab:certain; rq2_theory/PROOFS.md v2 §P6 is the earlier version, its min row is checked separately):
- "Setting: top-level `agg(e) > θ`, e unfiltered over scrape-produced slots; observed values v₁..v_n (n ≥ 0);
  m missing slots, each with a value in [0, U], U ∈ (0, ∞]; a missing slot is mandatory (it exists in the true
  world) or optional (it may not). PromQL: an aggregate over an empty group has no output, so the alert is
  inactive. Certain resolution ⟺ in every consistent world the group is empty or agg ≤ θ."
- A5 (FORMAL_MODEL.md §0b): "Key a is certainly resolved at t relative to a loss model 𝓛 if a is inactive at t in
  every database D* consistent with the observations and 𝓛."
- Table rows (PROOFS_v2.md §P6):
  any, n = m = 0: certainly resolved.
  sum (n+m ≥ 1): Σv + m·U ≤ θ; with U = ∞: m = 0 ∧ Σv ≤ θ.  Optional: the same.
  count (n+m ≥ 1): n + m ≤ θ.  Optional: the same.
  max (n+m ≥ 1): max(v ∪ {U if m > 0}) ≤ θ; with U > θ: m = 0 ∧ max v ≤ θ; U ≤ θ: no completeness. Optional: same.
  min, n ≥ 1: min v ≤ θ, or (m > 0 ∧ U ≤ θ).  Optional: min v ≤ θ.
  min, n = 0, m > 0: U ≤ θ (mandatory and optional).
  avg (n+m ≥ 1): (Σv + m·U)/(n + m) ≤ θ; U = ∞ ∧ m > 0: never.  Optional: max over k ∈ {0..m}, n + k ≥ 1, of
  (Σv + k·U)/(n + k) ≤ θ.
- Values: A0/C3, observed and missing values ≥ 0; θ is an arbitrary real.

Encoding: a consistent world = the observed slots (fixed values) plus, for each missing slot j, a presence bit p_j
(forced true when mandatory) and a value w_j ∈ [0, U] (w_j ≥ 0 when U = ∞).  active(world) = group non-empty ∧
agg(group) > θ, written without auxiliary variables (max > θ ⟺ some member > θ; min > θ ⟺ every member > θ;
avg > θ ⟺ Σ > θ·|group|).  For fixed (n, m) every formula is linear real arithmetic.
  SUFF  : cond ∧ world ∧ active                                    -> unsat  (condition is sufficient)
  NEC-q : ¬cond ∧ ∀ world. ¬active                                 -> unsat  (condition is necessary; quantified)
  NEC-w : ¬cond ∧ ¬active(w*)  with w* the proof's witness world   -> unsat  (and the proof's witness is right)
"""
from common import check, family, z3, zand, zor, zsum
from z3 import And, Bool, BoolVal, ForAll, If, Implies, Int, Not, Or, Real, RealVal, ToReal

LEMMA = "P6 certain resolution"
AGGS = ["sum", "count", "max", "min", "avg"]


def obs_vars(n, Ufin):
    v = [Real(f"v{i}") for i in range(n)]
    th, U = Real("theta"), Real("U")
    cons = [x >= 0 for x in v]
    if Ufin:
        cons.append(U > 0)
    return v, th, U, cons


def world_vars(m):
    return [Real(f"w{j}") for j in range(m)], [Bool(f"p{j}") for j in range(m)]


def world_ok(w, p, U, Ufin, mode):
    c = [x >= 0 for x in w]
    if Ufin:
        c += [x <= U for x in w]
    if mode == "mand":
        c += list(p)
    return zand(c)


def active(agg, v, w, p, th):
    n = len(v)
    nonempty = BoolVal(True) if n >= 1 else zor(p)
    if agg == "sum":
        return And(nonempty, zsum(v) + zsum(If(pj, wj, 0) for wj, pj in zip(w, p)) > th)
    if agg == "count":
        return And(nonempty, RealVal(n) + zsum(If(pj, RealVal(1), RealVal(0)) for pj in p) > th)
    if agg == "max":
        return Or(zor(x > th for x in v), zor(And(pj, wj > th) for wj, pj in zip(w, p)))
    if agg == "min":
        return And(nonempty, zand(x > th for x in v), zand(Implies(pj, wj > th) for wj, pj in zip(w, p)))
    if agg == "avg":
        return And(nonempty, zsum(v) + zsum(If(pj, wj, 0) for wj, pj in zip(w, p))
                   > RealVal(n) * th + zsum(If(pj, th, RealVal(0)) for pj in p))
    raise ValueError(agg)


def cond(agg, mode, Ufin, v, th, U, m, variant="v2"):
    """The table's condition for certain resolution (PROOFS_v2.md §P6); variant='v1' = PROOFS.md v2 min row."""
    n = len(v)
    if n == 0 and m == 0:
        return BoolVal(True)
    S = zsum(v)
    if agg == "sum":
        return (S + m * U <= th) if Ufin else And(BoolVal(m == 0), S <= th)
    if agg == "count":
        return RealVal(n + m) <= th
    if agg == "max":
        allv = zand(x <= th for x in v)
        if Ufin:
            return And(allv, (U <= th) if m > 0 else BoolVal(True))
        return And(BoolVal(m == 0), allv)
    if agg == "min":
        if n >= 1:
            some = zor(x <= th for x in v)
            if variant == "v2" and mode == "mand" and Ufin and m > 0:
                return Or(some, U <= th)
            return some
        return (U <= th) if Ufin else BoolVal(False)
    if agg == "avg":
        if not Ufin:
            return And(BoolVal(m == 0), S <= th * n)
        if mode == "mand":
            return S + m * U <= th * (n + m)
        return zand(S + k * U <= th * (n + k) for k in range(m + 1) if n + k >= 1)
    raise ValueError(agg)


def witness(agg, mode, Ufin, v, th, U, m):
    """The world the proofs use to refute certainty when the condition fails."""
    n = len(v)
    S = zsum(v)
    big = (If(th >= 0, th, -th) + 1) * (n + m + 1) + S
    val = U if Ufin else big
    if agg == "min" and mode == "opt":
        p = [BoolVal(n == 0)] * m  # n >= 1: omit every missing slot; n = 0: include them
    elif agg == "avg" and mode == "opt" and n >= 1:
        p = [val * n >= S] * m  # include all iff U >= avg v (f(k) monotone in k with sign of U·n − Σv)
    else:
        p = [BoolVal(True)] * m
    return [val] * m, p


def instances(agg, mode, Ufin, kind, nmax, mmax, variant="v2", cond_fn=None):
    out = []
    for n in range(0, nmax + 1):
        for m in range(0, mmax + 1):
            v, th, U, cons = obs_vars(n, Ufin)
            C = cond_fn(n, m, v, th, U) if cond_fn else cond(agg, mode, Ufin, v, th, U, m, variant)
            w, p = world_vars(m)
            if kind == "SUFF":
                q = cons + [C, world_ok(w, p, U, Ufin, mode), active(agg, v, w, p, th)]
                prem = cons + [C, world_ok(w, p, U, Ufin, mode)]
            elif kind == "NECq":
                body = Implies(world_ok(w, p, U, Ufin, mode), Not(active(agg, v, w, p, th)))
                q = cons + [Not(C), ForAll(w + p, body) if m > 0 else body]
                prem = cons + [Not(C)]
            elif kind == "NECw":
                ws, ps = witness(agg, mode, Ufin, v, th, U, m)
                q = cons + [Not(C), Not(active(agg, v, ws, ps, th))]
                prem = cons + [Not(C)]
            else:
                raise ValueError(kind)
            out.append((f"n={n},m={m}", q, prem))
    return out


def run(nmax=6, mmax=6, nmax_q=4, mmax_q=4):
    for agg in AGGS:
        for mode in ("mand", "opt"):
            for Ufin in (True, False):
                tag = f"{agg}-{mode}-{'Ufin' if Ufin else 'Uinf'}"
                desc = f"{agg}, {'mandatory' if mode == 'mand' else 'optional'} missing slots, U {'finite (symbolic)' if Ufin else '= ∞'}"
                family(f"P6-{tag}-SUFF", LEMMA, f"{desc}: table condition ⇒ certainly resolved",
                       instances(agg, mode, Ufin, "SUFF", nmax, mmax), "unsat",
                       f"n=0..{nmax}, m=0..{mmax}; v, θ, U symbolic", "QF_LRA, explicit missing slots")
                family(f"P6-{tag}-NECq", LEMMA, f"{desc}: certainly resolved ⇒ table condition (∀ worlds)",
                       instances(agg, mode, Ufin, "NECq", nmax_q, mmax_q), "unsat",
                       f"n=0..{nmax_q}, m=0..{mmax_q}; v, θ, U symbolic", "LRA with ∀ over missing values/presence",
                       timeout_s=120)
                family(f"P6-{tag}-NECw", LEMMA, f"{desc}: the proof's witness world refutes certainty when the condition fails",
                       instances(agg, mode, Ufin, "NECw", nmax, mmax), "unsat",
                       f"n=0..{nmax}, m=0..{mmax}; v, θ, U symbolic", "QF_LRA, witness = all missing at U (or large)")

    # ---- premise / conjunct removal: the solver must find a counterexample ----
    def drop(cid, agg, mode, Ufin, fn, what, nm=3):
        family(cid, LEMMA + " (conjunct dropped)", what,
               instances(agg, mode, Ufin, "SUFF", nm, nm, cond_fn=fn), "sat",
               f"search n,m ≤ {nm}", "QF_LRA", mode="any")

    drop("P6-drop-sum-Uinf-m0", "sum", "mand", False, lambda n, m, v, th, U: zsum(v) <= th,
         "sum, U = ∞: resolving on Σv ≤ θ without m = 0 is NOT certain")
    drop("P6-drop-sum-Ufin-mU", "sum", "mand", True, lambda n, m, v, th, U: zsum(v) <= th,
         "sum, finite U: dropping the m·U term is NOT certain")
    drop("P6-drop-max-Uinf-m0", "max", "mand", False, lambda n, m, v, th, U: zand(x <= th for x in v),
         "max, U = ∞: resolving on max v ≤ θ without m = 0 is NOT certain")
    drop("P6-drop-max-Ufin-U", "max", "mand", True, lambda n, m, v, th, U: zand(x <= th for x in v),
         "max, finite U: dropping 'U ≤ θ if m > 0' is NOT certain")
    drop("P6-drop-avg-Uinf-m0", "avg", "mand", False, lambda n, m, v, th, U: zsum(v) <= th * n,
         "avg, U = ∞: resolving on avg v ≤ θ without m = 0 is NOT certain")
    drop("P6-drop-avg-Ufin-mU", "avg", "mand", True, lambda n, m, v, th, U: zsum(v) <= th * n,
         "avg, finite U: dropping the m·U terms is NOT certain")
    drop("P6-drop-count-m", "count", "mand", True, lambda n, m, v, th, U: RealVal(n) <= th,
         "count: resolving on n ≤ θ (missing slots ignored) is NOT certain")
    drop("P6-drop-min-n1", "min", "mand", False,
         lambda n, m, v, th, U: BoolVal(True) if n == 0 else zor(x <= th for x in v),
         "min, U = ∞: dropping n ≥ 1 (resolve when nothing is observed) is NOT certain")
    # PROOFS.md v2 (superseded) min row: necessity fails for bounded U (fixed in PROOFS_v2.md)
    family("P6-oldminrow-mand-Ufin-NECq", LEMMA + " (PROOFS.md v2 min row)",
           "old min row 'n ≥ 1 ∧ min v ≤ θ' as an iff: certain resolution WITHOUT the condition exists (bounded U)",
           instances("min", "mand", True, "NECq", 2, 2, variant="v1"), "sat", "n,m ≤ 2",
           "LRA with ∀", mode="any", timeout_s=120)
    family("P6-oldminrow-mand-Uinf-NECq", LEMMA + " (PROOFS.md v2 min row)",
           "old min row is exact for U = ∞ (the ledger's 'min needs n ≥ 1 ∧ min ≤ θ')",
           instances("min", "mand", False, "NECq", 3, 3, variant="v1"), "unsat", "n,m ≤ 3", "LRA with ∀",
           timeout_s=120)
    # count row stated without the n + m ≥ 1 guard: fails only at n = m = 0 with θ < 0 (covered by the 'any' row)
    v, th, U, cons = obs_vars(0, True)
    check("P6-count-noguard-edge", LEMMA + " (edge)",
          "'count needs n + m ≤ θ' read without the 'any, n = m = 0' row: n = m = 0, θ < 0 is certain but n + m > θ",
          cons + [Not(RealVal(0) <= th)], "sat", "n = m = 0", "QF_LRA",
          note="harmless: Table tab:certain lists the n = m = 0 row first")

    # ---- Corollary 6a: necessity of slot completeness (U = ∞; max also with finite U > θ) ----
    for agg, Ufin in (("sum", False), ("avg", False), ("max", False), ("max", True)):
        for mode in ("mand", "opt"):
            inst = []
            for n in range(0, 4):
                for m in range(1, 4):
                    v, th, U, cons = obs_vars(n, Ufin)
                    w, p = world_vars(m)
                    obs_inactive = Not(active(agg, v, [], [], th))
                    body = Implies(world_ok(w, p, U, Ufin, mode), Not(active(agg, v, w, p, th)))
                    extra = [U > th] if Ufin else []
                    inst.append((f"n={n},m={m}", cons + extra + [obs_inactive, ForAll(w + p, body)],
                                 cons + extra + [obs_inactive]))
            family(f"C6a-{agg}-{mode}-{'UfinGTtheta' if Ufin else 'Uinf'}", "Corollary 6a (necessity)",
                   f"{agg}: condition false on the observed slots and ≥ 1 missing slot ⇒ some consistent world fires",
                   inst, "unsat", "n=0..3, m=1..3", "LRA with ∀", timeout_s=120)
    for agg, Ufin, note in (("count", False, "count: n + m ≤ θ"), ("min", False, "min: an observed v ≤ θ"),
                            ("sum", True, "sum with bounded U: Σv + mU ≤ θ")):
        inst = []
        for n in range(0, 3):
            for m in range(1, 3):
                v, th, U, cons = obs_vars(n, Ufin)
                w, p = world_vars(m)
                body = Implies(world_ok(w, p, U, Ufin, "mand"), Not(active(agg, v, w, p, th)))
                inst.append((f"n={n},m={m}", cons + [ForAll(w + p, body)]))
        family(f"C6a-weaker-{agg}-{'Ufin' if Ufin else 'Uinf'}", "Corollary 6a (weaker guards exist)",
               f"{note}: a certain resolution with a missing slot exists (no completeness needed)", inst, "sat",
               "n ≤ 2, m = 1..2", "LRA with ∀", mode="any", timeout_s=120)


    # ---- unbounded (symbolic n, m) summary encodings ----
    # Trusted summary facts (not machine-checked here): a sum of m values in [0, U] lies in [0, m·U] and every
    # point of that interval is a sum of m such values; the max/min of a non-empty finite set is one of its members.
    n, m, k = Int("n"), Int("m"), Int("k")
    S, X, th, U = Real("S"), Real("X"), Real("theta"), Real("U")
    mu, xi, nu, ze = Real("max_obs"), Real("max_miss"), Real("min_obs"), Real("min_miss")
    rn, rm, rk = ToReal(n), ToReal(m), ToReal(k)
    base = [n >= 0, m >= 0, n + m >= 1, S >= 0, Implies(n == 0, S == 0)]
    big = If(th >= 0, th, -th) + 1

    def uchk(cid, claim, prem, neg, scope, enc, t=60):
        check(cid, LEMMA, claim, prem + neg, "unsat", scope, enc, timeout_s=t, premises=prem)

    uchk("P6U-sum-mand-Ufin-SUFF", "sum, finite U, any n, m: Σv + mU ≤ θ ⇒ certain",
         base + [U > 0, S + rm * U <= th, X >= 0, X <= rm * U], [S + X > th], "unbounded n, m", "summary (S, X)")
    uchk("P6U-sum-mand-Ufin-NECw", "sum, finite U, any n, m: ¬(Σv + mU ≤ θ) ⇒ the world 'all at U' fires",
         base + [U > 0, Not(S + rm * U <= th)], [Not(S + rm * U > th)], "unbounded n, m", "summary")
    uchk("P6U-sum-Uinf-SUFF", "sum, U = ∞, any n: m = 0 ∧ Σv ≤ θ ⇒ certain",
         base + [m == 0, S <= th, X == 0], [S + X > th], "unbounded n", "summary")
    uchk("P6U-sum-Uinf-NECw", "sum, U = ∞, any n, m ≥ 1: a missing slot at |θ|+1 fires",
         base + [m >= 1], [Not(S + big > th)], "unbounded n, m", "summary")
    uchk("P6U-count-SUFF", "count, any n, m, k ≤ m present: n + m ≤ θ ⇒ certain",
         [n >= 0, m >= 0, n + m >= 1, k >= 0, k <= m, rn + rm <= th, n + k >= 1], [rn + rk > th],
         "unbounded n, m, k", "QF_LIRA")
    uchk("P6U-count-NECw", "count, any n, m: n + m > θ ⇒ the world with every slot fires",
         [n >= 0, m >= 0, n + m >= 1, Not(rn + rm <= th)], [Not(rn + rm > th)], "unbounded n, m", "QF_LIRA")
    uchk("P6U-max-Ufin-SUFF", "max, finite U, any n ≥ 1, m ≥ 1: max v ≤ θ ∧ U ≤ θ ⇒ certain",
         [U > 0, mu >= 0, xi >= 0, xi <= U, mu <= th, U <= th], [Or(mu > th, xi > th)], "unbounded n, m",
         "summary (max_obs, max_miss)")
    uchk("P6U-min-mand-Ufin-SUFF", "min mandatory, finite U, n, m ≥ 1: min v ≤ θ ∨ U ≤ θ ⇒ certain",
         [U > 0, nu >= 0, ze >= 0, ze <= U, Or(nu <= th, U <= th)], [And(nu > th, ze > th)],
         "unbounded n, m ≥ 1", "summary (min_obs, min_miss)")
    uchk("P6U-min-mand-Ufin-NECw", "min mandatory, finite U, n, m ≥ 1: else the world 'all missing at U' fires",
         [U > 0, nu >= 0, Not(Or(nu <= th, U <= th))], [Not(And(nu > th, U > th))], "unbounded n, m ≥ 1", "summary")
    uchk("P6U-avg-mand-Ufin-SUFF", "avg mandatory, finite U, any n, m: Σv + mU ≤ θ(n+m) ⇒ certain",
         base + [U > 0, S + rm * U <= th * (rn + rm), X >= 0, X <= rm * U], [S + X > th * (rn + rm)],
         "unbounded n, m", "summary, nonlinear integer-real")
    uchk("P6U-avg-Uinf-NECw", "avg, U = ∞, any n, m ≥ 1: the missing slots at (|θ|+1)(n+m+1) fire",
         base + [m >= 1], [Not(S + rm * (big * (rn + rm + 1)) > th * (rn + rm))], "unbounded n, m",
         "summary, nonlinear integer-real")
    # avg, optional, finite U: the proof's monotonicity in k (include all iff U·n ≥ Σv) for symbolic n, m, k
    closed = If(n == 0, U <= th, If(U * rn >= S, S + rm * U <= th * (rn + rm), S <= th * rn))
    uchk("P6U-avg-opt-Ufin-SUFF",
         "avg optional, finite U, any n, m, k: closed form of 'max over k' (k = m iff U·n ≥ Σv, else 0) ⇒ certain",
         base + [U > 0, k >= 0, k <= m, n + k >= 1, closed, X >= 0, X <= rk * U], [S + X > th * (rn + rk)],
         "unbounded n, m, k", "summary, nonlinear integer-real", t=120)
    uchk("P6U-avg-opt-Ufin-NECw", "avg optional, finite U: if the closed form fails, the proof's witness fires",
         base + [U > 0, Not(closed)],
         [Not(If(n == 0, U > th, If(U * rn >= S, S + rm * U > th * (rn + rm), S > th * rn)))],
         "unbounded n, m", "summary, nonlinear integer-real", t=120)


if __name__ == "__main__":
    run()
