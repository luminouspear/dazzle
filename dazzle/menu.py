# dazzle/menu.py
# MENU — editor menu.
#
# ALIGNMENT MODEL: everything is positioned in CHARACTER COLUMNS on a
# monospace grid. x = left + wall + col * cell_width. No measured
# label widths for positioning — len(text) * cw is the truth.
#
# STRUCTURE (top to bottom):
#   row 0        header: scene name (bold, left) / version (right)
#   TAB_INSET    tab row (fixed, never scrolls)
#   ABOUT ONLY   DAZZLE banner (ANSI art, centered, border-animated
#                but BRIGHTER), fixed like the tab area
#   LOAD/SAVE    centered subtab row (Scene/Global favorites), same
#                highlight look as the main tabs; LEFT/RIGHT on it
#                switches the viewport below
#   middle       SCROLL CONTAINER: every tab's content scrolls here
#   bottom       FOOTER: fixed control-explanation area (1-2 wrapped
#                lines from editor_theme.LEGENDS)
#
# FOCUS: UP/DOWN move a grey band through focusable lines (controls,
# slots, buttons — headers/text skipped). UP past the first focusable
# enters the subtab row (Load/Save) or the tab row. LEFT/RIGHT:
# adjusts the focused control; on tab row switches tabs; on subtab
# row switches the viewport.
#
# DIALS: every tunable is a module constant below.

import time
import random

import pyglet
from pyglet import graphics

from . import menu_style as S
from .editor_theme import LEGENDS         # legends
from . import logo as LOGO                # dazzle-logo.ans renderer
from .editor_grid import make_label
from .constants import (APP_NAME, APP_VERSION, MAX_PARTS, N_GROUPS,
                        USER_FONTS_DIR,
                        PARAM_SPEC, PART_TYPES)

# ---- defaults (constructor / settings can override) ----
DEFAULT_WIDTH_FRAC = 0.4
DEFAULT_WALL_BASE = 14
DEFAULT_BG_COLOR = (24, 24, 28)
DEFAULT_WALL_COLOR = (150, 142, 190)
DEFAULT_OPACITY = 84.0

# Label-pool memory limits: the soft cap triggers gradual eviction of
# the oldest entries (spread over frames); the hard valve flushes all
# 2048 at once and should be hit rarely, if ever.
LABEL_CACHE_SOFT_CAP = 1536
LABEL_CACHE_EVICT_N = 256
DEFAULT_FONT_SIZE = 18
FONT_MIN = 8
FONT_MAX = 64
FONT_STEP = 2

MENU_FONT_KEY = "menu_font_size"
SEG_LEN = 24                # px between border samples at 1080p
MENU_TEX_INTERVAL = 1.0 / 60.0   # whole-menu repaints capped at 60 Hz

# ---- row layout dials (rows count from the top wall, 0-based) ----
HEADER_ROW = 0
TAB_INSET = 2
CONTAINER_TOP_ROW = 4
FOOTER_ROWS = 2
FOOTER_BOTTOM_PAD = 1
CONTAINER_BOTTOM_PAD = 1
# key hold-repeat dials (meters)
REPEAT_DELAY = 0.35         # seconds before held LEFT/RIGHT repeats
REPEAT_INTERVAL = 0.06      # seconds between repeats
REPEAT_STEP = 0.02          # frac per repeat tick (finer than a tap)

# ---- DAZZLE logo (About tab) dials (menu_debug side; logo.py
#      untouched — these multiply/offset logo.py's own profile) ----
ABOUT_LOGO_FONT_SCALE = 0.60 # logo font = menu font x this
ABOUT_LOGO_SCALE = .6       # multiplier on logo.py's profile span
ABOUT_LOGO_X_OFFSET = -22      # logo columns shifted from centered
ABOUT_LOGO_Y_OFFSET = 0      # logo rows shifted down (+) / up (-)
LOGO_BRIGHT_MIX = 0.85      # 0..1 mix toward white ON TOP of the
                            # border animation (border uses 0.55)
LOGO_BRIGHT_LO = 0.45       # dark floor for the logo shading
LOGO_ROW_PAD = 1            # blank rows between logo and container
LOGO_TOP_PAD = 1            # blank rows above the logo

# ---- Load/Save subtab dials ----
SUBTAB_INSET = 0            # extra columns inset for the subtab pair
SUBTAB_GAP = 6              # blank columns between the two labels
SUBTAB_BAND_PAD = 2.2       # highlight band padding, each side
SUBTAB_BAND_SHIFT = 2.0     # highlight band x shift, columns
FAV_DOC_WRAP_SLACK = 2      # doc text wraps this short of full width

# favorites wording constants (swap to match the real keybinds)
SAVE_BUTTON = "S"
SAVE_MODIFIER = "SHIFT"
GLOBAL_MODIFIER = "CTRL"
DOC_HOLD_SECS = 1.5

# ---- tab dials (your tuned values) ----
INSET_TABS = 2
TAB_GAP_COLS = 10
TAB_BAND_PAD = 2.2
TAB_BAND_SHIFT = 2.0

# ---- container / control dials ----
INSET_LEFT = 2
INSET_RIGHT = 9
CTRL_LABEL_COL = 2
CTRL_VALUE_COL = 30
METER_VALUE_X_OFFSET = 15
CTRL_ROW_STRIDE = 1
CTRL_SECTION_GAP = 2
METER_BLOCKS = 8

# focus highlight
FOCUS_BG = (52, 48, 74)
FOCUS_BG_ALT = (66, 60, 96)

# footer wrap dial
FOOTER_RIGHT_SLACK = 0

# scroll container extras
BLOCK_ROWS = 12
SCROLL_TOP_PAD = 1

# ---- scrollbar dials ----
SCROLLBAR_COL = -3
SCROLLBAR_X_OFFSET = 8
SCROLLBAR_W = 1
SCROLLBAR_H = 1
SB_ROW_GAP = 0.0
SB_MIN_SEG_H = 0.15
SCROLLBAR_TOP_GAP = 0
SB_TRACK_COL = (70, 66, 92)
SB_THUMB_COL = (150, 142, 190)

# ---- text alignment helpers (pure column math) ----
BORDER_COLS = 1

def col_left(text_len=0, inset=INSET_LEFT):
    return inset

def col_center(width, text_len, inset=0):
    band = width - 2 * BORDER_COLS - 2 * inset
    return BORDER_COLS + inset + max(0, (band - text_len) // 2)

def col_right(width, text_len, inset=INSET_RIGHT):
    return max(0, width - inset - text_len)

def wrap_text(text, max_cols, max_lines=99):
    """Generic word-wrap; returns up to max_lines lines."""
    lines = []
    cur = ""
    for word in text.split():
        cand = (cur + " " + word).strip()
        if len(cand) > max_cols and cur:
            lines.append(cur)
            cur = word
            if len(lines) == max_lines:
                break
        else:
            cur = cand
    if cur and len(lines) < max_lines:
        lines.append(cur)
    return lines
 
def short_text(s, max_cols):
    s = str(s)
    if len(s) <= max_cols:
        return s
    return s[:max(1, max_cols - 1)] + "\u2026"



# ---- Load/Save favorites wording ----
FAV_DOC_SCENE = (
    "Favorites saved per scene. Press 1-0 to load. Long press 1-0 "
    "or %s+%s to save." % (SAVE_MODIFIER, SAVE_BUTTON))
FAV_DOC_GLOBAL = (
    "Global favorites. Press %s+1-0 to load. %s+%s to save."
    % (GLOBAL_MODIFIER, GLOBAL_MODIFIER, SAVE_BUTTON))

DUMMY_CONTENT = [
	("section", "display")
]

# ---- Setup tab: replicates the old editor_ui._tab_setup rows ----
SETUP_CONTENT = [
    ("section", "\u2500\u2500 performance", None),
    ("choice", "performance", None),
    ("section", "display"),
    ("ctl", "vsync", "tog"),
    ("ctl", "hud visible", "tog"),
    ("ctl", "show eq in hud", "tog"),
    ("ctl", "fps unlock", "tog"),
    ("choice", "fps cap", None),
    ("choice", "hud scale", None),
    ("section", "editor"),
    ("ctl", "opacity", "bar"),
   ("choice", "menu font size", None),
    ("ctl", "panel width", "bar"),
    ("ctl", "bold", "tog"),
    ("text", "@gpu_status", None),
    ("section", "audio"),
    ("choice", "audio source", None),
    ("text", "@audio_status", None),
    ("section", "playback"),
    ("choice", "auto-random", None),
    ("ctl", "roll spacing", "bar"),
    ("ctl", "toast time", "bar"),
    ("ctl", "react to music", "tog"),
    ("section", "keybindings"),
    ("bind", "@binds", None),
    ("text", "keys 1-0 are preset/favorite slots "
             "(not remappable)", None),
    ("btn", "[ RESET KEYS ]", "setup.kbreset"),
    ("btn", "[ RESET ALL ]", "reset.arm"),
]
FONT_CHOICES = [12, 13, 14, 16, 18]

# ---- clock section (Scene tab): choices and label -> cfg-key map ----
CLOCK_PLACEMENTS = ["bottom-right", "bottom-left", "top-right",
                    "top-left", "centered"]
CLOCK_FORMATS = ["am/pm small", "24 hr", "am/pm large"]

_CLOCK_KEYS = {
    "clock visible": "visible",
    "show date": "date",
    "blink colon": "blink",
    "clock colon x": "colon_x",
    "clock colon y": "colon_y",
    "clock colon spacing": "colon_gap",
    "clock scale": "scale",
    "clock font size": "size_main",
    "am/pm font size": "size_sub",
    "date size": "size_date",
    "date tracking": "date_kerning",
    "clock tracking": "kerning",
    "clock hue R": "hue_r",
    "clock hue G": "hue_g",
    "clock hue B": "hue_b",
    "clock opacity": "opacity",
}

# rows that belong to the clock section (for live preview)
_CLOCK_ROW_LABELS = {"clock visible", "show date", "blink colon",
                     "clock placement", "clock format", "clock font",
                     "clock colon x", "clock colon y",
                     "clock scale", "clock font size", "am/pm font size",
                     "date size", "date tracking", "clock tracking",
                     "clock hue R", "clock hue G", "clock hue B",
                     "clock opacity",
                     "save clock as default", "load default clock"}



# about text lines (sources from app at build time)
def _about_lines(app):
    lines = []
    try:
        n_scene = 0
        n_classic = 0
        for path, vis in getattr(app, "lib", None) and \
                app.lib.files or []:
            scene = vis.get("scene") if isinstance(vis, dict) else None
            if isinstance(scene, str) and scene != "parts":
                n_scene += 1
            else:
                n_classic += 1
        lines.append("visuals   %d loaded (%d scene · %d classic)"
                     % (n_scene + n_classic, n_scene, n_classic))
    except Exception:
        lines.append("visuals   ?")
    try:
        dt = getattr(app, "last_dt", 0) or 0
        unlocked = bool(app.settings.get("fps_unlocked", False))
        if unlocked:
            limit = ("vsync: display refresh" if bool(app.win.vsync)
                     else "unlocked")
        else:
            limit = "capped %d fps" % int(
                app.settings.get("fps_cap", 60) or 60)
        lines.append("fps       %.1f  (%s)"
                     % (1.0 / max(dt, 1e-6), limit))
        lines.append("frame     %.1f ms" % (dt * 1000.0))
    except Exception:
        pass
    try:
        gpu = app.ctx.info.get("GL_RENDERER") or "?"
        lines.append("gpu       %s" % gpu[:30])
        want = app.settings.get("gpu_device") or ""
        if want and want != "(default)" and \
                want.lower() not in gpu.lower():
            lines.append("next launch gpu: %s" % want[:28])
    except Exception:
        pass
    lines.append("")
    lines.append("Copyright © 2026 dan mccollum.")
    lines.append("Personal use and modification permitted.")
    return lines

# test-content colors per tab (provisional)
TAB_BLOCK_COLORS = {
    "load_save": (70, 90, 160),
    "setup": (150, 110, 60),
    "about": (120, 60, 120),
}

# key hold-repeat dials (meters)
REPEAT_DELAY = 0.35         # seconds before held LEFT/RIGHT repeats
REPEAT_INTERVAL = 0.06      # seconds between repeats
REPEAT_STEP = 0.02          # frac per repeat tick (finer than a tap)

CLAMP_WIDTH = (0.25, 0.95)
CLAMP_WALL = (2, 60)
CLAMP_OPACITY = (10.0, 100.0)

def _brighten(rgb, shade):
    lo = 0.30
    hi_mix = 0.55
    f = lo + (1.0 - lo) * max(0.0, min(1.0, shade))
    out = []
    for v in rgb[:3]:
        dark = v * f
        bright = v + (255 - v) * hi_mix * (f - lo) / (1.0 - lo)
        out.append(int(min(255, max(0, (dark + bright) * 0.5))))
    return tuple(out)


def _logo_brighten(rgb, shade):
    """Like _brighten but BRIGHTER: higher floor and stronger white
    mix, so the DAZZLE logo clearly outruns the border."""
    f = LOGO_BRIGHT_LO + (1.0 - LOGO_BRIGHT_LO) * max(
        0.0, min(1.0, shade))
    out = []
    for v in rgb[:3]:
        dark = v * f
        bright = v + (255 - v) * LOGO_BRIGHT_MIX * \
            (f - LOGO_BRIGHT_LO) / (1.0 - LOGO_BRIGHT_LO)
        out.append(int(min(255, max(0, (dark + bright) * 0.5))))
    return tuple(out)


def wrap_cols(text, max_cols):
    return wrap_text(text, max_cols, FOOTER_ROWS)

class Menu:
    def __init__(self, app, width_frac=None, wall_base=None,
                 bg_color=None, wall_color=None):
        self.app = app
        s = app.settings

        if width_frac is None:
            try:
                width_frac = float(s.get("menu_width",
                                         DEFAULT_WIDTH_FRAC))
            except (TypeError, ValueError):
                width_frac = DEFAULT_WIDTH_FRAC
        self.width_frac = width_frac
        self.wall_base = (wall_base if wall_base is not None
                          else int(s.get("menu_wall", DEFAULT_WALL_BASE)))
        self.bg_color = (bg_color if bg_color is not None
                         else tuple(s.get("menu_bg",
                                          DEFAULT_BG_COLOR)))
        self.wall_color = (wall_color if wall_color is not None
                           else tuple(s.get("menu_wall_col",
                                            DEFAULT_WALL_COLOR)))

        # ---- state ----
        self.tab = "scene"
        self.subtab = "scene"          # load_save: 'scene'|'global'
        self._font_size = int(s.get(MENU_FONT_KEY, DEFAULT_FONT_SIZE))
        self.wheel_scroll = 0.0
        self.focus = -1                # -1 tab row, -2 subtab row
        self._content_cache = {}
        self.demo_vals = {}
        rnd = random.Random(7)
        for ent in DUMMY_CONTENT:
            if ent[0] == "ctl":
                self.demo_vals[ent[1]] = (rnd.random()
                                          if ent[2] == "bar"
                                          else rnd.random() < 0.4)
        # favorites slots demo state: bank -> {slot: name|None}
        self.slots = {"scene": {}, "global": {}}
        self.reset_armed = False
        self.bind_capture = None
        self.cmd_sel = 0               # Scene command row selection
        self._scene_setters = {}       # label -> (lo, hi, setter)
        self._row_hits = []            # (abs_line_idx, x0, x1, y0, y1)
        self._repeat_sched = None      # pyglet clock handle
        self._repeat_tick = None
        self._border_idx = 0
        self._border_switch = time.monotonic() + S.BORDER_SWITCH_SECS
        self._border_seed = random.randint(0, 999)

        # ---- geometry / batching ----
        self._batch = None
        self._bg = None
        self._seg_shapes = []
        self._segs = []
        self._tab_rects = []
        self._subtab_rects = []
        self._cw = None
        self._key = None
        self._label_cache = {}
        self._label_cache_meta = {}   # measured-text-width cache

        # ---- offscreen texture cache (whole-menu repaint at 60 Hz) --
        self._menu_tex = None
        self._menu_fbo = None
        self._menu_size = None
        self._menu_last = 0.0
        self._menu_dirty = True
        self._sb_pool = []             # persistent scrollbar rects


    # ---------- parameter setters ----------
    def set_width_frac(self, v):
        self.width_frac = min(CLAMP_WIDTH[1],
                              max(CLAMP_WIDTH[0], float(v)))
        self.app.settings["menu_width"] = round(self.width_frac, 3)
        self.touch()

    def set_wall(self, px):
        self.wall_base = min(CLAMP_WALL[1], max(CLAMP_WALL[0], int(px)))
        self.app.settings["menu_wall"] = self.wall_base
        self.touch()

    def set_colors(self, bg=None, wall=None):
        if bg is not None:
            self.bg_color = tuple(bg)
            self.app.settings["menu_bg"] = list(self.bg_color)
        if wall is not None:
            self.wall_color = tuple(wall)
            self.app.settings["menu_wall_col"] = list(self.wall_color)
        self.touch()

    def _update_clock_preview(self):
        """Live clock preview: active while the menu's focus sits on a
        clock-settings row. Runs on every touch(); must never raise —
        an exception here would break the key-repeat chain, since
        _adjust_focused ends in touch()."""
        try:
            app = self.app
            want = False
            if self.tab == "scene" and getattr(app, "editor_open", False):
                lines = self._content_lines("scene")
                if isinstance(self.focus, int) and self.focus >= 0 \
                        and self.focus < len(lines):
                    ln = lines[self.focus]
                    if ln is not None and \
                            isinstance(ln[1], str) and \
                            ln[1] in _CLOCK_ROW_LABELS:
                        want = True
            if want != getattr(app, "_clock_preview_active", False):
                app._clock_preview_active = want
        except Exception:
            pass

    def touch(self):
        self._update_clock_preview()
        self._content_cache = {}
        self._key = None
        self._logo_key = None
        self._menu_dirty = True
        # force the offscreen texture to be recreated on any settings
        # change: panel-width edits change which region of the texture
        # is repainted, and a retained texture keeps stale pixels
        # (the "ghost" of the old width) outside the new panel area.
        tex = getattr(self, "_menu_tex", None)
        if tex is not None:
            try:
                self._menu_fbo.release()
                tex.release()
            except Exception:
                pass
        self._menu_tex = None
        self._menu_fbo = None
        # Settle the released FBO/texture's GL teardown immediately:
        # release() only drops references, and a finalizer firing
        # later — possibly mid-repaint — repeats the crash pattern
        # seen with label buffers (freeze during rapid resizing).
        import gc as _gc
        _gc.collect()
        
    def set_font_size(self, size):
        self._font_size = max(FONT_MIN, min(FONT_MAX, int(size)))
        self.app.settings[MENU_FONT_KEY] = self._font_size
        self._cw = None
        self.touch()

    def _audio_status(self):
        """Report the actual sample rate the audio tap captured from
        the running source (not the nominal device rate)."""
        tap = getattr(self.app, "tap", None)
        try:
            if tap is None or getattr(tap, "dead", False):
                return "\u25cb unavailable"
            sr = getattr(tap, "sample_rate", 0) or 0
            src_sr = getattr(tap, "source_sample_rate", None)
            if src_sr:
                return "\u25cf running  %dHz (source %dHz)" % (sr, src_sr)
            return "\u25cf running %dHz" % sr
        except Exception:
            return "\u25cb unavailable"

    def _gpu_status(self):
        try:
            gpu = self.app.ctx.info.get("GL_RENDERER") or "?"
            out = "gpu  %s" % gpu[:40]
            want = self.app.settings.get("gpu_device") or ""
            if want and want != "(default)":
                out += "   (requested: %s)" % want[:28]
            return out
        except Exception:
            return "gpu  ?"

    def _audio_devices(self):
        try:
            import soundcard as sc
            try:
                from .audio import _normalize_source
                mode = _normalize_source(
                    self.app.settings.get("audio_source"))
            except Exception:
                mode = "auto"
            if mode == "input":
                return [m.name for m in
                        sc.all_microphones(include_loopback=False)]
            return [s.name for s in sc.all_speakers()]
        except Exception:
            return []

    def _audio_source_failed(self):
        """True when the tap is serving zeros because the requested
        source mode could not be satisfied (used for the
        'input (no audio)' style status suffix)."""
        try:
            tap = getattr(self.app, "tap", None)
            if tap is None:
                return True
            if not getattr(tap, "_ever_got_data", False):
                return True        # nothing since last spawn
            return False
        except Exception:
            return True

    def _audio_status(self):
        """Report the actual sample rate the audio tap captured from
        the running source (not the nominal device rate), plus which
        capture source is active and any failure state."""
        tap = getattr(self.app, "tap", None)
        try:
            if tap is None or getattr(tap, "dead", False):
                return "\u25cb unavailable"
            # which source is the pipeline actually using?
            try:
                from .audio import _normalize_source
                src_mode = _normalize_source(
                    self.app.settings.get("audio_source"))
            except Exception:
                src_mode = "auto"
            no_data = not getattr(tap, "_ever_got_data", False)
            sr = getattr(tap, "sample_rate", 0) or 0
            src_sr = getattr(tap, "source_sample_rate", None)
            rate = ("%dHz (source %dHz)" % (sr, src_sr) if src_sr
                    else "%dHz" % sr)
            if src_mode == "input":
                if no_data:
                    return "\u25cb input (no audio)"
                return "\u25cf input  %s" % rate
            if no_data:
                return ("\u25cb output (no audio) — mic fallback "
                        "unavailable" if src_mode == "output" else
                        "\u25cb auto: no audio source available")
            return "\u25cf running %s" % rate
        except Exception:
            return "\u25cb unavailable"

    def _bind_lines(self):
        """One focusable bind row per live binding (from keybinds.py),
        plus a capture line when a rebind is pending. Lyrics-related
        bindings are hidden from the menu."""
        try:
            from .keybinds import bindings, _DEFAULTS
            labels = {aid: lab for aid, lab, _s, _m in _DEFAULTS}
            out = []
            for aid, sym_name, mods_name in bindings(self.app):
                if "lyric" in (labels.get(aid, "") or "").lower() \
                        or "lyric" in str(aid).lower():
                    continue
                label = ("%s %s" % (mods_name, sym_name)
                         if mods_name else sym_name)
                if self.bind_capture == aid:
                    out.append(("text",
                                ">> press a key...  (%s)"
                                % labels.get(aid, aid), None))
                else:
                    out.append(("bindrow", labels.get(aid, aid),
                                (aid, label)))
            return out
        except Exception:
            return [("text", "(keybindings unavailable)", None)]
                     
    def _choice_info(self, label):
        """(index, options) for the choice rows."""
        if label == "performance":
            pf = getattr(self.app, "perf", None)
            if pf is None:
                return (0, ["(unavailable)"])
            if pf.mode == "auto":
                return (0, ["AUTO [%s]" % pf.quality.upper()])
            return (["low", "medium", "high"].index(pf.quality) + 1,
                    ["AUTO", "LOW", "MEDIUM", "HIGH"])
        if label == "auto-random":
            try:
                from .constants import AUTO_MODES
                opts = list(AUTO_MODES)
            except Exception:
                opts = ["off"]
            cur = getattr(self.app, "auto_mode", "off")
            return (opts.index(cur) if cur in opts else 0, opts)
        if label == "audio source":
            from .audio import _normalize_source
            mode = _normalize_source(
                self.app.settings.get("audio_source"))
            opts = ["AUTO (OUTPUT)", "OUTPUT", "INPUT"]
            idx = {"auto": 0, "output": 1, "input": 2}.get(mode, 0)
            return (idx, opts)
        if label == "audio device":
            names = self._audio_devices()
            setting = self.app.settings.get("audio_device") or ""
            idx = next((i for i, n in enumerate(names)
                        if setting.lower() in n.lower()), 0)
            return (idx, names or ["(none found)"])
        if label == "fps cap":
            opts = [30, 60, 90, 120, 240]
            cur = int(self.app.settings.get("fps_cap", 60) or 60)
            return (opts.index(cur) if cur in opts else 1, opts)
        if label == "menu font size":
            cur = self._font_size
            return (FONT_CHOICES.index(cur) if cur in FONT_CHOICES
                    else FONT_CHOICES.index(18), FONT_CHOICES)
        if label == "hud scale":
            from .overlays import HUD_SCALE_CHOICES, get_hud_scale
            cur = get_hud_scale(self.app.settings)
            return (HUD_SCALE_CHOICES.index(cur)
                    if cur in HUD_SCALE_CHOICES else 1,
                    ["%.2fx" % c for c in HUD_SCALE_CHOICES])
        if label == "clock placement":
            from . import clock as clock_mod
            cur = clock_mod.get_cfg(self.app)["placement"]
            return (CLOCK_PLACEMENTS.index(cur)
                    if cur in CLOCK_PLACEMENTS else 0, CLOCK_PLACEMENTS)
        if label == "clock format":
            from . import clock as clock_mod
            cur = clock_mod.get_cfg(self.app)["format"]
            return (CLOCK_FORMATS.index(cur)
                    if cur in CLOCK_FORMATS else 0, CLOCK_FORMATS)
        if label == "clock font":
            from . import clock as clock_mod
            names = clock_mod.font_names() or [clock_mod.fallback_name()]
            # hide disabled fonts in the editor choice (V popup state)
            try:
                from .vismanage import _font_list_sync
                _font_list_sync(self.app)
                fl = self.app.font_list
                names = [nm for j, nm in enumerate(names)
                         if fl.enabled(j)] or names
            except Exception:
                pass
            cur = clock_mod.get_cfg(self.app)["font"]
            if cur not in names:
                cur = names[0]
            return (names.index(cur), names)
        return (0, [])

    def _cached_label(self, text, fs, x, y, color, bold=False):
        """Persistent label pool: creating a pyglet Label per row per
        frame dominates the menu's draw cost. Labels are created once
        per (text, size, color, bold) and merely repositioned after."""
        key = (text, fs, color, bold)
        lab = self._label_cache.get(key)
        if lab is None:
            lab = make_label(text, fs, x, y, color, bold=bold)
            if len(self._label_cache) > 2048:
                # Safety valve: evict everything explicitly instead of
                # just dropping references. GC finalizers on pyglet
                # buffers call glDeleteBuffers at uncontrolled times;
                # one firing mid-repaint inside a wedged driver froze
                # the app (overnight freeze, watchdog stack:
                # __del__ -> delete_buffer). Deleting here performs the
                # GL teardown at this deterministic point; remaining
                # __del__ calls become no-ops on already-deleted lists.
                self._flush_label_cache()
            elif len(self._label_cache) > LABEL_CACHE_SOFT_CAP:
                # Soft cap: spread teardown cost over frames instead of
                # hitting the hard valve (one large hitch). Evicts the
                # OLDEST entries by insertion order — an approximation
                # of LRU that avoids tracking access order per frame.
                self._evict_labels(LABEL_CACHE_EVICT_N)
            self._label_cache[key] = lab
        lab.position = (x, y, 0)
        return lab

    def _evict_labels(self, n):
        """Delete + drop the n oldest pooled labels (insertion order).
        Explicit delete() performs the GL teardown now; the later
        __del__ on each object is a no-op."""
        dead = []
        for k in self._label_cache:
            dead.append(k)
            if len(dead) >= n:
                break
        for k in dead:
            lab = self._label_cache.pop(k, None)
            if lab is not None:
                try:
                    lab.delete()
                except Exception:
                    pass

    def _flush_label_cache(self):
        """Delete every pooled label's GL resources NOW, at a chosen
        moment, rather than letting GC finalize them mid-frame."""
        for lab in self._label_cache.values():
            try:
                lab.delete()
            except Exception:
                pass
        self._label_cache.clear()

    def _choice_cycle(self, label, delta):

        if label == "performance":
            pf = getattr(self.app, "perf", None)
            if pf is not None:
                if pf.mode == "auto":
                    i = 0
                else:
                    i = ["low", "medium", "high"].index(pf.quality) + 1
                i = (i + (1 if delta >= 0 else -1)) % 4
                choice = ["AUTO", "LOW", "MEDIUM", "HIGH"][i]
                if choice == "AUTO":
                    pf.set_mode("auto")
                else:
                    pf.set_mode("manual")
                    pf.set_quality(choice.lower())
            self._content_cache.pop("setup", None)
            self.touch()
            return
        idx, opts = self._choice_info(label)
        if len(opts) < 2:
            return
        nxt = (idx + delta) % len(opts)
        app = self.app
        if label == "auto-random":
            self.app.auto_mode = opts[nxt]
        elif label == "menu font size":
            self.set_font_size(FONT_CHOICES[nxt])
            return
        elif label == "hud scale":
            from .overlays import HUD_SCALE_CHOICES, HUD_SCALE_KEY
            self.app.overlays.set_hud_scale(
                HUD_SCALE_CHOICES[nxt], self.app.settings)
            self.app.settings[HUD_SCALE_KEY] = \
                HUD_SCALE_CHOICES[nxt]
            self._menu_dirty = True
            return
        elif label == "audio source":
            from .audio import _normalize_source
            mode = _normalize_source(
                self.app.settings.get("audio_source"))
            nxt = {"auto": ["output", "input"],
                   "output": ["input", "auto"],
                   "input": ["auto", "output"]}[mode][
                       0 if delta > 0 else 1]
            self.app.settings["audio_source"] = nxt
            self.app.persist_state()
            if getattr(self.app, "tap", None) is not None:
                try:
                    self.app.tap._spawn_worker()
                except Exception:
                    pass
        elif label == "audio device":
            self.app.settings["audio_device"] = opts[nxt]
            self.app.persist_state()
            if getattr(self.app, "tap", None) is not None:
                try:
                    self.app.tap._spawn_worker()
                except Exception:
                    pass
        elif label == "fps cap":
            if bool(self.app.settings.get("fps_unlocked", False)):
                return          # no-op while fps unlock is on
            self.app.settings["fps_cap"] = opts[nxt]
            self.app.persist_state()
            self.app.apply_fps_limit()
        elif label == "menu width":
            self.app.settings["editor_columns"] = opts[nxt]
            self.app.persist_state()
        elif label == "graphics device":
            self.app.settings["gpu_device"] = opts[nxt]
            self.app.persist_state()
            self.app.preset_toast("GPU: %s" % opts[nxt][:28])
        elif label in ("clock placement", "clock format", "clock font"):
            from . import clock as clock_mod
            key = {"clock placement": "placement",
                   "clock format": "format",
                   "clock font": "font"}[label]
            if label == "clock font":
                # skip fonts the user disabled (V popup): cycle over
                # enabled entries only, fall back to the default mono
                from .vismanage import _font_list_sync
                _font_list_sync(self.app)
                fl = self.app.font_list
                enabled_opts = [o for j, o in enumerate(opts)
                                if fl.enabled(j)]
                cur = opts[nxt]
                if enabled_opts and cur not in enabled_opts:
                    # stepped onto a disabled font: keep walking the
                    # ORIGINAL list until an enabled one appears
                    n = len(opts)
                    k = nxt
                    for _ in range(n):
                        k = (k + (1 if delta >= 0 else -1)) % n
                        if fl.enabled(k):
                            clock_mod.set_value(self.app, key, opts[k])
                            break
                    else:
                        clock_mod.set_value(self.app, key,
                                            clock_mod.fallback_name())
                else:
                    clock_mod.set_value(self.app, key, cur)
            else:
                clock_mod.set_value(self.app, key, opts[nxt])
            self._content_cache.pop("scene", None)
            self.touch()
            return
        self._content_cache.pop("setup", None)
        self.touch()

    def _gpu_names(self):
        """Port of editor_ui._gpu_names: enumerate GPUs via the WGL
        NVX / EXT extension, falling back to the current renderer."""
        cached = getattr(self.app, "_gpu_names_cache", None)
        if cached is not None:
            return cached
        names = []
        try:
            from pyglet import gl
            from pyglet.gl import wgl
            _wgl = wgl
            ctx = self.app.win.context
            # NVX_gpu_memory_info / WGLEnumerateDevicesNV path used by
            # the old menu; keep the same fallback chain.
            try:
                _gl = gl.current_context
                proc = _gl.wglGetProcAddress("wglEnumGpusNV")
                if proc:
                    from ctypes import (windll, c_void_p, c_uint,
                                        byref, sizeof)
                    gdi32 = windll.gdi32
                    opengl32 = windll.opengl32
                    enum_gpus = opengl32.wglEnumGpusNV
                    max_gpus = 8
                    hdevs = (c_void_p * max_gpus)()
                    count = c_uint(0)
                    if enum_gpus(max_gpus, byref(hdevs), byref(count)):
                        for i in range(count.value):
                            devname = gdi32.GetDeviceCaps(
                                hdevs[i], 10)  # DRIVERVERSION dummy
                            names.append("GPU %d" % (i + 1))
            except Exception:
                pass
        except Exception:
            pass
        if not names:
            try:
                info = self.app.ctx.info.get("GL_RENDERER") or ""
                if info:
                    names = [info]
            except Exception:
                pass
        self.app._gpu_names_cache = names or ["(default)"]
        return self.app._gpu_names_cache
        
    def _setting_get(self, label):
        app = self.app
        try:
            if label == "vsync":
                return bool(app.settings.get("vsync", True))
            if label == "hud visible":
                return bool(app.show_hud)
            if label == "react to music":
                return bool(app.settings.get("auto_reactive", True))
            if label == "opacity":
                return float(app.settings.get("editor_opacity", 84)) \
                    / 100.0
            if label == "menu font size":
                return ((self._font_size - FONT_MIN)
                        / float(FONT_MAX - FONT_MIN))
            if label == "hud scale":
                from .overlays import HUD_SCALE_CHOICES, get_hud_scale
                c = HUD_SCALE_CHOICES
                cur = get_hud_scale(self.app.settings)
                return ((c.index(cur) if cur in c else 1)
                        / float(len(c) - 1))
            if label == "panel width":
                return ((self.width_frac - CLAMP_WIDTH[0])
                        / (CLAMP_WIDTH[1] - CLAMP_WIDTH[0]))
            if label == "roll spacing":
                return (float(app.settings.get("auto_interval", 15.0))
                        - 8.0) / 52.0
            if label == "toast time":
                return (float(app.settings.get("toast_secs", 2.0))
                        - 1.0) / 5.0
            if label == "show eq in hud":
                return bool(app.settings.get("show_eq_in_hud", True))
            if label == "fps unlock":
                return bool(app.settings.get("fps_unlocked", False))
            if label == "bold":
                return bool(app.settings.get("editor_bold", False))
            if label == "logo scale":
                # 0.2..3.0 mapped onto 0..1
                return max(0.0, min(1.0,
                    (ABOUT_LOGO_SCALE - 0.2) / 2.8))
            if label == "logo x-offset":
                # -40..+40 columns mapped onto 0..1
                return max(0.0, min(1.0,
                    (ABOUT_LOGO_X_OFFSET + 40) / 80.0))
            if label == "logo y-offset":
                # -20..+20 rows mapped onto 0..1
                return max(0.0, min(1.0,
                    (ABOUT_LOGO_Y_OFFSET + 20) / 40.0))
            if label == "logo font scale":
                # 0.2..1.5 mapped onto 0..1
                return max(0.0, min(1.0,
                    (ABOUT_LOGO_FONT_SCALE - 0.2) / 1.3))
            if label in ("clock colon x", "clock colon y"):
                from . import clock as _cm
                _v = _cm.get_cfg(app).get(
                    "colon_x" if label.endswith("x") else "colon_y", 0)
                return max(0.0, min(1.0, (_v + 40) / 80.0))
            if label == "clock colon spacing":
                from . import clock as _cm
                _v = _cm.get_cfg(app).get("colon_gap", 0)
                return max(0.0, min(1.0, (_v + 40) / 80.0))
            key = _CLOCK_KEYS.get(label)
            if key:
                from . import clock as clock_mod
                v = clock_mod.get_cfg(app).get(key)
                if key in ("visible", "date", "blink"):
                    return 1.0 if v else 0.0
                if key == "scale":
                    return max(0.0, min(1.0, (v - 0.25) / 1.47))
                if key in ("kerning", "date_kerning"):
                    return max(0.0, min(1.0, (v + 100) / 200.0))
                if key in ("size_main", "size_sub", "size_date"):
                    return max(0.0, min(1.0, (v - 25) / 175.0))
                return max(0.0, min(1.0, v / 100.0))
        except Exception:
            pass
        return self.demo_vals.get(label, 0.5)

    def _setting_set(self, label, frac):
        """frac in 0..1 (scrubbed by LEFT/RIGHT)."""
        key = _CLOCK_KEYS.get(label)
        if key in ("colon_x", "colon_y"):
            from . import clock as clock_mod
            clock_mod.set_value(
                self.app, key,
                int(round((max(0.0, min(1.0, frac)) * 80.0) - 40.0)))
            self._content_cache.pop("scene", None)
            self.touch()
            return
        if key == "colon_gap":
            from . import clock as clock_mod
            clock_mod.set_value(
                self.app, "colon_gap",
                int(round((max(0.0, min(1.0, frac)) * 80.0) - 40.0)))
            self._content_cache.pop("scene", None)
            self.touch()
            return
        if key:
            from . import clock as clock_mod
            if key in ("visible", "date", "blink"):
                v = bool(frac >= 0.5)
            elif key == "scale":
                v = round(0.25 + 1.47 * max(0.0, min(1.0, frac)), 2)
            elif key in ("kerning", "date_kerning"):
                v = int(round(-100 + 200 * max(0.0, min(1.0, frac))))
            elif key in ("size_main", "size_sub", "size_date"):
                v = int(round(25 + 175 * max(0.0, min(1.0, frac))))
            else:
                v = int(round(100 * max(0.0, min(1.0, frac))))
            clock_mod.set_value(self.app, key, v)
            self._content_cache.pop("scene", None)
            self.touch()
            return
        app = self.app
        # Scene-tab meters: label -> (lo, hi, setter), refreshed on
        # every content build (_scene_content).
        spec = self._scene_setters.get(label)
        if spec is not None:
            lo, hi, setter = spec
            setter(lo + max(0.0, min(1.0, frac)) * (hi - lo))
            self._content_cache.pop("scene", None)
            self.touch()
            return
        try:
            if label == "vsync":
                on = not bool(app.settings.get("vsync", True))
                app.settings["vsync"] = on
                try:
                    app.win.vsync = on
                except Exception:
                    pass          # some drivers refuse post-creation
                app.persist_state()
                app.preset_toast("VSYNC: restart to apply")
                return
            if label == "hud visible":
                app.show_hud = not app.show_hud
                return
            if label == "react to music":
                app.settings["auto_reactive"] = \
                    not bool(app.settings.get("auto_reactive", True))
                app.persist_state()
                return
            if label == "opacity":
                app.settings["editor_opacity"] = round(
                    10.0 + 90.0 * frac, 0)
                app.persist_state()
                return
            if label == "menu font size":
                self.set_font_size(FONT_MIN + round(
                    frac * (FONT_MAX - FONT_MIN)))
                return
            if label == "hud scale":
                from .overlays import HUD_SCALE_CHOICES, HUD_SCALE_KEY
                c = HUD_SCALE_CHOICES
                idx = max(0, min(len(c) - 1,
                                 int(round(frac * (len(c) - 1)))))
                self.app.overlays.set_hud_scale(c[idx],
                                                self.app.settings)
                self.app.settings[HUD_SCALE_KEY] = c[idx]
                return
            if label == "panel width":
                self.set_width_frac(CLAMP_WIDTH[0]
                                    + frac * (CLAMP_WIDTH[1]
                                              - CLAMP_WIDTH[0]))
                return
            if label == "roll spacing":
                app.settings["auto_interval"] = round(
                    8.0 + 52.0 * frac, 1)
                app.persist_state()
                return
            if label == "toast time":
                app.settings["toast_secs"] = round(
                    1.0 + 5.0 * frac, 1)
                app.persist_state()
                return
            if label == "show eq in hud":
                app.settings["show_eq_in_hud"] = \
                    not bool(app.settings.get("show_eq_in_hud", True))
                app.persist_state()
                return
            if label == "fps unlock":
                app.settings["fps_unlocked"] = \
                    not bool(app.settings.get("fps_unlocked", False))
                app.persist_state()
                app.apply_fps_limit()
                return
            if label == "bold":
                on = not bool(app.settings.get("editor_bold", False))
                app.settings["editor_bold"] = on
                app.persist_state()
                if hasattr(app, "overlays") \
                        and hasattr(app.overlays, "set_bold"):
                    app.overlays.set_bold(on)
                return
            if label == "logo scale":
                globals()["ABOUT_LOGO_SCALE"] = round(
                    0.2 + 2.8 * frac, 3)
                return
            if label == "logo x-offset":
                globals()["ABOUT_LOGO_X_OFFSET"] = int(round(
                    -40 + 80 * frac))
                return
            if label == "logo y-offset":
                globals()["ABOUT_LOGO_Y_OFFSET"] = int(round(
                    -20 + 40 * frac))
                return
            if label == "logo font scale":
                globals()["ABOUT_LOGO_FONT_SCALE"] = round(
                    0.2 + 1.3 * frac, 3)
                return
        except Exception:
            pass
        if label in self.demo_vals:
            self.demo_vals[label] = frac

    def _run_btn(self, action):
        app = self.app
        try:
            if action == "scan.audio":
                from .audio import detect_start
                detect_start(app)
                return
            if action == "reset.keybinds":
                from .keybinds import reset_defaults
                reset_defaults(app)
                app.preset_toast("KEYBINDINGS RESET")
                return
            if action == "clock.save_default":
                from . import clock as clock_mod
                clock_mod.save_as_default(app)
                return
            if action == "clock.load_default":
                from . import clock as clock_mod
                clock_mod.load_default(app)
                self._content_cache.pop("scene", None)
                self.touch()
                return
            if action == "reset.arm":
                if self.reset_armed:
                    self.reset_armed = False
                    from .keybinds import reset_defaults
                    reset_defaults(app)
                    app.preset_toast("ALL RESET")
                else:
                    self.reset_armed = True
                return
            if action == "scene.reset":
                app.load_index(app.vis_index, reseed=True)
                app.preset_toast("SCENE RESET TO DEFAULTS")
                return
            if action == "setup.kbreset":
                from .keybinds import reset_defaults
                reset_defaults(app)
                app.preset_toast("KEYBINDINGS RESET")
                self._content_cache.pop("setup", None)
                self.touch()
                return
        except Exception:
            pass
        app.preset_toast("(demo) %s" % action)

    # ---------- geometry ----------
    def _geom(self):
        w, h = self.app.win.get_framebuffer_size()
        pw = int(w * min(CLAMP_WIDTH[1], max(CLAMP_WIDTH[0],
                                             float(self.width_frac))))
        return w - pw, 0, pw, h

    def _wall_px(self, h):
        return max(CLAMP_WALL[0], int(
            self.wall_base * max(1.0, h / 1080.0)))

    def _measure_font(self):
        if self._cw is not None:
            return
        def probe(n, fs):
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

        w1, w2 = probe(100, self._font_size), \
            probe(200, self._font_size)
        a = (w2 - w1) / 100.0
        if a <= 0:
            a = w1 / 100.0 if w1 else 10.0
        pad = max(0.0, w1 - 100.0 * a)
        self._cw = a
        self._label_pad = pad

    def _logo_fs(self):
        """Logo font size at the MENU level (logo.py profiles were set
        at the same size; this scales the labels' own font)."""
        return int(max(8, min(72,
                  round(self._font_size * ABOUT_LOGO_FONT_SCALE))))

    def _logo_geom(self, pw, cw, ch):
        """Compute and cache the About-tab logo layout.
        Returns (rows_text, logo_fs, logo_cw, x_px, top_row).
        Width = menu columns x logo.py span_frac x ABOUT_LOGO_SCALE;
        x/y offsets applied after centering. Cached per (pw, font)."""
        key = (pw, self._font_size)
        if getattr(self, "_logo_key", None) == key:
            return (self._logo_text, self._logo_fs(),
                    self._logo_lcw, self._logo_x, self._logo_top)
        ncols = max(1, int(pw / cw))
        span_w = int(ncols * LOGO.span_frac() * ABOUT_LOGO_SCALE)
        rows_text = LOGO.render(span_w, cw, ch) or []
        fs = self._logo_fs()
        lcw = cw * (fs / float(self._font_size))
        wpx = (max(len(r) for r in rows_text) if rows_text else 0) \
            * lcw
        # center horizontally in the panel, then apply x offset
        x = (pw - wpx) * 0.5 + ABOUT_LOGO_X_OFFSET * lcw
        top = (CONTAINER_TOP_ROW - LOGO_TOP_PAD
               + ABOUT_LOGO_Y_OFFSET)
        self._logo_rows = len(rows_text)
        self._logo_text = rows_text
        self._logo_lcw = lcw
        self._logo_x = x
        self._logo_top = top
        self._logo_key = key
        return (rows_text, fs, lcw, x, top)

    def _cw_px(self):
        self._measure_font()
        return self._cw or 10.0

    def _pad_px(self):
        self._measure_font()
        return getattr(self, "_label_pad", 0.0)

    def _text_width_px(self, text):
        """Measured pixel width of a string at the menu font size.
        Used for right-aligned header text where column-count math
        under-estimates real glyph advances and lets the string tail
        bleed over the right frame."""
        self._measure_font()
        if not text:
            return 0.0
        key = ("_tw", text, self._font_size)
        w = self._label_cache_meta.get(key)
        if w is not None:
            return w
        lab = None
        try:
            lab = make_label(text, self._font_size, -4000, -4000,
                             (0, 0, 0, 0))
            lab.draw()
            w = float(getattr(lab, "width", 0) or 0)
        except Exception:
            w = float(len(text)) * self._cw
        finally:
            if lab is not None:
                try:
                    lab.delete()
                except Exception:
                    pass
        self._label_cache_meta[key] = w
        return w

    # ---------- text placement ----------
    def cols(self, pw):
        return int(pw / self._cw_px())

    def _x(self, left, wall, col):
        return left + wall + col * self._cw_px() - self._pad_px()

    def _row_y(self, bottom, ph, wall, ch, row):
        return bottom + ph - wall - (row + 0.5) * ch

    def put(self, text, row, col, color, left, wall, bottom, ph,
            wall_px, ch, bold=False, font=None):
        x = self._x(left, wall_px, col)
        y = self._row_y(bottom, ph, wall_px, ch, row)
        self._cached_label(text, font or self._font_size, x, y,
                           color, bold=bold).draw()
        
    # ---------- scroll container geometry ----------
    def container_rows(self, ph, wall, ch, top_row=None):
        nrows = int((ph - 2 * wall) / ch)
        top = top_row if top_row is not None else CONTAINER_TOP_ROW
        bot = nrows - 1 - CONTAINER_BOTTOM_PAD \
            - FOOTER_ROWS - FOOTER_BOTTOM_PAD
        return top, max(top, bot)

    # ---------- border geometry ----------
    def _build_border_geometry(self, left, bottom, pw, ph, wall):
        scale = max(1.0, ph / 1080.0)
        seg_len = max(8, int(SEG_LEN * scale))
        segs = []

        def runs(x0, y0, w, h, s0, horizontal):
            n = max(1, int((w if horizontal else h) // seg_len))
            for i in range(n):
                si = s0 + 0.25 * (i + 0.5) / n
                if horizontal:
                    segs.append((x0 + i * (w / n), y0, w / n, h, si))
                else:
                    segs.append((x0, y0 + i * (h / n), w, h / n, si))

        top_y = bottom + ph - wall
        runs(left, top_y, pw, wall, 0.00, True)
        runs(left + pw - wall, bottom, wall, ph, 0.25, False)
        runs(left, bottom, pw, wall, 0.50, True)
        runs(left, bottom, wall, ph, 0.75, False)
        return segs

    def _make(self, left, bottom, pw, ph, wall):
        self._segs = self._build_border_geometry(
            left, bottom, pw, ph, wall)
        batch = graphics.Batch()
        self._bg = pyglet.shapes.Rectangle(
            left, bottom, pw, ph, self.bg_color, batch=batch)
        self._seg_shapes = [
            pyglet.shapes.Rectangle(x, y, w, h, self.wall_color,
                                    batch=batch)
            for (x, y, w, h, _s) in self._segs]
        self._batch = batch
        
    # ---------- tabs ----------
    def _tab_layout(self, left, bottom, pw, ph, wall):
        cw = self._cw_px()
        ch = self._font_size * S.ROW_PITCH * max(1.0, ph / 1080.0)
        row_y = self._row_y(bottom, ph, wall, ch, TAB_INSET)
        x = self._x(left + 1, wall, INSET_TABS)
        self._tab_rects = []
        self._tab_labels = []
        for name in S.TAB_LIST:
            label = S.TAB_LABEL[name]
            shown = ("* " if name == self.tab else "") + label
            wpx = len(shown) * cw
            self._tab_labels.append((shown, x, row_y,
                                     name == self.tab))
            self._tab_rects.append(
                (name, x, row_y - ch * 0.6, wpx, ch * 1.2))
            x += wpx + TAB_GAP_COLS * cw
        return ch



    # ---------- content model ----------
    def _content_lines(self, tab):
        """Cached flatten of a tab's content into display rows.
        Kinds: section / ctl / block / text / slot / btn."""
        cache = self._content_cache.get(tab)
        if cache is not None and tab != "scene":
            return cache
        lines = []
        if tab == "scene":
            # live content (depends on sel_part / vis), not cached
            return self._scene_content()
        elif tab == "about":
            for ln in _about_lines(self.app):
                lines.append(("text", ln, None) if ln else None)
        elif tab == "load_save":
            doc = FAV_DOC_SCENE if self.subtab == "scene" \
                else FAV_DOC_GLOBAL
            for ln in wrap_text(doc, self._doc_wrap_width(),
                                max_lines=4):
                lines.append(("text", ln, None))
            bank = self.slots[self.subtab]
            for slot in range(1, 11):
                name = bank.get(slot) or "(empty)"
                lines.append(("slot", "%02d %s" % (slot, name),
                              (self.subtab, slot)))
            lines.append(None)
            lines.append(("btn", "[ APPLY ]", "fav.apply"))
            lines.append(("btn", "[ EXPORT ]", "io.export"))
            lines.append(("btn", "[ IMPORT ]", "io.import"))
        elif tab == "setup":
            for ent in SETUP_CONTENT:
                if ent[0] == "section":
                    if lines:
                        lines.extend([None] * CTRL_SECTION_GAP)
                    lines.append(("section",
                                  "\u2500\u2500 " + ent[1], None))
                elif ent[0] == "btn":
                    if ent[2] == "reset.arm" and self.reset_armed:
                        lines.append(("btn", "[ SURE? ]", ent[2]))
                    else:
                        lines.append(("btn", ent[1], ent[2]))
                elif ent[0] == "text":
                    t = ent[1]
                    if t == "@audio_status":
                        t = self._audio_status()
                    elif t == "@gpu_status":
                        t = self._gpu_status()
                    if t:
                        lines.append(("text", t, None))
                    else:
                        lines.append(None)
                elif ent[0] == "bind":
                    lines.extend(self._bind_lines())
                elif ent[0] == "choice":
                    lines.append(("choice", ent[1],
                                  self._choice_info(ent[1])))
                elif ent[0] == "ctl":
                    kind = ent[2]
                    v = self._setting_get(ent[1])
                    lines.append(("ctl", ent[1], (kind, v)))
        if CTRL_ROW_STRIDE > 1:
            spread = []
            for ln in lines:
                spread.append(ln)
                if ln is not None and ln[0] == "ctl":
                    spread.extend([None] * (CTRL_ROW_STRIDE - 1))
            lines = spread
        lines.extend([None] * SCROLL_TOP_PAD)
        # dummy row: a visible cue at the very bottom so hitting DOWN
        # repeatedly doesn't dump the user back at the tab row
        lines.append(None)
        lines.append(("text", "press down to return to the top", None))
        self._content_cache[tab] = lines
        return lines

    # ---------- SCENE tab (ported from menu_elements.build_scene /
    #            editor._run_cmd / _delete_part / _reset_stock) ----------
    def _scene_param_spec(self):
        """(label, lo, hi, getter, setter) for the active visual."""
        app = self.app
        vis = app.vis
        if vis.get("scene", 0) != 0:
            return [
                ("speed", 0.1, 4.0,
                 lambda: vis["params"].get("speed", 1.0),
                 lambda v: app.set_scene_param("speed", v)),
                ("hue", 0.0, 1.0,
                 lambda: vis["params"].get("hue", 0.5),
                 lambda v: app.set_scene_param("hue", v)),
                ("complexity", 0.0, 1.0,
                 lambda: vis["params"].get("complexity", 0.5),
                 lambda v: app.set_scene_param("complexity", v)),
                ("glow", 0.1, 3.0,
                 lambda: vis["params"].get("glow", 1.0),
                 lambda v: app.set_scene_param("glow", v)),
            ]
        return [
            ("zoom", 0.5, 1.0,
             lambda: vis["warp"]["zoom"],
             lambda v: app.set_warp("zoom", v)),
            ("spin", -2, 2,
             lambda: vis["warp"]["spin"],
             lambda v: app.set_warp("spin", v)),
            ("pull", -.05, .05,
             lambda: vis["warp"]["pull"],
             lambda v: app.set_warp("pull", v)),
            ("hue-rot", -1, 1,
             lambda: vis["warp"]["hue_rot"],
             lambda v: app.set_warp("hue-rot", v)),
        ]

    def _scene_part_specs(self):
        """Per-part meters for the selected part (may be empty)."""
        app = self.app
        parts = app.vis.get("parts", [])
        if not parts or app.sel_part >= len(parts):
            return []
        p = parts[app.sel_part]
        if p.get("type") not in PARAM_SPEC:
            return []
        specs = [("hue", 0.0, 1.0,
                  lambda p=p: p["hue"],
                  lambda v, p=p: app.set_hue(v))]
        for key, lo, hi, dflt in PARAM_SPEC[p["type"]]:
            specs.append((key, lo, hi,
                          (lambda k=key, p=p: p["params"].get(k, dflt)),
                          (lambda v, k=key: app.set_param(k, v))))
        return specs

    def _scene_content(self):
        app = self.app
        vis = app.vis
        parts = vis.get("parts", [])
        scene_vis = vis.get("scene", 0) != 0
        lines = []

        if not scene_vis:
            lines.append(("section", "\u2500\u2500 parts", None))
            n = min(MAX_PARTS, 10)
            for i in range(n):
                filled = i < len(parts)
                sel = i == app.sel_part
                if filled:
                    p = parts[i]
                    label = "%02d %-10s band %d" % (i + 1, p["type"],
                                                    p["band"])
                else:
                    label = "%02d (empty)" % (i + 1)
                lines.append(("partslot", label, (i, sel, filled)))
            if parts:
                p = parts[app.sel_part]
                words = list(S.CMD_WORDS)
                marks = ["< %s >" % w if j == self.cmd_sel else w
                         for j, w in enumerate(words)]
                lines.append(("cmd", " ".join(marks),
                              ("TYPE:%-8s BAND:%d"
                               % (p["type"], p["band"]),
                               self.cmd_sel)))
        else:
            lines.append(("section", "\u2500\u2500 scene parameters",
                          None))
        for label, lo, hi, getter, setter in self._scene_param_spec():
            frac = (getter() - lo) / float(hi - lo)
            lines.append(("ctl", label,
                          ("bar", max(0.0, min(1.0, frac)))))
            self._scene_setters[label] = (lo, hi, setter)

        if not scene_vis and parts:
            p = parts[app.sel_part]
            lines.append(("section", "\u2500\u2500 parameters :: %s"
                          % p["type"], None))
            for label, lo, hi, getter, setter in \
                    self._scene_part_specs():
                frac = (getter() - lo) / float(hi - lo)
                lines.append(("ctl", label,
                              ("bar", max(0.0, min(1.0, frac)))))
                self._scene_setters[label] = (lo, hi, setter)

        lines.append(("section", "\u2500\u2500 trail", None))
        frac = max(0.0, min(1.0, app.decay / 2.0))
        lines.append(("ctl", "decay", ("bar", frac)))
        self._scene_setters["decay"] = (0.0, 2.0, self._scene_set_decay)
        lines.append(("btn", "[ RESET ]", "scene.reset"))

        # ---- clock section (per-scene settings) ----
        from . import clock as clock_mod
        cfg = clock_mod.get_cfg(app)
        lines.append(("section", "\u2500\u2500 clock", None))
        lines.append(("ctl", "clock visible",
                      ("tog", 1 if cfg["visible"] else 0)))
        # Collapse: when the clock is off, everything below the toggle
        # is hidden — except the section header and the toggle itself.
        if cfg["visible"]:
            lines.append(("ctl", "show date",
                          ("tog", 1 if cfg["date"] else 0)))
            lines.append(("choice", "clock placement",
                          self._choice_info("clock placement")))
            lines.append(("choice", "clock format",
                          self._choice_info("clock format")))
            lines.append(("choice", "clock font",
                          self._choice_info("clock font")))
            lines.append(("ctl", "blink colon",
                          ("tog", 1 if cfg["blink"] else 0)))
            lines.append(("ctl", "clock colon x",
                          ("bar", max(0.0, min(1.0,
                              (cfg.get("colon_x", 0) + 40) / 80.0)))))
            lines.append(("ctl", "clock colon y",
                          ("bar", max(0.0, min(1.0,
                              (cfg.get("colon_y", 0) + 40) / 80.0)))))
            lines.append(("ctl", "clock colon spacing",
                          ("bar", max(0.0, min(1.0,
                              (cfg.get("colon_gap", 0) + 40) / 80.0)))))
            lines.append(("ctl", "clock scale",
                          ("bar", max(0.0, min(1.0,
                              (cfg["scale"] - 0.25) / 1.47)))))
            lines.append(("ctl", "clock tracking",
                          ("bar", max(0.0, min(1.0,
                              (cfg["kerning"] + 100) / 200.0)))))
            lines.append(("ctl", "clock font size",
                          ("bar", max(0.0, min(1.0,
                              (cfg["size_main"] - 25) / 175.0)))))
            if cfg["format"] != "24 hr":
                lines.append(("ctl", "am/pm font size",
                              ("bar", max(0.0, min(1.0,
                                  (cfg["size_sub"] - 25) / 175.0)))))
            if cfg["date"]:
                lines.append(("ctl", "date size",
                              ("bar", max(0.0, min(1.0,
                                  (cfg["size_date"] - 25) / 175.0)))))
                lines.append(("ctl", "date tracking",
                              ("bar", max(0.0, min(1.0,
                                  (cfg.get("date_kerning",
                                           cfg["kerning"]) + 100)
                                  / 200.0)))))
            lines.append(("ctl", "clock hue R",
                          ("bar", cfg["hue_r"] / 100.0)))
            lines.append(("ctl", "clock hue G",
                          ("bar", cfg["hue_g"] / 100.0)))
            lines.append(("ctl", "clock hue B",
                          ("bar", cfg["hue_b"] / 100.0)))
            lines.append(("ctl", "clock opacity",
                          ("bar", cfg["opacity"] / 100.0)))
            lines.append(("btn", "save clock as default",
                          "clock.save_default"))
            lines.append(("btn", "load default clock",
                          "clock.load_default"))
        note = ("* additional fonts can be loaded at "
                "%s" % USER_FONTS_DIR)
        for ln in wrap_text(note, self._doc_wrap_width(), max_lines=3):
            lines.append(("text", ln, None))
        return lines

    def _scene_set_decay(self, v):
        app = self.app
        app.decay = min(2.0, max(0.0, v))
        app.settings["decay"] = app.decay
        app.persist_state()

    def _scene_run_cmd(self, word):
        """Port of editor._run_cmd for the command row."""
        app = self.app
        parts = app.vis.get("parts", [])
        if not parts or app.sel_part >= len(parts):
            return
        p = parts[app.sel_part]
        if word == "TYPE":
            if p["type"] in PART_TYPES:
                p["type"] = PART_TYPES[
                    (PART_TYPES.index(p["type"]) + 1) % len(PART_TYPES)]
            p["params"] = {k: d for k, _, _, d in PARAM_SPEC[p["type"]]}
        elif word == "BAND":
            p["band"] = (p["band"] + 1) % N_GROUPS
        elif word == "+ADD":
            if len(parts) < MAX_PARTS:
                t = PART_TYPES[0]
                parts.append({"band": 0, "type": t, "hue": 0.0,
                              "params": {k: d for k, _, _, d
                                         in PARAM_SPEC[t]}})
                app.sel_part = len(parts) - 1
        elif word == "SAVE AS...":
            app.start_save_as()
        elif word == "DELETE":
            self._scene_delete_part(app.sel_part)
            return
        app.write_current(force=True)

    def _scene_delete_part(self, index):
        app = self.app
        parts = app.vis.get("parts", [])
        if 0 <= index < len(parts):
            del parts[index]
            app.sel_part = max(0, min(app.sel_part,
                                      len(parts) - 1))
            app.write_current(force=True)

    def _doc_wrap_width(self):
        try:
            pw = self._geom()[2]
            return max(20, self.cols(pw) - 2 * INSET_LEFT
                       - BORDER_COLS - FAV_DOC_WRAP_SLACK)
        except Exception:
            return 60

    # ---------- input shims ----------
    def _focusable(self, ln):
        return ln is not None and ln[0] in ("ctl", "slot", "btn",
                                            "choice", "bindrow",
                                            "partslot", "cmd")

    def _hit_test(self, x, y):
        """Map a pixel position into the scroll container. Returns
        (container info or None) for the wheel-consume logic; the
        draw() pass stores the live layout in self._hit_info."""
        return getattr(self, "_hit_info", None)

    def on_mouse_press(self, x, y):
        for (name, rx, ry, rw, rh) in self._tab_rects:
            if rx <= x <= rx + rw and ry <= y <= ry + rh:
                if name != self.tab:
                    self.tab = name
                    self.wheel_scroll = 0.0
                    self.focus = -1
                    self.touch()
                return
        for (name, rx, ry, rw, rh) in self._subtab_rects:
            if rx <= x <= rx + rw and ry <= y <= ry + rh:
                if name != self.subtab:
                    self.subtab = name
                    self.wheel_scroll = 0.0
                    self.focus = -2
                    self.touch()
                return
        # content rows: buttons activate; other focusables take focus
        if self._row_hits:
            best = None
            for (abs_i, x0, y0, x1, y1) in self._row_hits:
                if y0 <= y <= y1 and x0 <= x <= x1 + self._cw_px() * 40:
                   best = abs_i
                   break
            if best is None:
                # fall back: any click within a hit row's y-band
                for (abs_i, x0, y0, x1, y1) in self._row_hits:
                    if y0 <= y <= y1:
                        best = abs_i
                        break
            if best is not None:
                lines = self._content_lines(self.tab)
                if 0 <= best < len(lines):
                    ln = lines[best]
                    if ln is not None and ln[0] == "btn":
                        self.focus = best
                        self._run_btn(ln[2])
                    else:
                        self.focus = best
                    self.touch()
                return


    def on_mouse_drag(self, x, y):
        pass

    def on_mouse_motion(self, x, y):
        pass

    def on_mouse_scroll(self, x, y, sx, sy):
        if not sy:
            return
        hit = getattr(self, "_hit_info", None)
        if hit:
            top_row, off, lines, geo = hit
            bottom, ph, wall, ch = geo
            row = int((bottom + ph - wall - y) / ch - 0.5)
            li = row - top_row + off
            if 0 <= li < len(lines):
                ln = lines[li]
                if ln is not None and ln[0] == "ctl" \
                        and ln[2][0] == "bar":
                    # meters CONSUME the wheel: scrub in place
                    self.focus = li
                    v = ln[2][1]
                    self._setting_set(ln[1],
                                      max(0.0, min(1.0,
                                          v + 0.05
                                          * (1 if sy > 0 else -1))))
                    self._content_cache.pop(self.tab, None)
                    self.touch()
                    return
                if ln is not None and ln[0] == "choice":
                    self.focus = li
                    self._choice_cycle(ln[1], 1 if sy > 0 else -1)
                    return
        # buttons/text/blank: scroll the container as usual
        self._scroll(-1 if sy > 0 else 1, 3)

    def _scroll(self, direction, rows=1):
        self.wheel_scroll = max(0.0, self.wheel_scroll
                                + direction * rows)
        self.touch()

    def on_key(self, symbol, modifiers=0):
        from pyglet.window import key as K
        # keybinding capture: the NEXT key becomes the binding
        if getattr(self, "bind_capture", None) is not None:
            aid = self.bind_capture
            self.bind_capture = None
            if symbol != K.ESCAPE:
                try:
                    from .keybinds import capture_from_symbol, \
                        set_binding
                    cap = capture_from_symbol(symbol, modifiers)
                    if cap:
                        set_binding(self.app, aid, *cap)
                        self.app.preset_toast("BOUND: %s" % cap[0])
                    else:
                        self.app.preset_toast("NOT BINDABLE")
                except Exception:
                    pass
            self._content_cache.pop("setup", None)
            self.touch()
            return True
        if symbol == K.UP:
            self._move_focus(-1)
            self._arm_repeat(symbol, -1, self._move_focus)
        elif symbol == K.DOWN:
            self._move_focus(+1)
            self._arm_repeat(symbol, +1, self._move_focus)
        elif symbol in (K.LEFT, K.RIGHT):
            delta = 1 if symbol == K.RIGHT else -1
            self._adjust_focused(delta)          # immediate first step
            self._arm_repeat(symbol, delta)      # then repeat if held
        elif symbol in (K.ENTER, K.SPACE):
            self._enter()
        elif symbol in (K.PLUS, K.EQUAL, K.NUM_ADD):
            self.set_font_size(self._font_size + FONT_STEP)
        elif symbol in (K.MINUS, K.NUM_SUBTRACT):
            self.set_font_size(self._font_size - FONT_STEP)
        return True

    def _lr(self, delta):
        """LEFT/RIGHT: tab row switches tabs; subtab row switches the
        favorites viewport; controls adjust their value."""
        if self.focus == -1:
            i = S.TAB_LIST.index(self.tab)
            self.tab = S.TAB_LIST[(i + delta) % len(S.TAB_LIST)]
            self.wheel_scroll = 0.0
            self.touch()
            return
        if self.focus == -2:
            self.subtab = ("global" if self.subtab == "scene"
                           else "scene")
            self.wheel_scroll = 0.0
            self.touch()
            return
        lines = self._content_lines(self.tab)
        if 0 <= self.focus < len(lines):
            ln = lines[self.focus]
            if ln is not None:
                if ln[0] == "ctl":
                    label, (kind, v) = ln[1], ln[2]
                    if kind == "bar":
                        self._setting_set(
                            label, max(0.0, min(1.0,
                                v + 0.05 * delta)))
                    else:
                        # toggles flip on a discrete LEFT/RIGHT too
                        self._setting_set(label, 0 if v else 1)
                    self._content_cache.pop(self.tab, None)
                elif ln[0] == "choice":
                    self._choice_cycle(ln[1], delta)
                    # _choice_cycle already invalidates + touches
        self.touch()

    def _adjust_focused(self, delta):
        """One LEFT/RIGHT step on the focused line (meters scrub,
        choices cycle, toggles flip; tab/subtab rows handled by _lr)."""
        if self.focus in (-1, -2):
            self._lr(delta)
            return
        lines = self._content_lines(self.tab)
        if 0 <= self.focus < len(lines):
            ln = lines[self.focus]
            if ln is not None and ln[0] == "ctl":
                label, (kind, v) = ln[1], ln[2]
                if kind == "bar":
                    # Scrub from the row's rendered fraction, NOT
                    # _setting_get: scene-tab meters (speed/hue/
                    # complexity/glow/trail decay) have no _setting_get
                    # branch — it falls through to demo_vals.get(label,
                    # 0.5), which pinned every adjustment to 0.5 (one
                    # nudge then locked). The cache is popped below so
                    # held-key repeats re-read the freshly rendered frac.
                    self._setting_set(
                        label, max(0.0, min(1.0,
                            v + delta * REPEAT_STEP)))
                else:
                    # toggles flip on a discrete LEFT/RIGHT too
                    self._setting_set(label, 0 if v else 1)
                self._content_cache.pop(self.tab, None)
                self.touch()
            elif ln is not None and ln[0] == "choice":
                self._choice_cycle(ln[1], delta)

    def _arm_repeat(self, symbol, delta, mover=None):
        """Schedule repeats while the key is held. Pyglet's key-repeat
        doesn't distinguish held vs. pressed in on_key for our purposes,
        so we drive it ourselves: cancel any pending timer, schedule
        after REPEAT_DELAY, then interval-fire until key release.
        mover defaults to _adjust_focused (LEFT/RIGHT); UP/DOWN pass
        _move_focus so focus navigation repeats identically."""
        if mover is None:
            mover = self._adjust_focused
        self._cancel_repeat()
        state = {"symbol": symbol, "delta": delta, "mover": mover}
        self._repeat_state = state

        def fire(dt):
            if self._repeat_state is state:
                state["mover"](state["delta"])

        def start(dt):
            if self._repeat_state is state:
                self._repeat_sched = pyglet.clock.schedule_interval(
                    fire, REPEAT_INTERVAL)

        pyglet.clock.schedule_once(start, REPEAT_DELAY)

    def _cancel_repeat(self, symbol=None):
        if symbol is not None and getattr(self, "_repeat_state", None) \
                is not None and self._repeat_state.get("symbol") != symbol:
            return
        self._repeat_state = None
        pyglet.clock.unschedule(self._repeat_sched) \
            if self._repeat_sched else None
        self._repeat_sched = None



    def _enter(self):
        lines = self._content_lines(self.tab)
        if 0 <= self.focus < len(lines):
            ln = lines[self.focus]
            if ln is not None:
                if ln[0] == "btn":
                    self._run_btn(ln[2])
                elif ln[0] == "ctl":
                    kind, v = ln[2]
                    if kind == "tog":
                        self._setting_set(ln[1], 0 if v else 1)
                        self._content_cache.pop(self.tab, None)
                        self.touch()
                elif ln[0] == "choice":
                    # 'hud scale' is left/right-only: Enter must not
                    # cycle it (accidental jumps between sizes while
                    # navigating with Enter feel jarring — the label
                    # doubles as a live preview of the HUD text)
                    if ln[1] == "hud scale":
                        self.touch()
                        return
                    self._choice_cycle(ln[1], +1)
                    self._content_cache.pop(self.tab, None)
                    self.touch()
                elif ln[0] == "bindrow":
                    self.bind_capture = ln[2][0]   # action_id
                    self._content_cache.pop("setup", None)
                    self.touch()
                elif ln[0] == "partslot":
                    i, sel, filled = ln[2]
                    if filled:
                        self.app.sel_part = i
                        self.touch()
                elif ln[0] == "cmd":
                    words = S.CMD_WORDS
                    if 0 <= self.cmd_sel < len(words):
                        self._scene_run_cmd(words[self.cmd_sel])
                    self.touch()

    def _move_focus(self, delta):
        lines = self._content_lines(self.tab)
        n = len(lines)
        if not n:
            return
        has_subtab = self.tab == "load_save"
        if self.focus in (-1, -2):
            if delta > 0:
                for idx, ln in enumerate(lines):
                    if self._focusable(ln):
                        self.focus = idx
                        self._focus_dirty = True
                        self.touch()
                        return
            elif delta < 0 and self.focus == -2:
                self.focus = -1          # subtab -> main tabs
                self.touch()
            return
        f = self.focus
        while True:
            nf = f + delta
            if nf >= n:
                # Bottom of the list wraps to the FIRST focusable
                # item (not the tabs — that made DOWN on the last row
                # feel like a jump to the header). Top behavior is
                # unchanged: UP past the first item still reaches the
                # tab row.
                for idx, ln in enumerate(lines):
                    if self._focusable(ln):
                        self.focus = idx
                        self._focus_dirty = True
                        self.touch()
                        return
                self.touch()
                return
            if nf < 0:
                self.focus = -2 if has_subtab else -1
                self._focus_dirty = True
                self.touch()
                return
            f = nf
            if self._focusable(lines[f]):
                break
        self.focus = f
        self._focus_dirty = True
        self.touch()

    def on_key_release(self, symbol):
        self._cancel_repeat(symbol)
        return True

    def on_text(self, text):
        pass

    def build(self):
        self.touch()

    def refresh(self):
        self.touch()

    # ---------- drawing ----------
    def draw(self):
        """Blit the cached menu texture; repaint it at most 60 Hz (or
        when dirty). The repaint does the full per-frame work below in
        _paint_menu; every other frame this is a single textured quad."""
        import moderngl

        left, bottom, pw, ph = self._geom()
        w, h = self.app.win.get_framebuffer_size()
        now = time.monotonic()
        size_changed = self._menu_size != (w, h)
        if size_changed:
            self._menu_size = (w, h)
            self._menu_dirty = True
            self._menu_tex = None
        repaint = (self._menu_dirty
                   or now - self._menu_last >= MENU_TEX_INTERVAL)
        if repaint:
            self._menu_last = now
            self._menu_dirty = False
            ctx = self.app.ctx
            try:
                if self._menu_tex is None:
                    self._menu_tex = ctx.texture((w, h), 4)
                    self._menu_fbo = ctx.framebuffer(
                        color_attachments=[self._menu_tex])
                self._menu_fbo.use()
                self._paint_menu()
                ctx.screen.use()
            except Exception:
                try:
                    ctx.screen.use()
                except Exception:
                    pass
                self._paint_menu()
                return
        if self._menu_tex is None:
            return
        ctx = self.app.ctx
        try:
            ctx.enable(moderngl.BLEND)
            ctx.blend_func = (moderngl.SRC_ALPHA,
                              moderngl.ONE_MINUS_SRC_ALPHA)
            self._menu_tex.use(0)
            self.app.blit["u_tex"].value = 0
            self.app.blit_vao.render(moderngl.TRIANGLE_STRIP)
            ctx.disable(moderngl.BLEND)
        except Exception:
            pass

    def _paint_menu(self):
        """Hardened entry point: a GL/resource fault during the menu
        repaint must never take down the render loop (observed as a
        full freeze when glDeleteBuffers was called from GC while the
        driver was wedged). Log and skip the repaint instead."""
        try:
            self._paint_menu_impl()
        except Exception as e:
            try:
                import traceback
                print("[menu] repaint failed (%s)" % e, flush=True)
                traceback.print_exc()
            except Exception:
                pass
            # Force the repaint cycle to retry from scratch next frame.
            self._menu_dirty = True
            self._key = None
            self._cw = None

    def _paint_menu_impl(self):
        left, bottom, pw, ph = self._geom()
        wall = self._wall_px(ph)
        self._measure_font()
        cw = self._cw_px()
        ch = self._font_size * S.ROW_PITCH * max(1.0, ph / 1080.0)
        ncols = self.cols(pw)

        key = (left, bottom, pw, ph, wall, self.bg_color,
               self.wall_color, self.tab)
        if key != self._key or self._batch is None:
            self._key = key
            self._make(left, bottom, pw, ph, wall)

        # ---- background + animated walls (single batch draw) ----
        now = time.monotonic()
        if now >= self._border_switch:
            self._border_switch = now + S.BORDER_SWITCH_SECS
            self._border_idx = (self._border_idx + 1) % len(S.BORDERS)
            self._border_seed = random.randint(0, 999)

        # FIX: border shade + shape.color writes throttled to ~30 Hz;
        # each .color write triggers a vertex re-upload per segment.
        fn = S.BORDERS[self._border_idx][1]
        base = self.wall_color
        if getattr(self, "_last_border_paint", 0.0) + 0.033 <= now:
            self._last_border_paint = now
            self._border_cols = []
            for (x, y, w, h, s) in self._segs:
                lvl = fn(s, now, self._border_seed)
                r, g, b = _brighten(base, lvl)
                self._border_cols.append((r, g, b, 255))
            for shape, col in zip(self._seg_shapes, self._border_cols):
                shape.color = col

        op = int(255 * min(CLAMP_OPACITY[1], max(CLAMP_OPACITY[0],
                float(self.app.settings.get("editor_opacity",
                                            DEFAULT_OPACITY)))) / 100.0)
        self._bg.opacity = op
        self._batch.draw()

        # ---- header row ----
        scene_name = str(self.app.vis.get("name", "?"))
        ver_text = "%s v%s" % (APP_NAME, APP_VERSION)
        # Right-anchor the version string with pyglet's own layout
        # (anchor_x="right"): the text's right edge lands exactly at
        # one cell (INSET_RIGHT) inside the right frame. No width
        # measurement involved, so the tail can neither bleed over the
        # frame nor be mis-positioned by a bad advance estimate.
        ver_x = left + pw - wall - INSET_RIGHT * cw
        ver_y = self._row_y(bottom, ph, wall, ch, HEADER_ROW)
        # The scene name keeps column layout; constrain it so it can
        # never run into the version text (reserve len+1 cells).
        ver_cols = len(ver_text) + 1
        lcol = col_left()
        avail = ncols - INSET_RIGHT - ver_cols - lcol - 2
        if len(scene_name) > avail:
            scene_name = scene_name[:max(1, avail - 1)] + "\u2026"
        self.put(scene_name, HEADER_ROW, lcol, (240, 234, 255),
                 left, wall, bottom, ph, wall, ch, bold=True)
        _lab = pyglet.text.Label(
            ver_text, font_size=self._font_size, x=ver_x, y=ver_y,
            color=(110, 106, 130), dpi=96,
            font_name="Spline Sans Mono",
            anchor_x="right", anchor_y="center")
        _lab.draw()
        _lab.delete()

        # ---- tab row (fixed) ----
        self._tab_layout(left, bottom, pw, ph, wall)
        for (text, tx, ty, active) in self._tab_labels:
            if active:
                shift = TAB_BAND_SHIFT * cw
                # When the tab ROW itself has keyboard focus (LEFT/
                # RIGHT moves between tabs, UP leaves the row), dim
                # the active tab's band so focus location is obvious.
                # Once focus moves into the content list, the band
                # returns to its normal brightness.
                band_col = (S.TAB_FOCUSED_BAND
                            if self.focus == -1
                            else S.STYLE_TAB_ACTIVE[1])
                pyglet.shapes.Rectangle(
                    tx - TAB_BAND_PAD * cw + shift, ty - ch * 0.6,
                    len(text) * cw + 2 * TAB_BAND_PAD * cw,
                    ch * 1.2,
                    band_col).draw()
            tab_col = (S.STYLE_TAB_ACTIVE[0] if active
                       else S.STYLE_TAB[0])
            self._cached_label(
                text, self._font_size, tx, ty, tab_col).draw()

        # ---- ABOUT: DAZZLE logo (fixed, above the container) ----
        container_top = CONTAINER_TOP_ROW
        if self.tab == "about":
            logo_text, logo_fs, logo_cw, logo_x, logo_top = \
                self._logo_geom(pw, cw, ch)
            # reserve container rows under the logo
            container_top = max(
                CONTAINER_TOP_ROW,
                logo_top + len(logo_text) + LOGO_ROW_PAD)
            # FIX: shade colors recomputed at ~30 Hz; label draws
            # (position + cached layout) still happen every repaint.
            if getattr(self, "_last_logo_paint", 0.0) + 0.033 <= now:
                self._last_logo_paint = now
                self._logo_cols = [
                    _logo_brighten(base, 0.5 + 0.5 * (
                        (now * 0.7 + i * 0.08
                         + self._border_seed * 0.01) % 1.0))
                    for i in range(len(logo_text))]
            for i, line in enumerate(logo_text):
                if not line.strip():
                    continue
                col = (self._logo_cols[i]
                       if getattr(self, "_logo_cols", None) else base)
                y = self._row_y(bottom, ph, wall, ch, logo_top + i)
                lab = self._cached_label(
                    line, logo_fs, left + wall + logo_x, y, col)
                lab.color = col
                lab.draw()

        # ---- LOAD/SAVE: centered subtab row (fixed) ----
        elif self.tab == "load_save":
            row_y = self._row_y(bottom, ph, wall, ch,
                                CONTAINER_TOP_ROW)
            labels = [("scene", "Scene Favorites"),
                      ("global", "Global Favorites")]
            widths = [len(t) * cw for _n, t in labels]
            total = sum(widths) + SUBTAB_GAP * cw \
                + 2 * SUBTAB_INSET * cw
            x = left + pw / 2.0 - total / 2.0 + SUBTAB_INSET * cw
            self._subtab_rects = []
            for (name, text), wcols in zip(labels, widths):
                active = name == self.subtab
                if active:
                    band_col = (S.TAB_FOCUSED_BAND
                                if self.focus == -2
                                else S.STYLE_TAB_ACTIVE[1])
                    pyglet.shapes.Rectangle(
                        x - SUBTAB_BAND_PAD * cw
                        + SUBTAB_BAND_SHIFT * cw,
                        row_y - ch * 0.6,
                        wcols + 2 * SUBTAB_BAND_PAD * cw,
                        ch * 1.2,
                        band_col).draw()
                tab_col = (S.STYLE_TAB_ACTIVE[0] if active
                           else S.STYLE_TAB[0])
                self._cached_label(
                    text, self._font_size, x, row_y, tab_col).draw()
                self._subtab_rects.append(
                    (name, x, row_y - ch * 0.6, wcols, ch * 1.2))
                x += wcols + SUBTAB_GAP * cw
            # content must start BELOW the subtab row (which occupies
            # CONTAINER_TOP_ROW itself)
            container_top = CONTAINER_TOP_ROW + 1
            
        # ---- scroll container ----
        lines = self._content_lines(self.tab)
        top_row, bot_row = self.container_rows(
            ph, wall, ch, top_row=container_top)
        view = bot_row - top_row + 1
        n = len(lines)
        max_off = max(0, n - view)
        off = int(min(self.wheel_scroll, max_off))
        if off < 0:
            off = 0
        self.wheel_scroll = off

        # keep the focused row inside the visible container: if focus
        # moved beyond the viewport, nudge the scroll so it's visible
        # (keyboard DOWN/UP must scroll like the wheel does)
        if 0 <= self.focus < n:
            pad = 0
            if self.focus < off + pad:
                self.wheel_scroll = max(0.0, self.focus - pad)
                off = int(self.wheel_scroll)
            elif self.focus >= off + view - pad:
                self.wheel_scroll = min(float(max_off),
                                        float(self.focus - view + 1))
                off = int(self.wheel_scroll)
        # ---- scrollbar: persistent rect pool (FIX: no per-frame
        #      Rectangle allocations; pool created once, mutated) ----
        # Thumb geometry: FRACTIONAL mapping. off ranges 0..max_off,
        # which can exceed the track's row count many times over, so
        # absolute off*ch positioning pegged the thumb at the bottom
        # long before the list ended. Map off/max_off onto the track
        # instead; thumb height = view/n share of the track.
        if max_off > 0:
            frac = off / float(max_off)
            if SB_ROW_GAP < 0.0:
                seg_h = ch * (1.0 + abs(SB_ROW_GAP))
            elif SB_ROW_GAP > 0.0:
                seg_h = max(ch * SB_MIN_SEG_H,
                            ch * (1.0 - SB_ROW_GAP))
            else:
                seg_h = ch
            sb_col = ncols + SCROLLBAR_COL if SCROLLBAR_COL >= 0 \
                else (ncols - INSET_RIGHT
                      + SCROLLBAR_COL + SCROLLBAR_X_OFFSET)
            sb_x = self._x(left, wall, sb_col)
            sb_w = cw * SCROLLBAR_W
            track_top = top_row + SCROLLBAR_TOP_GAP
            n_rows = bot_row - track_top + 1
            thumb_rows = max(SCROLLBAR_H,
                             int(round(n_rows * view / float(n))))
            travel = max(0, n_rows - thumb_rows)
            thumb_start = track_top + int(round(frac * travel))
            while len(self._sb_pool) < n_rows:
                self._sb_pool.append(pyglet.shapes.Rectangle(
                    sb_x, 0, sb_w, seg_h, SB_TRACK_COL))
            for r in range(n_rows):
                rect = self._sb_pool[r]
                is_thumb = thumb_start <= (track_top + r) \
                    < thumb_start + thumb_rows
                col = SB_THUMB_COL if is_thumb else SB_TRACK_COL
                ry = self._row_y(bottom, ph, wall, ch, track_top + r)
                rect.x = sb_x
                rect.y = ry - seg_h * 0.5
                rect.width = sb_w
                rect.height = seg_h
                rect.color = col
                rect.draw()

        # ---- visible content rows ----
        visible = lines[off:off + view]
        # publish live layout for wheel hit-testing + click routing
        self._hit_info = (top_row, off, lines,
                          (bottom, ph, wall, ch))
        self._row_hits = []            # (abs_line_idx, x0, y0, x1, y1)
        i = 0
        while i < len(visible):
            line = visible[i]
            if line is None:
                i += 1
                continue
            kind, text, val = line
            r = top_row + i
            abs_i = off + i           # absolute line index for focus
            # focus highlight band behind the focused focusable row;
            # ends BEFORE the scrollbar column so the band never
            # paints over track/thumb
            if self.focus == abs_i and self._focusable(line):
                row_y = self._row_y(bottom, ph, wall, ch, r)
                sb_col = (ncols + SCROLLBAR_COL
                          if SCROLLBAR_COL >= 0
                          else (ncols - INSET_RIGHT + SCROLLBAR_COL
                                + SCROLLBAR_X_OFFSET))
                fx0 = left + wall + cw * (INSET_LEFT - 1)
                fx1 = left + wall + cw * (sb_col - 1)
                pyglet.shapes.Rectangle(
                    fx0, row_y - ch * 0.5,
                    max(cw * 8, fx1 - fx0),   # never collapse to 0
                    ch,
                    FOCUS_BG if (i // 2) % 2 == 0 else FOCUS_BG_ALT
                ).draw()
            if kind == "block":
                j = i
                while j < len(visible) and visible[j] is not None \
                        and visible[j][0] == "block":
                    j += 1
                span = j - i
                col = TAB_BLOCK_COLORS.get(val, (90, 90, 90))
                r_bot = min(r + span - 1, bot_row)
                y_hi = self._row_y(bottom, ph, wall, ch, r) + ch * 0.5
                y_lo = self._row_y(bottom, ph, wall, ch, r_bot) \
                    - ch * 0.5
                pyglet.shapes.Rectangle(
                    left + wall + cw * (INSET_LEFT + 1),
                    y_lo,
                    pw - 2 * wall - cw * (2 * INSET_LEFT + 2),
                    max(0, y_hi - y_lo), col).draw()
                i = j
                continue
            if kind == "section":
                self.put(text, r, CTRL_LABEL_COL, (150, 146, 170),
                         left, wall, bottom, ph, wall, ch)
            elif kind == "text":
                self.put(text, r, CTRL_LABEL_COL, (196, 188, 230),
                         left, wall, bottom, ph, wall, ch)
            elif kind == "slot":
                focused_here = self.focus == abs_i
                mark = "\u2588\u2588 " if focused_here else "   "
                filled = val and self.slots[val[0]].get(val[1])
                st = (240, 234, 255) if focused_here \
                    else ((222, 218, 235) if filled
                          else (110, 106, 130))
                self.put(mark + text, r, CTRL_LABEL_COL, st,
                         left, wall, bottom, ph, wall, ch)
            elif kind == "btn":
                st = (240, 234, 255) if self.focus == abs_i \
                    else (196, 188, 230)
                self.put(text, r, CTRL_LABEL_COL, st,
                         left, wall, bottom, ph, wall, ch)
                # record the button's clickable rect for mouse clicks
                row_y = self._row_y(bottom, ph, wall, ch, r)
                bx0 = self._x(left, wall, CTRL_LABEL_COL)
                bx1 = bx0 + len(text) * cw
                self._row_hits.append(
                    (abs_i, bx0, row_y - ch * 0.5,
                     bx1, row_y + ch * 0.5))
            elif kind == "choice":
                idx, opts = val
                label = opts[idx] if 0 <= idx < len(opts) else "?"
                focused_here = self.focus == abs_i
                self.put(text, r, CTRL_LABEL_COL,
                         (240, 234, 255) if focused_here
                         else (222, 218, 235),
                         left, wall, bottom, ph, wall, ch)
                shown = short_text(label, CTRL_VALUE_COL + 28)
                self.put("< %s >" % shown, r, CTRL_VALUE_COL,
                         (196, 188, 230) if focused_here
                         else (110, 106, 130),
                         left, wall, bottom, ph, wall, ch)
            elif kind == "bindrow":
                aid, disp = val
                focused_here = self.focus == abs_i
                self.put(text, r, CTRL_LABEL_COL,
                         (240, 234, 255) if focused_here
                         else (222, 218, 235),
                         left, wall, bottom, ph, wall, ch)
                self.put(disp, r, CTRL_VALUE_COL, (110, 106, 130),
                         left, wall, bottom, ph, wall, ch)
            elif kind == "partslot":
                pi, sel, filled = val
                focused_here = self.focus == abs_i
                mark = "> " if (focused_here or sel) else "  "
                st = ((240, 234, 255) if focused_here
                      else ((222, 218, 235) if filled
                            else (110, 106, 130)))
                self.put(mark + text, r, CTRL_LABEL_COL, st,
                         left, wall, bottom, ph, wall, ch)
                row_y = self._row_y(bottom, ph, wall, ch, r)
                px0 = self._x(left, wall, CTRL_LABEL_COL)
                self._row_hits.append(
                    (abs_i, px0, row_y - ch * 0.5,
                     px0 + len(mark + text) * cw,
                     row_y + ch * 0.5))
            elif kind == "cmd":
                status, cs = val
                focused_here = self.focus == abs_i
                self.put(text, r, CTRL_LABEL_COL,
                         (240, 234, 255) if focused_here
                         else (196, 188, 230),
                         left, wall, bottom, ph, wall, ch)
                self.put(status, r, CTRL_VALUE_COL, (110, 106, 130),
                         left, wall, bottom, ph, wall, ch)
            else:
                ctl_kind, v = val
                self.put(text, r, CTRL_LABEL_COL, (222, 218, 235),
                         left, wall, bottom, ph, wall, ch)
                if ctl_kind == "bar":
                    nb = min(METER_BLOCKS,
                             max(4, ncols - INSET_RIGHT
                                 - CTRL_VALUE_COL))
                    fill = int(round(v * nb))
                    bar = ("\u2588" * fill + "\u2591" * (nb - fill))
                    self.put(bar, r, CTRL_VALUE_COL, (196, 188, 230),
                             left, wall, bottom, ph, wall, ch)
                    num_col = (CTRL_VALUE_COL + nb + 1
                               + METER_VALUE_X_OFFSET)
                    self.put("%.2f" % v, r, num_col, (110, 106, 130),
                             left, wall, bottom, ph, wall, ch)
                else:
                    state = "[ ON ]" if v else "[OFF]"
                    col = (120, 200, 140) if v else (110, 106, 130)
                    self.put(state, r, CTRL_VALUE_COL, col,
                             left, wall, bottom, ph, wall, ch)
            i += 1

        # ---- footer ----
        nrows = int((ph - 2 * wall) / ch)
        legend = LEGENDS.get(self.tab, "")
        if legend:
            # hide lyrics references from the menu legend
            parts = [seg for seg in legend.split("   ")
                     if "lyric" not in seg.lower()]
            legend = "   ".join(parts).strip()
            if legend:
                lns = wrap_cols(legend, ncols - 2 * INSET_LEFT
                                - BORDER_COLS - FOOTER_RIGHT_SLACK)
                frow0 = nrows - FOOTER_BOTTOM_PAD - FOOTER_ROWS
                for k, ln in enumerate(lns):
                    self.put(ln, frow0 + k, col_left(),
                             (170, 166, 190),
                             left, wall, bottom, ph, wall, ch)