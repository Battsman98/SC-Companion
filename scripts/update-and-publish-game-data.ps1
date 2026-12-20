param(
    [string]$ProjectRoot = (Split-Path -Parent $PSScriptRoot),
    [string]$GameDir,
    [switch]$ValidateOnly,
    [string]$ValidationBranch
)
$ErrorActionPreference = "Stop"
$deploymentBranch = "codex/sc-companion-public"
$productionStatusUrl = "https://sccompanion.org/api/game-data/status"
$snapshots = @(
    "data/blueprints_snapshot.json",
    "data/blueprint_quality_effects.json",
    "data/p4k_inventory_snapshot.json",
    "data/wikelo_missions_snapshot.json"
)
$pythonPath = Join-Path $ProjectRoot ".venv\Scripts\python.exe"
$toolsPath = Join-Path $ProjectRoot "tools\sc-game-data"
if ($ValidationBranch -and -not $ValidateOnly) { throw "A validation branch can only be used in read-only validation mode." }
$branch = if ($ValidationBranch) { $ValidationBranch } else { $deploymentBranch }

function Invoke-Checked {
    param(
        [Parameter(Mandatory = $true)][string]$Program,
        [Parameter(ValueFromRemainingArguments = $true)][string[]]$Arguments
    )
    & $Program @Arguments
    if ($LASTEXITCODE -ne 0) { throw "$Program failed with exit code $LASTEXITCODE." }
}
function Resolve-GameDirectory {
    param([string]$Requested)
    if ($Requested) {
        if (-not (Test-Path -LiteralPath (Join-Path $Requested "Data.p4k"))) { throw "Data.p4k not found in $Requested" }
        return (Resolve-Path -LiteralPath $Requested).Path
    }
    $candidates = @(
        "C:\Program Files\Roberts Space Industries\StarCitizen\LIVE",
        "C:\StarCitizen\LIVE",
        "D:\Program Files\Roberts Space Industries\StarCitizen\LIVE",
        "D:\StarCitizen\LIVE"
    )
    foreach ($candidate in $candidates) {
        if (Test-Path -LiteralPath (Join-Path $candidate "Data.p4k")) { return $candidate }
    }
    $path = (Read-Host "Enter the full Star Citizen LIVE directory (containing Data.p4k)").Trim('"')
    if (-not $path -or -not (Test-Path -LiteralPath (Join-Path $path "Data.p4k"))) { throw "Data.p4k not found." }
    return (Resolve-Path -LiteralPath $path).Path
}

Write-Host "STAR CITIZEN FULL GAME DATA UPDATE" -ForegroundColor Cyan
if ($ValidateOnly) { Write-Host "VALIDATION ONLY: no commit, push, or deployment." -ForegroundColor Yellow }
$GameDir = Resolve-GameDirectory $GameDir
foreach ($p in @($pythonPath, (Join-Path $toolsPath "unp4k.exe"), (Join-Path $toolsPath "unforge.exe"))) {
    if (-not (Test-Path -LiteralPath $p)) { throw "Required file not found: $p" }
}
$env:Path = "$env:ProgramFiles\nodejs;" + [Environment]::GetEnvironmentVariable("Path","Machine") + ";" + [Environment]::GetEnvironmentVariable("Path","User") + ";" + $env:Path
if (-not (Get-Command node.exe -ErrorAction SilentlyContinue)) { throw "Node.js is required for the full test suite." }
if (-not (Get-Command git.exe -ErrorAction SilentlyContinue)) { throw "Git for Windows is required." }
$env:GIT_TERMINAL_PROMPT = "0"
Push-Location $ProjectRoot
$worktree = $null
try {
    Write-Host "1/5  Fetching the latest project version..."
    Invoke-Checked git -c windows.appendAtomically=false fetch origin $branch
    $worktree = Join-Path ([System.IO.Path]::GetTempPath()) ("sc-game-data-update-" + [guid]::NewGuid().ToString("N"))
    Invoke-Checked git -c windows.appendAtomically=false -c core.logAllRefUpdates=false worktree add --detach $worktree FETCH_HEAD
    Set-Location $worktree
    Write-Host "2/5  Extracting and rebuilding every local catalog..."
    Invoke-Checked $pythonPath "scripts/update_game_data_from_p4k.py" --game-dir $GameDir --tools-dir $toolsPath --refresh-catalogs
    Write-Host "3/5  Validating all catalog versions, references, and tests..."
    $validation = & $pythonPath "scripts/validate_game_data_snapshots.py" --directory "data"
    if ($LASTEXITCODE -ne 0) { throw "Game data validation failed; no data pushed." }
    $candidate = $validation | ConvertFrom-Json
    $version = [string]$candidate.version
    foreach ($catalog in $candidate.catalogs.PSObject.Properties) {
        Write-Host ("{0}: {1} records ({2})" -f $catalog.Name, $catalog.Value.count, $catalog.Value.version)
    }
    # Isolate pytest from the shared Windows pytest-of-<user> directory.
    # Each update worktree is unique; pytest owns only this run's scratch path.
    $pytestBaseTemp = Join-Path $worktree ".pytest-tmp"
    Invoke-Checked $pythonPath -m pytest -q --basetemp $pytestBaseTemp
    if ($ValidateOnly) {
        Write-Host "Validation passed: $version. No data pushed or deployed." -ForegroundColor Green
        # Keep the candidate on disk for review; no Git changes outside this worktree.
        Write-Host "Validated candidate files: $worktree\data"
        $worktree = $null
        return
    }
    & git diff --quiet -- $snapshots
    if ($LASTEXITCODE -eq 0) { Write-Host "All local catalogs already match the published snapshots." -ForegroundColor Green; return }
    if ($LASTEXITCODE -ne 1) { throw "Could not compare the rebuilt snapshots." }
    Write-Host "4/5  Publishing $version (website and public SC Companion worker may redeploy)."
    if ((Read-Host "Type PUBLISH to approve the data update and deployment") -ine "PUBLISH") {
        Write-Host "Publication cancelled; no data pushed."; return
    }
    Invoke-Checked git add -- @snapshots
    Invoke-Checked git commit -m "Refresh all game data to $version" -- @snapshots
    Invoke-Checked git -c windows.appendAtomically=false push origin "HEAD:$deploymentBranch"
    Write-Host "5/5  Confirming every hosted catalog..."
    $deadline = (Get-Date).AddMinutes(20)
    do {
        try {
            $status = Invoke-RestMethod -Uri $productionStatusUrl -Method Get -TimeoutSec 20
            $match = $status.state -eq "ready" -and $status.version -eq $version
            foreach ($catalog in $candidate.catalogs.PSObject.Properties) {
                $actual = $status.catalogs.PSObject.Properties[$catalog.Name].Value
                if ($actual.sha256 -ne $catalog.Value.sha256 -or $actual.version -ne $version) { $match = $false }
            }
            if ($match) {
                Write-Host "All hosted game catalogs confirmed: $version" -ForegroundColor Green
                return
            }
        } catch { }
        Start-Sleep -Seconds 10
    } while ((Get-Date) -lt $deadline)
    throw "Data pushed, but the hosted website has not confirmed all snapshot hashes. Check deployment status."
}
finally {
    Set-Location $ProjectRoot
    if ($worktree -and (Test-Path -LiteralPath $worktree)) {
        # Answer no to the Windows retry prompt if OneDrive is holding a log.
        "n" | git -c windows.appendAtomically=false worktree remove --force $worktree
        if ($LASTEXITCODE -ne 0) { Write-Warning "Temporary checkout retained at $worktree; do not delete your active project." }
    }
    Pop-Location
}
