# dazzle/grid_modal.py
# Reusable character-grid modal panel — the framed box used by the
# first-launch welcome (dazzle/welcome.py) and available for any other
# full-window modal: a fixed-pixel composition of monospace cells with
# the menu's animated pixel frame, sized by columns and rows.
#
# USAGE
#   panel = GridPanel(app, box_cols=72, pad_x=8, pad_y=2, font_size=12)
#   L = panel.layout(content_rows)      # geometry for N content rows
#   panel.draw_panel(L, now)            # bg fill + animated pixel frame
#   panel.put(L, col, row, "text", color)
#   panel.put_runs(L, col, row, [(txt, emph), ...], base, emph)
#   panel.put_centered(L, row, "text", color, dx=0.0, dy=0.0)
#   hit_rect = panel.focus_band(L, row, "[ START ]")
#
# CONTRACT (matches the approved welcome look, v13):
#   - FIXED-PIXEL: identical rendering at every window size; resizing
#     only re-centers the panel, never scales it (font is font_size
#     points always, cell pitch constant, wall thickness constant).
#   - layout(content_rows) sizes the box to content_rows grid rows
#     PLUS 2*pad_y padding rows (symmetric top/bottom) plus one slack
#     row, never below box_rows_min, never above max_frac*window_h.
#   - Content anchors to the PADDED area: cx0/cwidth/ctop/cbot are
#     the padded content rect; row 0 == padded top edge; put/put_c
#     operate inside it, so pad changes shift composition symmetrically.
#   - The animated frame is stored RELATIVE to the box origin and
#     repositioned every frame — it rides with the window (resize/
#     move safe; the pre-13.1 stale-position bug can't recur here).
#   - Everything draws in the SHARED monospace font (Spline Sans Mono
#     via editor_grid.make_label); callers pass their own sizes only
#     for sub-views like ANSI logo art (see welcome.py).

import time
import random

import pyglet

from .editor_theme import BORDERS, BORDER_SWITCH_SECS, ROW_PITCH
from .editor_grid import make_label
from .menu import _brighten, SEG_LEN


def wrap_runs(parts, cols):
    """Wrap (text, emphasized) parts to `cols` cells, preserving per-run
    emphasis. Shared run-wrapper (welcome + disclaimer both use it).
    parts: flat sequence where odd indices are emphasized spans.
    Returns list of rows, each a list of (text, emphasized) runs."""
    rows = []
    cur = []          # runs on the current line
    cur_len = 0
    for text, emph in [(t, i % 2 == 1)
                       for i, t in enumerate(parts) if t]:
        words = text.split(" ")
        for wi, word in enumerate(words):
            piece = word if wi == 0 else " " + word
            if cur_len + len(piece) > cols and cur:
                rows.append(cur)
                cur = []
                cur_len = 0
                if wi != 0 and piece.startswith(" "):
                    piece = piece[1:]
            cur.append((piece, emph))
            cur_len += len(piece)
    if cur:
        rows.append(cur)
    return rows


class GridPanel:
    """Framed character-grid modal. See module docstring."""

    def __init__(self, app, box_cols, pad_x=2, pad_y=1, font_size=12,
                 box_rows_min=6, wall_base=None, max_frac=0.92,
                 bg_opacity=None):
        self.app = app
        self.box_cols = int(box_cols)
        self.pad_x = int(pad_x)
        self.pad_y = int(pad_y)
        self.font_size = int(font_size)
        self.box_rows_min = int(box_rows_min)
        self.wall_base_override = wall_base   # None -> editor.wall_base
        self.max_frac = float(max_frac)
        # bg_opacity: None -> honor editor_opacity setting (welcome
        # behavior); 0..255 -> fixed alpha for the panel fill.
        self.bg_opacity = bg_opacity
        # animated pixel frame state (menu-style BORDERS rotation)
        self._border_idx = 0
        self._border_switch = time.monotonic() + BORDER_SWITCH_SECS
        self._border_seed = random.randint(0, 999)
        # font metrics + shared label cache (keyed (text, fs))
        self._fs = None
        self._cw = None
        self._pad = 0.0
        self._labels = {}
        # wall segment pool (relative coords) + paint throttle
        self._wall_pool = []
        self._segs = []
        self._pool_key = None
        self._last_wall_paint = 0.0

    # ---------- font metrics (same probe as Menu._measure_font) ------
    def measure(self, fs=None):
        """Probe the REAL per-character advance + label pad at fs."""
        fs = self.font_size if fs is None else fs
        if self._cw is not None and self._fs == fs:
            return
        def probe(n):
            lab = None
            try:
                lab = make_label("M" * n, fs, -4000, -4000,
                                 (0, 0, 0, 0))
                lab.draw()
                return float(lab.width or 0)
            except Exception:
                return 0.0
            finally:
                if lab is not None:
                    try:
                        lab.delete()
                    except Exception:
                        pass
        w1, w2 = probe(100), probe(200)
        a = (w2 - w1) / 100.0
        if a <= 0:
            a = (w1 / 100.0) if w1 else 10.0
        self._cw = a
        self._pad = max(0.0, w1 - 100.0 * a)
        self._fs = fs

    def lab(self, text, fs=None):
        """Cached monospace label at fs (default: the panel font)."""
        fs = self.font_size if fs is None else fs
        key = (text, fs)
        lab = self._labels.get(key)
        if lab is None:
            lab = make_label(text, fs, 0, 0, (255, 255, 255, 255))
            self._labels[key] = lab
        return lab

    # ---------- layout -------------------------------------------------
    def layout(self, content_rows):
        """Geometry for `content_rows` grid rows of content. Returns a
        dict: box rect (left/bottom/pw/ph), wall px, cell metrics
        (ch/cw/fs), padded content area (cx0/cwidth/ctop/cbot/
        cheight/ccenter), first-content x0, row_y() mapper."""
        w, h = self.app.win.get_framebuffer_size()
        fs = self.font_size
        self.measure(fs)
        cw = self._cw
        # FIXED-PIXEL: cell height and wall are constants — identical
        # pixels at every window size.
        ch = fs * ROW_PITCH
        wall = max(2, int(getattr(
            self.app.editor, "wall_base", 14)
            if self.wall_base_override is None
            else self.wall_base_override))
        n_rows = max(content_rows + 2 * self.pad_y + 1,
                     self.box_rows_min)
        ph = int(n_rows * ch + 2 * wall)
        pw = int(self.box_cols * cw + 2 * wall)
        pw = min(pw, w - 2 * wall)
        left = (w - pw) // 2
        bottom = (h - ph) // 2
        # padded content area — everything anchors to THIS
        pad_px = self.pad_x * cw
        pad_ry = self.pad_y * ch
        cx0 = left + wall + pad_px
        cright = left + pw - wall - pad_px
        ctop = bottom + ph - wall - pad_ry
        cbot = bottom + wall + pad_ry
        cwidth = cright - cx0
        cheight = ctop - cbot
        def row_y(row):
            # rows run top->bottom INSIDE the padded area
            return ctop - (row + 0.5) * ch
        return {
            "left": left, "bottom": bottom, "pw": pw, "ph": ph,
            "wall": wall, "ch": ch, "fs": fs, "cw": cw,
            "n_rows": n_rows, "row_y": row_y,
            "cx0": cx0, "x0": cx0, "cwidth": cwidth,
            "ctop": ctop, "cbot": cbot, "cheight": cheight,
            "ccenter": cx0 + cwidth * 0.5,
        }

    # ---------- painting -------------------------------------------------
    def draw_panel(self, L, now):
        """Background fill + animated pixel frame for layout L."""
        app = self.app
        w, _h = app.win.get_framebuffer_size()
        if now >= self._border_switch:
            self._border_switch = now + BORDER_SWITCH_SECS
            self._border_idx = (self._border_idx + 1) % len(BORDERS)
            self._border_seed = random.randint(0, 999)
        try:
            if self.bg_opacity is not None:
                op = int(self.bg_opacity)
            else:
                op = int(255 * min(100.0, max(10.0, float(
                    app.settings.get("editor_opacity", 100.0))))
                    / 100.0)
        except Exception:
            op = 255
        bgc = tuple(app.editor.bg_color)[:3]
        pyglet.shapes.Rectangle(L["left"], L["bottom"],
                                L["pw"], L["ph"],
                                bgc + (op,)).draw()
        self._walls(L["left"], L["bottom"], L["pw"], L["ph"],
                    L["wall"], now)

    def _walls(self, left, bottom, pw, ph, wall, now):
        key = (int(pw), int(ph), int(wall))
        if key != self._pool_key:
            seg_len = max(8, int(SEG_LEN))
            # segments stored RELATIVE to the box origin; positions
            # re-applied every frame from the current origin so the
            # frame always rides with the re-centered box.
            segs = []

            def runs(ox0, oy0, sw, sh, s0, horiz):
                n = max(1, int((sw if horiz else sh) // seg_len))
                for i in range(n):
                    si = s0 + 0.25 * (i + 0.5) / n
                    if horiz:
                        segs.append((ox0 + i * (sw / n), oy0,
                                     sw / n, sh, si))
                    else:
                        segs.append((ox0, oy0 + i * (sh / n),
                                     sw, sh / n, si))

            runs(0, ph - wall, pw, wall, 0.00, True)
            runs(pw - wall, 0, wall, ph, 0.25, False)
            runs(0, 0, pw, wall, 0.50, True)
            runs(0, 0, wall, ph, 0.75, False)
            for rect in self._wall_pool:
                try:
                    rect.delete()
                except Exception:
                    pass
            self._wall_pool = [
                pyglet.shapes.Rectangle(x, y, sw, sh, (0, 0, 0))
                for (x, y, sw, sh, _s) in segs]
            self._segs = segs
            self._pool_key = key
        base = self.app.editor.wall_color
        if self._last_wall_paint + 0.033 <= now:
            self._last_wall_paint = now
            fn = BORDERS[self._border_idx][1]
            for rect, (_ox, _oy, sw, sh, s) in zip(self._wall_pool,
                                                   self._segs):
                lvl = max(0.15, min(1.0, fn(s, now, self._border_seed)))
                rect.width, rect.height = sw, sh
                r, g, b = _brighten(base, lvl)
                rect.color = (r, g, b, 255)
        for rect, (ox, oy, _sw, _sh, _s) in zip(self._wall_pool,
                                                self._segs):
            rect.x, rect.y = left + ox, bottom + oy
        for rect in self._wall_pool:
            rect.draw()

    # ---------- content placement -------------------------------------
    def put(self, L, col, row, text, color):
        """Draw `text` at grid column `col`, row `row` (padded area).
        Width comes from the shared mono font; run-level coloring via
        put_runs."""
        lab = self.lab(text)
        lab.x = L["cx0"] + col * L["cw"]
        lab.y = L["row_y"](row)
        lab.color = tuple(color)
        lab.draw()

    def put_runs(self, L, col, row, runs, base_color, emph_color):
        """Sequential colored runs on one grid row: runs is a list of
        (text, emphasized_bool). Advances by len(text)*cw per run
        (exact for the shared monospace font)."""
        x = L["cx0"] + col * L["cw"]
        for text, emph in runs:
            if not text:
                continue
            lab = self.lab(text)
            lab.x = x
            lab.y = L["row_y"](row)
            lab.color = tuple(emph_color if emph else base_color)
            lab.draw()
            x += len(text) * L["cw"]

    def put_centered(self, L, row, text, color,
                     dx=0.0, dy=0.0, fs=None):
        """Center `text` on the padded-area midpoint (plus dx/dy px).
        Uses estimated width len(text)*cw — exact for monospace — and
        compensates the label's left bearing by +pad so BOTH sides
        get symmetric padding."""
        lab = self.lab(text, fs)
        lw = len(text) * L["cw"]
        lab.x = L["ccenter"] - lw * 0.5 + self._pad + dx
        lab.y = L["row_y"](row) + dy
        lab.color = tuple(color)
        lab.draw()

    def focus_band(self, L, row, text, color=(240, 234, 255, 255),
                   band_color=None, pad_cells=2):
        """Focus-band button centered on the padded midpoint. Draws
        band+label, returns the framebuffer px hit rect (y-up)."""
        cw = L["cw"]
        band_w = (len(text) + 2 * pad_cells) * cw
        bx = L["ccenter"] - band_w * 0.5
        return self.focus_band_at(L, bx, L["row_y"](row), text,
                                  color=color, band_color=band_color,
                                  pad_cells=pad_cells)

    def focus_band_at(self, L, bx, y, text,
                      color=(240, 234, 255, 255),
                      band_color=None, pad_cells=2):
        """Focus-band button at an ABSOLUTE x (left edge of band) and
        y position — lets callers place multiple bands side by side
        (see disclaimer's I ACCEPT | EXIT APP pair). Returns the
        framebuffer px hit rect (y-up) for mouse hit-testing."""
        band_color = band_color if band_color is not None \
            else (52, 48, 74)
        cw, ch = L["cw"], L["ch"]
        band_w = (len(text) + 2 * pad_cells) * cw
        pyglet.shapes.Rectangle(
            bx, y - ch * 0.6, band_w, ch * 1.2,
            tuple(band_color)).draw()
        lab = self.lab(text)
        lab.x = bx + pad_cells * cw - self._pad
        lab.y = y
        lab.color = tuple(color)
        lab.draw()
        return (bx, y - ch * 0.6, band_w, ch * 1.2)

    def delete(self):
        for lab in self._labels.values():
            try:
                lab.delete()
            except Exception:
                pass
        self._labels = {}
        for rect in self._wall_pool:
            try:
                rect.delete()
            except Exception:
                pass
        self._wall_pool = []
        self._segs = []
        self._pool_key = None
        self._btn_rect = None
