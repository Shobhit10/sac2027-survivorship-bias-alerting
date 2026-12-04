# E1 AMENDMENTS (after the protocol lock of 2026-11-23T18:45:15Z)

- **S1 (24 Nov 2026 01:05 IST, shakedown, before the harness lock).** The shakedown cell P0 (N 50, all eight
  instances, 10-minute soak) ran end to end; its data are kept in `runs\_shakedown\P0\` and are not results. The
  safety shakedown P0S stopped at its first episode with a harness defect (`bench_e1.py`: the event logger's first
  parameter was named `kind`, which clashed with the episode field `kind`); fixed by renaming the parameter (no
  change to any measure, schedule or rule); P0S re-run with the fixed harness.
- **S2 (24 Nov 2026 01:05 IST) probe P0-SC (Section 9) outcome.** In instance C, `totalQueryableSamples` was
  119,440 for q1 (the `catalogue_suff` expression) and 119,440 for q2 = `(vector(1) == 0) and on() (q1)` in all three
  repeats (evaluation time 0.27 to 0.33 s for both). The engine evaluates the right operand of `and` even when the left
  operand is empty, so by the pre-stated rule optimisation (a) is **not implementable as a rule-only change** and is
  not measured; the paper reports it as needing an external controller, with these numbers.
- **S3 (24 Nov 2026 02:05 IST, analysis code only).** The pre-specified D7 comparison with C7 was missing from the locked `analyze_e1.py`; it was added (function `d7`, output `c7_agreement_e1.csv`: E1 C overhead versus C7 C overhead per cell, absolute and relative, from `rq5_remedies\costs_v2c\results\cells.csv`). No other output changes; the new script hash is recorded in RESULTS.md. First look at the 7 batch-A cells (written before batch B finished): E1/C7 ratio of C's CPU overhead 0.69-1.18, of its peak-RSS overhead 1.23-1.75 (E1 measures more memory overhead than C7 in every cell so far).
