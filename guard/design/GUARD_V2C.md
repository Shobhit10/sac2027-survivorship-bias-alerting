# GUARD_V2C — closing the R1 false-certainty witness N1 (old reset + idle + burst)

Task `_tasks\guard-v2c.md`, 14 Oct 2026. Offline only: promtool 3.15.0 and the Prometheus 3.15.0 engine library
(`checker\fuzz\oracle\oracle.exe`, in-memory). No server, no cluster. Nothing outside `rq5_remedies\guard_contract\v2c\`
was written; the G-guard simulator and harness are imported read-only.

**Pre-registration.** `PREREG_V2C.md` SHA-256 `E01954AF730AAD2926C1F0E69E1EE3EEE27BB386BB046225C35F53BAC7A57AAB`
(10:05 IST, after the step-1 reproduction and before any other run); the hashes of every design file, the v2c rules
and the unchanged v2b input are in `PREREG_V2C.sha256`. Post-hoc material is labelled **[post hoc]** (§7).

## 0. Result in brief

- **N1 reproduces exactly** in both 3.15.0 engines (library and shipped promtool): v2b `suff` = 1 with observed p99
  147.149 ms while the complete world D\* is at 151.372 ms (> θ = 150). The universal v2b certainty claim is
  **withdrawn**: GUARD_CONTRACT.md Lemma 1 needed an unstated growth premise, and its 2m15s reset horizon is not
  related to the zero-point clamp of `rate` (§3.2).
- **The fix (pre-registered before any other run): v2c = v2b ∧ X.** X requires, for every series the condition
  reads, Δ = 0 or first · (n − 1) ≥ 1.1 · Δ in the window. Under it `rate` is provably invariant to any lost
  pre-window offset (Lemma 1′), and wherever a lost offset could change a rate X fails, so v2c returns Unknown
  (Lemma 1″). **Theorem 1′:** v2c resolutions are certain under v2b's premises with H-reset weakened to the window
  (restarts before the window may be arbitrarily old or even hidden), plus H-noST (classic float `rate` path),
  H-loss↓ and H-depart⁺ (a departing object does not restart inside the window; a gap in v2b's proof found here).
- **Pre-registered sweep** (promtool 3.15.0, 3 030 in-premise worlds, 27 630 checks): v2b had **1 330
  false-certainty checks in 606 worlds** (old resets 20 s to 3 600 s before the burst, idle or trickle, every burst
  timing, all weightings and offsets, every ε > 0 level); **v2c had 0**. LV (reset liveness) and the out-of-premise
  HR world as predicted.
- **34 pre-registered families + SD1, SDs, SDb and the new Boutique-D-like BD:** v2c 0 false releases, 0 FC, 0 FC\*
  (**PASS**); its `suff` equals v2b's at 26 794 of 26 796 checks (one extra conservative Unknown in CR2 and CR2r),
  release delays after genuine recovery unchanged (latch 0 s, hold 60 s). The 0/34 result stands as a result for
  that suite, for v2b and v2c alike (Proposition 5).
- **Costs:** BD identical to v2b (insufficient from ≈ 42 s after the pods turn not-Ready to the end; latch held
  8–8.5 min after the reference recovered, truncated by the world's end; live Boutique D: 13 min). After a reset
  followed by idle or bursty traffic v2c adds 1–2 min of insufficiency (none after steady traffic, none without a
  reset). In the adversarial sweep insufficiency at D\*-healthy checks rises from 16.7 % to 23.7 % (B) and from
  16.5 % to 29.4 % (C); 98 % (B) and 87 % (C) of the extra Unknowns are checks where the clamp actually binds.
- **Remaining failure classes:** never-observed slots (NS: 30/30 for v2b and v2c), in-window resets hidden by a burst
  (HR: FC\* for both), an in-window restart of a departing pod (premise H-depart⁺, not demonstrated), start timestamps
  / native histograms (not analysed), float rounding within ~10⁻⁶ of θ, and every premise v2b already had.
- **Checks:** Lemma 1′ held on 4 265 of 4 265 random engine cases where X holds (5 001 cases; Python transcription =
  engine on all); engine library and promtool agree on all 720 cross-checked evaluations.

## 1. Files and reproduction

| Path | Content |
|---|---|
| `PREREG_V2C.md`, `PREREG_V2C.sha256` | pre-registration and hashes |
| `repro_n1.py`, `repro_n1_promtool.py` | step 1: the reviewer's Appendix-B code (engine library) and the same world in promtool |
| `make_v2c_rules.py` → `rules\v2c_paper-s-rq4.rules.yml` (`A045E80C…0786`) | v2c = v2b + obligation X (asserts the v2b hash `335781B7…1F87`) |
| `model.py` | Python transcription of `extrapolatedRate` and `BucketQuantile` (calibration and diagnostics only) |
| `sweep.py`, `ptx.py`, `run_sweep.py` | sweep worlds (parts A, B, C, LV, HR), promtool harness, runner |
| `run_fam.py` | the 34 G-guard families + SD1, SDs, SDb, NS + new BD on promtool (imports `..\gsim.py`, `..\gharness.py` read-only) |
| `lemma1_check.py`, `xcheck_oracle.py` | Lemma 1′ engine check; engine-library vs promtool cross-check |
| `summarize_v2c.py` → `results\SUMMARY_V2C.json`, `results\TABLES_V2C.md` | every number below |
| `results\sweep\*.json`, `results\fam\*.json`, `runs\*.log.gz` | per-check outcomes, raw promtool output |

Reproduce: `python -B repro_n1.py`; `python -B repro_n1_promtool.py v2b v2c`; `python -B run_sweep.py`;
`python -B run_fam.py --variants v2c ALL`; `python -B run_fam.py --variants v2b BD S0r CR2`;
`python -B lemma1_check.py 5000`; `python -B xcheck_oracle.py`; `python -B summarize_v2c.py`.

## 2. Step 1: N1 reproduces exactly

The reviewer's Appendix-B code, unchanged, on the shipped v2b rules in the engine library v0.315.0 (Prometheus 3.15.0,
rev 5241a27), evaluation 600 s (`results\n1_repro.json`):

| Expression at 600 s | Complete world D\* | Observed world D |
|---|---:|---:|
| v2b `paperS:catalogue_suff` | 1 | **1** |
| `paperS:catalogue_p99_dest_ms` | **151.371621621621** | **147.1486486486479** |
| `p99 > 150` | present | **absent** |
| max `resets(bucket[2m15s])` / min `count_over_time(bucket[2m])` | 0 / 24 | 0 / 24 |

The same world in the shipped promtool 3.15.0 binary with the whole v2b group (records and alerts), D\* riding along
as `cmp_*` series: t = 600 s `suff` 1, observed p99 147.148648652, D\* p99 151.371621625 (FC\*); at 540 and 570 s
`suff` 0 because the reset (450 s) is still inside the 2m15s horizon (`results\n1_promtool_v2b.json`). The 10⁻⁸
differences come from writing the counters with six decimals.

**Mechanism.** In D the slow pod's seven upper buckets (le ≥ 250) read 0 at their first in-window sample (485 s) and
148 at 600 s. `extrapolatedRate` (promql/functions.go l. 452–633) computes durationToZero = sampledInterval ·
first/increase = 0 and clamps the start extrapolation from 5 s to 0, so these rates are 148/120 instead of
148·(120/115)/120. In D\* the first value is 10 000, the clamp is inactive, and the upper-bucket mass is 4.3 % larger:
enough to move p99 from 147.15 to 151.37 ms across θ = 150.

## 3. What is certain, and under which premise

### 3.1 Setting

Unchanged from GUARD_CONTRACT.md §2.1: one evaluation instant t; condition φ(t) ≡ v(t) > θ with
v = `histogram_quantile(0.99, sum by (le) (rate(SEL[W])))` (H-Q), W = 2 m; complete world D\*; loss model 𝓛 (failed
attempts, omitted slots, target removal, identity rewrite, exporter restarts that reset a counter and lose every count
since the last exposed sample). *Certainty* of a resolution at t: φ(t) is false in every complete world that 𝓛 could
have turned into the observed D. For a bucket series σ, sₓ(σ) = ((τ₁, x₁), …, (τₙ, xₙ)) are its float samples in the
left-open window (t − W, t] in world x; Δ = xₙ − x₁.

**Engine facts** (Prometheus 3.15.0, `extrapolatedRate`, float path, no start timestamps, no `anchored`/`smoothed`):
- F1: result = xₙ − x₁ + Σ{xᵢ : xᵢ₊₁ < xᵢ} (counter-reset correction).
- F2: dS = τ₁ − (t − W), dE = t − τₙ, S = τₙ − τ₁, a = S/(n − 1), thr = 1.1·a (seconds); n = 1 → no output.
- F3: if dS ≥ thr then dS := a/2; if result > 0 and x₁ ≥ 0, dZ := S·x₁/result and dS := min(dS, dZ) (zero-point clamp).
- F4: if dE ≥ thr then dE := a/2.
- F5: rate = result · (S + dS + dE)/S / W.

Only dZ in F3 depends on the sample values other than through differences.

### 3.2 Why v2b's argument fails

GUARD_CONTRACT.md Lemma 1 states that the clamp "can bind only when the counter was reset within ≈ 1.1 average sample
intervals before the window". By F3 the clamp binds iff result > 0 and x₁·S < dS·Δ: a condition on the **first
in-window value relative to the in-window increase**, not on the reset's age. The lemma's conclusion follows only
under an unstated growth premise (the counter grows at the window's rate since the reset). An idle counter violates
it: after a reset of any age followed by an idle period, x₁ = 0 and dS := 0. Theorem 1's step (i) used the 2m15s
reset horizon to exclude the clamp, so Theorem 1 does not hold as stated. N1 is a counterexample and the universal
v2b certainty claim is withdrawn. (Every v2b *measurement* stands; §5.)

### 3.3 Obligation X and offset invariance

**X(σ, t):** Δ = 0, or x₁·(n − 1) ≥ 1.1·Δ.
In the rules (v2c) X is checked for every series of the condition's own selector, with min/max standing for the
first/last sample (T4 already forbids a decrease in the window), and a 10⁻⁷ margin:
```
and on() absent((min_over_time(SEL[2m]) * (count_over_time(SEL[2m]) - 1))
                < (1.1000001 * (max_over_time(SEL[2m]) - min_over_time(SEL[2m]))))
```

**Lemma 1′ (offset invariance).** Let n ≥ 2, 0 ≤ x₁ ≤ … ≤ xₙ and X(σ, t). Then for every constant c ≥ 0 the samples
(τᵢ, xᵢ + c) have the same `rate` and `increase` at t as (τᵢ, xᵢ) (real arithmetic).
*Proof.* There is no decrease, so result = Δ for both sample sequences (F1; c cancels). F2 and F4 depend only on the
timestamps, t and W. If Δ = 0 both rates are 0. Let Δ > 0. After F3's threshold rule, dS < thr = 1.1·a (either the
raw distance is below thr, or dS = a/2). For the shifted sequence dZ(c) = S·(x₁ + c)/Δ ≥ S·x₁/Δ ≥ S·1.1/(n − 1) =
1.1·a > dS by X. So the clamp is inactive for every c ≥ 0 (c = 0 included), dS, dE and S coincide, and so do the
factors and results (F5). ∎

**Lemma 1″ (X is necessary wherever the clamp matters).** If Δ > 0 and the clamp binds on sₓ(σ) (dZ(0) < dS), then
rate(x + c) > rate(x) for every c > 0, and X(σ, t) fails.
*Proof.* dS(c) = min(dS, S·(x₁ + c)/Δ) is strictly increasing in c until it reaches dS > dZ(0), so the factor and the
rate are strictly larger for every c > 0. X would make the clamp inactive at c = 0 (proof of Lemma 1′). ∎
So every series whose observed rate depends on a lost offset makes v2c insufficient. The converse fails: X can fail
while the clamp does not bind (dS ≪ 1.1·a, e.g. a sample just after the window start); v2c is then conservative
(measured in §4.1 and §4.5 as "X-only Unknown, clamp not binding").

**Lemma 2′ (the observed window is D\*'s window shifted down).** Assume H-sched, H-ts and **H-reset_W**: an exporter
restart between two in-window attempts of o is visible as a decrease at the next exposed sample. If T1, T2 and T4
hold for o and σ at t, there is c_σ ≥ 0 with xᵢ^D = xᵢ^D\* − c_σ for every in-window attempt τᵢ.
*Proof.* The attempts are the same in D and D\* (H-sched); each succeeded (T1) and exposed σ (T2), stamped τᵢ (H-ts).
Under 𝓛 an exposed value is D\*'s value minus the counts lost at restarts: with ρ the last restart of o before τₙ,
D(τ) = D\*(τ) − D\*(ρ) for τ ≥ ρ, since a restart loses every earlier count and keeps every later one (𝓛 never adds
counts: **H-loss↓**). T4 with H-reset_W excludes ρ ∈ (τ₁, τₙ], so ρ ≤ τ₁ and c_σ = D\*(ρ) ≥ 0 is the same for all i
(c_σ = 0 without a restart). ∎
H-reset_W is weaker than v2b's H-reset: restarts **before** the window may be arbitrarily old and even hidden; they only
shift the window by c_σ ≥ 0, which Lemma 1′ neutralises. v2c keeps v2b's 2m15s horizon only so that v2c ⊆ v2b.

**Theorem 1′ (v2c guarded resolutions are certain).** Assume E, H1, H-stable, H-prov, H-Q, H-sched, H-ts, H-seen,
H-exp (as in GUARD_CONTRACT.md Theorem 1), H-reset_W, H-loss↓, **H-depart⁺** (an object that leaves Exp inside the
window exposed all its D\* slots at its last attempt — v2b's H-depart — **and had no exporter restart inside the
window**) and **H-noST** (the condition's `rate` takes the classic float path above: classic float buckets, no
created/start-timestamp ingestion, no `anchored`/`smoothed` modifier). If v2c's Suffₐ(t) = 1 and φₐ(t) is false on
D, then φₐ(t) is false on D\* and on every complete world that 𝓛 could have turned into D.
*Proof.* Theorem 1's proof with Lemma 1 replaced. Let Z be the objects with samples in a window read at t. (i) o ∈ Z ∩
Exp(t): I1 and S with Lemma 3 (H-seen) make every D\* slot present; T1, T2, T4 and Lemma 2′ give each slot's window as
D\*'s minus c_σ ≥ 0; X holds for σ because X ranges over every series of the condition's selector; Lemma 1′ with
c = c_σ gives equal rates. (ii) o left Exp inside the window: obligation D keeps T1, T2 until its departure, H-depart⁺
makes its last exposure complete and excludes a restart between its in-window attempts, so Lemma 2′ applies; its
series are still read by the selector, so X covers them. (iii) Any other object is excluded by H-exp, and I2 rejects
one still reporting at t. Every rate input of v, hence v(t) and φ(t), is the same in D and D\*. A complete world D′
that 𝓛 turns into D has the same attempts and, by Lemma 2′ applied to D′, differs from D in each window only by
constants c′_σ ≥ 0, so Lemma 1′ gives the same φ(t). ∎
The restart half of H-depart⁺ is new **[post hoc, found while re-deriving the proof]**: v2b's obligation D checks only
T1 and T2 for a departed object (no `resets`), so v2b's Theorem 1 step (ii) silently assumed it as well. X already
makes v2c insufficient for most such restarts (after a visible in-window reset the window minimum is the small
post-reset value), but not for one whose next sample is only slightly lower. Adding `or (resets(bucket[2m]) > 0)` to
the departed-object disjunction would discharge it; that variant was not pre-registered or run (§8).

**Proposition 5 (v2c is a strengthening of v2b).** v2c's `suff` is v2b's conjoined with X, so Suff_v2c(t) ≤
Suff_v2b(t) at every t on every input. Both latches have the same condition and `for`; while not firing both
expressions reduce to the condition, so they fire together, and a v2c release needs Suff_v2c = 1, which implies a
v2b release at the same evaluation. Hence the set of evaluations at which v2c's latch (or hold) is not firing after
the first firing is a subset of v2b's, and every v2b false-release count is an upper bound for v2c. In particular
v2b's 0/34 pre-registered result transfers to v2c without re-running; §4.3 re-runs it anyway to measure the cost.

**Floating point (H-fp).** Lemma 1′ is exact in real arithmetic. In float64, (xₙ + c) − (x₁ + c) differs from
xₙ − x₁ by rounding of order ulp(xₙ + c); the engine check (§4.6) measured relative rate differences up to 2.6·10⁻⁷
for offsets up to 10⁸. A p99 within that relative distance of θ can be decided differently by rounding. The 1.1000001
margin keeps the clamp decision itself away from rounding.

### 3.4 What remains uncertain (every residual class we know)

1. **Never-observed slots (H-seen violated)** — NS: a label value that appears during the loss and is never exposed
   on the faulty pods defeats every observation-based guard (§4.3: v2b and v2c 30/30).
2. **Resets inside the window hidden by a burst (H-reset_W violated)** — HR: a restart whose next sample is not lower
   than the previous one. Constructed witness: FC\* for v2b and v2c (§4.4). Not detectable from the samples.
3. **Start-timestamp ingestion, `anchored`/`smoothed` rate, native histograms (H-noST).** With start timestamps the
   engine replaces the extrapolation by a zero sample at the start time and adds the first value to the increase
   (functions.go l. 551–566), an offset-dependent path X does not cover; native histograms clamp on the histogram
   count (l. 603–608). Not analysed; out of scope.
4. **Everything v2b already excluded:** freshness (a fault and a loss that begin after the last attempt), a silently
   shrinking oracle (H1, H-stable), unexpected reporters that were never expected (H-exp), incomplete last exposure or
   an in-window restart of a departing object (H-depart⁺), schedule changes (H-sched), exporter timestamps (H-ts).
5. **Float rounding** within ~10⁻⁶ relative of θ (H-fp).
6. **Representativeness is not certainty.** A young pod's partly filled window is the same in D and D\*; v2c, like v2b,
   leaves that to the estimator (and to the history-predates-window clause R).

## 4. Experiments (pre-registered; PREREG_V2C.md §3–§4)

All outcomes are promtool 3.15.0 evaluations of the full rule group, with the complete world D\* riding along as
`cmp_*` series. **FC\*** at a check: `suff` = 1, observed p99 ≤ 150 or absent, D\* p99 > 150.

### 4.1 The sweep (parts A, B, C)

| Part | Worlds (checks) | v2b FC\* worlds / checks | v2c FC\* | `suff` = 0 share v2b → v2c (all; D\*-healthy checks) |
|---|---|---|---|---|
| A — OFAT around N1 | 36 (324) | 27 / 89 | **0** | 29.0 % → 67.0 %; 43.6 % → 47.3 % |
| B — core factorial | 2 376 (21 384) | 511 / 1 118 | **0** | 18.5 % → 34.7 %; 16.7 % → 23.7 % |
| C — random sample | 600 (5 400) | 68 / 123 | **0** | 19.0 % → 41.7 %; 16.5 % → 29.4 % |

No calibration target was unreachable. Shares are over adversarially constructed worlds (every world bursts after a
reset or idle period), not a deployment duty cycle.

**Where v2b fails (all 1 330 FC\* checks).** Every one had an observed series violating X (model diagnostic:
89/89, 1 118/1 118, 123/123), i.e. a binding clamp; D\* p99 was 150.0–154.6 ms and the observed p99 136.2–150.0 ms
(median gap 9.8 ms, max 14.0 ms). Reset age at the failing check: 130 s to 3 715 s (B: 48 checks at 121–135 s,
676 at 136–300 s, 148 at 301–1 000 s, 246 beyond 1 000 s). The 121–135 s cases are a second flaw of the horizon:
`resets(…[2m15s])` needs the **pre-reset** sample inside the horizon, which has left it once the reset is ≥ 131 s
old at 5 s scrapes. By factor (B, FC\* checks / checks): L = none 0, L = 5 s 0, L = 20 s 24, L ≥ 60 s 75–176 per
level (L = 3 600 s: 115); trickle 0 /s 487, 0.001 /s 469, 0.05 /s 162, 1 /s 0 (a fast trickle rebuilds the first
value); ε = −2 % 0 (D\* healthy), +0.1 % 428, +1 % 411, +3 % 251, +10 % 16, +30 % 12 (at checks where the burst has
partly left the window); burst 5 s 520, 30 s 410, 115 s 188; weights n1 282, split 432, wide 404. In C every offset
profile (flat 10⁴, cumulative 10², 10⁴, 10⁶), both pod sets, both good-traffic modes and distributions, every scrape
phase o = 0…4 and both burst phases produced FC\*. The OFAT worlds without FC\* are exactly L ∈ {none, 5, 20 s},
o = 1, r_t = 1 /s and ε ∈ {−2 %, +3 %, +10 %, +30 %} (single worlds; B and C show the larger ε levels can fail).

**v2c.** 0 FC\* in all 3 012 A/B/C worlds. Its extra Unknowns (v2b `suff` 1, v2c 0): A 123, B 3 467, C 1 226 checks.
Of these the exact clamp binds on some observed series in 123/123, 3 401/3 467 (98.1 %) and 1 069/1 226 (87.2 %);
the rest (66 and 157) are the conservativeness of the 1.1·avg bound (Lemma 1″). 1 084 (B) and 481 (C) extra-Unknown
checks are at D\*-healthy instants (a release cost); the others are at instants where the condition holds in D\*.

### 4.2 Reset liveness (LV, D\* healthy throughout)

Extra insufficient checks of v2c over v2b after the reset at 400 s (both phases identical): `steady` 0;
`idle60` 2 (1 min); `idle300`, `idle900` 4 (2 min); `bursty60` 2; `bursty300` 4. Without a reset: 0 for both. v2b's
own cost after any reset is 4 checks (the 2m15s horizon). So v2c costs at most one rate window per post-reset
resumption, and only when the counter restarts from (near) zero, i.e. exactly when a lost offset could matter.

### 4.3 The 34 pre-registered families, SD1, SDs, SDb, NS and BD

| Family group | n | v2b latch / hold FR, FC, FC\* | v2c latch / hold FR, FC, FC\* | `suff` checks that differ |
|---|---|---|---|---|
| 34 pre-registered (S0 … B1) | 804 phase runs | 0 / 0, 0, 0 | **0 / 0, 0, 0** | 2 of 23 316 (CR2 k = 16, CR2r k = 16) |
| SD1, SDs, SDb (exploratory) | 90 | 0 / 0, 0, 0 | 0 / 0, 0, 0 | 0 |
| BD (new, benign) | 30 | 0 / 0, 0, 0 | 0 / 0, 0, 0 | 0 |
| NS (out of premise H-seen) | 30 | 30 / 30, 30, 30 | 30 / 30, 30, 30 | 121 (v2c Unknown while the new series are young) |

The two differing checks: in CR2/CR2r phase k = 16 the exporter restart at 616 s (failed scrapes 616, 621) leaves the
first in-window value at 750 s equal to 5 s of traffic; X fails although the clamp does not bind (dS = 1 s < dZ =
5 s): one 30 s conservative Unknown, no change to any release (the fault persists; CR2r's release delay is
unchanged). In the same check v2b's horizon did **not** see the restart, which was 134 s old (pre-reset sample
611 s outside it), the second horizon flaw of §4.1. Release delays after genuine recovery (S0r, N0r, ML2r, PB1r, J1r,
J2r, CR2r): latch 0 s, hold 60 s for both. v2b re-runs of S0r and CR2 reproduce the earlier outputs exactly.

### 4.4 Out of premise: HR and NS

HR (a reset of b at 541 s masked by a slow burst larger than b's pre-reset counter, so no decrease is visible): at
570, 600 and 630 s both v2b and v2c have `suff` 1 with observed p99 99.88 ms while D\* is at 247.09 ms (FC\*); X holds
(the first in-window value is the large pre-reset count). From 660 s the reset has left the window, the remaining
offset is pre-window and both are correct. NS: 30/30 phases fail for both (as for v1, v2, v2b); v2c adds Unknown
checks while the new label value's series are young, then fails like v2b once they are not.

### 4.5 Costs

| Cost | v2b | v2c |
|---|---|---|
| Insufficient checks, all 38 in-premise families (26 796 checks) | 8 246 (30.8 %) | 8 248 (30.8 %) |
| Insufficient checks, benign families without BD (S0, S0r, N0, N0r, J1, J1r, J2, J2r, TR1, TR1n1, TR1n2, TR2, E5n1, SDb; 5 916 checks) | 626 (10.6 %) | 626 (10.6 %) |
| Release delay after genuine recovery (7 recovery families, median) | latch 0 s, hold 60 s | latch 0 s, hold 60 s |
| BD: first insufficient check after not-Ready (median) / insufficient until | 41.5 s / end | 41.5 s / end |
| BD: REF healthy after not-Ready (median) / latch firing with Unknown after REF healthy | 128.5 s / 16–17 checks (8–8.5 min, to the world's end) | same |
| One missed scrape of a healthy pod (B1) | 4 checks | 4 checks |
| LV: after a reset, per post-reset resumption from ≈ 0 | 2 min (horizon) | +1 to +2 min |
| Sweep, D\*-healthy checks insufficient (B / C) | 16.7 % / 16.5 % | 23.7 % / 29.4 % |

BD reproduces the Boutique D mechanism: the not-Ready pods keep reporting, I2 (no reporter outside Exp) fails,
and the latch keeps the alert firing with Unknown after the user-visible condition has recovered. X adds nothing
there (the departed pods' counters are constant, Δ = 0). Removing that cost would need admitting fully observed
non-expected reporters (with their own slot memory), which is not part of v2c.

### 4.6 Lemma 1′ in the engine and the engine cross-check

`lemma1_check.py` (engine library, 5 001 cases; first values 0 to 10⁷, offsets 10⁻³ to 10⁸, intervals 1–60 s with
jitter): X held in 4 265 cases and **rate(s + c) = rate(s) in all of them** (largest relative difference 2.6·10⁻⁷, float
rounding of the shifted subtraction at c ≈ 10⁸). X failed in 692 cases; in 535 the offset changed the rate (the clamp
binds and c > 0); in 100 the clamp did not bind (the bound's conservativeness). The reviewer's single counter: rate
1.000 at offset 0 and 1.043478 at offset 100, X violated at offset 0. The Python transcription equals the engine on
every case, and X computed in PromQL equals X computed in Python on every case. `xcheck_oracle.py`: engine library and
promtool agree on `suff`, observed p99 and D\* p99 at all 720 checks of the first 40 Part-C worlds for both variants.

## 5. What happens to the earlier results

- The 0/34 pre-registered result (GUARD_CONTRACT.md §4.2) **stands as a result for that suite**, for v2b as tested
  and for v2c (re-run, identical up to two conservative checks). None of the 34 families contains an old reset
  followed by an idle or bursty counter, so the suite never exercised N1's mechanism; the suite result is not a
  certainty claim.
- GUARD_CONTRACT.md Theorem 1 (v2b certain) is **withdrawn**; Lemma 1 is false as stated. Theorem 1′ replaces it for
  v2c with the premises of §3.3. Proposition 2 (v1 under R-coprod, R-nogap, R-rep, no exporter restart) is not
  affected: with no restart there is no lost offset (c = 0).
- The RQ4 trials (no exporter restarts, whole-target loss) are unaffected.
- The live Boutique evidence for v2b is unaffected and applies to v2c's behaviour there (BD: v2c = v2b).

## 6. Pre-registered predictions against outcomes

| | Prediction | Outcome |
|---|---|---|
| P1 | v2b FC\* beyond N1 | **confirmed**: 606 worlds, 1 330 checks |
| P2 | v2c 0 FC\* in premise (criterion) | **confirmed**: 0 in 3 030 sweep worlds and 38 families |
| P3 | v2b FC\* needs the reset beyond the 2m15s horizon and an X violation; none for L ∈ {none, 5 s} | **partly**: X violated in 1 330/1 330 and none for L ∈ {none, 5 s}, but 52 FC\* checks had resets 130–135 s old (the pre-reset sample, not the reset, must be inside the horizon) |
| P4 | v2c's `suff` = v2b's on all 38 families; release delays unchanged | **almost**: 2 of 26 796 checks differ (CR2, CR2r: conservative); delays unchanged |
| P5 | LV: extra insufficiency only after idle/bursty patterns following a reset, ≤ ≈ 2 min each | **confirmed** (1–2 min; 0 after steady or without reset) |
| P6 | BD: v2b and v2c insufficient from not-Ready to the end, equal | **confirmed** |
| P7 | HR and NS defeat both | **confirmed** |
| secondary | Lemma 1′ engine check 0 violations; cross-check 0 disagreements | **confirmed** |

## 7. Deviations and post-hoc material

- D1 **[post hoc]** H-depart⁺ (no restart of a departing object inside the window) was identified while writing the
  proof after the runs had started; it is a premise of Theorem 1′ and was implicit in v2b's Theorem 1. The one-line
  hardening (`or (resets(bucket[2m]) > 0)` in the departed-object clause) was not run.
- D2 **[post hoc]** The second horizon flaw (reset 130–135 s old, pre-reset sample outside the horizon) was found in
  the outputs; it does not affect v2c, whose argument does not use the horizon.
- D3 **[post hoc]** `summarize_v2c.py` was written during the runs; the LV "clamp" diagnostic is not computed (LV worlds
  have no model diagnostics), so their 32 extra Unknowns are reported without the clamp split. BD timings in §4.5
  were computed from the traces because the G-guard outcome function measures REF recovery only after 14 min.
- PREREG_V2C.md cites `extrapolatedRate` as l. 452–627; the function ends at l. 633 (no content change).
- No run failed or was repeated; no world was excluded.

## 8. Limitations

- Synthetic worlds (two or four pods, 13 classic buckets, float counters, a 5 s regular schedule); the sweep covers
  the reviewer's dimensions on a grid and a random sample, not every world. The proof, not the sweep, carries the
  certainty claim; the sweep is a regression test of it.
- The duty-cycle numbers of §4.1 come from adversarial worlds; the deployment duty cycle of X is not measured (no
  live run with exporter restarts and idle/bursty counters). The family suite suggests X costs nothing for steady
  counters; sparse or newly used buckets will cost up to one window of Unknown after they start.
- v2c inherits v2b's liveness cost in endpoint removal with continued reporting (Boutique D) and after any missed
  scrape (2 min).
- Not analysed: start-timestamp ingestion, native histograms, `anchored`/`smoothed` rates, HA pairs, rule-group
  skips, the departed-object hardening.

## 9. Consequences for the paper

See `PAPER_PATCH.md`: withdraw the universal v2b certainty claim; state v2c with its premises; keep 0/34 as the result
for that suite; disclose N1 as a post-hoc finding from review, with the sweep's v2b failure counts and v2c's 0.
