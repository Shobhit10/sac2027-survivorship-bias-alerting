r"""(d) Indistinguishability: Lemma 2 (T3) and Lemma 3 ("Limits of observation-based guards", the A1/B7 fix of
paper_sac2027/DEFECT_FIXES_A.md, paper/sections/05_theory.tex lem:guardlimit), machine-checked with Z3.

Encoded definitions (quoted from paper/sections/05_theory.tex):
- T3 setting: "Consider runs with a hidden fault state z_t ∈ {fault, ok}. A monitor M maps the causally delivered
  observation prefix o_{≤t} ... to {firing, resolved, unknown}. M is safe if z_t = fault implies M(o_{≤t}) ≠ resolved.
  M is live if, whenever z_t = ok for all t ≥ τ′, M eventually outputs resolved and keeps it."
- Lemma 2 (lem:t3): "If there are runs ρ_f, in which the fault persists after τ, and ρ_r, which recovers at τ′, with
  o_{≤t}(ρ_f) = o_{≤t}(ρ_r) for all t, then no monitor is both safe and live."
- Corollary (i): "If for every d some recovered run is indistinguishable from ρ_f until τ′+d, every safe monitor has
  resolution latency above d in some run."  (ii): "If an evidence stream exists that is available while the service is
  healthy, fresh, sound (no healthy reading under a fault) and complete over the expected entities, then resolving after
  M consecutive fresh healthy readings is safe and live."
- Lemma 3 (lem:guardlimit): "For a guard G and a firing key a, let G output release, hold or Unknown at each evaluation
  t as a function of the stored samples up to t, the oracle state up to t, the configuration and t. G is safe in a run
  if it never releases a while a contributor of a is faulty and the condition holds on the complete inputs, and live in
  a run if it eventually releases a, and keeps it released, when from some time on the condition holds on no complete
  input.  Let W_f be a run in which the samples of a faulty contributor of a are lost from τ on while the fault persists
  and the condition holds on the complete inputs, and let W_h be a run in which the same contributor is healthy, or has
  legitimately left, from τ on and the condition holds on no complete input. If W_f and W_h produce the same stored
  samples and the same oracle state at every t, no guard is both safe in W_f and live in W_h. A guard that always
  answers Unknown after τ is safe in W_f and never releases in W_h."
- "Three premise failures produce such pairs. (i) A silently shrinking oracle (H1, H-stable) ... (ii) A slot first used
  during the loss (H-seen) ... (iii) An in-window exporter restart whose next sample is not lower (H-reset_W)."

The monitor/guard is an UNINTERPRETED function of the shared observation, so every deterministic monitor is covered.
"""
from common import check, family, z3, zand, zor
from z3 import (And, BoolSort, DeclareSort, EnumSort, ForAll, Function, If, Implies, Int, IntSort, Not, Or, Real,
                RealVal)

LEMMA2 = "Lemma 2 (T3 indistinguishability)"
LEMMA3 = "Lemma 3 (limits of observation-based guards)"

Out, (FIRING, RESOLVED, UNKNOWN) = EnumSort("Out", ["firing", "resolved", "unknown"])
GOut, (RELEASE, HOLD, GUNKNOWN) = EnumSort("GOut", ["release", "hold", "g_unknown"])


def t3_unbounded():
    Prefix = DeclareSort("Prefix")
    M = Function("M", Prefix, Out)
    pf, pr = Function("pref_f", IntSort(), Prefix), Function("pref_r", IntSort(), Prefix)
    zf, zr = Function("fault_f", IntSort(), BoolSort()), Function("fault_r", IntSort(), BoolSort())
    tau, taup, t0, t = Int("tau"), Int("tau_prime"), Int("t0"), Int("t")
    hyp = [tau >= 0, taup >= 0,
           ForAll([t], Implies(t >= 0, pf(t) == pr(t))),
           ForAll([t], Implies(t >= tau, zf(t))),
           ForAll([t], Implies(t >= taup, Not(zr(t))))]
    safe = [ForAll([t], Implies(And(t >= 0, zf(t)), M(pf(t)) != RESOLVED)),
            ForAll([t], Implies(And(t >= 0, zr(t)), M(pr(t)) != RESOLVED))]
    live = [t0 >= 0, ForAll([t], Implies(t >= t0, M(pr(t)) == RESOLVED))]
    check("T3-L2-unbounded", LEMMA2, "indistinguishable ρ_f, ρ_r ⇒ no monitor (any function of the prefix) is safe and live",
          hyp + safe + live, "unsat", "unbounded integer time; M uninterpreted", "UF + LIA with ∀ (MBQI/E-matching)",
          timeout_s=120, premises=hyp + safe)
    check("T3-L2-nonvacuous-live", LEMMA2, "sanity: the hypotheses admit a live monitor (it is then unsafe)",
          hyp + live, "sat", "unbounded integer time", "UF + LIA with ∀", timeout_s=120)
    # Corollary (i): latency, for a symbolic d
    d, t1 = Int("d"), Int("t1")
    common_d = [tau >= 0, d >= 0,
                ForAll([t], Implies(And(t >= 0, t <= taup + d), pf(t) == pr(t))),
                ForAll([t], Implies(t >= tau, zf(t))),
                ForAll([t], Implies(t >= taup, Not(zr(t))))]
    hyp_d = common_d + [tau <= taup]
    neg = [t1 >= taup, t1 <= taup + d, ForAll([t], Implies(t >= t1, M(pr(t)) == RESOLVED))]
    check("T3-Cor-i-latency", LEMMA2 + " Corollary (i)",
          "indistinguishable until τ′+d (any d ≥ 0, τ ≤ τ′) ⇒ a safe monitor's kept resolution in ρ_r starts after τ′+d",
          hyp_d + [safe[0]] + neg, "unsat", "symbolic d, unbounded time", "UF + LIA with ∀", timeout_s=120,
          premises=hyp_d + [safe[0]])
    # implicit premise: explicit runs (robust witness): τ′ = 1, d = 1, ρ_f's fault starts at τ = 4 > τ′ + d
    T, taup_v, d_v, tau_v = 6, 1, 1, 4
    Mq = Function("M", z3.SeqSort(IntSort()), Out)
    of = [Int(f"obs_f{i}") for i in range(T + 1)]
    orr = [Int(f"obs_r{i}") for i in range(T + 1)]
    cons = [Or(o == 0, o == 1) for o in of + orr] + [of[i] == orr[i] for i in range(taup_v + d_v + 1)]
    outf = [Mq(prefix_seq(of, i)) for i in range(T + 1)]
    outr = [Mq(prefix_seq(orr, i)) for i in range(T + 1)]
    cons += [outf[i] != RESOLVED for i in range(tau_v, T + 1)]  # safety in ρ_f (fault from τ)
    cons += [outr[i] == RESOLVED for i in range(taup_v + d_v, T + 1)]  # ρ_r resolved by τ′ + d and kept
    check("T3-Cor-i-needs-order", LEMMA2 + " Corollary (i) (implicit premise)",
          "without τ ≤ τ′ + d (ρ_f's fault onset inside the indistinguishable prefix) a safe monitor can resolve within d",
          cons, "sat", "explicit runs, T = 6, τ′ = 1, d = 1, τ = 4", "Seq + UF",
          note="implicit in the paper (ρ_f's fault persists after τ, latency counted from τ′); stated explicitly here")


def prefix_seq(obs, t):
    s = z3.Unit(obs[0])
    for i in range(1, t + 1):
        s = z3.Concat(s, z3.Unit(obs[i]))
    return s


def t3_bounded(T, equal_upto=None, monitor="free"):
    """Explicit runs on 0..T; prefixes are Z3 sequences; M is an uninterpreted function of the prefix sequence."""
    M = Function("M", z3.SeqSort(IntSort()), Out)
    of = [Int(f"obs_f{t}") for t in range(T + 1)]
    orr = [Int(f"obs_r{t}") for t in range(T + 1)]
    zf = [z3.Bool(f"fault_f{t}") for t in range(T + 1)]
    zr = [z3.Bool(f"fault_r{t}") for t in range(T + 1)]
    tau, taup = Int("tau"), Int("tau_prime")
    cons = [tau >= 0, tau <= T, taup >= 0, taup <= T]
    cons += [Or(o == 0, o == 1) for o in of + orr]
    for t in range(T + 1):
        cons += [Implies(tau <= t, zf[t]), Implies(taup <= t, Not(zr[t]))]
        if equal_upto is None or t < equal_upto:
            cons.append(of[t] == orr[t])
    if equal_upto is not None:
        cons += [of[equal_upto] != orr[equal_upto], tau <= equal_upto, taup <= equal_upto]
    outf = [M(prefix_seq(of, t)) for t in range(T + 1)]
    outr = [M(prefix_seq(orr, t)) for t in range(T + 1)]
    if monitor == "unknown":
        cons += [o == UNKNOWN for o in outf + outr]
    safe = [Implies(zf[t], outf[t] != RESOLVED) for t in range(T + 1)] + \
           [Implies(zr[t], outr[t] != RESOLVED) for t in range(T + 1)]
    # bounded liveness in ρ_r: resolved from some t0 on, kept until the horizon T (T ≥ τ makes it bite)
    live = zor(zand(outr[t] == RESOLVED for t in range(t0, T + 1)) for t0 in range(T + 1))
    return cons, safe, live


def t3_bounded_all(Tmax=8):
    inst = []
    for T in range(0, Tmax + 1):
        cons, safe, live = t3_bounded(T)
        inst.append((f"T={T}", cons + safe + [live], cons + safe))
    family("T3-L2-bounded", LEMMA2, "explicit runs, horizon T: equal observations ⇒ no monitor safe and (bounded-)live",
           inst, "unsat", f"T = 0..{Tmax}; τ, τ′ ≤ T symbolic; obs ∈ {{0,1}}", "Seq + UF (M over prefix sequences)")
    inst = []
    for T in range(2, Tmax + 1):
        for e in range(1, T + 1):
            cons, safe, live = t3_bounded(T, equal_upto=e)
            inst.append((f"T={T},differ_at={e}", cons + safe + [live]))
    family("T3-L2-drop-indist", LEMMA2 + " (premise dropped)",
           "one distinguishing observation at or after τ, τ′ ⇒ a safe and live monitor exists (model of M printed)",
           inst, "sat", f"T ≤ {Tmax}", "Seq + UF", mode="any")
    inst_s, inst_l = [], []
    for T in range(0, Tmax + 1):
        cons, safe, live = t3_bounded(T, monitor="unknown")
        inst_s.append((f"T={T}", cons + [Not(zand(safe))], cons))
        inst_l.append((f"T={T}", cons + [live], cons))
    family("T3-AlwaysUnknown-safe", LEMMA2, "the constant-Unknown monitor is safe", inst_s, "unsat", f"T = 0..{Tmax}",
           "Seq + UF")
    family("T3-AlwaysUnknown-notlive", LEMMA2, "the constant-Unknown monitor is never live", inst_l, "unsat",
           f"T = 0..{Tmax}", "Seq + UF")


def cor2():
    z, e = Function("fault", IntSort(), BoolSort()), Function("healthy_reading", IntSort(), BoolSort())
    res, wit = Function("resolved", IntSort(), BoolSort()), Function("wit", IntSort(), IntSort())
    Mw, taup, taupp, t, s, ts0 = Int("M"), Int("tau_prime"), Int("tau_avail"), Int("t"), Int("s"), Int("t_bad")
    policy = [Mw >= 1,
              ForAll([t], Implies(res(t), And(t >= Mw - 1,
                                              ForAll([s], Implies(And(s >= t - Mw + 1, s <= t), e(s)))))),
              ForAll([t], Implies(And(t >= Mw - 1, Not(res(t))),
                                  And(wit(t) >= t - Mw + 1, wit(t) <= t, Not(e(wit(t))))))]
    sound = [ForAll([t], Implies(z(t), Not(e(t))))]
    check("T3-Cor-ii-safe", LEMMA2 + " Corollary (ii)", "sound evidence ⇒ 'resolve after M consecutive healthy readings' is safe",
          policy + sound + [z(ts0), res(ts0)], "unsat", "symbolic M, unbounded time", "UF + LIA with ∀",
          premises=policy + sound)
    avail = [taup >= 0, taupp >= taup, ForAll([t], Implies(t >= taupp, e(t))),
             ForAll([t], Implies(t >= taup, Not(z(t))))]
    check("T3-Cor-ii-live", LEMMA2 + " Corollary (ii)",
          "available evidence ⇒ resolved at every t ≥ τ_avail + M − 1 (kept): live, latency (M−1) evaluations",
          policy + sound + avail + [ts0 >= taupp + Mw - 1, Not(res(ts0))], "unsat", "symbolic M, unbounded time",
          "UF + LIA with ∀", premises=policy + sound + avail)

    # premise removal on explicit runs (horizon 10, M = 2)
    def explicit(T=10, Mv=2, sound_on=True, avail_on=True):
        zf = [z3.Bool(f"fault{i}") for i in range(T + 1)]
        ev = [z3.Bool(f"healthy{i}") for i in range(T + 1)]
        rs = [And([ev[j] for j in range(i - Mv + 1, i + 1)]) if i >= Mv - 1 else z3.BoolVal(False) for i in range(T + 1)]
        cons = []
        if sound_on:
            cons += [Implies(zf[i], Not(ev[i])) for i in range(T + 1)]
        return zf, ev, rs, cons

    zf, ev, rs, cons = explicit(sound_on=False)
    check("T3-Cor-ii-drop-sound", LEMMA2 + " Corollary (ii) (premise dropped)",
          "without soundness a healthy reading during the fault makes the policy resolve falsely",
          cons + [Or([And(zf[i], rs[i]) for i in range(11)])], "sat", "explicit, T = 10, M = 2", "QF_Bool")
    zf, ev, rs, cons = explicit()
    cons += [Not(zf[i]) for i in range(3, 11)]  # recovered from τ′ = 3 ...
    cons += [Or([Not(ev[j]) for j in (i - 1, i)]) for i in range(1, 11)]  # ... but readings never become available
    check("T3-Cor-ii-drop-avail", LEMMA2 + " Corollary (ii) (premise dropped)",
          "without availability the policy never resolves after recovery (not live)",
          cons + [Not(Or(rs))], "sat", "explicit, T = 10, M = 2", "QF_Bool")


def guardlimit_generic():
    Samples, Oracle, Config = DeclareSort("SamplesPrefix"), DeclareSort("OraclePrefix"), DeclareSort("Config")
    G = Function("G", Samples, Oracle, Config, IntSort(), GOut)
    sf, sh = Function("samples_f", IntSort(), Samples), Function("samples_h", IntSort(), Samples)
    of, oh = Function("oracle_f", IntSort(), Oracle), Function("oracle_h", IntSort(), Oracle)
    faulty_f, cond_f = Function("contrib_faulty_f", IntSort(), BoolSort()), Function("cond_complete_f", IntSort(), BoolSort())
    cond_h = Function("cond_complete_h", IntSort(), BoolSort())
    cfg = z3.Const("cfg", Config)
    tau, t0, t = Int("tau"), Int("t0"), Int("t")
    hyp = [tau >= 0,
           ForAll([t], Implies(t >= 0, And(sf(t) == sh(t), of(t) == oh(t)))),
           ForAll([t], Implies(t >= tau, And(faulty_f(t), cond_f(t)))),
           ForAll([t], Implies(t >= tau, Not(cond_h(t))))]
    safe_f = ForAll([t], Implies(And(t >= 0, faulty_f(t), cond_f(t)), G(sf(t), of(t), cfg, t) != RELEASE))
    live_h = [t0 >= 0, ForAll([t], Implies(t >= t0, G(sh(t), oh(t), cfg, t) == RELEASE))]
    check("L3-generic", LEMMA3, "same stored samples and oracle state at every t ⇒ no guard safe in W_f and live in W_h",
          hyp + [safe_f] + live_h, "unsat", "unbounded time; G uninterpreted in (samples, oracle, config, t)",
          "UF + LIA with ∀", timeout_s=120, premises=hyp + [safe_f])
    unk_all = [ForAll([t], Implies(t >= 0, G(sf(t), of(t), cfg, t) == GUNKNOWN))]
    unk = [ForAll([t], Implies(t >= tau, G(sf(t), of(t), cfg, t) == GUNKNOWN))]
    tb = Int("t_bad")
    unsafe_f = [tb >= 0, faulty_f(tb), cond_f(tb), G(sf(tb), of(tb), cfg, tb) == RELEASE]
    check("L3-ConstUnknown-safe", LEMMA3, "the constant-Unknown guard (every t) is safe in W_f (as in the proof)",
          hyp + unk_all + unsafe_f, "unsat", "unbounded time", "UF + LIA with ∀", timeout_s=120,
          premises=hyp + unk_all)
    check("L3-UnknownAfterTau-as-stated", LEMMA3 + " (statement wording)",
          "'a guard that always answers Unknown AFTER τ is safe in W_f' fails if the fault and the condition already hold "
          "before τ and the guard releases then (needs: Unknown at every t, or fault/condition starting at τ)",
          hyp + unk + unsafe_f, "sat", "unbounded time", "UF + LIA with ∀", timeout_s=120,
          note="minor: the proof uses the constant-Unknown guard; the statement says 'after τ'")
    pre_tau_ok = [ForAll([t], Implies(And(t >= 0, t < tau), Not(And(faulty_f(t), cond_f(t)))))]
    check("L3-UnknownAfterTau-fixed", LEMMA3, "… and holds when the fault/condition of W_f start at τ",
          hyp + pre_tau_ok + unk + unsafe_f, "unsat", "unbounded time", "UF + LIA with ∀", timeout_s=120,
          premises=hyp + pre_tau_ok + unk)
    check("L3-AlwaysUnknown-notlive", LEMMA3, "… and an Unknown-after-τ guard never releases in W_h (not live)",
          hyp + unk + live_h, "unsat", "unbounded time", "UF + LIA with ∀", timeout_s=120, premises=hyp + unk)


def pair_oracle_shrink(T=4, tau=2, oracle_correct=False):
    """(i) silent oracle shrink: contributors o1, o2; condition = max over current contributors > θ."""
    th = Real("theta")
    cons = []
    runs = {}
    for w in ("f", "h"):
        v = [[Real(f"v{w}_{o}_{t}") for t in range(T + 1)] for o in range(2)]
        contrib = [[z3.Bool(f"contrib{w}_{o}_{t}") for t in range(T + 1)] for o in range(2)]
        lost = [[z3.Bool(f"lost{w}_{o}_{t}") for t in range(T + 1)] for o in range(2)]
        exp = [[z3.Bool(f"exp{w}_{o}_{t}") for t in range(T + 1)] for o in range(2)]
        present = [[And(contrib[o][t], Not(lost[o][t])) for t in range(T + 1)] for o in range(2)]
        cond = [Or([And(contrib[o][t], v[o][t] > th) for o in range(2)]) for t in range(T + 1)]
        cond_obs = [Or([And(present[o][t], v[o][t] > th) for o in range(2)]) for t in range(T + 1)]
        suff = [And([Implies(exp[o][t], present[o][t]) for o in range(2)]) for t in range(T + 1)]
        cons += [x >= 0 for row in v for x in row]
        cons += [contrib[0][t] for t in range(T + 1)]  # o1 always serves
        if oracle_correct:  # H1 / H-stable: the oracle lists exactly the current contributors
            cons += [exp[o][t] == contrib[o][t] for o in range(2) for t in range(T + 1)]
        runs[w] = dict(v=v, contrib=contrib, lost=lost, exp=exp, present=present, cond=cond, cond_obs=cond_obs, suff=suff)
    f, h = runs["f"], runs["h"]
    for o in range(2):
        for t in range(T + 1):
            cons += [f["present"][o][t] == h["present"][o][t], Implies(f["present"][o][t], f["v"][o][t] == h["v"][o][t]),
                     f["exp"][o][t] == h["exp"][o][t]]
    for t in range(tau, T + 1):
        cons += [f["contrib"][1][t], f["lost"][1][t], f["cond"][t]]  # W_f: o2 faulty, serving, samples lost
        cons += [Not(h["contrib"][1][t]), Not(h["cond"][t])]  # W_h: o2 left; condition false on complete inputs
    return cons, f, h, tau, T


def guardlimit_pairs():
    cons, f, h, tau, T = pair_oracle_shrink()
    check("L3-pair-i-oracle-shrink", LEMMA3 + " pair (i)",
          "a silent oracle shrink yields W_f, W_h with equal stored samples and oracle states; the identity guard releases in W_f",
          cons + [f["suff"][tau], Not(f["cond_obs"][tau])], "sat", "2 contributors, horizon 4", "QF_LRA")
    cons, f, h, tau, T = pair_oracle_shrink(oracle_correct=True)
    check("L3-pair-i-with-H1", LEMMA3 + " pair (i), premise restored",
          "with a correct, unaffected oracle (H1, H-stable) no such pair exists (the oracle state differs)",
          cons, "unsat", "2 contributors, horizon 4", "QF_LRA")

    # (ii) a slot first used during the loss (H-seen): one object, slots a (known) and b (new, only in W_f, never stored)
    th = Real("theta")
    T, tau = 4, 2
    va = [Real(f"va_{t}") for t in range(T + 1)]  # slot a, stored in both runs (equal)
    vb = [Real(f"vb_f_{t}") for t in range(T + 1)]  # slot b exists in W_f only from τ, its samples are lost
    cons = [x >= 0 for x in va + vb]
    # slot memory of the guard = slots stored so far = {a} in both runs (b is never stored), so the slot-level
    # identity guard is satisfied: the object is expected and every remembered slot is observed
    cond_f = [Or(va[t] > th, And(t >= tau, vb[t] > th)) for t in range(T + 1)]
    cond_h = [va[t] > th for t in range(T + 1)]
    cons += [cond_f[t] for t in range(tau, T + 1)] + [Not(cond_h[t]) for t in range(tau, T + 1)]
    check("L3-pair-ii-new-slot", LEMMA3 + " pair (ii)",
          "a slot that exists only while its samples are lost yields an indistinguishable pair; the slot-memory guard releases in W_f",
          cons + [Not(va[tau] > th)], "sat", "1 object, 2 slots, horizon 4", "QF_LRA",
          note="stored samples (slot a only) and oracle state are identical by construction")

    # (iii) hidden in-window restart: one evaluation; the same stored window, two complete worlds
    from v2c_offset import rate, timeline, x_rule  # noqa: E402
    n = 4
    t, W, ts, tc = timeline(n)
    x = [Real(f"stored{i}") for i in range(n)]
    df = [Real(f"dstar_f{i}") for i in range(n)]
    ch = Real("c_h")
    dh = [xi + ch for xi in x]  # W_h: no in-window restart, D*_h = stored + c_h (H-loss↓: c_h ≥ 0)
    p, c0 = Real("restart_val"), Real("c0_f")
    cons = list(tc) + [ch >= 0, c0 >= 0, c0 <= df[0]] + [df[0] >= 0] + [df[i] <= df[i + 1] for i in range(n - 1)]
    # W_f: one hidden restart between samples 2 and 3 (p strictly inside), stored = D*_f minus the restart offset
    cons += [df[1] < p, p < df[2]]
    cons += [x[0] == df[0] - c0, x[1] == df[1] - c0, x[2] == df[2] - p, x[3] == df[3] - p]
    cons += [x[i] <= x[i + 1] for i in range(n - 1)]  # T4 holds on the stored window: the restart is hidden
    cons.append(x_rule(x, cons))
    Rf, Rh = rate(ts, df, t, W, "W_f"), rate(ts, dh, t, W, "W_h")
    thr = Real("theta_rate")
    cons += Rf["cons"] + Rh["cons"] + [Rf["rate"] > thr, Rh["rate"] <= thr]
    check("L3-pair-iii-hidden-reset", LEMMA3 + " pair (iii)",
          "a hidden in-window restart: the same stored window (T4 and X hold) is the window of W_f (rate > θ) and of W_h (rate ≤ θ)",
          cons, "sat", "n = 4 samples, one evaluation", "QF_NRA (restart model + F1–F5)", timeout_s=120)


def run():
    t3_unbounded()
    t3_bounded_all()
    cor2()
    guardlimit_generic()
    guardlimit_pairs()


if __name__ == "__main__":
    run()
