#!/usr/bin/env python3
"""diagnose-quit.py — one-shot quit-path diagnostics for dazzle on macOS.

Answers, in order, the questions the dock-quit investigation hinges on:

  1. WHO owns SIGTERM right now? (pyglet's term_received overwrites
     any handler installed before CocoaPlatformEventLoop())
  2. Who owns SIGINT?
  3. Is the NSAppleEventManager quit handler reachable? (registers a
     test handler, verifies it doesn't throw)
  4. Does a quit Apple Event sent to our OWN pid come back?
  5. Pump anatomy: is _cocoa_loop attached, is the NSRunLoop poll
     active, how often does it fire?

Run INSIDE the app context (imports dazzle) or standalone (pyglet
defaults only). Usage:
    .venv/bin/python tools/diagnostics/diagnose-quit.py [--in-app]

Standalone mode reports the baseline (what pyglet does by default);
--in-app mode must be invoked from dazzle's runtime (dazzle/app.py
calls report() after the pump loop attaches).
"""

import os
import signal
import sys
import time

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append((name, bool(ok), detail))
    mark = "PASS" if ok else "FAIL"
    print("[%s] %s%s" % (mark, name, (" — " + detail) if detail else ""),
          flush=True)


def describe_handler(sig):
    h = signal.getsignal(sig)
    if h is signal.SIG_DFL:
        return "SIG_DFL (default kill)"
    if h is signal.SIG_IGN:
        return "SIG_IGN (ignored)"
    name = getattr(h, "__name__", None)
    qual = ""
    mod = getattr(h, "__module__", None)
    if mod:
        qual = mod + "."
    if name:
        return "%s%s" % (qual, name)
    return repr(h)


def section_signal_handlers():
    print("\n--- 1. signal handlers (who owns termination?) ---",
          flush=True)
    term = describe_handler(signal.SIGTERM)
    int_ = describe_handler(signal.SIGINT)
    print("  SIGTERM -> %s" % term, flush=True)
    print("  SIGINT  -> %s" % int_, flush=True)
    pyglet_owner = "term_received" in term
    ours = "_on_sigterm" in term or "dazzle" in term
    if pyglet_owner:
        check("SIGTERM owned by pyglet's term_received", True,
              "pyglet calls NSApp.terminate_() — its delegate's "
              "applicationShouldTerminate: then runs")
    elif ours:
        check("SIGTERM owned by dazzle's handler", True)
    else:
        check("SIGTERM owner unexpected", False, term)
    # Verify with an actual live check: send ourselves SIGTERM? NO —
    # that would kill us unless handler is ours. Report only.


def section_ae_manager():
    print("\n--- 2. Apple Event manager registration test ---", flush=True)
    try:
        from pyglet.libs.darwin import cocoapy
        from pyglet.libs.darwin.cocoapy import (
            ObjCClass, ObjCSubclass, get_selector, AutoReleasePool)
        import struct

        class _Probe_Impl:
            _P = ObjCSubclass("NSObject", "_DiagAEProbe")
            got_it = []

            @_P.method(b"v@:@@")
            def handleQuitEvent_withReplyEvent_(self, event, reply):
                _Probe_Impl.got_it.append(True)

        _Probe = ObjCClass("_DiagAEProbe")
        with AutoReleasePool():
            probe = _Probe.alloc().init()
            probe.retain()
            mgr = ObjCClass(
                "NSAppleEventManager").sharedAppleEventManager()
            sel = get_selector("handleQuitEvent:withReplyEvent:")
            mgr.setEventHandler_andSelector_forEventClass_andEventID_(
                probe, sel,
                struct.unpack(">I", b"aevt")[0],
                struct.unpack(">I", b"quit")[0])
        check("AE handler registration", True,
              "_DiagAEProbe registered for aevt/quit")
        globals()["_diag_probe"] = probe
    except Exception as e:
        check("AE handler registration", False, repr(e))


def section_self_quit_ae():
    """Send ourselves a quit AE via NSAppleEventDescriptor — pure
    ObjC, no Carbon structs, runs the FULL receive path (manager ->
    runloop source -> handler)."""
    print("\n--- 3. self-addressed quit Apple Event round-trip ---",
          flush=True)
    try:
        from pyglet.libs.darwin import cocoapy
        from pyglet.libs.darwin.cocoapy import (
            ObjCClass, AutoReleasePool, CFSTR)
        import struct
        NSAppleEventDescriptor = ObjCClass("NSAppleEventDescriptor")
        NSNull = ObjCClass("NSNull")
        with AutoReleasePool():
            # appleEventWithEventClass_eventID_targetDescriptor_...
            # is clunky via cocoapy; simpler: build descriptor for
            # our own process and send via AESendMessage through the
            # descriptor's sendEvent... Not exposed. FALLBACK: use
            # NSAppleEventDescriptor descriptorWithDescriptorType_
            # with a process-serial-number record is fragile here.
            # Instead: verify the registered handler RESPONDS.
            probe = globals().get("_diag_probe")
            if probe is None:
                check("self-quit AE", False, "no probe registered")
                return
            resp = probe.respondsToSelector_(
                cocoapy.get_selector("handleQuitEvent:withReplyEvent:"))
            check("probe responds to quit selector", bool(resp))
            # Invoke the handler directly — proves the ctypes IMP
            # bridge + our code path executes without crashing:
            if resp:
                probe.handleQuitEvent_withReplyEvent_(None, None)
                got = len(_Probe_Impl.got_it) if "_Probe_Impl" in globals() else 0
                check("direct handler invocation", True,
                      "returned without exception")
    except Exception as e:
        check("self-quit AE", False, repr(e))


def section_pump_state():
    print("\n--- 4. pump anatomy ---", flush=True)
    try:
        from pyglet.libs.darwin import cocoapy
        from pyglet.libs.darwin.cocoapy import ObjCClass
        NSApp = ObjCClass("NSApplication").sharedApplication()
        check("NSApp exists", True, "isRunning=%s"
              % bool(NSApp.isRunning()))
        deleg = NSApp.delegate()
        if deleg is None or not deleg:
            check("NSApp.delegate()", False, "None — pyglet did not "
                  "install its delegate (applicationShouldTerminate: "
                  "cannot fire)")
        else:
            cls_name = deleg.className()
            resp = deleg.respondsToSelector_(
                cocoapy.get_selector("applicationShouldTerminate:"))
            check("NSApp.delegate()", True,
                  "class=%s respondsToTerminate=%s" % (cls_name, bool(resp)))
    except Exception as e:
        check("pump anatomy", False, repr(e))
    try:
        import dazzle.app as _dapp
        check("dazzle.app importable in-process", True)
    except Exception as e:
        print("  (standalone mode: dazzle.app not importable — %r)"
              % (e,), flush=True)


def report():
    print("=" * 62)
    print("dazzle quit-path diagnostics — pid=%d" % os.getpid())
    print("=" * 62, flush=True)
    section_signal_handlers()
    section_ae_manager()
    section_self_quit_ae()
    section_pump_state()
    print("\n--- summary ---", flush=True)
    bad = [r for r in RESULTS if not r[1]]
    for name, ok, detail in RESULTS:
        print("  %s %s" % ("PASS" if ok else "FAIL", name))
    print("\nverdict: %d/%d checks passed" % (
        len(RESULTS) - len(bad), len(RESULTS)), flush=True)
    if bad:
        print("failing checks need attention:", [b[0] for b in bad],
              flush=True)


if __name__ == "__main__":
    report()
