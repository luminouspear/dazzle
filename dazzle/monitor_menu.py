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
GRID_AREA_FRAC = 0.55   # thumbnail strip height as fraction of content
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
            # it is forced on and will host the interactive window +
            # primary render when settings are confirmed.
            if self.sel + 1 != self.main:
                self.main = self.sel + 1
                self.enabled[self.sel] = True
        elif symbol == K.S:
            self.sync = not self.sync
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
        try:
            from .monapply import apply_confirmed
            apply_confirmed(app, self.app.settings["monitors"],
                            bool(self.sync))
        except Exception:
            pass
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

    # ---------- draw ----------

    def _compute_thumbs(self, L, cw, ch):
        """Aspect-true, relatively-sized thumbnails in one row inside
        the padded content area. Area proportional to pixel count."""
        n = len(self.mons)
        if not n:
            self._thumb_geo = []
            return
        px_areas = [w * h for (_o, _n, w, h) in self.mons]
        ref = px_areas[0]
        # base height so the row fits: total width dominates
        gap = GAP_FRAC * L["cwidth"]
        # try largest height that fits both width and area budget
        strip_max = GRID_AREA_FRAC * L["cheight"]
        # heights from sqrt(area) scaling: h_i = k * sqrt(area_i)
        # width_i = h_i * aspect_i; solve k so sum(widths)+gaps fits
        aspects = [w / float(h) for (_o, _n, w, h) in self.mons]
        k_w = (L["cwidth"] - gap * max(0, n - 1)) / (
            sum(a * (pa / ref) ** 0.5 for a, pa in zip(aspects, px_areas)))
        k_h = strip_max / max((pa / ref) ** 0.5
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
        cy = (L["ctop"] + L["cbot"]) * 0.5
        for g in geo:
            g[0] = x
            g[1] = cy - g[3] * 0.5
            x += g[2] + gap
        self._thumb_geo = [tuple(g) for g in geo]

    # ---------- draw helpers ----------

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
        self.panel.draw_panel(L, now)

        self.panel.put_centered(L, 0, "connected monitors", COL_TEXT)

        # legend (explains the markers)
        self.panel.put_centered(
            L, 1, "* enabled   M main   ! this window   "
                  "S sync-scenes: %s" % ("ON" if self.sync else "OFF"),
            COL_DIM)

        # thumbnails
        cur_ord = current_monitor_ordinal(app)
        for i, ((o, name, mw, mh), (tx, ty, tw, th)) in enumerate(
                zip(self.mons, self._thumb_geo)):
            on = self.enabled[i]
            fill = FILL if on else (8, 8, 12, 200)
            pyglet.shapes.Rectangle(tx, ty, tw, th, fill).draw()
            if i == self.sel:
                # SELECTED: strong yellow, pulsing brightness, thicker
                # frame than the resting 1px — unmistakable affordance.
                pulse = 0.55 + 0.45 * (0.5 + 0.5 * math.sin(now * 5.0))
                sel_col = (int(255 * pulse), int(230 * pulse),
                           int(60 * pulse), 255)
                bt = 2   # border thickness px for selection
                self._frame(tx - bt, ty - bt, tw + 2 * bt, th + 2 * bt,
                            bt, sel_col)
                # inner resting border so the outline reads as doubled
                self._frame(tx, ty, tw, th, 1, BORDER_ON if on
                            else BORDER_OFF)
            else:
                col = BORDER_MAIN if (on and o == self.main) else \
                    (BORDER_ON if on else BORDER_OFF)
                self._frame(tx, ty, tw, th, 1, col)
            # label markers: '*' enabled, '!' this window's monitor,
            # 'M' designated main (e.g. "2M*!" = main, enabled, here).
            stars = ""
            if on:
                stars += "*"
            if o == cur_ord:
                stars += "!"
            if o == self.main:
                stars += "M"
            label = "%d%s" % (o, stars)
            lab = self.panel.lab(label, L["fs"])
            lab.x = tx + tw * 0.5 - len(label) * L["cw"] * 0.5 \
                + self.panel._pad
            lab.y = ty + th * 0.5 - L["ch"] * 0.3
            lab.color = tuple(COL_YELLOW if on else COL_DIM)
            lab.draw()

        # footer hints (row indices from top of padded content)
        foot = 1
        if self.phase == "confirm":
            self.panel.put_centered(
                L, foot + 2,
                "APPLY NEW MONITOR LAYOUT? WINDOWS WILL RESPAWN.",
                COL_YELLOW)
            self.panel.put_centered(
                L, foot + 3,
                "enter: apply   esc: back to grid",
                COL_DIM)
        else:
            self.panel.put_centered(
                L, foot + 2,
                "arrows: select   space: on/off   shift: set main   "
                "s: sync   enter: save   esc: cancel",
                COL_DIM)

    def _rows_needed(self):
        # heading + legend + thumbnail strip (fixed cell budget) + gap
        # + footer (2 rows when confirming)
        return 4 + int(GRID_AREA_FRAC * BOX_ROWS_MIN) + 3
