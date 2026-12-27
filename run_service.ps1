# Runs NewsRoom forever, restarting it if it crashes. Register with Task Scheduler (see README).
Set-Location -LiteralPath $PSScriptRoot
# deploy.ps1 records which environment holds this version's pinned packages
$python = "python"
if (Test-Path ".venv-path") { $python = "$((Get-Content ".venv-path" -Raw).Trim())\Scripts\python.exe" }
while ($true) {
    & $python -m newsroom.main
    Write-Host "NewsRoom exited ($LASTEXITCODE); restarting in 30s..."
    Start-Sleep -Seconds 30
}
