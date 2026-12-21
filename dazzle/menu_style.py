# dazzle/menu_style.py
# Pure data + pure functions for the new text-mode editor menu.
# No dazzle imports, no pyglet — safe to tweak freely.
#
# This is the STYLE GUIDE for the menu. All geometry is expressed in
# literal character columns so what you read here is what renders.
#
#   |█| 3 pad | content .................. | 3 pad |█|
#     content width = WIDTH - 2*BORDER - 2*PAD
#
# Meters: title starts at content_x, TITLE_W wide (wraps to a second
#   line if longer); bar starts at BORDER + PAD + TITLE_W = 28 and
#   leaves LABEL_W for the value, PAD for padding, BORDER for wall:
#       meter_w = WIDTH - 28 - LABEL_W - PAD - BORDER   (43 @ 80)
#
# Tabs: row PAD_Y below the top border, uppercase, left-aligned from
#   content_x; active tab gets a '>' prefix and a background band.
#   Tabs NEVER scroll.
#
# Footer: control-help lines (1-2), then 1 blank row, then the bottom
#   border. The scroll region is everything between the tab row and
#   the footer.

# ---- font -------------------------------------------------------------
MONO = "Spline Sans Mono"

# ---- THE dials --------------------------------------------------------
WIDTH_CHOICES = [80, 88, 96]      # the zoom setting (replaces font size)
DEFAULT_WIDTH = 80

BORDER = 1                        # wall thickness, all four sides (chars)
PAD = 3                           # inset from the wall, all four sides
TITLE_W = 24                      # meter/choice title column width
LABEL_W = 5                       # value label after a meter bar
SCROLLBAR_W = 1                   # steals the last padding column when shown
TAB_GAP = 3                       # blank columns between tab labels
ROW_PITCH = 1.9                   # row height = font size x this factor
FALLBACK_CW = 10.0                # cell width guess before measurement

def content_x(width):
    """First content column."""
    return BORDER + PAD

def content_w(width):
    """Usable text width between the padding gutters."""
    return width - 2 * BORDER - 2 * PAD

def meter_x(width):
    """First column of a meter bar / choice control."""
    return BORDER + PAD + TITLE_W

def meter_w(width):
    """Bar width: WIDTH - 28 - LABEL_W - PAD - BORDER (43 @ 80)."""
    return width - meter_x(width) - LABEL_W - PAD - BORDER

# ---- style tokens -----------------------------------------------------
# A style is (fg_rgb, bg_rgb_or_None, bold). bg None = transparent.
STYLE_NORMAL = ((222, 218, 235), None, False)
STYLE_DIM    = ((150, 146, 170), None, False)
STYLE_DIMMER = ((110, 106, 130), None, False)
STYLE_TITLE  = ((196, 188, 230), None, False)
STYLE_VALUE  = ((240, 234, 255), None, False)
STYLE_BUTTON = ((240, 234, 255), (62, 52, 118), False)
STYLE_BUTTON_FOCUS = ((255, 255, 255), (96, 82, 180), False)
STYLE_TAB        = ((150, 146, 170), None, False)
STYLE_TAB_ACTIVE = ((240, 234, 255), (62, 52, 118), False)
# Active tab band while the tab ROW itself has keyboard focus
# (LEFT/RIGHT switches tabs): a darker shade of the band so focus
# location reads clearly; returns to STYLE_TAB_ACTIVE[1] once focus
# moves into the content list.
TAB_FOCUSED_BAND = (44, 37, 86)
TAB_FOCUSED      = (105, 100, 135)   # (unused; kept for potential reuse)
STYLE_BORDER = ((196, 188, 230), None, False)
STYLE_FOCUS_BAND_BG = (52, 48, 74)          # row highlight behind content
STYLE_FOCUS_BAND_HI = (66, 60, 96)
STYLE_SCROLL_TRACK = (70, 66, 92)
STYLE_SCROLL_THUMB = (150, 142, 190)
STYLE_METER_FILL  = ((250, 246, 255), None, False)
STYLE_METER_EMPTY = ((96, 92, 120), None, False)

METER_FULL = "\u2588"     # filled portion of a bar
METER_EMPTY = "\u2591"    # empty portion of a bar

# ---- tabs / legends ---------------------------------------------------
TAB_LIST = ["scene", "load_save", "setup", "about"]
TAB_LABEL = {"scene": "SCENE", "load_save": "LOAD/SAVE",
             "setup": "SETUP", "about": "ABOUT"}
CMD_WORDS = ["TYPE", "BAND", "+ADD", "SAVE AS...", "DELETE"]

LEGENDS = {
    "scene": "\u2191\u2193 traverse \u00b7 \u2190\u2192 adjust \u00b7 SHIFT "
             "coarse \u00b7 \u21b5 apply \u00b7 wheel scrub/scroll",
    "load_save": "\u2190\u2192 Local/Global \u00b7 \u2191\u2193 traverse "
                 "\u00b7 \u21b5 apply \u00b7 S save \u00b7 D delete \u00b7 "
                 "E export \u00b7 \u21e7\u21b5 apply+close",
    "setup": "\u2191\u2193 traverse \u00b7 \u2190\u2192 adjust/cycle "
             "\u00b7 \u21b5 toggle \u00b7 CTRL +/- font",
    "about": "",
}

# ---- text helpers -----------------------------------------------------
def short(s, w):
    """Truncate with an ellipsis to fit w columns."""
    if len(s) <= w:
        return s
    return s[:max(0, w - 1)] + "\u2026"

def wrap(text, w):
    """Word-wrap text to w columns."""
    out, line = [], ""
    for word in text.split():
        cand = (line + " " + word).strip()
        if len(cand) > w and line:
            out.append(line)
            line = word
        else:
            line = cand
    out.append(line)
    return out

# ---- border animation (carried from editor_theme verbatim) -------------
# Signature: (s, t, seed): s in [0,1) perimeter position, t seconds.
# Returns brightness in [0,1]; the view quantizes it into color runs.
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
BRIGHT_BUCKETS = 8          # brightness quantization for border color runs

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