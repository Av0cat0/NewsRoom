# Registers NewsRoom as a Windows scheduled task: starts at logon, restarts if it crashes, no time limit.
# It polls the news every 5 minutes and serves the web UI at http://localhost:8765/ .
# It runs from the folder this script is in. deploy.ps1 calls it for you, from the live folder: use that instead.
#   Install / update:  powershell -ExecutionPolicy Bypass -File .\deploy.ps1
#   Remove:            powershell -ExecutionPolicy Bypass -File .\uninstall_service.ps1
param([string]$TaskName = "NewsRoom")
$ErrorActionPreference = "Stop"
$dir = $PSScriptRoot
$arg = "-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$dir\run_service.ps1`""
$action   = New-ScheduledTaskAction -Execute "powershell.exe" -Argument $arg -WorkingDirectory $dir
$trigger  = New-ScheduledTaskTrigger -AtLogOn -User "$env:USERDOMAIN\$env:USERNAME"
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable `
    -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) -ExecutionTimeLimit ([TimeSpan]::Zero) -MultipleInstances IgnoreNew
Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Settings $settings -Force `
    -Description "NewsRoom: Israeli market news poller + web UI (http://localhost:8765/)" | Out-Null
Start-ScheduledTask -TaskName $TaskName
Write-Host "Installed and started task '$TaskName'. Web UI: http://localhost:8765/"
Write-Host "Data and log: $env:USERPROFILE\.newsroom\"
