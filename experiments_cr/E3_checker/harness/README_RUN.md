# E3 harness: how to run it in a Linux pod

One pod: `python:3.12-slim`, promtool 3.15.0 at `/tools/promtool`, the E3 files mounted at `/e3` (read-only is
fine), all outputs written under `/out`. Python standard library only; no Go, no corpus files, no network.
The laptop only uploads the inputs and pulls `/out`. Harness version `e3-harness-1.1` (AMENDMENTS.md A1-A3).

## 1. Inputs

Mounted flat at `/e3` (from `E3_checker/harness/` unless noted):

| file at `/e3` | bytes | role |
|---|---:|---|
| `run_e3.py` | 20,046 | driver: exclusions, M1/M2/M3 x K, 30-min cap per rule and mode (A3), witnesses, JSONL |
| `scengen.py` | 35,945 | scenario generator (Sections 4.1-4.2; levels per selector template, A1) |
| `oracle_e3.py` | 8,486 | promtool runner, output parser, Section 4.4 labels |
| `e3util.py` | 7,363 | durations, Go-quoted label sets, YAML writer |
| `prepare_bundle.py` | 10,770 | imported by `run_e3.py --selx` (re-parse check) and by `kat_e3.py` |
| `kat_e3.py` | 10,770 | the 8 KATs (Section 6) + oracle parser self-test |
| `bundle_e3.jsonl` | 335,262 | the 150 sampled rules: rule record, resolved recording rules, selx parse output |
| `selx-linux-amd64` (from `harness/selx/`) | 7,573,664 | static parser binary (re-parse check; KAT bundle) |
| **total** | **8,002,306** (≈ 7.6 MiB) | |

Optional, only if scoring is done in the pod (it can equally run on the laptop): `score_e3.py` (from
`analysis/`, 22,701 B) and `E3_SAMPLE.csv` (from `sample/`, 35,837 B).
SHA-256 values are in `HARNESS_NOTES.md`; the binding ones are those of `HARNESS_LOCK.md`.

Image: `FROM python:3.12-slim` with `/tools/promtool` copied from `quay.io/prometheus/prometheus:v3.15.0`
(`/bin/promtool` there). Record the image digest in `EXP_LOG.md`.

## 2. Commands (in the pod)

```sh
set -eu
# 0. checks: versions, hashes, writable output tree; selx gets an executable copy (mounts may drop +x)
/tools/promtool --version        # must show version 3.15.0 ... revision: 5241a27fe3c6983549fccc32f6e65917408c63cd
python3 --version                # 3.12.x
cd /e3 && sha256sum run_e3.py scengen.py oracle_e3.py e3util.py prepare_bundle.py kat_e3.py bundle_e3.jsonl \
          selx-linux-amd64                       # compare with HARNESS_LOCK.md
install -m 0755 /e3/selx-linux-amd64 /tmp/selx && /tmp/selx --version   # selx github.com/prometheus/prometheus v0.315.0
mkdir -p /out/results /out/runs /out/witnesses /tmp/e3tmp

# (a) KATs first: must print "all_pass": true (8/8 at K = 150). About 1.5 min.
python3 -B /e3/kat_e3.py --promtool /tools/promtool --selx /tmp/selx --K 150 \
        --out /out/results/KAT_RESULTS_pod.json --run-dir /out/runs/kat_pod 2>&1 | tee /out/runs/kat_pod.log

# (b) the counted run: 150 rules, 14 worker processes (resumable: the same command skips finished rule_ids)
python3 -B /e3/run_e3.py --bundle /e3/bundle_e3.jsonl --promtool /tools/promtool --selx /tmp/selx \
        --out /out/runs/e3_run.jsonl --witness-dir /out/witnesses --tmp-dir /tmp/e3tmp \
        --workers 14 --K 150 --batch 10 --max-mode-seconds 1800 2>&1 | tee -a /out/runs/e3_run.log

# (c) optional scoring in the pod (otherwise on the laptop from the pulled /out)
python3 -B /e3/score_e3.py --run /out/runs/e3_run.jsonl --sample /e3/E3_SAMPLE.csv --out-dir /out/results
```

`-B` keeps Python from writing `__pycache__` into `/e3`. Every write goes to `/out` or `/tmp`.
Notes: `--max-mode-seconds 1800` is the A3 cap (also the default). `--shard i --nshards n` splits the rules
deterministically (sorted rule_id, index mod n) if several pods are used (separate `--out` files; pass each to
`score_e3.py --run`). `--retry-errors` re-runs rules whose stored label is `ERR` (harness exception, not a
protocol label; fix first, as an amendment). `--selx` makes the driver re-parse every expression with the
Linux binary and refuse to start if any parse output differs from the bundle (built on Windows with the same
module version). Do not pass `--keep-tmp` (scratch is deleted per rule).

## 3. Expected runtime and sizing

- Laptop KATs (Windows promtool, one process): **0.035-0.055 s of promtool time per world** (0.037 s in the
  final run; one world = one test group of 2-80 series, ~43 checkpoints, 70-90 evaluation steps), batches of
  10 worlds per call, Python overhead ≈ 12-15 %; the whole KAT run takes ≈ 80 s.
- Per rule and mode: up to 150 control worlds plus a loss world per valid control; worst case for a
  short-window rule ≈ 900 worlds ≈ 40-60 s per rule. H rules stop early (seconds). M3 is NA for one-series
  replicas.
- Cost per world grows with the evaluation steps (T_end / 30 s; T_end ≈ 2W + `for` + 35 min) and with the samples
  inside each range window: W = 1 h ≈ 3-5x, W = 6 h ≈ 20-40x, W ≈ 1 d up to ≈ 100x the KAT cost. The A3 cap
  bounds every rule and mode at 30 min (a rule at ≤ 1.5 h; the cap may overshoot by at most one batch, whose
  size shrinks to fit the remaining time).
- Estimate for 150 rules: ≈ 2-3 CPU-hours for the short-window majority plus ≤ 1.5 CPU-hours per long-window
  rule; with 14 workers typically 1-3 h of wall time, bounded by the long-window tail.
- Suggested pod: 16 vCPU, 24 GiB memory (14 workers, each running one promtool process of up to a few hundred
  MB for long windows), `/out` ≥ 2 GiB.

## 4. Outputs (under `/out`)

- `runs/e3_run.jsonl`: one JSON object per rule: `rule_id, key, unit_id, stratum, label` (H/N/V/X; ERR =
  harness exception), `reason` (exclusion reason or hazard modes), `detail`, `timeline` (for, keep_firing_for,
  W, T_l, T_end, checkpoints), `max_mode_seconds`, `truncated` (any mode) and `truncated_modes`, and
  `modes.{M1,M2,M3}` with `label` (H/N/V/NA; E = every applicable scenario ended in a promtool error),
  `truncated` (A3 cap hit), `scenarios_tried`, `na`, `valid`, `control_invalid`, `control_errors`,
  `loss_errors`, `owned_resolution_scenarios` + `first_owned` (used by the A2 sensitivity), `pre_loss_mismatch`
  (must be 0), `crosscheck_fail` (JUnit vs stderr parse; must be 0), `replay_failed`, `hazard` (j, key, first
  missing checkpoint, `not_firing_at_T_end`, scenario shape, witness dir, re-run results), `worlds_run`,
  `promtool_calls`, `promtool_seconds`, `seconds`; plus versions, host, `finished_utc`.
- `runs/e3_run.log`, `runs/kat_pod.log`: console logs.
- `witnesses/<rule_id>/<mode>_j<j>/`: `rules.yml`, `test.yml` (control + loss worlds as searched,
  `exp_alerts: []` at every checkpoint), `replay.yml` (asserts the observed alert sets at the first missing
  checkpoint and at T_end in both worlds; `promtool test rules replay.yml` → SUCCESS reproduces the hazard and
  its own control), `replay_output.txt`, `scenario.json` (scenario sidecar + observed sets).
- `runs/kat_pod/` (per-KAT outputs and KAT witnesses), `results/KAT_RESULTS_pod.json`.
- After scoring: `results/SCORE_E3.json` (primary, per stratum, Q2, per mode, disagreements, truncated
  rule-modes, A2 sensitivity), `SCORE_E3.md`, `PER_UNIT_E3.csv`, `DISAGREEMENTS_E3.csv` (mechanism category
  to be filled after the run).

## 5. Rebuilding the bundle or selx (laptop only)

```
python -B harness\prepare_bundle.py --sample sample\E3_SAMPLE.csv --selx harness\selx\selx.exe --out harness\bundle_e3.jsonl
pwsh -File harness\build_selx.ps1      # Go caches under %TEMP%\sacx_go, never in the paper folder
```
