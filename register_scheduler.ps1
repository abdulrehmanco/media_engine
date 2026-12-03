# register_scheduler.ps1 — Registers (or updates) the daily Media Engine task.
# Run this ONCE, from a normal PowerShell window:
#     powershell -ExecutionPolicy Bypass -File .\register_scheduler.ps1
# Re-run it any time to change the time.

param(
    # Time of day to publish, 24h "HH:mm". Default 10:00 AM.
    [string]$At = "10:00",
    [string]$TaskName = "MediaEngine-DailyShort"
)

$Root      = Split-Path -Parent $MyInvocation.MyCommand.Path
$RunScript = Join-Path $Root "run_daily.ps1"

if (-not (Test-Path $RunScript)) {
    Write-Error "run_daily.ps1 not found next to this script ($RunScript)."
    exit 1
}

$action = New-ScheduledTaskAction `
    -Execute "powershell.exe" `
    -Argument "-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$RunScript`"" `
    -WorkingDirectory $Root

$trigger = New-ScheduledTaskTrigger -Daily -At $At

# Run only when YOU are logged on, so the OAuth browser can appear if a
# re-consent is ever needed. StartWhenAvailable => catch up if the PC was
# asleep/off at the scheduled time.
$principal = New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType Interactive -RunLevel Limited
$settings  = New-ScheduledTaskSettingsSet -StartWhenAvailable -ExecutionTimeLimit (New-TimeSpan -Hours 1)

Register-ScheduledTask `
    -TaskName $TaskName `
    -Action $action `
    -Trigger $trigger `
    -Principal $principal `
    -Settings $settings `
    -Description "Generates and uploads one YouTube Short daily via the Media Engine pipeline." `
    -Force | Out-Null

Write-Output "Registered scheduled task '$TaskName' to run daily at $At."
Write-Output "Runner: $RunScript"
Write-Output ""
Write-Output "Manage it with:"
Write-Output "  Start now : Start-ScheduledTask -TaskName '$TaskName'"
Write-Output "  Disable   : Disable-ScheduledTask -TaskName '$TaskName'"
Write-Output "  Remove    : Unregister-ScheduledTask -TaskName '$TaskName' -Confirm:`$false"
