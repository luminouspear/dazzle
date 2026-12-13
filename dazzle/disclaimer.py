# dazzle/disclaimer.py
# Second stage of the first-launch flow (all platforms): the
# photosensitivity/epilepsy disclaimer, shown after the welcome modal
# is accepted. Built on the reusable GridPanel (dazzle/grid_modal.py)
# — this file is content + behavior only.
#
# CONTRACT (2026-12-13, dan):
#   - Shown ONCE, on every platform, after welcome is acked (or
#     directly on launch if welcome_shown was already saved but this
#     disclaimer predates the user's install).
#   - Audio capture stays parked until the user acknowledges (same
#     gate as welcome; disclaimer.accept() is what finally calls
#     tap.start_now()).
#   - ACKNOWLEDGE + ESC + ENTER all accept: persist disclaimer_ack,
#     dismiss, start the app WITH the black veil gone (the veil is
#     owned by the modals — once they're done, visuals run clean).
#   - Mouse-clickable: same focus-band hit rect mechanism as welcome.
#
# Key routing: reuses app.welcome_modal (same duck-type interface as
# WelcomeModal), so input.py's existing intercept routes keys/clicks
# here with no changes.

import time

import pyglet

from .grid_modal import GridPanel, wrap_runs
from .windowing import save_settings

# ---------- tuning dials (match the welcome composition) ----------
HEADING = "health notice — flashing lights"
ACCEPT_LABEL = "   I ACCEPT   "
DECLINE_LABEL = "   EXIT APP   "

BOX_COLS = 72
PAD_X = 8
PAD_Y = 2
FONT_SIZE = 12
BOX_ROWS_MIN = 14
BTN_PAD_CELLS = 2

# Colors (same palette as welcome)
COL_TEXT = (240, 234, 255)
COL_EMPH = (255, 233, 116)          # amber — the load-bearing phrases
# v17 button focus states: focused band lights up, idle sits dim
COL_DIM = (150, 146, 166)
BAND_FOCUS = (52, 48, 74)
BAND_IDLE = (34, 32, 46)
BAND_DECLINE_FOCUSED = (74, 52, 52)
BAND_DECLINE_IDLE = (46, 34, 34)

# Copy: runs structure — odd indices are emphasized spans.
P1_PARTS = (
    "dazzle can produce rapidly flashing lights, stroboscopic effects, and sudden bursts of bright color. if you are epileptic or prone to seizures from flashing or sudden lights, or others nearby are, do not use this app.",
)
P2_PARTS = (
    "by pressing I ACCEPT below, you acknowledge that you are using "
    "dazzle at your own responsibility.",
)


class DisclaimModal:
    """Photosensitivity disclaimer modal (GridPanel-based)."""

    def __init__(self, app):
        self.app = app
        self.panel = GridPanel(
            app, box_cols=BOX_COLS, pad_x=PAD_X, pad_y=PAD_Y,
            font_size=FONT_SIZE, box_rows_min=BOX_ROWS_MIN,
            bg_opacity=None)
        self._btn_rect = None      # live framebuffer-px hit rect
        self._acc_rect = None      # I ACCEPT band hit rect
        self._dec_rect = None      # EXIT APP band hit rect
        # v17 SINGLE-FOCUS NAV: exactly ONE button is selected at a
        # time; LEFT/RIGHT (and TAB) cycle; ENTER/SPACE activate the
        # focused button; ESC = EXIT APP. Focus index: 0 = I ACCEPT
        # (safe default), 1 = EXIT APP.
        self._focus = 0

    # ---------- content model ------------------------------------------
    def _content(self):
        """Row plan mirrors welcome's: heading/gaps/paragraphs/button.
        Paragraphs are wrapped run-rows (emphasis preserved)."""
        items = [("heading", HEADING, 1), ("gap", None, 1)]
        for parts in (P1_PARTS, P2_PARTS):
            run_rows = wrap_runs(parts, 64)   # COPY_COLS width
            items.append(("runs", run_rows, len(run_rows)))
            items.append(("gap", None, 1))
        items.append(("buttons", (ACCEPT_LABEL, DECLINE_LABEL), 1))
        return items

    # ---------- layout -------------------------------------------------
    def _layout(self):
        items = self._content()
        total = sum(r for (_k, _p, r) in items)
        L = self.panel.layout(total)
        # no logo block here — the box is sized straight from content;
        # the fit loop is unnecessary (disclaimer copy is short), but
        # keep the guard in case someone lengthens the text later.
        return L, items

    # ---------- draw ---------------------------------------------------
    def draw(self):
        app = self.app
        w, h = app.win.get_framebuffer_size()
        now = time.monotonic()
        L, items = self._layout()
        ch = L["ch"]

        # veil while the disclaimer is up; it dies with the modal
        # (i.e. once acknowledged, the black background is gone).
        pyglet.shapes.Rectangle(0, 0, w, h, (0, 0, 0, 230)).draw()
        self.panel.draw_panel(L, now)

        row = 0                       # row 0 == padded top edge
        for kind, payload, nrows in items:
            if kind == "gap":
                row += nrows
            elif kind == "heading":
                self.panel.put_centered(L, row, payload,
                                        COL_TEXT)
                row += nrows
            elif kind == "runs":
                for rr in payload:
                    self.panel.put_runs(L, 0, row, rr,
                                        COL_TEXT, COL_EMPH)
                    row += 1
            elif kind == "buttons":
                # v17: two bands side by side, centered as a PAIR with
                # a gap; exactly ONE is focused (arrow cycling) — the
                # focused band lights up (full TEXT color + brighter
                # band), the unfocused one sits dim and desaturated.
                acc, dec = payload
                gap_cells = 4
                total_w = (len(acc) + 2 * BTN_PAD_CELLS + gap_cells
                           + len(dec) + 2 * BTN_PAD_CELLS)
                x = L["ccenter"] - total_w * L["cw"] * 0.5
                y = L["row_y"](row)
                self._acc_rect = self.panel.focus_band_at(
                    L, x, y, acc,
                    color=COL_TEXT if self._focus == 0
                    else COL_DIM,
                    band_color=BAND_FOCUS if self._focus == 0
                    else BAND_IDLE)
                x += ((len(acc) + 2 * BTN_PAD_CELLS + gap_cells)
                      * L["cw"])
                self._dec_rect = self.panel.focus_band_at(
                    L, x, y, dec,
                    color=COL_TEXT if self._focus == 1
                    else COL_DIM,
                    band_color=BAND_DECLINE_FOCUSED
                    if self._focus == 1 else BAND_DECLINE_IDLE)
                self._btn_rect = (self._acc_rect
                                  if self._focus == 0
                                  else self._dec_rect)
                row += nrows

    # ---------- input / lifecycle --------------------------------------
    def on_key(self, symbol, modifiers=0):
        """Swallow everything while up. v17 single-focus nav:
        LEFT/RIGHT (and TAB) cycle the selection between I ACCEPT and
        EXIT APP; ENTER/SPACE activates the FOCUSED button; ESC = EXIT
        APP (the destructive choice is the escape hatch, never the
        enter key)."""
        from pyglet.window import key as K
        if symbol in (K.LEFT, K.RIGHT, K.TAB):
            self._focus = 1 - self._focus
        elif symbol in (K.ENTER, K.NUM_ENTER, K.SPACE):
            (self.accept if self._focus == 0 else self.decline)()
        elif symbol == K.ESCAPE:
            self.decline()
        return True

    def on_mouse_press(self, x, y, button, modifiers=0):
        """I ACCEPT / EXIT APP are both clickable (side-by-side bands).
        Coordinates: window points -> framebuffer px before testing."""
        try:
            ww, wh = self.app.win.get_size()
            fw, fh = self.app.win.get_framebuffer_size()
            sx = (fw / float(ww)) if ww else 1.0
            sy = (fh / float(wh)) if wh else 1.0
        except Exception:
            sx = sy = 1.0
        fx, fy = x * sx, y * sy
        for rect, handler, idx in ((self._acc_rect, self.accept, 0),
                                   (self._dec_rect, self.decline, 1)):
            if rect is None:
                continue
            bx, by, bw, bh = rect
            if bx <= fx <= bx + bw and by <= fy <= by + bh:
                self._focus = idx     # clicking selects, then fires
                handler()
                return True
        return True                     # swallow all clicks while up

    def decline(self):
        """EXIT APP: the user declines the disclaimer — quit the
        application cleanly WITHOUT acknowledging. Nothing is started
        (capture was never gated on); the settings flag is NOT set,
        so the disclaimer reappears on next launch. Uses the same
        quit mechanism as the X button (on_window_close): raise the
        quit flag, break the Cocoa alt loop, hide the window."""
        app = self.app
        print("[disclaimer] declined — exiting app without starting",
              flush=True)
        self.panel.delete()
        app.welcome_modal = None
        app._quit_requested = True
        try:
            from .app import _break_alt_loop
            _break_alt_loop(app)
        except Exception as exc:
            print("[disclaimer] alt-loop break failed (%r)" % exc,
                  flush=True)
        try:
            app.win.set_visible(False)
        except Exception:
            pass

    def accept(self):
        """Persist the ack, dismiss, and RELEASE the app: audio starts
        (mac: the TCC prompt fires now, in front of the active window)
        and the black veil ends with the modal."""
        app = self.app
        app.settings["disclaimer_ack"] = True
        try:
            save_settings(app.settings)
        except Exception as exc:
            print("[disclaimer] could not persist disclaimer_ack "
                  "(%r)" % exc, flush=True)
        self.panel.delete()
        app.welcome_modal = None
        # v16 CHAIN (disclaimer FIRST): after the disclaimer is accepted,
        # the welcome modal (if unacked) is the next and final stage;
        # IT releases the gate and starts audio when IT is acked. If
        # welcome is already acked (--welcome-less relaunch of a
        # dialed install), start audio directly.
        # FORCED MODE (--welcome / DAZZLE_WELCOME=1): welcome_shown may
        # already be saved — the forced run must STILL show the welcome
        # stage so its accept() fires the macOS TCC reset (that reset
        # is the whole point of --welcome on mac). So the chain checks
        # the app's pending flag (which includes the forced override),
        # not just the persisted setting. (v16.1: the reversal broke
        # this — the chain consulted only welcome_needed(settings), so
        # --welcome runs skipped the welcome stage entirely and the
        # TCC reset never happened.)
        try:
            from .welcome import WelcomeModal, welcome_needed
            _forced = bool(getattr(app, "_welcome_pending", False))
            if _forced or welcome_needed(app.settings):
                app.welcome_modal = WelcomeModal(app)
        except Exception as exc:
            print("[disclaimer] welcome chain failed (%r) — starting "
                  "audio anyway" % exc, flush=True)
        if app.welcome_modal is None:
            try:
                app.tap.start_now()
            except Exception as exc:
                print("AUDIO: start after disclaimer failed (%r)" % exc,
                      flush=True)
