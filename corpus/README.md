# Public alert-rule corpus

8,311 public Prometheus alerting rules (the union of three sources, after de-duplication) and their recording rules,
collected in October 2026 at pinned commits:

| Folder | Source | Rules | Pipeline |
|---|---|---:|---|
| `pilot/` | kube-prometheus and awesome-prometheus-alerts | 1,301 alerting, 96 recording | `pilot/scripts/fetch_sources.py`, `build_corpus.py`, `analyze_corpus.py` |
| `pilot_mixins/` | the monitoring mixins as published on monitoring-mixins/website | 828 alerting, 304 recording | `pilot_mixins/scripts/fetch_mixins.py`, `build_mixins.py`, `combined_index.py` |
| `github/` | 785 public GitHub repositories found by code search | 7,111 alerting, 1,210 recording | `github/scripts/search_frame.py`, `select_and_fetch.py`, `repo_meta.py`, `build_github.py`, `combined_index3.py` |

`github/combined_union.jsonl` marks the 8,311 rules kept in the union (`kept_in_union`); the checker results of the paper
are over these rules. `github/SAMPLING_FRAME.md` describes the code-search frame; each folder's `sources.json` and
`MANIFEST.sha256` record the pinned sources and the SHA-256 of every frozen file. `stats_clustered/` holds the
expression-family and repository-clustered bootstrap helpers used by the checker's corpus statistics.

## Licences and withheld text

The text of a rule is included only when its source licence permits redistribution (`LICENCES.md`,
`../THIRD_PARTY_NOTICES.md`). The other 6,043 rule records (no licence detected, `NOASSERTION`, or copyleft) are
included as provenance only: repository, commit SHA, path, group and rule index, git blob SHA-1, licence, with
`text_withheld: true` and `orig_line_sha256`. `WITHHELD_RULES.tsv.gz` lists them.

```
python corpus/unpack_corpus.py                        # *.jsonl.gz -> *.jsonl and a manifest check (seconds)
python corpus/refetch_corpus.py --corpus all          # restore the withheld text from the pinned commits (network;
                                                      # about 600 files from raw.githubusercontent.com, no token)
python corpus/refetch_corpus.py --corpus all --limit 5   # quick check (5 files per corpus)
```

`refetch_corpus.py` checks the git blob SHA-1 of every download, re-extracts the rules with the frozen corpus scripts and
restores each withheld line only if its SHA-256 equals `orig_line_sha256`; afterwards the files match their
`MANIFEST.sha256` entries. Source files that are no longer online (a repository deleted since October 2026) are
reported and their rules stay withheld; nothing is guessed. `unpack_corpus.py` reports `WITHHELD` for files that still
contain withheld records and `SUBSET` for `github/repo_meta.jsonl` (metadata of the 800 repositories in the corpus;
the manifest hash is that of the file for all screened repositories).

Re-running the collection itself (`*/scripts/run_all.ps1`) queries the GitHub API and today's repositories, so it gives
a different corpus; the scripts are included to document how the frozen corpus was built.
