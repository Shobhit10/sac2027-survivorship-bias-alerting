# Static checker (silencecheck 0.1.6.2, "checker v1.6.2")

The checker reads a Prometheus alerting rule, expands the recording rules it uses, and decides whether deleting the
series of some targets (a hidden partial telemetry loss) can make a firing alert key resolve, empty or fall back
while the fault persists. It flags such a rule (`level = L3`) and names the hazard and its manifestation (for example
`H3 / M-persist`: the pooled value persists and can only move in the resolving direction). Rules outside the supported
PromQL fragment are reported as `unsupported`, never as safe. Section 4 of the paper describes the analysis; the API is
documented in `v162/API.md`.

## Layout

```
v162/silencecheck/      the checker package (pure Python; needs promql-parser and PyYAML)
v162/run_checker.py     command-line run over a rule file in the corpus JSONL format
v162/API.md             public functions: classify, classify_rule, manifestation, witness search
v162/tests/             test suite (1,198 tests; regression, specification, witness and engine-replay tests)
v162/regression/, scenarios/, selfjoin/, witness_mj/, holdout3/, repro/   inputs of the test suite
fuzz/                   engine oracle (Go program on the Prometheus 3.15.0 engine library) and the world generators;
                        used by the test suite and by accuracy_reference/
scan_corpus.py          runs the checker over the 8,311-rule corpus and compares every verdict with the stored one
```

## Use

```
cd checker/v162
python -c "import sys; sys.path.insert(0, '.'); from silencecheck.api import classify; \
print(classify('histogram_quantile(0.99, sum by (le) (rate(lat_bucket[2m]))) > 150'))"
# -> level L3, warn_pairs [['H3', 'M-persist']]

python run_checker.py --rules ../../corpus/pilot/rules.jsonl --recording ../../corpus/pilot/recording_rules.jsonl \
    --out out.jsonl --summary SUMMARY.md --labels "" --contract exp
```

`--contract exp` (default) is the declared identity contract of the paper: (`job`, `instance`) identifies a target.
`--contract def` is the legacy contract of the earlier releases. Your own rules go into the same JSONL format: one rule
per line, a dict with `expr` and optionally `labels`, `rule_id`, `alert_name`, `source_key`, `source_repo`,
`file_path` (the format of `corpus/*/rules.jsonl`; recording rules as `{"record": ..., "expr": ..., "labels": ...}`).
`corpus/pilot/scripts/build_corpus.py` shows how Prometheus rule files were converted into this format.

## Tests

```
python corpus/unpack_corpus.py                       # once, from the repository root
cd checker/v162
SILENCECHECK_PROMTOOL=/path/to/promtool python -m pytest -q -p no:cacheprovider tests                          # legacy contract
SILENCECHECK_PROMTOOL=/path/to/promtool SILENCECHECK_CONTRACT=exp python -m pytest -q -p no:cacheprovider tests # declared
```

promtool 3.15.0 runs the witness and scenario tests. The engine-oracle tests need the oracle binary:
`cd checker/fuzz/oracle && go build -trimpath -o oracle .` (Go 1.27.2; on Windows `-o oracle.exe`; the first build
downloads the Prometheus module graph). Without promtool or the oracle those tests are skipped. Three tests compare
with the frozen v1.5/v1.6 releases, which this repository does not include, and are skipped.

## Corpus run

`python checker/scan_corpus.py` classifies every rule of the union corpus whose text is available and compares the level
and assurance with `data/checker_corpus/verdicts_v162.jsonl` (the authors' run behind the 27.0 % of Table 1 and
Figure 4b). Rules whose text is withheld for licence reasons are skipped until `corpus/refetch_corpus.py` restores
them.
