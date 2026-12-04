# E2 RESULTS: monitor restarts on a live Kubernetes cluster under the tested setting (camera-ready, ACM SAC 2027)

Protocol `PROTOCOL.md` (locked 2026-11-23T18:45:15Z, SHA-256 34A228C0...1739); amendment `AMENDMENTS.md` A1 (block 1
order: NF before C5); harness lock `HARNESS_LOCK.md` (01:53 IST, 24 Nov 2026). Testbed: 12 independent monitoring units
on a dedicated tainted node pool of a managed Kubernetes cluster (Prometheus 3.13.2 and Alertmanager 0.33.1 as
StatefulSets with persistent volumes, a synthetic telemetry sidecar on 4 application pods per unit, namespace-scoped
kube-state-metrics as the inventory). Units Q01 to Q10 ran the **tested setting** (stored guard decision,
`--rules.alert.resend-delay=3m`, `--rules.alert.for-grace-period=1m`); R01 and R02 ran **default flags** with the same
rules (positive control). Block 1 ran 01:53 to 04:02 IST, block 2 04:02 to 05:50. Raw logs `runs/main/`; analysis
`analysis/analyze_e2.py` → `results/trials_e2.csv`, `summary_e2.json`; tables `analysis/make_tables_e2.py` →
`results/TABLES_E2.md` (every table and range below comes from there); independent audit `analysis/audit_e2.py` →
`results/AUDIT_E2.json` (100 checks, 0 mismatches). Shakedown (not analysed): `runs/smoke/`. **Status: FINAL.**

## 0. Result in brief

- **The tested setting kept every incident open in all 100 restart trials with a fault**: 0 of 20 closures each for
  a single Prometheus pod restart, a five-minute Prometheus outage, a double restart, an Alertmanager pod restart and
  a restart of a faulty pod's telemetry sidecar, every restart at an adverse instant (exact 95% interval [0.000, 0.168]
  per condition; one-sided upper bound 0.139; pooled 0 of 100). It also raised no false alarm in 10 fault-free
  restarts (0 of 10, one-sided upper 0.259), and no guard alert was released at rule level during any fault.
- **The drill can show the failure on the cluster.** With default flags the same restarts closed the incident in 4 of
  4 five-minute outages and 2 of 4 double restarts (0 of 4 for a single short restart, the Alertmanager restart and
  the sidecar restart).
- **Margins.** Under the tested setting the smallest margin to closure (Alertmanager `endsAt` left at the restart minus
  the time to re-fire) was 417 to 447 s for a single restart, 357 to 387 s for a double restart and 116 to 147 s for a
  five-minute outage (the tightest; the earlier local drills put the edge near seven minutes). Real pod restarts on the
  cluster took 4 to 41 s from deletion to Ready; the five-minute outage took 310 to 322 s from scale-down to Ready.
- **Liveness.** After a genuine recovery the guard released a median 121 to 133 s later in C1 to C4. After a sidecar
  restart it released a median 360 s later and stayed stuck (not released 10 minutes after recovery) in 2 of 20
  tested-setting trials: the restarted sidecar's rare series (the error combination) had not reappeared, so a
  remembered slot was missing. This is the stuck mechanism the paper reported from one live trial, now measured.

## 1. Results (T1 of `results/TABLES_E2.md`; blocks separately in T2 and T3; every trial in T4)

| condition | arm | n | closures during the fault [exact 95%] | stuck after recovery | median release delay s | min margin s |
|---|---|---:|---|---|---:|---:|
| C1 single Prometheus pod restart | tested | 20 | 0 [0.000, 0.168] | 0 of 20 | 129 | 417 |
| C2 five-minute Prometheus outage | tested | 20 | 0 [0.000, 0.168] | 0 of 20 | 121 | 116 |
| C3 double restart | tested | 20 | 0 [0.000, 0.168] | 0 of 20 | 130 | 357 |
| C4 Alertmanager pod restart | tested | 20 | 0 [0.000, 0.168] | 0 of 20 | 133 | - |
| C5 telemetry sidecar restart | tested | 20 | 0 [0.000, 0.168] | 2 of 20 | 360 | - |
| NF restart without a fault | tested | 10 | false alarms 0 [0.000, 0.308] | | | |
| C1 | default flags | 4 | 0 [0.000, 0.602] | 0 of 4 | 126 | -3 |
| C2 | default flags | 4 | **4 [0.398, 1.000]** | 0 of 4 | 119 | -304 |
| C3 | default flags | 4 | **2 [0.068, 0.932]** | 0 of 4 | 129 | -63 |
| C4 | default flags | 4 | 0 [0.000, 0.602] | 0 of 4 | 137 | - |
| C5 | default flags | 4 | 0 [0.000, 0.602] | 0 of 4 | 360 | - |
| NF | default flags | 2 | false alarms 0 [0.000, 0.842] | | | |

Populations: one trial per unit and episode; every trial of every episode is included (no exclusion, no repeat).
Release delays: median over the trials with the latch firing at the recovery (all of them); a trial not released 900 s
after recovery would be censored at 900 s (none). Closure = a RESOLVED notification for the latch alert from the
unit's Alertmanager after its first FIRING notification of the episode and before the recovery.

## 2. Decision rules applied

- D1: no closure under the tested setting, so no narrowing of the setting is needed for these conditions.
- D2 wording: "On a managed Kubernetes cluster the tested setting kept every incident open through 20 single restarts,
  20 five-minute outages, 20 double restarts, 20 Alertmanager restarts and 20 telemetry-sidecar restarts (0 of 20
  each; one-sided 95% upper bound 0.139), while default flags closed it in 4 of 4 five-minute outages."
- D3: the positive control closed in C2 and C3, so the drill's ability to show the failure on the cluster is
  demonstrated.
- D4: C5 safety 0 of 20 false releases; stuck 2 of 20 with the stated mechanism.
- D5: units are independent monitors; trials of one unit in different episodes share its namespace and volumes.
- Hypotheses: H1 met (0 closures in C1 to C4); H2 met in C2 and partly in C3 (2 of 4), not in C1 (natural restarts on
  the cluster are short, 4 to 41 s, so the default-flags margin was about -3 s and no RESOLVED was sent); H3 met (no
  false release; some stuck); H4 met (no false alarm); H5 met for C1 to C4.

## 3. What this supports and what it does not

Supports: with real Kubernetes pod deletions, scale-downs and container restarts, persistent volumes, real networking
and Alertmanager notifications, the tested setting (stored decision, 3-minute re-send delay, 1-minute grace period)
kept a held incident open through every tested restart of Prometheus (single, double, five minutes), of Alertmanager
and of a telemetry sidecar, at adverse instants. Does not support: Prometheus HA pairs or rolling updates of a pair
(not exercised; the local drill result stands), outages longer than about five minutes (the margin was 116 s at five
minutes), a lost TSDB, Alertmanager clusters, other versions, or a real application fault (the telemetry is
synthetic, as in the local drills). The sidecar-restart stuck rate depends on the synthetic traffic of the rare series;
only the mechanism transfers.
