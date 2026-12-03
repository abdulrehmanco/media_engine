# run_daily.ps1 — Daily autopilot for the Media Engine.
# Generates one Short with a fixed profile and uploads it to YouTube.
# Invoked by Windows Task Scheduler (see register_scheduler.ps1).

# ============================================================
#  EDIT THIS: which profile to publish every day.
#  Valid keys (from config.json): story, finance_reels, space_shorts,
#  war_history, geography_secrets, gaza_humanitarian_crisis
#  'story' = random real story each run (recommended for this channel).
$ProfileKey = "story"
#  Upload visibility: public | unlisted | private
$Privacy    = "public"
# ============================================================

$ErrorActionPreference = "Stop"
$Root       = Split-Path -Parent $MyInvocation.MyCommand.Path
$PythonExe  = Join-Path $Root "venv\Scripts\python.exe"
$MainPy     = Join-Path $Root "main.py"
$LogDir     = Join-Path $Root "output\logs"

if (-not (Test-Path $LogDir)) { New-Item -ItemType Directory -Path $LogDir -Force | Out-Null }

$stamp   = Get-Date -Format "yyyy-MM-dd_HHmmss"
$LogFile = Join-Path $LogDir "run_$stamp.log"

"==== Media Engine daily run: $stamp ====" | Out-File -FilePath $LogFile -Encoding utf8
"Profile: $ProfileKey | Privacy: $Privacy"  | Out-File -FilePath $LogFile -Encoding utf8 -Append

if (-not (Test-Path $PythonExe)) {
    "[ERROR] venv python not found at $PythonExe" | Out-File -FilePath $LogFile -Encoding utf8 -Append
    exit 1
}

# Run the full pipeline (Step A->B->C->D) and capture all output to the log.
$output = & $PythonExe $MainPy --profile $ProfileKey --publish --privacy $Privacy 2>&1
$exit   = $LASTEXITCODE
$output | Out-File -FilePath $LogFile -Encoding utf8 -Append

"==== Finished with exit code $exit at $(Get-Date -Format 'yyyy-MM-dd_HHmmss') ====" |
    Out-File -FilePath $LogFile -Encoding utf8 -Append

exit $exit
