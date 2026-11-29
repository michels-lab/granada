param(
    [string]$LabUrl = "http://100.69.41.77:11434",
    [string]$Model = "qwen3.5:4b",
    [string]$FallbackModel = "deepseek-coder:6.7b",
    [string]$CampaignRoot = "$env:USERPROFILE\Documents\MichelsLab\Orca\real-candidates"
)
$ErrorActionPreference = "Stop"
$engine = Join-Path $PSScriptRoot "granada.py"
$id = "real-" + (Get-Date -Format yyyyMMdd-HHmmss) + "-" + ([guid]::NewGuid().ToString("N").Substring(0,6))
$run = Join-Path $CampaignRoot $id
$config = Join-Path $run "config.json"
$jobs = Join-Path $run "jobs"
function Assert-Exit {
    if ($LASTEXITCODE -ne 0) { throw "Native command failed: $LASTEXITCODE" }
}
$oldUrl = $env:GRANADA_OLLAMA_URL
$oldModel = $env:GRANADA_OLLAMA_MODEL
$oldBytecode = $env:PYTHONDONTWRITEBYTECODE
$oldLfs = $env:GIT_LFS_SKIP_SMUDGE
try {
    Remove-Item Env:GRANADA_OLLAMA_URL -ErrorAction SilentlyContinue
    Remove-Item Env:GRANADA_OLLAMA_MODEL -ErrorAction SilentlyContinue
    $env:PYTHONDONTWRITEBYTECODE = "1"
    $env:GIT_LFS_SKIP_SMUDGE = "1"
    if (-not (Get-Command node -ErrorAction SilentlyContinue)) { throw "Node.js unavailable" }
    New-Item -ItemType Directory -Path $run | Out-Null
    $foamlens = Join-Path $run "FoamLens"
    $life = Join-Path $run "michel-s-life"
    Write-Host "=== READ-ONLY REMOTE CHECKOUTS ===" -ForegroundColor Cyan
    git clone --depth 1 --single-branch --branch main https://github.com/michels-lab/FoamLens.git $foamlens
    Assert-Exit
    git clone --depth 1 --single-branch --branch main https://github.com/michels-lab/michel-s-life.git $life
    Assert-Exit
    $foamBase = git -C $foamlens rev-parse HEAD
    Assert-Exit
    $lifeBase = git -C $life rev-parse HEAD
    Assert-Exit
    $foamTarget = "desktop/tests/granada-hd-png-check.cjs"
    $lifeTarget = "tools/render_store_manifest.py"
    if (Test-Path (Join-Path $foamlens $foamTarget)) { throw "FoamLens target already exists" }
    if (-not (Test-Path (Join-Path $foamlens "desktop/tests"))) { throw "FoamLens layout changed" }
    if (-not (Test-Path (Join-Path $life $lifeTarget))) { throw "Michel's Life layout changed" }
    if ((Get-Item (Join-Path $life $lifeTarget)).Length -gt 6000) { throw "Michel's Life target exceeds context limit" }
    $available = @((Invoke-RestMethod "$LabUrl/api/tags" -TimeoutSec 15).models.name)
    if ($Model -notin $available) { throw "Primary model not installed" }
    $modelSpecs = @(@{id = $Model; local = $false; ram_mb = 256})
    if ($FallbackModel -and $FallbackModel -ne $Model -and $FallbackModel -in $available) {
        $modelSpecs += @{id = $FallbackModel; local = $false; ram_mb = 256}
    }
    @{
        state_dir = (Join-Path $run "state")
        worktree_root = $jobs
        engine = @{ max_developers = 1 }
        repositories = @{ "michels-lab/FoamLens" = $foamlens; "michels-lab/michel-s-life" = $life }
        providers = @(@{
            name = "ollama-native"; enabled = $true; command = @("python")
            base_url = $LabUrl; cost_model = "free"; local = $false
            cooldown_seconds = 60; timeout_seconds = 240; models = $modelSpecs
        })
        github = @{publish = "off"}
    } | ConvertTo-Json -Depth 15 | Set-Content $config -Encoding ASCII
    @{
        status = "candidate-only"; verification = "syntax-only"
        bases = @{FoamLens = $foamBase; "michel-s-life" = $lifeBase}
        targets = @{FoamLens = $foamTarget; "michel-s-life" = $lifeTarget}
    } | ConvertTo-Json -Depth 5 | Set-Content (Join-Path $run "manifest.json") -Encoding ASCII
    $raw = python $engine --config $config probe --provider ollama-native --json
    Assert-Exit
    $probe = $raw | ConvertFrom-Json
    if (-not ($probe.results | Where-Object {$_.state -eq "ready"})) { throw "Ollama not ready" }
    $foamId = "$id-foamlens"
    $lifeId = "$id-life"
    Write-Host "=== ENQUEUE REAL REPOSITORY CANDIDATES ===" -ForegroundColor Cyan
    python $engine --config $config enqueue --id $foamId --repository michels-lab/FoamLens --native-target $foamTarget --brief "Create a standalone CommonJS helper for FoamLens HD photo regression checks. Export readPngDimensions(buffer) using module.exports. Validate Buffer, 8-byte PNG signature, first chunk length 13 and IHDR type, full IHDR bytes including CRC field, positive width and height within PNG 31-bit limits. Return width and height as an object. Throw Error for malformed input. No filesystem, network, UI, dependencies or side effects. Do not claim full PNG integrity or change production capture code. Complete JS source only." --verify "node --check desktop/tests/granada-hd-png-check.cjs" --max-attempts 2
    Assert-Exit
    python $engine --config $config enqueue --id $lifeId --repository michels-lab/michel-s-life --native-target $lifeTarget --native-edit --brief "Fix normalize_version only: reject empty dot-separated components, repeated prefix, non-ASCII digits and malformed versions rather than silently dropping components. Accept optional single lowercase v prefix, 3 or 4 ASCII decimal components, surrounding whitespace and each component 0..65535; normalize 3 components to 4 with trailing zero. Preserve existing SystemExit behavior and all other manifest rendering code unchanged. Return complete Python file." --verify "python -B -m ast tools/render_store_manifest.py" --max-attempts 2
    Assert-Exit
    python $engine --config $config start --foreground --exit-when-idle --max-ticks 360
    Assert-Exit
    python $engine --config $config queue
    python $engine --config $config report --limit 30
    $raw = python $engine --config $config queue --json
    Assert-Exit
    $queue = $raw | ConvertFrom-Json
    $foamJob = Join-Path $jobs "FoamLens\$foamId"
    $lifeJob = Join-Path $jobs "michel-s-life\$lifeId"
    foreach ($job in @($foamJob, $lifeJob)) {
        if (Test-Path $job) {
            Write-Host "=== CANDIDATE: $job ==="
            git --no-pager -C $job status --short
            Assert-Exit
            git --no-pager -C $job diff HEAD
            Assert-Exit
        }
    }
    if (Test-Path (Join-Path $foamJob $foamTarget)) {
        Get-Content (Join-Path $foamJob $foamTarget)
    }
    Write-Host "Evidence: $run"
    if ($queue.counts.done -ne 2) { throw "Not all candidates passed syntax checks; preserve worktrees for review." }
    Write-Host "=== TWO REAL REPOSITORY CANDIDATES: SYNTAX CHECKED, REVIEW REQUIRED ===" -ForegroundColor Green
    Write-Host "No generated application code was executed by verification. No commit, push, merge or release."
} finally {
    $env:GRANADA_OLLAMA_URL = $oldUrl
    $env:GRANADA_OLLAMA_MODEL = $oldModel
    $env:PYTHONDONTWRITEBYTECODE = $oldBytecode
    $env:GIT_LFS_SKIP_SMUDGE = $oldLfs
}
