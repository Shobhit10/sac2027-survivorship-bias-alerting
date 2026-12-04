# PROTOCOL — LIVE within-pod loss: plain p99 vs simple latch vs guard v2c (Paper S, RQ5 drill 1, live)

Written 2026-10-16 (IST evening) before any counted trial. Locked by SHA-256 + UTC in `LOCK.md` before the first counted
trial; never edited after the lock (deviations → `AMENDMENTS.md`, time-stamped, with new hashes). Everything run
before the lock (toggle smoke, the two dev trials of §11) is NON-CONFIRMATORY and never pooled.
"Protocol-locked before execution (hash recorded locally)", not "pre-registered".

## 1. Question

`drill1_withinpod/RESULTS.md` showed, by a **trace-driven replay** of 14 recorded live trials, that an ingestion-time
loss of the slow replicas' upper histogram buckets (W1, model family PB1) makes the simple latch `L_latch` release
falsely in 14/14 trials while guard v2c holds (0/14; exact McNemar p = 1.22 × 10⁻⁴), with v2c releasing ≈ 2 min after
genuine recovery. Its §8 lists two limitations: (L1) replay, not live; (L2) strong faults only. This study runs the
**same W1 loss live**, on a running Sock Shop with the real scrape → TSDB → rule-engine path, and adds a
**near-threshold** arm (weaker slowdown). It confirms or refutes the replay (§7).

## 2. System (the v2c live harness, reused)

- a managed Kubernetes cluster, temporary user pool `study-pool` (4 × 4-vCPU / 16-GiB, label `paper-s-pool=study`, taint
  `paper-s=sockshop:NoSchedule`; author-approved 16 Oct 14:15 UTC; created 14:28 UTC). Two independent instances
  (streams) **a** and **b** = namespaces `ps-wpa`, `ps-wpb`: copies of the running `sock-shop` application (all 15
  Deployments except the inactive `openloop-*` generators, Services, ConfigMap `orders-index-patch`; images by the
  digests running in `sock-shop`; load generator unchanged except its host) — the A4 pattern of the v2c study
  (`v2c_live/AMENDMENTS.md` A4). `catalogue` at 4 replicas. Placement (as few nodes as the design needs; the fault
  and the loss are pod-local, so replicas need not be on separate nodes): stream a — catalogue on study-node-00,
  everything else on study-node-01; stream b — catalogue on study-node-02, rest on study-node-03. Catalogue replaced once
  after the databases were up (A4 start-up race; done 14:40 UTC).
- Per stream, in namespace `ps-wp` on the support node: monitor `wp-mon-<x>` = the v2c monitor (Prometheus **v3.13.2**,
  same flags, Alertmanager, recorder, pauser) + helper `cfgswitch`; oracle `wp-oracle-<x>` (KSM v2.19.1 + shim, as v2c);
  driver Job with the prober sidecar (`front-end.ps-wp<x>/catalogue`, 1 probe/s) and a results PVC.
- **Rules:** the locked v2c live Sock Shop group (`v2c_live/rules/v2c_live_sock-shop.rules.yml`, sha256 `d8a7be9b…`,
  30 rules: plain p99 `paperS_H3q_dest`, src, H2, kff5m, simple latch/hold (`paperS_latch`, `paperS_latch_hold` =
  L_latch, L_hold), v2c latch/hold/unknown/insufficient, baselines), namespace selector values substituted only
  (A4 rule). θ = 150 ms, rate window 2 m, `for` 2 m, evaluation 30 s, scrape 5 s.
- **Scrape config:** the v2c job `istio-pods-by-annotation` unchanged, plus (i) a marker line at the end of its
  `metric_relabel_configs` where the loss rule is inserted (§3), (ii) a reference job `wp-ref` scraping the same
  targets with the same relabelling whose series are renamed `ref_*` — read by **no** rule (every rule selects the
  `istio_*` names, and every `up` selector in the rules has `job="istio-pods-by-annotation"`); it is the
  complete-world reference in the same TSDB (fault achieved, near-threshold profile, fidelity F4).
- **Driver:** `driver/driver_wp.py`, generated from the v2c long-loss driver (`driver_v2c_ll.py`, sha256 `dd9026b8…`)
  by `driver/make_driver_wp.py` (22 asserted substitutions; diff `driver/WP_DRIVER_DIFF.txt`): conditions W and N,
  actions `drop_on`/`drop_off`, per-trial netem delay, cfgswitch state in preconditions/revert/collection, guards
  restricted to the study-pool nodes (node memory ≥ 90 % twice, NotReady), REF/scrape-metadata collection, and settle ends
  when the core rules are clear (baselines B-* are descriptive here; dev showed B-cstar held for ~1 h after the
  catalogue replacement, which would have forced a 12-min settle in every trial). Everything else
  (preconditions, pod-local NET_ADMIN ephemeral injector `inj_v2c_eph.sh` sha256 `aefa5b50…`, netem with control-port
  bypass and self-limiting watchdogs, read-backs, settle ≤ 720 s, 75 s tail, collection, A3 stuck intervention,
  Prometheus-restart guard, action lateness, re-run and stop logic) is the v2c code.

## 3. The within-pod loss W1 (how it is implemented live)

Ingestion-time drop of the **faulty pods' destination-reported `istio_request_duration_milliseconds_bucket` series
with `le` > 150 ms** (13 of 20 bucket series per label combination: 250, 500, 1000, 2500, 5000, 10000, 30000, 60000,
300000, 600000, 1.8e+06, 3.6e+06, +Inf; values as Prometheus 3 normalises them, e.g. `250.0`) — exactly the replay's
W1 / model PB1. Mechanism (`infra/cfgswitch.py`): the monitor's config file lives in an emptyDir; on `drop_on` the
helper writes the base config plus, at the marker,

```
  - source_labels: [__name__, pod, le]
    regex: 'istio_request_duration_milliseconds_bucket;(<faulty pod 1>|<faulty pod 2>);((250|500|1000|2500|5000|10000|30000|60000|300000|600000|1800000|3600000)(\.0)?|1\.8e\+06|3\.6e\+06|\+Inf)'
    action: drop
```

and calls `POST /-/reload`; it then reads `/api/v1/status/config` and verifies the rule is in the running config.
`drop_off` writes the base config back and reloads (verified absent). The rule files are not changed, so the rule group
keeps its state across reloads (identical groups are kept); `up`, the faulty pods' lower buckets, the healthy pods,
the oracle and all source-reported series are untouched. Smoke (non-confirmatory, `logs/smoke_toggle_a.out`, 20:11
IST): 20 s after the drop the two pods' 13 upper series had no sample and were absent from instant queries (Prometheus
wrote end-of-run staleness markers), their 7 lower series and `up` = 1 continued; 20 s after the restore all 13 were
ingested again. Self-limiting: the helper restores the base config after the action's TTL (end of timeline + 180 s).

## 4. Arms, timeline, near-threshold definition

Both arms use the replay's R2 window: **fault on at 2 min** (netem delay d on both faulty pods' eth0 egress, control
ports bypass), **loss on at 4 min** (= fault-on + 120 s, the replay's t_loss), **fault off at 10 min, immediately
followed by loss off** (restored with the genuine recovery, as replay R2); then settle until no core page alert
(plain, src, H2, kff5m, L latch/hold, v2c latch/hold) is pending or firing (≤ 720 s; a timeout is censoring) and a
75 s tail. Faulty
pair = rank pair into the 4 Ready replicas sorted by name (plan).

- **W (strong):** d = 400 ms (the v2c live / replay fault; faulty requests far above θ).
- **N (near-threshold):** d = d_N (§11), a weaker slowdown that puts the faulty replicas' requests just above θ, in the
  Istio bucket (100, 250] that contains θ. **Why not a pooled p99 of 152–155 ms as in the model:** with the 20 Istio
  buckets the pooled p99 estimate is 100 + 150·(f − 0.01)/f for a share f of requests in (100, 250]; a value in
  (150, 200) needs f ≈ 1.5–3 %, and then < 10 % of probes are slow, so the user SLI (the ground truth of a false
  release) could never be degraded. A degraded SLI (> 10 % slow probes) implies f > 10 % and a pooled estimate of
  ≈ 235–250 ms when the slow requests lie in (100, 250]. "Near-threshold" is therefore operationalised as: **slow
  requests in the θ-bucket (100, 250], pooled p99 estimate in (150, 250]**, faulty replicas' own latency just above θ;
  strong = pooled p99 > 250 ms. Checked per trial on the REF series (§6); since the pooled estimate sits at the
top of the θ-bucket (≈ 245–250 ms at d_N), a few faulty requests above 250 ms can push it just over 250 ms, so the
validity rule for N uses the faulty requests' bucket share (≥ 90 % in (100, 250]) with pooled p99 ≤ 300 ms, and the
strict subset (≤ 250 ms) is reported as a sensitivity analysis.

## 5. Fidelity (every trial; `analyze.py: fidelity`)

- **F1** both reloads verified in the running config, drop rule naming exactly the plan's faulty pair;
- **F2** the faulty pods' 13 upper series per combination have **no sample** with timestamp in (t_drop + 1 s, t_restore)
  (t = reload completion), existed before, and are ingested again within 15 s of the restore;
- **F3** within-pod: the faulty pods' lower series (le ≤ 100) keep ≥ 80 % of the expected samples during the loss and
  their `up` (rules' job) is 1 at every scrape in the loss;
- **F4** the REF copies of the dropped series are present (≥ 80 % of expected samples) — the source kept exposing them;
- **F5** scope: the healthy pods' upper series keep ≥ 80 % of the expected samples.
Driver live check (recorded, abort only if F2 fails at drop-on): 20 s after each reload, series with samples in the last
14 s (upper absent / present again; lower present). Fidelity = F1–F5 all true.

## 6. Measures (live definitions, `v2c_live/analysis/analyze_v2c.py`, copied byte-identical to `lib/`)

Evaluation instants = `paperS:eval_tick` samples; rule state from raw `ALERTS`. Prober SLI: bad probe = HTTP ≠ 200 or
time > L = 250 ms; degraded(t) = > 10 % bad in (t − 60 s, t] (≥ 10 probes). For each rule (plain, src, L_latch,
L_hold, v2c latch, v2c hold; descriptive: kff5m, H2, B-availhold, B-cstar, B-lot1h): `rule_outcome(..., cond="R2")`:
**at risk** = fired before fault-off; **FR (primary)** = ≥ 1 release (after fault-on) with the SLI degraded at that
evaluation and the next two; **indeterminate** if only mixed releases; **FR_gt** = a release while the fault is
injected; **release delay** = final release − fault-off (−1 = released before recovery and never re-fired);
**stuck** = no release within 600 s of fault-off. Descriptive: first release after loss onset, releases before the
loss, v2c insufficient / Unknown evaluations during the loss, SLI degraded share in the fault, carry-over.

**Valid trial:** driver status ok (no abort, no action > 60 s late); fidelity F1–F5; fault achieved (REF p99 of the
faulty pods over [fault-on + 60 s, fault-off] > 150 ms); arm profile achieved (REF over [fault-on + 60 s, fault-off]:
W pooled p99 > 250 ms; N ≥ 90 % of the faulty pods' requests in (100, 250] and pooled p99 in (150, 300] — the strict
profile, pooled p99 ≤ 250 ms, is a pre-declared sensitivity subset); prober coverage ≥ 80 % of minutes (≥ 30 probes); no missed
rule iterations; no unexpected restart of a target pod (driver check). Every trial is reported, valid or not.

## 7. Hypotheses (fixed now) and what confirms or refutes the replay

- **H1 (W):** L_latch releases falsely: prediction every at-risk valid trial, ≈ 120–147 s after loss onset (replay
  119–147 s, median 127 s). Supported if (a) ≥ 1 valid W trial with L_latch FR = 1 and v2c FR = 0 **and** (b) exact 95 %
  CP lower bound of the L_latch FR rate > 0.5.
- **H2:** v2c latch never releases falsely (W and N). Any v2c FR refutes H2 for that arm.
- **H3:** v2c latch not stuck in any valid trial; median release delay after fault-off ≤ 180 s (replay median 127 s).
- **H4 (N):** as H1 for the near-threshold arm (no prediction beyond the model's PB1 mechanism, which is profile-
  independent once all slow evidence is in the dropped buckets).
- References: plain p99 predicted to release falsely in every valid trial (the loss is a real hazard); src 0 (its
  source-reported series are untouched).
- **Primary test:** exact two-sided McNemar, v2c latch vs L_latch, paired by trial, arm W; secondary the same for N;
  Holm over these two. Pairing: a rule not at risk scores 0; a pair with an indeterminate rule is excluded (listed).
  Descriptive McNemar vs plain, L_hold, src.
- **Minimum valid n for a confirmatory claim:** W ≥ 8 valid pairs (smallest attainable p 0.0078); N ≥ 6 (0.031).
  Below that the arm is reported descriptively only.
- **Replay verdict (pre-declared):** *confirmed* if, in W with n ≥ 8, H1 and H2 hold and the primary McNemar has
  p < 0.05; *refuted* if v2c has ≥ 1 FR in valid W trials, or the L_latch FR CP upper bound in W is < 0.5; otherwise
  *inconclusive*. The same rule, applied to N, extends (or not) the result to near-threshold faults.

## 8. Statistics and analysis

`analyze.py` (this folder; locked): exact Clopper–Pearson 95 % intervals and exact one-sided 95 % upper bounds per rule
and arm; McNemar/Holm as §7 (functions of `lib/analyze_v2c.py`); release-delay median/p90/max; fidelity table; per-
trial table incl. invalid trials; REF profiles. Command: `python -B analyze.py` (offline, deterministic; writes
`results/trials.json`, `results/SUMMARY.json`, `results/TABLES.md`, `HEADLINE.json`). Dev trials analysed separately
and labelled DEV. Instance (a/b) is a recorded covariate; trials are pooled across instances.

## 9. Plan, sample size, stop rules

- Plan (`driver/gen_plan.py final <d_N>`, seed 20261016): per stream 15 trials = 3 blocks of {W, W, W, N, N}, order
  shuffled within each block; faulty pairs from the 6 rank pairs, shuffled. Two streams run concurrently (disjoint
  nodes, own monitor/oracle/driver/PVC). Expected capacity ≈ 17–18 min per trial → ≈ 12–14 trials per stream before
  the hard stop, i.e. ≈ 14–17 W and ≈ 9–11 N; targets ≥ 10 W and ≥ 6 N valid.
- **Hard stop: all trials end by 20:00 UTC (20:00Z).** The driver starts a trial only if
  now + 600 s + 720 s + 75 s + 300 s ≤ 20:00Z, else records `skipped_hard_stop`. No trial is started by hand.
- Abort (driver, with full revert): study-pool node NotReady, study-pool node memory ≥ 90 % twice, Prometheus restart, action
  > 60 s late, read-back failure, drop not effective 20 s after reload. Two consecutive aborts stop a stream.
  Aborted/interrupted trials: at most 2 re-runs per stream, appended after the plan (subject to the hard stop).
- Operator watch at least every 30 min (`STATUS.md`): Jobs, pods, node memory, driver progress; fetch of finished
  trials (exec into the driver container, per-file SHA-256 against each trial's MANIFEST.json).

## 10. Low-profile rules and cleanup

Images: only digests running in the cluster (Sock Shop images, Prometheus/Alertmanager/KSM, netshoot, curl 8.10.1) or
MCR (python). No privileged or host pods; the injector is the v2c pod-local ephemeral container (NET_ADMIN + NET_RAW,
pod netns only). Namespaced RBAC only (no ClusterRole); no policy changes; the only cloud-account change is the study node pool.
`sock-shop` and `boutique` are not modified (read-only snapshot of sock-shop only). End: final fetch, delete
`ps-wpa`, `ps-wpb`, `ps-wp` (incl. PVCs), read-back that nothing of ours remains, deletion of the study node pool,
verify the pool is gone, `POOL_RELEASE_OK.md`.

## 11. Dev block (NON-CONFIRMATORY, before the lock) and the choice of d_N

Two dev trials ran concurrently with the counted-trial code: **DA1-W** (stream a, d = 400 ms) — end-to-end check of the
W timeline, reload toggle, fidelity and analysis; **DB1-N150** (stream b, d = 150 ms) — first calibration point for d_N.
DB1 (operator peeks at 14:47–14:50Z; the only alert states seen were "all page alerts firing / pending", no release had yet occurred) showed that the destination-reported duration of a
faulty request is ≈ 2.5 × d (faulty pods' REF p50 375 ms, every faulty request > 250 ms, pooled p99 ≈ 490 ms, probes
45 % bad): 150 ms is a *strong* fault here, not a near-threshold one (the netem delay hits each catalogue → database
round trip and the response). The calibration rule written for DB1 (d_N = 150 if it put the faulty requests in
(100, 250]) is therefore not met, and d_N is calibrated, before the lock and without looking at any guard outcome, by
short manual pulses (`ops/calib.sh`: the same injector script with tokens and a 200 s self-limiting watchdog, ranks
0 and 1, 140 s, **no loss**): candidates **65 ms (stream a) and 80 ms (stream b)**, run simultaneously. Choice rule
(fixed at 14:52Z, before the pulses): the smallest candidate with (i) REF pooled p99 [1 m] in (150, 250], (ii) ≥ 90 %
of the faulty pods' REF requests ≤ 250 ms [1 m], (iii) prober bad fraction over the last 60 s ≥ 0.2; if none, one
more pair (70, 75 ms) under the same rule; if still none satisfies (iii), the smallest candidate satisfying (i)–(ii),
with the warning that FR(SLI) may then be undefined in N (FR_gt is reported alongside). Measurements and the chosen
d_N: `logs/calib_*.out` and the line below (written at the lock, never changed).

**Calibration result (15:03:36–15:05:35Z, read at +100 s):** 65 ms (a): REF pooled p99 247 ms, faulty pods ≤ 250 ms
100 % / 98.6 %, probes bad 0.075 → fails (iii). 80 ms (b): REF pooled p99 247 ms, faulty pods ≤ 250 ms 99.2 % / 99.2 %
(all > 100 ms), probes bad 0.321 → passes (i)–(iii). **d_N = 80 ms.** (The pulses ran during the two dev trials'
settle phase; those dev trials' post-recovery tails are therefore not clean — dev only, noted.)

Dev trials (end-to-end check only): DA1-W and DB1-N150 both passed fidelity F1–F5 and nalyze.py ran on them (outputs
labelled DEV; DB1 is invalid as a near-threshold trial by construction, d = 150 ms being a strong fault).
