# Sampling frame — RQ3 GitHub corpus (pre-registered before collection)

Written 2026-10-12 before any rule file was collected. Only `total_count` probes (8 requests, listed at
the end) were made beforehand to size the design. Anything decided after collection is reported in
`README.md` under "Deviations", never edited into this file.

## Population and unit

- **Population:** files in public, non-fork, non-archived GitHub repositories, as indexed by GitHub's REST
  code search (`GET /search/code`; default branch only, files < 384 KB). Note: GitHub's index can lag behind repository HEADs.
- **Unit:** a file (repository + path + blob SHA), pinned to the commit SHA in the search hit's `html_url`
  (`/blob/<commit>/<path>`). Downloaded from `raw.githubusercontent.com/<repo>/<commit>/<path>`. A file is kept
  only if its bytes hash to the hit's git blob SHA.
- **Analysis unit:** an alerting rule (`alert:` + `expr:`) inside a rule group (a mapping with a `rules:` list),
  found anywhere in a YAML document. This covers plain rule files, PrometheusRule `spec.groups`, multi-document
  YAML, and YAML strings embedded in values (e.g. ConfigMap `data`).

## Search queries (exact strings; all via `gh api -X GET search/code -f q=<query> -f per_page=100 -f page=<p>`)

| id | query | probe total_count (2026-10-12) | pages per size bin |
|---|---|---:|---:|
| Q1 | `"kind: PrometheusRule" language:YAML` | 76,672 | 3 (head sample) |
| Q2 | `"alert:" "expr:" "groups:" language:YAML` | 108,288 | 3 (head sample) |
| Q3 | `filename:alerts.yml "expr:"` | 11,968 | up to 10 (all reachable) |
| Q4 | `filename:alerts.yaml "expr:"` | 5,568 | up to 10 |
| Q5 | `filename:rules.yml "alert:"` | 12,704 | up to 10 |
| Q6 | `extension:rules "alert:"` | 1,968 | up to 10 |
| R1 (reserve) | `filename:rules.yaml "alert:"` | 12,800 | up to 10 |
| R2 (reserve) | `"alert:" "expr:" "for:" language:YAML` | 109,312 | 3 |

Reserve queries R1, R2 run (in that order) **only** if Q1–Q6 end below the target (≥ 5,000 distinct alerting
rules after deduplication, defined below).

**Size partitioning.** Code search returns at most 1,000 results per query, so every query is run
once per fixed size bin, appending ` size:<lo>..<hi>`. The bins are in bytes and the same for every query:
`1..300, 301..600, 601..900, 901..1200, 1201..1500, 1501..1800, 1801..2100, 2101..2500, 2501..3000, 3001..3500,
3501..4000, 4001..5000, 5001..6000, 6001..7500, 7501..10000, 10001..13000, 13001..17000, 17001..25000,
25001..40000, 40001..70000, 70001..150000, 150001..450000` (22 bins). For each (query, bin), pages are fetched
in order until a page returns fewer than 100 items, the per-query page cap is reached, or page 10 (the API's
1,000-result ceiling) is reached. Results within a bin come in GitHub's "best match" order. So bins whose
`total_count` exceeds what we retrieve are head samples, not random samples. For every (query, bin) we record
`total_count`, `incomplete_results` and the number retrieved (`search_log.jsonl`).

**Pacing.** About 1 request per 6.5 s (code search allows 10/min). On connection resets, 403, 429 or 5xx we back
off exponentially (30, 60, 120, 240 s …), up to 6 attempts. Failed requests are logged and retried once at the
end.

## Frame and exclusions (applied in this order; each excluded file is counted by its first matching reason)

The frame is the union of all retrieved hits, de-duplicated by (repo, path).
1. `fork` — `repository.fork` is true in the hit, or `isFork` from repository metadata.
2. `archived` — repository `isArchived` (from GraphQL repository metadata).
3. `reference_repo` — the repo is a pilot/mixins source (`prometheus-operator/kube-prometheus`,
   `samber/awesome-prometheus-alerts`, `monitoring-mixins/website`) or an upstream mixin repo listed in
   `corpus/pilot_mixins/sources.json`.
4. `vendored_path` — a path segment in {`vendor`, `vendored`, `third_party`, `third-party`, `node_modules`,
   `.terraform`, `bower_components`}, or the path contains `kube-prometheus-stack/`, `kube-prometheus/manifests/`,
   `awesome-prometheus-alerts/`, or `charts/prometheus-operator/`.
5. `test_fixture` — a path segment in {`test`, `tests`, `testdata`, `test-data`, `test_data`, `fixtures`,
   `__fixtures__`, `__tests__`, `e2e`}, or a file name `test_*`/`*_test.y(a)ml`.
6. `per_repo_cap` — at most **10 files per repository**, chosen by ascending sha1(`repo|path`).
7. After download: `download_failed` (no file or blob-SHA mismatch); `yaml_error` (does not parse and has no
   template markers); `helm_templated` (Go/Jinja template markers `{{ … }}` that break YAML or appear inside an
   `expr`). Files are **trivially renderable** if, after deleting whole-line template directives and replacing
   inline `{{ … }}` outside `expr:` lines with a placeholder, the YAML parses and no `expr` contains `{{`. These are
   kept and flagged `helm_trivial_render`. Helm is never run.
8. `no_rules` — no rule group with an alerting or recording rule.
9. `vendored_content` — ≥ 80% of the file's alerting rules have a `lineage_key` or `expr_family_key` that is
   already in `corpus/pilot` or `corpus/pilot_mixins` (a copy of a reference source).

Rules in retained files whose `lineage_key` is already in pilot or pilot_mixins stay in `rules.jsonl` with a flag.
They are not counted as new distinct rules.

**Contingency (volume).** If more than 8,000 files remain after steps 1–6, files are processed in batches of
500 in ascending sha1(`repo|path`) order. Processing stops after the batch in which the target is met.
Otherwise all retained files are processed.

## Keys, deduplication and target

- `lineage_key`, `expr_family_key`, `rule_id` and all screens use the pilot code (`corpus/pilot/scripts`, imported
  unchanged).
- **Distinct alerting rules after deduplication:** the number of distinct `lineage_key`s among alerting rules in
  retained files, after removing keys already in pilot or pilot_mixins. Counted only for non-templated rules.
  Target **≥ 5,000**.
- Within-GitHub lineage clusters: the same `lineage_key` in ≥ 2 retained repositories (`lineage_cluster_size` =
  number of distinct repositories).

## Metadata per file

Repository `full_name`, path, blob SHA, commit SHA (from `html_url`), stars, `pushed_at`, `isFork`, `isArchived`,
licence SPDX id (GraphQL `licenseInfo.spdxId`; null = none detected), and which (query, bin) hits found it.

## Release policy

`raw/` keeps the downloaded files for verification only and is **not for redistribution** (licences vary;
many files have none). The releasable artefact is `rules.jsonl` (expressions + metadata + source URLs);
redistributing `annotations` text is subject to the source licence.

## Probe requests made before writing this frame

`total_count` probes for Q1–Q6, R1, R2 (per_page ≤ 2), one probe of `filename:alerts.yml "expr:" size:1001..2000`
(2,592; this motivated the narrower small-size bins), and probes testing query syntax/connectivity
(`PrometheusRule` variants). No hits from these probes are used.
