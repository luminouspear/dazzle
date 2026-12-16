# dazzle/monitor_menu.py
#
# The M-key monitor grid modal — the friendly face of multi-monitor.
# Replaces the old mirror-window toggle binding (windowing.toggle_mirror
# stays available programmatically but is no longer M).
#
# Visual contract (dan, 2026-12):
#   - dark rectangle per connected monitor, 1px border, aspect
#     ratio true, areas RELATIVE to each other (a 4K screen draws
#     bigger than a 1080p next to it), laid out in a row
#   - markers inside each thumbnail: '*' = enabled, 'M' = designated
#     MAIN, '!' = monitor the current window is on right now
#   - MAIN monitor gets a distinct white resting border
#   - enumeration: Win32 ordinals on Windows (the same numbering the
#     multiprocess supervisor spawns against); pyglet screens elsewhere
#
# Keys: arrows move selection, SPACE toggles on/off (cannot turn the
# main or last enabled monitor off), SHIFT designates the selected
# monitor as MAIN (forcing it on), S toggles scene sync, ENTER commits.
#
# Commit model (dan, 2026-12-15): a single ENTER closes immediately
# when NOTHING changed. When something changed, the first ENTER opens
# an in-panel CONFIRM prompt (second ENTER applies); ESC from the
# prompt returns to the grid with edits intact; ESC from the grid
# cancels without saving.
#
# Persistence: settings.json gains
#   "monitors":     [{"enabled": bool, "main": bool} per ordinal]
#   "sync_scenes":  bool — all enabled monitors play the same scene
#                   in lockstep when True (legacy list-of-bools is
#                   migrated on load).
# Spawning/killing display children per monitor comes with the
# supervisor integration (next milestone); this file is UI + persist
# only and takes no window actions itself.

import math
import os
import random
import time

import pyglet
from pyglet.window import key as K

from .grid_modal import GridPanel

# ---- tuning (character-grid dials, same philosophy as welcome.py) ----
BOX_COLS = 64
PAD_X = 4
PAD_Y = 2
FONT_SIZE = 12
BOX_ROWS_MIN = 16
GRID_AREA_FRAC = 0.55   # unused for layout now; kept for tuning history
STRIP_CELLS = 8         # thumbnail strip height in FIXED text rows
GAP_FRAC = 0.06         # gap between thumbnails, fraction of content w

COL_TEXT = (240, 234, 255)
COL_YELLOW = (255, 233, 116)          # same amber as welcome emphasis
COL_DIM = (150, 144, 170)
BORDER_ON = (255, 233, 116, 255)      # 1px border, enabled monitor
BORDER_OFF = (110, 104, 130, 255)     # 1px border, disabled monitor
BORDER_SEL = (255, 255, 255, 255)     # selection indicator ring
BORDER_MAIN = (255, 255, 255, 200)    # resting border, MAIN monitor
FILL = (20, 18, 30, 235)


def enumerate_monitors_ui():
    """[(ordinal, name, w_px, h_px)] in display order. Windows: win32
    ordinals (supervisor-compatible). Elsewhere: pyglet screens."""
    try:
        from .windowing import IS_WIN
    except Exception:
        IS_WIN = False
    if IS_WIN:
        try:
            from .windowing import _win32_monitors, _rect_of
            out = []
            for i, e in enumerate(_win32_monitors(), start=1):
                rc = _rect_of(e)   # same accessor create_mirror_window uses
                w = int(rc.right - rc.left)
                h = int(rc.bottom - rc.top)
                if w <= 0 or h <= 0:
                    w, h = 1920, 1080
                out.append((i, str(e[1]), w, h))
            if out:
                return out
        except Exception:
            pass
        return [(1, "primary", 1920, 1080)]
    # pyglet path (mac/linux dev)
    try:
        from .windowing import _screens
        scr = _screens() or []
    except Exception:
        scr = []
    if not scr:
        # headless import (no pyglet window/display yet): safe fallback
        return [(1, "primary", 1920, 1080)]
    return [(i + 1, "screen-%d" % (i + 1), s.width, s.height)
            for i, s in enumerate(scr)]


def current_monitor_ordinal(app):
    """1-based ordinal of the monitor the master window sits on."""
    try:
        from .windowing import IS_WIN
        if IS_WIN:
            from .windowing import current_monitor_name
            name = current_monitor_name(app)
            for i, (o, n, _w, _h) in enumerate(
                    enumerate_monitors_ui(), start=1):
                if n == name:
                    return i
            return 1
    except Exception:
        pass
    # pyglet fallback: which screen contains the window center?
    try:
        from .windowing import _screens, win_centre
        c = win_centre(app.win)
        if c:
            for i, s in enumerate(_screens() or [], start=1):
                if s.x <= c[0] < s.x + s.width and \
                        s.y <= c[1] < s.y + s.height:
                    return i
    except Exception:
        pass
    return 1


def load_config(settings, count):
    """settings -> (enabled[bool]*count, main_ordinal, sync_scenes).
    Accepts the legacy list-of-bools form ('monitors': [true, ...]),
    migrating it in memory. Missing/short entries default True; a
    missing main defaults to the first enabled ordinal; main is always
    forced enabled; all-off configs never survive (never boot into a
    no-display state)."""
    if count <= 0:
        return [True], 1, True
    raw = settings.get("monitors")
    enabled = [True] * count
    if isinstance(raw, list) and raw:
        for i in range(min(count, len(raw))):
            v = raw[i]
            if isinstance(v, dict):
                enabled[i] = bool(v.get("enabled", True))
            else:
                enabled[i] = bool(v)     # legacy bool entry
    if not any(enabled):
        enabled = [True] * count         # never a no-display config
    main = 0
    if isinstance(raw, list):
        for i, v in enumerate(raw[:count]):
            if isinstance(v, dict) and v.get("main") and enabled[i]:
                main = i + 1
                break
    if not (1 <= main <= count) or not enabled[main - 1]:
        main = next((i + 1 for i, e in enumerate(enabled) if e), 1)
    enabled[main - 1] = True             # main is always on
    sync = settings.get("sync_scenes", True)
    return enabled, main, bool(sync)


class MonitorMenu(object):
    """Modal grid of connected monitors. Built on GridPanel like the
    welcome modal; drawn from app's overlay ladder while
    app.monitor_menu is set."""

    def __init__(self, app):
        self.app = app
        self.panel = GridPanel(
            app, box_cols=BOX_COLS, pad_x=PAD_X, pad_y=PAD_Y,
            font_size=FONT_SIZE, box_rows_min=BOX_ROWS_MIN)
        self.mons = enumerate_monitors_ui()
        self.enabled, self.main, self.sync = load_config(
            app.settings, len(self.mons))
        self.sel = self.main - 1
        self.sel = max(0, min(self.sel, len(self.mons) - 1))
        self._thumb_geo = []     # (x, y, w, h) per monitor, computed at draw
        # commit snapshots (ESC-cancel restore point + change detection)
        self._saved = (tuple(self.enabled), self.main, self.sync)
        self.phase = "grid"      # "grid" | "confirm"
        self._status = None      # supervisor display_status snapshot
        self._status_at = 0.0
        self._marker_row = 0     # set by _compute_thumbs at draw time
        self._marker_y = 0.0
        # SYNC GRADIENT (dan, 2026-12-16): a random Dazzle-like hue
        # base picked at menu open; enabled thumbnails render a slow
        # horizontal gradient inside the box. Sync ON: all monitors
        # share the palette and animate IN PHASE (they will show the
        # same scene). Sync OFF: each monitor gets its own hue offset
        # (they will diverge). Disabled: near-black square, no paint.
        _h = random.random()
        self._grad_base = _h                     # shared hue base
        self._phase0 = time.monotonic()          # animation epoch
        # per-monitor autorandom opt-out state (menu A key). Seeded
        # from the supervisor's live set when one exists.
        sup = getattr(app, "supervisor", None)
        self._auto_out = set(sup.display_auto_out()) \
            if sup is not None else set()

    def _refresh_status(self):
        """Poll the supervisor's per-display liveness/scene snapshot at
        ~1 Hz while the menu is open (monitor-menu wiring, 2026-12-16).
        Absent supervisor -> None -> thumbnails show no live markers."""
        if time.monotonic() - self._status_at < 1.0:
            return
        self._status_at = time.monotonic()
        sup = getattr(self.app, "supervisor", None)
        try:
            self._status = sup.display_status() if sup is not None else None
        except Exception:
            self._status = None

    def _scene_basename(self):
        """Basename of the master's current scene — the payload the
        'send scene to monitor' op needs (children match by basename)."""
        return os.path.basename(str(getattr(self.app, "current_path", "")
                                    or "")) or None

    # ---------- input ----------

    def _changed(self):
        return (tuple(self.enabled), self.main, self.sync) != self._saved

    def on_key(self, symbol, modifiers=0):
        n = len(self.mons)

        # ---- confirm sub-state: ENTER/M applies, ESC returns to grid ----
        if self.phase == "confirm":
            if symbol in (K.ENTER, K.NUM_ENTER, K.M):
                self._apply()
            elif symbol == K.ESCAPE:
                self.phase = "grid"
            return True    # swallow everything while confirming

        if symbol in (K.LEFT, K.UP):
            self.sel = (self.sel - 1) % n
        elif symbol in (K.RIGHT, K.DOWN):
            self.sel = (self.sel + 1) % n
        elif symbol == K.SPACE:
            if self.enabled[self.sel]:
                if self.sel + 1 == self.main:
                    # MAIN GUARD: main is on by definition.
                    self.app.preset_toast(
                        "MAIN MONITOR STAYS ON (SHIFT TO REDESIGNATE)",
                        force=True)
                elif sum(self.enabled) > 1:      # never deselect all
                    self.enabled[self.sel] = False
                else:
                    # LAST-MONITOR GUARD: warn, refuse the change.
                    self.app.preset_toast(
                        "AT LEAST 1 MONITOR MUST BE SELECTED!",
                        force=True)
            else:
                self.enabled[self.sel] = True
        elif symbol in (K.LSHIFT, K.RSHIFT):
            # DESIGNATE MAIN: the selected monitor becomes the main —
            # it is forced on and will host a window after confirm
            # (either the interactive master or a spawned child).
            # LIVE INDICATION ONLY (user decision, 2026-12-16): relay
            # the designation to the supervisor immediately so a child
            # already running on that monitor draws the edge border;
            # no window moves until confirm.
            if self.sel + 1 != self.main:
                self.main = self.sel + 1
                self.enabled[self.sel] = True
                sup = self._sup()
                if sup is not None:
                    try:
                        sup.set_main_ordinal(self.main)
                    except Exception:
                        pass
        elif symbol == K.S:
            self.sync = not self.sync
        elif symbol == K.O:
            # MASTER AUTORANDOM MASTER-SWITCH (dan, 2026-12-16):
            # toggle the whole grid's autorandom from the menu — same
            # funnel as the A keybind.
            self.app.auto_set("scenes")
        elif symbol == K.W:
            # MOVE MASTER WINDOW (monitor-menu wiring, 2026-12-16):
            # reposition the interactive window onto the selected
            # monitor. Windows: manual style-safe jump via win32;
            # elsewhere: pyglet set_location to the screen origin.
            self._move_master(self.sel + 1)
        elif symbol == K.C:
            # SEND SCENE (monitor-menu wiring): the selected monitor
            # plays the master's CURRENT scene (an override — it stops
            # following the sync feed until X). Master ordinal is
            # skipped: the master window IS its display.
            if self.sel + 1 == self.main:
                self.app.preset_toast(
                    "MONITOR %d IS THE MASTER WINDOW" % (self.sel + 1),
                    force=True)
            else:
                self._send_scene(self.sel + 1, self._scene_basename())
        elif symbol == K.X:
            # CLEAR OVERRIDE: the selected monitor rejoins scene sync.
            self._send_scene(self.sel + 1, None)
        elif symbol == K.A:
            # PER-MONITOR AUTORANDOM (dan, 2026-12-16): opt the
            # selected monitor out of / back into coordinated
            # auto-hops. Opting out pins it to its current scene.
            self._send_auto(self.sel + 1,
                            (self.sel + 1) not in self._auto_out)
        elif symbol in (K.ENTER, K.NUM_ENTER, K.M):
            if self._changed():
                self.phase = "confirm"   # two-step commit
            else:
                self._close_quiet()      # nothing changed: just close
        elif symbol == K.ESCAPE:
            # ESC = cancel: close WITHOUT saving — matches the
            # editor/scene-list convention. Restore in-memory state so
            # a later reopen starts from the last saved configuration.
            self.enabled = list(self._saved[0])
            self.main = self._saved[1]
            self.sync = self._saved[2]
            self.app.monitor_menu = None
        return True    # swallow everything while the menu is up

    def _apply(self):
        """Second ENTER (or M) on the confirm prompt: persist + close."""
        self.app.settings["monitors"] = [
            {"enabled": bool(e), "main": (i + 1 == self.main)}
            for i, e in enumerate(self.enabled)]
        self.app.settings["sync_scenes"] = bool(self.sync)
        self.app.persist_state()
        self._saved = (tuple(self.enabled), self.main, self.sync)
        self.phase = "grid"
        self.app.monitor_menu = None
        self._announce()
        # LIVE APPLY (dan, 2026-12-15): confirming the menu is when
        # the config takes effect — spawn/stop display children now.
        # Failures are PRINTED, never silent (silent swallow cost us a
        # debug round: no [grid]/[monapply] lines, no children, no clue).
        try:
            from .monapply import apply_confirmed
            apply_confirmed(self.app, self.app.settings["monitors"],
                            bool(self.sync))
            # relay the S toggle to an in-process supervisor that
            # existed BEFORE this confirm (apply_confirmed promotes a
            # new one with settings already saved, but a pre-existing
            # supervisor learned sync only at its own startup)
            sup = getattr(self.app, "supervisor", None)
            if sup is not None:
                try:
                    sup.set_sync_scenes(bool(self.sync))
                except Exception:
                    pass
        except Exception as e:
            import traceback
            print("[monapply] LIVE APPLY FAILED:", e, flush=True)
            traceback.print_exc()
        self.app.preset_toast("MONITORS SAVED")

    def _announce(self):
        """Short colored console confirmation of the committed monitor
        layout (dan, 2026-12-15). Best-effort ANSI: swallowed entirely
        on consoles without a tty (frozen app logs, redirected pipes)."""
        import sys as _sys
        if not _sys.stdout.isatty():
            return
        C, D, R = "\033[38;5;214m", "\033[2m", "\033[0m"   # amber, dim, reset
        names = []
        for i, (o, name, _w, _h) in enumerate(self.mons):
            if not self.enabled[i]:
                names.append("%d:off" % o)
            elif o == self.main:
                names.append("%d:MAIN" % o)
            else:
                names.append("%d:on" % o)
        line = ("%s[monitors]%s %s%s  sync-scenes:%s"
                % (C, R,
                   C + ", ".join(names) + R,
                   D,
                   "on" if self.sync else "off"))
        try:
            print(line)
        except Exception:
            pass

    def _close_quiet(self):
        self.app.monitor_menu = None

    # ---------- live actions (monitor-menu wiring, 2026-12-16) -------

    def _sup(self):
        return getattr(self.app, "supervisor", None)

    def _move_master(self, ordinal):
        """Jump the interactive window to the selected monitor."""
        try:
            from .windowing import move_master_to_monitor
            ok = move_master_to_monitor(self.app, ordinal)
        except Exception as e:
            print("[monmenu] move failed: %s" % e, flush=True)
            ok = False
        self.app.preset_toast(
            "MASTER -> MONITOR %d" % ordinal if ok else
            "MOVE FAILED (SEE CONSOLE)", force=not ok)

    def _send_scene(self, ordinal, scene_basename):
        """Assign/clear one monitor's scene override via the supervisor
        (in-process or over IPC). Requires only a running supervisor."""
        sup = self._sup()
        if sup is not None:
            try:
                sup.set_display_scene(ordinal, scene_basename)
            except Exception as e:
                print("[monmenu] set_display_scene failed: %s" % e,
                      flush=True)
            return
        # remote-supervisor topology: send upstream over the channel
        try:
            from .roles import channel_port
            port = channel_port()
            if port:
                from .ipc import Client
                c = Client(port=port)
                c.connect(timeout=1.0)
                if c.connected:
                    c.send({"t": "cmd", "op": "set_display_scene",
                            "display": ordinal,
                            "scene": scene_basename})
                    return
        except Exception as e:
            print("[monmenu] set_display_scene send failed: %s" % e,
                  flush=True)
        self.app.preset_toast(
            "NO SUPERVISOR RUNNING (CONFIRM LAYOUT FIRST)", force=True)

    def _send_auto(self, ordinal, on):
        """Opt one monitor into / out of coordinated autorandom hops
        (in-process supervisor or IPC relay). Mirrors _send_scene."""
        if on:
            self._auto_out.discard(ordinal)
        else:
            self._auto_out.add(ordinal)
        sup = self._sup()
        if sup is not None:
            try:
                sup.set_display_auto(ordinal, on)
            except Exception as e:
                print("[monmenu] set_display_auto failed: %s" % e,
                      flush=True)
            return
        try:
            from .roles import channel_port
            port = channel_port()
            if port:
                from .ipc import Client
                c = Client(port=port)
                c.connect(timeout=1.0)
                if c.connected:
                    c.send({"t": "cmd", "op": "set_display_auto",
                            "display": ordinal, "on": bool(on)})
        except Exception as e:
            print("[monmenu] set_display_auto send failed: %s" % e,
                  flush=True)

    # ---------- draw ----------

    def _compute_thumbs(self, L, cw, ch):
        """Aspect-true, relatively-sized thumbnails in one row INSIDE
        THE UPPER PART of the padded content area (menu re-layout,
        2026-12-16: all text/options moved UNDERNEATH the strip, so the
        boxes anchor to the top and the lower half holds rows of text).
        Area proportional to pixel count."""
        n = len(self.mons)
        if not n:
            self._thumb_geo = []
            return
        px_areas = [w * h for (_o, _n, w, h) in self.mons]
        ref = px_areas[0]
        gap = GAP_FRAC * L["cwidth"]
        # BOTTOM-ANCHORED LAYOUT (fix 2026-12-16 #3): rows are pinned
        # from the TRUE bottom of the padded area (L["cbot"]), not a
        # computed row index — the text block is flush with the padding
        # and the strip budget is whatever remains above the markers.
        # Order bottom-up: footer lines (wrapped) -> markers row ->
        # strip. Markers and footer are SEPARATE rows (the 15:54 shot
        # showed them sharing one row and colliding).
        total_rows = max(1, int(L["cheight"] / L["ch"]))
        cw = L["cw"]
        ncols = max(20, int(L["cwidth"] / cw))
        # footer: wrapped lines, bottom-most drawn at the very last row
        if self.phase == "confirm":
            foot_lines = ["APPLY NEW MONITOR LAYOUT? WINDOWS WILL RESPAWN.",
                          "enter: apply   esc: back to grid"]
        else:
            foot_lines = self._wrap(
                "arrows: select   space: on/off   shift: set main",
                ncols) + self._wrap(
                "w: move master here   c: send current scene   "
                "x: clear scene override", ncols) + self._wrap(
                "a: auto-random for this screen: %s   "
                "o: autorandom master: %s"
                % ("ON" if (self.sel + 1) not in self._auto_out
                   else "OFF",
                   getattr(self.app, "auto_mode", "off").upper()),
                ncols) + self._wrap(
                "s: sync-scenes: %s   enter: save   esc: cancel"
                % ("ON" if self.sync else "OFF"), ncols)
        # row indices (0 = top of content): footer occupies the LAST
        # len(foot_lines) rows, flush against the padded bottom.
        n_foot = len(foot_lines)
        foot_first_row = total_rows - n_foot
        # markers row: one row above the footer block
        marker_row = foot_first_row - 2
        self._marker_row = marker_row
        self._foot_rows = (foot_first_row, foot_lines)
        marker_y = L["row_y"](marker_row)
        self._marker_y = marker_y           # shared marker baseline y
        strip_top = L["row_y"](1) - L["ch"] * 0.9
        strip_bottom = marker_y + L["ch"] * 1.3
        budget = max(L["ch"] * 3, strip_top - strip_bottom)
        aspects = [w / float(h) for (_o, _n, w, h) in self.mons]
        k_w = (L["cwidth"] - gap * max(0, n - 1)) / (
            sum(a * (pa / ref) ** 0.5 for a, pa in zip(aspects, px_areas)))
        k_h = budget / max((pa / ref) ** 0.5
                           for pa in px_areas)
        k = min(k_w, k_h)
        geo = []
        total_w = 0.0
        for a, pa in zip(aspects, px_areas):
            h = k * (pa / ref) ** 0.5
            w = h * a
            geo.append([0.0, 0.0, w, h])
            total_w += w
        total_w += gap * max(0, n - 1)
        x = L["ccenter"] - total_w * 0.5
        for g in geo:
            g[0] = x
            # vertically CENTER each box in the strip region so the
            # row reads as one band regardless of size differences
            g[1] = strip_bottom + (budget - g[3]) * 0.5
            x += g[2] + gap
        self._thumb_geo = [tuple(g) for g in geo]

    # ---------- draw helpers ----------

    @staticmethod
    def _wrap(text, ncols):
        """Greedy word-wrap to `ncols` character columns."""
        out, line = [], ""
        for word in text.split():
            cand = (line + " " + word).strip()
            if len(cand) > ncols and line:
                out.append(line)
                line = word
            else:
                line = cand
        if line:
            out.append(line)
        return out or [""]

    # ---- sync gradient (dan, 2026-12-16) ----
    # A Dazzle-flavored two-stop hue gradient drawn as N stacked
    # horizontal bands inside a thumbnail. Slow drift via t.

    _GRAD_BANDS = 6          # vertical bands per thumbnail
    _GRAD_DRIFT_HZ = 1.0 / 24.0   # full hue cycle in ~24s — slow

    def _grad_color(self, frac, t, hue_offset):
        """Band color at vertical fraction `frac` (0=top .. 1=bottom),
        drifting hue, Dazzle-like saturation/value curve."""
        from .editor_theme import hsv_to_rgb
        hue = (self._grad_base + hue_offset
               + frac * 0.18 + t * self._GRAD_DRIFT_HZ) % 1.0
        # deep-purple-ish shadows -> bright tops: value follows 1-frac
        r, g, b = hsv_to_rgb(hue, 0.55 + 0.25 * frac,
                             0.35 + 0.55 * (1.0 - frac))
        return (r, g, b, 235)

    def _draw_gradient(self, tx, ty, tw, th, t, hue_offset):
        """Paint the animated gradient inside the box rect. Bands are
        plain rectangles — flat, cheap, and consistent with the menu's
        solid-color language."""
        n = self._GRAD_BANDS
        bh = th / n
        for i in range(n):
            frac = (i + 0.5) / n
            col = self._grad_color(frac, t, hue_offset)
            pyglet.shapes.Rectangle(tx, ty + th - (i + 1) * bh,
                                    tw, bh, col).draw()

    def _thumb_hue_offset(self, i):
        """Per-monitor hue offset: 0 for all when synced (they animate
        identically), a spread when unsynced (each diverges)."""
        if self.sync:
            return 0.0
        return [0.0, 0.13, 0.29, 0.47, 0.61, 0.73][i % 6]

    @staticmethod
    def _frame(x, y, w, h, t, color):
        """Rectangle outline of thickness `t` px as four filled strips."""
        for bx, by, bw, bh in (
                (x, y, w, t), (x, y + h - t, w, t),
                (x, y, t, h), (x + w - t, y, t, h)):
            pyglet.shapes.Rectangle(bx, by, bw, bh, color).draw()

    def draw(self):
        app = self.app
        w, h = app.win.get_framebuffer_size()
        now = time.monotonic()
        L = self.panel.layout(self._rows_needed())
        self._compute_thumbs(L, L["cw"], L["ch"])

        pyglet.shapes.Rectangle(0, 0, w, h, (0, 0, 0, 230)).draw()
        # MAIN-SCREEN EDGE BORDER (dan, 2026-12-16): when THIS window
        # sits on the designated MAIN monitor, a bright white frame
        # around the whole screen edge makes the main display obvious
        # even though the panel is small relative to a real monitor.
        if current_monitor_ordinal(app) == self.main:
            et = 6
            for bx, by, bw, bh in (
                    (0, 0, w, et), (0, h - et, w, et),
                    (0, 0, et, h), (w - et, 0, et, h)):
                pyglet.shapes.Rectangle(
                    bx, by, bw, bh, (255, 255, 255, 230)).draw()
        self.panel.draw_panel(L, now)

        self.panel.put_centered(L, 0, "connected monitors", COL_TEXT)

        # selected-monitor info line (what the highlight is sitting on
        # + its live state — the only text ABOVE the strip)
        self._refresh_status()
        sel_o = self.sel + 1
        st = self._sel_status(sel_o)
        if sel_o == self.main:
            info = "monitor %d — master window here" % sel_o
        elif st is None:
            info = "monitor %d — no supervisor running" % sel_o
        else:
            alive, scene = st
            if alive:
                info = "monitor %d — live%s" % (
                    sel_o, " — scene: %s" % scene if scene else
                    " — synced")
            else:
                info = ("monitor %d — child not running%s"
                        % (sel_o, " (disabled)" if not self.enabled[sel_o - 1]
                           else ""))
        self.panel.put_centered(L, 1, info, COL_TEXT)

        # ---- thumbnails: PURE VISUALS, no text inside -------------
        #   selected  : thick pulsing WHITE halo (3px outer)
        #   on        : 2px bright amber border + ANIMATED GRADIENT
        #               (shared palette, in-phase when synced; per-
        #               monitor hues when unsynced)
        #   main      : DOUBLE border (3px white outer + 1px amber in)
        #   off       : 1px dim border, near-black fill (NO gradient)
        # All labels/key hints live UNDER the strip (rows below).
        cur_ord = current_monitor_ordinal(app)
        gt = time.monotonic() - self._phase0    # gradient epoch
        for i, ((o, name, mw, mh), (tx, ty, tw, th)) in enumerate(
                zip(self.mons, self._thumb_geo)):
            on = self.enabled[i]
            if on:
                # gradient replaces the flat fill for active monitors;
                # the phase is SHARED (same gt for every box) so synced
                # monitors animate in lockstep — that IS the indicator
                self._draw_gradient(tx, ty, tw, th, gt,
                                    self._thumb_hue_offset(i))
            else:
                fill = (8, 8, 12, 200)
                pyglet.shapes.Rectangle(tx, ty, tw, th, fill).draw()
            if i == self.sel:
                # SELECTION HALO: strong white, pulsing brightness,
                # drawn OUTSIDE the resting borders so it never masks
                # the enabled/main affordance it surrounds.
                pulse = 0.55 + 0.45 * (0.5 + 0.5 * math.sin(now * 5.0))
                sel_col = (int(255 * pulse), int(255 * pulse),
                           int(255 * pulse), 255)
                bt = 3
                self._frame(tx - bt, ty - bt, tw + 2 * bt, th + 2 * bt,
                            bt, sel_col)
            if on and o == self.main:
                # PRIMARY: TRIPLE border with a slow pulse (user,
                # 2026-12-16) — white outer ring breathing, solid white
                # mid, amber inner. Reads as 'main' even next to a
                # selection halo.
                mp = 0.55 + 0.45 * (0.5 + 0.5 * math.sin(now * 2.0))
                self._frame(tx - 4, ty - 4, tw + 8, th + 8, 3,
                            (int(255 * mp), int(255 * mp),
                             int(255 * mp), 255))
                self._frame(tx - 1, ty - 1, tw + 2, th + 2, 3,
                            BORDER_SEL)
                self._frame(tx, ty, tw, th, 1, BORDER_ON)
            elif on:
                # ENABLED: solid bright amber, thicker than before
                self._frame(tx, ty, tw, th, 2, BORDER_ON)
            else:
                # DISABLED: faint
                self._frame(tx, ty, tw, th, 1, BORDER_OFF)

            # labels UNDER the box: ordinal + markers, colored to
            # reinforce state (amber = on, dim = off)
            stars = ""
            if on:
                stars += "*"
            if o == cur_ord:
                stars += "\u25b2"    # this window is here
            if o == self.main:
                stars += "M"
            label = "%d%s" % (o, stars)
            lab = self.panel.lab(label, L["fs"])
            lab.x = tx + tw * 0.5 - len(label) * L["cw"] * 0.5 \
                + self.panel._pad
            lab.y = self._marker_y
            lab.color = tuple(COL_YELLOW if on else COL_DIM)
            lab.draw()

        # ---- footer: wrapped lines, flush with the padded bottom ---
        # (indices/lines computed in _compute_thumbs; drawn here)
        foot_first_row, foot_lines = self._foot_rows
        for j, txt in enumerate(foot_lines):
            self.panel.put_centered(
                L, foot_first_row + j, txt,
                COL_YELLOW if (self.phase == "confirm" and j == 0)
                else COL_DIM)

    def _sel_status(self, ordinal):
        """(alive, scene_or_None) for the selected ordinal from the
        latest supervisor snapshot; None when there is no snapshot."""
        if not self._status:
            return None
        for o, alive, scene in self._status:
            if o == ordinal:
                return (bool(alive), scene)
        return None

    def _rows_needed(self):
        # title + info (2 rows) + strip region (~STRIP_CELLS) +
        # marker row + spacer + wrapped footer (up to 4 lines).
        # The footer wraps dynamically, so budget generously; the
        # layout itself pins rows from the true padded bottom.
        return 2 + STRIP_CELLS + 1 + 1 + 4
