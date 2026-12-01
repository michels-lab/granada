param(
    [string]$OrcaRoot = "$env:USERPROFILE\Documents\MichelsLab\Orca",
    [switch]$FoamLens,
    [switch]$LabLocal
)
$ErrorActionPreference = "Stop"
$taskName = "Granada - revision local de la app"
$root = Split-Path -Parent $PSScriptRoot
$id = "self-" + (Get-Date -Format yyyyMMdd-HHmmss) + "-" + ([guid]::NewGuid().ToString("N").Substring(0,6))
$campaign = Join-Path $OrcaRoot "granada-self\$id"
$config = Join-Path $campaign "config.json"
$engine = Join-Path $PSScriptRoot "granada.py"
function Assert-Exit {
    if ($LASTEXITCODE -ne 0) { throw "Validation or recovery failed: $LASTEXITCODE. Do not retry automatically." }
}
function Test-ReadOnlyGranadaQuery([string]$CommandLine) {
    # Only exact, known read-only CLI forms. Never exempt a start, worker,
    # unknown command, or report with a publication flag.
    return $CommandLine -match '^\s*(?:"[^"]+\.exe"|[^\s"]+\.exe)\s+(?:-B\s+)?(?:"[^"]*\\granada\.py"|[^\s"]*\\granada\.py)\s+(?:(?:--root|--config)\s+(?:"[^"]+"|[^\s"]+)\s+|--json\s+)*(?:status|queue|report(?:\s+--limit\s+[0-9]+)?)\s*$'
}
function Test-LiveProcess($Entry) {
    $proc = Get-Process -Id $Entry.ProcessId -ErrorAction SilentlyContinue
    if (-not $proc) { return $false }
    try {
        # A WMI record can outlive execution while a process handle is held.
        return (-not $proc.WaitForExit(0))
    }
    catch {
        # Unknown liveness is not permission to start another worker.
        return $true
    }
    finally {
        $proc.Dispose()
    }
}
function Assert-ReviewerDisabled {
    if (Get-Process Orca -ErrorAction SilentlyContinue) { throw "Close Orca before starting Granada; keep it closed throughout recovery." }
    if ($LabLocal) {
        # A fresh lab installation does not have the old reviewer task.
        $task = Get-ScheduledTask -ErrorAction Stop | Where-Object {
            $_.TaskName -eq $taskName
        }
        if ($task | Where-Object { $_.State -ne "Disabled" }) {
            throw "Scheduled reviewer must remain Disabled."
        }
    } else {
        $task = Get-ScheduledTask -TaskName $taskName -TaskPath "\" -ErrorAction Stop
        if ($task.State -ne "Disabled") { throw "Scheduled reviewer must remain Disabled." }
    }
    $busy = Get-CimInstance Win32_Process | Where-Object {
        $_.Name -match '^(python|pythonw|python3|py)\.exe$' -and
        $_.CommandLine -match '(?i)(granada\.py|granada_native_worker\.py|review_standalone_main\.py)' -and
        (Test-LiveProcess $_) -and
        (-not (Test-ReadOnlyGranadaQuery $_.CommandLine))
    }
    if ($busy) {
        $busy | Select-Object Name, ProcessId, ParentProcessId, CreationDate | Format-Table -AutoSize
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
    $freeMb = [math]::Floor((Get-CimInstance Win32_OperatingSystem).FreePhysicalMemory / 1024)
    if ($LabLocal) {
        if (-not $FoamLens) { throw "LabLocal requires FoamLens." }
        if (-not (Get-NetIPAddress -AddressFamily IPv4 -IPAddress "100.69.41.77" -ErrorAction SilentlyContinue)) {
            throw "Lab Tailscale IP not assigned on this machine."
        }
        if ($freeMb -lt 7680) { throw "Local inference needs at least 7680 MB free. Current: $freeMb MB. Close unused apps, not simulations." }
        $localUrl = "http://127.0.0.1:11434"
        try { $null = Invoke-RestMethod "$localUrl/api/tags" -TimeoutSec 5 }
        catch { $localUrl = "http://100.69.41.77:11434"; $null = Invoke-RestMethod "$localUrl/api/tags" -TimeoutSec 5 }
        $loaded = Invoke-RestMethod "$localUrl/api/ps" -TimeoutSec 5
        if ($loaded.models.Count -gt 0) { throw "Ollama already has a loaded model. No duplicate local inference." }
        Write-Host "Lab coordinator + local Ollama: $localUrl; $freeMb MB free" -ForegroundColor Green
    } elseif ($freeMb -lt 1024) { throw "Free RAM $freeMb MB; at least 1024 MB needed to prepare campaign. Close unused apps, never terminate simulations." }
    if (-not (Get-Command node.exe -ErrorAction SilentlyContinue)) { throw "Node.js not found." }
    Write-Host "=== STATIC AND REGRESSION CHECKS (NO INFERENCE) ===" -ForegroundColor Cyan
    python -B $engine --help
    Assert-Exit
    foreach ($pattern in @("test_granada_quiet_process.py","test_granada_dashboard.py","test_granada_heartbeat_incident.py","test_granada_recovery.py")) {
        python -B -m unittest discover -s $PSScriptRoot -p $pattern -v
        Assert-Exit
    }
    Assert-ReviewerDisabled
    if ($FoamLens) {
        Write-Host "=== PHOTO VERIFIER SELF-TEST (NO INFERENCE) ===" -ForegroundColor Cyan
        python -B (Join-Path $PSScriptRoot "granada_photo_validation.py")
        Assert-Exit
    }
    python -B (Join-Path $PSScriptRoot "granada_recovery_preflight.py") $OrcaRoot
    Assert-Exit
    Write-Host "=== FRESH ISOLATED CANDIDATE ===" -ForegroundColor Cyan
    $source = Join-Path $campaign "source"
    New-Item -ItemType Directory -Path $campaign -ErrorAction Stop | Out-Null
    if ($FoamLens) {
        $base = "a81c411f49df06f9375e83bce9b3fbdadba938df"
        git -c core.hooksPath=NUL -c core.fsmonitor=false -c maintenance.auto=false clone --no-checkout --single-branch --branch main -- https://github.com/michels-lab/FoamLens.git $source
        Assert-Exit
        git -C $source -c core.hooksPath=NUL -c core.fsmonitor=false checkout --detach $base
        Assert-Exit
        if ($LabLocal) {
            python -B (Join-Path $PSScriptRoot "prepare_granada_recovery.py") $campaign --foamlens --lab-local
        } else {
            python -B (Join-Path $PSScriptRoot "prepare_granada_recovery.py") $campaign --foamlens
        }
        Assert-Exit
    } else {
        $base = git -C $root rev-parse HEAD
        Assert-Exit
        git clone --no-hardlinks --no-checkout -- $root $source
        Assert-Exit
        git -C $source checkout --detach $base
        Assert-Exit
        python -B (Join-Path $PSScriptRoot "prepare_granada_recovery.py") $campaign
        Assert-Exit
    }
    Assert-ReviewerDisabled
    $env:GRANADA_RECOVERY_AUTHORIZED = "1"
    if ($FoamLens) { Write-Host "=== FOAMLENS HD ANNOTATION CANDIDATE ===" -ForegroundColor Green }
    else { Write-Host "=== THREE SEQUENTIAL NATIVE QWEN TASKS ===" -ForegroundColor Green }
    Write-Host "Campaign: $id. Select it in the existing dashboard to monitor live."
    $traceId = "GranadaRecovery-" + $id
    Register-WmiEvent -Class Win32_ProcessStartTrace -SourceIdentifier $traceId -ErrorAction Stop | Out-Null
    try {
        python -B $engine --config $config start --recovery-once --foreground --exit-when-idle --max-ticks 360
        $runCode = $LASTEXITCODE
    }
    finally {
        Unregister-Event -SourceIdentifier $traceId -ErrorAction SilentlyContinue
        Get-Event -SourceIdentifier $traceId -ErrorAction SilentlyContinue | ForEach-Object {
            $p = $_.SourceEventArgs.NewEvent
            if ($p.ProcessName -match '^(git.*|pythonw?|conhost|cmd|sh|bash|node|orca|codex|agy)\.exe$') {
                [PSCustomObject]@{ at = $_.TimeGenerated.ToString("o"); name = $p.ProcessName; pid = $p.ProcessID; parent = $p.ParentProcessID } |
                    ConvertTo-Json -Compress | Add-Content -LiteralPath (Join-Path $campaign "windows-processes.jsonl") -Encoding UTF8
            }
        }
        Remove-Event -SourceIdentifier $traceId -ErrorAction SilentlyContinue
    }
    python -B $engine --config $config queue
    Assert-Exit
    python -B $engine --config $config report --limit 20
    Assert-Exit
    if ($runCode -ne 0) { throw "Candidate blocked or failed; details above. History preserved; do not retry automatically." }
    Remove-Item Env:GRANADA_RECOVERY_AUTHORIZED -ErrorAction SilentlyContinue
    Assert-ReviewerDisabled
    $dashboard = Get-CimInstance Win32_Process | Where-Object {
        $_.Name -match '^pythonw?\.exe$' -and $_.CommandLine -match '(?i)granada_dashboard\.py'
    }
    if ($dashboard) { Write-Host "Existing read-only dashboard preserved." -ForegroundColor Green; return }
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
