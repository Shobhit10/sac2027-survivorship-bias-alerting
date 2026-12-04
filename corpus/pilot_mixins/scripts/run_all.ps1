# Rebuild the frozen pilot_mixins addition (Windows PowerShell). Never writes into ..\pilot\.
# Requires: Python 3.12, pyyaml, requests, promql-parser; authenticated `gh` CLI (read-only GET calls).
$ErrorActionPreference = 'Stop'
$env:PYTHONDONTWRITEBYTECODE = '1'      # importing ..\pilot\scripts must not create __pycache__ there
$here = Split-Path -Parent $PSScriptRoot
Set-Location $here
python -B scripts\fetch_mixins.py       # pin SHA via gh api, download raw\, sources.json (+ per-mixin upstream)
python -B scripts\build_mixins.py       # rules.jsonl, recording_rules.jsonl, build_log.json, dedup_report.md, pilot_overlap.jsonl
python -B scripts\analyze_mixins.py     # coverage.json/.md, rule_screen.jsonl, quick_structure.md (pilot analyzer, unchanged)
python -B scripts\combined_index.py     # combined_union.jsonl + ..\COMBINED_INDEX.md
python -B scripts\write_manifest.py     # MANIFEST.sha256 (pilot make_manifest.py, unchanged)
python -B scripts\combined_index.py     # refresh COMBINED_INDEX.md freeze-check column (combined_union.jsonl is identical)
python -B scripts\write_manifest.py --check
