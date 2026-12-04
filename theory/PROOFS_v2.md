# Proofs for Paper S — v2 (task G-formal; 13–14 Oct 2026)

- **Replaces as normative:** `rq2_theory\PROOFS.md` v2 (kept unchanged as history). Definitions: `FORMAL_MODEL_v2.md`
  (FM2). Theorem 2 and its complete proof: `WARNING_PATH_PROOF.md` (WPP).
- **Assumptions for every result below:** C3 (every sub-expression finite and ≥ 0, both worlds, horizon H(r)), C3′
  (divisors finite and > 0), S-key, no `@` and no subqueries, H-event with the events of FM2 §1.2 (U_X = all
  scraper-synthetic series of X under a scrape failure). "Raw samples ≥ 0" alone is **not** an assumption of any
  result here (R-A0).

## 0. Changes from PROOFS v2

| # | Change | Section |
|---|---|---|
| 1 | A0 → C3 on every sub-expression; the counterexample `(1 - sum(x)) * (1 - sum(y))` shows why | §P1 |
| 2 | U_X = every scraper-synthetic series of X, not `up` only | §L0 |
| 3 | P6: explicit empty-world rows (n = m = 0); avg never divides 0/0; the min row with mandatory slots and U ≤ θ (was missing) | §P6 |
| 4 | T2: the statement and proof are those of WPP (A_core, A34, A35, C1a′); lemma 6 is now a proved lemma (WPP Lemma W), not a discharge row | §T2 |
| 5 | "checked soundly (over-approximation)" replaces "decided" | §T2 |

## L0. Post-drain lemma

**Horizon** as in PROOFS v2 §L0: h(s) = o_s + max(w_s, λ); for a recorded R, h(R) = q_R + Δ_R + W(e_R), contributions
add along chains; W*(rule) = q_A + Δ_A + W(e).

**Statement.** For every evaluation t > τ + W*(rule): ⟦e⟧(D′, t) = ⟦e⟧(D|_{E∖X} ⊎ U_X, t), where
- U_X, under a **scrape failure**, is the set of all scraper-synthetic series of the targets in X — `up`,
  `scrape_samples_scraped`, `scrape_samples_post_metric_relabeling`, `scrape_series_added`,
  `scrape_duration_seconds`, and with `extra_scrape_metrics` also `scrape_body_size_bytes`, `scrape_timeout_seconds`,
  `scrape_sample_limit` — with their failure values (FM2 §1.2; `scrape/scrape.go` v3.15.0, as cited in
  `T2_DISCHARGE.md` §12.0);
- U_X = ∅ under discovery removal or a gap.

**Proof.** As PROOFS v2 §L0 (induction along the evaluation DAG; a selector at t reads (t − o − max(w, λ), t − o],
which lies after τ). The only change is the base case for scraper-synthetic series: under a scrape failure the
scraper keeps writing each of them for every target of X at every scrape, with the value of FM2 §1.2; under removal or
a gap it stops. ∎

## L1. Lemma D (base cases)

For finite multisets G′ ⊆ G of reals ≥ 0 with G′ ≠ ∅: sum, count and max do not increase; min does not decrease; avg,
stddev, stdvar are unordered. With G′ = ∅ the aggregate has **no output** (PromQL), which is not a value. Unchanged.

## P1. Compositional effect calculus

The rows of PROOFS v2 §P1 are unchanged; their soundness now rests on **C3**, which they need:
- `e₁ + e₂`, `e₁ · e₂`: dir(e₁) ∪ dir(e₂) is sound because, under C3, x ↦ x + y and x ↦ x·y are non-decreasing
  on ℝ≥0 for every y ≥ 0. For · this **fails without C3**: with x, y ≥ 0 raw, the factors f = 1 − sum(x) and
  g = 1 − sum(y) have dir {↑} each (P1: constant minus a sum that can only fall), so P1 gives dir(f·g) = {↑}; but with
  sum(x) = sum(y) = 3, f·g = 4, and losing a summand 1 of x gives f·g = 2, a decrease. C3 excludes that execution
  (f = −2 < 0). This is an execution outside the theorem, not a counterexample to it (`T2_DISCHARGE` §11.3 already
  stated C3); the repair is that the calculus itself is now stated under C3, not under "non-negative samples".
- `e₁ − e₂`, `e₁ / e₂`: dir(e₁) ∪ flip(dir(e₂)) needs the result's monotonicity in each argument, which C3 (values ≥ 0)
  and C3′ (divisor > 0) give.
- Aggregations: Lemma D needs members ≥ 0 (C3 on the argument).

**Proposition 1 (soundness of dir and dom, post-drain).** Under C3, C3′, S-key and F_core, for every evaluation after
the drain (L0) and every parent key K: every change of a persisting element's value has its direction in dir, and
every change of the key domain is in dom. *Proof.* As PROOFS v2 §P1 (induction with L0), with the monotonicity facts
above taken from C3 for every sub-expression. The refinement used by Theorem 2 (foreign effects, owners, the label
bound) is WPP §T, which proves each rule. ∎

## P2. Directionality (M-persist)

Unchanged (PROOFS v2 §P2), under C3.

## P6. Requirements for certain resolution, per aggregate (slot model)

**Setting** as PROOFS v2 §P6: top-level `agg(e) > θ`, e unfiltered over scrape-produced slots; observed values
v₁..v_n (n ≥ 0); m missing slots, each with a value in [0, U], U ∈ (0, ∞]; a missing slot is *mandatory* (it exists
in the true world) or *optional* (it may not). PromQL: an aggregate over an empty group has no output, so the alert
is **inactive**. Certain resolution ⟺ in every consistent world the group is empty or agg ≤ θ.

| Aggregate | Mandatory missing slots | Optional missing slots |
|---|---|---|
| **any, n = 0 and m = 0** | **certainly resolved**: the group is empty in every consistent world (no output; no 0/0) | same |
| **sum** (n + m ≥ 1) | Σv + m·U ≤ θ; with U = ∞: m = 0 ∧ Σv ≤ θ | the same (the worst world includes them) |
| **count** (n + m ≥ 1) | n + m ≤ θ | the same |
| **max** (n + m ≥ 1) | max(v ∪ {U if m > 0}) ≤ θ; with U > θ: m = 0 ∧ max v ≤ θ; with U ≤ θ no completeness is needed | the same |
| **min**, n ≥ 1 | min v ≤ θ, **or** (m > 0 ∧ U ≤ θ) | min v ≤ θ (a world may omit every missing slot) |
| **min**, n = 0, m > 0 | U ≤ θ | U ≤ θ (worlds without slots are empty, hence inactive) |
| **avg** (n + m ≥ 1) | (Σv + m·U)/(n + m) ≤ θ; with U = ∞ and m > 0 never; with n = 0 this is U ≤ θ | max over k ∈ {0..m} with n + k ≥ 1 of (Σv + k·U)/(n + k) ≤ θ (k = 0 with n = 0 is the empty, inactive world) |

**Proof.** Certain resolution is "sup over consistent worlds of agg ≤ θ, or the group is empty in that world". Empty
row: with n = m = 0 every consistent world has an empty group (no observed and no missing slot), so the rule outputs
nothing and the key is inactive, for every aggregate and θ; avg is never evaluated as 0/0. sum, count, max: the sup
puts every missing slot at U (they only raise the aggregate, Lemma D). min, mandatory: the sup over worlds of
min(v ∪ S) with S the missing values in [0, U] is min(min v, U) when m > 0 (all missing at U) and min v when m = 0; it is
≤ θ iff min v ≤ θ or (m > 0 and U ≤ θ) — the PROOFS v2 row omitted the second disjunct. min, optional: a world may omit
every missing slot, so the sup is min v (n ≥ 1). n = 0: a non-empty world's min is ≤ U. avg: the sup puts the
included missing slots at U; for optional slots the inclusion count k is free. ∎

**Corollary 6a, P6-ratio:** unchanged (PROOFS v2), under C3.

## T2. Theorem 2 (no false negatives of the abstract checker on F_core)

**Statement** (FM2 §4–§5): for every r ∈ F_core, class c and manifestation m, under C1a, C1a′, C1b, C2, C3, C3′, C4
and H-event: Haz(r, c, m) ⇒ (c, m) ∈ Warn(r), with Haz using the v2 levels (A28 + A34, exhaustive partition), the
total class walk (A35) and the post-drain horizon (L0). A_core **checks soundly, by over-approximation**: it does not
decide whether a warned hazard is realisable.

**Proof.** WPP: Lemma D-sound (every transfer rule preserves its concretisation, §T), Lemma W0 (totality of the walk),
Lemma W (walk preservation, one case per construct, §P), Lemma M (manifestation and level at the leaf), and the
theorem's proof (§P). Lemmas 3 (key lineage) and 4 (lifecycle correspondence) are proved from `alerting.go` as in
PROOFS v2 §T2 and are used unchanged: a post-drain absence of the key that persists resolves the alert.

**Status of the Python checker.** Not proved to implement A_core. Evidence and measured divergences: WPP §C,
`REPORT.md`.
