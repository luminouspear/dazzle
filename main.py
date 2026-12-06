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
import os
import sys

# NOTE (2026-12-04, reverted): an earlier attempt set the Dock icon from
# Python via pyobjc. Removed for two verified reasons: (1) pyobjc-core
# cannot build on the toolchains users actually have (CLT Python 3.9.6:
# C compile errors; Homebrew Python 3.14: no compatible wheels), so it
# broke first-run bootstrap entirely; (2) Cocoa-touching in this module
# was also the root cause of the duplicate bouncing-Python Dock icon —
# the audio worker (a multiprocessing spawn child) re-imported this
# file, and the argv-based child guard is Windows-only, so children
# initialized Cocoa and registered themselves with the Dock. Dock
# identity is now owned exclusively by the .app bundle (Info.plist +
# compiled Swift stub as CFBundleExecutable); see build_mac_bundle.py.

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
        _log_path = os.path.join(
            os.path.dirname(os.path.abspath(sys.executable)),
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
    # SELF-INTEGRATION HOOK (Linux AppImage only): defer to
    # AppImageLauncher when the user has it, clean up dead launcher
    # entries otherwise. Best effort, never fatal, and a no-op outside
    # AppImage (source checkouts, macOS bundles, frozen Windows).
    try:
        from dazzle.desktop_integration import is_appimage, integrate
        if is_appimage():
            integrate()
    except Exception:
        pass
    run()