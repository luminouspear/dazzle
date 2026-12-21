# dazzle/eq_menu.py
#
# The CTRL+; EQ-tuning modal — a character-grid knob board for the
# audio response model, in the style of monitor_menu.py (GridPanel,
# animated pixel frame, keys fully swallowed while open).
#
# Knobs (all live: they mutate the loaded tuning values AND the
# running audio pipeline's globals; persisted to audio_tuning.json).
# SHIP DEFAULTS are baked into dazzle/audio.py — the tuning file only
# overrides knobs the user (or Dan) has actually turned, so deleting
# audio_tuning.json restores factory behavior.
#
# Keys: UP/DOWN select knob; LEFT/RIGHT adjust (HOLD to iterate —
# OS key-repeat fires repeated events; fast repeats apply a finer
# step so the value lands precisely); CTRL+LEFT/RIGHT coarse x5.
# R resets the selected knob; A resets all; MOUSE: click a row to
# select it, drag horizontally to scrub its value. ENTER confirms
# and closes (two presses: the first arms, the second commits);
# ESC closes without ceremony (changes were already saved live).
#
# Persistence: extends audio_tuning.json with eq_* keys. Missing keys
# -> the audio module's shipped defaults. The worker picks new values
# up via the module globals (thread pipeline) or at next respawn
# (subprocess pipeline).

import json
import math
import os
import time

import pyglet
from pyglet.window import key as K

from .grid_modal import GridPanel

# ---- tuning (visual parity with monitor_menu) ----
BOX_COLS = 72
PAD_X = 4
PAD_Y = 2
FONT_SIZE = 12
BOX_ROWS_MIN = 20

COL_TEXT = (240, 234, 255)
COL_YELLOW = (255, 233, 116)
COL_DIM = (150, 144, 170)
COL_GREEN = (140, 255, 140)

BAR_W = 40            # cells in the value bar
DRAG_PX = 500.0       # mouse px for a full min->max sweep
SAVE_MIN_GAP = 0.25   # throttle: min seconds between tuning-file writes
CONFIRM_WINDOW = 1.5  # double-ENTER window (s)
FAST_REPEAT_S = 0.18  # arrival gap under which a press is key-repeat

# audio-module constant each knob maps to
_CONST_OF = {
    "eq_db_min": "EQ_DB_MIN",
    "eq_db_max": "EQ_DB_MAX",
    "eq_move_span": "EQ_MOVE_SPAN",
    "eq_move_max": "EQ_MOVE_MAX",
    "eq_bar_base": "EQ_BAR_BASE",
    "eq_bar_span": "EQ_BAR_SPAN",
    "eq_env_rise": "RESP_ENVELOPE_ALPHA",
    "eq_env_fall": "RESP_ENV_FALL_ALPHA",
    "eq_attack": "ATTACK_BLEND",
    "eq_release": "RELEASE_BLEND",
}

# knob table: (key, label, min, max, default, fmt, units, step)
KNOBS = [
    ("eq_db_min",  "DB FLOOR (silence)", -60.0, 0.0,  -21.0,
     "%+.1f", "dBFS", 0.5),
    ("eq_db_max",  "DB CEIL (full bars)", -60.0, 0.0,  -6.0,
     "%+.1f", "dBFS", 0.5),
    ("eq_move_span", "MOVE SPAN (boost rate)", 1.0, 12.0, 6.0,
     "%.1f", "dB", 0.1),
    ("eq_move_max",  "MOVE MAX (boost cap)", 0.0, 1.0, 0.8,
     "%.2f", "", 0.01),
    ("eq_bar_base",  "BAR BASE (loud floor)", 0.0, 1.0, 0.40,
     "%.2f", "", 0.01),
    ("eq_bar_span",  "BAR SPAN (dynamics)", 0.0, 1.0, 0.60,
     "%.2f", "", 0.01),
    ("eq_env_rise",  "ENV RISE (tier bloom)", 0.002, 0.05, 0.01,
     "%.3f", "", 0.002),
    ("eq_env_fall",  "ENV FALL (tier decay)", 0.02, 0.5, 0.15,
     "%.2f", "", 0.01),
    ("eq_attack",    "ATTACK (bar rise)", 0.1, 0.95, 0.6,
     "%.2f", "", 0.01),
    ("eq_release",   "RELEASE (bar fall)", 0.01, 0.5, 0.10,
     "%.2f", "", 0.01),
]


def _audio():
    from . import audio
    return audio


class EqMenu:
    """CTRL+; modal. Live-adjacent to the audio pipeline."""

    def __init__(self, app):
        self.app = app
        self.panel = GridPanel(app, BOX_COLS, PAD_X, PAD_Y, FONT_SIZE,
                               box_rows_min=BOX_ROWS_MIN,
                               max_frac=0.8)
        self.sel = 0
        # current values: from audio module constants, then overlaid
        # with any persisted tuning-file overrides
        a = _audio()
        stored = self._load()
        self.vals = {}
        for key, _lab, lo, hi, dflt, _f, _u, _s in KNOBS:
            const = _CONST_OF[key]
            v = float(stored.get(key, getattr(a, const, dflt)))
            self.vals[key] = min(max(v, lo), hi)
        self._toast = None
        self._toast_until = 0.0
        self._last_adj = 0.0          # last left/right arrival (repeat det.)
        self._last_save = 0.0         # throttle tuner
        self._dirty = False
        self.phase = "knobs"          # knobs | confirm
        self._confirm_at = 0.0
        # mouse state
        self._rows_geo = []           # [(idx, y_center, half_h)]
        self._drag = None             # knob index being mouse-dragged
        self._last_drag_t = 0.0

    # ---------- persistence ----------
    def _load(self):
        a = _audio()
        try:
            from .constants import DATA_DIR
            path = os.path.join(DATA_DIR, a.TUNING_FILE)
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return {}

    def _save(self, force=False):
        now = time.monotonic()
        if not force and now - self._last_save < SAVE_MIN_GAP:
            self._dirty = True
            return
        self._last_save = now
        self._dirty = False
        a = _audio()
        try:
            from .constants import DATA_DIR
            path = os.path.join(DATA_DIR, a.TUNING_FILE)
            # preserve unrelated keys (mic_floor_bias_db)
            try:
                with open(path, "r", encoding="utf-8") as f:
                    data = json.load(f)
            except Exception:
                data = {}
            data.update(self.vals)
            with open(path, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2)
        except Exception as exc:
            print("EQ MENU: save failed: %r" % exc, flush=True)

    # ---------- live apply ----------
    def _apply(self, key):
        """Push the value into the RUNNING audio pipeline."""
        a = _audio()
        setattr(a, _CONST_OF[key], float(self.vals[key]))

    def apply_all(self):
        for key, *_rest in KNOBS:
            self._apply(key)

    # ---------- value mutation (single funnel for keys + mouse) ------
    def _set(self, key, v, toast=True):
        lo = hi = step = None
        for k, _l, klo, khi, kd, kf, ku, ks in KNOBS:
            if k == key:
                lo, hi, step, fmt, units = klo, khi, ks, kf, ku
                break
        # quantize to the knob's own step so granular knobs can move
        # in fine increments (the old fixed 0.5 quantize made them
        # jump in half-unit blocks)
        v = min(max(v, lo), hi)
        v = round(v / step) * step
        v = min(max(v, lo), hi)
        self.vals[key] = v
        self._apply(key)
        self._save()
        if toast:
            self._toast_now("%s  %s %s" % (key.upper(), fmt % v, units))

    def _reset_one(self):
        key, _l, _lo, _hi, dflt, _f, _u, _s = KNOBS[self.sel]
        self.vals[key] = dflt
        self._apply(key)
        self._save(force=True)
        self._toast_now("%s RESET" % key.upper())

    def _reset_all(self):
        for key, _l, _lo, _hi, dflt, _f, _u, _s in KNOBS:
            self.vals[key] = dflt
            self._apply(key)
        self._save(force=True)
        self._toast_now("ALL KNOBS RESET")

    # ---------- keys ----------
    def on_key(self, symbol, modifiers=0):
        ctrl = bool(modifiers & K.MOD_CTRL)
        now = time.monotonic()

        if self.phase == "confirm":
            # double-ENTER: second press inside the window commits +
            # closes; anything else disarms back to the knob board.
            if symbol in (K.ENTER, K.NUM_ENTER):
                if now - self._confirm_at <= CONFIRM_WINDOW:
                    self._save(force=True)
                    self._toast_now("EQ TUNING SAVED")
                    self.close()
                else:
                    self._confirm_at = now   # re-arm
                return True
            if symbol == K.ESCAPE:
                self.phase = "knobs"
                return True
            self.phase = "knobs"             # any other key disarms
            # fall through to normal handling

        if symbol in (K.LEFT, K.RIGHT):
            dirn = 1 if symbol == K.RIGHT else -1
            key, _l, _lo, _hi, _d, _f, _u, kstep = KNOBS[self.sel]
            # HOLD-TO-ITERATE: OS key-repeat re-delivers presses; a
            # fast arrival is a repeat -> finer step for precision,
            # slow (fresh press) -> full step. CTRL multiplies x5.
            gap = now - self._last_adj
            self._last_adj = now
            step = kstep * (0.35 if gap < FAST_REPEAT_S else 1.0)
            if ctrl:
                step *= 5.0
            self._set(key, self.vals[key] + dirn * step)
            return True
        if symbol == K.UP:
            self.sel = (self.sel - 1) % len(KNOBS)
            return True
        if symbol == K.DOWN:
            self.sel = (self.sel + 1) % len(KNOBS)
            return True
        if symbol == K.R:
            self._reset_one()
            return True
        if symbol == K.A:
            self._reset_all()
            return True
        if symbol in (K.ENTER, K.NUM_ENTER):
            # first ENTER: arm the confirm (visible hint below)
            self.phase = "confirm"
            self._confirm_at = now
            self._toast_now("PRESS ENTER AGAIN TO CONFIRM")
            return True
        if symbol == K.ESCAPE:
            self.close()
            return True
        return True    # swallow everything while the modal is up

    def close(self):
        self._save(force=True)
        self.app.eq_menu = None

    def _toast_now(self, text):
        self._toast = text
        self._toast_until = time.monotonic() + 1.6

    # ---------- mouse ----------
    def on_mouse_press(self, x, y):
        for idx, cy, hh in self._rows_geo:
            if abs(y - cy) <= hh:
                if self.sel == idx:
                    self._drag = idx      # second click on row: scrub
                else:
                    self.sel = idx        # first click: just select
                return True
        return True    # swallow clicks anywhere while open

    def on_mouse_drag(self, x, y, dx):
        self._last_drag_t = time.monotonic()
        if self._drag is None:
            return
        key, _l, lo, hi, _d, _f, _u, _s = KNOBS[self._drag]
        self.sel = self._drag
        self._set(key, self.vals[key] + dx * (hi - lo) / DRAG_PX,
                  toast=False)

    def _maybe_end_drag(self, now):
        # no on_mouse_release is routed by windowing: end the scrub
        # when drag events stop arriving (also covers quick click).
        if self._drag is not None and now - self._last_drag_t > 0.3:
            self._drag = None

    # ---------- drawing ----------
    def _rows_needed(self):
        return len(KNOBS) + 6

    def draw(self):
        app = self.app
        w, h = app.win.get_framebuffer_size()
        now = time.monotonic()
        self._maybe_end_drag(now)
        L = self.panel.layout(self._rows_needed())
        pyglet.shapes.Rectangle(0, 0, w, h, (0, 0, 0, 230)).draw()
        self.panel.draw_panel(L, now)
        p = self.panel
        p.put_centered(L, 0, "eq tuning  —  ctrl+;", COL_TEXT)
        p.put_centered(L, 1, "up/down select  left/right adjust"
                             " (hold to iterate)  drag row  "
                             "r reset  enter confirm",
                       COL_DIM)
        # live audio level reference + tier preview
        a = _audio()
        data = getattr(app, "_tap_cache", None)
        lvl = prev = ""
        if data and data.get("rms"):
            try:
                db_now = 20.0 * math.log10(
                    max(float(data["rms"]), 1e-7))
                lvl = "input %.1f dBFS" % db_now
                t_abs = min(max(
                    (db_now - a.EQ_DB_MIN)
                    / (a.EQ_DB_MAX - a.EQ_DB_MIN), 0.0), 1.0)
                prev = "tier %.2f" % t_abs
            except Exception:
                pass
        if lvl:
            p.put_centered(L, 2, ("%s   %s" % (lvl, prev)).strip(),
                           COL_GREEN)
        # knob rows (+ remember their hit bands for the mouse)
        row = 4
        self._rows_geo = []
        for i, (key, label, lo, hi, dflt, fmt, units, _step) in enumerate(KNOBS):
            v = self.vals[key]
            frac = (v - lo) / (hi - lo) if hi > lo else 0.0
            cells = int(round(frac * BAR_W))
            bar = "#" * cells + "." * (BAR_W - cells)
            line = "%-22s %s %s %-6s %s" % (
                label, ">" if i == self.sel else " ",
                bar, fmt % v, units)
            col = COL_YELLOW if i == self.sel else COL_TEXT
            if abs(v - dflt) < 1e-9 and i != self.sel:
                col = COL_DIM
            p.put_centered(L, row, line, col)
            self._rows_geo.append(
                (i, L["row_y"](row), L["ch"] * 0.5))
            row += 1
        # toast / confirm hint
        if self.phase == "confirm":
            p.put_centered(L, row + 1,
                           "ENTER again to confirm & close "
                           "(esc to keep tuning)", COL_GREEN)
        elif self._toast and now < self._toast_until:
            p.put_centered(L, row + 1, self._toast, COL_GREEN)
        p.put_centered(L, row + 2,
                       "macOS: changes are live (thread pipeline)"
                       "  —  persisted to audio_tuning.json",
                       COL_DIM)
