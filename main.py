#!/usr/bin/env python
# main.py — entry point for dazzle.
#
# FROZEN-EXE POLICY (PyInstaller): freeze_support() MUST be the first
# executable statement. The audio capture worker is a multiprocessing
# child; on Windows spawn, the child re-imports this module. Under the
# frozen bootstrapper, without freeze_support() that re-import falls
# through the __main__ guard and re-launches the whole app — an
# exponential process cascade that can take the machine down. (Seen in
# the wild: ~50 self-spawning dazzle.exe instances, 2026-11.)
#
# Layout:
#   main.py
#   dazzle/
#     __init__.py
#     constants.py   shared constants, part catalog, builtin visuals
#     audio.py       loopback capture + 5-band analysis
#     schema.py      JSON validation + shader packing
#     library.py     visualization file library (hot reload)
#     bands.py       global per-band control state
#     shaders.py     GLSL sources
#     editor.py      split-screen editor panel
#     app.py         application class + event loop
#
# Run:  python main.py

import multiprocessing
import sys

# SUPPORTED-PYTHON GUARD: the dependency set has no wheels for the
# very newest CPython (3.15); a venv made with it (the Python install
# manager defaults to the newest release) produces a failed pip
# install and then a confusing ModuleNotFoundError here. Fail fast
# with the actual fix instead. Supported: 3.10-3.14.
_UNSUPPORTED_PY_MSG = """
================================================================
dazzle: Python {maj}.{min} is not supported yet.

The dependency set has no wheels for this Python (winsdk, numpy),
so 'pip install -r requirements.txt' would fail (or already did -
that is why numpy/moderngl imports are missing now).

Fix: rebuild the venv with Python 3.10-3.14:

    py install 3.14
    py -3.14 -m venv .venv
    .venv\\Scripts\\pip install -r requirements.txt
    .venv\\Scripts\\python main.py

(Or install 3.14 from python.org and use 'py -3.14'.)
See README.md, Requirements.
================================================================
"""


def _check_python_supported():
    v = sys.version_info
    if v.major != 3 or v.minor > 14:
        # Frozen release builds bundle their own interpreter, so this
        # can only ever fire for source runs.
        if getattr(sys, "frozen", False):
            return
        print(_UNSUPPORTED_PY_MSG.format(maj=v.major, min=v.minor),
              flush=True)
        sys.exit(1)


_check_python_supported()

# FROZEN STDOUT POLICY: under --windowed PyInstaller builds there is
# no valid stdout/stderr; dazzle prints liberally (audio worker, fps
# meter, warmup), and a broken stdout can crash a worker. When frozen
# and headless, redirect everything into a log file beside the exe.
# APPEND (not truncate): the multiprocessing capture child ALSO
# re-imports this module on spawn; mode "w" would let the child
# truncate the parent's log mid-run. Children skip the redirect
# entirely. Faulthandler dumps every thread's traceback to the same
# log on Ctrl+Break or a hard crash — our one diagnostic for
# freeze-vs-crash triage of the release build.
if getattr(sys, "frozen", False) and sys.stdout is None \
        and "--multiprocessing-fork" not in sys.argv:
    try:
        import os as _os
        _log_path = _os.path.join(
            _os.path.dirname(_os.path.abspath(sys.executable)),
            "dazzle.log")
        _log = open(_log_path, "a", buffering=1, encoding="utf-8")
        sys.stdout = _log
        sys.stderr = _log
        import faulthandler as _fh
        _fh.enable(file=_log)   # Ctrl+Break dumps all threads here
    except Exception:
        pass

multiprocessing.freeze_support()    # MUST precede everything else

from dazzle.app import run

if __name__ == "__main__":
    run()