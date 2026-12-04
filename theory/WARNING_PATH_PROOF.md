# WARNING_PATH_PROOF — the abstract checker A_core, its warning/path algorithm, and the complete proof of Theorem 2

Task G-formal, review gaps #3 and #6 of an internal review round. Definitions not
repeated here are in `FORMAL_MODEL_v2.md` (FM2) and `PROOFS_v2.md` (P2). The reference implementation of this document
is `acore.py`; its freeze hash is in `FREEZE_ACORE.txt`. Nothing below is justified "by construction": every rule has a
semantic statement (its concretisation) and a proof that it preserves that statement.

**What is proved.** Theorem 2 for the abstract checker A_core defined in §D–§W. **What is not proved.** That the
frozen Python checker v1.5 implements A_core. §C maps every rule to the frozen code and §R (with `REPORT.md`) gives the
measured conformance, including the divergences.

---

## §1. Concrete setting

**C1.1 Executions.** An execution is ξ = (D, X, τ) satisfying the hypotheses of FM2 §5 (C1a, C1b, C2, C3, C3′, C4,
H-event). D′ = L(X, τ)(D). Fix an evaluation time t > τ + W*(r) (post-drain). By the post-drain lemma (P2 §L0), every
sub-expression n of the expanded rule r evaluates in D′ at t exactly as in D|_{E∖X} ⊎ U_X, where U_X is the set of
scraper-synthetic series of X with their failure values under a scrape failure and ∅ otherwise (FM2 §1.2).

**C1.2 Node semantics.** For a node n, ⟦n⟧ and ⟦n⟧′ are its outputs at t in D and D′: finite maps from label sets
(keys) to values, or a scalar. By C3 every value is finite and ≥ 0; by C3′ every divisor is > 0. For a key k:
- *persists* if k ∈ ⟦n⟧ ∩ ⟦n⟧′; it *changes up/down* if the values differ;
- *vanishes* if k ∈ ⟦n⟧ ∖ ⟦n⟧′; *appears* if k ∈ ⟦n⟧′ ∖ ⟦n⟧.

**C1.3 Lemma S (stability of raw series).** Let s be a series selected by r and T = ent(s).
(a) If T ∉ X, s has the same samples in D and D′ (the loss touches only X).
(b) If T ∈ X and s is scrape-produced, s contributes nothing in D′ at t.
(c) If T ∈ X and s is scraper-synthetic: under discovery removal or a gap, as (b); under a scrape failure, s is
present with its failure value (`up` = 0; `scrape_samples_*`, `scrape_series_added`, `scrape_body_size_bytes` = 0;
`scrape_duration_seconds` any; `scrape_timeout_seconds`, `scrape_sample_limit` unchanged).
*Proof.* P2 §L0 (post-drain) and FM2 §1.2 (the three events), for the one event type of H-event. ∎

**C1.4 Own lineage, owner, VSupp.** The *filter-free lineage* VSupp_n(k) of key k at node n is A18/A28's filter-free
potential lineage (FM2 §2.1, read at n): filters pass their operand, `and`/`unless` contribute their left operand, a
vector match is read as an outer join (both sides), `absent(X)` contributes all of X. The *own lineage* of k is the
part of VSupp_n(k) that carries k's label values for every label of ids(n) (defined in §D). If ℓ ∈ ids(n) ∖ N, the
*owner* of k is the target that exports the selected series with ℓ = k(ℓ); by C1b it is unique (FM2 §5).

**C1.5 Lemma O (owner stability).** If k has an owner T ∉ X, every series of k's own lineage is unchanged in D′ (Lemma
S(a)). If T ∈ X and the event is a removal or a gap, every series of k's own lineage is absent in D′ (Lemma S(b, c)).
*Proof.* By C1b all series with ℓ = k(ℓ) belong to T; apply Lemma S. ∎

**C1.6 The key of an alert and A34.** For a firing key a, κ₀(a) holds iff the rule's output node carries a pinning
identity label (ids(root) ∖ N ≠ ∅, §D) — then a's owner T_a exists — and Own(a, X) is false, i.e. T_a ∉ X. Under the
v2 level definition (FM2 §2.3, A34) every L3 hazard of a pinned key has T_a ∉ X.

---

## §D. The abstract domain

**D1. Components.** For every node n, α(n) is the tuple below. The right column is the concretisation γ: the property
that every admissible execution ξ satisfies at every post-drain t. "Elements" are the keys of ⟦n⟧ and ⟦n⟧′; a
*telemetry* element is one whose lineage contains a selected series (not only constants).

| Component | Domain | γ: in every execution |
|---|---|---|
| const | 𝔹 | true ⇒ ⟦n⟧ = ⟦n⟧′ (no selector below n) |
| ∅ (empty) | 𝔹 | true ⇒ ⟦n⟧ = ⟦n⟧′ = ∅ |
| ids | ⊆ I | every telemetry element carries every ℓ ∈ ids with a non-empty value taken from a selected series of its own lineage |
| sig | ⊆ labels, or ⊤ | if sig ≠ ⊤, every element's label names are ⊆ sig (a syntactic upper bound, recording rules expanded) |
| δ | ⊆ {↑, ↓} | a persisting key changes only in a direction in δ |
| ν | 𝔹 | false ⇒ a vanishing key k is either pinned with its owner in X, or unpinned with every scrape-produced series of VSupp_n(k) lost |
| νS | 𝔹 | false ⇒ a vanishing key has every scrape-produced series of VSupp_n(k) lost |
| ω | 𝔹 | false ⇒ no key vanishes unless ν's condition allows it (a vanish is never a whole-own-lineage loss) |
| φ | 𝔹 | false ⇒ in each world, a key whose filter-free lineage has a present series is output (no static filtering) |
| ap | 𝔹 | false ⇒ no key appears |
| lo | ℝ≥0 × 𝔹 | every value is ≥ lo (> lo if strict), in both worlds |
| β | 𝔹 | true ⇒ every value is 0 or 1 and the only change is 1 → 0 |
| η, η! | 𝔹 | η false ⇒ every element is telemetry; η! true ⇒ the label-less constant element of an `or vector(c)` is present in both worlds |
| mf, mfv | 𝔹, ℝ or ⊤ | mf false ⇒ no key of ⟦n⟧′ exists only through an `or` substitute or constant fallback reached without an aggregation (D78); mfv = c ⇒ such a key has value c |

Derived: pinned(n) ⇔ ¬const ∧ ids ∖ N ≠ ∅. vanishable(n, κ) := ν if κ, else ν ∨ ω.

**D2. Order and join.** α ⊑ α′ iff ids ⊇ ids′, sig ⊆ sig′ (⊤ top), δ ⊆ δ′, each of ν, νS, ω, φ, ap, η, mf is ≤ (false
< true), lo ≥ lo′, and each of const, ∅, β, η! is ≥ (true < false), mfv = mfv′ or mfv′ = ⊤. Every component is a finite
lattice or the interval order on bounds, so ⊑ is a partial order with a join (componentwise ∩ for ids, ∪/∨ for the
"may" components, ∧ for the "must" components, min for lo). γ is monotone: a larger value claims less, so
α ⊑ α′ and ξ ⊨ γ(α) imply ξ ⊨ γ(α′). The join is used for recording rules with several definitions (T-REC).

**D3. Lemma D-sound (the induction to prove).** For every node n of an F_core rule and every execution ξ:
ξ ⊨ γ(α(n)), where α(n) is computed bottom-up by the transfer rules of §T. The proof is one case per rule (§T), each
assuming the lemma for the children.

**D4. Helper predicates (all syntactic).**
- MK(n): the match key of a binary operator: L for `on(L)`; all labels except L for `ignoring(L)`; all labels by default.
- pinnedMatch(n) ⇔ (MK(n) ∩ ids(lhs) ∩ ids(rhs)) ∖ N ≠ ∅: both sides' matching elements share a pinning value, so by
  C1b they have the same owner.
- carrier/partner: the "many" side (lhs; rhs for `group_right`) and the other side.
- neverMatch(n): some ℓ ∈ MK(n) ∩ I lies in ids of one side with η false and outside sig of the other side.
  *Lemma.* neverMatch(n) ⇒ no pair of elements matches in either world (one side's ℓ is non-empty, the other's is
  absent). ∎
- teleNever(n, x): the telemetry elements of side x carry ℓ ∈ (ids(x) ∩ MK) ∖ sig(other side): they never match;
  only constant elements of x can match.
- covers(n, A, B) (R4): A and B each read one selected raw series family (the same name and matchers); B is unfiltered
  (φ, ν, νS false), has no fallback and no `absent`; B's window (offset, range; the lookback λ for an instant selector)
  contains A's window and B needs no more samples than A (2 for rate/irate/increase/delta/idelta/deriv/predict_linear,
  else 1); and B's key labels lie inside MK and are carried by A. *Lemma.* covers ⇒ in each world, whenever A outputs
  a key, B outputs the matching key. *Proof.* A's element has a series s in its own lineage with enough samples in A's
  window; the same samples lie in B's window (containment) and satisfy B's sample requirement; B is unfiltered, so the
  group of B whose key is s's projection on B's key labels exists; that key matches A's element on MK. ∎

---

## §T. Transfer functions and their preservation proofs

Notation: a, b are the children's values (lhs, rhs); v is the vector operand and c the constant scalar of a
vector–scalar operator; C, P are carrier and partner; leave(⋈) is the direction that makes a satisfied `v ⋈ c` false
(↓ for `>`/`>=`, ↑ for `<`/`<=`, either for `==`/`!=`), enter(⋈) the opposite. leaveOK(⋈, δ, lo, c, β) is true iff
that direction is in δ and, for `>` (`>=`), lo allows a value ≤ c (< c); with β and c ∈ {0, 1}, `== 1` and `!= 0`
can only be left and `== 0` and `!= 1` only entered. Components not listed are copied from the vector child.

**T-EMPTY (applied first).** An operator whose required operand is ∅ is ∅; `or` returns the other branch; `unless`
with an ∅ right side returns its left side; `absent(∅)` is the constant 1. An ∅ value has ids = I (vacuous: the
bottom for ids). *Proof.* PromQL outputs nothing without a required operand element (`resultMetric` needs a match; an
aggregation needs a member; an element function needs an element). A node with sig = {} has nolab.

**Common facts.** (F1) Under C3 every value is ≥ 0, so +, ·, sum, max are non-decreasing in each argument; − and /
are non-decreasing in the left and non-increasing in the right argument (C3′ for /). (F2) Lemma S: a change at a node
needs a change of a selected series below it. (F3) By C1b and Lemma O, a pinned key whose owner survives has an
unchanged own lineage; any change of it comes from a partner, a gate or a pooled member, i.e. from the children's
δ, ν, ap.

| Rule | Construct | Abstract value | Preservation proof |
|---|---|---|---|
| **T-SEL** | scrape-produced selector; range function over one | ids = I, sig = ⊤, δ = ∅, ν = νS = φ = ap = false, ω = true, lo = 0 | Lemma S: a key persists unchanged (owner ∉ X) or vanishes with its whole own lineage (owner ∈ X); nothing appears post-drain. ids: C1a. lo: C3. A range function over a raw selector is a per-series function of the same samples: same argument. |
| **T-SYN** | ~~scraper-synthetic selector, if the rule also reads a scrape-produced selector (else T-SEL)~~ **superseded by v2c (`SYN_REPAIR.md` §2): every scraper-synthetic selector, in every rule** | T-SEL plus δ = {↓} for `up`, `scrape_samples_*`, `scrape_series_added`, `scrape_body_size_bytes`; δ = {↑, ↓} for `scrape_duration_seconds`, `scrape_timeout_seconds`, `scrape_sample_limit`; β for `up` | Lemma S, per event: unchanged (T ∉ X); absent with its owner in X (removal, gap); persisting with its failure value (scrape failure: 0 for the first group, a decrease or no change by C3; `up` ∈ {0, 1}: β; unchanged or arbitrary for the third). ids: C1a′ (FM2 §5). *The frozen text's fallback to T-SEL made D-sound false for synthetic-only rules (review R1 §2.3); its claim "no execution is a hazard" was also false for L1/M-fallback hazards (`SYN_REPAIR.md` §3, R1, R2).* |
| **T-REC** | recording-rule reference (expanded) | join of the definitions' values; ids minus their static labels | C2 gives all definitions that can write a selected series; R's series at t are the definitions' outputs at the last evaluation (post-drain, P2 §L0) with the static labels set (F_core: none in I). Join: D2. |
| **T-RANGE-REC** | f(R[w]) over a recorded R | ids, ν, νS, φ, ap of R; pw_v := ν(R) if pinned(R), else ν ∨ ω of R; pw_a := ap(R). δ: count_over_time {↓ if pw_v, ↑ if pw_a}; sum/max_over_time δ(R) ∪ the same; min_over_time δ(R) ∪ {↑ if pw_v, ↓ if pw_a}; present_over_time ∅; others {↑, ↓} if δ(R) ≠ ∅ ∨ pw_v ∨ pw_a | The window holds R's samples at the evaluations in (t − w, t]. A persisting f-element changes only by a change of R's sample values (δ(R), with the function's monotonicity) or by R's key being absent (present) at some but not all window evaluations: fewer samples lower count/sum/max and raise min, more samples the reverse. A pinned R-key whose owner is lost is absent at every post-drain evaluation, so a partial-window vanish needs a foreign vanish: ν(R). The f-element vanishes iff R's key is absent at all window evaluations: ν, νS of R. |
| **T-AGG** | sum, count, max, min, avg, stddev, stdvar, group; by L / without L / none | ids = L ∩ ids(a) / ids(a) ∖ L / ∅; pin := pinned(agg); mv := ν(a) if pin else ν ∨ ω of a; ma := ap(a). δ: sum δ(a) ∪ {↓ if mv, ↑ if ma}; count {↓ mv, ↑ ma}; max δ(a) ∪ {↓ mv, ↑ ma}; min δ(a) ∪ {↑ mv, ↓ ma}; avg, stddev, stdvar {↑, ↓} if δ(a) ≠ ∅ ∨ mv ∨ ma; group ∅. ν = ν(a) if pin else νS(a) ∨ (φ(a) ∧ ω(a)); νS = νS(a) ∨ (φ(a) ∧ ω(a)) ∨ ν; φ, ap, ω of a; if η!(a) and the grouping is none or `by ()`: ν = νS = ω = false. lo: count, group 1; stddev, stdvar 0; else lo(a) | After the loss the group is (G ∖ Dep) ∪ Chg ∪ Arr (P2 §P1). Departures lower sum, count, max and raise min (Lemma D, C3); arrivals do the reverse; changed members move sum, max, min in their own direction; avg, stddev, stdvar are unordered. A pinned group with owner T: by C1b every member carries T's pinning value; if T ∉ X a member departs only by a foreign vanish (ν(a)); if T ∈ X the whole group is own-lost (no change of a persisting group). An unpinned group can lose a member to that member's own loss while another member persists (ν ∨ ω). ν: an unpinned group vanishes while some VSupp series survives only if a member vanished partially (νS) or a filtered-out lineage series survives while every passing member is lost (φ ∧ ω). η!: the constant member keeps the single group alive. ids, sig: PromQL keeps the `by` labels and drops the `without` labels. |
| **T-VS-ARITH** | v ∘ c, c ∘ v, ∘ ∈ {+ − * / % ^ atan2} | δ: v + c, c + v, v − c, v · c (c > 0), v / c: δ(v); c − v, c / v: flip δ(v); v · 0, 0 / v: ∅; v ^ c: δ(v) for c > 0, ∅ for c = 0; c ^ v, %, atan2, unknown-sign cases: {↑, ↓} if δ(v) ≠ ∅; lo: lo(v) + c, lo(v) · c, lo(v) / c, else 0 | Element-wise and label-preserving: the key set equals v's in both worlds, so ν, νS, ω, φ, ap, ids carry over. Directions by F1 (c is the same in both worlds); `%`, `^` with a varying exponent and `atan2` are not monotone on ℝ≥0. A negative literal needs unary minus, outside F_core. |
| **T-VS-FILTER** | v ⋈ c (no `bool`) | δ(v); ν = ν(v) ∨ leaveOK; νS = νS(v) ∨ ν(v) ∨ leaveOK; φ = true; ap = ap(v) ∨ enterOK; lo raised by `> c`, `>= c`, `== c`; β of v; ∅ if β excludes both 0 and 1, or lo excludes every passing value | The output keeps v's elements whose value satisfies the comparison. A persisting v-key leaves (enters) only by a value change in the leave (enter) direction; by F3 that change is foreign, so the key's own lineage persists (partial vanish). A vanishing v-key is covered by v's components. lo and β bound the values in both worlds; an excluded comparison never holds. |
| **T-VS-BOOL** | v ⋈ bool c | δ = {↓ if leaveOK, ↑ if enterOK}; membership of v; values in {0, 1} | Same key set as v; the value (1 or 0) changes only when the comparison's truth changes. |
| **T-VV-ARITH** | A ∘ B, one-to-one or `group_*`, `on` / `ignoring` | ids: one-to-one on(L) ids(A) ∩ L, ignoring(L) ids(A) ∖ L, default ids(A); group_left(J) ids(A) ∖ J ∪ (J ∩ ids(B) if pm); group_right symmetric (pm = pinnedMatch). cov := covers(C, P) ∨ teleNever(P); p_gone := (ν(P) if pm else ν ∨ ω of P) ∧ ¬cov; repl := ap(P) ∧ (ν(P) if pm else ν ∨ ω of P). δ: + and · δ(A) ∪ δ(B); − and / δ(A) ∪ flip δ(B); others {↑, ↓} if any child direction; ∪ {↑, ↓} if repl. ν = ν(C) ∨ p_gone ∨ (¬pinned(out) ∧ ω(C) ∧ ¬cov); νS = νS(C) ∨ νS(P) ∨ ν(C) ∨ p_gone ∨ (¬pm ∧ (ω(C) ∨ ω(P))); φ = φ(A) ∨ φ(B) ∨ ¬selfJoin; ap = ap(C) ∨ ap(P); ω = ω(C) ∨ ω(P); mf = mf(A) ∨ mf(B), mfv = ⊤ (unknown) except 0 for `0 · y` and `0 / y` when the other side has no fallback (**fix1**, see REPORT §3 E3); ∅ if neverMatch | An output key exists iff the carrier element and a partner element with its match key exist (`resultMetric`). It vanishes iff the carrier vanishes or the partner match fails (A29). A partner matched on a pinning label has the carrier's owner (C1b), so it is lost alone only by a foreign vanish; an unpinned partner can be lost to its own owner while the carrier's survives, unless covers (D4) or teleNever (only constant partners match) excludes it. For an unpinned output, a carrier own-loss with a surviving partner is a partial vanish. Value changes: F1, plus a partner replaced by another series with the same match key (vanish + appear: repl). φ: an unmatched element is omitted while its series report (A29), unless the match is a total self-join. mfv: a fallback can stand in for one operand while the other keeps its telemetry value, so two fallback values do not combine into a constant; the frozen-version rule that combined them was unsound (E3 found it; fixed in fix1). |
| **T-VV-FILTER** | A ⋈ B (no `bool`) | as T-VV-ARITH for ids, ν, νS, ω, ap, plus rel := δ(A) ∪ flip δ(B): ν, νS ∨= leaveOK(rel); ap ∨= enterOK(rel); δ = δ(A) (∪ {↑, ↓} if the lhs is the replaceable partner); φ = true | The output is the lhs element with its value while the matched comparison holds; membership changes when the relative value crosses (rel), the match fails, or the carrier vanishes. |
| **T-VV-BOOL** | A ⋈ bool B | δ = {↓ if leaveOK(rel), ↑ if enterOK(rel)} ∪ ({↑, ↓} if repl); membership as T-VV-ARITH | Matched pairs output 1 or 0. |
| **T-AND** | A and B | A's components with gv := (ν(B) if pm else ν ∨ ω of B) ∧ ¬covers(A, B) ∧ ¬teleNever(B); ν = ν(A) ∨ gv; νS = νS(A) ∨ ν(A) ∨ gv; φ = true; ap = ap(A) ∨ ap(B); ω = ω(A) ∨ ω(B); ∅ if neverMatch | The output is A's elements that have a B match, with A's values. A persisting A-key leaves iff its B match vanishes (foreign if pm; possibly own otherwise, unless covers/teleNever); it enters iff its B match appears. |
| **T-UNLESS** | A unless B | A's components with ν = ν(A) ∨ ap(B), νS likewise, ap = ap(A) ∨ gv, φ = true; = A if neverMatch | Dual of T-AND: an appearing B match removes the key, a vanishing one restores it. |
| **T-OR** | A or B (telemetry branches of the same shape) | ids(A) ∩ ids(B); fwd := ¬const(B) ∧ (ν(A) if pinned(out) else ν ∨ ω of A); δ = δ(A) ∪ δ(B) ∪ ({↑, ↓} if fwd ∨ ap(A)); ν = ν(A) ∨ ν(B); νS likewise; ap = ap(A) ∨ ap(B); mf ∨= fwd | A key comes from A if A has it, else from B. Its value changes when A's element vanishes while B has the key (forward substitution) or A gains it while B had it (reverse). For a pinned key both branches' elements have the same owner, so a forward substitution needs a foreign vanish of A. |
| **T-FB** | e or vector(c), e provably label-less (sig(e) = {}) | δ = δ(e) ∪ ({↓} if c = 0 else {↑, ↓}) ∪ ({↑, ↓} if ap(e)); ν = νS = ω = ap = false; mf = true, mfv = c; lo = min(lo(e), c) | The single key {} is output in both worlds (from e, else from the constant). Its value becomes c when e's element vanishes (any value ≥ 0 → 0 is a decrease, C3) and returns to e's when e gains it. |
| **T-FB′** | e or vector(c), e provably keyed (ids(e) ≠ ∅) | e's components; η = η! = true; lo = min(lo(e), c) | Every telemetry element of e carries a non-empty identity label, so the constant element {} is a separate element, constant in both worlds. |
| **T-FB?** | e or vector(c), neither (**fix3**) | the join of T-FB and T-FB′ (mf = true, mfv = c, η = true, η! = false) | At runtime e's elements may or may not be label-less (e.g. `sum by (instance) (sum without (instance, pod) (…))`); the join covers both. The frozen acore.py used T-FB′ here, which is unsound (E3c). |
| **T-ABSENT** | absent(X), absent_over_time(X[w]) | ids = ∅; δ = ∅; ν = νS = ap(X); ap = ν(X) ∨ ω(X); ω = false; φ = ¬const(X); lo = 1 | The element exists iff X is empty. It vanishes iff X gains an element (whose series then report: partial); it appears iff all of X's elements vanish; a loss can only empty X, so it never vanishes by losing its own lineage. absent_over_time: post-drain, the window holds only post-drain samples (P2 §L0). |
| **T-HQ** | histogram_quantile(φ, B) | ids(B) ∖ {le}; bm := (ν(B) if pinned else ν ∨ ω of B) ∨ ap(B); δ = {↑, ↓} if δ(B) ≠ ∅ ∨ bm; ν = ν(B) if pinned else νS(B) ∨ (φ(B) ∧ ω(B)); φ, ap of B | A function of the multiset of buckets of each group (like avg): any bucket value or membership change moves it either way; the group vanishes iff all its buckets vanish (as T-AGG). F_core excludes gated bucket arguments (D103). |
| **T-FN** | element functions: monotone (ceil, floor, round, sqrt, exp, ln, log2, log10, sgn, clamp*, sort*), abs, time-of, timestamp | monotone: δ(x); abs, time-of: {↑, ↓} if δ(x) ≠ ∅; timestamp: ∅; membership of x; β through round, floor, ceil, sqrt, sgn, sort*; lo: ceil(lo) for ceil, lo for sort*, √lo for sqrt, 1 for exp, max(lo, a) for clamp_min(x, a), min(lo, c) for clamp_max(x, c), min(max(lo, a), c) for clamp(x, a, c), 0 otherwise (**fix2**: the frozen acore.py copied lo through clamp_max and round, which is unsound) | Element-wise and label-preserving. Monotone functions keep directions; abs and time-of functions are not monotone in their argument; `timestamp` of a raw series reads the same samples in both worlds, of a computed element the evaluation time (the same in both). Constant parameters (F_core) are the same in both worlds. |
| **T-CONST** | number literal, `time()`, `vector(s)` with s constant, scalar arithmetic | const, no effects | The same in every world. |

**Proof of Lemma D-sound.** Induction on the height of n. Base cases: T-SEL, T-SYN, T-CONST. Every other row assumes
the claim for its children and proves it for n (last column). F_core has no other construct (FM2 §4; `F_CORE.md` §8);
every other construct is `unsupported` (lemma 5). ∎

---

## §W. The warning/path algorithm

**W0. The concrete walk (definition of the classes; FM2 §3.3).** It is the attribution walk of `T2_DISCHARGE.md`
§11.2 (rules V, G1, O, G2 with LOST*, S, T, A, R and the dual APPEARED), with one clarification (A35): through a
range function over a recorded series the walk continues at the last evaluation in the window at which R's key is
present in the world where it existed (D for LOST, D′ for APPEARED). *Lemma W0 (totality).* Under the hypotheses every
step's case split is exhaustive: a vector match produces each output key from exactly one carrier/partner pair
(Prometheus rejects many-to-many and duplicate one-side matches), recorded series have one definition element per key
(C2; duplicates are a write conflict), raw series and constants never appear post-drain (Lemma S), and with A35 a
range function over R that lost (gained) its key has a window evaluation where R's key existed in D (D′). So the walk
ends only at H2, H3, "own" (R reached in mode LOST), and never at "?". ∎
The required classes Req(K) of a set K of end points are K if ∅ ≠ K ⊆ {H2, H3}, and {H2, H3} if K contains "own".

**W1. Abstract contexts.** κ ∈ 𝔹: the current element carries a pinning label value of the alert key whose owner
T_a survives (§1.6). π ∈ 𝔹: partner mode (below the partner side of a failed vector match, LOST*). Transitions:
- transparent nodes, aggregation members, `and`/`unless` left side, `or` branches, histogram buckets: κ unchanged
  (the child element carries the parent element's labels);
- vector match: κ_C = κ ∧ ((ids(out) ∩ ids(C)) ∖ J ∖ N ≠ ∅) for the carrier (J the copied labels), κ_P = κ_C ∧ pm for
  the partner;
- `absent(X)`: κ = false for X's elements (their labels are unrelated to the key).

**W2. The abstract walk.** LA(n, κ, π) ⊆ {H2, H3, own} over-approximates the end points of LOST(n, e) for a key e that
vanishes at n; AP(n, κ) those of APPEARED(n, e). Both are ∅ unless vanishable(n, κ) (resp. ap(n)) holds.

| Construct n | LA(n, κ, π) | AP(n, κ) |
|---|---|---|
| raw selector, range function over one | ∅ if κ; {H2} if π; else {own} | ∅ |
| recording-rule reference; f(R[w]) over a recorded R | ⋃ over definitions of LA(def, κ, π) | ⋃ AP(def, κ) |
| aggregation, pooled by rule S (FM2 §3.3) | {H3} | AP(arg, κ) |
| aggregation, entity-local | LA(arg, κ, π) | AP(arg, κ) |
| aggregation, S undecided by the abstract labels | {H3} ∪ LA(arg, κ, π) | AP(arg, κ) |
| vector–scalar arithmetic, `bool` with a scalar, element function, histogram_quantile | LA(operand, κ, π) | AP(operand, κ) |
| filter v ⋈ c | ({H3} if leaveOK(v)) ∪ LA(v, κ, π) | ({H3} if enterOK(v)) ∪ AP(v, κ) |
| vector–vector operator (G2) | ({H3} if a filter and leaveOK(rel)) ∪ (LA(P, κ_P, true) if partnerCanGo) ∪ (LA(C, κ_C, π) if vanishable(C, κ_C)) | ({H3} if a filter and enterOK(rel)) ∪ AP(P, κ_P) ∪ AP(C, κ_C) |
| A and B (G1) | ({H2} if gateCanClose) ∪ LA(A, κ, π) | ({H2} if ap(B)) ∪ AP(A, κ) |
| A unless B (G1) | ({H2} if ap(B)) ∪ LA(A, κ, π) | ({H2} if gv(B)) ∪ AP(A, κ) |
| A or B (O) | LA(A, κ, π) ∪ LA(B, κ, π) | AP(A, κ) ∪ AP(B, κ) |
| e or vector(c) | ∅ if compatible, else LA(e, κ, π) | ∅ if compatible, else AP(e, κ) |
| absent(X) (A) | AP(X, false) if ap(X) | LA(X, false, false) |
| constant | ∅ | ∅ |

partnerCanGo := ¬neverMatch ∧ ¬teleNever(P) ∧ vanishable(P, κ_P) ∧ ¬covers(C, P); gateCanClose := ¬neverMatch ∧
¬teleNever(B) ∧ vanishable(B, κ ∧ pm) ∧ ¬covers(A, B).

**W3. Warn(r).** Expand recording rules at the top and take the spine: from the root through `and`/`unless` (into
the left side; the right side is a gate on the path) and `or` (into both branches). For each spine leaf ℓ with gates
G(ℓ), with κ₀ := pinned(ℓ) (A34), emit:
1. (H2, M-persist) if some gate on the path can close: an `and` with gateCanClose(κ₀) or an `unless` whose right side
   can appear.
2. Read the leaf through the inner-filter alignment (M5, FM2 §3.4: label-preserving wrappers over a filter). The
   M-vanish level test (ν/νS below) is passed if it holds for the inner operand **or for the original leaf** (fix3:
   the alignment changes the manifestation reading, not the level, which is judged on the original leaf's VSupp).
   - **Filter with a constant** `v ⋈ c`: (H3, M-persist) if leaveOK(v); if (ν(v) when κ₀, else νS(v)): (c, M-vanish)
     for every c ∈ Req(LA(v, κ₀, false)); (H3, M-fallback) if mf(v) and the fallback value (if known) does not satisfy
     `⋈ c`.
   - **Vector threshold** `A ⋈ B`: (H3, M-persist) if leaveOK(rel); if partnerCanGo: (c, m) for c ∈ Req(LA(P, κ_P,
     true)) with m = M-persist when the partner is the threshold side (D88), M-vanish otherwise; if vanishable(C, κ_C):
     (c, m) for c ∈ Req(LA(C, κ_C, false)), m = M-vanish when the carrier is the compared side; an M-vanish pair needs
     ν(A) (κ₀) or νS(A); (H3, M-fallback) if mf(A).
   - **Other leaf** ℓ (aggregation, arithmetic, `bool`, `absent`, selector): if (ν(ℓ) when κ₀, else νS(ℓ)): (c,
     M-vanish) for c ∈ Req(LA(ℓ, κ₀, false)).
3. (H2, M-fallback) if a gate can close (item 1) and mf(P) holds with the fallback value unknown or **satisfying**
   the leaf's comparison (any non-filter leaf). *v2c correction (`SYN_REPAIR.md` §4): the frozen item required the
   value to violate the comparison, which made the theorem's case (iii)-gate step false (counterexample R5).*
Warn(r) is the union over the leaves. Rules outside F_core are `unsupported` (lemma 5).

---

## §P. Preservation of class and manifestation, per construct

**Lemma W (walk preservation).** Let ξ be an execution, n a node and e a key. (a) If e vanishes at n, and κ holds
for (n, e) when κ = true, then every end point of the concrete LOST(n, e) (in partner mode iff π) is in LA(n, κ, π).
(b) If e appears at n, every end point of APPEARED(n, e) is in AP(n, κ).
*Proof.* Induction on the height of n. First, the precondition: if e vanishes and κ holds, the owner survives, so
by γ(ν) the vanish is a ν-vanish: vanishable(n, true) = ν(n) holds; without κ, a vanish needs ν ∨ ω (γ(ω)). If e
appears, ap(n) holds (γ(ap)). Then per construct (R, S, T, G1, G2, O, A are the walk rules of W0):
- **Raw selector (R).** A raw key vanishes only with its owner lost (Lemma S). Under κ the owner is T_a ∉ X: impossible,
  so no end point (LA = ∅ is exact). Otherwise R ends at "own", or at H2 in partner mode (LOST*). A raw key never
  appears (Lemma S): AP = ∅.
- **Recording-rule reference, range function over R (T).** The walk moves to the definition element at the same key
  (W0, A35); the definition is a node of smaller height in the expanded tree, so the induction hypothesis applies to
  the definition, whose sets are in the union.
- **Aggregation (S).** If rule S classifies e's group as pooled, the walk ends at H3 (the abstract test "pooled" is
  sound: pins(L ∩ I ∩ sig(arg)) false means e can carry no pinning label; a `without` removing a label of ids(arg)
  removes a label every member carries). If S classifies it as entity-local, e vanished, so every member of e's group
  vanished (a group exists while it has a member); the walk takes LOST(arg, m) for each, and each m carries e's labels
  (κ unchanged): induction. If the abstract labels cannot decide S, the union of both cases is emitted. APPEARED: a new
  group has only new members: induction.
- **Element-wise operators and functions (T).** The key set equals the operand's, so e vanished (appeared) at the
  operand: induction. A filter with a constant additionally drops a persisting operand key whose value moved in the
  leave direction; the walk's rule V then ends at H3 at the operand, and leaveOK(v) holds by γ(δ), γ(lo), γ(β).
- **Vector match (G2).** e was produced by carrier c and partner p. Case c and a matching partner persist (only
  possible for a filter): the comparison failed with both present: H3, and rel moved in the leave direction (γ(δ) of
  both sides). Case c persists, no partner matches: p vanished alone; by D4 (covers, teleNever, neverMatch are
  sound) partnerCanGo holds; the walk is LOST*(P, p) (partner mode) and p carries the match key: κ_P is sound;
  induction. Case c vanished: LOST(C, c), κ_C sound (c carries e's labels except the copied ones); induction.
- **`and`, `unless` (G1).** If A still outputs e, the gate decided: for `and`, B's match vanished while A's element
  persisted, so gateCanClose holds (a pinned match forces a foreign vanish of B, γ(ν(B)); covers and teleNever exclude
  only impossible cases); the walk ends at H2. For `unless`, B's match appeared: ap(B). Otherwise A lost e:
  induction. APPEARED is dual.
- **`or` (O).** A vanished `or` key is absent from both branches in D′; it came from A (LOST(A)) or from B with A
  lacking it (LOST(B)); the masking branch of rule O needs e present at the `or` node, so it is unreachable for a
  vanished e. For a compatible constant fallback the key {} never vanishes or appears. Induction.
- **`absent(X)` (A).** absent's element vanishes iff X gains elements: APPEARED(X, x) for X's new elements (ap(X)), κ
  false; it appears iff X lost all its elements: LOST(X, x) for each, κ false. Induction.
- **Constants.** They never change: no walk enters them.
Every case of W0 is covered, so the induction closes. ∎

**Lemma M (manifestation and level at the leaf).** Let a be a firing key resolved at a post-drain t_r, with leaf ℓ
and pre-threshold P (FM2 §3.4). Then exactly one of: (i) P's key persists and either its comparison became false or a
gate on the spine closed: M-persist; (ii) P's key is absent in D′: M-vanish; (iii) P's key exists only through a
top-level substitute: M-fallback. In case (ii) with X at level L3 (FM2 §2.3), some scrape-produced VSupp(a) series
survives (clause V; clause G needs P to persist), so ν(P) holds when κ₀ (the owner survives by A34) and νS(P)
otherwise. *Proof.* The three cases partition by the presence of P's key in D′ and the D78 reading of fallbacks;
the level claim is the definition of L3 with γ(ν), γ(νS). ∎

**Theorem 2 (A_core).** For every r ∈ F_core, every execution satisfying C1a, C1a′, C1b, C2, C3, C3′, C4 and
H-event, and every key a resolved at a post-drain evaluation with X at level L3 (or L1 with M-fallback): if c is a
required class of a and m its manifestation, then (c, m) ∈ Warn(r).
*Proof.* By W0 the root's walk is LOST(root, a) with a absent from the root output. Follow the spine to the leaf ℓ
that held a in D. At each spine gate the walk either ends (rule G1: the left side still outputs a) — then a gate
closed while the leaf still outputs a, so P persists (Lemma M (i) or (iii)) and item 1 (or 3) of W3 emitted
(H2, m), by the G1 case of Lemma W — or continues into the left side. At the leaf:
(i) M-persist through the comparison: P's key persists with a value in the leave direction (constant threshold: the
walk's T then V end at H3; item 2 emits (H3, M-persist) since leaveOK holds by γ(δ), γ(lo), γ(β)), or the vector
threshold's partner vanished (G2 partner case: Lemma W gives the end points in LA(P, κ_P, true); item 2 emits
Req of them with M-persist), or the relative value crossed with both present (H3; item 2).
(ii) M-vanish: P's key vanished; by Lemma M, ν(P) (κ₀) or νS(P) holds, so item 2 computed LA(P, κ₀, false), which
contains every end point (Lemma W); every required class of the resulting K(a) ⊆ LA is in Req(LA) (Req is monotone
and "own" ∈ K(a) implies "own" ∈ LA).
(iii) M-fallback: P's key exists only through a substitute; the walk ends at H3 at P (rule V: the value changed) and
item 2 emits (H3, M-fallback) because mf(P) holds (γ(mf)) and the fallback value violates the comparison (otherwise the
key would still fire); a gate closing instead gives (H2, M-fallback) (item 3, as corrected in v2c: the leaf still
holds, so the fallback value satisfies its comparison).
In each case the required pair is in Warn(r). L1 with M-fallback is case (iii). ∎

**What the theorem does not say.** It is about A_core. It needs every hypothesis of FM2 §5 for the execution; the
checker assumes, and does not validate, C1a/C1a′/C1b for the deployment (gap #5 of the review, a separate task).

---

## §C. Code map: each rule → the frozen v1.5 function and line

Paths are `checker\silencecheck\` (hashes: `checker\FROZEN_v1.5.txt`, 35/35 verified before this work). The projection
used by the property tests maps the checker's `AV` (absval.py:84) to A_core: ids ↦ `ids`; δ ↦ the non-empty sides of
`dirs` (causes ignored); ν ↦ `vloss ∪ jloss ∪ empt`; φ ↦ `filt`; ap ↦ `gain`; lo ↦ `lo`; β ↦ `bin01`. The checker
has no counterpart of ω, νS, η/η!, ∅ and sig as stored components; it decides the same questions inside `_partners`,
`_out_labels` and `resolve`. "Same" means the same rule up to the projection; "differs" names the difference.

| A_core rule | Frozen code | Relation |
|---|---|---|
| T-SEL | `Analyzer._sel` analyzer.py:488 | same |
| T-SYN, β | `_sel` scrape-failure branch analyzer.py:495; switch in `analyze` analyzer.py:263 (D52) and the XC3 extension below it (D109); catalogue config.py:24–27; `bin01` (K7, `_call_post` analyzer.py:439) | same |
| T-REC | `_rec` analyzer.py:505 (`merge` absval.py:113; K8 static labels) | same |
| T-RANGE, T-RANGE-REC | `_call` range branch analyzer.py:1254 (D59 window membership) | same up to pw_v: the checker uses `vloss` only, A_core also an unpinned own vanish (ω) |
| T-AGG | `_agg` analyzer.py:531 (pooling and K10 above 559; `agg_pools` XC2 analyzer.py:559; directions from analyzer.py:563; `empt` analyzer.py:592) | same directions; the checker keeps `filt` only for entity-local groups and records the partial vanish in `empt` |
| T-VS-ARITH, T-VV-ARITH | `_arith` analyzer.py:975 (`_scaled` 1065, `_lo_arith` 1075, ids `_match_ids` 628, partners `_partners` 665, A29 `_join_filters` 1057) | same, except R4 (below) |
| T-VS-FILTER, T-VV-FILTER, T-*-BOOL | `_cmp` analyzer.py:1123, `_cmp_effect` analyzer.py:1098 (leave = `nv`, enter = `vi`, β branch inside) | same |
| T-AND, T-UNLESS, T-OR, T-FB, T-FB′ | `_set` analyzer.py:1169 (`and` 1171, `unless` 1178, `or` 1184; `_or_subst` 903; `_fb_drop` 895; FK2, FN6, FN14–16 inside) | same |
| T-ABSENT | `_call` analyzer.py:1246 (D54) | same, φ represented by the `absence` flag |
| T-HQ | `_call` analyzer.py:1289 | same; gated bucket arguments outside F_core (core.py, D103) |
| T-FN | `_call` analyzer.py:1298 (time-of), 1306 (`timestamp`), 1309 (monotone), 1315 (non-monotone); `_lo_fn` 1338; constant parameters (`_with_params` 451 handles non-constant ones, outside F_core) | same |
| T-CONST | `_av` analyzer.py:403 (`num`), `_call` analyzer.py:1237 (`vector`) | same |
| pinnedMatch | `_unpinned` analyzer.py:648 | the checker tests the partner's labels only (one-sided); A_core requires the pinning label on both sides |
| covers (R4) | self-join exemption in `_partners` (analyzer.py:665–750), leaves `_leaf_keys` analyzer.py:1799 | **differs**: the checker ignores offsets and ranges ("post-drain, x and x offset d read the series of the same targets"); A_core requires window containment (a carrier present in its window does not imply the partner present in a different window) |
| neverMatch, teleNever, sig | `_out_labels` analyzer.py:820, `_no_labels` 891, `_key_empty` (K2) 762 | the checker reasons about label-less fallbacks only; A_core has a general label bound |
| W3 spine and gates (G1) | `resolve` analyzer.py:1380, `_resolve_set` analyzer.py:1480 (`and` 1497 incl. FN11, `unless` via `_appear`) | same |
| W3 filter leaf | `_resolve_cmp` analyzer.py:1558: (H3, M-persist) 1571 with `_lo_allows` 1655; (H3, M-vanish) 1589; D47 join pairs after it; (H3, M-fallback) 1621 | same, except the M-vanish class: the checker emits H3 for pooled vanish and H2 for entity partners, not Req(LA) (see "own") |
| LA of an entity-local aggregation | `resolve` aggregation branch (XC1 analyzer.py:1412, XC2) | same for comparison parents; **differs** below a top-level `bool` comparison (no `under_cmp`: H2 gates keep only M-persist) |
| LA/AP of `absent`, ranges over R, references | `resolve` analyzer.py:1435 (R), 1443 (absent), range over R after it | same |
| AP | `_appear` analyzer.py:1678 (`and`/`or` 1683ff., XC4, FN13; `unless` D54; filters `vi`) | same |
| output-level join pairs (no comparison) | `analyze` D47 block after analyzer.py:274 | same |
| Warn(r) | `api.warn_pairs` api.py:71 (L3a ↦ M-persist, L3b ↦ M-vanish, H3-fallback ↦ (H3, M-fallback)) | same mapping |
| Req and "own" | — | **differs**: the checker never emits both classes for an "own" end point; A_core does (Req of W0) |

## §R. Measured conformance

`REPORT.md` §2–§5 gives the pre-registered runs (E1 rule-level, E2 warning-level, E3 engine-grounded, E4, E5) with all
counts. In short: the engine found five unsound side rules in the frozen A_core implementation (fallback value under
vector–vector arithmetic, the lower bound through `clamp_max`/`round`, the label shape of `or vector(c)`, and the level
test under the inner-filter alignment); the rows above state the corrected rules (fix1–fix3), and the corrected A_core
had no counterexample in a further 50,000 post-hoc cases. The frozen checker over-approximates A_core on most nodes and
rules and diverges on the classes named in the "differs" rows above (E2, E5).

