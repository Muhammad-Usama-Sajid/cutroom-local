# Cutroom Local: set up the NEW PC from the CutroomMove folder (made by PACK.bat on the old PC).
# Double-click SETUP.bat in the CutroomMove folder, or: powershell -ExecutionPolicy Bypass -File setup_new_pc.ps1
# Option: -DryRun (only show the steps). Safe to run again: finished steps are skipped.
param([switch]$DryRun)
$ErrorActionPreference = "Stop"

$Kit = Split-Path -Parent $MyInvocation.MyCommand.Path
$UserHome = $env:USERPROFILE
$Repo = Join-Path $UserHome "VideoEditor"
$Data = Join-Path $env:LOCALAPPDATA "Cutroom Local"
$Tools = Join-Path $env:LOCALAPPDATA "Cutroom Tools"
$Stable = Join-Path $UserHome "Cutroom-Run"
$AgentRoot = Join-Path $UserHome "Videos\CutroomAgent"
$Problems = New-Object System.Collections.ArrayList
$step = 0

function Step($text) { $script:step++; Write-Host ""; Write-Host "[$script:step] $text" -ForegroundColor Cyan }
function Say($text) { Write-Host "    $text" }
function Problem($text) { [void]$script:Problems.Add($text); Write-Host "    PROBLEM: $text" -ForegroundColor Yellow }
function Refresh-Path {
    $machine = [Environment]::GetEnvironmentVariable("Path", "Machine")
    $user = [Environment]::GetEnvironmentVariable("Path", "User")
    $env:Path = "$machine;$user"
}
function Copy-Folder($from, $to) {
    & robocopy $from $to /E /R:1 /W:1 /NFL /NDL /NP /NJH | Out-Host
    if ($LASTEXITCODE -ge 8) { throw "Copying $from failed (robocopy code $LASTEXITCODE)." }
}
function Install-App($id, $name, $exe = "") {
    if ($exe -and (Get-Command $exe -ErrorAction SilentlyContinue)) { Say "$name is already installed."; return }
    $found = winget list --id $id -e --accept-source-agreements 2>$null | Select-String -SimpleMatch $id
    if ($found) { Say "$name is already installed."; return }
    if ($DryRun) { Say "would install $name ($id)"; return }
    Say "Installing $name ..."
    winget install --id $id -e --silent --accept-source-agreements --accept-package-agreements | Out-Host
    if ($LASTEXITCODE -ne 0) { Problem "$name did not install (winget code $LASTEXITCODE). Install it by hand." }
}

Write-Host "Cutroom Local - set up this PC" -ForegroundColor Green
Write-Host "==============================="
if (-not (Test-Path -LiteralPath (Join-Path $Kit "manifest.json"))) {
    throw "Run this from the CutroomMove folder (manifest.json is missing next to this script)."
}
$Manifest = Get-Content -LiteralPath (Join-Path $Kit "manifest.json") -Raw | ConvertFrom-Json
Say "The move folder was made on $($Manifest.made). Python $($Manifest.python); $($Manifest.ffmpeg)"
if (-not (Get-Command winget -ErrorAction SilentlyContinue)) {
    throw "winget is missing. Open Microsoft Store, install 'App Installer', then run SETUP.bat again."
}

# ------------------------------------------------------------------------------------------------------------ apps
Step "Install the programs Cutroom needs (winget)"
$py = $Manifest.python.Split(".")
Install-App ("Python.Python." + $py[0] + "." + $py[1]) ("Python " + $py[0] + "." + $py[1])
Install-App "Git.Git" "Git" "git"
Install-App "OpenJS.NodeJS" "Node.js (for the Remotion / HyperFrames engines)" "node"
Install-App "JRSoftware.InnoSetup" "Inno Setup (to build the installer)"
Install-App "GitHub.cli" "GitHub CLI"
Install-App "Gitleaks.Gitleaks" "Gitleaks (checks for secrets before a push)"
Install-App "Microsoft.VisualStudioCode" "Visual Studio Code"
Refresh-Path

# ------------------------------------------------------------------------------------------------------------ FFmpeg
Step "FFmpeg (the same build as the old PC)"
$ffmpegHome = Join-Path $Tools "ffmpeg"
if (-not (Test-Path -LiteralPath (Join-Path $ffmpegHome "ffmpeg.exe"))) {
    if ($DryRun) { Say "would copy FFmpeg to $ffmpegHome" } else { Copy-Folder (Join-Path $Kit "FFmpeg") $ffmpegHome }
} else { Say "FFmpeg is already in $ffmpegHome." }
$userPath = [Environment]::GetEnvironmentVariable("Path", "User")
if (($userPath -split ";") -notcontains $ffmpegHome) {
    if ($DryRun) { Say "would add $ffmpegHome to your PATH" }
    else {
        [Environment]::SetEnvironmentVariable("Path", ($userPath.TrimEnd(";") + ";" + $ffmpegHome), "User")
        Say "Added FFmpeg to your PATH."
    }
}
Refresh-Path

# ------------------------------------------------------------------------------------------------------------ folders
Step "Copy the folders to their places"
$places = @(
    @{ From = "VideoEditor"; To = $Repo },
    @{ From = "CutroomData"; To = $Data },
    @{ From = "CutroomEngines"; To = (Join-Path $UserHome "CutroomEngines") },
    @{ From = "Cutroom-Golden"; To = (Join-Path $UserHome "Cutroom-Golden") }
)
foreach ($place in $places) {
    $from = Join-Path $Kit $place.From
    if (-not (Test-Path -LiteralPath $from)) { Say "$($place.From): not in the move folder (skipped)."; continue }
    if (Test-Path -LiteralPath (Join-Path $place.To "*")) {
        Say "$($place.To) already has files: kept as it is (delete it first to copy again)."
        continue
    }
    if ($DryRun) { Say "would copy $($place.From) to $($place.To)" }
    else { Say "Copying $($place.From) to $($place.To) ..."; Copy-Folder $from $place.To }
}
if (-not $DryRun) { New-Item -ItemType Directory -Force -Path $AgentRoot | Out-Null }

# ------------------------------------------------------------------------------------------------------------ Python
Step "Make Cutroom's Python environment (.venv) and install its packages"
$venvPython = Join-Path $Repo ".venv\Scripts\python.exe"
if ($DryRun) { Say "would make $Repo\.venv with Python $($Manifest.python) and install requirements-lock.txt" }
else {
    if (-not (Test-Path -LiteralPath $venvPython)) {
        & py ("-" + $py[0] + "." + $py[1]) -m venv (Join-Path $Repo ".venv")
        if ($LASTEXITCODE -ne 0) { throw "The Python environment could not be made." }
    }
    & $venvPython -m pip install --upgrade pip | Out-Host
    & $venvPython -m pip install -r (Join-Path $Kit "requirements-lock.txt") | Out-Host
    if ($LASTEXITCODE -ne 0) {
        Problem "Some packages did not install from the exact list; trying the project's own lists."
        foreach ($list in @("requirements.txt", "requirements-optional.txt", "requirements-dev.txt")) {
            $file = Join-Path $Repo $list
            if (Test-Path -LiteralPath $file) { & $venvPython -m pip install -r $file | Out-Host }
        }
    }
}

# ------------------------------------------------------------------------------------------------------------ git
Step "Git: the stable folder (Cutroom-Run) and the old helper folders"
if ($DryRun) { Say "would prune old worktrees and make $Stable at $($Manifest.stable_commit)" }
else {
    git -C $Repo config --global --add safe.directory ($Repo -replace '\\', '/') 2>$null
    git -C $Repo worktree prune
    if (-not (Test-Path -LiteralPath $Stable)) {
        $commit = $Manifest.stable_commit
        if (-not $commit) { $commit = "master" }
        git -C $Repo worktree add --detach $Stable $commit | Out-Host
        if ($LASTEXITCODE -ne 0) { Problem "The stable folder could not be made." }
    } else { Say "$Stable is already there." }
}

# ------------------------------------------------------------------------------------------------------------ Claude
Step "Claude Code: this project's memory, the Cutroom MCP connection, the VS Code extension"
$key = ($Repo -replace '[:\\/]', '-')
$key = $key.Substring(0, 1).ToLower() + $key.Substring(1)
$claudeProject = Join-Path $UserHome (".claude\projects\" + $key)
if (Test-Path -LiteralPath (Join-Path $Kit "ClaudeProject")) {
    if (Test-Path -LiteralPath (Join-Path $claudeProject "*")) { Say "Claude's project folder already exists: kept." }
    elseif ($DryRun) { Say "would copy Claude's memory to $claudeProject" }
    else { Copy-Folder (Join-Path $Kit "ClaudeProject") $claudeProject }
}
if ($DryRun) { Say "would run: cutroom_cli.py connect-claude --root $AgentRoot" }
else {
    Say "Connecting Cutroom to Claude (answer the questions it asks) ..."
    & $venvPython (Join-Path $Repo "cutroom_cli.py") connect-claude --root $AgentRoot
    if ($LASTEXITCODE -ne 0) { Problem "connect-claude did not finish; run it again later from the VideoEditor folder." }
    if (Get-Command code -ErrorAction SilentlyContinue) {
        & code --install-extension anthropic.claude-code | Out-Host
        if ($LASTEXITCODE -ne 0) { Problem "Install 'Claude Code' in VS Code by hand (Extensions, search Claude Code)." }
    } else { Problem "VS Code is not on the PATH yet: restart the PC, then install the 'Claude Code' extension." }
}

# ------------------------------------------------------------------------------------------------------------ shortcuts
Step "Desktop shortcuts"
$desktop = [Environment]::GetFolderPath("Desktop")
$latest = "@echo off`r`nrem Starts the newest Cutroom Local from the development folder (the code as it is right now).`r`n" +
          "cd /d `"$Repo`"`r`nstart `"`" `".venv\Scripts\pythonw.exe`" main.py`r`n"
$stableBat = "@echo off`r`nrem Starts Cutroom Local from the stable folder: the last COMMITTED (tested) code, updated by " +
             "Claude after each commit.`r`ncd /d `"$Stable`"`r`nstart `"`" `"$Repo\.venv\Scripts\pythonw.exe`" main.py`r`n"
if ($DryRun) { Say "would write two shortcuts on $desktop" }
else {
    [IO.File]::WriteAllText((Join-Path $desktop "Run Cutroom Local (latest).bat"), $latest)
    [IO.File]::WriteAllText((Join-Path $desktop "Run Cutroom Local (stable).bat"), $stableBat)
    Say "Made 'Run Cutroom Local (latest).bat' and 'Run Cutroom Local (stable).bat' on the desktop."
}

# ------------------------------------------------------------------------------------------------------------ check
Step "Check that it works"
if ($DryRun) { Say "would check FFmpeg, the Python packages, and run two quick tests" }
else {
    $ffmpegLine = (& ffmpeg -version 2>$null | Select-Object -First 1)
    if ($ffmpegLine) { Say "FFmpeg: $ffmpegLine" } else { Problem "FFmpeg does not start." }
    Push-Location $Repo
    try {
        & $venvPython -B -c "import PySide6, numpy, av, cv2; import project, media_engine, main_window; print('Python packages: ok')"
        if ($LASTEXITCODE -ne 0) { Problem "Cutroom's Python packages are not complete." }
        $env:QT_QPA_PLATFORM = "offscreen"
        & $venvPython -B -m unittest tests.test_proc_guard tests.test_bundled_fonts 2>&1 | Select-Object -Last 3 | Out-Host
        if ($LASTEXITCODE -ne 0) { Problem "The quick tests failed: tell Claude." }
        Remove-Item Env:\QT_QPA_PLATFORM
    } finally { Pop-Location }
    $gpu = (Get-CimInstance Win32_VideoController | Where-Object { $_.Name -match "NVIDIA" } | Select-Object -First 1).Name
    if ($gpu) { Say "Graphics card: $gpu" }
}

Write-Host ""
if ($Problems.Count -eq 0) { Write-Host "ALL GOOD." -ForegroundColor Green }
else {
    Write-Host "Finished with $($Problems.Count) thing(s) to look at:" -ForegroundColor Yellow
    foreach ($problem in $Problems) { Write-Host "  - $problem" -ForegroundColor Yellow }
}
Write-Host ""
Write-Host "What only you can do now (see README.txt):"
Write-Host "  1. Open VS Code > File > Open Folder > $Repo, open Claude Code and sign in."
Write-Host "  2. Start Cutroom (desktop shortcut) > Settings > Connections: type your API keys again"
Write-Host "     (Windows keeps keys per PC, so they could not be copied)."
Write-Host "  3. In PowerShell: gh auth login   (for the GitHub backup)."
Write-Host "  4. Install the newest NVIDIA driver (NVIDIA app) for the RTX card."
Write-Host "  5. Tell Claude: 'setup done on the new laptop' - it runs the full test suite there."
