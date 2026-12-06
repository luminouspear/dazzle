#!/bin/bash
# quit-diag.sh — one-shot diagnosis of dazzle's quit paths.
# Answers three questions in one run:
#   Q1: who owns SIGTERM inside the running app?
#       (pyglet's term_received overwrites our handler — we think.)
#   Q2: when SIGTERM is delivered, does ANY handler run?
#       (expect either "SIGTERM received" or instant default kill)
#   Q3: does the terminate path produce "Settings saved"?
#
# Usage: tools/diagnostics/quit-diag.sh
# Non-destructive: launches dazzle with DAZZLE_NO_AUDIO=1, kills it
# again afterwards. No permissions touched.
set -u
ROOT=$(cd "$(dirname "$0")/../.." && pwd)
LOG=$(mktemp /tmp/quitdiag.XXXXXX.out)
MARK=$(mktemp /tmp/quitdiag.XXXXXX.mark)
trap 'rm -f "$MARK"' EXIT

say() { printf 'quit-diag: %s\n' "$*"; }

BIN="$ROOT/dist/dazzle.app/Contents/MacOS/dazzle"
if [ ! -x "$BIN" ]; then
    BIN="$ROOT/.venv/bin/python:$ROOT/main.py"   # fallback marker
    say "no dist bundle; falling back to source run"
    ( DAZZLE_NO_AUDIO=1 PYTHONUNBUFFERED=1 \
      "$ROOT/.venv/bin/python" "$ROOT/main.py" >"$LOG" 2>&1 & )
else
    ( DAZZLE_NO_AUDIO=1 PYTHONUNBUFFERED=1 "$BIN" >"$LOG" 2>&1 & )
fi

sleep 8
PID=$(pgrep -f "payload/main.py" | head -1)
if [ -z "${PID:-}" ]; then
    say "FAIL: no dazzle process found after 8s. log=$LOG"
    exit 1
fi
say "dazzle running: pid=$PID"

say "Q1 — signals owned by the app:"
say "   (SIGINT/SIGTERM handler lines from the log:)"
grep -a "sig\]" "$LOG" | sed 's/^/   /' || echo "   (none printed)"

say "sending SIGTERM to pid $PID ..."
kill -TERM "$PID"
for i in 1 2 3 4 5; do
    sleep 1
    kill -0 "$PID" 2>/dev/null || break
done
if kill -0 "$PID" 2>/dev/null; then
    say "Q2 — process STILL ALIVE 5s after SIGTERM (handler ran and set quit flag, or stuck)"
else
    say "Q2 — process exited after ~${i}s of SIGTERM"
fi

say "Q2/Q3 — handler + shutdown evidence:"
HIT_TERM=$(grep -ac "SIGTERM received" "$LOG" || true)
HIT_SAVED=$(grep -ac "Settings saved" "$LOG" || true)
HIT_AE=$(grep -ac "quit Apple Event received" "$LOG" || true)
say "   'SIGTERM received' occurrences: $HIT_TERM"
say "   'Settings saved' occurrences:   $HIT_SAVED"
say "   'quit Apple Event received':    $HIT_AE"

say "full log: $LOG"
say "interpretation:"
echo "  SIGTERM received>0 + Settings saved>0  -> clean shutdown OK (sig handler survived)"
echo "  no SIGTERM line + instant exit         -> pyglet's term_received replaced ours (expected if confirmed)"
echo "  alive forever                          -> quit flag set but pump never observed it"
exit 0
