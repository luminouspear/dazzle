#!/bin/sh
# run.sh — start dazzle after install.sh has been run.
APP_ROOT=$(cd "$(dirname "$0")" && pwd)
[ -x "$APP_ROOT/.venv/bin/python" ] || {
    echo "run: not installed yet — run ./install.sh first" >&2
    exit 1
}
exec "$APP_ROOT/.venv/bin/python" "$APP_ROOT/main.py" "$@"