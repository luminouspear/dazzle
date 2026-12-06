#!/bin/bash
# sigtrace.sh — WHEN does dazzle's SIGTERM handler get lost?
# Launches the app and samples signal.getsignal(SIGTERM) from inside
# the process every second (via a tiny injected sampler thread started
# by DAZZLE_DIAG_SIG=1), printing the handler identity at t=1..8s.
# Then sends SIGTERM and reports the outcome. Pure diagnosis: changes
# nothing, fixes nothing.
set -u
ROOT=$(cd "$(dirname "$0")/../.." && pwd)
LOG=$(mktemp /tmp/sigtrace.XXXXXX.out)
trap 'rm -f "$LOG"' EXIT
say() { printf 'sigtrace: %s\n' "$*"; }

BIN="$ROOT/dist/dazzle.app/Contents/MacOS/dazzle"
if [ ! -x "$BIN" ]; then
    say "no dist bundle — build first"
    exit 1
fi

( DAZZLE_NO_AUDIO=1 PYTHONUNBUFFERED=1 DAZZLE_DIAG_SIG=1 \
  "$BIN" >"$LOG" 2>&1 & )
sleep 8
PID=$(pgrep -f "payload/main.py" | head -1)
if [ -z "${PID:-}" ]; then
    say "no process found. log=$LOG"
    exit 1
fi
say "running pid=$PID — sampling handler identity:"
grep -a "\[sigdiag\]" "$LOG" | sed 's/^/   /'
say "sending SIGTERM ..."
kill -TERM "$PID"
for i in 1 2 3 4 5; do
    sleep 1
    kill -0 "$PID" 2>/dev/null || break
done
kill -0 "$PID" 2>/dev/null && say "STILL ALIVE after ${i}s" \
                        || say "exited after ~${i}s"
say "evidence:"
grep -a "SIGTERM received\|Settings saved\|quit Apple Event" "$LOG" \
    | sed 's/^/   /'
say "full log: $LOG"
exit 0
