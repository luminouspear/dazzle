# dazzle/welcome.py
# First-launch welcome modal — built on the reusable GridPanel
# (dazzle/grid_modal.py). This file is CONTENT + BEHAVIOR only:
# the panel geometry, padding, animated frame and centered/focus-band
# primitives live in grid_modal.GridPanel.
#
# BEHAVIOR CONTRACT (approved 2026-12):
#   - Shown once, on first launch, on ALL platforms (mac/win/linux).
#   - Audio capture NEVER starts until the user acknowledges this
#     screen (privacy: win/linux users who just quit are never
#     listened to; mac users see the TCC prompt only after the ack).
#   - START and ESC both: mark welcome_shown in settings.json, dismiss
#     the modal, start the deferred AudioTap (mac: fires the genuine
#     macOS Screen Recording prompt via the Swift helper, in front of
#     the now-active window). START is also MOUSE-CLICKABLE.
#   - STARTUP --welcome (DAZZLE_WELCOME=1): force-show the modal on
#     any launch; on macOS the ack additionally wipes dazzle's own
#     TCC Screen Recording entry (clean re-auth, like a fresh install).
#
# TEXT CONTRACT (v14, dan's refinement):
#   - Platform-conditional: the Screen Recording paragraph shows on
#     macOS ONLY. Win/linux get a neutral one-liner instead — no mac
#     permission steps.
#   - Mac copy EMPHASIZES the concrete system steps (Open System
#     Settings, enable dazzle, restart the app) — rendered brighter
#     via put_runs emphasis (amber-tinted, same mono font).
#
# Key routing: input.on_key / input.on_mouse_press intercept while
# app.welcome_modal is set.

import os
import time
import sys

import pyglet

from .grid_modal import GridPanel, wrap_runs
from . import logo as LOGO
from .menu import _logo_brighten, wrap_text
from .windowing import save_settings


def _mac_tcc_reset():
    """--welcome ack (macOS): remove dazzle's OWN Screen Recording
    entry from the TCC privacy database so the next capture attempt
    prompts as a brand-new install (user's words: 'act like uninstall
    does' — drop from the settings list, re-add cleanly). Uses
    `tccutil reset ScreenCapture <bundle-id>`: per-app, other apps'
    grants untouched, the supported Apple CLI for this. Best effort —
    never blocks the ack flow if the tool or service is unavailable
    (e.g. odd macOS versions, running from a context without the
    bundle id registered)."""
    import subprocess
    bid = "net.dazzle.visualizer"   # keep in sync with build_mac_bundle
    try:
        res = subprocess.run(
            ["tccutil", "reset", "ScreenCapture", bid],
            capture_output=True, text=True, timeout=15)
        ok = res.returncode == 0
        print("[welcome] tccutil reset ScreenCapture %s -> rc=%d %s"
              % (bid, res.returncode,
                 (res.stdout or res.stderr).strip()[:120]),
              flush=True)
        return ok
    except Exception as exc:
        print("[welcome] tccutil reset failed (%r) — continuing"
              % exc, flush=True)
        return False

# ---------- tuning dials (character-grid units) ----------
# v14 FROZEN TUNING (2026-12-13): the values below are the approved
# canonical composition (dan's dialed defaults, tuned at a 1306x800
# framebuffer). The modal renders at EXACTLY these proportions at
# every window size — resizing only re-centers it, never scales it.
# Only edit values if the design itself changes.
HEADING = "welcome to dazzle"
NEXT_LABEL = "   START   "

BOX_COLS = 72              # outer box width in cells (incl. walls)
PAD_X = 8                  # content pad, cells, EACH side
PAD_Y = 2                  # content pad, rows, top AND bottom
COPY_COLS = 64             # copy wrap width, cells (frozen: v12 tune)
FONT_SIZE = 12             # welcome text pt (fixed, never scaled)
BOX_ROWS_MIN = 18          # grows with content if needed
LOGO_WIDTH_COLS = 80       # logo render width, cells (0 = auto-fit)
LOGO_FS_SCALE = 0.75       # logo font = panel font x this
LOGO_DX_FRAC = -0.50       # logo X offset, fraction of container w
LOGO_DY_FRAC = 0.0         # logo Y offset, fraction of container h
BTN_PAD_CELLS = 2          # button band padding each side, cells
DEFERRED_S = 86400.0       # AudioTap timer parked until ack (~1 day)

# Colors (menu palette; keep in one place so both text styles match)
COL_TEXT = (240, 234, 255)
COL_EMPH = (255, 233, 116)          # amber — system steps highlight

COPY_COMMON = (
    "dazzle reacts to whatever your computer is playing — Spotify, "
    "YouTube, a DJ set, or your input if you want. Frames are "
    "analyzed in memory to drive the visuals — nothing is recorded, "
    "saved, or sent anywhere.",
)
COPY_MAC = (
    "To hear system audio, macOS needs your one-time approval for "
    "Screen Recording. On the next screen, click ",
    "Open System Settings",
    ", enable ",
    "dazzle",
    ", then restart the app.",
)
COPY_OTHER = (
    "System audio is captured only after you press START below — "
    "nothing is accessed before that.",
)


def _runs_from_parts(parts):
    """Build (text, emphasized) runs for put_runs: odd indices are the
    emphasized spans (per COPY_MAC's structure)."""
    return [(t, i % 2 == 1) for i, t in enumerate(parts) if t]


def _wrap_runs(parts, cols):
    """Wrap COPY_MAC-style (text, emphasized) parts to `cols` cells,
    preserving per-run emphasis. Returns list of rows, each a list of
    (text, emphasized) runs."""
    rows = []
    cur = []          # runs on the current line
    cur_len = 0
    for text, emph in _runs_from_parts(parts):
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


def welcome_needed(settings):
    """True until the user has acked the welcome (persisted flag)."""
    return not bool(settings.get("welcome_shown", False))


class WelcomeModal:
    """Draws the first-launch welcome over the live window. Geometry
    comes from GridPanel; this class owns copy, logo and flow."""

    def __init__(self, app):
        self.app = app
        is_mac = sys.platform.startswith("darwin")
        self.panel = GridPanel(
            app, box_cols=BOX_COLS, pad_x=PAD_X, pad_y=PAD_Y,
            font_size=FONT_SIZE, box_rows_min=BOX_ROWS_MIN,
            bg_opacity=None)
        self._last_logo_paint = 0.0
        self._logo_cols = None
        self._logo_warned = False
        self._btn_rect = None      # live framebuffer-px hit rect
        # platform-conditional copy: mac gets the Screen Recording
        # paragraph with emphasized steps; others a neutral line.
        self._mac = is_mac

    # ---------- logo (same pipeline as the About tab) ----------------
    def _logo_rows(self, eff_cols, cw, ch):
        """Resample the .ans art to eff_cols WIDE; height follows the
        art's NATURAL aspect via LOGO._resample. Warns once, loudly,
        if the asset is missing/unparsable."""
        grid = LOGO._resample(eff_cols, cw, ch)
        if grid is None:
            if not self._logo_warned:
                self._logo_warned = True
                print("[welcome] LOGO RENDER EMPTY — asset missing or "
                      "unparsable at %s" % LOGO._ASSET, flush=True)
            return []
        rows = LOGO._to_text(grid)
        if not rows and not self._logo_warned:
            self._logo_warned = True
            print("[welcome] LOGO RENDER EMPTY after resample "
                  "(eff=%d)" % eff_cols, flush=True)
        return rows

    # ---------- content model ------------------------------------------
    def _content(self, L):
        """Row plan: list of (kind, payload, rows_consumed). Kinds:
        logo, heading, wrapped-copy-paragraph (plain), wrapped-runs
        (emphasized), gap, button. Row heights come from the shared
        panel cell pitch."""
        cw, ch = L["cw"], L["ch"]
        logo_fs = int(max(8, round(FONT_SIZE * LOGO_FS_SCALE)))
        inner_cells = BOX_COLS - 2 * PAD_X
        if LOGO_WIDTH_COLS > 0:
            eff = LOGO_WIDTH_COLS
        else:
            eff = max(24, min(96,
                              int(inner_cells / LOGO_FS_SCALE)))
        logo_rows = self._logo_rows(eff, cw, ch)
        items = []
        items.append(("logo", (logo_rows, logo_fs), len(logo_rows)))
        items.append(("gap", None, 1))
        items.append(("heading", HEADING, 1))
        items.append(("gap", None, 1))
        for para in COPY_COMMON:
            lines = wrap_text(para, COPY_COLS)
            items.append(("plain", lines, len(lines)))
            items.append(("gap", None, 1))
        if self._mac:
            run_rows = _wrap_runs(COPY_MAC, COPY_COLS)
            items.append(("runs", run_rows, len(run_rows)))
        else:
            lines = wrap_text(COPY_OTHER[0], COPY_COLS)
            items.append(("plain", lines, len(lines)))
        items.append(("gap", None, 1))
        items.append(("button", NEXT_LABEL, 1))
        return items

    # ---------- layout -------------------------------------------------
    def _layout(self):
        """Total rows -> GridPanel geometry."""
        w, h = self.app.win.get_framebuffer_size()
        # probe metrics first so the row plan is accurate
        self.panel.measure()
        cw, ch = self.panel._cw, FONT_SIZE * 14   # rough for resample
        probe_L = self.panel.layout(BOX_ROWS_MIN)
        items = self._content(probe_L)
        total = sum(r for (_k, _p, r) in items)
        # FIT LOOP: shrink font if the canonical composition can't
        # fit the window (emergency only — normal sizes never hit it)
        fs = FONT_SIZE
        for _fit in range(8):
            L = self.panel.layout(total)
            if L["ph"] <= h * 0.92 or fs <= 10:
                return L, items
            fs = max(10, fs - 2)
            self.panel.font_size = fs
            items = self._content(self.panel.layout(BOX_ROWS_MIN))
            total = sum(r for (_k, _p, r) in items)
        return L, items

    # ---------- draw ---------------------------------------------------
    def draw(self):
        app = self.app
        w, h = app.win.get_framebuffer_size()
        now = time.monotonic()
        L, items = self._layout()
        ch = L["ch"]
        cw = L["cw"]
        row_y = L["row_y"]
        ccenter = L["ccenter"]
        logo_dx = LOGO_DX_FRAC * L["cwidth"]
        logo_dy = LOGO_DY_FRAC * L["cheight"]

        # dim veil over the live visuals, then the panel
        pyglet.shapes.Rectangle(0, 0, w, h, (0, 0, 0, 230)).draw()
        self.panel.draw_panel(L, now)

        row = 0                       # row 0 == padded top edge
        for kind, payload, nrows in items:
            if kind == "gap":
                row += nrows
                continue
            if kind == "logo":
                logo_rows, logo_fs = payload
                if self._last_logo_paint + 0.033 <= now:
                    self._last_logo_paint = now
                    base = app.editor.wall_color
                    self._logo_cols = [
                        _logo_brighten(base, 0.5 + 0.5 * (
                            (now * 0.7 + i * 0.08
                             + self.panel._border_seed * 0.01)
                            % 1.0))
                        for i in range(len(logo_rows))]
                if logo_rows:
                    logo_lw = max(
                        float(getattr(self.panel.lab(r, logo_fs),
                                      "width", 0) or 0)
                        for r in logo_rows)
                    logo_x0 = ccenter - logo_lw * 0.5 + logo_dx
                    for i, line in enumerate(logo_rows):
                        if not line.strip():
                            continue
                        lab = self.panel.lab(line, logo_fs)
                        lab.x = logo_x0
                        lab.y = row_y(row + i) + logo_dy
                        lab.color = (self._logo_cols[i]
                                     if self._logo_cols else
                                     tuple(app.editor.wall_color))
                        lab.draw()
                row += nrows
            elif kind == "heading":
                self.panel.put_centered(L, row, payload, COL_TEXT)
                row += nrows
            elif kind == "plain":
                for line in payload:
                    if line:
                        self.panel.put(L, 0, row, line, COL_TEXT)
                    row += 1
            elif kind == "runs":
                for rr in payload:
                    self.panel.put_runs(L, 0, row, rr,
                                        COL_TEXT, COL_EMPH)
                    row += 1
            elif kind == "button":
                self._btn_rect = self.panel.focus_band(
                    L, row, payload, color=COL_TEXT)
                row += nrows

    # ---------- input / lifecycle --------------------------------------
    def on_key(self, symbol, modifiers=0):
        """Swallow everything while the modal is up; ENTER/ESC ack."""
        from pyglet.window import key as K
        if symbol in (K.ENTER, K.NUM_ENTER, K.SPACE, K.ESCAPE):
            self.accept()
        return True

    def on_mouse_press(self, x, y, button, modifiers=0):
        """START is clickable: any press inside the button band acks.
        Coordinates: pyglet delivers WINDOW-space (points) x/y while
        the modal computes FRAMEBUFFER-pixel geometry — convert before
        hit-testing (Retina scale ≠ 1 would otherwise miss clicks)."""
        r = self._btn_rect
        if r is None:
            return True
        try:
            ww, wh = self.app.win.get_size()
            fw, fh = self.app.win.get_framebuffer_size()
            sx = (fw / float(ww)) if ww else 1.0
            sy = (fh / float(wh)) if wh else 1.0
        except Exception:
            sx = sy = 1.0
        fx, fy = x * sx, y * sy
        bx, by, bw, bh = r
        if bx <= fx <= bx + bw and by <= fy <= by + bh:
            self.accept()
        return True                     # swallow all clicks while up

    def accept(self):
        """START and ESC both: persist the flag, dismiss, start audio.
        Under the --welcome startup mode (DAZZLE_WELCOME=1) macOS
        additionally wipes dazzle's own TCC Screen Recording entry so
        the following prompt is a clean re-authorization."""
        app = self.app
        app.settings["welcome_shown"] = True
        try:
            save_settings(app.settings)
        except Exception as exc:
            print("[welcome] could not persist welcome_shown (%r)"
                  % exc, flush=True)
        if sys.platform.startswith("darwin") \
                and os.environ.get("DAZZLE_WELCOME") == "1":
            _mac_tcc_reset()
        self.panel.delete()
        app.welcome_modal = None
        # v16: welcome is the FINAL stage — audio starts here.
        try:
            app.tap.start_now()
        except Exception as exc:
            print("AUDIO: start after welcome failed (%r)" % exc,
                  flush=True)
