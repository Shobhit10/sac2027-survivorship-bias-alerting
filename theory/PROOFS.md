# Proofs for Paper S (v2, 12 Oct 2026)

- **Replaces:** `PROOFS_v1_superseded.md`.
- **Addresses:** `PROOFS_REVIEW_v1.md`, point by point (§0).
- **Definitions:** `FORMAL_MODEL.md` v2.1 (§0b amendments). Its canonical T1 table is replaced by §P1
  here.

**Assumptions, fixed for all results:**
- **A0:** finite values ≥ 0.
- **A0′:** division only with a finite, > 0 denominator.
- **S-key:** alert keys are independent of `$value`.
- **No `@` modifiers or subqueries** (outside F).
- **The loss events of §1.2,** with scraper-synthetic `up` handled explicitly.

---

## 0. Changes from v1

| # | Review point | v2 fix |
|---|---|---|
| 1 | Drain horizon not conservative | **W(e)** is defined recursively along recording-rule dependencies: it *sums* offsets, windows, lookback, `query_offset` and evaluation rounding (§L0). `@` is excluded. |
| 2 | Scrape failure: `up` 1→0 is not a deletion | Base transitions are split: **scrape-produced series are deleted; scraper-synthetic `up` gets a same-key update 1→0** (scrape failure) or is deleted (discovery removal). `up` selectors get dir = {↓} (§P1). |
| 3 | A prioritised `or` substitution changes values arbitrarily | `or` contributes {↑, ↓} when a branch substitution is possible; **substitute** is added to the formal dom (§P1). |
| 4 | dom not closed (`absent`, re-identify into an existing group) | Effects are parameterised by the parent's key. Re-identification = departure + arrival relative to that key. `absent(e)` gets *vanish* when e can become non-empty (§P1). |
| 5 | P4 assumed loss detection | New hypothesis **H-detect**, plus how to satisfy it under marker deletion vs the gap model (§P4). |
| 6 | P4 hypotheses incomplete; the "certain" claim is stronger than proved | Added **H-Q** (coverage), **H-prov** (exclusive identity provenance), **H-stable** (no silent shrink of Expected while the fault persists) and **H-align** (key/guard alignment). "Does not resolve at t" (P4) is separated from "every guarded resolution is certain" (**P4′**, proved via P6). |
| 7 | The P6 "iff" table lacked a slot model and empty semantics | **Slot model:** each expected identity has a known multiplicity bound of input slots per obligation. Empty-output branches are explicit. Bounded U, min with nothing observed, `max` with U ≤ θ, bounded avg, and filtered inputs are all handled (§P6). |
| 8 | "Weakest guard" overgeneralised | Restated as necessity over **any observation-based guard**, at slot level, conditioned on observed ¬cond, under the unbounded-value model. "Weakest" holds only in that model (§P6). |
| 9 | T2 obligations insufficient | Haz_F is restricted to **post-drain hazards**; drain-phase transients are reported empirically. Lemmas added for pooling/support soundness, key lineage, lifecycle correspondence and total unsupported classification (§T2). The arity is fixed: Haz_F(r, c, m). |
| 10 | P2 boundary cases; `==`/`!=` only necessary | Explicit boundary arguments; "truth-value change" (§P2). |
| 11 | Canonical table conflicts with A19 | `FORMAL_MODEL.md` T1 now points to §P1 here as canonical. |

---

## L0. Post-drain lemma (with a recursive horizon)

**Horizon.** For a selector node s with range w_s (w_s = 0 for instant selectors), offset o_s ≥ 0 and
lookback λ:

```
h(s) = o_s + max(w_s, λ)
```

For a recording-rule series R with expression e_R, evaluated at interval Δ_R and with query offset q_R:

```
h(R) = q_R + Δ_R + W(e_R)
```

The Δ_R term covers rounding to the next evaluation that writes R.

```
W(e) = max over selector nodes s in e of [ h(s), plus h(R) along the recording-rule chain that produced s's series ]
```

Along a chain the contributions **add**. For example, `r1 = max_over_time(x[10m])` read by
`r2 = max_over_time(r1[10m])` gives about 10m + Δ + 10m + λ_terms.

The alerting rule's own evaluation adds its query offset q_A and its Δ_A:

```
W*(rule) = q_A + Δ_A + W(e)
```

**Statement.** Let D′ be D after the loss of X at τ. For every evaluation time t > τ + W*(rule):

```
⟦e⟧(D′, t) = ⟦e⟧(D|_{E∖X} ⊎ U_X, t)
```

- U_X = `up{X}` with value 0 at all scrape times after τ (scrape failure); or ∅ (discovery removal, gap).

**Proof.** Induction along the evaluation dependency DAG (recording rules first).
- *Raw selectors.* For a series of an entity in X, every sample after τ is deleted. A selector at t
  reads samples in (t − o_s − max(w_s, λ), t − o_s], an interval after τ by the choice of t, so the
  series contributes nothing. Series of entities not in X are untouched. `up{X}` follows the event
  definition.
- *Recording-rule series R.* Its samples written at evaluation times > τ + h(R) are computed only from
  inputs already in their post-drain form, by induction. A consumer reading R at t > τ + h(consumer
  path) reads only such samples.
- *Operators.* Pointwise functions of their arguments at the same t.

∎

**Drain phase.** For τ < t ≤ τ + W*, no claim is made. Transient drain-phase resolutions are measured
empirically (RQ1, RQ4) and reported separately.

---

## L1. Lemma D (base cases; credit Razniewski–Nutt Thms 16–18, Arenas et al., Amsterdamer et al. Thm 3.3)

The v1 statement and proof are unchanged (the review confirmed them).

For finite multisets G′ ⊆ G of non-negative reals, with G′ ≠ ∅:
- sum, count and max do not increase;
- min does not decrease;
- avg, stddev and stdvar are unordered.

---

## P1. Compositional effect calculus (canonical; replaces FORMAL_MODEL T1 table)

**Effect of a node, relative to a parent key K.** eff_K(e) = (dir, dom), where:
- dir ⊆ {↑, ↓} covers persisting elements whose K-key is unchanged;
- dom ⊆ {vanish, appear, substitute}, relative to the parent's key K.

**Re-identification** (an element's K-key changes, e.g. a `group_left` included label changes) is
represented as **vanish from the old key + appear at the new key**. Every parent sees it as departure
plus arrival in the keys it cares about.

**Base transitions (post-drain, by L0):**

| Node | dir | dom |
|---|---|---|
| scrape-produced selector; range function of one | ∅ | {vanish} |
| **scraper-synthetic `up` selector, scrape-failure event** | **{↓}** (same-key 1→0) | ∅ |
| scraper-synthetic `up` selector, discovery removal | ∅ | {vanish} |
| scraper-synthetic `scrape_samples_scraped`, `scrape_samples_post_metric_relabeling`, `scrape_series_added`, scrape failure | {↓} (same key, to 0) | ∅ |
| scraper-synthetic `scrape_duration_seconds`, scrape failure | {↑, ↓} | ∅ |
| scraper-synthetic `scrape_body_size_bytes` (`extra_scrape_metrics: true`), scrape failure | {↓} (to 0; −1 when `body_size_limit` is exceeded, outside A0) | ∅ |
| scraper-synthetic `scrape_timeout_seconds`, `scrape_sample_limit` (`extra_scrape_metrics: true`), scrape failure | ∅ (unchanged) | ∅ |
| any scraper-synthetic selector, discovery removal or gap | ∅ | {vanish} |
| number literal, `time()`, `pi()`, `vector(s)` with s built from them | ∅ | ∅ (the same in every world) |
| reference to a recording rule R (expanded; its static labels set no label of I) | dir(e_R) | dom(e_R) (R's series are written at evaluation times after the drain, L0) |

**Rules:**

| e | dir | dom (relative to the parent key K) |
|---|---|---|
| filter e₁ ⋈ θ | dir(e₁) | dom(e₁) ∪ {vanish if a dir(e₁) move can leave the filter} ∪ {appear if a dir(e₁) move can enter it} |
| sum_G(e₁) | {↓ if vanish ∈ dom_G(e₁)} ∪ dir(e₁) ∪ {↑ if appear ∈ dom_G(e₁)} ∪ {↑, ↓ if substitute ∈ dom_G(e₁)} | {vanish} if all members can depart; {appear} if a member can arrive in an empty group |
| count_G(e₁) | {↓ if vanish} ∪ {↑ if appear} ∪ {↑, ↓ if substitute} | as for sum |
| max_G(e₁) | {↓ if vanish} ∪ dir(e₁) ∪ {↑ if appear} ∪ {↑, ↓ if substitute} | as for sum |
| min_G(e₁) | {↑ if vanish} ∪ dir(e₁) ∪ {↓ if appear} ∪ {↑, ↓ if substitute} | as for sum |
| avg / stddev / stdvar / histogram_quantile | {↑, ↓} if dom_G(e₁) ≠ ∅ or dir(e₁) ≠ ∅ | as for sum |
| e₁ + e₂, e₁ · e₂ | dir(e₁) ∪ dir(e₂) | dom(e₁) ∪ dom(e₂), each translated to K by the matching (one-to-one: a key vanishes if either side vanishes; group_left/right: changes of the "one" side re-identify the "many" side → vanish + appear) |
| e₁ − e₂, e₁ / e₂ | dir(e₁) ∪ flip(dir(e₂)) | as above |
| e₁ and e₂ | dir(e₁) | dom(e₁) ∪ {vanish if e₂'s matching key can vanish} ∪ {appear if e₂'s matching key can appear} |
| e₁ unless e₂ | dir(e₁) | dom(e₁) ∪ {appear if e₂'s matching key can vanish} ∪ {vanish if e₂'s matching key can appear} |
| **e₁ or e₂** (prioritised union) | dir(e₁) ∪ dir(e₂) ∪ **{↑, ↓} if substitute is possible** | dom(e₁) ∪ dom(e₂) ∪ **{substitute if e₁'s key can vanish while e₂ has that key}**; a key appears if e₁ has none and e₂'s appears |
| absent(e₁) | ∅ | {appear if e₁ can become empty} ∪ **{vanish if e₁ can become non-empty}** |

**Rules for the other operators retained in F_core** (added 13 Oct 2026 for the v1.4 discharge,
`T2_DISCHARGE.md` §12; G is the group key: the `by` labels, or all labels minus the `without` labels, or all
labels minus `le` for the histogram functions):

| e | dir | dom (relative to the parent key K) |
|---|---|---|
| group_G(e₁) | ∅ (the value is 1) | as for sum |
| histogram_fraction(l, u, e₁) (l, u constant) | {↑, ↓} if dom_G(e₁) ≠ ∅ or dir(e₁) ≠ ∅ (a bucket that leaves or joins the group moves the result either way) | as for sum |
| e₁ % e₂, e₁ ^ e₂, e₁ atan2 e₂ | {↑, ↓} if dir(e₁) ∪ dir(e₂) ≠ ∅ | as for e₁ + e₂ |
| e ∘ s, s ∘ e (s scalar built from constants and `time()`) | ∘ ∈ {+, ·} (s ≥ 0), or e − s, e / s (s > 0): dir(e); s − e, s / e: flip(dir(e)); e ^ s: dir(e) for s > 0, flip(dir(e)) for s < 0, ∅ for s = 0; s ^ e, %, atan2: {↑, ↓} if dir(e) ≠ ∅ | dom(e) |
| −e₁ (unary minus) | flip(dir(e₁)) | dom(e₁) (any non-trivial use leaves A0) |
| filter e₁ ⋈ e₂ (vector threshold) | dir(e₁) | dom(e₁) ∪ dom(e₂), translated by the matching ∪ {vanish if a move in dir(e₁) or flip(dir(e₂)) can leave the filter} ∪ {appear if one can enter it} |
| e₁ ⋈ bool θ (θ scalar or vector) | {↓ if a move in dir(e₁) (or flip(dir(θ))) can leave the condition} ∪ {↑ if one can enter it}; values in {0, 1} | dom(e₁) (and dom(θ) translated by the matching, as for e₁ + e₂) |
| **e₁ or e₂, reverse substitution** | the `or` row above, plus {↑, ↓} if a reverse substitution is possible | the `or` row above, plus {substitute if e₁'s key can **appear** while e₂ has that key}: e₁'s element replaces e₂'s value (e.g. e₁ = `a unless b`, `absent(…)`, or an `and` gate that opens) |
| e₁ or vector(c) (constant fallback) | dir(e₁) ∪ {↑, ↓} if e₁'s element with key {} can vanish | dom(e₁) ∪ {substitute at key {} if e₁'s element with key {} can vanish (M-fallback)} ∪ {vanish at key {} if e₁ can gain an element with key {}}; keys ≠ {} as in e₁ |
| vector(s) | ∅ | ∅ |
| absent_over_time(e₁[w]) | ∅ | as absent(e₁) (post-drain, L0 covers w) |
| element function f(e₁), non-decreasing: `ceil`, `floor`, `sqrt`, `exp`, `ln`, `log2`, `log10`, `sgn`, `sort`, `sort_desc`, `sort_by_label*`, and `round`, `clamp`, `clamp_min`, `clamp_max` with constant parameters | dir(e₁) | dom(e₁) |
| element function f(e₁), other: `abs`, trigonometric and hyperbolic functions, `deg`, `rad` | {↑, ↓} if dir(e₁) ≠ ∅ | dom(e₁) |
| time-of function (`hour`, `minute`, `month`, `year`, `day_of_*`, `days_in_month`) of e₁ | {↑, ↓} if dir(e₁) ≠ ∅ | dom(e₁) |
| timestamp(e₁) | ∅ (a surviving raw series has the same samples in both worlds; a computed element carries the evaluation time) | dom(e₁) |
| range function over a raw selector | base row | base row |
| **range function f(R[w]) over an expanded recording rule R** | `count_over_time`, `sum_over_time`, `max_over_time`: dir(e_R) ∪ {↓ if vanish ∈ dom(e_R)} ∪ {↑ if appear ∈ dom(e_R)} (the window holds fewer or more samples of R); `min_over_time`: dir(e_R) ∪ {↑ if vanish} ∪ {↓ if appear}; `present_over_time`: ∅; every other range function: {↑, ↓} if dir(e_R) ≠ ∅ or dom(e_R) ≠ ∅ | {vanish} if R's key can vanish (it is then missing at every evaluation of the window after τ + W*); {appear} if it can appear |

*Proof of the added rows.* Same induction. Constants and `time()` do not depend on D. `%`, `^` and `atan2`
are not monotone on ℝ≥0 in each argument, so any change may move the result either way. A `bool`
comparison maps a persisting element to 0 or 1; its value changes only when the condition changes. A reverse
substitution is the forward case with the roles swapped: the output keeps the key and takes the value of
the other branch. A histogram function is a function of the multiset of buckets in its group, like `avg`.
A time-of function reads its argument as a timestamp, which is not monotone in it. For f(R[w]), R's samples
after τ + h(R) are post-drain values (L0); the window of f holds the samples of R written at the
evaluations where R's key is present, so a vanish (appear) removes (adds) samples, which moves count, sum
and max down (up) and min the other way, and any other window function either way.

**Proposition 1.** Under A0, A0′, S-key and F, for every evaluation time after the drain (L0) and every
parent key K:
- every change of a persisting element's value has its direction in dir;
- every change of the key domain is in dom.

**Proof.** Induction over the expression tree with L0.
- *Base cases:* the three transition types above.
- *Aggregation G, as a multiset change.* The group after the loss is (G ∖ Dep) ∪ Chg ∪ Arr:
  - departures Dep are vanish or re-identified-away elements (↓ for sum/count/max and ↑ for min, by
    Lemma D);
  - changed elements Chg have their own dir;
  - arrivals Arr are appear or re-identified-in elements (↑ for sum/count/max, ↓ for min, since values
    ≥ 0);
  - a substitution is a value of unrelated origin (either direction).
  - The total change is a combination of these signs.
- *avg and the others.* By definition the rule gives {↑, ↓} whenever anything can change.
- *Arithmetic.* Monotonicity on ℝ≥0, plus the matching semantics.
- *Set operators, `or`, `absent`.* By their key semantics. In particular, absent(e₁) loses its output
  exactly when e₁ becomes non-empty. The review's example `absent(a unless b)`: deleting b makes
  `a unless b` non-empty, so `absent` vanishes; it is now covered.

∎

**Note.** The calculus is an over-approximation. It may report directions that never occur (e.g.
`sum(a)/sum(a)` is constant), but by P1 it never misses one.

---

## P2. Directionality (M-persist)

Assume a same-key, finite, persisting element of the top-level condition `c ⋈ θ`, post-drain.

| Comparator | Truth flips true → false (resolution) | Truth flips false → true |
|---|---|---|
| `>` | c ≤ θ after c > θ, so a strict decrease: requires ↓ ∈ dir(c) | requires ↑ ∈ dir(c) |
| `≥` | c < θ after c ≥ θ, so a strict decrease: requires ↓ ∈ dir(c) | requires ↑ |
| `<` / `≤` | symmetric: requires ↑ | requires ↓ |
| `==` / `!=` | requires c′ ≠ c, so **dir(c) ≠ ∅ is necessary** (not sufficient) | the same |

**Proof:** from P1. ∎

**Corollary (credited mapping, Lang et al. §4.1.1).** On persisting keys, `sum`/`count`/`max` over
unfiltered scrape-produced selectors, with `>` or `≥`, can only falsely resolve (Incomplete aspect).
`min > θ` can only falsely fire (Phantom aspect). Rules over `up` under scrape failure behave
differently, because `up` has dir = {↓}.

---

## P4. Safety of the guard at an evaluation (credit Levy Thm 5.1; Garg isFinal; Tucker punctuations; Razniewski–Nutt §7)

**Setting.**
- Key a; evidence obligations Q_a; oracle O giving Expected_a(t) (object identities).
- FreshObserved_{a,q}(t) ⊆ identities: the objects with a fresh observation for q at t.
- Suff_a(t) ⟺ O fresh at t ∧ ∀ q ∈ Q_a: Expected_a(t) ⊆ FreshObserved_{a,q}(t).
- The guarded rule resolves only at evaluations with Suff_a ∧ ¬cond_a.

**Hypotheses:**
- **H1, oracle:** O is unaffected by the loss and fresh at t.
- **H-Q, coverage:** Q_a contains every raw selector, recording-rule input, gate operand and
  matching/exclusion operand whose loss can affect key a (per Supp(a) on the filter-free expression,
  A1/A18).
- **H-exp:** every object that can contribute to Supp(a) in any world consistent with 𝓛 is in
  Expected_a(t).
- **H-prov, exclusive identity provenance:** an object's identity appears in FreshObserved_{a,q} only
  through series that object produced. No surviving or duplicate reporter can emit another object's
  identity.
- **H-stable:** Expected_a does not shrink at t unless O reports a positive membership change (an object
  terminated or descheduled); silence is never a membership change.
- **H-align:** the guard is evaluated per alert key a, with the same key alignment (full dynamic key,
  S-key).
- **H-detect:** for every loss event in 𝓛 that removes object o's evidence at τ, o leaves FreshObserved
  at or before the first evaluation at which the loss can change cond_a.
  - **Marker loss:** satisfied when FreshObserved is computed from same-epoch scrape success, e.g.
    `up == 1` in the current scrape cycle. `up` drops to 0 or goes stale at τ, while cond_a can change
    no earlier than τ.
  - **Gap loss** (no marker): not satisfied by instant freshness. A lost series stays selectable for up
    to λ while a `rate` over few samples may already have vanished. It is satisfied by a freshness bound
    shorter than the shortest range-function sample requirement, or by a release delay ≥ λ (the hold).

**P4 (no resolution while an expected object's evidence is lost).** Under H1, H-Q, H-exp, H-prov,
H-stable, H-align and H-detect: if the loss removes object o's evidence for some q ∈ Q_a and o
contributes to Supp(a), the guarded rule does not resolve a at any evaluation from the first one at
which the loss can affect cond_a, until o's evidence returns.

**Proof.**
1. By H-exp, o ∈ Expected_a.
2. By H-stable, o stays in Expected_a while the fault persists (silence is not a membership change).
3. By H-detect and H-prov, o ∉ FreshObserved_{a,q} from that evaluation on.
4. So Suff_a is false, and the guarded rule cannot resolve.

∎

**P4′ (every guarded resolution is certain relative to 𝓛).** Under P4's hypotheses plus the slot model
of §P6: if the guarded rule resolves a at t, then a is inactive at t in every world consistent with the
observations and 𝓛.

**Proof.**
1. At t, Suff_a holds, so by H-Q and H-prov every slot of every expected object is observed.
2. By H-exp, no other object can contribute.
3. So the observed inputs equal the inputs of every consistent world, post-drain (L0).
4. cond_a is false on them, so a is inactive in every such world.

∎

---

## P5. Liveness and Corollary 3

- **P5:** as in v1, plus H1/H-detect for the returning evidence. When every expected slot is fresh and
  healthy for M consecutive evaluations, the hold variant resolves at the M-th, and the basic variant at
  the first.
- **Corollary 3** (credit ACT00 Thm 1): unchanged.

---

## P6. Requirements for certain resolution, per aggregate (slot model)

**Slot model.**
- For key a and obligation q, each expected object o has a known, finite set of input slots S_{o,q}
  (the label-distinct series it can expose for q), bounded by a multiplicity k_{o,q}.
- Missing slots: MS_a = ∪_{o,q} (S_{o,q} ∖ observed slots).
- Each missing slot's value lies in [0, U], with U ∈ (0, ∞].
- A missing slot may be **mandatory** (it exists in the true world) or **optional** (it may not exist);
  both cases are given.
- **PromQL empty semantics:** an aggregate over an empty group produces **no output**, so the condition
  is inactive.

**Assumptions for the table.**
- Top-level condition `agg(e) > θ`, with e unfiltered and over scrape-produced slots.
- Observed values v_1..v_n (n may be 0).
- m = |MS_a| missing slots.
- Certain resolution ⟺ in every consistent world, either the group is empty or agg ≤ θ.

| Aggregate | Certain resolution iff (mandatory missing slots) | Optional missing slots (worlds may omit them) |
|---|---|---|
| **sum** | Σv + m·U ≤ θ; with U = ∞: **m = 0** ∧ Σv ≤ θ | the same (the worst case includes them) |
| **count** | n + m ≤ θ | the same |
| **max** | max(v ∪ {U if m > 0}) ≤ θ; with U > θ: **m = 0** ∧ max v ≤ θ; with U ≤ θ, no completeness needed | the same |
| **min** | **n ≥ 1** ∧ min v ≤ θ (adding slots cannot raise a min); if n = 0 and m > 0: certain only if U ≤ θ | with n = 0 the world may be empty (inactive), so certain iff U ≤ θ |
| **avg** | sup over worlds of (Σv + Σ missing)/(n + m) ≤ θ; with U = ∞ and m > 0 the sup is ∞, so **m = 0** ∧ avg v ≤ θ; with bounded U: (Σv + m·U)/(n + m) ≤ θ | optional slots: the max over subsets of missing slots included at value U; since U > avg raises the average, include all if U > θ |

**Filtered arguments** (`agg(x ⋈ φ)`): a missing slot may or may not pass the filter in some world, so
treat its membership as optional with value range [0, U] ∩ {v ⋈ φ}. For example, `count(x == 0) > θ`
needs n_pass + m ≤ θ when missing slots can be 0.

**Proof.** In each row, certain resolution is "sup over consistent worlds of agg ≤ θ, or the group is
empty". The sup is computed from Lemma D and the stated bounds. The min row uses that adding elements
cannot raise a min; its n = 0 case needs a missing slot to be ≤ θ, which holds iff U ≤ θ. ∎

**Corollary 6a (necessity; "weakest" in the unbounded model).**
- Assume U = ∞ and an observation in which cond is false on the observed slots.
- Then *any* guard that is a function of the observations, and that allows resolution while some slot
  of an aggregate of sum, max (U > θ) or avg is missing, is unsound: some consistent world has that
  slot at a value making cond true.
- So every sound guard must imply **slot-level** completeness, ∀ q: S_{o,q} observed for all
  o ∈ Expected_a.
- The identity guard, *evaluated at slot level* (FreshObserved counted per slot, H-prov), is therefore
  the weakest sound guard **in this model**.
- With bounded U, or for count and min, weaker exact guards exist (rows above).
- Object-level inclusion without slot completeness is not sufficient. This is why H-Q, H-prov and the
  slot-level FreshObserved are required.

**Credit.** Certain-answer reasoning (Razniewski–Nutt; AU-DB bounds; Arenas range semantics). The
per-aggregate table under PromQL empty semantics, and the necessity of slot completeness for alert
resolution, are ours.

---

## T2. Checker soundness (post-drain)

**Definition (Haz_F(r, c, m)).** There exist D, an evaluation history, a key a firing at τ that stays
firing under the control, a loss X at τ (level L3, or L1 with m = M-fallback), and an evaluation
t > τ + W*(r) at which a is resolved under D′, via a path of class c and manifestation m.
- Drain-phase-only resolutions that are re-fired post-drain are excluded from Haz_F. They are measured
  empirically as **transients**.

**Theorem.** Haz_F(r, c, m) ⇒ (c, m) ∈ Warn(r), for r ∈ F.

**Lemmas to discharge:**
1. **Pooling and support soundness.** For each node, the checker's `pooled` flag and support scope
   over-approximate the set of targets that can contribute to any output key, under the declared
   identity labels, for all databases. This includes vector matching on non-entity labels (the D45 fix).
2. **Effect soundness.** The checker's transfer functions over-approximate P1's eff_K (one lemma per
   operator; v1.1 implementation lines cited).
3. **Key lineage.** The checker maps expression output keys to alert keys exactly as `alerting.go`
   (lines 433–440) does under S-key.
4. **Lifecycle correspondence** (`alerting.go` lines 487–523). If the expression stops returning key a
   at evaluation t, then a resolves at the first evaluation t′ ≥ t with t′ − KeepFiringSince ≥ κ,
   provided a stays absent (κ = 0: t′ = t). A post-drain absence that persists therefore implies
   resolution.
5. **Total unsupported classification.** Every rule containing a node outside F, or a non-expandable
   recording rule, or value-templated labels, is classified `unsupported`; none is classified L2-only
   or deletion-safe.
6. **Path lemma.** If Haz_F holds, some path from a pooled node to the top-level condition (or a gate)
   has a composed effect containing the resolving direction (M-persist) or vanish (M-vanish), or a
   substitute at the top (M-fallback). Induction with P1 and P2.

**Proof of the theorem.** Lemmas 1 + 2 + 6 say the checker sees the path with its effect; lemma 3 maps it
to the key; lemma 4 turns post-drain absence into resolution; lemma 5 covers the excluded nodes. ∎

**Status (13 Oct 2026, final).** Lemmas 3–4 are proved from the source here. Lemmas 1, 2, 5 and 6 are
discharged against the frozen checker v1.5 on the core fragment F_core in `T2_DISCHARGE.md` §12: one row per
F_core construct and per decision D83–D112, each with `file:line` in the files hashed in
`checker/FROZEN_v1.5.txt` (hashes verified; the first pass used `FROZEN_v1.4.txt`).
- **Verdict on v1.5: lemmas 1, 2, 5 and 6 CLOSED.** Hypotheses: C1a, C1b, C2, C3, C3′, C4 and H-event. S-key is
  part of F_core; L0 is part of Haz (t > τ + W*). H-pres is not needed. On the frozen v1.4, lemma 6 was GAP
  (holdout 1's ceH02, `T2_DISCHARGE.md` §12.8: XC1 tested the inherited `pooled` flag); v1.5's XC2 fixes it
  (0 corpus changes).
- **Statement:** `T2_DISCHARGE.md` §11.3, for the abstract checker A_core (this section's calculus P1 with the
  path rules above). Definitions (§11.2): the value-path level A28 (support = filter-free potential lineage of
  the pre-threshold expression, consistent with A29), the manifestations (M-persist includes a gate or matching
  conjunct that closes while the value persists), and the classes H2/H3 by the attribution walk of
  `FROZEN_v1.4.txt`.
- **Python conformance** is supported by the manual discharge, the regression tests (853 passed) and
  differential fuzzing (final campaign: 1,000,000 F_core cases, 0 counterexamples; pre-registered holdout 1:
  1,000,000 cases, 2 counterexamples, ceH02 above and ceH01, which is L2 under the formal support scope). The
  regression suite on v1.5: 877 passed. This is evidence, not a proof.
- **History.** v1.1: 13 gaps (§1–§9); v1.2: 12 gaps K1–K12 (§10); pre-freeze v1.4: GAP-H (histogram functions
  ignored bucket membership changes) and GAP-S2 (three scraper-synthetic names missing), both with promtool
  counterexamples, both closed before the freeze (D103 exclusion `hist_arg:gated`, D104 fix).
- **P1** has a row for every operator retained in F_core (added 13 Oct: scrape_* base rows, constants, recorded
  series, `group`, `histogram_fraction`, `%`, `^`, `atan2`, scalar operands, unary minus, vector thresholds, `bool`,
  reverse `or` substitution, constant fallbacks, `vector`, `absent_over_time`, element, time-of and `timestamp`
  functions, and range functions over expanded recording rules).

---

## P6-ratio. Certain resolution for ratios of sums over fate-shared slots

**Setting.** Key a. Condition `A / B > θ` with θ ≥ 0, where A = sum of the numerator series and B = sum
of the denominator series, over the same slot set. Example:
`sum(rate(errors_total[5m])) / sum(rate(requests_total[5m])) > θ`.
- **Fate-shared slots.** Slot j is one object's pair (a_j, b_j). It is observed or missing as a whole:
  both series come from the same scrape (H-prov, P4).
- **Observed:** n slots, A_o = Σ a_i, B_o = Σ b_i. Write R_o = A_o / B_o when B_o > 0.
- **Missing:** m slots with unknown (x_j, y_j). Write X = Σ x_j, Y = Σ y_j.
- **True ratio** in a consistent world: R* = (A_o + X) / (B_o + Y).
- **Value models** for a missing slot, with U ∈ (0, ∞]:
  - **Model I** (independent): x_j ∈ [0, U] and y_j ∈ [0, U].
  - **Model D_ρ** (per-slot ratio bound ρ ≥ 0): y_j ∈ [0, U] and 0 ≤ x_j ≤ ρ · y_j.
  - **Domination** is D_1: errors ≤ requests on every object.
- **Optional slots** (the object may have no series) are the case x_j = y_j = 0. It lies inside both
  models, so the results below hold for mandatory and optional slots alike.
- **PromQL semantics.** The output exists only if both sums' groups are non-empty. A/0 is +Inf if A > 0
  (fires) and NaN if A = 0 (`NaN > θ` is false: inactive). A0′ asks for B > 0.
- **Certain resolution** (A5, P6): in every consistent world, the output is absent or R* ≤ θ.

**Lemma R (mediant).** If B_o > 0 and Y > 0, then R* = w·R_o + (1 − w)·(X / Y) with
w = B_o / (B_o + Y) ∈ (0, 1). So R* lies between R_o and the missing slots' own ratio X / Y.

*Proof.* Expand: w·A_o/B_o + (1 − w)·X/Y = (A_o + X)/(B_o + Y). ∎

**Proposition P6-ratio.** Assume B_o > 0.

| Model | sup R* over consistent worlds | Certain resolution of `A/B > θ` iff |
|---|---|---|
| I, U < ∞ | (A_o + mU) / B_o, attained | A_o + mU ≤ θ · B_o |
| I, U = ∞ | ∞ if m > 0 | **m = 0** ∧ R_o ≤ θ |
| D_ρ, U < ∞ | R_o if ρ ≤ R_o; else (A_o + ρmU) / (B_o + mU), attained | R_o ≤ θ ∧ mU(ρ − θ) ≤ θB_o − A_o |
| D_ρ, U = ∞, m > 0 | R_o if ρ ≤ R_o; else ρ, not attained | R_o ≤ θ ∧ (ρ ≤ θ) |
| D_1, θ < 1, U < ∞ | as D_ρ with ρ = 1 | R_o ≤ θ ∧ mU(1 − θ) ≤ θB_o − A_o |
| D_1, θ < 1, U = ∞ | 1 if m > 0, not attained | **m = 0** ∧ R_o ≤ θ |
| D_1, θ ≥ 1 | ≤ 1 | always (the condition can never hold) |

**Case B_o = 0** (no observed denominator mass, e.g. n = 0 or no traffic).
- With m = 0: the output is absent, NaN (inactive), or +Inf (fires; Model I only, A_o > 0).
- With m > 0, Model I: a world with Y = 0 < X gives +Inf. Never certain.
- With m > 0, Model D_ρ: R* = X / Y ≤ ρ, or NaN when Y = 0. Certain iff ρ ≤ θ.

*Proof.*
1. R* increases in X and decreases in Y. All x_j and y_j range independently over their intervals, so
   (X, Y) ranges over the sums of the per-slot ranges.
2. **Model I.** The sup is at X = mU, Y = 0 (every missing slot at (U, 0)). It is finite and attained
   iff U < ∞ or m = 0. Certain resolution ⟺ sup ≤ θ.
3. **Model D_ρ.** For fixed Y, the largest X is ρY (slots at (ρy_j, y_j)). So
   R* ≤ g(Y) = (A_o + ρY)/(B_o + Y), with equality reachable. Then
   g′(Y) = (ρB_o − A_o)/(B_o + Y)², whose sign is the sign of ρ − R_o.
   - If ρ ≤ R_o, g is non-increasing, and the sup is g(0) = R_o (missing slots at (0, 0)).
   - If ρ > R_o, g is increasing on [0, mU]. The sup is g(mU) when U < ∞ (slots at (ρU, U)); it is
     lim g = ρ when U = ∞, not attained.
4. **Condition for D_ρ.** If ρ > R_o, then g(mU) ≤ θ ⟺ A_o + ρmU ≤ θB_o + θmU ⟺ mU(ρ − θ) ≤ θB_o − A_o.
   If ρ ≤ R_o, the sup is R_o, and R_o ≤ θ implies the same inequality, since then its left side is
   ≤ 0 ≤ its right side. The conjunct R_o ≤ θ is needed because a slot at (0, 0) is always possible.
5. **D_1** is ρ = 1. With θ ≥ 1, every world has R* ≤ 1 ≤ θ by Lemma R.
6. **B_o = 0.** R* = X / Y. Under D_ρ, X ≤ ρY. Under Model I, X > 0 = Y is possible.
7. **Empty output.** A world in which the numerator group is empty (no error series at all) has no
   output. It is inactive and does not affect the sup.

∎

**Check against P6.** `avg` is a ratio whose denominator slots are fixed at 1 per mandatory slot and
whose numerator is x_j ∈ [0, U]. With Y = m fixed, the sup is (A_o + mU)/(n + m), which is the P6 avg
row. A known lower bound y_j ≥ L > 0 changes only the case ρ ≤ R_o (sup g(mL) ≤ R_o).

**Corollary R1 (necessity of slot completeness for error ratios).**
- Assume D_1, U = ∞, θ < 1, and an observation with R_o ≤ θ and some slot missing.
- The world that puts the missing slot at (y, y) with y > (θB_o − A_o)/(1 − θ) has R* > θ.
- So any observation-based guard that allows resolution while a slot is missing is unsound, as in
  Corollary 6a for sum. Domination caps R* at 1. It does not remove the completeness requirement.

**Corollary R2 (what the guard must observe).**
- With fate-shared slots, a fresh denominator series of object o certifies o's numerator slot. Either
  o's error series is in the same scrape, or it does not exist, and then its contribution is 0.
- So the slot-level guard of P4/P6 needs completeness of the **denominator** slots of every expected
  object, plus H-prov and same-epoch freshness (H-detect).
- Caveat: a lazily created error counter contributes to `rate` only from its second sample, which is a
  transient of one scrape interval.

**What this means for typical error-ratio alerts**
(`sum(rate(errors[5m])) / sum(rate(requests[5m])) > θ`, θ ∈ (0, 1)).
1. Domination holds (errors ≤ requests per object), and there is no a priori bound on a rate (U = ∞).
   So certain resolution needs every expected object's request series (m = 0) and R_o ≤ θ.
2. A missing object cannot be assumed to have a low error ratio. Silence and failure are fate-shared,
   so the failing object is the likely silent one, and ρ = 1 is the honest bound. Only a proof that a
   silent object's own ratio is ≤ θ (ρ ≤ θ) would allow resolution without completeness.
3. With a per-object capacity bound U (e.g. a rate limit), a guard may tolerate
   m ≤ (θB_o − A_o) / ((1 − θ)U) missing objects. Example: θ = 0.05, B_o = 1000 req/s, A_o = 10 req/s,
   U = 100 req/s gives m ≤ 0.42, so none. With U = 10 req/s it gives m ≤ 4.2, so four. Without
   domination (Model I) the bound is (θB_o − A_o)/U. Domination gains only the factor 1/(1 − θ).
4. **Lazily created error series** (DECISIONS D21). When the only error-reporting objects are lost, the
   numerator group becomes empty and the alert loses its output (M-vanish; `T2_DISCHARGE.md` §6). That
   "inactive" is certain only if no denominator slot is missing (m = 0).
5. **The inverse SLO form** `success / total < θ` (success ≤ total per object) needs inf R* ≥ θ. The
   inf is A_o / (B_o + mU), which tends to 0 as U → ∞, so it also needs m = 0.

**Credit.** Mediant bounds are elementary. Plain interval arithmetic on two independently bounded sums
gives Model I. The fate-shared slot coupling, the per-slot ratio bound ρ and the PromQL empty/NaN cases
are ours.

---

## Open items

1. ~~Discharge T2 lemmas 1, 2 and 5 against checker v1.1, citing code.~~ **Closed (13 Oct 2026)** for the frozen
   checker v1.5 on F_core: `T2_DISCHARGE.md` §12 (lemmas 1, 2, 5 and 6 CLOSED; holdout 1's ceH02 on v1.4 in §12.8,
   fixed by XC2; earlier rounds in §1–§10).
   - Next: holdout 2 against the frozen v1.5 (`checker/fuzz/HOLDOUT2_PREREG.md`), on the author's go-ahead.
   - The gaps of the pre-freeze code (GAP-H, GAP-S2) have tests in `checker/_discharge_tests/gaps_v14.py` and
     were closed before the freeze.
   - The theorem statement, hypotheses and paper text are in `T2_DISCHARGE.md` §11.2–§11.4.
2. ~~P6 for ratios of sums sharing slots.~~ **Closed:** see §P6-ratio above.
3. A third independent review after items 1–2 (and after the K fixes or the narrowed T2). **Done (13 Oct
   2026):** NOT READY; its findings on T2 are addressed in `T2_DISCHARGE.md` §11–§12 and in P1 above.
