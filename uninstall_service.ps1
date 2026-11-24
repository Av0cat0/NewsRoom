# Stops and removes the NewsRoom scheduled task (the database and logs are kept).
param([string]$TaskName = "NewsRoom")
Stop-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
# the runner loop and the python process it started (matched by this folder / module, nothing else)
Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -like "*$PSScriptRoot\run_service.ps1*" -or $_.CommandLine -like "*-m newsroom.main*" } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false -ErrorAction SilentlyContinue
Write-Host "Removed task '$TaskName'."
