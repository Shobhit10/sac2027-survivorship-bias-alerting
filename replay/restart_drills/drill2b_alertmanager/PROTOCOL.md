# Drill 2b — PROTOCOL (locked before any measurement; SHA-256 + UTC in PROTOCOL.sha256)

Local laptop drill only (127.0.0.1): real Prometheus 3.13.2 (`tools\prometheus-3.13.2.windows-amd64\prometheus.exe`,
the binary of drill 2) and real Alertmanager 0.33.1 (official GitHub release zip, SHA-256
b94f1a98…2b23 = the release's sha256sums.txt; alertmanager.exe 65FD4D6B…6C07, `--version` 0.33.1 rev 2c8da51e), with the
cost study's synthetic exporter. No cluster, no HA pair, one version pair. Closes drill 2's open questions:

- **Q1** During the ≈ 120-s post-restart "pending" gap, does Alertmanager send a RESOLVED notification for the latch
  (the incident would close) while the fault persists — for current v2c and for v2c-persist?
- **Q2** Does `--rules.alert.for-grace-period=1m` (below the latch's `for: 2m`) remove the gap?
- **Q3** If the monitor loses its TSDB on restart, does v2c-persist raise Unknown and avoid a false release?

## 1. Setup (harness\chain2b.py; harness\webhook.py; harness\exporter_local.py = drill 2's, unchanged)

- One exporter (127.0.0.1:19431, seed 311; 4 catalogue replicas, 20 buckets, churn 0, err 0 = drill 2), one webhook
  receiver (127.0.0.1:19441: logs receipt time, status firing/resolved, alertname, startsAt/endsAt of every
  notification), and **three Prometheus processes, each with its own Alertmanager** (one AM per monitor, as in the live
  study), all scraping the same exporter, same scrape/evaluation interval 30 s:

| proc | Prometheus | Alertmanager | flags | rule variants | trials 1-4 |
|---|---|---|---|---|---|
| A1 | :19521 | :19451 | defaults (for-grace-period 10m) | v2c (current), v2c-persist-default | S15, S120, PD, TL |
| B1 | :19522 | :19452 | `--rules.alert.for-grace-period=1m` | v2c-persist-1m (+ v2c-1m, exploratory) | S15, S120, PD, TL |
| X1 | :19523 | :19453 | defaults | v2c, v2c-persist-default (replicate of A1) | S15, S120, PD, none |

- Rules: drill 2's `public.rules.yml`, `v2c.rules.yml` (L1 bytes), `v2c_persist.rules.yml` (W = 15m), byte-identical
  (baselines omitted). Prometheus defaults otherwise (lookback 5m, resend-delay 1m, for-outage-tolerance 1h).
- Alertmanager config = live study's: `group_by: [alertname]`, `group_wait 10s`, `group_interval 30s`,
  `repeat_interval 4h`, webhook `send_resolved: true`; default resolve_timeout; clustering disabled
  (`--cluster.listen-address=`).
- Restart = TerminateProcess (as drill 2), same binary/config/TSDB after the downtime. **TL** = kill, delete the
  TSDB directory while stopped, start on an empty directory (15 s downtime).

## 2. Incident and trials (one held incident; fault ongoing throughout until E)

T0 fault on 2 of 4 replicas (median 300 ms) → when all four guard alerts (v2c latch/hold, v2c-persist latch/hold) fire
in all three processes, +15 s: telemetry loss on the same 2 replicas → after ≥ 105 s, with p99 ≤ 150 and the plain
alert inactive in all processes, trials start. Trial k starts at R_k = A1's v2c-group slot + 25 s (drill 2's worst
case for v2c); all processes are restarted at the same instants, each per its plan:
S15 = 15 s down at R; S120 = 120 s down at R; PD = 3 s at R and 15 s at R + 120 s (drill 2's double restart);
TL = TSDB-loss restart (15 s) at R. Trials 1–3 end at max(R + {200, 300, 300} s, the instant when every guard alert
not yet released is firing again in every process + 45 s), capped at R + 420 s. Trial 4 (TL in A1/B1, nothing in X1)
lasts 300 s; then **E = R4 + 300 s: fault and loss end (genuine recovery)**; wait for release (≤ E + 300 s) + 75 s.
n = 1 chain → per variant: v2c n = 2 (A1, X1) for S15/S120/PD; v2c-persist-default n = 2 for S15/S120/PD, n = 1 TL,
release after recovery n = 1 (X1; drill 2 has n = 15); v2c-persist-1m n = 1 for S15/S120/PD/TL. Sized to the 60-min box;
no reruns; small n is reported as such.

## 3. Measures (5-s polls of `/api/v1/rules`, `/api/v1/query`, Alertmanager `/api/v2/alerts`; webhook log)

Valid poll / times of state changes / FR exactly as drill 2 (PROTOCOL §6): valid = process answers and both guard
groups evaluated since the current process start; time = group `lastEvaluation` at the first valid poll in the new state.
- **(a) Downstream false closure (primary, Q1):** a webhook notification with status `resolved` (group) or an alert
  entry `resolved` for a latch/hold alertname (paperS_latch, paperS_latch_hold, paperSP_latch, paperSP_latch_hold) of a
  process, received after that alert's first firing notification and before E. Attributed to the trial during which it
  arrived. Also reported: AM-side absence (alert not listed by `/api/v2/alerts`) and the re-opening FIRING notification.
- **(b) Rule-level false release:** the latch (hold) is *inactive* at a valid poll after its first firing and before E
  (pending is not a release). For TL, a latch/hold that is inactive after the TSDB-loss restart counts as (b),
  whatever the Unknown alert does.
- **(c) Firing gap:** per restart and alert, from the last firing poll before the kill to the first firing poll after
  the restart (and re-fire evaluation time − kill time); "not re-fired before the next trial/E" reported as such.
- **(d) Unknown after TL:** paperSP_unknown firing at every valid poll from the first evaluation after the TL restart to
  E (yes/no; first firing time; gaps); and whether its FIRING notification reached the webhook.
- **(e) Release delay** after E (first inactive evaluation − E), per alert; **(f) stuck** = not released by E + 300 s.

## 4. Hypotheses (mechanistic predictions, stated before measuring)

Prometheus sends a firing alert with endsAt = send time + 4 × max(evaluation interval 30 s, resend-delay 1 m) = 4 min,
re-sending about every 90 s; pending alerts are not sent. Alertmanager resolves an alert whose endsAt passes without a
refresh and notifies `resolved` at the next group flush.
- **H1 (Q1, default grace):** a RESOLVED notification is sent whenever the not-firing gap outlasts the last endsAt:
  predicted **yes** for v2c and v2c-persist-default under S120 (re-fire ≈ R + 245 s) and PD (re-fire ≈ R + 260–275 s,
  v2c not at all); for S15 (re-fire ≈ R + 155 s) only if the last pre-kill send was ≈ 85 s earlier (phase-dependent,
  predicted mostly no).
- **H2 (Q2, grace 1m):** the `for` state is restored after the second post-restart evaluation, so the latch re-fires
  at the third: the gap shrinks to ≈ outage + 60–90 s but is **not removed**; RESOLVED predicted no for S15 and PD,
  possible for S120 (phase-dependent).
- **H3 (Q3, TSDB loss):** v2c-persist's latch and hold do not return after TL (rule-level release, by design P-c),
  paperSP_unknown fires from the first evaluation and holds until recovery, and Alertmanager sends RESOLVED for latch
  and hold (endsAt lapse) plus FIRING for Unknown.
Decision rule: each prediction is reported as observed / not observed per process and trial with exact
(Clopper–Pearson) 95 % CIs on counts; any RESOLVED in the gap is a downstream false closure and is stated plainly,
whatever the hypotheses predicted. Validity: all four guard alerts fired in all processes before the loss; p99 ≤ 150
and plain alert inactive before R1; otherwise reported and excluded.

## 5. Hygiene
Only 127.0.0.1; everything written under `rq5_remedies\drill2b_alertmanager\`; all processes killed and TSDBs / AM
data deleted at the end; no company/internal data or tools.
