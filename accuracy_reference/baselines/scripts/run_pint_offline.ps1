# Reproduce the three OFFLINE pint 0.89.2 runs whose outputs are in raw\pint\ (default, strict, fragile_nofor).
# These are the exact command lines of the finished runs (13 Oct 2026, ~11:50-06:49 UTC), as recorded in the
# run logs raw\pint\*.stderr.txt (config path, input path, entries=8674, workers=10, online=false) and the
# effective configs raw\pint\config_*_effective.txt. The analysis REUSES the outputs; nothing needs re-running.
# Usage (from baselines\):  pwsh scripts\run_pint_offline.ps1
$ErrorActionPreference = "Stop"
$base = Split-Path -Parent $PSScriptRoot
Set-Location $base
$pint = ".\tools\pint\pint-windows-amd64.exe"   # pint 0.89.2 (revision 226fe830), sha256 of the release tarball in tools\pint_checksums.txt

# 1) default configuration (no prometheus blocks => every offline check that is enabled by default)
& $pint -c scripts/pint_default.hcl config 2> raw\pint\config_default_effective.txt
& $pint -c scripts/pint_default.hcl --no-color --show-duplicates lint --min-severity=info --fail-on=fatal `
    --json raw/pint/default.json raw/rulefiles 2> raw\pint\default.stderr.txt 1> raw\pint\default.stdout.txt

# 2) loss-oriented strict policy (default checks + promql/aggregate keep=[instance] + rule/for keep_firing_for>=10m)
& $pint -c scripts/pint_strict.hcl config 2> raw\pint\config_strict_effective.txt
& $pint -c scripts/pint_strict.hcl --no-color --show-duplicates lint --min-severity=info --fail-on=fatal `
    --json raw/pint/strict.json raw/rulefiles 2> raw\pint\strict.stderr.txt 1> raw\pint\strict.stdout.txt

# 3) promql/fragile only, on the same rules with `for` removed (scripts\make_nofor.py): the structural upper bound
#    of the partial-data branch, which pint skips whenever `for > 0`
python scripts\make_nofor.py
& $pint -c scripts/pint_default.hcl --no-color --show-duplicates --enabled promql/fragile lint --min-severity=info `
    --fail-on=fatal --json raw/pint/fragile_nofor.json raw/rulefiles_nofor 2> raw\pint\fragile_nofor.stderr.txt `
    1> raw\pint\fragile_nofor.stdout.txt

# 4) the online, config-only checks against a local empty Prometheus: scripts\run_pint_online_empty.ps1
