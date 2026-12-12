# Development-only local observation; no agent launch, master mutation or production admission.
[CmdletBinding()]
param()
$ErrorActionPreference = "Stop"
$PSNativeCommandUseErrorActionPreference = $false
Set-StrictMode -Version Latest

$entry = Join-Path $PSScriptRoot "granada.py"
if (-not (Test-Path -LiteralPath $entry -PathType Leaf)) {
    throw "Granada CLI not found next to this script."
}
$python = Get-Command python -CommandType Application -ErrorAction Stop | Select-Object -First 1
if ([string]::IsNullOrWhiteSpace($env:LOCALAPPDATA)) {
    throw "LOCALAPPDATA is unavailable."
}
$directory = Join-Path $env:LOCALAPPDATA "GranadaLabDiagnostics"
if (-not (Test-Path -LiteralPath $directory)) {
    New-Item -ItemType Directory -Path $directory -ErrorAction Stop | Out-Null
}
$item = Get-Item -LiteralPath $directory -Force
if (-not $item.PSIsContainer -or ($item.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
    throw "Diagnostic directory is not a regular local directory."
}
$report = Join-Path $directory ("local-observer-" + [Guid]::NewGuid().ToString("N") + ".json")
Write-Host "`n===== GRANADA: LOCAL READ-ONLY OBSERVER =====" -ForegroundColor Cyan
& $python.Source -B $entry supervisor-local-diagnostics --output $report
$code = $LASTEXITCODE
if ($code -ne 2 -or -not (Test-Path -LiteralPath $report -PathType Leaf)) {
    throw "Local observation did not produce its expected diagnostic report (exit $code)."
}
Write-Host "`n===== INDEPENDENT OFFLINE REVIEW =====" -ForegroundColor Cyan
& $python.Source -B $entry supervisor-review-local $report
if ($LASTEXITCODE -ne 2) {
    throw "Offline review did not complete."
}
Write-Host "`nReport saved locally: $report" -ForegroundColor Cyan
Write-Host "Diagnostic completed. Production remains disabled; exit 2 is intentional." -ForegroundColor Yellow
