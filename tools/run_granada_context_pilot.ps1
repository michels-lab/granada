param(
    [string]$LabUrl = "http://100.69.41.77:11434",
    [string]$Model = "qwen3.5:4b",
    [string]$FallbackModel = "deepseek-coder:6.7b",
    [string]$PilotRoot = "$env:USERPROFILE\Documents\MichelsLab\Orca\pilot-20261127-110052"
)
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$engine = Join-Path $PSScriptRoot "granada.py"
$id = "context-" + (Get-Date -Format yyyyMMdd-HHmmss) + "-" + ([guid]::NewGuid().ToString("N").Substring(0,6))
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
    New-Item -ItemType Directory -Path $source -Force | Out-Null
    git -C $source init
    Assert-Exit
    @'
def weighted_total(values):
    return sum(values)
'@ | Set-Content "$source\stats.py" -Encoding ASCII
    @'
SCALE = 7
EMPTY_ERROR = "values required"
'@ | Set-Content "$source\rules.py" -Encoding ASCII
    @'
import unittest
import rules
from stats import weighted_total

class TestStats(unittest.TestCase):
    def test_normal(self):
        self.assertEqual(weighted_total([2, 4]), 42)
    def test_negative(self):
        self.assertEqual(weighted_total([-3, 1]), -14)
    def test_empty(self):
        with self.assertRaisesRegex(ValueError, "^values required$"):
            weighted_total([])
    def test_dynamic_scale(self):
        old = rules.SCALE
        try:
            rules.SCALE = 3
            self.assertEqual(weighted_total([2, 4]), 18)
        finally:
            rules.SCALE = old
if __name__ == "__main__":
    unittest.main()
'@ | Set-Content "$source\test_stats.py" -Encoding ASCII
    git -C $source add stats.py rules.py test_stats.py
    Assert-Exit
    git -C $source -c user.name="Granada Pilot" -c user.email="pilot@example.invalid" commit -m "Initialize contextual repair fixture"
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
    Write-Host "=== CONTEXTUAL REPAIR ===" -ForegroundColor Cyan
    python $engine --config $config enqueue --id $id --repository pilot/Demo --native-target stats.py --native-edit --context rules.py --context test_stats.py --brief "Repair weighted_total in stats.py according to the read-only rules.py and test_stats.py. Read SCALE dynamically from the rules module, apply it to the sum, and use the required empty-input error. Preserve the function name. Return only the complete Python source for stats.py." --verify "python -B -m unittest test_stats -v" --max-attempts 3
    Assert-Exit
    python $engine --config $config start --foreground --exit-when-idle --max-ticks 300
    Assert-Exit
    python $engine --config $config queue
    python $engine --config $config report --limit 20
    $raw = python $engine --config $config queue --json
    Assert-Exit
    $queue = $raw | ConvertFrom-Json
    $job = Join-Path $jobs "Demo\$id"
    if (Test-Path "$job\stats.py") {
        git --no-pager -C $job diff $base -- stats.py
        Assert-Exit
        git -C $job diff --exit-code $base -- rules.py test_stats.py
        Assert-Exit
        $changed = @(git -C $job status --porcelain --untracked-files=all)
        Assert-Exit
        $changed | Write-Host
        if ($changed.Count -ne 1 -or $changed[0] -notmatch "^ M stats\.py$") { throw "Unexpected file changes" }
    }
    if ($queue.counts.done -ne 1) { throw "Pilot not verified. See $config and progress ledger." }
    Push-Location $job
    try {
        python -B -m unittest test_stats -v
        Assert-Exit
    } finally { Pop-Location }
    Write-Host "=== CONTEXT PILOT VERIFIED ===" -ForegroundColor Green
    Write-Host "Evidence: $config"
} finally {
    $env:GRANADA_OLLAMA_URL = $oldUrl
    $env:GRANADA_OLLAMA_MODEL = $oldModel
    $env:PYTHONDONTWRITEBYTECODE = $oldBytecode
}
