#!/bin/sh
# refresh-mac-audio.sh — manually rebuild the macOS audio helper.
#
# NOTE: dazzle auto-rebuilds the helper at startup whenever
# audio-macos.swift's hash changes (see ensure_mac_helper_built in
# dazzle/audio.py), so this script is rarely needed — it exists for
# forcing a rebuild by hand (CI checks, debugging).
#
# The helper is deliberately left UNSIGNED: macOS ties the Screen
# Recording permission grant to an ad-hoc signature's cdhash, so
# signing would reset the permission on every rebuild. Unsigned +
# same install path keeps an existing grant intact.

set -u

APP_ROOT=$(cd "$(dirname "$0")/.." && pwd)
SWIFT_SRC="$APP_ROOT/dazzle/audio-macos.swift"
OUT_DIR="$APP_ROOT/dazzle/native/bin"
OUT_BIN="$OUT_DIR/dazzle_audio"

say()  { printf 'refresh-mac-audio: %s\n' "$*"; }
fail() { printf 'refresh-mac-audio: ERROR: %s\n' "$*" >&2; exit 1; }

if [ "$(uname -s)" != "Darwin" ]; then
    fail "macOS only — this script rebuilds the ScreenCaptureKit helper."
fi

if [ ! -f "$SWIFT_SRC" ]; then
    fail "$SWIFT_SRC not found — run ./install.sh from the repo root."
fi

if ! swiftc --version >/dev/null 2>&1; then
    fail "no working swiftc. Install Apple Command Line Tools:\
  xcode-select --install   ...then re-run this script. (If full\
 Xcode is installed but broken, try: sudo xcode-select --switch\
 /Library/Developer/CommandLineTools)"
fi

say "using $(swiftc --version 2>/dev/null | head -n1)"
mkdir -p "$OUT_DIR"
say "compiling audio helper (unsigned — preserves permission grant)..."
if ! swiftc -O -o "$OUT_BIN" "$SWIFT_SRC" 2>"$OUT_DIR/build.log"; then
    say "compile failed — see $OUT_DIR/build.log"
    say "(If the log shows _XPCTypeBool / Mercury errors, the"
    say "developer-tools directory is pointed at a broken Xcode.app:"
    say "  sudo xcode-select --switch /Library/Developer/CommandLineTools)"
    exit 1
fi

shasum -a 256 "$SWIFT_SRC" | awk '{print $1}' > "$OUT_BIN.sha256"

# Smoke test (same contract as install.sh): 6s, exit 0 ok,
# exit 2 = permission pending (expected before first approval).
"$OUT_BIN" --verbose &
HP=$!
sleep 6
if kill -0 "$HP" 2>/dev/null; then
    kill "$HP" 2>/dev/null
    say "OK: helper running."
elif wait "$HP"; then
    say "OK: helper exited cleanly."
else
    RC="$(wait "$HP" 2>/dev/null; echo $?)"
    if [ "$RC" = "2" ]; then
        say "OK: helper exits with 'permission pending' — expected."
    else
        say "WARNING: unexpected exit code $RC — check $OUT_DIR/build.log."
    fi
fi

say "done. (dazzle auto-rebuilds the helper when the source changes;"
say "you rarely need this script.)"
