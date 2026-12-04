# E3 strata table (Q3)

Computed by `analysis/strata_table.py` from `mechanical_v2/frame/{FRAME_SUMMARY.json, FRAME_RULES.jsonl,
FRAME_UNITS.jsonl}`, `mechanical_v2/results/PER_UNIT.csv` (phase 1), `mechanical_v3/results/PER_UNIT_TOPUP.csv`
(top-up) and `sample/E3_SAMPLE.csv`. Corpus rules: stratum counts over the 8,311 union rules
(`FRAME_SUMMARY.json` `corpus_strata_all_8311`). Weights are N_h / n_h (unit level). In-model labels are
`ref_declared` of the combined sample (declared-contract reference).

| stratum | corpus rules | frame rules | frame units N_h | n_h phase 1 | n_h top-up | n_h combined | weight N_h/n_h | in-model H | in-model N | in-model OOM | E3 n_h | E3 weight |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| S1 flagged witnessed | 1,802 | 1,112 | 937 | 100 | 0 | 100 | 9.37 | 98 | 2 | 0 | 30 | 31.23 |
| S2 flagged unconfirmed | 440 | 260 | 226 | 60 | 0 | 60 | 3.77 | 37 | 21 | 2 | 25 | 9.04 |
| S3 conditional | 197 | 158 | 145 | 25 | 120 | 145 | 1.00 | 0 | 145 | 0 | 20 | 7.25 |
| S4 not flagged | 5,186 | 3,493 | 2,778 | 145 | 255 | 400 | 6.95 | 0 | 400 | 0 | 50 | 55.56 |
| S5 unsupported | 686 | 198 | 170 | 20 | 150 | 170 | 1.00 | 25 | 40 | 105 | 25 | 6.80 |
| total | 8,311 | 5,221 | 4,256 | 350 | 525 | 875 |  | 160 | 608 | 107 | 150 |  |

Frame exclusions (in order; mechanical_v2 PROTOCOL Section 2):

| step | removed | remaining rules |
|---|---:|---:|
| union rules (lineage-deduplicated) |  | 8,311 |
| (a) original evaluation rules | 200 | 8,111 |
| (b) repository-disjointness | 2,491 | 5,620 |
| (c) F1 family-disjointness | 399 | 5,221 |
| **frame** | | **5,221 rules, 4,256 sampling units, 781 repository units** |

## Cross-check against the documented values

All numbers equal mechanical_v2 PROTOCOL.md 3.1/3.2, mechanical_v3 RESULTS.md Section 2 and
FRAME_SUMMARY.json; the exclusion arithmetic 8,311 - 200 - 2,491 - 399 = 5,221 holds.
