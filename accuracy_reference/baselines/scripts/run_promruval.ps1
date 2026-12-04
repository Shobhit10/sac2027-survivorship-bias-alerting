# Reproduce the promruval 3.13.0 run whose output is raw\promruval\all_offline.json (13 Oct 2026, 06:42 UTC).
# Command line as recorded by the run log raw\promruval\all_offline.stderr.txt (files raw\rulefiles\<c>\*.yml,
# progress n/8311) and the JSON header (8,311 files, validation rules = scripts\promruval_all_offline.yaml).
# Usage (from baselines\):  pwsh scripts\run_promruval.ps1
$ErrorActionPreference = "Stop"
$base = Split-Path -Parent $PSScriptRoot
Set-Location $base
$pr = ".\tools\promruval\promruval.exe"   # promruval 3.13.0 (commit 5aa3169c), windows_amd64 release tarball
& $pr validate -c scripts/promruval_all_offline.yaml -o json "raw/rulefiles/**/*.yml" `
    1> raw\promruval\all_offline.json 2> raw\promruval\all_offline.stderr.txt
"promruval exit=$LASTEXITCODE (non-zero = some rule failed a validation)"
