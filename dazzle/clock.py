# dazzle/clock.py
# Optional clock overlay. Per-scene settings live in scene_settings.json
# under "clock": { "<vis_filename>": {cfg} }. Rendering mirrors the HUD
# strategy: labels are drawn into an offscreen texture at most 1 Hz (and
# on any settings change), then only the text's bounding box is blitted
# 1:1 to the screen each frame — the per-frame cost is a tiny textured
# quad, regardless of scene shader load.

import os
import struct
import time as _time
import datetime

import numpy as np
import pyglet

from .constants import USER_FONTS_DIR
from .fonts import register_font_file, print_font_report

FONT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                        "assets", "fonts", "clock")

# nominal point sizes at 1080p; scaled by (h / 1080) * user scale
_TIME_PX = 144.0
_SUB_PX = 32.0
_MARGIN_PX = 20.0          # distance from the screen edge
_GAP_PX = 16.0             # time <-> am/pm and time <-> date gap
_PAD_PX = 8.0              # blit-rect padding around the text

PLACEMENTS = ["bottom-right", "bottom-left", "top-right", "top-left",
              "centered"]
FORMATS = ["am/pm small", "24 hr", "am/pm large"]

_FALLBACK_FAMILY = "Spline Sans Mono"

DEFAULTS = {
    "visible": False,
    "date": True,
    "blink": True,
    "placement": "bottom-right",
    "format": "am/pm small",
    "font": "",                # family name; "" -> fallback mono
    "scale": 1.0,              # 0.25 .. ~1.72, grows from corner/center
    "size_main": 100,          # % of base 144pt time size
    "size_sub": 100,           # % of base 32pt am/pm size
    "size_date": 100,          # % of base 32pt date size
    "kerning": 0,              # -100 .. +100, extra tracking px at 144pt
    "date_kerning": 0,         # -100 .. +100, extra tracking px, date row
    "colon_x": 0,              # -40 .. +40 px, nudge the ':' horizontally
    "colon_y": 0,              # -40 .. +40 px, nudge the ':' vertically
    "colon_gap": 0,            # -40 .. +40 px, gap loosened/tightened
                               # AROUND the ':' (left group slides left,
                               # right group slides right, ':' stays put)
    "hue_r": 100, "hue_g": 100, "hue_b": 100,   # 0..100 (%)
    "opacity": 100,            # 0..100 (%)
}

# ------------- font discovery (startup scan) -------------
def _family_from_ttf(path):
    """Minimal sfnt 'name' table reader: returns the family name
    (nameID 1), preferring the Windows (platform 3) record. Returns
    None if anything is off — callers fall back to the file stem."""
    try:
        with open(path, "rb") as f:
            head = f.read(12)
            if len(head) < 12 or head[:4] not in (
                    b"\x00\x01\x00\x00", b"true", b"OTTO"):
                return None
            num_tables = struct.unpack(">H", head[4:6])[0]
            name_off = None
            for _i in range(num_tables):
                rec = f.read(16)
                if len(rec) < 16:
                    return None
                if rec[:4] == b"name":
                    name_off = struct.unpack(">I", rec[8:12])[0]
                    break
            if name_off is None:
                return None
            f.seek(name_off)
            hdr = f.read(6)
            if len(hdr) < 6:
                return None
            count, str_off = struct.unpack(">HH", hdr[2:6])
            best = None
            for _i in range(count):
                r = f.read(12)
                if len(r) < 12:
                    break
                pid, _eid, _lid, nid, ln, off = struct.unpack(
                    ">HHHHHH", r)
                if nid != 1 or ln <= 0:
                    continue
                cur = f.tell()
                f.seek(name_off + str_off + off)
                raw = f.read(ln)
                f.seek(cur)
                try:
                    fam = (raw.decode("utf-16-be") if pid == 3
                           else raw.decode("latin-1")).strip()
                except Exception:
                    continue
                if fam and best is None:
                    best = fam
                if fam and pid == 3:
                    best = fam
                    break
            return best
    except Exception:
        return None

_font_registry = None          # list of (family_name, path)

def scan_fonts():
    """Register clock fonts once and build the menu list. Sources:
    the bundled dazzle/assets/fonts/clock AND the user font directory
    DATA_DIR/user_fonts (same user-data root as screenshots/ and
    visualizations/) — an additional, additive set on top of the
    built-ins. Family name from the TTF name table, or the
    filename minus extension when it can't be parsed. User fonts with
    a family name identical to a bundled one take precedence (last
    registration wins in freetype; the registry keeps the user path).
    Behaviour and return value are identical to before. Every attempt
    is diagnosed via fonts.register_font_file and summarised by
    fonts.print_font_report at the end.
    """
    global _font_registry
    if _font_registry is not None:
        return _font_registry
    BATCH = "clock fonts"
    reg = []
    paths = []                      # bundled first ...
    if os.path.isdir(FONT_DIR):
        paths.extend(sorted(os.listdir(FONT_DIR)))
    user_dir = USER_FONTS_DIR       # ... user last (wins duplicates)
    user_paths = []
    if os.path.isdir(user_dir):
        for fn in sorted(os.listdir(user_dir)):
            if fn.lower().endswith((".ttf", ".otf")):
                user_paths.append(os.path.join(user_dir, fn))

    attempted = [0]
    ok = [0]

    def _add(path, fn, source):
        fam = _family_from_ttf(path) or os.path.splitext(fn)[0]
        attempted[0] += 1
        got = register_font_file(BATCH, source, path,
                                 expected_family=fam)
        if got is None:
            return None
        ok[0] += 1
        return fam

    seen = set()
    for fn in paths:
        if not fn.lower().endswith((".ttf", ".otf")):
            continue
        path = os.path.join(FONT_DIR, fn)
        fam = _add(path, fn, "system")
        if fam is None or fam in seen:
            continue
        seen.add(fam)
        reg.append((fam, path))
    for path in user_paths:
        fam = _add(path, os.path.basename(path), "user")
        if fam is None:
            continue
        if fam in seen:
            # user font replaces the bundled entry of the same family
            reg = [(f, p) for (f, p) in reg if f != fam]
        seen.add(fam)
        reg.append((fam, path))
    reg.sort(key=lambda t: t[0].lower())
    _font_registry = reg
    print_font_report(BATCH, attempted=attempted[0], ok=ok[0])
    return reg

def font_names():
    return [fam for fam, _p in scan_fonts()]

def fallback_name():
    return _FALLBACK_FAMILY

# ------------- per-scene config (scene_settings.json) -------------
def _scene_key(app):
    path = getattr(app, "current_path", None)
    return os.path.basename(path) if path else None

def get_cfg(app):
    key = _scene_key(app)
    store = app.scene_settings.setdefault("clock", {})
    entry = store.get(key) if key else None
    if not isinstance(entry, dict):
        dflt = app.scene_settings.get("clock_default")
        if isinstance(dflt, dict):
            entry = dict(dflt)      # user's saved default clock
        else:
            # No saved default: new scenes inherit the LAST state the
            # user left the clock in (so an OFF survives scene hops
            # even before a default was saved). One store-wide dict.
            entry = store.get("_last")
            entry = dict(entry) if isinstance(entry, dict) \
                else dict(DEFAULTS)
        if key:
            store[key] = entry
    for k, v in DEFAULTS.items():        # forward-compat fill-in
        entry.setdefault(k, v)
    return entry

def save_cfg(app):
    # Snapshot the current scene's clock config as the store-wide
    # "last state" — new scenes without their own entry (and without a
    # saved clock_default) seed from this, so toggling the clock OFF
    # and switching scenes keeps it off.
    try:
        key = _scene_key(app)
        if key:
            app.scene_settings.setdefault("clock", {})["_last"] = \
                dict(app.scene_settings["clock"].get(key) or {})
    except Exception:
        pass
    from . import scene_settings as ss_mod
    ss_mod.save_scene_settings(app.scene_settings)

def set_value(app, key, value):
    cfg = get_cfg(app)
    cfg[key] = value
    save_cfg(app)

def cfg_copy(app):
    return dict(get_cfg(app))

def apply_cfg(app, snap):
    """Merge a saved clock dict (from a preset/favorite snapshot)."""
    if not isinstance(snap, dict):
        return
    cfg = get_cfg(app)
    for k in DEFAULTS:
        if k in snap:
            cfg[k] = snap[k]
    save_cfg(app)

def toggle(app):
    cfg = get_cfg(app)
    cfg["visible"] = not cfg.get("visible", False)
    save_cfg(app)
    app.preset_toast("CLOCK %s" % ("ON" if cfg["visible"] else "OFF"))


def save_as_default(app):
    """Lock the current clock config in as the default every scene
    starts from (per-scene settings still override it). Stored under
    scene_settings['clock_default']."""
    app.scene_settings["clock_default"] = cfg_copy(app)
    save_cfg(app)
    app.preset_toast("CLOCK SAVED AS DEFAULT")


def load_default(app):
    """Reset this scene's clock to the saved default (or the built-in
    DEFAULTS when none was saved). The scene entry is overwritten, so
    any per-scene overrides are dropped."""
    dflt = app.scene_settings.get("clock_default")
    entry = dict(dflt) if isinstance(dflt, dict) else dict(DEFAULTS)
    key = _scene_key(app)
    if key:
        app.scene_settings.setdefault("clock", {})[key] = entry
    save_cfg(app)
    app.preset_toast("CLOCK: %s" % ("DEFAULT LOADED" if dflt
                                    else "FACTORY DEFAULT"))


def cycle_placement(app):
    """Shift+C: rotate the clock through its 5 placements (and turn
    it visible if it isn't already — moving an invisible clock is a
    no-op the user can't see, so show it)."""
    cfg = get_cfg(app)
    cur = cfg.get("placement", "bottom-right")
    try:
        nxt = PLACEMENTS[(PLACEMENTS.index(cur) + 1) % len(PLACEMENTS)]
    except ValueError:
        nxt = PLACEMENTS[0]
    cfg["placement"] = nxt
    if not cfg.get("visible"):
        cfg["visible"] = True
    save_cfg(app)
    app.preset_toast("CLOCK: %s" % nxt.upper())

# Live preview: while the menu's focus sits on a clock-settings row,
# app._clock_preview_active is True and ClockOverlay.draw forces the
# clock visible at bottom-left — WITHOUT touching the saved config, so
# leaving the section simply restores the previous visibility (hidden
# clocks stay hidden).

# ------------- renderer -------------
_BLIT_FRAG = """#version 330 core
in vec2 v_uv;
out vec4 frag;
uniform sampler2D u_tex;
uniform float u_x0;        // left of the blit band, 0..1
uniform float u_xrange;    // band width / screen width
uniform float u_y0;        // bottom of the blit band, 0..1
uniform float u_yrange;    // band height / screen height
void main() {
    frag = texture(u_tex, vec2(u_x0 + v_uv.x * u_xrange,
                               u_y0 + v_uv.y * u_yrange));
}
"""

_BLIT_VERT = """#version 330 core
in vec2 in_pos;
out vec2 v_uv;
void main() {
    v_uv = in_pos * 0.5 + 0.5;
    gl_Position = vec4(in_pos, 0.0, 1.0);
}
"""

class ClockOverlay:
    def __init__(self):
        self._tex = None
        self._fbo = None
        self._size = None
        self._last_sec = -1
        self._sig = None
        self._rect = None
        self._blit = None            # (prog, quad, vao), built lazily
        self._family = _FALLBACK_FAMILY
        self._measure_cache = {}     # (ch, size) -> (cw, asc, desc)
        self._font_cache = {}        # size -> loaded pyglet font

    def _ensure_blit(self, ctx):
        if self._blit is None:
            prog = ctx.program(vertex_shader=_BLIT_VERT,
                               fragment_shader=_BLIT_FRAG)
            quad = ctx.buffer(np.array(
                [-1, -1, 1, -1, -1, 1, 1, 1], dtype="f4").tobytes())
            vao = ctx.vertex_array(prog, [(quad, "2f", "in_pos")])
            self._blit = (prog, quad, vao)
        return self._blit

    def _mk_label(self, text, size, color, anchor_x="left"):
        return pyglet.text.Label(
            text, font_name=self._family, font_size=size, dpi=96,
            x=-10000, y=-10000, color=color,
            anchor_x=anchor_x, anchor_y="bottom")

    def _measure(self, ch, size, color):
        """Glyph metrics, memoized per (char, size). Advances come
        straight from the font's glyph table (glyph.advance), which is
        exactly what pyglet's own text layout uses — proportional
        fonts like Alata have wide bearings on M/m that lab.width on a
        single-char label under-reports, making adjacent glyphs
        overlap. The first call per font/size draws a throwaway label
        to force layout (the FBO must already be bound); afterwards
        rebuilds draw only the final compose labels. No label pooling:
        pyglet Labels misbehave when reused across rebuilds (stale
        vertex lists => garbled text).
        """
        key = (ch, size)
        hit = self._measure_cache.get(key)
        if hit is not None:
            return hit        # Get the loaded font object for this size (cached), then read
        # the real glyph metrics from it.
        fnt = self._font_cache.get(size)
        if fnt is None:
            fnt = pyglet.font.load(self._family, size=size, dpi=96)
            self._font_cache[size] = fnt
        try:
            glyph = fnt.get_glyphs(ch)
            # pyglet version drift: some builds return (glyphs, pos),
            # some just a list — normalize to the Glyph object.
            if isinstance(glyph, tuple):
                glyph = glyph[0]
            if isinstance(glyph, list):
                glyph = glyph[0]
            adv = int(getattr(glyph, "advance", 0) or 0)
            # INK-AWARE ADVANCE FLOOR: some fonts draw glyphs wider
            # than their declared advance box (overhangs on M/w/swash
            # caps), so hand-placement at pure advances lets ink
            # overlap. glyph.vertices = (lsb, bottom, right, top) in
            # this pyglet; if the ink's right edge passes the advance,
            # raise the effective advance to cover the ink plus a 1px
            # pad. If the ink starts LEFT of the pen (negative lsb —
            # e.g. Story Script 'j' = -14), return a left pad so the
            # composer shifts THIS glyph right by that amount (an
            # advance floor can't fix left-side overhang).
            left_pad = 0
            try:
                verts = getattr(glyph, "vertices", None)
                if verts and adv > 0:
                    right_edge = int(verts[2])
                    if right_edge > adv:
                        adv = right_edge + 1
                    lsb = int(verts[0])
                    if lsb < 0:
                        left_pad = -lsb
            except Exception:
                pass
        except Exception:
            adv = 0
            left_pad = 0
        if adv <= 0:
            # Fallback: the old label-measure path.
            lab = pyglet.text.Label(
                ch, font_name=self._family, font_size=size, dpi=96,
                x=0, y=0, color=color,
                anchor_x="left", anchor_y="baseline")
            lab.draw()          # forces layout (into the bound FBO)
            adv = int(getattr(lab, "width", 0) or 0)
            lab.delete()
        asc = int(getattr(fnt, "ascent", 0) or size)
        desc = int(getattr(fnt, "descent", 0) or 0)
        res = (adv or int(size * 0.62), asc, desc, left_pad)
        self._measure_cache[key] = res
        return res

    # ------------- per-second rebuild -------------
    def _rebuild(self, app, cfg, w, h):
        """Render the clock into the offscreen texture; returns the
        blit rect (x0, y0, bw, bh) in GL pixel coordinates."""
        import moderngl
        ctx = app.ctx

        # resolve family ("" or unknown -> fallback mono)
        names = font_names()
        fam = cfg.get("font") or ""
        self._family = fam if fam in names else _FALLBACK_FAMILY
        try:
            pyglet.font.load(self._family, size=12)
        except Exception:
            self._family = _FALLBACK_FAMILY

        k = h / 1080.0
        scl = float(cfg.get("scale", 1.0))
        size_main = max(8, int(round(144.0 * k * scl
                                     * float(cfg.get("size_main", 100))
                                     / 100.0)))
        size_sub = max(7, int(round(32.0 * k * scl
                                    * float(cfg.get("size_sub", 100))
                                    / 100.0)))
        size_date = size_sub
        if cfg.get("date"):
            size_date = max(7, int(round(32.0 * k * scl
                                         * float(cfg.get("size_date", 100))
                                         / 100.0)))
        margin = int(round(_MARGIN_PX * k))
        gap = int(round(_GAP_PX * k))
        alpha = int(round(255 * max(0, min(100,
                    int(cfg.get("opacity", 100)))) / 100.0))
        color = (int(round(2.55 * max(0, min(100,
                    int(cfg.get("hue_r", 100)))))),
                 int(round(2.55 * max(0, min(100,
                    int(cfg.get("hue_g", 100)))))),
                 int(round(2.55 * max(0, min(100,
                    int(cfg.get("hue_b", 100)))))),
                 alpha)

        sec = int(_time.time())
        now = datetime.datetime.now()
        fmt = cfg.get("format", "am/pm small")
        # Blink: keep the real ":" glyph in the string (identical
        # layout every beat) and make it invisible on off-beats — a
        # space has a different advance and makes centered mode wobble.
        blink_off = bool(cfg.get("blink")) and sec % 2 == 1
        mer = ""
        if fmt == "24 hr":
            time_text = now.strftime("%H:%M")
        elif fmt == "am/pm large":
            time_text = now.strftime("%I:%M %p") \
                .upper().lstrip("0")
        else:
            time_text = now.strftime("%I:%M").lstrip("0")
            mer = now.strftime("%p").lower()

        date_text = now.strftime("%A, %B %d, %Y") \
            if cfg.get("date") else ""

        if self._size != (w, h) or self._tex is None:
            self._size = (w, h)
            if self._tex is not None:
                try:
                    self._fbo.release()
                    self._tex.release()
                except Exception:
                    pass
            self._tex = ctx.texture((w, h), 4)
            self._tex.filter = (moderngl.NEAREST, moderngl.NEAREST)
            self._fbo = ctx.framebuffer(color_attachments=[self._tex])

        placement = cfg.get("placement", "bottom-right")
        kern_base = int(cfg.get("kerning", 0))
        kern_main = int(round(kern_base * k * float(cfg.get("scale", 1.0))
                              * size_main / 144.0))
        kern_sub = int(round(kern_base * k * float(cfg.get("scale", 1.0))
                             * size_sub / 144.0))
        # Date row has its own tracking control; falls back to the
        # global kerning for older configs via DEFAULTS fill-in.
        kern_date = int(round(
            int(cfg.get("date_kerning", cfg.get("kerning", 0)))
            * k * float(cfg.get("scale", 1.0))
            * size_date / 144.0))
        # ':' nudge (px at 1080p), scaled like every other px quantity
        colon_dx = int(round(float(cfg.get("colon_x", 0)) * k * scl))
        colon_dy = int(round(float(cfg.get("colon_y", 0)) * k * scl))
        # Colon GAP: symmetric split around the ':'. +loosens (left
        # group slides left by gap/2, right group slides right by
        # gap/2, ':' stays put); -tightens. Scaled like other px
        # quantities so the feel matches the other nudges.
        cg = float(cfg.get("colon_gap", 0))
        gap_half = int(round(cg * 0.5 * k * scl))

        # Bind the offscreen FBO FIRST — every measurement draw below
        # paints pixels, and if the screen is still the render target
        # they land in the corner of the real framebuffer (the
        # "jumbled glyph pile" flash bug).
        self._fbo.use()
        ctx.clear(0.0, 0.0, 0.0, 0.0)
        ctx.viewport = (0, 0, w, h)

        def _compose(text, size, kern, color):
            """Measure each char (cached metrics — no draw), return
            (items, width, max_ascent, max_descent). Items are tuples
            (label, x_offset, char); fresh Labels per rebuild, deleted
            at the end of _rebuild. Allocation churn stays low because
            _measure no longer creates a label per character."""
            items = []
            x = 0
            amax = 0
            dmax = 0
            for ch in text:
                cw, asc, desc, lpad = self._measure(ch, size, color)
                c = color
                if blink_off and ch == ":":
                    c = (color[0], color[1], color[2], 0)
                lab = pyglet.text.Label(
                    ch, font_name=self._family, font_size=size, dpi=96,
                    x=0, y=0, color=c,
                    anchor_x="left", anchor_y="baseline")
                items.append((lab, x + lpad, ch))
                x += cw + kern
                amax = max(amax, asc)
                dmax = max(dmax, desc)
            if items:
                x -= kern       # no trailing kern
            return items, max(x, 1), max(amax, 1), dmax

        main_items, tw, th_a, th_d = _compose(time_text, size_main,
                                              kern_main, color)
        mer_items, mw, mh_a, mh_d = (_compose(mer, size_sub, kern_sub,
                                              color)
                                     if mer else ([], 0, 0, 0))
        date_items, dw, dh_a, dh_d = (_compose(date_text, size_date,
                                               kern_date, color)
                                      if date_text else ([], 0, 0, 0))

        def _place_main(y):
            """Position the time-line labels; the ':' gets the user's
            nudge offsets, glyphs left of the ':' shift by -gap_half
            and glyphs right of it by +gap_half (colon-gap control:
            tightens/loosens the space AROUND the ':'), everything
            else sits on the grid."""
            seen_colon = False
            for lab, xo, ch in main_items:
                if ch == ":":
                    seen_colon = True
                    dx = colon_dx
                else:
                    dx = -gap_half if not seen_colon else gap_half
                lab.position = (x_time + xo + dx,
                                y + (colon_dy if ch == ":" else 0), 0)

        # ---- INK-space vertical layout ----
        # Font metrics overstate the ink: ascent reserves headroom that
        # digits never use, and metric descent pads below the baseline.
        # Centering on metric boxes pushed the clock visibly off-center
        # (unequal rectangles above/below in the screenshot). Estimate
        # real ink extents instead: cap height ~72% of ascent; a
        # descender ~21% of ascent, only when text HAS descenders.
        _DESC_CHARS = "pgjqy"

        def _cap(ascent):
            return ascent * 0.72

        def _desc(text, ascent):
            return ascent * 0.21 if any(c in _DESC_CHARS
                                        for c in text) else 0.0

        cap_main = _cap(th_a)                    # digits: 0 below base
        below_main = _desc(mer, mh_a)            # "pm" descends ('p')
        cap_date = _cap(dh_a)
        below_date = _desc(date_text, dh_a)      # 'y' in e.g. Friday
        # Visual gap between the time-line ink bottom and date ink top
        # is exactly `gap` — not metric-descent + metric-ascent paddings.
        ink_below_time = below_main
        date_drop = ink_below_time + gap + cap_date   # baseline delta
        ink_h = cap_main + below_main + gap + cap_date + below_date

        line_h = th_a + th_d            # metric height (blit rect use)
        comp_w = tw + (gap + mw if mer_items else 0)
        date_h = (th_d + dh_a + gap) if date_items else 0
        total_h = line_h + date_h

        # Edge inset: 50 px at 1080p from the nearest edges — applied
        # per-corner so every placement keeps the same breathing room.
        edge = int(round(50.0 * k))

        # Total drawn width including the am/pm suffix; the widest of
        # the two rows drives centering/right-flush so neither row can
        # poke outside the composition.
        row_w = max(comp_w, dw if date_items else 0)

        # x: grow-from-corner anchoring (centered grows from center).
        # When the menu panel is open, the usable scene area ends at
        # the panel's left edge — right/centered placements must stay
        # fully left of it so the clock never overlaps the menu.
        menu_rect = getattr(app, "_menu_rect", None)
        x_right_limit = w
        x_center_w = w
        if menu_rect is not None:
            x_right_limit = int(menu_rect[0])       # panel left edge
            x_center_w = x_right_limit
        if placement.endswith("right"):
            x_right = x_right_limit - margin - edge
            # COLON-GAP ANCHORING: the gap shifts glyphs around the ':'
            # (left group -gap_half, right group +gap_half). Anchor the
            # placement's pinned edge so scrubbing the gap only makes
            # the composition GROW, never slide: right placements hold
            # the right ink edge (rightmost = x_time+comp_w+gap_half =
            # x_right), left placements hold the left ink edge
            # (leftmost = x_time-gap_half = margin+edge), centered
            # splits the growth evenly around the middle.
            x_time = x_right - comp_w - gap_half
            x_date = x_right - (dw if date_items else 0)
        elif placement == "centered":
            x_time = (x_center_w - (comp_w + 2 * gap_half)) // 2
            x_date = (x_center_w - (dw if date_items else 0)) // 2
        else:
            x_time = margin + edge + gap_half
            x_date = margin + edge
        # y: the TIME BASELINE, in ink space. Bottom placements: the
        # lowest ink (descender or date bottom) clears the margin.
        if placement.startswith("top"):
            y_top_ink = h - margin - edge          # highest ink edge
            y_base = y_top_ink - cap_main
        elif placement == "centered":
            # true vertical center: equal ink above and below
            y_base = (h + cap_main - ink_h) // 2
        else:
            lowest = below_main + (date_drop + below_date
                                   if date_items else 0.0)
            y_base = int(margin + edge + lowest)
            # HUD/DEBUG STACK (bottom-left only): with the H overlay
            # (including the ';' debug lines, which grow the same
            # band) live, the clock lifts to sit ON TOP of the HUD
            # instead of hiding behind it. Lift = the measured HUD
            # band height (published by overlays.py each frame it
            # draws as _hud_stack_px; zeroed immediately when the HUD
            # is off). CLAMPED: the lift must never push the clock's
            # ink past the top of the screen — past it, the blit
            # rect inverts (y_bot > y_top) and the resulting
            # negative viewport height is a NATIVE GL crash with no
            # Python traceback.
            if placement == "bottom-left" and app.show_hud \
                    and not getattr(app, "_clock_preview_active",
                                    False):
                # _hud_stack_px is an ABSOLUTE target: the y where
                # the clock's bottom ink should sit (overlays.py
                # computes HUD-top + 50px clearance). Raise the
                # baseline to it; never lower the clock.
                target = int(getattr(app.overlays, "_hud_stack_px", 0)
                             or 0)
                if target > y_base:
                    # _hud_stack_px is an ABSOLUTE target: the y where
                    # the clock's BOTTOM INK should sit. y_base is the
                    # TIME BASELINE, with descenders ('p' in am/pm) and
                    # the date row hanging BELOW it (=`lowest`) — apply
                    # the lift to the baseline so the bottom ink, not
                    # the baseline, lands on the target.
                    # CLAMP: ink must stay on screen — past the top
                    # the blit rect inverts (y_bot > y_top) and the
                    # negative viewport height is a NATIVE GL crash.
                    top_extent = th_a + (mh_a if mer_items else 0.0)
                    max_base = int(h - margin - edge - _PAD_PX
                                   - top_extent - lowest)
                    y_base = min(int(round(target + lowest)),
                                 max(max_base, y_base))

        _place_main(y_base)
        x_mer = x_time + tw + gap
        for lab, xo, _ch in mer_items:
            lab.position = (x_mer + xo, y_base, 0)   # same baseline
        if date_items:
            y_date = y_base - date_drop
            for lab, xo, _ch in date_items:
                lab.position = (x_date + xo, y_date, 0)

        ctx.clear(0.0, 0.0, 0.0, 0.0)
        for lab, _xo, _ch in main_items + mer_items + date_items:
            lab.draw()

        # ---- measured ink correction (vertical) ----
        # The cap-height estimates above are font-dependent guesses;
        # for centered placement measure the REAL ink bounds from the
        # just-rendered FBO band and shift so ink is truly centered.
        if placement == "centered":
            try:
                import numpy as _np
                bx0 = max(0, min(x_time, x_date) - 4)
                bx1 = min(w, max(x_time + comp_w,
                                 (x_date + dw) if date_items
                                 else x_time + comp_w) + 4)
                # Read window must cover BOTH rows' ink — generously,
                # since the cap estimates undershoot real glyphs (same
                # root cause as the cropping bug). GL origin is
                # bottom-left, so by0 must reach well below the date.
                by0 = max(0, y_base - date_drop - dh_a * 1.2 - 24) \
                    if date_items else max(0, y_base - th_d * 3 - 24)
                by1 = min(h, y_base + th_a * 1.5 + 24)
                bh = max(1, by1 - by0)
                # components=4 is REQUIRED: the default read is RGB,
                # and we reshape to 4 channels — without it the reshape
                # throws, the except swallows it, and the correction
                # silently never applies (the "off-center" bug).
                raw = self._fbo.read(bx0, by0, bx1 - bx0, bh, components=4)
                arr = _np.frombuffer(raw, dtype=_np.uint8)
                arr = arr.reshape(bh, bx1 - bx0, 4)
                rows = _np.where(arr[:, :, 3].max(axis=1) > 8)[0]
                if len(rows):
                    ink_mid = by0 + (int(rows[0]) + int(rows[-1])) / 2.0
                    dy = int(round(h / 2.0 - ink_mid))
                else:
                    dy = 0
            except Exception:
                dy = 0
            if dy:
                y_base += dy
                if date_items:
                    y_date += dy
                _place_main(y_base)
                for lab, xo, _ch in mer_items:
                    lab.position = (x_mer + xo, y_base, 0)
                for lab, xo, _ch in date_items:
                    lab.position = (x_date + xo, y_date, 0)
                ctx.clear(0.0, 0.0, 0.0, 0.0)
                for lab, _xo, _ch in main_items + mer_items + date_items:
                    lab.draw()
        ctx.screen.use()
        ctx.viewport = (0, 0, w, h)
        for lab, _xo, _ch in main_items + mer_items + date_items:
            lab.delete()

        # Blit rect: METRIC-based bounds + pad. Ink-ratio heuristics
        # (0.72 cap etc.) are positioning aids only — fonts vary enough
        # that clipping the band to estimated ink crops real glyphs.
        # Metric ascent/descent are the true outer envelope of drawn
        # text, so they can never crop; the cost is a slightly larger
        # (still tiny) blit band.
        # COLON-GAP: the gap shifts glyphs symmetrically around the ':'
        # (±gap_half), so the drawn ink spans [x_time - gap_half,
        # x_time + comp_w + gap_half]; widen the band to match or the
        # outermost glyphs clip when the composition grows.
        ink_top = y_base + th_a + (mh_a if mer_items else 0)
        ink_bot = y_base - th_d
        if date_items:
            ink_bot = min(ink_bot, y_date - dh_d)
        x_left = min(x_time - gap_half,
                     x_date if date_items else x_time - gap_half)
        x_right_edge = max(x_time + comp_w + gap_half,
                           (x_date + dw) if date_items
                           else x_time + comp_w + gap_half)
        y_top = min(h, ink_top + _PAD_PX)
        y_bot = max(0, ink_bot - _PAD_PX)
        # belt-and-braces: an inverted band (bot at/above top) must
        # never reach the GL viewport — clamp, don't crash
        if y_bot >= y_top:
            y_bot = max(0, y_top - 1)
        x0 = max(0, x_left - _PAD_PX)
        x1 = min(w, x_right_edge + _PAD_PX)
        return (x0, y_bot, x1 - x0, y_top - y_bot)

    # ------------- per-frame entry point -------------
    def toggle(self, app):
        toggle(app)

    def cycle_placement(self, app):
        cycle_placement(app)

    def draw(self, app):
        cfg = get_cfg(app)
        preview = bool(getattr(app, "_clock_preview_active", False))
        if not cfg.get("visible") and not preview:
            return
        # Live preview (clock settings in focus under the menu): the
        # clock renders at its REAL configured placement, clamped left
        # of the open menu panel (via _menu_rect) so nothing overlaps
        # the list — every corner previews where it will actually sit.
        # Overridden at draw time only; the saved config is never
        # touched, so exiting the section restores the previous
        # visibility/placement naturally.
        # spec change: the bottom-left clock no longer HIDES while
        # the HUD is visible — it lifts to sit on top of the HUD band
        # (see the HUD/DEBUG STACK block in _rebuild). The ';' debug
        # extension counts as HUD (it grows the same band). The
        # preview ignores HUD rules (it's an editing aid).
        hud_stack_active = (
            not preview
            and cfg.get("placement") == "bottom-left"
            and app.show_hud)
        w, h = app.win.get_framebuffer_size()
        sig = (cfg.get("placement"), cfg.get("format"), cfg.get("font"),
               cfg.get("date"), cfg.get("blink"), cfg.get("scale"),
               cfg.get("kerning"), cfg.get("size_main"),
               cfg.get("size_sub"), cfg.get("size_date"),
               cfg.get("hue_r"), cfg.get("hue_g"), cfg.get("hue_b"),
               cfg.get("opacity"), cfg.get("colon_x"),
               cfg.get("colon_y"), cfg.get("colon_gap"),
               # include the menu-open clamp so opening/closing the
               # menu forces a reposition (avoids stale overlap)
               bool(getattr(app, "_menu_rect", None)),
               # include the HUD-stack lift so H/;/debug growth
               # forces a reposition (stale overlap, same class of
               # bug as the menu clamp above)
               hud_stack_active,
               int(getattr(app.overlays, "_hud_stack_px", 0) or 0)
               if hud_stack_active else 0)
        if self._size != (w, h):
            self._size = (w, h)
            self._tex = None
        sec = int(_time.time())
        if sec != self._last_sec or sig != self._sig \
                or self._tex is None:
            if sig != self._sig:
                self._measure_cache.clear()
                self._font_cache.clear()
            self._last_sec = sec
            self._sig = sig
            try:
                self._rect = self._rebuild(app, cfg, w, h)
            except Exception:
                import traceback
                traceback.print_exc()
                self._rect = None
                return
        rect = self._rect
        if not rect:
            return
        x0, y0, bw, bh = rect
        import moderngl
        ctx = app.ctx
        try:
            ctx.enable(moderngl.BLEND)
            ctx.blend_func = (moderngl.SRC_ALPHA,
                              moderngl.ONE_MINUS_SRC_ALPHA)
            prog, _quad, vao = self._ensure_blit(ctx)
            ctx.viewport = (int(x0), int(y0),
                           max(1, int(bw)), max(1, int(bh)))
            prog["u_x0"].value = x0 / float(w)
            prog["u_xrange"].value = bw / float(w)
            prog["u_y0"].value = y0 / float(h)
            prog["u_yrange"].value = bh / float(h)
            self._tex.use(0)
            prog["u_tex"].value = 0
            vao.render(moderngl.TRIANGLE_STRIP)
            ctx.viewport = (0, 0, w, h)
            ctx.disable(moderngl.BLEND)
        except Exception:
            try:
                ctx.viewport = (0, 0, w, h)
            except Exception:
                pass
