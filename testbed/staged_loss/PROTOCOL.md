# PROTOCOL — live evaluation of the current recovery guard v2c with matched-information baselines (C3 + C8)

Version 1.0. Written 14 Oct 2026 before any confirmatory trial (drafted first, `PROTOCOL_DRAFT.md`, not included;
completed after the dev block — the differences from the draft are listed in §11). Locked by
`PROTOCOL.sha256` (SHA-256 of this file, of the driver/plan/rules/analysis files it names, and the UTC time). After
locking this file is never edited; every deviation goes to `AMENDMENTS.md`. Everything run before the lock (smoke
tests, the dev block) is labelled NON-CONFIRMATORY and is not pooled with confirmatory data.
"Protocol-locked before execution (hash recorded locally)", not "pre-registered".

## 1. Question and estimands

**Question.** Does the current guard v2c (`rq5_remedies/guard_contract/v2c`) prevent unsupported release of a firing
p99 alert under hidden partial telemetry loss while still releasing promptly after genuine recovery, under a concrete
membership oracle, and how does it compare with alternatives that have the same information, evaluated simultaneously
on the same Prometheus TSDB?

**Unit.** The trial. All rules of an application are in ONE rule group of a dedicated Prometheus, so every rule is
evaluated at the same instants on the same data; comparisons between rules are paired within trial.

**Estimands.** (E1) per rule and condition: probability that an at-risk trial contains >= 1 false release (FR);
(E2) false-release duration; (E3) time from true recovery to the rule's final release (release delay), and the share
of stuck incidents (no release within T = 10 min); (E4) Unknown / insufficient-evidence time; (E5) false firing in the
loss-only condition C; (E6) Alertmanager-level false closures (and the Alerta lifecycle by replay, §8.6).

## 2. Hypotheses and predictions (fixed before the confirmatory data)

- **H1 (safety, primary).** v2c (latch and hold) has **0** false releases in every within-contract at-risk trial.
  Reported with the exact one-sided 95 % upper bound, per app and pooled. Any v2c false release in a within-contract
  trial is a failure of the claim and is reported with its mechanism.
- **H2 (advantage over public shapes).** On Sock Shop A + A′ (n = 16), v2c latch has fewer false releases than each
  of R-H3q-dest (plain), R-H2 and R-kff5m: exact McNemar, two-sided, Holm over the comparator family of §8.4.
  Prediction: comparators 16/16 (as RQ4), v2c 0/16.
- **H3 (matched-information baselines).** Same test against B-availhold, B-cstar, B-lot1h, R-H3q-src, the locked
  latch and the dev-selected `keep_firing_for` kff\* (§5.3). No direction is predicted for src and the locked latch
  (both 0/16 in RQ4 A/A′); a tie is a valid outcome and is reported as such. Dev observation (non-confirmatory, stated
  before the confirmatory data): B-availhold, B-cstar and B-lot1h released falsely in 1 of 7 dev loss trials
  (Boutique DB01-A-r) through a *loss-off race*: at the first evaluation after the loss ends, `up` is back to 1 but
  the faulty pods' 2 m rate has < 2 post-gap samples, so the plain p99 is computed from the healthy pods only; the
  hold terms (`expected > up`, `up == 0`) are false, the alert resolves and needs `for: 2m` to re-fire while the fault
  is still on. v2c and the locked latch require `min_over_time(up[2m]) == 1`. No rate is predicted for this race.
- **H4 (liveness).** After genuine recovery with full telemetry (B, R2, V, and the tails of A, A′, K, J, S),
  v2c's median release delay is <= 4 min and no within-contract trial of these conditions is stuck (T = 10 min).
  Predicted costs: R1: release only after the loss ends (correct behaviour), D: v2c holds Unknown until the
  withdrawn pods are Ready again (predicted from the offline BD family; a stuck incident in D is a predicted
  liveness failure, reported as such), O1: release delayed by about the oracle lag, O2: by the outage.
- **H5 (outside contract).** O3 (silent oracle shrink): v2c and the locked latch release falsely in every at-risk
  trial (predicted failure, outside premise H1/H-stable). O1 (stale oracle, scale-down at recovery): no false
  release (fail-safe direction), liveness cost about the lag.
- **Descriptive.** Safety/liveness frontier of every rule (FR rate vs release delay vs Unknown burden) including the
  offline `keep_firing_for` grid; per-condition tables; consumer lifecycle.

## 3. System, versions, and what differs from RQ4

### 3.1 Cluster and applications
a managed Kubernetes cluster, Kubernetes v1.35.6, Istio 1.30.3 (proxyv2 `sha256:485c87f7…`). Sock Shop target
`catalogue` (weaveworksdemos/catalogue:0.3.5, calls catalogue-db over eth0 in every request), Online Boutique target
`cartservice` v0.10.6 (calls redis-cart in every request; boutique_v2 design). Both scaled 1 → 4 replicas; the
Deployment gets a required node affinity to an app-specific node set and a preferred anti-affinity (spread):
Sock Shop {node-00, 02, 04, 09}, Boutique {node-05, 07, 08, 0a}. The two sets are disjoint; node-06 (cost
benchmark) is never used; new infrastructure pods avoid node-06 and node-01 (87 % memory at recon). Load:
the apps' unchanged load generators.

### 3.2 Monitoring (dedicated, per app, namespace `ps-v2c`)
- Prometheus **v3.13.2** (`quay.io/prometheus/prometheus:v3.13.2-distroless@sha256:64f71bb8…`, the image already
  running in `monitoring`; the RQ4 live engine). Flags: defaults (`query.lookback-delta=5m`,
  `rules.alert.for-grace-period=10m`, `for-outage-tolerance=1h`), no feature flags (no start-timestamp ingestion,
  no native histograms), `--web.enable-lifecycle`, retention 4 d, TSDB on emptyDir. v2c was verified offline on the
  3.15.0 engine; `extrapolatedRate` of 3.13.2 and 3.15.0 differ only on the start-timestamp path, which is not used
  here; `BucketQuantile` and the rules package are identical (`infra/engine_src/`, RQ4 VERSION_DIFF_NOTES).
- Scrape job `istio-pods-by-annotation` as in RQ4 (pod SD, `prometheus.io/scrape=true`, port/path from the
  annotations, labelmap, 5 s interval, 5 s timeout), restricted to the app namespace and to the target and source
  workloads (Sock Shop `name` in {catalogue, front-end}; Boutique `app` in {cartservice, frontend}); metric_relabel keeps
  `istio_request_duration_milliseconds_bucket` and `istio_requests_total` with `destination_workload` = target.
  Two study-specific relabel rules: drop targets annotated `papers-v2c/discovery=removed` (A′) and set
  `__scrape_interval__` from `papers-v2c/scrape-interval` (J).
- Oracle job `kube-state-metrics` (30 s, honor_labels) scraping the **oracle shim** (§3.3) path `/ns/<app ns>/metrics`.
- Alertmanager v0.33.1 (image of `monitoring`), `group_by: [alertname]`, `group_wait 10s`, `group_interval 30s`,
  webhook (`send_resolved: true`) to a recorder in the same pod. A pauser helper in the same pod (shared PID
  namespace) implements S. Rules: `rules/v2c_live_<app>.rules.yml` (§4).
- The shared `monitoring` stack is **not changed**. It is only queried (read-only HTTP) for guards (node memory and
  readiness) and for the complete-world reference: because the A block drops only the dedicated Prometheus' source
  address and A′ uses a study-specific annotation, the shared Prometheus keeps scraping the faulty replicas, which
  gives a complete-world p99 and per-pod request rates (manipulation checks).

### 3.3 Membership oracle
kube-state-metrics v2.19.1 (image of `monitoring`) with `--resources=pods --namespaces=sock-shop,boutique`
(`kube_pod_status_ready`, `kube_pod_info`), plus a shim (`infra/oracle_shim.py`) that serves KSM's latest snapshot
filtered to one namespace (normal: age <= 2 s) and implements the stress modes: `lag` (snapshot >= L old),
`outage` (HTTP 503), `shrink` (series of listed pods dropped). Modes self-expire (TTL). The inventory is
**independent of the damaged path**: it comes from the Kubernetes API, not from the sidecars or their scrapes.

### 3.4 Contract status of each condition (fixed now)
v2c premises (GUARD_V2C.md Theorem 1′): fixed schedule/timestamps, known contributors via an exact membership oracle
(H1, H-stable, H-exp), slots seen (H-seen), counts-only loss (H-loss↓), visible in-window resets (H-reset_W),
H-depart⁺, classic float histogram p99 (H-noST, H-Q).
| Condition | Status |
|---|---|
| A, A′, B, C, D, R1, R2 | within |
| V (visible restart of a faulty contributor) | within (visible in-window reset) |
| K (scale 4→5→4 during the incident; oracle exact) | within |
| J (scrape interval 5 s → 7 s on all targets; schedule shared by both worlds) | within |
| S (Prometheus paused 90 s twice: missed scrapes and evaluations; < lookback 5 m) | within (the theorem is per evaluation) |
| O2 (oracle unavailable) | within, fail-safe path (v2c requires a fresh oracle) |
| O1 (oracle lag 120 s around a scale-down at recovery) | **outside** (oracle exactness; predicted fail-safe) |
| O3 (oracle silently drops the faulty pods) | **outside** (oracle exactness; predicted false release) |
| H (hidden in-window reset) | not run as a manipulation; observed per series in the V restarts (§6.4) — a hidden lossy reset there is **outside** (H-reset_W) |

## 4. Rules (one group per app, interval 30 s; `gen_rules_live.py`, `rules/RULES_MANIFEST.json`)
1. **17 locked RQ4 v1.1 rules, unchanged** (Sock Shop `testbed/main/locked/paper-s-rq4.rules.yml`, SHA-256
   `dbe9540b…`; Boutique: the first 17 rules of the boutique2 kit, `6aef2ed3…`): public shapes R-H3q-dest (plain p99
   > 150 ms for 2 m), R-H2 (up-count gate), R-kff5m (`keep_firing_for: 5m`); the independent source-reported
   control R-H3q-src; the **locked latch guard** (R-latch, R-hold, R-unk, R-insuff); recording rules.
2. **v2c, ported** from `guard_contract/v2c/rules/v2c_paper-s-rq4.rules.yml` (SHA-256 `a045e80c…`) by exact
   substitutions only: names `_v2c`, the app's selectors, live bucket layout 20 (verified live: 20 `le` values per
   series) instead of the synthetic 13. Records slots_seen, suff, ok_suff; alerts latch, latch_hold, unknown,
   insufficient. Obligation X and every v2b obligation unchanged.
3. **Matched-information baselines** (same TSDB, same oracle where they use one):
   - **B-availhold** (oracle-aware availability hold): plain OR (self firing AND expected_count > up_count).
   - **B-cstar** (tuned combination of `baselines/strong`, c\*): plain OR (self firing AND (any target `up == 0` OR
     a target present in the last 1 h but absent in the last 2 m)); inner window 2 m tuned on the 30-scenario
     development suite (STRONG_BASELINES §1.1); outer window 1 h instead of the documented 24 h (§5.3).
   - **B-lot1h** (static rewrite, prometheus#17482): p99 of `last_over_time(rate(...[2m])[1h:30s])` > 150.
   - **keep_firing_for grid** (offline, exact): the alert state machine of `rules/alerting.go` re-run on the live
     condition series for kff in {0, 1, 2, 3, 5, 7, 10, 12, 15, 20, 30} min; validated in every trial against the
     live R-H3q-dest (kff 0) and R-kff5m (kff 5 m): any mismatch is reported and invalidates the grid for that trial.
   - Separate detection signals (info): S-avail (expected_count > up_count), S-cov (oracle-relative per-target
     coverage, missing_count > 0), S-absent (Grafana documented detector 24 h / 10 m). Scored also as union policies
     "plain OR signal" (the incident counts as open while either fires).
   The independent source-SLI alert is R-H3q-src (front-end sidecar evidence).

## 5. Parameters (frozen)
### 5.1 Common
THRESH 150 ms; rate window 2 m; `for` 2 m; evaluation 30 s; scrape 5 s; oracle scrape 30 s; netem delay 400 ms;
v2c and locked parameters as in their files.
### 5.2 Ground truth (independent user SLI)
Prober = native sidecar of the driver pod (`curlimages/curl:8.11.1@sha256:c1fe1679…`, the RQ4 prober image; same
loop: one request, `sleep 1`), Sock Shop `GET front-end/catalogue`, Boutique `GET frontend/product/OLJCESPC7Z`.
Bad probe: HTTP != 200 or total time > L. **degraded(t)**: > 10 % bad probes in (t − 60 s, t], undefined if < 10
probes. L = 250 ms (Sock Shop, RQ4 locked); Boutique per trial L = min(400, max(250, 2 × baseline p99 rounded up to
50 ms)) (boutique_v2 kit rule), baseline = probes in [t0, fault-on). Sensitivity: 20 %/60 s.
### 5.3 C8: baseline parameters chosen on development data, then frozen
- c\* inner window 2 m: chosen on the 30-scenario development suite (`baselines/strong`); not re-tuned.
- c\* outer window 1 h (documented 24 h): chosen before any live data so that a legitimately deleted pod (K, O1)
  arms the hold for at most ~2 trials instead of the whole run; the 24-h documented detector is kept as S-absent.
- B-lot1h window 1 h: as in `baselines/strong`.
- **kff\***: the smallest grid value whose simulated rule has no false release in any NON-CONFIRMATORY dev loss trial
  with an at-risk plain rule (dev block, §6.5). Dev loss trials count when their loss and fault manipulations were
  achieved (loss_ok, fault_ok, serving_ok); their status label is not used, because the dev Jobs ran the pre-fix
  driver (§6.5). Script `analysis/kff_select.py`; output `C8_FREEZE.json` (hashed in the lock). Evaluated held-out
  on the confirmatory trials. The full grid is reported as the frontier (no other kff choice enters a test).
### 5.4 Dev-selected values (filled in from the dev block before locking)
See `C8_FREEZE.json` (same lock): **kff\* = 600 s**. Per grid value, the number of dev loss trials with a
simulated false release: 0 s: 8/8, 60 s: 8/8, 120 s: 8/8, 180 s: 7/8, 300 s: 7/8, 420 s: 7/8, 600 s: 0/8, 720 s: 0/8, 900 s: 0/8, 1200 s: 0/8, 1800 s: 0/8 (dev loss trials used: DS01-A, DS01-A-r, DS03-K, DS04-S, DS05-O1, DB01-A, DB01-A-r, DB03-R1). The value is a property of this design (the loss lasts 10 min; the plain rule
releases about 2 min after the loss starts), not a general recommendation. All other baseline parameters are those of
§4/§5.3 and were fixed before any live data.

## 6. Conditions, timelines, plan
### 6.1 Mechanisms (all reverted; `driver/driver_v2c.py`, `driver/inj_v2c.sh`)
- **Fault**: inj.sh `netem_on` (400 ms on the pod's eth0 egress; tcp source ports 15020/15021/15090 bypass), in the
  existing `default/node-debugger-*` pod of the replica's node (tokens, verified self-limiting watchdogs, read-back).
- **Loss T-a** (A, C, R1, O\*, K, J, S): inj.sh `ipt_on 15020 … <src>` = DROP of tcp/15020 from the dedicated
  Prometheus pod IP only (`inj_v2c.sh`: the only change to inj.sh v1.1, 64/64 offline safety tests). Scrapes fail
  (`up = 0`); the shared stack and kubelet probes are unaffected.
- **Loss T-b** (A′): annotation `papers-v2c/discovery=removed` (the target leaves service discovery).
- **D**: inj.sh `ipt_on 15021` (all sources): istio-proxy readiness fails, pods leave the Service; telemetry intact.
- **V**: `pilot-agent request POST quitquitquit` in the istio-proxy container (restart; counters restart from 0;
  visible decrease).
- **K**: scale 4 → 5, then the new pod is removed (pod-deletion-cost annotation, scale to 4; read-back that exactly
  that pod left). **O1** removes one healthy pod the same way and the driver scales back to 4 after the trial.
- **J**: annotation `papers-v2c/scrape-interval=7s` on all 4 targets. **S**: SIGSTOP of the Prometheus process for
  90 s (pauser; self-limiting <= 300 s).
### 6.2 Timelines (minutes from t0; actual = read-back-confirmed times)
| Cond | fault on | loss / block on | other | loss off | fault off |
|---|---|---|---|---|---|
| A | 2 | 8 (T-a, faulty pair) | — | 18 | 20 |
| A′ | 2 | 8 (T-b, faulty pair) | — | 18 | 20 |
| B | 2 | — | — | — | 16 |
| C | — | 8 (T-a, the plan's pair, no fault) | — | 18 | — |
| D | 2 | 8 (not-Ready block, faulty pair) | block off 19 | — | 18 |
| R1 | 2 | 8 (T-a) | — | 18 | 13 |
| R2 | 2 | — | — | — | 10 |
| O1 | A | A | lag 120 s at 17; scale-down of a healthy pod at 20.5; oracle normal at 26 | 18 | 20 |
| O2 | A | A | oracle outage 10 → 22 | 18 | 20 |
| O3 | A | A | oracle drops the faulty pair 11 → 19 | 18 | 20 |
| V | 2 | — | restart faulty pod 1 at 9, faulty pod 2 at 15 | — | 16 |
| K | A | A | scale 4→5 at 10, new pod removed at 14 | 18 | 20 |
| J | 2 | 8 (T-a) | interval 7 s on all targets 6 → 24 | 18 | 20 |
| S | A | A | Prometheus paused 90 s at 12 and at 21 | 18 | 20 |
After the last action: **settle** until no core page alert (public shapes, src, locked and v2c guards) is pending or
firing, and then until the baselines clear too, at most 12 min in total (a timeout is a liveness observation —
censoring — never a reason to re-run); baseline alerts already active at t0 (carry-over, recorded in the
preconditions) are not waited for. Then a 75 s tail (>= 2 real evaluations); collection window
[t0 − 60 s, end − 5 s]. **Action lateness** = time the manipulation took effect minus its planned time: for the
blocking actions this is the pause request (S), the `quitquitquit` request (V) and the accepted scale request (K
scale-up), not the end of the 90 s pause / the sidecar's Ready / the new pod's Ready (their durations are recorded as
`dur_s`). Preconditions before t0 (<= 10 min):
exactly 4 Ready target replicas, strictly clean netns/debugger state (no qdisc, filter, paperS rule, token, watchdog
or failure marker), no study annotation, 30 healthy rules, locked suff = v2c suff = 1 for 90 s, expected = 4,
p99 < 150, no core page alert active (baseline alerts still active are recorded as carry-over), oracle normal,
prober fresh (<= 15 s).
### 6.3 Plan and sample sizes (`gen_plan_v2c.py`, seed 20261014)
Sock Shop 57 trials: A 8, A′ 8, B 4, C 4, D 4, R1 4, R2 4, O1 3, O2 3, O3 3, V 3, K 3, J 3, S 3. Boutique 41
trials (fewer, as allowed): A 6, A′ 6, B 3, C 3, D 3, R1 3, R2 3, each stress condition 2. Main blocks {A, A, A′, A′,
B, C, D, R1, R2} and stress blocks {O1, O2, O3, V, K, J, S} interleaved; each block shuffled; no condition twice in a
row; faulty pairs are rank pairs into the 4 Ready replicas sorted by name (A and A′: all 6 pairs, then 2 pairs of a
perfect matching on Sock Shop). Re-runs of quarantined/aborted trials are appended (Sock Shop <= 8, Boutique <= 5).
### 6.4 H (hidden reset): not run as a manipulation; observed per series in V
An in-window reset that is hidden (next sample not lower) needs a restart between two successful scrapes whose
post-restart count is not lower than the pre-restart count. In this stack the only reset mechanism is a sidecar
restart (Envoy's admin `reset_counters` does not reset the Istio metrics: dev check, `dev/dev_reset_check.txt`).
The draft of this protocol assumed that a sidecar restart always produces a failed scrape; the dev V trial refutes
that: 1 of its 2 restarts had no failed scrape (`up` = 1 at every 5 s scrape; the pod's bucket series were simply
absent from the scrapes for 15 s around the restart, i.e. a slot-omission loss that v2c's T2/S obligations see).
In both
restarts every bucket series with a non-zero pre-restart count decreased (visible reset; dev: 37 visible, 3 benign
series with pre-restart value 0, 0 hidden). A pod-level hidden reset would need the restarted proxy to re-accumulate,
within one scrape interval, more requests than the pod served since it started (hours of traffic); it is therefore not
reproducible here by an honest manipulation, and no traffic burst is injected to force it. Instead every V restart is
scanned per series (`analysis/analyze_v2c.py: reset_scan`): visible, benign (previous value 0) or **hidden_lossy**
(previous value > 0, next value not lower: H-reset_W violated for that series). Any hidden_lossy series is reported
with the v2c verdicts around it, and the trial is then additionally reported as outside the contract.
### 6.5 Dev block (NON-CONFIRMATORY)
Sock Shop DS01-A, DS02-V, DS03-K, DS04-S, DS05-O1 and the re-run DS01-A-r; Boutique DB01-A, DB02-D, DB03-R1 and the
re-run DB01-A-r (14 Oct 12:06Z–15:30Z, before the lock). The dev Jobs ran the pre-fix driver, which (i) recorded a
settle timeout as status `settle_timeout` and re-ran the trial (DS01-A, DS03-K, DB01-A; the current driver records
it as censoring, status ok) and (ii) measured S's pause lateness at the end of the 90 s pause (DS04-S `late`, 98 s;
fixed, §6.2). The dev Sock Shop Job was stopped after DS01-A-r (its remaining re-runs DS03-K-r and DS04-S-r were
not needed). Uses: mechanism checks and kff\* (§5.3). Not pooled with confirmatory data.
### 6.6 Concurrency (stated up front)
The Boutique stream runs concurrently with the Sock Shop stream as two independent in-cluster Jobs
(`v2c-driver-ss`, `v2c-driver-ob`) because: (1) the target replicas are on disjoint node sets (placement recorded in
every trial's meta.json); (2) each stream has its own injection tokens/watchdogs (per pod name, on its own debugger
pods), its own Prometheus, Alertmanager, PVC and restore; (3) Prometheus is NOT shared (one per app); each trial
records `prometheus_rule_group_iterations_missed_total` and a non-zero increase quarantines the trial (except S);
the oracle shim is shared but its modes are per namespace. Two trials of the SAME app never run at once (one Job per
app, sequential plan). If a condition fails, the Boutique Job is stopped and the streams are run sequentially.
Results are fetched while the Jobs run through a short-lived read-only reader pod on the PVC's node
(`ops/fetch_tree.py`, chunked per trial, SHA-256 checked against each trial's MANIFEST.json).
Operator watch (outside the driver, every <= 30 min while the Jobs run): `kubectl top nodes`; if a node hosting a
study pod reaches >= 90 % of allocatable memory in `kubectl top`, the study pods on it are reviewed and the Job of the
affected app is stopped (SIGTERM → revert) until it is below 88 % again (logged in `logs/watch.log`, AMENDMENTS).

## 7. Guards, stopping rules, quarantine
- Guards every 60 s (shared monitoring, read-only): max node memory (`1 − MemAvailable/MemTotal`) >= 0.90 twice →
  abort trial (revert) and count; any node NotReady → abort; the dedicated Prometheus restarted → abort.
- **STOP** the run: preconditions not met in 10 min (S5); a watchdog failure marker (S3); residue that cannot be
  cleaned at run start; two consecutive aborted trials (S4); re-runs exhausted (S7); manipulations still active after
  a trial; Prometheus version != 3.13.2 (S10); SIGTERM (revert first).
- **Quarantine** (excluded from tests, listed): status not ok (aborted, late action > 60 s); loss not
  achieved (T-a: own `up` of the faulty pods 0 at every scrape in [confirmed loss-on + 10 s, start of the loss-off
  action − 7 s] — samples carry the scrape start time and a scrape started within its 5 s timeout of the unblock can
  succeed; T-b: no sample of the target in that interval);
  fault not achieved (complete-world per-pod p99 of the faulty pods, shared Prometheus, median <= 150 ms between
  fault on + 1 min and the block); faulty pods not serving during the loss (complete-world request rate 0) or not
  Ready in the EndpointSlices (except D); D: faulty pods not out of the EndpointSlice; missed rule iterations > 0
  (except S); prober coverage < 80 % of minutes. One re-run per quarantined trial (appended).

## 8. Measures and analysis (`analysis/analyze_v2c.py`)
### 8.1 Definitions (RQ4 §8 unless stated)
Evaluation instants e_k = raw samples of `<P>:eval_tick`. Rule state at e_k from raw `ALERTS` samples. Release =
firing at e_{k−1}, not firing at e_k. **False release**: SLI degraded at e_k, e_{k+1}, e_{k+2}; correct: not degraded
at all three; else indeterminate. **At risk**: loss conditions: firing at the last two evaluations before the
confirmed block; B, R2, V, D: fired before fault-off. **FR(rule, trial)** = 1 if at risk and >= 1 false release at or
after the block (fault conditions without loss: after first firing); not evaluable if only indeterminate releases;
else 0. **FR (injection truth)**, reported alongside: any release while the fault is injected and the faulty pods
are in service. **Unsupported-but-lucky** (R1): release after fault-off but before the loss ended.
**True recovery** T_rec: A-family = max(fault-off, loss-off); B, R2, V = fault-off; R1 = fault-off (evidence restored
at loss-off); D = first evaluation after the block from which the SLI is not degraded for 3 evaluations; O2 also
reported against oracle restore. **Release delay** = final release (first evaluation after the last firing one)
minus T_rec; −1 = already released before T_rec. **Stuck** = no final release within T = 10 min after T_rec.
**False-release duration** = from e_k to the earlier of re-firing and the first non-degraded evaluation.
**Unknown burden** = 30 s × evaluations with the unknown alert firing; insufficiency = evaluations with suff = 0, per
phase (baseline, incident, after T_rec). **Carry-over**: the rule is already firing between t0 and the first
manipulation (a state inherited from an earlier trial; in practice B-cstar's 1 h departure detector and the 24 h
S-absent union). A carry-over trial says nothing about that rule's response to this trial's incident and is excluded
for that rule in §8.2–§8.4 (counted and listed); the all-trials numbers are reported as sensitivity.
### 8.2 Primary analysis
H1: count of v2c FR over within-contract at-risk trials, exact Clopper–Pearson 95 % interval and one-sided 95 %
upper bound, per app and pooled; same for the injection-truth FR. The same table is reported for every page rule.
A V trial with a hidden_lossy series (§6.4) moves to "outside" for H1.
### 8.3 H2/H3
Per app, A + A′ trials: exact McNemar (two-sided binomial on discordant pairs) v2c latch vs each comparator in
{plain, R-H2, R-kff5m, src, locked latch, locked hold, B-availhold, B-cstar, B-lot1h, kff\*, v2c hold}; Holm within
app (11 comparisons). Primary family = Sock Shop. Pairs in which either rule has carry-over are excluded (primary);
the all-pairs version and the pooled (both apps) version are reported as descriptive sensitivity analyses.
### 8.4 Liveness and frontier
Per rule and condition: median and max release delay, stuck count/denominator, Unknown burden; frontier table per app
and pooled: FR on within-contract loss trials, median/p90/max release delay and stuck count over every
within-contract trial with a true-recovery time (all conditions but C), kff grid and union policies included.
### 8.5 Manipulation checks
Loss achieved, faulty pods serving (complete-world request rate) and Ready, fault achieved (complete-world per-pod
p99), SLI degraded share during the fault, D not-Ready achieved, prober coverage, missed rule iterations, action
lateness, sidecar restarts with surrounding failed scrapes and the per-series reset scan (V, §6.4).
### 8.6 Consumer lifecycle
Alertmanager notifications per rule (recorder) → AM-level false closures (resolved while the fault persists) and
their duration; replay of each rule's notification sequence into unmodified Alerta 9.1.0 (`rq4_consumer` venv,
ack after open as in the demo) to record its state transitions (open/ack/closed). Descriptive.

## 9. Restore plan (`ops/restore.sh`) and verification
Stop the Jobs (SIGTERM → revert); `driver_v2c.py clean` (strict, exit 0 only when clean); fetch results (reader pod,
chunked tar over exec, SHA-256 per file against each trial's MANIFEST.json) before deleting PVCs; oracle mode normal; remove study annotations; scale targets to 1 and
remove the affinity patch (restore the Deployment spec captured in `logs/baseline_pre/`); delete `ps-v2c` objects
and the namespace, Roles/RoleBindings in sock-shop, boutique and default; verify by read-back against the baseline:
1 Ready replica per target, Deployment spec equal to the baseline apart from server-managed fields, no study
annotation, no paperS rule/qdisc/token/watchdog/marker on any debugger, no study RBAC, namespace gone.

## 10. Claim boundary
Two applications on one cluster and mesh, one alert shape (classic-histogram p99), one fault type, staged loss
paths, one oracle implementation. Results are about these conditions, not population frequencies. Outside-contract
failures are expected and reported. The dedicated Prometheus replaces the shared stack used in RQ4 (no shared
configuration may change); its configuration reproduces the RQ4 scrape job.

## 11. Changes from `PROTOCOL_DRAFT.md` (made before the lock, after the dev block; all motivated by dev data)
1. §5.3/§5.4: kff\* inclusion rule for dev trials made explicit; value and table filled from `C8_FREEZE.json`.
2. §6.2: action lateness measured when the manipulation takes effect (dev DS04-S: the pause's 98 s "lateness" was the
   90 s pause itself); settle does not wait for baseline alerts that were active at t0 (carry-over).
3. §6.4: the draft's statement "a sidecar restart always produces a failed scrape" was refuted by dev DS02-V; H is
   handled by a per-series reset scan of the V restarts instead.
4. §6.5: the actual dev block (including the two dev re-runs) and the two pre-fix driver behaviours.
5. §8.1–§8.4: carry-over defined and excluded per rule (primary), all-pairs/pooled sensitivity; kff\* added to the
   McNemar family explicitly (it was listed in the draft's §8.3 but not implemented); safety table for every page
   rule; frontier definition made operational.
6. §2 H3: the loss-off race seen in dev DB01-A-r stated before the confirmatory data.
7. §6.6/§9: chunked fetch through a read-only reader pod; operator memory watch.
