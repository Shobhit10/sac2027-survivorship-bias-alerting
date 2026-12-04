# Formal model for Paper S (v2.1, 12 Oct 2026; v2 plus the round-S2 amendments in §0b)

- **Replaces:** `FORMAL_MODEL_v1_superseded.md`.
- **Review addressed:** `FORMAL_REVIEW_v1.md` (rubber-duck, 12 Oct). Every point is answered in §0.
- **Source checked:** the Prometheus v3.15.0 `rules/alerting.go`, saved as
  `prometheus_v3.15.0_alerting.go.txt`; line numbers below refer to that copy.

**Credit to prior work:**
- relational monotonicity: Imieliński–Lipski 1984;
- knowledge-monotone three-valued monitoring: Basin et al. RV'12 and TOCL'20;
- sound gap semantics: Leucker et al. RV'19;
- indistinguishability: Chandra–Toueg 1996, Halpern–Moses 1990;
- completeness statements: Motro 1989, Levy 1996, Razniewski–Nutt 2011 (to be refined after round S2);
- aggregate bounds under uncertainty: AU-DBs (round S2);
- provenance: Green et al. 2007 (round S2).

---

## 0. Changes from v1 (one line per review point)

| # | Review point | v2 change |
|---|---|---|
| 1 | Levels misclassify per-pod and TargetDown cases | Levels are defined over **raw evidence** at three scopes (rule / alert key / partial); the **manifestation** (value persists / output vanishes / fallback substitutes) is a separate, orthogonal dimension (§2.3) |
| 2 | Alert identity is not the expression output | An explicit alert-key function from the source (§1.4). Rules with value-templated labels are out of scope for the latch theorems |
| 3 | `keep_firing_for` timing; horizon unfixed | The lifecycle is taken from the source (`KeepFiringSince` = first inactive evaluation). Hazards are defined as **eventual** resolution; latency is reported empirically (§1.4, §2.3) |
| 4 | Proposition 1 false during the range drain | Split into a **drain phase** (transient, any direction, may vanish) and a **post-drain phase**, where Proposition 1 holds exactly (§3, T1) |
| 5 | Proposition 2 overstated | Restricted to same-key, finite, value-persisting outputs of a top-level numeric filter. A separate output-domain calculus (appear / vanish / re-identify) covers L3 with output vanishing, joins and set operators (§3) |
| 6 | T2 not an exact theorem | Stated as Haz_F(r,c) ⇒ c ∈ Warn(r) over an explicit fragment and label schema. Witness realizability is a separate, empirical claim. Recording rules that cannot be expanded → `unsupported` (§3, T2) |
| 7 | Cardinality sufficiency unsound | Replaced by **identity-based inclusion** Expected_a ⊆ FreshObserved_{a,q} for every evidence obligation q, and the guard is conservative when the oracle is absent (§3, T4) |
| 8 | Latch ordering and interval | Explicit preconditions: the sufficiency rule is evaluated before the latch in the same sequential group; a declared interval Δ; the hold is "M samples, all equal to 1"; no value-templated labels; the full alert key is in the grouping (§4) |
| 9 | Restart and HA | The remedy's guarantee is bounded to one Prometheus process, with outages shorter than the lookback. HA and long restarts need an external recovery controller; that is stated as a limitation and tested (§4) |
| 10 | T3 corollaries under-specified | Observations are defined as causal delivered prefixes including the oracles; Corollary 1 is quantified over a family of runs; Corollary 2 requires evidence that is available, fresh, sound and complete; a stochastic case is noted (§3, T3) |
| 11 | Novelty of the `ALERTS` self-reference | We claim the **evidence-sufficiency recovery policy, its correctness conditions and its evaluation**, not the act of querying `ALERTS` (cross-alert `ALERTS` queries are public practice) |


## 0b. Amendments v2.1 after reading round S2 (`literature/N2_NOVELTY_UPDATE.md`)

| # | Amendment | Source |
|---|---|---|
| A1 | **Levels use filter-free input lineage.** Supp(a) is computed with every value filter removed (in its place, all elements of the filtered relation). This fixes `count(x==0)` when *all* failing entities are lost (an L3 case whose positive lineage is empty). | S2_07 reader (provenance semirings) |
| A2 | **`or` is a prioritised union, not a positive operator.** It is excluded from the "positive fragment" corollary and handled only as M-fallback. | S2_07 reader |
| A3 | **Proposition 1 is credited as a sign abstraction of AU-DB bound propagation** (Feng et al. SIGMOD'21, Defs 15–19, Thm 4). Its base cases are also credited to Razniewski–Nutt Thms 16–18 and Imieliński–Lipski Lemma 4.1. What is new is the static, all-database form plus PromQL empty-group semantics and the lifecycle. | S2_05, S2_06b readers |
| A4 | **Proposition 2 is credited to the AU-DB comparison triples** (certainly / possibly true; Def 3). It is not the headline. | S2_06b reader |
| A5 | **Definition: certain resolution.** Key a is *certainly resolved* at t relative to a loss model 𝓛 if a is inactive at t in **every** database D* consistent with the observations and 𝓛 (Razniewski–Nutt instance-level entailment; AU-DB "possible multiplicity = 0"). Prometheus resolutions are *possible*, not certain. | S2_05, S2_06b readers |
| A6 | **Proposition 4 gains hypothesis H-exp: Contrib_a(t) ⊆ Expected_a(t)** (every actual contributor is expected). Counterexample without it: a surge pod not yet in the expected set fails and vanishes while Suff stays true. **With H-exp and S-key, every guarded resolution is certain relative to 𝓛 (proof obligation).** | S2_03, S2_05 readers |
| A7 | **Conjecture, Proposition 6 (optimality):** for `sum > θ` and `max > θ` on non-negative evidence, the identity guard is the weakest sound guard. Any weaker guard admits a database in which an unexpected loss resolves falsely. For count it is only conservative. To prove. | S2_05 reader |
| A8 | **Identity-based sufficiency is not a novelty claim.** Credit Levy VLDB'96 Thm 5.1, Garg CCS'11 (`isFinal`) and Razniewski–Nutt §7. Ours: the integration into the alert lifecycle, the oracle requirements (H-exp, freshness, not fate-shared, conservative when absent), the Unknown state listing missing contributors, and the PromQL-native implementation. | S2_01, S2_04, S2_05 readers |
| A9 | **T3 positioning:** its premise is a **violation of Fair Loss** (Aguilera–Chen–Toueg DC'00) on the evidence channel, caused by fate-sharing. Use ACT00's crash-recovery vocabulary (always-up, eventually-up, eventually-down, unstable). Safety is pointwise, relative to a staleness bound σ. **Withdraw the contrast "Chandra–Toueg has no recovery"**: ACT00 covers recovery. | S2_08 reader |
| A10 | **Corollary 3 (flapping; credit ACT00 Thm 1):** even with perfect evidence, no resolution policy can tell an unstable (flapping) service from a recovered one without permanent mistakes. The recovery hold (T4(b)) therefore only rate-limits flapping. | S2_08 reader |
| A11 | **Latch restart:** without stable storage of its decision state, the latch should restart in **Unknown**, not inactive, after an evaluator restart (ACT00's stable-storage requirement). Add this to the §4 preconditions and to the live validation. | S2_08 reader |
| A12 | **Finality is not completeness.** Heartbeats and watermarks (Srivastava–Widom PODS'04; Dataflow; CQL) give finality in time; our guard gives completeness of the expected contributor set. H4 remains contingency. | S2_09 reader |
| A13 | **Framing sentences** (Reiter, Garg, Motro, Srivastava–Widom): see `N2_NOVELTY_UPDATE.md` §3. | S2_01–S2_03, S2_09 |
| A14 | **Decidability:** for aggregate-free rules, the checker question reduces to query independence of deletions (Levy Thm 6.1), which is decidable for UCQ with comparisons (Thm 3.2). For aggregates we claim **neither** decidability nor undecidability, only soundness of the over-approximation (T2). | S2_04 reader |
| A15 | **Lang et al. SIGMOD'14 credit:** false resolution = Incomplete aspect; deletion-induced activation = Phantom aspect. Proposition 2 refines their direction-blind §4.1.1 rule. The false-resolve/false-fire *concept* is not claimed; the per-shape directional taxonomy plus the manifestation axis is. | S3_01 reader |
| A16 | **Tucker et al. TKDE'03 credit for T4:** punctuation-driven finalisation, including an auxiliary list of expected sources. A12 becomes: "finality is not completeness, but the auxiliary-list scheme connects them". Ours is listed in N3. | S3_02 reader |
| A17 | **Arenas et al. TCS'03:** base cases "cf."; range-over-worlds as the template for A5 (our worlds are supersets of the observation); complexity as a caution for T2. | S3_03 reader |
| A18 | **Supp(a) = tokens in the group-existence annotation** (Amsterdamer et al. PODS'11 Def 3.7) of the *filter-free* expression. Lemma D: zeroing tokens commutes with aggregation (Thm 3.3), which gives the base cases of Proposition 1. | S3_04 reader |
| A19 | **CORRECTION, Proposition 1 table (aggregations are compositional):** for an aggregation over argument e, dir must include the argument's own effects. dir(sum e) = {↓} ∪ dir(e) ∪ ({↑} if appear ∈ dom(e)); dir(max e) = {↓} ∪ dir(e) ∪ ({↑} if appear); dir(min e) = {↑} ∪ dir(e) ∪ ({↓} if appear); dir(count e) = {↓} ∪ ({↑} if appear). Counterexample to the old table: `sum(sum by (dept)(sal) == 20)` goes 20 → 40 when a target is lost (Amsterdamer et al. Ex 4.4). Checker v0 already composes this way: it reports {up,down}/L3 on that expression and on `max`/`min` over `avg` (tested 12 Oct, `checker/_scratch/`). | S3_04 reader; checked |
| A20 | **Proposition 2 extended to `==` / `!=`:** any change of value may flip them, so they need dir ≠ ∅. | S3_04 reader |

---

## 1. Concrete semantics (Prometheus 3.15, fragment F)

### 1.1 Series, producers and entities

- **Series:** s = (ℓ_s, σ_s), with samples in 𝕋 × (ℝ ∪ {NaN, ±Inf, ⊥_stale}).
- **Producer:** prod(s) ∈ {scrape(target), rule(r), scraper-synthetic(target)}.
  - Scrape-produced series come from a target's `/metrics`.
  - `up`/`scrape_*` are scraper-synthetic.
  - Recording-rule series are rule-produced.
- **Entity:** ent(s) is defined only for scrape-produced and scraper-synthetic series. It is the scrape
  target, identified by `job` + `instance` after relabelling.
  - A multi-entity exporter (e.g. kube-state-metrics) is **one** target. The objects it *describes* (pods,
    deployments) are not entities in this sense; they enter as *described objects* in §3, T4.

### 1.2 Loss events (what the engine does, from the live and offline RQ1 results)

| Event | Effect of losing target X at τ |
|---|---|
| **Scrape failure** (HTTP error, timeout, connection refused) | scrape-produced series of X get ⊥_stale at τ, then no samples; scraper-synthetic `up{X}` continues with value 0 |
| **Discovery removal** | both the scrape-produced series and `up{X}` get ⊥_stale at τ, then no samples |
| **Gap** (ingestion without staleness, e.g. some remote-write or federation paths) | samples stop with no marker |

Late data (H4) is out of the core.

### 1.3 Selector and function semantics (as in v1)

- Instant lookback λ (left-open, default 5 min). Range windows w (left-open). Stale markers hide a series
  from instant selectors immediately and are excluded from range vectors.
- Range functions are computed only from the samples inside the window.

### 1.4 Alert key and lifecycle (source: `alerting.go` v3.15.0)

**Alert key.** For each output element (ℓ, x) of the rule expression at evaluation time t:

```
key(ℓ, x) = hash( (ℓ \ {__name__}) ⊕ expand(rule.labels; ℓ, x, t) ⊕ {alertname} )
```

(lines 433–440: `lb.Del(labels.MetricName)`; rule labels are set with template expansion, including
`$value`; `lb.Set(labels.AlertName, …)`).
- Two elements with the same key are an evaluation error (`ErrDuplicateAlertLabelSet`).
- **Scope assumption S-key:** in the theorems, rule labels do not depend on `$value`, so the key is a
  function of ℓ alone.

**Lifecycle per key a, at evaluation times t_k = t_0 + kΔ** (lines 471–537):

| State | a active at t_k | a not active at t_k |
|---|---|---|
| none / inactive | → pending, activeAt = t_k | — |
| pending | → firing if t_k − activeAt ≥ φ | deleted (no notification) |
| firing | firing; KeepFiringSince ← 0 | if κ > 0: KeepFiringSince ← t_k at the *first* inactive evaluation; stay firing while t_k − KeepFiringSince < κ; otherwise → inactive, **resolvedAt = t_k** |

With κ = 0 the alert resolves at the first evaluation where it is not active.

---

## 2. Evidence, levels and manifestation

### 2.1 Evidence of a rule and of an alert key

- **Raw evidence:** Ev(r, t) is the set of raw series read by the rule's selectors at t, after expanding
  recording rules recursively.
  - Expansion is only possible if their definitions are known; otherwise r ∉ F.
- **Support:** Supp(a, t) ⊆ Ev(r, t) is the set of raw series that can influence whether key a is active
  or its value. It is computed along the operator tree:
  - for aggregations, the whole group, *including elements later removed by a filter below the
    aggregation*;
  - for joins and set operators, both sides restricted to the matching labels (match/exclusion
    witnesses);
  - for `absent`, the whole selector.
  - This is a support scope, not positive why-provenance; positive provenance would miss the
    filtered-out healthy elements needed for L3 with output vanishing.

### 2.2 Loss of entities

- **L(X, τ):** the loss event of §1.2 applied to every target in X ⊆ E at τ. Write D′ = L(X, τ)(D).
- **Surviving support:** Surv(a, X) = { s ∈ Supp(a) : ent(s) ∉ X, or prod(s) is scraper-synthetic and
  the event is a scrape failure }.

### 2.3 Levels (scope of loss) and manifestation (what the alert sees)

Let a be firing at τ under D, and suppose a stays firing for all later evaluations under D (the
**control**).

| Level | Condition on the loss |
|---|---|
| **L1 (rule-level)** | Ev(r) ∩ entity-series of the survivors = ∅: every raw evidence of the rule is gone |
| **L2 (key-level)** | Surv(a, X) = ∅, but some other key's support survives |
| **L3 (partial)** | Surv(a, X) ≠ ∅ and Supp(a) \ Surv(a, X) ≠ ∅: some of a's support is lost and some remains |

**Hazard.** L(X, τ) is a *resolution hazard* for a if a eventually reaches *resolved* under D′. Resolution
times are reported empirically, and the theorems use eventual resolution.

**Manifestation at the resolving evaluation t_r** (orthogonal to the level):

| Manifestation | Condition | Former name |
|---|---|---|
| **M-persist** | a's pre-threshold element still exists at t_r, with a value on the non-violated side | L3a |
| **M-vanish** | a's pre-threshold element no longer exists at t_r | L3b; also L1/L2 normally |
| **M-fallback** | a's element exists only because of a fallback branch (`or vector(c)`) | "`or vector(0)` turns L1 into L3a" is now **L1 / M-fallback** |

**Classes:**
- **H3:** the resolution path goes through a value change of a pooled aggregate.
- **H2:** it goes through a gate conjunct.

The paper's core is **L3** (both manifestations) plus **L1/M-fallback**. Both are invisible to every
protection tested in RQ1 except where M-vanish produces an empty query result (Grafana NoData).

---

## 3. Results

### Drain phase vs post-drain phase

- Let W(r) be the maximum range window plus λ over all selectors on a's path.
- The **drain phase** after a loss at τ is (τ, τ + W(r)].
  - During it, lost series still contribute their pre-loss samples inside windows (frozen,
    partial-window values).
  - Values may move in any direction or vanish. The reviewer's `last_over_time` example is exactly
    this.
- **Post-drain lemma.** For t > τ + W(r), every lost series contributes nothing to any selector, and
  every surviving series is identical to its counterpart in the control D (a loss only touches X).
  - Hence ⟦e⟧(D′, t) = ⟦e⟧(D|_{E∖X}, t) for scrape-produced evidence, with the §1.2 adjustment for
    scraper-synthetic series.
  - Proof: induction on expressions; selectors only read samples in (t − w − λ, t].

### T1, deletion-direction calculus (post-drain)

> **Superseded (12 Oct, after the PROOFS v1 review):** the canonical effect calculus is `PROOFS.md` v2 §P1. It is compositional, with re-identification, substitute and the `up` same-key update. The table below is kept for history only. The post-drain horizon is `PROOFS.md` §L0 (recursive W*). P6 (certain resolution per aggregate, slot model) and P4/P4′ (with H-Q, H-prov, H-stable, H-align, H-detect) are in `PROOFS.md`.

**Assumptions:**
- **A0:** all values are finite and ≥ 0.
- **A0′:** denominators of divisions are finite and > 0 wherever the division is evaluated (otherwise the
  element is flagged NaN/Inf and excluded).
- **S-key:** as in §1.4.

**Definition.** dir(e) ⊆ {↑, ↓} for *same-key, persisting* elements; dom(e) ⊆ {vanish, appear,
re-identify} for output-domain effects. Rules (post-drain; "pooled" = the group contains elements of ≥ 2
targets):

| Expression | dir | dom |
|---|---|---|
| selector; range function of a selector | ∅ | {vanish} |
| filter `e ⋈ θ` | dir(e) | dom(e) ∪ {vanish} if dir(e) ≠ ∅; **{appear}** if the direction can move an element *into* the filter |
| `sum`/`count` pooled | {↓} | {vanish} if every element can be lost |
| `max` pooled | {↓} | as above |
| `min` pooled | {↑} | as above |
| `avg`/`stddev`/`stdvar`/`histogram_quantile` (classic buckets, finite) pooled | {↑, ↓} | as above |
| arithmetic with a constant c > 0 | dir(e) | dom(e) |
| `a + b`, `a · b` | dir(a) ∪ dir(b) | union; vanish if either side vanishes |
| `a − b`, `a / b` | dir(a) ∪ flip(dir(b)) | as above; NaN/Inf flagged |
| one-to-one / group_left join | per side as above | **re-identify** possible if the included side changes |
| `a and b` | dir(a) | dom(a) ∪ {vanish if b's matching element can vanish or be filtered out} |
| `a or b` | dir(a) | **M-fallback** if b supplies an element when a vanishes |
| `a unless b` | dir(a) | **appear** if b's matching element can vanish |
| `absent(e)` | ∅ | appear (fires) |

This is a conservative over-approximation. Specific expressions may be invariant: `sum(a)/sum(a)` is
constant. The calculus never claims a direction *will* occur, only which directions *can*.

**Proposition 1 (soundness of dir and dom, post-drain).** Under A0, A0′ and S-key, for t beyond the drain
phase:
- if a same-key element persists, its value change is contained in dir;
- every output-domain change is contained in dom.
- Proof: structural induction using the post-drain lemma. Base: removing non-negative summands cannot
  raise a sum or a count; removing elements cannot raise a max or lower a min. Filters, joins and set
  operators are handled case by case.

**Proposition 2 (directionality for M-persist).** For a top-level numeric filter `c > θ` on a same-key,
finite, persisting element:
- a resolution (true → false) post-drain requires ↓ ∈ dir(c);
- a deletion-induced activation (false → true) requires ↑ ∈ dir(c).
- Symmetric for `<`.

**Corollaries:**
- **`sum`/`count`/`max` `> θ`:** M-persist resolutions are possible; M-persist false activations are
  not.
- **`min > θ`:** M-persist resolutions are impossible. It can still resolve via M-vanish (output or join
  loss) or through drain-phase transients.
- The corollaries are statements about *M-persist only*. M-vanish is covered by dom.

### T2, checker soundness (exact statement)

**Notation.**
- Fix the fragment F: the operators above, with recording rules expandable, under A0, A0′ and S-key.
- Fix the label schema: entity labels as in §1.1, or a declared mapping.
- **Haz_F(r, c):** there exist D, an evaluation history, a key a firing at τ that stays firing under the
  control, and X with L(X, τ) at level L3 or L1/M-fallback, such that a eventually resolves under D′
  through a path of class c ∈ {H2, H3} and with manifestation m.

**Theorem (no false negatives).**

```
Haz_F(r, c, m) ⇒ (c, m) ∈ Warn(r)
```

- Proof obligation: the checker's abstract state over-approximates dir/dom along every path (by
  Proposition 1) and records gate paths for H2.
- Rules outside F (non-expandable recording rules, `label_replace`, `topk`, subqueries, value-templated
  labels) are reported `unsupported`. They are never silently classified.

**Realizability (empirical, not a theorem).** For (c, m) ∈ Warn(r), the witness generator searches for a
D and X; promtool replay confirms each found witness. The confirmation rate is reported. Fate
correlation in real deployments is *not* established by replay.

### T3, indistinguishability lemma (supporting; credit Chandra–Toueg, Halpern–Moses)

**Setting:**
- Runs ρ with hidden fault state z_t ∈ {fault, ok}.
- The monitor's observation o_t is the causally delivered prefix of everything the monitor can read:
  samples, staleness, membership/oracle series, configuration and time.
- Monitor M: o_{≤t} ↦ {firing, resolved, unknown}.
- **Safety:** z_t = fault ⇒ M(o_{≤t}) ≠ resolved.
- **Liveness:** if z_t = ok for all t ≥ τ′, M eventually outputs resolved and keeps it.

**Lemma.** If there are runs ρ_f (z = fault forever after τ) and ρ_r (z = ok from τ′) with
o_{≤t}(ρ_f) = o_{≤t}(ρ_r) for all t, then no M is both safe and live. Proof as in v1.

**Corollary 1 (unbounded latency).** Suppose that for every d there is a recovered run ρ_r^d that is
indistinguishable from ρ_f up to τ′ + d. Then every safe monitor has a resolution latency exceeding d in
some run, for every d.

**Corollary 2 (sufficient evidence).** Suppose some evidence stream e* is:
- **available:** eventually delivered while z = ok;
- **fresh:** within a bounded age;
- **sound:** a healthy reading is impossible while z = fault;
- **complete:** it covers the expected entities.

Then "resolve after M consecutive fresh, healthy e* readings" is safe and live.
- With noisy or stochastic e*, only bounded-error or almost-sure versions hold.
- M readings span (M−1)Δ.

### T4, remedies

**Identity-based sufficiency (replaces the v1 cardinality definition).**
- For key a, the evidence obligations Q_a are the raw selectors that must be present for a's value to be
  trusted.
- Expected_a(t) is a set of *described-object identities* (e.g. pod names) from a membership oracle O:
  kube-state-metrics desired/ready pods, or a declared static list.
- Define

  ```
  Suff_a(t) ⟺ O is fresh at t ∧ ∀ q ∈ Q_a : Expected_a(t) ⊆ FreshObserved_{a,q}(t)
  ```

  where FreshObserved maps observed series to described-object identities through a stable identity
  label (e.g. `pod`).
- **Conservative default:** if O is absent or stale, Suff_a is **false**.

**PromQL encoding of Suff (per key; to be validated):**
- "No expected object lacks evidence":

  ```
  absent( (expected_set) unless on(id) (group by (id) (evidence_q)) )
  ```

  combined for every q, `and` "O fresh".
- The `unless` gives identity-based inclusion, not cardinality.

**Guarded lifecycle.**
- Firing persists while ¬Suff_a (Unknown is signalled separately).
- Resolution requires Suff_a ∧ ¬cond_a. The hold variant requires M consecutive evaluations with
  Suff_a ∧ ¬cond_a.

**Proposition 4 (safety relative to the oracle).**
- Assume: O is correct, fresh and not affected by the loss; the identity mapping is correct; S-key.
- Then no L3 loss of an expected object's evidence can resolve a while that object is lost.
- Proof: the lost object's identity is in Expected_a but absent from FreshObserved, so Suff_a is false.
- **Limitation (stated precisely):** correctness is *transferred* to O and the identity mapping. If O
  shares fate with the loss, or drops the failing object (e.g. an evicted pod removed from desired/ready
  lists while the fault persists elsewhere), the guarantee does not hold.

**Proposition 5 (liveness).** If after recovery every expected object reports healthy evidence, and O
is fresh, for M consecutive evaluations, then a resolves.

**Availability cost.** If Suff never returns (O keeps an object that will never report, e.g. a stuck
termination), the alert stays firing/Unknown. Report this, and provide an operator path: the membership
update clears it, or a silence plus a documented reset.

---

## 4. The PromQL-native latch: preconditions and claim boundary

**Mechanism.** `ALERTS` is written after each evaluation; a self-referencing rule reads its own previous
`ALERTS{alertstate="firing"}` within lookback. When the alert resolves, `group.go` writes a stale marker
for the old `ALERTS` series, so the latch cannot resurrect itself.

**Preconditions for the T4 guarantee:**
1. The sufficiency and hold recording rules are in the **same rule group**, evaluated sequentially,
   **before** the latch rule.
2. The group interval Δ is declared. The hold uses `count_over_time(ok_suff[M·Δ]) == M and
   min_over_time(ok_suff[M·Δ]) == 1`, where `ok_suff` emits an explicit 0/1 at every evaluation.
3. No rule label or alert identity depends on `$value` (S-key). The latch branch's value is 1.
4. The grouping G in `max by (G) (ALERTS{…})` and in every `on(G)` equals the full dynamic alert key.
5. A unique `alertname` (no cross-feeding).
6. **Single Prometheus process; restarts shorter than λ.** `ALERTS_FOR_STATE` restores `ActiveAt` only
   for alerts the expression recreates, and does not restore a custom latch.

**Claim boundary.**
- Within these preconditions, the latch implements T4 natively. This is verified in promtool for one key
  at Δ = 1 m.
- Outside them (HA pairs, long restarts, Grafana), an external recovery controller is needed. That is a
  stated limitation, plus one controller prototype.

**Live validation matrix (RQ5):**
- grouped keys;
- Δ ∈ {30 s, 1 m, 2 m};
- reordered or separate groups (a negative test);
- metric-family loss with `up = 1`;
- legitimate scale-in (oracle update);
- pod replacement (identity churn);
- graceful and abrupt restarts shorter and longer than λ;
- rule reload;
- a duplicate alertname (a negative test);
- an HA pair where one replica loses state (a negative test).

---

## 5. Open points

1. Fold in the round-S2 readings: completeness statements for T4, AU-DB aggregate bounds against
   Proposition 1, provenance for Supp, crash-recovery for T3, heartbeats.
2. Write the full proofs (post-drain lemma; Propositions 1, 2, 4, 5; T2) in `rq2_theory/PROOFS.md`.
3. Checker alignment:
   - name-inferred recording rules must move to `unsupported` for the T2 claim, or be reported
     separately as heuristic;
   - adopt the M-persist/M-vanish/M-fallback naming;
   - treat value-templated labels as unsupported.
4. A second independent review after the proofs are written.

---

## §0c. Amendments from the S4 screenings and the RQ5 live run (12 Oct 2026)

These amendments add to §0b and take precedence over the main text where they differ.

- **A21 (credit, P1 precision).** A group aligned with the loss unit is exact or missing (Sundarmurthy et al., ICDE 2022). Such a grouping gives L2, never L3. Credit it where P1 is presented.
- **A22 (T2 claim boundary).** Composing per-operator rules into a whole-query static verdict is prior art (Tucker et al., TKDE 2007, for unblocking and purging). We claim four things:
  - the property: loss-induced false resolution;
  - the directional, comparator-sensitive calculus;
  - a proved plan-level soundness theorem, discharged against the implementation (`T2_DISCHARGE.md`);
  - replayed witnesses.
- **A23 (three-valued output).** A pending/hypothetical third output is prior art (Cruz-Filipe et al., TOCL 2024; progressive CWA, Zaniolo 2012). We claim the lifecycle semantics of Unknown under fate-shared loss, not the third value itself.
- **A24 (present ≠ representative; RQ5 live L7).**
  - For range-function slots, H-detect/H-Q require **window coverage**, not only presence. The question is whether a slot's range vector spans the window. Example: a new identity (a replacement pod with the same fault) has a partly filled `rate` window, so its value extrapolates towards the counter's zero. The aggregate is then biased towards healthy pods for about one window.
  - Observed live: the identity-sufficiency latch T4a released falsely for 2 evaluations, then re-fired; the hold T4b (M·D = 90 s) absorbed it.
  - Consequence: P4′ stays valid under its hypotheses. But the identity-sufficiency instantiation must add a coverage clause per range-vector slot, or use a hold with M·D ≥ the longest range window.
  - The coverage-clause test (L7b/L13b) is running.
- **A25 (restart bound, refined; RQ5 live L8/L9).**
  - Prometheus 3.15 writes no `ALERTS` samples for the first two evaluations after start; `RestoreForState` runs after the second evaluation.
  - The latch survives a restart only if down time + max(`for`, 2·D) < λ (the lookback), not merely restart < λ. This replaces "restart shorter than the lookback" in the §4 preconditions.
  - The bound is inferred from the mechanism; it was observed at 60 s (survives) and 360 s (lost).
- **A26 (Unknown is lost with the latch; L9/L10c).** An Unknown defined on the latch's own `ALERTS` vanishes when the latch state is lost. An Unknown keyed on sufficiency alone persists but fires on benign churn; cost under test (L9b).
- **A27 (further preconditions confirmed live).**
  - The sufficiency rule must precede the latch in the same group (L3). The violation is masked for ratio rules by the range-window drain, and visible for instant conditions or D ≥ the window.
  - `up`-only identity guards are unsound for family loss (L4).
  - A group rename on reload loses the latch (L10c).
  - A duplicate alertname *starts* a latch with no error (L11).
  - HA pairs: Alertmanager deduplication hides the replica disagreement (L12).
  - An oracle that shrinks silently defeats the guard (L6, violates H-stable).
- **A24 resolved (RQ5 live L7b/L13b/L14b, 12 Oct).**
  - The coverage clause `count_over_time(slot[W]) >= N` per expected pod and per range-vector slot (N = 22 of 24 at a 5 s scrape, ≥ 91.7% coverage) closes the L7 false release: the latch fired throughout.
  - Cost: release delay grows by about one window (latch +110 s vs +25 s after a 155 s loss; hold +170 s vs +85 s). During a rolling restart, sufficiency stays 0 until about 117 s after the last pod returns. No false firings, no latch-tied Unknown.
  - **Design rule:** sufficiency = presence AND window coverage for every range-vector slot. Trade-off: it releases about one window later.
- **A26 resolved:** an Unknown keyed on `suff == 0` alone survives latch loss (L9b), at a cost: about 270 s on during benign churn (L13b), about 2 min after a restart, and at every Prometheus start. Present both Unknown variants as a trade-off; neither is free.
- **A28 (level is decided on the value path; fuzzer tier B, 12 Oct).** For a key a and loss X, the level uses the support of a's **pre-threshold value path** only, i.e. the series that feed the compared value X(a).
  - If every scrape-produced series on that path is lost, the key's own evidence is gone: **L2** ("this target's own alert stops"), even when a gate, a vector threshold, a `scalar()`/function parameter or the scraper-synthetic `up` of the lost target survives.
  - L3 requires surviving support on the value path, or a gate/threshold whose own support is partly lost while the value persists (H2/H3 as before).
  - This replaces the §2.3 reading Surv(a, X) ≠ ∅ over all of Supp(a). Consequence: the fuzzer's 16,084 tier-B cases are L2, and the checker's L3 warnings on them are harmless over-approximations. No corpus classification changes.
- **A29 (a failed vector match is a filter; fuzzer N1).** An element that a one-to-one or `group_*` match removes because its partner is missing counts as removed by a filter below any enclosing aggregation. Hence `max(g + rate(x[1m]))`, with g only on the lost targets, is **L3 M-vanish** while x of other targets still reports. This is consistent with the V(i) decision for lazily created (sparse) counters.
- **A30 (scope of T2: the core fragment F_core; author decision, 12 Oct).**
  - T2 is stated and proved for F_core: the PromQL constructs that public alert rules actually use, chosen from corpus usage.
  - Rules with constructs outside F_core are `unsupported` by the checker, not warned.
  - Evidence for T2 on F_core: (i) the lemma discharge against the code; (ii) differential fuzzing with the real Prometheus engine as oracle until ≥ 1M F_core cases give 0 counterexamples.
  - The paper reports F_core's corpus coverage.

## §0d. Amendments from the S5 screening (13 Oct 2026; `literature/N3_NOVELTY_UPDATE.md` Addendum S5)

- **A31 (P6 / P6-ratio credit).** For BOUNDED per-object values, P6's certain-resolution conditions are Haas's deterministic confidence intervals (SSDBM 1997, DOI 10.1109/SSDM.1997.621151) used as a threshold test; our slot model is an m-table (Sundarmurthy et al., ICDT 2017). We claim:
  - the unbounded case and Corollary 6a;
  - min/max;
  - ratio Model I and B_o = 0;
  - empty-group / alert-lifecycle semantics.
  Credit Haas and m-tables where P6 is stated.
- **A32 (T3 scope).** T3 (silence is not end-of-evidence) is stated for LOSS, not delay. Under a known delay bound, concluding after the bound is sound (Cruz-Filipe et al. AMAI 2025, "Can't you answer while you wait?"; ICTAC 2022). Li et al. PVLDB 2008: a timer/heartbeat declaring progress after silence is the canonical example.
- **A33 (credits).** Extend A23 (the three-valued output) to AMAI'25 / ICTAC'22; add the H4 late-data credits (Li et al. PVLDB 2008; AMAI'25); extend A22 with Li et al. VLDB 2006 (punctuation/OOP).
