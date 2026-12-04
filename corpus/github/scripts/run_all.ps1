# Rebuild the frozen GitHub corpus (Windows PowerShell). Never writes into ..\pilot or ..\pilot_mixins.
# Requires Python 3.12 + pyyaml, requests, promql-parser and an authenticated `gh` CLI (read-only API calls).
# NOTE: search results change over time; re-running search_frame.py today will not reproduce the frozen frame.
$ErrorActionPreference = 'Stop'
$env:PYTHONDONTWRITEBYTECODE = '1'
Set-Location (Split-Path -Parent $PSScriptRoot)
python -B scripts\search_frame.py          # code search over the pre-registered queries x size bins (resumable, ~10 req/min)
python -B scripts\repo_meta.py             # GraphQL repo metadata (stars, pushed_at, fork, archived, licence)
python -B scripts\select_and_fetch.py      # frame + exclusions 1-6 + raw downloads (blob-verified) -> frame_files.jsonl
python -B scripts\build_github.py          # exclusions 7-9, rules.jsonl, recording_rules.jsonl, dedup_report.md, sources.json
python -B scripts\analyze_github.py        # coverage.json/.md, rule_screen.jsonl, quick_structure.md
python -B scripts\combined_index3.py       # combined_union.jsonl + ..\COMBINED_INDEX.md (3-source union)
python -B scripts\write_manifest.py        # MANIFEST.sha256
python -B scripts\combined_index3.py       # refresh freeze-check column in COMBINED_INDEX.md (union file unchanged)
python -B scripts\write_manifest.py --check
