r"""(a) P2 directionality, machine-checked with Z3.

Encoded definitions (quoted):
- PROOFS.md v2 / PROOFS_v2.md §P2: "Assume a same-key, finite, persisting element of the top-level condition
  `c ⋈ θ`, post-drain. `>`: c ≤ θ after c > θ, so a strict decrease: requires ↓ ∈ dir(c) [resolution];
  [false→true] requires ↑ ∈ dir(c). `≥`: c < θ after c ≥ θ ... requires ↓. `<` / `≤`: symmetric: requires ↑
  [resolution], requires ↓ [false→true]."
- Corollary (PROOFS.md §P2; paper 05_theory.tex Corollary 1): "On persisting keys, sum/count/max over unfiltered
  scrape-produced selectors, with > or ≥, can only falsely resolve (Incomplete aspect). min > θ can only falsely
  fire (Phantom aspect). Rules over up under scrape failure behave differently, because up has dir = {↓}."
- Lemma D (PROOFS.md §L1): "For finite multisets G′ ⊆ G of non-negative reals, with G′ ≠ ∅: sum, count and max
  do not increase; min does not decrease; avg, stddev and stdvar are unordered."
- P1 base row: "scrape-produced selector; range function of one | dir ∅ | dom {vanish}" (post-drain the loss only
  DELETES series, L0: "every lost series contributes nothing ... every surviving series is identical").
- A0 / C3: values finite and ≥ 0.  A0′: divisors > 0.
- P1 rows: "avg / stddev / stdvar / histogram_quantile: {↑, ↓}"; "e₁ / e₂: dir(e₁) ∪ flip(dir(e₂))", so a ratio of
  sums has {↑, ↓}.  The quantile abstraction is the classic-bucket histogram_quantile (Prometheus BucketQuantile,
  transcribed in rq5_remedies/guard_contract/v2c/model.py) on a fixed 3-bucket layout.

Slot encoding: a pooled group of N slots with values v_i (reals); a loss deletes an arbitrary subset (Bool lost_i);
"persisting" = at least one slot survives (the same-key output still exists post-drain).  c = agg(all),
c' = agg(survivors).  FR (false resolution) = cond(c) ∧ ¬cond(c'); FF (false firing) = ¬cond(c) ∧ cond(c').
Every query quantifies over ALL loss subsets and ALL real values (and θ) for the fixed N.
Unbounded variant: the group is split into kept/lost parts summarised by (sum, count, max, min); trusted facts:
sum/count/max/min of a disjoint union are the sum/sum/max/min of the parts', and a sum of reals ≥ 0 is ≥ 0.
"""
from common import check, family, z3, zand, zisum, zor, zsum
from z3 import And, Bool, If, Implies, Int, Not, Or, Real, RealVal

LEMMA = "P2 directionality"
CMPS = [">", ">=", "<", "<="]


def cmpf(op, c, th):
    return {">": c > th, ">=": c >= th, "<": c < th, "<=": c <= th}[op]


def cmp_frac(op, num, den, th):
    """num/den ⋈ th with den > 0, written without division."""
    return cmpf(op, num, th * den)


def mx(vals, mem, tag, cons):
    m = Real(tag)
    cons.append(zand(Implies(mi, m >= v) for v, mi in zip(vals, mem)))
    cons.append(zor(And(mi, m == v) for v, mi in zip(vals, mem)))
    return m


def mn(vals, mem, tag, cons, may_be_empty=False):
    m = Real(tag)
    cons.append(zand(Implies(mi, m <= v) for v, mi in zip(vals, mem)))
    witness = zor(And(mi, m == v) for v, mi in zip(vals, mem))
    cons.append(Implies(zor(mem), witness) if may_be_empty else witness)
    return m


def slots(N, tag, nonneg=True):
    v = [Real(f"{tag}v{i}") for i in range(N)]
    lost = [Bool(f"{tag}lost{i}") for i in range(N)]
    cons = [x >= 0 for x in v] if nonneg else []
    kept = [Not(lo) for lo in lost]
    cons.append(zor(kept))  # persisting key: at least one slot survives
    return v, lost, kept, cons


def cond_pair(agg, op, N, nonneg=True, extra=None):
    """Return (cond_before, cond_after, constraints) for the explicit N-slot encoding."""
    th = Real("theta")
    allm = [z3.BoolVal(True)] * N
    if agg in ("sum", "count", "max", "min", "avg", "stdvar"):
        v, lost, kept, cons = slots(N, "", nonneg)
        if agg == "sum":
            c = zsum(v)
            c2 = zsum(If(k, x, 0) for x, k in zip(v, kept))
            return cmpf(op, c, th), cmpf(op, c2, th), cons
        if agg == "count":
            c = zisum([z3.IntVal(1)] * N)
            c2 = zisum(If(k, 1, 0) for k in kept)
            return cmpf(op, z3.ToReal(c), th), cmpf(op, z3.ToReal(c2), th), cons
        if agg == "max":
            c = mx(v, allm, "max_all", cons)
            c2 = mx(v, kept, "max_kept", cons)
            return cmpf(op, c, th), cmpf(op, c2, th), cons
        if agg == "min":
            c = mn(v, allm, "min_all", cons)
            c2 = mn(v, kept, "min_kept", cons)
            return cmpf(op, c, th), cmpf(op, c2, th), cons
        if agg == "avg":
            s, n = zsum(v), RealVal(N)
            s2 = zsum(If(k, x, 0) for x, k in zip(v, kept))
            n2 = zsum(If(k, RealVal(1), RealVal(0)) for k in kept)
            return cmp_frac(op, s, n, th), cmp_frac(op, s2, n2, th), cons
        if agg == "stdvar":  # population variance, PromQL stdvar: (n Σv² − (Σv)²)/n²
            s, q, n = zsum(v), zsum(x * x for x in v), RealVal(N)
            s2 = zsum(If(k, x, 0) for x, k in zip(v, kept))
            q2 = zsum(If(k, x * x, 0) for x, k in zip(v, kept))
            n2 = zsum(If(k, RealVal(1), RealVal(0)) for k in kept)
            return (cmp_frac(op, n * q - s * s, n * n, th), cmp_frac(op, n2 * q2 - s2 * s2, n2 * n2, th), cons)
    if agg == "ratio":  # sum(a)/sum(b), fate-shared slot pairs (a_i, b_i), A0': denominators > 0
        a = [Real(f"a{i}") for i in range(N)]
        b = [Real(f"b{i}") for i in range(N)]
        lost = [Bool(f"lost{i}") for i in range(N)]
        kept = [Not(lo) for lo in lost]
        cons = [x >= 0 for x in a + b] + [zor(kept)]
        if extra == "dominated":
            cons += [ai <= bi for ai, bi in zip(a, b)]
        A, B = zsum(a), zsum(b)
        A2 = zsum(If(k, x, 0) for x, k in zip(a, kept))
        B2 = zsum(If(k, x, 0) for x, k in zip(b, kept))
        cons += [B > 0, B2 > 0]
        return cmp_frac(op, A, B, th), cmp_frac(op, A2, B2, th), cons
    if agg.startswith("hq"):  # histogram_quantile(q, sum by (le)(slots)), buckets le = 1, 2, +Inf
        q = RealVal(agg[2:]) / 100
        b1, b2 = RealVal(1), RealVal(2)
        cnt = [[Real(f"c{i}_{j}") for j in range(3)] for i in range(N)]
        lost = [Bool(f"lost{i}") for i in range(N)]
        kept = [Not(lo) for lo in lost]
        cons = [zor(kept)]
        for ci in cnt:  # cumulative counts per slot: 0 <= c1 <= c2 <= c3
            cons += [ci[0] >= 0, ci[0] <= ci[1], ci[1] <= ci[2]]

        def hq(mem, tag):
            C = [zsum(If(mi, ci[j], 0) for ci, mi in zip(cnt, mem)) for j in range(3)]
            Q = Real(tag)
            rank = q * C[2]
            cons.append(C[2] > 0)  # otherwise NaN (no comparison is true): excluded
            cons.append(Implies(C[0] >= rank, Q * C[0] == b1 * rank))
            cons.append(Implies(And(C[0] < rank, C[1] >= rank), (Q - b1) * (C[1] - C[0]) == (b2 - b1) * (rank - C[0])))
            cons.append(Implies(And(C[0] < rank, C[1] < rank), Q == b2))
            return Q

        Q1, Q2 = hq(allm, "hq_all"), hq(kept, "hq_kept")
        return cmpf(op, Q1, th), cmpf(op, Q2, th), cons
    raise ValueError(agg)


def expected(agg, op):
    """(FR possible?, FF possible?) per P2 + Lemma D + P1."""
    if agg in ("sum", "count", "max"):
        return (True, False) if op in (">", ">=") else (False, True)
    if agg == "min":
        return (False, True) if op in (">", ">=") else (True, False)
    return (True, True)


def run(nmax_lin=10, nmax_nl=4):
    # ---- explicit N-slot encoding, every comparator, both flips ----
    for agg in ["sum", "count", "max", "min", "avg", "stdvar", "ratio", "hq50", "hq99"]:
        for op in CMPS:
            fr_ok, ff_ok = expected(agg, op)
            for kind, possible in (("FR", fr_ok), ("FF", ff_ok)):
                lin = agg in ("sum", "count", "max", "min")
                if possible:
                    inst = []
                    for N in range(2, nmax_nl + 1):
                        c1, c2, cons = cond_pair(agg, op, N)
                        flip = And(c1, Not(c2)) if kind == "FR" else And(Not(c1), c2)
                        inst.append((f"N={N}", cons + [flip]))
                    family(f"P2-{agg}{op}-{kind}", LEMMA,
                           f"{agg}(slots) {op} θ: a deletion of slots CAN {'falsely resolve' if kind == 'FR' else 'falsely fire'} (persisting key)",
                           inst, "sat", f"witness search N=2..{nmax_nl}", "explicit slots, all loss subsets",
                           mode="any", timeout_s=60)
                else:
                    top = nmax_lin if lin else nmax_nl
                    inst = []
                    for N in range(1, top + 1):
                        c1, c2, cons = cond_pair(agg, op, N)
                        flip = And(c1, Not(c2)) if kind == "FR" else And(Not(c1), c2)
                        pre = c1 if kind == "FR" else Not(c1)
                        inst.append((f"N={N}", cons + [flip], cons + [pre]))
                    family(f"P2-{agg}{op}-{kind}", LEMMA,
                           f"{agg}(slots) {op} θ: a deletion of slots can NOT {'falsely resolve' if kind == 'FR' else 'falsely fire'} (persisting key)",
                           inst, "unsat", f"bounded N=1..{top}, all subsets, all reals", "explicit slots, all loss subsets",
                           mode="all", timeout_s=60)
    # ratio under domination (errors <= requests per object): still both directions
    for kind in ("FR", "FF"):
        c1, c2, cons = cond_pair("ratio", ">", 2, extra="dominated")
        flip = And(c1, Not(c2)) if kind == "FR" else And(Not(c1), c2)
        check(f"P2-ratio>-{kind}-dominated", LEMMA, f"sum(a)/sum(b) > θ with a_i ≤ b_i: {kind} possible",
              cons + [flip], "sat", "N=2", "explicit slot pairs")

    # ---- unbounded (partition summaries; any number of slots) ----
    th = Real("theta")
    for op in CMPS:
        K, L = Real("K"), Real("L")
        nk, nl = Int("nk"), Int("nl")
        Mk, Ml, mk, ml = Real("Mk"), Real("Ml"), Real("mk"), Real("ml")
        hl = Bool("lost_nonempty")
        base = {
            "sum": ([K >= 0, L >= 0], K + L, K),
            "count": ([nk >= 1, nl >= 0], z3.ToReal(nk + nl), z3.ToReal(nk)),
            "max": ([Mk >= 0, Ml >= 0], If(And(hl, Ml > Mk), Ml, Mk), Mk),
            "min": ([mk >= 0, ml >= 0], If(And(hl, ml < mk), ml, mk), mk),
        }
        for agg, (cons, c, c2) in base.items():
            fr_ok, ff_ok = expected(agg, op)
            for kind, possible in (("FR", fr_ok), ("FF", ff_ok)):
                if possible:
                    continue
                flip = And(cmpf(op, c, th), Not(cmpf(op, c2, th))) if kind == "FR" else \
                    And(Not(cmpf(op, c, th)), cmpf(op, c2, th))
                pre = cmpf(op, c, th) if kind == "FR" else Not(cmpf(op, c, th))
                check(f"P2U-{agg}{op}-{kind}", LEMMA,
                      f"{agg} {op} θ: no {'false resolution' if kind == 'FR' else 'false firing'} for ANY number of slots",
                      cons + [flip], "unsat", "unbounded (symbolic group sizes)",
                      "kept/lost partition summaries (trusted: union laws, Σ of reals ≥ 0 is ≥ 0)",
                      premises=cons + [pre])

    # ---- premise removal ----
    # (1) drop A0 (negative values allowed): sum can falsely fire; max/min/count are unaffected.
    for agg in ("sum", "max", "min", "count"):
        op = ">"
        kind = "FF" if agg != "min" else "FR"
        inst = []
        for N in range(1, 7):
            c1, c2, cons = cond_pair(agg, op, N, nonneg=False)
            flip = And(Not(c1), c2) if kind == "FF" else And(c1, Not(c2))
            inst.append((f"N={N}", cons + [flip], cons + [Not(c1) if kind == "FF" else c1]))
        exp = "sat" if agg == "sum" else "unsat"
        family(f"P2-dropA0-{agg}>-{kind}", LEMMA + " (premise A0 dropped)",
               f"without A0 (values may be < 0): {agg} > θ {kind} {'becomes possible' if exp == 'sat' else 'stays impossible'}",
               inst, exp, "N=1..6", "explicit slots, values unrestricted",
               mode="any" if exp == "sat" else "all",
               note="A0 is needed for sum only; count/max/min directionality holds for arbitrary reals")
    # (2) drop 'persisting' (the whole group may be lost: M-vanish) -> min > θ can resolve (output vanishes)
    th = Real("theta")
    v = [Real(f"v{i}") for i in range(3)]
    lost = [Bool(f"lost{i}") for i in range(3)]
    kept = [Not(x) for x in lost]
    cons = [x >= 0 for x in v]
    m_all = mn(v, [z3.BoolVal(True)] * 3, "min_all", cons)
    m_k = mn(v, kept, "min_kept", cons, may_be_empty=True)
    nonempty = zor(kept)
    after = And(nonempty, m_k > th)  # PromQL: an empty group has no output -> condition inactive
    check("P2-dropPersist-min>-FR", LEMMA + " (premise 'persisting' dropped)",
          "min > θ resolves when every slot is lost (M-vanish), as the paper states",
          cons + [m_all > th, Not(after)], "sat", "N=3", "explicit slots, empty survivor set allowed")
    # (3) drop 'scrape-produced' (scraper-synthetic up: same-key update 1 -> 0 instead of deletion)
    inst_min, inst_sum = [], []
    for N in range(1, 6):
        v = [Real(f"v{i}") for i in range(N)]
        fail = [Bool(f"failed{i}") for i in range(N)]
        v2 = [If(f, RealVal(0), x) for f, x in zip(fail, v)]  # up{X} = 0 under scrape failure, key persists
        cons = [Or(x == 0, x == 1) for x in v]  # up ∈ {0,1}
        allm = [z3.BoolVal(True)] * N
        a1, a2 = mn(v, allm, "min_b", cons), mn(v2, allm, "min_a", cons)
        inst_min.append((f"N={N}", cons + [a1 > th, Not(a2 > th)]))
        inst_sum.append((f"N={N}", [Or(x == 0, x == 1) for x in v] + [Not(zsum(v) > th), zsum(v2) > th],
                         [Or(x == 0, x == 1) for x in v] + [Not(zsum(v) > th)]))
    family("P2-up-min>-FR", LEMMA + " (scraper-synthetic up)",
           "min(up) > θ CAN falsely resolve under scrape failure (dir(up) = {↓})", inst_min, "sat", "N=1..5",
           "up slots ∈ {0,1}, failed slots set to 0, key persists", mode="any")
    family("P2-up-sum>-FF", LEMMA + " (scraper-synthetic up)",
           "sum(up) > θ still can NOT falsely fire under scrape failure", inst_sum, "unsat", "N=1..5",
           "up slots ∈ {0,1}, failed slots set to 0", mode="all")
    # (4) drop 'unfiltered' (A19 counterexample sum(sum by (dept)(sal) == 20) > θ): false firing possible
    sal = [Real(f"sal{i}") for i in range(3)]  # sal0, sal1 in dept A; sal2 in dept B
    lost = [Bool(f"lost{i}") for i in range(3)]
    kept = [Not(x) for x in lost]
    cons = [x >= 0 for x in sal]
    A_b, B_b = sal[0] + sal[1], sal[2]
    A_a, B_a = If(kept[0], sal[0], 0) + If(kept[1], sal[1], 0), If(kept[2], sal[2], 0)
    nA_a, nB_a = Or(kept[0], kept[1]), kept[2]

    def outer(Av, Bv, nA, nB):
        pa, pb = And(nA, Av == 20), And(nB, Bv == 20)
        return Or(pa, pb), If(pa, Av, 0) + If(pb, Bv, 0)

    ex_b, s_b = outer(A_b, B_b, True, True)
    ex_a, s_a = outer(A_a, B_a, nA_a, nB_a)
    check("P2-dropUnfiltered-A19-FF", LEMMA + " (premise 'unfiltered' dropped)",
          "sum(sum by (dept)(sal) == 20) > θ CAN falsely fire (paper A19 counterexample 20 → 40)",
          cons + [ex_b, ex_a, Not(s_b > th), s_a > th], "sat", "3 targets, 2 depts", "two-level aggregation with filter")
    # (5) C3 counterexample of 05_theory.tex: (1 - sum(x)) * (1 - sum(y)); factors each non-decreasing under a
    #     loss, yet the product falls (4 -> 2) because both factors are negative; with C3 it cannot.
    Sx, Sy, Lx = Real("Sx"), Real("Sy"), Real("Lx")
    f, g, f2 = 1 - Sx, 1 - Sy, 1 - (Sx - Lx)
    base = [Sx >= 0, Sy >= 0, Lx >= 0, Lx <= Sx]
    check("P1-C3-product-ce", "P1 product rule (C3 dropped)",
          "without C3 the product of two {↑} factors can DECREASE under a loss",
          base + [f * g > f2 * g], "sat", "symbolic sums", "QF_NRA")
    check("P1-C3-product-ok", "P1 product rule under C3",
          "with C3 (both factors ≥ 0 before and after) the product of {↑} factors cannot decrease",
          base + [f >= 0, g >= 0, f2 >= 0, f * g > f2 * g], "unsat", "symbolic sums", "QF_NRA",
          premises=base + [f >= 0, g >= 0, f2 >= 0, Lx > 0])
    check("P1-C3-paper-numbers", "P1 product rule (paper's numbers)",
          "Σx = Σy = 3, lose a summand 1 of x: product 4 → 2",
          [Sx == 3, Sy == 3, Lx == 1, f * g == 4, f2 * g == 2], "sat", "concrete", "QF_NRA")
    # (6) == / != : any truth change needs c' != c (necessary; trivial)
    c, c2 = Real("c"), Real("c2")
    check("P2-eq-necessary", LEMMA, "for == and !=, a truth change requires c' ≠ c",
          [c2 == c, Or(And(c == th, c2 != th), And(c != th, c2 == th))], "unsat", "symbolic", "QF_LRA")


if __name__ == "__main__":
    run()
