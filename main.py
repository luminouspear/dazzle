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

# PER-MONITOR DPI AWARENESS (dan, 2026-12-15): without this, Windows
# lies to the process about monitor coordinates on mixed-DPI rigs
# (5K primary at 150% + 1440p secondaries): win32 rects are PHYSICAL
# pixels but MoveWindow/virtual-desktop math runs in virtualized
# units -> child windows fullscreened "broken" (small/off-center
# image, observed) and stacked. PMv2 makes physical == virtual for
# every monitor. Must run before any window creation.
try:
    import ctypes
    try:
        # Win 10 1703+
        ctypes.windll.user32.SetProcessDpiAwarenessContext(
            ctypes.c_void_p(-4))   # PER_MONITOR_AWARE_V2
    except Exception:
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)  # PM
        except Exception:
            ctypes.windll.user32.SetProcessDPIAware()
except Exception:
    pass

# UNICODE STDOUT/STDERR GUARD (dan, 2026-12-15): display children on
# Windows inherit a cp1252-codepage pipe (spawned without a console),
# and ANY print of non-ASCII (fonts.py's '──' banner, scene names,
# errors with typographic chars) raised UnicodeEncodeError and killed
# the child before it ever created a window or connected to the
# supervisor (observed: both children died on the font report). Force
# UTF-8 with replacement so a console codepage can never crash a boot.
for _stream in (sys.stdout, sys.stderr):
    try:
        _reconf = getattr(_stream, "reconfigure", None)
        if _reconf is not None:
            _reconf(encoding="utf-8", errors="replace")
    except Exception:
        pass
os.environ.setdefault("PYTHONUTF8", "1")   # covers any later re-exec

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

# --bench flags: scene benchmark sweep. Translated to env vars so the
# frozen-app argv path and source path behave identically, then STRIPPED
# from argv (pyglet's window parser rejects unknown flags hard).
#   --bench              full sweep, 15 s per scene, unlocked fps
#   --bench=N            seconds per scene
#   --bench-scenes=LIST  L-menu row numbers (1-based) to bench
#   --bench-fps=N        framerate target for the sweep (session-only)
#   --bench-mode=Q       mode test: cycle one slot (Q/W/E/R/T/Y) through
#                        every value, dwell each; needs --bench-scenes
#   -h / --help          this text
_BENCH_HELP = """\
dazzle benchmark flags (pyglet window flags like --size/--fullscreen
also work alongside):

  --bench               bench every scene (default 15 s each), then
                        write bench_report.json and exit
  --bench=N             seconds per scene (3-120, default 15)
  --bench-scenes=A,B    bench only these scenes; numbers are the row
                        numbers shown in the L menu (1-based),
                        e.g. --bench-scenes=24,2
  --bench-fps=N         cap the sweep at N fps (10-360) instead of
                        running unlocked; session-only, user settings
                        are not modified
  --bench-mode=Q        MODE TEST: cycles one mode slot (Q W E R T Y)
                        through every one of its values with a dwell
                        each; requires --bench-scenes; report rows are
                        labelled per value, e.g. Pipe Dreams [Q=SPARSE]
  -h, --help            show this help and exit

Examples:
  python main.py --bench
  python main.py --bench-scenes=24,2 --bench=8
  python main.py --bench-fps=60 --bench
  python main.py --bench-scenes=5 --bench-mode=Q --bench=8
"""
if "-h" in sys.argv or "--help" in sys.argv:
    print(_BENCH_HELP)
    sys.exit(0)

_args = sys.argv[1:]
_rest = []

# ROLE GATE (multiprocess display mode): a display child re-imports
# this module on spawn exactly like the audio worker does. It must not
# apply the supervisor's CLI filtering to its own (empty) argv, and it
# must skip the bench/self-integration hooks entirely. Detection is
# env-based (see dazzle/roles.py) and import-safe here because roles.py
# touches nothing but os/sys.
if not __import__("dazzle.roles", fromlist=["is_role_process"]) \
        .is_role_process():
    while _args:
        _arg = _args.pop(0)
        if _arg == "--bench":
            os.environ.setdefault("DAZZLE_BENCH", "1")
        elif _arg.startswith("--bench="):
            try:
                os.environ["DAZZLE_BENCH"] = "1"
                _secs = float(_arg.split("=", 1)[1])
                if _secs > 0:
                    os.environ["DAZZLE_BENCH_TIME"] = str(_secs)
            except ValueError:
                print("--bench=N ignored: %r is not a number" % _arg)
        elif _arg.startswith("--bench-scenes=") \
                or _arg.startswith("--bench-scene="):
            os.environ["DAZZLE_BENCH"] = "1"
            os.environ["DAZZLE_BENCH_SCENES"] = _arg.split("=", 1)[1]
        elif _arg.startswith("--bench-fps="):
            os.environ["DAZZLE_BENCH"] = "1"
            os.environ["DAZZLE_BENCH_FPS"] = _arg.split("=", 1)[1]
        elif _arg.startswith("--bench-mode="):
            os.environ["DAZZLE_BENCH"] = "1"
            os.environ["DAZZLE_BENCH_MODE_TEST"] = _arg.split("=", 1)[1]
        elif _arg == "--welcome":
            # STARTUP --welcome (2026-12-13): force the full first-launch
            # welcome sequence on ANY launch: show the modal (ignoring a
            # saved welcome_shown), and on macOS wipe dazzle's own TCC
            # Screen Recording entry on ack (tccutil reset per bundle id)
            # so the user re-authorizes as though on a brand-new install.
            # Other apps' grants are untouched.
            os.environ["DAZZLE_WELCOME"] = "1"
        elif _arg == "--all-monitors":
            # START --all-monitors (dan, 2026-12-15): boot as grid
            # master and spawn a display child on EVERY connected
            # monitor, ignoring the saved 'monitors' config for this
            # session (the supervisor applies None = "all on").
            # DAZZLE_GRID_INTENT marks flags SET BY THIS LAUNCH so the
            # env hygiene below never scrubs the launch's own intent
            # (observed: the scrub popped DAZZLE_GRID_MASTER right
            # after this flag set it — grid mode silently never
            # started, no supervisor, no children).
            os.environ["DAZZLE_GRID_MASTER"] = "1"
            os.environ["DAZZLE_GRID_ALL"] = "1"
            os.environ["DAZZLE_GRID_INTENT"] = "1"
        elif _arg == "--display-grid" or _arg.startswith("--display-grid="):
            # MULTI-MONITOR MODE (milestone 1): this launch becomes the
            # multi-monitor supervisor — it spawns one display child per
            # extra monitor, owns audio + settings + autorandom, and
            # brokers band data / coordinated transitions over a local
            # channel (see dazzle/supervisor.py). The env vars below are
            # INTERNAL PLUMBING ONLY (the role gate and child spawn
            # protocol read them); users always use this flag.
            #   --display-grid       supervisor + children
            #   --display-grid=only  supervisor WITHOUT spawning children
            #                        (protocol smoke test; children can
            #                        be launched manually with
            #                        DAZZLE_ROLE=display exported by
            #                        developers/tests)
            os.environ["DAZZLE_ROLE"] = "supervisor"
            if _arg.endswith("=only"):
                os.environ["DAZZLE_GRID_NO_SPAWN"] = "1"
        else:
            _rest.append(_arg)          # keep for pyglet (its flags)
sys.argv = sys.argv[:1] + _rest

# SUPERVISOR ENTRY (multiprocess display mode): with
# DAZZLE_ROLE=supervisor set we divert from the normal run() before it
# constructs an App — the supervisor is a headless broker that will
# spawn the display children itself (see dazzle/supervisor.py). The
# env var is unset here so the subsequent `from dazzle.app import run`
# module import stays a plain import (no side effects either way).
# NOTE (dan, 2026-12-15): the INTERACTIVE master now IS the supervisor
# — run() builds a normal App and attaches Supervisor in-process (see
# app.run's supervisor bootstrap). DAZZLE_ROLE is therefore consumed
# BELOW, inside run(), rather than diverting here.
_is_grid_launch = os.environ.get("DAZZLE_ROLE") == "supervisor"
if _is_grid_launch:
    # MASTER LAUNCH ONLY: clear stale role env so the master never
    # masquerades as a child. DISPLAY CHILDREN MUST NOT HIT THIS PATH —
    # they spawn with DAZZLE_ROLE=display and re-import this module;
    # popping their env here made every child boot as a full normal
    # app (observed 2026-12-15: --all-monitors spawned an unbounded
    # cascade, no display children connected).
    os.environ.pop("DAZZLE_ROLE", None)
# DAZZLE_DISPLAY / DAZZLE_GRID_* scrubbing is MASTER-ONLY (fix, dan
# 2026-12-15): display children re-import this module on spawn, and
# popping their DAZZLE_DISPLAY here erased every child's ordinal
# identity — both children announced "display 0" to the supervisor,
# collided in the client map, and one starved of band data (observed:
# 2/3 screens audio-responsive, all windows on one monitor).
if not __import__("dazzle.roles", fromlist=["is_role_process"]) \
        .is_role_process():
    os.environ.pop("DAZZLE_DISPLAY", None)   # never inherit into master
    if os.environ.get("DAZZLE_GRID_INTENT") != "1":
        # Stale flags from an EARLIER session: scrub. Flags set by
        # THIS launch (--all-monitors etc.) are protected — popping
        # them disabled grid mode entirely (observed 2026-12-15).
        os.environ.pop("DAZZLE_GRID_MASTER", None)
        os.environ.pop("DAZZLE_GRID_ALL", None)
if _is_grid_launch and os.environ.get("DAZZLE_SUP_SMOKE") == "1":
    # developer escape hatch: the old 30s headless protocol smoke
    # harness still exists for channel debugging (python -m
    # dazzle.supervisor), but a plain --display-grid launch now means
    # "run the interactive app, supervising display children".
    os.environ["DAZZLE_ROLE"] = "supervisor"
    _role_env = os.environ.pop("DAZZLE_ROLE")
    try:
        from dazzle.supervisor import run_supervisor_test
        run_supervisor_test()
    finally:
        os.environ["DAZZLE_ROLE"] = _role_env
    sys.exit(0)
if _is_grid_launch:
    os.environ["DAZZLE_GRID_MASTER"] = "1"   # read by app.run()

# SPLASH BEFORE APP IMPORT (dan, 2026-12-16): the dazzle logo is what
# the user should see the instant the process starts. Importing
# dazzle.app pulls numpy/moderngl/pyglet-gl (~seconds on cold start)
# and App() then scans the library — all AFTER this point.
# splash_show() is win32-only and idempotent (windowing's own
# splash_show later in run() is a no-op when already up). Placed after
# the role/env gates so display children and smoke runs never show it.
try:
    from dazzle.windowing import splash_show
    splash_show()
except Exception as e:
    print("[diag] splash unavailable: %s" % e)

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