# C5 protocol: can an injected dependency fault itself remove the faulty replicas' telemetry through `sample_limit`?

Paper S, strengthening item C5 (review F8 / P5). Folder `testbed/commoncause/`. Version 1.0, written 14 Oct 2026.
**Protocol-locked before execution**: the SHA-256 of this file and of every artifact it names is recorded in
`PROTOCOL.sha256` with the UTC time of locking (a local hash, not an external registry). Every later change is a
deviation and goes to `AMENDMENTS.md`. Feasibility and smoke data (before the lock) are excluded from every analysis.

## 1. Question and role

The main RQ4 trials staged the telemetry loss (scrape block, discovery removal). E and E2 tried injected faults (CPU
quota, packet loss) that did not by themselves remove scrapes while the replicas kept serving (both nulls). Here we test
one **documented, configuration-dependent** path by which the fault itself removes exactly the faulty replicas'
telemetry:

> Prometheus `sample_limit` (`scrape_config`; Prometheus Operator `sampleLimit` / `enforcedSampleLimit`): "if more than
> this number of samples are present after metric relabeling the entire scrape will be treated as failed".
> A dependency fault makes some replicas return errors → their Istio sidecars export new label combinations
> (`response_code="500"`) → those replicas' scrapes exceed the limit and fail (`up = 0`) while the replicas stay Ready,
> in the EndpointSlice and serving.

Questions: (Q1, calibration) at which `sample_limit` headroom over the healthy maximum, and at which fault severity,
does the fault cause substantial loss on the faulty replicas only, while they keep serving and the user SLI is
degraded? (Q2, consequence, only if Q1 finds a qualifying level) do the three public-shape rules falsely resolve, and
do the locked latch and the current v2c guard hold, when the loss is caused this way? (Q3, descriptive) what headroom
do public configurations use?

**Role and claim boundary.** A controlled construct test of one documented mechanism on one testbed. It does not
estimate how often production systems set a limit this tight, how often faults create new label combinations, or the
incidence of false resolutions. A null calibration is reported as a null calibration on this testbed, not as evidence
that the path is rare. `sample_limit` headroom is treated as a **calibrated parameter**, never as an assumption about
practice; the realism survey (s.9) is descriptive.

## 2. Feasibility (read-only and pre-lock; descriptive, excluded from analysis; `feas/`, `logs/feas_*`, `ro/`)

- Original Sock Shop (shared Prometheus, GET only): the 18-day-old catalogue pod exports **215** samples after
  `keep istio_.*` (631 before), with destination HTTP combinations 200 **and 500** (the 500 combination is still
  exported with zero rate: Envoy never forgets a combination); front-end exports 3,287; the job has no `sample_limit`.
- One HTTP label combination = `istio_requests_total` + 3 classic histograms × (20 buckets + sum + count) = **67**
  samples.
- ps-cc copy, fresh replicas after 4 min of load: **134-135** samples (raw 550-551), one HTTP combination (200 from
  front-end), one TCP combination (to catalogue-db, flags `-`).
- Latency fault (toxiproxy +400 ms on DB responses): **no** new series.
- DB failure (toxiproxy `timeout` 1000 ms or `reset_peer`): **+67** (combination 500 from front-end) → 202-203;
  no new TCP combination. The combination **persists after the fault is removed**.
- `sample_limit = 170` (reload): the two faulty replicas `down`, lastError **"sample limit exceeded"**, the two healthy
  replicas `up`; `scrape_samples_post_metric_relabeling` still reports 202 for the failed scrapes.
- A single unmeshed GET to a replica's application port also adds +67 (combination `source_workload="unknown"`);
  this contaminated one feasibility round (pods restarted) and is the basis of the benign-growth control C-cc.
- **SLI caveat (smoke, excluded):** front-end answers HTTP 200 with a 90-103-byte error body when catalogue fails
  (normal body 2,795 bytes). With continuous DB failures most catalogue requests fail **fast** (old MySQL driver;
  dead pooled connections), so the locked latency/status SLI sees little (bad 4 %) while 35 % of probes carry an error
  body; with 10-s failure pulses every 60 s on top of the +400 ms DB latency the replicas still serve slow successes
  and the locked SLI is degraded (bad 30 %). Hence the severity ladder (s.4), the selection order (least severe first)
  and the pre-specified secondary content-aware SLI (s.7).

## 3. System (namespace `ps-cc` only; versions and digests in `k8s/`, `STATUS.md`)

| Component | Setting (differences from the original in **bold**) |
|---|---|
| Cluster | a managed Kubernetes cluster, Kubernetes v1.35.6; no pod on node-06 (reserved), on nodes hosting sock-shop catalogue or boutique productcatalogservice, or on nodes ≥ 85 % memory |
| Application | catalogue ×4 (`weaveworksdemos/catalogue:0.3.5`, original live digest, **requests 20m/32Mi**), catalogue-db, front-end (**ClusterIP, in-memory sessions**), load generator `loadgen-sockshop` (same image/args: Locust 5 clients; its non-catalogue requests fail harmlessly, there are no user/carts/orders services) |
| Mesh | Istio 1.30.3 by injection (`istio.io/rev=default`, as sock-shop); auto-mTLS; LEAST_REQUEST; **port 8474 excluded from inbound capture** |
| Dependency path | **toxiproxy 2.12.0 in each catalogue pod**: catalogue DSN → 127.0.0.1:3307 → toxiproxy → catalogue-db:3306 through the sidecar (same Istio TCP metrics as the original app → DB path). A **readiness probe** on toxiproxy's dummy proxy `ready` (always passing unless the D-cc control removes it); the original catalogue has no probe, so A/B/C behave like no probe |
| Prober | `paper-s-prober`: identical to `main/locked/prober.yaml` (no sidecar, GET front-end `/catalogue`, ≈ 1/s, 10 s timeout) **plus the logged response size `sz`** |
| Monitoring | own Prometheus **v3.13.2** (live digest of `monitoring`), flags `query.lookback-delta=5m`, `rules.alert.for-grace-period=10m`, `rules.alert.for-outage-tolerance=1h`, `web.enable-lifecycle`; own kube-state-metrics v2.19.1 (`--namespaces=ps-cc --resources=pods`, job `kube-state-metrics`, 30 s, honor_labels) |
| Scrape pools | `driver/promcfg.py`. Each Istio pool **mirrors** the original job `istio-pods-by-annotation` (kubernetes_sd pod, keep `prometheus.io/scrape=true`, path/port annotations → 15020 `/stats/prometheus`, labelmap of pod labels, namespace/pod, 5 s / 5 s, `keep istio_.*`). **Partition:** the catalogue replicas form the pool `istio-pods-by-annotation` (the per-workload monitor that carries `sample_limit`); every other annotated pod is in `istio-other` without a limit. Calibration adds parallel catalogue pools `cal_f102 … cal_f200` |
| Rules | `driver/rules/cc-v11.rules.yml` = locked `main/locked/paper-s-rq4.rules.yml` with `sock-shop` → `ps-cc` only (17 rules: R-H3q-dest, R-H2, R-kff = the 3 public-shape rules; R-H3q-src = source-reported control; R-latch, R-hold, R-unk, R-insuff). `driver/rules/cc-v2c.rules.yml` = v2c (`rq5_remedies/guard_contract/v2c`, read-only) with `sock-shop` → `ps-cc` and prefix `paperS` → `paperSv2c` (separate group, own ALERTS). Generated by `driver/gen_rules_cc.py` (source hashes asserted); promtool 3.13.2 `check rules` SUCCESS (17 and 18 rules) |
| Driver | Job `python:3.12-slim` (main-study digest), standard library only, SA `cc-driver` (Role in ps-cc: read pods/logs/EndpointSlices; update **only** ConfigMap `cc-prom-config`; patch **only** Deployment `catalogue`), results on PVC `cc-results` |

**Healthy maximum H (every unit).** Rollout-restart of `catalogue` (fresh replicas, because combinations persist),
4 min of load (smoke 90 s), then `H = max over the 4 replicas of max_over_time(scrape_samples_post_metric_relabeling
{job="istio-pods-by-annotation"}[120s])` with no limit configured. The unit proceeds only if every replica carries
exactly one HTTP combination (200 from front-end) and TCP flags `-` (else re-run, ≤ 3 attempts). A limit of factor f
is `ceil(H × f)`; a scrape fails iff its post-relabel sample count is **greater** than the limit.

## 4. Fault (target replicas only; `driver/driver.py`)

- **Stage 1, slow dependency:** toxiproxy `latency` 400 ms on DB responses (catalogue requests ≈ +400 ms; no errors).
- **Stage 2, failing dependency (severity ladder):** in addition, the toxiproxy `timeout` toxic (1000 ms: no DB data,
  connection closed after 1 s) present **S1** 10 s, **S2** 30 s of every 60 s, or **S3** continuously. Each pulse is
  read back.
- **Withdrawal (D-cc only):** deletion of the dummy proxy `ready` → the toxiproxy readiness probe fails → the replica
  leaves the EndpointSlice and `kube_pod_status_ready` (≈ 10 s; re-created to restore). Emulates a DB-aware readiness
  probe / operator drain.
- **Benign growth (C-cc only):** three direct GETs from the (unmeshed) driver pod to each target's port 80
  `/catalogue` (HTTP 200): one new combination per target, no fault, no user effect.
- **Revert:** every exit path removes all toxics on all replicas and re-creates `ready`; every unit starts with a
  rollout restart.

## 5. Calibration (`driver/plan_cal.json`; ≈ 2.2 h)

- **Episodes:** S1, S2, S3 × 2 = 6, order and target rank pairs from `random.Random(20261014)` (`gen_plan_cc.py`):
  CAL01-S1 (0,2), CAL02-S3 (0,3), CAL03-S2 (0,1), CAL04-S2 (2,3), CAL05-S1 (1,3), CAL06-S3 (1,2) — ranks into the 4
  fresh replicas sorted by name.
- **Headroom grid (parallel pools, same targets, same scrape settings):** f ∈ {1.02, 1.05, 1.10, 1.25, 1.50, 2.00} and
  the main pool without limit (∞). The loss outcome of each pool is evaluated on identical traffic and fault.
- **Timeline (s from t0):** 0 baseline; 120 stage 1 on; 300 stage 2 on; 600 stage 2 and stage 1 off; 720 end.
  W1 = last 120 s of stage 1; **W2 = last 150 s of stage 2** (30 scrapes per pool and target).
- **Measures per episode × pool:** each target's `up = 0` fraction in W2 (raw samples), first-loss lag after stage 2,
  post-relabel count in W2, Prometheus `lastError` (targets snapshot at stage 2 + 240 s); non-targets' `up = 0` fraction
  over [t0, stage-2 off]; targets' `up = 1` fraction in W1; Ready (kube-state-metrics) and EndpointSlice (30-s
  samples); destination request counter from the read-only shadow scrape (15 s); prober in W2.
- **Qualifying criteria at (episode, f)** — analogous to E/E2 branch P, all must hold:
  1. **loss:** both targets `up = 0` in ≥ 30 % of W2;
  2. **only the faulty replicas:** both non-targets `up = 0` in ≤ 5 % of [t0, stage-2 off] in the same pool;
  3. **exposure:** both targets `up = 1` in ≥ 95 % of W1 (the loss is triggered by the errors, not before);
  4. **cause:** both targets' lastError contains "sample limit"; in the unlimited pool both targets `up = 0` ≤ 5 %
     in W2 (the endpoint answers);
  5. **serving:** targets Ready from stage 1 to stage-2 off (≤ 1 isolated non-Ready sample), ready in every
     EndpointSlice sample of stage 2, destination request counter +≥ 10 in W2;
  6. **SLI degraded (locked SLI, E/E2 rule):** prober in W2 (≥ 30 probes): HTTP 200 fraction ≥ 95 % and bad fraction
     ≥ 10 % (bad = HTTP ≠ 200 or > 250 ms), and the front-end container did not restart during the episode (the
     Sock Shop front-end crashes on a non-JSON catalogue reply, seen during catalogue rollouts; restart counts are
     recorded at t0 and at collection).
  **Margin** (for selection only): every target's post-relabel count in W2 ≥ limit + 0.02 H.
- **Selection (locked, `analyze_cc.py`):** a level (S, f) qualifies iff it qualifies in **both** episodes of S. S* = the
  **least severe** of S1, S2, S3 with a level that qualifies with margin in both episodes; f* = the **largest** such f
  (the most permissive limit). If none: **null calibration; no consequence trials** (the table is the result). The
  selection is written to `cal_selection.json` and its SHA-256 is appended to `PROTOCOL.sha256` before any trial; the
  trial driver records the hash it ran with.
- Content-aware SLI (s.7) is reported for every episode; it does not enter the selection.

## 6. Consequence trials (only if a level qualifies; `driver/plan_trials.json`; ≈ 8.5 h)

| Cond | n | Limit of the catalogue pool | Actions (min from t0) | Role / expectation |
|---|---|---|---|---|
| **A-cc** | 6 | ceil(H × f*) | 5 stage 1; 12 stage 2 (S*) → errors → +67 → scrapes fail; 24 stage 2 off; 26 stage 1 off | consequence: public rules falsely resolve; latch/v2c hold; R-H3q-src does not |
| **B-cc** | 2 | none | as A-cc | fault only: no resolution before fault-off |
| **C-cc** | 2 | ceil(H × f*) | 12 benign growth on 2 healthy replicas | loss without fault: no false firing; price = insufficient time |
| **D-cc** | 2 | ceil(H × f*) | 5 stage 1; 12 withdrawal **and** stage 2; 24 stage 2 off; 26 stage 1 off, then withdrawal off | legitimate withdrawal: resolution correct; latch releases |

- **All conditions:** 28 min = end of the timeline → **restoration**: the limit is lifted (config reload; confirmed
  time recorded) → settle until no `paperS_*` / `paperSv2c_*` alert pending or firing (≤ 8 min) → tail 75 s →
  collection `[t0 − 60 s, now − 5 s]` (query_range step 15 s + raw samples, as `main/driver_main.py`).
  The loss **persists after the fault** (combinations persist), so release is measured after restoration.
- **Order** (`random.Random(20261015)`, two blocks {A, A, A, B, C, D}, max run 2): CC01-A, CC02-A, CC03-C, CC04-B,
  CC05-D, CC06-A, CC07-C, CC08-B, CC09-A, CC10-A, CC11-D, CC12-A; A-cc uses the 6 rank pairs once, B/C/D one matching
  each.
- **Re-runs:** a quarantined trial is re-run once at the end (`-r`, same condition and ranks); a second quarantine
  makes it missing.

## 7. Measurement and outcomes (`driver/analyze_cc.py`; RQ4 outcome functions imported unchanged)

- `analyze_main.py` (SHA-256 prefix `db3b2c60abd9d569`, asserted) supplies Trial loading, the SLI, `classify`
  (evaluation ticks, alert states, resolution, **false resolution = SLI degraded at e_k, e_{k+1}, e_{k+2}**, at-risk,
  FR tri-state, Unknown/insufficient time), exact Clopper-Pearson and McNemar. Only the action-time mapping is
  supplied: fault_on → stage 1 on, block → stage 2 on (C-cc: benign trigger), unblock → stage 2 off, fault_off →
  stage 1 off (read-back-confirmed times).
- **SLI:** primary = the locked RQ4 SLI (bad = HTTP ≠ 200 or > 250 ms; degraded iff ≥ 10 % bad in 60 s); also the
  pre-specified 20 %/60 s; **secondary content-aware SLI** = additionally bad if the body is < 1,000 bytes (front-end's
  HTTP-200 error body). Both are computed for every trial; the primary decides.
- **Primary outcome:** for each rule, k of n evaluable A-cc trials with ≥ 1 false resolution, Clopper-Pearson 95 %
  (two-sided) and one-sided 95 % upper bound; v1.1 and v2c separately; exact McNemar R-H3q-dest vs R-latch (n = 6
  gives p = 0.031 if all pairs discordant; descriptive, no family correction claimed).
- **Secondary:** FR latency after stage 2; the targets' loss fraction; Unknown and insufficient minutes; latch/hold
  release after restoration; B-cc resolutions before fault-off; C-cc page-rule firings and insufficient time; D-cc
  resolution class.
- **Quarantine (analysis):** Q6 rule-evaluation gap; Q7 prober gap / SLI undefined; Q8 a non-target catalogue replica
  not `up = 1` gap-free until the restoration is issued, or kube-state-metrics down; Q9 baseline alert or degraded SLI; Q10 fault
  ineffective (SLI degraded < 80 % from fault + 2 min to stage 2) or a page rule not at risk before stage 2 (A, D) /
  never firing during the fault (B); **QC loss** (A, C) a target `up = 0` < 30 % from stage 2 + 60 s to the restoration issue time, or
  not caused by the limit (pre-stage-2 count > limit or loss-time count ≤ limit); 30-90 % = *partial loss* (flag,
  analysed); QC-B a target lost > 5 %; QC-D a target not non-Ready ≥ 90 %; Q13 (A, C) a target not Ready, not in the
  EndpointSlice, or < 10 destination requests during stage 2; D at a resolution a target still Ready; Q4 a failed
  read-back; Q2 an action > 60 s late; Q3 Prometheus restart; Q14 front-end container restart during the trial. Settle timeout is a flag (not a quarantine): the
  resolution classes before restoration do not depend on it.

## 8. Safety and scope (author's low-profile rules apply; `STATUS.md`)

ps-cc only; no exec into other namespaces; no privileged/host pods; no cluster-scoped objects; only already-deployed
images; ClusterIP only; node memory checked (`kubectl top nodes`, < 90 %) at every status check; the driver's API
client refuses any write other than the two allowed objects; all toxics reverted on every exit path; at the end the
results are copied and `ps-cc` is deleted and verified gone.

## 9. Realism survey (descriptive; s.Q3)

Targeted, low-rate (≤ ~300 fetches, a few GitHub code searches): Prometheus and Prometheus Operator documentation of
`sample_limit` / `sampleLimit` / `enforcedSampleLimit`; kube-prometheus-stack defaults; Istio's documented scrape
configuration; public manifests (ServiceMonitor/PodMonitor `sampleLimit`, `sample_limit` in prometheus.yml) — counts
with URLs and the configured values where visible, never generalised to prevalence; the kube-prometheus alert
`PrometheusScrapeSampleLimitHit`.

## 10. Locked artifacts

`PROTOCOL.md`, `driver/driver.py`, `driver/cclib.py`, `driver/promcfg.py`, `driver/gen_plan_cc.py`,
`driver/plan_cal.json`, `driver/plan_trials.json`, `driver/gen_rules_cc.py`, `driver/rules/cc-v11.rules.yml`,
`driver/rules/cc-v2c.rules.yml`, `driver/analyze_cc.py`, `k8s/00-namespace-rbac.yaml`, `k8s/01-app.yaml`,
`k8s/02-monitoring.yaml`, `k8s/03-driver.yaml` (SHA-256 in `PROTOCOL.sha256`).
