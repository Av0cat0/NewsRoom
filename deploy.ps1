# Puts a version from GitHub live. The service runs from its own folder, never from the folder you develop in.
#   .\deploy.ps1                                  the latest main
#   .\deploy.ps1 -Ref <commit>                    an earlier commit of main (this is also how to go back)
#   .\deploy.ps1 -Ref <branch> -AllowUnmerged     something not merged yet, on purpose
# Each version gets a folder in %USERPROFILE%\.newsroom\releases, prepared while the old one keeps running. If the new
# version does not answer, the previous folder is started again. Settings come from the .env next to this script.
# The database is copied first but never put back automatically: that would lose the news saved since.
param([string]$Ref = "main", [switch]$AllowUnmerged, [string]$TaskName = "NewsRoom")
$ErrorActionPreference = "Stop"
$url = "http://127.0.0.1:8765"     # not localhost: looking that up first tries IPv6 and waits
$data = "$env:USERPROFILE\.newsroom"
$repo = "$data\repo.git"

function Invoke-Checked([string]$What, [scriptblock]$Command) {
    & $Command
    if ($LASTEXITCODE -ne 0) { throw "$What failed (exit code $LASTEXITCODE)" }
}
function Stop-NewsRoom {
    Stop-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
    Get-CimInstance Win32_Process | Where-Object {
        ($_.Name -like "powershell*" -and $_.CommandLine -like "*-File*run_service.ps1*") -or
        ($_.Name -like "python*" -and $_.CommandLine -like "*-m newsroom.main*") } |
        ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
    foreach ($try in 1..10) {
        if (-not (Get-NetTCPConnection -LocalPort 8765 -State Listen -ErrorAction SilentlyContinue)) { return }
        Start-Sleep -Seconds 1
    }
    throw "Something else is still using port 8765"
}
function Start-Version([string]$Folder) {
    & "$Folder\install_service.ps1" -TaskName $TaskName | Out-Null
    $limit = (Get-Date).AddSeconds(40)
    while ((Get-Date) -lt $limit) {
        Start-Sleep -Seconds 1
        try {
            foreach ($path in "/", "/api/portfolio/summary") { Invoke-WebRequest "$url$path" -UseBasicParsing -TimeoutSec 10 | Out-Null }
            return $true
        } catch { }
    }
    return $false
}

# ---- prepare, with the current version still running -----------------------------------------------------
if (-not (Test-Path $repo)) {
    $origin = git -C $PSScriptRoot remote get-url origin
    Invoke-Checked "Clone" { git clone --quiet --bare $origin $repo }
    git -C $repo config remote.origin.fetch "+refs/heads/*:refs/remotes/origin/*"
}
Invoke-Checked "Fetch" { git -C $repo fetch --quiet --prune origin }
$sha = git -C $repo rev-parse --verify --quiet "refs/remotes/origin/$Ref^{commit}"
if (-not $sha) { $sha = git -C $repo rev-parse --verify --quiet "$Ref^{commit}" }
if (-not $sha) { throw "'$Ref' is not on GitHub" }
git -C $repo merge-base --is-ancestor $sha refs/remotes/origin/main
if ($LASTEXITCODE -ne 0 -and -not $AllowUnmerged) { throw "'$Ref' is not merged into main. Add -AllowUnmerged to deploy it anyway." }

$folder = "$data\releases\$($sha.Substring(0, 12))"
if (-not (Test-Path "$folder\requirements.lock")) {
    git -C $repo worktree prune
    Invoke-Checked "Checkout" { git -C $repo worktree add --quiet --force --detach $folder $sha }
}
if (-not (Test-Path "$PSScriptRoot\.env")) { throw "There is no .env next to this script" }
Copy-Item "$PSScriptRoot\.env" "$folder\.env" -Force

# one environment per set of pinned packages, shared by the versions that use the same set
$venv = "$data\venvs\$((Get-FileHash "$folder\requirements.lock").Hash.Substring(0, 12))"
$python = "$venv\Scripts\python.exe"
if (-not (Test-Path "$venv\ready")) {
    Write-Host "Installing the pinned packages..."
    Invoke-Checked "Creating the environment" { python -m venv --clear $venv }
    Invoke-Checked "Installing packages" { & $python -m pip install --quiet --disable-pip-version-check --require-hashes -r "$folder\requirements.lock" }
    New-Item -ItemType File "$venv\ready" | Out-Null
}
Set-Content "$folder\.venv-path" $venv -Encoding utf8
Push-Location $folder
try { Invoke-Checked "Loading the new version" { & $python -c "import newsroom.main, newsroom.web, newsroom.portfolio.service" } } finally { Pop-Location }

# ---- switch ---------------------------------------------------------------------------------------------
$task = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
$previous = if ($task) { $task.Actions[0].WorkingDirectory } else { $null }
if (Test-Path "$data\newsroom.db") {
    Invoke-Checked "Copying the database" { & $python -c "import sqlite3,sys; a,b=map(sqlite3.connect,sys.argv[1:]); a.backup(b); b.close(); a.close()" "$data\newsroom.db" "$data\newsroom.before-deploy.db" }
}
$problem = $null
try {
    Stop-NewsRoom
    if (-not (Start-Version $folder)) { $problem = "the new version did not answer at $url" }
} catch { $problem = "$_" }
if ($problem) {
    if (-not $previous) { throw "Deploy failed: $problem. There is no earlier version to go back to." }
    Stop-NewsRoom
    if (Start-Version $previous) { throw "Deploy failed: $problem. The previous version is running again, from $previous" }
    throw "Deploy failed: $problem. Going back to $previous failed too; see $data\newsroom.log"
}
# the daily source check follows the live version, if it is installed (install_source_check.ps1)
if ((Get-ScheduledTask -TaskName "NewsRoom source check" -ErrorAction SilentlyContinue) -and (Test-Path "$folder\install_source_check.ps1")) {
    try { & "$folder\install_source_check.ps1" -ServiceTask $TaskName } catch { Write-Warning "The source check was not moved to this version: $_" }
}
Write-Host "Live: $(git -C $repo log -1 --format='%h %s' $sha)"
Write-Host "Folder: $folder"
if ($previous -and $previous -ne $folder) { Write-Host "Before: $previous" }
