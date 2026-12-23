# dazzle/input.py
# Keyboard and mouse routing: the play-mode key map, the ESC ladder
# (quit-confirm > save-as > list > editor > fullscreen > quit), and
# double-click fullscreen. Functions receive the App instance; this
# module never imports app.py.
#
# PRESET SYSTEM:
#   * SHIFT/CTRL + digit -> save current QWERTY config + filter to that
#     slot (instant save). Holding a digit >= 1.5s also saves.
#   * CTRL+SHIFT + digit -> unsave (delete) that slot's saved preset.
#   * plain digit        -> load that slot instantly; empty slot loads
#     scene defaults.
#   * - / + (EQUAL)      -> previous / next SAVED config for this
#     scene (ring; toast when none exist).
#   * `                  -> random saved config (full random roll if
#     none saved).
#   * SHIFT+`            -> random NEW scene + random config + random
#     filter.
#   * CTRL+`             -> random NEW scene + random config, filter
#     forced to NONE.
#   * SHIFT+\            -> cycle audio source (auto/output/input),
#     Connecting/Connected toasts; does NOT break auto-random.
#   * A / SHIFT+A        -> auto-randomizer: A = variation cycling
#     (re-roll configs in the current scene), Shift+A = new-scene
#     cycling. Either key turns it OFF when already on.
#   * S                  -> clear the global filter (back to NONE).
#   * N / B switch visualizations. Ctrl/Cmd+B opens the scene list,
#     Ctrl/Cmd+D the filter list, Ctrl/Cmd+C the font list. Inside a
#     popup: bare L/G/V switch lists, UP/DOWN move (live preview when
#     ON, RIGHT toggles), SPACE toggles enable, ENTER commits,
#     ESC/TAB revert to the popup-open state and close.
#
# SCREENSHOTS: Ctrl+S (Windows — Alt combos are mangled by the
# WM_SYSKEYDOWN path in some pyglet builds), Alt+S (Linux), or
# Cmd+S (macOS ONLY — no Ctrl/Alt fallback there) saves the presented
# frame to <root>/screenshots/
# as dazzle_screenshot_YYYYMMDD_NNNN.png (daily incrementing index,
# 1.0 s cooldown defeating keyboard auto-repeat). The combo is
# exempt from breaking auto-random; plain S is NOT.
#
# AUTO-RANDOM BREAKING: most play-mode actions interrupt the
# auto-randomizer (QWERTY, filter changes, config/scene changes...).
# Exempt: A/Shift+A themselves, ESC, F11, H, L, C (clock), K, N/B
# (manual scene browse), Ctrl/Alt/Cmd+S, preset save/unsave
# (SHIFT/CTRL/CTRL+SHIFT+digit, and long-press digit saves held >=
# HOLD_SAVE_SECONDS) — a short digit TAP (a load) still breaks it,
# decided on key release.
#
# GLOBAL KEYS: F / D cycle filters; F11 and double-click fullscreen
# (both fullscreen the monitor the window is ON).
import gc
import sys
import time

import pyglet
from pyglet.window import mouse, key as K

from . import windowing
from . import autorandom as autorandom_mod
from .keybinds import lookup


EVENT_HANDLED = pyglet.event.EVENT_HANDLED
EVENT_UNHANDLED = pyglet.event.EVENT_UNHANDLED

DOUBLE_CLICK_TIME = 0.35
HOLD_SAVE_SECONDS = 1.5     # hold a digit this long to save its slot
REPEAT_GAP = 0.4            # press gap that means "a NEW press", not
                            # an auto-repeat of the previous one

KEY_GRAVE = K.GRAVE         # `
KEY_TILDE = K.ASCIITILDE

# Shift+number row: X11/macOS keycodes deliver the SHIFTED character's
# keysym (! = 33, @ = 64, ...) instead of K._1..K._0 (49..48), so a
# plain range check silently swallows SHIFT/CTRL+digit saves.
_SHIFTED_DIGIT_SLOTS = {ord(c): slot for slot, c in
                        enumerate("!@#$%^&*()", 1)}   # ')' -> slot 10

MODE_KEYS = {K.Q: 0, K.W: 1, K.E: 2, K.R: 3, K.T: 4, K.Y: 5}
CHANNEL_KEYS = {K.Q: 0, K.W: 1, K.E: 2, K.R: 3, K.T: 4, K.Y: 4}

DRAG_THRESHOLD = 4.0

# Modifier combination that requests a screenshot on S.
# macOS: Cmd+S ONLY (the platform-native Save chord; accepting Ctrl/Alt
# there would shadow other uses). Windows: Ctrl+S (Alt combos are
# mangled by the WM_SYSKEYDOWN path in some pyglet builds). Linux: Alt+S.
if sys.platform == "darwin":
    SHOT_MODS = K.MOD_COMMAND
elif sys.platform.startswith("win"):
    SHOT_MODS = K.MOD_CTRL
else:
    SHOT_MODS = K.MOD_ALT

AUTO_EXEMPT_KEYS = frozenset((
    K.A,            # A / Shift+A control auto-random itself
    K.ESCAPE,
    K.F11,
    K.H,
    K.L,
    K.C,            # clock toggle: cosmetic, doesn't break auto-random
    K.SEMICOLON,    # perf HUD toggle: diagnostic, non-destructive
    K.BACKSLASH,    # Shift+\ audio-source cycling: infrastructure,
                    # not a config change — exempt like the clock
    K.N,            # manual scene browse next (vis_next): doesn't
    K.B,            # end the auto session
))


# ------------- preset keys (digits) -------------
def _handle_digit(app, symbol, modifiers, slot):
    """Slot 1..10 from the number row (0 = slot 10) — the slot is
    derived by the caller so both raw digits (K._1..K._0) and their
    shifted keysyms (!@#$%^&*()) reach this handler.
    SHIFT/CTRL + digit saves instantly (and breaks auto-random).
    CTRL+SHIFT + digit UNSAVES that slot (clears the saved preset).
    Plain digit loads instantly and arms a hold timer — input.
    on_key_release decides whether the hold reached HOLD_SAVE_SECONDS
    (a save: auto-random survives) or was a short tap (a load:
    auto-random breaks)."""
    print("[save-diag] digit %d mods=%x editor=%r list=%r confirm=%r"
          % (slot, modifiers, app.editor_open, app.list_open,
             app.confirm_quit))
    if (modifiers & K.MOD_CTRL) and (modifiers & K.MOD_SHIFT):
        # CTRL+SHIFT+digit: unsave (delete) this slot's saved preset.
        app.pending_hold = None
        app.preset_delete(slot)
        return
    if (modifiers & K.MOD_SHIFT) or (modifiers & K.MOD_CTRL):
        app.preset_save(slot)
        print("[save-diag] preset_save(%d) returned, presets now: %r"
              % (slot, app.scene_settings.get("scene_presets")))
        app.pending_hold = None
        return
    now = time.monotonic()
    app.preset_load(slot)
    app.pending_hold = {"slot": slot, "t0": now, "done": False}


# ------------- ESC ladder (priority order) -------------
def handle_escape(app):
    print("[esc-diag] handle_escape: confirm_quit=%r saving_as=%r "
          "list_open=%r editor_open=%r fs(pyglet)=%r fs(manual)=%r"
          % (app.confirm_quit, app.saving_as, app.list_open,
             app.editor_open, app.win.fullscreen,
             getattr(app.win, "_fullscreen", None)))
    if app.confirm_quit:
        print("[esc-diag] -> dismissing confirm overlay")
        app.confirm_quit = False
        return
    if app.saving_as:
        print("[esc-diag] -> closing save-as")
        app.saving_as = False
        return
    if app.list_open:
        print("[esc-diag] -> closing list")
        app.list_open = False
        return
    if app.editor_open:
        print("[esc-diag] -> closing editor")
        app.editor_open = False
        app._clock_preview_active = False       # kill stale preview
        app.write_current(force=True)
        # Run any pending GC now, outside the render frame: pyglet
        # vertex-buffer finalizers make GL calls (glDeleteBuffers), and
        # one firing mid-repaint inside a wedged driver froze the app
        # (overnight freeze, watchdog stack: __del__ -> delete_buffer).
        gc.collect()
        return
    if windowing.is_fullscreen(app):
        print("[esc-diag] -> exiting fullscreen via toggle")
        windowing.fullscreen_on_current(app)
        return
    print("[esc-diag] -> ARMING quit overlay")
    app.confirm_quit = True
    app.confirm_stamp = time.monotonic()

def on_key(app, symbol, modifiers):
    # WELCOME first-launch modal: swallow every key while active
    # (ENTER/SPACE ack and start audio; ESC also acks — approved
    # behavior: there is no "decide later" path that keeps capture off).
    wm = getattr(app, "welcome_modal", None)
    if wm is not None:
        if symbol == K.ESCAPE:
            print("[esc-diag] on_key ESC: welcome modal active")
        return wm.on_key(symbol, modifiers)
    # MULTI-MONITOR GRID modal: swallow every key while active —
    # crucially BEFORE the K.ESCAPE branch below, so closing the menu
    # with ESC never reaches handle_escape (fullscreen exit / quit
    # overlay arming).
    mm = getattr(app, "monitor_menu", None)
    if mm is not None:
        mm.on_key(symbol, modifiers)
        return EVENT_HANDLED
    # EQ TUNING modal (ctrl+;): swallow all keys while open, like the
    # monitor grid. Opened below via CTRL+SEMICOLON.
    em = getattr(app, "eq_menu", None)
    if em is not None:
        em.on_key(symbol, modifiers)
        return EVENT_HANDLED
    if symbol == K.ESCAPE:
        print("[esc-diag] on_key ESC: confirm_quit=%r fs(pyglet)=%r "
              "fs(manual)=%r editor=%r list=%r saving=%r"
              % (app.confirm_quit, app.win.fullscreen,
                 getattr(app.win, "_fullscreen", None),
                 app.editor_open, app.list_open, app.saving_as))
    if app.confirm_quit:
        if symbol == K.ESCAPE:
            # The app runs a MANUAL pump loop (run() in app.py), not
            # pyglet's event loop, so pyglet.app.exit() is a no-op here.
            # Raise the flag the pump loop actually checks.
            app._quit_requested = True
            pyglet.app.exit()   # harmless; also covers a future switch
        else:
            app.confirm_quit = False
        return EVENT_HANDLED
    if app.saving_as:
        if symbol == K.ENTER:
            app.commit_save_as()
        elif symbol == K.ESCAPE:
            app.saving_as = False
        elif symbol == K.BACKSPACE:
            app.save_buf = app.save_buf[:-1]
        return EVENT_HANDLED

    # ------------- list popup preview (RIGHT arrow toggle) -------------
    # Preview semantics (dan, 2026-12-22): each popup opens with the
    # preview ON. Moving the cursor applies the highlighted row LIVE
    # (filter -> rendered filter, scene -> the scene actually loads,
    # font -> the clock renders that font, forced visible). RIGHT
    # toggles preview; turning it OFF (or ESC/TAB close) reverts to
    # whatever was active when the popup opened. ENTER commits the
    # cursor row and closes. Bare L/G/V switch lists INSIDE the popup
    # (their play-mode openers moved to Ctrl/Cmd chords).
    def _list_revert(app):
        snap = getattr(app, "list_snapshot", None)
        if not snap:
            return
        mode = app.popup_mode
        if mode == "scenes":
            if snap["vis_index"] != app.vis_index:
                app.load_index(snap["vis_index"], reseed=False)
        elif mode == "filters":
            if snap["filter_index"] != app.filter_index:
                app.filter_index = snap["filter_index"]
                app.settings["filter"] = app.filter_index
                app.persist_state()
        else:   # fonts
            from . import clock as clock_mod
            cur = clock_mod.get_cfg(app)
            if snap["font"] != cur["font"]:
                clock_mod.set_value(app, "font", snap["font"])
            if snap["visible"] and not cur.get("visible"):
                # preview forced the clock visible; restore hidden
                clock_mod.set_value(app, "visible", snap["visible"])
        app.list_snapshot = None

    def _list_snapshot(app):
        from . import clock as clock_mod
        if app.popup_mode == "scenes":
            app.list_snapshot = {"vis_index": app.vis_index}
        elif app.popup_mode == "filters":
            app.list_snapshot = {"filter_index": app.filter_index}
        else:
            cfg = clock_mod.get_cfg(app)
            app.list_snapshot = {"font": cfg["font"],
                                 "visible": cfg.get("visible", True)}

    def _list_preview_apply(app):
        """Apply the cursor row live while preview is on."""
        if not getattr(app, "list_preview", False):
            return
        sl = _popup_model(app)
        i = sl.cursor
        if i >= len(sl.items):
            return
        if app.popup_mode == "scenes":
            # THROTTLED (dan, 2026-12-22): each preview hop is a full
            # load_index (shader compile, scene state, GL teardown).
            # Key auto-repeat fires far faster than the driver can
            # settle that churn — the resulting upload storm wedged
            # the GL text path for 9s+ (watchdog dump: commit() in
            # vertexbuffer.py). Min 150ms between preview hops.
            now = time.monotonic()
            if i == app.vis_index:
                return
            if now - getattr(app, "_scene_preview_last", 0.0) < 0.15:
                return
            app._scene_preview_last = now
            app.load_index(i, reseed=False)
        elif app.popup_mode == "filters":
            if sl.enabled(i) and i != app.filter_index:
                app.filter_index = i
                app.settings["filter"] = app.filter_index
                app.persist_state()
        else:
            from . import clock as clock_mod
            if sl.enabled(i):
                fid = sl.items[i]["id"]
                if fid != clock_mod.get_cfg(app)["font"]:
                    clock_mod.set_value(app, "font", fid)
                # force the clock visible so the font is actually seen
                if not clock_mod.get_cfg(app).get("visible"):
                    clock_mod.set_value(app, "visible", True)

    def _popup_model(app):
        return {"scenes": app.scene_list, "filters": app.filter_list,
                "fonts": app.font_list}[app.popup_mode]

    if app.list_open:
        # popup navigation is on the ACTIVE list (scene, filter, or
        # font by app.popup_mode); bare L/G/V switch the popup
        sl = _popup_model(app)
        count = max(len(sl.items), 1)
        if symbol == K.ESCAPE or symbol == K.TAB:
            _list_revert(app)          # back to popup-open state
            app.list_open = False
        elif symbol == K.RIGHT:
            # toggle live preview; turning it OFF reverts
            app.list_preview = not getattr(app, "list_preview", True)
            if not app.list_preview:
                _list_revert(app)
            else:
                _list_snapshot(app)
            app.preset_toast("PREVIEW %s"
                             % ("ON" if app.list_preview else "OFF"),
                             force=True)
        elif symbol == K.L:
            if app.popup_mode != "scenes":
                _list_revert(app)      # undo old mode's preview first
                app.popup_mode = "scenes"
                _list_snapshot(app)
                app.scene_list.cursor = app.vis_index
        elif symbol == K.G:
            if app.popup_mode != "filters":
                _list_revert(app)
                app.popup_mode = "filters"
                _list_snapshot(app)
                app.filter_list.cursor = app.filter_index
        elif symbol == K.V:
            if app.popup_mode != "fonts":
                _list_revert(app)
                app.popup_mode = "fonts"
                from .vismanage import _font_list_sync
                from . import clock as clock_mod
                _font_list_sync(app)
                cur = clock_mod.get_cfg(app)["font"] \
                    or clock_mod.fallback_name()
                i = app.font_list.index_of_id(cur)
                app.font_list.cursor = (i if i is not None
                                         else len(app.font_list.items) - 1)
                _list_snapshot(app)
        elif symbol == K.ENTER:
            app.overlays.list_confirm(app)
            app.list_snapshot = None   # committed: snapshot obsolete
        elif symbol == K.UP:
            sl.cursor = (sl.cursor - 1) % count
            _list_preview_apply(app)
        elif symbol == K.DOWN:
            sl.cursor = (sl.cursor + 1) % count
            _list_preview_apply(app)
        elif symbol == K.SPACE:
            app.overlays.list_toggle_cursor(app)
            _list_preview_apply(app)   # re-assert preview state
        return EVENT_HANDLED

    if app.editor_open:
        if symbol == K.ESCAPE:
            handle_escape(app)
        elif symbol == K.TAB:
            app.editor_open = False
            app._clock_preview_active = False   # kill stale preview
            app.write_current(force=True)
        else:
            app.editor.on_key(symbol, modifiers)
        return EVENT_HANDLED

    # ---- plain play mode ----
    scene_obj = app.current_scene_obj()

    # ---- audio gate tuning (only while ';' debug HUD is up) ----
    # CTRL+UP/CTRL+DOWN: nudge the mic silence-gate bias +/-0.5 dB,
    # saved to audio_tuning.json and picked up by the worker at
    # next spawn (restart the app or toggle the audio source to
    # apply; the meter shows the target gate immediately).
    if getattr(app, "perf_hud", False) \
            and (modifiers & K.MOD_CTRL) \
            and not (modifiers & K.MOD_SHIFT) \
            and symbol in (K.UP, K.DOWN):
        from .audio import load_audio_tuning, save_audio_tuning
        bias, _path = load_audio_tuning()
        step = 0.5 if symbol == K.UP else -0.5
        bias = min(max(bias + step, -20.0), 20.0)
        save_audio_tuning(bias)
        app._meter_bias = bias
        app.preset_toast("MIC GATE BIAS %+.1f dB" % bias)
        return EVENT_HANDLED

    # ---- fixed keys: never remappable ----
    if symbol in (KEY_GRAVE, KEY_TILDE):
        if modifiers & K.MOD_SHIFT:
            # SHIFT+` : random NEW scene + full random config/filter
            autorandom_mod.randomize_any_scene(app, clear_filter=False)
        elif modifiers & K.MOD_CTRL:
            # CTRL+` : random NEW scene + random config, filter OFF
            autorandom_mod.randomize_any_scene(app, clear_filter=True)
        else:
            app.randomize_config()
    elif symbol == K.S and (modifiers & SHOT_MODS):
        # Ctrl+S (Windows) / Alt+S (Linux) / Cmd+S (macOS): screenshot.
        # Cooldown defeats keyboard auto-repeat.
        now = time.monotonic()
        if now - app._screenshot_last >= 1.0:
            app._screenshot_requested = True
            app.preset_toast("CAPTURING...")
        else:
            app.preset_toast("SCREENSHOT COOLDOWN")
    elif symbol == K.ESCAPE:
        handle_escape(app)
    elif symbol == K.TAB:
        app.editor_open = True
        app.editor.build()
    elif symbol == K.F11:
        windowing.fullscreen_on_current(app)
    elif (K._1 <= symbol <= K._9) or symbol == K._0 \
            or symbol in _SHIFTED_DIGIT_SLOTS:
        # K._1..K._0 (and macOS/X11 shifted variants !@#$%^&*()) all
        # route to the preset slots; _handle_digit derives the slot
        # number either way.
        slot = _SHIFTED_DIGIT_SLOTS.get(symbol) or \
            (10 if symbol == K._0 else symbol - K._1 + 1)
        _handle_digit(app, symbol, modifiers, slot)
    elif symbol == K.SEMICOLON:
        # perf HUD toggle: undocumented debug key
        if modifiers & K.MOD_SHIFT:
            app.perf_reset()
        elif modifiers & K.MOD_CTRL:
            # EQ TUNING modal: open/close the knob board
            from .eq_menu import EqMenu
            if getattr(app, "eq_menu", None) is None:
                app.eq_menu = EqMenu(app)
                app.eq_menu.apply_all()   # persisted values are live
            else:
                app.eq_menu.close()
        else:
            app.perf_hud = not getattr(app, "perf_hud", False)
    else:
        # ---- CTRL+QWERTY: lock/unlock option slot (per-scene) ----
        # Registry chords win (dan, 2026-12-22): Ctrl/Cmd+B (scene
        # list) and Ctrl/Cmd+C (font list) must reach the action
        # registry, not the lock toggle, so a bound chord short-
        # circuits this branch.
        if (modifiers & K.MOD_CTRL) and not (modifiers & K.MOD_SHIFT) \
                and symbol in MODE_KEYS \
                and scene_obj is not None \
                and getattr(scene_obj, "OPTS", None) \
                and lookup(app, symbol, modifiers & 0xF) is None:
            slot = MODE_KEYS[symbol]
            if slot < len(scene_obj.OPTS):
                from . import modes as modes_mod
                modes_mod.toggle_lock(app, slot)
            return EVENT_HANDLED
        # ---- registry-driven actions ----
        # Full modifier set passed through: lookup() masks the OS
        # noise bits itself. The old `& 0xF` here stripped COMMAND
        # (bit 6), so every Cmd+<key> chord resolved as a bare key —
        # Cmd+D fired filter-prev instead of the filter popup.
        action = lookup(app, symbol, modifiers)
        if action == "filter_next":
            app.cycle_filter(+1)
        elif action == "filter_prev":
            app.cycle_filter(-1)
        elif action == "filter_clear":
            app.filter_index = 0
            app.settings["filter"] = 0
            app.persist_state()
            app.preset_toast("FILTER NONE")
        elif action == "vis_next":
            app.next_visualization()
        elif action == "vis_prev":
            app.prev_visualization()
        elif action == "list_open":
            app.list_open = True
            app.popup_mode = "scenes"
            app.list_preview = True          # preview defaults ON
            _list_snapshot(app)
            app.scene_list.cursor = app.vis_index
            app.list_flash_until = 0.0
        elif action == "filters_popup":
            app.list_open = True
            app.popup_mode = "filters"
            app.list_preview = True
            _list_snapshot(app)
            app.filter_list.cursor = app.filter_index
            app.list_flash_until = 0.0
        elif action == "fonts_popup":
            app.list_open = True
            app.popup_mode = "fonts"
            app.list_preview = True
            _list_snapshot(app)
            from .vismanage import _font_list_sync
            from . import clock as clock_mod
            _font_list_sync(app)
            cur = clock_mod.get_cfg(app)["font"] \
                or clock_mod.fallback_name()
            i = app.font_list.index_of_id(cur)
            app.font_list.cursor = (i if i is not None
                                     else len(app.font_list.items) - 1)
            app.list_flash_until = 0.0
        elif action == "toggle_hud":
            app.show_hud = not app.show_hud
            app.persist_state()
        elif action == "toggle_clock":
            app.overlays.clock.toggle(app)
        elif action == "cycle_clock_pos":
            app.overlays.clock.cycle_placement(app)
        elif action == "clear_canvas":
            # scene-level intercept: a scene may consume the clear key
            # (e.g. tetrifall starts a flush instead)
            sc = app.current_scene_obj()
            if sc is not None and hasattr(sc, "on_clear_key") \
                    and sc.on_clear_key(app):
                return EVENT_HANDLED
            app.clear_canvas()
        elif action == "fullscreen" or action == "fullscreen_cmd":
            windowing.fullscreen_on_current(app)
        elif action == "random_config":
            app.randomize_config()
        elif action == "random_scene":
            autorandom_mod.randomize_any_scene(app, clear_filter=False)
        elif action == "random_scene_nf":
            autorandom_mod.randomize_any_scene(app, clear_filter=True)
        elif action == "preset_prev":
            app.preset_step(-1)
        elif action == "preset_next":
            app.preset_step(+1)
        elif action == "fav_prev":
            app.favorite_step(-1)
        elif action == "fav_next":
            app.favorite_step(+1)
        elif action == "auto_vars":
            dc = getattr(app, "display_child", None)
            if dc is not None:
                # PER-MONITOR AUTORANDOM (dan, 2026-12-16): on a
                # display child, plain A opts THIS screen out of / back
                # into the master's coordinated auto-hops (Shift+A on a
                # child is ignored — the master owns the global mode).
                dc.toggle_auto_opt()
            else:
                app.auto_set("variations")
        elif action == "auto_scenes":
            if getattr(app, "display_child", None) is None:
                app.auto_set("scenes")
        elif action == "monitor_grid":
            # MULTI-MONITOR GRID: opens the monitor enumeration modal
            # (registry-driven since 2026-12-16; mirrors remain
            # available programmatically).
            from .monitor_menu import MonitorMenu
            app.monitor_menu = MonitorMenu(app)
        elif action == "decay_down":
            app.decay = max(app.decay - 0.02, 0.5)
        elif action == "decay_up":
            app.decay = min(app.decay + 0.02, 0.99)
        elif action == "cycle_audio_source":
            from .audio import cycle_audio_source
            cycle_audio_source(app)
        else:
            # ---- fixed per-scene and navigation keys ----
            if scene_obj is not None and getattr(scene_obj, "ACTIONS", None) \
                    and symbol in scene_obj.ACTIONS:
                # Activate the slot like an arrow-key selection: an
                # ACTION-letter press must ALSO show the selected/
                # bolded state (title + counter) in the HUD, not just
                # fire its effect. scenes.md §12. Additionally, if the
                # slot has multiple values, ADVANCE its index so the
                # [ PROPERTY ] tag updates on every QWERTY press — a
                # single-value action slot cycles to itself (no-op).
                slot = MODE_KEYS.get(symbol)
                if slot is not None and slot < len(getattr(
                        scene_obj, "OPTS", []) or []):
                    app.sel_mode = slot
                    direction = -1 if (modifiers & K.MOD_SHIFT) else 1
                    app.cycle_mode(slot, direction)
                getattr(scene_obj, scene_obj.ACTIONS[symbol])(app)
            elif symbol in MODE_KEYS and scene_obj is not None \
                    and getattr(scene_obj, "OPTS", None):
                slot = MODE_KEYS[symbol]
                if slot < len(scene_obj.OPTS):
                    direction = -1 if (modifiers & K.MOD_SHIFT) else 1
                    app.cycle_mode(slot, direction)
            elif symbol in CHANNEL_KEYS:
                idx = CHANNEL_KEYS[symbol]
                if scene_obj is not None:
                    app.sel_channel = idx
                else:
                    if app.band.sel_band == idx:
                        app.band.cycle_opt()
                    else:
                        app.band.sel_band = idx
            elif symbol == K.UP:
                if scene_obj is not None and getattr(scene_obj, "OPTS", None):
                    # UP on selected option: fine-tune if tunable,
                    # otherwise cycle the discrete values forward.
                    if not app.mode_adjust(+1):
                        app.cycle_mode(app.sel_mode, +1)
                    app.persist_state()
                elif scene_obj is not None:
                    a = app.channel_amounts[app.sel_channel]
                    app.channel_amounts[app.sel_channel] = \
                        round(min(a + 0.05, 3.0), 2)
                    app.persist_state()
                else:
                    app.band.adjust(+1)
            elif symbol == K.DOWN:
                if scene_obj is not None and getattr(scene_obj, "OPTS", None):
                    # DOWN on selected option: fine-tune if tunable,
                    # otherwise cycle the discrete values backward.
                    if not app.mode_adjust(-1):
                        app.cycle_mode(app.sel_mode, -1)
                    app.persist_state()
                elif scene_obj is not None:
                    a = app.channel_amounts[app.sel_channel]
                    app.channel_amounts[app.sel_channel] = \
                        round(max(a - 0.05, 0.0), 2)
                    app.persist_state()
                else:
                    app.band.adjust(-1)
            elif symbol == K.RIGHT:
                if scene_obj is not None and getattr(scene_obj, "OPTS", None):
                    app.sel_mode = (app.sel_mode + 1) % max(
                        len(getattr(scene_obj, "OPTS", [])), 1)
                elif scene_obj is not None:
                    app.sel_channel = (app.sel_channel + 1) % 5
                else:
                    from .constants import N_GROUPS
                    app.band.sel_band = (app.band.sel_band + 1) % N_GROUPS
            elif symbol == K.LEFT:
                if scene_obj is not None and getattr(scene_obj, "OPTS", None):
                    app.sel_mode = (app.sel_mode - 1) % max(
                        len(getattr(scene_obj, "OPTS", [])), 1)
                elif scene_obj is not None:
                    app.sel_channel = (app.sel_channel - 1) % 5
                else:
                    from .constants import N_GROUPS
                    app.band.sel_band = (app.band.sel_band - 1) % N_GROUPS
            else:
                return EVENT_UNHANDLED

    # ---- auto-random interruption ----
    # Everything handled above that is not explicitly exempt breaks
    # auto-random. Digits are deferred to key release (long-press
    # saves keep it alive); A/Shift+A manage it themselves;
    # Ctrl/Alt/Cmd+S (screenshot) is exempt; plain S (filter clear)
    # is NOT. Saving/unsaving a preset (SHIFT/CTRL/CTRL+SHIFT+digit)
    # and manual scene browsing (N/B) are exempt too — they change
    # what's on screen without asking to end the auto session.
    _DIGIT_SYMS = (K._1, K._2, K._3, K._4, K._5,
                   K._6, K._7, K._8, K._9, K._0)
    is_screenshot_s = (symbol == K.S and (modifiers & SHOT_MODS))
    is_digit = symbol in _DIGIT_SYMS or symbol in _SHIFTED_DIGIT_SLOTS
    # SHIFT/CTRL (incl. CTRL+SHIFT) + digit = save/unsave: exempt.
    # A lone digit tap is a LOAD: breaks auto-random on release.
    is_preset_save_key = is_digit and bool(
        modifiers & (K.MOD_SHIFT | K.MOD_CTRL))
    if symbol not in AUTO_EXEMPT_KEYS and not is_screenshot_s \
            and not is_preset_save_key and not is_digit:
        app.break_auto_random()
    return EVENT_HANDLED



def on_text(app, text):
    if app.saving_as:
        app.save_buf += text


def on_mouse_press(app, x, y, button, modifiers):
    # WELCOME first-launch modal: swallow every click while active;
    # a press inside the [ NEXT ] rect acks (button is clickable per
    # the Screenshot 46 markup, 2026-12-13). Also suppresses the
    # double-click-fullscreen and drag-arm behaviors underneath.
    wm = getattr(app, "welcome_modal", None)
    if wm is not None:
        # draw() stores its own hit rects; just forward the click.
        return wm.on_mouse_press(x, y, button, modifiers)
    # EQ TUNING modal: row-select + drag-arm; swallow everything.
    em = getattr(app, "eq_menu", None)
    if em is not None:
        em.on_mouse_press(x, y)
        return EVENT_HANDLED
    if getattr(app, "drag_state", None) is not None \
        and app.drag_state.get("dragging_os"):
        app.drag_state = None
    if button == mouse.LEFT:
        now = time.monotonic()
        near = (abs(x - app.last_click_pos[0]) < 6 and
                abs(y - app.last_click_pos[1]) < 6)
        if (now - app.last_click_time) < DOUBLE_CLICK_TIME and near:
            app.last_click_time = 0.0
            windowing.fullscreen_on_current(app)
            app.drag_state = None          # a drag can't follow a dbl-click
            return EVENT_HANDLED
        app.last_click_time = now
        app.last_click_pos = (x, y)
        # arm window-dragging: play mode only, windowed only
        if not (app.editor_open or app.saving_as or app.list_open
                or app.confirm_quit or windowing.is_fullscreen(app)):
            try:
                wx, wy = app.win.get_location()
            except Exception:
                wx = wy = 0
            app.drag_state = {"sx": x, "sy": y,
                              "wx": wx, "wy": wy, "armed": False}
        else:
            app.drag_state = None

    if button != mouse.LEFT:
        return EVENT_UNHANDLED
    if app.list_open:
        # click inside the popup: cursor block toggles, other rows move
        # the cursor. Unconsumed clicks fall through (window-drag etc.
        # is suppressed while list_open anyway).
        app.overlays.list_mouse(app, x, y)
        return EVENT_HANDLED
    if app.saving_as:
        return EVENT_HANDLED
    if app.editor_open:
        app.editor.on_mouse_press(x, y)
        return EVENT_HANDLED
    return EVENT_UNHANDLED

def on_mouse_drag(app, x, y, dx, dy, buttons, modifiers):
    # ---- window dragging (play mode, windowed, left button) ----
    # EQ TUNING modal: horizontal scrub of the armed knob row.
    em = getattr(app, "eq_menu", None)
    if em is not None and (buttons & mouse.LEFT):
        em.on_mouse_drag(x, y, dx)
        return EVENT_HANDLED
    ds = getattr(app, "drag_state", None)
    if ds is not None and (buttons & mouse.LEFT) \
            and not (app.editor_open or app.saving_as or app.list_open):
        if not ds["armed"]:
            if (abs(x - ds["sx"]) > DRAG_THRESHOLD
                    or abs(y - ds["sy"]) > DRAG_THRESHOLD):
                ds["armed"] = True
        if ds["armed"]:
            handed_off = False
            try:
                import ctypes
                hwnd = getattr(app.win, "_hwnd", None)
                if hwnd:
                    user32 = ctypes.windll.user32
                    user32.ReleaseCapture()
                    # WM_NCLBUTTONDOWN + HTCAPTION: hand the drag to
                    # Windows — tracks all monitors and DPI correctly
                    user32.SendMessageW(hwnd, 0x00A1, 2, 0)
                    ds["dragging_os"] = True
                    handed_off = True
            except Exception:
                handed_off = False
            if not handed_off and sys.platform != "win32" \
                    and not ds.get("started"):
                # macOS / Linux: delegate to the native window-manager
                # move (Cocoa: NSWindow performDrag) — same idea as the
                # Win32 HTCAPTION hand-off. Called ONCE at arming; the
                # OS tracks the drag thereafter. Manual per-event/
                # per-frame set_location fights the event stream.
                try:
                    app.win.begin_move_drag(mouse.LEFT, ds["sx"],
                                            ds["sy"], 0)
                    ds["started"] = True
                    ds["dragging_os"] = True
                except Exception:
                    pass
    if app.editor_open:
        app.editor.on_mouse_drag(x, y)
    ds = getattr(app, "drag_state", None)
    if ds is not None and ds.get("dragging_os"):
        app.drag_state = None


def on_mouse_motion(app, x, y, dx, dy):
    if app.editor_open:
        app.editor.on_mouse_motion(x, y)

def on_mouse_scroll(app, x, y, scroll_x, scroll_y):
    if app.editor_open:
        app.editor.on_mouse_scroll(x, y, scroll_x, scroll_y)
        return EVENT_HANDLED
    return EVENT_UNHANDLED


def on_key_release(app, symbol, modifiers):
    """Hold-to-save: releasing a digit after >= HOLD_SAVE_SECONDS
    upgrades the earlier load into a save (auto-random survives a
    long-press save). A short tap was a LOAD, which breaks
    auto-random."""
    if app.editor_open:
        app.editor.on_key_release(symbol)
        return EVENT_HANDLED
    if app.pending_hold is None:
        return EVENT_UNHANDLED
    p = app.pending_hold
    digits = (K._1, K._2, K._3, K._4, K._5,
              K._6, K._7, K._8, K._9, K._0)
    sym_slot = None
    if symbol in digits:
        sym_slot = 10 if symbol == K._0 else symbol - K._1 + 1
    elif symbol in _SHIFTED_DIGIT_SLOTS:
        sym_slot = _SHIFTED_DIGIT_SLOTS[symbol]
    if sym_slot is not None and sym_slot == p["slot"]:
        held = time.monotonic() - p["t0"]
        app.pending_hold = None
        if not p["done"] and held >= HOLD_SAVE_SECONDS:
            app.preset_save(p["slot"])
        else:
            app.break_auto_random("config loaded")
    return EVENT_HANDLED
