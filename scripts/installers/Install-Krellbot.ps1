# Krellbot local installer (Windows PowerShell).
#
# Invoked by Install-Krellbot.cmd from the EXTRACTED release archive.
# Per-user install only:
#   - copies the full one-dir program to "$env:LOCALAPPDATA\Krellbot"
#   - creates a Start menu shortcut pointing at the installed
#     krellbot.exe with a safe working directory
#   - never downloads anything, never elevates, never changes the
#     execution policy, never claims signing, never touches secrets
#   - preserves KRELLBOT_HOME and every piece of user state: the
#     install only writes inside LOCALAPPDATA\Krellbot and the user's
#     own Start menu folder. The prior installation is retained for rollback;
#     "~/.krellbot" (KRELLBOT_HOME) is never written or deleted.
#   - a downgrade never strands a live position: when the data home's
#     live-state-marker.json names a newer build than this archive, the
#     install is refused before anything is copied. That file is only read.
#
# Exit codes: 0 installed, 1 refused (unsafe source/destination, missing
# payload, or a build older than the home's live state needs).

$ErrorActionPreference = 'Stop'

function Fail([string]$Message) {
    Write-Host ""
    Write-Host "Install refused: $Message"
    Write-Host "Installation did not complete."
    exit 1
}

# --- locate the payload (the folder this script lives in) -------------------

$Source = $PSScriptRoot
if (-not $Source) {
    Fail "could not determine the script directory."
}

$Exe = Join-Path $Source 'krellbot.exe'
$Internal = Join-Path $Source '_internal'
if (-not (Test-Path -LiteralPath $Exe -PathType Leaf)) {
    Fail "this does not look like the extracted Krellbot archive: 'krellbot.exe' is missing next to the installer (found: $Source). Extract the FULL archive and run Install-Krellbot.cmd from inside it."
}
if (-not (Test-Path -LiteralPath $Internal -PathType Container)) {
    Fail "this does not look like the extracted Krellbot archive: the '_internal' runtime folder is missing next to the installer."
}

if ($PSVersionTable.Platform -and $PSVersionTable.Platform -ne 'Win32NT') {
    Fail "this installer is for Windows. On Linux, run install-krellbot.sh from the Linux archive."
}

# --- live-state guard (reads the data home, never writes it) ----------------
#
# A home that holds live trading state (a live arm, an open live position, a
# resting live stop or an unresolved live order) names, in
# live-state-marker.json, the oldest Krellbot build that can manage it. The
# engine writes that file (src/krellbot/storage/live_marker.py). Putting an
# older build over that home would strand the position, so it is refused
# before anything is copied. Without the file nothing here changes.
#
# Versions compare as the engine compares them: release numbers, then an
# optional pre-release (a/alpha, b/beta, rc/c/pre/preview), so 1.0.0-rc.1
# equals 1.0.0rc1 and sorts before 1.0.0. A build at or above the marker's
# version must also manage live state: the archive's own executable answers
# `krellbot --live-capability` with `live`, or `paper` for a build whose
# PAPER_ONLY_RELEASE is True. Any other answer, or a launcher that does not
# exit 0, is refused too.

function Get-KrellbotVersionKey([string]$Text) {
    if (-not $Text) { return $null }
    $Match = [regex]::Match($Text.Trim().ToLowerInvariant(), '^v?([0-9]+(?:\.[0-9]+)*)(?:[-_.]?(alpha|a|beta|b|preview|pre|rc|c)[-_.]?([0-9]*))?$')
    if (-not $Match.Success) { return $null }
    $Release = @($Match.Groups[1].Value.Split('.') | ForEach-Object { [long]$_ })
    $Count = $Release.Count
    while ($Count -gt 1 -and $Release[$Count - 1] -eq 0) { $Count-- }
    $Release = @($Release[0..($Count - 1)])
    $Tag = $Match.Groups[2].Value
    if (-not $Tag) { $Rank = 3 }
    elseif ($Tag -eq 'a' -or $Tag -eq 'alpha') { $Rank = 0 }
    elseif ($Tag -eq 'b' -or $Tag -eq 'beta') { $Rank = 1 }
    else { $Rank = 2 }
    $Number = 0
    if ($Match.Groups[3].Value) { $Number = [long]$Match.Groups[3].Value }
    return @{ Release = $Release; Rank = $Rank; Number = $Number }
}

# $true when $Version is older than $Than, $false when it is not, $null when either is not a version.
function Test-KrellbotVersionOlder([string]$Version, [string]$Than) {
    $Mine = Get-KrellbotVersionKey $Version
    $Needed = Get-KrellbotVersionKey $Than
    if ($null -eq $Mine -or $null -eq $Needed) { return $null }
    $Length = [Math]::Max($Mine.Release.Count, $Needed.Release.Count)
    for ($i = 0; $i -lt $Length; $i++) {
        $x = 0
        if ($i -lt $Mine.Release.Count) { $x = $Mine.Release[$i] }
        $y = 0
        if ($i -lt $Needed.Release.Count) { $y = $Needed.Release[$i] }
        if ($x -lt $y) { return $true }
        if ($x -gt $y) { return $false }
    }
    if ($Mine.Rank -ne $Needed.Rank) { return ($Mine.Rank -lt $Needed.Rank) }
    return ($Mine.Number -lt $Needed.Number)
}

$DataRoot = [Environment]::GetEnvironmentVariable('KRELLBOT_HOME')
if (-not $DataRoot) {
    $DataRoot = Join-Path ([Environment]::GetFolderPath('UserProfile')) '.krellbot'
}
$LiveMarker = Join-Path $DataRoot 'live-state-marker.json'
if (Test-Path -LiteralPath $LiveMarker) {
    $NeededBuild = $null
    $LiveVenues = @()
    try {
        $Marker = Get-Content -LiteralPath $LiveMarker -Raw -Encoding UTF8 | ConvertFrom-Json
        $NeededBuild = [string]$Marker.oldest_build
        if ($Marker.venues) {
            $LiveVenues = @($Marker.venues.PSObject.Properties | ForEach-Object { $_.Name })
        }
    } catch {
        $NeededBuild = $null
    }
    $Where = 'your exchange'
    if ($LiveVenues.Count -gt 0) { $Where = $LiveVenues -join ', ' }
    if (-not $NeededBuild -or $null -eq (Get-KrellbotVersionKey $NeededBuild)) {
        Fail "this Krellbot home ($DataRoot) holds live trading state, and $LiveMarker, which names the build that can manage it, cannot be read. Restore that file from a home backup, then install again. Any stop resting at $Where stays there."
    }
    # Each answer counts only when the launcher also exits 0.
    $ThisBuild = $null
    try {
        $VersionOut = @(& $Exe --version)
        if ($LASTEXITCODE -eq 0 -and $VersionOut.Count -ge 1) { $ThisBuild = ([string]$VersionOut[0]).Trim() }
    } catch {
        $ThisBuild = $null
    }
    $Older = Test-KrellbotVersionOlder $ThisBuild $NeededBuild
    if ($null -eq $Older) {
        Fail "this Krellbot home ($DataRoot) holds live trading state on $Where that only Krellbot $NeededBuild or later can manage, and this archive's version could not be read. Keep or reinstall Krellbot $NeededBuild or later. Any stop resting at $Where stays there."
    }
    if ($Older) {
        Fail "this Krellbot home ($DataRoot) holds live trading state on $Where that only Krellbot $NeededBuild or later can manage, and this archive is Krellbot $ThisBuild. A downgrade would leave that position with no build that manages it. Keep or reinstall Krellbot $NeededBuild or later. Any stop resting at $Where stays there."
    }
    $Capability = $null
    try {
        $CapabilityOut = @(& $Exe --live-capability)
        if ($LASTEXITCODE -eq 0 -and $CapabilityOut.Count -eq 1) { $Capability = [string]$CapabilityOut[0] }
    } catch {
        $Capability = $null
    }
    if ($Capability -ceq 'paper') {
        Fail "this Krellbot home ($DataRoot) holds live trading state on $Where that only Krellbot $NeededBuild or later, with live trading on, can manage, and this archive is Krellbot $ThisBuild, a build that cannot trade live. Installing it would leave that position with no build that manages it. Keep or reinstall Krellbot $NeededBuild or later with live trading on. Any stop resting at $Where stays there."
    }
    if ($Capability -cne 'live') {
        Fail "this Krellbot home ($DataRoot) holds live trading state on $Where that only Krellbot $NeededBuild or later, with live trading on, can manage, and this archive (Krellbot $ThisBuild) could not say whether it manages live trading. Keep or reinstall Krellbot $NeededBuild or later with live trading on. Any stop resting at $Where stays there."
    }
}

# --- destination ------------------------------------------------------------

$LocalAppData = [Environment]::GetFolderPath('LocalApplicationData')
if (-not $LocalAppData) {
    Fail "could not resolve the per-user LOCALAPPDATA location."
}
$Destination = Join-Path $LocalAppData 'Krellbot'

# Refuse nesting in either direction: copying a tree into itself (or
# installing onto the extracted archive itself) corrupts the payload.
$SourceFull = [System.IO.Path]::GetFullPath($Source).TrimEnd('\') + '\'
$DestinationFull = [System.IO.Path]::GetFullPath($Destination).TrimEnd('\') + '\'
if ($SourceFull -eq $DestinationFull) {
    Fail "the install destination is the same folder as the extracted archive ($Destination). Choose a different extraction folder or move the archive out of LOCALAPPDATA\Krellbot."
}
if ($DestinationFull.StartsWith($SourceFull, [System.StringComparison]::OrdinalIgnoreCase)) {
    Fail "the destination is inside the extracted archive ($Destination inside $Source); refusing to copy a tree into itself."
}
if ($SourceFull.StartsWith($DestinationFull, [System.StringComparison]::OrdinalIgnoreCase)) {
    Fail "the extracted archive is inside the destination ($Source inside $Destination); refusing to install over the source."
}

# Refuse a pre-existing symlink/reparse-point destination that points
# elsewhere: following it would write outside LOCALAPPDATA.
if (Test-Path -LiteralPath $Destination) {
    $Item = Get-Item -LiteralPath $Destination -Force
    if ($Item.Attributes -band [System.IO.FileAttributes]::ReparsePoint) {
        Fail "'$Destination' is a link to another location; refusing to install through it."
    }
    if (-not ($Item.PSIsContainer)) {
        Fail "'$Destination' exists and is not a folder."
    }
}

# --- install ----------------------------------------------------------------

Write-Host "Installing Krellbot to: $Destination"
$Staging = "$Destination.updating.$PID"
$Previous = "$Destination.old"
$SavedPrevious = "$Destination.old.saved.$PID"
if (Test-Path -LiteralPath $Staging) {
    Fail "temporary install folder already exists: $Staging"
}
if (Test-Path -LiteralPath $SavedPrevious) {
    Fail "temporary previous installation folder already exists: $SavedPrevious"
}
if (Test-Path -LiteralPath $Previous) {
    $PreviousItem = Get-Item -LiteralPath $Previous -Force
    if (($PreviousItem.Attributes -band [System.IO.FileAttributes]::ReparsePoint) -or -not $PreviousItem.PSIsContainer) {
        Fail "previous installation path is not a regular folder: $Previous"
    }
    if (-not (Test-Path -LiteralPath $Destination)) {
        Fail "restore the previous installation at $Previous before installing again."
    }
}
New-Item -ItemType Directory -Path $Staging | Out-Null

# Robocopy mirrors the full one-dir payload; /E includes empty dirs,
# /NFL /NDL /NJH /NJS keep the console readable. Exit codes 0-7 are
# success for robocopy; anything else is a real failure.
& robocopy $Source $Staging /E /NFL /NDL /NJH /NJS /NP /R:2 /W:1 | Out-Null
if ($LASTEXITCODE -ge 8) {
    Remove-Item -LiteralPath $Staging -Recurse -Force
    Fail "robocopy failed with exit code $LASTEXITCODE."
}

if (-not (Test-Path -LiteralPath (Join-Path $Staging 'krellbot.exe') -PathType Leaf) -or
    -not (Test-Path -LiteralPath (Join-Path $Staging '_internal') -PathType Container)) {
    Remove-Item -LiteralPath $Staging -Recurse -Force
    Fail "the staged program is incomplete."
}

try {
    if (Test-Path -LiteralPath $Previous) {
        Move-Item -LiteralPath $Previous -Destination $SavedPrevious
    }
    if (Test-Path -LiteralPath $Destination) {
        Move-Item -LiteralPath $Destination -Destination $Previous
    }
    Move-Item -LiteralPath $Staging -Destination $Destination
} catch {
    if (-not (Test-Path -LiteralPath $Destination) -and (Test-Path -LiteralPath $Previous)) {
        try { Move-Item -LiteralPath $Previous -Destination $Destination } catch {}
    }
    if (-not (Test-Path -LiteralPath $Previous) -and (Test-Path -LiteralPath $SavedPrevious)) {
        try { Move-Item -LiteralPath $SavedPrevious -Destination $Previous } catch {}
    }
    if (Test-Path -LiteralPath $Staging) {
        Remove-Item -LiteralPath $Staging -Recurse -Force
    }
    Fail "could not replace the installed program; check the previous installation folders."
}
if (Test-Path -LiteralPath $SavedPrevious) {
    Remove-Item -LiteralPath $SavedPrevious -Recurse -Force
}

$InstalledExe = Join-Path $Destination 'krellbot.exe'
if (-not (Test-Path -LiteralPath $InstalledExe -PathType Leaf)) {
    Fail "the installed executable is missing after the copy."
}

# --- Start menu shortcut ----------------------------------------------------

$Programs = [Environment]::GetFolderPath('Programs')
if ($Programs) {
    $ShortcutDir = $Programs
    $ShortcutPath = Join-Path $ShortcutDir 'Krellbot.lnk'
    $Shell = New-Object -ComObject WScript.Shell
    $Shortcut = $Shell.CreateShortcut($ShortcutPath)
    $Shortcut.TargetPath = $InstalledExe
    # A safe, always-present working directory: the install folder
    # itself. Never a network path, never the Windows directory.
    $Shortcut.WorkingDirectory = $Destination
    $Shortcut.Description = 'Krellbot local workstation'
    $Shortcut.Save()
    Write-Host "Start menu shortcut created: $ShortcutPath"
} else {
    Write-Host "Start menu folder not available; the program is still installed at:"
    Write-Host "  $InstalledExe"
}

Write-Host ""
Write-Host "Installed. Launch from the Start menu (Krellbot) or run:"
Write-Host "  `"$InstalledExe`""
Write-Host "With no arguments the program starts the local workstation and"
Write-Host "opens it in your browser. Stop it with Ctrl+C in its window."
Write-Host "Your Krellbot data is untouched and continues to be used."
exit 0
