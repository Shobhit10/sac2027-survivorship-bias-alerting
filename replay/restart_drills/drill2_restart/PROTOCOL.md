# Drill 2 PROTOCOL — restart continuity of the v2c latch and a rule-level candidate fix ("v2c-persist")

Status: **locked before any confirmatory incident** (PROTOCOL.sha256 holds this file's SHA-256, the UTC lock time and
the SHA-256 of every harness and rule file). Framing: a *local restart drill with a real Prometheus binary and
synthetic exporters*; the fix is a *candidate*, not live-evaluated on the cluster. Laptop only, every socket on
127.0.0.1, no downloads, no cluster, no company tools.

## 1. Problem (from rq5_remedies\costs_v2c\RESULTS.md §9, E2)

In the cost study's state-continuity probe, two short crash-restarts of the v2c Prometheus (outages 3.3 s and 14.8 s,
2 min apart) during a held incident made the latch lose its firing state: the restarted Prometheus re-created the
latch only as *pending* (`for: 2m` is not restored for rules whose `for` is below `--rules.alert.for-grace-period`,
default 10m), and when the latch's self-reference `ALERTS{alertname="paperS_latch",alertstate="firing"}` left the 5-min
lookback before the `for` was satisfied again, latch, hold and Unknown disappeared 85 s before the fault ended (false
release). Mechanism (re-derived here, to be tested): with evaluation interval I = 30 s, last pre-crash latch
evaluation t_last, a crash at t_last + φ, the latch re-fires at (first group slot after the last restart is ready) +
120 s and survives only if that instant is < t_last + 300 s. In E2, φ ≈ 28 s.

## 2. Set-up (identical to the cost study's L1 probe cell except where stated)

| item | value |
|---|---|
| Prometheus | `$PROMETHEUS`, `--version` 3.13.2 (rev bb5dff00), SHA-256 36163B2CA739608F186589EC5D6694920D94AC942C8ECE4D33868F8C34F7F129 = the live/cost study's version (Windows build) |
| flags | the cost study's local-backend flags: `--config.file --storage.tsdb.path=<local dir> --storage.tsdb.retention.time=2d --web.listen-address=127.0.0.1:<port> --web.enable-lifecycle --log.level=info`; everything else default (lookback 5m, for-grace-period 10m, for-outage-tolerance 1h) |
| TSDB | local disk, `drill2_restart\tsdb\<chain>` (fresh per chain, kept across that chain's restarts, deleted at the end) |
| exporter | `harness\exporter_local.py` = costs_v2c `harness\exporter.py` (SHA-256 AA6520A9…A2C4) with the listen address 0.0.0.0 → 127.0.0.1 (only change); one per chain. Cell: N = 4 catalogue replicas (+ 4 front-end), B = 20 classic buckets (Istio layout), churn 0 (the probe paused churn), err 0 (**deviation from L1's 0.001**, removes the low-count 503 combination behind E1's obligation-X liveness failure, so that restart effects are not confounded with it), rd 15, od 0, grace 20, seeds 301/302/303 |
| membership oracle | the exporter's `/ksm` (kube-state-metrics-like `kube_pod_status_ready`, job kube-state-metrics, 30 s), as in the cost study |
| scrape / evaluation | 30 s / 30 s, http_sd refresh 5 s (L1 cell: s = 30, I = 30) |
| rule files (one process) | `public.rules.yml` (plain alert paperS_H3q_dest; byte-identical to L1), `v2c.rules.yml` (group paper-s-v2c; byte-identical to L1's, SHA-256 0DB711D6…DD02), `v2c_persist.rules.yml` (group paper-s-v2c-persist, §3), `baselines.rules.yml` (cost-study rule set (d), contains the simple latch `Bl_cov_latch` and `paperS_kff5m`; reference only) |
| fault | 2 of the 4 catalogue replicas (the two first by name) become slow (log-normal median 300 ms, σ 0.5) |
| loss | the same 2 replicas answer HTTP 503 to scrapes (telemetry loss; their counters keep running) |

## 3. Variants (paired: both run in every Prometheus process, so every restart hits both)

- **V0 = v2c** (the cost-study guard, unchanged bytes, default flags).
- **V1 = v2c-persist (rules only, same default flags)**, derived by `harness\make_rules.py` from the generated v2c file:
  1. latch hold branch: `max(ALERTS{alertname="paperS_latch",alertstate="firing"})` → `max(last_over_time(paperSP:latch_state[15m]) == 1)`;
  2. new record `paperSP:latch_state`, placed **directly after** the latch alert in the group (so it sees the latch's
     sample of the same evaluation, while the latch reads the state of the previous evaluation):
     `1` if the latch's ALERTS firing sample has this evaluation's timestamp (`timestamp(ALERTS{…firing}) >= time() - 1`,
     i.e. a stale pre-crash sample still inside the lookback does not count), else explicit `0` if
     `suff == 1` and the onset condition (p99 > 150) is false (= a deliberate release by the guard), else **no sample**
     (pending / insufficient: the last decision is carried by `last_over_time[15m]`);
  3. the hold gets the same construction (`paperSP:hold_state`, release condition = the hold's own M = 3 `ok_suff`);
  4. Unknown: `(last_over_time(latch_state[15m]) == 1 unless suff == 1)` **or** amnesia
     `(absent(last_over_time(latch_state[15m])) unless suff == 1)`.
  Sufficiency records (`suff`, `ok_suff`, `slots_seen`, …) are unchanged apart from the rename paperS → paperSP, which is
  needed only to co-host both groups in one process (deployable form = v2c with changes 1–4).
  **New premises of V1:** (P-a) the TSDB survives the restart (same data directory); (P-b) the outage plus the 2-min
  re-pending is shorter than W = 15 min; (P-c) a monitor that loses its TSDB (or is down longer than W) has no
  remembered state — the latch then cannot hold, and the guard answers Unknown (amnesia clause) whenever evidence is
  insufficient; (P-d) the `for: 2m` of the latch is not restored under default flags, so after every restart the latch
  is *pending* (not firing) for ≈ 2 min although it is not released.
- **Deployment complement (not in the confirmatory runs):** `--rules.alert.for-grace-period=1m` (< the latch's `for`)
  makes Prometheus restore the `for` state from `ALERTS_FOR_STATE` (within `--rules.alert.for-outage-tolerance`, 1h), which
  should remove (P-d). Optional exploratory check (§9) only.
- **References (descriptive only):** `Bl_cov_latch` (simple coverage-gated latch with the same `ALERTS` self-reference),
  `paperS_kff5m` (keep_firing_for 5m), plain alert `paperS_H3q_dest`.

## 4. Incident timeline (implemented in `harness\chain.py`; adaptive steps are rules, not judgement)

Each chain: start exporter + Prometheus, settle 240 s, wait for the lock file, then run its incidents back to back.
1. **T0** fault on.
2. **L** = first poll at which all four guard alerts (V0 latch, V0 hold, V1 latch, V1 hold) are live-firing, + 15 s
   (cap T0 + 330 s): loss on (the faulty replicas stop exposing; the plain alert is expected to release falsely here).
3. **R** = first instant ≥ L + 105 s at which both p99 records are ≤ 150 ms and the plain alert is inactive (wait cap
   135 s), then moved to the next instant **25 s after a paper-s-v2c evaluation slot** (adverse phase, φ = 25 s, close to
   E2's ≈ 28 s; slots are fixed across restarts because Prometheus aligns group evaluations to a per-group hash offset).
4. Restart condition at R (kill = TerminateProcess of prometheus.exe, i.e. no graceful shutdown, like the cost study's
   SIGKILL; restart = same binary, same config, same TSDB directory, after the stated downtime):
   - **C** control: no restart;
   - **P3**: kill at R, start at R + 3 s;
   - **P15**: kill at R, start at R + 15 s;
   - **P120**: kill at R, start at R + 120 s ("longer 2-min restart");
   - **PD** double (E2 pattern): kill at R, start at R + 3 s; kill at R + 120 s, start at R + 135 s.
   Outage = kill → `/-/ready`, measured.
5. **E** = R + 300 s: fault and loss end together (genuine recovery; the replicas are healthy and scraped again).
6. Wait until the four guard alerts are live-inactive or E + 300 s; next incident's T0 = that instant + 30 s.

## 5. Allocation and n

Three chains run concurrently (3 Prometheus processes at once — the maximum allowed), each with its own exporter,
TSDB and ports, each running every condition once in a rotated order (fixed before launch):
c1 (seed 301, :19511/:19421) C, P3, PD, P15, P120 · c2 (seed 302, :19512/:19422) PD, P120, C, P3, P15 ·
c3 (seed 303, :19513/:19423) P15, C, P120, PD, P3. Hence **n = 3 incidents per condition, and per variant (paired)**,
15 incidents in total. No reruns. If a chain dies, its remaining incidents are reported missing.

## 6. Measures (from 5-s polls of `/api/v1/rules` = Prometheus's in-memory alert state, plus records via `/api/v1/query`)

A poll is **valid** if the process answers and both guard groups have evaluated since the current process start.
Times of state changes are taken as the group's `lastEvaluation` at the first valid poll showing the new state.
- **False release (FR, primary)**: the latch (separately: the hold) is *inactive* at any valid poll after its first
  firing in the incident and before E. (Pending is not a release.) Time of FR reported relative to R.
- **Release delay D (primary for liveness)**: first evaluation at/after E at which the latch (hold) is inactive, minus E.
- **Stuck (primary for liveness)**: latch (hold) not released by E + 300 s.
- Secondary: not-firing time of the latch between its first firing and E (pending + down + inactive), per restart;
  Unknown alert gaps (V0 paperS_unknown, V1 paperSP_unknown) between L + 30 s and E at valid polls; measured outage;
  TSDB view (ALERTS firing on a 5-s query grid, as in the cost study) from a query_range dump after each incident.
- Validity checks per incident: `all_fired` (all four guard alerts fired before L) and `p99_ok` (p99 ≤ 150 and plain
  alert inactive before R). Incidents failing either are reported and excluded from the hypothesis tests.
- Implementation note (found in the pre-lock settle): Prometheus 3.13 keeps `__name__` on `last_over_time`, so in
  `polls.jsonl` the keys `paperSP:latch_state` / `paperSP:hold_state` hold the `last_over_time(…[15m])` value (the
  remembered decision); instant values of these records come from the per-incident query_range dumps.
- Pre-lock settle observation (all three chains, before any fault): healthy pooled p99 49–78 ms, `suff` = 1 in both
  groups from ≈ 2.5–3 min after start, `latch_state` = 0 written, V1 amnesia-Unknown fired during warm-up and cleared.

## 7. Hypotheses, predictions and decision rules (pre-stated)

- **H1 (v2c falsely releases after restarts):** V0 latch FR in PD in 3/3 incidents (predicted at R + 275 s =
  t_last + 300 s: the second restart is ready at ≈ R + 137 s, first slot R + 155 s, `for` met at R + 275 s, when the
  pre-crash firing sample has just left the lookback). Mechanism-based predictions for the other conditions: P3, P15:
  no FR (re-fire at ≈ R + 125–155 s), but ≥ 120 s pending after the restart; P120: no FR (re-fire at R + 245 s if the
  restart is ready within 5 s; a slower start would push it to R + 275 s and cause FR); C: no FR. Hold: same as latch.
  The V0 Unknown dies with the latch (PD). **Decision:** E2 is *reproduced* if V0 latch FR occurs in ≥ 2 of 3 valid PD
  incidents; otherwise *not reproduced*.
- **H2 (v2c-persist does not falsely release and still releases promptly):** V1 latch and hold FR in 0 of all valid
  incidents (0/15), stuck 0/15, D ≤ 300 s in all, and in incidents where V0 did not falsely release
  |D(V1) − D(V0)| ≤ 30 s (one evaluation; the two groups have different evaluation offsets). Predicted D ≈ 120–180 s
  for the latch (sufficiency needs 2 min of clean history after the replicas return) and + 60–90 s for the hold.
  Predicted limitation (P-d): after every restart the V1 latch is pending ≈ 120 s (not firing, not released); the V1
  Unknown continues (no `for`). **Decision:** H2 *supported* if every listed condition holds; any V1 FR or stuck is a
  failure of the candidate and is reported as such.
- Counts are reported with exact (Clopper–Pearson) 95 % CIs. No pooling with the cluster results.
- References (`Bl_cov_latch`, kff5m) descriptive only.

## 8. Analysis

`analysis\analyze.py` (written after the lock, implementing §6 exactly) produces `analysis\per_incident.csv`,
`analysis\summary.json` and the RESULTS tables. Any deviation from this protocol is listed in RESULTS.md
"Amendments/deviations" with time and reason.

## 9. Optional exploratory step (not confirmatory)

Only if the three chains finish before 06:30 UTC: one PD incident with `--rules.alert.for-grace-period=1m` (both
variants), n = 1, descriptive; it tests whether the flag removes the post-restart pending of (P-d) and whether the flag
alone also rescues V0.

## 10. Hygiene

Only 127.0.0.1 listeners; ≤ 3 Prometheus processes at any time; every started process is killed at the end; TSDB
directories deleted at the end (sizes recorded first). Writes only under `rq5_remedies\drill2_restart\`.
