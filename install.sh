#!/bin/sh
# install.sh — one-shot setup for dazzle on macOS and Linux.
#
# Does everything needed from a fresh clone:
#   1. platform check (macOS 13+ gets the audio helper; Linux needs
#      nothing extra; other platforms unsupported here)
#   2. python3 venv at .venv (works around Homebrew Python's broken
#      ensurepip) + pip install -r requirements.txt
#   3. macOS only: ensure a working Swift toolchain (repairs broken
#      or missing Command Line Tools with clear user guidance), then
#      compile the ScreenCaptureKit audio helper into
#      dazzle/native/bin/, ad-hoc sign it, clear any Finder quarantine
#      xattr, smoke-test it
#
# After this:  ./run.sh   (or .venv/bin/python main.py)
#
# NOTE (macOS): every REBUILD of the audio helper (i.e. every re-run
# of this script or refresh-mac-audio.sh) invalidates macOS's Screen
# Recording permission grant for the helper binary — the OS binds the
# grant to the exact binary. After rebuilding, re-approve dazzle_audio
# under System Settings > Privacy & Security > Screen Recording and
# restart dazzle.
#
# Failure policy: every step degrades with a clear message. dazzle
# always runs; worst case it captures no audio (mic fallback on mac,
# or silence if the loopback tooling is missing on Linux).

set -u

APP_ROOT=$(cd "$(dirname "$0")" && pwd)
VENV="$APP_ROOT/.venv"
PY="$VENV/bin/python"
SWIFT_SRC="$APP_ROOT/dazzle/audio-macos.swift"
OUT_DIR="$APP_ROOT/dazzle/native/bin"
OUT_BIN="$OUT_DIR/dazzle_audio"

say()  { printf 'install: %s\n' "$*"; }
fail() { printf 'install: ERROR: %s\n' "$*" >&2; exit 1; }

OS=$(uname -s)

# ---- 1. platform gate ------------------------------------------------
case "$OS" in
    Darwin)
        MAJOR=$(sw_vers -productVersion | cut -d. -f1)
        if [ "$MAJOR" -lt 13 ]; then
            say "macOS $(sw_vers -productVersion): system-audio capture \
needs 13+. Continuing — the app will use microphone fallback."
            DO_HELPER=0
        else
            DO_HELPER=1
        fi
        ;;
    Linux)
        DO_HELPER=0
        ;;
    *)
        fail "unsupported platform ($OS). On Windows, run: \
python -m venv .venv && .venv\\Scripts\\pip install -r requirements.txt"
        ;;
esac

# ---- 1b. macOS quarantine check --------------------------------------
# Files extracted from a downloaded zip carry the com.apple.quarantine
# xattr; Gatekeeper can then block even an ad-hoc-signed helper that
# we compile ourselves. Cloning via git never sets the xattr, so only
# warn+fix when it is actually present.
if [ "$OS" = "Darwin" ] && command -v xattr >/dev/null 2>&1; then
    if [ -n "$(xattr -p com.apple.quarantine "$APP_ROOT/dazzle" 2>/dev/null)" ]; then
        say "this copy of dazzle came from a downloaded archive (zip),"
        say "so macOS may block the compiled audio helper (Gatekeeper)."
        say "Fixing: removing the quarantine marker from the tree..."
        if xattr -dr com.apple.quarantine "$APP_ROOT" 2>/dev/null; then
            say "quarantine marker removed — OK."
        else
            fail "could not clear the quarantine marker. Clone the repo\
 directly with git instead:  git clone <repo-url>  — downloaded zips\
 are not supported for building the audio helper."
        fi
    fi
fi

# ---- 2. python + venv + deps -----------------------------------------
command -v python3 >/dev/null 2>&1 \
    || fail "python3 not found. Install Python 3.10+ \
(macOS: brew install python or python.org; Linux: your package manager)."

create_venv_standard() {
    python3 -m venv "$VENV" 2>/dev/null
}

create_venv_fallback() {
    # Homebrew Pythons ship a broken/disabled ensurepip: 'python3 -m
    # venv' dies inside ensurepip. Work around it: build the venv
    # WITHOUT pip, then bootstrap pip from the official get-pip.py.
    say "standard venv failed (Homebrew Python without pip) —"
    say "trying the --without-pip route + get-pip.py bootstrap..."
    rm -rf "$VENV"
    python3 -m venv --without-pip "$VENV" 2>/dev/null || return 1
    GETPIP="$VENV/get-pip.py"
    curl -fsSL -o "$GETPIP" https://bootstrap.pypa.io/get-pip.py \
        || fail "could not download get-pip.py (network?)"
    "$PY" "$GETPIP" --quiet || {
        rm -f "$GETPIP"
        return 1
    }
    rm -f "$GETPIP"
    return 0
}

if [ ! -x "$PY" ]; then
    say "creating virtualenv at .venv ..."
    if create_venv_standard; then
        :
    elif create_venv_fallback; then
        say "venv created (pip bootstrapped via get-pip.py)."
    else
        fail "venv creation failed. If you use Homebrew Python, try:
  brew reinstall python3
or install python from python.org, then re-run this script."
    fi
fi

# belt-and-braces: venv exists but somehow has no pip module.
# Checks the MODULE, not the bin/pip console script (which some
# venvs legitimately lack).
if ! "$PY" -m pip --version >/dev/null 2>&1; then
    say "venv has no pip — bootstrapping..."
    curl -fsSL -o "$VENV/get-pip.py" https://bootstrap.pypa.io/get-pip.py \
        || fail "could not download get-pip.py (network?)"
    "$PY" "$VENV/get-pip.py" --quiet || fail "pip bootstrap failed"
    rm -f "$VENV/get-pip.py"
fi

say "installing requirements (this can take a minute)..."
# Always invoke pip as a module of the venv python: the bin/pip
# console script is missing on some venvs and adds nothing but a
# failure mode.
"$PY" -m pip install --upgrade pip >/dev/null 2>&1 || true
# Prefer the locked dependency set (byte-identical installs on every
# machine); fall back to the loose requirements.txt when absent.
LOCK="$APP_ROOT/requirements.lock.txt"
if [ -f "$LOCK" ]; then
    say "installing from locked dependency set (requirements.lock.txt)..."
    "$PY" -m pip install -r "$LOCK" \
        || fail "locked dependency install failed — is the lock for a\
 compatible Python? Regenerate it (see requirements.in header) or\
 delete it to fall back to requirements.txt."
else
    say "requirements.lock.txt not found — using loose requirements.txt."
    "$PY" -m pip install -r "$APP_ROOT/requirements.txt" \
        || fail "dependency install failed — check requirements.txt"
fi

# ---- 3. macOS helper: toolchain + compile + sign + smoke test --------
# ensure_swiftc gets a WORKING swiftc on PATH by whichever route the
# machine allows, explaining each step to the user:
#   a. swiftc already works            -> nothing to do
#   b. CLTs installed but xcode-select points at a broken Xcode.app
#      (symptoms: _XPCTypeBool / Mercury / CoreDevice dlopen errors)
#      -> sudo switch to CommandLineTools (password prompt)
#   c. no CLTs -> install via softwareupdate with sudo (password
#      prompt), falling back to the xcode-select --install GUI dialog
#      and waiting for the user to click through it
# Returns 0 when swiftc --version succeeds afterwards, 1 otherwise.
ensure_swiftc() {
    swiftc_ok() { swiftc --version >/dev/null 2>&1; }

    if swiftc_ok; then
        return 0
    fi

    SEL=$(xcode-select -p 2>/dev/null || true)
    say "Swift compiler (swiftc) is not currently usable."
    say "Why: dazzle's macOS audio capture is a small Swift helper that"
    say "must be compiled once. Fixing this needs Apple's free Command"
    say "Line Tools (~1 GB download, no full Xcode required)."

    # --- case b: CLTs exist but the active developer dir is broken ---
    if [ -d /Library/Developer/CommandLineTools ] && \
       [ "${SEL#/Library/Developer/CommandLineTools}" != "$SEL" ] &&
       [ -n "$SEL" ]; then
        # SEL points at an Xcode.app (or missing dir) while real CLTs
        # exist — the classic broken-Xcode state.
        say "Your Mac is set to use '$SEL' for developer tools, but that"
        say "toolchain is broken (this is the CoreDevice/Mercury dlopen"
        say "error you'd see from swiftc)."
        say "Fix: switching to the working Command Line Tools. You may"
        say "be asked for your password — that is ONLY the macOS 'sudo'"
        say "prompt, used to change the developer-tools directory."
        if sudo xcode-select --switch /Library/Developer/CommandLineTools \
                >/dev/null 2>&1; then
            say "switched to /Library/Developer/CommandLineTools"
        else
            say "WARNING: switch failed (cancelled or password refused)."
        fi
        if swiftc_ok; then
            return 0
        fi
    fi

    # --- case c: no usable toolchain — install CLTs -------------------
    # Prefer softwareupdate (scriptable) over the GUI dialog; ask the
    # user first since it downloads ~1 GB and needs their password.
    say "Option: install Apple's Command Line Tools (free, one-time,"
    say "about 1 GB). sudo may ask for your password to run the system"
    say "software updater — it is used only to install the Apple"
    say "package, nothing else."
    printf 'install: proceed? [y/N] '
    read -r ans </dev/tty 2>/dev/null || ans=""
    case "$ans" in
        y|Y|yes|YES)
            LIST=$(softwareupdate --list 2>/dev/null || true)
            ITEM=$(printf '%s\n' "$LIST" \
                   | grep -m1 -o '\* Command Line Tools for Xcode-[0-9.]*' \
                   | sed 's/^\* //')
            if [ -n "$ITEM" ]; then
                say "found '$ITEM' — downloading/installing (several"
                say "minutes; watch for a macOS sudo password prompt)..."
                if sudo softwareupdate -i "$ITEM" >/dev/null 2>&1; then
                    say "Command Line Tools installed."
                else
                    say "WARNING: softwareupdate failed — falling back"
                    say "to the graphical installer dialog."
                fi
            else
                say "no CLT package found via softwareupdate — opening"
                say "the graphical installer instead."
            fi
            ;;
        *)
            say "declined — trying the graphical installer instead."
            ;;
    esac

    # GUI dialog route (also the catch-all when softwareupdate missed):
    # xcode-select --install pops Apple's own dialog; the user clicks
    # through it. We wait up to 5 minutes for swiftc to appear.
    if ! swiftc_ok && [ ! -d /Library/Developer/CommandLineTools ]; then
        say "IMPORTANT: a macOS dialog will appear asking to install"
        say "'Command Line Developer Tools'. Click Install and accept"
        say "the license. (If macOS instead offers to install full"
        say "Xcode, pick the Command Line Tools option — it is much"
        say "smaller and is all dazzle needs.)"
        say "Waiting for the install to finish (up to 5 minutes)..."
        xcode-select --install 2>/dev/null || true
        i=0
        while [ "$i" -lt 60 ]; do
            if swiftc_ok; then
                break
            fi
            if [ $((i % 6)) -eq 0 ] && [ "$i" -gt 0 ]; then
                LEFT=$(( (60 - i) * 5 ))
                say "still waiting for the Command Line Tools install\
(${LEFT} seconds left)..."
            fi
            i=$((i + 1))
            sleep 5
        done
    fi

    if swiftc_ok; then
        return 0
    fi

    say "WARNING: still no working swiftc. Skipping the audio helper —"
    say "dazzle will use microphone fallback (you'll be asked for"
    say "Microphone permission; visuals react to room sound only)."
    say "If the Command Line Tools install is STILL RUNNING, let it"
    say "finish, then re-run this script:  ./install.sh"
    say "Otherwise install them manually, then re-run:"
    say "  xcode-select --install"
    say "  (or)  sudo xcode-select --switch /Library/Developer/CommandLineTools"
    return 1
}

if [ "$DO_HELPER" -eq 1 ]; then
    if [ ! -f "$SWIFT_SRC" ]; then
        say "WARNING: $SWIFT_SRC missing — skipping helper build. \
Mic fallback will be used."
    else
        if ensure_swiftc; then
            say "using $(swiftc --version 2>/dev/null | head -n1)"
            mkdir -p "$OUT_DIR"
            say "compiling audio helper..."
            if swiftc -O -o "$OUT_BIN" "$SWIFT_SRC" \
                    2>"$OUT_DIR/build.log"; then
                # The helper is deliberately UNSIGNED: macOS ties the
                # Screen Recording TCC grant to an ad-hoc signature's
                # cdhash, so signing would reset the permission on
                # every rebuild. Unsigned + same path keeps the grant.
                shasum -a 256 "$SWIFT_SRC" | awk '{print $1}' \
                    > "$OUT_BIN.sha256"
                # The helper is unsigned (see note above), so the TCC
                # grant normally SURVIVES this rebuild. Only mention
                # Screen Recording if permission is pending anyway.
                # smoke test: 6s; contract codes: 0 ok, 2 = permission
                # pending (EXPECTED first run), other = problem.
                "$OUT_BIN" --verbose &
                HP=$!
                sleep 6
                if kill -0 "$HP" 2>/dev/null; then
                    kill "$HP" 2>/dev/null
                    say "OK: audio helper running (awaiting Screen \
Recording permission, or already approved)."
                elif wait "$HP"; then
                    say "OK: audio helper exited cleanly (permission \
likely already granted)."
                elif [ "$(wait "$HP" 2>/dev/null; echo $?)" = "2" ]; then
                    say "OK: Screen Recording permission not yet \
granted — expected on first install. Approve under System \
Settings > Privacy & Security > Screen Recording, then restart \
dazzle."
                else
                    say "WARNING: audio helper smoke test failed. \
Check $OUT_DIR/build.log. Mic fallback will be used."
                fi
            else
                say "WARNING: helper compile failed — see \
$OUT_DIR/build.log. Mic fallback will be used."
                say "(If the log shows _XPCTypeBool / Mercury errors, \
the developer-tools directory is still pointed at a broken \
Xcode.app — run:  sudo xcode-select --switch /Library/Developer/CommandLineTools)"
            fi
        else
            say "skipping helper build (no Swift toolchain — see above)."
        fi
    fi
fi

if [ "$OS" = "Linux" ]; then
    say "Linux: loopback uses parec/pw-record automatically \
(no extra setup). If neither exists: sudo apt install \
pipewire-utils (or pulseaudio-utils)."
fi

say "done. start dazzle with:  ./run.sh"
exit 0
