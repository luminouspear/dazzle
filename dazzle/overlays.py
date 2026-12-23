# dazzle/overlays.py
# Screen-space UI drawn after the render pass: HUD, visualization
# list, quit confirmation, preset toast, and the lyrics overlay.
# Restyled to match the TUI editor: mono font, yellow/purple palette.
# 'editor_bold' setting force-bolds ALL overlay text (accessibility).
import os
import sys
import time

import pyglet
import pyglet.text.layout  # noqa: F401  (TextLayout home; pyglet lazy-loads)

from .constants import (APP_NAME, TEXT_COL, TEXT_DIM, VAL_COL,
                        FRAME_COL)
from .keybinds import bindings, _DEFAULTS
from . import clock as clock_mod

MONO = "Spline Sans Mono"
# The true bold face of MONO. Quartz ignores weight= for the bundled
# family (falls back to regular — ink pixels identical), so on macOS
# the bold span in the QWERTY line is addressed by the postscript name
# of SplineSansMono-Bold.ttf (registered by dazzle.fonts at startup).
# Windows/DirectWrite resolves ONLY family names (FindFamilyName) and
# picks the face via the bold flag, so there we must pass the family
# name plus bold=True — the PS name asserts out in dwrite/__init__.py.
MONO_BOLD = "SplineSansMono-Bold" if sys.platform == "darwin" \
    else "Spline Sans Mono"
WIN_BOLD_FLAG = sys.platform != "darwin"

# editor palette mapped to overlay roles
C_TITLE   = TEXT_COL          # bright text
C_ACCENT  = VAL_COL           # yellow: values, selection, titles
C_HEADER  = FRAME_COL         # purple: section headers
C_DIM     = TEXT_DIM          # legends, hints
C_HIGHLIGHT = (140, 255, 170, 230)

BAR_WIDTH = 24
# Fallback advance (px) if pyglet can't measure the face (no GL context
# yet, font missing, etc.). Prefer measure_advance(): it asks the loaded
# font for the real glyph advance at the HUD's current font size, so the
# layout self-corrects for ANY face or size.
PIXELS_PER_CHAR = 6            # fallback only; see measure_advance()
LIST_ROW_PITCH = 18           # px between list rows

_ADVANCE_CACHE = {}


def measure_advance(family=None, size=11, sample="M"):
    """Right-side advance in px of one glyph in `family` at `size`,
    measured from the actually-loaded face (pyglet font metrics).
    Falls back to PIXELS_PER_CHAR when measurement is impossible (no
    rendered/loaded face yet, e.g. before the window exists).
    Results are cached per (family, size).
    """
    key = (family or MONO, size)
    if key in _ADVANCE_CACHE:
        return _ADVANCE_CACHE[key]
    adv = PIXELS_PER_CHAR
    try:
        face = pyglet.font.load(family or MONO, size=size)
        glyphs, _pos = face.get_glyphs(sample)
        if glyphs:
            adv = max(1.0, float(glyphs[0].advance))
    except Exception:
        adv = PIXELS_PER_CHAR
    _ADVANCE_CACHE[key] = adv
    return adv

LEGEND_TITLE = "(N) Next    (B) Previous    (SPACE) Clear"
LEGEND_PRESETS = "(-) Prev config    (+) Next config    (`) Random " \
                 "config    (digits) Save/Load slots"
LEGEND_GLOBAL = "(A/Shift+A) Auto-random: %s      (TAB) Editor    " \
                "(H) Hide Overlay"
LEGEND_MODE = ("(A/SHIFT+A) Auto-random: %s   (`) Random   "
               "(SHIFT+`) Random scene   "
               "(SHIFT+Q/W/E/R/T/Y) Cycle backwards   "
               "(CTRL+Q/W/E/R/T/Y) Lock")
LEGEND_CHANNEL = ("Q-W-E-R-T-Y select channel   UP/DOWN amount   "
                  "LEFT/RIGHT cycle")

_FORCE_BOLD = False

# ---- HUD UI SCALE (accessibility, retina/small-text fix) ----
# Multiplier applied to every overlay label's font size. Persisted
# in settings as "hud_scale"; the menu offers fixed steps. The
# effective scale is clamped sane and anything <= 0 falls back 1.0.
HUD_SCALE_KEY = "hud_scale"
HUD_SCALE_CHOICES = [0.8, 1.0, 1.25, 1.5, 2.0]


def get_hud_scale(settings=None):
    """Read + clamp the HUD scale from a settings dict (or None ->
    1.0). Tolerant of missing/corrupt values."""
    try:
        v = float((settings or {}).get(HUD_SCALE_KEY, 1.0))
    except (TypeError, ValueError):
        v = 1.0
    return min(max(v, 0.5), 3.0) if v > 0 else 1.0


def _hs(fs, scale):
    """Scale one font size, minimum 9pt so 0.8x never becomes
    unreadable."""
    return max(9, int(round(fs * scale)))

CHANNEL_NAMES = ["LOW", "LOW-MID", "MID", "HIGH-MID", "HIGH"]


def set_overlay_bold(on):
    global _FORCE_BOLD
    _FORCE_BOLD = bool(on)


def make_label(text="", font_size=11, x=0, y=0, color=C_TITLE,
               anchor_x="left", anchor_y="center", width=None,
               bold=True, dpi=96):
    # All overlay text is bold by design (readability at 11px on a
    # visualizer); the bold kwarg is kept for compatibility but the
    # accessibility force-bold always wins anyway.
    bold = True
    kwargs = dict(font_size=font_size, x=x, y=y, color=color,
                  anchor_x=anchor_x, anchor_y=anchor_y, dpi=dpi,
                  font_name=MONO)
    if width is not None:
        kwargs["width"] = width
        kwargs["multiline"] = True
    if bold:
        try:
            return pyglet.text.Label(text, weight="bold", **kwargs)
        except TypeError:
            return pyglet.text.Label(text, bold=True, **kwargs)
    return pyglet.text.Label(text, **kwargs)


class RichHudLabel:
    """HUD text label with per-range bold support.

    Backed by a FormattedDocument + TextLayout (pyglet's rich text
    path) instead of a plain Label, so the QWERTY line can bold only
    the selected slot pair (scenes.md §12). Exposes exactly the
    subset of the Label API the HUD code uses: .text, .width,
    .font_size, .line_height, .content_height, .x, .y, .draw(),
    .delete(), plus set_text(text, bold_span).
    """

    def __init__(self, text="", font_size=11, x=0, y=0, color=C_TITLE,
                 anchor_x="left", anchor_y="center", width=None,
                 dpi=96):
        self.font_size = font_size
        self._x, self._y = x, y
        self._width = width
        self._text = text
        # Colors here are RGB tuples (pyglet Labels accept RGB or RGBA
        # via their own normalization); pad to RGBA for the document.
        c = tuple(color) + (255,) * (4 - len(color))
        self._base_style = {
            "font_name": MONO, "font_size": font_size, "dpi": dpi,
            "bold": False, "color": c}
        self._layout = pyglet.text.layout.TextLayout(
            self._make_doc(), x=x, y=y, width=width,
            anchor_x=anchor_x, anchor_y=anchor_y, multiline=True)

    def _make_doc(self):
        doc = pyglet.text.document.FormattedDocument()
        doc.text = self._text
        doc.set_style(0, len(self._text), self._base_style)
        return doc

    def set_text(self, text, bold_span=None):
        """Replace the plain text; bold_span is an optional
        (start, end) character range rendered bold (scenes.md §12)."""
        if bold_span is None:
            self.text = text
            return
        self._layout.begin_update()
        try:
            self._doc = self._make_doc_for(text)
            if bold_span:
                # scenes.md §12: bold the selected pair via the true
                # bold face. On macOS that is the postscript name
                # (Quartz ignores the weight flag for the bundled
                # family); on Windows/DirectWrite it is the family
                # name plus bold=True (PS names are not resolvable).
                bs = dict(self._base_style)
                bs["font_name"] = MONO_BOLD
                bs["bold"] = WIN_BOLD_FLAG
                self._doc.set_style(bold_span[0], bold_span[1], bs)
            self._layout.document = self._doc
            self._text = text
        finally:
            self._layout.end_update()

    def _make_doc_for(self, text):
        doc = pyglet.text.document.FormattedDocument()
        doc.text = text
        doc.set_style(0, len(text), self._base_style)
        return doc

    @property
    def document(self):
        return self._layout.document

    @property
    def text(self):
        return self._text

    @text.setter
    def text(self, value):
        self._layout.begin_update()
        try:
            self._layout.document = self._make_doc_for(value)
            self._text = value
        finally:
            self._layout.end_update()

    @property
    def width(self):
        return self._width

    @width.setter
    def width(self, value):
        self._width = value
        self._layout.width = value

    @property
    def x(self):
        return self._layout.x

    @x.setter
    def x(self, value):
        self._layout.x = value

    @property
    def y(self):
        return self._layout.y

    @y.setter
    def y(self, value):
        self._layout.y = value

    @property
    def line_height(self):
        return getattr(self._layout, "line_height", None)

    @property
    def content_height(self):
        return getattr(self._layout, "content_height", None)

    def draw(self):
        self._layout.draw()

    def delete(self):
        try:
            self._layout.delete()
        except Exception:
            pass
        self._layout = None


_HUD_BLIT_FRAG = """#version 330 core
in vec2 v_uv;
out vec4 frag;
uniform sampler2D u_tex;
uniform float u_yrange;   // band_h / screen_h: sample only the band
void main() {
    frag = texture(u_tex, vec2(v_uv.x, v_uv.y * u_yrange));
}
"""

_HUD_BLIT_VERT = """#version 330 core
in vec2 in_pos;
out vec2 v_uv;
void main() {
    v_uv = in_pos * 0.5 + 0.5;
    gl_Position = vec4(in_pos, 0.0, 1.0);
}
"""

class Overlays:
    _HUD_REBUILD_INTERVAL = 0.05   # HUD text rebuilds at most 20 Hz

    def __init__(self):
        self._init_labels()
        # HUD band-blit state: the HUD occupies only a band at the top
        # of the screen, so the offscreen texture is only that band
        # tall and the per-frame blit covers just that band — a
        # fraction of the pixel work of a fullscreen 1920x1080 resolve.
        self._hud_band_h = None       # texture height in px
        self.clock = clock_mod.ClockOverlay()
        self._hud_blit = None         # (prog, quad, vao), built lazily

    def _ensure_hud_blit(self, ctx):
        """Own blit pipeline: clip-space passthrough quad. The HUD is
        rendered into a full-size offscreen texture (so pyglet's
        framebuffer-sized projection is correct), and the per-frame
        blit covers only the bottom band, sampling that band 1:1."""
        if self._hud_blit is None:
            import numpy as np
            import moderngl
            prog = ctx.program(vertex_shader=_HUD_BLIT_VERT,
                               fragment_shader=_HUD_BLIT_FRAG)
            quad = ctx.buffer(np.array(
                [-1, -1, 1, -1, -1, 1, 1, 1], dtype="f4").tobytes())
            vao = ctx.vertex_array(prog, [(quad, "2f", "in_pos")])
            self._hud_blit = (prog, quad, vao)
        return self._hud_blit

    def _init_labels(self):
        """All persistent labels are created here so set_bold() and
        set_hud_scale() can rebuild them all."""
        sc = get_hud_scale(getattr(self, "_hud_scale_settings", None))
        # Rich label: supports per-range bold for the QWERTY line
        # (scenes.md §12). Same ctor surface as make_label minus the
        # unused bold kwarg.
        self.hud_label = RichHudLabel(
            "", font_size=_hs(11, sc), x=10, y=10, width=1400,
            color=C_TITLE, anchor_y="bottom")
        self.list_rows = []
        for i in range(16):
            sh = make_label("", font_size=_hs(13, sc), x=41, y=619,
                            width=700, color=(0, 0, 0, 200),
                            anchor_y="top")
            tx = make_label("", font_size=_hs(13, sc), x=40, y=620,
                            width=700, color=C_HIGHLIGHT,
                            anchor_y="top")
            # disabled variant: red + italic (selectable-list popups).
            # Italicized separately from the normal row label; shadows
            # share the red tone (dimmer) so the row reads clearly off.
            dsh = make_label("", font_size=_hs(13, sc), x=41, y=619,
                             width=700, color=(0, 0, 0, 200),
                             anchor_y="top")
            dtx = make_label("", font_size=_hs(13, sc), x=40, y=620,
                             width=700, color=(255, 90, 90, 210),
                             anchor_y="top")
            for lab in (dsh, dtx):
                lab.italic = True
            self.list_rows.append((sh, tx, dsh, dtx))
        # Row-text cache (dan, 2026-12-22): every .text assignment on
        # a pyglet label reallocates its glyph vertex domain and
        # dirties a GL buffer; commit() on that buffer STALLED THE
        # DRIVER 9s+ when the scene preview's shader swaps stacked on
        # top of per-frame text churn (60 rows re-set per frame). Set
        # text ONLY when it actually changed; y-positions are tracked
        # separately (cheap attr, no GL cost).
        self._list_row_cache = [None] * 64   # per label slot: last text
        self._list_row_y = [None] * 64       # per label slot: last y
        self.list_header_shadow = make_label(
            "", font_size=_hs(13, sc), x=41, y=641, width=700,
            color=(0, 0, 0, 200), anchor_y="top")
        self.list_header = make_label(
            "", font_size=_hs(13, sc), x=40, y=642, width=700,
            color=C_ACCENT, anchor_y="top")
        self.confirm_label = make_label(
            "", font_size=_hs(18, sc), x=0, y=0, color=C_ACCENT,
            anchor_x="center")
        self.confirm_sub_label = make_label(
            "", font_size=_hs(12, sc), x=0, y=0, color=C_DIM,
            anchor_x="center", bold=False)
        self.toast_label = make_label(
            "", font_size=_hs(16, sc), x=0, y=0, color=C_ACCENT,
            anchor_x="center")
        # fire meter: separate label so its color can lerp white->orange
        self.fire_label = make_label(
            "", font_size=_hs(11, sc), x=10, y=10, color=C_TITLE,
            anchor_y="bottom", width=1400)
        self.fire_frac = 0.0
        self.fire_text = None
        self._toast_shown = ""

    def _rebuild_scaled_labels(self):
        """Delete + recreate every persistent label at the CURRENT
        scale/bold state. Single shared path for set_bold(),
        set_hud_scale(), and the first-frame persisted-scale apply."""
        for lab in (self.hud_label, self.toast_label,
                    self.confirm_label, self.confirm_sub_label,
                    self.list_header, self.list_header_shadow,
                    self.fire_label):
            lab.delete()
        for sh, tx, dsh, dtx in self.list_rows:
            sh.delete()
            tx.delete()
            dsh.delete()
            dtx.delete()
        self._init_labels()

    def set_hud_scale(self, scale, settings=None):
        """Menu 'hud scale' control: rebuild every persistent label
        at the new scale and persist the choice."""
        try:
            scale = float(scale)
        except (TypeError, ValueError):
            scale = 1.0
        scale = min(max(scale, 0.5), 3.0)
        self._hud_scale_settings = settings
        if settings is not None:
            settings[HUD_SCALE_KEY] = scale
        self._hud_scale_cur = scale
        self._rebuild_scaled_labels()

    def set_bold(self, on):
        """Editor 'bold' toggle: force-bold all overlay text
        (accessibility). Rebuilds every persistent label."""
        set_overlay_bold(on)
        self._rebuild_scaled_labels()

    # ------------- HUD helpers -------------
    @staticmethod
    def _bar(level):
        return "█" * int(min(level, 1.0) * BAR_WIDTH)

    def _mode_pair_text(self, app, scene_obj, slot):
        from pyglet.window import key as K
        key_names = {K.Q: "Q", K.W: "W", K.E: "E",
                     K.R: "R", K.T: "T", K.Y: "Y"}
        letters = [key_names[k] for k in
                   (K.Q, K.W, K.E, K.R, K.T, K.Y)]
        opt = scene_obj.OPTS[slot]
        name = opt.get("name", "?")
        labels = opt.get("labels", [])
        val = app.mode_value(slot)
        pos = 0
        values = opt.get("values", [val])
        if values:
            pos = min(range(len(values)),
                      key=lambda j: abs(values[j] - val))
        total = max(len(labels), len(values), 1)
        counter = "(%d/%d)" % (pos + 1, total) if total > 1 else ""
        label = labels[pos] if pos < len(labels) else "%.2f" % val
        if label == "-":
            hook = getattr(scene_obj, "action_slot_label", None)
            if callable(hook):
                label = hook(slot)
        locks = getattr(app, "mode_locks", []) or []
        locked = slot < len(locks) and locks[slot]
        letter = letters[slot] if slot < len(letters) else "?"
        if locked:
            letter = "*" + letter
        # scenes.md §12: "(X/Y) (Q) NAME [ PROPERTY ]" — single spaces;
        # the counter is padded to 7 chars so the letter column stays
        # aligned with unselected pairs.
        parts = []
        if counter:
            parts.append(counter.ljust(7))
        parts.append("(%s) %s [ %s ]" % (letter, name, label))
        return " ".join(parts)

    def draw_clock(self, app):
        """Clock overlay: rebuilds at 1 Hz into its own offscreen
        texture, then blits only the text's bounding box per frame."""
        self.clock.draw(app)

    # ------------- toast -------------
    def draw_toast(self, app):
        text = app.toast_text or ""
        if not text or time.monotonic() >= app.toast_until:
            self._toast_shown = ""
            return
        if text != self._toast_shown:
            self.toast_label.text = text
            self._toast_shown = text
        w, h = app.win.get_framebuffer_size()
        self.toast_label.x = w // 2
        self.toast_label.y = h - 80
        self.toast_label.draw()

    @staticmethod
    def _legend_strings(app):
        cur = {e[0]: e for e in bindings(app)}

        def k(aid):
            e = cur.get(aid)
            if e is None:
                return "?"
            return (e[2] + "+" if e[2] else "") + e[1]
        return (
            "(%s) next vis   (%s) prev vis   (%s) filter next   (%s) filter prev   (%s) filter clear"
            % (k("vis_next"), k("vis_prev"), k("filter_next"),
               k("filter_prev"), k("filter_clear")),
            "(%s) scene list   (%s) filter list   (%s) hide overlay   (%s) clear canvas   (%s) fullscreen"
            % (k("list_open"), k("filters_popup"), k("toggle_hud"),
               k("clear_canvas"), k("fullscreen")),
        )
    # ------------- fire meter -------------
    def _draw_fire_meter(self, app, screen_h):
        """The auto-random fire meter as its own tinted label, drawn
        just under the HUD band. Color lerps white -> orange as the
        fill fraction rises, so 'is it filling up?' is obvious."""
        ftxt = getattr(self, "fire_text", None)
        if not ftxt or getattr(app, "auto_mode", "off") == "off" \
                or not getattr(app, "show_hud", True) \
                or getattr(app, "list_open", False) \
                or getattr(app, "editor_open", False):
            return
        fr = getattr(self, "fire_frac", 0.0)
        c = (255, int(255 - 110 * fr), int(255 - 235 * fr), 230)
        self.fire_label.text = ftxt
        self.fire_label.color = c
        # Draw exactly over the reserved blank line in the HUD label.
        # The HUD label is bottom-anchored: line 0 of its text is the
        # TOP line, so convert the recorded top-down index to a
        # rows-from-bottom offset before positioning y.
        # Positioning matches the HUD label exactly: same width, so
        # pyglet computes the same line height — a narrower fire label
        # used to sit a few px off the reserved line.
        self.fire_label.width = self.hud_label.width
        lh = getattr(self.hud_label, "line_height", None) \
            or int(self.hud_label.font_size * 1.7)
        line_idx = getattr(self, "_fire_line_index", None)
        if line_idx is None:
            return
        n_lines = (self.hud_label.text or "").count("\n") + 1
        row_from_bottom = n_lines - 1 - line_idx
        if row_from_bottom < 0:
            return
        self.fire_label.x = self.hud_label.x
        self.fire_label.y = self.hud_label.y + row_from_bottom * lh
        self.fire_label.draw()

    # ------------- quit confirmation -------------
    def draw_confirm(self, app):
        w, h = app.win.get_framebuffer_size()
        cx = w // 2
        cy = int(h * 0.5)
        self.confirm_label.text = "Quit %s?" % APP_NAME
        self.confirm_label.x = cx
        self.confirm_label.y = cy
        self.confirm_label.draw()
        self.confirm_sub_label.text = \
            "press ESC again to exit  ·  any other key to stay " \
            "(auto-dismiss in 5s)"
        self.confirm_sub_label.x = cx
        self.confirm_sub_label.y = cy - 30
        self.confirm_sub_label.draw()

    # ------------- HUD -------------
    def draw_hud(self, app, vals, scene_obj=None):
        """HUD rendered into a full-size offscreen texture at most
        20 Hz (pyglet's projection assumes the full framebuffer, so
        the label must render at full resolution), then the bottom
        band is blitted 1:1 each frame — no scaling, no distortion."""
        import moderngl
        from .constants import N_GROUPS, OPTIONS

        # one-shot: apply the persisted hud_scale the first time we
        # have both the app and its settings (Overlays() is built
        # before app.settings exists, so scale can't be applied in
        # __init__/_init_labels)
        if getattr(self, "_scale_applied", None) is None:
            self._scale_applied = True
            want = get_hud_scale(getattr(app, "settings", None))
            have = getattr(self, "_hud_scale_cur", None)
            if have is None or abs((have or 1.0) - want) > 1e-6:
                self._hud_scale_settings = getattr(app,
                                                   "settings", None)
                self._hud_scale_cur = want
                self._rebuild_scaled_labels()

        w, h = app.win.get_framebuffer_size()

        # Ensure the master GL context is really current before any
        # pyglet label work: after a monitor/DPI/fullscreen transition
        # the context can be in a confused state, and glUseProgram then
        # fails with GLException 0x1282 (Invalid operation) inside
        # label.draw(). Cheap no-op when already correct.
        try:
            app.win.switch_to()
        except Exception:
            pass

        # ---- rebuild gate: 20 Hz ----
        now = time.monotonic()
        rebuild = now - getattr(self, "_hud_last_build", 0.0) \
            >= self._HUD_REBUILD_INTERVAL
        size_changed = getattr(self, "_hud_size", None) != (w, h)
        if size_changed:
            self._hud_size = (w, h)
            self._hud_tex = None
            self._hud_band_h = None
            rebuild = True
        if not getattr(self, "_hud_built", False):
            rebuild = True

        # HUD OFF: the clock stack must sink back to the corner. Zero
        # the stack height immediately (the 20 Hz rebuild gate doesn't
        # run when the HUD is hidden, so the old band height would
        # otherwise linger and the clock would hover forever).
        if not getattr(app, "show_hud", True):
            if getattr(self, "_hud_stack_px", 0) or 0:
                self._hud_stack_px = 0

        if rebuild:
            self._hud_last_build = now
            self._hud_built = True
            try:
                ctx = app.ctx
                # Drain any pending GL error left by an earlier
                # moderngl call this frame (or last frame's teardown).
                # Otherwise pyglet's per-call glGetError check blames
                # the label's glUseProgram for a stale 0x1282. Hard-
                # bounded: a wedged context must not hang the render
                # loop (watchdog caught an unbounded spin here once).
                for _ in range(16):
                    if not ctx.error:
                        break
                self._build_hud_label(app, vals, scene_obj)
                # measure the band the text actually occupies: use the
                # label's REAL line height — the old font_size*1.7 guess
                # undershot the bold mono font and clipped the top lines
                # (the app-title header) when many lines were wrapped.
                # BUGFIX: line_height * \n-count missed WRAPPED rows
                # (long legend lines wrap at the label's width, adding
                # rows pyglet lays out but we didn't count), so the
                # band — and _hud_stack_px with it — undershot and the
                # bottom-left clock overlapped the HUD. Prefer the
                # label's real laid-out content height; keep the
                # line-count estimate only as a fallback.
                lines = (self.hud_label.text or "").count("\n") + 1
                lh = getattr(self.hud_label, "line_height", None) \
                    or getattr(self.hud_label, "content_height", None) \
                    or int(self.hud_label.font_size * 1.7)
                content_h = getattr(self.hud_label,
                                    "content_height", None)
                text_h = int(content_h) if content_h \
                    else int(lh * lines)
                band_h = min(h, text_h + 24)
                band_h = max(32, band_h)
                if self._hud_tex is None:
                    self._hud_tex = ctx.texture((w, h), 4)
                    self._hud_tex.filter = (moderngl.NEAREST,
                                            moderngl.NEAREST)
                    self._hud_fbo = ctx.framebuffer(
                        color_attachments=[self._hud_tex])
                # render the HUD text at FULL resolution: pyglet's
                # projection is sized for the whole framebuffer, so a
                # band-sized viewport here would compress the text.
                self._hud_fbo.use()
                ctx.clear(0.0, 0.0, 0.0, 0.0)
                ctx.viewport = (0, 0, w, h)
                self.hud_label.draw()
                ctx.screen.use()
                ctx.viewport = (0, 0, w, h)
                self._hud_band_h = band_h
                # HUD-STACK HEIGHT (consumed by clock.py): ABSOLUTE
                # target height (px from screen bottom) where the
                # clock's bottom ink should sit when the HUD is live.
                # The HUD label is anchored bottom-left at y=10, so
                # its top ink is 10 + real text height; the spec asks
                # for ~50px above that line. Use the label's REAL laid-
                # out height (covers wrapped rows the line-count misses);
                # fall back to line-count when content_height is absent.
                _stack_lh = getattr(self.hud_label, "line_height", None) \
                    or int(self.hud_label.font_size * 1.7)
                _stack_ch = getattr(self.hud_label,
                                    "content_height", None)
                _stack_th = int(_stack_ch) if _stack_ch \
                    else int(_stack_lh * lines)
                self._hud_stack_px = max(0,
                                         int(10 + _stack_th + 50))
                self._hud_dirty = True
            except Exception:
                # fallback: direct draw (previous behavior) — but log
                # the ORIGINAL error; it is the actual root cause and
                # the fallback will likely hit the same failure.
                import traceback
                if now - getattr(self, "_hud_fail_logged_at", -60.0) > 30.0:
                    traceback.print_exc()
                    print("!! hud rebuild failed — falling back to "
                          "direct draw (throttled to 30s)", flush=True)
                    self._hud_fail_logged_at = now
                try:
                    ctx.screen.use()
                    ctx.viewport = (0, 0, w, h)
                except Exception:
                    pass
                try:
                    self._build_hud_label(app, vals, scene_obj)
                    self.hud_label.draw()
                except Exception:
                    # relayout keeps failing (bad glyph state): rebuild
                    # the label from scratch so we self-heal next tick
                    try:
                        self.hud_label.delete()
                        self.hud_label = RichHudLabel(
                            "", font_size=11, x=10, y=10, width=w - 20,
                            color=C_TITLE, anchor_y="bottom")
                    except Exception:
                        pass
                return

        # ---- per-frame blit: 1:1 over just the HUD band ----
        tex = getattr(self, "_hud_tex", None)
        band_h = self._hud_band_h
        if tex is None or band_h is None:
            return
        ctx = app.ctx
        try:
            ctx.enable(moderngl.BLEND)
            ctx.blend_func = (moderngl.SRC_ALPHA,
                              moderngl.ONE_MINUS_SRC_ALPHA)
            prog, _quad, vao = self._ensure_hud_blit(ctx)
            # viewport limits the draw to the band; u_yrange maps the
            # quad's 0..1 v to just the bottom band_h pixels of the
            # texture, so pixels land 1:1 with zero distortion.
            ctx.viewport = (0, 0, w, band_h)
            prog["u_yrange"].value = band_h / float(h)
            tex.use(0)
            prog["u_tex"].value = 0
            vao.render(moderngl.TRIANGLE_STRIP)
            ctx.viewport = (0, 0, w, h)
            ctx.disable(moderngl.BLEND)
            self._draw_fire_meter(app, h)
        except Exception:
            try:
                ctx.viewport = (0, 0, w, h)
            except Exception:
                pass
            
                        
    # ---- header: app name, vis index/name, filter + perf-tier tags --
    def _hud_header_lines(self, app):
        lines = []
        lines.append("%s  [%d] %s" % (APP_NAME.upper(),
                                      app.vis_index + 1,
                                      app.vis["name"]))
        if app.filter_index != 0:
            lines[-1] += "   FILTER [%s]" % \
                app.filters.filter_name(app.filter_index)
        lines.append("─" * 40)
        return lines

    # ---- debug perf block (toggled with ';') -----------------------
    def _hud_perf_debug_lines(self, app):
        perf = getattr(app, "_perf", None)
        if not getattr(app, "perf_hud", False) or not perf:
            return []
        lines = []
        pw = getattr(app, "_perf_win", {})
        lines.append("PERF  EMA / worst(30s) ms")
        for nm in ("frame_total", "cpu_sim", "bind", "draw",
                   "filter", "blit"):
            v = perf.get(nm)
            if v is None:
                lines.append("  %-11s       n/a" % nm)
                continue
            wv = pw.get(nm)
            wmax = "%.2f" % (wv[1] * 1000.0) if wv else "?"
            wmin = "%.2f" % (wv[2] * 1000.0) if wv else "?"
            lines.append("  %-11s %5.2f  %s/%s"
                         % (nm, v * 1000.0, wmax, wmin))
        spk = getattr(app, "_perf_spk", None)
        if spk and spk.get("frames"):
            cap = None
            try:
                cap = None if bool(app.settings.get(
                    "fps_unlocked", False)) else int(
                    app.settings.get("fps_cap", 60) or 60)
            except Exception:
                pass
            interval = (1.0 / cap) if cap else (1.0 / 60.0)
            ft = perf.get("frame_total", 0.0)
            lines.append("  budget %.0f%%  of %.1fms  jit %.2f"
                         % (ft / interval * 100.0,
                            interval * 1000.0,
                            max(0.0, wv[1] - wv[2]) * 1000.0
                            if wv else 0.0))
            lines.append("  spikes >16.6ms:%d >33ms:%d  min %.2f"
                         % (spk["s16"], spk["s33"],
                            (spk.get("min") or 0.0) * 1000.0))
        return lines

    # ---- audio input meter (debug HUD block) -------------------------
    METER_DB_LO = -72.0    # bar left edge, dBFS
    METER_DB_HI = 0.0      # bar right edge, dBFS
    METER_PEAK_HOLD_S = 2.0

    def _dbfs(self, rms):
        """Linear RMS -> dBFS, floored at the bar's left edge."""
        import math
        if rms <= 1e-7:
            return self.METER_DB_LO
        return max(self.METER_DB_LO,
                   min(self.METER_DB_HI, 20.0 * math.log10(rms)))

    def _hud_meter_lines(self, app):
        """Raw input level in dBFS + learned noise floor + effective
        gate + AGC gain, for tuning the silence gate with the
        audio_tuning.json bias (Ctrl+Up/Down while this HUD is up)."""
        lines = []
        data = getattr(app, "_tap_cache", None)
        if not data or "rms" not in data:
            return lines
        import math
        now = time.monotonic()
        rms = float(data.get("rms") or 0.0)
        db = self._dbfs(rms)
        pk = getattr(self, "meter_peak_db", self.METER_DB_LO)
        until = getattr(self, "meter_peak_until", 0.0)
        if db >= pk or now > until:
            self.meter_peak_db = db
            self.meter_peak_until = now + self.METER_PEAK_HOLD_S
            pk = db
        # dB bar: -72..0 mapped onto BAR_WIDTH cells, peak marker
        lo, hi = self.METER_DB_LO, self.METER_DB_HI
        span = hi - lo
        cur_cells = int(round(max(0.0, (db - lo) / span) * BAR_WIDTH))
        pk_cells = int(round(max(0.0, (pk - lo) / span) * BAR_WIDTH))
        bar = [" "] * BAR_WIDTH
        for c in range(min(cur_cells, BAR_WIDTH)):
            bar[c] = "#"
        if 0 <= pk_cells < BAR_WIDTH and pk > db:
            bar[pk_cells] = "|"
        floor_rms = float(data.get("floor_rms") or 0.0)
        gate_rms = float(data.get("gate_rms") or 0.0)
        gain = float(data.get("agc_gain") or 0.0)
        bias = None
        try:
            from .audio import load_audio_tuning
            bias, _ = load_audio_tuning()
        except Exception:
            pass
        src = str(data.get("source", "?"))
        lines.append("METER  input %.1f dBFS  peak %.1f  [%s]"
                     % (db, pk, "".join(bar)))
        if floor_rms > 0.0:
            fdb = self._dbfs(floor_rms)
            gdb = self._dbfs(gate_rms)
            lines.append("  floor %.1f dBFS  gate %.1f dBFS"
                         "  bias %+.1f dB" % (fdb, gdb, bias or 0.0))
        else:
            lines.append("  floor not learned  gate off "
                         "(loopback fixed)  bias %+.1f dB"
                         % (bias or 0.0))
        lines.append("  agc gain x%.1f  src %s"
                     "   (CTRL+UP/DOWN bias +/-0.5 dB)"
                     % (gain, src))
        return lines

    # ---- auto-randomizer fire meter ----------------------------------
    def _compute_fire(self, app):
        """Compute fire-meter state (self.fire_frac / self.fire_text).
        Runs on every HUD rebuild whenever auto-random is on, debug
        block or not, so the white->orange lerp tracks live."""
        from . import autorandom as _ar
        now_m = time.monotonic()
        auto_txt = {"off": "off",
                    "variations": "variations",
                    "scenes": "scenes"}.get(
            getattr(app, "auto_mode", "off"), "off")
        gap = app.settings.get("auto_interval", 10.0)
        self.fire_frac = None
        self.fire_text = ""
        if auto_txt == "off":
            return ""
        # Same clock domain as auto_fire(): app-relative seconds
        # (perf_counter - t0). Using wall/monotonic time here made
        # 'age' astronomically large, pegging the meter at full.
        now_app = time.perf_counter() - app.t0
        last = getattr(app, "_auto_last_fire", now_app)
        age = now_app - last
        maxage_at = gap * getattr(_ar, "AUTO_MAXAGE_FACTOR", 3.0)
        sil = getattr(app, "_silent_since", None)

        # METER-AS-CLOCK (see autorandom.py): auto_tick maintains
        # app._auto_meter AND app._auto_eta — the tick logic knows the
        # cooldown, the meter level and the drain/pump dynamics, so
        # its ETA is authoritative and the HUD just displays it. The
        # countdown thus always agrees with when the transition will
        # actually happen (0 = it fires this frame).
        meter = getattr(app, "_auto_meter", None)
        eta = getattr(app, "_auto_eta", None)
        reactive = app.settings.get("auto_reactive", True)

        if meter is None or not reactive:
            # legacy fallback for non-reactive mode: countdown to
            # the plain-interval TIMER fire, draining to zero at fire
            frac = max(0.0, 1.0 - age / max(gap, 0.05))
            eta = max(0.0, gap - age)
        else:
            frac = float(meter)
        frac = min(max(frac, 0.0), 1.0)
        n = int(frac * BAR_WIDTH)
        bar = "█" * n + "░" * (BAR_WIDTH - n)

        if eta is None:
            suffix = ""
        else:
            suffix = " %4.1fs" % max(0.0, float(eta))
        self.fire_frac = frac
        self.fire_text = "Auto %s%s" % (bar, suffix)
        return self.fire_text

    # ---- auto-randomizer status + fire meter ------------------------
    def _hud_auto_lines(self, app):
        from . import autorandom as _ar
        now_m = time.monotonic()
        auto_txt = {"off": "off",
                    "variations": "variations",
                    "scenes": "scenes"}.get(
            getattr(app, "auto_mode", "off"), "off")
        reactive = app.settings.get("auto_reactive", True)
        gap = app.settings.get("auto_interval", 10.0)
        lines = ["AUTO-RANDOM  mode=%s react=%s gap=%.1fs"
                 % (auto_txt, "music" if reactive else "timer", gap)]
        fire_line = self._compute_fire(app)
        if fire_line:
            lines.append(fire_line)
        if auto_txt == "off":
            return lines
        if reactive:
            slow = getattr(app, "_auto_slow", 0.0)
            rms = getattr(app, "last_rms", 0.0)
            floor = getattr(_ar, "AUTO_SURGE_FLOOR", 0.015)
            ratio = getattr(_ar, "AUTO_SURGE_RATIO", 1.15)
            surging = (rms > slow * ratio and rms > floor)
            bat = getattr(app, "_auto_battery", 0.0)
            hold = getattr(_ar, "AUTO_SURGE_HOLD", 0.5)
            lines.append("  surge %s rms %.3f/%.3f"
                         % ("YES " if surging else "no ", rms, slow))
            lines.append("  batt  %.2f/%.2fs" % (bat, hold))
            sil = getattr(app, "_silent_since", None)
            sil_s = ("%.1fs" % (now_m - sil)) if sil else "-"
            lines.append("  silent %-5s age %-6s"
                         % ("YES" if getattr(app, "_was_silent", False)
                            else "no", sil_s))
        return lines

    # ---- scene mode rows (Q/W/E/R/T/Y) ------------------------------
    def _hud_mode_lines(self, app, scene_obj, wrap_chars,
                        auto_status=None):
        mode_opts = getattr(scene_obj, "OPTS", None) \
            if scene_obj is not None else None
        if not mode_opts:
            return [], None
        import textwrap
        lines = []
        pairs = []
        sel_pair = None
        for slot in range(len(mode_opts)):
            if slot == app.sel_mode:
                sel_pair = self._mode_pair_text(app, scene_obj, slot)
                pairs.append(sel_pair)
            else:
                pairs.append(self._mode_pair_plain(app, scene_obj, slot))
        # Tab gaps: 4 spaces between pairs (pyglet has no tab stops;
        # scenes.md §12).
        # Console-style wrapping: fill each line to the FULL width,
        # break only BETWEEN option pairs (never inside "[ LABEL ]"),
        # and give continuation lines the same usable width as line 1
        # (no continuation indent).
        cur = ""
        for pair in pairs:
            cand = (cur + "    " + pair) if cur else pair
            if len(cand) <= wrap_chars or not cur:
                cur = cand
            else:
                lines.append(cur)
                cur = pair
        if cur:
            lines.append(cur)
        # Safety net: a single pair longer than the line (very long
        # scene label) soft-wraps at full width.
        lines = [w for ln in lines
                 for w in textwrap.wrap(ln, width=wrap_chars,
                                        break_long_words=False,
                                        break_on_hyphens=False)]
        # Locate the selected pair within the MODE BLOCK ONLY. The
        # caller must add its line offset (prefix line count, joined
        # with newlines) — the span applies to the full HUD document,
        # which has header/EQ text before this block (bug fix: the
        # old code bolded the wrong range, corrupting the channel
        # bar glyph style).
        bold_offset = None
        if sel_pair:
            full = "\n".join(lines)
            i = full.find(sel_pair)
            if i >= 0:
                bold_offset = (i, i + len(sel_pair))
        if auto_status is not None:
            lines.append(LEGEND_MODE % auto_status)
        return lines, bold_offset

    # ---- channel level rows (legacy EQ block) -----------------------
    def _hud_eq_lines(self, app, vals):
        from .constants import N_GROUPS, OPTIONS
        lines = []
        # reversed so HIGH reads at the TOP of the on-screen list,
        # LOW at the bottom (physical-speaker mental model)
        for i in reversed(range(N_GROUPS)):
            frozen = " FROZEN" if app.band.freeze[i] else ""
            opt_line = ""
            if i == app.band.sel_band:
                o = OPTIONS[app.band.sel_opt]
                cur = {"AMOUNT": app.band.amount[i],
                       "SENSITIVITY": app.band.sens[i],
                       "FREEZE": "ON/OFF",
                       "SPEED": app.band.speed[i],
                       "HUE": app.band.hue[i]}[o]
                opt_line = "  <- %s: %s" % (o, cur if o == "FREEZE"
                                            else "%.2f" % cur)
            lines.append("%-8s %s  %.2f%s%s" %
                         (CHANNEL_NAMES[i], self._bar(vals[i]),
                          vals[i], frozen, opt_line))
        lines.append(LEGEND_CHANNEL)
        return lines

    def _build_hud_label(self, app, vals, scene_obj):
        """Assemble HUD text and assign it to the persistent label
        (called only on rebuild ticks). REDUNDANCY SKIP (dan,
        2026-12-16): assembling lines is cheap; the pyglet .text /
        .width SETTERS are brutally expensive on macOS (full
        IncrementalTextLayout teardown + vertex-list re-creation —
        multi-second in watchdog dumps, worst 8.6s frames in Matrix).
        Compare the assembled string and last-applied width first;
        only touch the label when something actually changed."""
        import time as _t
        from .constants import N_GROUPS
        _t0 = _t.monotonic()

        w, _h = app.win.get_framebuffer_size()
        # width setter only on real change (resize) — re-assigning an
        # equal width still triggers pyglet's full layout reflow.
        if getattr(self, "_hud_label_width", None) != w - 20:
            self.hud_label.width = w - 20
            self._hud_label_width = w - 20
        # real glyph advance for THIS face at the current HUD size:
        # wrap width is measured, never assumed (falls back to the
        # constant if pyglet can't tell us)
        sc_now = getattr(self, "_hud_scale_cur", 1.0)
        px_char = measure_advance(MONO, _hs(11, sc_now))
        wrap_chars = max(40, int((w - 20) // px_char))
        show_eq = bool(app.settings.get("show_eq_in_hud", True))

        # ---- header always first: lines[-1] is guaranteed valid ----
        lines = self._hud_header_lines(app)

        dbg = self._hud_perf_debug_lines(app)
        if dbg:
            lines.extend(dbg)
            lines.append("─" * 40)

        if getattr(app, "perf_hud", False):
            autolines = self._hud_auto_lines(app)
            meterlines = self._hud_meter_lines(app)
        else:
            autolines = []
            meterlines = []
            # Fire state must still refresh in normal mode so the
            # meter lerps white->orange live.
            self._compute_fire(app)
        if autolines:
            lines.extend(autolines)
            lines.append("─" * 40)

        if meterlines:
            lines.extend(meterlines)
            lines.append("─" * 40)

        if show_eq:
            lines.append("CHANNEL LEVELS")
            # reversed so HIGH reads at the TOP of the on-screen list,
            # LOW at the bottom (physical-speaker mental model)
            for i in reversed(range(N_GROUPS)):
                lines.append("%-8s %s" %
                             (CHANNEL_NAMES[i],
                              self._bar(app.channel_levels[i])))
            lines.append("─" * 40)

        cur = {e[0]: e for e in bindings(app)}

        def ck(aid):
            e = cur.get(aid)
            return "?" if e is None else \
                (e[2] + "+" if e[2] else "") + e[1]

        auto_txt = {"off": "off",
                    "variations": "variations",
                    "scenes": "scenes"}.get(
            getattr(app, "auto_mode", "off"), "off")
        interval = app.settings.get("auto_interval", 10.0)
        reactive = "music" if app.settings.get("auto_reactive", True) \
            else "timer"
        auto_status = "%s/%.1fs/%s" % (auto_txt, interval, reactive)

        # QWERTY/auto-random line: first line after the EQ block.
        mode_result = self._hud_mode_lines(app, scene_obj, wrap_chars,
                                           auto_status)
        mode_lines, bold_offset = mode_result
        if mode_lines:
            if bold_offset is not None:
                # shift the mode-block-local bold offset into full-
                # document coordinates: the mode lines START after the
                # already-assembled prefix lines (header, EQ bars).
                block_start = len("\n".join(lines))
                if lines:
                    block_start += 1   # newline joining the blocks
                bold_span = (block_start + bold_offset[0],
                             block_start + bold_offset[1])
            else:
                bold_span = None
            lines.extend(mode_lines)
        elif show_eq:
            lines.extend(self._hud_eq_lines(app, vals))

        from .audio import _normalize_source
        src_label = _normalize_source(
            app.settings.get("audio_source")).upper()
        preset_line = ("(1-0) Load saved scene   (SHIFT+1-0) Save scene   "
                       "(CTRL+1-0) Save global   (ALT+1-0) Load global   "
                       "(SHIFT+\\) Source (%s)" % src_label)
        # Keep the preset legend on ONE line whenever the window (at
        # the current HUD scale) can hold it; otherwise promote the
        # Source segment to its own line instead of letting pyglet
        # wrap the text arbitrarily mid-segment.
        sc = getattr(self, "_hud_scale_cur", 1.0)
        if len(preset_line) * measure_advance(MONO, _hs(11, sc)) <= (w - 20):
            lines.append(preset_line)
        else:
            lines.append("(1-0) Load saved scene   (SHIFT+1-0) Save scene   "
                         "(CTRL+1-0) Save global   (ALT+1-0) Load global")
            lines.append("(SHIFT+\\) Source (%s)" % src_label)

        # Reserve a BLANK fire-meter line inside the HUD layout so the
        # tinted label can draw exactly over it (in the autoplay area).
        # Never put fire_text here — it would render white in the HUD
        # and duplicate the colored meter. Only reserve the line when
        # auto-random is actually running, otherwise it's just a
        # phantom gap between the (1-0) and (TAB) lines.
        if getattr(self, "fire_text", ""):
            lines.append(" ")
            self._fire_line_index = len(lines) - 1
        else:
            self._fire_line_index = None
        lines.append("(TAB) Settings      (%s) Hide overlay      "
                     "(%s) Fullscreen     (%s) Clock       (%s) Clock position"
                     % (ck("toggle_hud"), ck("fullscreen"),
                        ck("toggle_clock"), ck("cycle_clock_pos")))
        self.fire_label.x = self.hud_label.x
        # text setter only on real change — the expensive path
        # (pyglet rebuilds ALL glyph vertex lists on any assignment).
        # The final string is compared to the last one APPLIED to the
        # label, not the label's current .text (reading that back is
        # itself not free, and equality with it is implied by this
        # cache in every code path that reaches here).
        # Cache key includes the bold span so a selection change (same
        # visible text is impossible, but a span change with equal
        # text IS possible when two pairs render identically) still
        # re-applies the styles.
        _joined = "\n".join(lines)
        _cache_key = (_joined, bold_span)
        if getattr(self, "_hud_label_text", None) != _cache_key:
            self._hud_label_text = _cache_key
            self.hud_label.set_text(_joined, bold_span)

    @staticmethod
    def _mode_pair_plain(app, scene_obj, slot):
        letters = {0: "Q", 1: "W", 2: "E", 3: "R", 4: "T", 5: "Y"}
        opt = scene_obj.OPTS[slot]
        name = opt.get("name", "?")
        labels = opt.get("labels", [])
        val = app.mode_value(slot)
        values = opt.get("values", [val])
        pos = 0
        if values:
            pos = min(range(len(values)),
                      key=lambda j: abs(values[j] - val))
        label = labels[pos] if pos < len(labels) else "%.2f" % val
        if label == "-":
            # action slot (e.g. digital fire's RECOLOR): consult the
            # scene's label hook, same as the selected-slot path
            hook = getattr(scene_obj, "action_slot_label", None)
            if callable(hook):
                hooked = hook(slot)
                if hooked and hooked != "-":
                    label = hooked
        locks = getattr(app, "mode_locks", []) or []
        locked = slot < len(locks) and locks[slot]
        letter = letters.get(slot, "?")
        if locked:
            letter = "*" + letter
        # scenes.md §12: unselected pair — "(W) [ PROPERTY ]", no name,
        # no counter.
        return "(%s) [ %s ]" % (letter, label)

    # ------------- visualization list -------------
    # ------------- selectable-list popup (scenes/filters/fonts) --------
    def _popup_lists(self, app):
        """Active list model + window title by popup mode."""
        if app.popup_mode == "filters":
            from .vismanage import _filter_list_sync
            _filter_list_sync(app)
            return (app.filter_list,
                    "── filters "
                    "(UP/DOWN · SPACE on/off · → preview %s · "
                    "↵ apply · ESC close)"
                    % ("ON" if getattr(app, "list_preview", True)
                       else "OFF"))
        if app.popup_mode == "fonts":
            from .vismanage import _font_list_sync
            _font_list_sync(app)
            return (app.font_list,
                    "── clock fonts "
                    "(UP/DOWN · SPACE on/off · → preview %s · "
                    "↵ use · ESC close)"
                    % ("ON" if getattr(app, "list_preview", True)
                       else "OFF"))
        from .vismanage import _scene_list_sync
        _scene_list_sync(app)
        return (app.scene_list,
                "── visualizations "
                "(UP/DOWN · SPACE on/off · → preview %s · "
                "↵ load · ESC close)"
                % ("ON" if getattr(app, "list_preview", True)
                   else "OFF"))

    def draw_list(self, app):
        sl, header = self._popup_lists(app)
        names = [it["name"] for it in sl.items]
        self.list_header_shadow.text = header
        self.list_header.text = header
        self.list_header_shadow.y = 641
        self.list_header.y = 642
        self.list_header_shadow.draw()
        self.list_header.draw()

        start = max(0, min(sl.cursor - 6, max(0, len(names) - 15)))
        shown = 0
        y = 620
        flashing = time.monotonic() < getattr(app, "list_flash_until", 0.0)
        self._list_hit_rects = []          # rebuilt each frame: click targets
        cache = self._list_row_cache
        ycache = self._list_row_y
        for i in range(start, min(len(names), start + 15)):
            enabled = sl.enabled(i)
            mark = "▓▓ " if i == sl.cursor else "   "
            if app.popup_mode == "scenes":
                cur = "  (playing)" if i == app.vis_index else ""
            elif app.popup_mode == "filters":
                cur = "  (active)" if i == app.filter_index else ""
            else:
                cur_font = clock_mod.get_cfg(app)["font"] \
                    or clock_mod.fallback_name()
                cur = ("  (in use)"
                       if sl.items[i]["id"] == cur_font else "")
            off = "" if enabled else "  [OFF]"
            row = "%s%02d %s%s%s" % (mark, i + 1, names[i], cur, off)
            sh, tx, dsh, dtx = self.list_rows[shown]
            # which label pair draws this row (active/enabled rows use
            # the white pair; flash or disabled rows the red pair)
            use_disabled = flashing and i == sl.cursor
            use_disabled = use_disabled or not enabled
            pair = (dsh, dtx) if use_disabled else (sh, tx)
            # dirty BOTH pairs' cache for this slot: an unused pair's
            # stale text must be flushed once (to "") before reuse.
            base = shown * 4
            for slot, lab in ((base + 0, sh), (base + 1, tx),
                              (base + 2, dsh), (base + 3, dtx)):
                want = row if lab in pair else ""
                if cache[slot] != want:
                    lab.text = want
                    cache[slot] = want
                ny = (y - 1) if slot in (base + 0, base + 2) else y
                if ycache[slot] != ny:
                    lab.y = ny
                    ycache[slot] = ny
            if use_disabled:
                dsh.draw()
                dtx.draw()
            else:
                sh.draw()
                tx.draw()
            self._list_hit_rects.append((i, 40, y, 700, -LIST_ROW_PITCH))
            shown += 1
            y -= LIST_ROW_PITCH
        # flush leftover rows: blank the labels this frame didn't use
        while shown < 15:
            sh, tx, dsh, dtx = self.list_rows[shown]
            base = shown * 4
            for slot, lab in ((base + 0, sh), (base + 1, tx),
                              (base + 2, dsh), (base + 3, dtx)):
                if cache[slot]:
                    lab.text = ""
                    cache[slot] = ""
            shown += 1
        if not names:
            sh, tx = self.list_rows[0][0], self.list_rows[0][1]
            if cache[0] != "(empty)":
                sh.text = "(empty)"
                cache[0] = "(empty)"
                sh.y = 619
            if cache[1] != "(empty)":
                tx.text = "(empty)"
                cache[1] = "(empty)"
                tx.y = 620
            sh.draw()
            tx.draw()

    def list_toggle_cursor(self, app):
        """SPACE in the list popup: toggle the row under the cursor.
        Last-enabled rejection => flash + toast (spec)."""
        from .selectlist import ToggleRejected
        sl, _hdr = self._popup_lists(app)
        idx = sl.cursor
        if idx >= len(sl.items):
            return
        try:
            state = sl.toggle(idx)
        except ToggleRejected:
            app.list_flash_until = time.monotonic() + 0.6
            noun = {"scenes": "SCENE", "filters": "FILTER",
                    "fonts": "FONT"}[app.popup_mode]
            app.preset_toast("CAN'T DISABLE THE LAST ENABLED %s" % noun,
                             force=True)
            return
        name = sl.items[idx]["name"]
        verb = "OFF" if not state else "ON"
        app.preset_toast("%s — %s" % (verb, name), force=True)
        if not state and app.popup_mode == "scenes" \
                and idx == app.vis_index:
            # disabled the playing scene: hop to the next enabled one
            tgt = sl.next_enabled(idx, +1)
            if tgt is not None:
                app.load_index(tgt)
        elif not state and app.popup_mode == "filters" \
                and idx == app.filter_index:
            # disabled the active filter: revert to NONE
            app.filter_index = 0
            app.settings["filter"] = 0
            app.persist_state()
        elif not state and app.popup_mode == "fonts" \
                and sl.items[idx]["id"] == clock_mod.get_cfg(app)["font"]:
            # disabled the font in use: fall back to the default mono
            clock_mod.set_value(app, "font",
                                clock_mod.fallback_name())
            app.list_snapshot = None   # snapshot stale; keep fallback

    def list_confirm(self, app):
        """ENTER in the list popup: select/apply the cursor row."""
        sl, _hdr = self._popup_lists(app)
        if app.popup_mode == "scenes":
            app.list_open = False
            app.load_index(sl.cursor)
        elif app.popup_mode == "filters":
            if sl.cursor < len(sl.items) and sl.enabled(sl.cursor):
                app.filter_index = sl.cursor
                app.settings["filter"] = app.filter_index
                app.persist_state()
                app.preset_toast("FILTER %s"
                                 % sl.items[sl.cursor]["name"])
            elif sl.cursor < len(sl.items):
                app.preset_toast("FILTER %s IS OFF"
                                 % sl.items[sl.cursor]["name"],
                                 force=True)
            app.list_open = False
        else:   # fonts
            if sl.cursor < len(sl.items) and sl.enabled(sl.cursor):
                clock_mod.set_value(app, "font",
                                    sl.items[sl.cursor]["id"])
                app._clock_preview_active = False  # popup font commit
                app.preset_toast("CLOCK FONT %s"
                                 % sl.items[sl.cursor]["id"])
            elif sl.cursor < len(sl.items):
                app.preset_toast("FONT %s IS OFF"
                                 % sl.items[sl.cursor]["id"],
                                 force=True)
            app.list_open = False

    def list_mouse(self, app, x, y):
        """Mouse in the list popup: click on the cursor row's block =
        toggle; click on any other row = move the cursor there. Returns
        True if the click was consumed inside the popup."""
        rects = getattr(app.overlays, "_list_hit_rects", None)
        if not rects:
            return False
        hit = None
        for i, rx, ry, rw, rh in rects:
            if rx <= x <= rx + rw and ry >= y >= ry + rh:
                hit = i
                break
        if hit is None:
            return False
        sl = {"scenes": app.scene_list, "filters": app.filter_list,
              "fonts": app.font_list}[app.popup_mode]
        if hit == sl.cursor:
            self.list_toggle_cursor(app)
        else:
            sl.cursor = hit
        return True

    # ------------- lyrics overlay -------------
    def draw_lyrics(self, app):
        from . import nowplaying
        from .lyrics import LyricsResolver
        np_provider = nowplaying.np_provider
        if not np_provider.available():
            hint = np_provider.error or "no now-playing provider"
            w, _ = app.win.get_framebuffer_size()
            make_label("now-playing unavailable: %s" % hint,
                       font_size=13, x=w // 2, y=60,
                       anchor_x="center",
                       color=(255, 170, 120, 220)).draw()
            return
        result = app.resolver.current()
        if result is None:
            track = np_provider.current_track() or {}
            w, _ = app.win.get_framebuffer_size()
            make_label("looking up lyrics…  %s — %s" %
                       (track.get("artist", "?"),
                        track.get("title", "?")),
                       font_size=13, x=w // 2, y=60,
                       anchor_x="center", color=C_DIM).draw()
            return

        pos = np_provider.current_position()
        synced = result["synced"]
        if synced is None and result["plain"]:
            dur = None
            tr = np_provider.current_track()
            if tr:
                dur = tr.get("duration")
            synced = LyricsResolver.plain_spread(result["plain"], dur)
        if not synced:
            w, _ = app.win.get_framebuffer_size()
            make_label("(no lyrics found for %s — %s)" %
                       (result["artist"], result["title"]),
                       font_size=13, x=w // 2, y=60,
                       anchor_x="center", color=C_DIM).draw()
            return

        idx = LyricsResolver.line_at(synced, pos, app.sync_offset)
        if idx is None:
            return
        line = synced[idx].text
        nxt = synced[idx + 1].text if idx + 1 < len(synced) else ""

        w, h = app.win.get_framebuffer_size()
        cx = w // 2
        if line:
            make_label(line, font_size=30, x=cx, y=int(h * 0.82),
                       anchor_x="center", color=C_TITLE).draw()
        if nxt:
            make_label(nxt, font_size=18, x=cx, y=int(h * 0.74),
                       anchor_x="center", color=C_DIM,
                       bold=False).draw()
        make_label(
            "%s — %s   [%s]   offset %+0.1fs (,/.)" %
            (result["artist"], result["title"],
             "synced" if result["synced"] else "spread",
             app.sync_offset),
            font_size=11, x=cx, y=int(h * 0.68), anchor_x="center",
            color=C_DIM, bold=False).draw()
