# E3 PROTOCOL: out-of-model check of the static checker in the real Prometheus rule engine (camera-ready, ACM SAC 2027)

Answers review points R3.3 and R2.3 (plan `REVIEW_ANALYSIS_AND_CAMERA_READY_PLAN_SAC2027.md` Section 3.2, row E3;
framing rules RV19, RV20). Written 24 Nov 2026 before any E3 run. The SHA-256 of this file is recorded in
`..\EXP_LOG.md` before the first run (R14); harness files are hashed in `HARNESS_LOCK.md` before the first counted
rule is run. Changes after the lock go to `AMENDMENTS.md`.

## 0. Questions

The paper's accuracy figures (precision 0.915, recall 0.977) are measured against a reference that shares the
checker's formal model and identity contract (`corpus\evalset\mechanical_v2`, `mechanical_v3`): its input worlds are
built from the declared contract, and a hazard is defined in that model. Reviewer 3: "tests that use the same
assumptions as the proposed method".
- **Q1 (out-of-model agreement).** On a stratified sample of the checker-evaluation rules, when each rule is executed
  in the real Prometheus rule engine (promtool 3.15.0 rule tests) on input series from a scenario generator written
  independently of the checker and of its reference, how often does an unsupported recovery actually occur, and how
  well do the checker's flags agree with it (precision, recall, with exact intervals)?
- **Q2 (reference realism).** How often does the engine reproduce the in-model reference's labels on the same rules?
- **Q3 (strata table, R2.3).** Population, sample, weights and exclusions of the five strata, for the paper.

## 1. Independence (what is and is not shared)

- **Not shared:** no checker module, no reference module (`mech2.py`, `mechsearch.py`, `prop.py`, `support.py`), no
  checker output other than the verdict being scored, and no witness world is imported, called or copied. Selectors
  are read with the official Prometheus PromQL parser (Go module of the Prometheus release that matches promtool
  3.15.0, or the closest published one, recorded in `HARNESS_LOCK.md`), not with the checker's parser. Input worlds
  come from a deployment-shaped scenario generator (Section 4), not from the identity contract. The oracle is
  promtool's rule-test runner (the real rule manager, with the rule's own `for` and `keep_firing_for`), not the
  reference's evaluator.
- **Shared:** the public rule texts, the recording-rule lookup convention of the corpus (same file, then same
  directory, then same repository), and the paper's definition of an unsupported recovery: a resolution caused by a
  hidden partial loss while the fault persists, not by the total loss of the alert key's own evidence (Section 4.4).

## 2. Frame, strata and sample

- **Frame and strata:** as `mechanical_v2\PROTOCOL.md` Sections 2 and 3.1 (5,221 held-out rules, 4,256 sampling
  units; S1 flagged-witnessed N = 937, S2 flagged-unconfirmed 226, S3 conditional 145, S4 not flagged 2,778, S5
  unsupported 170). The 875 units of the combined in-model sample (phase 1 350 + top-up 525) are each an equal-
  probability sample of their stratum's frame units (S3 and S5 censuses).
- **E3 sample:** within each stratum, the units of the 875-unit sample, sorted by `unit_id`, are shuffled with
  `random.Random("e3-oom-20261124:<stratum>")` and the first n_h are taken, with the same member rule as in the
  in-model study: **S1 30, S2 25, S3 20, S4 50, S5 25 (150 units)**. Each E3 sample is an equal-probability sample of
  its stratum's frame units (subsample of an equal-probability sample), so the design weight is N_h / n_h.
  S4 gets the most units because it dominates the frame and decides recall. No unit is replaced.
- **Checker verdict scored:** v1.6.2, declared contract, stored outputs (`v162_exp` in `mechanical_v2\results\PER_UNIT.csv`
  and `mechanical_v3\results\PER_UNIT_TOPUP.csv`): *warns* = level L3; `unsupported` = no warning (as in the in-model
  study). In-model reference label: `ref_declared` (H, N, OOM) from the same files.

## 3. Rule material

For each sampled member rule: `expr`, `for`, `keep_firing_for` and `labels` from `corpus\<corpus>\rules.jsonl`; its
recording-rule dependencies resolved recursively from `corpus\<corpus>\recording_rules.jsonl` by the corpus convention.
The test rule file holds the alert renamed `E3_ALERT` with its original `for` and `keep_firing_for`, and the resolved
recording rules unchanged. A rule is **excluded (X)** if it does not parse, if a recording rule it reads is undefined or
defined more than once with different expressions, if a range window or offset exceeds 26 h, or if promtool reports an
error; each exclusion is listed with its reason.

## 4. Engine procedure (per rule)

### 4.1 Scenario generator (`harness\scengen.py`)

A scenario is one deployment of a replicated service, drawn from a seeded RNG
(`e3oom-20261124:<rule_id>:<mode>:<j>`):
- **Archetype** (probability 0.7 / 0.3): *pods* = R replicas, each a target with labels job, instance (pod IP:port),
  namespace, pod (unique), container, service, endpoint and node (two nodes, replicas alternate); *hosts* = R
  targets with job and instance only. R ∈ {2, 3, 4, 6}. Every label that a selector matcher constrains takes a value
  that satisfies the matcher (shared by all replicas); negative matchers are avoided.
- **Series:** for every raw selector of the rule and of its recording rules (metric names that are not recorded names),
  one series per replica; data labels named in a matcher or in a `by`, `without`, `on` or `ignoring` clause take one
  shared value or two values split over the replicas (drawn per family). Histogram families (`_bucket`) get the
  bucket layout given by their `le` matchers or, otherwise, the client default in seconds, or the same ×1000 when the
  family name contains `milliseconds`. `up` exists for every target.
- **Values:** families ending in `_total`, `_count`, `_sum` or `_bucket`, or read by `rate`, `irate`, `increase`,
  `resets` or `delta`-free counter functions, are counters (linear increase); the rest are gauges (constant). Per
  family a healthy level and a degraded level are drawn from a fixed grid {0, 0.001, 0.01, 0.1, 0.5, 0.9, 0.99, 1, 2, 5,
  10, 50, 100, 1000, 1e6} united with the numeric literals c of the expression and c/2, 2c, 0.9c, 1.1c, c+1 and
  max(c−1, 0). Histograms get a healthy and a degraded log-normal latency with medians drawn from the layout.
- **Timeline:** scrape and evaluation every 30 s. Healthy until **T_f** = 10 min; from T_f a **fault** switches k of
  the R replicas (k ∈ [1, R−1]) to their degraded levels, for the rest of the test (the fault never ends). **T_l** =
  T_f + `for` + W + 5 min, where W is the longest range window plus offset of the rule (0 if none). Observation ends at
  **T_end** = T_l + max(W + 10 min, `keep_firing_for` + 10 min, 20 min). Checkpoints: every evaluation from T_l − 1 min
  to T_end (every 5 min when W > 2 h).

### 4.2 Loss modes (applied at T_l to the k degraded replicas, which stay degraded)

- **M1 scrape failure:** all their series end with a stale marker; their `up` becomes 0.
- **M2 removal from discovery:** all their series and their `up` end with a stale marker.
- **M3 partial loss:** a non-empty strict subset of their series ends with a stale marker while `up` stays 1: a random
  non-empty strict subset of the families the rule reads or, when it reads one family, the buckets above the degraded
  median (histograms) or the series of one data-label value. M3 is not applicable (NA) when a replica has one series.

Each scenario has a **control world** (no loss) and a **loss world** (identical up to T_l).

### 4.3 Oracle (`harness\oracle_e3.py`, promtool 3.15.0)

Both worlds run as promtool rule tests with the rule file of Section 3; at every checkpoint the test asserts no alert,
and the alerts that promtool reports as received ("got") are parsed into the set of firing alert keys. Known-answer
tests (Section 6) check the parser and the oracle before the run.

### 4.4 Labels

- A scenario is **valid** if, in the control world, some alert key is firing at T_l and at every checkpoint to T_end.
- **Hazard (engine-observed unsupported recovery):** a valid scenario in which such a key is not firing at some
  checkpoint in (T_l, T_end] of the loss world, and the key does **not identify a lost replica**: none of its label
  values is a target-label value that only lost replicas carry (for example their `instance` or `pod`). A key that
  identifies a lost replica lost all of its own evidence (a total loss for that key, the case that `absent()` and
  target-down alerts address) and is recorded separately as "owned resolution", not as a hazard. Recorded also:
  whether the key is still not firing at T_end.
- Per rule and mode: up to **K = 150** scenarios, stopping at the first hazard. Mode label **H** (hazard), **N** (at
  least one valid scenario, no hazard), **V** (no valid scenario: vacuous), **NA**.
- **Rule label:** H if any mode is H; otherwise N if any mode is N; otherwise V; X if excluded (Section 3).
- Every hazard is saved as a replayable promtool test (`witnesses\`), re-run once, and checked against its own control.

## 5. Scoring (`analysis\score_e3.py`) and statistics

- Out-of-model confusion on units with rule label H or N: TP = warns and H; FP = warns and N; FN = no warning and H;
  TN = no warning and N. V and X units are excluded and counted per stratum.
- **Primary:** design-weighted (w = N_h / n_h) out-of-model precision and recall with Korn–Graubard 95% intervals (as
  `mechanical_v2\PROTOCOL.md` 6.4); per stratum the H rate with exact Clopper–Pearson 95% intervals (one-sided upper
  limit when 0); unweighted counts with Clopper–Pearson (descriptive). Supported-scope recall (S1 to S4) separately.
- **Q2:** cross-table of the in-model label (H, N, OOM) against the engine label (H, N, V, X), unweighted, with
  P(engine H | in-model H) and P(engine H | in-model N) and Clopper–Pearson intervals.
- Per mode: share of hazards found under M1, M2, M3.
- Every disagreement with the checker (FP, FN) is listed with stratum, expression, mode and the witness or the number
  of valid scenarios searched, and a mechanism category assigned after the run (descriptive).
- **Strata table (Q3):** for each stratum: corpus rules, frame rules, frame units N_h, in-model sample n_h (phase 1,
  top-up, combined), design weight N_h / n_h, in-model OOM count; the frame exclusions in order (200 earlier evaluation
  rules; 2,491 rules for repository disjointness; 399 for family disjointness; frame 5,221 rules, 4,256 units); and the
  E3 n_h and weight. Computed from the frame and sample files by `analysis\strata_table.py`.
- Every reported number is recomputed by `analysis\audit_e3.py`, written from this protocol without importing the
  scoring code (R15).

## 6. Known-answer tests (must pass before the counted run; rules not in the sample)

| KAT | Rule expression | Expected rule label |
|---|---|---|
| k1 | `histogram_quantile(0.99, sum by (le) (rate(http_request_duration_seconds_bucket[2m]))) > 0.15` | H |
| k2 | `max by (instance) (node_load1) > 3` | N |
| k3 | `sum(rate(http_requests_errors_total[5m])) / sum(rate(http_requests_total[5m])) > 0.05` | H |
| k4 | `avg(queue_depth) > 5` | H |
| k5 | `sum(rate(http_requests_total[5m])) < 1` (a loss can only make it fire) | N or V |
| k6 | `absent(up{job="app"})` | N or V |
| k7 | `node_memory_free_bytes < 100` (no aggregation: each key identifies one replica; its resolution is an owned resolution) | N |
| k8 | `sum by (node) (container_restarts_total) > 5` (pods archetype: node shared by replicas) | H |

If a KAT fails, the harness is fixed (an amendment before the lock if after it) and all KATs are re-run.

## 7. Decision rules and wording (fixed now)

- **D1.** Out-of-model precision and recall are reported with their intervals, the V and X shares and the per-stratum
  rates, whatever their values, labelled "out-of-model: real Prometheus rule engine, independent scenario generator,
  bounded search". The in-model numbers stay in the paper, labelled "in-model".
- **D2.** Every engine hazard on a rule the checker supports but does not flag (S3, S4) is a checker miss outside its
  own model: listed, and the paper's recall statement includes the out-of-model recall.
- **D3.** A flagged rule with valid scenarios and no engine hazard is "not reproduced out of model"; the paper says
  that a bounded search cannot prove absence and that the generator's deployment shapes are narrower than the
  checker's contract (for example, pod names are unique per replica), so out-of-model precision is a lower estimate of
  the share of flags that a realistic deployment can trigger.
- **D4.** A stratum with V + X above 30% of its units is flagged "low coverage" wherever its estimate is used.
- **D5.** Predictions (stated before the run): recall ≥ 0.90 out of model; 0 hazards in S4 and S3; precision between
  0.5 and 0.9 (flags that need shared identity labels are not reproduced by the generator's unique pod names); hazards
  in some S5 rules (the checker abstains on them).

## 8. Compute, time box, reporting

- Runs in one pod on the experiment's own tainted node pool (namespace `sac-e3`), with parallel worker processes;
  the laptop only uploads inputs and pulls results. Time box: results by 25 Nov 2026 18:00 IST; rules not finished by
  then are reported as not run.
- `RESULTS.md` (the strata table, the confusion tables, per-stratum rates, Q2 cross-table, disagreements, limits),
  `results\*.csv`, raw per-rule outputs in `runs\`, witnesses in `witnesses\`.
- **Limits of the claim:** two deployment archetypes and three loss modes; a bounded search of at most 150 scenarios
  per rule and mode; the corpus rule texts as published; promtool's evaluation (no scrape jitter, exact 30-s steps);
  sampling uncertainty (the intervals) is kept apart from the limits of the bounded search (stated separately).
  Paper-facing text names no employer, product or cluster.
