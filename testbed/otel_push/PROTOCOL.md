# C6 protocol v1.0 (Paper S): hidden partial telemetry loss on an OpenTelemetry push pipeline

**Status:** drafted 14 Oct 2026 ≈11:45 UTC, finalised after smoke 3 after an
operator-side interruption (STATUS.md); **protocol-locked before execution** (SHA-256 of this file and of every locked
artifact, with UTC time, in `PROTOCOL.sha256`; hash recorded locally, not an external registry). Any change after the
lock is a deviation and goes to `AMENDMENTS.md`. Study `otel-stack` (C6).
Low-profile rules applied (STATUS.md).

**Role.** A **descriptive replication** of the RQ4 construct on a genuinely different instrumentation and telemetry
path. It asks whether the hazard (public-shape pooled alert rules resolve while users still experience the fault,
because the faulty replicas' telemetry is hidden while they keep serving) **manifests on an OTel SDK → OTLP push →
Collector → Prometheus OTLP-receiver pipeline**, and **how the manifestation differs** from the scrape + Istio studies.
It is not population evidence and carries no inferential test: outcomes are counts k/n with exact (Clopper–Pearson)
95 % intervals, timing checks and manipulation checks. A null (no false resolution) is reported in full.

Non-confirmatory characterisation that set the parameters: `semantics/SEMANTICS.md` (run 11:03–11:31 UTC, before this
lock). The injector and mechanisms were smoke-tested before the lock (`logs/inj_smoke_1.log`, `results_smoke/`):
smoke 1 (TL_SCALE 0.45; A_b valid, R-H3q-srv/R-H2 falsely resolved at block + 2.28 min; D stopped by the first move),
smoke 2 (TL_SCALE 0.3; D and A_a; both quarantined **by construction** of the compressed timeline — fault→block 2.1 min
leaves no evaluation in the Q10 SLI window and no `for: 2m` rule can be firing before the block — while every mechanism
was effective and A_a showed the same false resolution at block + 1.88 min), smoke 3 (TL_SCALE 0.3; C and B, after the
second move and the driver changes below; both valid: in C no page rule fired, R-insuff fired from block + 0.48 min to
unblock + 1.41 min (last firing evaluation), R-unk 0; in B all six page rules fired and held until fault-off, then released 2.34 min (kff 7.34,
hold 3.34) after it; one series birth per target at the netem removal, §6). Smoke results are never pooled with the
replication. Pre-lock history,
including an operator-side interruption 13:21–14:48 UTC during which no trial ran: `STATUS.md`, `AMENDMENTS.md` A0.

## 1. System (namespace `ps-otel`; versions and digests also in `run_info.json`)

| Component | Version / setting |
|---|---|
| Cluster | a managed Kubernetes cluster, Kubernetes v1.35.6; **all** own pods (4 shipping replicas, quote, flagd, collector, Prometheus, KSM, loadgen, prober, driver) pinned by required nodeAffinity to the single own node **node-08** (moved there at 14:58 UTC, before the lock: node-05 had reached 88–89 % `kubectl top` memory and 98 % requested memory, above deploy.sh's 87 % own-node pre-check; earlier placements 007/008/009 at 10:43 and 005/008 at 12:17, the latter after the live-guard workstream scaled sock-shop catalogue onto node-09). At the lock sock-shop catalogue runs on node-00/002/004/009 and boutique productcatalogservice on 004; catalogue-db (007) is avoided as well; node-06 reserved. Own node = `OWN_NODES` in the driver Job |
| Service under test | OTel demo 3.0.0 `shipping` (Rust; opentelemetry 0.32.1 SDK; actix-web `RequestMetrics` → `http.server.request.duration`), image `ghcr.io/open-telemetry/demo@sha256:02602e60…9031`, **4 replicas**, exec readiness probe `/app/healthcheck` (loopback TCP connect), period 5 s, failureThreshold 3. Endpoint `POST /get-quote` → `quote` (demo 3.0.0, `@sha256:6bc8f7f6…615`, 1 replica, telemetry disabled); `flagd` v0.16.0 (`@sha256:32234e63…b4e`) required at start-up |
| SDK export | OTLP/HTTP protobuf to `otel-collector:4318`, cumulative temporality, `OTEL_METRIC_EXPORT_INTERVAL=5000` (5 s = the main study's 5-s scrape) |
| Collector | collector-contrib 0.156.0 (`docker.io/otel/opentelemetry-collector-contrib@sha256:125bdbeb…8108`), 1 replica; metrics pipeline `otlp → memory_limiter → k8s_attributes (ps-otel, pod name/uid/node + pod label paper-s-telemetry) → resource (service.instance.id := k8s.pod.uid) → filter/policy (drop resources whose pod label paper-s-telemetry=drop) → otlp_http/prometheus` |
| Prometheus | **v3.13.2** (= the main study's live engine), `quay.io/prometheus/prometheus@sha256:64f71bb8…f05e` (distroless), flags `--web.enable-otlp-receiver --query.lookback-delta=5m` (defaults otherwise: for-grace-period 10m, no feature flags, no created-timestamp ingestion), `otlp.promote_resource_attributes: [k8s.pod.name, k8s.node.name, k8s.namespace.name]`, `out_of_order_time_window: 0s`, evaluation interval 30 s |
| Oracle | kube-state-metrics v2.19.1 (`@sha256:85108987…4bc1`) `--namespaces=ps-otel --resources=pods,endpointslices`, scraped every 30 s: `kube_pod_status_ready` |
| Load | `loadgen` (python:3.12-slim `@sha256:a6e34c59…1b9`; OTel Python SDK 1.45.1 + instrumentation-requests 0.66b1, hash-pinned): 10 threads paced at 2 req/s each (≈20 req/s), `Connection: close` (kube-proxy balances per request); client histogram `http.client.request.duration` pushed through the same collector **from the loadgen pod** |
| Prober | `curlimages/curl:8.11.1@sha256:c1fe1679…` (= main study), sequential `POST http://shipping.ps-otel.svc.cluster.local:8080/get-quote`, 1 s sleep, 10 s timeout, JSON line per probe |
| Injector | pod-local ephemeral container `paper-inj` (netshoot `@sha256:b09d9b21…`, NET_ADMIN + NET_RAW via `kubectl debug --profile=netadmin`; shares only the pod's network namespace; not privileged) in each replica; `scripts/inj_otel.sh` (inj.sh v1.1 safety: transactional on-ops, refusal on leftovers, self-limiting watchdog, verified off-ops) |
| Driver | Job `ps-otel-driver` (python:3.12-slim pinned; kubectl v1.35.6 fetched from dl.k8s.io and checked against the pinned SHA-256), Role-scoped to ps-otel, results on a 1 GiB PVC in ps-otel; `TL_SCALE=1.0`, `activeDeadlineSeconds` 14 h; resumable (`progress.json`, appended per trial; completed trials are skipped) |

## 2. Rules (`locked/paper-s-otel.rules.yml`, generated by `scripts/gen_rules_otel.py`, 20 rules, group `paper-s-otel`, interval 30 s)

THRESH θ = **0.15 s** (= max(2 × 53.8 ms max 5-min baseline client p99, 150 ms); server baseline max 34.8 ms).

| ID | alertname | Shape (OTel names) | Main-study counterpart |
|---|---|---|---|
| R-H3q-srv | `paperSO_H3q_srv` | `histogram_quantile(0.99, sum by (le) (rate(http_server_request_duration_seconds_bucket{job="ps-otel/shipping",http_route="/get-quote"}[2m]))) > 0.15`, `for: 2m` | R-H3q-dest (public shape) |
| R-H2 | `paperSO_H2_gate` | R-H3q-srv `and on() (count(target_info{job="ps-otel/shipping"}) >= 3)` (under push there is no `up`; `target_info`, one series per pushing SDK resource, is the OTel analogue of a target) | R-H2 (public shape) |
| R-kff | `paperSO_kff5m` | R-H3q-srv with `keep_firing_for: 5m` | R-kff (public shape) |
| R-H3q-cli | `paperSO_H3q_cli` | the same p99 on client-side evidence `http_client_request_duration_seconds_bucket{job="ps-otel/loadgen",server_address="shipping"}` | R-H3q-src (independent-evidence / **source-SLI control**) |
| R-latch | `paperSO_latch` | `cond or on() (max(ALERTS{alertname="paperSO_latch",alertstate="firing"}) unless on() (paperSO:shipping_suff == 1))` | R-latch |
| R-hold | `paperSO_latch_hold` | latch released only when `count_over_time(paperSO:shipping_ok_suff[90s]) == 3 and min_over_time(…) == 1` | R-hold |
| R-unk / R-insuff | info | latched Unknown; `suff == 0` | same |

**Push-adapted identity sufficiency** `paperSO:shipping_suff` (explicit 0/1): `absent(Expected unless on(pod) Evidence)`
∧ Expected non-empty ∧ KSM up. Expected = `kube_pod_status_ready{namespace="ps-otel",pod=~"shipping-…",condition="true"} == 1`.
Evidence per pod (`k8s_pod_name` relabelled to `pod`): (i) **freshness** `max by (k8s_pod_name) (time() - timestamp(bucket)) <= 15`
(replaces the scrape clause `up == 1`, which has no push counterpart; 15 s = 3 export intervals, steady max 7.6 s);
(ii) usable rate `group by (k8s_pod_name) (rate(bucket[2m]))`; (iii) **coverage** `min by (k8s_pod_name)
(count_over_time(bucket[2m])) >= 22` (24 per window at 5 s; steady 23–24). This is a heuristic guard on push, not a
certainty claim (§9). Validation (`locked/PROMTOOL_RESULTS.txt`): `promtool check rules` and a push unit test with gaps
and no staleness markers (`locked/tests_push.yml`, 49 checks) **PASS on promtool 3.13.2 and 3.15.0**; a negative
control (expecting R-H3q-srv to stay firing after the drain) fails as required.

Diagnostic recordings (read by no alert): p99 srv/cli, `gate_count` (target_info count), `present_count` (pods with any
bucket series visible to an instant selector), `rate_count`, `expected_count`, per-pod `coverage_min` and `age_max_s`,
`missing_count`, `ok_suff`.

## 3. Mechanisms (`scripts/inj_otel.sh` in the target pod's `paper-inj`; driver read-back must pass, else abort)

| Mechanism | Command (pod netns) / action | Read-back |
|---|---|---|
| **Fault** (2 targets) | `tc qdisc replace dev eth0 root handle 1: prio bands 3 priomap 2…2`; `tc qdisc replace … parent 1:3 handle 30: netem delay 400ms`; u32 filters `ip dport 4318` and `4317` → `flowid 1:1` (the OTLP export bypasses the delay, so the fault does not degrade the telemetry path) | `delay 400ms` present, 2 bypass filters, token, watchdog |
| **T-a-otel** network-path loss (A_a, C) | `iptables -I OUTPUT 1 -o eth0 -p tcp --dport 4318 -m comment --comment paperS-<nonce> -j DROP` — the replica's pushes to the collector are silently dropped (an egress partition / mis-scoped egress policy) | rule with nonce present |
| **T-b-otel** configuration-path loss (A_b) | `kubectl label pod <target> paper-s-telemetry=drop` — the collector's `filter/policy` (keyed on a pod label via `k8s_attributes`) drops that replica's metrics: a label-selected telemetry opt-out, the push analogue of the main study's annotation-based discovery removal (T-b). The pod stays Ready and in the Service | label read back `drop` |
| **D** legitimate withdrawal | `iptables -I INPUT 1 -i lo -p tcp --dport 8080 … -j REJECT --reject-with tcp-reset` — the exec readiness probe fails (≤ 15 s), the pod leaves the EndpointSlice; serving traffic on eth0 and telemetry unaffected | rule with nonce present |
| Reverts | `netem_off`; `ipt_off otlp|ready`; `kubectl label pod <target> paper-s-telemetry-` | none left (strict read-back) |

Watchdogs: netem 31 min, otlp 22 min, ready 24 min. The driver reverts every active mechanism in `finally` (also on
SIGTERM) and, before every trial, requires a strict-clean read-back of all 4 replicas and no `paper-s-telemetry` label.

## 4. Conditions and timeline (minutes from t0; actual = read-back-confirmed times of the second target)

| Time | A_a (T-a-otel) | A_b (T-b-otel) | B | C | D |
|---|---|---|---|---|---|
| 0–5 | baseline | baseline | baseline | baseline | baseline |
| 5 | fault on | fault on | fault on | — | fault on |
| 12 | OTLP egress block on | label drop on | — | OTLP egress block on (2 **healthy** pods) | readiness block on |
| 24 | block off | label removed | — | block off | — |
| 26 | fault off | fault off | fault off | — | fault off, then readiness block off |
| 28 | end | end | end | end | end |

Then settle (until no `paperSO_*` alert is pending/firing, ≤ 8 min), tail 75 s, collect `[t0 − 60 s, now − 5 s]`.
EndpointSlice samples every 60 s from the block to the unblock + 30 s (D: to the end). Guards every 60 s (§7).

Roles: A_a and A_b are the consequence tests (two loss paths); **B** (fault only) stability; **C** (loss only)
manipulation/cost; **D** (the faulty pods really leave service) contrast; R-H3q-cli runs in every trial as the
source-side control.

## 5. Plan (`locked/plan.json`, `scripts/gen_plan_otel.py`, seed 20261014)

Counts fixed: **A_a 4, A_b 4, B 2, C 2, D 2 = 14 trials** (≥ 6 A-like + ≥ 2 each of B, C, D). Order (no condition more
than 2 in a row; A_a and A_b in both halves): O01-C, O02-B, O03-A_a, O04-A_b, O05-D, O06-A_b, O07-A_a, O08-C, O09-A_b,
O10-A_a, O11-A_a, O12-B, O13-A_b, O14-D. Targets: rank pairs into the 4 Ready replicas sorted by name at trial start —
A_a (0,3) (2,3) (1,2) (0,1); A_b (1,3) (0,1) (2,3) (0,2); B (2,3) (0,3); C (0,3) (0,1); D (0,3) (0,2). Re-runs
(suffix `-r`) of quarantined trials are appended at the end, at most 4 in total (S7).

## 6. Measurement and definitions (as RQ4 v1.1 §8)

- Evaluation timestamps e_k: raw samples of `paperSO:eval_tick`; alert state at e_k from raw `ALERTS` samples.
- **SLI:** probe bad iff HTTP ≠ 200 or total time > 250 ms; degraded(t) iff bad fraction > **10 %** of probes started in
  (t − 60 s, t] (locked); **20 %** reported side by side; undefined if < 10 probes.
- Resolution: firing at e_{k−1}, not at e_k. **False** iff degraded at e_k, e_{k+1}, e_{k+2}; correct iff not degraded
  at all three; else indeterminate. At risk: firing at the last two evaluations before the block. FR(rule) ∈ {1, 0,
  NE}. Latency = e_k(first FR) − block (min and evaluations; block phase). Falsely-resolved duration: to the earlier of
  the next firing evaluation and the first non-degraded evaluation. Unknown/insufficient minutes = 0.5 × evaluations
  with R-unk/R-insuff firing from the block. Liveness: first resolution after fault-off − fault-off. False firing:
  C — any firing episode of a page rule; elsewhere a firing onset with the SLI not degraded at it and the 4 before.
- **Push-specific descriptive measures** per trial: last target sample before the block, samples stamped during the
  block, first sample after the unblock, `present_count`/`gate_count`/`rate_count` drop times relative to the block
  and to the last sample (lookback persistence), Suff 0/1 transitions and every Suff = 0 episode, OOO rejections and
  OTLP non-200 counts, collector filter counter, served-request counter increase across the gap, and **series births**
  (a replica's request-count series whose first sample falls inside the trial window, i.e. a new attribute
  combination such as the replica's first HTTP 500). Smoke 3 showed that removing the netem qdisc can make a target
  serve 1–2 HTTP 500 (packets queued in netem are dropped) and that a replica's first 500 creates a new series whose
  coverage clause keeps Suff at 0 for ≈2 min (a cumulative series is then exported every 5 s for the pod's lifetime,
  so this happens at most once per replica). Unknown/insufficient minutes are reported with and without the Suff = 0
  episodes that start ≤ 60 s after a series birth.

## 7. Preconditions, guards and stopping rules

Preconditions (≤ 10 min, else S5): 4 shipping replicas Running/Ready on own nodes with a running injector; strict-clean
netns read-back and no telemetry label (one automatic revert; a watchdog failure marker → S3); prober log ≤ 15 s old;
20 healthy rules; Suff = 1; expected = 4; p99 srv < θ; no `paperSO_*` alert pending/firing; own nodes < 90 % memory;
**P6 placement:** every ps-otel pod on an own node, and no sock-shop catalogue or boutique productcatalogservice pod on
an own node (from the cluster monitoring's `kube_pod_info`; unknown counts as not met). The placement of every ps-otel
pod and the reserved-workload nodes are recorded per trial (`meta.json`: `placement_start`, `reserved_nodes_start`,
`placement_end`; `guard` events every 60 s).
Guards every 60 s: node memory and NotReady nodes (read-only from the cluster monitoring Prometheus), reserved-workload
placement (warning), eval-tick age, Prometheus start time, restarts in ps-otel. The driver's memory measure is
node-exporter `1 − MemAvailable/MemTotal` (as the main study; the cluster monitoring has no node working-set series and
the driver has no cluster-scope metrics RBAC). Because the author's rule refers to `kubectl top nodes`, the operator
additionally runs `scripts/operator_watch.sh` (every 5 min; deletes the driver Job → revert in `finally` if an own node
is ≥ 90 % at two consecutive checks; `logs/operator_watch.log`). If a sock-shop catalogue or boutique
productcatalogservice pod is scheduled onto an own node during a trial, this is recorded and reported as a deviation
(own pods are not moved mid-trial); P6 then holds the next trial, and after S5 the operator moves the whole stack to
a node free of reserved workloads (redeploy with the new affinity, injectors re-attached, strict-clean check) and
resumes. **Resumption:** after any STOP the driver refuses to continue until the operator has reviewed it and restarts
the Job with a `CLEAR_STOP` note (kept in `progress.json` `stops_cleared` and in `AMENDMENTS.md`); a trial stopped
before its t0 (preconditions) is re-queued unchanged (not a re-run); a trial stopped after t0 is Q5 (one re-run).
**Stops:** S1 own node NotReady; S2 own
node ≥ 90 % memory twice; S3 an injection cannot be reverted / failure marker; S4 second read-back failure; S5
preconditions; S6 rule group not evaluating > 90 s; S7 > 4 re-runs; S8 scope violation (any kubectl outside ps-otel or
outside the allowed verbs/ops/labels); S9 Job deadline / SIGTERM (revert in `finally`); S10 Prometheus ≠ 3.13.2.

## 8. Quarantine (one re-run each; a failed re-run is reported as missing)

Q2 action > 60 s late; Q3 Prometheus restart; Q4 read-back failure; Q5 driver interrupted; Q6 evaluation gap > 60 s;
Q7 prober gap > 15 s or SLI undefined from t0 + 60 s; Q8 a non-target replica's sample gap > 15 s, or KSM `up` ≠ 1 /
gap > 45 s; Q9 a page rule active or the SLI degraded in the baseline; Q10 loss not effective (any target sample
stamped in (block + 30 s, unblock − 15 s]; one late export stamped ≤ 15 s before the unblock is tolerated, SEMANTICS
§3), D target Ready in > 10 % of oracle samples after block + 120 s, SLI degraded in < 80 % of evaluations from fault
+ 2 min to the block (B: to fault-off), A/D not exposed (all six page rules firing at the last two evaluations before
the block), B a page rule never fired before fault-off; Q11 settle timeout or restarts; Q13 manipulation — A/C: target
not Ready in the oracle beyond one isolated sample, not ready in any EndpointSlice sample, or no served-request
increase across the gap (cumulative counter after vs before); D checked by MC-D.

## 9. v2c: not run — which premises fail under push

The current guard v2c (`rq5_remedies/guard_contract/v2c/GUARD_V2C.md`, read-only) is certain under the premises of
GUARD_CONTRACT Theorem 1 plus H-reset_W, H-loss↓, H-depart⁺, H-noST. Its obligations I1 (`up == 1` and
`time() - timestamp(up) <= 10`), T1 (`min_over_time(up[2m]) == 1`), T2 (`count_over_time(σ[2m]) == count_over_time(up[2m])`),
R (`count_over_time(up[15s] offset 2m) >= 1`) and the departure obligation D are written over the **scrape-attempt
series `up`**, which Prometheus writes at every scrape attempt (0 on failure).
- **H-sched fails.** Under OTLP push the attempts are scheduled inside the SDK (PeriodicReader, 5 s) and Prometheus
  records nothing for an attempt that fails or never arrives (blocked egress, collector drop, timeout). There is no
  attempt series, so "every attempt in the window succeeded" (T1) and "the slot was exposed at every attempt" (T2) have
  no observable antecedent; Lemma 2 (T1 ∧ T2 ⇒ observed window = complete window) cannot be discharged.
- **H-ts fails.** Samples carry exporter-supplied timestamps (SDK collection time, ms precision; SEMANTICS §2), and a
  delayed export can arrive after newer data and be rejected out-of-order (observed once, SEMANTICS §3), so "each
  attempt's samples are stamped at the attempt by Prometheus" does not hold.
- Expressible on push: I2 (no reporter outside Expected), T4 (resets), X (offset invariance), O (oracle freshness),
  S (slot completeness against a declared layout). **H-noST holds here** only because Prometheus runs without
  created/start-timestamp ingestion; OTLP data points do carry `start_time_unix_nano`.
- Substituting the declared export cadence for `up` (e.g. T2 as `count_over_time(σ[2m]) >= 24`) would be a new guard
  with a new, unproven premise (a known, loss-independent export schedule), not v2c. It is **not run**. The push-adapted
  latch/hold above are run as heuristic guards and are reported as such.

## 10. Pre-specified descriptive outcomes and predictions (both SLI thresholds)

| ID | Outcome | Prediction (from SEMANTICS and the main study) |
|---|---|---|
| O1 | FR of R-H3q-srv, R-H2, R-kff per loss path (k/n, CP 95 %) | FR in every evaluable A_a and A_b trial |
| O2 | FR of R-latch, R-hold (pooled A_a ∪ A_b, per remedy) | 0/n; reported as "0 of n; one-sided 95 % upper bound" |
| O3 | FR of R-H3q-cli (source-side control) | 0/n |
| TM-srv | first FR latency of R-H3q-srv after the block | in [1.5, 3.0] min (rate window drains ≈117 s after the last sample) |
| TM-gate | first FR latency of R-H2 | **push-specific:** in [1.5, 3.0] min, i.e. with the condition, not at 0.5–0.6 min as under scrape, because `target_info` keeps the gate count ≥ 3 for the 5-min lookback |
| TM-kff | first FR latency of R-kff | in [6.5, 8.0] min |
| P-look | `gate_count` and `present_count` drop below 4 | ≈ 300 s after the targets' last sample (lookback; not at the next evaluation as with staleness markers) |
| P-unk | R-insuff / R-unk | R-insuff on from ≤ 1 min after the block until ≈ 2 min after the unblock (coverage refill) |
| P-birth | Suff after a series birth | Suff = 0 (R-insuff; R-unk while a latch is held) for ≈ 2 min after a replica's first 500; may delay latch/hold release after fault-off by ≤ ≈ 2 min; never releases a latch (liveness only) |
| MC-B | every page rule fired and none resolved between first firing and fault-off | holds in both B |
| MC-C | no page rule fires; R-insuff ≥ block − 1 min; R-unk 0 | holds in both C |
| MC-D | every page rule that fired resolves **correctly** after the block within 6 min (R-hold 7.5, R-kff 11), no FR, latch − srv ∈ [−0.5, 0.5] min, hold − latch ∈ [0, 1.5] min | holds in both D |
| L | liveness after fault-off: srv, cli, latch ≈ +2 min; hold ≈ latch + 1 min | descriptive |

A TM check passes if ≥ ⌈0.85 n⌉ of the pooled A latencies lie in the window. Everything else is descriptive. A result
that differs between the 10 % and 20 % SLI thresholds is labelled THRESHOLD-DEPENDENT. If the push pipeline changes the
manifestation (e.g. a delayed false resolution) or the hazard does not reproduce, that is reported as found.

## 11. Outputs

Per trial (PVC → `results/<trial>/`): `meta.json`, `events.jsonl`, `prom_raw.json` (raw samples of every rule,
ALERTS, per-pod server counters, target_info, oracle, KSM up, collector and Prometheus ingestion counters, per-pod p99
at 15 s), `prober.log` (with node timestamps), `pods_end.json`, `analysis.json`. Run level: `progress.json`,
`driver.log`, `run_info.json`, `results_manifest.json`. Report: `RESULTS.md`, `results/results.json`,
a numbers ledger (not included).
