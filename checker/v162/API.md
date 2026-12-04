# silencecheck public API (v1.6.2, release candidate)

**v1.6.2 changes (checker/v162/DECISIONS_v162.md D128-D130, V162_REPORT.md; no API or result-key change):**
- **XG1:** a constant `or` fallback also stands in for an operand grouped only by labels no series is guaranteed to
  carry (not an identity label of the contract, not `job`): `(group by (team) (q) or vector(0)) > 0.5` is L3
  (H3, M-fallback); the keyed reading is kept.
- **XW1:** a vector-match partner that is a pooling `without` aggregation still carrying pinning labels other than
  `instance` (original contract: `max without (instance, pod) (g)`) is pooled as well as per-target: H3 pairs as well
  as H2. Gated / "many" sides are unchanged.
- **XV1:** a fallback-held operand compared with a vector threshold that can move across the fallback value warns
  (H3, M-fallback) (`(sum(x) or vector(0)) < sum(y)`; not for `<=` with fallback 0).
- **XA1 (D132):** under the legacy 12-label identity set (contract "def", and `Analyzer()` with its default identity)
  premise C1a is no longer assumed: the hazards of a second reading in which only `instance` (and identity labels
  forced by matchers on every selector) are carried are warned too. `sum by (pod) (x) >= 150` is L3 (H3, M-persist)
  under "def" (v1.6.1: L2-only). Explicit identity configurations and contract (iii) are unchanged.
- `__version__` = `"0.1.6.2"`; `analyzer.V162_FIXES` = `("XG1", "XW1", "XV1", "XA1")` (appended to `ALL_FIXES`).

# silencecheck public API (v1.6.1)

**v1.6.1 changes (checker/v161/V161_REPORT.md, PREREG_V161.md):**
- **F1 (contract `"exp"`):** `instance` pins alone only if every scraped selector (after recording-rule expansion) has
  a `job` equality matcher with the **same non-empty value** and none is a scraper series (`up`, `scrape_*`);
  otherwise the composite `(job, instance)` key is kept. Family prefixes and job-matcher *flags* no longer establish
  ownership (review R1 N2). Result key `ownership` = `{established, job, reason}`. `contract="exp-v16"` reproduces
  v1.6's inference (legacy, for comparison only; unsound for endpoints shared by several jobs).
- **F2 (assurance):** results carry `assurance` (`"warn"` = L3; `"unknown"` = unsupported; `"conditional"`;
  `"safe-under-declared-schema"`), `conditions` (`"target-key"`: L3 under the hidden-target-key stress configuration,
  i.e. the verdict relies on the declared key identifying one target; `"closed-world"`: recording rules expanded or
  unresolved), `stress_level`, `stress_warn_pairs`. No verdict is called "validated". `with_assurance=False` skips the
  stress run (the verdict is the same).
- **XT1:** the scrape-failure model of `up`/`scrape_*` applies in every rule that reads one (A_core v2c T-SYN).
- **XF1:** a spine gate that can close while a leaf holds through a fallback satisfying its comparison adds
  (H2, M-fallback) to `warn_pairs` (the row-level `manifestations` field is unchanged; `warn_pairs` is Warn(r)).

**v1.6 changes (checker/v16/V16_REPORT.md):** with no explicit `identity`, the identity contract is chosen by the new
`contract` argument, default `"exp"` = the exporter-validated per-rule contract (iii) of
`checker/applicability/APPLICABILITY.md` (`silencecheck/contract.py`, family table `silencecheck/contracts_exp.json`).
`contract="def"` (or the environment variable `SILENCECHECK_CONTRACT=def`) gives the v1.0-v1.5 default. The `identity`
dict accepts a new key `composite` (`{"pod": ["namespace"]}`: `pod` pins only together with `namespace`). Results carry
`identity_contract` (`exp`, `def`, `exp-nspod` or `custom`), `identity_config` and, for (iii), `contract_families`.

This is the stable entry point for programs that classify rules with the checker, for example the
differential fuzzer in `fuzz/`. It wraps the same analyzer as `run_checker.py`, so a rule gets the same
result through both.

```python
import sys; sys.path.insert(0, r"...\checker")
from silencecheck.api import classify, classify_rule

r = classify("sum(rate(errors_total[5m])) / sum(rate(requests_total[5m])) > 0.05")
r["level"]           # 'L3'
r["classes"]         # ['H3']
r["manifestations"]  # ['M-persist', 'M-vanish']
```

`silencecheck.classify` and `silencecheck.classify_rule` are the same functions.

## `classify(expr, rec_index=None, identity=None, **options, contract=None) -> dict`

Classifies one alerting-rule expression.

| argument | type | meaning |
|---|---|---|
| `expr` | `str` | PromQL expression of the alerting rule |
| `rec_index` | `None`, `RecordingIndex`, list or dict | recording rules the expression may reference (see below) |
| `identity` | `None`, iterable of `str`, or dict | identity-label configuration (see below) |
| `contract` | `None`, `"exp"`, `"def"`, `"exp-nspod"` | (v1.6) identity contract used when `identity` is `None`; `None` = `config.DEFAULT_CONTRACT` (`"exp"`, or `$SILENCECHECK_CONTRACT`) |
| `labels` | `dict` or `None` | the rule's `labels:` (templated labels make the rule `unsupported`, D61/D62) |
| `source_key`, `source_repo`, `file_path` | `str` or `None` | where the rule lives; used to look recording rules up (same file, same directory, same repository; D9) |
| `rule_id`, `alert_name` | `str` or `None` | copied to the result |

**`rec_index`** accepts:
- `None`: no recording rules. A name with `:` that is not defined becomes `unsupported`
  (`recording_rule_name_inferred`, D62).
- a `silencecheck.RecordingIndex`, used as is (pass `source_key`/`file_path` that match its records);
- a list of recording rules, each a dict `{"record": name, "expr": expr, "labels": {...}}` (`labels`
  optional) or a tuple `(name, expr)`. Missing `source_key`/`source_repo`/`file_path` fields are set to
  the rule's, so the definitions are found.
- a dict `{name: expr}`.

**`identity`** accepts:
- `None`: (v1.6) the identity contract `contract`: `"exp"` (default) derives I = {instance, job}, N = {job} and whether
  `instance` pins alone from the families of the rule's selectors (recording rules expanded); `"def"` is the v1.0-v1.5
  default: `config.DEFAULT_IDENTITY_LABELS`, non-pinning `container` and `endpoint`, and `instance` not relabelled;
  `"exp-nspod"` (sensitivity option, not validated) adds `pod` pinning only with `namespace` for rules over
  kube-state-metrics / cAdvisor series;
- an iterable of label names: the identity labels, with the default non-pinning labels;
- a dict with any of the keys `identity` (iterable), `nonpinning` (iterable) and
  `instance_relabelled` (bool) and (v1.6) `composite` (`{label: [co-labels]}`). Missing keys take the "def" values.

**Result** (a new dict on every call; the function keeps no state, so it is safe to call from several
threads):

| key | type | meaning |
|---|---|---|
| `level` | `str` | one of `L3`, `L2-only`, `deletion-safe`, `absence-firing`, `unsupported` |
| `l3_subtype` | `str` or `None` | `L3a`, `L3b` or `L3a+L3b` (L3 only) |
| `classes` | `list[str]` | subset of `H3`, `H2`, `H3-fallback` (L3 only) |
| `manifestation` | `str` or `None` | formal-model names joined with `+` (L3 only) |
| `manifestations` | `list[str]` | subset of `M-persist` (= L3a), `M-vanish` (= L3b) and `M-fallback` (class `H3-fallback`: a constant `or` fallback or, since v1.3, an `or` branch that substitutes for a lost one, K12) |
| `warn_pairs` | `list[[str, str]]` | Warn(r) of theorem T2: one `[class, manifestation]` pair per hazard path, class `H2` or `H3` (an `H3-fallback` path counts as `H3` with `M-fallback`); sorted, empty unless `level` is `L3`. Finer than the cross product of `classes` and `manifestations` |
| `gate_ops` | `list[str]` | gates on hazard paths: `and`, `unless`, `join` |
| `direction_path` | `str` | human-readable derivation of each hazard |
| `unsupported_features` | `list[str]` | why the rule is outside fragment F (empty otherwise). Since v1.4 also `out_of_core:<construct>` for each construct outside the core fragment F_core (`../rq2_theory/F_CORE.md`, D84) |
| `out_of_core` | `list[str]` | (v1.4) the constructs of the rule outside F_core (`silencecheck/core.py` tags), also when they make no difference to `level` (calculus without `CORE`) |
| `best_effort_level`, `best_effort_l3_subtype`, `best_effort_classes` | | the classification the calculus gives even when the rule is `unsupported` |
| `fallback_masks_L1`, `fallback_value_side` | `bool`, `str` | the `or vector(c)` idiom (addendum) |
| `domain_flags`, `notes`, `comparator`, `pooled_aggs`, `recording_rules_expanded` | | diagnostics |
| `checker_version` | `str` | `silencecheck.__version__` |
| `rule_id`, `alert_name`, `expr` | | echoed input |

A parse failure or an internal error does not raise. It returns `level: unsupported` with
`unsupported_features` `parse_failure` or `checker_error`.

## `classify_rule(rule, rec_index=None, identity=None, contract=None) -> dict`

The same for a corpus row: `rule` is a dict with `expr` and optionally `labels`, `rule_id`,
`alert_name`, `source_key`, `source_repo`, `file_path` (the format of `corpus/*/rules.jsonl`). The result
also has the corpus fields that `run_checker.py` writes (`source`, `file_path`, `group_name`, ...).

## `manifestation(l3_subtype, classes) -> str | None`

Maps a subtype and class list to formal-model names: `L3a` → `M-persist`, `L3b` → `M-vanish`, and
`H3-fallback` adds `M-fallback`. `run_checker.manifestation` is the same function.

## Lower-level API (unchanged since v0)

`Analyzer(identity, index, nonpinning=..., instance_relabelled=..., fixes=ALL_FIXES).analyze_rule(rule)` is
the calculus; `analyze_expr(expr, recording_rules)` is the test helper. Both stay. An
`Analyzer` instance holds per-call state, so do not share one across threads; `classify` creates its own.
`fixes` switches the v1.2/v1.3/v1.4 fixes off for ablation (`analyzer.ALL_FIXES`; with `fixes=()` the
analyzer is checker v1.1; `V12_FIXES + V13_FIXES` is v1.3).

Since v1.4 the checker is the calculus plus the F_core restriction: `classify`, `classify_rule` and
`run_checker.py` use `fixes=analyzer.CHECKER_FIXES` (= `ALL_FIXES + ("CORE",)`), so rules with constructs outside
F_core are `unsupported`. `Analyzer()` without `CORE` still analyses all of fragment F (D84);
`run_checker.py --no-core` does the same for a corpus.

**v1.4 frozen (third T2 review; D100–D105; hashes in `FROZEN_v1.4.txt`).**
- `CORE` also rejects functions and aggregation operators outside the fuzz-covered whitelists
  (`core.CORE_FNS`/`CORE_AGGS`), with reason `out_of_core:fn:<name>` / `out_of_core:agg:<name>`. It also rejects
  the zero-coverage tags of D103, among them `hist_arg:gated`.
- The fix `XC1` (D101) adds (H2, M-vanish) to `warn_pairs` for gates inside the pre-threshold value.
- `config.SCRAPER_SYNTHETIC` includes the extra scrape metrics (D104).
- The API signatures are unchanged.
- The normative membership procedure for F_core is `../rq2_theory/F_CORE.md` §8.

**v1.5 (fix round after the pre-registered holdout 1; D106–D112; hashes in `FROZEN_v1.5.txt`).**
- New fixes: `XC2` (XC1 uses the aggregation's own pooling), `XC3` (the scrape-failure model also covers absent() arguments) and `XC4` (gate-class appearance through `and`).
- New F_core exclusion: `absent_arg:synthetic_vs_scraped`.
- `checker_version` is 0.1.5. The API signatures are unchanged, and no corpus classification changes.

## Versioning

`silencecheck.api.API_VERSION` is 1. The signatures and result keys above only grow; a key is never
removed or renamed without a new `API_VERSION`. Classifications change between checker versions (see
`DECISIONS.md` and `results/CHANGES_*.md`); `checker_version` tells which one produced a result.
