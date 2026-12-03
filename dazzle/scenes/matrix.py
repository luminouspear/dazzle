# dazzle/scenes/matrix.py
# MATRIX — classic text rain, CPU-simulated. Python maintains every
# column (head position, speed, glyph strip) and writes a glyph-grid
# texture each frame; the shader stamps REAL glyphs from a font
# atlas. Text is always legible: one character per cell, gaps and
# all, streaming from the top down like the film.
#
# CONTROLS:
#   Q STREAM    — FILM / REGULAR / DENSE WALL / RAPID STORM
#   W PALETTE   — action: jump the color world (band-mapped spans)
#   E BACKDROP  — VOID / ECHO / SCANLINES / PULSEGLOW
#   R BINDING   — column zones ride the 5 bands: OFF/GENTLE/LIVE/
#                 LOCKED (a silent band freezes its columns)
#   T RESPONSE  — CALM / ALIVE / HOT / PSYCH (heat: speed, brightness,
#                 hue push, saturation)
#   Y PHOSPHOR  — DIM CONSOLE / TUBEGLOW / BRIGHT / OVERLOAD (bloom)
import math
import os
import random

from pyglet.window import key as K

from .base import Scene, COMMON_GLSL, INTERACT_UNIFORMS

# ------------------------------------------------------------------
# NAMED CONSTANTS
# ------------------------------------------------------------------

ATLAS_COLS = 16
ATLAS_ROWS = 8
ATLAS_GLYPH_PX = 32
GLYPHS = ("アイウエオカキクケコサシスセソタチツテトナニヌネノ"
          "ハヒフヘホマミムメモヤユヨラリルレロワヲンヴ"
          "0123456789:=*+-<>abcdefghijklmnopqrstuvwxyz")
N_GLYPHS = ATLAS_COLS * ATLAS_ROWS

# simulation grid (glyph cells across the whole screen)
GRID_W = 80
GRID_H = 45

# --- Q STREAM: (fraction of columns active, rows/sec, tail rows) ---
STREAM_PRESETS = [
    # name      colFrac  speed    tail
    ("FILM",    1.00,    7.0,     24.0),
    ("REGULAR", 1.00,    9.0,     30.0),
    ("DENSE",   1.00,    9.0,     36.0),
    ("RAPID",   1.00,    20.0,    30.0),
]
# --- look ---
HEAD_ROWS = 1.6             # rows counted as bright head
HEAD_BOOST = 3.8            # head brightness multiplier
HEAD_WHITE = 0.70           # head desaturation toward white
TAIL_CURVE = 1.2            # tail falloff power
GAP_CHANCE = 0.12           # fraction of strip slots blank
MUTATION_HZ = 1.0           # glyph re-roll attempts per second
MUTATION_PROB = 0.05
DEPTH_DIM_FRACTION = 0.75    # fraction of columns rendered dimmer
DEPTH_DIM_FACTOR = 0.55     # ...by this much (depth cue)

# --- R BINDING ---
BIND_GAIN = [0.0, 0.6, 1.2, 1.8]
BIND_FREEZE = [0.0, 0.0, 0.0, 1.0]

# --- T RESPONSE ---
RESPONSE_PRESETS = [0.0, 0.6, 1.2, 2.0]
RESP_SPEED_GAIN = 0.9       # live level -> speed multiplier add
RESP_BRIGHT_GAIN = 0.6      # live level -> brightness add
HEAT_HUE_PUSH = 0.09
HEAT_SAT_GAIN = 0.35

# --- Y PHOSPHOR: (tail gain, head gain, halo) ---
PHOSPHOR_PRESETS = [
    (0.85, 1.2, 0.8),       # DIM CONSOLE
    (1.15, 1.8, 2.2),       # TUBEGLOW
    (1.50, 2.4, 4.0),       # BRIGHT
    (1.90, 3.2, 7.0),       # OVERLOAD
]
HALO_START = 0.35

# --- W PALETTES: (base hue, span across zones, sat) ---
PALETTES = [
    (0.33, 0.18, 0.95),     # GREEN BROAD
    (0.33, 0.02, 1.00),     # GREEN MONO
    (0.11, 0.20, 0.95),     # EMBER
    (0.55, 0.22, 0.90),     # GLACIER
    (0.85, 0.25, 0.95),     # NEON DUEL
    (0.45, 0.35, 0.85),     # SPECTRUM
    (0.62, 0.10, 0.80),     # GHOST
    (0.99, 0.15, 0.90),     # BLOOD
]
PALETTE_NAMES = ["GREEN BROAD", "GREEN MONO", "EMBER", "GLACIER",
                 "NEON DUEL", "SPECTRUM", "GHOST", "BLOOD"]

# --- E BACKDROP ---
SCANLINE_DEPTH = 0.25
SCAN_FLICKER_HZ = 0.7
ECHO_GAIN = 0.35
GLOW_GAIN = 0.5

MASTER_LO = 0.80
MASTER_GAIN = 0.20
SHOULDER_GAIN = 0.38
CAP_VALUE = 0.95

FONT_CANDIDATES = ["C:/Windows/Fonts/msmincho.ttc",
                   "C:/Windows/Fonts/msgothic.ttc",
                   "C:/Windows/Fonts/consola.ttf",
                   "C:/Windows/Fonts/arial.ttf",
                   "/usr/share/fonts/opentype/noto/"
                   "NotoSansCJK-Regular.ttc",
                   "/System/Library/Fonts/PingFang.ttc"]

OPTS = [
    {"name": "STREAM",
     "labels": ["FILM", "REGULAR", "DENSE", "RAPID"],
     "values": [0.0, 1.0, 2.0, 3.0]},                       # slot 0 (Q)
    {"name": "PALETTE", "labels": ["-"], "values": [0.0]},  # W action
    {"name": "BACKDROP",
     "labels": ["VOID", "ECHO", "SCANLINES", "PULSEGLOW"],
     "values": [0.0, 1.0, 2.0, 3.0]},                       # slot 2 (E)
    {"name": "BINDING",
     "labels": ["OFF", "GENTLE", "LIVE", "LOCKED"],
     "values": [0.0, 1.0, 2.0, 3.0]},                       # slot 3 (R)
    {"name": "RESPONSE",
     "labels": ["CALM", "ALIVE", "HOT", "PSYCH"],
     "values": [0.0, 1.0, 2.0, 3.0]},                       # slot 4 (T)
    {"name": "PHOSPHOR",
     "labels": ["DIM CONSOLE", "TUBEGLOW", "BRIGHT", "OVERLOAD"],
     "values": [0.0, 1.0, 2.0, 3.0]},                       # slot 5 (Y)
]

ACTIONS = {K.W: "action_palette"}

_GLSL_DEFS = """
#define ATLAS_COLS      %d
#define ATLAS_ROWS      %d
#define GRID_W          %d
#define GRID_H          %d
#define HEAD_WHITE      %.3f
#define HEAT_HUE_PUSH   %.3f
#define HEAT_SAT_GAIN   %.3f
#define HALO_START      %.3f
#define SCAN_DEPTH      %.3f
#define SCAN_FLICK_HZ   %.3f
#define ECHO_GAIN       %.3f
#define GLOW_GAIN       %.3f
#define MASTER_LO       %.3f
#define MASTER_GAIN     %.3f
#define SHOULDER_GAIN   %.3f
#define CAP_VALUE       %.3f
""" % (ATLAS_COLS, ATLAS_ROWS, GRID_W, GRID_H, HEAD_WHITE, HEAT_HUE_PUSH, HEAT_SAT_GAIN,
       HALO_START, SCANLINE_DEPTH, SCAN_FLICKER_HZ, ECHO_GAIN,
       GLOW_GAIN, MASTER_LO, MASTER_GAIN, SHOULDER_GAIN, CAP_VALUE)

FRAG_SRC = """
#version 330
""" + INTERACT_UNIFORMS + """
uniform sampler2D u_grid;   // per-cell: glyph, brightness, head
uniform sampler2D u_atlas;  // glyph atlas (ink in R)
uniform float u_tailB;
uniform float u_headB;
uniform float u_halo;
uniform float u_back;
uniform float u_palHue;
uniform float u_palSpan;
uniform float u_palSat;
uniform float u_hueOff;
uniform float u_resp;
in  vec2 v_uv;
out vec4 frag;
""" + COMMON_GLSL + _GLSL_DEFS + """

float glyphInk(vec2 inCell, float gidx) {
    float g = floor(mod(gidx, float(ATLAS_COLS * ATLAS_ROWS)));
    float gx = mod(g, float(ATLAS_COLS));
    float gy = floor(g / float(ATLAS_COLS));
    vec2 auv = (vec2(gx, gy) + inCell)
             / vec2(float(ATLAS_COLS), float(ATLAS_ROWS));
    return texture(u_atlas, auv).r;
}

void main() {
    // grid cell this pixel belongs to
    vec2 grid = v_uv * vec2(float(GRID_W), float(GRID_H));
    ivec2 cid = ivec2(floor(grid));
    vec2 inCell = fract(grid);

    vec4 cellv = texelFetch(u_grid, cid, 0);
    float present = step(0.5, cellv.a);
    float gidx = cellv.r * 255.0;
    float bright = cellv.g;
    float headF = cellv.b;

    float ink = glyphInk(inCell, gidx) * present;

    // zone -> band hue (band-mapped palette)
    float zoneF = floor(float(cid.x) / float(GRID_W) * 5.0);
    float zone = clamp(zoneF, 0.0, 4.0);
    float band = u_ch[int(zone)] * u_amt[int(zone)];
    float live = (u_ch[0] * u_amt[0] + u_ch[1] * u_amt[1]
                + u_ch[2] * u_amt[2] + u_ch[3] * u_amt[3]
                + u_ch[4] * u_amt[4]) * 0.2;
    float heat = live * u_resp;

    float hue = fract(u_palHue + u_hueOff
                      + zone / 5.0 * u_palSpan
                      + HEAT_HUE_PUSH * heat);
    float sat = clamp(u_palSat + HEAT_SAT_GAIN * heat
                      - headF * HEAD_WHITE, 0.0, 1.0);
    float v = ink * bright * u_tailB * 2.0
            + ink * headF * u_headB * (0.5 + band);
    vec3 col = hsv(hue, sat, v);

    // ---- E BACKDROP ----
    if (u_back > 0.5 && u_back < 1.5) {
        col *= (1.0 + ECHO_GAIN * live);
    } else if (u_back > 1.5 && u_back < 2.5) {
        float scan = 1.0 - SCAN_DEPTH
                   * step(0.5, fract(v_uv.y * u_res.y / 3.0));
        float flick2 = 0.92 + 0.08 * sin(u_time * SCAN_FLICK_HZ
                                         * 6.2831853);
        col *= scan * flick2;
    } else if (u_back > 2.5) {
        float glow = exp(-length(v_uv - vec2(0.5, 0.35)) * 2.2)
                   * (0.10 + GLOW_GAIN * live * (0.5 + u_resp));
        col += hsv(fract(u_palHue), 0.6, glow);
    }

    col *= MASTER_LO + MASTER_GAIN * u_rms;

    // ---- Y PHOSPHOR bloom ----
    float lum = dot(col, vec3(0.299, 0.587, 0.114));
    float haloAmt = smoothstep(HALO_START, 0.85, lum) * u_halo;
    // hue-preserving bloom: bleed the pixel's own color outward
    col += col * haloAmt;
    // plus a slight whitening at extreme glow so heads read "hot"
    col += vec3(haloAmt * haloAmt * 0.35);

    col = col / (1.0 + SHOULDER_GAIN * max(max(col.r, col.g),
                                           col.b));
    frag = vec4(clamp(col, vec3(0.0), vec3(CAP_VALUE)), 1.0);
}
"""

def _build_atlas_image():
    """Rasterize GLYPHS into a font-atlas sheet (white ink, 'L')."""
    try:
        from PIL import Image, ImageDraw, ImageFont
    except ImportError:
        return None
    w = ATLAS_COLS * ATLAS_GLYPH_PX
    h = ATLAS_ROWS * ATLAS_GLYPH_PX
    img = Image.new("L", (w, h), 0)
    draw = ImageDraw.Draw(img)
    font = None
    for path in FONT_CANDIDATES:
        if os.path.exists(path):
            try:
                font = ImageFont.truetype(path, ATLAS_GLYPH_PX - 6)
                break
            except OSError:
                continue
    if font is None:
        font = ImageFont.load_default()
    for i, ch in enumerate(GLYPHS[:N_GLYPHS]):
        cx = (i % ATLAS_COLS) * ATLAS_GLYPH_PX
        cy = (i // ATLAS_COLS) * ATLAS_GLYPH_PX
        draw.text((cx + 3, cy + 2), ch, fill=255, font=font)
    return img.tobytes(), (w, h)

def _stable_hash(a, b):
    """Deterministic 0..1 hash for (column, absolute-row) pairs."""
    x = math.sin(a * 127.1 + b * 311.7) * 43758.5453
    return x - math.floor(x)

class _Column:
    __slots__ = ("active", "head", "speed", "dim", "respawn_at")

    def __init__(self, col_frac, speed, rng):
        self.active = rng.random() < col_frac
        # stagger starts so streams begin top-feeding immediately
        self.head = rng.uniform(-GRID_H, GRID_H * 0.5)
        self.speed = speed * rng.uniform(0.75, 1.25)
        self.dim = rng.random() < DEPTH_DIM_FRACTION
        self.respawn_at = None

class MatrixScene(Scene):
    scene_id = "matrix"
    display_name = "Matrix"
    default_params = (1.0, 0.33, 0.5, 1.1)
    OPTS = OPTS
    ACTIONS = ACTIONS
    interactive = True
    FRAG_SRC = FRAG_SRC

    def __init__(self):
        super().__init__()
        self.palette = PALETTES[0]
        self.hue_off = 0.0
        self._atlas_tex = None
        self._grid_tex = None
        self.columns = None
        self._stream_idx = -1      # force (re)build on first bind

    def _ensure_atlas(self, ctx):
        if self._atlas_tex is not None:
            return
        built = _build_atlas_image()
        if built is None:
            self._atlas_tex = False
            return
        data, (w, h) = built
        tex = ctx.texture((w, h), 1, data)
        tex.filter = (ctx.LINEAR, ctx.LINEAR)
        tex.repeat_x = False
        tex.repeat_y = False
        self._atlas_tex = tex

    def _ensure_grid(self, ctx):
        if self._grid_tex is None:
            self._grid_tex = ctx.texture((GRID_W, GRID_H), 4)
            self._grid_tex.filter = (ctx.NEAREST, ctx.NEAREST)
            self._grid_tex.repeat_x = False
            self._grid_tex.repeat_y = False

    def _build_columns(self, stream_idx, rng):
        _name, col_frac, speed, _tail = STREAM_PRESETS[stream_idx]
        self.columns = [_Column(col_frac, speed, rng)
                        for _ in range(GRID_W)]

    def action_palette(self, app):
        try:
            current = PALETTES.index(self.palette)
        except ValueError:
            current = 0
        nxt = random.randrange(len(PALETTES) - 1)
        if nxt >= current:
            nxt += 1
        self.palette = PALETTES[nxt]
        self.hue_off = random.random() * 0.08

    def action_slot_label(self, slot):
        if slot == 1:
            try:
                i = PALETTES.index(self.palette)
            except ValueError:
                i = 0
            return "PALETTE: %s" % PALETTE_NAMES[i]
        return "-"

    def _update_sim(self, dt, groups, amts, q, r, resp):
        """Advance columns and return the RGBA byte grid.
        Screen-top = high row index (buffer flipped in shader)."""
        _name, _cf, base_speed, tail = STREAM_PRESETS[q]
        bind_gain = BIND_GAIN[r]
        freeze = BIND_FREEZE[r]
        live = sum(g * a for g, a in zip(groups, amts)) / 5.0
        speed_heat = 1.0 + RESP_SPEED_GAIN * resp * live * 2.0
        tail_rows = tail

        buf = bytearray(GRID_W * GRID_H * 4)
        for c in range(GRID_W):
            col = self.columns[c]
            if not col.active:
                continue
            zone = int(c / GRID_W * 5)
            band = groups[zone] * amts[zone]
            spd = col.speed * speed_heat
            if bind_gain > 0.0:
                spd *= 1.0 + bind_gain * band
            if freeze > 0.5 and band < 0.02:
                spd = 0.0
            col.head += spd * dt
            # head is a "height above screen top" counter that
            # grows; once the tail clears the bottom, respawn above
            if col.head - tail_rows > GRID_H:
                col.head = -random.random() * GRID_H * 0.3
            bright_mul = (DEPTH_DIM_FACTOR if col.dim else 1.0)

            top = int(math.floor(col.head - tail_rows))
            bot = int(math.ceil(col.head))
            for row in range(max(top, 0),
                             min(bot, GRID_H - 1) + 1):
                age = col.head - row       # 0 at head, grows upward
                if age < 0.0 or age > tail_rows:
                    continue
                afrac = age / tail_rows
                env = (1.0 - afrac) ** TAIL_CURVE
                head_f = 1.0 if age < HEAD_ROWS else 0.0
                if head_f > 0.0:
                    env = 1.0
                # glyph identity: stable per (col, absolute row)
                abs_row = row - int(math.floor(col.head))
                h1 = _stable_hash(c * 1.618, abs_row * 7.31)
                if h1 < GAP_CHANCE:
                    continue
                gidx = int(h1 * N_GLYPHS) % N_GLYPHS
                bright = min(env * bright_mul * 2.0
                             * (1.0 + RESP_BRIGHT_GAIN * resp
                                * live * 2.0), 1.0)
                # buffer row flip: high index = screen top
                brow = GRID_H - 1 - row
                i4 = (brow * GRID_W + c) * 4
                buf[i4] = gidx
                buf[i4 + 1] = int(bright * 255.0)
                buf[i4 + 2] = int(head_f * 255.0)
                buf[i4 + 3] = 255
        return bytes(buf)

    def bind_uniforms(self, prog, app, vals, data, now):
        super().bind_uniforms(prog, app, vals, data, now)
        self._ensure_atlas(app.ctx)
        self._ensure_grid(app.ctx)

        q = int(round(app.mode_value(0))) % len(STREAM_PRESETS)
        e = int(round(app.mode_value(2))) % len(OPTS[2]["labels"])
        r = int(round(app.mode_value(3))) % 4
        ti = int(round(app.mode_value(4))) % len(RESPONSE_PRESETS)
        y = int(round(app.mode_value(5))) % len(PHOSPHOR_PRESETS)

        if q != self._stream_idx or self.columns is None:
            self._build_columns(q, random.Random(random.random()))
            self._stream_idx = q

        groups = list(data["groups"])
        amts = getattr(app, "channel_amounts", [1.0] * 5)
        dt = min(vals[0] if isinstance(vals, tuple) and vals
                 else 0.016, 0.05)

        if self._grid_tex is not None:
            payload = self._update_sim(dt, groups, amts, q, r,
                                       RESPONSE_PRESETS[ti])
            self._grid_tex.write(payload)
            self._grid_tex.use(0)
            self._set(prog, "u_grid", 0)
        if self._atlas_tex:
            self._atlas_tex.use(1)
            self._set(prog, "u_atlas", 1)

        tailB, headB, halo = PHOSPHOR_PRESETS[y]
        self._set(prog, "u_tailB", tailB)
        self._set(prog, "u_headB", headB)
        self._set(prog, "u_halo", halo)
        self._set(prog, "u_back", OPTS[2]["values"][e])
        self._set(prog, "u_resp", RESPONSE_PRESETS[ti])
        self._set(prog, "u_palHue", self.palette[0])
        self._set(prog, "u_palSpan", self.palette[1])
        self._set(prog, "u_palSat", self.palette[2])
        self._set(prog, "u_hueOff", self.hue_off)