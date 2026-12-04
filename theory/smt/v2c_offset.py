r"""(c) The v2c offset-check lemma (rq5_remedies/guard_contract/v2c/GUARD_V2C.md §3), machine-checked with Z3.

Encoded definitions (quoted from GUARD_V2C.md §3.1 and §3.3):
- "For a bucket series σ, sₓ(σ) = ((τ₁, x₁), …, (τₙ, xₙ)) are its float samples in the left-open window (t − W, t]
  in world x; Δ = xₙ − x₁."
- Engine facts (Prometheus 3.15.0 extrapolatedRate, float path, no start timestamps, no anchored/smoothed):
  F1: result = xₙ − x₁ + Σ{xᵢ : xᵢ₊₁ < xᵢ} (counter-reset correction).
  F2: dS = τ₁ − (t − W), dE = t − τₙ, S = τₙ − τ₁, a = S/(n − 1), thr = 1.1·a (seconds); n = 1 → no output.
  F3: if dS ≥ thr then dS := a/2; if result > 0 and x₁ ≥ 0, dZ := S·x₁/result and dS := min(dS, dZ) (zero-point clamp).
  F4: if dE ≥ thr then dE := a/2.
  F5: rate = result · (S + dS + dE)/S / W.
- "X(σ, t): Δ = 0, or x₁·(n − 1) ≥ 1.1·Δ."  In the rules: absent((min_over_time(SEL[2m]) * (count_over_time(SEL[2m]) - 1))
  < (1.1000001 * (max_over_time(SEL[2m]) - min_over_time(SEL[2m])))), "with min/max standing for the first/last sample
  (T4 already forbids a decrease in the window)".
- Lemma 1′: "Let n ≥ 2, 0 ≤ x₁ ≤ … ≤ xₙ and X(σ, t). Then for every constant c ≥ 0 the samples (τᵢ, xᵢ + c) have the
  same `rate` and `increase` at t as (τᵢ, xᵢ) (real arithmetic)."
- Lemma 1″: "If Δ > 0 and the clamp binds on sₓ(σ) (dZ(0) < dS), then rate(x + c) > rate(x) for every c > 0, and X(σ, t)
  fails."  "The converse fails: X can fail while the clamp does not bind."
- Lemma 2′: "Assume H-sched, H-ts and H-reset_W: an exporter restart between two in-window attempts of o is visible as a
  decrease at the next exposed sample. If T1, T2 and T4 hold for o and σ at t, there is c_σ ≥ 0 with xᵢ^D = xᵢ^D* − c_σ
  for every in-window attempt τᵢ.  ... with ρ the last restart of o before τₙ, D(τ) = D*(τ) − D*(ρ) for τ ≥ ρ, since a
  restart loses every earlier count and keeps every later one (𝓛 never adds counts: H-loss↓)."
- Theorem 1′ (single-series core used in its proof): under the premises, every rate input of v is the same in D and D*.
- §3.4 residual classes: hidden in-window reset (H-reset_W violated, "HR"); start timestamps / native histograms
  (H-noST, not encoded); float rounding (H-fp); H-depart⁺ ("an object that leaves Exp inside the window ... had no exporter
  restart inside the window"; obligation D checks T1, T2 but no `resets`).

Encoding: timestamps τ₁ < … < τₙ in (t − W, t] (W > 0 symbolic; the same in D and D*: H-sched, H-ts), real-valued samples;
F1–F5 written with auxiliary products (QF_NRA, nlsat).  1.1 is the exact rational 11/10 (the engine's float64 1.1 is
1.1 + 8.9e-17; see H-fp).
"""
import math
import time

from common import check, family, record, z3, zand, zor, zsum
from z3 import And, Bool, If, Implies, Not, Or, Real, RealVal

LEMMA = "v2c offset lemma"
K11 = RealVal("11/10")
KRULE = RealVal("1.1000001")


def timeline(n):
    t, W = Real("t"), Real("W")
    ts = [Real(f"tau{i}") for i in range(n)]
    cons = [W > 0, ts[0] > t - W, ts[-1] <= t] + [ts[i] < ts[i + 1] for i in range(n - 1)]
    return t, W, ts, cons


def rate(ts, xs, t, W, tag, k=None, a_var=None):
    """F1–F5.  For the abstract any-n encoding pass k (= n − 1, a real ≥ 1) and a_var (a·k = S)."""
    n = len(xs)
    cons = []
    corr = zsum(If(xs[i + 1] < xs[i], xs[i], 0) for i in range(n - 1))
    result = xs[-1] - xs[0] + corr
    dS0 = ts[0] - (t - W)
    dE0 = t - ts[-1]
    S = ts[-1] - ts[0]
    if k is None:
        a = S / (n - 1)
    else:
        a = a_var
        cons.append(a * k == S)
    thr = K11 * a
    dS1 = If(dS0 >= thr, a / 2, dS0)
    dZ = Real(f"{tag}_dZ")
    cons.append(Implies(result > 0, dZ * result == S * xs[0]))
    binds = And(result > 0, xs[0] >= 0, dZ < dS1)
    dS = If(binds, dZ, dS1)
    dE = If(dE0 >= thr, a / 2, dE0)
    F = result * (S + dS + dE)
    r, inc = Real(f"{tag}_rate"), Real(f"{tag}_increase")
    cons += [r * S * W == F, inc * S == F]
    return dict(rate=r, inc=inc, result=result, binds=binds, dS1=dS1, dZ=dZ, S=S, cons=cons)


def x_lemma(x, n_minus_1):
    D = x[-1] - x[0]
    return Or(D == 0, x[0] * n_minus_1 >= K11 * D)


def x_rule(x, cons, tag="w"):
    """The rule's X: NOT(min·(count − 1) < 1.1000001·(max − min)) over the window."""
    n = len(x)
    mn, mx = Real(f"{tag}_min"), Real(f"{tag}_max")
    cons += [zand(mn <= xi for xi in x), zor(mn == xi for xi in x),
             zand(mx >= xi for xi in x), zor(mx == xi for xi in x)]
    return Not(mn * (n - 1) < KRULE * (mx - mn))


def mono(x):
    return [x[0] >= 0] + [x[i] <= x[i + 1] for i in range(len(x) - 1)]


def lemma1p(n):
    t, W, ts, tc = timeline(n)
    x = [Real(f"x{i}") for i in range(n)]
    c = Real("c")
    R0 = rate(ts, x, t, W, "obs")
    Rc = rate(ts, [xi + c for xi in x], t, W, "shift")
    prem = tc + mono(x) + [x_lemma(x, n - 1), c >= 0] + R0["cons"] + Rc["cons"]
    return prem, [Or(R0["rate"] != Rc["rate"], R0["inc"] != Rc["inc"])]


def counter_world(n, hreset=True, t4=True, loss_down=True, strict=False):
    """D* in-window values d (monotone), last pre-window restart at D*-value c0, in-window restarts r_i at D*-value p_i;
    observed x_i = d_i − (D* value at the last restart before τ_i).  strict: a restart strictly inside the gap."""
    t, W, ts, tc = timeline(n)
    d = [Real(f"dstar{i}") for i in range(n)]
    c0 = Real("c0")
    r = [Bool(f"restart_after_{i}") for i in range(n - 1)]
    p = [Real(f"restart_val{i}") for i in range(n - 1)]
    cons = tc + mono(d)
    cons += [c0 <= d[0]] + ([c0 >= 0] if loss_down else [])
    cons += [And(d[i] <= p[i], p[i] <= d[i + 1]) for i in range(n - 1)]
    if strict:
        cons += [Implies(r[i], And(d[i] < p[i], p[i] < d[i + 1])) for i in range(n - 1)]
    off = [c0]
    for i in range(n - 1):
        off.append(If(r[i], p[i], off[i]))
    x = [d[i] - off[i] for i in range(n)]
    if hreset:
        cons += [Implies(r[i], x[i + 1] < x[i]) for i in range(n - 1)]
    if t4:
        cons += [x[i + 1] >= x[i] for i in range(n - 1)]
    return t, W, ts, d, x, off, c0, cons


def run(nmax=8):
    # ---- Lemma 1′ (fixed n = 2..nmax) ----
    inst = []
    for n in range(2, nmax + 1):
        prem, neg = lemma1p(n)
        inst.append((f"n={n}", prem + neg, prem))
    family("V2C-L1p", LEMMA + " (Lemma 1′)",
           "monotone window, X, c ≥ 0 ⇒ rate(x + c) = rate(x) and increase(x + c) = increase(x)",
           inst, "unsat", f"n = 2..{nmax}; τ, t, W, x, c symbolic reals", "QF_NRA (F1–F5)", timeout_s=120)
    # ---- Lemma 1′ for ANY n ≥ 2 (k = n − 1 relaxed to a real ≥ 1; first/last samples only) ----
    t, W = Real("t"), Real("W")
    t1, tn, x1, xn, c, k, a = Real("tau1"), Real("taun"), Real("x1"), Real("xn"), Real("c"), Real("k"), Real("a")
    base = [W > 0, t1 > t - W, tn <= t, t1 < tn, k >= 1, x1 >= 0, x1 <= xn, c >= 0,
            Or(xn - x1 == 0, x1 * k >= K11 * (xn - x1))]
    R0 = rate([t1, tn], [x1, xn], t, W, "obs", k=k, a_var=a)
    Rc = rate([t1, tn], [x1 + c, xn + c], t, W, "shift", k=k, a_var=a)
    prem = base + R0["cons"] + Rc["cons"]
    check("V2C-L1p-anyN", LEMMA + " (Lemma 1′)", "the same, for every n ≥ 2 (n − 1 relaxed to a real k ≥ 1)",
          prem + [Or(R0["rate"] != Rc["rate"], R0["inc"] != Rc["inc"])], "unsat", "unbounded n (real relaxation)",
          "QF_NRA; rate depends on n only through a = S/(n−1) and on the samples only through x₁, xₙ under monotonicity",
          timeout_s=120, premises=prem)

    # ---- Lemma 1″ ----
    inst_a, inst_b, inst_c = [], [], []
    for n in range(2, nmax + 1):
        t, W, ts, tc = timeline(n)
        x = [Real(f"x{i}") for i in range(n)]
        c = Real("c")
        R0 = rate(ts, x, t, W, "obs")
        Rc = rate(ts, [xi + c for xi in x], t, W, "shift")
        D = x[-1] - x[0]
        prem = tc + mono(x) + R0["cons"] + Rc["cons"] + [D > 0, R0["binds"], c > 0]
        inst_a.append((f"n={n}", prem + [Rc["rate"] <= R0["rate"]], prem))
        prem_b = tc + mono(x) + R0["cons"] + [R0["binds"]]
        inst_b.append((f"n={n}", prem_b + [x_lemma(x, n - 1)], prem_b))
        inst_c.append((f"n={n}", tc + mono(x) + R0["cons"] + [D > 0, Not(x_lemma(x, n - 1)), Not(R0["binds"])]))
    family("V2C-L1pp-strict", LEMMA + " (Lemma 1″)", "Δ > 0, clamp binds, c > 0 ⇒ rate(x + c) > rate(x)", inst_a,
           "unsat", f"n = 2..{nmax}", "QF_NRA", timeout_s=120)
    family("V2C-L1pp-Xfails", LEMMA + " (Lemma 1″)", "clamp binds ⇒ X fails", inst_b, "unsat", f"n = 2..{nmax}",
           "QF_NRA", timeout_s=120)
    family("V2C-L1pp-converse-fails", LEMMA + " (Lemma 1″ remark)",
           "the converse fails: X fails while the clamp does not bind (v2c is conservative there)", inst_c, "sat",
           f"witness n = 2..{nmax}", "QF_NRA", mode="any", timeout_s=120)

    # ---- rule-level X (min/max/count, 1.1000001) implies the lemma's X on monotone windows ----
    inst = []
    for n in range(2, nmax + 1):
        x = [Real(f"x{i}") for i in range(n)]
        cons = mono(x)
        rx = x_rule(x, cons)
        inst.append((f"n={n}", cons + [rx, Not(x_lemma(x, n - 1))], cons + [rx]))
    family("V2C-ruleX-implies-X", LEMMA, "on a monotone window the rules' X (min/max/count, 1.1000001) implies X",
           inst, "unsat", f"n = 2..{nmax}", "QF_LRA")

    # ---- Lemma 2′ and the single-series core of Theorem 1′ (counter model with restarts) ----
    inst_l2, inst_t = [], []
    for n in range(2, nmax + 1):
        t, W, ts, d, x, off, c0, cons = counter_world(n)
        inst_l2.append((f"n={n}", cons + [Not(zand(o == c0 for o in off))], cons))
        Rx = rate(ts, x, t, W, "obs")
        Rd = rate(ts, d, t, W, "dstar")
        cc = list(cons)
        rx = x_rule(x, cc)
        prem = cc + [rx] + Rx["cons"] + Rd["cons"]
        inst_t.append((f"n={n}", prem + [Or(Rx["rate"] != Rd["rate"], Rx["inc"] != Rd["inc"])], prem))
    family("V2C-L2p", LEMMA + " (Lemma 2′)",
           "H-reset_W, T4, H-loss↓ ⇒ the observed window is D*'s shifted down by one constant c_σ ≥ 0", inst_l2,
           "unsat", f"n = 2..{nmax}; any restarts before/inside the window", "QF_LRA (restart model)")
    family("V2C-T1p-core", LEMMA + " (Theorem 1′ core)",
           "H-reset_W, T4, H-loss↓, rules' X on the observed window ⇒ rate and increase equal D*'s", inst_t, "unsat",
           f"n = 2..{nmax}", "QF_NRA (restart model + F1–F5)", timeout_s=120)
    # inductive step of Lemma 2′ (gives every n): an unchanged offset stays unchanged across a gap without restart
    xi, xj, di, dj, offi, p = Real("x_i"), Real("x_next"), Real("d_i"), Real("d_next"), Real("off_i"), Real("p")
    r = Bool("restart")
    offj = If(r, p, offi)
    prem = [di <= p, p <= dj, xi == di - offi, xj == dj - offj, Implies(r, xj < xi), xj >= xi]
    check("V2C-L2p-step", LEMMA + " (Lemma 2′, induction step)",
          "for any gap: T4 ∧ H-reset_W ⇒ no restart, so the offset is unchanged (induction over n)",
          prem + [offj != offi], "unsat", "one gap (induction step, all n)", "QF_LRA", premises=prem)

    # ---- premise removal: counterexamples (observed rate below D*'s = a possible false resolution) ----
    def ce(cid, what, n_range, extra=None, **kw):
        inst = []
        for n in n_range:
            t, W, ts, d, x, off, c0, cons = counter_world(n, **{k: v for k, v in kw.items() if k != "use_x"})
            Rx = rate(ts, x, t, W, "obs")
            Rd = rate(ts, d, t, W, "dstar")
            cc = list(cons) + Rx["cons"] + Rd["cons"]
            if kw.get("use_x", True):
                cc.append(x_rule(x, cc))
            if extra:
                cc += extra(x, d)
            goal = Rx["rate"] < Rd["rate"] if kw.get("loss_down", True) else Rx["rate"] != Rd["rate"]
            inst.append((f"n={n}", cc + [goal]))
        family(cid, LEMMA + " (premise dropped)", what, inst, "sat", f"witness n = {n_range[0]}..{n_range[-1]}",
               "QF_NRA (restart model + F1–F5)", mode="any", timeout_s=120)

    ce("V2C-drop-HresetW", "hidden in-window restart (next sample not lower; X and T4 hold): observed rate < D* rate (HR)",
       list(range(3, 7)), hreset=False)
    ce("V2C-drop-HresetW-burst", "HR as documented: restart strictly inside a gap, masked by a burst (observed Δ > 0, first value > 0)",
       list(range(3, 7)), hreset=False, strict=True, extra=lambda x, d: [x[0] > 0, x[-1] > x[0]])
    ce("V2C-drop-X", "no X (old pre-window reset, idle counter, then burst): observed rate < D* rate (N1)",
       list(range(3, 7)), use_x=False)
    ce("V2C-drop-lossdown", "loss may ADD counts (c_σ < 0): X on the observed window no longer protects the rate",
       list(range(3, 7)), loss_down=False)
    ce("V2C-drop-T4-departed", "departed object (obligation D: no `resets` check) with a visible in-window restart whose next sample is only slightly lower: rules' X holds, rate differs (H-depart⁺)",
       list(range(3, 7)), t4=False)

    # ---- H-fp: in float64 the shifted subtraction is not exact (Z3 floating-point theory) ----
    fp = z3.Float64()
    rm = z3.RNE()
    X1, XN, C = z3.FP("x1", fp), z3.FP("xn", fp), z3.FP("c", fp)
    hi, one = z3.FPVal(1e9, fp), z3.FPVal(1.0, fp)
    dd = z3.fpSub(rm, XN, X1)
    ds = z3.fpSub(rm, z3.fpAdd(rm, XN, C), z3.fpAdd(rm, X1, C))
    cons = [z3.fpLEQ(one, X1), z3.fpLEQ(X1, XN), z3.fpLEQ(XN, hi), z3.fpLEQ(one, C), z3.fpLEQ(C, hi),
            z3.fpGEQ(dd, one),  # a counter increase of at least 1 in the window
            # X in the same float arithmetic with n = 24 samples: x1 * 23 >= 1.1 * (xn - x1)
            z3.fpGEQ(z3.fpMul(rm, X1, z3.FPVal(23.0, fp)), z3.fpMul(rm, z3.FPVal(1.1, fp), dd)),
            Not(z3.fpEQ(dd, ds))]
    s = z3.Solver()
    s.set("timeout", 300000)
    s.add(cons)
    t0 = time.perf_counter()
    res = s.check()
    dt = time.perf_counter() - t0
    r_, why, model, note = str(res), (s.reason_unknown() if res == z3.unknown else None), None, ""
    if res == z3.sat:
        mdl = s.model()
        v1 = float(mdl.eval(z3.fpToReal(X1)).as_fraction())
        vn = float(mdl.eval(z3.fpToReal(XN)).as_fraction())
        vc = float(mdl.eval(z3.fpToReal(C)).as_fraction())
        ts_ = [485.0 + 5 * i for i in range(24)]  # 24 samples at 5 s in (480, 600]; t = 600, W = 120
        xs = [v1] * 23 + [vn]
        r0, r1 = py_rate(ts_, xs, 600.0, 120.0), py_rate(ts_, [x + vc for x in xs], 600.0, 120.0)
        model = f"x1 = {v1!r}; xn = {vn!r}; c = {vc!r}"
        note = (f"x1 = {v1!r}, xn = {vn!r}, c = {vc!r}; xn − x1 = {vn - v1!r}, (xn + c) − (x1 + c) = "
                f"{(vn + vc) - (v1 + vc)!r}. float64 rate (Python IEEE-754 transcription of F1–F5, 24 samples at 5 s, "
                f"x1 repeated then xn): rate(x) = {r0!r}, rate(x + c) = {r1!r}, relative difference "
                f"{abs(r1 - r0) / abs(r0):.3e}")
    record("V2C-Hfp-float64", LEMMA + " (H-fp)",
           "real-arithmetic Lemma 1′ does not carry over exactly to float64: (xₙ ⊕ c) ⊖ (x₁ ⊕ c) ≠ xₙ ⊖ x₁ with X holding",
           "sat", r_, dt, "x, c ∈ [1, 1e9] float64", "QF_FP (Z3 IEEE-754 binary64, RNE)", note=note, model=model, why=why)


def py_rate(ts, xs, t, W):
    """IEEE-754 double transcription of F1–F5 (same order of operations as v2c/model.py)."""
    n = len(xs)
    result = xs[-1] - xs[0] + sum(xs[i] for i in range(n - 1) if xs[i + 1] < xs[i])
    dS, dE, S = ts[0] - (t - W), t - ts[-1], ts[-1] - ts[0]
    a = S / (n - 1)
    thr = a * 1.1
    if dS >= thr:
        dS = a / 2
    if result > 0 and xs[0] >= 0:
        dZ = S * (xs[0] / result)
        if dZ < dS:
            dS = dZ
    if dE >= thr:
        dE = a / 2
    return result * ((S + dS + dE) / S) / W if not math.isnan(result) else float("nan")


if __name__ == "__main__":
    run()
