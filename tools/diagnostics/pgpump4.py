#!/usr/bin/env python3
"""pgpump4 — minimal harness isolating ONE variable from the Dec 5
dock-quit bisect (MACPYTHONAPP.md "OPEN PROBLEM"):

    pgpump2 (manual pump + common-modes CFRunLoop poll + GL window)
    EXITS fine via raw `osascript quit`.
    dazzle (same pump, plus applicationShouldTerminate: hook patched
    onto pyglet's _AppDelegate class) FAILS (-1712).

pgpump4 = pgpump2 + that exact hook, replicated verbatim from
dazzle/macos_menu.py::_install_should_terminate (CFUNCTYPE c_uint,
encoding b'L@:@', class_addMethod on pyglet's delegate class).

Verdict semantics (after ~8 s of settle):
    harness exits on `osascript quit`  -> hook is INNOCENT
    -1712 timeout, process survives    -> hook is GUILTY (replace it)

Mirrors pgpump2's loop structure (tight sleep loop, NOT dazzle's
pacer) so the only added variable is the hook itself.
"""

import os
import sys
import time
import ctypes

sys.path.insert(0, "/Users/quentinmacbook/Downloads/dazzle/.venv/lib/python3.14/site-packages")

import pyglet
from pyglet.libs.darwin import cocoapy
from pyglet.libs.darwin.cocoapy import (
    ObjCClass, get_selector, AutoReleasePool)

MARK_HOOK = "/tmp/pgpump4_hook_fired"
MARK_QUIT = "/tmp/pgpump4_quit_seen"
for p in (MARK_HOOK, MARK_QUIT):
    try:
        os.unlink(p)
    except FileNotFoundError:
        pass

_NSTerminateNow = 1

# ---- the hook, copied verbatim in structure from dazzle/macos_menu.py
_should_terminate_cb = None


def install_hook():
    global _should_terminate_cb
    CB = ctypes.CFUNCTYPE(ctypes.c_uint, ctypes.c_void_p,
                          ctypes.c_void_p)

    @CB
    def _cb(_self, _cmd):
        try:
            open(MARK_HOOK, "w").write("%d\n" % os.getpid())
        except Exception:
            pass
        print("[pgpump4] applicationShouldTerminate fired", flush=True)
        return _NSTerminateNow

    _should_terminate_cb = _cb
    from pyglet.libs.darwin.cocoapy import runtime
    appdelegate_cls = ObjCClass("_AppDelegate")
    runtime.add_method(appdelegate_cls.ptr.value,
                       "applicationShouldTerminate:",
                       _cb, b"L@:@")
    print("[pgpump4] hook installed", flush=True)


# ---- window + manual pump (pgpump2 structure) ----
win = pyglet.window.Window(320, 200, caption="pgpump4")
print("[pgpump4] window up, pid=%d" % os.getpid(), flush=True)

from pyglet.app.cocoa import CocoaPlatformEventLoop
_cocoa_loop = CocoaPlatformEventLoop()
_cocoa_loop.start()
install_hook()          # AFTER start(), like dazzle
print("[pgpump4] cocoa loop + hook ready; awaiting osascript quit",
      flush=True)

_cf = ctypes.cdll.LoadLibrary(
    "/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
_cf.CFRunLoopGetMain.restype = ctypes.c_void_p
_cf.CFRunLoopRunInMode.restype = ctypes.c_int
_cf.CFRunLoopRunInMode.argtypes = [ctypes.c_void_p, ctypes.c_double,
                                   ctypes.c_bool]
_cf.CFStringCreateWithCString.restype = ctypes.c_void_p
_cf.CFStringCreateWithCString.argtypes = [ctypes.c_void_p, ctypes.c_char_p,
                                          ctypes.c_uint]
_common = _cf.CFStringCreateWithCString(
    None, b"kCFRunLoopCommonModes", 0x08000100)

_deadline = time.time() + 300
while time.time() < _deadline:
    win.dispatch_events()
    pyglet.clock.tick()
    _cocoa_loop.step(0.0)
    _cf.CFRunLoopRunInMode(_common, 0.005, True)
    time.sleep(0.001)          # pgpump2's tight-loop pacing
    if os.path.exists(MARK_QUIT):
        break

try:
    open(MARK_QUIT, "w").write("pump exited\n")
except Exception:
    pass
print("[pgpump4] pump loop exited", flush=True)
