# Drill 2c — PROTOCOL (locked before the fault; SHA-256 + UTC in PROTOCOL.sha256)

Local laptop drill only (127.0.0.1). Real Prometheus 3.13.2 (drill 2's binary) and real Alertmanager 0.33.1 (drill 2b's
binary, alertmanager.exe SHA-256 65FD4D6B…6C07, re-hashed before launch), synthetic exporter of the cost study (drill
2's exporter_local.py, unchanged). Tests two candidate mitigations for the downstream false closure found by drill 2b.
Harness = drill 2b's chain2b.py copied to `harness\chain2c.py` with only the changes listed in §1 (ports, rule files,
process flags, trial kinds, trial lengths, pre-fault wait, no-fault control).

## 1. Variants and processes (each Prometheus with its own Alertmanager, live-study route as 2b)

Every process loads `public.rules.yml` (plain alert), `v2c_persist.rules.yml` (byte-identical to 2b; alerts paperSP_*)
and `v2c_persist_m2.rules.yml` (M2 = the same file with paperSP→paperSQ, group renamed, and one added clause in latch
and hold: `or on() (absent(last_over_time(<own>_state[15m])) unless on() (paperSQ:catalogue_suff == 1))` — fire while
the persisted state is absent and evidence is insufficient, until suff = 1; sufficiency unchanged; `for: 2m` unchanged).

| proc | Prometheus / AM | flags | paperSP group = | paperSQ group = |
|---|---|---|---|---|
| P1 | :19531 / :19461 | defaults (grace 10m, resend-delay 1m) | **REF** (v2c-persist, default flags) | M2-only (exploratory) |
| P2 | :19532 / :19462 | `--rules.alert.for-grace-period=1m --rules.alert.resend-delay=3m` | **M1** | **M1+M2** |
| P3 | :19533 / :19463 | same as P2 (replicate, different evaluation/scrape phases) | **M1** | **M1+M2** |

Exporter 127.0.0.1:19432 (seed 311, 4 replicas, = 2b), webhook 127.0.0.1:19442. Evaluation and scrape 30 s.
Alertmanager: group_by [alertname], group_wait 10s, group_interval 30s, repeat_interval 4h, send_resolved true.
Startup (empty TSDB) happened before this lock; M2 behaviour at startup is reported as exploratory only.

## 2. Incident, conditions (all processes restarted at the same instants R_k = P1 persist-group slot + 25 s)

Pre-fault: wait until suff = 1 and all four guard alerts inactive in all processes. T0 fault on 2 of 4 replicas
(300 ms) → all guard alerts firing in all processes → +15 s telemetry loss on the same 2 replicas → ≥ 105 s, p99 ≤ 150
and plain alert inactive → trials, with the fault and loss ongoing:
1. **S120** 120-s outage (2-min); 2. **PD** double restart (3 s at R, 15 s at R + 120 s); 3. **S300** 300-s outage
(5-min); trials 1–3 end at max(R + {260, 300, 450} s, all non-released guard alerts firing again in all processes + 45 s),
capped at R + {420, 420, 600} s; 4. **TL** TSDB-loss restart (kill, delete TSDB directory, start empty after 15 s);
**E = R4 + 300 s: fault and loss end (genuine recovery)**; wait until all guard alerts inactive (≤ E + 360 s) + 75 s.
5. **NF no-fault control**: with no fault and no loss, suff = 1 and guard alerts inactive, TSDB-loss restart (15 s) of
all three processes; observe 330 s.
n: one chain (time box). Per cell: REF n = 1; M1 n = 2; M1+M2 n = 2; M2-only n = 1 (exploratory); NF: M2 n = 3
(1 default + 2 M1 flags), M1/REF n = 3 (no amnesia clause → no false firing expected). Latch and hold are reported
separately but are not independent. No reruns.

## 3. Measures (5-s polls of /api/v1/rules, /api/v1/query, AM /api/v2/alerts; webhook log)
Valid poll / state-change times / rule-level release exactly as 2b PROTOCOL §3.
- **(a) primary — AM RESOLVED while the fault persists:** a webhook notification `resolved` for a latch/hold alertname
  of a process, received in [T0, E) after that alert's first FIRING notification; attributed to the trial in which it
  arrives. Also: AM endsAt at the kill, re-opening FIRING. For M1 alone after TL the window to E may be shorter than
  the 12-min endsAt: then (a) is reported as **censored**, with the RESOLVED time observed after E.
- **(b) rule-level false release:** latch/hold inactive at a valid poll after first firing and before E (pending ≠ release).
- **(c) NF false FIRING:** a guard latch/hold *firing* at any valid poll after the NF restart, and any FIRING
  notification for it; duration firing; also Unknown alerts firing (existing behaviour, reported).
- **(d) release delay** after E (first inactive evaluation − E) for every guard alert firing at E, and **RESOLVED delay**
  (RESOLVED notification − E and − release); also release→RESOLVED in NF. **(e) stuck:** not released by E + 360 s.
- Descriptive: Prometheus resend period and endsAt − send (from AM polls / notifications) under resend-delay 3m.

## 4. Hypotheses (mechanistic, before measuring)
Prometheus re-sends a firing alert when lastSent + resend-delay is before the evaluation time and sets
endsAt = send + 4 × max(resend-delay, eval interval). Predicted for 3m: re-send every ≈ 210 s, endsAt = send + 720 s,
so 510–720 s of endsAt are left at any kill; for defaults 150–240 s (2b).
- **H1 (M1, outages):** no RESOLVED for S120, PD, S300 (re-fire ≈ outage + 0–30 s + 60 s ≤ ≈ 400 s < 510 s), 0/6 per
  alert for M1 and for M1+M2; REF RESOLVED yes in S120, PD, S300 (positive control). Derived M1 budget: no RESOLVED iff
  outage + first-evaluation delay + ≈ 60 s < endsAt left (≥ 510 s) → safe for outages up to ≈ 7 min in every phase,
  ≈ 10 min in the best phase (not tested beyond 5 min).
- **H2 (M1, TL):** M1 alone does not prevent the TL release: rule-level release at the first evaluation; RESOLVED at
  last send + 12 min (delayed, not prevented; censored at E). REF: rule-level release and RESOLVED before E (2b).
- **H3 (M1+M2, TL):** the amnesia clause makes the latch/hold pending from the first evaluation and firing at ≈ R +
  135–165 s, well within endsAt → no rule-level release (pending only) and no RESOLVED (0/4 alert-cases).
  M2-only with default flags (P1): RESOLVED phase-dependent (exploratory).
- **H4 (M2 noise, NF):** after a TSDB-loss restart without any fault, suff = 0 for ≈ 120–150 s; the M2 latch/hold are
  pending from the first evaluation and **fire falsely iff suff is still 0 at the fifth evaluation** (phase-dependent:
  first scrape later than first evaluation) — then a FIRING notification, latch ≈ 1 evaluation, hold until 90 s of
  ok-suff, then RESOLVED. REF/M1: no latch/hold firing. Unknown fires in all (existing behaviour).
- **H5 (genuine recovery):** M1 flags and M2 do not delay the release (determined by suff and the hold's 90-s window,
  latch ≈ 140 s, hold ≈ 200 s as 2b); RESOLVED ≤ release + 40 s for every variant (resolved alerts are sent at the
  release evaluation regardless of resend-delay). Measured on paperSQ alerts firing at E (M1+M2 in P2/P3 vs M2-only in
  P1); M1 alone and REF are released at TL, so their genuine release delay is not measured in this chain.
Decision: exact Clopper–Pearson 95 % CIs; any RESOLVED while the fault persists is a downstream false closure, stated
plainly; any NF false FIRING is M2's cost, stated plainly.

## 5. Hygiene
127.0.0.1 only; writes only under `rq5_remedies\drill2c_mitigation\`; all processes killed and TSDB / AM data deleted
at the end; no company/internal data or tools.
