# Corpus licences and what is shipped

Policy: the **rule text** (expr, labels, annotations) of a rule is shipped only when its source licence is a permissive licence that allows redistribution with attribution (0BSD, Apache-2.0, BSD-2-Clause, BSD-3-Clause, CC-BY-4.0, CC0-1.0, ISC, MIT, Unlicense, WTFPL). For every other rule (no licence detected, `NOASSERTION`, or a copyleft licence: GPL-3.0, AGPL-3.0, LGPL-2.1, MPL-2.0) the record keeps its full provenance (repo, commit SHA, path, group/rule index, blob SHA, licence) and its metadata, while the text fields are set to `null`, `text_withheld: true`, and `orig_line_sha256` holds the SHA-256 of the original JSONL line. `refetch_corpus.py` downloads the source files at the pinned commits, verifies their git blob SHA-1, re-extracts the rules with the frozen corpus scripts and restores the original lines byte-for-byte (verified against `orig_line_sha256` and the frozen `MANIFEST.sha256` of each corpus).

Licence attribution:

- `pilot` / kube-prometheus (`prometheus-operator/kube-prometheus` @ 799f3d73b5ad): Apache-2.0.
- `pilot` / awesome-prometheus-alerts (`samber/awesome-prometheus-alerts` @ 822af1e59938): rules are CC BY 4.0 (the repository LICENSE states CC BY 4.0 for `_data/rules.yml`; GitHub's API reports NOASSERTION because the file names two licences). Attribution: Samuel Berthe and contributors, https://samber.github.io/awesome-prometheus-alerts/.
- `pilot_mixins` (`monitoring-mixins/website` @ 97c701c0918b, Apache-2.0 site): each rule takes the licence of its upstream mixin repository (`sources.json` -> `mixins`, `upstream_repo_licences`). Manual determination: `grafana/jsonnet-libs` -> Apache-2.0 (GitHub reports NOASSERTION; the LICENSE file (git blob 8e1f341ba73eb8b60a4655a1e2c0274dd61617ae, recorded in pilot_mixins/sources.json) is the Apache-2.0 short-form notice (checked 2026-10-13)).
- `github`: the repository licence reported by the GitHub API at collection time (`licence` field).

| corpus | file | licence | shipped as text | rules |
|---|---|---|---|---:|
| github | recording_rules.jsonl | Apache-2.0 | yes | 184 |
| github | recording_rules.jsonl | MIT | yes | 99 |
| github | recording_rules.jsonl | none detected | **withheld** | 676 |
| github | recording_rules.jsonl | GPL-3.0 | **withheld** | 170 |
| github | recording_rules.jsonl | AGPL-3.0 | **withheld** | 76 |
| github | recording_rules.jsonl | NOASSERTION | **withheld** | 5 |
| github | rules.jsonl | MIT | yes | 1264 |
| github | rules.jsonl | Apache-2.0 | yes | 718 |
| github | rules.jsonl | Unlicense | yes | 82 |
| github | rules.jsonl | BSD-3-Clause | yes | 78 |
| github | rules.jsonl | WTFPL | yes | 8 |
| github | rules.jsonl | ISC | yes | 3 |
| github | rules.jsonl | CC-BY-4.0 | yes | 2 |
| github | rules.jsonl | none detected | **withheld** | 4187 |
| github | rules.jsonl | NOASSERTION | **withheld** | 431 |
| github | rules.jsonl | AGPL-3.0 | **withheld** | 180 |
| github | rules.jsonl | GPL-3.0 | **withheld** | 152 |
| github | rules.jsonl | MPL-2.0 | **withheld** | 4 |
| github | rules.jsonl | LGPL-2.1 | **withheld** | 2 |
| pilot | recording_rules.jsonl | Apache-2.0 | yes | 96 |
| pilot | rules.jsonl | CC-BY-4.0 | yes | 1162 |
| pilot | rules.jsonl | Apache-2.0 | yes | 139 |
| pilot_mixins | recording_rules.jsonl | Apache-2.0 | yes | 283 |
| pilot_mixins | recording_rules.jsonl | AGPL-3.0 | **withheld** | 19 |
| pilot_mixins | recording_rules.jsonl | LGPL-2.1 | **withheld** | 2 |
| pilot_mixins | rules.jsonl | Apache-2.0 | yes | 679 |
| pilot_mixins | rules.jsonl | MIT | yes | 10 |
| pilot_mixins | rules.jsonl | NOASSERTION | **withheld** | 101 |
| pilot_mixins | rules.jsonl | none detected | **withheld** | 20 |
| pilot_mixins | rules.jsonl | LGPL-2.1 | **withheld** | 11 |
| pilot_mixins | rules.jsonl | AGPL-3.0 | **withheld** | 7 |

Total: 4807 rules shipped with text, 6043 rules shipped as provenance only (listed in `WITHHELD_RULES.tsv`).

Derived files treated the same way:

- `checker/results/*_checker.jsonl`: fields expr, direction_path, comparator set to null for withheld rules (levels, classes and all counts are kept, so every table of the paper can be recomputed without the text).
- `checker/results/*_witness.jsonl`: fields expr, pre_expr, values, candidate, pre_samples set to null.
- `witnesses/`: 1928 witness files of withheld rules are not shipped (`witnesses/WITHHELD_WITNESSES.tsv`: path, size, SHA-256); regenerate them after re-fetching with `witnesses/regenerate_withheld.py`.
- `corpus/evalset/CODING_SHEET_v1.csv`: 108 of 200 rows have `expr`, `labels` and `group_rules_context` withheld (`WITHHELD_CELLS.tsv`).
- `corpus/evalset/ai_annotation/*.csv` (annotator sheets, disagreements, approval and decision sheets): the same cells of the same rows withheld (557 rows over all sheets; `ai_annotation/WITHHELD_CELLS.tsv` lists file, sample, column and the SHA-256 of each original cell, and whether it equals the coding-sheet cell; `refetch_corpus.py --evalset` restores them). `ADJ/scratch/` (verbatim rule-text dumps) is not shipped.
- `corpus/stats_clustered/rule_families.jsonl`: fields F1_canonical, F2_canonical (canonicalised expressions) set to null for withheld rules, with `orig_line_sha256` (re-running `clustered_prevalence.py` after the re-fetch regenerates them).
- Not shipped at all: `*/raw/` (downloaded files), the code-search logs and frame intermediates of `github/` (see `../EXCLUDED_FILES.tsv`).

Documentation (`DECISIONS.md`, `FUZZ_REPORT.md`, the summaries) quotes short rule fragments for commentary; these quotations are flagged as an open licence question in the top-level README.
