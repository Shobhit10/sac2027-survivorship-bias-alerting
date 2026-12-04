# One-command reproduction of the RQ4 consumer demo (Windows, PowerShell, Python 3.12, no Docker, ports 19120-19139).
#   powershell -ExecutionPolicy Bypass -File replay\consumer_demo\run_demo.ps1            # venv + config + both runs + analysis
#   powershell -ExecutionPolicy Bypass -File replay\consumer_demo\run_demo.ps1 -Analyze   # re-run the analysis only
# Needs prometheus-3.15.0.windows-amd64 and alertmanager-0.28.1.windows-amd64 in $env:PS_TOOLS.
param([switch]$Analyze, [switch]$ConsumerCheck)
$ErrorActionPreference = 'Stop'
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$py = Join-Path $here '.venv\Scripts\python.exe'
if (-not (Test-Path $py)) {
    python -m venv (Join-Path $here '.venv')
    & $py -m pip install --quiet --upgrade pip
    & $py -m pip install --quiet -r (Join-Path $here 'requirements.lock.txt')
}
Push-Location (Join-Path $here 'scripts')
try {
    if ($Analyze) { & $py analyze.py }
    elseif ($ConsumerCheck) { & $py consumer_check.py }
    else {
        & $py consumer_check.py
        & $py driver.py all
    }
} finally { Pop-Location }
