# dazzle/macos_menu.py
# Native macOS menu bar (the top bar that says "dazzle").
#
# WHY THIS EXISTS:
# pyglet's stock Cocoa menu is two joke items ("Hide!", "Quit!"). We
# replace it with a real app menu (About / Settings / Hide / Quit) and
# a View menu (fullscreen toggles), all built through pyglet's own
# ctypes Cocoa bridge (cocoapy) — no pyobjc dependency (pyobjc does
# not build on the CLT/Homebrew pythons dazzle ships with).
#
# ARCHITECTURE CONSTRAINTS (see MACPYTHONAPP.md):
#  - dazzle runs a MANUAL pump loop (app.py): win.dispatch_events() +
#    pyglet.clock.tick() + CocoaPlatformEventLoop.step(0.0). Menu
#    actions fire on the main thread DURING step(), so callbacks here
#    may touch python state directly (same thread as the pump) — but
#    must be FAST (no GL work).
#  - The bundle (dazzle.app) owns the app identity; menu contents are
#    fully ours.
#  - pyglet's CocoaPlatformEventLoop.start() installs ITS delegate
#    (which drives activation + applicationWillTerminate_). We build
#    the menubar BEFORE start() (so pyglet's stock create_menu() is
#    skipped: it only fills an EMPTY mainMenu) and swap in OUR
#    delegate subclass AFTER start() — a subclass of pyglet's own
#    _AppDelegate, so every inherited method still runs.
#
# INSTANT QUIT CONTRACT:
#  - Menu Quit / Cmd+Q -> our target sets app._quit_requested; the
#    pump loop exits and app.py's finally block does the full shutdown
#    (audio teardown, settings flush). No dialog.
#  - Dock quit / SIGTERM -> NSApplication.terminate: ->
#    applicationShouldTerminate_ (our delegate) runs the same cleanup
#    SYNCHRONOUSLY, then returns NSTerminateNow.
#
# Item set (user-approved 2026-12-05):
#   dazzle:  About | Settings… ⌘, | Hide/Hide Others/Show All |
#            Check for Updates | Quit ⌘Q (instant)
#   View:    Toggle Fullscreen ⌘F | Fullscreen (current monitor) F11
#            (both route to windowing.fullscreen_on_current — pyglet's
#            own set_fullscreen is broken under the manual pump)
#
# Menu-bar auto-hide in fullscreen lives in windowing.fullscreen_on_
# current via set_menubar_hidden().

import sys
import os

USABLE = sys.platform == "darwin"

import subprocess

UPDATE_URL = "https://github.com/quinnyo/dazzle"   # PLACEHOLDER: point
# at the real repo/releases page before release.

# ---- Cocoa constants (from AppKit; cocoapy ships some, we pin ours) --
_NSAlternateKeyMask = 1 << 19          # NSEventModifierFlagOption
_NSCommandKeyMask = 1 << 20            # NSEventModifierFlagCommand
_NSF11FunctionKey = 0x6E               # unichar for the F11 key
_NSTerminateNow = 1                    # NSTerminateNow
_NSPresentationHideMenuBar = 1 << 3    # NSApplicationPresentation...

_app = None                 # the App instance (set by install())
_callbacks = None           # dict of action callbacks
_target = None              # retained DazzleMenuTarget (Objective-C)
_cleanup_on_terminate = None

if USABLE:
    from pyglet.libs.darwin import cocoapy
    from pyglet.libs.darwin.cocoapy import (
        ObjCClass, ObjCSubclass, CFSTR, AutoReleasePool, get_selector,
        PyObjectEncoding, ObjCInstance, send_super)

    NSApplication = cocoapy.ObjCClass("NSApplication")
    NSMenu = cocoapy.ObjCClass("NSMenu")
    NSMenuItem = cocoapy.ObjCClass("NSMenuItem")

    # ---- custom action target ------------------------------------------
    # NSMenuItem target/action: items with an explicit TARGET do not
    # need the app-delegate chain — the target object receives the
    # action directly. This is how Settings / fullscreen / updates /
    # Quit reach python without patching pyglet.
    class _DazzleMenuTarget_Implementation:
        _DazzleMenuTarget = ObjCSubclass("NSObject", "_DazzleMenuTarget")

        @_DazzleMenuTarget.method("v@")
        def openSettings_(self, sender):
            _dispatch("settings")

        @_DazzleMenuTarget.method("v@")
        def toggleFullscreen_(self, sender):
            _dispatch("fullscreen")

        @_DazzleMenuTarget.method("v@")
        def openUpdates_(self, sender):
            _dispatch("updates")

        @_DazzleMenuTarget.method("v@")
        def quitDazzle_(self, sender):
            _dispatch("quit")

    _DazzleMenuTarget = ObjCClass("_DazzleMenuTarget")

    # ---- dock-quit hook ------------------------------------------------
    # pyglet's CocoaPlatformEventLoop installs its own _AppDelegate
    # delegate (driving activation + applicationWillTerminate_).
    # SUBCLASSING that class proved fragile (its init/pyglet_loop
    # plumbing fights us: "PyObject is NULL", delegate None). Instead
    # we add applicationShouldTerminate: DIRECTLY to pyglet's existing
    # delegate CLASS via the Objective-C runtime (class_addMethod) —
    # the live delegate instance then responds to it, pyglet's own
    # methods untouched. CFUNCTYPE callback, no python object involved.

    _should_terminate_cb = None   # keep the ctypes callback alive

    def _install_should_terminate(cleanup):
        import ctypes
        CB = ctypes.CFUNCTYPE(ctypes.c_uint, ctypes.c_void_p,
                              ctypes.c_void_p)

        @CB
        def _cb(_self, _cmd):
            try:
                open("/tmp/dazzle_should_term_fired", "w").write(
                    "%d\n" % os.getpid())
            except Exception:
                pass
            # MUST NOT BLOCK. This runs on the main thread while the
            # quit Apple Event awaits a reply; a slow body = eternal
            # beachball / un-quittable app. Earlier version called
            # cleanup() synchronously and DEADLOCKED: audio teardown
            # joins the capture thread, which can be blocked writing
            # into a queue only the main thread drains — the very
            # thread now stuck in this callback. Split: the fast,
            # must-not-lose part (settings flush) runs here; audio
            # teardown is dispatched to a background thread (daemon —
            # if the process exits first, the helper dies with the
            # pipe anyway, which is its own safe teardown).
            import threading
            print("[menu] applicationShouldTerminate fired", flush=True)
            def _bg():
                try:
                    cleanup()
                    print("[menu] cleanup thread done", flush=True)
                except Exception as e:
                    print("[menu] cleanup thread error: %r" % (e,),
                          flush=True)
            threading.Thread(target=_bg, daemon=True).start()
            print("[menu] returning NSTerminateNow", flush=True)
            return _NSTerminateNow

        _should_terminate_cb = _cb   # module ref keeps it from GC
        globals()["_should_terminate_cb"] = _cb
        from pyglet.libs.darwin.cocoapy import runtime
        appdelegate_cls = ObjCClass("_AppDelegate")
        # Encoding: applicationShouldTerminate: returns NSTerminateReply
        # (NSUInteger on arm64) = 'L' — NOT 'I'. A wrong return size
        # corrupts the reply value read by AppKit: anything != 1
        # (NSTerminateNow) is interpreted as Cancel/Later and the app
        # REFUSES TO QUIT. This mismatch was the Dock-quit bug.
        runtime.add_method(appdelegate_cls.ptr.value,
                           "applicationShouldTerminate:",
                           _cb, b"L@:@")


def _dispatch(action):
    """Run a menu action's python side. Called on the main thread from
    the Cocoa event pump (app.py's _cocoa_loop.step()); keep fast."""
    if _callbacks is None:
        return
    cb = _callbacks.get(action)
    if cb is None:
        return
    try:
        cb()
    except Exception as exc:
        print("[menu] action %r failed: %r" % (action, exc), flush=True)


# --------------------------------------------------------------------
# construction
# --------------------------------------------------------------------

def _add_item(menu, title, action, key, mask=None, target=None):
    """One NSMenuItem. CRITICAL (segfault-verified): `action` MUST be
    a SEL (get_selector) and `key` a CFSTR — raw python strings for
    either hard-crash the process (ctypes ABI mismatch in objc_msgSend).
    mask=None keeps the default Cmd modifier; explicit targets are
    required for OUR actions (python dispatch); selector-only actions
    (hide:, About panel) use the responder chain (target=None)."""
    item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(
        CFSTR(title), get_selector(action), CFSTR(key))
    if mask is not None:
        item.setKeyEquivalentModifierMask_(mask)
    if target is not None:
        item.setTarget_(target)
    menu.addItem_(item)
    return item


def _run_diagnostics():
    """DAZZLE_DIAG_QUIT=1: dump everything the dock-quit investigation
    needs, from inside the LIVE app. No behavior changes."""
    print("\n[diag] ========== quit-path diagnostics ==========",
          flush=True)
    import signal
    h = signal.getsignal(signal.SIGTERM)
    print("[diag] SIGTERM handler: %r" % (h,), flush=True)
    if getattr(h, "__name__", "") == "term_received":
        print("[diag] >>> CONFIRMED: pyglet's term_received OVERWROTE "
              "our SIGTERM handler (installed later than ours). Its "
              "behavior: invalidate timer + NSApp.terminate_() — which "
              "routes through applicationShouldTerminate: (our "
              "class_addMethod hook). If Dock quit does nothing, the "
              "breakage is BELOW terminate_, not the signal.", flush=True)
    print("[diag] end diagnostics.\n", flush=True)


def install(app):
    """Build the full menubar. MUST run BEFORE
    CocoaPlatformEventLoop.start() — start() only installs pyglet's
    stock menu when mainMenu is EMPTY, so ours preempts it."""
    global _app, _callbacks, _target

    _app = app
    from . import windowing

    def _open_settings():
        # Mirror the TAB handler in input.py exactly.
        _app.editor_open = True
        _app.editor.build()

    def _toggle_fullscreen():
        windowing.fullscreen_on_current(_app)

    def _open_updates():
        try:
            subprocess.Popen(["open", UPDATE_URL])
        except Exception as exc:
            print("[menu] could not open URL: %r" % (exc,), flush=True)

    def _quit():
        # Instant quit: pump loop observes the flag next frame and
        # app.py's finally block runs the full shutdown.
        _app._quit_requested = True

    _callbacks = {
        "settings": _open_settings,
        "fullscreen": _toggle_fullscreen,
        "updates": _open_updates,
        "quit": _quit,
    }

    with AutoReleasePool():
        # ---- dazzle (app) menu ----
        appMenu = NSMenu.alloc().initWithTitle_(CFSTR("dazzle"))

        # About: built-in panel (icon/name/version from the bundle's
        # Info.plist — no custom code, no window to manage).
        _add_item(appMenu, "About dazzle",
                  "orderFrontStandardAboutPanel:", "")

        # Retained action target. .retain() survives the enclosing
        # autorelease pool draining at scope exit — without it the
        # target deallocs and every custom-action item greys out.
        _target = _DazzleMenuTarget.alloc().init()
        _target.retain()

        if os.environ.get("DAZZLE_DIAG_QUIT"):
            _run_diagnostics()

        _add_item(appMenu, "Settings…", "openSettings:", ",",
                  target=_target)             # Cmd+, (default modifier)

        # ---- quit Apple Event handling: REMOVED (2026-12-05) ----
        # Bisect-proven: registering a custom 'quit' handler on
        # NSAppleEventManager CONSUMES the quit AE under our manual
        # pump (handler never dispatched, event swallowed, no reply ->
        # sender times out -1712 and the default terminate path never
        # runs). Without it, the DEFAULT AppKit quit path works: the
        # common-modes CFRunLoop poll in app.py services the AE,
        # NSApp.terminate_() runs, pyglet's SIGTERM handler fires
        # terminate_, and our applicationShouldTerminate: hook on
        # _AppDelegate performs the clean shutdown (settings flush +
        # audio teardown). Do not re-add a custom quit handler here.

        appMenu.addItem_(NSMenuItem.separatorItem())

        # Hide trio: stock selectors, responder-chain targets.
        _add_item(appMenu, "Hide dazzle", "hide:", "h")
        _add_item(appMenu, "Hide Others", "hideOtherApplications:", "h",
                  mask=_NSAlternateKeyMask | _NSCommandKeyMask)
        _add_item(appMenu, "Show All", "unhideAllApplications:", "")

        appMenu.addItem_(NSMenuItem.separatorItem())

        _add_item(appMenu, "Check for Updates…", "openUpdates:", "",
                  target=_target)

        appMenu.addItem_(NSMenuItem.separatorItem())

        # Quit: OUR action (not terminate:) so the pump loop + finally
        # block handle shutdown. keyEquivalent q -> displays ⌘Q and
        # intercepts Cmd+Q before it reaches terminate:.
        _add_item(appMenu, "Quit dazzle", "quitDazzle:", "q",
                  target=_target)

        # ---- View menu ----
        viewMenu = NSMenu.alloc().initWithTitle_(CFSTR("View"))

        _add_item(viewMenu, "Toggle Fullscreen", "toggleFullscreen:", "f",
                  target=_target)             # Cmd+F
        # F11 mirror of the in-app keybind (keybinds.py "fullscreen").
        # Function keys: pass the F11 unichar + modifier mask 0 so the
        # item displays "F11" without Cmd.
        f11_item = _add_item(viewMenu, "Fullscreen (current monitor)",
                             "toggleFullscreen:", chr(_NSF11FunctionKey),
                             target=_target)
        f11_item.setKeyEquivalentModifierMask_(0)

        # ---- assemble the bar ----
        menubar = NSMenu.alloc().init()

        appItem = NSMenuItem.alloc().init()
        appItem.setSubmenu_(appMenu)
        menubar.addItem_(appItem)

        viewItem = NSMenuItem.alloc().init()
        viewItem.setSubmenu_(viewMenu)
        menubar.addItem_(viewItem)

        NSApp = NSApplication.sharedApplication()
        NSApp.setMainMenu_(menubar)

        # cleanup mirrors pyglet's create_menu(): the menu objects are
        # retained by NSApp; release our references.
        appMenu.release()
        viewMenu.release()
        menubar.release()
        appItem.release()
        viewItem.release()


def activate(cocoa_loop, cleanup_on_terminate):
    """Install our dock-quit hook. MUST run AFTER
    CocoaPlatformEventLoop.start() (that call creates pyglet's
    delegate; we then patch its CLASS with
    applicationShouldTerminate: so Dock-quit/SIGTERM run dazzle's
    synchronous cleanup before the process exits)."""
    global _cleanup_on_terminate
    _cleanup_on_terminate = cleanup_on_terminate
    try:
        _install_should_terminate(cleanup_on_terminate)
        print("[menu] dazzle menu bar active (About/Settings/View/Quit); "
              "dock-quit hook installed.", flush=True)
    except Exception as e:
        # Fallback: pyglet's delegate stays; dock quit then exits
        # without the cleanup pass. Logged loudly on purpose.
        print("[menu] dock-quit hook failed (%s) — Dock quit will exit "
              "without a settings flush." % (e,), flush=True)


def set_menubar_hidden(hidden):
    """Menu-bar auto-hide for fullscreen (called from
    windowing.fullscreen_on_current; harmless no-op off macOS or
    without an NSApp)."""
    if not USABLE:
        return
    try:
        NSApp = NSApplication.sharedApplication()
        opts = _NSPresentationHideMenuBar if hidden else 0
        NSApp.setPresentationOptions_(opts)
    except Exception as exc:
        print("[menu] presentation options failed: %r" % (exc,),
              flush=True)
