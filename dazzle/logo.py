# dazzle/logo.py
# DAZZLE logo rendering for the About screen.
#
# Source: dazzle/assets/dazzle-logo.ans — a jp2a --colors export.
# Parsed ONCE into a luminance grid; rendered at any container width
# by resampling through our density ramp.
#
# TUNING DIALS (all here):
#   LOGO_SPAN_FRAC    logo width as fraction of the container span
#   LOGO_X_OFFSET     columns shifted from centered (positive = right)
#   LOGO_Y_OFFSET     rows shifted down (+) / up (-)
#   LOGO_WIDTH_MIN    floor for the rendered width (columns)
#   LOGO_FIT_HEIGHT   auto-shrink span until the logo fits view rows
#   LOGO_FONT_SCALE   rendered font size = editor font size x this
#   LOGO_SQUASH       manual height trim (>1 taller, <1 flatter)
#   _CELL_ASPECT      source terminal cell h:w (1:2 typical)
#   RAMP / _INVERT    density ramp + negative flip
#
# DEBUG: python -m dazzle.logo [width] prints to the console.
# logo.debug_last() re-prints the last screen render.

import os
import re
import sys

# ---------- TUNING DIALS ----------
# Per-editor-font-size profiles: font size -> (SPAN_FRAC, X_OFF, Y_OFF).
# Calibrated by eye; sizes not listed use PROFILE_DEFAULT.
LOGO_PROFILES = {
    13: (1.6, 0, 2),
    14: (1.6, 0, 2),
    15: (1.5, -9, 2),
    16: (1.35, -15, 2),
    17: (1.35, -15, 2),
    18: (1.35, -15, 2),
}
PROFILE_DEFAULT = (1.35, -15, 2)
PROFILE_LOCKED = True    # True: ignore per-font profiles so the logo
#                          keeps the same proportions when the menu
#                          font size changes (menu_debug's ABOUT_LOGO_*
#                          dials do the tuning instead).

LOGO_WIDTH_MIN = 8
LOGO_FIT_HEIGHT = True
LOGO_FONT_SCALE = 0.60    # rendered font = editor font x this (constant)
LOGO_SQUASH = 0.8
_CELL_ASPECT = 2.0
LOGO_BRIGHTNESS = 3.0
DEBUG_PRINT = True
# ----------------------------------

_ASSET = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                      "assets", "dazzle-logo.ans")

RAMP = " .',:;i!|/coxoKdkXdNKOMW"
_INVERT = False

_ANSI_RE = re.compile("\x1b\\[[0-9;]*m")

_lum = None
_src_w = 0
_src_h = 0
_cache = {}               # eff_width -> list[str]
_last_debug_key = None    # throttle: only print changed renders
_active = PROFILE_DEFAULT

def _parse():
    """Parse the .ans asset into a luminance grid (0..1 per cell)."""
    global _lum, _src_w, _src_h
    if _lum is not None:
        return _lum
    try:
        with open(_ASSET, "r", encoding="utf-8") as f:
            raw = f.read()
    except OSError:
        return None
    rows = []
    width = 0
    for line in raw.splitlines():
        cells = []
        col = 0
        pos = 0
        cur = (0.0, 0.0, 0.0)
        for m in _ANSI_RE.finditer(line):
            body = m.group(0)[2:-1]
            parts = body.split(";")
            if len(parts) == 5 and parts[0] == "38" and parts[1] == "2":
                try:
                    cur = (int(parts[2]) / 255.0,
                           int(parts[3]) / 255.0,
                           int(parts[4]) / 255.0)
                except ValueError:
                    pass
            pos = m.end()
            nxt = _ANSI_RE.search(line, pos)
            seg = line[pos: nxt.start() if nxt else len(line)]
            for ch in seg:
                if col >= len(cells):
                    cells.append(None)
                cells[col] = (0.2126 * cur[0] + 0.7152 * cur[1]
                              + 0.0722 * cur[2])
                col += 1
        width = max(width, len(cells))
        rows.append(cells)
    if not rows or not width:
        return None
    for r in rows:
        while len(r) < width:
            r.append(0.0)
    _lum = rows
    _src_w = width
    _src_h = len(rows)
    return _lum

def _resample(eff_w, cw, ch):
    """Resample to eff_w columns with PHYSICAL aspect correctness:
    out_h derived from real cell pixel sizes (cw x ch), so verticals
    stay vertical. LOGO_SQUASH trims on top."""
    grid = _parse()
    if grid is None:
        return None
    src_h, src_w = len(grid), len(grid[0])
    out_h = int(round(src_h * (eff_w / float(src_w))
                      * (cw * _CELL_ASPECT / ch) * LOGO_SQUASH))
    out_h = max(1, out_h)
    out = []
    for oy in range(out_h):
        sy = min(src_h - 1, oy * src_h // out_h)
        row = []
        for ox in range(eff_w):
            sx = min(src_w - 1, ox * src_w // eff_w)
            row.append(grid[sy][sx])
        out.append(row)
    return out

def _to_text(grid):
    n = len(RAMP) - 1
    rows = []
    for row in grid:
        chars = []
        for v in row:
            if _INVERT:
                v = 1.0 - v
            idx = int(round(max(0.0, min(1.0, v)) * n))
            chars.append(RAMP[idx])
        rows.append("".join(chars).rstrip())
    return rows
 
def set_profile(font_size):
    """Activate the profile for this editor font size. Called when the
    font changes (Setup choice / CTRL +/-) and on first About build.
    Returns the active (span_frac, x_off, y_off) tuple."""
    global _active
    if PROFILE_LOCKED:
        return _active
    _active = LOGO_PROFILES.get(int(font_size), PROFILE_DEFAULT)
    return _active

def span_frac():
    return _active[0]

def x_offset():
    return _active[1]

def y_offset():
    return _active[2]



def render(span_w, cw, ch):
    """Logo rows for a container span_w cells wide, given the editor's
    physical cell metrics. Applies LOGO_SPAN_FRAC / LOGO_WIDTH_MIN.
    Cached per effective width. When DEBUG_PRINT is on, each render
    that differs from the previous one is printed to the console —
    this is EXACTLY what the About screen will draw."""
    eff = max(LOGO_WIDTH_MIN, int(int(span_w) * span_frac()))
    if eff not in _cache:
        grid = _resample(eff, cw, ch)
        _cache[eff] = _to_text(grid) if grid is not None else []
        if DEBUG_PRINT and _cache[eff]:
            global _last_debug_key
            if _last_debug_key != eff:
                _last_debug_key = eff
                print("---- logo render (eff=%d cols, %d rows) ----"
                      % (eff, len(_cache[eff])), flush=True)
                for line in _cache[eff]:
                    print(line, flush=True)
                print("--------------------------------------------",
                      flush=True)
    return _cache[eff]

def debug_last():
    """Force-print the last cached render again (or parse+render the
    largest cache entry). Handy from a REPL after fiddling dials."""
    if not _cache:
        render(64, 8.0, 16.0)
        return
    eff = max(_cache)
    print("---- logo render (eff=%d) ----" % eff, flush=True)
    for line in _cache[eff]:
        print(line, flush=True)

def console_out(width=64):
    """Print the logo to the terminal in ANSI truecolor."""
    grid = _parse()
    if grid is None:
        print("(logo asset not found: %s)" % _ASSET)
        return
    src_h, src_w = len(grid), len(grid[0])
    out_h = max(1, int(round(src_h * (width / float(src_w))
                             * (_CELL_ASPECT / 2.0))))
    n = len(RAMP) - 1
    sys.stdout.write("\x1b[0m")
    for oy in range(out_h):
        sy = min(src_h - 1, oy * src_h // out_h)
        line = []
        for ox in range(width):
            sx = min(src_w - 1, ox * src_w // width)
            v = max(0.0, min(1.0, grid[sy][sx]))
            if _INVERT:
                v = 1.0 - v
            idx = int(round(v * n))
            g = int(round(30 + v * 225))
            line.append("\x1b[38;2;%d;%d;%dm%s" % (g, g, g, RAMP[idx]))
        print("".join(line) + "\x1b[0m")

if __name__ == "__main__":
    w = 64
    if len(sys.argv) > 1:
        try:
            w = int(sys.argv[1])
        except ValueError:
            pass
    console_out(w)