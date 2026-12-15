# dazzle/monitor_menu.py
#
# The M-key monitor grid modal — the friendly face of multi-monitor.
# Replaces the old mirror-window toggle binding (windowing.toggle_mirror
# stays available programmatically but is no longer M).
#
# Visual contract (dan, 2026-12):
#   - dark rectangle per connected monitor, 1px yellow border, aspect
#     ratio true, areas RELATIVE to each other (a 4K screen draws
#     bigger than a 1080p next to it), laid out in a row
#   - yellow monitor number inside each; current window's monitor gets
#     an asterisk; selected-for-edit monitor gets a brighter border
#   - enumeration: Win32 ordinals on Windows (the same numbering the
#     multiprocess supervisor spawns against); pyglet screens elsewhere
#
# Keys: arrows move selection, SPACE toggles on/off (cannot turn the
# last enabled monitor off), ENTER / M / ESC save + close. Saves an
# ordered "monitors" list into settings.json: [True/False per ordinal].
# Proof-of-concept milestone: list + toggle + persist only; spawning/
# killing the display children per monitor comes with the supervisor
# integration.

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


def load_enabled(settings, count):
    """'monitors' setting -> list[bool] length `count`. Missing/short
    entries default True (fresh installs: every monitor participates).
    Defensive clamp on length changes between sessions."""
    raw = settings.get("monitors")
    if not isinstance(raw, list) or count <= 0:
        return [True] * max(1, count)
    out = []
    for i in range(count):
        v = raw[i] if i < len(raw) else True
        out.append(bool(v))
    if not any(out):
        out = [True] * count   # never boot into a no-display config
    return out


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
        self.enabled = load_enabled(app.settings, len(self.mons))
        self.sel = current_monitor_ordinal(app) - 1
        self.sel = max(0, min(self.sel, len(self.mons) - 1))
        self._thumb_geo = []     # (x, y, w, h) per monitor, computed at draw
        self._enabled_saved = list(self.enabled)   # ESC-cancel restore point

    # ---------- input ----------

    def on_key(self, symbol, modifiers=0):
        n = len(self.mons)
        if symbol in (K.LEFT, K.UP):
            self.sel = (self.sel - 1) % n
        elif symbol in (K.RIGHT, K.DOWN):
            self.sel = (self.sel + 1) % n
        elif symbol == K.SPACE:
            if self.enabled[self.sel]:
                if sum(self.enabled) > 1:      # never deselect all
                    self.enabled[self.sel] = False
                else:
                    # LAST-MONITOR GUARD: warn, refuse the change.
                    self.app.preset_toast(
                        "AT LEAST 1 MONITOR MUST BE SELECTED!",
                        force=True)
            else:
                self.enabled[self.sel] = True
        elif symbol in (K.ENTER, K.NUM_ENTER, K.M):
            self.close()
        elif symbol == K.ESCAPE:
            # ESC = cancel: close WITHOUT saving — matches the
            # editor/scene-list convention (explicit save via ENTER/M
            # only). Restore in-memory enabled state so a later reopen
            # starts from the last saved configuration.
            self.enabled = list(self._enabled_saved)
            self.app.monitor_menu = None
        return True    # swallow everything while the menu is up

    def close(self):
        self.app.settings["monitors"] = [bool(v) for v in self.enabled]
        self.app.persist_state()
        self.app.monitor_menu = None
        self.app.preset_toast("MONITORS SAVED")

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

        # legend (explains the asterisks)
        self.panel.put_centered(L, 1, "* enabled   ** enabled + running",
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
                col = BORDER_ON if on else BORDER_OFF
                self._frame(tx, ty, tw, th, 1, col)
            # label: asterisks mark semantics — '*' after the number for
            # an ENABLED monitor (live in the grid config), and a
            # second '*' when this ordinal is the monitor the master
            # window currently runs on (e.g. "2*" enabled-and-running,
            # "1**" enabled running monitor, "3" disabled).
            stars = ""
            if on:
                stars += "*"
            if o == cur_ord:
                stars += "*"
            label = "%d%s" % (o, stars)
            lab = self.panel.lab(label, L["fs"])
            lab.x = tx + tw * 0.5 - len(label) * L["cw"] * 0.5 \
                + self.panel._pad
            lab.y = ty + th * 0.5 - L["ch"] * 0.3
            lab.color = tuple(COL_YELLOW if on else COL_DIM)
            lab.draw()

        # footer hints (row indices from top of padded content)
        foot = 1
        self.panel.put_centered(
            L, foot + 2,
            "arrows: select   space: on/off   enter: save   esc: cancel",
            COL_DIM)

    def _rows_needed(self):
        # heading + legend + thumbnail strip (fixed cell budget) + gap
        # + footer
        return 4 + int(GRID_AREA_FRAC * BOX_ROWS_MIN) + 2
