# F_core: the core fragment of T2 (FORMAL_MODEL §0c A30)

12–13 Oct 2026. Census script: `checker/fcore_usage.py` (output `checker/results/fcore_usage.{json,md}`). The
construct tags and the exclusion list are code: `checker/silencecheck/core.py` (`constructs`,
`CORE_EXCLUDED`). Checker v1.4 classifies every rule that uses an excluded construct as `unsupported` with
reason `out_of_core:<construct>` (DECISIONS D84), and the fuzzer's F_core mode draws its cases with the same
function (`checker/fuzz/fcore.py`), so the definition below, its enforcement and its test are the same object.

**Third review (13 Oct 2026; DECISIONS D100–D105).** Membership is now defined by the complete syntactic
procedure of **§8 (normative)**; §4 is an informative summary. Three changes:
- **Prose = code (D100).** For `or` between telemetry branches, the prose used to say "same output labels". It now
  states the exact relation the code decides (equal `shape`, §8.4), which is weaker. Two raw selectors, or two
  `by (L)` aggregations, have equal shape whatever labels their series carry.
- **Zero-coverage constructs leave F_core (D103).** A function or aggregation operator is in F_core only if the
  final fuzzing campaign had valid cases with it (whitelists, §8.3). Also excluded: unary minus, selectors without
  a metric name, `hour()` without argument, `vector(c) or x`, negative offsets, and histogram functions with a
  gated bucket argument (`hist_arg:gated`, the T2 discharge's GAP-H).
- **Coverage.** 98.39 % → 98.29 % of F on the union (7,634 → 7,626 rules).

## 1. Method

- **Corpus.** pilot (1,301 rules), pilot_mixins (828), github (7,111); the lineage-deduplicated union
  (8,311; first occurrence wins: pilot, mixins, GitHub; `corpus/github/combined_union.jsonl`).
- **Unit.** An alerting rule, after its recording rules are expanded exactly as the checker expands them
  (same index, same scope order, D9). A construct inside a recording rule counts for every alert that reads it.
- **In F.** Rules that checker v1.3 does not classify `unsupported` (the fragment F of T2_DISCHARGE §10.7):
  7,759 of the 8,311 union rules.
- **Rule for exclusion.** A construct is left out of F_core only if it is **both**
  1. rare: used by fewer than 0.5 % of the in-F union rules; and
  2. implicated in a hard mechanism: one of the mechanisms the differential fuzzer found against checker v1.2
     or v1.3 (`checker/fuzz/FUZZ_REPORT.md` §4–§5), or one under which T2's hypothesis C3 cannot hold.
  Everything else in F stays in F_core, however rare, if no mechanism implicates it.
- **Cap rule (convergence loop).** After the sixth fix iteration of the loop (`checker/fuzz/FUZZ_REPORT.md` §10), the
  construct of every further mechanism the fuzzer found was moved out of F_core instead of being fixed (9 constructs,
  §3; all are rare: the largest has 11 union rules).
- **Target.** F_core must cover ≥ 95 % of the in-F union rules.

## 2. Coverage

| subset | rules | in F (v1.3 not unsupported) | in F_core | F_core / in F | F_core / all rules |
|---|---:|---:|---:|---:|---:|
| pilot | 1,301 | 1,285 | 1,270 (was 1,273) | 98.83 % (was 99.07 %) | 97.62 % |
| pilot_mixins | 828 | 805 | 786 (was 787) | 97.64 % (was 97.76 %) | 94.93 % |
| github | 7,111 | 6,560 | 6,438 (was 6,446) | 98.14 % (was 98.26 %) | 90.54 % |
| **union** | **8,311** | **7,759** | **7,626 (was 7,634)** | **98.29 % (was 98.39 %)** | **91.76 %** |

"Was" is the convergence-loop F_core (12 Oct), before the third review. F_core keeps 98.3 % of the rules of F.
133 in-F union rules leave it:
- 109 by the 13 exclusions chosen from the census;
- 16 more by the 9 exclusions added at the cap of the convergence loop (§3; six of those leave no further corpus
  rule);
- 8 more by the third review's coverage rule (D103): `fn:histogram_count` 3, `name_matcher_only` 2,
  `unary_minus` 2, `hist_arg:gated` 1.

## 3. Excluded constructs

Counts are in-F rules that use the construct (a rule can use several; 133 union rules use at least one).

| construct (`core.py` tag) | what | mechanisms | pilot | mixins | github | union | union % of in-F |
|---|---|---|---:|---:|---:|---:|---:|
| `or:label_different` | `a or b`, both telemetry, with different output label sets (e.g. `absent(x) or x == 0`, `sum(a) or sum by (v) (b)`) | N5: the substitute arrives under its own labels and a's key vanishes | 1 | 1 | 35 | 36 | 0.46 % |
| `or:on()`, `or:on`, `or:ignoring` | `or` with a matching modifier between telemetry branches | N5 | 0 | 0 | 0 | 0 | 0 % |
| `predict_linear:gate` | `predict_linear` inside the gate of `and`/`unless` | 33 of the 36 compare `< 0`: the gate is open only on negative predictions, so C3 fails at every firing evaluation (T2 is vacuous there); N7 was found in a predict_linear-gated rule | 6 | 8 | 34 | 36 | 0.46 % |
| `set:and:on()` | `and on()` gate (empty match key) | K1; N7 (the gate closes by losing its only passing group) | 1 | 0 | 24 | 25 | 0.32 % |
| `match:on()` | arithmetic or comparison matched `on()` (empty key), incl. `group_left/right` | K1-type constant/empty-key partners; N3 (threshold-only partner); N8 | 1 | 4 | 3 | 8 | 0.10 % |
| `fn:scalar` | `scalar(v)` of a vector, in any position (threshold, arithmetic, parameter) | K5, K5 residual (same-leaves exemption), NaN thresholds (N3), NaN parameters (N2) and the NaN-manifestation ambiguity | 0 | 1 | 5 | 4 | 0.05 % |
| `set:unless:on()` | `unless on()` gate | N10 (absence-firing hides a partial-loss gate) | 0 | 0 | 2 | 2 | 0.03 % |
| `param_nonconst:clamp`, `param_nonconst:round` | non-constant bound of `clamp`/`clamp_min`/`clamp_max`, non-constant `to_nearest` of `round` | K6, N2 (NaN or moving bound under D3 lower bounds) | 0 | 0 | 0 | 0 | 0 % |
| `time_fn:over_condition` | `hour(…)`, `day_of_week(…)` etc. over an expression with a filter, `and` or `unless` | K11 | 0 | 0 | 0 | 0 | 0 % |
| `rec_static_identity_label` | a recording rule whose static `labels:` set an identity label (e.g. `pod: all`) | K8, K8 residual (the static label pools the key across targets) | 0 | 0 | 0 | 0 | 0 % |
| `scrape_synthetic_value:absent_only` | only scraper-synthetic series (`up`, `scrape_*`) outside `absent()`, scrape-produced series only inside it, e.g. `up{job="a"} == 1 and absent(m)` | N17: under a scrape failure the checker (D52) sees no loss, but the `absent()` argument is support and other targets' `up` survives (`(min(up) > 0.75) unless absent(req_total)`, core_it6). **Added at the cap** of the convergence loop (6 fix iterations used; DECISIONS D98) | 0 | 0 | 2 | 2 | 0.03 % |
| `cmp:vector_threshold:filtered` | a vector threshold whose side contains a comparison filter, `and` or `unless`, e.g. `x < on(pod) group_left() min by (pod) (y and on(job) z)` | N18: the threshold's element can vanish through its own filter or gate while the compared value persists (M-persist); the checker labels it M-vanish only (first final campaign). **Added at the cap** (D98) | 0 | 1 | 3 | 4 | 0.05 % |
| `cond_under_join:no_cmp_above` | a comparison filter or `and`/`unless` gate below vector-vector arithmetic on the output path, with no comparison above, e.g. `(x and on(job) y) / q`, `(a != 0) * on(instance) group_left(nodename) b` | N19: when the condition drops the element, the output element itself vanishes (M-vanish; `witness.pre_node` reads the whole expression); the checker reads the inner gate as the condition (M-persist only) (second final campaign; the form under a gate at the top, e.g. `(a + (b and on(job) c)) unless d`, in the fourth). **Added at the cap** (D98) | 3 | 3 | 9 | 11 | 0.14 % |
| `or:const_fallback:maybe_unlabelled` | a constant `or` fallback whose operand dropped every identity label and keeps labels the checker cannot know, e.g. `(sum without (job) (min without (instance, pod) (x)) or vector(0)) > 10` | N20: if the operand has no other label, the fallback stands in for it (M-fallback); the checker reads "unknown labels" as keyed (FK2) and misses M-fallback (third final campaign). **Added at the cap** (D98). Its count depends on the identity labels: 0 with the corpus identity set | 0 | 0 | 0 | 0 | 0 % |
| `cond_under_or_under_op:no_cmp_above` | a comparison filter or gate below an `or` that is itself below arithmetic or a function, with no comparison above, e.g. `((avg by (job) (x) < 4.39) or vector(0)) * 100` | N21: as N19, the output element vanishes while the checker reads the inner condition (M-persist) (third final campaign). **Added at the cap** (D98) | 0 | 0 | 0 | 0 | 0 % |
| `set:synthetic_vs_scraped` | inside the gate side of `and`/`unless`, a set operator between a side that reads only scraper-synthetic series and a side that reads only scrape-produced series, e.g. `x unless on(job) (stddev_over_time(up[10m]) unless on(instance) changes(req_total[5m]))` | N22: a scrape failure removes the scrape-produced side of a target while its `up` survives, so the gate gains (or loses) an element; D54 treats the pinned inner `unless` as unable to change (fifth final campaign). **Added at the cap** (D98) | 0 | 0 | 0 | 0 | 0 % |
| `or:const_fallback:on()` | `x or on() vector(c)`: the constant element is output only while x is empty | N24 (and the FN13, FN14, FN16 family): with an inner `or on()` fallback, the constant element can reach an outer fallback, e.g. `(((g > 0.5) or on() vector(0)) or vector(1)) > 0.9` swaps the outer constant for the inner one (sixth final campaign). **Added at the cap** (D98) | 0 | 0 | 1 | 1 | 0.01 % |
| `or:const_fallback:nested` | a constant `or` fallback whose operand contains another constant fallback | N24 (as above; FN15 covers only the direct, label-less case). **Added at the cap** (D98) | 0 | 0 | 0 | 0 | 0 % |
| `join_under_aggregation:same_leaves_pooled_partner` | below a pooling aggregation, a vector join of the same selectors where exactly one side is aggregated, e.g. `min by (container) (g / on(job) group_left() count by (job) (g))` | N23: the self-join exemption (D57; FN1 excludes same selectors) misses that the aggregated side also reads other targets' series, which survive while the group vanishes (A29) (fifth final campaign). **Added at the cap** (D98) | 0 | 0 | 0 | 0 | 0 % |

**Added by the third review (D103): constructs with no valid case in the final campaign.** No union rule uses
the functions and aggregations listed in the last row.

| construct (`core.py` tag) | what | why | pilot | mixins | github | union | union % of in-F |
|---|---|---|---:|---:|---:|---:|---:|
| `fn:<name>` outside `CORE_FNS` | every function not in the whitelist of §8.3: `histogram_count` (3 union rules) and the other native-histogram functions, `histogram_fraction`, trigonometric functions, `deg`, `rad`, `pi`, `sort_by_label*`, `mad_over_time`, `double_exponential_smoothing`, `holt_winters`, `first_over_time`, `ts_of_*` | no fuzz coverage (the oracle stores float samples only; the generator draws none of these) | 0 | 0 | 3 | 3 | 0.04 % |
| `unary_minus` | `-x` (a negative number literal is a number, not unary minus) | no fuzz coverage; C3 (negative values) | 0 | 0 | 2 | 2 | 0.03 % |
| `name_matcher_only` | a selector with neither a metric name nor a `__name__=` matcher (`{__name__=~"a\|b"}`, `{job="x"}`) | no fuzz coverage | 2 | 0 | 0 | 2 | 0.03 % |
| `time_fn:no_arg` | a time-of function without an argument (`hour()`) | no fuzz coverage | 0 | 0 | 1 | 1 | 0.01 % |
| `or:const_lhs` | `or` with a constant left operand (`vector(0) or x`) | no fuzz coverage | 0 | 0 | 0 | 0 | 0 % |
| `offset:negative` | a negative `offset` | no fuzz coverage | 0 | 0 | 0 | 0 | 0 % |
| `hist_arg:gated` | `histogram_quantile`/`histogram_fraction` whose bucket argument (recording rules expanded) contains a set operator, a filter comparison or a vector–vector operator, e.g. `histogram_quantile(0.9, rate(b[5m]) unless on(le) d)` or the kubernetes-mixin `node_quantile:kubelet_pleg_relist_duration_seconds:histogram_quantile` (a join inside) | GAP-H of the T2 discharge: the calculus ignores bucket-membership changes of a non-pooled argument (`histogram_quantile(0.9, rate(lat_bucket[5m]) unless on(le) drop_bucket) > 0.8` is L3 M-persist, v1.4 says L2-only); no fuzz coverage | 1 | 1 | 3 | 1 | 0.01 % |

**Added after holdout 1 (v1.5, D111; at the cap of 2 bug-hunt iterations).**

| construct (`core.py` tag) | what | why | pilot | mixins | github | union | union % of in-F |
|---|---|---|---:|---:|---:|---:|---:|
| `absent_arg:synthetic_vs_scraped` | inside an `absent()`/`absent_over_time()` argument, `unless` or `or` between a side that reads only scraper-synthetic series and a side that reads only scrape-produced series, e.g. `absent(max by (instance) (up unless on(instance) rate(lat_bucket[5m])))` | N22 inside `absent` (bug hunt 2): under a scrape failure the produced side of a target goes while its synthetic side survives, so the argument gains an element and the absent alert resolves (H2, M-vanish). D54 assumes both sides of a pinned match vanish together | 0 | 0 | 0 | 0 | 0 % |

The excluded constructs with 0 corpus rules cost no coverage. They are excluded because the fuzzer found
mechanisms there, or because the final campaign never exercised them, and no public rule needs them.

The nine rows of the first table marked "Added at the cap" are the constructs moved out of F_core by the cap rule
of the convergence loop: a mechanism found after the sixth fix iteration is not fixed but excluded.

**Trivial variants kept (D103).**
- **`!~` matchers** (195 union rules). Matchers only select series, and a loss never changes labels. The checker
  uses a non-name matcher only to test equality pinning (`Sel.eq_matchers`), so `!~` is handled exactly like the
  covered `!=` and `=~`.
- **`>= bool` and `<= bool`.** The six comparison operators share one predicate table. The filters `>=` and `<=`
  (138,564 valid cases) and `bool` with the other four operators (60,021) are covered.

**Considered and kept** (implicated, but not rare, or fixable locally in v1.4):

| construct | union rules (% of in-F) | mechanism | decision |
|---|---:|---|---|
| `join_under_aggregation` (`sum(a * on(…) group_left b)` etc.) | 153 (1.97 %) | N1 (A29: a failed match is a filter) | keep; fixed in v1.4 (FN1) |
| `cmp:vector_threshold` | 200 (2.58 %) | N3 (threshold-only partner) | keep; fixed. The 4 rules whose threshold side contains a filter or gate left at the cap (N18, §3) |
| joins on the output path with a condition below them | — | N19 | keep, except the 11 rules with a condition below a join and no comparison above, which left at the cap (§3) |
| `or:telemetry_same_labels` | 119 (1.53 %) | K12 (fixed in v1.3) | keep |
| `or:const_fallback:unkeyed` / `:keyed` | 18 (0.23 %) / 8 (0.10 %) | N8 (fallback in a divisor); K2 residual and N6 (keyed fallback) | keep; fixed. The keyed form is rare, but excluding it would drop the KubeAPIErrorBudgetBurn family (via the `apiserver_request:burnrate*` recording rules), and the fixes are local. The `or on() vector(c)` form and nested fallbacks left at the cap (§3) |
| `agg:without` | 187 (2.41 %) | K10 (fixed in v1.3), N6 | keep |
| `set:and:on` / `set:unless:on` (non-empty key) | 114 / 38 | N11 (gate partner with an unpinned join) | keep; fixed |
| `absent:in_gate`, `absent:of_expression` | 4 / 29 | A (fixed in v1.2) | keep |
| `range_over_recorded`, `recording_rule_ref`, `rec_static_labels` | 5 / 122 / 20 | T, R (fixed), K8 for identity labels only | keep |
| `cmp:bool`, `match:group_right`, `match:ignoring` | 18 / 13 / 47 | none | keep |
| `or:telemetry_same_labels` with runtime-different labels (two raw selectors, `by (L)` over series with different labels) | part of the 119 | none: the `or` analysis is per branch (D100) | keep; about 1 % of the generated F_core cases (D100) |

## 4. The grammar of F_core (informative; §8 is normative)

After recording-rule expansion, an alerting rule r is in F_core if r ∈ F (T2_DISCHARGE §10.7) and its
expression is generated by the grammar below, subject to the exclusions after it. The function and aggregation sets
are those of §8.3.

```
expr      ::= vec                                          -- the alert expression is an instant vector
vec       ::= sel | rangefn "(" msel ")" | "(" vec ")"
            | agg ["by"|"without" "(" labels ")"] "(" vec ")"            -- sum count min max avg stddev stdvar group
            | vec arith num | num arith vec | num arith num-as-vec       -- + - * / % ^ atan2 with a constant
            | vec arith match vec                                        -- match ::= ε | on(L≠∅) | ignoring(L)
                                                                         --           [group_left(I) | group_right(I)]
            | vec cmp num | num cmp vec                                  -- filter or bool, constant threshold
            | vec cmp match vec                                          -- vector threshold, match as above; the
                                                                         -- right-hand side has no filter/and/unless
            | vec ("and"|"unless") [on(L≠∅) | ignoring(L)] gate
            | vec "or" "vector(" num ")"                                -- constant fallback, not `or on()`, and
                                                                         -- no other constant fallback inside vec
            | vec "or" vec                                               -- both branches with equal shape (§8.4)
            | elemfn "(" vec ["," num ["," num]] ")"                     -- clamp*/round with constant parameters only
            | "histogram_quantile(" num "," vec-without-gate ")"         -- no set op, filter or vector match inside
            | "absent(" vec ")" | "absent_over_time(" msel ")"
            | timefn "(" vec-without-filter ")" | "vector(" num ")" | "timestamp(" vec ")"
            | rec                                                       -- a defined recording rule, static labels
                                                                         -- not on identity labels
gate      ::= vec, with no predict_linear inside
msel      ::= sel "[" dur "]" ["offset" dur] | rec "[" dur "]"
sel       ::= metric "{" matchers "}" ["offset" dur]                    -- a metric name; offset >= 0; no @
```

Excluded on top of F: `on()` with an empty label list in `and`, `unless` and vector arithmetic or comparisons;
`or` with a matching modifier or with branches of different label shapes (a plain constant fallback
`or vector(c)` is allowed, but not `or on() vector(c)` and not nested fallbacks); `scalar()`; non-constant `clamp*`/`round` parameters; time-of functions over a filtered
expression; `predict_linear` in a gate; recording-rule static labels on identity labels; rules whose only
scrape-produced series sit inside `absent()` while scraper-synthetic series are read outside it; vector thresholds
(the right-hand side of a vector-vector comparison) that contain a comparison filter, `and` or `unless`; and a
comparison filter or gate below vector-vector arithmetic, or below an `or` under any arithmetic or function, on the
output path when no comparison is above it; constant `or` fallbacks whose operand dropped every identity label
while keeping labels that cannot be known statically; `or on() vector(c)` and nested constant fallbacks; inside a
gate, set operators between scraper-synthetic-only and scrape-produced sides; and, below a pooling aggregation,
self-joins with exactly one aggregated side; and (third review) the zero-coverage constructs of §3. Everything else
in F (T2_DISCHARGE §10.7) whose functions and aggregations are in the whitelists of §8.3 stays, including rare
constructs no mechanism implicates (`atan2`, `%`, `^`, `group`, `stddev`, `stdvar`, `deriv`, `delta`, `idelta`,
`changes`, `resets`, the `*_over_time` functions of §8.3, `absent_over_time`, `bool`, `group_right`).

"Shape" is the syntactic relation of §8.4 (`core.shape`), not equality of runtime label sets. A raw selector
and `without (L)` have shape FULL; `by (L)` has L; joins and functions keep their input's shape; `vector(c)` has none.
Two raw selectors of different metrics, or two `by (L)` aggregations over series with different labels, have the
same shape (D100).

## 5. Construct census

In-F rules using each construct (`core.constructs` tag), per corpus and on the union (third review; `in F_core` = neither in `CORE_EXCLUDED` nor outside the §8.3 whitelists).

| construct | pilot | pilot_mixins | github | union | union % of in-F | in F_core |
|---|---:|---:|---:|---:|---:|---:|
| `selector` | 1,283 | 805 | 6,546 | 7,751 | 99.90% | yes |
| `cmp:filter` | 1,271 | 793 | 6,482 | 7,671 | 98.87% | yes |
| `cmp:constant_threshold` | 1,235 | 779 | 6,356 | 7,526 | 97.00% | yes |
| `fn:rate` | 347 | 199 | 2,088 | 2,469 | 31.82% | yes |
| `match:default` | 366 | 278 | 1,700 | 2,087 | 26.90% | yes |
| `arith:vector_vector` | 357 | 284 | 1,652 | 2,060 | 26.55% | yes |
| `arith:/` | 335 | 258 | 1,634 | 2,014 | 25.96% | yes |
| `agg:sum` | 334 | 299 | 1,461 | 1,948 | 25.11% | yes |
| `agg:by` | 339 | 280 | 1,180 | 1,653 | 21.30% | yes |
| `arith:vector_scalar` | 276 | 207 | 1,162 | 1,470 | 18.95% | yes |
| `arith:*` | 259 | 215 | 985 | 1,287 | 16.59% | yes |
| `regex_matcher` | 146 | 167 | 838 | 1,038 | 13.38% | yes |
| `agg:no_grouping` | 45 | 6 | 753 | 757 | 9.76% | yes |
| `set:and` | 325 | 84 | 429 | 753 | 9.70% | yes |
| `fn:increase` | 118 | 99 | 512 | 699 | 9.01% | yes |
| `arith:-` | 92 | 63 | 663 | 689 | 8.88% | yes |
| `fn:histogram_quantile` | 37 | 28 | 521 | 547 | 7.05% | yes |
| `agg:max` | 37 | 43 | 215 | 280 | 3.61% | yes |
| `arith:+` | 46 | 42 | 174 | 230 | 2.96% | yes |
| `fn:time` | 37 | 21 | 170 | 213 | 2.75% | yes |
| `arith:scalar_scalar` | 36 | 31 | 171 | 206 | 2.65% | yes |
| `cmp:vector_threshold` | 49 | 28 | 168 | 200 | 2.58% | yes |
| `agg:avg` | 15 | 22 | 177 | 187 | 2.41% | yes |
| `agg:without` | 40 | 108 | 54 | 187 | 2.41% | yes |
| `fn:clamp_min` | 7 | 49 | 131 | 187 | 2.41% | yes |
| `set:or` | 28 | 25 | 153 | 179 | 2.31% | yes |
| `agg:count` | 31 | 29 | 113 | 161 | 2.08% | yes |
| `join_under_aggregation` | 25 | 45 | 111 | 153 | 1.97% | yes |
| `absent:on_output` | 17 | 17 | 122 | 138 | 1.78% | yes |
| `fn:absent` | 18 | 17 | 118 | 135 | 1.74% | yes |
| `match:on` | 24 | 23 | 104 | 133 | 1.71% | yes |
| `recording_rule_ref` | 8 | 16 | 115 | 122 | 1.57% | yes |
| `or:telemetry_same_labels` | 22 | 20 | 91 | 119 | 1.53% | yes |
| `match:group_left` | 13 | 25 | 94 | 117 | 1.51% | yes |
| `set:and:on` | 32 | 18 | 82 | 114 | 1.47% | yes |
| `absent:of_selector` | 11 | 9 | 99 | 113 | 1.46% | yes |
| `agg:nested` | 18 | 22 | 64 | 83 | 1.07% | yes |
| `fn:changes` | 25 | 13 | 68 | 78 | 1.01% | yes |
| `fn:irate` | 0 | 6 | 88 | 74 | 0.95% | yes |
| `agg:min` | 25 | 14 | 37 | 72 | 0.93% | yes |
| `fn:avg_over_time` | 11 | 12 | 53 | 70 | 0.90% | yes |
| `offset` | 20 | 8 | 44 | 68 | 0.88% | yes |
| `fn:max_over_time` | 21 | 14 | 43 | 67 | 0.86% | yes |
| `fn:predict_linear` | 12 | 12 | 61 | 67 | 0.86% | yes |
| `set:unless` | 14 | 9 | 53 | 64 | 0.82% | yes |
| `match:ignoring` | 14 | 10 | 30 | 47 | 0.61% | yes |
| `set:unless:on` | 9 | 6 | 28 | 38 | 0.49% | yes |
| `or:label_different` | 1 | 1 | 35 | 36 | 0.46% | no |
| `predict_linear:gate` | 6 | 8 | 34 | 36 | 0.46% | no |
| `fn:vector` | 7 | 4 | 43 | 34 | 0.44% | yes |
| `fn:min_over_time` | 9 | 6 | 22 | 31 | 0.40% | yes |
| `predict_linear:value` | 6 | 4 | 27 | 31 | 0.40% | yes |
| `absent:of_expression` | 7 | 8 | 26 | 29 | 0.37% | yes |
| `fn:delta` | 9 | 4 | 21 | 29 | 0.37% | yes |
| `set:and:on()` | 1 | 0 | 24 | 25 | 0.32% | no |
| `fn:abs` | 1 | 1 | 23 | 22 | 0.28% | yes |
| `fn:round` | 6 | 3 | 11 | 20 | 0.26% | yes |
| `rec_static_labels` | 5 | 5 | 26 | 20 | 0.26% | yes |
| `cmp:bool` | 2 | 4 | 14 | 18 | 0.23% | yes |
| `fn:last_over_time` | 7 | 4 | 9 | 18 | 0.23% | yes |
| `or:const_fallback:unkeyed` | 1 | 0 | 17 | 18 | 0.23% | yes |
| `fn:deriv` | 6 | 1 | 13 | 16 | 0.21% | yes |
| `match:group_right` | 5 | 4 | 4 | 13 | 0.17% | yes |
| `set:and:ignoring` | 3 | 5 | 7 | 13 | 0.17% | yes |
| `fn:floor` | 3 | 3 | 6 | 12 | 0.15% | yes |
| `cond_under_join:no_cmp_above` | 3 | 3 | 9 | 11 | 0.14% | no |
| `arith:^` | 3 | 3 | 7 | 10 | 0.13% | yes |
| `match:on()` | 1 | 4 | 3 | 8 | 0.10% | no |
| `or:const_fallback:keyed` | 4 | 4 | 12 | 8 | 0.10% | yes |
| `fn:absent_over_time` | 0 | 0 | 7 | 7 | 0.09% | yes |
| `agg:stddev` | 1 | 0 | 6 | 6 | 0.08% | yes |
| `fn:count_over_time` | 0 | 0 | 5 | 5 | 0.06% | yes |
| `range_over_recorded` | 2 | 4 | 1 | 5 | 0.06% | yes |
| `absent:in_gate` | 1 | 0 | 3 | 4 | 0.05% | yes |
| `agg:group` | 0 | 1 | 3 | 4 | 0.05% | yes |
| `cmp:vector_threshold:filtered` | 0 | 1 | 3 | 4 | 0.05% | no |
| `fn:scalar` | 0 | 1 | 5 | 4 | 0.05% | no |
| `fn:timestamp` | 0 | 1 | 3 | 4 | 0.05% | yes |
| `fn:histogram_count` | 0 | 0 | 3 | 3 | 0.04% | no |
| `fn:stddev_over_time` | 0 | 0 | 3 | 3 | 0.04% | yes |
| `scalar:arithmetic` | 0 | 1 | 4 | 3 | 0.04% | yes |
| `agg:stdvar` | 1 | 1 | 3 | 2 | 0.03% | yes |
| `fn:resets` | 0 | 1 | 3 | 2 | 0.03% | yes |
| `name_matcher_only` | 2 | 0 | 0 | 2 | 0.03% | no |
| `scrape_synthetic_value:absent_only` | 0 | 0 | 2 | 2 | 0.03% | no |
| `set:unless:on()` | 0 | 0 | 2 | 2 | 0.03% | no |
| `unary_minus` | 0 | 0 | 2 | 2 | 0.03% | no |
| `arith:%` | 1 | 0 | 0 | 1 | 0.01% | yes |
| `cmp:scalar_expr_threshold` | 0 | 0 | 1 | 1 | 0.01% | yes |
| `fn:ceil` | 0 | 0 | 1 | 1 | 0.01% | yes |
| `fn:day_of_week` | 0 | 0 | 1 | 1 | 0.01% | yes |
| `fn:hour` | 0 | 0 | 1 | 1 | 0.01% | yes |
| `fn:sum_over_time` | 0 | 0 | 1 | 1 | 0.01% | yes |
| `hist_arg:gated` | 1 | 1 | 3 | 1 | 0.01% | no |
| `or:const_fallback:on()` | 0 | 0 | 1 | 1 | 0.01% | no |
| `scalar:threshold` | 0 | 0 | 1 | 1 | 0.01% | yes |
| `set:or:on()` | 0 | 0 | 1 | 1 | 0.01% | yes |
| `set:unless:ignoring` | 1 | 1 | 3 | 1 | 0.01% | yes |
| `time_fn:no_arg` | 0 | 0 | 1 | 1 | 0.01% | no |

## 6. Enforcement (checker v1.4)

- `silencecheck.api.classify`, `classify_rule` and `run_checker.py` run the calculus with the extra fix id `CORE`
  (`analyzer.CHECKER_FIXES`).
- A rule is `unsupported` if one of its tags is in `CORE_EXCLUDED` or names a function or aggregation outside
  `CORE_FNS`/`CORE_AGGS` (`core.out_of_core`, D103). Its `unsupported_features` hold one `out_of_core:<construct>`
  entry per construct (e.g. `out_of_core:fn:histogram_count`), and `warn_pairs` is empty.
- Every row also has `out_of_core` (the tags), and `best_effort_level` keeps the calculus result.
- `Analyzer()` without `CORE` (and `run_checker.py --no-core`) still analyses all of F (DECISIONS D84).

## 7. Fuzzing evidence and what it does not cover

- The convergence loop (`checker/fuzz/FUZZ_REPORT.md` "Convergence") draws its cases in F_core only, by redrawing
  any case whose tags meet `CORE_EXCLUDED` (same tagger), and raises the weight of the rare in-core constructs that
  mechanisms involve (0/1 gates over `up`, `without`, joins under aggregation, vector thresholds, keyed and divisor
  fallbacks, joins in gates, constant `clamp`/`round` bounds, gated branches backed by `or on() vector(c)`).
- Since the third review (D103), every construct of F_core had valid cases in the final campaign, apart from two
  trivial variants: `!~` matchers and `>=`/`<=` with `bool` (§3). The constructs that had no valid case were moved
  out (§3, last table): native-histogram functions, `histogram_fraction`, selectors without a metric name, unary
  minus, `hour()` without argument, `vector(c) or x`, negative offsets and gated histogram arguments. None of the
  final campaign's cases used any of them, so its results are unchanged.
- Final campaign: 1,000,000 F_core cases (seeds 11,000,000–11,999,999) against the convergence-loop checker v1.4
  (`checker/fuzz/_snapshots/v1.4-convergence`), with 0 counterexamples. Construct coverage and per-construct
  hazard counts are in `checker/fuzz/FUZZ_REPORT.md` §10.5.
- Third review: the exact-class property (`checker/fuzz/attrib.py`) and the frozen v1.4 (`checker/FROZEN_v1.4.txt`).
  Pre-registered holdout of 1,000,000 new seeds: `checker/fuzz/FUZZ_REPORT.md` §12.

## 8. Decision procedure (normative; checker v1.5 frozen, D100, D111)

This section decides membership of an alerting rule in F and in F_core without reference to the Python code. It
is extensionally equal to `silencecheck.api.classify_rule(...)["level"] != "unsupported"`: the steps below are
`tree.Converter` (steps 1–2), `Analyzer._scan_unsupported` and `analyze_rule` (step 3), and `core.out_of_core`
(steps 4–6) of the frozen sources listed in `checker/FROZEN_v1.5.txt` (v1.5 added the tag
`absent_arg:synthetic_vs_scraped`; `checker/FROZEN_v1.4.txt` is the v1.4 procedure without it). The regression tests are
`tests/test_v14.py` (`OUT_OF_CORE`, in-core lists) and `tests/test_v14_review3.py`.

**Inputs.**
- An alerting rule r: its `expr` and `labels`.
- The recording-rule index of r's corpus: a list of recording rules, each with `record`, `expr`, `labels`, source
  repository and file.
- The identity labels Id = {instance, pod, node, kubernetes_node, nodename, host, hostname, container, endpoint,
  target, job_instance, pod_name}. The fuzzer uses {instance, pod}, plus container when its schema B is on.
- The non-pinning identity labels {container, endpoint}. Pinning labels = Id minus these.

**Versions.** PromQL syntax of the Python package `promql-parser` 0.10.0; semantics of Prometheus 3.15.0.

### 8.1 Parse and expand

1. **Parse** `expr`. If parsing fails, r ∉ F (`parse_failure`).
2. **Expand recording rules.** Visit every vector selector, including those inside range selectors and inside
   definitions already being expanded.
   - **Name.**
     - With an equality matcher `__name__="n"`, the name is n.
     - With no name (only other `__name__` matchers, or none), the selector is a raw selector. It is
       `name_matcher_may_select_recording_rule` (r ∉ F) unless some `__name__=~"R"` has a regex R that cannot
       match `:`. R can match `:` if it contains an unescaped `:` or `.`, a negated class, `\S`, `\W`, `\D`, `\p`
       or `\P`, or a class range spanning `:` such as `[0-z]` (D60, D79).
     - If such an R fully matches the name of an indexed recording rule, the selector is
       `name_matcher_selects_recording_rule` (r ∉ F).
   - **Lookup** of name n. The definitions of n are taken from the same file as the referring rule, else from the
     same repository directory, else from the same repository (D9).
     - No definition: the selector is raw if n contains no `:`. If n contains `:`, the reference is unresolved
       and r ∉ F (`recording_rule_name_inferred`, D62).
     - Otherwise the reference is replaced by the union of its definitions. Definitions whose static labels
       contradict an equality matcher of the selector are dropped, unless that would drop all of them.
     - A definition is expanded recursively, with its own file as context. A cycle, a depth above 12, or a
       reference whose definitions all fail to parse makes r ∉ F (`recording_rule_name_inferred`).
     - A referenced recording rule's output = its definition's output with the static labels set.

### 8.2 F (T2_DISCHARGE §10.7)

3. **r ∉ F** if any node of the expanded tree (definitions included) is one of:
   - an aggregation other than sum, count, min, max, avg, stddev, stdvar, group (in particular topk, bottomk,
     count_values, quantile, limitk, limit_ratio);
   - a call to label_replace, label_join, quantile_over_time, info, or to any function that is not a PromQL 3.15
     function;
   - a subquery;
   - an `@` modifier;
   - a selector that can read `ALERTS` or `ALERTS_FOR_STATE`: its name is one of them; or it has no name and a
     `__name__` matcher that is `=` to one of them, `=~` with a regex fully matching one of them, `!=` or `!~`
     (D75);
   - or the rule's `labels` contain `$value` or `.Value`, or a `{{ … }}` template whose body calls `query` (D61).

### 8.3 Whitelists (D103)

4. **r ∉ F_core** if the expanded tree contains:
   - a function call outside **CORE_FNS** (47 functions):
     - range functions: rate, irate, increase, delta, idelta, deriv, predict_linear, changes, resets,
       avg_over_time, min_over_time, max_over_time, sum_over_time, count_over_time, last_over_time,
       stddev_over_time, stdvar_over_time, present_over_time;
     - absence: absent, absent_over_time;
     - element functions: abs, ceil, floor, round, sqrt, exp, ln, log2, log10, sgn, clamp, clamp_min, clamp_max,
       sort, sort_desc, timestamp;
     - time-of functions: hour, minute, month, year, day_of_month, day_of_week, day_of_year, days_in_month;
     - constants and conversion: time, vector;
     - classic histograms: histogram_quantile.

     Outside it, in F: `scalar` (its own tag, 8.5) and acos, acosh, asin, asinh, atan, atanh, cos, cosh, deg,
     double_exponential_smoothing, first_over_time, histogram_avg, histogram_count, histogram_fraction,
     histogram_stddev, histogram_stdvar, histogram_sum, holt_winters, mad_over_time, pi, rad, sin, sinh,
     sort_by_label, sort_by_label_desc, tan, tanh, ts_of_first_over_time, ts_of_last_over_time,
     ts_of_max_over_time, ts_of_min_over_time. The reason code is `out_of_core:fn:<name>`.
   - an aggregation outside **CORE_AGGS** = {sum, count, min, max, avg, stddev, stdvar, group}, the same set as F.

   **Allowed otherwise, without restriction:**
   - binary operators: arithmetic `+ - * / % ^ atan2`; comparisons `== != > < >= <=`, as filters or with `bool`;
     set operators `and or unless`;
   - matching modifiers `on(L)`, `ignoring(L)`, `group_left(I)`, `group_right(I)`, subject to 8.5;
   - aggregation modifiers `by (L)`, `without (L)`;
   - label matchers `= != =~ !~` on non-name labels;
   - range selectors `[d]`, offsets `offset d` with d ≥ 0, number literals (including negative ones), parentheses.

### 8.4 Definitions used by the tags

Below, recording-rule references are expanded and "below n" includes recording-rule definitions.
- **strip(n):** n without enclosing parentheses.
- **type(n):** a number is a scalar. `scalar(…)`, `time()` and `pi()` are scalars; other calls are vectors. A
  binary operator is a scalar iff both operands are scalars; set operators are vectors. Selectors and aggregations
  are vectors; range selectors are matrices.
- **const(n):** no selector and no recording-rule reference occurs below n (e.g. `vector(0)`, `time() - 3600`).
- **filter(n):** n contains a comparison without `bool`, an `and` or an `unless`.
- **shape(n)** ∈ {a finite label set, FULL, ABSENT}:
  - parentheses and unary minus: shape of the operand;
  - selector, recording-rule reference, range selector, subquery: FULL;
  - aggregation: ∅ without grouping, L for `by (L)`, FULL for `without (L)`;
  - `vector(c)`: ∅;
  - `absent`, `absent_over_time`: ABSENT;
  - `histogram_quantile(φ, b)`: shape(b) − {le} if shape(b) is a set, else shape(b);
  - any other call: the shape of its first vector- or matrix-typed argument, ∅ if none;
  - `a and b`, `a unless b`: shape(a);
  - `a or b`: shape(a) if shape(a) = shape(b), else FULL;
  - scalar–vector operators: the vector side's shape;
  - vector–vector operators:
    - `on(L)` one-to-one: L;
    - otherwise s = shape(b) for `group_right`, shape(a) else; with `group_x(I)` and s a set: s ∪ I; else s.

  Two shapes are equal iff they are the same set, or both FULL, or both ABSENT. **Equal shape does not imply
  equal runtime label sets (D100).**
- **out(n)** = (known, X). Either "at most the labels X" (known) or "any labels except X" (unknown):
  - numbers, `vector`, `scalar`, `time`, `pi` and argument-less calls: (known, ∅);
  - selectors, range selectors, subqueries, `absent*`, and range functions over a raw selector:
    (unknown, ∅);
  - recording-rule reference: the union over its definitions of out(definition) ∪ (known, static label names);
  - aggregation without grouping: (known, ∅);
    - `by (L)`: (known, L ∩ X) if the input is known, else (known, L − X);
    - `without (L)`: (known, X − L) if known, else (unknown, X ∪ L);
  - `histogram_quantile`, `histogram_fraction`: the bucket argument's out with `le` removed;
  - other calls: out of the first argument (for a range selector over a recording rule: that rule's out);
  - binary operators:
    - scalar–vector: the vector side's out;
    - `and`, `unless`: out of the left side;
    - `or`: the union of both sides;
    - one-to-one `on(L)`: (known, L ∩ X) if known, else (known, L − X);
    - one-to-one `ignoring(L)`: (known, X − L) if known, else (unknown, X ∪ L);
    - plain one-to-one: out of the left side;
    - `group_left(I)` / `group_right(I)`: out of the "many" side ∪ (known, I).

  The union of (known, A) and (known, B) is (known, A ∪ B). With exactly one side known (known, A) and the other
  (unknown, B), the result is (unknown, B − A). The union of (unknown, A) and (unknown, B) is (unknown, A ∩ B).
- **Gate side.** The right operand of `and` or `unless` and everything below it. **In a gate:** below some gate
  side.
- **Output path.** Start at the root. Descend through parentheses, unary minus, recording-rule definitions, the
  left operand of `and`/`unless`, both operands of `or`, the vector-typed operands of arithmetic operators and
  `bool` comparisons, and the vector-typed arguments of functions other than `absent`/`absent_over_time` (not
  range-selector arguments). Do not descend into aggregations or comparisons without `bool`.
- **Condition:** a comparison without `bool`, an `and` or an `unless`.

### 8.5 Excluded constructs (`core.CORE_EXCLUDED`, 29 tags in v1.5)

5. **r ∉ F_core** if the expanded tree has any of these:

| tag | exact syntactic condition |
|---|---|
| `or:label_different` | `a or b` with no matching modifier, neither a nor b const, and shape(a) ≠ shape(b) |
| `or:on()` / `or:on` / `or:ignoring` | `a or on() b` / `a or on(L≠∅) b` / `a or ignoring(L) b`, neither a nor b const |
| `or:const_lhs` | `a or b` with a const and b not const |
| `or:const_fallback:on()` | `a or on() c` with c const |
| `or:const_fallback:nested` | `a or c` with c const, where a contains another `a' or c'` with c' const and a' not const |
| `or:const_fallback:maybe_unlabelled` | `a or c` with c const, out(a) = (unknown, X) and every identity label in X |
| `param_nonconst:clamp` / `param_nonconst:round` | `clamp`, `clamp_min`, `clamp_max` (resp. `round`) with a parameter after the first argument that is not a number literal after strip |
| `fn:scalar` | any call to `scalar` |
| `time_fn:no_arg` | a time-of function (hour, minute, month, year, day_of_month, day_of_week, day_of_year, days_in_month) without an argument |
| `time_fn:over_condition` | a time-of function whose argument contains a filter |
| `predict_linear:gate` | a `predict_linear` call in a gate |
| `match:on()` | a vector–vector arithmetic operator or comparison with `on()` (empty list) |
| `set:and:on()` / `set:unless:on()` | `and on()` / `unless on()` |
| `rec_static_identity_label` | a referenced recording rule whose static labels set an identity label |
| `scrape_synthetic_value:absent_only` | the selectors not below `absent`/`absent_over_time` are non-empty and all have a scraper-synthetic name, and some selector below them does not. Scraper-synthetic names: up, scrape_samples_scraped, scrape_samples_post_metric_relabeling, scrape_series_added, scrape_body_size_bytes, scrape_duration_seconds, scrape_timeout_seconds, scrape_sample_limit (D104) |
| `set:synthetic_vs_scraped` | an `and`/`unless` x in the gate side of an `and`/`unless`, the gate side itself included. Let N(s) = the names of the selectors of x's operand s not below `absent*`. Both N(lhs) and N(rhs) are non-empty, one is all scraper-synthetic and the other has no scraper-synthetic name |
| `cmp:vector_threshold:filtered` | a comparison without `bool` between two vectors whose right operand contains a filter |
| `cond_under_join:no_cmp_above` | on the output path, a condition with a non-set binary operator that has two vector operands and is not a comparison without `bool` (vector–vector arithmetic or `bool` comparison) above it on the path. A condition met before such an operator ends the path, except that the left operand of `and`/`unless` continues it |
| `cond_under_or_under_op:no_cmp_above` | on the output path, a condition below an `or` that is itself below an arithmetic operator, a `bool` comparison or a function (in that order from the root). Again the left operand of `and`/`unless` continues the path |
| `join_under_aggregation:same_leaves_pooled_partner` | below an aggregation, a non-set vector–vector operator whose two operands read the same set of selectors (name and matchers, offsets ignored) and of which exactly one operand is (after strip) an aggregation |
| `unary_minus` | a unary minus applied to an expression |
| `name_matcher_only` | a raw selector without a metric name after step 2 |
| `offset:negative` | a selector or recording-rule reference with a negative offset |
| `hist_arg:gated` | `histogram_quantile` or `histogram_fraction` whose last argument contains a set operator, a comparison without `bool`, or an operator with two vector operands |
| `absent_arg:synthetic_vs_scraped` (v1.5) | an `unless` or `or` x in the first argument of `absent`/`absent_over_time`. With N(s) = the names of the selectors of x's operand s not below a nested `absent*`: both non-empty, one all scraper-synthetic and the other without a scraper-synthetic name |

   The tags `fn:<name>` and `agg:<name>` of step 4 are not listed; their reason code has the same form.

### 8.6 Decision

6. r ∈ F_core iff steps 1–3 put r in F and steps 4–5 find nothing. The checker reports every construct found
   (`out_of_core`), not only the first.
7. For a fixed rule text, recording-rule index and identity set, the procedure is deterministic. Only
   `or:const_fallback:maybe_unlabelled` depends on the identity set (0 corpus rules with the default set, §3).
