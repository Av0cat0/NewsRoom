# Registers the daily source check (tools/check_sources.py) as a Windows scheduled task, next to the NewsRoom service.
# It starts every hour and stops at once when today's check is done, so a day that starts offline is checked later.
# It runs from the live folder; deploy.ps1 moves it to each new version once it is installed.
#   Install:  powershell -ExecutionPolicy Bypass -File .\install_source_check.ps1
#   Remove:   powershell -ExecutionPolicy Bypass -File .\install_source_check.ps1 -Remove
param([switch]$Remove, [string]$ServiceTask = "NewsRoom", [string]$TaskName = "NewsRoom source check")
$ErrorActionPreference = "Stop"
if ($Remove) {
    Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false -ErrorAction SilentlyContinue
    Write-Host "Removed task '$TaskName'."
    return
}
$service = Get-ScheduledTask -TaskName $ServiceTask -ErrorAction SilentlyContinue
if (-not $service) { throw "Install the service first: deploy.ps1" }
$dir = $service.Actions[0].WorkingDirectory
if (-not (Test-Path "$dir\tools\check_sources.py")) { throw "The live version does not have the source check yet. Deploy first." }
$python = "$((Get-Content "$dir\.venv-path" -Raw).Trim())\Scripts\pythonw.exe"      # pythonw: no window every hour
if (-not (Test-Path $python)) { throw "$python is missing" }
$action   = New-ScheduledTaskAction -Execute $python -Argument "tools\check_sources.py" -WorkingDirectory $dir
$trigger  = New-ScheduledTaskTrigger -Once -At (Get-Date).Date.AddHours(9) -RepetitionInterval (New-TimeSpan -Hours 1)
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable `
    -ExecutionTimeLimit (New-TimeSpan -Minutes 30) -MultipleInstances IgnoreNew
Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Settings $settings -Force `
    -Description "NewsRoom: tries every news and price source once a day and opens a GitHub issue for a broken one" | Out-Null
Write-Host "Task '$TaskName' runs from $dir. Its log: $env:USERPROFILE\.newsroom\source-check.log"
