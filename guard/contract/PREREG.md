# PREREG — Task G-guard: the guard's slot / coverage / freshness contract (review gap #11)

Written 13 Oct 2026 before any outcome run. Its SHA-256 is recorded in `GUARD_CONTRACT.md` and in the final report.
Scope: offline only (promtool 3.15.0; a local Prometheus 3.15.0 on ports 19520–19539). No cluster. The frozen
checker, `paper\` and every original rule/controller file stay untouched; v2 copies live in this folder.

## 1. Objects under test

- **G1 = the locked RQ4 guard** (`testbed\main\locked\paper-s-rq4.rules.yml`, SHA-256 `DBE9540B…6262`, copied
  byte-identically to `rules\v1_locked_paper-s-rq4.rules.yml`): `paperS:catalogue_suff`, the latch `paperS_latch`
  (M = 1), the hold `paperS_latch_hold` (M = 3), Δ = 30 s, `for: 2m`, θ = 150 ms, W = 2m, coverage
  `min by(pod)(count_over_time(bucket[2m])) >= 22`.
- **G1v2** = a copy with a stronger guard (pre-specified in §4). Alert/record names are unchanged so the latch text is
  unchanged.
- **C1 = the external controller** `rq5_remedies\controller\silence_controller.py` (SHA-256 `977B703C…0614`): it reads
  sufficiency and condition with two un-timed instant queries. **C1v2** = a copy that evaluates both in one query at one
  pinned timestamp T = now − settle (§4).

## 2. Worlds and outcome definitions (fixed)

Synthetic data reproduce the locked rule's selectors (labels `destination_workload="catalogue"`,
`destination_workload_namespace="sock-shop"`, `reporter="destination"`, `namespace="sock-shop"`, pod names matching
`catalogue-[0-9a-z]+-[0-9a-z]{5}`; `up{job="istio-pods-by-annotation"}`; `kube_pod_status_ready` scraped every 30 s;
`up{job="kube-state-metrics"}`). Four pods, two label combinations per pod (`source_workload` ∈ {front-end, orders},
80 %/20 % of traffic), 13 Istio buckets (1 … 10000, +Inf), 5 s scrape on a 1 s promtool grid. Fault on pods a, b from
t = 4 min; the perturbation at t = 10 min (or as stated); end t = 20 min. Checks at every 30 s evaluation from 6 to
20 min.

Every scenario has two worlds in the same promtool test:
- **OBS**: what Prometheus stores (with the perturbation).
- **REF**: the same request process recorded without any telemetry perturbation, on continuous *logical replicas*
  (a replacement pod continues its predecessor's logical replica; a restart does not reset it). Metric
  `ref_istio_request_duration_milliseconds_bucket`; `ref:p99 = histogram_quantile(0.99, sum by(le)(rate(ref[2m])))`.
  REF is the ground truth "the fault persists" (`ref:p99 > 150`).

Outcomes per scenario × variant (all reported, including null and negative):
- **FR (false release)** of the latch (resp. hold): a check t after the alert first fired where the alert is not
  firing while `ref:p99(t) > 150`. Reported: any FR (yes/no), number of FR checks, first FR time.
- **FC (false-certainty witness)**: a check with `suff = 1`, `paperS:catalogue_p99_dest_ms ≤ 150` (or empty) and
  `ref:p99 > 150`. FC is the guard-level violation of Proposition P4′ ("a guarded resolution is certain").
- **Hazard present**: the plain rule `paperS_H3q_dest` is not firing at some check with `ref:p99 > 150`. Without a
  hazard the scenario does not test the guard; this is reported as "no hazard".
- **Liveness**: in recovery scenarios (fault and perturbation end at 14 min), the release delay after `ref:p99 ≤ 150`
  and the number of checks with `suff = 0`.
- **Certainty preserved** in a cell ⇔ FR = 0 and FC = 0 over every phase/seed of that cell.

## 3. Scenarios and predictions for G1 (v1)

Fault profiles: **strong** (+400 ms: every faulty request in (250, 500], as in Sock Shop) and **near**: calibrated so
that the steady REF p99 with 2 of 4 pods faulty is 152 ms (`near1`, θ + 1.3 %) or 155 ms (`near2`), by an analytic
calibration of the REF world only (no guard outcome is looked at). Near profiles put the faulty pods' slow requests in
(100, 250] on the front-end combination only.

| ID | Perturbation | Profile | v1 prediction |
|---|---|---|---|
| S0 / S0r | none (control) / genuine recovery at 14 min | strong | preserved / releases |
| N0 | none | near1 | preserved |
| ML1 | faulty pods stop exposing the whole histogram family, `up` stays 1 | strong | preserved (pod-level presence fails) |
| ML2 | faulty pods lose the front-end label combination (all its buckets), `up` = 1 | strong, slow traffic on front-end only | **FR after the 2 m window drains** |
| ML3 | the `pod` label disappears from the faulty pods' series | strong | preserved (pod looks absent) |
| PB1 | faulty pods lose buckets le ≥ 250 (incl. +Inf), keep le ≤ 100 | strong | **FR after drain** |
| PB2 | faulty pods lose only le = +Inf | strong | no hazard (monotonicity repair) |
| PB3 | faulty pods lose only le = 500 | strong | no hazard (p99 rises) |
| J1 / J2 | every scrape jittered by a uniform integer offset in ±1 s / ±2 s (5 seeds each), no loss, fault persists; plus recovery | strong | preserved; J2 may cause false insufficiency |
| TR1 | faulty pod b replaced by new pod e (same fault) at 10 min + k s, k = 0…29; oracle fresh | strong | preserved |
| TR1n | as TR1 | near1, near2 | **latch FR in some phases** (22/24 admits a ≈ 105–110 s old pod whose rate under-weights it); hold absorbs |
| TR2 | as TR1, but the oracle reports e ready 30 s after e starts serving | near1 | **FR possible** (e unchecked) |
| CR1 | faulty pod a's counters reset (restart) between two scrapes, no missed scrape; increments of the crash interval lost | near1 | small bias; FR possible |
| CR2 | as CR1 with 2 failed scrapes (`up` = 0, 10 s) | near1 | **FR possible** (22/24 passes) |
| E2 | the front-end combination of faulty pod a misses its last 2 scrapes, then returns | near1 | transient; FR unlikely |
| E3 | faulty pod a: 2 consecutive failed scrapes mid-run | near1 | preserved (interior gap leaves `rate` unchanged) |
| E4 | as E3 with 3 failed scrapes | near1 | preserved (insufficient ≈ 2 min) |
| E5 | as TR1n but the new pod is scraped every 4 s (scrape interval ≠ declared 5 s) | near1 | **FR in more phases** than TR1n |
| B1 | no fault; one healthy pod misses 1 scrape | — | liveness only (v2 cost) |

An undetected counter reset (the post-restart value exceeds the pre-restart value before the next scrape) is treated
analytically only (it needs a per-interval increment ≥ the counter's whole previous value).

**Controller timestamp skew.**
- K1 (deterministic): a local Prometheus scrapes local exporters in real time through: fault → genuine recovery →
  recurrence of fault + scrape loss of the faulty pods → restore. Afterwards, on the fixed TSDB, for every
  t1 on a 0.1 s grid and skew d ∈ {0.05, 0.5, 1, 2, 5} s, the v1 decision `ok = suff(t1) ∧ ¬cond(t1 + d)` is compared
  with the same-instant truth `suff(t1 + d)`. Count of inconsistent `ok` instants (ok while `suff(t1+d) = 0`).
  Prediction: > 0 for every d ≥ the loss-detection latency, and ≈ 0 for d → 0; v2 (one query at one T) has 0 by
  construction, which we check.
- K2: the unmodified C1 and C1v2 classes are replayed against the same TSDB with a transport that maps each HTTP call
  to a simulated clock (+d per call), hold 90 s, poll 5 s, over every start phase (0.1 s steps). Outcome: releases
  whose decision instant has `suff = 0`. Prediction: v1 > 0 only when the recurrence falls inside the last poll's
  (t1, t1 + d] interval; v2 = 0. FR of the *original* fault by skew alone: predicted 0 for v1 (the hold needs ≥ 18
  consistent polls).
- The real inter-query latency of C1 against a local Prometheus is measured and reported.

**Ms-level jitter (J3, if time permits; if not run, reported as not run).** Backfilled TSDB with exporter timestamps
jittered by N(0, σ) ms, σ ∈ {100, 500, 1000}; guard and condition queried at 1 s steps on a local Prometheus.

## 4. v2 changes (pre-specified; tested with the same scenarios)

Guard G1v2, per expected pod p and per bucket series σ of the condition's selector:
1. **Slot universe, declared**: every present label combination of p has all 13 declared buckets
   (`count without(le)(σ) == 13`).
2. **Slot universe, learned**: a self-referential record `paperS:catalogue_slots_seen` remembers every slot seen
   since p became expected; a remembered slot that is now absent makes the guard false (restriction H-seen: a slot that
   was never observed cannot be missed by any observation-based guard).
3. **Per-slot sample completeness against the scrape attempts**: `min_over_time(up_p[2m]) == 1` and
   `count_over_time(σ[2m]) == count_over_time(up_p[2m])`.
4. **History predates the window**: `count_over_time(up_p[15s] offset 2m) >= 1` (replaces the 22/24 warm-up).
5. **No reset in the window**: `resets(σ[2m]) == 0`.
6. **Freshness**: `time() - timestamp(up_p) <= 10` and the kube-state-metrics scrape is ≤ 45 s old.
7. **No unexpected reporter**: no pod with series under the condition's selector is outside the expected set.

Controller C1v2: one PromQL query `label_replace(suff,…"q","s") or label_replace(cond,…"q","c")` at an explicit
`time = T`, T = now − settle (settle = scrape timeout + 1 s), so both answers belong to one evaluation instant of one
replica; everything else unchanged.

Predictions for v2: certainty preserved in every scenario of §3; the cost is liveness (B1/E3: about 2 min of
insufficiency after one missed scrape; replacement: release ≈ 2 m + ≤ 15 s after the new pod starts).

## 5. Decision rules and reporting

- A v1 cell with FR or FC is a **failure** of G1. For each failure the report states which of: (i) a proof under an
  explicit restriction, (ii) the v2 fix (re-tested), (iii) a restricted claim with the tolerant coverage labelled
  empirical.
- Any v2 failure is reported as such and the v2 claim is restricted accordingly; it is not tuned away silently.
- Harness changes after the first outcome run (e.g. parsing) are allowed only if they do not change scenario data or
  outcome definitions; any other change is a logged deviation in `GUARD_CONTRACT.md` §Deviations.
- All raw promtool logs, generated tests and summaries are kept under `runs\` and `results\`.
