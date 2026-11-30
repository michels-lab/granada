param(
    [string]$OrcaRoot = "$env:USERPROFILE\Documents\MichelsLab\Orca"
)
$ErrorActionPreference = "Stop"
$taskName = "Granada - revision local de la app"
$root = Split-Path -Parent $PSScriptRoot
$campaign = Join-Path $OrcaRoot "granada-self\self-20261128-222708-af791c"
$config = Join-Path $campaign "config.json"
$engine = Join-Path $PSScriptRoot "granada.py"
function Assert-Exit {
    if ($LASTEXITCODE -ne 0) { throw "Validation or recovery failed: $LASTEXITCODE. Do not retry automatically." }
}
function Assert-ReviewerDisabled {
    $task = Get-ScheduledTask -TaskName $taskName -TaskPath "\" -ErrorAction Stop
    if ($task.State -ne "Disabled") { throw "Scheduled reviewer must remain Disabled." }
    $busy = Get-CimInstance Win32_Process | Where-Object {
        $_.Name -match '^(python|pythonw|python3|py)\.exe$' -and
        $_.CommandLine -match '(?i)(granada\.py|granada_native_worker\.py|review_standalone_main\.py|granada_dashboard\.py)'
    }
    if ($busy) {
        $busy | Select-Object Name, ProcessId | Format-Table -AutoSize
        throw "Granada-related process still active. No launch."
    }
}
$old = @{}
$keys = @("GRANADA_OLLAMA_URL","GRANADA_OLLAMA_MODEL","GRANADA_RECOVERY_AUTHORIZED","GRANADA_RECOVERY_PROCESS_LOG","NODE_OPTIONS")
foreach ($key in $keys) {
    $old[$key] = [Environment]::GetEnvironmentVariable($key, "Process")
    [Environment]::SetEnvironmentVariable($key, $null, "Process")
}
try {
    Assert-ReviewerDisabled
    if (-not (Test-Path -LiteralPath $config -PathType Leaf)) { throw "Existing candidate not found." }
    if (-not (Get-Command node.exe -ErrorAction SilentlyContinue)) { throw "Node.js not found." }
    Write-Host "=== STATIC AND REGRESSION CHECKS (NO INFERENCE) ===" -ForegroundColor Cyan
    python -B $engine --help
    Assert-Exit
    foreach ($pattern in @("test_granada_quiet_process.py","test_granada_dashboard.py","test_granada_heartbeat_incident.py","test_granada_recovery.py")) {
        python -B -m unittest discover -s $PSScriptRoot -p $pattern -v
        Assert-Exit
    }
    Assert-ReviewerDisabled
    python -B (Join-Path $PSScriptRoot "granada_recovery_preflight.py") $OrcaRoot
    Assert-Exit
    $env:GRANADA_RECOVERY_AUTHORIZED = "1"
    Write-Host "=== ONE NATIVE QWEN CANDIDATE ===" -ForegroundColor Green
    python -B $engine --config $config start --recovery-once --foreground --exit-when-idle --max-ticks 90
    Assert-Exit
    python -B $engine --config $config queue
    Assert-Exit
    python -B $engine --config $config report --limit 20
    Assert-Exit
    Remove-Item Env:GRANADA_RECOVERY_AUTHORIZED -ErrorAction SilentlyContinue
    Assert-ReviewerDisabled
    Write-Host "=== READ-ONLY DASHBOARD ===" -ForegroundColor Green
    Write-Host "Open the printed localhost URL manually. Ctrl+C stops the dashboard."
    python -B (Join-Path $PSScriptRoot "granada_dashboard.py") --orca-root $OrcaRoot --port 8766 --no-browser
    Assert-Exit
}
finally {
    foreach ($key in $keys) {
        [Environment]::SetEnvironmentVariable($key, $old[$key], "Process")
    }
}
