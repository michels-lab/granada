param(
    [switch]$Run,
    [string]$OrcaRoot = "$env:USERPROFILE\Documents\MichelsLab\Orca",
    [string]$LabUrl = "http://100.69.41.77:11434"
)
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$engine = Join-Path $PSScriptRoot "granada.py"
$id = "self-" + (Get-Date -Format yyyyMMdd-HHmmss) + "-" + ([guid]::NewGuid().ToString("N").Substring(0,6))
$campaign = Join-Path $OrcaRoot "granada-self\$id"
$source = Join-Path $campaign "source"
$config = Join-Path $campaign "config.json"
$target = "tools/granada_dashboard_filters.js"
function Assert-Exit {
    if ($LASTEXITCODE -ne 0) { throw "Native command failed: $LASTEXITCODE" }
}
$oldUrl = $env:GRANADA_OLLAMA_URL
$oldModel = $env:GRANADA_OLLAMA_MODEL
$oldBytecode = $env:PYTHONDONTWRITEBYTECODE
try {
    Remove-Item Env:GRANADA_OLLAMA_URL -ErrorAction SilentlyContinue
    Remove-Item Env:GRANADA_OLLAMA_MODEL -ErrorAction SilentlyContinue
    $env:PYTHONDONTWRITEBYTECODE = "1"
    if (-not (Get-Command node -ErrorAction SilentlyContinue)) { throw "Node.js unavailable" }
    New-Item -ItemType Directory -Path $campaign -Force | Out-Null
    $base = git -C $root rev-parse HEAD
    Assert-Exit
    git clone --no-hardlinks --no-checkout -- $root $source
    Assert-Exit
    git -C $source checkout --detach $base
    Assert-Exit
    if (Test-Path (Join-Path $source $target)) { throw "Self task already exists in source; review before repeating" }
    $models = @(@{id="qwen3.5:4b"; local=$false; ram_mb=256})
    @{
        state_dir = (Join-Path $campaign "state")
        worktree_root = (Join-Path $campaign "jobs")
        engine = @{max_developers=1; attempt_limit=1; tick_seconds=3; session_timeout_seconds=240}
        repositories = @{"michels-lab/granada"=$source}
        providers = @(@{name="ollama-native"; enabled=$true; command=@("python"); base_url=$LabUrl;
            cost_model="free"; local=$false; cooldown_seconds=60; timeout_seconds=240; models=$models})
        github = @{publish="off"}
    } | ConvertTo-Json -Depth 10 | Set-Content $config -Encoding ASCII
    @{
        status="candidate-only"; base=$base; target=$target; verification="syntax-only"
    } | ConvertTo-Json | Set-Content (Join-Path $campaign "manifest.json") -Encoding ASCII
    python $engine --config $config enqueue --id $id --repository michels-lab/granada --title "Dashboard: task filtering module" --native-target $target --brief "Create a standalone pure JavaScript module for Granada Dashboard task filters. Provide filterTasks(tasks, filters) returning a new array, preserving ordering, matching repository and state exactly when provided, case-insensitive substring search across id,title,repository,model,provider and authorized targets, handling missing fields and no filters. Also provide summarizeStates(tasks) with counts for pending,running,done,blocked,failed,cancelled and total. Use CommonJS exports conditionally when available and a browser global GranadaDashboardFilters for later integration. No I/O, network, DOM access or external dependencies. Return complete source. Do not modify any other file." --verify "node --check tools/granada_dashboard_filters.js" --max-attempts 1
    Assert-Exit
    Write-Host "Self-development candidate prepared: $config" -ForegroundColor Cyan
    if (-not $Run) {
        Write-Host "Queued only. No inference started."
        return
    }
    $other = Get-CimInstance Win32_Process | Where-Object {
        ($_.Name -match '^(orca|opencode|agy|codex)(\.exe)? The operator must keep other
    # campaigns stopped and avoid starting a second engine during this run.
    Push-Location $PSScriptRoot
    try {
        python -B -c "import sys;from pathlib import Path;from granada_dashboard import discover,snapshot;root=Path(sys.argv[1]);active=[k for k in discover(root) if (lambda d: d.get('engine',{}).get('alive') or any(s.get('alive') for s in d.get('active',[])))(snapshot(root,k))];print('Active campaigns:',active);sys.exit(bool(active))" $OrcaRoot
        if ($LASTEXITCODE -ne 0) { throw "Another campaign is active or could not be inspected. Candidate remains queued." }
    } finally { Pop-Location }
    python $engine --config $config start --foreground --exit-when-idle --max-ticks 90
    Assert-Exit
    python $engine --config $config queue
    python $engine --config $config report --limit 20
    $raw = python $engine --config $config queue --json
    Assert-Exit
    $queue = $raw | ConvertFrom-Json
    if ($queue.counts.done -ne 1) { throw "Candidate not syntax verified; preserve evidence." }
    Write-Host "=== GRANADA SELF CANDIDATE SYNTAX CHECKED; REVIEW REQUIRED ===" -ForegroundColor Green
    Write-Host "No merge, commit, publication or replacement of active engine."
} finally {
    $env:GRANADA_OLLAMA_URL = $oldUrl
    $env:GRANADA_OLLAMA_MODEL = $oldModel
    $env:PYTHONDONTWRITEBYTECODE = $oldBytecode
}
) -or
        ($_.Name -match '^(python|pythonw|python3|py)\.exe The operator must keep other
    # campaigns stopped and avoid starting a second engine during this run.
    Push-Location $PSScriptRoot
    try {
        python -B -c "import sys;from pathlib import Path;from granada_dashboard import discover,snapshot;root=Path(sys.argv[1]);active=[k for k in discover(root) if (lambda d: d.get('engine',{}).get('alive') or any(s.get('alive') for s in d.get('active',[])))(snapshot(root,k))];print('Active campaigns:',active);sys.exit(bool(active))" $OrcaRoot
        if ($LASTEXITCODE -ne 0) { throw "Another campaign is active or could not be inspected. Candidate remains queued." }
    } finally { Pop-Location }
    python $engine --config $config start --foreground --exit-when-idle --max-ticks 90
    Assert-Exit
    python $engine --config $config queue
    python $engine --config $config report --limit 20
    $raw = python $engine --config $config queue --json
    Assert-Exit
    $queue = $raw | ConvertFrom-Json
    if ($queue.counts.done -ne 1) { throw "Candidate not syntax verified; preserve evidence." }
    Write-Host "=== GRANADA SELF CANDIDATE SYNTAX CHECKED; REVIEW REQUIRED ===" -ForegroundColor Green
    Write-Host "No merge, commit, publication or replacement of active engine."
} finally {
    $env:GRANADA_OLLAMA_URL = $oldUrl
    $env:GRANADA_OLLAMA_MODEL = $oldModel
    $env:PYTHONDONTWRITEBYTECODE = $oldBytecode
}
 -and
         $_.CommandLine -match '(?i)(granada\.py|granada_native_worker\.py)')
    }
    if ($other) {
        $other | Select-Object Name, ProcessId | Format-Table -AutoSize
        throw "Another worker or coordinator is present. Candidate remains queued."
    }
    # Best-effort check, not a distributed lock. The operator must keep other
    # campaigns stopped and avoid starting a second engine during this run.
    Push-Location $PSScriptRoot
    try {
        python -B -c "import sys;from pathlib import Path;from granada_dashboard import discover,snapshot;root=Path(sys.argv[1]);active=[k for k in discover(root) if (lambda d: d.get('engine',{}).get('alive') or any(s.get('alive') for s in d.get('active',[])))(snapshot(root,k))];print('Active campaigns:',active);sys.exit(bool(active))" $OrcaRoot
        if ($LASTEXITCODE -ne 0) { throw "Another campaign is active or could not be inspected. Candidate remains queued." }
    } finally { Pop-Location }
    python $engine --config $config start --foreground --exit-when-idle --max-ticks 90
    Assert-Exit
    python $engine --config $config queue
    python $engine --config $config report --limit 20
    $raw = python $engine --config $config queue --json
    Assert-Exit
    $queue = $raw | ConvertFrom-Json
    if ($queue.counts.done -ne 1) { throw "Candidate not syntax verified; preserve evidence." }
    Write-Host "=== GRANADA SELF CANDIDATE SYNTAX CHECKED; REVIEW REQUIRED ===" -ForegroundColor Green
    Write-Host "No merge, commit, publication or replacement of active engine."
} finally {
    $env:GRANADA_OLLAMA_URL = $oldUrl
    $env:GRANADA_OLLAMA_MODEL = $oldModel
    $env:PYTHONDONTWRITEBYTECODE = $oldBytecode
}
