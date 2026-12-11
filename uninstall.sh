#!/bin/sh
# uninstall.sh — reverses install.sh for dazzle on macOS and Linux.
#
# install.sh creates:
#   1. .venv/                      (all pip deps live inside it)
#   2. dazzle/native/bin/          (compiled macOS audio helper,
#                                   build.log, .sha256 sidecar)
#   3. login-keychain cert         'dazzle-codesign' (macOS only, so
#                                   Screen Recording grants survive
#                                   rebuilds)
#   4. removed quarantine xattrs   (macOS only; cannot be restored,
#                                   and removal is harmless)
# At app runtime, per-user data accumulates in:
#   macOS: ~/Library/Application Support/dazzle
#   Linux: ~/.local/share/dazzle
#   (settings.json, scene_settings.json, saved visualizations,
#    screenshots)
#
# This script, each step behind a prompt:
#   1. closes running dazzle processes (matched by executable path
#      inside this checkout, so unrelated work is never killed)
#   2. removes .venv
#   3. removes the compiled audio helper + build artifacts
#   4. optionally clears __pycache__ folders
#   5. optionally removes per-user data (settings/scenes/screenshots)
#   6. optionally deletes the 'dazzle-codesign' certificate (macOS)
# Source code and in-tree .json scene files are never touched.
#
# Style note: POSIX sh (matches install.sh), every destructive step
# asks first — answering N to everything is a safe dry-run.

set -u

APP_ROOT=$(cd "$(dirname "$0")" && pwd)
VENV="$APP_ROOT/.venv"
NATIVE_BIN="$APP_ROOT/dazzle/native/bin"

say()  { printf 'uninstall: %s\n' "$*"; }
warn() { printf 'uninstall: WARNING: %s\n' "$*" >&2; }

OS=$(uname -s)

say "dazzle uninstaller"
say "=================="
say "Source code and .json scene files are NOT touched unless you"
say "answer yes to the questions below. Answering N to everything"
say "is a safe dry-run."
say ""

# ---- 1. running processes --------------------------------------------
# Match by executable path inside APP_ROOT: catches the app AND any
# orphaned audio workers spawned from .venv (both hold venv files
# open). Pure-PID matching alone would risk killing unrelated
# processes; path matching cannot.
PIDS=""
if command -v pgrep >/dev/null 2>&1; then
    # pgrep -f matches the full command line; filter to this tree.
    for pid in $(pgrep -f "$APP_ROOT" 2>/dev/null); do
        [ "$pid" = "$$" ] && continue          # never self-match
        exe=$(ps -p "$pid" -o comm= 2>/dev/null)
        case "$exe" in
            "$APP_ROOT"/*) PIDS="$PIDS $pid" ;;
        esac
    done
fi

if [ -n "$PIDS" ]; then
    say "Running dazzle process(es) found:$PIDS"
    printf 'uninstall: close them now? [y/N] '
    read -r ans
    case "$ans" in
        y|Y|yes|YES)
            for pid in $PIDS; do kill -9 "$pid" 2>/dev/null; done
            sleep 2
            say "closed."
            ;;
        *)
            say "left running — .venv removal may fail if files lock."
            ;;
    esac
else
    say "no running dazzle processes found."
fi

# ---- 2. virtualenv ----------------------------------------------------
if [ -d "$VENV" ]; then
    say "removing $VENV ..."
    rm -rf "$VENV" 2>/dev/null
    if [ -d "$VENV" ]; then
        warn ".venv still present — close running dazzle and re-run."
    else
        say "virtualenv removed."
    fi
else
    say "no .venv found (nothing installed here, or already removed)."
fi

# ---- 3. compiled audio helper artifacts (macOS) ------------------------
if [ -d "$NATIVE_BIN" ]; then
    say "remove compiled audio helper artifacts ($NATIVE_BIN)?"
    printf 'uninstall: [y/N] '
    read -r ans
    case "$ans" in
        y|Y|yes|YES)
            rm -rf "$NATIVE_BIN"
            say "helper artifacts removed."
            ;;
        *) say "kept." ;;
    esac
fi

# ---- 4. cached bytecode ------------------------------------------------
say "remove cached bytecode (__pycache__) folders too?"
printf 'uninstall: [y/N] '
read -r ans
case "$ans" in
    y|Y|yes|YES)
        find "$APP_ROOT" -type d -name __pycache__ \
            -exec rm -rf {} + 2>/dev/null
        say "cleared."
        ;;
    *) : ;;
esac

# ---- 5. per-user data ---------------------------------------------------
case "$OS" in
    Darwin) DATA_DIR="$HOME/Library/Application Support/dazzle" ;;
    *)      DATA_DIR="$HOME/.local/share/dazzle" ;;
esac

if [ -d "$DATA_DIR" ]; then
    say "per-user data found (settings, saved scenes, screenshots):"
    say "  $DATA_DIR"
    printf 'uninstall: delete these too? [y/N] '
    read -r ans
    case "$ans" in
        y|Y|yes|YES)
            rm -rf "$DATA_DIR"
            say "user data removed."
            ;;
        *) say "kept." ;;
    esac
else
    say "no per-user data found."
fi

# ---- 6. codesign certificate (macOS) -----------------------------------
# Only relevant if install.sh created it. Deleting it means a future
# reinstall re-prompts for Screen Recording after each rebuild until a
# new cert is provisioned — safe, just less convenient.
if [ "$OS" = "Darwin" ] && command -v security >/dev/null 2>&1; then
    if security find-certificate -c dazzle-codesign \
            "$HOME/Library/Keychains/login.keychain-db" \
            >/dev/null 2>&1; then
        say "code-signing certificate 'dazzle-codesign' found in the"
        say "login keychain (used so Screen Recording grants survive"
        say "rebuilds)."
        printf 'uninstall: delete it too? [y/N] '
        read -r ans
        case "$ans" in
            y|Y|yes|YES)
                if security delete-certificate -c dazzle-codesign \
                        "$HOME/Library/Keychains/login.keychain-db" \
                        >/dev/null 2>&1; then
                    say "certificate deleted."
                else
                    warn "certificate deletion failed — remove it"
                    warn "manually via Keychain Access if needed."
                fi
                ;;
            *) say "kept." ;;
        esac
    else
        say "no dazzle-codesign certificate found."
    fi
fi

say ""
say "dazzle uninstalled. To reinstall later: ./install.sh"
exit 0
