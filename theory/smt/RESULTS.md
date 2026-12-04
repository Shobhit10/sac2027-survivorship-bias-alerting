# SMT machine checks of the hand-proved lemmas (Paper S, RQ2)

Folder `rq2_theory/smt/`, 15 Oct 2026. Solver: Z3 5.1.0 (official PyPI wheel `z3-solver` 5.1.0.0, SHA-256 verified
against pypi.org; see `STATUS.md`), Python 3.12.10, Windows 11 laptop, one process, single-threaded.
Reproduce: `python -B run_all.py` (≈ 1 min wall; exit code 0 iff every check returns its expected answer).
Per-check table and every model: `results/SUMMARY.md`, `results/results.json`; console log `results/run_all.log`.

**Headline.** 275 checks (3,112 solver instances, 44 s solver time, 67 s wall) all returned the expected answer:
177 `unsat` (the encoded claim is proved for the stated scope) and 98 `sat` (a witness, or a counterexample after a
premise was deliberately dropped). 0 FAIL, 0 UNKNOWN in the final run; two consecutive full runs gave identical results
and identical models. **No claim stated in the current paper failed.** The checks found one superseded table row that
is still in `PROOFS.md` and in the ledger wording, and three small wording gaps: two implicit premises and one
statement/proof mismatch (§3). Every documented limit we encoded (A0, persistence, `up`, filters, C3, H-reset_W, X,
H-loss↓, H-depart⁺, H-fp, indistinguishability, soundness, availability) produces the documented counterexample when
its premise is removed.

**What this is and is not.** These checks verify the abstract mathematical model of the paper: the slot model, the
P2/P6 aggregates, the F1–F5 transcription of `extrapolatedRate`, and the runs/monitor model of T3. They do **not**
verify the Python checker, the PromQL engine (Go), promtool, or the rule files, and they do not show that the model
matches the engine. That link is the authors' engine evidence (`lemma1_check.py`, 4,265/4,265 cases; promtool sweeps),
not this work. Z3's `unsat` answers are trusted: no proof certificate was exported or independently re-checked.

## 1. Conventions

- Every claim is encoded from the quoted definition: the module docstrings quote the definitions they encode.
- `unsat` checks: premises ∧ ¬claim. For 173 of the 177, the **premises alone are also checked satisfiable** ("premises
  sat k/N" in `SUMMARY.md`), so no proof is vacuous; none has 0 satisfiable instances. The four without this check are
  one-liners: P2-eq-necessary, the two concrete worked-example rows, and L3-pair-i-with-H1, whose claim is itself
  that no pair exists. Expected vacuous instances (for example n = m = 0 for necessity, where every resolution is
  certain) appear as k < N.
- "Bounded": every instance up to the stated bound, with **all** real values, all thresholds θ and all loss subsets
  symbolic. "Unbounded": symbolic counts (Int, or a real relaxation of n − 1 or m, which is sound for `unsat`) or
  symbolic time. Unbounded encodings rely on stated **trusted facts** (§4), which are not machine-checked.
- Runtime: solver seconds summed over instances (vacuity checks excluded); the "max" column is the slowest single
  instance.

## 2. Results

### (a) P2 directionality (PROOFS.md / PROOFS_v2.md §P2, Lemma D, Corollary; paper Prop. 2 + Cor. 1)

| Lemma / claim | Encoding scope | Result | Time (max) | Caveats |
|---|---|---|---|---|
| sum, count, max: under deletion of any subset of slots (key persists), `>`/`≥` can **not** falsely fire, `<`/`≤` can not falsely resolve; min the mirror image | explicit slots N = 1..10, all loss subsets, all reals ≥ 0, θ symbolic; 16 claims × 10 sizes | 16 × `unsat` | 0.58 s (0.02) | values ≥ 0 (A0); post-drain deletion only (P1 base row) |
| same, any number of slots | kept/lost partition summaries, symbolic sizes | 16 × `unsat` | 0.02 s | trusted: union laws of sum/count/max/min; a sum of reals ≥ 0 is ≥ 0 |
| the possible direction is realisable (sum/count/max can falsely resolve, min can falsely fire, per comparator) | witnesses N = 2 | 16 × `sat` | 0.04 s | — |
| avg, stdvar, ratio of sums, histogram_quantile q = 0.5 and q = 0.99: **both** directions, all 4 comparators; ratio also under domination aᵢ ≤ bᵢ | witnesses N = 2..4; quantile = Prometheus BucketQuantile on 3 classic buckets (le = 1, 2, +Inf), per-slot cumulative counts | 42 × `sat` | 0.62 s (0.07) | the quantile is an abstraction (3 fixed buckets); the model only says "{↑, ↓}" |
| drop A0 (negative values): sum can falsely fire; max, min, count still cannot | N = 1..6 | sum `sat`; max/min/count `unsat` | 0.04 s | A0 is needed only for sum-type shapes (observation, not a defect) |
| drop "persisting": min > θ resolves when every slot is lost (M-vanish), as the paper states | N = 3 | `sat` | — | matches the corollary's caveat |
| scraper-synthetic `up` (same-key 1 → 0): min(up) > θ **can** falsely resolve; sum(up) > θ still cannot falsely fire | N = 1..5, up ∈ {0, 1} | `sat` / `unsat` | — | matches "rules over up behave differently" |
| drop "unfiltered": A19 counterexample sum(sum by (dept)(sal) == 20) > θ falsely fires (20 → 40) | 3 targets, 2 departments | `sat` | — | matches FORMAL_MODEL A19 |
| P1 product rule needs C3: (1 − Σx)(1 − Σy) falls 4 → 2 (the paper's numbers); with C3 a product of {↑} factors cannot fall | symbolic sums, QF_NRA | `sat`, `sat`, `unsat` | — | confirms the counterexample printed in 05_theory.tex |

### (b) P6 certain resolution (PROOFS_v2.md §P6 = paper Prop. 3, Table tab:certain; Corollary 6a = paper Cor. 2)

| Lemma / claim | Encoding scope | Result | Time (max) | Caveats |
|---|---|---|---|---|
| **Sufficiency**: the table condition ⇒ inactive in every consistent world; sum, count, max, min, avg × mandatory/optional slots × U finite (symbolic)/U = ∞ | n = 0..6 observed, m = 0..6 missing; v, θ, U symbolic; QF_LRA | 20 families × 49 instances, all `unsat` | 1.69 s (0.02) | "consistent world" = observed slots plus any values in [0, U] (or ≥ 0) for missing slots, presence free for optional slots |
| **Necessity** (quantified): certainly resolved ⇒ table condition | n, m = 0..4; ∀ over missing values and presence (LRA with ∀) | 20 × 25, all `unsat` | 3.05 s (0.06) | independent of the proof's witnesses |
| **Necessity** (witness): when the condition fails, the proof's world (missing slots at U, or large; min/avg optional: the proof's inclusion rule) fires | n, m = 0..6, QF_LRA | 20 × 49, all `unsat` | 1.67 s | also checks that the proof's witness is correct |
| unbounded n, m: sum (U finite and ∞), count, max, min (mandatory, U finite), avg (mandatory U finite; U = ∞ necessity; **optional U finite with the proof's monotonicity in k**) | symbolic Int n, m, k; nonlinear integer–real | 13 × `unsat` | 0.09 s | trusted: sums of m values in [0, U] fill [0, mU]; max/min of a finite set is a member |
| Corollary 6a: U = ∞ (max: also finite U > θ), condition false on the observed slots, ≥ 1 missing slot ⇒ some consistent world fires (sum, avg, max; mandatory and optional) | n = 0..3, m = 1..3, LRA with ∀ | 8 × `unsat` | 0.57 s | together with the m = 0 sufficiency rows this is "the slot-level identity guard is the weakest sound guard" in this model |
| weaker exact guards exist for count, min (U = ∞) and sum with bounded U | witnesses | 3 × `sat` | — | as the paper says |
| dropping a conjunct gives a counterexample: sum/max/avg without m = 0 (U = ∞); sum/avg without the m·U term; max without "U ≤ θ if m > 0"; count without m; min without n ≥ 1 | witnesses n, m ≤ 3 | 8 × `sat` | — | models in `SUMMARY.md` |
| **PROOFS.md v2 min row** "n ≥ 1 ∧ min v ≤ θ" read as an iff (mandatory slots) | n, m ≤ 2, quantified | **`sat`: necessity fails for bounded U** (n = 1, v = 1/2, m = 1, U = θ = 1/4 is certain, but the row's condition is false) | 0.02 s | already corrected in PROOFS_v2.md and in the paper's Table tab:certain; exact for U = ∞ (`unsat`, n, m ≤ 3, 0.06 s). See finding F1 |

### (b) P6-ratio (PROOFS.md §P6-ratio = paper Prop. 4, Table tab:ratio, Lemma R, Cor. R1 = paper Cor. 3)

| Lemma / claim | Encoding scope | Result | Time (max) | Caveats |
|---|---|---|---|---|
| Table rows I/D_ρ/D_1 × U finite/∞, B_o > 0: sufficiency and witness-necessity | explicit missing slots m = 0..4; A_o, B_o, θ, U, ρ symbolic; QF_NRA (nlsat) | 12 families, all `unsat` | 0.38 s | PromQL A/0 = +Inf (fires), 0/0 = NaN (inactive) encoded |
| quantified necessity | m = 0..3 (I; D_ρ and D_1 with U = ∞), m = 0..1 (D_ρ, D_1 with finite U) | 6 × `unsat` | 2.71 s (2.37) | quantified NRA with ≥ 2 explicit slots in D_ρ/D_1 with finite U timed out (120 s) during development, see §5; covered by the next row |
| any number of missing slots (summary (X, Y), real m ≥ 0): sufficiency and quantified necessity, all six rows | NRA with ∀ over (X, Y) | 10 × `unsat` | 0.12 s | trusted: the sums of m points of a convex per-slot region P are exactly m·P |
| D_1, θ ≥ 1: always certain | m = 0..4, U finite and ∞ | `unsat` | 0.06 s | needs domination of the **observed** objects too ("errors ≤ requests on every object"); without it `sat` (finding F4, harmless) |
| B_o = 0: Model I never certain; D_ρ certain iff ρ ≤ θ | m = 1..4 | 3 × `unsat` | 0.12 s | observed condition inactive, so A_o = 0 |
| Lemma R (mediant); Corollary R1 (the slot at (y, y) fires); inverse SLO form needs m = 0 | symbolic | 3 × `unsat` | — | — |
| drop the conjunct R_o ≤ θ of the D_ρ row | m = 1 | `sat` | — | "a slot at (0, 0) is always possible" |
| worked example θ = 0.05, B_o = 1000, A_o = 10: D_1, U = 100 ⇒ no missing object tolerated; U = 10 ⇒ 4 tolerated, 5 not; Model I, U = 10 ⇒ 4, 5 not | concrete | `sat`, `unsat`, `sat`, `unsat`, `sat` | — | matches PROOFS.md item 3 and §5 of the paper |

### (c) v2c offset-check lemma (GUARD_V2C.md §3; F1–F5 engine facts as transcribed there)

| Lemma / claim | Encoding scope | Result | Time | Caveats |
|---|---|---|---|---|
| **Lemma 1′**: n ≥ 2, 0 ≤ x₁ ≤ … ≤ xₙ, X (Δ = 0 or x₁(n − 1) ≥ 1.1Δ), c ≥ 0 ⇒ rate and increase of x + c equal those of x | n = 2..8, timestamps, t, W, values, c symbolic reals; QF_NRA | `unsat` (7/7) | 0.09 s | real arithmetic; 1.1 = 11/10 exactly |
| Lemma 1′ for every n ≥ 2 | n − 1 relaxed to a real k ≥ 1; first/last samples | `unsat` | 0.03 s | under monotonicity F1–F5 depend on the samples only through x₁, xₙ (and on n through a) |
| **Lemma 1″**: Δ > 0, clamp binds, c > 0 ⇒ rate(x + c) > rate(x); clamp binds ⇒ X fails | n = 2..8 | 2 × `unsat` | 0.17 s | — |
| converse fails (X fails, clamp does not bind: conservative Unknown) | witness n = 2 | `sat` | — | as documented |
| the rules' X (min/max/count, 1.1000001) implies X on a monotone window | n = 2..8 | `unsat` | 0.02 s | — |
| **Lemma 2′** (counter model with restarts: arbitrary pre-window restarts, possibly hidden; in-window restarts at any D* value between samples; observed = D* − D*(last restart)): H-reset_W ∧ T4 ∧ H-loss↓ ⇒ observed = D* − c_σ, c_σ ≥ 0 | n = 2..8 (+ the induction step for every n) | `unsat` | 0.04 s | H-sched/H-ts: same timestamps in D and D* (built in) |
| **Theorem 1′ core** (one series): H-reset_W, T4, H-loss↓, rules' X on the observed window ⇒ rate and increase equal D*'s | n = 2..8, restart model + F1–F5 | `unsat` (7/7) | 6.5 s (6.1) | single series; the aggregation (sum by le, histogram_quantile) and obligations T1, T2, I1, I2, H-exp, H-seen are not encoded |
| drop H-reset_W: hidden in-window restart, observed rate < D* rate (HR); also the documented shape (restart strictly inside a gap, masked by a burst, x₁ > 0) | witnesses n = 3 | 2 × `sat` | — | matches §3.4 item 2 |
| drop X: old pre-window reset + idle (x₁ = 0) + burst, observed rate < D* rate (N1) | witness n = 3 | `sat` | — | matches §3.2 |
| drop H-loss↓ (a loss that adds counts, c_σ < 0) | witness n = 3 | `sat` | — | Lemma 1′ is one-sided: X must hold on the *lower* sequence |
| drop T4 for a departed object (obligation D has no `resets`): visible in-window restart, the rules' X holds, rate differs | witness n = 3 (x = 1, 1, ½; D* = 1, 1, 2) | `sat` | — | **machine witness for the post-hoc premise H-depart⁺** (§3.3, §7 D1); adding T4 for departed objects (the proposed `or (resets(bucket[2m]) > 0)`) is exactly the Theorem 1′ core row above |
| H-fp: in IEEE binary64 (Z3 FP theory) (xₙ ⊕ c) ⊖ (x₁ ⊕ c) ≠ xₙ ⊖ x₁ with X holding (Δ ≥ 1) | x, c ∈ [1, 10⁹] | `sat` | 25 s | witness x₁ ≈ 67,108,863.47, xₙ ≈ 67,108,865.47, c ≈ 67,108,863.03: Δ = 1.99999999255 vs 2.0 after the shift, rates differ by 3.7·10⁻⁹ relative (evaluated in Python doubles); GUARD_V2C.md measured up to 2.6·10⁻⁷ in the engine |

### (d) Indistinguishability (paper Lemma 2 = T3 and Lemma 3 = `lem:guardlimit`, the A1/B7 fix)

| Lemma / claim | Encoding scope | Result | Time | Caveats |
|---|---|---|---|---|
| **Lemma 2**: o_{≤t}(ρ_f) = o_{≤t}(ρ_r) for all t ⇒ no monitor is safe and live | unbounded integer time; M an **uninterpreted function** of the prefix (so every deterministic monitor); UF + LIA with ∀ | `unsat` | 0.01 s | the same with explicit runs, horizons T = 0..8 and M over Z3 sequences: `unsat` 9/9 |
| premise dropped: one distinguishing observation at or after τ, τ′ ⇒ a safe and live monitor exists | explicit, T ≤ 8 | `sat` (M printed) | — | — |
| constant-Unknown monitor: safe, never live | T = 0..8 | 2 × `unsat` | — | — |
| Corollary (i): indistinguishable until τ′ + d ⇒ a safe monitor's kept resolution in ρ_r starts after τ′ + d | **symbolic d**, unbounded time | `unsat` | 0.01 s | needs τ ≤ τ′ (+ d): without it `sat` (finding F3) |
| Corollary (ii): sound evidence ⇒ "resolve after M consecutive healthy readings" is safe; available evidence ⇒ resolved and kept from τ_avail + M − 1 | symbolic M, unbounded time | 2 × `unsat` | — | readings abstracted as one Boolean (fresh, complete, healthy) per evaluation |
| … drop soundness ⇒ false resolution; drop availability ⇒ never resolves | explicit, T = 10, M = 2 | 2 × `sat` | — | — |
| **Lemma 3**: same stored samples and oracle state at every t ⇒ no guard is safe in W_f and live in W_h | G uninterpreted in (samples, oracle, configuration, t), unbounded time | `unsat` | 0.01 s | — |
| "a guard that always answers Unknown after τ is safe in W_f" | as stated | **`sat`** (a guard that releases at t = 0 < τ = 1, when the fault and condition already hold) | — | finding F2: the proof uses the constant-Unknown guard; `unsat` for constant Unknown and for a W_f whose fault starts at τ; never releases in W_h: `unsat` |
| pair (i) silent oracle shrink: W_f, W_h with equal stored samples and oracle states, and the identity guard releases in W_f | 2 contributors, horizon 4 | `sat` | — | with a correct, unaffected oracle (exp = contributors, H1/H-stable) no such pair exists: `unsat` |
| pair (ii) slot first used during the loss (H-seen) | 1 object, 2 slots, horizon 4 | `sat` | — | constructed directly (equal stored samples by construction) |
| pair (iii) hidden in-window restart: one stored window is the window of W_f (rate 5 > θ = 3) and of W_h (rate 2), T4 and X hold | n = 4, restart model + F1–F5 | `sat` | — | links (c) and (d) |

## 3. Findings (claims that fail or need an extra premise)

- **F1 (superseded row still visible).** The min row of `rq2_theory/PROOFS.md` v2 §P6 ("n ≥ 1 ∧ min v ≤ θ") is not
  necessary for bounded U. Counterexample: n = 1, v = 1/2, m = 1 mandatory, U = θ = 1/4. Every consistent world has
  min ≤ 1/4 = θ, so the resolution is certain, but the row's condition fails. PROOFS_v2.md §P6 and the paper's Table
  tab:certain already contain the corrected row ("… or m > 0 ∧ U ≤ θ"), and the solver proves that row (sufficiency and
  necessity). The old row is exact for U = ∞. The ledger line in `PAPER_S_MAIN.md` ("min needs n ≥ 1 ∧ min ≤ θ") is
  correct only when read under its "unbounded values" qualifier; see `LEDGER_PROPOSED.md`.
- **F2 (Lemma 3 wording).** The paper says: "A guard that always answers Unknown after τ is safe in W_f." As stated,
  this fails when W_f's fault and condition already hold before τ: the guard is unconstrained before τ and may release.
  The proof argues for the constant-Unknown guard. With either "always answers Unknown" (every t) or "the fault of W_f
  starts at τ", the solver proves it. Suggested wording: "A guard that always answers Unknown is safe in W_f and never
  releases in W_h."
- **F3 (implicit premise of T3 Corollary (i)).** The latency bound needs ρ_f's fault onset no later than the end of the
  indistinguishable prefix (τ ≤ τ′ + d; we used τ ≤ τ′). Otherwise a safe monitor can resolve ρ_r within d (explicit
  witness with τ′ = 1, d = 1, τ = 4). The paper's setting ("the fault persists after τ", latency counted from τ′)
  implies it, but it is not stated.
- **F4 (reading of the D₁ row, harmless).** "D₁, θ ≥ 1: always" uses domination on the observed objects too
  (A_o ≤ B_o), as the definition "errors ≤ requests on every object" says. The model definition D_ρ constrains only
  missing slots. Without observed domination the witness has an observed ratio that already fires (2 > 1.5), so no
  resolution claim is affected.
- **F5 (edge, harmless).** "count needs n + m ≤ θ" read without the table's n = m = 0 row fails for θ < 0 and an empty
  group. The table lists that row first.
- **Confirmations of documented limits (not new defects).** H-depart⁺ (v2c's post-hoc premise) now has a machine
  witness, and the proposed hardening (T4 for departed objects) discharges it in the model. H-loss↓ is necessary,
  because Lemma 1′ is one-sided. H-fp: exact equality fails in float64. A0 is needed only for sum-type shapes;
  count/max/min directionality holds for arbitrary reals.

## 4. Caveats and trusted base

1. **Abstract model only.** Not the Python checker (T2 and its discharge are out of scope), not the Go engine,
   promtool or the rule YAML. The engine behaviour enters only through GUARD_V2C.md's F1–F5 transcription of
   `extrapolatedRate` (float path, no start timestamps, no anchored/smoothed; H-noST is out of scope here).
2. **Real arithmetic.** Every check except V2C-Hfp uses exact rationals and reals; the engine uses float64 and the float
   constant 1.1 (≈ 1.1 + 8.9·10⁻¹⁷). V2C-Hfp shows the gap exists.
3. **Bounds.** Explicit encodings are complete for their bound, not beyond it. The unbounded encodings rest on these
   trusted facts: union laws of sum/count/max/min; sums of non-negative values are non-negative; sums of m values in
   [0, U] fill [0, mU]; the m-fold Minkowski sum of a convex per-slot region P is mP; under monotone samples, F1–F5
   depend only on the first and last samples and on n. They also rest on two relaxations: a real k ≥ 1 for n − 1 and
   a real m ≥ 0, both sound for `unsat`. T3/Lemma 3 use unbounded integer time with quantifiers (Z3 MBQI/E-matching).
4. **Scope of each lemma.** P2 is checked as the slot-level statement (one pooled aggregate over deleted slots, plus
   the four premise drops). The full P1 calculus, L0 (post-drain), P4/P4′ and T2 are not encoded, except P1's product
   row (C3) and the A19 composition counterexample. The v2c core is per series. The aggregation through
   `sum by (le)` and `histogram_quantile`, and the obligations T1, T2, I1, I2, H-exp, H-seen and H-stable, are not
   encoded; only their consequence (same timestamps, same slots) is assumed.
5. **Monitors are deterministic.** The uninterpreted M/G covers every deterministic function of the shared
   observation. Randomised monitors are outside the encoding, as in the paper.
6. **Solver trust.** No proof certificates; results depend on Z3 5.1.0 being correct. Encodings were reviewed against
   the quoted definitions, and every proof has a satisfiable-premises check, but the encodings themselves are hand
   written.

## 5. Development notes (for transparency)

- Encoding bugs found and fixed before the final run (none was a paper error). Two showed up as FAILs: the min of an
  empty survivor set was wrongly constrained (P2 "drop persisting"), and Corollary (ii) first allowed negative times.
  Two more were caught on review: the D_ρ, U = ∞ necessity witness did not first test R_o > θ (fixed before it ran),
  and the H-fp note re-solved the query and so printed values from a different model than the one recorded.
- Quantified nonlinear checks with ≥ 2 explicit missing ratio slots (D_ρ, D₁, finite U) timed out at 120 s (Z3's
  default solver and the `nlqsat` tactic), and one run with m ≤ 2 returned UNKNOWN. They are now m ≤ 1 explicit plus
  the summary-level quantified check for any m (P6RU-*), which needs the convexity fact. One quantified witness (T3
  Corollary (i), dropped premise) returned UNKNOWN once and was replaced by an explicit-runs witness.
- The Python transcription in `v2c_offset.py` (`py_rate`) is used only to evaluate the float64 witness. It mirrors
  `rq5_remedies/guard_contract/v2c/model.py` (read, not imported).
