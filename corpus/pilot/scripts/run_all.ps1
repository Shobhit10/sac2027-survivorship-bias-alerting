# Rebuild the frozen pilot corpus end to end (Windows PowerShell).
# Requires: Python 3.12, `pip install pyyaml requests promql-parser`, and an authenticated `gh` CLI
# (used only for read-only GET calls to the GitHub REST API).
$ErrorActionPreference = 'Stop'
$pilot = Split-Path -Parent $PSScriptRoot
Set-Location $pilot
python scripts\fetch_sources.py          # pins SHAs, downloads raw\, writes sources.json
python scripts\build_corpus.py           # rules.jsonl, recording_rules.jsonl, dedup_report.md, build_log.json
python scripts\analyze_corpus.py         # coverage.json/.md, quick_structure.md, rule_screen.jsonl
python scripts\make_manifest.py          # MANIFEST.sha256 (verify later: python scripts\make_manifest.py --check)
# Optional (NOT part of the frozen pilot): add source 3 into a separate directory
#   python scripts\fetch_sources.py --with-mixins-site --out <dir>; python scripts\build_corpus.py --out <dir>; python scripts\analyze_corpus.py --out <dir>
