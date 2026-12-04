# C7 PROTOCOL — operating cost of the v2c guard on a dedicated node (protocol-locked before execution)

Study guard-cost (C7). Written 14 Oct 2026 before any in-cluster measurement.
"Protocol-locked" = the SHA-256 of this file and of every harness file is recorded with a UTC time in
`PROTOCOL.sha256` before the first in-cluster run (hash recorded locally; not an external registry). Deviations go to
`AMENDMENTS.md` with time and reason; nothing here is changed after the lock.

## 0. Question and scope

Does the current guard (v2c, `rq5_remedies\guard_contract\v2c\rules\v2c_paper-s-rq4.rules.yml`, SHA-256
`A045E80C…0786`) stay practical in absolute terms — evaluation latency against the interval, missed iterations,
CPU, memory, stored series, ingest and storage — and how often is it Unknown (insufficient) in healthy steady state
and under pod churn? Same hardware and workload for: (a) public-shape rules only, (b) + the locked latch group (RQ4
v1.1, `DBE9540B…6262`), (c) + the v2c group, (d) + matched-information baselines, (e) the oracle (inventory) cost.

Not answered here: guard safety/liveness under real faults (C3), production prevalence of churn, fleet-wide cost
(one protected service per Prometheus here), Alertmanager load, controller cost (v2c is rule-only; no controller is
deployed — the in-rule state continuity across Prometheus restarts is measured instead, §6). Comparisons with the
locked-guard laptop benchmark (`rq5_remedies\costs\REMEDY_COSTS.md` §1) are context only (different host, version,
harness, workload).

## 1. Frozen inputs

| Input | Identity |
|---|---|
| v2c rules | `src_rules\v2c_paper-s-rq4.rules.yml` SHA-256 A045E80CA9E5741AB3195032CEA3A65423F9258A321172F99ED254F11E160786 (copy of the frozen file) |
| locked rules | `src_rules\locked_v1.1_paper-s-rq4.rules.yml` SHA-256 DBE9540B01D889FBC67D53F1BECDCD0E0F395D74DE28023BA3C7C8FFEC856262 (= `testbed\main\locked\paper-s-rq4.rules.yml`, LOCK_MANIFEST) |
| Prometheus | 3.13.2, the live study's version: image `quay.io/prometheus/prometheus:v3.13.2-distroless@sha256:64f71bb84e03c855948418b0fc5dea53e9543d8e3fc9931598f583805507f05e` (the image already running in namespace monitoring); default flags except those in §2 |
| agent image | `python:3.12-slim@sha256:a6e34c598f2467ed0e9a8d349809fcd8b5c603269512df273a0bb1784edc11b1` (already running in the cluster; the study's pinned digest) |
| harness | `harness\gen_rules.py`, `harness\exporter.py`, `harness\supervisor.py`, `harness\plan_p0.json`, `harness\plan_main.json`, `k8s\03-job.yaml`, `k8s\launch.sh` (hashes in `PROTOCOL.sha256`) |
| laptop checks | promtool 3.13.2 (windows build, release zip SHA-256 EBD97831…6AD = the official sha256sums) |

Low-profile constraints (author request, STATUS.md): only images already running in the cluster; nothing downloaded
into pods; no privileged/host settings, no service-account token, no ClusterRole, no polling of foreign endpoints.

## 2. Environment

- Namespace `ps-bench` only; node `node-06` (4 vCPU, 11,792 MiB allocatable) via
  `nodeSelector`. Pods of other namespaces already on the node are recorded at every launch
  (`kubectl get pods -A -o wide --field-selector spec.nodeName=…`, `kubectl top node`); we start no other workload
  there and do not move theirs.
- One Job pod (`k8s\03-job.yaml`): container `agent` (supervisor + collector + exporter shards as processes) and five
  Prometheus containers `prom-a0 … prom-d` (fixed args: `--config.file=/shared/<i>/prometheus.yml
  --storage.tsdb.path=/shared/<i>/data --storage.tsdb.retention.time=2d --web.listen-address=:1950k
  --web.enable-lifecycle`). Shared emptyDir `/shared`, results on PVC `c7-results`. Pod-level resources: requests
  1 CPU / 1,100 MiB, limits 3 CPU / 1,100 MiB (node at ≈ 79 % memory before launch; 1,100 MiB keeps it < 90 % if the
  other tenants stay constant). `shareProcessNamespace: true`, all containers UID 1000, no token.
- Switching an instance = rewrite its config, re-point `data` to a fresh directory, SIGKILL its process; the kubelet
  restarts the container (`restartPolicy: OnFailure`). Unused instances run an idle config (no scrape, no rules).
- Node memory is watched from the laptop with `kubectl top node` at every status check; if the node exceeds 90 %
  while our pod is the cause, the run is stopped and the cell scaled down (AMENDMENTS).

## 3. Workload and rule sets

### 3.1 Synthetic workload (`harness\exporter.py`)

Study-shaped series with the study's names and labels (namespace `sock-shop`, workload `catalogue`, job
`istio-pods-by-annotation`, the 25 Istio standard labels), so every guard selector is used verbatim:
- **Contributors**: N catalogue pods (targets via `http_sd`, refresh 5 s; one target per pod, `pod`/`namespace`
  target labels). Per pod, destination-side `istio_request_duration_milliseconds_{bucket,sum,count}` and
  `istio_requests_total` for the combinations (front-end, 200), (front-end, 503), (orders, 200); a combination's
  series appear with its first request. B buckets per histogram: B = 20 is Istio's default layout (19 + `+Inf`),
  B = 10 a subset, B = 40 Istio's layout with geometric midpoints. Plus 2 envoy gauges per pod.
- 4 front-end pods expose the source-side histograms (for the source-SLI baseline).
- **Traffic**: per-pod rate U[1, 3] req/s; 80 % front-end (error fraction e = 0.1 %), 20 % orders; latency log-normal,
  healthy median 8 ms, σ 0.8 (p99 ≈ 51 ms, θ = 150 ms never crossed in healthy cells); counts =
  floor(rate × share × CDF(le) × exposure + phase), one random phase per pod.
- **Inventory (oracle)**: a kube-state-metrics-like `/ksm` endpoint, 32 series per pod (`kube_pod_status_ready`
  {true,false,unknown} plus phase, scheduled, info, owner, labels, created, start time, per-container series for 2
  containers), scraped as job `kube-state-metrics` every 30 s with `honor_labels`.
- **Churn** c (fraction of N replaced per minute): one replacement every 60/(c·N) s (deterministic spacing; slot from a
  seeded RNG). The old pod stops traffic, stays Ready and scraped for 20 s, then disappears from SD and inventory
  together. The new pod is in SD at creation, gets traffic at creation + rd (rd = 15 s) and is listed Ready by the
  inventory at creation + rd + od (od = 0 except G13: 150 s). Initial pods are 1–24 h old.

### 3.2 Rule sets (`harness\gen_rules.py`; asserted occurrence counts)

- (a) **public**: `paperS_H3q_dest` (plain pooled p99 > 150 for 2m; verbatim), `pub:catalogue_rps` record,
  `Pub_error_ratio` (> 5 %, for 2m), `Pub_target_down` (`up == 0` for 5m).
- (b) **locked** group: the locked file minus `paperS_H3q_dest/_H3q_src/_H2_gate/_kff5m` (13 rules).
- (c) **v2c** group: the v2c file minus the same four alerts (14 rules: tick, p99 dest/src, up/expected counts,
  coverage_min, missing_count, slots_seen, suff, ok_suff, latch, hold, unknown, insufficient).
- (d) **baselines** (matched information: same oracle, same per-target health, same buckets): `paperS_H3q_src`
  (source SLI), `paperS_H2_gate` (count gate at ceil(0.75 N)), `paperS_kff5m` (keep_firing_for 5m) verbatim, plus
  `Bl_oracle_gap` (expected pod not scraped, for 1m), `Bl_coverage_low` (per expected pod, window coverage below the
  coverage constant) and `Bl_cov_latch` (plain alert kept firing while an expected pod is not scraped).
- Constants re-parameterised for the scrape interval s and evaluation interval I (identity at s = 5, I = 30, B = 13
  is checked): coverage `>= floor(11/12·120/s)`, freshness `<= 2s`, start window `[3s] offset 2m`, layout `>= B`,
  reset horizon `[120 + 3s]`, hold window `[3I]`, group interval I. KSM freshness 45 s and every other text unchanged.
- (e) **oracle**: instance A0 = (a) without the inventory scrape job; A = (a) with it.

### 3.3 Instances (concurrent, identical targets)

A0 = (a) no inventory; A = (a) + inventory; B = A + (b); C = A + (c); D = A + (d). Each instance is a separate
Prometheus process scraping the same exporter; differences between instances in the same run are attributed to the
rule sets (C − A: v2c; B − A: locked; D − A: baselines; A − A0: oracle ingest).

## 4. Grid, schedule and the memory rule

### 4.1 Cells (one-factor-at-a-time around a realistic mid cell, plus corners and two sensitivity cells)

Defaults: N = 200, B = 20, c = 1 %/min, s = I = 30 s, rd 15 s, od 0, warm-up 10 min, soak 30 min.

| Cell | N | B | churn | s / I | purpose |
|---|---|---|---|---|---|
| G01_center | 200 | 20 | 1 %/min | 30/30 | mid cell |
| G02_N10, G03_N50, G04_N1000 | 10, 50, 1000 | 20 | 1 %/min | 30/30 | contributors |
| G05_B10, G06_B40 | 200 | 10, 40 | 1 %/min | 30/30 | buckets |
| G07_churn0, G08_churn10 | 200 | 20 | 0, 10 %/min | 30/30 | churn |
| G09_I15 | 200 | 20 | 1 %/min | 15/15 | interval |
| G10_maxstatic | 1000 | 40 | 0 | 30/30 | size corner |
| G11_maxstress | 1000 | 40 | 10 %/min | 15/15 | stress corner |
| G12_study5s | 200 | 20 | 0 | 5/30 | the study's own timing (5 s scrape, 30 s evaluation) |
| G13_oracledelay | 200 | 20 | 1 %/min | 30/30 | inventory lists a new pod 150 s after its traffic starts |
| L1_longsoak | 200 | 20 | 1 %/min | 30/30 | 6 h soak + the §6 probe |

Full factorial (72 cells × 40 min) is trimmed: every level of every factor is measured against the mid cell; the
two corners bound the size and stress interactions. Execution order: P0 (§4.3), then G02, G03, G01, G05, G07, G09,
G12, G13, G06, G08, G04, G10, G11, L1 (small cells first so that the large ones cannot starve them). Seeds fixed in
`plan_main.json`.

### 4.2 Measurement windows

Warm-up 10 min (all 2 m windows, coverage and the churn process at steady state; not analysed), soak 30 min (6 h in
L1). All statistics are over the soak window.

### 4.3 Shakedown P0 (calibration; not reported as a result)

`plan_p0.json`: P0a = N 50 with all five instances, P0b = N 200 with A and C only (B = 20, c = 1 %/min, s = I = 30,
warm-up 5 min, soak 10 min). From P0: (i) memory model RSS_peak(i) = a + b·series(i) + q_i·bucket_series fitted by
least squares — a, b on A0, A, D of P0a and A of P0b; q_C, q_B as the mean residual of C, B per bucket series; (ii)
harness defects are fixed (AMENDMENTS). The calibration block of `plan_main.json` is the only part of the plan set
after the lock; its values and the plan's final hash go to STATUS.md and AMENDMENTS.md before G02 starts.

### 4.4 Memory fit rule and guard (pre-stated)

series(i) is computed analytically (`supervisor.py: series_estimate`; churned series accumulate for min(run, 3 h)).
A run fits if 1.25 × Σ predicted RSS of its instances + 40 MiB per idle instance ≤ 1,100 − 150 MiB (agent/exporter
reserve). If not: drop A0, then D; then split into sequential sub-runs {A, C} and {A, B} (same seed, identical
workload) if each fits (L1: no split, keep {A, C}); otherwise halve N and repeat. Every scale-down is reported. During
a run, if the pod's summed RSS exceeds 92 % of 1,100 MiB, instances are dropped (switched idle) in the order A0, D, B;
a dropped instance's data are reported as truncated; if only A and C remain and the limit is still exceeded the run
aborts and is reported.

### 4.5 Failures

A failed run is recorded in `progress.json`, kept aside (`<run>.attempt-<t>`) and repeated once at the end of the
plan; a second failure is reported as such. Nothing is excluded silently.

## 5. Measures (per instance, soak window)

- **CPU**: rate of `process_cpu_seconds_total` (cores) = Δ / Δt over the soak; cross-checked with /proc ticks.
- **Memory**: `process_resident_memory_bytes` median and max; `go_memstats_heap_inuse_bytes` median and max.
- **Series and ingest**: `prometheus_tsdb_head_series` at soak end and max; series created per minute;
  samples appended/s (Δ `prometheus_tsdb_head_samples_appended_total` / Δt); recorded guard series by name.
- **Storage**: `prometheus_tsdb_wal_storage_size_bytes` at soak end, head-chunks bytes, data-directory size (`du`).
- **Rule groups**: every evaluation (deduplicated on `prometheus_rule_group_last_evaluation_timestamp_seconds`):
  `prometheus_rule_group_last_duration_seconds` p50 / p95 / max (nearest rank), and samples per evaluation; Δ of
  `prometheus_rule_group_iterations_missed_total` and `prometheus_rule_evaluation_failures_total`; per-rule
  evaluation time from `/api/v1/rules` (mean, p95) to separate the v2c "core" (slots_seen, suff, ok_suff, latch, hold,
  unknown, insufficient, p99 dest) from its optional diagnostics.
- **Scrape**: p95 and max `scrape_duration_seconds` per job; samples per scrape; exporter shard CPU and RSS.
- **Overhead** of rule set X ∈ {B, C, D} = X − A in the same run (absolute and relative to A); oracle = A − A0.
- **Unknown burden** U (B and C): fraction of evaluations in the soak with `paperS:catalogue_suff == 0` (the guard
  would refuse to release a held latch; with no fault the latch never fires, so the latch-keyed Unknown is 0 by
  construction and U is its potential); Unknown episodes (maximal runs of suff = 0): count, median and max length.
- **False alarms in healthy cells**: fraction of evaluations with any of `paperS_H3q_dest`, `paperS_latch`,
  `paperS_latch_hold`, the baselines firing (pending or firing). All cells are fault-free except the §6 probe.
- **Long soak drift (L1)**: the above per hour (6 windows); compactions; head truncations.

## 6. State-continuity probe (secondary; after L1's soak, churn paused from the probe start)

v2c needs no controller; its state lives in the TSDB (`ALERTS` self-reference, `slots_seen` self-reference). After a
5-min settle, three episodes on 10 % of the pods (k = 20), fault = healthy → faulty latency (median 300 ms):
- E1 (18 min): fault 0–10 min, no loss. Measures release delay of latch / hold vs the plain alert.
- E2 (24 min): fault 0–14 min; loss (the k targets answer HTTP 503) 5–16 min; crash restarts (SIGKILL; kubelet
  restart) of B and C at 8 and 10 min.
- E3 (30 min): fault 0–18 min; loss 5–20 min; at 7 min B's and C's configs are made invalid and their processes
  killed; the configs are restored 6.5 min later; the kubelet back-off decides when they come back (expected ≈ 10 min
  of outage, measured).
Predictions (pre-stated): E1 latch releases within one evaluation of the plain alert, hold M = 3 evaluations later.
E2: the plain alert falsely resolves after the loss starts; latch held with Unknown; **latch firing continuously
across both short restarts** (the `ALERTS` sample is within the 5 m lookback after restart). E3: **state lost** — after
an outage longer than the 5 m lookback the latch comes back not firing while the fault persists (a false release
caused by the outage) in both B and C, and the Unknown alert is absent. Outcome per episode: timeline of plain,
latch, hold, unknown, insufficient in B and C; restart/outage durations; `slots_seen` count before/after.

## 7. Acceptance budgets (pre-stated; judged per run and instance on the point values)

| ID | Budget | Rationale |
|---|---|---|
| L1 | guard group evaluation p95 < 10 % of I | leaves 90 % of the interval for other groups and for slow evaluations; common operating practice keeps rule evaluation well below the interval |
| L2 | 0 missed iterations (guard group) | a missed iteration is a skipped guard decision |
| L3 | 0 evaluation failures | |
| R1 | CPU overhead (X − A)/A ≤ 50 % | a guard for one alert should cost less than half of monitoring its service at all; A contains only study-shaped series, so the bench ratio is pessimistic for a real Prometheus with many unrelated series (the absolute values are reported for other budgets) |
| R2 | peak-RSS overhead (X − A)/A ≤ 50 % | same reasoning for memory, the scarcest Prometheus resource |
| U0 | U ≤ 1 % at churn 0 | the guard must be live when nothing changes |
| U1 | U ≤ 10 % under churn | an Unknown burden above 10 % means the guard would routinely refuse to release |
Values within ±20 % of a threshold are flagged "marginal" (single runs; the G01 vs L1 first-30-min repeat estimates
run-to-run variation).

## 8. Predictions (pre-stated)

- P1 Stored series: locked adds ≈ 10 series; v2c adds ≈ 3·B·N `slots_seen` series (+ churned pods), i.e. roughly
  +75–90 % of A's head series at churn 0 — R2 violated for v2c at N ≥ 200, met for locked.
- P2 v2c group evaluation time grows ~linearly with bucket series × samples per window (N·B·W/s); it exceeds the
  locked group at every cell; L1 met at the mid cell, violated at N = 1000 or B = 40 (if they run unscaled) and
  likely at the study's 5 s scrape (G12).
- P3 L2/L3: no failures; missed iterations only where p95 approaches I.
- P4 U at churn 0 ≤ 1 % for both guards (U0 met); under churn U rises with the absolute replacement rate λ = c·N
  (≈ 2–4 min of insufficiency per replacement): λ = 0.1/min (G02) U ∈ [0.2, 0.7]; λ ≥ 0.5/min U ≥ 0.8 for both
  guards (U1 violated).
- P5 G13 (oracle lists late): the locked guard's U falls by ≥ 50 % relative to G01; v2c's does not (its
  no-unexpected-reporter check makes a reporting but not-yet-listed pod insufficient).
- P6 Oracle (A − A0): ingest ≈ 32 series per pod; CPU and memory overhead below the guards'.
- P7 Probe: §6.

## 9. Reporting

`RESULTS.md` (design, environment, per-cell tables, budgets met/violated, Unknown burden, limits, what the evidence
does and does not support), `results\*.csv|json` (per run × instance × group), raw per-run data, a numbers ledger (not included)
(numbers proposed for the the authors' ledger, with source files), scripts and logs. Laptop context: the published
laptop medians (×7.3 group time, 5.06× samples, 3K series) are quoted side by side, never pooled.

## 10. Teardown

After the results are copied and checked: `kubectl delete namespace ps-bench` and verify it is gone; confirm with
`kubectl get pods -A --field-selector spec.nodeName=…` that nothing of ours remains on the node.
