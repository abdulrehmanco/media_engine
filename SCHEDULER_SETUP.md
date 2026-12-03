# Daily Autopilot — Windows Task Scheduler ($0)

Runs the full pipeline (script → B-roll → render → **YouTube upload**) once a day
on your PC. No cloud, no cost, no quotas.

## Files
- `run_daily.ps1` — the daily job. **Edit the `$ProfileKey` at the top** to pick
  which profile publishes every day (default: `finance_reels`). Logs each run to
  `output/logs/run_<timestamp>.log`.
- `register_scheduler.ps1` — registers the scheduled task. Run once.

## Setup (2 steps)
1. Open `run_daily.ps1`, set `$ProfileKey` and `$Privacy`.
2. In a normal PowerShell window (in the repo folder):
   ```powershell
   powershell -ExecutionPolicy Bypass -File .\register_scheduler.ps1 -At "10:00"
   ```
   Change `-At` to any 24h `HH:mm`. Re-run to change the time.

Test it immediately without waiting for the schedule:
```powershell
Start-ScheduledTask -TaskName "MediaEngine-DailyShort"
```
Then watch the newest file in `output\logs\`.

## Important behavior
- **Only runs while you're logged on.** This is deliberate — if Google ever needs
  re-consent, the OAuth browser can pop up. `-StartWhenAvailable` means if the PC
  was off/asleep at the scheduled time, it runs at the next opportunity.
- **⚠️ OAuth token expiry:** if your Google Cloud OAuth consent screen is in
  **"Testing"** status, the refresh token in `token.json` **expires after 7 days**
  and daily uploads will start failing. Fix once: in Google Cloud Console →
  *APIs & Services → OAuth consent screen*, click **Publish App** (move to
  *Production*). Refresh tokens then stop expiring. Your existing `token.json`
  keeps working until then.
- Renders are CPU-heavy (a few minutes). The task has a 1-hour time limit.

## Manage
```powershell
Start-ScheduledTask     -TaskName "MediaEngine-DailyShort"   # run now
Disable-ScheduledTask   -TaskName "MediaEngine-DailyShort"   # pause
Unregister-ScheduledTask -TaskName "MediaEngine-DailyShort" -Confirm:$false  # remove
```
