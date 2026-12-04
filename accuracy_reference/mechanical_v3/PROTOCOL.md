# PROTOCOL — C1 top-up: zero-count strata S3/S4 (and S5) of the contract-aligned reference (Paper S)

Folder `corpus/evalset/mechanical_v3/` (the only folder written). Written 15 Oct 2026 (IST) **before the top-up was
drawn and before any top-up rule was searched**. "Protocol-locked before execution (hash recorded locally)", not
pre-registered in an external registry. SHA-256 of this file, of the code and of every read-only input, with the UTC
lock time, are in `PROTOCOL.sha256`. Later changes are amendments in `AMENDMENTS.md` (dated, with the reason);
results are never re-run to change an outcome. The locked study `corpus/evalset/mechanical_v2/` is read only.

## 0. Problem and what happened before the lock (disclosed)

**Caveat being closed.** In the locked C1 study (mechanical_v2, PROTOCOL §3.1) the strata **S3 conditional** (not L3,
assurance `conditional`; 145 frame units, 25 sampled) and **S4 not flagged** (not L3, assurance
`safe-under-declared-schema`; 2,778 units, 145 sampled) contained **zero** witnessed hazards. Zero-count strata add no
variance to the design-based (Korn–Graubard) recall interval, so the published interval [0.935, 0.995] does not
reflect uncertainty about hazards in these large strata. mechanical_v2 RESULTS §6 (supplementary): with S3/S4 at their
one-sided 97.5 % Clopper–Pearson limits, recall would be 0.917 (S4) / 0.902 (S3 + S4).

Done before this lock (development; no top-up unit drawn or searched):
- Read mechanical_v2 RESULTS, PROTOCOL, AMENDMENTS, LEDGER_PROPOSED, sample/, frame/, mech2.py, run_ref.py, kat2.py,
  score.py, score_v162.py, verify_ref.py, spot_replay.py; checker/v162 RELEASE_DECISION.md (v1.6.2 is the recommended
  release; manifest unchanged), V162_REPORT.md; checker/v161 V161_REPORT §5/§10.
- **Byte-identical copies** of mechanical_v2's locked `mech2.py`, `run_ref.py`, `stats2.py`, `score.py` (SHA-256 equal
  to mechanical_v2/PROTOCOL.sha256). All **47/47** hashes of mechanical_v2/PROTOCOL.sha256 (its protocol, code, frame,
  KATs, read-only inputs incl. `prop.py`, `support.py`, `oracle.exe`, `mechsearch.py`, promtool) re-verified unchanged.
- **Replication check** (`_dev/`, `logs/dev_replicate.log`): the copies re-ran 7 mechanical_v2 sample rules (2 S1 H,
  2 S4 N, 1 S3 N, 1 S5 OOM, 1 S5 H; the fastest of each kind): **7/7 rows identical** to mechanical_v2's
  `ref_declared.jsonl` except wall time, and the 3 witness files byte-identical (`_dev/replicate_check.json`).
- **Scoring harness** `score_topup.py --phase1-only` (no top-up rows) reproduces mechanical_v2's locked primary cell
  (v1.6.1-exp × declared) and its v1.6.2-exp × declared cell **exactly** (point, KG, both bootstraps, rule/corpus
  weighting, SA1b–SA5, SA8; `results/score_phase1_harness.json`). The full code path (frozen v1.6.2 run, bounds, CSVs)
  was exercised once on 5 units **outside** the top-up (S4 ranks 401–403, S2 ranks 61–62) with **synthetic labels**
  copied from mechanical_v2 rows (nothing searched; `_dev/fake_*`, `_dev/fake_out/`; not results); the 5 frozen-package
  verdicts equalled the stored B2 outputs.
- v1.6.2 declared verdicts (stored B2, `checker/v162/release/results/b2_v162_rules.jsonl`) equal v1.6.1's in level and
  assurance on **all 5,221 frame rules** (strata unchanged: S1/S2 all warned, S3/S4/S5 none warned).
- `plan_topup.py` (`plan/PLAN_TOPUP.json`) sized the top-up from the **already published phase-1 labels** and planning
  assumptions (§3.3). The top-up design is therefore conditional on phase-1 results; this is disclosed (§3.4).

## 1. Questions

- **Q1 (primary).** On the combined sample (mechanical_v2 phase 1, 350 units, + this top-up), what are the design-
  weighted unit-level recall of **silencecheck v1.6.2 under the declared contract** (`exp`) against the declared-
  contract reference and its Korn–Graubard 95 % interval (the locked estimators)?
- **Q2.** What are the witnessed-hazard rates of the top-up strata (S3, S4, S5), with exact intervals?
- **Q3.** What lower bound on recall holds when the hazard rates of the zero-count strata are set to their upper
  confidence limits (§5), and does it reach the pre-stated targets (§7)?
- Precision is not a question: the top-up adds no unit of S1/S2 and v1.6.2 warns on no S3/S4/S5 frame unit, so the
  design-weighted precision is unchanged by construction (it is recomputed as a check).

## 2. Frame (unchanged)

mechanical_v2 §2: 5,221 rules, 4,256 sampling units (stratum × F1 family), disjoint by rule, repository unit and F1
family from the original 200; files read from `../mechanical_v2/frame/`. Strata as mechanical_v2 §3.1 (defined by the
stored v1.6.1-declared outputs; identical for v1.6.2-declared, §0).

## 3. Top-up design

### 3.1 Sizes

| Stratum | N_h units | phase 1 n_h | top-up | final n_h | ranks drawn |
|---|---:|---:|---:|---:|---|
| S1 flagged-witnessed | 937 | 100 | 0 | 100 | — |
| S2 flagged-unconfirmed | 226 | 60 | 0 | 60 | — |
| **S3 conditional** | 145 | 25 | **120** | **145 (census)** | 26–145 |
| **S4 not flagged** | 2,778 | 145 | **255** | **400** | 146–400 |
| **S5 unsupported** | 170 | 20 | **150** | **170 (census)** | 21–170 |
| total | 4,256 | 350 | **525** | **875** | |

### 3.2 Selection

Same permutations as mechanical_v2 §3.4: within each stratum the units sorted by `unit_id` are shuffled with
`random.Random("c1-sample-20261014:<stratum>")`; the top-up takes the next ranks after phase 1 (table). Member rule
`random.Random("c1-member-20261014:<unit_id>").choice(sorted(members))`. The first n_h(phase 1) of a uniformly random
permutation followed by the next ranks is a simple random sample of the final size, so the combined sample is a
stratified SRS with n_h as in the table. `draw_topup.py` (refuses to run before `PROTOCOL.sha256` exists and never
redraws) re-derives phase 1 and requires it to equal `../mechanical_v2/sample/SAMPLE.jsonl` unit by unit, checks
disjointness (units and rules), and writes `sample/TOPUP.jsonl`, `sample/TOPUP_UNITS.csv`, `sample/DRAW_CHECK.json`.

### 3.3 Justification of the size (`plan_topup.py`, `plan/PLAN_TOPUP.json`)

Planning values: S3/S4 top-up units contain no hazard (the scenario the caveat is about); S5 top-up units have the
phase-1 S5 label mix (H 3/20, N 4/20, OOM 13/20); S1/S2 at their phase-1 values (H 98/100, 37/60).
Design-weighted totals: warned hazard units T̂ = 937·0.98 + 226·37/60 = 1,057.6; S5 unwarned hazards 25.5.

- **S4** dominates: with zero hazards in n units the one-sided 95 % Clopper–Pearson upper limit is 1 − 0.05^(1/n):
  n = 145 → 0.0204 (56.8 frame units), 300 → 0.0099 (27.6), **400 → 0.0075 (20.7)**, 500 → 0.0060 (16.6).
- **S3** is small (145 units): a census costs 120 rules and leaves ≤ 3.0 units at the CP limit (0 under the exact
  finite-population bound).
- **S5** is not a zero-count stratum (3 H of 20, all false negatives = abstentions), but its point estimate drives every
  recall figure and its uncertainty dominates the simultaneous bound (§5): census (150 rules, ≈ 65 % out-of-model and
  instant).
- Planned values (zero hazards in S3/S4) of the §5 quantities:

| design (n3, n4, n5) | new rules | R_Z95 | R_Z975 | R_Z95-FPC | R_SIM | est. CPU s |
|---|---:|---:|---:|---:|---:|---:|
| phase 1 (25, 145, 20) | 0 | 0.9147 | 0.9018 | 0.9180 | 0.8407 | 0 |
| (25, 400, 20) | 255 | 0.9441 | 0.9372 | 0.9476 | 0.8831 | 8,600 |
| (145, 300, 170) | 425 | 0.9497 | 0.9437 | 0.9536 | 0.9189 | 17,500 |
| (145, 345, 170) | 470 | 0.9527 | 0.9474 | 0.9570 | 0.9238 | 19,000 |
| **(145, 400, 170) chosen** | **525** | **0.9556** | **0.9509** | **0.9596** | **0.9282** | **20,900** |
| (145, 500, 170) | 625 | 0.9591 | 0.9552 | 0.9631 | 0.9339 | 24,200 |

  The chosen design meets T1 (§7, R_Z95 ≥ 0.95) with margin: still met if the S5 hazard share turns out ≤ ≈ 0.19
  (planned 0.15; R_Z95 = 0.949 at 0.20) — but **not** if a single S4 hazard is found (R_Z95 0.945, R_SIM 0.916), which
  is the intended sensitivity of the design. Planned KG recall on the combined sample: 0.977 [0.940, 0.994] (the KG
  effective size is truncated at the number of sampled hazard units, so the KG lower limit barely moves; the
  zero-count-aware bounds of §5 carry the S3/S4 uncertainty). CPU estimate from mechanical_v2's per-rule declared
  run times (S3 N 62.7 s, S4 N 33.8 s, S5 N 155.9 s, H ≈ 1 s, OOM 0 s): ≈ 20,900 s, ≈ 3 h with two processes.
  The user's example target (≥ 0.93) is exceeded by the plan; 0.95 is chosen as T1 because it is reachable within the
  laptop budget and leaves an S5 margin.

### 3.4 Conditional (adaptive) design: why the bounds keep their coverage

The top-up was decided after phase 1 showed zero hazards in S3/S4. The S3/S4 bounds (§5) are computed from the full
combined SRS of each stratum. The event "top-up taken and the bound fails" is contained in "the CP bound computed from
an SRS of the final size fails", whose probability is ≤ 5 % (one-sided 95 %), so the conditioning cannot push the
miss probability above nominal. The combined point estimates are slightly favourable when the true rate is > 0
(phase 1 zero counts are kept); this is disclosed, and §5 bounds rather than point estimates carry the claim.
CP (binomial) bounds are used although units are drawn without replacement and a unit's label depends on a random
member rule: both make the count more concentrated than binomial (Hoeffding 1956, 1963), so CP is conservative;
the exact finite-population (hypergeometric) bound is a sensitivity (R_Z95-FPC).

## 4. System

**v1.6.2, declared contract (`exp`)**, the recommended release (`checker/v162/RELEASE_DECISION.md`; manifest
`FROZEN_v1.6.2.txt` SHA-256 `125ef7ca…c119de`). `score_topup.py` verifies all manifest hashes before loading, runs the
frozen package on the top-up rules exactly as mechanical_v2 `score_v162.py` (`API.classify_rule(rule,
RecordingIndex(corpus recording rules), None, contract="exp", with_assurance=True)`), and requires every verdict
(level, pairs, assurance) to equal the stored B2 output (`b2_v162_rules.jsonl`, `V162-DECL`); a mismatch stops the
scoring (reported, not repaired). Phase-1 v1.6.2 verdicts: stored B2 (verified 350/350 in mechanical_v2 A7).
Warn = `L3`; `unsupported` = abstain (= no warning in scope (a)). v1.6.1-declared (stored union outputs) is scored
alongside as an identity check (its verdicts are identical). The legacy-contract cells and the original-schema
reference are **not** extended (the top-up does not concern them).

## 5. Reference and bounds

### 5.1 Reference (exactly mechanical_v2 §5.1, §5.3–§5.5)

Declared-contract reference only: byte-identical `mech2.py` + `run_ref.py`; frozen hazard property `checker/fuzz/
prop.py` + `support.py`, Prometheus 3.15.0 engine (`oracle.exe`); seeds `gmech2-20261014:declared:<rule_id>:<j>`
(identical to mechanical_v2, so any rule gets the same worlds as it would have there); **4,000 worlds**; stop at the
first selector-hidden + C3-admissible tier-A witness; wall-clock cap 3,600 s per rule (a capped rule is marked
truncated). Every found world is exported as a promtool rule-unit test with the original rule text and replayed with
promtool 3.15.0 (`witnesses/declared/`, file names `v2d_<rule_id>.yml` as written by the unchanged `run_ref.py`).
Labels **H** HAZARD-WITNESSED (promtool SUCCESS), **N** NONE-WITHIN-BOUND (a failed bounded search, **never "safe"**),
**OOM** OUT-OF-MODEL (incl. WITNESS-REPLAY-FAILED, ERROR). Output `results/ref_declared_topup.jsonl`.
Command (two processes, one oracle worker each; resumable; run to completion, no time-based stop):
`python -B run_ref.py --sample sample/TOPUP.jsonl --contract declared --out results/ref_declared_topup_s{0,1}.jsonl
--workers 1 --shard {0,1}/2`, then concatenated in sample order to `results/ref_declared_topup.jsonl`.
Post-run: `verify_topup.py` (row/bound consistency as mechanical_v2 `verify_ref.py`; promtool re-replay of every
top-up witness + one negative control per witness, which must FAIL).

### 5.2 Zero-count-aware recall bounds (`bounds.py`)

Per stratum h: N_h, n_h (combined), tp_h / fn_h = sampled units that are warned / unwarned and H (OOM and N count as
non-H). T̂ = Σ_h N_h tp_h / n_h, M̂_h = N_h fn_h / n_h; frame unit-level recall = T / (T + M).
- **R_Z95 (primary bound quantity):** M_h for h ∈ {S3, S4} replaced by N_h · CP_upper,95%(fn_h, n_h) (one-sided);
  everything else at its design-weighted point estimate: R_Z95 = T̂ / (T̂ + M̂_S1 + M̂_S2 + M̂_S5 + Σ_{S3,S4} N_h u_h).
  It answers the caveat's question ("recall if the S3/S4 hazard rates were at their upper confidence limits").
- R_Z975: the same at 97.5 % (the mechanical_v2 supplementary method; comparability with 0.902/0.917).
- R_Z95-FPC: the same with the exact finite-population (hypergeometric) one-sided 95 % bound (sensitivity).
- **R_SIM (secondary, conservative):** a simultaneous one-sided lower confidence bound: each non-empty (stratum,
  population warn status) cell — k cells, computed from the stored verdicts of every frame unit (k = 5 here) — gets a
  one-sided CP bound at 1 − 0.05/k (Bonferroni): a lower bound on warned H units, an upper bound on unwarned H units;
  R_SIM = T_L / (T_L + M_U). By monotonicity of T/(T+M) it covers the frame recall with probability ≥ 95 % (within the
  reference's bound and model), including S1/S2/S5 uncertainty.
All bounds concern **hazards the reference can witness within its 4,000-world model** (mechanical_v2 found 4 rules
with engine evidence of hazards outside that bound); they are not bounds on deployment hazards.

## 6. Scoring (`score_topup.py`)

- Units: 350 phase-1 (labels from `../mechanical_v2/results/ref_declared.jsonl`) + 525 top-up; weights N_h / n_h with
  the final n_h (S3, S5: 1). Locked estimators (`score.py`, imported unchanged): v1.6.2-exp × declared and
  v1.6.1-exp × declared; scopes (a) all in-model (primary) and (b) system-supported; KG 95 % (primary interval; df =
  units − strata); stratified and repository-clustered bootstrap (B = 10,000, seeds 20261014/20261015); rule-level and
  corpus post-stratified weighting; SA1b, SA3, SA4, SA5, SA8; shares (unsupported, OOM, hazard share).
- Per-stratum hazard rates: combined, top-up only and phase 1: H/N/OOM counts, H share with CP 95 % and one-sided
  95 %/97.5 % upper limits, H share among in-model units with CP 95 %.
- §5.2 bounds on the combined sample (and phase 1 for comparison).
- Every top-up H unit (all are false negatives, v1.6.2 warns no S3/S4/S5 unit) listed in `results/FN_TOPUP.csv` with
  its witness facts; mechanisms are assigned by hand after the run (descriptive).
- Outputs: `results/score_topup.json`, `PER_UNIT_TOPUP.csv`, `FN_TOPUP.csv`, `v162_topup_verdicts.jsonl`,
  `FROZEN_VERIFY_TOPUP.json`, `VERIFY_TOPUP.json`.

## 7. Targets and decision rules (fixed now)

- **T1 (primary target):** R_Z95 ≥ **0.95** on the combined sample. Planned 0.956 if S3/S4 have zero hazards.
- **T2 (secondary target):** R_SIM ≥ **0.92**. Planned 0.928.
- **D1** The recall figure recommended for v1.6.2 (declared) becomes the combined KG estimate with its interval, quoted
  together with R_Z95 and R_SIM and the top-up stratum hazard rates. Phase-1 figures remain the locked C1 primary
  (history); precision stays 0.915 [0.860, 0.954] (unchanged by construction, recomputed).
- **D2** If any hazard is witnessed in S3 or S4: the statement "S3/S4 contain no witnessed hazard" is withdrawn;
  combined recall, R_Z95, R_SIM are reported as computed (lower), each new false negative is listed with its
  mechanism, and the scope limit it reveals is stated. Nothing is re-run or relabelled.
- **D3** If T1 or T2 is missed, the bound actually reached is reported as the result; no further top-up is drawn under
  this protocol.
- **D4** NONE-WITHIN-BOUND is never reported as safe; OOM is never counted as a hazard or as safe (excluded as in
  mechanical_v2); the bounds are stated as bounds on reference-witnessable hazards.

## 8. Deviations, resources, files

- Deviations: `AMENDMENTS.md`. Status: `STATUS.md`. Results: `RESULTS.md`; ledger proposals: a numbers ledger (not included).
- Resources: laptop only; at most 2 worker processes (two search processes with one oracle worker each); local
  promtool 3.15.0 and fuzz oracle; no web, no cluster, no company/internal data or tools.
- A second, separately locked study for the legacy contract without premise C1a (caveat 2) lives in `c2_noc1a/` with
  its own protocol; it does not change anything here.
- Environment: Python 3.12.10, promql-parser 0.10.0, PyYAML 6.0.3, numpy 2.5.3; promtool 3.15.0 (revision 5241a27f).
