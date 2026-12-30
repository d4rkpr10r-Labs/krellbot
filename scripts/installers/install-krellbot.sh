#!/usr/bin/env bash
# Krellbot local installer (Linux, per-user).
#
# Run from the EXTRACTED release archive (the folder that contains the
# `krellbot` executable and `_internal/`). The install is per-user:
#
#   - destination is $KRELLBOT_INSTALL_DIR if set, otherwise
#     ${XDG_DATA_HOME:-$HOME/.local/share}/Krellbot — a location the
#     user owns. No sudo, no root, no writes to system directories.
#   - the full one-dir payload is copied with permissions preserved;
#     nothing is downloaded and no network access happens.
#   - an XDG application entry (~/.local/share/applications/krellbot.desktop)
#     is written so Krellbot appears in the applications menu, and a
#     clickable "Launch Krellbot" file is placed on the Desktop when a
#     Desktop directory exists.
#   - user data is preserved: KRELLBOT_HOME (~/.krellbot by default),
#     packs, journal and settings are never written or deleted here.
#     Re-running the installer replaces program files only.
#   - a downgrade never strands a live position: when the data home's
#     live-state-marker.json names a newer build than this archive, or this
#     archive's build cannot trade live, the install is refused before
#     anything is copied. That file is only read.
#
# Signing (Linux): Linux archives carry no platform code signature, and
# this script verifies no publisher identity. The archive SHA-256 the
# user's source published is the integrity check, done before extract.
# Signing is stated per platform; a signed build for another platform
# says nothing about this one. On install the script says so.
#
# Other platforms: on macOS there is no installer script (run ./krellbot
# from the extracted archive; see the macOS section of INSTALL.txt). On
# Windows, run Install-Krellbot.cmd from the Windows archive.
#
# Exit codes: 0 installed, 1 refused (unsafe source/destination, missing
# payload, or a build older than the home's live state needs), 2 usage.

set -u

fail() {
    printf 'Install refused: %s\n' "$1" >&2
    printf 'Installation did not complete.\n' >&2
    exit 1
}

usage() {
    printf 'Usage: ./install-krellbot.sh [DESTDIR]\n' >&2
    printf 'DESTDIR defaults to ${XDG_DATA_HOME:-$HOME/.local/share}/Krellbot\n' >&2
    exit 2
}

[ $# -le 1 ] || usage

# --- locate the payload (this script's own directory) -----------------------

script_path=${BASH_SOURCE[0]:-$0}
if command -v readlink >/dev/null 2>&1; then
    resolved=$(readlink -f -- "$script_path" 2>/dev/null || printf '%s' "$script_path")
else
    resolved=$script_path
fi
SOURCE=$(cd -- "$(dirname -- "$resolved")" >/dev/null 2>&1 && pwd -P) || fail "could not determine the script directory."

[ -n "${SOURCE}" ] || fail "could not determine the script directory."
[ -f "$SOURCE/krellbot" ] || fail "'krellbot' executable not found next to the installer ($SOURCE). Extract the FULL archive and run install-krellbot.sh from inside it."
[ -x "$SOURCE/krellbot" ] || fail "'$SOURCE/krellbot' is present but not executable; re-extract the archive with permissions preserved."
[ -d "$SOURCE/_internal" ] || fail "'_internal' runtime folder not found next to the installer ($SOURCE)."

case "$(uname -s)" in
    Linux*) : ;;
    Darwin*) fail "this installer is for Linux (uname: Darwin). On macOS there is no installer script: run ./krellbot from the extracted archive, as the macOS section of INSTALL.txt describes." ;;
    *) fail "this installer is for Linux (uname: $(uname -s)). On Windows, run Install-Krellbot.cmd from the Windows archive." ;;
esac

# --- live-state guard (reads the data home, never writes it) ------------------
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

# Sets kb_rel (release numbers, trailing zeros dropped), kb_rank and kb_num;
# returns 1 when $1 is not a version in that form.
kb_version_split() {
    local v re rel tag num n i
    # Normalized versions need no subprocesses, including under Git Bash.
    v=$1
    if [[ $v == *[[:space:][:upper:]]* ]]; then
        v=$(printf '%s' "$1" | tr -d '[:space:]' | tr '[:upper:]' '[:lower:]')
    fi
    v=${v#v}
    re='^([0-9]+(\.[0-9]+)*)([-_.]?(alpha|a|beta|b|preview|pre|rc|c)[-_.]?([0-9]*))?$'
    [[ $v =~ $re ]] || return 1
    rel=${BASH_REMATCH[1]}
    tag=${BASH_REMATCH[4]}
    num=${BASH_REMATCH[5]}
    IFS=. read -r -a kb_parts <<< "$rel"
    n=${#kb_parts[@]}
    while [ "$n" -gt 1 ] && [ "$((10#${kb_parts[n-1]}))" -eq 0 ]; do
        n=$((n - 1))
    done
    kb_rel=()
    for ((i = 0; i < n; i++)); do
        kb_rel+=("$((10#${kb_parts[i]}))")
    done
    case $tag in
        '') kb_rank=3 ;;
        a|alpha) kb_rank=0 ;;
        b|beta) kb_rank=1 ;;
        *) kb_rank=2 ;;
    esac
    kb_num=$((10#${num:-0}))
    return 0
}

# Returns 0 when $1 is older than $2, 1 when it is not, 2 when either is not a version.
kb_version_older() {
    local -a a b
    local a_rank a_num i len x y
    kb_version_split "$1" || return 2
    a=("${kb_rel[@]}")
    a_rank=$kb_rank
    a_num=$kb_num
    kb_version_split "$2" || return 2
    b=("${kb_rel[@]}")
    len=${#a[@]}
    [ "${#b[@]}" -le "$len" ] || len=${#b[@]}
    for ((i = 0; i < len; i++)); do
        x=${a[i]:-0}
        y=${b[i]:-0}
        [ "$x" -ge "$y" ] || return 0
        [ "$x" -le "$y" ] || return 1
    done
    [ "$a_rank" -eq "$kb_rank" ] || { [ "$a_rank" -lt "$kb_rank" ] && return 0; return 1; }
    [ "$a_num" -lt "$kb_num" ] && return 0
    return 1
}

data_home=${KRELLBOT_HOME:-$HOME/.krellbot}
live_marker=$data_home/live-state-marker.json
if [ -e "$live_marker" ] || [ -L "$live_marker" ]; then
    needed=$(grep -o '"oldest_build"[[:space:]]*:[[:space:]]*"[^"]*"' "$live_marker" 2>/dev/null | head -n 1 | sed 's/.*:[[:space:]]*"\([^"]*\)"$/\1/')
    live_venues=$(grep -o '"[A-Za-z0-9_.-]*"[[:space:]]*:[[:space:]]*\[' "$live_marker" 2>/dev/null | sed 's/^"\([^"]*\)".*/\1/' | tr '\n' ' ' | sed 's/ *$//; s/ /, /g')
    where=${live_venues:-your exchange}
    if [ -z "$needed" ]; then
        fail "this Krellbot home ($data_home) holds live trading state, and $live_marker, which names the build that can manage it, cannot be read. Restore that file from a home backup, then install again. Any stop resting at $where stays there."
    fi
    # Each answer counts only when the launcher also exits 0.
    if command -v timeout >/dev/null 2>&1; then
        this_build=$(timeout 60 "$SOURCE/krellbot" --version 2>/dev/null) || this_build=
    else
        this_build=$("$SOURCE/krellbot" --version 2>/dev/null) || this_build=
    fi
    this_build=$(printf '%s\n' "$this_build" | head -n 1 | tr -d '[:space:]')
    kb_version_older "$this_build" "$needed"
    case $? in
        0) fail "this Krellbot home ($data_home) holds live trading state on $where that only Krellbot $needed or later can manage, and this archive is Krellbot $this_build. A downgrade would leave that position with no build that manages it. Keep or reinstall Krellbot $needed or later. Any stop resting at $where stays there." ;;
        1) : ;;
        *) fail "this Krellbot home ($data_home) holds live trading state on $where that only Krellbot $needed or later can manage, and this archive's version (${this_build:-unknown}) could not be read. Keep or reinstall Krellbot $needed or later. Any stop resting at $where stays there." ;;
    esac
    if command -v timeout >/dev/null 2>&1; then
        capability=$(timeout 60 "$SOURCE/krellbot" --live-capability 2>/dev/null) || capability=
    else
        capability=$("$SOURCE/krellbot" --live-capability 2>/dev/null) || capability=
    fi
    case $capability in
        live) : ;;
        paper) fail "this Krellbot home ($data_home) holds live trading state on $where that only Krellbot $needed or later, with live trading on, can manage, and this archive is Krellbot $this_build, a build that cannot trade live. Installing it would leave that position with no build that manages it. Keep or reinstall Krellbot $needed or later with live trading on. Any stop resting at $where stays there." ;;
        *) fail "this Krellbot home ($data_home) holds live trading state on $where that only Krellbot $needed or later, with live trading on, can manage, and this archive (Krellbot $this_build) could not say whether it manages live trading. Keep or reinstall Krellbot $needed or later with live trading on. Any stop resting at $where stays there." ;;
    esac
fi

# --- destination -------------------------------------------------------------

data_base=${XDG_DATA_HOME:-$HOME/.local/share}
[ -n "${data_base}" ] || fail "could not resolve a per-user data location (HOME/XDG_DATA_HOME)."

if [ $# -eq 1 ]; then
    DEST=$1
else
    DEST=$data_base/Krellbot
fi

case "$DEST" in
    -h|--help) usage ;;
esac

[ -n "$DEST" ] || fail "empty destination path."
case "$DEST" in
    *$'\n'*) fail "destination contains a newline." ;;
esac
case "$SOURCE" in
    *$'\n'*) fail "source contains a newline." ;;
esac

abs_dest_parent=$(dirname -- "$DEST")
mkdir -p -- "$abs_dest_parent" || fail "could not create the destination parent directory: $abs_dest_parent"
abs_dest=$(cd -- "$abs_dest_parent" >/dev/null 2>&1 && pwd -P) || fail "destination parent directory does not exist: $abs_dest_parent"
DEST=$abs_dest/$(basename -- "$DEST")

# Refuse unsafe nesting in either direction.
if [ "$SOURCE" = "$DEST" ]; then
    fail "the install destination is the same folder as the extracted archive ($DEST)."
fi
case "$DEST/" in
    "$SOURCE"/*) fail "the destination is inside the extracted archive ($DEST inside $SOURCE)." ;;
esac
case "$SOURCE/" in
    "$DEST"/*) fail "the extracted archive is inside the destination ($SOURCE inside $DEST)." ;;
esac

# Refuse a destination that is a symlink (or a path through one) to
# somewhere else: following it would write outside the chosen prefix.
if [ -L "$DEST" ] || [ -e "$DEST" ] && [ ! -d "$DEST" ]; then
    if [ -L "$DEST" ]; then
        fail "'$DEST' is a symbolic link; refusing to install through it."
    fi
    fail "'$DEST' exists and is not a directory."
fi
if [ -d "$DEST" ]; then
    link_target=$(readlink -- "$DEST" 2>/dev/null || true)
    [ -z "$link_target" ] || fail "'$DEST' is a symbolic link; refusing to install through it."
fi
if [ -L "$DEST.old" ] || { [ -e "$DEST.old" ] && [ ! -d "$DEST.old" ]; }; then
    fail "previous installation path is not a regular folder: $DEST.old"
fi
if [ -d "$DEST.old" ] && [ ! -d "$DEST" ]; then
    fail "restore the previous installation at $DEST.old before installing again."
fi

# --- install -----------------------------------------------------------------

printf 'Installing Krellbot to: %s\n' "$DEST"

# Copy the full one-dir payload. -a preserves the executable bit on the
# launcher; the temp-directory dance makes the replacement atomic-ish so
# a failed copy cannot leave a half-replaced program behind.
tmp_dest=$DEST.updating.$$
saved_previous=$DEST.old.saved.$$
if [ -e "$tmp_dest" ] || [ -L "$tmp_dest" ] || [ -e "$saved_previous" ] || [ -L "$saved_previous" ]; then
    fail "temporary install paths already exist."
fi
if ! cp -a -- "$SOURCE/." "$tmp_dest"; then
    rm -rf -- "$tmp_dest"
    fail "copying the program files failed."
fi
if [ -d "$DEST.old" ] && ! mv -- "$DEST.old" "$saved_previous"; then
    rm -rf -- "$tmp_dest"
    fail "could not preserve the previous installation."
fi
if [ -d "$DEST" ] && ! mv -- "$DEST" "$DEST.old"; then
    [ ! -d "$saved_previous" ] || mv -- "$saved_previous" "$DEST.old" || true
    rm -rf -- "$tmp_dest"
    fail "could not move the current installation; check the previous installation folders."
fi
if ! mv -- "$tmp_dest" "$DEST"; then
    [ ! -d "$DEST.old" ] || mv -- "$DEST.old" "$DEST" || true
    if [ ! -e "$DEST.old" ] && [ -d "$saved_previous" ]; then
        mv -- "$saved_previous" "$DEST.old" || true
    fi
    rm -rf -- "$tmp_dest"
    fail "installing the program files failed; check the previous installation folders."
fi
rm -rf -- "$saved_previous"
[ -x "$DEST/krellbot" ] || fail "the installed executable is missing after the copy."
[ -d "$DEST/_internal" ] || fail "the installed runtime folder is missing after the copy."

# --- XDG application entry ----------------------------------------------------

apps_dir=$data_base/applications
mkdir -p -- "$apps_dir"
desktop_file=$apps_dir/krellbot.desktop
dest_exec=$DEST/krellbot
# Desktop-entry Exec values quote arguments and escape per the spec; a
# single desktop-file escape of spaces via quoted string is the widely
# implemented form. Backslashes and quotes are rejected outright so the
# quoting cannot be subverted.
case "$dest_exec" in
    *\\*|*\"*|*\'*) fail "install path contains characters the desktop entry cannot quote safely: $dest_exec" ;;
esac
cat > "$desktop_file" <<DESKTOP
[Desktop Entry]
Type=Application
Version=1.0
Name=Krellbot
GenericName=Local crypto workstation
Comment=Run the Krellbot workstation locally (loopback only)
Exec="$dest_exec"
Path=$DEST
Terminal=true
Categories=Office;Finance;
StartupWMClass=krellbot
DESKTOP
chmod 0755 -- "$desktop_file" 2>/dev/null || true
printf 'Application menu entry created: %s\n' "$desktop_file"

# Refresh the menu database when the tool exists (best-effort only).
if command -v update-desktop-database >/dev/null 2>&1; then
    update-desktop-database "$apps_dir" >/dev/null 2>&1 || true
fi

# --- clickable Desktop launcher ----------------------------------------------

desktop_dir=""
user_dirs=${XDG_CONFIG_HOME:-$HOME/.config}
if [ -f "$user_dirs/user-dirs.dirs" ]; then
    # Read only the XDG_DESKTOP_DIR line; do not execute the file.
    line=$(grep -m1 '^XDG_DESKTOP_DIR=' "$user_dirs/user-dirs.dirs" 2>/dev/null || true)
    if [ -n "$line" ]; then
        raw=${line#XDG_DESKTOP_DIR=}
        raw=${raw#\"}
        raw=${raw%\"}
        case "$raw" in
            \$HOME/*) desktop_dir=$HOME/${raw#\$HOME/} ;;
            /*) desktop_dir=$raw ;;
        esac
    fi
fi
[ -n "$desktop_dir" ] || desktop_dir=$HOME/Desktop
if [ -d "$desktop_dir" ] && [ ! -L "$desktop_dir" ]; then
    launch_file=$desktop_dir/Launch-Krellbot.desktop
    cat > "$launch_file" <<LAUNCH
[Desktop Entry]
Type=Application
Version=1.0
Name=Launch Krellbot
Comment=Start the local Krellbot workstation and open it in your browser
Exec="$dest_exec"
Path=$DEST
Terminal=true
StartupWMClass=krellbot
LAUNCH
    chmod 0755 -- "$launch_file" 2>/dev/null || true
    printf 'Desktop launcher created: %s\n' "$launch_file"
else
    printf 'No Desktop directory found; launch from the applications menu or run:\n  %s\n' "$dest_exec"
fi

printf '\nInstalled.\n'
printf 'Launch Krellbot from your applications menu, the Desktop file, or run:\n  %s\n' "$dest_exec"
printf 'With no arguments it starts the local workstation (127.0.0.1 only)\nand opens it in your browser. Stop it with Ctrl+C.\n'
printf 'Your Krellbot data is untouched and continues to be used.\n'
printf 'Signing: this Linux build is not signed. Linux archives carry no platform\ncode signature; the archive SHA-256 your source published is the integrity check.\n'
exit 0
