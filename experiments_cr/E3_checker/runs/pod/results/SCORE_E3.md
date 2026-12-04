# E3 scoring summary

Label: out-of-model: real Prometheus rule engine, independent scenario generator, bounded search.

| quantity | estimate [Korn-Graubard 95 %] | domain units |
|---|---|---:|
| precision | 0.896 [0.765, 0.968] | 44 |
| recall | 0.956 [0.841, 0.996] | 41 |
| specificity | 0.963 [0.893, 0.993] | 78 |
| supported-scope recall (S1-S4) | 1.000 [0.898, 1.000] | 35 |

Unweighted confusion: {'TP': 35, 'FP': 9, 'TN': 69, 'FN': 6}; engine labels: {'H': 41, 'N': 78, 'V': 21, 'X': 10}.

| stratum | n_h | H | N | V | X | not run | H rate among H+N [CP 95 %] | one-sided upper (if 0) | V+X share | D4 |
|---|---:|---:|---:|---:|---:|---:|---|---:|---:|---|
| S1_flagged_witnessed | 30 | 26 | 1 | 3 | 0 | 0 | 0.963 [0.810, 0.999] |  | 0.10 |  |
| S2_flagged_unconfirmed | 25 | 9 | 8 | 7 | 1 | 0 | 0.529 [0.278, 0.770] |  | 0.32 | low coverage |
| S3_conditional | 20 | 0 | 18 | 1 | 1 | 0 | 0.000 [0.000, 0.185] | 0.1533 | 0.10 |  |
| S4_not_flagged | 50 | 0 | 46 | 4 | 0 | 0 | 0.000 [0.000, 0.077] | 0.0630 | 0.08 |  |
| S5_unsupported | 25 | 6 | 5 | 6 | 8 | 0 | 0.545 [0.234, 0.833] |  | 0.56 | low coverage |

Q2 (unweighted): {"H|H": 37, "H|N": 11, "H|V": 4, "H|X": 1, "N|H": 1, "N|N": 66, "N|V": 14, "N|X": 1, "OOM|H": 3, "OOM|N": 1, "OOM|V": 3, "OOM|X": 8}

Per mode: {"H_units": 41, "M1": {"H": 39, "share": 0.9512195121951219, "only_this_mode": 0, "NA_units": 0}, "M2": {"H": 41, "share": 1.0, "only_this_mode": 1, "NA_units": 0}, "M3": {"H": 27, "share": 0.6585365853658537, "only_this_mode": 0, "NA_units": 65}}

Disagreements: 15 (DISAGREEMENTS_E3.csv)

Truncated rule-modes (A3, wall-clock cap): 1 in 1 rules {'M1': 1} (listed in SCORE_E3.json)

**SENSITIVITY (AMENDMENTS.md A2): M3 owned resolutions counted as hazards; not the primary analysis**

| quantity | estimate [Korn-Graubard 95 %] | domain units |
|---|---|---:|
| precision | 0.951 [0.837, 0.993] | 44 |
| recall | 0.502 [0.385, 0.618] | 78 |
| supported-scope recall (S1-S4) | 0.519 [0.394, 0.642] | 69 |

Sensitivity confusion: {'TP': 41, 'FP': 3, 'FN': 37, 'TN': 38}; units N -> H: 37.
