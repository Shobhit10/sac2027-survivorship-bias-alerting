# E3 AMENDMENTS (after the protocol lock of 2026-11-23T18:45:15Z; all before any sampled rule was run)

Context: the harness was built and the eight known-answer tests passed at K = 150 (`HARNESS_NOTES.md`, `results\KAT_RESULTS.json`).
The 150 sampled rules have only been drawn and bundled; no scenario, promtool test or label exists for any of them.

- **A1 (24 Nov 2026 01:46 IST). Value levels per selector template, not per family (Section 4.1).** The protocol says
  "per family a healthy level and a degraded level are drawn". Read literally, every series of one metric family gets
  the same level, so a ratio inside one family (for example `rate(x{code=~"5.."}) / rate(x)`, the common error-ratio
  shape) cannot change when a fault degrades some replicas, and whole-replica losses (M1, M2) can never move it; a
  development rule outside the sample showed exactly this. This contradicts the scenario's purpose ("a fault switches
  k replicas to their degraded levels"). Change: a healthy and a degraded level are drawn per series template, that
  is per distinct selector matcher set within a family (and per family for families read without matchers). Grid,
  types, histograms, timeline, loss modes and labels are unchanged. The KATs are re-run with this change before the
  harness lock.
- **A2 (24 Nov 2026 01:46 IST). Pre-declared sensitivity for M3 owned resolutions (Section 4.4).** The primary
  reading stays literal: under M3 a key that carries a target-label value only the k degraded replicas carry is an
  owned resolution, not a hazard. Because under M3 those replicas lose only part of their series, a sensitivity
  analysis counts M3 owned resolutions as hazards and reports precision and recall under it, labelled as a
  sensitivity. The harness already records owned resolutions per mode, so no extra run is needed.
- **A3 (24 Nov 2026 01:46 IST). Wall-clock cap per rule and mode.** Rules with long windows can make one world take
  minutes (observation up to about two days of 30-s steps). To keep the time box, the search of one rule and mode
  stops after 30 minutes of wall-clock time even if fewer than K = 150 scenarios were tried. Its label follows the
  same rule (H if a hazard was found, N if at least one valid scenario, else V) with the sub-flag **truncated** and
  the number of scenarios tried; truncated rule-modes are counted and listed in the results.

