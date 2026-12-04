# BASELINE_LINTERS: existing linters, a naive detector, and companion adoption

> **Superseded** (see `superseded/README.md`): an earlier study scored against checker v1.5 on its 1,705 flagged
> rules. The paper does not report it; Fig. 5's baselines are scored on the 350 held-out units in
> `data/accuracy_reference/phase1/score.json` (`RESULTS_INDEX.md`).

Status: final (13 Oct 2026). No cluster was used; everything is offline except pint's config-only online
checks against a local, empty Prometheus 3.15.0 on 127.0.0.1:19190 (stopped after the run).
Reference labels: checker v1.5 (`checker/results/v14f/*_checker.jsonl`; v14f→v1.5 changed no classification),
union prevalence `corpus/UNION_PREVALENCE_v5.md` (L3 = 1,705 / 8,311). Machine-readable results:
`raw/analysis/results.json`, `raw/analysis/TABLES.md`, `raw/analysis/per_rule.jsonl` (one verdict row per rule),
`raw/protection_replay/summary.json`, `raw/top10/witness_replay.jsonl`.

Population sizes used in every table: union 8,311; L3 1,705 (M-persist 1,649, M-vanish 739, M-fallback 13;
H2 220, H3 1,648; a rule can carry several manifestations/classes); non-L3 6,606 (of which 5,921 inside the
checker's supported fragment F_core; 685 unsupported rules count as non-L3).

## 0. Summary

- **Out of the box, existing tools barely see L3.** The loss-related checks of pint 0.89.2 (default + config-only
  online), promruval 3.13.0 and promtool 3.15.0 flag **155 / 1,705 L3 rules (9.1%)**, at 5.8% non-L3 noise, and
  almost all of these are pint `promql/rate` (short range = single-series gap). pint's default offline config
  flags 0.6%, promruval 0.5%, promtool 0. **No check would prevent the false resolution:** absence-based checks
  (pint `alerts/absent`, `promql/series`; promruval `expressionSelectorsMatchesAnything`; Grafana NoData) cover
  total loss only, and pint's partial-data check (`promql/fragile`) targets restart-time false *firing*.
- **Only a policy we configured reaches L3:** pint `promql/aggregate` with `keep = ["instance"]` flags 76.1% of L3
  (5.3% of non-L3; κ = 0.741 vs the checker), but misses every `histogram_quantile` rule and its remedy turns L3
  into L2, which still resolves falsely. A blanket `keep_firing_for ≥ 10m` policy flags 99.96% of all rules and
  only delays. Even with the `aggregate` policy, **373 L3 rules (21.9%) are flagged by no loss-related check**
  (the blanket `keep_firing_for` policy aside); 306 of them are
  witness-confirmed, and the top 10 (kube-prometheus, mixins, awesome-prometheus-alerts, GitHub) re-run 10/10
  with promtool.
- **A naive syntactic detector** ("an aggregation drops `instance`, `pod` and `node`") agrees with checker v1.5 at
  **κ = 0.941** (95% CI 0.933–0.950; precision 93.5%, recall 97.5%; n = 7,626 supported rules). L3 is mostly
  syntactically visible; the 158 disagreements are where semantics matters: direction (93 deletion-safe), L2 (18),
  absence-firing (5), gates / vector-match filters without any aggregation (32), and pooling over an entity
  label other than `instance`/`pod`/`node` (10).
- **Companions are as common on L3 rules as on others (42.3% vs 43.3%) and none prevents M-persist false
  resolution:** `absent()` in the same file 1.6%, `up == 0`/TargetDown for the job in the same repository 41.3%,
  `keep_firing_for` 0.3%. `absent()` is silent in all 1,519 confirmed witnesses; `up == 0` is a separate alert
  that is silent under discovery removal; replaying all 1,519 witnesses with `keep_firing_for` 5m and 10m, every
  alert still resolves while the fault persists (1,514 verified as held for exactly the hold time first).
- **Grafana NoData** (non-default Alerting / Keep Last State) could hold 328 L3 rules (19.2%), but only for their
  M-vanish manifestation; only 6 rules (0.35%) are protected in every manifestation.

## 1. Tools, versions, commands, and their missing-data checks

### 1.1 Input corpus

- `scripts/build_corpus.py` writes one Prometheus rule file per union rule, `raw/rulefiles/<corpus>/<rule_id>.yml`:
  one group named `<rule_id>` (original group `interval` kept) holding the recording rules the alert depends on
  (same file/dir scope, source order) followed by the alert. SHA-256 of all 8,311 files: `raw/corpus/rulefiles.sha256`;
  `scripts/rulefile_texts.py` regenerates them in memory and verifies them byte for byte.
- A problem counts for a rule if any tool reports it anywhere in the rule's file (the alert or one of its recording
  dependencies). `raw/rulefiles_nofor/` is the same corpus with `for` removed (`scripts/make_nofor.py`).

### 1.2 Tools and exact invocations (versions and binary hashes in `raw/VERSIONS.txt`)

| Tool | Version / provenance | Run(s) and exact command (cwd `baselines\`) | Config |
|---|---|---|---|
| pint | 0.89.2 (rev 226fe830), Windows release tarball, sha256 matches `tools/pint_checksums.txt` | (1) default: `pint -c scripts/pint_default.hcl --no-color --show-duplicates lint --min-severity=info --fail-on=fatal --json raw/pint/default.json raw/rulefiles`; (2) strict: same with `scripts/pint_strict.hcl` → `raw/pint/strict.json`; (3) fragile without `for`: `pint -c scripts/pint_default.hcl ... --enabled promql/fragile lint ... raw/rulefiles_nofor` → `raw/pint/fragile_nofor.json`; (4) online, config-only: `--enabled alerts/absent --enabled promql/rate --enabled promql/range_query --enabled promql/offset --enabled promql/features --enabled alerts/external_labels` against the empty local Prometheus → `raw/pint/online_empty.json`. Scripts: `scripts/run_pint_offline.ps1`, `scripts/run_pint_online_empty.ps1`. | default = no blocks (all default offline checks); strict = default + `aggregate ".+" { keep = ["instance"] }` and `keep_firing_for { min = "10m" }` on alerting rules (`scripts/pint_strict.hcl`, effective config `raw/pint/config_strict_effective.txt`); online = `prometheus "local-empty" { uri = "http://127.0.0.1:19190" }`, server config `scripts/prometheus_empty.yml` (scrape/eval interval 1m, no targets) |
| promtool | 3.15.0 (rev 5241a27f) | `promtool check rules --lint=all --lint-fatal <rulefile>` per file (`scripts/run_promtool.py`) → `raw/promtool/check_rules.jsonl` | `--lint=all` = `duplicate-rules`, the only lint promtool 3.15 has |
| promruval | 3.13.0 (commit 5aa3169c), Windows release tarball, checksum verified | `promruval validate -c scripts/promruval_all_offline.yaml -o json "raw/rulefiles/**/*.yml"` → `raw/promruval/all_offline.json` (`scripts/run_promruval.ps1`) | shipped default validation file plus every offline, site-independent validator (range limit 1m, older-data limit 4w, eval interval ≥ 20s); the 3 live validators and site-policy validators excluded |
| Grafana | 13.2.3 documentation (`docs/sources/alerting/*` at tag v13.2.3, commit 5dff8abc; `raw/docs/grafana/`) plus our RQ1 live runs (`rq1_semantics/live/SEMANTICS_MATRIX_LIVE.md`) | not executed per rule; documented NoData / Error / MissingSeries semantics applied to each rule's output shape | NoData state options: NoData (default), Alerting, Normal, Keep Last State; MissingSeries resolves after 2 evaluations by default |

Run sizes: pint problems default 2,281 / strict 12,257 / fragile_nofor 703 / online_empty 701; promruval read
8,311 files (8,296 groups, 8,659 rules; 15 files not loadable because of templated durations); promtool exit 0 on
8,225 files and 1 on 86 (42 label/annotation template, 29 PromQL parse error, 15 duration; all parse errors are in
rules outside F_core).

### 1.3 Checks related to missing data (what each one looks for)

| Tool / check | Default? | What it detects | Relation to missing data |
|---|---|---|---|
| pint `promql/fragile` (partial-data branch) | yes | arithmetic between two aggregations over metrics from different jobs | partial data right after a Prometheus restart causing **false firing**; fix = `for`; skipped whenever `for > 0` |
| pint `promql/fragile` (sampling branch) | yes | `topk`/`bottomk`/`limitk` in alerts | flapping label sets; not loss |
| pint `alerts/absent` | online | `absent()` alerts whose `for` is < 2 × scrape interval | restart false positives of absence alerts |
| pint `promql/rate` | online | range < 2 × scrape interval | one missed scrape empties the range (single-series gap) |
| pint `group/interval` | yes | group interval > 5 min staleness | every series goes stale between evaluations |
| pint `promql/series` | online, **not run** | a selector returns nothing; was the metric ever present / did it disappear | **total** absence of a selector only; ignores `or vector(0)`; needs the production TSDB, meaningless against an empty one |
| pint `promql/aggregate` | opt-in policy | an aggregation removes a label listed in `keep` | our strict policy keeps `instance` (a ban on pooling across targets) |
| pint `rule/for` (`keep_firing_for`) | opt-in policy | alert lacks `keep_firing_for ≥ min` | the Prometheus field documented against false resolution "due to lack of data" |
| promruval `expressionDoesNotUseRangeShorterThan` | opt-in (limit) | range shorter than the limit (1m) | same gap sensitivity as pint `promql/rate` |
| promruval `expressionDoesNotUseIrate` | default | `irate()` | uses the last two samples only (gap sensitive) |
| promruval `expressionSelectorsMatchesAnything` | live, **not run** | a selector matches no data | total absence only |
| promtool `check rules --lint=all` | — | duplicate rules | none |
| Grafana NoData | per rule setting | the query returns no series at all | total emptiness of the whole result; NoData=Alerting or Keep Last State holds the alert, the default creates a separate DatasourceNoData alert while the original instance resolves (RQ1 live S1, S6) |
| Grafana MissingSeries | always | some series of a multi-series result vanish | the instance is marked stale and **resolved** after 2 evaluations (`missing_series_evals_to_resolve`) |
| Grafana Error | per rule setting | query error or timeout | the L3 query succeeds, so never |

None of these checks reasons about a pooled value that persists while some of its inputs are gone (M-persist), a
filter that empties a subset (M-vanish below a non-empty result), or a constant fallback (M-fallback).

## 2. How many L3 rules does each loss-related check flag?

Cells: rules flagged (% of the column). "Non-L3 noise" = flags on the 6,606 rules the checker does not classify as
L3 (in parentheses: of the 5,921 supported non-L3 rules). Grafana rows are not linter output: they count the L3
rules whose documented Grafana behaviour could hold the alert, so they have no non-L3 "flags" by construction.

| Tool: check (run) | L3 (1,705) | M-persist (1,649) | M-vanish (739) | M-fallback (13) | H2 (220) | H3 (1,648) | Non-L3 noise (6,606) | Prevents the false resolution? |
|---|---|---|---|---|---|---|---|---|
| pint `promql/fragile` partial-data (default) | 11 (0.6%) | 11 (0.7%) | 8 (1.1%) | 0 | 3 (1.4%) | 11 (0.7%) | 8 (0.1%) | No. Targets restart-time false **firing**; its fix (`for`) does not hold a firing alert. |
| pint `promql/fragile` partial-data, `for` removed (structural reach) | 467 (27.4%) | 467 (28.3%) | 443 (59.9%) | 9 (69.2%) | 91 (41.4%) | 467 (28.3%) | 198 (3.0%) | No. Same detector; shows only how many rules it could reach if it were not skipped for `for > 0`. |
| pint `alerts/absent` (online) | 0 | 0 | 0 | 0 | 0 | 0 | 45 (0.7%) | No. Inspects absence alerts; covers total loss only. |
| pint `promql/rate` (online) | 142 (8.3%) | 140 (8.5%) | 71 (9.6%) | 0 | 22 (10.0%) | 141 (8.6%) | 264 (4.0%) | No. Single-series gap sensitivity; a longer range only lengthens the drain before the false resolution. |
| pint `group/interval` (default) | 0 | 0 | 0 | 0 | 0 | 0 | 8 (0.1%) | No. Staleness between evaluations; its fix (`keep_firing_for`) only delays. |
| pint `promql/aggregate` keep `instance` (our strict policy) | 1,297 (76.1%) | 1,257 (76.2%) | 651 (88.1%) | 13 (100%) | 131 (59.5%) | 1,293 (78.5%) | 348 (5.3%) | No. Keeping `instance` turns hidden pooled loss into visible per-series loss (L2); the per-instance alert still resolves when its series vanishes (RQ1 live S7). |
| pint `rule/for` `keep_firing_for ≥ 10m` (our strict policy) | 1,704 (99.9%) | 1,648 (99.9%) | 739 (100%) | 13 (100%) | 220 (100%) | 1,647 (99.9%) | 6,604 (100.0%) | No. Flags 8,308 of 8,311 rules (no discrimination); `keep_firing_for` delays the false resolution by exactly its value (§4.2 replay). |
| promruval `expressionDoesNotUseRangeShorterThan` (1m) | 1 (0.1%) | 1 (0.1%) | 0 | 0 | 0 | 1 (0.1%) | 8 (0.1%) | No. Gap sensitivity, as `promql/rate`. |
| promruval `expressionDoesNotUseIrate` | 8 (0.5%) | 8 (0.5%) | 8 (1.1%) | 0 | 0 | 8 (0.5%) | 66 (1.0%) | No. Gap sensitivity of `irate`; unrelated to pooling. |
| promtool `check rules --lint=all` | 0 | 0 | 0 | 0 | 0 | 0 | 0 | No missing-data lint exists. |
| Grafana NoData=Alerting / Keep Last State (documented) | 328 (19.2%) | 322 (19.5%) | 328 (44.4%) | 2 (15.4%) | 48 (21.8%) | 328 (19.9%) | n/a | Only for the M-vanish manifestation of rules with a single-series output, and only with a non-default setting; never for M-persist or M-fallback (RQ1 live). Fully protected (pure M-vanish, single output): **6 rules (0.35%)**. |
| Grafana MissingSeries (documented) | 0 | 0 | 0 | 0 | 0 | 0 | n/a | No. The instance is resolved after 2 evaluations. |
| Grafana Error (documented) | 0 | 0 | 0 | 0 | 0 | 0 | n/a | No. The L3 query succeeds. |

Aggregates (same columns; full table in `raw/analysis/TABLES.md`, Table A):

| Aggregate | L3 | M-persist | M-vanish | M-fallback | H2 | H3 | Non-L3 noise |
|---|---|---|---|---|---|---|---|
| promtool, any lint | 0 (0.0%) | 0 | 0 | 0 | 0 | 0 | 0 |
| pint default offline config, any loss-related | 11 (0.6%) | 11 (0.7%) | 8 (1.1%) | 0 | 3 (1.4%) | 11 (0.7%) | 16 (0.2%) |
| Out of the box (pint default + config-only online, promruval range/irate; no policy, `for` kept) | 155 (9.1%) | 153 (9.3%) | 81 (11.0%) | 0 | 25 (11.4%) | 154 (9.3%) | 386 (5.8%) |
| promruval, any loss-adjacent validator | 9 (0.5%) | 9 (0.5%) | 8 (1.1%) | 0 | 0 | 9 (0.5%) | 73 (1.1%) |
| pint, any loss-related incl. our two policies | 1,705 (100%) | 1,649 (100%) | 739 (100%) | 13 (100%) | 220 (100%) | 1,648 (100%) | 6,604 (100.0%) |
| pint, any loss-related except the blanket `keep_firing_for` policy | 1,331 (78.1%) | 1,290 (78.2%) | 665 (90.0%) | 13 (100%) | 132 (60.0%) | 1,326 (80.5%) | 749 (11.3%) |
| Any tool, any loss-related check (excl. blanket policy; incl. Grafana NoData) | 1,332 (78.1%) | 1,291 (78.3%) | 666 (90.1%) | 13 (100%) | 132 (60.0%) | 1,327 (80.5%) | 810 (12.3%) |

Reading the table:

- **Out of the box, the tools barely see L3** (9.1% of L3 rules, at 5.8% noise), and what they see is single-series
  gap sensitivity (`promql/rate`, 142 of the 155), not pooled loss. The default pint offline config flags 0.6%;
  promtool flags nothing.
- **The only broad hit is a policy we configured:** pint `promql/aggregate` with `keep = ["instance"]` flags 76.1%
  of L3. On the supported population it agrees with the checker at κ = 0.741 (precision 83.5%, recall 76.1%;
  1,297 both / 256 pint only / 408 checker only / 5,665 neither). It is a weaker form of the naive detector of §3:
  pint does not look through `histogram_quantile` (0 of the 286 L3 rules that use it are flagged, although 281 of
  them pool away every identity label), and it misses pooling whose labels do not reach the alert's result (e.g.
  the `count by` on the right of `group_left` in `AlertmanagerMembersInconsistent`) or that sits in a recording
  dependency (the policy matches alerting rules only). Its remedy (keep
  `instance`) converts L3 into L2, which still resolves falsely per series.
- **Nothing flags in the direction that matters.** `promql/fragile` is the closest existing idea (partial data
  inside aggregations), but it targets false *firing* after a restart and is skipped for `for > 0`.
- **Absence-based checks cover total loss only** (pint `alerts/absent`, `promql/series`; promruval
  `expressionSelectorsMatchesAnything`; Grafana NoData): at L3 other entities keep reporting, so the selector is
  never empty.

Noise context (`raw/analysis/TABLES.md`, Table B): with the two policies on, every one of the 8,311 rules gets at
least one problem from some tool; the commonest non-loss findings are promruval `expressionIsWellFormatted`
(75.1% of L3, 38.8% of non-L3) and pint `alerts/template` (19.5% / 8.7%).

## 3. A naive syntactic detector

**Definition** (fixed in `scripts/promql_features/main.go`; our own rule, not taken from a
tool): flag a rule if **any aggregation** in the alert expression **or in one of its recording dependencies**
drops the identity labels, i.e. its operator is one of `sum avg min max count group stddev stdvar quantile
count_values` and either `by (...)` keeps none of `instance`, `pod`, `node` (a bare aggregation keeps none) or
`without (...)` removes at least one of them. `topk`/`bottomk`/`limitk`/`limit_ratio` keep input labels and are
never flagged. Parsing uses the Prometheus v3.15.0 parser (module v0.315.0); it shares no code with the checker.
39 alert expressions do not parse; all are outside F_core.

**Agreement with checker v1.5** (reference = checker L3; κ CI = 2,000-replicate bootstrap, seed 20261013):

| Population / variant | n | Both | Naive only | Checker only | Neither | Agreement | κ (95% CI) | Precision | Recall | F1 |
|---|---:|---:|---:|---:|---:|---:|---|---:|---:|---:|
| **Supported (F_core), alert + deps (main)** | 7,626 | 1,663 | 116 | 42 | 5,805 | 97.9% | **0.941** (0.933–0.950) | 93.5% | 97.5% | 0.955 |
| All 8,311 (unsupported = not L3) | 8,311 | 1,663 | 378 | 42 | 6,228 | 94.9% | 0.856 (0.842–0.869) | 81.5% | 97.5% | 0.888 |
| Supported, alert expression only | 7,626 | 1,613 | 112 | 92 | 5,809 | 97.3% | 0.923 (0.913–0.933) | 93.5% | 94.6% | 0.941 |
| Supported, `instance` only | 7,626 | 1,663 | 267 | 42 | 5,654 | 95.9% | 0.889 (0.876–0.900) | 86.2% | 97.5% | 0.915 |

2×2 for the main row:

| | Checker L3 | Checker not L3 |
|---|---:|---:|
| **Naive flags** | 1,663 | 116 |
| **Naive silent** | 42 | 5,805 |

**What the agreement means.** On public rules, most L3 is syntactically visible: pooling away the entity
identity is the dominant H3 mechanism, and a one-line rule finds it. So the prevalence figure is not an artefact
of the checker's machinery. The checker's added value lies in what the naive rule cannot express:

- **Naive only (116):** the checker proves these deletion-safe or not hidden: 93 deletion-safe (direction:
  `min > θ`, `== 0` or `== 1` on a count, lower bounds that deletion cannot cross; P2), 18 L2-only (per-entity
  ratios whose pooling keeps another entity label such as `host`), 5 absence-firing (`unless`/`absent` shapes
  that fire, not resolve, under loss). The naive rule has no notion of direction, so it cannot say whether a rule
  can falsely resolve or falsely fire.
- **Checker only (42):** 33 H2 and 9 H3 (23 M-persist, 15 M-vanish, 4 both). 32 have no aggregation operator in
  the expressions the naive rule sees: mostly a gate (`and on(...)`) or a vector-match filter matched without an
  entity label, plus one rule whose pooling sits in a recording rule the linter file does not include; 10
    aggregate but keep an identity label:     5 with `by (instance, ...)` while the checker's entity label for that metric is a different one, 5 with `without (...)`, which keeps `instance`/`pod`/`node` but pools away another entity label
    (`endpoint`, `hostname`, ...).
- The naive rule also gives no manifestation, no class and no witness; the checker's L3 verdicts are
  promtool-confirmed for 1,519 of 1,705 rules.

**Naive only: 5 examples** (deterministic prominence order, one per source/reason; `raw/analysis/TABLES.md`):

| Rule | Source | Expression (abridged) | Checker verdict and reason |
|---|---|---|---|
| `KubeletDown` (rf026394611c5b7d) | kube-prometheus | `count by (cluster) (kube_node_info{job="kube-state-metrics"}) unless on (cluster) count by (cluster) (up{job="kubelet", metrics_path="/metrics"} == 1)` | absence-firing: the `unless` side fires when the kubelet's `up` series vanish |
| `KarpenterClusterStateNotSynced` (r08634f9b3a3429e) | monitoring mixins | `sum(karpenter_cluster_state_synced{job="karpenter"}) by (cluster, namespace, job) == 0` | deletion-safe: the alert fires at `sum == 0`; deletion can only lower the sum, so it cannot leave 0 |
| `SapHanaHighPhysicalMemoryUsage` (r1c688599e69d8c0) | monitoring mixins | `100 * sum by (job, sid, host)(hanadb_host_memory_resident_mb{}) / sum by (job, sid, host)(hanadb_host_memory_physical_total_mb{}) > 80` | L2-only: per-host value; deletion removes the host's own series (visible) |
| `CortexIngesterUnhealthy` (r2d2570bee3250ea) | monitoring mixins | `min by (cluster, namespace) (cortex_ring_members{state="Unhealthy", name="ingester"}) > 0` | deletion-safe: `min > 0` can only falsely fire under deletion (P2) |
| `NVMeoFSingleGateway` (r5544515d64796ee) | monitoring mixins | `count(ceph_nvmeof_gateway_info) by(cluster,group) == 1` | deletion-safe: the count can only fall under deletion, and the checker's lower bound keeps the firing value `1` |

**Checker only: 5 examples:**

| Rule | Source | Expression (abridged) | Checker class / manifestation | Why the naive rule misses it |
|---|---|---|---|---|
| `KubeClientCertificateExpiration` (r232e3cc56ebee09) | kube-prometheus | `histogram_quantile(0.01, sum without (namespace, service, endpoint) (rate(apiserver_client_certificate_expiration_seconds_bucket{job="apiserver"}[5m]))) < 604800 and on(job, cluster, instance) …` | H3 / M-persist | `without (...)` keeps `instance` but pools away `endpoint`, the entity label the checker tracks here |
| `KubeHpaMaxedOut` (r7c1f458841f565f) | kube-prometheus | `(kube_horizontalpodautoscaler_status_current_replicas{…} == kube_horizontalpodautoscaler_spec_max_replicas{…}) and on(…) …` | H2 / M-persist | no aggregation; the `and on(namespace, horizontalpodautoscaler, cluster)` gate is matched without an entity label, so deleting other entities closes it |
| `CockroachClusterDiskLow` (r0f53a13964d8c0c) | monitoring mixins | `cluster:cockroachdb_capacity_available:ratio{job="cockroachdb-public"} < 0.2` | H3 / M-persist | the pooling (`sum without(instance)`) sits in `cluster:…:sum`, a dependency of the ratio's dependency; the linter file carries only the ratio (see §6) |
| `CephOSDFlapping` (r3bc6fa5dbb9952b) | monitoring mixins | `(rate(ceph_osd_up[5m]) * on(cluster,ceph_daemon) group_left(hostname) ceph_osd_metadata) * 60 > 1` | H2 / M-vanish | no aggregation; the vector match acts as a filter (A29) |
| `HBaseHighHeapMemUsage` (r49f0a7dd7ca6753) | monitoring mixins | `100 * sum without(context, hostname, processname) (jvm_metrics_mem_heap_used_m{} / clamp_min(jvm_metrics_mem_heap_committed_m{}, 1)) > 80` | H3 / M-persist + M-vanish | `without (...)` keeps `instance` but pools away `hostname` |

## 4. Companion and protection adoption

Search scope: every alerting rule of the rule's original source file / repository (`corpus/<c>/rules.jsonl`),
features from the same Go extractor. A companion "covers" an L3 rule when:

- `absent()`/`absent_over_time()`: its argument selects a metric that the L3 rule (or its recording
  dependencies) reads; "strict" also requires the absent matchers to be a subset of the rule's matchers;
- `up == 0`/TargetDown: an alert on `up` with `== 0`, `< 1`, `<= 0`, `!= 1`, `absent(up…)`, or a
  TargetDown/InstanceDown-style name, whose `job` matcher matches the rule's `job` (a companion without a `job`
  matcher covers every job);
- `keep_firing_for` is set on the rule itself.

| Companion / protection | L3 (1,705) | M-persist (1,649) | M-vanish (739) | M-fallback (13) | H2 (220) | H3 (1,648) | Non-L3 (6,606) |
|---|---|---|---|---|---|---|---|
| `absent()` alert on a same-metric selector, same group | 18 (1.1%) | 17 (1.0%) | 8 (1.1%) | 0 | 3 (1.4%) | 15 (0.9%) | 86 (1.3%) |
| … same file | 27 (1.6%) | 26 (1.6%) | 14 (1.9%) | 0 | 3 (1.4%) | 24 (1.5%) | 121 (1.8%) |
| … same file, strict matcher subset | 13 (0.8%) | 12 (0.7%) | 6 (0.8%) | 0 | 1 (0.5%) | 12 (0.7%) | 36 (0.5%) |
| `or absent(...)` inside the rule itself | 2 (0.1%) | 2 (0.1%) | 0 | 0 | 2 (0.9%) | 0 | 145 (2.2%) |
| `up == 0`/TargetDown for the rule's job, same file | 551 (32.3%) | 536 (32.5%) | 266 (36.0%) | 4 (30.8%) | 122 (55.5%) | 526 (31.9%) | 2,092 (31.7%) |
| … same repository | 705 (41.3%) | 678 (41.1%) | 338 (45.7%) | 5 (38.5%) | 135 (61.4%) | 675 (41.0%) | 2,735 (41.4%) |
| … same repository, any `up` alert (job ignored) | 1,143 (67.0%) | 1,105 (67.0%) | 531 (71.9%) | 11 (84.6%) | 170 (77.3%) | 1,104 (67.0%) | 4,528 (68.5%) |
| `keep_firing_for` on the rule | 5 (0.3%) | 5 (0.3%) | 0 | 0 | 0 | 5 (0.3%) | 42 (0.6%) |
| **Any of: absent (file), up (repo, job), `keep_firing_for`, in-rule absent** | **722 (42.3%)** | 694 (42.1%) | 347 (47.0%) | 5 (38.5%) | 137 (62.3%) | 690 (41.9%) | 2,862 (43.3%) |

Adoption is the same for L3 and non-L3 rules (42.3% vs 43.3% have some companion): authors do not protect the
rules that need it more. `absent()` companions are rare (1.6% of L3 rules in the same file); `up` companions are
common because generic TargetDown alerts are; `keep_firing_for` is almost unused (5 L3 rules: 4 × `5m`, 1 × `10m`).

### 4.1 Would any of them prevent the M-persist false resolution? No (consistent with RQ1)

- **`absent()` companions are silent by construction.** At L3 other entities keep reporting, so every input
  selector stays non-empty. Every confirmed witness asserts this with promtool: in all 1,519 confirmed L3
  witnesses `absent(<each input selector>)` is empty at the check time (witness criterion 3). RQ1 live: the
  `absent()` companion never fired in S2–S5 and fired only under total loss (S1).
- **`up == 0`/TargetDown is a different alert, not a hold.** It fires only when the loss is a scrape failure of a
  target that stays in service discovery (RQ1 live: per-target `up == 0` fired at +20–30 s in S2–S4). It is
  silent when the target leaves discovery, because its `up` series vanishes (S5, S7b), and it never covers
  relabel drops or ingestion gaps of a subset of series. The stock kube-prometheus `TargetDown` (ratio > 10%,
  `for: 10m`) only reached pending within 240 s. In every case the L3 alert itself still resolves and sends its
  resolved notification.
- **`or absent(...)` in the rule** handles total loss only (it is the L1 guard).
- **`keep_firing_for` only delays** (§4.2).

### 4.2 Replay: `keep_firing_for` on every confirmed L3 witness

`scripts/protection_replay.py` takes each of the 1,519 confirmed witnesses unchanged (same series, same injected
loss, fault still present at the end), sets `keep_firing_for` to 5m and to 10m on the witness alert (keeping a
longer existing value), and asserts with promtool 3.15.0 that (a) the alert is **resolved** at the end of the
witness window and (b) one minute before `t_resolve + keep_firing_for` it is **still firing**.

| `keep_firing_for` | Rules | Resolved at window end while the fault persists (a) | Held until `t_resolve + kff`, then resolved (a ∧ b) | Hold not separately verifiable |
|---|---:|---:|---:|---:|
| 5m | 1,519 | **1,519 (100%)** | 1,514 (M-persist 1,452, M-vanish 62) | 5 |
| 10m | 1,519 | **1,519 (100%)** | 1,514 (M-persist 1,452, M-vanish 62) | 5 |

The 5 "not separately verifiable" rules are exactly the 5 L3 rules that already set `keep_firing_for` (4 × `5m`,
1 × `10m`): their witnessed `t_resolve` already lies after their own hold, so the hold check one minute before
`t_resolve + kff` measures the wrong moment; (a) holds for them as well. No witness window was too short.
**`keep_firing_for` never prevents the false resolution; it postpones it by exactly its value** (RQ1 live: by
exactly 60 s with `keep_firing_for: 1m`). Results: `raw/protection_replay/results_kff{5m,10m}.jsonl`,
`summary.json`; the per-rule promtool test directories are kept for the top 10 of §5.

## 5. Top 10 L3 rules that no tool flags, confirmed by promtool witnesses

"No tool flags" = no loss-related check of §2 fires (pint default, online and the strict `promql/aggregate`
policy, promruval range/irate, promtool) and Grafana NoData cannot hold it; the blanket `keep_firing_for` policy is
ignored because it flags 8,308 of 8,311 rules. **373 of 1,705 L3 rules (21.9%) are unflagged; 306 of them are
witness-confirmed.** Ranking (deterministic, `analyze_baselines.py`): kube-prometheus (≤ 3), monitoring mixins
(≤ 3, distinct mixins), awesome-prometheus-alerts (≤ 2), GitHub by stars (≤ 2, distinct repos); one rule per
expression family. Each witness was re-run unchanged with `promtool test rules` (3.15.0) on 13 Oct:
**10 / 10 exit 0** (`raw/top10/witness_replay.jsonl`). In every witness K = 3 entities report, the fault is
injected at minute 11 and persists to the end, and the listed entities stop reporting at `t_loss`.

| # | Rule (id) | Source | Expression (abridged) | Class / manif. | Witness file (`checker/witnesses/`) | Loss → resolved (min) | Naive | Why the tools miss it |
|---|---|---|---|---|---|---|---|---|
| 1 | `AlertmanagerMembersInconsistent` (rddc87763abc432e) | kube-prometheus | `max_over_time(alertmanager_cluster_members{…}[5m]) < on (namespace,service) group_left count by (namespace,service) (max_over_time(alertmanager_cluster_members{…}[5m]))` | H3 / M-persist | `rddc87763abc432e.yml` (2 of 3 deleted) | 37 → 41 | yes | the pooling `count by` is on the right of `group_left`, so its labels never reach the result (pint `aggregate`); no default check concerns pooling |
| 2 | `KubeClientCertificateExpiration` (r232e3cc56ebee09) | kube-prometheus | `histogram_quantile(0.01, sum without (namespace, service, endpoint) (rate(…_bucket{job="apiserver"}[5m]))) < 604800 and on(job, cluster, instance) … > 0` | H3 / M-persist | `r232e3cc56ebee09.yml` | 30 → 33 | no | `without` keeps `instance`; pooling over `endpoint` is invisible to a keep-`instance` policy |
| 3 | `KubeClientCertificateExpiration` (rb959824d1c8b769), critical threshold | kube-prometheus | as #2 with `< 86400` | H3 / M-persist | `rb959824d1c8b769.yml` | 30 → 33 | no | as #2 |
| 4 | `AlertmanagerMembersInconsistent` (r495674070cdb578) | mixins (alertmanager) | as #1 with `on (job)` / `count by (job)` | H3 / M-persist | `r495674070cdb578.yml` (2 of 3 deleted) | 37 → 41 | yes | as #1 |
| 5 | `ArgoCdAppControllerHighReconciliationDuration` (rb91367dcedffa54) | mixins (argo-cd-2) | `histogram_quantile(0.95, sum(rate(argocd_app_reconcile_bucket{job=~"(argocd\|argo-cd).*"}[2m])) by (cluster, namespace, le)) >= 16` | H3 / M-persist | `rb91367dcedffa54.yml` | 30 → 30 | yes | pint `aggregate` does not look inside `histogram_quantile` |
| 6 | `CockroachClusterDiskLow` (r0f53a13964d8c0c) | mixins (kube-cockroachdb) | `cluster:cockroachdb_capacity_available:ratio{job="cockroachdb-public"} < 0.2` | H3 / M-persist | `r0f53a13964d8c0c.yml` | 47 → 47 | no | the pooling `sum without(instance)` is two recording rules away; no tool follows recording-rule chains for loss |
| 7 | `ArgocdApplicationControllerSlowReconciliation` (rbc529dc16893cef) | awesome-prometheus-alerts | `histogram_quantile(0.95, sum(rate(argocd_app_reconcile_bucket[5m])) by (le)) > 60` | H3 / M-persist | `rbc529dc16893cef.yml` | 32 → 35 | yes | as #5 |
| 8 | `ArgocdRepoServerSlowGitOperations` (r9fe468f0f3ba57b) | awesome-prometheus-alerts | `histogram_quantile(0.95, sum(rate(argocd_git_request_duration_seconds_bucket[5m])) by (le, repo)) > 30` | H3 / M-persist | `r9fe468f0f3ba57b.yml` | 32 → 35 | yes | as #5 |
| 9 | `TenantCostBudgetExceeded` (r7e7bb06084aaed2) | GitHub aitra-ai/aitra-meter (141★) | `increase(aitra_tenant_cost_usd_total[24h]) > on(namespace) group_left() aitra_tenant_cost_budget_usd_24h` | H2 / M-persist | `github/r7e7bb06084aaed2.yml` (1 of 2 bad deleted) | 1,462 → 1,462 | no | no aggregation; the budget series is matched on `namespace` only, so another entity can supply it, and deleting that entity removes the alert element while the cost series still report |
| 10 | `WordPressHighResponseTime` (rd6a8de1f77602ae) | GitHub xalgorithm/epyc-kube (115★) | `histogram_quantile(0.95, sum by(le) (rate(apache_http_request_duration_seconds_bucket{job="wordpress-exporter"}[5m]))) > 2` | H3 / M-persist | `github/rd6a8de1f77602ae.yml` | 30 → 33 | yes | as #5 |

The only problems the tools report on these ten rules are non-loss findings (promruval `expressionIsWellFormatted`
on all ten, `expressionUsesUnderscoresInLargeNumbers` on #2–#3, pint `alerts/template` on #7–#8) and the blanket
`keep_firing_for` policy. The list has two near-duplicate pairs (#1/#4 are the kube-prometheus and mixin copies;
#2/#3 are the warning and critical thresholds), because their expression families differ in matchers or
thresholds. The naive detector of §3 flags 6 of the 10.

## 6. Honest limits

1. **Reference = checker v1.5, not ground truth.** Against the adjudicated evaluation set the checker has
   in-core precision 0.839 and recall 0.963 (`the authors'.md` §3); the naive-detector κ and the tool coverage are
   measured against the checker, not against true hazards. 186 L3 rules are not witness-confirmed; they are kept in
   the coverage tables and excluded from §5 by design.
2. **Synthetic rule files.** Each rule is linted in its own file (alert + recording dependencies, original group
   interval), not in its repository layout. Group-level checks therefore see one-alert groups, and pint's
   cross-file checks (`rule/dependency`, duplicates) see less context. For 11 supported L3 rules (and 1 supported
   non-L3 rule) the file holds fewer recording rules than the checker expanded (transitive chains such as #6 in
   §5); this could change at most two naive-detector verdicts in the main row (the checker-only
   `CockroachClusterDiskLow` and one non-L3 rule).
3. **Online checks against an empty Prometheus.** Only pint's config-dependent online checks were run.
   Data-dependent checks (`promql/series`, `promql/counter`, `promql/vector_matching`, `query/cost`) and
   promruval's three live validators need the production TSDB of each rule's author; the
   missing-data ones among them (`promql/series`, `expressionSelectorsMatchesAnything`) report selectors that
   return nothing, i.e. total loss.
4. **Our policies are our choice.** The strict pint config (`keep = ["instance"]`, `keep_firing_for ≥ 10m`) is
   what a loss-aware operator could configure, not a default; another identity label set would change its counts.
5. **Grafana is documented, not executed per rule.** The NoData row uses a syntactic single-series-output
   heuristic plus the checker's M-vanish label, and the documented semantics confirmed live in RQ1. Grafana-managed
   rules are not in the corpus.
6. **Naive detector.** The identity label set (`instance`, `pod`, `node`) and the alert + dependencies scope are
   our choices; the definition is fixed in code but was not externally pre-registered. Variants are reported
   (alert only κ = 0.923; `instance` only κ = 0.889). The 5 + 5 examples follow a deterministic prominence order,
   not a random draw.
7. **Companion matching is syntactic.** Same-metric matching ignores label values except `job` (and matcher
   subsets in the strict row); job-agnostic `up` alerts count as covering; "same file" is inflated for
   awesome-prometheus-alerts, whose rules sit in one large file. Protections outside rule files (Alertmanager
   inhibition, dead-man's switches, external probes) are invisible.
8. **Replay scope.** The `keep_firing_for` replay uses the witnesses' minute-resolution synthetic timelines
   (K = 3 entities); it shows the mechanism (hold, then resolve), not production timing.

## 8. Files and reproduction (all under `baselines/`)

| Step | Command (cwd `baselines\`) | Output |
|---|---|---|
| Corpus | `python scripts\build_corpus.py` | `raw/corpus/union_rules.jsonl`, `raw/rulefiles/`, `raw/corpus/rulefiles.sha256` |
| pint (offline) | `pwsh scripts\run_pint_offline.ps1` (includes `python scripts\make_nofor.py`) | `raw/pint/{default,strict,fragile_nofor}.json` |
| pint (online, config-only) | `pwsh scripts\run_pint_online_empty.ps1` (local Prometheus on 127.0.0.1:19190, stopped afterwards) | `raw/pint/online_empty.json` |
| promtool | `python scripts\run_promtool.py` | `raw/promtool/check_rules.jsonl`, `summary.json` |
| promruval | `pwsh scripts\run_promruval.ps1` | `raw/promruval/all_offline.json` |
| Feature extractor | `go build` in `scripts\promql_features` (Go 1.27.2) | `promqlfeatures.exe` (hash in `raw/VERSIONS.txt`) |
| Analysis (§2–§5) | `python scripts\analyze_baselines.py` (~90 s; reuses all tool outputs) | `raw/naive/`, `raw/analysis/{per_rule.jsonl,results.json,TABLES.md,run.log}` |
| Top-10 witnesses | `python scripts\top10_witness_replay.py` | `raw/top10/witness_replay.jsonl` |
| `keep_firing_for` replay | `python scripts\protection_replay.py --workers 6 --kff 5m 10m` (~35 min) | `raw/protection_replay/{results_kff5m,results_kff10m}.jsonl`, `summary.json`; per-rule test dirs kept for the top 10 |

Tool documentation snapshots: `raw/docs/{pint,promruval,grafana}/`; tool binaries and checksums: `tools/`.
