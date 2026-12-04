# PROTOCOL — C1: fresh, contract-aligned mechanical reference for silencecheck v1.6.1 (Paper S)

Folder `corpus/evalset/mechanical_v2/` (the only folder written). Written 14 Oct 2026 (IST) **before the sample was
drawn and before any frame rule was searched**. "Protocol-locked before execution (hash recorded locally)", not
pre-registered in an external registry. SHA-256 of this file and of the code/inputs, with the UTC lock time, are in
`PROTOCOL.sha256`. Any later change is an amendment in `AMENDMENTS.md` (dated, with the reason); results are never
re-run to change an outcome. Review items addressed: F2 and P1 (`reviews/REVIEW_SAC_FULL_DEADLINE_INDEPENDENT.md`),
the study plan C1.

## 0. What happened before the lock (development; disclosed)

- Read: the study plan C1, review F2/P1, `corpus/evalset/mechanical/` (MECHANICAL_TRUTH.md, PREREG.md, code),
  `checker/v161/V161_REPORT.md` §5/§9/§10, `checker/v161/silencecheck/{contract.py,config.py,contracts_exp.json}`
  (to state the declared contract; no checker code is imported or run), `checker/v161/witness_mj/` (multi-job witness
  design only).
- Wrote `mech2.py` (declared world generator + tier-B hook), `run_ref.py` (driver), `kat2.py` (known-answer tests),
  `frame.py` (frame, strata, units), `plan.py` (sample-size planning from stratum sizes and assumed rates only),
  `draw_sample.py` (sampling), `stats2.py` (beta/t quantiles, Clopper–Pearson, Korn–Graubard; checked against the
  old `stats_util.clopper_pearson` on 5 cases), `score.py` (all of §6; self-test on synthetic labels over the real
  frame: Korn–Graubard coverage of the population precision/recall 0.995 / 0.960 in 200 synthetic samples).
- KATs: 22 hand-written rules × 2 contracts = **44/44 as expected**, every positive replayed by promtool 3.15.0
  (`_kat/kat_results.json`; expectations in §5.6).
- Development runs **only on the 200 original evaluation rules**, which are outside the new frame (§2):
  (i) the original-contract driver reproduces the old G-mech rows of 27 of them exactly (status and number of worlds,
  `_dev/dev_original.jsonl` vs `../mechanical/results/mech_default.jsonl`); (ii) the declared generator was tuned
  **once**: with job modes (one 0.4, two 0.4, each 0.2) and collision probabilities (0.5, 0.7) it did not witness E110
  (`avg by (instance) (rate(windows_cpu_time_total{mode="idle"}[2m]))`, which needs ≥ 3 jobs on one endpoint and has
  an independent multi-job witness in `checker/v161/witness_mj`); the parameters were raised to (0.3, 0.35, 0.35) and
  (0.6, 0.8) (`_dev/dev_declared_gen0.jsonl` keeps the first run) and the world bound of the declared search set to
  4,000; (iii) a declared run over all 200 old evaluation rules (`_dev/dev200_declared.jsonl`, "gen1") found two
  generator defects, fixed **before the lock** ("gen2"): job values under a `job=~` regex were made distinct per
  target, so targets of one job never pooled (E052 and E200, witnessed under the original schema, came out N), and an
  unsatisfiable selector (E051, `integration!~".*"`) gave a vacuous N instead of OUT-OF-MODEL. gen2 draws job values
  by the world's job mode (shared / two / per target, also under regex matchers), adds per-target values that
  substitute an index for a regex wildcard, and checks every raw selector's matcher set for satisfiability as the
  old generator does. Re-run of the 35 old rules with job/instance matchers plus E051/E052/E200 under gen2
  (`_dev/dev_jobinst_declared_gen2.jsonl`): every old original-schema witness (T2) is also witnessed under the
  declared contract; the only original-N → declared-H change is E031 (two jobs on one fixed endpoint); E051 is
  OUT-OF-MODEL. KATs re-run under gen2: 44/44. The dev runs are development and context only (they are not this
  protocol's estimate).
- `frame.py` and `plan.py` were run (they read stratum membership, never a reference label).

## 1. Questions

- **Q1 (primary).** Under the declared/default identity contract (`SILENCECHECK_CONTRACT=exp`), how accurate is
  silencecheck **v1.6.1** against a mechanical reference whose worlds respect the same declared contract, on fresh
  rules disjoint from the original 200: design-weighted precision and recall with design-based intervals; the
  unsupported share; the unresolved share; every false positive and false negative with its mechanism.
- **Q2 (factorial).** On the same sample, against a reference built with the **original** identity schema (the old
  harness unchanged): v1.6.1 with the original contract (`SILENCECHECK_CONTRACT=def`) and frozen v1.5. Cross cells
  (a checker contract scored against the other contract's reference) are reported as contract-mismatch
  diagnostics, never as accuracy.
- **Q3 (baselines).** The naive detector and strict pint (stored per-rule outputs) against both references.

## 2. Sampling frame

- **Population:** the 8,311 lineage-deduplicated union rules (`corpus/stats_clustered/rule_families.jsonl`, keys
  `<corpus>/<rule_id>`; union membership `corpus/github/combined_union.jsonl`).
- **Exclusions (in this order):** (a) the 200 original evaluation rules (`_SAMPLE_KEY_HIDDEN_from_coders.json`):
  200; (b) **repository-disjointness:** every rule whose repository unit contains an original evaluation rule: 2,491.
  The repository unit is `subsource`: the GitHub `owner/repo`, and for the three curated collections
  (kube-prometheus, awesome-prometheus-alerts, monitoring-mixins) the upstream unit inside the collection (945 units;
  the "repository (curated split)" clustering of V161_REPORT §10); (c) **family-disjointness:** every rule whose F1
  expression family (`F1_canonical`, label values and numbers abstracted) contains an original evaluation rule: 399.
- **Frame:** 5,221 rules, 781 repository units, 4,256 sampling units (`frame/FRAME_RULES.jsonl`,
  `frame/FRAME_UNITS.jsonl`, `frame/FRAME_SUMMARY.json`).
- **Documented overlap:** none by rule, repository unit or F1 family. The three curated collections are each one
  GitHub repository; the frame shares those top-level repositories (not their upstream units) with the original
  sample. Full top-level disjointness would remove the curated collections entirely (frame 4,179 rules), so it is not
  used; a sensitivity analysis restricted to GitHub-sourced units is reported (§6.6 SA8).
- **Near-duplicate removal:** the sampling unit is the cell (stratum, F1 family): near-identical rules (same F1
  canonical form) form one unit; a sampled unit is represented by one member rule chosen uniformly at random. 8 F1
  families span two strata and form two units each.
- **Consequence:** the frame is not the corpus; repository-disjointness removed rules unevenly (unsupported rules:
  8.3 % of the corpus, 3.8 % of the frame). Estimates refer to the frame; a corpus re-weighting is a sensitivity (SA6).

## 3. Stratification, sample size, selection

### 3.1 Strata (v1.6.1 declared contract, stored outputs)

From `checker/v161/deltas/results/union_v161_exp.jsonl` (stored v1.6.1 verdicts; the checker is not run) and the
witness campaigns (`checker/results/*_witness.jsonl` confirmed rows, `checker/v16/deltas/results/witness_new_*.jsonl`,
`checker/v161/witness_mj/results/mjw_new.jsonl`; same rule as `checker/v161/deltas/uncertainty_v161.py`):

| Stratum | Definition | Corpus rules | Frame rules | Frame units N_h |
|---|---|---:|---:|---:|
| S1 flagged-witnessed | level L3 and a confirmed campaign witness | 1,802 | 1,112 | 937 |
| S2 flagged-unconfirmed | level L3, no campaign witness (incl. the 7 known XT1/XS1 false positives) | 440 | 260 | 226 |
| S3 conditional | not L3, assurance `conditional` | 197 | 158 | 145 |
| S4 not flagged | not L3, assurance `safe-under-declared-schema` | 5,186 | 3,493 | 2,778 |
| S5 unsupported | level `unsupported` | 686 | 198 | 170 |

Stratum membership uses checker outputs and campaign witnesses only to define strata (known inclusion
probabilities); it never enters a reference label.

### 3.2 Allocation (phase 1: 350 units)

| | S1 | S2 | S3 | S4 | S5 | total |
|---|---:|---:|---:|---:|---:|---:|
| n_h | 100 | 60 | 25 | 145 | 20 | **350** |

### 3.3 Justification

`plan.py` (`frame/PLAN.json`) computes linearised 95 % half-widths of the unit-level precision and recall of v1.6.1
(declared) from the frame's N_h and **assumed** planning values (in-model rate q_h, hazard rate p_h): central
S1 (0.95, 0.92), S2 (0.85, 0.5), S3 (0.9, 0.1), S4 (0.9, 0.02), S5 (0.2, 0.4); pessimistic and optimistic variants.
For 350 units: precision ±0.048 (central; ±0.060 pessimistic; ±0.037 optimistic); recall ±0.059 (central; ±0.076;
±0.044). Recall is governed by the rare hazards in the large S4 stratum, so a ±0.05 recall target needs either a low
S4 hazard rate or more S4 units; hence the pre-specified top-up (3.5). 250 units would give ±0.054 / ±0.078 (central).
Compute is not binding (≈ 5–20 s per rule and contract).

### 3.4 Selection (seeds)

Within each stratum the units, sorted by `unit_id` (= "U" + SHA-1(stratum | F1)[:10]), are shuffled with
`random.Random("c1-sample-20261014:<stratum>")`; phase 1 takes the first n_h. The member rule of a unit is
`random.Random("c1-member-20261014:<unit_id>").choice(sorted(members))`. Inclusion probabilities: unit
π_u = n_h / N_h; member rule π = n_h / (N_h · m_u) (m_u = rules in the unit). Output: `sample/SAMPLE.jsonl`,
`sample/SAMPLE_UNITS.csv`. `draw_sample.py` refuses to run before `PROTOCOL.sha256` exists and never redraws.

### 3.5 Pre-specified phase 2 (top-up)

After phase 1 is scored, if the primary recall interval (§6.4, Korn–Graubard) of v1.6.1-declared has half-width
(max of the two sides) **> 0.06**, the next 100 S4 units of the same permutation are added (`draw_sample.py --phase2`),
searched with the identical procedure, and all analyses are reported for phase 1 and for phase 1+2 (n_S4 = 245;
weights N_h/n_h with the final n_h). Otherwise no top-up. No other adaptive step exists.

## 4. Systems (stored outputs; read by `score.py` only after both reference runs are complete)

| System | Source | "warns" |
|---|---|---|
| v1.6.1 declared (exp) | `checker/v161/deltas/results/union_v161_exp.jsonl` | `level == "L3"`; `unsupported` = abstains |
| v1.6.1 original (def) | `checker/v161/deltas/results/union_v161_def.jsonl` | `level == "L3"`; `unsupported` = abstains |
| v1.5 (frozen, original) | `checker/results/{pilot,pilot_mixins,github}_checker.jsonl` | `level == "L3"`; `unsupported` = abstains |
| naive detector | `baselines/raw/analysis/per_rule.jsonl` `naive` | true |
| strict pint | same file, a `pint` finding starting with `promql/aggregate [keep instance]` | present (as the old analysis) |

## 5. Reference procedure

### 5.1 Hazard property (shared by both references; unchanged)

`checker/fuzz/prop.py` `check()` + `support.py` with the Prometheus 3.15.0 engine (fuzz oracle `oracle.exe`), exactly
as `../mechanical/PREREG.md` §2.1: an alert key fires in the control world from t_pre to the end, fires in the loss
world at t_pre, is absent at every post-drain evaluation to the end, and the loss is L3 on the value path (tier A).
`for`/`keep_firing_for` = 0; C3 not assumed (recorded); engine errors and duplicate alert keys exclude a world.

### 5.2 Original-schema reference ("original")

The old harness **unchanged**: `../mechanical/mechsearch.py` `build_world(schema="default")` and `search()` (pinning
labels instance, pod, node, kubernetes_node, nodename, host, hostname, target, job_instance, pod_name;
`container`/`endpoint`/`job`/others are data labels), seeds `gmech-20261013:default:<rule_id>:<j>`, **2,000 worlds**,
stop at the first selector-hidden + C3-admissible witness. Only differences: oracle workers 1–2 (results do not
depend on it) and a wall-clock cap of 3,600 s per rule (old: 1,200 s with 8 workers); a capped rule is marked.

### 5.3 Declared-contract reference ("declared"; `mech2.build_world_declared`)

The declared contract of v1.6.1 (`contracts_exp.json`: I = {instance, job}, P = {instance}; `instance` pins only
together with `job` unless one job value is established): the **target key is (job, instance)**. World generator:
- K ∈ {2..6} targets e1..eK, `nbad` ∈ [1, K−1] bad targets (as the old bound).
- Every target has an identity (job, instance); all its series carry both values; no two targets share both.
  Identity anchors: the job/instance matcher sets of every series template (and the empty set); a target draws an
  anchor and identity values that satisfy it (equality value; regex samples or per-target values that substitute an
  index for a wildcard; negative matchers avoided). Job mode per world: one job (0.3), two jobs alternating (0.35),
  one job per target (0.35) — applied to unconstrained and regex-constrained job values alike. Instance collisions per
  world with probability 0.6: then a target reuses an admissible instance value of an earlier target of another job
  with probability 0.8 (one endpoint scraped by several jobs, or a relabelled instance); otherwise a fresh value.
  Every raw selector's own matcher set must be satisfiable, else OUT-OF-MODEL (as the old generator).
- Templates as the old generator (each selector's matcher set plus one complement per matcher). A template is placed
  only on targets whose identity satisfies its job/instance matchers; presence among them as the old generator
  (all 0.6 / bad 0.1 / good 0.1 / random subset 0.2; scraper families on all).
- Every other label is a **data label**: per world "shared" (0.6), "split" in two values (0.2) or "per target" (0.2)
  (values from the old `label_value`, which also satisfies matchers).
- Values, value grid, counters/ramps/histogram buckets, timing, loss patterns (removal or scrape failure of a strict
  subset; the bad targets with probability 0.6) exactly as the old generator.
- **Tier-B hook:** prop.py's `own_lost` (D37: "the key carries a pinning identity value of a lost target") is read
  under the declared contract: true iff the key carries `instance` and every relevant target (one owning a series a
  raw selector of the rule selects) with that instance value — and with the key's `job`, if the key carries `job` —
  is lost. Original worlds keep the frozen function.
- Seeds `gmech2-20261014:declared:<rule_id>:<j>`, **4,000 worlds**, same stopping rule, cap 3,600 s. The index of the
  first tier-A world is recorded (SA3).
- **Independence:** no checker module is imported or called; the checker's ownership inference is not used. The
  only shared element is the contract (which labels identify a target). The reference shares the formal model and
  the contract with the checker; it is independent of the checker's analysis.

### 5.4 Confirmation

Every found world is exported as a promtool rule-unit test with the **original rule text** (and its recording rules),
alert renamed `A`, `for` 0, control and hazard groups, and replayed with promtool 3.15.0 (`witnesses/<contract>/`).

### 5.5 Labels (per rule and contract)

**H = HAZARD-WITNESSED** (promtool SUCCESS); **N = NONE-WITHIN-BOUND** (≥ 1 buildable world, no hazard found;
a failed bounded search, **never "safe"**); **OOM = OUT-OF-MODEL** (outside the harness grammar — undefined or
multiply-defined recording rule, `topk`/`quantile`/`count_values`, `label_replace`/`label_join`, subquery, `@`,
`__name__` matcher, parse error, unsatisfiable/unsampled matcher, no buildable world — or WITNESS-REPLAY-FAILED, or
ERROR). Sub-flags of N: *vacuous* (no world fired) and *truncated* (cap hit).

### 5.6 Known-answer tests (must pass before the run; they do)

`kat2.py`: k01–k16 of the old KATs (original-schema expectations unchanged) plus k17–k22; declared expectations:
k04 `max by (instance) (x) > 3` H; k10 `sum by (node) (x) > 5` H; k17 `max by (instance) (x{job="a"}) > 3` N;
k18 `avg(x{instance="h:9101"}) < 1` H; k19 `(x{job="a"} > 1) and on(instance) (y{job="b"} > 0)` H (review N2);
k20 `sum by (job, instance) (x) > 5` N; k21 `sum by (pod) (x) > 5` H; k22 one-job join N; all other rows as the
original expectations. Original-schema expectations of k17–k22: all N.

## 6. Scoring (`score.py`)

### 6.1 Confusion

Per (system, reference): reference positive = H, negative = N, OOM excluded (unknown; counted and reported).
Prediction = "warns" (§4). Matched cells (accuracy): v1.6.1-exp × declared (**primary**), v1.6.1-def × original,
v1.5 × original. Cross cells: v1.6.1-exp × original, v1.6.1-def × declared, v1.5 × declared (diagnostic). naive and
pint × both references.

### 6.2 Scopes

(a) **all in-model units** (abstention = no warning; primary); (b) system-supported in-model units (checkers only).

### 6.3 Estimands and weights

- **Primary: unit level over the frame** (each near-duplicate family/stratum cell counts once): w_u = N_h / n_h.
- Secondary: rule level over the frame: w = N_h · m_u / n_h (Horvitz–Thompson for the member rule's unit).
- Sensitivity (SA6): corpus post-stratification: rule-level weights rescaled so that each stratum totals its count
  among the 8,111 non-evaluation corpus rules (assumes the frame's within-stratum accuracy holds for excluded rules).

### 6.4 Statistics

- Weighted TP/FP/FN/TN; precision, recall, specificity, F1. Precision and recall are domain proportions
  (precision: hazard share among warned in-model units; recall: warned share among hazard units).
- **Primary interval: Korn–Graubard 95 %** (Clopper–Pearson with the effective sample size from the stratified
  Taylor-linearised variance with finite-population correction, truncated at the domain's sampled-unit count and set
  to it when the variance is 0; df-adjusted with df = sampled units − strata).
- Also: stratified bootstrap percentile (B = 10,000; resample units within strata; seed 20261014); **repository-
  clustered bootstrap** percentile (B = 10,000; resample the sampled repository units with replacement, each with all
  of its sampled units and their design weights; seed 20261015); unweighted counts with Clopper–Pearson (enriched
  sample, descriptive).
- **Unsupported share:** weighted share of frame units on which the system abstains (`unsupported`), all units.
- **Unresolved share:** weighted share of warned units that are not witnessed — split into N (search exhausted) and
  OOM — among warned units; and the OOM share of all units per reference.
- Per-stratum H/N/OOM counts and witness facts (selector-hidden, C3-admissible; declared: instance collision in the
  world, loss splitting a collision, identical copies = W-dup vs W-diff).

### 6.5 Disagreements

Every warned-N (false positive) and unwarned-H (false negative) of the matched cells and of v1.6.1-exp × declared is
listed with rule, stratum, expression and a mechanism category assigned after the run (descriptive, not a test).

### 6.6 Sensitivity analyses (pre-specified)

- **SA1 search-exhausted:** (a) N as negative (primary); (b) vacuous or truncated N as unknown; (c) **all N
  excluded** as unknown: recall is unchanged (it uses H only); precision is then only bounded,
  [TP / (TP + FP_N), 1], reported as that interval.
- **SA2 out-of-model bounds:** warned OOM as FP / as TP, unwarned OOM as TN / as FN.
- **SA3 declared bound:** H only if the first tier-A world index < 2,000 (the old bound size).
- **SA4 witness quality:** only selector-hidden and C3-admissible witnesses count as H (others → unknown).
- **SA5 declared copies:** witnesses whose loss splits an instance collision with non-identical copies (W-diff) →
  unknown.
- **SA6 weighting:** unit level (primary), rule level, corpus post-stratified.
- **SA7 phase:** phase 1 only vs phase 1+2 (if §3.5 triggers).
- **SA8 GitHub-only:** units whose member rule comes from GitHub (top-level repository-disjoint from the original
  sample).

## 7. Decision rules (fixed now)

- **D1** The paper's current-release accuracy is the primary cell (v1.6.1-exp × declared, unit level, all in-model,
  N as negative) with its Korn–Graubard interval, stated with the unsupported and unresolved shares and SA1(c). The
  old 0.951 / 0.967 remain v1.5 / original-schema history; the 0.841 is superseded as a contract-misaligned figure.
- **D2** Precision "drops materially" if the primary point estimate < 0.85 or its lower bound < 0.80. Then: report
  it, list the false-positive mechanisms, and recommend a narrower supported fragment — the largest subset definable
  **before** looking at the reference (by stratum, e.g. witness-backed warnings S1, or by checker class/shape) whose
  estimated precision is ≥ 0.90 — with unconfirmed warnings presented as "needs witness", never relabelled safe.
- **D3** Recall < 0.90 (point) → report every false-negative mechanism and state the scope limit.
- **D4** Unsupported share > 10 % or unresolved share among warned units > 15 % → both must be printed next to
  precision/recall wherever they are quoted.
- **D5** Contract factorial: schema effect = v1.6.1-exp × declared vs v1.6.1-def × original; version effect =
  v1.6.1-def vs v1.5 under the original reference. Cross cells are not accuracy.
- **D6** NONE-WITHIN-BOUND is never reported as safe; OOM is never counted as safe or as a hazard except in SA2.

## 8. Deviations, resources, files

- Deviations: `AMENDMENTS.md`. Status: `STATUS.md`. Results: `RESULTS.md`; ledger proposals: a numbers ledger (not included).
- Resources: local, at most 2 concurrent search processes (one per contract) with oracle workers ≤ 1 each, or one
  process with 2 workers; no cluster job (estimated runtime < 3 h).
- Environment: Python 3.12.10, promql-parser 0.10.0, PyYAML 6.0.3, numpy 2.5.3; promtool 3.15.0
  (revision 5241a27f); fuzz oracle `checker/fuzz/oracle/oracle.exe` (Prometheus v0.315.0 engine).
