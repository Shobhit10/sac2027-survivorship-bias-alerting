# Drill 2d — PROTOCOL (locked before the first trial; SHA-256 and UTC in LOCK.md)

**Local drill only** (one laptop, 127.0.0.1). No cluster, no cloud, no production system; nothing here is a claim about
cluster or production behaviour. Real Prometheus 3.13.2 (drills 2–2c binary, prometheus.exe SHA-256 36163B2C…F129)
and real Alertmanager 0.33.1 (drill 2b's verified binary, alertmanager.exe SHA-256 65FD4D6B…6C07), the cost study's
**synthetic** exporter (`harness\exporter_local.py`, byte-identical to drill 2c, SHA-256 25B254AC…), drill 2c's
webhook receiver (adds only the fields `externalURL`, `unit`, `replica` to the log) and the guard rules
`rules\public.rules.yml` + `rules\v2c_persist.rules.yml` (byte-identical to drill 2c: 058CF4D8…, E3859DC7…; alerts
`paperSP_latch`, `paperSP_latch_hold`, `paperSP_unknown`, `paperSP_insufficient`; no M2 amnesia file).
Harness: `harness\chain2d.py` (derived from drill 2c's `chain2c.py`; incident start, loss, validity, polling, kill =
TerminateProcess are copied). Analysis: `analyze.py` (hashed in LOCK.md before the first trial).

## 0. Questions
- **(a) HA pair.** With two Prometheus replicas (identical rules, distinct `replica` external label, dropped by
  `alert_relabel_configs` so Alertmanager deduplicates) sending to a 2-peer gossiping Alertmanager cluster, all with M1,
  is the incident closed (RESOLVED to the receiver) while the fault persists when one replica restarts, both restart in
  sequence, both restart at once, or one replica loses its TSDB? Any false alarm?
- **(b) Longer outages, single monitor with M1:** 7-, 10- and 15-min outages vs 5 min. Where does M1 stop holding?
- **(c) Larger n** for M1 at ≤ 5 min: at least 8 new single-monitor outage trials (5-min outages, the longest
  outage of the earlier ≤ 5-min result and the most adverse one).

M1 = v2c-persist latch state + `--rules.alert.resend-delay=3m` + `--rules.alert.for-grace-period=1m` (drill 2c). Every
Prometheus here runs M1. Evaluation and scrape 30 s.

## 1. Chains, units, processes (two chains run in parallel, separate ports, separate exporters)

Each chain has its own exporter (seed 311, 4 replicas, 2c's cell) and webhook; one held incident; several **units**.
Alertmanager route as drills 2b/2c: `group_by [alertname]`, group_wait 10 s, group_interval 30 s, repeat_interval
4 h, webhook `send_resolved: true` (path `/hook/<unit>`), `--web.external-url=http://127.0.0.1:<port>`.

- **Chain SM** (exporter :19633, webhook :19643): units Q1–Q6, each = one Prometheus (:19731–19736) with its own
  Alertmanager (:19741–19746, no clustering), external label `drill_unit`.
- **Chain HA** (exporter :19632, webhook :19642): units H1–H4, each = replicas A, B (:19701/02 … :19707/08;
  external labels `drill_unit`, `replica: A|B`; `alert_relabel_configs: labeldrop replica`; both replicas load the
  same rule-file path of the unit, so identical rules and evaluation offset) and two Alertmanager peers (web
  :19711/12 … :19717/18; gossip :19721/22 … :19727/28, each peer `--cluster.peer` the other);
  each replica sends to both peers (standard HA).

## 2. Incident and trials

Per chain: setup, 200-s settle, start after LOCK.md exists. Pre-fault: suff = 1 and both guard alerts inactive in all
processes (≤ 300 s). **T0** fault on 2 of 4 replicas (300 ms) → all guard alerts firing in all processes (≤ 360 s) →
+15 s telemetry loss on the same 2 replicas → ≥ 105 s, then p99 ≤ 150 ms and plain alert inactive in all processes
(≤ 135 s) → every unit runs its schedule in its own thread with the fault and the loss ongoing → **E** = when every
unit has finished: fault and loss end (genuine recovery) → wait until all guard alerts inactive (≤ 420 s) + 75 s →
**NF** no-fault control: normal restart (15 s, TSDB kept) of all processes of the chain at one instant, observe 300 s.

Trial end (every trial except H_TL): after the restart(s), ≥ last ready + 100 s, then all not-yet-released guard
alerts of the unit firing at a valid poll + 45 s, capped at last ready + 180 s. Next trial starts after that.

**SM schedules** (outage D in s, kill phase): kill instant R = last send of the unit's latch (Alertmanager endsAt −
720 s) + 210 s·m + φ, first such instant ≥ the earliest start; φ = 200 s (**W**, endsAt left ≈ 520 s, just before a
re-send), 105 s (**M**, ≈ 615 s), 10 s (**B**, ≈ 710 s, just after a send). If endsAt is not readable: slot + 25 s
(recorded). Downtime D measured from the kill to the new start.

| unit | trials in order |
|---|---|
| Q1 | S300-W, S420-M, S600-B, S420-W, S600-W, S900-W |
| Q2 | S300-M, S420-B, S600-W, S420-W, S600-M, S900-M |
| Q3 | S300-B, S420-W, S600-M, S420-W, S600-B, S900-B |
| Q4 | S300-W, S300-M, S300-B, S420-W, S600-B, S300-W, S420-M |
| Q5 | S300-M, S300-B, S300-W, S420-W, S600-W, S300-M, S420-B |
| Q6 | S300-B, S300-W, S300-M, S420-W, S600-M, S300-B, S420-M |

Per condition: S300 n = 15 (W 5, M 5, B 5) → (c); S420 n = 12 (W 7, M 3, B 2; W is the predicted edge); S600
n = 9 (W 3, M 3, B 3); S900 n = 3 (W, M, B) → (b). S900 is last (it is predicted to lose the 15-min persisted state).
Q4–Q6 are still latched at E (genuine-release measure for single-monitor M1).

**HA schedule** (H1–H4 in order; R = replica A's group slot + 25 s; phase not targeted, endsAt left recorded):
1. **H_one600** — replica A down 600 s (B up).
2. **H_roll300** — A down 300 s; B killed as soon as A answers `/-/ready` (rolling-restart order), B down 300 s.
3. **H_both300** — A and B killed at the same instant, both down 300 s.
4. and 5. **H_both600** (twice) — A and B killed at the same instant, both down 600 s.
6. H1–H3: **H_TL** — A killed, its TSDB directory deleted (verified empty), restarted after 15 s; B up; E ≥ R + 300 s.
   H4: **H_one900** — replica B down 900 s (A up; B's persisted state predicted to expire, exploratory, n = 1).
Per condition n = 4 (H_both600 n = 8, H_TL n = 3, H_one900 n = 1).

**Time box.** `--deadline` = 2026-10-16 16:40 UTC: a trial (except H_TL) whose R + longest downtime + 240 s is later
is skipped and reported as skipped. No reruns; every trial is reported.

## 3. Measures (5-s polls of each Prometheus `/api/v1/rules` + `/api/v1/query`, each Alertmanager `/api/v2/alerts` and
`/api/v2/status`; webhook log; Alertmanager state read at every kill)
Valid poll / rule-level release as drills 2b/2c (poll after the group's first evaluation since the process start).
- **(1) primary — closure during the fault:** a webhook notification with an alert `resolved` for a guard alertname
  (paperSP_latch, paperSP_latch_hold) of a unit, received in [T0, E) after that unit's first FIRING notification for
  it. Attributed to the trial whose [R, trial end) contains it ("between trials" otherwise). Unit of analysis = unit ×
  trial; latch and hold reported separately (not independent); primary cell = latch. For HA, deliveries from the two
  peers are deduplicated per (unit, alert, status) within 60 s; duplicate deliveries are counted separately.
- **(2) rule-level release:** a guard alert of a process inactive at a valid poll after its first firing, before E.
- **(3) false alarm:** a FIRING notification for a guard alert received before T0 or after the unit's genuine release
  (in particular in NF), or a guard alert firing at a valid poll in the NF window; also reported: `replica` label
  present in any notification (relabel failure), and paperSP_unknown / paperSP_insufficient notifications (existing
  behaviour, descriptive).
- **(4) release delay** after E: first inactive valid poll − E per process and guard alert firing at E; RESOLVED
  notification − E per unit. **Stuck:** not released by E + 420 s.
- **Covariates per trial:** Alertmanager endsAt left at the kill (per guard alert, per peer), outage = ready − kill,
  re-fire = first firing valid poll after the restart, FIRING re-opening notification, margin = endsAt left − (re-fire
  − kill), Alertmanager cluster status.

## 4. Hypotheses (mechanistic, stated before measuring)
Rule from drills 2b/2c: Prometheus sets endsAt = evaluation + 4 × 3 min = 720 s and re-sends every 210 s; a killed
Prometheus sends nothing; after restart the latch fires again at the third evaluation (grace 1m), ≈ 65–95 s after
the new start, if its persisted state is younger than 15 min. Alertmanager sends RESOLVED (≈ 10 s after endsAt lapses)
**iff the re-fire comes after endsAt** (Alertmanager's `resolve_timeout` is not used: Prometheus always sets endsAt).
For one monitor: closure iff φ + D + δ > 720 s (φ = time since last send at the kill, δ = re-fire − start + start-up).
- **H1 (c):** S300: 0/15 closures (margin ≈ 150–330 s); 0 rule-level releases.
- **H2 (b):** S420: 0/12 (W margin ≈ +30 s, i.e. near the edge; a W closure would not contradict the rule if the
  measured margin is negative); S600: closure in W and M (6/6), none in B (0/3, margin ≈ +30 s); S900: 3/3 closures
  (endsAt lapses during the outage) **and** 3/3 rule-level releases (the persisted state is older than the 15-min
  window at the first evaluation; Unknown fires). Derived threshold: M1 holds in every phase up to ≈ 7 min
  (D < 720 − 210 − 95 ≈ 415 s) and in no phase beyond ≈ 11 min (D > 720 − 0 − 65 ≈ 655 s).
- **H3 (a):** Alertmanager keeps the latest non-expired endsAt from either replica. H_one600: 0/4 closures (B keeps
  re-sending). H_roll300: 0/4 (B's endsAt covers A's 70–95-s pending gap; then A re-sends). H_both300: 0/4 (as one M1
  monitor, ≥ 510 s left > ≈ 380 s). H_both600: closure iff max over replicas of endsAt left < ≈ 670–695 s — likely in
  most of the 8 trials (phase-dependent, not targeted). H_TL: 0/3 closures to E (B holds; the amnesic A never sent
  the alert in its new life, so it sends no resolve) while A shows a rule-level release (3/3) and Unknown. H_one900
  (n = 1): no closure (A holds), B's latch released at rule level after its restart.
- **H4 (false alarms):** 0 guard FIRING notifications outside the fault, 0 guard firing in NF (no amnesia clause), no
  `replica` label in notifications; duplicate deliveries by the two peers: none expected (gossip dedup), reported.
- **H5 (genuine recovery):** release after E as drill 2c (latch ≈ 100–140 s, hold ≈ 160–200 s), RESOLVED ≤ release
  + 40 s, in HA driven by the replica still latched; stuck 0.
Decision: exact Clopper–Pearson 95 % CIs; every RESOLVED during the fault is a downstream false closure, stated plainly.
"M1 stops holding" = the shortest tested outage with any closure in a tested phase, plus the margin rule fitted to the
measured covariates. Analysis: `python -B analyze.py` from this folder (offline, raw logs in `runs\`) →
`analysis\summary.json`, `analysis\tables.md`, `HEADLINE.json`. (c) is also pooled with drill 2c's M1 0/6 and M1+M2
0/6 (RESULTS §6), reported separately from the new count.

## 5. Hygiene
127.0.0.1 only; writes only under `rq5_remedies\drill2d_ha_restart\`; all processes killed and TSDB/Alertmanager data
deleted at the end; no company/internal data or tools; no paper file is edited. A harness smoke test (no fault, one
5-s restart, `smoke\`) ran before the lock to check process start, gossip and polling; it is not a trial and is not
analysed. Changes after the lock go to AMENDMENTS.md with UTC time and new hashes.
