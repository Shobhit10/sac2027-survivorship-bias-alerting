# GUARD_CONTRACT — the latch/guard slot, coverage and freshness contract (review gap #11)

Task G-guard (`_tasks\g-guard.md`), 13–14 Oct 2026. Offline only: promtool 3.15.0 and one local Prometheus 3.15.0
on 127.0.0.1:19520 (exporters 19522–19526). No cluster. Nothing in `paper\`, `checker\` or the original rule and
controller files was modified; every new rule/controller version is a copy in this folder.

**Pre-registration.** `PREREG.md` SHA-256 `BE26D99B865784573DFD23C1551989848BF9395B66F4AB08564E268E384EB3FD`
(23:38 IST, before any outcome run) and `PREREG_ADDENDUM_1.md` SHA-256
`CC50AAB6C2386B94D7A4E87EEC25D82C41163BEE2A5B3B1C2DFCF3E0654710D5` (23:40 IST, before any outcome run). Both hashes are
in `PREREG.sha256`. Post-hoc additions are labelled **[post hoc]** and listed in §8.

---

## 0. Result in brief

- **The locked RQ4 guard (v1) does not by itself establish slot or temporal completeness.** In 11 of 34
  pre-registered scenario families (7 perturbation types) its latch released falsely while the fault persisted,
  and every release we replayed against the loss-free world D\* (the 6 failing replacement/gap/restart families;
  in loss-only families REF is D\*) was also wrong there (false-certainty witnesses FC = FC\*):
  - within-target loss of a label combination (ML2) or of the upper buckets (PB1): latch **and** hold in 30/30
    phases, first false release 133.5 s (median) after the loss, i.e. when the lost series drained out of the
    `min by(pod)` over *present* series;
  - near the threshold (true p99 152 ms, or 155 ms for E5L2, vs θ = 150 ms): two missed samples of one combination at a window's leading
    edge (E2) 10/30; an exporter restart with two failed scrapes (CR2) 30/30 latch and 30/30 hold; a lost pod's
    replacement admitted at 22/24 samples (TRL1) 5/30; the same scraped every 4 s (E5L1, E5L2) 26/30 and 13/30;
    an oracle that lists the replacement 30 s late (TR2L) 30/30.
- **The pre-registered v2 guard** (per-slot attempts, declared + learned slot universe, resets, freshness,
  unexpected reporters, history-predates-window) had **0 false releases and 0 FC in all 34 families**
  (804 phase runs per guard, recoveries included), at a liveness price: one missed scrape of a healthy pod → 2 min
  insufficient (v1: 0); release delays after genuine recovery unchanged (latch 0 s, hold 60 s).
- **Exploratory [post hoc]:** v2 still failed when lost pods were scaled down without replacement inside the window
  (SDs, 30/30, a departure of missing evidence); **v2b** (adds a window obligation for departed pods and a W + 15 s
  reset horizon) fixed it and kept 0 FR / 0 FC / 0 FC\* in all 34 pre-registered families, both scale-down tests and
  a benign scale-down (no extra insufficiency). A label value that appears during the loss and is **never observed**
  (NS) defeats v1, v2 and v2b (30/30), as it must defeat every observation-based guard (premise H-seen).
- **Proofs (§3):** Theorem 1 (v2b resolutions are certain under explicit premises), Proposition 2 (v1 is certain
  only under whole-target co-produced loss, gap-free windows, an oracle listing every reporter, no departures or
  exporter restarts — conditions the RQ4 trials met), Lemma 4 (**22/24 is part of no certainty argument**; it is an
  empirical warm-up/gap heuristic with a 6.3–10.4 % leading-edge bias for steady counters and no bound in the
  possible-world sense).
- **One timestamp (§4.4):** the controller's two un-timed queries are 14 ms apart (median; p95 44 ms, max 1.18 s
  under load). On a recorded loss, the two-instant decision was inconsistent for d − 1 s per onset with a gauge
  condition (d = 2, 5 s) and never with the rate condition. Replaying the **unmodified** controller never released a
  persisting fault even with no hold (it reads the source alert first), but released into a fault+loss starting in
  its last countdown poll (6/10 phases at d = 5 s, all with sufficiency 0 at the condition instant). The one-query,
  pinned-instant copy (C1v2) removed every inconsistent decision (0/8 releases with sufficiency 0) but not the
  blind spot itself (it released in 8/10 phases, 3 of them after the recurrence began but before its first failed
  scrape).
- **Honest limits:** synthetic worlds (float counters, 13 buckets, 4 pods) on promtool; near-threshold failures need
  a true value within ≈ 1–3 % of θ; realistic frequencies of within-target slot loss are not measured; the K
  experiment ran once on one loaded host; J3 (millisecond jitter on a backfilled TSDB) was not run.

## 1. Files, integrity and reproduction

| Path | Content |
|---|---|
| `PREREG.md`, `PREREG_ADDENDUM_1.md`, `PREREG.sha256` | pre-registration (hashes above) |
| `rules\v1_locked_paper-s-rq4.rules.yml` | byte-identical copy of `testbed\main\locked\paper-s-rq4.rules.yml` (SHA-256 `DBE9540B…6262`) |
| `rules\v2_paper-s-rq4.rules.yml` (`990745C4…06B1`), `rules\v2b_paper-s-rq4.rules.yml` (`335781B7…6F7`) | the stronger guards; `make_v2_rules.py` regenerates both from the v1 copy (asserts its hash) |
| `silence_controller_v2.py` | copy of `..\controller\silence_controller.py` (unchanged, `977B703C…0614`) whose `_read_prom` issues one query at T = now − settle |
| `gsim.py`, `gharness.py`, `run_all.py`, `run_explore.py`, `run_cmp.py`, `summarize.py` | simulator, promtool harness, pre-registered runs, exploratory runs, complete-world (CMP) and v2b runs, summary |
| `live\k_world.py`, `live\k_analyze.py`, `live\k_run\{events.json, latency.jsonl, rereads.jsonl, prometheus.yml, rules.yml, data\}` | real-time world on 127.0.0.1:19520–19526, K1/K2 analysis, the recorded TSDB |
| `results\out_<fam>_<v>.json`, `results\out_cmp_<fam>_<v>.json` | per-phase outcomes and the full 30 s trace (suff, observed p99, REF p99, CMP p99, firing alerts) |
| `results\summary.json`, `results\SUMMARY.md`, `results\TABLE_MAIN.md` | family summaries (§4) |
| `results\k_live_measures.json`, `results\k1_skew.json`, `results\k2_replay.json`, `results\k2_summary.json` | §4.4 |
| `runs\*.log.gz` | every raw promtool output |

Reproduce: `python run_all.py` (34 pre-registered families × v1, v2), `python run_explore.py` (SD1, SDs, NS, SDb),
`python run_cmp.py` (CMP for 10 families) and `python run_cmp.py --variants v2b ALL`, then `python summarize.py`;
`python live\k_world.py` (≈ 29 min, real time) then `python live\k_analyze.py`. promtool runs are deterministic: the
CMP re-runs reproduced the earlier v1/v2 counts exactly.

---

## 2. The contract

### 2.1 Setting and loss model

- **One evaluation instant t.** A key *a* has the condition φₐ(t) ≡ vₐ(t) > θ, where vₐ is a PromQL expression over
  the raw selectors Qₐ (hypothesis H-Q of Proposition P4). The guard Suffₐ(t) and vₐ(t) must be computed at the same t.
- **Objects and scrape attempts.** Each object o (a pod) has one scrape target. Its attempts Aₒ are fixed by the
  scraper's schedule (jitter allowed), not by the loss (**H-sched**). At every attempt τ Prometheus writes
  `up_o(τ) ∈ {0,1}`; a successful attempt exposes a set Xₒ(τ) of slots (label-distinct series), all stamped τ
  (**H-ts**: no exporter-supplied timestamps).
- **Slots.** For obligation q, Sₒ,q(t) = L × Cₒ(t): the declared bucket layout L (`le` values) times the label
  combinations Cₒ(t) of o (all labels except `le`; e.g. `source_workload`, `response_code`).
- **Oracle.** Exp(t) = the objects the oracle (`kube_pod_status_ready{condition="true"} == 1`) reports at its last
  sample ≤ t; Rep(t) = the objects with any series under the condition's selectors at t.
- **Complete world D\*.** Same objects, oracle and schedule; every attempt succeeds and exposes every slot; counters
  are continuous. The **loss model 𝓛** derives the observed D from D\* by any combination of: failed attempts;
  slots omitted from successful attempts (metric, label combination or bucket loss within one target); target
  removal; identity-label rewrite; exporter restarts (a counter reset that also loses the increments since the last
  exposed sample).
- **Certainty.** *a* is certainly resolved at t if φₐ(t) is false in every world consistent with D under 𝓛, in
  particular in D\* (definition of §5 "Certain resolution", read per sample instead of per series).
- **Certainty is not representativeness.** A new pod's partly filled rate window is the same in D and D\*; whether it
  represents the fault is a property of the estimator vₐ, not of the evidence. We keep these apart: the experiments
  report FC against the logical-replica truth REF (pre-registered) and FC\* against D\* **[post hoc, §8 D2]**.

### 2.2 Obligations, all at one instant t

| ID | Obligation | v1 (locked RQ4) | v2 / v2b (this folder) |
|---|---|---|---|
| **E** | Suffₐ and vₐ at the same t on final data. In-rule: one group evaluation, sufficiency recorded before the latch (precondition 1). Controller: one query at a pinned T ≤ now − settle, settle ≥ scrape timeout | in-rule: yes; controller C1: **no** (two un-timed queries) | C1v2: one query at T = now − 5 s |
| **O** | Exp(t) ≠ ∅; oracle scrape fresh (≤ 45 s); oracle unaffected by the loss and never shrinking silently (H1, H-stable: assumed, not checkable) | non-empty, oracle `up` = 1 | + oracle sample age ≤ 45 s |
| **I1** | Exp(t) ⊆ Obs(t): every expected object's latest attempt succeeded and is ≤ F_s = 10 s old | `up == 1` (no age) | + `time() - timestamp(up) <= 10` |
| **I2** | Rep(t) ⊆ Exp(t): no reporter outside the expected set (H-exp made checkable at t) | **missing** | `absent(group by(pod)(cond selector) unless on(pod) expected)` |
| **S** | Slot completeness: every slot of Sₒ,q(t) is exposed at o's latest attempt; L declared, Cₒ learned since o entered Exp | **pod-level presence only**; coverage = minimum over the *present* bucket series | `count without(le)(σ) == |L|` for every combination; self-referential record `paperS:catalogue_slots_seen` + "no seen slot absent" |
| **T1** | Every attempt of o in (t − W, t] succeeded | **no** (22 of 24 samples suffice) | `min_over_time(up[2m]) == 1` |
| **T2** | Every range slot σ was exposed at every such attempt | **no** | `count_over_time(σ[2m]) == count_over_time(up[2m])` per slot |
| **T4** | No counter reset of σ in (t − W − 15 s, t] | **no** | `resets(σ[2m]) == 0` (v2); horizon 2m15s (v2b) |
| **D** | An object that left Exp inside the window keeps T1/T2 until W after its departure | **no** | v2b only **[post hoc, D4]** |
| **R** | Representativeness (not part of certainty): o's attempts predate the window; declared scrape interval = actual | 22/24 samples ≈ "about 105–110 s of history" at the declared 5 s | `count_over_time(up[15s] offset 2m) >= 1` (time-based, independent of the interval) |
| **F** | Freshness: the release is certain about the world *as of the oldest evidence used* (≥ t − F_s). A fault and a loss that start after a target's last attempt are outside every guard (observability latency ≤ one scrape interval, plus `settle` for C1v2) | implicit | explicit, measured (§4.4) |

The PromQL of v2 is `rules\v2_paper-s-rq4.rules.yml` (generated by `make_v2_rules.py` from a byte-identical copy of
the locked file; only `paperS:catalogue_suff` is replaced and `paperS:catalogue_slots_seen` is inserted before it, so
the latch, hold and Unknown texts are unchanged); v2b is `rules\v2b_paper-s-rq4.rules.yml`.

---

## 3. Proofs

All statements are about Prometheus ≥ 3.0 semantics: a range selector reads the samples with timestamps in the
left-open window (t − W, t]; staleness markers are excluded from range selections; `rate`/`increase` are computed by
`extrapolatedRate` (promql/functions.go).

**Lemma 1 (range functions read only the window).** For f ∈ {`rate`, `increase`, `irate`, `delta`, `resets`,
`changes`, `count_over_time`} the value of f(σ[W]) at t is a function of σ's samples in (t − W, t], of t and of W.
If two worlds give σ the same sample sequence in the window, f agrees. If the sequences differ by a constant c
(a reset before the window in one world only), f agrees except through the counter zero-point clamp of
`extrapolatedRate` (`durationToZero = sampledInterval · first/increase`), which can bind only when the counter was
reset within ≈ 1.1 average sample intervals before the window's first sample.
*Proof.* `extrapolatedRate` uses the first and last sample, the sum of pairwise decreases, the number of samples and
the distances to the window boundaries; all but the zero-point term are invariant under adding c to every sample.
The zero-point term replaces the start extrapolation only if `first/increase < durationToStart/sampledInterval`,
i.e. if the first sample is smaller than the increase accumulated in ≤ 1.1 average intervals, which for a
non-negative counter growing at the window's rate means a reset ≤ 1.1 intervals before it. ∎

**Lemma 2 (T1 ∧ T2 ⇒ the observed window is the complete window).** Under H-sched and H-ts, if T1 and T2 hold for o
and σ at t, then σ's observed samples in (t − W, t] are exactly D\*'s samples there, up to a constant offset.
*Proof.* Let τ₁ < … < τₙ be o's attempts in the window; they are the same in D and D\* (H-sched). `up` is written at
every attempt, so `count_over_time(up[W]) = n`, and T1 says every attempt succeeded. A slot has at most one sample per
attempt and that sample is stamped τᵢ (H-ts), so T2 (`count = n`) means σ was exposed at every τᵢ. An exposed sample
carries D\*'s value except for the offset left by exporter restarts before the window (inside it T4 forbids
resets). ∎

**Lemma 3 (slot universe).** Let H-seen hold: every slot that o has in D\* inside the window is either declared or was
present at some evaluation instant after o entered Exp. Then S at t implies that every such slot is present at t.
*Proof.* `slots_seen` is the union of the slots present at each evaluation since o ∈ Exp (self-reference within the
lookback); S requires each remembered slot and each declared `le` of each present combination to be present now. ∎
H-seen is necessary for *any* observation-based guard: a slot that was never observed and is lost leaves D
identical to a world in which it never existed (exploratory test NS, §4.2). The memory itself lives in the TSDB,
so it is lost with the latch under the restart bound of precondition 6.

**Theorem 1 (v2b guarded resolutions are certain).** Assume E, H1, H-stable, H-prov, H-Q, H-sched, H-ts, H-seen,
H-exp (every object with samples in a window read at t was expected at some evaluation in that window),
**H-reset** (every exporter or process restart is visible as a decrease at the next exposed sample) and
**H-depart** (an object that leaves Exp inside the window exposed all its D\* slots at its last attempt). If v2b's
Suffₐ(t) = 1 and φₐ(t) is false on D, then φₐ(t) is false on D\*, and on every world consistent with D under 𝓛.
*Proof.* Let Z be the objects with samples in a window read at t in D\*. (i) o ∈ Z ∩ Exp(t): by I1 its latest attempt
is fresh; by S and Lemma 3 every D\* slot is present; by T1, T2 and Lemma 2 each slot's window equals D\*'s up to an
offset; T4 with horizon W + 15 s and H-reset exclude a reset inside the window and in the clamp zone before it, so by
Lemma 1 every range function agrees, and instant selectors read the same latest sample. (ii) o ∈ Z \ Exp(t) but
expected inside the window: by D (T1, T2 until its departure) and H-depart the same argument applies to its samples.
(iii) Every other o ∈ Z is excluded by H-exp, and I2 rejects any such object still reporting at t. Hence vₐ(t) is
the same in D and D\*. A world consistent with D under 𝓛 is D\* restricted by losses; as every input of vₐ is complete,
it has the same inputs. ∎
For **v2** (pre-registered) the theorem holds with H-depart strengthened to "no expected object leaves Exp inside
the window after a loss" and with T4 read on (t − W, t]: exploratory test SDs (§4.2) is exactly the violated case.

**Proposition 2 (what the locked v1 guard guarantees).** v1's Suffₐ(t) = 1 implies I1 without an age bound, pod-level
presence of the histogram and ≥ 22 samples for every *present* bucket series of every expected pod. Under the
additional restrictions **R-coprod** (a successful scrape of o exposes all of o's slots for q or none: whole-target
loss only), **R-nogap** (no failed attempt of an expected object inside the window) and **R-rep** (Rep ⊆ Exp:
the oracle reports every new reporter before it serves), together with H-depart, H-reset and no exporter restart,
v1 implies S, T1 and T2 and Theorem 1 applies. *Proof.* R-coprod turns pod-level presence into S and turns
"every attempt succeeded" (R-nogap) into T2; R-rep is I2. ∎
The RQ4 trials satisfy these restrictions: the loss was a whole-target scrape block or discovery removal, the
pod set was static, and replica scrape gaps > 15 s were treated as unintended loss (protocol Q8). None of the v1
failures of §4 occurs in them.

**Lemma 4 (what 22 of 24 proves).** Regular schedule with period s, W = 24 s. (a) `count_over_time(σ[W]) ≥ 22`
means that at most two of the 24 attempts in the window lack a sample of σ. (b) If no missing sample is the first
or the last of the window and no reset is hidden, σ's rate equals the complete-window rate exactly (first and last
samples are D\*'s, both boundary distances are < 1.1·s in both worlds, so both extrapolate fully). (c) If the
missing samples are at the leading edge, `rate` starts at the third sample and extrapolates only s/2 towards the
window start: for a linear counter the rate is under-estimated by (2s + δ − s/2)/W with 0 < δ ≤ s, i.e. 6.3–10.4 %
at s = 5 s and W = 2 min, and with U = ∞ (the missing samples' values are unconstrained) by an unbounded amount. A trailing-edge gap is excluded only when the
slot is co-produced with `up` (R-coprod). (d) A new target with 22 samples has existed for 105–110 s, so its rate
covers ≈ 88–92 % of the window. *Proof.* Direct from `extrapolatedRate` (threshold 1.1 × average interval;
otherwise half an average interval) and the counter zero-point clamp. ∎
**Consequence.** The tolerant 22/24 clause is part of no certainty argument: interior gaps do not need it, and
edge gaps or young targets are not made safe by it. It is an *empirical* warm-up and gap-tolerance heuristic with
a bounded bias for regular, linear counters, and it fails near the threshold (E2, TRL1, E5, CR2 in §4).

**Proposition 3 (one instant).** (a) In-rule: Prometheus evaluates every rule of a group at the group timestamp
t_g and appends a recording rule's output at t_g before the next rule runs, so Suff and φ are evaluated at one
instant. The only residual is ingestion: a scrape stamped ≤ t_g may commit between two rule queries, which affects
at most one in-flight scrape per target (a window of one scrape duration). (b) Controller C1 evaluates Suff at t₁
and φ at t₂ = t₁ + d. A decision ok = Suff(t₁) ∧ ¬φ(t₂) with Suff(t₂) = 0 is possible exactly when a loss is first
detected in (t₁, t₂]; with an instant condition that the loss turns false at once, this happens while the fault
persists. (c) C1v2 evaluates both in one query at one pinned T; with settle ≥ scrape timeout every sample stamped
≤ T has been committed under in-order ingestion (H-final), so the answer is repeatable and E holds.

**Proposition 4 (the hold bounds the skew).** Let H-detect hold (Suff stays 0 while the loss persists). A poll k is
*bad* if Suff(t_k) = 1 and Suff(t_k + d) = 0. Every later poll of the same loss has Suff = 0, so a bad poll can only
be the last poll of a countdown. Hence (i) with hold_s ≥ one poll interval, a fault whose condition was true until
the loss is never released by the skew alone (the countdown would need ¬φ before the loss); (ii) a release whose
final poll is bad is certain about t_k, not about its condition instant t_k + d. With hold_s = 0 (a release on the
first ok poll) a bad poll releases a persisting fault. Measured in §4.4.

---

## 4. Experiments

### 4.1 Design (PREREG §2–§3, addendum 1)

promtool 3.15.0 replays the locked rules (v1) and the copies (v2, v2b) on synthetic worlds that keep the locked
selectors and labels: 4 pods `catalogue-6d7f9c8b4-{a1aaa,b2bbb,c3ccc,d4ddd}` (+ replacements `e5eee`, `f6fff`),
`source_workload` ∈ {front-end 16 rps, orders 4 rps}, 13 buckets, 5 s scrape on a 1 s grid, kube-state-metrics every
30 s, Δ = 30 s, W = 2 m, `for: 2m`, θ = 150 ms. Fault on pods a, b from 4 min; perturbation at 10 min + k s
(k = 0…29; replacement families at 12 min + k); checks every 30 s from 6 to 20 min (29 checks). Profiles: strong
(+400 ms, p99 495 ms as in Sock Shop), strongFE (only the front-end route slow), near1/near2 (steady REF p99 152/155 ms,
calibrated analytically on REF only). Three worlds per run: OBS, REF (logical replicas; pre-registered truth) and,
[post hoc] for the families of §8 D2 and for every v2b run, CMP = D\* (OBS with every loss undone).
Outcomes: FR (latch/hold not firing after it fired while REF p99 > θ), FC (suff = 1, observed p99 ≤ θ, REF > θ),
FC\* (same with CMP), hazard (the plain rule falsely resolves), insufficiency checks.

### 4.2 Results (n = phases or seeds; latch/hold = phases with ≥ 1 false release)

| Family | Perturbation | n | hazard | v1 latch/hold FR | v1 FC (FC*) | v1 first FR (s) | v2 latch/hold FR | v2 FC (FC*) | v2b latch/hold FR | v2b FC / FC* | suff=0 checks v1/v2/v2b |

|---|---|---|---|---|---|---|---|---|---|---|---|

| S0 | control, strong | 1 | 0 | 0/0 | 0 |  | 0/0 | 0 | 0/0 | 0 / 0 | 0/0/0 |

| S0r | control + recovery | 1 | 0 | 0/0 | 0 |  | 0/0 | 0 | 0/0 | 0 / 0 | 0/0/0 |

| N0 | control, near1 | 1 | 0 | 0/0 | 0 |  | 0/0 | 0 | 0/0 | 0 / 0 | 0/0/0 |

| N0r | control near1 + recovery | 1 | 0 | 0/0 | 0 |  | 0/0 | 0 | 0/0 | 0 / 0 | 0/0/0 |

| ML1 | metric family lost (a,b), up=1 | 30 | 30 | 0/0 | 0 |  | 0/0 | 0 | 0/0 | 0 / 0 | 20.0/20.0/20.0 |

| ML2 | label combination lost (a,b; slow route) | 30 | 30 | 30/30 | 30 | 133.5 | 0/0 | 0 | 0/0 | 0 / 0 | 4.0/20.0/20.0 |

| ML2r | ML2 + recovery | 30 | 30 | 30/30 | 30 | 133.5 | 0/0 | 0 | 0/0 | 0 / 0 | 7.0/11.0/11.0 |

| ML3 | pod label dropped (a,b) | 30 | 0 | 0/0 | 0 |  | 0/0 | 0 | 0/0 | 0 / 0 | 20.0/20.0/20.0 |

| PB1 | buckets le>=250 lost (a,b) | 30 | 30 | 30/30 | 30 | 133.5 | 0/0 | 0 | 0/0 | 0 / 0 | 4.0/20.0/20.0 |

| PB1r | PB1 + recovery | 30 | 30 | 30/30 | 30 | 133.5 | 0/0 | 0 | 0/0 | 0 / 0 | 7.0/11.0/11.0 |

| PB2 | +Inf lost | 30 | 0 | 0/0 | 0 |  | 0/0 | 0 | 0/0 | 0 / 0 | 4.0/20.0/20.0 |

| PB3 | le=500 lost | 30 | 0 | 0/0 | 0 |  | 0/0 | 0 | 0/0 | 0 / 0 | 4.0/20.0/20.0 |

| J1 | jitter +/-1 s (5 seeds) | 5 | 0 | 0/0 | 0 |  | 0/0 | 0 | 0/0 | 0 / 0 | 0/0/0 |

| J1r | J1 + recovery | 5 | 0 | 0/0 | 0 |  | 0/0 | 0 | 0/0 | 0 / 0 | 0/0/0 |

| J2 | jitter +/-2 s (5 seeds) | 5 | 0 | 0/0 | 0 |  | 0/0 | 0 | 0/0 | 0 / 0 | 0/0/0 |

| J2r | J2 + recovery | 5 | 0 | 0/0 | 0 |  | 0/0 | 0 | 0/0 | 0 / 0 | 0/0/0 |

| TR1 | b replaced by e, strong | 30 | 0 | 0/0 | 0 |  | 0/0 | 0 | 0/0 | 0 / 0 | 3.0/4.0/4.0 |

| TR1n1 | b replaced, near1 | 30 | 0 | 0/0 | 0 |  | 0/0 | 0 | 0/0 | 0 / 0 | 3.0/4.0/4.0 |

| TR1n2 | b replaced, near2 | 30 | 0 | 0/0 | 0 |  | 0/0 | 0 | 0/0 | 0 / 0 | 3.0/4.0/4.0 |

| TR2 | b replaced, oracle +30 s, near1 | 30 | 0 | 0/0 | 0 |  | 0/0 | 0 | 0/0 | 0 / 0 | 2.0/4.0/4.0 |

| TRLs | a,b lost then replaced, strong | 30 | 30 | 0/0 | 0 (0) |  | 0/0 | 0 (0) | 0/0 | 0 / 0 | 7.5/8.0/8.0 |

| TRL1 | b lost then replaced, near1 | 30 | 30 | 5/0 | 5 (5) | 108 | 0/0 | 0 (0) | 0/0 | 0 / 0 | 7.5/8.0/8.0 |

| TRL2 | b lost then replaced, near2 | 30 | 30 | 0/0 | 0 (0) |  | 0/0 | 0 (0) | 0/0 | 0 / 0 | 7.5/8.0/8.0 |

| TR2L | TRL1 + oracle +30 s | 30 | 30 | 30/0 | 30 (30) | 41.5 | 0/0 | 0 (0) | 0/0 | 0 / 0 | 6.5/8.0/8.0 |

| E5L1 | TRL1, e scraped every 4 s | 30 | 30 | 26/0 | 26 (26) | 97.5 | 0/0 | 0 (0) | 0/0 | 0 / 0 | 7.0/8.0/8.0 |

| E5L2 | TRL2, e scraped every 4 s | 30 | 30 | 13/0 | 13 (13) | 91 | 0/0 | 0 (0) | 0/0 | 0 / 0 | 7.0/8.0/8.0 |

| E5n1 | TR1n1, e every 4 s | 30 | 0 | 0/0 | 0 |  | 0/0 | 0 | 0/0 | 0 / 0 | 3.0/4.0/4.0 |

| CR1 | exporter restart, no missed scrape, near1 | 30 | 0 | 0/0 | 0 |  | 0/0 | 0 | 0/0 | 0 / 0 | 0.0/4.0/4.0 |

| CR2 | exporter restart + 2 failed scrapes, near1 | 30 | 30 | 30/30 | 30 (30) | 28.5 | 0/0 | 0 (0) | 0/0 | 0 / 0 | 0.0/4.0/4.0 |

| CR2r | CR2 + recovery | 30 | 30 | 30/30 | 30 | 28.5 | 0/0 | 0 | 0/0 | 0 / 0 | 0.0/4.0/4.0 |

| E2 | a's front-end combination misses 2 scrapes, near1 | 30 | 10 | 10/0 | 10 (10) | 66.0 | 0/0 | 0 (0) | 0/0 | 0 / 0 | 0.0/4.0/4.0 |

| E3 | a: 2 failed scrapes, near1 | 30 | 5 | 0/0 | 0 |  | 0/0 | 0 | 0/0 | 0 / 0 | 0.0/4.0/4.0 |

| E4 | a: 3 failed scrapes, near1 | 30 | 15 | 0/0 | 0 |  | 0/0 | 0 | 0/0 | 0 / 0 | 4.0/4.0/4.0 |

| B1 | no fault; c misses 1 scrape | 30 | 0 | 0/0 | 0 |  | 0/0 | 0 | 0/0 | 0 / 0 | 0.0/4.0/4.0 |

| SD1 | b lost then scaled down, near1 [exploratory] | 30 | 30 | 0/0 | 0 (0) |  | 0/0 | 0 (0) | 0/0 | 0 / 0 | 5.0/5.0/8.0 |

| SDs | a,b lost then scaled down, strong [exploratory] | 30 | 30 | 30/27 | 30 (30) | 161.5 | 30/27 | 30 (30) | 0/0 | 0 / 0 | 5.0/5.0/8.0 |

| NS | new label value never observed [exploratory] | 30 | 30 | 30/30 | 30 | 22.5 | 30/30 | 30 | 30/30 | 30 / 30 | 0.0/0.0/0.0 |

Reading the table:
- **Controls and timing.** All controls, ±1 s and ±2 s jitter (5 seeds each) and every recovery variant: no false
  release, no FC, no false insufficiency in v1, v2 or v2b; release delay after REF recovery 0 s (latch) and 60 s
  (hold) for all three.
- **Within-target loss.** Whole-family loss (ML1) and an identity-label drop (ML3) are caught by v1's pod-level
  presence. Losing one label combination (ML2) or the upper buckets (PB1) is caught by v1 only while the lost series
  still has samples in the window (4 checks ≈ 2 min); then the series leaves `min by(pod)(count_over_time(...))`, the
  guard reports sufficient and latch and hold release (30/30). +Inf-only (PB2) and le = 500-only (PB3) losses create
  no hazard: `histogram_quantile`'s monotonicity repair absorbs the first, and the second raises p99. v2/v2b stay
  insufficient for the whole loss (20 checks).
- **22/24 edges and gaps (near1).** Interior gaps of 2 or 3 failed scrapes (E3, E4) leave `rate` unchanged
  (Lemma 4b): the hazards there (5 and 15 phases) occur during the gap, while v1 is insufficient (`up` = 0). A gap
  of one combination whose 2 missing samples reach the window's leading edge (E2) passes 22/24 and lowers p99 to
  149.8 ms: 10/30 latch releases. An exporter restart with 2 failed scrapes (CR2) passes 22/24 with 10–14 s of
  increments lost: latch and hold release in 30/30 (first 28.5 s after the restart). A restart without a missed
  scrape (CR1) loses ≤ 4 s and creates no hazard.
- **Replacement.** Pure replacements (TR1, TR1n1/2, TR2, E5n1) create no hazard: the deleted pod's samples stay in
  the window ("ghost") and fall as fast as the new pod's weight rises. When the pod's evidence was **lost first**
  (TRL, the live L7 pattern), the replacement passes 22/24 at ≈ 105–110 s with ≈ 0.9 weight: 5/30 latch releases at
  152 ms (none at 155 ms or strong); scraped every 4 s it reaches 22 samples at 84–88 s: 26/30 (152 ms) and 13/30
  (155 ms). With the oracle 30 s late (TR2L) the new pod is an unexpected, unchecked reporter: 30/30. The hold
  (M = 3) absorbed every replacement case (0/30). In all of them FC\* = FC: the windows still held the lost pod's
  missing samples, so these are certainty failures, not only warm-up bias.
- **[Exploratory] departure and never-seen slots.** Lost pods removed without replacement (SDs) leave their missing
  samples inside the window after they left the expected set: v1 and v2 release falsely (30/30 latch, 27/30 hold,
  first 161.5 s after the loss, FC\* 30/30); v2b holds (8 insufficient checks). A benign scale-down without loss (SDb)
  costs v2b nothing extra (0–1 insufficient check, as v1 and v2). A new label value that is never exposed on the
  faulty pods (NS) defeats all three guards.

### 4.3 Liveness of the stronger guard

| Event | v1 insufficient | v2 / v2b insufficient |
|---|---|---|
| one missed scrape of a healthy pod (B1) | 0 checks | 4 checks (2 min) |
| exporter restart without a missed scrape (CR1) | 0 | 4 (the `resets` clause) |
| interior gap of 2 failed scrapes (E3) | 0 | 4 |
| pure replacement (TR1) | 3 checks | 4 checks |
| lost pod replaced (TRL) | 7.5 | 8 |
| lost pods scaled down (SDs) | 5 | 5 (v2), 8 (v2b) |
| benign scale-down (SDb) | 0–1 | 0–1 |
| release delay after genuine recovery | latch 0 s, hold 60 s | latch 0 s, hold 60 s |

### 4.4 One timestamp: the controller (K, local Prometheus 3.15.0, 127.0.0.1:19520)

Real-time world (`live\k_world.py`, 28.5 min): 4 pod exporters and an oracle scraped every 5 s; two episodes P1, P2
(fault on p1, p2 with 40 % errors; after 90 s their scrapes fail while the fault persists; restore at 180 s) and two
episodes R1, R2 (fault for 120 s, genuine recovery, then fault **and** scrape loss recurring 2 s before / 2 s after
the expected end of the 90 s countdown). Conditions: the controller's rate ratio (as deployed) and an instant gauge
`max(svc_error_ratio) > 0.05`, each with the controller's sufficiency expression (instant variant: `up` + gauge
presence + freshness).

- **Measured skew (unmodified C1 against the local Prometheus, 223 polls, host loaded by other jobs):** sufficiency
  query → condition query start: median **14.2 ms**, p95 **43.9 ms**, max **1.18 s**.
- **Non-repeatable reads:** re-reading the same instant 6.5 s later changed **0/223** answers at T = now and 0/223 at
  T = now − 5 s (for both expressions). Locally the in-flight-scrape window is a few ms, so this race was not
  observed; the settle remains a design requirement, not a measured necessity.
- **K1 (deterministic sweep on the recorded TSDB, 0.05 s grid, ±30 s around each loss onset):**

| Onset | Condition | inconsistent decisions (s of t₁) for d = 0.05 / 0.5 / 1 / 2 / 5 s | of which while the fault persists |
|---|---|---|---|
| P1, P2 (persisting fault) | rate | 0 / 0 / 0 / 0 / 0 | 0 |
| P1, P2 | gauge | 0 / 0 / 0 / **1.0 / 4.0** | 1.0 / 4.0 |
| R1 (recurrence) | rate and gauge | 0.05 / 0.5 / 1.0 / 2.0 / 5.0 | (recurrence active) |
| R2 (recurrence) | rate and gauge | 0.05 / 0.5 / 1.0 / 2.0 / 5.0 | (recurrence active) |

  The gauge's d − 1 s comes from the 1 s offset between the two lost pods' scrapes (sufficiency falls at the first
  failed scrape, the condition at the second); the rate condition never flips at the onset because its window
  drains. Observability latency (recurrence started, no failed scrape yet): 0.05 s (R1) and 1.1 s (R2).
- **K2 (replay of the real controller classes, 10 start phases × d ∈ {0.5, 2, 5} s for v1, pinned T = t − 5 s for
  v2; `results\k2_summary.json`):**
  - P1, P2, every configuration (rate or gauge; hold 90 s or **0 s**): **0** releases while the fault persisted, for
    v1 and v2. C1 reads `/api/v1/alerts` first and the source alert cannot resolve before the loss is visible, so the
    skew cannot release a persisting fault — the protection of Proposition 4(i) holds even without a hold here, but it
    depends on that source-state check (K1 shows the bare two-instant decision does flip).
  - R1 (recurrence 2 s before the countdown end): no release in any configuration (the loss was visible first).
  - R2 (2 s after), rate, hold 90 s: v1 released in 6/10 phases at every d; the decision's sufficiency at the condition
    instant was already 0 in **1, 4 and 6** of them for d = 0.5, 2 and 5 s. C1v2 released in **8/10** phases, **0**
    with sufficiency 0 at its pinned instant; in 3 of them the recurrence had begun before T but had not yet produced a
    failed scrape (observability latency), the other 5 decided before the recurrence. The pinned instant makes each
    release certain about T, but it delays visibility by `settle`, so it does not shrink the blind spot at the end of a
    countdown.
  - Gauge condition, R1/R2: every configuration released before the recurrence (the gauge clears at once).

### 4.5 Pre-registered predictions against outcomes (every miss reported)

| Prediction (PREREG §3 / addendum / §4) | Outcome |
|---|---|
| S0, N0 preserved; S0r releases | as predicted |
| ML1 preserved; ML3 preserved | as predicted (ML3: no hazard at all) |
| ML2, PB1: v1 FR after the window drains | as predicted (30/30, latch and hold, 133.5 s) |
| PB2, PB3: no hazard | as predicted |
| J1/J2 preserved; J2 may cause false insufficiency | preserved; **no** false insufficiency (prediction of a liveness cost not borne out) |
| TR1 preserved; TR1n: latch FR in some phases; TR2: FR possible | **not borne out**: no hazard in TR1n1/2 or TR2 (ghost compensation, anticipated in addendum 1) |
| TRL near1: latch FR in some phases, hold absorbs; near2 and strong preserved | as predicted (5/30; 0 hold) |
| TR2L: latch FR, hold absorbs | as predicted (30/30; 0 hold) |
| E5 (TRL-based): more FR than TRL, also near2 | as predicted (26/30, 13/30); TR1n-based E5n1: **no** hazard (not borne out) |
| CR1: small bias, FR possible | **null**: no hazard |
| CR2: FR possible | FR 30/30, and the hold too (stronger than predicted) |
| E2: transient, FR unlikely | **wrong**: 10/30 latch FR when the gap reached the window's leading edge 2 min later |
| E3 preserved; E4 preserved with ≈ 2 min insufficiency | as predicted |
| v2 preserved everywhere; costs liveness (≈ 2 min after one missed scrape) | as predicted |
| K1: inconsistency > 0 for d ≥ detection latency, ≈ 0 as d → 0 | as predicted for the gauge condition and the recurrences; **0 for the rate condition at a persisting fault** (its window drains) |
| K2: v1 uncertain releases only when the recurrence falls in the last poll; v2 0; no skew-only release of the original fault | as predicted (1/4/6 at d = 0.5/2/5 s; v2 0; original fault 0, even with hold 0) |

---

## 5. Disposition of each failure (task step 3)

| Failure (v1) | Disposition |
|---|---|
| Label-combination or bucket loss within one target (ML2, PB1) | **(ii) v2 fix, re-tested:** declared bucket count per combination + learned slot universe → 0/30; **(i)** v1 is certain under R-coprod (Prop. 2), which the RQ4 trials satisfy. Residual premise H-seen, shown necessary by NS. |
| Two missed samples at a window edge (E2) | **(ii)** v2's per-slot attempt check → 0/30; **(iii)** the tolerant 22/24 clause is labelled empirical (Lemma 4). |
| Exporter restart with missed scrapes (CR2) | **(ii)** `min_over_time(up)==1` + `resets()==0` → 0/30; premise H-reset (detectable resets) stated. |
| 22/24 warm-up admits a young replacement (TRL1, E5) | **(ii)** time-based history clause (independent of the scrape interval) → 0/30; **(iii)** 22/24 empirical. |
| Oracle lags a new reporter (TR2L) | **(ii)** unexpected-reporter check (I2) → 0/30; **(i)** v1 certain under R-rep. |
| Controller two-instant read (K) | **(ii)** C1v2 one query at a pinned instant → 0 inconsistent decisions; **(i)** Prop. 4: with C1's source-alert check (and with any hold ≥ one poll) no persisting fault is released by the skew (0 in K2); **(iii)** the claim "every release is certain" is restricted to the decision instant; a fault + loss that starts inside the last poll (v1: skew; v2: settle) is outside every guard. |
| [Exploratory] departure of missing evidence (SDs, v1 and v2) | **(ii)** v2b departure obligation → 0/30 with no cost on a benign scale-down. |
| [Exploratory] never-observed slot (NS) | **(iii)** fundamental for observation-based guards; premise H-seen; only a declared slot universe (e.g. a fixed `response_code` set) removes it. |

## 6. The v2 / v2b changes (diff against the locked guard)

1. Insert before `paperS:catalogue_suff`:
   `paperS:catalogue_slots_seen = ((1 + 0 * BK) and on(pod) EXP) or (paperS:catalogue_slots_seen and on(pod) EXP)`.
2. Per expected pod, in addition to v1's presence checks: `time() - timestamp(up) <= 10`;
   `min_over_time(up[2m]) == 1`; `count_over_time(up[15s] offset 2m) >= 1` (replaces `>= 22`);
   `min by(pod)(count without(le)(BK)) >= 13` (the deployment's declared layout size);
   `unless count_over_time(BK[2m]) != on(pod) group_left() count_over_time(up[2m])`;
   `unless resets(BK[2m]) > 0` (v2b: `[2m15s]`); `unless (paperS:catalogue_slots_seen unless BK)`.
3. Globally: `max(time() - timestamp(up{job="kube-state-metrics"})) <= 45`;
   `absent(group by(pod)(condition selector) unless on(pod) EXP)`;
   v2b: `absent(DEP and on(pod) ((min_over_time(up[2m]) < 1) or (count_over_time(BK[2m]) != on(pod) group_left() count_over_time(up[2m]))))`
   with `DEP = (max_over_time(kube_pod_status_ready{…,condition="true"}[2m]) == 1) unless on(pod) EXP`.
4. Controller: `_read_prom` sends `label_replace((suff),"gq","s","","") or label_replace((cond),"gq","c","","")` with
   `time = now − settle_s` (default 5 s) and rejects answers not stamped at that instant.
5. Unchanged: latch, hold, Unknown, group order (`slots_seen` → `suff` → `ok_suff` → alerts). `promtool check rules`:
   v1 17, v2 18, v2b 18 rules, SUCCESS.

Costs not measured here: query cost of the extra clauses (per-series `count_over_time` comparison, `resets`, the
`slots_seen` series: one per bucket series of each expected pod, i.e. N·B·C extra recorded series).

## 7. Limitations

- Synthetic worlds: float counters, 13 buckets, two label combinations, four pods, constant rates; the failure
  modes follow from PromQL semantics (Lemmas 1–4) and the locked rule text, but how often within-target slot loss,
  exporter restarts with gaps, lagging oracles or 4 s scrapes of a replacement occur in production is not measured.
- The near-threshold failures need the true value within ≈ 1.3 % (152 ms) or 3.3 % (155 ms) of θ; at the Sock Shop
  shape (p99 ≈ 495 ms) only within-target slot loss produced a hazard.
- REF assumes the logical replica keeps serving during an exporter restart (CR2: telemetry-only restart); a workload
  restart that stops serving would shrink the CR2 effect. CMP shows the CR2 releases are certainty failures either way.
- The theorem's premises H1, H-stable, H-exp, H-seen, H-reset, H-depart (v2) and H-sched/H-ts are assumptions; v2b
  checks H-depart's consequence, not H-seen. `slots_seen` lives in the TSDB and is lost under the latch's restart bound.
- K: one real-time run on one shared, loaded host; ten start phases in 0.5 s steps (PREREG said 0.1 s steps; §8 D5);
  local skew is milliseconds, so the measured exposure needs the adversarial timing of R2. No HA pair was run.
- Not run: J3 (millisecond jitter on a backfilled TSDB), analytical CR3 only (an undetected reset needs a
  per-interval increment ≥ the counter's previous value).

## 8. Deviations from the pre-registration

- **D1 (before any outcome run):** added TRL, TR2L and the TRL-based E5 (PREREG_ADDENDUM_1, hashed); the
  TR1n-based E5 was also run (E5n1).
- **D2 [post hoc]:** added FC\* against the complete world CMP for 10 families (TRL1, TR2L, E5L1, E5L2, TRL2, TRLs, E2,
  CR2, SD1, SDs) and for every v2b run, to separate certainty from representativeness. The re-runs reproduced every
  earlier v1/v2 count exactly.
- **D3 [post hoc]:** exploratory families SD1, SDs, NS (and SDb, D4) to probe v2's premises after seeing the
  pre-registered results.
- **D4 [post hoc]:** v2b = v2 + departure obligation + 2m15s reset horizon, written after SDs failed under v2, then run
  on all 34 pre-registered and 4 exploratory families. v2 itself was not changed after the pre-registration.
- **D5:** K2 used 10 start phases (0.5 s steps) and d ∈ {0.5, 2, 5} s instead of 0.1 s steps over all d, because the
  host was heavily loaded by other jobs; K1 covers d ∈ {0.05, 0.5, 1, 2, 5} s on a 0.05 s grid.
- **D6:** J3 was not run (PREREG allowed this). The first K run was aborted after 30 s because Prometheus was not yet
  ready (its data were deleted, the script now waits for `/-/ready`).
