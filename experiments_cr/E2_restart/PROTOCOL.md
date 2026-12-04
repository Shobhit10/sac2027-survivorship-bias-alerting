# E2 PROTOCOL: monitor restarts on a live Kubernetes cluster under the tested setting (camera-ready, ACM SAC 2027)

Answers review point R3.2 (plan `REVIEW_ANALYSIS_AND_CAMERA_READY_PLAN_SAC2027.md` Section 3.2, row E2).
Written 24 Nov 2026 before any E2 run. The SHA-256 of this file is recorded in `..\EXP_LOG.md` before the first run
(rule R14); harness files are hashed in `HARNESS_LOCK.md` before the first counted episode. Changes after the lock go
to `AMENDMENTS.md` with time and reason.

## 0. Questions

The submitted paper's decision guide (Table 3) recommends, for monitor restarts during a held incident: store each guard
decision as a recorded series, run Prometheus 3.13.2 with `--rules.alert.resend-delay=3m` and
`--rules.alert.for-grace-period=1m`, and never restart two monitor replicas together. That setting held in local drills
on one machine (drills 2c and 2d). Here it is tested with real Kubernetes restarts.

- **Q1.** Under the tested setting, does any restart close the incident (a RESOLVED notification for the guard alert)
  while the fault persists, for: a single Prometheus pod restart; a single restart with a five-minute outage; a double
  restart; an Alertmanager pod restart; a restart of a faulty pod's telemetry sidecar? All at adverse times.
- **Q2.** Under default flags (the same rules), do the same restarts close it (positive control: the drill can show the
  failure on the cluster)?
- **Q3.** Do restarts without any fault raise a false alarm, and do restarts delay or block the genuine release?

Not answered: two-replica (HA) pairs and rolling updates of a pair (the "never restart together" clause is not
exercised here; drill 2d's local result stands), joint TSDB loss, Alertmanager clusters, restarts longer than five
minutes, other Prometheus or Alertmanager versions, a real application under a real fault.

## 1. Frozen inputs

| Input | Identity |
|---|---|
| Rules | `rq5_remedies\drill2d_ha_restart\rules\public.rules.yml` (SHA-256 058CF4D8D1406D22...) and `v2c_persist.rules.yml` (E3859DC72693F6B1...), byte-identical copies in `harness\rules\` (the drill 2c/2d rule files: plain alert `paperS_H3q_dest`; guard alerts `paperSP_latch`, `paperSP_latch_hold`; `paperSP_unknown`, `paperSP_insufficient`; decision stored as `paperSP:latch_state`, `paperSP:hold_state`) |
| Prometheus | 3.13.2 (`quay.io/prometheus/prometheus:v3.13.2-distroless@sha256:64f71bb84e03c855948418b0fc5dea53e9543d8e3fc9931598f583805507f05e`) |
| Alertmanager | 0.33.1 (`quay.io/prometheus/alertmanager:v0.33.1`, digest pinned in `HARNESS_LOCK.md`) |
| Inventory | kube-state-metrics from the official registry (version and digest pinned in `HARNESS_LOCK.md`), pods only, namespace-scoped |
| Telemetry sidecar | `harness\podexp.py` on `python:3.12-slim@sha256:a6e34c59...` (C7's image): renders, for its own pod, exactly the series of C7's exporter for one catalogue pod (Istio-shaped destination histogram, 20 buckets, three combinations appearing with their first request, two envoy gauges), counters accumulated since its own process start |
| Driver, webhook | `harness\driver_e2.py`, `harness\hook_e2.py`, manifests rendered by `harness\render_e2.py` |

## 2. Testbed (a managed Kubernetes cluster; own temporary node pool with a taint; namespaces `sac-e2-*` only)

- **Units.** 12 independent monitoring units: Q01 to Q10 run the **tested setting (M1)**; R01 and R02 run **default
  flags (REF)** with the same rules. Each unit has its own namespace `sac-e2-<unit>` with:
  - an application: Deployment `catalogue`, 4 replicas; containers `app` (pause image) and `proxy` (the telemetry
    sidecar, port 15090, path `/stats/prometheus`, readiness probe on `/healthz`, `restartPolicy` Always);
  - Prometheus: StatefulSet `prom`, 1 replica, TSDB on a persistent volume (so a pod restart keeps the stored
    decision), scrape and evaluation 30 s, Kubernetes pod discovery in its own namespace (job
    `istio-pods-by-annotation`; target labels `namespace` relabelled to `sock-shop` and `pod`), the shared inventory
    (job `kube-state-metrics`, `honor_labels`, only its own namespace kept, relabelled to `sock-shop`), rules as frozen;
    M1 adds `--rules.alert.resend-delay=3m --rules.alert.for-grace-period=1m`; REF uses the defaults (1m, 10m);
  - Alertmanager: StatefulSet `am`, 1 replica, data on a persistent volume, clustering off; route as drills 2b to 2d
    (`group_by [alertname]`, group_wait 10 s, group_interval 30 s, repeat_interval 4 h; webhook `send_resolved: true`).
- **Shared** (namespace `sac-e2-sys`): kube-state-metrics (pods of the 12 unit namespaces, namespace Roles only), the
  webhook receiver (logs every notification with its receive time to a volume), and the driver (runs the schedule,
  serves the fault and loss control to the sidecars, polls every unit every 5 s, performs the restarts through the
  Kubernetes API with namespace Roles; no ClusterRole, no privileges, no host access).
- The application is synthetic, as in the local drills: the sidecar draws request latencies from C7's model (healthy
  median 8 ms; **fault** = faulty median 300 ms) and answers HTTP 503 to scrapes during a **loss** (the drills' loss).
  Fault and loss are set per pod by the driver's control endpoint, polled every 2 s by each sidecar.

## 3. Conditions and schedule

Every unit runs every condition once per block, in episodes. In each episode all 12 units run the same condition, each
at its own adverse instant (units are independent monitors; they share only the schedule and the inventory).

| Condition | Action at the unit's instant R | Adverse instant R |
|---|---|---|
| **C1 single restart** | delete the Prometheus pod (graceful); the StatefulSet recreates it on the same volume | 10 s before the unit's next re-send |
| **C2 five-minute outage** | scale `prom` to 0; 300 s later scale it back to 1 | 10 s before the next re-send |
| **C3 double restart** | delete the Prometheus pod; 20 s after the new pod is Ready, delete it again | 10 s before the next re-send |
| **C4 Alertmanager restart** | delete the Alertmanager pod (graceful); recreated on its volume | 10 s after the unit's last send (Alertmanager then waits longest for the next re-send) |
| **C5 sidecar restart** | `POST /quitquitquit` to the sidecar of one faulty, lost pod; the kubelet restarts the container, its counters restart from 0 and each combination reappears with its first request | 180 s after the loss starts |
| **NF no-fault control** | delete the Prometheus pod with no fault and no loss | now + 25 s |

The last send is read from the unit's Alertmanager: last send = `endsAt` of `paperSP_latch` − V, with V = 720 s (M1)
or 240 s (REF), and the re-send period is P = 210 s (M1) or 90 s (REF) (drill 2c measurements). R = last send + P −
10 s (C1 to C3) or last send + 10 s (C4), first such instant after the action phase starts. If `endsAt` is not
readable, R = now + 25 s (recorded).

**Episode** (C1 to C5): pre-check (every Prometheus up for at least 300 s; guard alerts and the plain alert inactive;
`paperSP:catalogue_suff` = 1 waited for at most 600 s and recorded if not reached) → **T0**: fault on the two
alphabetically first catalogue pods of every unit → wait until `paperSP_latch` and `paperSP_latch_hold` are firing in
every unit and Alertmanager holds `paperSP_latch` (at most 420 s) → 15 s later **loss** on the same two pods → wait
until the plain alert `paperS_H3q_dest` is inactive in every unit (at least 105 s, at most 300 s) → **action phase**:
each unit acts at its R → **trial end** per unit: C1 to C3 last Prometheus Ready + 180 s; C4 Alertmanager Ready +
240 s; C5 R + 120 s → when every unit has ended, **E**: fault and loss end in every unit (genuine recovery) → observe
until every guard alert is inactive or E + 900 s → cool-down until Alertmanager holds no guard alert (at least 120 s).
**NF episode**: no fault or loss; each unit acts at R; observe 420 s.

**Blocks and n.** Block 1 = episodes C1, C3, C2, C4, C5, NF (in this order). Block 2 = C1, C3, C2, C4, C5. Block 2 is
pre-committed and runs unless the time box (Section 8) ends it; then every completed episode is reported and every
missing one is named. Per block and condition: n = 10 M1 trials and 2 REF trials (unit × episode); after two blocks
n = 20 M1 and 4 REF per condition. NF: n = 12.

## 4. Measures (5-s polls of every unit's Prometheus `/api/v1/rules` and `/api/v1/query`, Alertmanager `/api/v2/alerts`; webhook log; Kubernetes pod status every 2 s around each action)

- **(1) Primary: closure during the fault.** A webhook notification with status `resolved` for `paperSP_latch` of
  the unit, received after the unit's first FIRING notification of the episode and before E. Secondary: the same for
  `paperSP_latch_hold` (not independent of the primary).
- **(2) Rule-level release.** `paperSP_latch` in state `inactive` at a valid poll in [loss start, E) after it fired.
  A valid poll follows the group's first evaluation since the Prometheus process start; `pending` is not a release.
- **(3) False alarm.** A FIRING notification for a guard alert before T0 or after the unit's genuine release, or a guard
  alert firing at a valid poll in the NF window. Duplicate FIRING notifications after a restart are counted separately.
- **(4) Genuine release.** First inactive valid poll of the latch after E, minus E; RESOLVED notification minus E.
  **Stuck**: not released by E + 600 s (the paper's definition). Medians name their population (unit trials with the
  latch firing at E) and treat a trial not released by E + 900 s as censored at 900 s.
- **Covariates.** Outage (delete or scale-down to the new pod Ready), `endsAt` left at R, re-fire (first firing poll
  after the restart), margin = `endsAt` left − (re-fire − R), node of each pod, volume attach time.

## 5. Hypotheses (mechanistic, from drills 2b to 2d, stated before measuring)

Alertmanager sends RESOLVED about 10 s after `endsAt` lapses if Prometheus has not re-sent the alert by then; M1 sets
`endsAt` = send + 720 s and re-sends every 210 s; after a restart the stored decision makes the latch pending at the
first evaluation and firing after the 1-minute grace (re-fire about 65 to 95 s after the start).
- **H1 (M1):** 0 closures in C1, C2, C3 and C4 (margins: C1 about 350 s; C2 about 80 to 150 s; C3 about 250 s; C4 no
  RESOLVED possible because a restarted Alertmanager holds no alert to resolve); 0 rule-level releases.
- **H2 (REF):** closures in most C1, C2 and C3 trials (default flags: `endsAt` = send + 240 s, re-fire after a full
  2-minute pending period); none in C4.
- **H3 (C5):** 0 false releases (the counter decrease makes the evidence insufficient). After E, release is delayed
  until every remembered slot of the restarted pod reappears; some trials stuck (descriptive; the rate depends on the
  synthetic traffic of the rare combination, so only the mechanism, not the rate, transfers).
- **H4 (NF):** 0 false alarms; 0 duplicate deliveries.
- **H5:** genuine release after E as in the drills (latch about 100 to 140 s), stuck 0 in C1 to C4.

## 6. Analysis and decision rules (fixed now)

Exact Clopper–Pearson 95% intervals (two-sided, and the one-sided upper limit when the count is 0) per condition and
arm; blocks reported separately and pooled. Analysis `analysis\analyze_e2.py` (offline, on the pulled raw logs); every
reported number is recomputed by `analysis\audit_e2.py`, written from this protocol without importing the analysis
(R15).
- **D1.** Every M1 closure is reported as a failure of the tested setting, with its covariates and mechanism; the
  paper then narrows Table 3's setting to exclude that condition (no post-hoc mitigation is claimed as tested).
- **D2.** If no M1 closure occurs: "On a managed Kubernetes cluster the tested setting kept every incident open through
  n single restarts, n five-minute outages, n double restarts and n Alertmanager restarts (0 of n each; one-sided 95%
  upper bound u)". The REF result is stated beside it.
- **D3.** If REF closes in none of C1 to C3, the drill's ability to show the failure on the cluster is reported as not
  demonstrated, and D2's wording adds that caveat.
- **D4.** C5 is reported for safety (false releases) and, separately, as the measured stuck rate with its mechanism.
- **D5.** The unit × episode trial is the unit of analysis. Trials of one unit in different episodes share a namespace
  and volumes; this is stated.

## 7. Shakedown (not analysed)

One smoke episode with 2 units (one M1, one REF), shortened waits, to check deployment, discovery, inventory,
notifications, polling and each action once. Defects are fixed and listed in `AMENDMENTS.md` before the harness lock;
smoke data are kept in `runs\smoke\` and never analysed.

## 8. Time box, failures, hygiene

- Time box: block 1 by 25 Nov 2026 18:00 IST; block 2 must finish by 26 Nov 2026 06:00 IST, otherwise the completed
  episodes are reported. No episode is re-run because of its outcome. An episode aborted by an infrastructure failure
  (for example a volume that cannot attach for more than 10 minutes) is recorded with the cause and repeated once at
  the end of its block.
- Writes only to namespaces `sac-e2-*` and to this folder. Namespaces and the pool are deleted after the pull; times go
  to `..\EXP_LOG.md` and the shared cluster calendar. Paper-facing text names no cloud product, cluster or region.

## 9. Reporting and limits of the claims

`RESULTS.md` (per condition and arm: closures, rule-level releases, false alarms, release delays, stuck, covariates;
every trial listed), `results\*.csv`, raw logs in `runs\`. Claims are limited to: one monitor per unit (no HA pair), a
synthetic telemetry sidecar, Prometheus 3.13.2 and Alertmanager 0.33.1, restarts at the stated adverse instants,
outages up to the measured C2 length, 10 to 20 trials per condition.
