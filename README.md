# Survivorship Bias in Cloud Alerting: When Missing Telemetry Makes Failing Services Look Healthy

> Numbering: release v1.0.0 (Zenodo 10.5281/zenodo.24842391) uses the 10-page camera-ready numbering of 5 Dec 2026; for the published 9-page paper see [NUMBERING_9PAGE.md](NUMBERING_9PAGE.md). No number, file or result differs.

Code and data for the paper by Shobhit Gupta and Suchi Kumari (Shiv Nadar Institution of Eminence).
**Status: accepted at ACM SAC 2027 (Dependable, Adaptive, and Secure Distributed Systems track); this is the camera-ready version.**
**Archived release:** v1.0.0, https://doi.org/10.5281/zenodo.24842391 (Zenodo; the same deposit holds the raw per-trial records).

**Start here: [`RESULTS_INDEX.md`](RESULTS_INDEX.md)** maps every figure, table and headline number of the paper to its protocol,
configuration, input data, command and output. Earlier studies that the paper does not report are listed in
[`superseded/README.md`](superseded/README.md).

Alert rules often pool a metric over all replicas of a service, such as the 99th-percentile latency. If slow replicas
stop sending telemetry but keep serving users, the pooled value reflects only the healthy ones, and the alert resolves
while users still get slow responses (*unsupported recovery*). The paper shows this in protocol-locked live experiments
on Kubernetes (RQ1), gives a static checker that finds exposed rules among 8,311 public rules (RQ2), and a runtime guard,
v2c, that holds a firing alert until an independent pod inventory confirms complete evidence, with its costs (RQ3).

This repository holds the checker, the guard rules, the rule-corpus pipeline, the accuracy reference, the live-study
harness, the replay and drill tooling, the per-trial and per-unit results, and scripts that recompute the numbers of
every table and figure from them (numbering map in RESULTS_INDEX.md).

## Repository layout

```
README.md, LICENSE (MIT, code), DATA_LICENSE (CC BY 4.0, the authors' data), CITATION.cff, THIRD_PARTY_NOTICES.md,
requirements.txt, RESULTS_INDEX.md (every figure, table and number of the paper mapped to its inputs and command)

checker/            static checker v1.6.2 (silencecheck), its test suite, the engine oracle (fuzz/), scan_corpus.py
guard/              guard v2c, v2c with hold, the simple latch, the public-shape rules and the matched baselines as
                    Prometheus rules; generators and promtool tests
corpus/             public alert-rule corpus (8,311 alerting rules): collection scripts, pinned sources, rule records
                    (text only where the licence permits; refetch_corpus.py restores the rest from pinned commits)
accuracy_reference/ protocol-locked mechanical reference behind the checker's precision and recall (Figure 5)
applicability/      configuration sample of witnessed rules (Figure 6) and five promtool reconstructions
testbed/            live-study harness: staged loss (scrape block, discovery removal), fault-caused sample-limit loss,
                    OpenTelemetry push pipeline, within-pod loss, cost of the guard; protocols, manifests, drivers,
                    injectors, prober, analysis scripts
replay/             promtool replay and local Prometheus/Grafana semantics studies, the local drill behind Figure 2,
                    the incident demo of Section 1 (consumer_demo/), the monitor-restart drills, the Alerta replay
data/               per-trial and per-unit results (data/README.md lists each file and the script that wrote it)
analysis/           reproduce_paper.py: recomputes the paper's numbers from data/; check_results_index.py
theory/             model, hand proofs, core fragment and the Z3 checks (theory/smt/run_all.py)
guard/design/       guard v2c design note: counter-offset condition, offset-invariance lemma, premises
guard/contract/     pre-registered model families behind Section 5.3 (simple latch 11 of 34 failed; stronger guards none)
superseded/         list of earlier studies replaced by the ones the paper reports
experiments_cr/     camera-ready studies: E1 guard cost and lean deployment, E2 live monitor restarts,
                    E3 out-of-model checker check (each with protocol, amendments, harness, results, audit)
```

The main folders have a README with details. Every file was scanned for credentials, account and resource
identifiers, and personal data before release.

## Requirements

* Python 3.12 (3.12.10 used) and the packages of `requirements.txt` (`promql-parser`, `PyYAML`, `numpy`, `pytest`;
  `requests`, `psutil` for the harnesses).
* Optional, for the promtool-based tests and replays: promtool 3.15.0
  (https://github.com/prometheus/prometheus/releases/tag/v3.15.0). For the engine-oracle tests and the accuracy
  reference: Go 1.27.2. For the drills: Prometheus 3.13.2, Alertmanager 0.33.1, Grafana 13.2.3. For the live studies:
  a Kubernetes cluster with Istio (see `testbed/README.md`).

```
python -m venv .venv
source .venv/bin/activate            # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

## Quick check (about two minutes, offline)

```
python corpus/unpack_corpus.py                       # unpack the corpus and check it against its manifests
python analysis/reproduce_paper.py --regen           # 251 numbers of the paper, recomputed; all must match
cd checker/v162 && python -m pytest -q -p no:cacheprovider tests      # checker tests (promtool/oracle tests skip)
```

`reproduce_paper.py` prints one line per number (recomputed value and paper value) and writes
`outputs/paper_numbers.md`; it exits with status 1 if any number differs. With `--regen` it also re-runs the original
analysis scripts that work offline on the included data (`make_results.py` of the live guard study, the analysis of the
Figure 2 drill, the guard rule generators) and checks that their outputs are byte-identical to the stored files.

## Reproducing the paper's numbers

`RESULTS_INDEX.md` is the complete map. The table below uses the camera-ready numbering; the row labels that
`reproduce_paper.py` prints use the submitted version's numbering, and the map at the end of `RESULTS_INDEX.md`
translates them. All numbers below are recomputed by `python analysis/reproduce_paper.py` from the files named; it
prints each recomputed value next to the paper's value.

| Paper item | Recomputed from (data/) | Original analysis script (raw records -> data/) |
|---|---|---|
| Table 2, RQ1; Figure 3; Sec. 3.2 (28/28 staged loss, McNemar, bounds, controls) | `staged_loss/analysis/trials.json`, `summary.json` | `testbed/staged_loss/analysis/analyze_v2c.py`, `make_results.py` |
| Figure 3, Sec. 3.3 (sample limit, 6/6) | `sample_limit/trials_analysis.json` | `testbed/sample_limit/driver/analyze_cc.py` |
| Figure 3, Sec. 3.4 (push pipeline, 8/8) | `otel_push/results.json` | `testbed/otel_push/scripts/make_report.py` |
| Table 2, RQ2; Figure 6 (8,311 rules, 27.0 % flagged, 21.7 % witnessed) | `checker_corpus/verdicts_v162.jsonl` | checker corpus run; `checker/scan_corpus.py` re-checks every verdict |
| Table 2, RQ2; Figure 5; Sec. 4.2 (precision 0.915, recall 0.977, intervals, 0.956, 0.929, 0.891, baselines) | `accuracy_reference/phase1/PER_UNIT.csv`, `topup/PER_UNIT_TOPUP.csv`, `topup/score_topup.json` | `accuracy_reference/mechanical_v2/`, `mechanical_v3/` (`run_ref.py`, `score*.py`) |
| Figure 6, Sec. 4.4 (9.5 / 66.3 / 24.3 %, about 2 % = 168 rules, 0.7 %) | `applicability/c4/sample.csv`, `evidence.jsonl`; `applicability/c4_results/C4_RESULTS.json` | `applicability/c4/analyse.py` |
| Figure 2, Sec. 2.2 (protections x loss shapes) | `protections_drill/HEADLINE.json` (re-derived from `protections_drill/logs/`), `semantics/promtool/` | `replay/protections_drill/analyze.py`, `replay/semantics_promtool/rq1_offline.py` |
| Table 2, RQ3; Figure 7; Sec. 5.2 (0/81, 0/55, 5.3 %, 130 s, 190 s, stuck 2/81 and 8/81, every matrix cell, Alerta replay, 723 s) | `staged_loss/analysis/trials.json`, `kff_extrapolated.json`, `alerta_replay.json` | `analyze_v2c.py`, `kff_extrapolate.py`, `replay/alerta/replay_alerta.py` |
| Figure 7 (75-min row), Sec. 5.2 | `staged_loss/longloss/trials.json` | `testbed/staged_loss/analysis/longloss_analysis.py` |
| Table 2, Figure 7 (within-pod row), Sec. 5.3 (30/30 vs 0/30, McNemar, bounds) | `within_pod/trials.json` | `testbed/within_pod/analyze.py` |
| Sec. 5.2 (stuck after a sidecar restart, slow release after a withdrawal) | `staged_loss/analysis/trials.json` | `analyze_v2c.py` |
| Table 5 row 5, Sec. 5.5 (local monitor-restart drills) | `restart_drills/drill2_restart/per_incident.csv`, `drill2b_alertmanager/summary.json`, `drill2c_mitigation/summary.json`, `drill2d_ha_restart/` | `replay/restart_drills/*/analysis/` |
| Sec. 5.4 (first cost study: insufficient evidence, CPU and memory) | `guard_cost/budgets.csv`, `runs.csv`, `unknown.csv` | `testbed/guard_cost/analysis/analyze.py`, `make_tables.py` |
| Table 5 rows 1-4 | the files above (checker accuracy, configuration sample, live guard and long-loss studies, caller-side p99 in every study) | |

Figure 1a and Figure 4 are diagrams (architecture, checker specification) and Figure 1b one recorded trial; they carry
no statistic beyond those above. The camera-ready studies behind Sections 4.3 (out-of-model check), 5.4 (lean v2c) and
5.5 (live restarts) are in `experiments_cr/`, each with its own analysis script and independent check (rows in
`RESULTS_INDEX.md`). The figures themselves are not redrawn here; the paper's figure scripts are with the paper
sources.

### What cannot be re-run offline

The live studies (Sections 3 and 5) ran on a Kubernetes cluster and the drills on local Prometheus and Alertmanager
binaries; they take hours per study. Their harnesses, protocols and analysis scripts are included (`testbed/`,
`replay/`), and `testbed/README.md` explains how to run them on any Kubernetes cluster with Istio. The raw per-trial records (about 330 MB unpacked) are not in this repository but in the file `sac2027_raw_deposit_v1.zip` of the same Zenodo deposit (https://doi.org/10.5281/zenodo.24842391); the processed per-trial results are in `data/`, and `data/README.md` says which script produced each file from which records. As in the paper, a study is called *protocol-locked* when the
SHA-256 hashes of its protocol and analysis plan were recorded locally before execution, without an external registry;
the hash records (`PROTOCOL.sha256`, `LOCK.md`) are included with redacted copies of the protocols. Two analyses re-run offline from included data:
`make_results.py` (live guard study) and the analysis of the Figure 2 drill, whose raw lane logs are small enough to
include. The accuracy reference (`accuracy_reference/`) re-runs offline on any unit whose rule text is available, with
promtool and the engine oracle; the checker re-runs offline on the whole corpus after `corpus/refetch_corpus.py` has
restored the withheld rule text (network access needed).

### Changes made for publication

Files copied from the study folders were changed only as follows. Node names of the authors' test cluster became
`node-NN`, and the renderers read node placement from environment variables (`PS_NODES_*`, `PS_NODE_*`,
`PS_AVOID_NODES`; unset means no pinning). Local tool and repository paths became environment variables (`PROMTOOL`,
`SILENCECHECK_PROMTOOL`, `PS_TOOLS`, `GRAFANA_HOME`, `DRILL_PROMETHEUS`, `DRILL_ALERTMANAGER`) or repository-relative
paths, and folder references were adapted to this layout. Three checker tests that compare with earlier releases not
included here are skipped when those releases are absent. Comments that described the work process were removed or
reworded, and the protocol copies were redacted in the same way. Constant address labels of the synthetic exporters,
the dry-run stubs and the test fixtures became documentation addresses reserved by RFC 5737. None of these changes
alters a rule, a threshold, a decision or an analysis step.

The hash records are included unchanged, so each changed file no longer matches its recorded hash, while every
unchanged file does (compare after normalising line endings, which git may convert on checkout). Per hash record
(match / differ / not included): `testbed/staged_loss` 11 / 3 / 12, `testbed/sample_limit` 14 / 7 / 12,
`testbed/otel_push` 16 / 8 / 4, `testbed/within_pod` 4 / 6 / 9, `testbed/guard_cost` 2 / 7 / 2,
`replay/protections_drill` 7 / 4 / 0, `replay/restart_drills` 6 / 3 / 1, 5 / 3 / 3, 5 / 2 / 1 and 3 / 4 / 0 (drills 2,
2b, 2c, 2d), `accuracy_reference/mechanical_v2` 9 / 4 / 34, `accuracy_reference/mechanical_v3` 10 / 3 / 39,
`applicability` 5 / 2 / 2, `experiments_cr/E3_checker` 21 / 0 / 0, `experiments_cr/E1_cost` 12 / 4 / 0 (two files
listed in its `REDACTION_NOTE.md`; the analysis script and the amendment file changed after the lock, as recorded in
its amendment S3) and `experiments_cr/E2_restart` 8 / 2 / 0 (as recorded in its amendment A2). Node names of the
test cluster in the E2 driver logs became `node-0` to `node-3` (`experiments_cr/E2_restart/REDACTION_NOTE.md`). After the address change, the five promtool reconstructions and their mutation check give the same
results, the checker's twelve regression families give the same verdicts and engine hazards, and the quick check above
still reports 251 of 251 numbers.

## Use the method on your own rules

* **Checker:** `checker/README.md` (Python API `silencecheck.api.classify` and the command `run_checker.py`). A flag is a
  candidate exposure from the rule text; review each flag against your deployment's configuration (Section 4.4).
* **Guard:** `guard/README.md` (adapt the selectors of `guard/rules/v2c.sock-shop.rules.yml`, keep the rules in one
  group, route the Unknown alert to a person). Guard v2c is safe only within its premises (an exact inventory, slots
  seen before the loss, stable scraping) and costs release delay, CPU and memory (Sections 5.2 and 5.4).
* **Decision guide:** Table 5 of the paper.

## Data

`data/` holds the authors' processed results (CC BY 4.0). The rule corpus contains third-party rule text only where the
source licence permits redistribution; the remaining records carry provenance and are restored from pinned commits by
`corpus/refetch_corpus.py` (`corpus/README.md`, `THIRD_PARTY_NOTICES.md`). Node names and IP addresses in the records are
pseudonyms of the authors' cluster; times are UTC.

## Licences

* Code (Python, shell and PowerShell scripts, Go sources, Prometheus rule files, Kubernetes manifests): MIT, `LICENSE`.
* The authors' data (`data/` and the sampling frames, samples and provenance records listed in `DATA_LICENSE`):
  CC BY 4.0, `DATA_LICENSE`.
* Third-party rule text keeps the licence of its source: `THIRD_PARTY_NOTICES.md`, `corpus/LICENCES.md`.

## Citation

See `CITATION.cff`. Please cite the paper as:

> Shobhit Gupta and Suchi Kumari. 2027. Survivorship Bias in Cloud Alerting: When Missing Telemetry Makes Failing
> Services Look Healthy. In Proceedings of the 42nd ACM/SIGAPP Symposium on Applied Computing (SAC '27), Gwangju,
> South Korea. ACM. https://doi.org/10.1145/3863959.3873476
