r"""(b, continued) P6-ratio: certain resolution for ratios of sums over fate-shared slots (paper Proposition 4,
Table tab:ratio, Corollary 3 = PROOFS.md §P6-ratio / Corollary R1), machine-checked with Z3.

Encoded definitions (quoted from rq2_theory/PROOFS.md §P6-ratio):
- "Condition `A / B > θ` with θ ≥ 0, where A = sum of the numerator series and B = sum of the denominator series,
  over the same slot set.  Fate-shared slots. Slot j is one object's pair (a_j, b_j). It is observed or missing as
  a whole.  Observed: n slots, A_o = Σ a_i, B_o = Σ b_i. Write R_o = A_o / B_o when B_o > 0.  Missing: m slots
  with unknown (x_j, y_j). Write X = Σ x_j, Y = Σ y_j.  True ratio in a consistent world: R* = (A_o+X)/(B_o+Y)."
- "Model I (independent): x_j ∈ [0, U] and y_j ∈ [0, U].  Model D_ρ (per-slot ratio bound ρ ≥ 0): y_j ∈ [0, U]
  and 0 ≤ x_j ≤ ρ · y_j.  Domination is D_1: errors ≤ requests on every object."
- "PromQL semantics. ... A/0 is +Inf if A > 0 (fires) and NaN if A = 0 (`NaN > θ` is false: inactive)."
- "Certain resolution (A5, P6): in every consistent world, the output is absent or R* ≤ θ."
- Table (B_o > 0): I,U<∞: A_o + mU ≤ θB_o.  I,U=∞: m = 0 ∧ R_o ≤ θ.  D_ρ,U<∞: R_o ≤ θ ∧ mU(ρ − θ) ≤ θB_o − A_o.
  D_ρ,U=∞,m>0: R_o ≤ θ ∧ ρ ≤ θ.  D_1,θ<1,U<∞: R_o ≤ θ ∧ mU(1 − θ) ≤ θB_o − A_o.  D_1,θ<1,U=∞: m = 0 ∧ R_o ≤ θ.
  D_1, θ ≥ 1: always.
- "Case B_o = 0 ... With m > 0, Model I: a world with Y = 0 < X gives +Inf. Never certain.  With m > 0, Model D_ρ:
  R* = X / Y ≤ ρ, or NaN when Y = 0. Certain iff ρ ≤ θ."
- Lemma R (mediant), Corollary R1 (necessity) and the worked example of "What this means", item 3.

Only the sums of the observed slots matter for R*, so the observed side is the pair (A_o, B_o); every missing slot
is explicit (m = 0..MMAX).  Products θ·Y and ρ·y_j make the queries nonlinear (QF_NRA, decided by nlsat).
"""
from common import check, family, z3, zand, zsum
from z3 import And, ForAll, If, Implies, Not, Or, Real, RealVal

LEMMA = "P6-ratio certain resolution"


def setup(m, Ufin, model):
    Ao, Bo, th, U, rho = Real("A_o"), Real("B_o"), Real("theta"), Real("U"), Real("rho")
    x = [Real(f"x{j}") for j in range(m)]
    y = [Real(f"y{j}") for j in range(m)]
    obs = [Ao >= 0, Bo >= 0, th >= 0]
    if Ufin:
        obs.append(U > 0)
    if model == "D":
        obs.append(rho >= 0)
    if model == "D1":
        obs += [rho == 1, Ao <= Bo]  # errors <= requests on EVERY object, observed ones included
    return Ao, Bo, th, U, rho, x, y, obs


def world_ok(x, y, U, rho, Ufin, model):
    c = []
    for xj, yj in zip(x, y):
        c += [yj >= 0, xj >= 0]
        if Ufin:
            c.append(yj <= U)
        if model == "I":
            if Ufin:
                c.append(xj <= U)
        else:
            c.append(xj <= rho * yj)
    return zand(c)


def active(Ao, Bo, th, x, y):
    A, B = Ao + zsum(x), Bo + zsum(y)
    return If(B > 0, A > th * B, A > 0)  # A/0: +Inf fires iff A > 0; 0/0 = NaN is inactive


def cond(model, Ufin, Ao, Bo, th, U, rho, m):
    Ro_le = Ao <= th * Bo  # R_o ≤ θ with B_o > 0
    if model == "I":
        return (Ao + m * U <= th * Bo) if Ufin else And(z3.BoolVal(m == 0), Ro_le)
    if model in ("D", "D1"):
        if Ufin:
            return And(Ro_le, m * U * (rho - th) <= th * Bo - Ao)
        if m == 0:
            return Ro_le
        return And(Ro_le, rho <= th)
    raise ValueError(model)


def witness(model, Ufin, Ao, Bo, th, U, rho, m):
    """The proof's supremum-approaching world (B_o > 0)."""
    if m == 0:
        return [], []
    if model == "I":
        if Ufin:
            return [U] * m, [RealVal(0)] * m
        big = th * Bo + 1  # one missing slot at (θB_o + 1, 0) suffices
        return [big] + [RealVal(0)] * (m - 1), [RealVal(0)] * m
    # D_rho / D_1
    if Ufin:
        up = rho * Bo > Ao  # rho > R_o: all at (rho U, U); else all at (0, 0)
        return [If(up, rho * U, 0)] * m, [If(up, U, 0)] * m
    # U = ∞: if R_o > θ the world (0,0) fires; else if rho > θ choose Y > (θB_o − A_o)/(rho − θ)
    need = If(rho > th, (th * Bo - Ao) / (rho - th), RealVal(0))
    Yb = If(need >= 0, need, -need) + 1
    obs_fires = Ao > th * Bo
    yj = If(obs_fires, RealVal(0), Yb / m)
    return [rho * yj] * m, [yj] * m


def run(mmax=4, mmax_q=3, mmax_q_hard=1):
    rows = [("I", True), ("I", False), ("D", True), ("D", False), ("D1", True), ("D1", False)]
    for model, Ufin in rows:
        tag = f"{model}-{'Ufin' if Ufin else 'Uinf'}"
        for kind in ("SUFF", "NECw", "NECq"):
            # quantified nonlinear real arithmetic with ≥ 2 explicit missing slots in Model D_ρ with finite U times out
            # (120 s; observed during development); those rows use m ≤ 1 here and the summary check P6RU-* below
            top = mmax if kind != "NECq" else (mmax_q_hard if (model != "I" and Ufin) else mmax_q)
            inst = []
            for m in range(0, top + 1):
                Ao, Bo, th, U, rho, x, y, obs = setup(m, Ufin, model)
                obs = obs + [Bo > 0]
                if model == "D1":
                    obs.append(th < 1)  # the D_1, θ ≥ 1 row is checked separately
                C = cond(model, Ufin, Ao, Bo, th, U, rho, m)
                if kind == "SUFF":
                    prem = obs + [C, world_ok(x, y, U, rho, Ufin, model)]
                    q = prem + [active(Ao, Bo, th, x, y)]
                elif kind == "NECw":
                    wx, wy = witness(model, Ufin, Ao, Bo, th, U, rho, m)
                    prem = obs + [Not(C)]
                    q = prem + [Not(active(Ao, Bo, th, wx, wy))]
                else:
                    prem = obs + [Not(C)]
                    body = Implies(world_ok(x, y, U, rho, Ufin, model), Not(active(Ao, Bo, th, x, y)))
                    q = prem + [ForAll(x + y, body) if m > 0 else body]
                inst.append((f"m={m}", q, prem))
            what = {"SUFF": "table condition ⇒ certainly resolved",
                    "NECw": "condition fails ⇒ the proof's sup-approaching world fires",
                    "NECq": "certainly resolved ⇒ table condition (∀ missing values)"}[kind]
            family(f"P6R-{tag}-{kind}", LEMMA, f"A/B > θ, Model {model}, U {'finite' if Ufin else '= ∞'}, B_o > 0: {what}",
                   inst, "unsat", f"m=0..{top}; A_o, B_o, θ, U, ρ symbolic",
                   "QF_NRA" if kind != "NECq" else "NRA with ∀ (nonlinear quantified)", timeout_s=120)

    # ---- any number of missing slots: summary (X, Y) encoding ----
    # Trusted fact (not machine-checked): the set of sums (X, Y) of m points of a convex per-slot region P is m·P
    # (Model I: P = [0,U]²; D_ρ: P = {0 ≤ y ≤ U, 0 ≤ x ≤ ρy}); with U = ∞ and m ≥ 1 it is the cone itself.
    # m is a real ≥ 0 (a relaxation of the integer m, sound for these unsat checks).
    Ao, Bo, th, U, rho, mr, X, Y = (Real(s) for s in ("A_o", "B_o", "theta", "U", "rho", "m", "X", "Y"))
    for model, Ufin in rows:
        obs = [Ao >= 0, Bo > 0, th >= 0]
        if model == "D":
            obs.append(rho >= 0)
        if model == "D1":
            obs += [rho == 1, Ao <= Bo, th < 1]
        if Ufin:
            obs += [U > 0, mr >= 0]
            if model == "I":
                C, region = Ao + mr * U <= th * Bo, And(Y >= 0, Y <= mr * U, X >= 0, X <= mr * U)
            else:
                C = And(Ao <= th * Bo, mr * U * (rho - th) <= th * Bo - Ao)
                region = And(Y >= 0, Y <= mr * U, X >= 0, X <= rho * Y)
            scope = "any m (real m ≥ 0), finite U"
        else:  # m ≥ 1 missing slots, U = ∞
            if model == "I":
                C, region = z3.BoolVal(False), And(Y >= 0, X >= 0)
            else:
                C, region = And(Ao <= th * Bo, rho <= th), And(Y >= 0, X >= 0, X <= rho * Y)
            scope = "any m ≥ 1, U = ∞"
        act = active(Ao, Bo, th, [X], [Y])
        tag = f"{model}-{'Ufin' if Ufin else 'Uinf'}"
        prem = obs + [C, region]
        if Ufin or model == "D":  # for I and D_1 with U = ∞ and m ≥ 1 the condition is unsatisfiable ('never certain')
            check(f"P6RU-{tag}-SUFF", LEMMA, f"Model {model}, {scope}: table condition ⇒ certainly resolved",
                  prem + [act], "unsat", scope, "summary (X, Y), QF_NRA", premises=prem, timeout_s=120)
        prem = obs + [Not(C)]
        check(f"P6RU-{tag}-NECq", LEMMA, f"Model {model}, {scope}: certainly resolved ⇒ table condition (∀ X, Y)",
              prem + [ForAll([X, Y], Implies(region, Not(act)))], "unsat", scope, "summary (X, Y), NRA with ∀",
              premises=prem, timeout_s=120)

    # D_1, θ ≥ 1: always certain (with domination of the observed objects too)
    inst = []
    for m in range(0, mmax + 1):
        for Ufin in (True, False):
            Ao, Bo, th, U, rho, x, y, obs = setup(m, Ufin, "D1")
            prem = obs + [Bo > 0, th >= 1, world_ok(x, y, U, rho, Ufin, "D1")]
            inst.append((f"m={m},{'Ufin' if Ufin else 'Uinf'}", prem + [active(Ao, Bo, th, x, y)], prem))
    family("P6R-D1-theta>=1-always", LEMMA, "D_1 with θ ≥ 1: the condition can never hold (always certain)", inst,
           "unsat", f"m=0..{mmax}, U finite and ∞", "QF_NRA", timeout_s=120)
    # ...which needs domination on the observed objects too ("on every object"); with D_rho on missing slots only:
    Ao, Bo, th, U, rho, x, y, obs = setup(1, False, "D")
    check("P6R-D1-theta>=1-needs-observed-domination", LEMMA + " (premise dropped)",
          "D_1 row 'θ ≥ 1: always' without domination of the OBSERVED objects fails (observed R_o > θ)",
          obs + [rho == 1, Bo > 0, th >= 1, world_ok(x, y, U, rho, False, "D"), active(Ao, Bo, th, x, y)],
          "sat", "m=1", "QF_NRA", note="matches the definition 'errors ≤ requests on every object'")

    # B_o = 0 cases (observed condition inactive, so A_o = 0: 0/0 is NaN)
    for model in ("I", "D"):
        inst_s, inst_n = [], []
        for m in range(1, mmax + 1):
            for Ufin in (True, False):
                Ao, Bo, th, U, rho, x, y, obs = setup(m, Ufin, model)
                obs = obs + [Bo == 0, Ao == 0]
                lab = f"m={m},{'Ufin' if Ufin else 'Uinf'}"
                if model == "I":
                    wx = [U if Ufin else RealVal(1)] + [RealVal(0)] * (m - 1)
                    wy = [RealVal(0)] * m
                    inst_n.append((lab, obs + [Not(active(Ao, Bo, th, wx, wy))], obs))
                else:
                    prem = obs + [rho <= th, world_ok(x, y, U, rho, Ufin, model)]
                    inst_s.append((lab, prem + [active(Ao, Bo, th, x, y)], prem))
                    yy = U if Ufin else RealVal(1)
                    inst_n.append((lab, obs + [rho > th, Not(active(Ao, Bo, th, [rho * yy] * m, [yy] * m))],
                                   obs + [rho > th]))
        if model == "I":
            family("P6R-Bo0-I-never", LEMMA, "B_o = 0, m > 0, Model I: never certain (a world with Y = 0 < X is +Inf)",
                   inst_n, "unsat", f"m=1..{mmax}", "QF_NRA")
        else:
            family("P6R-Bo0-D-SUFF", LEMMA, "B_o = 0, m > 0, Model D_ρ: ρ ≤ θ ⇒ certain", inst_s, "unsat",
                   f"m=1..{mmax}", "QF_NRA")
            family("P6R-Bo0-D-NECw", LEMMA, "B_o = 0, m > 0, Model D_ρ: ρ > θ ⇒ a world at (ρy, y) fires", inst_n,
                   "unsat", f"m=1..{mmax}", "QF_NRA")

    # Lemma R (mediant identity)
    Ao, Bo, X, Y = Real("A_o"), Real("B_o"), Real("X"), Real("Y")
    w = Bo / (Bo + Y)
    prem = [Ao >= 0, Bo > 0, X >= 0, Y > 0]
    check("P6R-LemmaR-mediant", LEMMA + " (Lemma R)", "R* = w·R_o + (1 − w)·X/Y with w = B_o/(B_o + Y) ∈ (0, 1)",
          prem + [Or((Ao + X) / (Bo + Y) != w * (Ao / Bo) + (1 - w) * (X / Y), w <= 0, w >= 1)], "unsat",
          "symbolic", "QF_NRA", premises=prem)

    # dropping the R_o ≤ θ conjunct of the D_rho row ("a slot at (0, 0) is always possible")
    Ao, Bo, th, U, rho, x, y, obs = setup(1, True, "D")
    check("P6R-drop-Ro-conjunct", LEMMA + " (conjunct dropped)",
          "D_ρ, finite U: mU(ρ − θ) ≤ θB_o − A_o alone is NOT sufficient",
          obs + [Bo > 0, 1 * U * (rho - th) <= th * Bo - Ao, world_ok(x, y, U, rho, True, "D"),
                 active(Ao, Bo, th, x, y)], "sat", "m=1", "QF_NRA")

    # Corollary R1: D_1, U = ∞, θ < 1, R_o ≤ θ: the missing slot at (y, y) with y > (θB_o − A_o)/(1 − θ) fires
    Ao, Bo, th, yv = Real("A_o"), Real("B_o"), Real("theta"), Real("y")
    prem = [Ao >= 0, Bo > 0, Ao <= Bo, th >= 0, th < 1, Ao <= th * Bo, yv > (th * Bo - Ao) / (1 - th)]
    check("P6R-CorR1", "Corollary R1 (paper Cor. 3)",
          "D_1, U = ∞, θ < 1, R_o ≤ θ: the world with the missing slot at (y, y), y > (θB_o − A_o)/(1 − θ), has R* > θ",
          prem + [Not((Ao + yv) > th * (Bo + yv))], "unsat", "one missing slot (others may be (0,0))", "QF_NRA",
          premises=prem)

    # worked example (PROOFS.md §P6-ratio item 3; paper §5): θ = 0.05, B_o = 1000, A_o = 10, D_1
    def example(m, Uval, model):
        Ao_, Bo_, th_ = RealVal(10), RealVal(1000), RealVal("0.05")
        x = [Real(f"x{j}") for j in range(m)]
        y = [Real(f"y{j}") for j in range(m)]
        return [world_ok(x, y, RealVal(Uval), RealVal(1), True, model), active(Ao_, Bo_, th_, x, y)]

    check("P6R-example-D1-U100-m1", LEMMA + " (worked example)", "θ=0.05, B_o=1000, A_o=10, D_1, U=100: one missing object already NOT certain",
          example(1, 100, "D1"), "sat", "concrete", "QF_NRA")
    check("P6R-example-D1-U10-m4", LEMMA + " (worked example)", "… U=10: four missing objects are tolerated (certain)",
          example(4, 10, "D1"), "unsat", "concrete", "QF_NRA")
    check("P6R-example-D1-U10-m5", LEMMA + " (worked example)", "… U=10: five missing objects are NOT certain",
          example(5, 10, "D1"), "sat", "concrete", "QF_NRA")
    check("P6R-example-I-U10-m4", LEMMA + " (worked example)", "Model I, U=10: bound (θB_o − A_o)/U = 4 missing objects tolerated",
          example(4, 10, "I"), "unsat", "concrete", "QF_NRA")
    check("P6R-example-I-U10-m5", LEMMA + " (worked example)", "Model I, U=10: five NOT tolerated",
          example(5, 10, "I"), "sat", "concrete", "QF_NRA")

    # inverse SLO form success/total < θ (item 5): with U = ∞ and m ≥ 1, some world has R* < θ (needs m = 0)
    Ao, Bo, th, yv = Real("A_o"), Real("B_o"), Real("theta"), Real("y")
    prem = [Ao >= 0, Bo > 0, Ao <= Bo, th > 0, Ao >= th * Bo]
    check("P6R-inverseSLO-Uinf", LEMMA + " (inverse SLO form)",
          "success/total < θ, D_1, U = ∞, one missing slot: the world (0, y) with y = A_o/θ − B_o + 1 makes it fire",
          prem + [Not(Ao < th * (Bo + (Ao / th - Bo + 1)))], "unsat", "one missing slot", "QF_NRA", premises=prem)


if __name__ == "__main__":
    run()
