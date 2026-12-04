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

# ---------------------------------------------------------------------------
# MACOS DOCK ICON: a bare-python process on macOS bounces the generic
# Python rocket in the Dock for the entire startup (which for dazzle is
# long: scene compilation, audio worker spawn). Setting the NSApplication
# icon HERE — before dazzle.app is imported — replaces it with the dazzle
# icon in both launch modes:
#   * .app bundle:  process is the venv python exec'd by the bundle
#     launcher, so LaunchServices can't always infer the bundle icon.
#   * terminal dev runs:  there IS no bundle; this is the only mechanism.
# PyObjC ships with macOS system Python; if missing this is silently
# skipped and behavior is as before. Runs in the parent only — the
# multiprocessing capture child skips it (no Dock presence anyway).
# ---------------------------------------------------------------------------
if sys.platform == "darwin" and "--multiprocessing-fork" not in sys.argv:
    def _mac_dock_icon():
        try:
            from AppKit import NSApplication, NSImage
            icon_path = os.path.join(
                os.path.dirname(os.path.abspath(__file__)),
                "dazzle", "assets", "dazzle_icon.png")
            if not os.path.isfile(icon_path):
                return
            img = NSImage.alloc().initWithContentsOfFile_(icon_path)
            if img is not None:
                NSApplication.sharedApplication() \
                    .setApplicationIconImage_(img)
        except Exception:
            pass
    _mac_dock_icon()

from dazzle.app import run

if __name__ == "__main__":
    run()