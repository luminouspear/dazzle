# dazzle/editor_grid.py
# Graphical subsystem: the character Grid, label factory, banner
# font probe, and the animated ONE-CELL frame.
# All functions take the EditorUI instance explicitly.
#
# FRAME CONTRACT: the frame is PIXEL rectangles, exactly one cell
# thick, centered on the perimeter's center lines. Brightness rides
# in alpha per cell (pooled rects), so the themed animation
# (editor_theme.BORDERS) plays as light flowing around the frame —
# no glyph-based border, so no ink-advance bleed and no doubled
# vertical edges.

import time
import pyglet

from .editor_theme import (BORDERS, BORDER_SWITCH_SECS,
                           accent_color)

MONO = "Spline Sans Mono"

# Fonts to try for the banner, in order. Must cover the box-drawing
# set at ONE uniform advance.
BANNER_FONT_CANDIDATES = [
    "Cascadia Mono", "Cascadia Code", "Consolas", "Menlo",
    "DejaVu Sans Mono", "Noto Sans Mono", "Liberation Mono",
    "Courier New",
]

_BANNER_FONT_CACHE = {"name": None, "tried": False}


def resolve_banner_font():
    """First candidate font that renders the box-drawing set at the
    SAME advance as '█'. Probed once per process; needs a GL ctx."""
    if _BANNER_FONT_CACHE["tried"]:
        return _BANNER_FONT_CACHE["name"]
    _BANNER_FONT_CACHE["tried"] = True
    n = 40
    probe = ("█╗═╚╔╝║" * 8)[:n]
    for name in BANNER_FONT_CANDIDATES:
        try:
            a = pyglet.text.Label("█" * n, font_size=24,
                                  font_name=name, dpi=96)
            b = pyglet.text.Label(probe, font_size=24,
                                  font_name=name, dpi=96)
            if a.width and b.width \
                    and abs(a.width - b.width) < 0.5:
                _BANNER_FONT_CACHE["name"] = name
                return name
        except Exception:
            continue
    return None


def short(s, n):
    s = str(s)
    return s if len(s) <= n else s[:n - 3] + "..."


def make_label(text, fs, x, y, color, anchor_y="center", bold=False,
               font_name=None):
    kw = dict(font_size=fs, x=x, y=y, color=color,
              anchor_x="left", anchor_y=anchor_y,
              dpi=96, font_name=font_name or MONO)
    if bold:
        try:
            return pyglet.text.Label(text, weight="bold", **kw)
        except TypeError:
            return pyglet.text.Label(text, bold=True, **kw)
    return pyglet.text.Label(text, **kw)


class Grid:
    """chars[r][c] + colors[r][c]; painted as same-color runs."""

    def __init__(self, cols, rows):
        self.cols = cols
        self.rows = rows
        self.chars = [[" "] * cols for _ in range(rows)]
        self.colors = [[TEXT_DIM_COL] * cols for _ in range(rows)]

    def put(self, c, r, text, color):
        if r < 0 or r >= self.rows:
            return
        for i, ch in enumerate(text):
            if c + i < 0 or c + i >= self.cols:
                continue
            self.chars[r][c + i] = ch
            self.colors[r][c + i] = color

    def meter_track(self, c, r, width):
        """Brackets + BLANK track. No filler glyphs at all."""
        self.put(c, r, "[", TEXT_MONO_COL)
        self.put(c + 1 + width, r, "]", TEXT_MONO_COL)


# colors imported from constants at module level (below)
from .constants import TEXT_DIM as TEXT_DIM_COL, \
    TEXT_MONO as TEXT_MONO_COL, FRAME_COL


def draw_frame(ui, t, col):
    """ONE-CELL animated frame: one pooled rectangle per perimeter
    cell, centered on the cell, alpha carrying the themed animation.
    Pool size tracks geometry only, so no per-frame allocations."""
    if ui._perim is None or ui._frame_px is None:
        return
    _left, _right, _top, _bot = ui._frame_px
    c0, c1, r0, r1 = ui._perim
    cw, ch = ui._cw(), ui._ch()
    style = BORDERS[ui._border_idx % len(BORDERS)]
    lvl_fn = style[1]
    seed = ui._border_seed

    cells = []
    per = 2 * (c1 - c0 + 1) + 2 * (r1 - r0 + 1) - 4
    n = 0
    for c in range(c0, c1 + 1):                    # top L->R
        x = ui._origin_x + (c + 0.5) * cw
        cells.append((x, _top, n / float(per))); n += 1
    for r in range(r0 + 1, r1 + 1):                # right T->B
        y = ui._px(c1, r)[1]
        cells.append((_right, y, n / float(per))); n += 1
    for c in range(c1 - 1, c0 - 1, -1):            # bottom R->L
        x = ui._origin_x + (c + 0.5) * cw
        cells.append((x, _bot, n / float(per))); n += 1
    for r in range(r1 - 1, r0, -1):                # left B->T
        y = ui._px(c0, r)[1]
        cells.append((_left, y, n / float(per))); n += 1

    pool = getattr(ui, "_frame_pool", None) or []
    if len(pool) != len(cells):
        for rect in pool:
            rect.delete()
        pool = [pyglet.shapes.Rectangle(0, 0, cw, ch, col)
                for _ in range(len(cells))]
        ui._frame_pool = pool

    for k, (x, y, s) in enumerate(cells):
        lvl = max(0.15, min(1.0, lvl_fn(s, t, seed)))
        rect = pool[k]
        rect.x = x - cw / 2.0
        rect.y = y - ch / 2.0
        rect.width = cw
        rect.height = ch
        rect.color = (col[0], col[1], col[2], int(col[3] * lvl))
        rect.draw()


def ensure_banner_labels(ui):
    """Create/refresh the six banner labels in the probed font.
    Auto-shrinks the banner font until the art fits the panel's
    inner width, so it can never overrun the frame."""
    if ui._banner_pos is None:
        return
    bc, br = ui._banner_pos
    fs = ui._fs()
    fname = resolve_banner_font()
    key = (fs, fname)
    if key != ui._banner_key:
        for lab in ui._banner_labels:
            lab.delete()
        ui._banner_labels = []
        ui._banner_key = key
        if fname is None:
            for i, line in enumerate(BANNER):
                ui.grid.put(bc, br + i, line, FRAME_COL)
            return
        c0, c1, _it, _ib = ui._inner
        avail_px = (c1 - c0) * ui._cw()
        bfs = fs
        for _ in range(12):
            probe = make_label(BANNER[0], bfs, -8000, -8000,
                               (0, 0, 0, 0), font_name=fname)
            probe.draw()
            pw = probe.width
            probe.delete()
            if not pw or pw <= avail_px:
                break
            bfs = max(6, int(bfs * avail_px / (pw * 1.02)))
        ch = ui._ch() * (bfs / float(fs)) if bfs != fs else ui._ch()
        x = ui._origin_x + (c0 + 0.5) * ui._cw()
        _, y = ui._px(bc, br)
        for i, line in enumerate(BANNER):
            ui._banner_labels.append(
                make_label(line, bfs, x, y - i * ch,
                           (255, 255, 255, 255),
                           font_name=fname))
    # strip any stale grid fallback now that real labels exist
    if fname is not None:
        for i in range(len(BANNER)):
            row = ui.grid.chars[br + i] if br + i \
                < len(ui.grid.chars) else None
            if row is None:
                continue
            for cc in range(bc, min(bc + len(BANNER[0]),
                                    ui.grid.cols)):
                row[cc] = " "
