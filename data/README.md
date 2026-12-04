# Data

Processed results behind every table, figure and number of the paper (CC BY 4.0, `../DATA_LICENSE`; numbering map in `../RESULTS_INDEX.md`). Each
file was written by the script named in the third column from raw records that are not in this repository (sizes in the last column; they are in the file `sac2027_raw_deposit_v1.zip` of the same Zenodo deposit, https://doi.org/10.5281/zenodo.24842391). `analysis/reproduce_paper.py` reads these files.

| Folder | Study | Produced by (from) | Raw records not included |
|---|---|---|---|
| `staged_loss/analysis/trials.json` | live guard study, one record per trial (100): conditions, timeline, manipulation checks, and per rule `fired`, `at_risk`, `FR` (false resolution), releases with their classification, `release_delay_s`, `stuck`, `carry_over` | `testbed/staged_loss/analysis/analyze_v2c.py` (per-trial Prometheus exports, prober logs, driver events) | 168.5 MB (with the long-loss study) |
| `staged_loss/analysis/summary.json`, `rules_by_trial.csv`, `by_instance.json` | the same study: safety and frontier tables, McNemar families, per-rule table | `analyze_v2c.py`, `by_instance.py` | |
| `staged_loss/results_v2c_live.json` | per-condition tables (Figure 7 rows) | `analysis/make_results.py` from the two files above (re-runs offline) | |
| `staged_loss/kff_extrapolated.json` | replayed `keep_firing_for` holds of 0-30 min, with the extrapolation of releases beyond the recorded window | `analysis/kff_extrapolate.py` | |
| `staged_loss/alerta_replay.json` | replay of every trial's notifications into Alerta 9.1.0 (incident lifecycle per rule) | `replay/alerta/replay_alerta.py` | |
| `staged_loss/longloss/` | long-loss study (75-min losses, 5 trials): per-trial records and summary | `analysis/longloss_analysis.py` | (in the 170 MB) |
| `within_pod/` | live within-pod study (30 trials): per-trial records, summary, headline numbers | `testbed/within_pod/analyze.py` | 38.6 MB |
| `sample_limit/` | fault-caused sample-limit loss: calibration and the 12 trial units (per-trial views of both rule sets) | `testbed/sample_limit/driver/analyze_cc.py` (imports the locked `testbed/main/analyze_main.py`) | 19.7 MB |
| `otel_push/` | push pipeline: per-trial analyses, slot choice and pooled counts (`results.json`), validity checks | `testbed/otel_push/scripts/make_report.py`, `verify_main.py`, `summarize_c6.py` | 6.4 MB |
| `guard_cost/` | cost study: per run and Prometheus instance (A0 = public shapes only, A = A0 + inventory, B = A + simple latch, C = A + v2c, D = A + matched baselines) CPU, RSS, series, evaluation time, budgets, Unknown shares | `testbed/guard_cost/analysis/analyze.py`, `make_tables.py`, `extra.py` | 13.2 MB |
| `protections_drill/` | local drill behind Figure 2: the eight lanes' event logs, polls and Prometheus dumps (`logs/`, the raw records of this drill), and the analysis | `replay/protections_drill/analyze.py` (re-runs offline from `logs/`), `posthoc.py` | included |
| `restart_drills/drill2*/` | restart drills: per-incident (`drill2_restart/per_incident.csv`) and per-row results, counts, headline numbers | each drill's `analysis/` scripts | 32.5 MB in total |
| `semantics/promtool/` | promtool replay of 14 rules x 9 loss variants: firing state per minute | `replay/semantics_promtool/rq1_offline.py`, `rq1_l3ab.py` (re-run with promtool) | included (the test files) |
| `semantics/local/summary.json` | local Prometheus/Grafana semantics study | `replay/semantics_local/analyze.py` | 50.7 MB (with the per-poll API logs) |
| `checker_corpus/verdicts_v162.jsonl` | checker v1.6.2 verdict for each of the 8,311 corpus rules under the declared and the legacy contract (level, assurance, conditions, known false positive) and the witness campaign that confirmed it, if any; no rule text | the authors' corpus run (B2) of the checker; `checker/scan_corpus.py` re-checks it | |
| `checker_corpus/b2_v162_summary.json` | corpus-level shares with Wilson and repository-clustered bootstrap intervals | same run | |
| `accuracy_reference/phase1/`, `topup/` | per-unit reference labels (`ref_declared*.jsonl`: worlds searched, witness, reason) and per-unit tables (`PER_UNIT*.csv`), stored scores | `accuracy_reference/mechanical_v2/run_ref.py`, `score.py`, `score_v162.py`; `mechanical_v3/run_ref.py`, `score_topup.py` | witness files (re-built by `run_ref.py`) |
| `applicability/c4_results/` | configuration sample: class shares and intervals (`C4_RESULTS.json`), evidence table | `applicability/c4/analyse.py` | |

Rule expressions that appear in these files (`expr` columns) are third-party text under the licence of their source
(`../THIRD_PARTY_NOTICES.md`); rules whose licence does not permit redistribution appear as `[text withheld: licence]`.
Node names (`node-NN`) and IP addresses in the records are pseudonyms; times are UTC.
