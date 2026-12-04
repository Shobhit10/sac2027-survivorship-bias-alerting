# Run pint's config-only online checks against a local, empty Prometheus 3.15.0 (127.0.0.1:19190).
# Usage (from baselines\):  pwsh scripts\run_pint_online_empty.ps1
$ErrorActionPreference = "Stop"
$base = Split-Path -Parent $PSScriptRoot
Set-Location $base
$prom = if ($env:PROMETHEUS) { $env:PROMETHEUS } else { "prometheus" }
$data = Join-Path $base "tools\_prom_empty_data"
if (Test-Path $data) { Remove-Item -Recurse -Force $data }
$p = Start-Process -FilePath $prom -ArgumentList @("--config.file=scripts/prometheus_empty.yml", "--storage.tsdb.path=$data",
    "--web.listen-address=127.0.0.1:19190", "--storage.tsdb.retention.time=15d") -PassThru -WindowStyle Hidden `
    -RedirectStandardError "raw\pint\online_empty.prometheus.log"
try {
    for ($i = 0; $i -lt 60; $i++) {
        try { if ((Invoke-WebRequest -UseBasicParsing http://127.0.0.1:19190/-/ready -TimeoutSec 2).StatusCode -eq 200) { break } } catch { Start-Sleep 1 }
    }
    (Invoke-WebRequest -UseBasicParsing http://127.0.0.1:19190/api/v1/status/buildinfo).Content | Out-File raw\pint\online_empty.buildinfo.json -Encoding utf8
    $checks = @("alerts/absent", "promql/rate", "promql/range_query", "promql/offset", "promql/features", "alerts/external_labels")
    $en = @(); foreach ($c in $checks) { $en += @("--enabled", $c) }
    & .\tools\pint\pint-windows-amd64.exe -c scripts/pint_online_empty.hcl --no-color --show-duplicates @en lint --min-severity=info --fail-on=fatal --json raw/pint/online_empty.json raw/rulefiles 2> raw\pint\online_empty.stderr.txt 1> raw\pint\online_empty.stdout.txt
    "pint exit=$LASTEXITCODE"
}
finally {
    Stop-Process -Id $p.Id
    Start-Sleep 2
    Remove-Item -Recurse -Force $data -ErrorAction SilentlyContinue
}
