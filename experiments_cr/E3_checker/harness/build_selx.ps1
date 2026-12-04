# Builds selx for Windows (KATs, bundle preparation) and a static linux/amd64 binary (pod).
# Tool state (module cache, build cache, Go config) lives OUTSIDE the paper folder, in
# %TEMP%\sacx_go; the paper folder keeps only sources (main.go, go.mod, go.sum) and the binaries.
# GOPROXY: the user's existing module download cache read-only (file://) first, then
# proxy.golang.org; every module is verified against go.sum / sum.golang.org.
$ErrorActionPreference = "Stop"
$here  = Join-Path (Split-Path -Parent $MyInvocation.MyCommand.Path) "selx"
$goexe = $env:E3_GO
if (-not $goexe) { $goexe = Join-Path $PSScriptRoot "..\..\..\..\..\tools\go1.27.2\go\bin\go.exe" }  # phd-workspace\tools
$G = Join-Path $env:TEMP "sacx_go"
New-Item -ItemType Directory -Force $G, "$G\appdata\Roaming", "$G\appdata\Local" | Out-Null

$env:GOTOOLCHAIN  = "local"
$env:GOPATH       = $G
$env:GOMODCACHE   = "$G\pkg\mod"
$env:GOCACHE      = "$G\gocache"
$env:GOFLAGS      = "-modcacherw"
$env:APPDATA      = "$G\appdata\Roaming"   # keeps Go's config/telemetry files out of the profile
$env:LOCALAPPDATA = "$G\appdata\Local"
$userCache = "$env:USERPROFILE\go\pkg\mod\cache\download"
if (Test-Path $userCache) {
  $env:GOPROXY = "file:///" + ($userCache -replace '\\','/') + ",https://proxy.golang.org"
} else {
  $env:GOPROXY = "https://proxy.golang.org"
}

Push-Location $here
try {
  & $goexe version
  if (-not (Test-Path "$here\go.mod")) {
    & $goexe mod init e3/selx
    & $goexe get github.com/prometheus/prometheus@v0.315.0
    & $goexe mod tidy
  }
  $env:CGO_ENABLED = "0"
  $env:GOOS = "windows"; $env:GOARCH = "amd64"
  & $goexe build -p 2 -trimpath -ldflags "-s -w" -o selx.exe .
  if ($LASTEXITCODE -ne 0) { throw "windows build failed" }
  $env:GOOS = "linux"; $env:GOARCH = "amd64"
  & $goexe build -p 2 -trimpath -ldflags "-s -w" -o selx-linux-amd64 .
  if ($LASTEXITCODE -ne 0) { throw "linux build failed" }
  Remove-Item Env:GOOS; Remove-Item Env:GOARCH
  & $goexe list -m github.com/prometheus/prometheus
  Get-FileHash go.sum, selx.exe, selx-linux-amd64 -Algorithm SHA256 |
    ForEach-Object { "{0}  {1}  {2} bytes" -f $_.Hash.ToLower(), (Split-Path -Leaf $_.Path), (Get-Item $_.Path).Length }
} finally {
  Pop-Location
}

