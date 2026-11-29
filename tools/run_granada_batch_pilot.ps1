param(
    [string]$LabUrl = "http://100.69.41.77:11434",
    [string]$Model = "qwen3.5:4b",
    [string]$FallbackModel = "deepseek-coder:6.7b",
    [string]$PilotRoot = "$env:USERPROFILE\Documents\MichelsLab\Orca\pilot-20261127-110052"
)
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$engine = Join-Path $PSScriptRoot "granada.py"
$id = "batch-" + (Get-Date -Format yyyyMMdd-HHmmss) + "-" + ([guid]::NewGuid().ToString("N").Substring(0,6))
$source = Join-Path $PilotRoot "$id-source"
$config = Join-Path $PilotRoot "$id-config.json"
$jobs = Join-Path $PilotRoot "$id-jobs"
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
    Write-Host "=== REGRESSION TESTS ===" -ForegroundColor Cyan
    Push-Location $root
    try {
        python -B -m unittest discover -s tools -p "test_granada_engine.py" -v
        Assert-Exit
        python -B -m unittest discover -s tools -p "test_granada_native_worker.py" -v
        Assert-Exit
    } finally { Pop-Location }
    if (-not (Get-Command node -ErrorAction SilentlyContinue)) { throw "Node.js not available on the coordinator PATH" }
    New-Item -ItemType Directory -Path (Join-Path $source "src") -Force | Out-Null
    git -C $source init
    Assert-Exit
    @'
export function weightedTotal(values) {
    return values.reduce((a, b) => a + b, 0);
}
'@ | Set-Content "$source\src\stats.mjs" -Encoding ASCII
    @'
export const rules = {scale: 1, emptyError: "wrong error"};
'@ | Set-Content "$source\src\rules.mjs" -Encoding ASCII
    @'
import test from "node:test";
import assert from "node:assert/strict";
import { rules } from "./src/rules.mjs";
import { weightedTotal } from "./src/stats.mjs";

test("normal", () => assert.equal(weightedTotal([2, 4]), 42));
test("negative", () => assert.equal(weightedTotal([-3, 1]), -14));
test("empty", () => assert.throws(() => weightedTotal([]), {message: "values required"}));
test("configuration", () => {
    assert.equal(rules.scale, 7);
    assert.equal(rules.emptyError, "values required");
});
test("dynamic scale", () => {
    const old = rules.scale;
    try {
        rules.scale = 3;
        assert.equal(weightedTotal([2, 4]), 18);
    } finally {
        rules.scale = old;
    }
});
'@ | Set-Content "$source\test_stats.mjs" -Encoding ASCII
    git -C $source add src/stats.mjs src/rules.mjs test_stats.mjs
    Assert-Exit
    git -C $source -c user.name="Granada Pilot" -c user.email="pilot@example.invalid" commit -m "Initialize two-file JavaScript repair fixture"
    Assert-Exit
    $base = git -C $source rev-parse HEAD
    Assert-Exit
    $available = @((Invoke-RestMethod "$LabUrl/api/tags").models.name)
    if ($Model -notin $available) { throw "Primary model not installed: $Model" }
    $modelSpecs = @(@{id = $Model; local = $false; ram_mb = 256})
    if ($FallbackModel -and $FallbackModel -ne $Model -and $FallbackModel -in $available) {
        $modelSpecs += @{id = $FallbackModel; local = $false; ram_mb = 256}
    }
    Write-Host ("Models: " + (($modelSpecs | ForEach-Object {$_.id}) -join ", "))
    @{
        state_dir = (Join-Path $PilotRoot "$id-state")
        worktree_root = $jobs
        engine = @{ max_developers = 1 }
        repositories = @{ "pilot/Demo" = $source }
        providers = @(@{
            name = "ollama-native"; enabled = $true; command = @("python")
            base_url = $LabUrl; cost_model = "free"; local = $false
            cooldown_seconds = 60; timeout_seconds = 240
            models = $modelSpecs
        })
        github = @{publish = "off"}
    } | ConvertTo-Json -Depth 15 | Set-Content $config -Encoding ASCII
    $raw = python $engine --config $config probe --provider ollama-native --json
    Assert-Exit
    $probe = $raw | ConvertFrom-Json
    if (-not ($probe.results | Where-Object {$_.state -eq "ready"})) { throw "Ollama not ready" }
    Write-Host "=== COORDINATED MULTI-FILE REPAIR ===" -ForegroundColor Cyan
    python $engine --config $config enqueue --id $id --repository pilot/Demo --native-target src/stats.mjs --native-extra-target src/rules.mjs --native-edit --context test_stats.mjs --brief "Repair BOTH existing JavaScript files to pass the read-only tests. In rules.mjs set rules.scale to 7 and rules.emptyError to values required. In stats.mjs import rules from ./rules.mjs, preserve weightedTotal named export, multiply the sum by the current rules.scale, and throw Error with rules.emptyError for empty input. Return both complete modules in the requested JSON manifest." --verify "node --test test_stats.mjs" --max-attempts 3
    Assert-Exit
    python $engine --config $config start --foreground --exit-when-idle --max-ticks 300
    Assert-Exit
    python $engine --config $config queue
    python $engine --config $config report --limit 20
    $raw = python $engine --config $config queue --json
    Assert-Exit
    $queue = $raw | ConvertFrom-Json
    $job = Join-Path $jobs "Demo\$id"
    if (Test-Path "$job\src\stats.mjs") {
        git --no-pager -C $job diff $base -- src/stats.mjs src/rules.mjs
        Assert-Exit
        git -C $job diff --exit-code $base -- test_stats.mjs
        Assert-Exit
        $changed = @(git -C $job status --porcelain --untracked-files=all)
        Assert-Exit
        $changed | Write-Host
        if ($changed.Count -ne 2 -or " M src/stats.mjs" -notin $changed -or " M src/rules.mjs" -notin $changed) { throw "Unexpected file changes" }
    }
    if ($queue.counts.done -ne 1) { throw "Pilot not verified. See $config and progress ledger." }
    Push-Location $job
    try {
        node --test test_stats.mjs
        Assert-Exit
    } finally { Pop-Location }
    Write-Host "=== MULTI-FILE PILOT VERIFIED ===" -ForegroundColor Green
    Write-Host "Evidence: $config"
} finally {
    $env:GRANADA_OLLAMA_URL = $oldUrl
    $env:GRANADA_OLLAMA_MODEL = $oldModel
    $env:PYTHONDONTWRITEBYTECODE = $oldBytecode
}
