# Cutroom Local: pack everything for a new PC (run on the OLD PC).
# Double-click PACK.bat next to this file, or: powershell -ExecutionPolicy Bypass -File pack_for_new_pc.ps1
# Options: -Target E:\   (where the CutroomMove folder is made)   -DryRun   (only show what would be copied)
param([string]$Target = "", [switch]$DryRun)
$ErrorActionPreference = "Stop"

function Say($text) { Write-Host $text }
function SizeMB($path) {
    if (-not (Test-Path -LiteralPath $path)) { return 0 }
    $sum = (Get-ChildItem -LiteralPath $path -Recurse -File -Force -ErrorAction SilentlyContinue |
            Measure-Object -Property Length -Sum).Sum
    if ($null -eq $sum) { return 0 }
    return [int]($sum / 1MB)
}
function Copy-Folder($from, $to, $excludeDirs) {
    $arguments = @($from, $to, "/E", "/R:1", "/W:1", "/NFL", "/NDL", "/NP", "/NJH")
    if ($excludeDirs -and $excludeDirs.Count -gt 0) { $arguments += "/XD"; $arguments += $excludeDirs }
    & robocopy @arguments | Out-Host
    if ($LASTEXITCODE -ge 8) { throw "Copying $from failed (robocopy code $LASTEXITCODE)." }
}

$UserHome = $env:USERPROFILE
$Repo = Join-Path $UserHome "VideoEditor"
$Data = Join-Path $env:LOCALAPPDATA "Cutroom Local"
$Python = Join-Path $Repo ".venv\Scripts\python.exe"
if (-not (Test-Path -LiteralPath $Python)) { throw "Cutroom's Python was not found at $Python." }

# Where FFmpeg is now (the same lookup Cutroom uses).
$FFmpegExe = (& $Python -c "import sys; sys.path.insert(0, r'$Repo'); from media_engine import discover_tools; print(discover_tools()[0])").Trim()
$FFmpegBin = Split-Path -Parent $FFmpegExe

# Claude Code keeps this project's memory and chats under ~\.claude\projects\<path with dashes>.
$ProjectKey = ($Repo -replace '[:\\/]', '-')
$ProjectKey = $ProjectKey.Substring(0, 1).ToLower() + $ProjectKey.Substring(1)
$ClaudeProject = Join-Path $UserHome (".claude\projects\" + $ProjectKey)

$Parts = @(
    @{ Name = "VideoEditor"; From = $Repo; What = "the code, its history, test media";
       Exclude = @((Join-Path $Repo ".venv"), (Join-Path $Repo "dist"), (Join-Path $Repo "build"), "__pycache__",
                   ".pytest_cache", ".ruff_cache") },
    @{ Name = "CutroomData"; From = $Data; What = "Cutroom's data folder: models, settings, Kanzul Iman, styles";
       Exclude = @((Join-Path $Data "cache"), (Join-Path $Data "logs"), (Join-Path $Data "crashes"),
                   (Join-Path $Data "TEST_REPORTS")) },
    @{ Name = "CutroomEngines"; From = (Join-Path $UserHome "CutroomEngines"); What = "Remotion / HyperFrames";
       Exclude = @() },
    @{ Name = "Cutroom-Golden"; From = (Join-Path $UserHome "Cutroom-Golden"); What = "the golden test renders";
       Exclude = @() },
    @{ Name = "ClaudeProject"; From = $ClaudeProject; What = "Claude Code's memory and chats for this project";
       Exclude = @() },
    @{ Name = "FFmpeg"; From = $FFmpegBin; What = "FFmpeg (the exact build Cutroom uses)"; Exclude = @() }
)

Say ""
Say "Cutroom Local - pack for a new PC"
Say "=================================="
$total = 0
foreach ($part in $Parts) {
    $mb = SizeMB $part.From
    foreach ($skip in $part.Exclude) {
        if ([IO.Path]::IsPathRooted($skip)) { $mb -= SizeMB $skip }  # Left out: not counted.
    }
    $part.MB = $mb
    $total += $mb
    if (Test-Path -LiteralPath $part.From) { $state = "$mb MB" } else { $state = "not on this PC (skipped)" }
    Say ("  {0,-15} {1,-22} {2}" -f $part.Name, $state, $part.What)
}
Say ("  Total about {0:N1} GB (caches, logs and the .venv are left out: the new PC makes them again)." -f ($total / 1024))
Say ""

if (-not $Target) {
    $drives = Get-CimInstance Win32_LogicalDisk | Where-Object { $_.DriveType -eq 2 -or $_.DriveType -eq 3 } |
              Where-Object { $_.DeviceID -ne "C:" }
    foreach ($drive in $drives) {
        Say ("  Drive {0}  {1:N0} GB free  {2}" -f $drive.DeviceID, ($drive.FreeSpace / 1GB), $drive.VolumeName)
    }
    $Target = Read-Host "Type the drive letter of your USB / external drive (for example E)"
}
$Target = $Target.Trim().TrimEnd('\', ':')
if ($Target.Length -eq 1) { $Target = "$($Target):\" }
if (-not (Test-Path -LiteralPath $Target)) { throw "The place $Target was not found. Plug in the drive and try again." }
$Kit = Join-Path $Target "CutroomMove"
$free = [int](((Get-PSDrive -Name $Target.Substring(0, 1)).Free) / 1MB)
Say "The move folder will be: $Kit  ($free MB free there, about $total MB needed)"
if ($free -lt ($total + 500)) { throw "Not enough free space on $Target. Use a drive with at least $([int](($total + 1000) / 1024)) GB free." }

if ($DryRun) { Say ""; Say "DRY RUN: nothing was copied."; exit 0 }

New-Item -ItemType Directory -Force -Path $Kit | Out-Null
foreach ($part in $Parts) {
    if (-not (Test-Path -LiteralPath $part.From)) { continue }
    Say ""
    Say "Copying $($part.Name) ($($part.MB) MB) ..."
    Copy-Folder $part.From (Join-Path $Kit $part.Name) $part.Exclude
}

# The exact Python packages and versions, and what the new PC must match.
Say ""
Say "Writing the list of Python packages and versions ..."
& $Python -m pip freeze --exclude-editable | Out-File -Encoding ascii (Join-Path $Kit "requirements-lock.txt")
$stable = ""
$stableFolder = Join-Path $UserHome "Cutroom-Run"
if (Test-Path -LiteralPath $stableFolder) { $stable = (git -C $stableFolder rev-parse HEAD).Trim() }
$manifest = [ordered]@{
    made = (Get-Date -Format "yyyy-MM-dd HH:mm")
    old_user_home = $UserHome
    python = (& $Python -c "import sys; print('.'.join(map(str, sys.version_info[:3])))").Trim()
    ffmpeg = ((& $FFmpegExe -version | Select-Object -First 1) -as [string])
    node = ((& node --version 2>$null) -as [string])
    git_head = (git -C $Repo rev-parse HEAD).Trim()
    stable_commit = $stable
    claude_project_key = $ProjectKey
    agent_root = (Join-Path $UserHome "Videos\CutroomAgent")
}
$manifest | ConvertTo-Json | Out-File -Encoding ascii (Join-Path $Kit "manifest.json")

# The setup kit itself goes into the folder.
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
foreach ($file in @("setup_new_pc.ps1", "SETUP.bat", "README.txt")) {
    Copy-Item -LiteralPath (Join-Path $here $file) -Destination (Join-Path $Kit $file) -Force
}

Say ""
Say "DONE. Everything is in $Kit"
Say "Next: plug this drive into the NEW laptop, open the CutroomMove folder and double-click SETUP.bat."
