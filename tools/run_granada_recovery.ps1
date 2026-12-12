param(
    [string]$OrcaRoot = "$env:USERPROFILE\Documents\MichelsLab\Orca",
    [switch]$FoamLens,
    [switch]$LabLocal
)
# Retired historical incident launcher. Preserve previous implementation in Git.
# Never inspect/stop live processes, create clones, prepare campaigns or probe
# providers from this entrypoint while the development hold is active.
$ErrorActionPreference = "Stop"
throw "GRANADA DEVELOPMENT HOLD: historical recovery is disabled. Use the reviewed read-only supervisor lab preflight; no campaign was started."
