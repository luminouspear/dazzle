# dazzle/app.py
# Application orchestration: context/program setup, the render loop,
# channel state, and run(). Supporting concerns live in sibling modules:
#   windowing.py  — window, monitors, FBO factory, settings persistence
#   input.py      — keyboard/mouse routing and the ESC ladder
#   overlays.py   — HUD, list, quit-confirm, lyrics drawing
#   filters.py    — global full-frame post-filters (F/D cycling)
#   scenes/       — one self-contained module per visualization
#   modes.py      — QWERTY mode system (options/overrides)
#   presets.py    — scene presets + global favorites
#   autorandom.py — music-reactive auto-randomizer
#   vismanage.py  — visualization lifecycle (load/save/hot-reload)
#
# INTERACTION MODEL: five abstract channels, app-owned. Q/W/E/R/T
# select channel 0-4; UP/DOWN adjusts the selected channel's amount
# (persisted). Levels are smoothed audio-band signals scaled by the
# amounts; each scene's shader interprets u_ch[5]/u_amt[5] freely.
#
# AUDIO POLICY: there is no synthetic idle signal anywhere. The tap
# always returns real captured data or flat zeros — the render loop
# never fabricates levels.

import os
import sys
import random
import time
import traceback
import ctypes

import numpy as np
import moderngl

import pyglet

from .constants import (MAX_PARTS, N_GROUPS, PARAM_SPEC, BUILTINS,
                        ensure_builtin_files)
from .shaders import VERT_SRC, BLIT_FRAG_SRC, SCENES
from .schema import sanitize_vis, pack_parts_for_shader
from .bands import BandState
from .audio import AudioTap
from .roles import is_display as roles_is_display
from .display_child import DisplayChild
from .library import VisLibrary
from .menu import Menu
from .welcome import WelcomeModal
from .scenes import get_scene
from . import filters as filters_mod
from .windowing import (load_settings, save_settings, write_json,
                        create_window, fullscreen_on_current, extent,
                        make_fbo, persist_state, note_window_changed,
                        reconcile_window)
from . import input as inputmod
from . import modes as modes_mod
from . import presets as presets_mod
from . import autorandom as autorandom_mod
from . import vismanage as vismanage_mod
from .overlays import Overlays
from . import nowplaying
# from .lyrics import LyricsResolver
from . import scene_settings as ss_mod
from . import screenshots as screenshots_mod
from .fonts import load_editor_fonts
from .overlays import set_overlay_bold
from .audio import detect_tick
from .audio import audio_source_tick
from . import windowing as windowing_mod
from .perf import PerfManager

np_provider = nowplaying.np_provider
# resolver = LyricsResolver()
# NOTE: AudioTap is deliberately NOT created here. With the Windows
# spawn start method, capture child processes re-import __main__,
# which imports this module — a module-level AudioTap would spawn a
# new capture process per child, cascading without end and starving
# the original worker.

_shutdown_requested = False


def _break_alt_loop(app):
    """QUIT BRIDGE (2026-12-13): X button, menu quit and the ESC
    ladder all signal via app._quit_requested. The legacy manual pump
    polled that flag every frame — the macOS NSApp.run() alternate
    event loop does NOT (nothing registered it with pyglet's global
    app state, so pyglet.app.exit() was a no-op on it). Regression:
    window hid, process lived forever. Fix: break the Cocoa alternate
    loop explicitly (has_exit + platform notify + NSApp.stop_) so
    NSApp.run() returns and run()'s shared finally performs the real
    shutdown (audio teardown, settings flush, os._exit). The native
    Dock-right-click Quit path uses AppKit terminate: and is NOT
    routed through here. Safe to call repeatedly and from any
    context; returns True if a live alt loop was broken."""
    alt = getattr(app, "_alt_loop", None)
    if alt is None:
        return False
    try:
        alt.exit()
    except Exception as e:
        print("[eventloop] alt-loop exit failed: %r" % e, flush=True)
    return True
# legacy path: part-type name -> shader index. Constant; hoisted out
# of render() so the dict isn't rebuilt every frame.
TYPE_INDEX = {nm: i for i, nm in enumerate(
    ["core", "ring", "spiral", "streaks", "plasma", "sparks",
     "petals", "shell"])}

# ---- fps counter configuration ----
# Master switch for the periodic "[fps] xxx fps | avg render" console
# line. Set to False to silence the counter without touching the loop.
FPS_COUNTER_ENABLED = True
# How often the counter reports, in seconds (one window of measurement
# per print — the window resets after each report).
FPS_LOG_INTERVAL_S = 2.0

_interrupt_deadline = None      # monotonic deadline for forced exit
_interrupt_fd = None            # wakeup pipe (set_wakeup_fd)


def _interrupt_watchdog(fd):
    """Force-exit thread — the main line of defense when the main
    thread is wedged in a native call (hung win.flip() vsync swap is
    the observed case). Python signal handlers run only between
    bytecodes, so a blocked main thread NEVER runs _on_sigint; but
    CPython's C-level handler writes a byte to the wakeup fd on every
    SIGINT regardless of main-thread state. Blocking on that fd here
    makes Ctrl+C responsive even from deep inside a native call.

    Countdown: first Ctrl+C arms FORCE_EXIT_AFTER_S (graceful chance);
    each further SIGINT byte writes another byte to the fd and reads
    as an immediate second press -> hard exit."""
    import time as _t
    import os as _os
    import sys as _sys
    import signal as _signal
    global _shutdown_requested, _interrupt_deadline
    sigint_byte = _signal.SIGINT.to_bytes(1, "little")
    while True:
        try:
            b = _os.read(fd, 32)       # first SIGINT (non-blocking fd)
        except (OSError, ValueError):
            b = b"x"                    # fd closed at interpreter end
        if not b:
            _t.sleep(0.2)              # nothing pending: brief wait
            continue
        # set_wakeup_fd writes ONE BYTE PER SIGNAL, value = signal
        # number: SIGCONT/SIGWINCH/etc. arrive at startup and during
        # normal life (window resize, app activation) — only SIGINT is
        # Ctrl+C. Filter here or every activation would "quit" the app.
        # (iterating bytes yields ints; compare against the int value)
        if not any(bb == _signal.SIGINT for bb in b):
            continue
        _shutdown_requested = True
        if _interrupt_deadline is None:
            _interrupt_deadline = _t.monotonic() + FORCE_EXIT_AFTER_S
            print("Interrupted — shutting down. (press Ctrl+C again "
                  "to force-exit immediately)", flush=True)            # keep draining: one more SIGINT before the deadline
            # = force exit now (non-blocking fd: EAGAIN just means
            # no second press yet — NOT a reason to abandon countdown)
            dl = _interrupt_deadline
            while _t.monotonic() < dl:
                _t.sleep(0.2)
                try:
                    extra = _os.read(fd, 32)
                except BlockingIOError:
                    continue
                except (OSError, ValueError):
                    break
                # only a genuine second SIGINT forces immediate exit
                if any(bb == _signal.SIGINT for bb in extra):
                    break
            print("[exit] main thread unresponsive after interrupt — "
                  "forcing exit.", flush=True)
        else:
            print("[exit] force exit requested.", flush=True)
        # last-chance worker cleanup: os._exit skips daemon teardown,
        # so explicitly kill the capture worker and reap orphans here,
        # exactly as the normal shutdown path does. DISPLAY CHILDREN
        # TOO (dan, 2026-12-16): the forced-exit path previously only
        # reaped audio workers — every display child survived (they
        # outlive channel death by design), stacking python.exe
        # zombies across launches. Sweep them now, before os._exit.
        try:
            from .windowing import force_kill_display_children
            force_kill_display_children()
        except Exception:
            pass
        try:
            from .audio import reap_orphan_workers
            reap_orphan_workers(timeout=3.0)
        except Exception:
            pass
        try:
            _sys.stdout.flush()
            _sys.stderr.flush()
        except Exception:
            pass
        _os._exit(130)      # conventional 128+SIGINT


FORCE_EXIT_AFTER_S = 3.0


def _install_interrupt_watchdog():
    """Arm the fd-based interrupt watchdog (POSIX only — set_wakeup_fd
    requires a real fd, which Windows' Ctrl+C emulation lacks; there
    the signal-handler path still works). Returns True when armed."""
    import signal
    import threading
    global _interrupt_fd
    if not hasattr(signal, "set_wakeup_fd"):
        return False
    try:
        r, w = -1, -1
        r, w = os.pipe()
        os.set_blocking(w, False)   # set_wakeup_fd requirement
        os.set_blocking(r, False)   # watchdog polls, never blocks
        signal.set_wakeup_fd(w)
        threading.Thread(target=_interrupt_watchdog, args=(r,),
                         daemon=True,
                         name="dazzle-interrupt-watchdog").start()
        _interrupt_fd = w   # keep the write end referenced
        return True
    except (OSError, ValueError) as e:
        print("[exit] wakeup-fd watchdog unavailable (%r); falling "
              "back to signal-handler mode" % (e,), flush=True)
        return False


def _on_sigint(signum, frame):
    """SIGINT handler — secondary path, only meaningful when the main
    thread is actually executing bytecode (the wakeup-fd watchdog
    handles the blocked-main-thread case). Marks graceful shutdown and
    escalates to hard exit on repeat delivery.

    IMPORTANT: when the fd watchdog is armed it owns the deadline;
    this handler only flips the graceful flag (the watchdog reads the
    same SIGINT via the wakeup fd and starts its own countdown)."""
    global _shutdown_requested, _interrupt_deadline
    _shutdown_requested = True
    if _interrupt_deadline is not None or _interrupt_fd is not None:
        # watchdog owns escalation (armed) or is already counting down
        return
    _interrupt_deadline = time.monotonic() + FORCE_EXIT_AFTER_S
    print("Interrupted — shutting down. (press Ctrl+C again to "
          "force-exit immediately)", flush=True)


def _restore_mirrors(app):
    """Open mirror windows saved in settings (and added via --mirror).
    Scheduled: runs after the deferred startup move has placed the
    master window."""
    names = app.settings.get("mirrors") or []
    main_dev = windowing_mod.current_monitor_name(app)
    opened = 0
    for name in names:
        if not isinstance(name, str) or not name:
            continue
        if name == main_dev:
            continue   # never mirror the master's own monitor
        win = windowing_mod.create_mirror_window(app, name)
        if win is not None:
            app.mirrors[name] = win
            opened += 1
    if opened:
        print("[diag] restored %d mirror window(s)" % opened)


class App:
    # ---- paint-loop error rate limiting (see on_window_draw) ----
    _paint_err_count = 0        # failures since last report
    _paint_err_last = 0.0       # monotonic time of last report
    def __init__(self):
        self._was_silent = False
        self._silent_since = None
        self.settings = load_settings()
        self.scene_settings = ss_mod.load_scene_settings()
        self.lib = VisLibrary()
        from .selectlist import SelectList
        # per-content-type selectable lists (scenes first; filters and
        # clock fonts join in a later phase). Disabled ids persist in
        # settings.json["disabled_scenes"] as vis file basenames.
        self.scene_list = SelectList(self, "disabled_scenes")
        self.filter_list = SelectList(self, "disabled_filters",
                                      locked_ids=("NONE",))
        self.font_list = SelectList(self, "disabled_fonts")
        self.popup_mode = "scenes"   # which list the popup shows
        ss_mod.seed_defaults(self.scene_settings, self.lib)

        # ---- auto-randomizer state (single source of truth) ----
        # modes: "off" | "variations" (A: re-roll configs in current
        # scene) | "scenes" (Shift+A: hop to new scenes).
        stored_mode = self.settings.get("auto_random_mode")
        if stored_mode in ("off", "variations", "scenes"):
            self.auto_mode = stored_mode
        else:
            # legacy boolean setting
            self.auto_mode = ("variations"
                              if self.settings.get("auto_random") else "off")
        self.settings["auto_random_mode"] = self.auto_mode
        self.settings["auto_random"] = self.auto_mode != "off"
        self._auto_slow = 0.0
        self._auto_battery = 0.0
        self._auto_last_fire = -1e9
        self._auto_last_dbg = 0.0
        self.mirrors = {}   # device_name -> mirror window
        load_editor_fonts()

        # audio capture — created here (post-__main__-guard), never at
        # module level; settings pass through so "audio_device" is
        # actually honored by the worker
        # WELCOME GATE (first launch, all platforms): park the capture
        # pipeline behind DEFERRED_S until the user acks the welcome
        # modal (privacy: nothing is captured before an explicit
        # acknowledgment). welcome.WelcomeModal.accept() calls
        # tap.start_now(); later launches construct AudioTap normally
        # (its own START_DELAY_S window-fronting shim applies).
        # STARTUP --welcome (DAZZLE_WELCOME=1): force-show the modal
        # even when welcome_shown is saved, for testing/re-auth runs.
        import os as _os
        forced_welcome = _os.environ.get("DAZZLE_WELCOME") == "1"
        from .welcome import welcome_needed, DEFERRED_S as WELCOME_DEFER
        self._welcome_pending = forced_welcome \
            or welcome_needed(self.settings)
        self.tap = AudioTap(
            self.settings,
            start_delay=WELCOME_DEFER if self._welcome_pending else None) \
            if not roles_is_display() else None
        if self.tap is None:
            # Display-role child: no capture, no welcome, no audio
            # tuning. Band data arrives over the IPC channel instead
            # (display_child.DisplayChild owns it).
            self._welcome_pending = False
            self.display_child = DisplayChild(self)
            # PER-MONITOR OVERRIDE (schema v2): a child boots from its
            # per_monitor divergence, not the flat (master's) values.
            # Merge the child's scoped keys over the flat in-memory
            # settings so every existing reader (filter_index init,
            # show_hud init, last_visualization lookup below,
            # SelectList loads) sees the child's own prefs with zero
            # further changes. Children never persist settings
            # (supervisor is sole writer), so this stays process-local.
            from .permon import pm_dict, PER_MON_KEYS
            _pm = pm_dict(self) or {}
            _ent = _pm.get(str(self.display_child.display)) or {}
            if isinstance(_ent, dict):
                for _k in PER_MON_KEYS:
                    if _k in _ent:
                        self.settings[_k] = _ent[_k]

        set_overlay_bold(bool(self.settings.get("editor_bold", False)))
        self.toast_text = ""
        self.toast_until = 0.0
        self.pending_hold = None     # armed by input.py for hold-to-save
        self._preset_cursor = None
        self._fav_cursor = None

        # restore last visualization (by filename, fallback: index 0)
        last_vis = self.settings.get("last_visualization")
        start_index = 0
        if last_vis:
            base = os.path.basename(str(last_vis))
            for i, (path, _) in enumerate(self.lib.files):
                if os.path.basename(path) == base:
                    start_index = i
                    break
        self.vis = sanitize_vis(BUILTINS[0])
        self.vis_index = start_index
        self.current_path = (self.lib.files[start_index][0]
                             if self.lib.files else None)
        if self.lib.files and start_index < len(self.lib.files):
            vis = self.lib.load(start_index)
            if vis is not None:
                self.vis = vis

        # ---- core state ----
        self.decay = 0.95
        self.beat_flash = 0.6
        self.show_hud = bool(self.settings.get("show_hud", True))
        self._menu_rect = None
        self.list_open = False
        self.list_preview = False        # popup live-preview (RIGHT toggles)
        self.list_snapshot = None        # state when popup opened
        self.editor_open = False
        self.sel_part = 0
        self.last_write = 0.0
        self.saving_as = False
        self.save_buf = ""
        self.band = BandState()
        self.t0 = time.perf_counter()
        self.last_dt = 1.0 / 60.0
        self.seed = random.randint(1, 1000000)

        # ---- five abstract interaction channels (legacy) ----
        amounts = self.settings.get("channel_amounts", [1.0] * N_GROUPS)
        try:
            amounts = [min(3.0, max(0.0, float(a))) for a in amounts][:N_GROUPS]
            while len(amounts) < N_GROUPS:
                amounts.append(1.0)
        except (TypeError, ValueError):
            amounts = [1.0] * N_GROUPS
        self.channel_amounts = amounts
        self.channel_levels = [0.0] * N_GROUPS
        self.sel_channel = 0

        # ---- mode system (state owned here; logic in modes.py) ----
        # modes[i] = index of the selected mode for scene option i
        # overrides[i] = fine-tuned value or None (None = use modes[i])
        self.modes = []
        self.overrides = []
        self.mode_locks = []
        self.sel_mode = 0

        # ---- global post-filters ----
        # index 0 = passthrough (skip the pass entirely); programs are
        # compiled lazily on first use, one VAO rebound per active filter.
        self.filters = filters_mod
        self.filter_index = int(self.settings.get("filter", 0) or 0)
        if not (0 <= self.filter_index < len(self.filters.FILTERS)):
            self.filter_index = 0
        self.filter_progs = [None] * len(self.filters.FILTERS)
        self.filter_vao = None
        self.filter_prog_idx = -1

        # ---- misc UI state ----
        self.last_click_time = 0.0
        self.last_click_pos = (0, 0)
        self.drag_state = None       # armed on left press; drives window drag
        self.confirm_quit = False
        self.confirm_stamp = 0.0
        # self.lyrics_mode = False
        self.sync_offset = 0.0
        self.last_track_key = None
        self.dim_uniform = 0.0
        self._screenshot_requested = False   # consumed at end of render()
        self._screenshot_last = 0.0          # monotonic time of last shot
        # self.resolver = resolver             # lyrics resolver (module global)
        
        # ---- mouse auto-hide ----
        # Seconds of pointer inactivity before the cursor is hidden;
        # any mouse event makes it visible again instantly.
        self.MOUSE_IDLE_HIDE_S = 3.0
        self._mouse_last_active = time.perf_counter()
        self._mouse_hidden = False

        # ---- window (delegated to windowing) ----
        self.win, self.restored_fullscreen, self.target_monitor = \
            create_window(self)

        # ---- DISPLAY ROLE post-connect: hello + first state fetch.
        # The DisplayChild was constructed earlier (pre-window); the
        # supervisor connection and heartbeat clock start now that the
        # render loop is imminent.
        self._display_mode = roles_is_display()
        if self._display_mode:
            dc = getattr(self, "display_child", None)
            if dc is not None:
                dc.start()

        # live window-tracking state (create_window populates it; this
        # fallback keeps the attributes defined in every code path)
        if not hasattr(self, "win_geom"):
            self.win_geom = {"pos": None, "size": None,
                             "monitor": None, "last_change": 0.0}
            self._persist_pending = False

        # ---- GL context & programs ----
        self.ctx = moderngl.create_context()
         # Presentation pacing is decided once by apply_fps_limit().
        # No raw WGL swap-interval handling anymore.

                                    
        self.prog = None          # legacy monolith, compiled on demand
        self.blit = self.ctx.program(vertex_shader=VERT_SRC,
                                     fragment_shader=BLIT_FRAG_SRC)
        self.quad = self.ctx.buffer(np.array([-1, -1, 1, -1, -1, 1, 1, 1],
                                             dtype="f4").tobytes())
        # the fullscreen quad never changes: upload once, never per frame
        self.quad.write(np.array([-1, -1, 1, -1, -1, 1, 1, 1],
                                 dtype="f4").tobytes())
        self.vao = None           # rebuilt per program (lazy)
        self._vao_prog = None
        self.blit_vao = self.ctx.vertex_array(self.blit,
                                              [(self.quad, "2f", "in_pos")])

        w, h = self.win.get_framebuffer_size()
        self.ping = make_fbo(self.ctx, w, h)
        self.pong = make_fbo(self.ctx, w, h)
        self.size = (w, h)

        self.overlays = Overlays()
        # self.editor = EditorPanel(self)
        self.editor = Menu(self)
        # FIRST-LAUNCH FLOW (v16): the epilepsy/photosensitivity
        # DISCLAIMER comes FIRST (declining quits the app), then the
        # welcome modal. The overlay slot (app.welcome_modal) hosts
        # both stages in sequence; input.py's existing intercept routes
        # keys/clicks to whichever is active (same duck-type interface).
        # Audio stays parked until the LAST modal's accept() calls
        # tap.start_now(); the black veil dies with the overlay slot.
        # Stage selection:
        #   disclaimer unacked -> DisclaimModal (decline = quit;
        #                          accept chains to welcome if needed)
        #   disclaimer acked, welcome unacked -> WelcomeModal
        #   both acked         -> None (normal startup)
        # STARTUP --welcome (DAZZLE_WELCOME=1) force-shows the welcome
        # stage regardless (used for testing/re-auth runs).
        from .disclaimer import DisclaimModal
        _need_disclaim = not bool(
            getattr(self, "settings", {}).get("disclaimer_ack", False))
        _need_welcome = bool(self._welcome_pending)
        if _need_disclaim and not _need_welcome:
            # dan dialed welcome already; still MUST see disclaimer
            self.welcome_modal = DisclaimModal(self)
        elif _need_disclaim:
            self.welcome_modal = DisclaimModal(self)
        elif _need_welcome:
            self.welcome_modal = WelcomeModal(self)
        else:
            self.welcome_modal = None
        self.apply_fps_limit()
        self.perf = PerfManager(self)

        # READY-FRAME FULLSCREEN (dan, 2026-12-16): no timed fullscreen
        # here. The window launches WINDOWED on its monitor; render()'s
        # ready gate fires after ~5 presented frames and fullscreens
        # through the ONE canonical path (fullscreen_on_current) if
        # that monitor was fullscreen at last close.
    # ------------- scene & program helpers -------------
    def current_scene_obj(self):
        sid = self.vis.get("scene")
        if isinstance(sid, int):
            return None                    # legacy numeric scene id
        obj = get_scene(sid)
        return obj if (obj is not None and obj.interactive) else None

    def _extent(self):
        """Half-extents of the scene coordinate space, delegating to
        windowing.extent (uv = v_uv - 0.5, x aspect-scaled)."""
        return extent(self)

    def _legacy_program(self):
        """Compile the legacy monolith shader lazily — only needed for
        old JSONs with numeric scene ids / parts visualizations.
        Also keeps self.vao bound to THIS program: the ported-scene
        path rebinds self.vao to each scene's own program, so after
        visiting any ported scene the legacy path must rebind too —
        moderngl's VertexArray.render() uses the program the VAO was
        created with, and rendering through a foreign VAO silently
        draws nothing (the 'frozen last frame' bug)."""
        if self.prog is None:
            from .shaders import FRAG_SRC
            self.prog = self.ctx.program(vertex_shader=VERT_SRC,
                                         fragment_shader=FRAG_SRC)
        if self.vao is None or \
                getattr(self, "_vao_prog", None) is not self.prog:
            self.vao = self.ctx.vertex_array(
                self.prog, [(self.quad, "2f", "in_pos")])
            self._vao_prog = self.prog
        return self.prog

    # ------------- window event shims (delegating) -------------
    def on_window_draw(self):
        if _shutdown_requested:
            pyglet.app.exit()
            return
        try:
            self.render(self.last_dt)
        except Exception:
            # We are inside a WM_PAINT ctypes callback: letting this
            # raise means Python prints a full traceback on EVERY
            # repaint (33 MB of log in one session). Catch here,
            # report at most once per 5 seconds.
            App._paint_err_count += 1
            now = time.monotonic()
            if now - App._paint_err_last > 5.0:
                traceback.print_exc()
                print("!! on_window_draw: render failed x%d "
                      "(further repeats suppressed 5s)"
                      % App._paint_err_count, flush=True)
                App._paint_err_count = 0
                App._paint_err_last = now

    def on_key(self, symbol, modifiers):
        return inputmod.on_key(self, symbol, modifiers)

    def on_window_key_release(self, symbol, modifiers):
        return inputmod.on_key_release(self, symbol, modifiers)

    def on_text(self, text):
        inputmod.on_text(self, text)

    def _mouse_activity(self):
        """Any mouse interaction: show the cursor and reset the
        idle timer used by the auto-hide."""
        self._mouse_last_active = time.perf_counter()
        if self._mouse_hidden:
            self._mouse_hidden = False
            try:
                self.win.set_mouse_visible(True)
            except Exception:
                pass

    def on_mouse_press(self, x, y, button, modifiers):
        self._mouse_activity()
        return inputmod.on_mouse_press(self, x, y, button, modifiers)

    def on_mouse_drag(self, x, y, dx, dy, buttons, modifiers):
        self._mouse_activity()
        inputmod.on_mouse_drag(self, x, y, dx, dy, buttons, modifiers)

    def on_mouse_motion(self, x, y, dx, dy):
        self._mouse_activity()
        inputmod.on_mouse_motion(self, x, y, dx, dy)

    def on_mouse_scroll(self, x, y, scroll_x, scroll_y):
        self._mouse_activity()
        inputmod.on_mouse_scroll(self, x, y, scroll_x, scroll_y)
        
    def on_window_move(self, x, y):
        note_window_changed(self)

    def on_window_resize(self, w, h):
        note_window_changed(self)

    def _effective_fps_cap(self):
        """Single source of truth for the pacer/vsync decision cap.

        Priority: benchmark target (bench.bench_fps_cap, session-only,
        NEVER persisted to settings) -> fps_unlocked -> fps_cap."""
        bench = getattr(self, "bench", None)
        target = getattr(bench, "fps_target", None) if bench else None
        if target is not None:
            return int(target)
        if bool(self.settings.get("fps_unlocked", False)):
            return None
        return int(self.settings.get("fps_cap", 60) or 60)

    def apply_fps_limit(self):
        """Presentation pacing, re-run after a settings change or a
        monitor transition. Two mechanisms, with the driver's actual
        state as the arbiter:
          * vsync (swap interval 1): requested only when it cannot
            undercut the user's rate (cap > refresh, or uncapped with
            the vsync preference). Set DIRECTLY via wglSwapIntervalEXT
            — pyglet's set_vsync is not trusted on this machine.
          * software pacer (fixed-cadence deadlines in run()): enforces
            the cap whenever vsync is not genuinely active.
        Verification: the next rendered frame reads the driver's real
        swap interval; if it disagrees, set_swap_interval retries once,
        and if the driver still refuses, the pacer takes over."""
        # perf tier cap override (low=30, medium=60, high=user setting)
        tier_cap = getattr(self, "perf", None) is not None \
            and self.perf.fps_cap
        cap = self._effective_fps_cap()
        if tier_cap is not None and tier_cap is not False:
            cap = min(cap, int(tier_cap)) if cap else int(tier_cap)
        want_vsync = bool(self.settings.get("vsync", True))
        refresh = None
        try:
            refresh = windowing_mod.get_refresh_rate(self.win)
        except Exception:
            pass

        # vsync paces at 'refresh' fps. It's safe only when that
        # can't undercut what the user asked for:
        #   - no cap (unlock): never vsync — user wants maximum rate
        #   - cap <= refresh: never vsync — pacer must reach the cap
        #   - cap > refresh or cap unknown: vsync is fine IF wanted
        #   - no cap and vsync preference: vsync ON (native refresh,
        #     tear-free), which is also the effective pace
        if cap is None:
            vsync_on = want_vsync
        elif refresh is None:
            vsync_on = False          # can't verify it won't undercut
        else:
            vsync_on = want_vsync and cap > refresh

        # Set the swap interval DIRECTLY on the window's context. This
        # works only if the context is current; from the render thread
        # (monitor/menu triggers) it always is. From __init__ it may
        # not be — the readback in render() catches that and retries.
        try:
            ok = windowing_mod.set_swap_interval(1 if vsync_on else 0)
        except Exception as e:
            ok = False
            print("[fps] set_swap_interval(%s) failed: %r"
                  % (vsync_on, e), flush=True)
        # vsync_effective=True means the pump loop's software pacer
        # backs off because the hardware is doing the pacing. Starts
        # provisional; render()'s readback corrects it.
        self.vsync_effective = vsync_on and ok
        self._vsync_want = vsync_on
        self._vsync_pending_verify = True
        # Remember which monitor this pacing decision was made for;
        # render() re-runs the decision when the window moves to a
        # monitor whose refresh rate differs.
        try:
            self._pacing_monitor = windowing_mod.current_monitor_name(self)
        except Exception:
            self._pacing_monitor = None
        state = (vsync_on, want_vsync, cap, refresh, ok)
        if state != getattr(self, "_last_fps_state", None):
            self._last_fps_state = state
            print("[fps] vsync=%s (setting=%s, cap=%s, refresh=%s, "
                  "wgl_set=%s)" % (vsync_on, want_vsync, cap, refresh,
                                   ok), flush=True)
                
    # ------------- settings save (thin delegate) -------------
    def persist_state(self, final=False):
        # DISPLAY ROLE: children never write settings.json — the
        # supervisor is the sole writer (race-prevention policy).
        if getattr(self, "display_child", None) is not None:
            return
        persist_state(self, final=final)
        
    def grid_shutdown_children(self):
        """Quit every display child NOW, visibly (dan, 2026-12-15):
        any close path must first dismiss the extra windows, then the
        main window — leaving orphan visualizer windows on the other
        monitors looked broken. Idempotent; safe on every exit path
        (X button, double-ESC confirm, SIGTERM, dock-quit) because it
        just forwards a stop to the in-process supervisor, whose stop()
        already terminates the child processes."""
        sup = getattr(self, "supervisor", None)
        if sup is not None and not getattr(self, "_grid_children_down",
                                           False):
            self._grid_children_down = True
            print("[grid] closing display children...", flush=True)
            try:
                sup.stop()
            except Exception as e:
                print("[grid] child close failed: %s" % e, flush=True)
            self.supervisor = None   # teardown hook won't double-stop

    def on_window_close(self):
        """X button / system close: shut down cleanly instead of
        destroying the window while the event loop keeps running."""
        print("[diag] window close requested (X button)")
        # DISPLAY CHILD BYE (fix, dan 2026-12-15): announce 'bye'
        # BEFORE anything else so the supervisor retires this ordinal
        # and the watchdog never respawn-cycles a deliberately closed
        # window (observed: closed windows resurrecting after ~8s).
        _dc = getattr(self, "display_child", None)
        if _dc is not None:
            try:
                _dc.client.send({"t": "bye", "display": _dc.display})
                print("[display %d] bye sent" % _dc.display, flush=True)
            except Exception:
                pass
        # CLOSE ORDER (dan, 2026-12-15): extra windows first, main last.
        self.grid_shutdown_children()
        # The app runs a MANUAL pump loop (run() in app.py), not
        # pyglet's event loop, so pyglet.app.exit() is a no-op here.
        # Raise the flag the pump loop actually checks.
        self._quit_requested = True
        # QUIT BRIDGE: under the NSApp.run() alternate event loop
        # (macOS), pyglet.app.exit() cannot stop it — the alt loop
        # instance is app-owned, not pyglet's global default. Break it
        # explicitly; frame()'s quit-flag branch would also catch this
        # on the next tick, but calling it here removes any lag.
        _break_alt_loop(self)
        # Instant visual exit: hide the window NOW, before the pump
        # loop's final frame / teardown. The user perceives an
        # immediate close; cleanup continues in the background.
        try:
            self.win.set_visible(False)
        except Exception:
            pass
        pyglet.app.exit()   # harmless; also covers a future switch
        return pyglet.event.EVENT_HANDLED

    # ------------- global post-filters -------------
    def cycle_filter(self, direction=1):
        """F/D: cycle the global full-frame filter and persist it.
        Disabled filters are skipped; lands on NONE when every other
        filter is off."""
        from .vismanage import _filter_list_sync
        _filter_list_sync(self)
        fl = self.filter_list
        n = len(fl.items)
        if not n:
            return
        idx = fl.next_enabled(self.filter_index, direction)
        if idx is None:
            # current filter was disabled (or everything is off):
            # fall back to NONE (index 0) — it stays force-enabled
            idx = 0 if fl.enabled(0) else None
        if idx is None:
            return
        self.filter_index = idx
        self.settings["filter"] = self.filter_index
        save_settings(self.settings)
        if os.environ.get("DAZZLE_VERBOSE"):
            print("Filter: %s" % self.filters.filter_name(self.filter_index))

    # ------------- mode system (delegates -> modes.py) -------------
    def _opts(self):
        return modes_mod.opts(self)

    def _sync_modes_to_vis(self):
        modes_mod.sync_modes_to_vis(self)

    def _modes_write(self):
        modes_mod.modes_write(self)

    def _mode_store(self):
        return modes_mod.mode_store(self)

    def mode_value(self, i):
        return modes_mod.mode_value(self, i)

    def mode_uniforms(self):
        return modes_mod.mode_uniforms(self)

    def mode_label(self, i):
        return modes_mod.mode_label(self, i)

    def cycle_mode(self, slot, direction=1):
        modes_mod.cycle_mode(self, slot, direction)

    def mode_adjust(self, sign):
        return modes_mod.mode_adjust(self, sign)

    def randomize_config(self):
        modes_mod.randomize_config(self)

    # ------------- presets (delegates -> presets.py) -------------
    def _preset_store(self):
        return presets_mod.preset_store(self)

    def _preset_key(self):
        return presets_mod.preset_key(self)

    def _saved_slots(self):
        return presets_mod.saved_slots(self)

    def _auto_label(self):
        return presets_mod.auto_label(self)

    def _snapshot_config(self, with_scene=False):
        return presets_mod.snapshot_config(self, with_scene)

    def _apply_config(self, snap, respect_locks=False):
        presets_mod.apply_config(self, snap, respect_locks)

    def _save_ss(self):
        presets_mod.save_ss(self)

    def preset_save(self, slot):
        presets_mod.preset_save(self, slot)

    def preset_delete(self, slot):
        return presets_mod.preset_delete(self, slot)

    def preset_load(self, slot):
        presets_mod.preset_load(self, slot)

    def preset_step(self, direction=1):
        presets_mod.preset_step(self, direction)

    def preset_random(self):
        presets_mod.preset_random(self)

    def preset_save_global(self, slot):
        presets_mod.preset_save_global(self, slot)

    def preset_load_global(self, slot):
        presets_mod.preset_load_global(self, slot)

    def favorite_step(self, direction=1):
        presets_mod.favorite_step(self, direction)

    def _switch_to_scene(self, scene_id):
        return presets_mod.switch_to_scene(self, scene_id)

    def _favorite_get(self, bank, slot):
        return presets_mod.favorite_get(self, bank, slot)

    def favorite_apply(self, bank, slot):
        presets_mod.favorite_apply(self, bank, slot)

    def favorite_rename(self, bank, slot, text):
        presets_mod.favorite_rename(self, bank, slot, text)

    def favorite_delete(self, bank, slot):
        presets_mod.favorite_delete(self, bank, slot)

    # ------------- auto-randomizer (delegates -> autorandom.py) -----
    def _auto_tick(self, data, now):
        autorandom_mod.auto_tick(self, data, now)

    def _auto_fire(self, reason, hop_pref=False):
        autorandom_mod.auto_fire(self, reason, hop_pref)

    def auto_set(self, mode):
        autorandom_mod.auto_set(self, mode)

    def break_auto_random(self, reason=""):
        autorandom_mod.break_auto_random(self, reason)

    def _disarm_auto(self):
        autorandom_mod.disarm_auto(self)

    def randomize_any_scene(self, auto=False):
        autorandom_mod.randomize_any_scene(self, auto)

    # ------------- visualization mgmt (-> vismanage.py) ------------
    def load_index(self, index, reseed=True):
        vismanage_mod.load_index(self, index, reseed)

    def next_visualization(self):
        vismanage_mod.next_visualization(self)

    def prev_visualization(self):
        vismanage_mod.prev_visualization(self)

    def new_visualization(self):
        vismanage_mod.new_visualization(self)

    def set_warp(self, key, v):
        vismanage_mod.set_warp(self, key, v)

    def set_param(self, key, v):
        vismanage_mod.set_param(self, key, v)

    def set_hue(self, v):
        vismanage_mod.set_hue(self, v)

    def set_scene_param(self, key, v):
        vismanage_mod.set_scene_param(self, key, v)

    def write_current(self, force=False):
        vismanage_mod.write_current(self, force)

    def start_save_as(self):
        vismanage_mod.start_save_as(self)

    def commit_save_as(self):
        vismanage_mod.commit_save_as(self)

    def poll_hot_reload(self):
        vismanage_mod.poll_hot_reload(self)


    def tap_poll_throttled(self):
        """The audio tap updates at capture-buffer rate (~20-50 Hz);
        polling it and recomputing band values every render call wastes
        ~95% of the work when unlocked. Cache at 50 Hz."""
        now = time.perf_counter()
        # FIRST-FRAME GUARD (dan 2026-12-15): the throttled poll only
        # runs every 20ms, so the very first render frame(s) call this
        # BEFORE any poll has populated _tap_cache — returning the raw
        # attr raised AttributeError, and consumers downstream hit
        # KeyError 'rms' (autorandom reads data["rms"]). Always return
        # a COMPLETE tap-shaped dict (zeros = silence, no crash).
        if not hasattr(self, "_tap_cache"):
            self._tap_cache = {"groups": [0.0] * 5,
                               "rms": 0.0, "beat": 0.0,
                               "source": "pre-poll",
                               "l_rms": 0.0, "r_rms": 0.0,
                               "balance": 0.0, "corr": 0.0,
                               "side": 0.0, "centroid": 0.0,
                               "flux": 0.0, "gate_rms": 0.0,
                               "agc_gain": 0.0, "floor_rms": 0.0}
            self._band_vals = self.band.update(self.last_dt,
                                               self._tap_cache["groups"])
        if now - getattr(self, "_tap_last", 0.0) > 0.02:
            self._tap_last = now
            if self.tap is None and getattr(self, "display_child",
                                            None) is not None:
                # DISPLAY ROLE: bands arrive over IPC; no tap. Feed the
                # child's latest raw groups straight into the shared
                # Bands state machine so every uniform path is
                # unchanged downstream. band_raw_groups() returns a
                # COMPLETE tap-shaped dict (fix, dan 2026-12-15: the
                # old wrapper {"groups": <full dict>} double-nested it,
                # so data["rms"] raised KeyError per frame — black
                # windows).
                _raw = self.display_child.band_raw_groups()
                # SHAPE-TOLERANT (dan 2026-12-15): older display_child
                # returns a bare list (crash-observed when app.py was
                # updated but display_child.py was stale: "list indices
                # must be integers"). Accept both shapes; meters zeroed.
                if isinstance(_raw, dict):
                    self._tap_cache = _raw
                else:
                    self._tap_cache = {"groups": _raw,
                                       "rms": 0.0, "beat": 0.0,
                                       "source": "display-child",
                                       "l_rms": 0.0, "r_rms": 0.0,
                                       "balance": 0.0, "corr": 0.0,
                                       "side": 0.0, "centroid": 0.0,
                                       "flux": 0.0, "gate_rms": 0.0,
                                       "agc_gain": 0.0, "floor_rms": 0.0}
                self._band_vals = self.band.update(
                    self.last_dt, self._tap_cache["groups"])
            else:
                self._tap_cache = self.tap.poll()
                self._band_vals = self.band.update(
                    self.last_dt, self._tap_cache["groups"])
                # GRID MASTER: same band frame feeds the supervisor's
                # broadcast to display children (50 Hz downstream of
                # the 50 Hz throttle here — supervisor._band_loop
                # transmits whatever is newest).
                sup = getattr(self, "supervisor", None)
                if sup is not None:
                    sup.feed_bands(self._tap_cache["groups"],
                                   self._tap_cache.get("rms", 0.0),
                                   self._tap_cache.get("beat", 0.0))
        return self._tap_cache, self._band_vals
    
    # ------------- toasts (shared by the split modules) -------------
    def preset_toast(self, text, seconds=None, force=False):
        """Brief on-screen confirmation (drawn by overlays). Lifetime
        defaults to the persisted 'toast_secs' setting (SETUP tab).
        Rules:
          * Never shown when the overlay is hidden (show_hud off) —
            a toast with no HUD is stray text on the artwork.
          * Suppressed while an AUTO change is in progress (_auto_
            toasting flag set by auto_fire) — the user didn't ask
            for feedback about an automatic hop; the Auto meter
            already communicates it.
          * force=True bypasses BOTH suppressions — reserved for
            toasts the user must see regardless of HUD state (e.g.
            Shift+\\ audio-source switching: the user pressed a key
            and deserves feedback even with the HUD hidden)."""
        if not force:
            if not getattr(self, "show_hud", True):
                return
            if getattr(self, "_auto_toasting", False):
                return
        if seconds is None:
            try:
                seconds = float(self.settings.get("toast_secs", 2.0))
            except (TypeError, ValueError):
                seconds = 2.0
        self.toast_text = text
        self.toast_until = time.monotonic() + seconds

    def _render_filter(self, src, dst, now):
        """Run the active global filter: sample src, write dst.
        Passthrough (index 0) is skipped by the caller entirely."""
        idx = self.filter_index
        src_f, src_name = self.filters.FILTERS[idx]
        if self.filter_progs[idx] is None:
            self.filter_progs[idx] = self.ctx.program(
                vertex_shader=self.filters.VERT_SRC,
                fragment_shader=src_f)
            if os.environ.get("DAZZLE_VERBOSE"):
                print("filter compiled: %s" % src_name)
        prog = self.filter_progs[idx]
        if self.filter_vao is None or self.filter_prog_idx != idx:
            self.filter_vao = self.ctx.vertex_array(
                prog, [(self.quad, "2f", "in_pos")])
            self.filter_prog_idx = idx
        w, h = self.size
        src.color_attachments[0].use(0)
        prog["u_tex"].value = 0
        if "u_res" in prog:
            prog["u_res"].value = (float(w), float(h))
        if "u_time" in prog:
            prog["u_time"].value = now
        dst.use()
        self.filter_vao.render(moderngl.TRIANGLE_STRIP)

    # ------------- render loop -------------
    # ---- per-stage frame timing (perf HUD, toggled with ';') ----
    _PERF_WIN_S = 30.0          # worst-case/jitter window

    def perf_reset(self):
        self._perf = {}
        self._perf_win = {}     # name -> [window_start, max_in_window]
        self._perf_spk = {"frames": 0, "s16": 0, "s33": 0, "min": None}

    def _perf_frame(self, secs):
        """Per-frame stats for frame_total: spike counts, min."""
        if not hasattr(self, "_perf_spk"):
            self._perf_spk = {"frames": 0, "s16": 0, "s33": 0, "min": None}
        spk = self._perf_spk
        spk["frames"] += 1
        if secs > 0.0166:
            spk["s16"] += 1
        if secs > 0.0333:
            spk["s33"] += 1
        if spk.get("min") is None or secs < spk["min"]:
            spk["min"] = secs

    def _perf_ema(self, name, value):
        """EMA-smooth a per-frame stage timing (seconds), and track
        window max/min for worst-case + jitter display. The RAW value
        is kept in self._perf_raw — the [HITCH] print must use raw
        per-frame times, not the smoothed EMA (smoothing made hitch
        attribution mush: every hitch printed near-average stages)."""
        self._perf_raw = getattr(self, "_perf_raw", {})
        self._perf_raw[name] = value
        prev = self._perf.get(name)
        if prev is None:
            self._perf[name] = value
        else:
            self._perf[name] = prev + (value - prev) * 0.1
        if not hasattr(self, "_perf_win"):
            self._perf_win = {}
        now_m = time.monotonic()
        w = self._perf_win.get(name)
        if w is None or now_m - w[0] > self._PERF_WIN_S:
            self._perf_win[name] = [now_m, value, value]
        else:
            w[1] = max(w[1], value)
            w[2] = min(w[2], value)

    def render(self, dt):
        # ---- perf HUD staging (toggled with ';') ----
        _pf = time.perf_counter
        _stage = {}
        _stage["t0"] = _pf()
        _t1 = _pf()
        # ---- OCCLUSION SKIP (dan, 2026-12-22, macOS) ----
        # When the window is occluded / in the background, macOS
        # throttles the compositor: every win.flip() blocks on a
        # present that never comes on schedule, so >50ms gaps stream
        # into the hitch log forever and the watchdog eventually reads
        # the jam as a 15s stall and force-quits. NSWindow.occlusionState
        # reports it directly (NSWindowOcclusionStateVisible = 1<<1):
        # while occluded, SKIP the whole sim + GL pass. render()
        # returns instantly (watchdog heartbeat keeps ticking), the
        # hitch log stays silent, and dt is clamped on the foreground
        # return so the scene simply resumes.
        nsw = getattr(self.win, "_nswindow", None)
        if nsw is not None:
            try:
                _occluded = not bool(nsw.occlusionState() & 2)
            except Exception:
                _occluded = False
            if _occluded:
                self._occluded = True             # watchdog: nap grace
                self._hitch_prev_t = _pf()   # silence the hitch log
                self._perf_raw = {}
                return
        self._occluded = False
        # ---- hitch watchdog: flag any frame whose FULL cost (since the
        # previous render finished) blew the budget; prints the stage
        # breakdown so the guilty pass is identifiable from the log.
        try:
            _hw_prev = getattr(self, "_hitch_prev_t", None)
            _hitch_log = self.settings.get("hitch_log", True) \
                if hasattr(self, "settings") else True
            if _hw_prev is not None and _hitch_log:
                _hw_gap = _pf() - _hw_prev
                if _hw_gap > 0.05:
                    _stages = getattr(self, "_perf_raw",
                                      {}) or getattr(self, "_perf", {})
                    _parts = " ".join(
                        "%s=%.1fms" % (k, v * 1000.0)
                        for k, v in sorted(_stages.items(),
                                           key=lambda kv: -kv[1])[:6])
                    print("[HITCH] %.0fms ago-frame-stages: %s"
                          % (_hw_gap * 1000.0, _parts), flush=True)
            self._hitch_prev_t = _pf()
        except Exception:
            pass
        self._perf_stage = _stage
        if not hasattr(self, "_perf"):
            self._perf = {}
        self.last_dt = dt
        # ---- DISPLAY ROLE channel pump: consume supervisor messages
        # (bands/state/transition), fire due coordinated transitions,
        # and send the periodic heartbeat. Skipped entirely in normal
        # single-process launches.
        _dc = getattr(self, "display_child", None)
        if _dc is not None:
            _dc.pump()
            _dc.tick_transition()
            _dc.hb_due()
        # ---- frame-time ring (microstutter instrument; see
        # glmonitor.report_frame_times) — O(1) per frame
        try:
            from .glmonitor import record_frame as _rf
            _rf(dt)
        except Exception:
            pass
        # ---- benchmark sweep (--bench / DAZZLE_BENCH env): steps the
        # scene tour before this frame is rendered; dt of THIS frame
        # belongs to the scene loaded last step, so step() runs first
        # and the fresh scene's first measured frame is the NEXT call.
        bench = getattr(self, "bench", None)
        if bench is not None and bench.phase != bench.P_DONE:
            bench.step(dt)
        # monitor transition: re-decide pacing once. Probing monitor
        # identity is a Win32 enumeration every call — throttle the
        # probe to 2 Hz instead of every frame. Drag-to-monitor
        # latency of 0.5s is imperceptible.
        try:
            _now_mono = time.monotonic()
            if _now_mono - getattr(self, "_monprobe_last", 0.0) > 0.5:
                self._monprobe_last = _now_mono
                now_mon = windowing_mod.current_monitor_name(self)
                last_mon = getattr(self, "_pacing_monitor", None)
                if last_mon is None:
                    self._pacing_monitor = now_mon   # first probe: record
                elif now_mon and now_mon != last_mon:
                    self._pacing_monitor = now_mon
                    self.apply_fps_limit()
        except Exception:
            pass
        # ---- verify the driver ACTUALLY took the vsync we asked for ----
        # set_swap_interval is called directly, but the context may not
        # have been current when apply_fps_limit ran (startup); read the
        # driver's real interval, retry once, then defer to the pacer.
        if getattr(self, "_vsync_pending_verify", False):
            self._vsync_pending_verify = False
            try:
                got = windowing_mod.get_swap_interval(self.win)
            except Exception:
                got = None
            want = getattr(self, "_vsync_want", False)
            msg = None
            if got is None:
                # can't read the driver state -> don't trust vsync at all
                self.vsync_effective = False
                msg = "[fps] driver swap interval unreadable -> pacer ACTIVE"
            elif (got >= 1) != want:
                # disagreement: retry the direct set from THIS context
                windowing_mod.set_swap_interval(1 if want else 0)
                got2 = None
                try:
                    got2 = windowing_mod.get_swap_interval(self.win)
                except Exception:
                    pass
                if got2 is not None and (got2 >= 1) == want:
                    self.vsync_effective = want
                    msg = ("[fps] swap interval corrected on retry "
                           "(was %s, now %s)" % (got, got2))
                else:
                    # driver refuses: the pacer owns pacing at the cap
                    self.vsync_effective = False
                    msg = ("[fps] driver swap interval readback=%s "
                           "(wanted %s) -> pacer ACTIVE" % (got, want))
            else:
                self.vsync_effective = want
                msg = ("[fps] driver swap interval readback=%s (wanted "
                       "%s) -> pacer STANDBY" % (got, want))
            if msg != getattr(self, "_last_verify_msg", None):
                self._last_verify_msg = msg
                print(msg, flush=True)

        # ---- mouse auto-hide ----
        if not self._mouse_hidden and \
                time.perf_counter() - self._mouse_last_active > self.MOUSE_IDLE_HIDE_S:
            self._mouse_hidden = True
            try:
                self.win.set_mouse_visible(False)
            except Exception:
                pass
        # window reconciliation + hot-reload polling are event-driven
        # concerns; running them at ~2 Hz instead of every frame keeps
        # the render loop lean without any behavioral difference
        now_mono = time.monotonic()
        if now_mono - getattr(self, "_poll_last", 0.0) > 0.5:
            self._poll_last = now_mono
            reconcile_window(self)
            self.poll_hot_reload()
            # ---- GL/resource soak monitoring (5-minute cadence) ----
            if now_mono - getattr(self, "_glmon_last", 0.0) > 300.0:
                self._glmon_last = now_mono
                try:
                    from .glmonitor import (sample as _glmon_sample,
                                            report_frame_times as _rft)
                    # frame times FIRST (covers the last ~10 s),
                    # then the (heavier) gc-walk sample
                    _rft("idx=%d %s" % (self.vis_index,
                                        getattr(self.vis, "get",
                                                lambda *_: "")("name", "?")))
                    self._glmon_prev = _glmon_sample(
                        "idx=%d %s" % (self.vis_index,
                                       getattr(self.vis, "get", lambda *_: "")
                                       ("name", "?")),
                        ctx=self.ctx)
                except Exception:
                    pass
        # self.update_lyrics()

        if self.confirm_quit and time.monotonic() - self.confirm_stamp > 5.0:
            self.confirm_quit = False

        w, h = self.win.get_framebuffer_size()
        # perf tier: internal render scale (feedback FBOs render smaller
        # on medium/low; the present blit upscales to the window).
        # PerfManager is created ONCE in __init__/run() — recreating it
        # per frame re-applied fps limits every frame.
        perf = getattr(self, "perf", None)
        if perf is None:
            perf = self.perf = PerfManager(self)
        rw, rh = perf.render_size(w, h)
        # FBO reallocation ONLY on a size change. Allocating two float
        # RGBA textures per frame leaked gigabytes per second on macOS
        # (deferred GL deletion) and churned the allocator everywhere.
        if (rw, rh) != getattr(self, "size", None) or \
                self.ping is None or self.pong is None:
            self.ping = make_fbo(self.ctx, rw, rh)
            self.pong = make_fbo(self.ctx, rw, rh)
            self.size = (rw, rh)
            print("[fbo] resized to %dx%d (perf=%s)"
                  % (rw, rh, perf.quality), flush=True)

        self.ctx.screen.viewport = (0, 0, w, h)

        # the tap ALWAYS returns usable data: real levels when the
        # capture worker delivers, flat zeros otherwise — no synthetic
        # idle signal exists anywhere in the pipeline anymore
        data, vals = self.tap_poll_throttled()

        # COORDINATION RULE (dan 2026-12-15): display children NEVER
        # run their own autorandom — the master owns the clock and
        # broadcasts scene changes; independent child clocks made every
        # window hop scenes on its own schedule.
        _is_child = getattr(self, "display_child", None) is not None
        # DATA NORMALIZER (dan 2026-12-15): any consumer below reads
        # meter keys with [] — a malformed/legacy cache shape crashed
        # the whole frame loop (observed: KeyError 'rms' kill-loop in
        # display children, black screens + respawn cycle). Fill any
        # missing key with silence; .get() everywhere else still works.
        for _k, _v in (("rms", 0.0), ("beat", 0.0), ("source", "output"),
                       ("l_rms", 0.0), ("r_rms", 0.0), ("balance", 0.0),
                       ("corr", 0.0), ("side", 0.0), ("centroid", 0.0),
                       ("flux", 0.0), ("bpm", 0.0), ("gate_rms", 0.0),
                       ("agc_gain", 0.0), ("floor_rms", 0.0)):
            if _k not in data:
                data[_k] = _v
        if not isinstance(data.get("groups"), (list, tuple)):
            data["groups"] = [0.0] * 5
        now = time.perf_counter() - self.t0
        # children never run their own autorandom — master owns the
        # clock and broadcasts scene changes (coordination, 2026-12-15)
        if not _is_child:
            self._auto_tick(data, now)
        # FS REPORT DRAIN (dan, 2026-12-16): fold child fullscreen
        # reports (ridden on heartbeats) into the per-monitor
        # grid_fullscreen map in settings.json — the same map the
        # ready-frame gate reads at next launch/rebuild.
        if not _is_child:
            sup = getattr(self, "supervisor", None)
            if sup is not None and getattr(sup, "_fs_updates", None):
                try:
                    m = dict(self.settings.get("grid_fullscreen")
                             or {})
                    for d, fs in list(sup._fs_updates):
                        m[str(d)] = bool(fs)
                    sup._fs_updates = []
                    self.settings["grid_fullscreen"] = m
                    self.persist_state()
                except Exception as e:
                    print("[grid] fs map update failed: %s" % e,
                          flush=True)
        # GRID STATE SYNC: when the master's current scene changes,
        # push it to every child so all screens flip together.
        if not _is_child:
            sup = getattr(self, "supervisor", None)
            if sup is not None and self.current_path:
                _p = os.path.basename(self.current_path)
                # config drift: push the snapshot whenever indices/
                # overrides/filter change too (not just on scene hops),
                # so variations-mode rerolls propagate identically
                try:
                    _snap = self._snapshot_config(with_scene=True)
                except Exception:
                    _snap = None
                if _snap != getattr(self, "_grid_last_cfg", None):
                    self._grid_last_cfg = _snap
                    sup.feed_config(_snap)
                    sup.broadcast_state(_p, None)
        detect_tick(self)
        if getattr(self, "display_child", None) is None:
            audio_source_tick(self)

        # ---- stale pinned audio_device watchdog ----
        # If the pinned capture device stays silent while the OS
        # confirms media is playing, clear the pin once and fall back
        # to the default output (auto-heal; persists immediately).
        # np_provider.playing() is a COM call — throttle to 1 Hz;
        # a per-frame COM round-trip stalls the render loop.
        # DISPLAY ROLE: no tap, no device watchdog, no audio-source
        # cycling — the supervisor owns all of it.
        if getattr(self, "display_child", None) is None:
            if not getattr(self, "_detect", None):
                _stale_now = time.monotonic()
                if _stale_now - getattr(self, "_stale_chk_last", 0.0) > 1.0:
                    self._stale_chk_last = _stale_now
                    try:
                        if self.tap.maybe_clear_stale_device(
                                np_provider.playing()):
                            self.persist_state()
                    except Exception:
                        pass

        # ---- visualization snapshot + scene id for the legacy path --
        # (`vis` had gone missing here: the legacy uniform block below
        # reads warp/params from the local `vis`, restoring the alias.)
        # Scene ids: the vis may store a string name (e.g. "starfield")
        # — map it through the SCENES table; unmapped names fall to 0.
        # (A previous repair used int-only mapping, which sent every
        # string-named scene to generic shader 0 — blank/legacy look,
        # doubled EQ.)
        vis = self.vis
        scene = vis.get("scene", 0)
        if isinstance(scene, str):
            scene = SCENES.get(scene, 0)
        elif not isinstance(scene, int):
            scene = 0

        # ---- channel levels: smoothed band signal x user amount ----
        for i in range(N_GROUPS):
            lvl = vals[i] * self.channel_amounts[i]
            self.channel_levels[i] += (lvl - self.channel_levels[i]) \
                                      * min(1.0, dt * 10.0)

        scene_obj = self.current_scene_obj()

        target_dim = 0.0
        self.dim_uniform += (target_dim - self.dim_uniform) * min(1.0, dt * 8)

        src, dst = self.ping, self.pong

        if scene_obj is not None:
            # ---- ported scene: own program, own uniforms ----
            # NOTE: no explicit program activation — moderngl's
            # VertexArray.render() binds the program the VAO was
            # created with, which sidesteps Program.use()/use_program
            # API differences between moderngl versions.
            self.last_beat = data["beat"]
            self.last_rms = data["rms"]
            # appended stereo/spectral signals (additive; only new
            # scenes read these — nothing existing references them)
            self.stereo_l = data.get("l_rms", 0.0)
            self.stereo_r = data.get("r_rms", 0.0)
            self.audio_balance = data.get("balance", 0.0)
            self.audio_corr = data.get("corr", 0.0)
            self.audio_side = data.get("side", 0.0)
            self.audio_centroid = data.get("centroid", 0.0)
            self.audio_flux = data.get("flux", 0.0)
            self.audio_bpm = data.get("bpm", 0.0)
            scene_obj.update_cpu(self, vals, dt, now)
            self._perf_ema("cpu_sim", _pf() - _t1); _t1 = _pf()
            prog = scene_obj.program(self.ctx)
            if self.vao is None or getattr(self, "_vao_prog", None) is not prog:
                self.vao = self.ctx.vertex_array(
                    prog, [(self.quad, "2f", "in_pos")])
                self._vao_prog = prog
            scene_obj.bind_uniforms(prog, self, vals, data, now)
            self._perf_ema("bind", _pf() - _t1); _t1 = _pf()
            dst.use()
            self.vao.render(moderngl.TRIANGLE_STRIP)
            self._perf_ema("draw", _pf() - _t1)
            self.ping, self.pong = dst, src
        else:
            # ---- legacy monolith path (numeric scene ids only) ----
            prog = self._legacy_program()
            src.color_attachments[0].use(0)
            u = prog
            u["u_prev"].value = 0
            u["u_res"].value = (float(w), float(h))
            u["u_time"].value = now
            u["u_dt"].value = dt
            u["u_beat"].value = data["beat"]
            u["u_rms"].value = data["rms"]
            u["u_decay"].value = self.decay
            u["u_beat_flash"].value = self.beat_flash
            u["u_dim"].value = self.dim_uniform
            u["u_zoom"].value = vis["warp"]["zoom"]
            u["u_spin"].value = vis["warp"]["spin"]
            u["u_pull"].value = vis["warp"]["pull"]
            u["u_hue_rot"].value = vis["warp"]["hue_rot"]
            u["u_kaleido"].value = float(vis["warp"].get("kaleido", 0.0))
            u["u_seed"].value = float(self.seed)
            u["u_bv"].value = tuple(float(v) for v in vals)
            u["u_bh"].value = tuple((self.band.hue_accum[i] + self.band.hue[i])
                                    % 1.0 for i in range(N_GROUPS))
            u["u_ba"].value = tuple(self.band.amount)
            u["u_scene"].value = scene
            u["u_s"].value = tuple(float(vis["params"][k]) for k in
                                   ("speed", "hue", "complexity", "glow"))
            parts = vis.get("parts", [])[:MAX_PARTS]
            n = len(parts)
            u["u_np"].value = n
            u["u_pt"].value = tuple(
                [TYPE_INDEX[p["type"]] for p in parts]
                + [0] * (MAX_PARTS - n))
            u["u_pb"].value = tuple(
                [p["band"] for p in parts] + [0] * (MAX_PARTS - n))
            u["u_ph"].value = tuple(
                [p["hue"] for p in parts] + [0.0] * (MAX_PARTS - n))
            pp = list(pack_parts_for_shader(parts, PARAM_SPEC, MAX_PARTS))
            while len(pp) < MAX_PARTS:
                pp.append((0.0, 0.0, 0.0, 0.0))
            u["u_pp"].value = tuple(pp)
            dst.use()
            self.vao.render(moderngl.TRIANGLE_STRIP)
            self.ping, self.pong = dst, src

        # ---- present to screen ----
        # Fresh frame is in self.ping (both branches swapped already).
        # The filter samples ping, writes the filtered copy to pong,
        # and we present pong; ping keeps the RAW scene frame so
        # feedback scenes never read filtered history.
        if self.filter_index != 0:
            self._render_filter(self.ping, self.pong, now)
            self._perf_ema("filter", _pf() - _t1); _t1 = _pf()
            present_fbo = self.pong
        else:
            present_fbo = self.ping

        self.ctx.screen.use()
        present_fbo.color_attachments[0].use(0)
        self.blit["u_tex"].value = 0
        self.blit_vao.render(moderngl.TRIANGLE_STRIP)
        self._perf_ema("blit", _pf() - _t1)

        # Drain any sticky GL error raised by the moderngl passes
        # before handing control back to pyglet's label pipeline:
        # GL errors are sticky (they surface at the NEXT checked call,
        # typically a pyglet text draw as GLException 0x1282), so
        # draining them here stops the fault from crashing the
        # toast/HUD draw after a screenshot.
        # BOUNDED: some drivers re-raise the same sticky error on
        # every fetch, which would spin an unbounded while-loop into
        # a render stall (observed on macOS). Cap the drain; whatever
        # survives it is left for the next checked call to report.
        for _ in range(8):
            if self.ctx.error is None:
                break

        # (pre-overlay capture retired; live capture runs after overlays)
        # Screenshot capture point: with show_hud ON, capture AFTER the
        # overlay pass below (shot matches what's presented, HUD in).
        # With show_hud OFF, capture NOW, before any overlay text
        # (clock/confirm/editor) draws — clean artwork only.
        if self._screenshot_requested and not self.show_hud:
            self._screenshot_requested = False
            self._screenshot_last = time.monotonic()
            try:
                screenshots_mod.take_screenshot(self)
            except Exception:
                traceback.print_exc()
                print("!! screenshot failed — continuing", flush=True)
            # The readback can leave a sticky GL error (0x1282 on some
            # drivers when reading the screen target); drain it here so
            # the fault doesn't surface at the first pyglet text draw
            # below (toast/HUD) as a misleading traceback.
            for _ in range(8):
                if self.ctx.error is None:
                    break
        if self.confirm_quit:
            self.overlays.draw_confirm(self)
        elif getattr(self, "eq_menu", None) is not None:
            # EQ TUNING modal (ctrl+;): top of the overlay ladder
            # alongside monitor menu. input.py routes all keys into it.
            if self.show_hud:
                self.overlays.draw_hud(self, vals, scene_obj)
            self.eq_menu.draw()
        elif getattr(self, "monitor_menu", None) is not None:
            # MULTI-MONITOR GRID modal: top of the overlay ladder
            # alongside welcome. input.py routes all keys into it.
            if self.show_hud:
                self.overlays.draw_hud(self, vals, scene_obj)
            self.monitor_menu.draw()
        elif getattr(self, "display_child", None) is not None \
                and self.display_child.is_main_window():
            # MAIN-MONITOR EDGE BORDER (dan, 2026-12-16): a display
            # child sitting on the designated main monitor draws a
            # bright frame around its screen edge — makes the main
            # display identifiable at a glance on a multi-monitor rig.
            # The border itself is drawn AFTER the screenshot capture
            # below (decor must never bake into a shot); this branch
            # only ensures the HUD draws like the normal branch.
            if self.show_hud:
                self.overlays.draw_hud(self, vals, scene_obj)
        elif self.welcome_modal is not None:
            # WELCOME first-launch modal: full-window overlay. Sits at
            # the TOP of the overlay ladder (drawn last), above HUD/
            # clock; input.py routes all keys into it while active.
            if self.show_hud:
                self.overlays.draw_hud(self, vals, scene_obj)
            self.welcome_modal.draw()
        elif self.editor_open:
            self.editor.draw()
            # Publish the menu panel's screen rect so the clock can
            # avoid drawing underneath it (issue: clock overlapped the
            # open menu). Rect is (left, bottom, pw, ph) in GL px.
            try:
                self._menu_rect = self.editor._geom()
            except Exception:
                self._menu_rect = None
            self.overlays.draw_clock(self)   # clock live under the menu
        elif self.list_open:
            self.overlays.draw_list(self)
            self._menu_rect = None
            # toasts ARE drawn while the list popup is open: toggle
            # confirmations and last-item rejections are popup feedback
            # (spec: flash + toast)
            self.overlays.draw_toast(self)
        else:
            if self.show_hud:
                self.overlays.draw_hud(self, vals, scene_obj)
            self.overlays.draw_clock(self)
            self._menu_rect = None
        if not self.list_open:
            # SCREENSHOT CAPTURE (unified, dan 2026-12-16): runs for
            # EVERY overlay-ladder branch above. The old HUD-on capture
            # lived inside this same block, but nested under
            # `if self.show_hud:` — fine — while the LADDER grew new
            # branches (monitor menu, main-window border) that silently
            # bypassed capture (regression after the multi-monitor
            # grid: toast showed, no PNG). Capture now keys on the
            # request flag alone; the HUD-off case is still served by
            # the earlier clean-art site (flag already cleared there,
            # so this block is a no-op for it). Capture BEFORE the
            # toast pass so "SCREENSHOT SAVED"/cooldown toasts never
            # bake into the image.
            if self._screenshot_requested:
                self._screenshot_requested = False
                self._screenshot_last = time.monotonic()
                try:
                    screenshots_mod.take_screenshot(self)
                except Exception:
                    traceback.print_exc()
                    print("!! screenshot failed — continuing", flush=True)
                # Same drain rationale as the HUD-off branch above:
                # clear any sticky error the readback raised before
                # draw_toast makes the next checked GL call.
                for _ in range(8):
                    if self.ctx.error is None:
                        break
            # toast only when the HUD is visible: stray text on clean
            # artwork is worse than no confirmation.
            if self.show_hud:
                self.overlays.draw_toast(self)
        # ---- screenshot capture is complete (HUD on: before the toast
        # pass above; HUD off: before overlays drew at all). Toasts and
        # overlay text are never baked into shots. ----
        # ---- MAIN-MONITOR EDGE BORDER (drawn AFTER capture) ----
        # The border is decor identifying the main display; it must
        # never appear in a screenshot of this window, so it draws
        # only after the capture above has consumed the flag.
        _dc = getattr(self, "display_child", None)
        if _dc is not None and _dc.is_main_window():
            w, h = self.win.get_framebuffer_size()
            et = 6
            for bx, by, bw, bh in (
                    (0, 0, w, et), (0, h - et, w, et),
                    (0, 0, et, h), (w - et, 0, et, h)):
                pyglet.shapes.Rectangle(
                    bx, by, bw, bh, (255, 255, 255, 230)).draw()
        # ---- mirror windows: expose the presented frame ----
        self.last_present_tex = present_fbo.color_attachments[0]
        # READY-FRAME FULLSCREEN GATE (dan, 2026-12-16): grid windows
        # are born WINDOWED on their assigned monitor and only enter
        # fullscreen after this window has PRESENTED several successful
        # frames — proving it renders dazzle properly in place. The
        # fullscreen itself goes through the ONE canonical path
        # (fullscreen_on_current, same as F11), only when that monitor
        # was fullscreen at last close. No window is ever born into
        # fullscreen; the launch-into-fullscreen bug class (stale GL
        # view sizes, wrong-monitor fullscreen) is structurally gone.
        if not getattr(self, "_grid_fs_gate_done", False):
            n = getattr(self, "_grid_fs_frames", 0) + 1
            self._grid_fs_frames = n
            if n >= 5:
                self._grid_fs_gate_done = True
                try:
                    from .windowing import grid_ready_fullscreen
                    grid_ready_fullscreen(self)
                except Exception as e:
                    print("[grid] ready-fullscreen failed: %s"
                          % e, flush=True)
        # first frame drawn: schedule the splash dismissal — the logo
        # stays up for 3 seconds AFTER launch, then goes away.
        if not getattr(self, "_splash_done", False):
            self._splash_done = True
            # record launch time on the very first presented frame
            if not hasattr(self, "_launch_t"):
                self._launch_t = time.monotonic()
            # dismiss only once 3 s have elapsed since launch
            if time.monotonic() - getattr(self, "_launch_t", 0.0) >= 3.0:
                try:
                    from .windowing import splash_dismiss
                    splash_dismiss()
                except Exception:
                    pass
                self._splash_dismissed = True
            # guard: never leave the splash up longer than 3 s even if
            # frames stall (single-shot fallback)
            elif not getattr(self, "_splash_dismissed", False):
                self._splash_done = False   # keep checking next frame
        # self.ping.clear(0.0, 0.0, 0.0, 0.0)

    def clear_canvas(self):
        # alpha = 0 means "never born", so all stored ink vanishes
        self.ping.clear(0.0, 0.0, 0.0, 0.0)
        self.pong.clear(0.0, 0.0, 0.0, 0.0)

    # # ------------- lyrics / now playing -------------
    # def update_lyrics(self):
    #     track = np_provider.current_track()
    #     if not track:
    #         return
    #     key = (track["artist"], track["title"])
    #     if key != self.last_track_key:
    #         self.last_track_key = key
    #         resolver.request(track["artist"], track["title"],
    #                          track.get("duration"))
    #         print("Now playing: %s — %s" % (track["artist"], track["title"]))


def run():
    global _shutdown_requested
    # SPLASH FIRST (dan, 2026-12-16): show the dazzle logo before ANY
    # heavy startup work. Previously splash_show() ran after the App
    # constructor (settings load + VisLibrary scan + GL context +
    # window creation), which delayed the logo by seconds — the splash
    # existed to cover exactly that work, so it must precede it.
    try:
        from .windowing import splash_show
        splash_show()
    except Exception as e:
        print("[diag] splash unavailable: %s" % e)

    removed = ensure_builtin_files(write_json)
    if removed:
        print("Removed %d stale builtin visualization file(s)." % removed)

    app = App()

    # The window itself stays HIDDEN (see note below)
    # until reconcile_window reveals it after the deferred monitor
    # move + first real render — the splash is what the user sees in
    # that window instead of a white rectangle. splash_show() is
    # Windows-only (win32/GDI layered window) and self-guards on
    # other platforms. Dismissal happens on the first drawn frame
    # (render() -> splash_dismiss()).

    # NOTE: run() must NOT call app.win.set_visible(True) here. The
    # window is created hidden by create_window(); reconcile_window
    # performs the deferred monitor move and reveals it afterwards.
    # Revealing earlier shows an unpositioned, unrendered white
    # window during warm-up (regression observed 2026-12-11).

    # warm-up: compile every scene program up front, one at a time,
    # with markers — a driver stall points at a named scene instead
    # of freezing the first frame silently.
    from .scenes import SCENE_REGISTRY
    verbose = os.environ.get("DAZZLE_VERBOSE")
    for sid, obj in SCENE_REGISTRY.items():
        try:
            t0 = time.perf_counter()
            obj.program(app.ctx)
            if verbose:
                print("warmed %-12s %.3fs" % (sid, time.perf_counter() - t0),
                      flush=True)
        except Exception as e:
            print("warmup FAILED for %s: %s" % (sid, e), flush=True)

    # warm-up the non-passthrough filters too (skips first-press hiccups)
    for idx, (fname, ffrag) in enumerate(app.filters.FILTERS):
        if ffrag is None or app.filter_progs[idx] is not None:
            continue
        try:
            t0 = time.perf_counter()
            app.filter_progs[idx] = app.ctx.program(
                vertex_shader=app.filters.VERT_SRC, fragment_shader=ffrag)
            if verbose:
                print("warmed filter %-10s %.3fs"
                      % (fname, time.perf_counter() - t0), flush=True)
        except Exception as e:
            print("filter warmup FAILED for %s: %s" % (fname, e), flush=True)

    app.load_index(app.vis_index, reseed=True)
    # (reveal stays in reconcile_window — see note above)

    # ---- MULTI-MONITOR MASTER BOOTSTRAP (--display-grid, dan
    # 2026-12-15): in grid mode THE INTERACTIVE MASTER IS THE
    # SUPERVISOR. One process owns the window, audio, settings and
    # display children — Supervisor runs as an in-process broker
    # (serve/band threads are daemons). apply_confirmed() reaches it
    # through app.supervisor; its own AudioTap-driven band feed (below)
    # replaces the old headless-broker smoke harness diverted in
    # main.py. Children spawn per settings['monitors'] at start().
    if os.environ.get("DAZZLE_GRID_MASTER") == "1":
        promote_grid_master(app)



    # ---- benchmark sweep (--bench / DAZZLE_BENCH env): after the
    # initial load so the runner starts from a clean known state.
    from . import bench as bench_mod
    if bench_mod.active():
        app.bench = bench_mod.BenchRunner(
            app, per_scene=bench_mod.per_scene_seconds())
        print("[bench] active — will sweep %d scene(s) then exit."
              % len(app.bench.entries), flush=True)
    else:
        app.bench = None

    def frame(dt):
        try:
            # QUIT BRIDGE: under NSApp.run() nothing else watches
            # _quit_requested (the manual pump that used to poll it is
            # not running). Any quit path — X button, menu quit,
            # double-ESC confirm — sets the flag and also called
            # pyglet.app.exit(), which cannot stop THIS loop (the alt
            # loop instance was never registered with pyglet's global
            # app state). Break it here; the shared finally below then
            # performs the full shutdown.
            if getattr(app, "_quit_requested", False):
                _break_alt_loop(app)
                return
            if _shutdown_requested:
                pyglet.app.exit()
                return
            app.render(dt)
        except Exception:
            traceback.print_exc()
            print("!! render raised — clock KEPT alive for debugging",
                  flush=True)
            # pyglet.clock.unschedule(frame)   # disabled while debugging

    # Ctrl+C: graceful shutdown instead of an asynchronous exception.
    # The fd-based watchdog is the primary path (works even when the
    # main thread is blocked inside win.flip()'s native swap); the
    # SIGINT handler remains as the fallback for handler-mode.
    import signal
    _watchdog_armed = False
    try:
        _watchdog_armed = _install_interrupt_watchdog()
    except Exception as e:
        print("[exit] watchdog install failed: %r" % (e,), flush=True)
    # Always install the handler too: when the main thread is live it
    # converts SIGINT into the graceful flag WITHOUT raising
    # KeyboardInterrupt mid-render; when the main thread is blocked in
    # native code the handler never runs and the watchdog is the only
    # responder (by design).
    try:
        signal.signal(signal.SIGINT, _on_sigint)
    except (ValueError, OSError) as e:
        if not _watchdog_armed:
            print("SIGINT handler not installed (%s); Ctrl+C raises." % e)

    # SIGTERM: graceful shutdown. Delivers when launchd/the system asks
    # the app to quit (logout, `kill`, some Dock-quit flows) — without
    # a handler the process dies instantly and SKIPS the settings
    # flush + audio teardown. Signal handlers run on the main thread
    # between bytecodes; setting the quit flag here integrates with
    # the pump loop's normal shutdown path (no deadlock risk).
    import signal as _sig
    def _on_sigterm(signum, frame):
        try:
            open("/tmp/sigterm_seen", "w").write("fired\n")
        except Exception:
            pass
        print("SIGTERM received — requesting clean shutdown.",
              flush=True)
        app._quit_requested = True
    try:
        _sig.signal(_sig.SIGTERM, _on_sigterm)
        print("[sig] SIGTERM handler installed.", flush=True)
    except (ValueError, OSError) as e:
        print("SIGTERM handler not installed (%s)." % e)

    if os.environ.get("DAZZLE_DIAG_SIG"):
        # Diagnostic sampler: report WHO owns SIGTERM at t=+2,4,6,8 s.
        # Runs in a daemon thread; purely observational.
        import threading as _thr
        def _sig_sampler():
            import time as _t
            for delay in (2, 4, 6, 8):
                _t.sleep(2)
                h = _sig.getsignal(_sig.SIGTERM)
                print("[sigdiag] t+%ds handler=%r" % (delay, h),
                      flush=True)
        _thr.Thread(target=_sig_sampler, daemon=True).start()

    np_provider.start()
    print("Now-playing backend: started (GSMTC)")
    # Focus: activation must happen INSIDE the running event loop.
    pyglet.clock.schedule_once(lambda dt: app.win.activate(), 0.0)

    # High timer resolution so the fps-cap sleeps don't overshoot
    # by the default ~15.6ms Windows granularity (costs ~10% at low caps).
    try:
        ctypes.windll.winmm.timeBeginPeriod(1)
    except Exception:
        pass

    app.win.switch_to()

    try:
        # ---- manual pump loop ----
        # No pyglet.app.run(): the app dispatches events and
        # manually renders as fast as the GPU allows. dispatch_events()
        # keeps input and window events alive, clock.tick() runs the
        # pyglet timers (mirrors, toasts, diagnostics).
        win = app.win
        prev = time.perf_counter()

        # ---- freeze watchdog ----
        import threading as _threading
        _hb_lock = _threading.Lock()
        _hb = {"t": time.monotonic()}

        def _heartbeat():
            with _hb_lock:
                _hb["t"] = time.monotonic()

        def _watchdog():
            import faulthandler
            last_dump = 0.0
            while True:
                time.sleep(1.0)
                with _hb_lock:
                    stale = time.monotonic() - _hb["t"]
                # Grace period: stalls RIGHT AFTER a window/display
                # geometry change are usually the driver settling a
                # fullscreen/mode transition (observed: 5s stall
                # blocked in wglSwapBuffers on a manual-fullscreen
                # entry to a second monitor). The app marks every
                # move/resize via note_window_changed; dump no stacks
                # within 8s of one, and only force-exit after double
                # the usual threshold. A genuinely wedged loop that
                # never issued a geometry change is unaffected.
                geom_age = time.monotonic() - \
                    app.win_geom.get("last_change", 0.0)
                grace = geom_age < 8.0
                # APP-NAP GRACE (dan, 2026-12-22): while the window is
                # occluded, macOS App-Naps the process — the NSTimer
                # that pumps the pyglet clock (AND our heartbeat,
                # scheduled on that clock) stops firing. A starving
                # heartbeat is NOT a wedged loop; suspend dumping and
                # force-exit while occluded.
                if getattr(app, "_occluded", False):
                    continue
                if stale > 5.0 and not grace \
                        and time.monotonic() - last_dump > 30.0:
                    last_dump = time.monotonic()
                    print("[watchdog] render loop stalled %.0fs — "
                          "dumping all thread stacks:" % stale,
                          flush=True)
                    faulthandler.dump_traceback(file=sys.stderr)
                # sustained stall: wedged in a native swap with no
                # recovery in sight. Bail out hard (and clean up the
                # audio worker) instead of hanging until a manual
                # Ctrl+C — critical for unattended --bench runs.
                if stale > (30.0 if grace else 15.0):
                    print("[watchdog] stall exceeded 15s — forcing "
                          "exit (audio worker cleanup).", flush=True)
                    try:
                        app.tap.shutdown()
                    except Exception:
                        pass
                    # ORPHAN-PREVENTION (dan, 2026-12-16): the previous
                    # force-exit jumped straight to os._exit and left
                    # every display child running forever (children
                    # deliberately outlive channel death, so they never
                    # self-quit). Stop the supervisor/children BEFORE
                    # the hard exit on ANY exit path.
                    try:
                        app.grid_shutdown_children()
                    except Exception:
                        pass
                    try:
                        from .audio import reap_orphan_workers
                        reap_orphan_workers(timeout=3.0)
                    except Exception:
                        pass
                    try:
                        persist_state(app, final=True)
                    except Exception:
                        pass
                    try:
                        sys.stdout.flush()
                        sys.stderr.flush()
                    except Exception:
                        pass
                    os._exit(1)

        _threading.Thread(target=_watchdog, daemon=True).start()
        print("[fps] pump loop alive: cap=%s unlocked=%s" % (
            app.settings.get("fps_cap"),
            app.settings.get("fps_unlocked")), flush=True)

        # ---- fps + render-time metering (toggle + interval are
        # module-level: FPS_COUNTER_ENABLED / FPS_LOG_INTERVAL_S) ----
        _metering = FPS_COUNTER_ENABLED
        _fps_frames = 0
        _fps_t0 = prev
        _render_ms_acc = 0.0
        _flip_ms_acc = 0.0
        _next_deadline = None


        # ---- mac: service NSApplication's event queue ----
        # Menu clicks and delegate callbacks (Dock quit, Cmd+Q) are
        # dispatched by NSApplication's own event machinery, NOT by
        # win.dispatch_events() (window-level only). Without stepping
        # the Cocoa event loop, the actions are wired correctly but
        # never run — verified empirically (click reached the menu,
        # nothing fired, process survived). step(0.0) drains pending
        # events without blocking. Instantiated once, outside the loop.
        _cocoa_loop = None
        _RL_DIAG = {}   # first-run diagnostic for the NSRunLoop poll
        _sigterm_fired = False
        # ALT EVENT LOOP (2026-12-13, now the DEFAULT): macOS runs a
        # REAL NSApplication event loop (pyglet's
        # CocoaAlternateEventLoop -> NSApp.run(), AppKit owns the loop,
        # render fires from a clock timer inside it).
        #
        # WHY: the old manual pump could never drain the Apple Events
        # queue — its reader (AEProcessAppleEvents) was removed from
        # the OS symbol table, and pumping run-loop modes via
        # CFRunLoopRunInMode/NSRunLoop never dispatched the queued
        # events (registered aevt/quit listeners never fire, senders
        # time out -1712). Symptoms: Dock right-click Quit dead,
        # osascript quit -1712, reopen dead. Under the real loop
        # AppKit services quit/reopen/hide natively — verified working
        # 2026-12-13 (Dock right-click Quit clean exit).
        #
        # ESCAPE HATCH: DAZZLE_MAC_EVENTLOOP=0 restores the legacy
        # manual pump. Documented as broken for graceful quit; kept
        # for one release cycle as a boot-failure fallback only.
        _alt_eventloop = (sys.platform == "darwin"
                          and os.environ.get("DAZZLE_MAC_EVENTLOOP")
                          != "0")   # DEFAULT ON; =0 = legacy fallback
        if sys.platform == "darwin":
            if not _alt_eventloop:
                try:
                    from pyglet.app.cocoa import CocoaPlatformEventLoop
                    _cocoa_loop = CocoaPlatformEventLoop()
                except Exception as e:
                    print("[menu] Cocoa loop create failed (%s)." % e,
                          flush=True)
            # Menu bar: built BEFORE the loop starts in EITHER mode
            # (start()/nsapp_start() only fill an empty mainMenu with
            # the stock placeholders — ours must exist first).
            try:
                from . import macos_menu
                macos_menu.install(app)
            except Exception as e:
                print("[menu] menubar build failed (%s)." % e,
                      flush=True)
            if _alt_eventloop:
                # nsapp_start() performs finishLaunching + activation
                # and enters NSApp.run(); our clock-driven frames run
                # from its NSTimer. Dock/menu/AppleScript quit, reopen
                # and hide/show are serviced by AppKit itself.
                try:
                    from pyglet.app.cocoa import CocoaAlternateEventLoop
                    _alt = CocoaAlternateEventLoop()
                    app._alt_loop = _alt      # QUIT BRIDGE target (see
                                              # _break_alt_loop above)
                    _cap = app._effective_fps_cap() or 60.0
                    pyglet.clock.schedule_interval(frame, 1.0 / _cap)
                    pyglet.clock.schedule_once(
                        lambda dt: app.win.activate(), 0.0)
                    # Freeze watchdog heartbeat: the watchdog thread is
                    # already running and was only fed by the manual
                    # while-loop. Under NSApp.run() that loop is dead,
                    # so feed the heartbeat from the clock instead
                    # (missed it once: [watchdog] dumped stacks at 9s
                    # and force-exited at 15s in testing 2026-12-13).
                    pyglet.clock.schedule_interval(
                        lambda dt: _heartbeat(), 0.5)
                    print("[eventloop] NSApp.run() alternate loop "
                          "starting (cap=%.0f). Dock/menu quit now "
                          "natively supported." % _cap, flush=True)
                    try:
                        _alt.run(interval=1.0 / _cap)
                    except Exception as e:
                        print("[eventloop] loop raised: %r" % (e,),
                              flush=True)
                    finally:
                        pyglet.clock.unschedule(frame)
                    print("[eventloop] loop finished.", flush=True)
                    # Shared finally-block below does the full shutdown
                    # (audio teardown, settings flush, os._exit).
                    return
                except Exception as e:
                    print("[eventloop] alt loop failed (%s) — falling "
                          "back to manual pump." % e, flush=True)
            try:
                _cocoa_loop.start()   # finishLaunching + activate —
                                      # without this NSApplication is
                                      # not "running": menu clicks and
                                      # Dock terminate are queued but
                                      # never dispatched.
                # AFTER start(): swap in our delegate (subclasses
                # pyglet's, so activation/termination behavior is
                # preserved) so Dock-quit/SIGTERM run dazzle's own
                # shutdown instead of a bare process exit.
                try:
                    from . import macos_menu
                    def _sync_shutdown():
                        # Runs synchronously from
                        # applicationShouldTerminate_ (Dock quit /
                        # SIGTERM): tear down audio + flush settings
                        # NOW, because NSTerminateNow exits the
                        # process immediately after.
                        try:
                            app.tap.shutdown()
                        except Exception:
                            pass
                        try:
                            persist_state(app, final=True)
                        except Exception:
                            pass
                        print("Settings saved (dock quit).", flush=True)
                    macos_menu.activate(_cocoa_loop, _sync_shutdown)
                except Exception as e:
                    print("[menu] delegate swap failed (%s)." % e,
                          flush=True)
                print("[menu] Cocoa event loop attached to pump.",
                      flush=True)
            except Exception as e:
                print("[menu] Cocoa loop attach failed (%s)." % e,
                      flush=True)

        while not _shutdown_requested and not getattr(app, "_quit_requested", False):
            win.dispatch_events()
            pyglet.clock.tick()
            if _cocoa_loop is not None:
                try:
                    _cocoa_loop.step(0.0)
                    # NSRunLoop service: Apple Events (Dock quit,
                    # osascript) are delivered through NSRunLoop
                    # sources which pyglet's step() never runs (it
                    # only polls nextEventMatchingMask). Bisect-proven
                    # 2026-12-05: pumping DEFAULT mode does NOT service
                    # quit Apple Events (-1712 timeouts); pumping
                    # COMMON MODES does. CFRunLoopRunInMode with
                    # kCFRunLoopCommonModes, non-blocking-ish 5 ms
                    # poll, returnAfterSourceHandled=False.
                    import ctypes as _ct
                    _cf = getattr(app, "_cf_lib", None)
                    if _cf is None:
                        _cf = _ct.cdll.LoadLibrary(
                            "/System/Library/Frameworks/"
                            "CoreFoundation.framework/CoreFoundation")
                        app._cf_lib = _cf
                        _cf.CFRunLoopGetMain.restype = _ct.c_void_p
                        _cf.CFRunLoopRunInMode.restype = _ct.c_int
                        _cf.CFRunLoopRunInMode.argtypes = [
                            _ct.c_void_p, _ct.c_double, _ct.c_bool]
                        _cf.CFStringCreateWithCString.restype = (
                            _ct.c_void_p)
                        _cf.CFStringCreateWithCString.argtypes = [
                            _ct.c_void_p, _ct.c_char_p, _ct.c_uint]
                        app._cf_common_modes = (
                            _cf.CFStringCreateWithCString(
                                None, b"kCFRunLoopCommonModes",
                                0x08000100))   # kCFStringEncodingUTF8
                    _rc = _cf.CFRunLoopRunInMode(
                        app._cf_common_modes, 0.005, True)
                    if not getattr(app, "_cf_diag_done", False):
                        app._cf_diag_done = True
                        print("[pump] CFRunLoop common-modes poll active "
                              "(first rc=%r)" % (_rc,), flush=True)
                except Exception as e:
                    if not getattr(app, "_cf_diag_done", False):
                        app._cf_diag_done = True
                        print("[pump] CFRunLoop poll FAILED: %r"
                              % (e,), flush=True)
            now = time.perf_counter()
            dt = now - prev
            prev = now

            # ---- pacer cap: bench target wins, else user settings ----
            cap = app._effective_fps_cap()
            # ---- fixed-cadence pacer ----
            # Frames are scheduled on an absolute grid: each deadline
            # is the previous deadline + interval, so per-frame
            # overhead (dispatch/tick/render) is corrected by the next
            # sleep instead of accumulating as steady undershoot.
            if cap is None:
                _next_deadline = None
            else:
                interval = 1.0 / cap
                # Pacing mode flipped (monitor move / menu change re-ran
                # apply_fps_limit): the old deadline grid belongs to the
                # previous mode. Rebuild from now so the wait below can't
                # chase a stale target and spin.
                _eff = getattr(app, "vsync_effective", False)
                if _eff is not getattr(app, "_last_pace_mode", None):
                    app._last_pace_mode = _eff
                    _next_deadline = None
                    prev = time.perf_counter()   # keep dt sane across flip
                now_pc = time.perf_counter()
                if _next_deadline is None or now_pc - _next_deadline > interval:
                    # first frame, or we fell far behind: resync
                    _next_deadline = now_pc + interval
                if not getattr(app, "vsync_effective", False) \
                        and _next_deadline > now_pc:
                    remaining = _next_deadline - time.perf_counter()
                    if remaining > 0.001:
                        time.sleep(remaining - 0.001)
                    _spin_until = time.perf_counter() + 0.002
                    while time.perf_counter() < _next_deadline:
                        # bounded busy-wait: spin at most 2ms, then sleep
                        # 0.5ms and re-arm. Prevents the watchdog-stall
                        # wedge when a deadline sits far from the clock
                        # after a pacing-mode flip.
                        if time.perf_counter() > _spin_until:
                            time.sleep(0.0005)
                            _spin_until = time.perf_counter() + 0.002
                    now = time.perf_counter()
                    dt = now - prev
                    prev = now
                _next_deadline += interval
                
            if _metering:
                _r0 = time.perf_counter()
            _hw0 = time.perf_counter()
            try:
                app.render(min(dt, 0.25) if dt > 0.0 else 1.0 / 60.0)
            except Exception:
                traceback.print_exc()
                print("!! render raised — pump loop continues", flush=True)
            _hw_render = time.perf_counter() - _hw0
            if _hw_render > 0.05 and getattr(
                    app, "settings", {}).get("hitch_log", True):
                print("[HITCH] render=%.0fms" % (_hw_render * 1000.0),
                      flush=True)
            _render_ms = 0.0
            _flip_ms = 0.0
            if _metering:
                _render_ms = (time.perf_counter() - _r0) * 1000.0
                if getattr(app, "perf_hud", False):
                    app._perf_ema("frame_total", _render_ms / 1000.0)
                    app._perf_frame(_render_ms / 1000.0)
                _f0 = time.perf_counter()
            _hw1 = time.perf_counter()
            win.flip()
            _hw_flip = time.perf_counter() - _hw1
            if _hw_flip > 0.05 and getattr(
                    app, "settings", {}).get("hitch_log", True):
                print("[HITCH] flip=%.0fms (vsync/gpu/driver block)"
                      % (_hw_flip * 1000.0), flush=True)
            if _metering:
                _flip_ms = (time.perf_counter() - _f0) * 1000.0
                _render_ms_acc += _render_ms
                _flip_ms_acc += _flip_ms
                _fps_frames += 1
                # ---- fps report: one window per print ----
                _now = time.perf_counter()
                if _now - _fps_t0 >= FPS_LOG_INTERVAL_S:
                    _elapsed = _now - _fps_t0
                    _fps = _fps_frames / _elapsed if _elapsed > 0 else 0.0
                    _avg_ms = _render_ms_acc / _fps_frames \
                        if _fps_frames else 0.0
                    _avg_fl = _flip_ms_acc / _fps_frames \
                        if _fps_frames else 0.0
                    _scr = None
                    try:
                        _scr = win.screen.get_rate()
                    except Exception:
                        pass
                    # print("[fps] %.1f fps | render %.2fms | "
                    #       "flip %.2fms | screen=%s vsync=%s"
                    #       % (_fps, _avg_ms, _avg_fl, _scr,
                    #          getattr(app, "vsync_effective", "?")), flush=True)
                    _fps_frames = 0
                    _render_ms_acc = 0.0
                    _flip_ms_acc = 0.0
                    _fps_t0 = _now
                    
            _heartbeat()

        if getattr(app, "_quit_requested", False) or _shutdown_requested:
            try:
                app.win.set_visible(False)
            except Exception:
                pass
            # bench sweep finished its tour: the report was already
            # written by BenchRunner._finish().
            if getattr(app, "bench", None) is not None \
                    and app.bench.phase == app.bench.P_DONE:
                print("[bench] clean exit confirmed.", flush=True)
    except KeyboardInterrupt:
        print("Interrupted — shutting down.", flush=True)
    finally:
        _shutdown_requested = False
        try:
            ctypes.windll.winmm.timeEndPeriod(1)
        except Exception:
            pass
        try:
            app.tap.shutdown()
        except Exception:
            pass
        for name in list(getattr(app, "mirrors", {}).keys()):
            windowing_mod.mirror_close(app, name)
        # GRID MASTER teardown: stop the in-process supervisor AFTER
        # taps/mirrors but BEFORE the settings flush — sup.stop() quits
        # every display child (terminate + 'quit' msgs) so no orphan
        # windows survive the master exiting.
        # CLOSE ORDER (dan, 2026-12-15): funnel through the same
        # idempotent closer the X-button path uses — children stop
        # first on EVERY exit path (double-ESC, SIGTERM, bench end).
        if getattr(app, "grid_shutdown_children", None) is not None:
            try:
                app.grid_shutdown_children()
            except Exception:
                pass
        if getattr(app, "supervisor", None) is not None:
            try:
                app.supervisor.stop()
                print("[grid] supervisor stopped; display children "
                      "terminated.", flush=True)
            except Exception as e:
                print("[grid] supervisor stop failed: %s" % e, flush=True)
        persist_state(app, final=True)
        print("Settings saved.")
        # ---- HARD EXIT (macOS) ----
        # The macOS audio capture thread lives inside CoreAudio's
        # realtime HAL. soundcard's recorder disposal races the HAL
        # thread: after AudioUnit stop/dispose the converter callback
        # can still fire against a torn-down _Resampler ("'_Resampler'
        # object has no attribute 'todo'" spam) and a daemon thread
        # parked in the HAL can wedge interpreter shutdown. Everything
        # the process owes the outside world (settings, mirrors,
        # audio state) is flushed ABOVE, so terminate without
        # unwinding. Windows/Linux use the worker-process model and
        # shut down cleanly; this guard is darwin-only.
        if sys.platform.startswith("darwin"):
            try:
                sys.stdout.flush()
                sys.stderr.flush()
            except Exception:
                pass
            os._exit(0)
        # graceful path completed; cancel the force-exit watchdog
        global _interrupt_deadline
        _interrupt_deadline = None
        if _interrupt_fd is not None:
            try:
                signal.set_wakeup_fd(-1)
                os.close(_interrupt_fd)
            except Exception:
                pass

def _safe_stop(sup):
    """Best-effort supervisor stop for the atexit reaper (dan,
    2026-12-16): must never raise during interpreter shutdown."""
    try:
        sup.stop()
    except Exception:
        pass


def promote_grid_master(app):
    """Attach an in-process Supervisor to a running master (dan
    2026-12-15). Called (a) at run() startup when launched with
    --display-grid, and (b) LIVE from monapply.apply_confirmed when a
    normal-launch user confirms a multi-monitor layout in the M menu —
    the menu becomes the front door to multi-monitor, no flag needed.
    Idempotent; failure leaves the app single-window, never fatal."""
    if getattr(app, "supervisor", None) is not None:
        return app.supervisor
    try:
        from .supervisor import Supervisor
        sup = Supervisor()
        sup.start()
        app.supervisor = sup
        # LAST-RESORT REAPER (dan, 2026-12-16): interpreter shutdown
        # hooks run even after an unhandled exception escapes run();
        # without this, any crash path that skips the ordered teardown
        # left every display child alive (they outlive channel death
        # by design) — observed as a screen-full of zombie pythons.
        # atexit does NOT run on os._exit (the watchdog path now does
        # its own grid_shutdown_children before os._exit) nor on
        # SIGKILL, but it covers the common unhandled-crash cases.
        import atexit
        atexit.register(lambda: _safe_stop(sup))
        os.environ["DAZZLE_GRID_MASTER"] = "1"   # tap feed + teardown arms
        print("[grid] master-supervisor active on port %d, "
              "monitors=%s" % (sup._port,
                               [(m.index, m.name) for m in sup.monitors]),
              flush=True)
        return sup
    except Exception as e:
        print("[grid] supervisor bootstrap failed (running "
              "single-window): %s" % e, flush=True)
        app.supervisor = None
        return None
