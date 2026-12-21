# dazzle/editor_theme.py
# Editor THEME: colors, metrics, tab structure, legends, border
# styles, banner art. Pure data + small pure functions — no dazzle
# imports, safe to tweak freely.
#
# LAYOUT SPEC (enforced in editor_ui._make_layout):
#   | wall | 3 pad | text col | 2 pad | CONTROL col (flex) | 2 pad
#   | DATA col (6) | 3 pad | wall |
# The scrollbar, when shown, lives inside the right 3-col padding.

MONO = "Spline Sans Mono"

# ---- THE dials ----
ROW_PITCH = 1.9           # row height = font size x this factor
FALLBACK_CW = 10.0        # cell width guess before measurement lands
MIN_COLS = 40             # never lay out fewer columns than this

MARGIN = 2                # columns between window edge and frame
EDGE_PAD = 3              # content inset from the frame, ALL sides
LEGEND_ROWS = 2           # legend wraps onto this many bottom rows
NAME_W = 14               # name-field width (cells) at REF_COLS
REF_COLS = 90             # panel width (cells) NAME_W is sized for
DATA_W = 6                # data column width (cells)
CTRL_TOUCH = 2            # blank touch-target cells left of controls

# Kept for compatibility with painters that subtract it; row text
# now starts AT the content edge (heading + rows share one column).
CONTENT_INDENT = 0
CONTENT_TOP_PAD = 0

TAB_LIST = ["scene", "load_save", "setup", "about"]
TAB_LABEL = {"scene": "Scene", "load_save": "Load/Save",
             "setup": "Setup", "about": "About"}
TAB_SHORT = {"scene": "Scn", "load_save": "Load",
             "setup": "Setup", "about": "?"}
CMD_WORDS = ["TYPE", "BAND", "+ADD", "SAVE AS...", "DELETE"]

LEGENDS = {
    "scene": "↑↓ traverse · ←→ adjust · SHIFT coarse · ↵ apply "
             "· wheel scrub/scroll",
    "load_save": "←→ Local/Global · ↑↓ traverse · ↵ apply · S save "
                 "· D delete · E export · ⇧↵ apply+close",
    "setup": "↑↓ traverse · ←→ adjust/cycle · ↵ toggle · CTRL +/- font",
    "about": "",
}

# focus / tab visuals
TAB_BG        = (62, 52, 118)
TAB_BG_TEXT   = (240, 234, 255)
FOCUS_BAND    = (52, 48, 74)
FOCUS_BAND_HI = (66, 60, 96)
SCROLL_TRACK  = (70, 66, 92)
SCROLL_THUMB  = (150, 142, 190)

# ---- border styles ----------------------------------------------------
# The frame is drawn as PIXEL rectangles, one cell thick, segmented
# into runs of quantized brightness so it animates smoothly while
# staying exactly one block wide (a font's '█' ink can exceed its
# advance, which is what made glyph borders look 2 blocks wide).
#
#   ("line", level_fn)  — smooth global animations (sweep/breathe/wave)
#   ("block", fn)       — chunkier pulse/march feel
# Signature: (s, t, seed): s in [0,1) perimeter position, t seconds.
import math as _m

def _lvl_run(s, t, seed):
    phase = (t * 0.10) % 1.0
    d = abs(((s - phase + 0.5) % 1.0) - 0.5)
    return 0.30 + 0.70 * _m.exp(-(d * d) / 0.0025)

def _lvl_breathe(s, t, seed):
    return 0.55 + 0.40 * (0.5 + 0.5 * _m.sin(t * 1.1 - s * 1.5))

def _lvl_wave(s, t, seed):
    return 0.40 + 0.60 * (0.5 + 0.5 * _m.sin(t * 1.6 - s * 12.566))

def _lvl_pulse(s, t, seed):
    return 0.50 + 0.45 * (0.5 + 0.5 * _m.sin(t * 0.9))

def _lvl_glide(s, t, seed):
    return 0.35 + 0.60 * (0.5 + 0.5 * _m.sin(t * 1.3 + s * 25.13))

def _lvl_march(s, t, seed):
    return 0.85 if (int(s * 96) + int(t * 2.0)) % 2 == 0 else 0.30

BORDERS = [
    ("line",  _lvl_run),
    ("block", _lvl_pulse),
    ("line",  _lvl_breathe),
    ("block", _lvl_glide),
    ("line",  _lvl_wave),
    ("block", _lvl_march),
]
BORDER_SWITCH_SECS = 12.0
BRIGHT_BUCKETS = 8         # brightness quantization for run rects

# Shared accent color: frame AND the banner tint cycle with this.
_ACCENT_STEPS = 24

def hsv_to_rgb(h, s=0.85, v=1.0):
    """h in [0,1] -> (r,g,b) ints 0-255."""
    h = h % 1.0
    i = int(h * 6.0) % 6
    f = h * 6.0 - int(h * 6.0)
    p, q, t = v * (1 - s), v * (1 - f * s), v * (1 - (1 - f) * s)
    r, g, b = [(v, t, p), (q, v, p), (p, v, t),
               (p, q, v), (t, p, v), (v, p, q)][i]
    return (int(r * 255), int(g * 255), int(b * 255))

def accent_color(border_idx, t):
    hue = (border_idx * 0.21 + t * 0.008) % 1.0
    hue = round(hue * _ACCENT_STEPS) / float(_ACCENT_STEPS)
    return tuple(hsv_to_rgb(hue, 0.60, 0.95)) + (255,)

# ---- DAZZLE banner (6 rows, rendered verbatim in the banner font) ----
# BANNER = (
#     "██████╗  █████╗ ███████╗███████╗██╗     ███████╗",
#     "██╔══██╗██╔══██╗╚══███╔╝╚══███╔╝██║     ██╔════╝",
#     "██║  ██║███████║  ███╔╝   ███╔╝ ██║     █████╗  ",
#     "██║  ██║██╔══██║ ███╔╝   ███╔╝  ██║     ██╔══╝  ",
#     "██████╔╝██║  ██║███████╗███████╗███████╗███████╗",
#     "╚═════╝ ╚═╝  ╚═╝╚══════╝╚══════╝╚══════╝╚══════╝",
# )
