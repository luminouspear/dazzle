# dazzle/scenes/mode_scenes/matrix.py
# MATRIX — classic text rain, CPU-simulated. Python maintains every
# stream (fall progress, speed, glyph strip) and writes a glyph-grid
# texture each frame; the shader stamps REAL glyphs from a font
# atlas. Text is always legible: one character per cell, gaps and
# all.
#
# THE CAMERA MODEL: all streams fall along lines that converge on a
# single VANISHING POINT (vp) floating above the screen. The vp is
# one continuous 2D vector that eases toward the Q preset's target,
# so switching angles makes the current rain smoothly swing to the
# new viewpoint — no cuts, no rebuilds. CLASSIC puts the vp very far
# away (parallel falls, the film look); SKYFALL/TILT put it close
# overhead so you look UP into the rain, with perspective converg-
# ence, depth dimming and acceleration toward the viewer.
#
# CONTROLS (QWERTY):
#   Q FLOW      — FILM / SKYFALL / TILT L / TILT R / TILT AUTO /
#                 CAMERA AUTO. FILM is the classic text-rain look,
#                 drawn exactly as the old DENSE preset (the most
#                 populated of the original four). The perspective
#                 modes look UP into the rain: streams converge
#                 toward a vanishing point overhead (SKYFALL) or a
#                 corner high-left / high-right (TILT L / R), with
#                 anchors spread wide so the whole sky stays covered.
#                 TILT AUTO swings the vanishing point between the L
#                 and R corners on a slow sine (~20s per sway), so
#                 the rain column leans across the sky continuously.
#                 CAMERA AUTO is a slow cinematic tour: it starts at
#                 the film look, holds, drifts over to ONE tilted
#                 corner, holds, and returns to film — timings
#                 jittered, pans much slower than manual Q switches.
#                 Within the perspective family the columns are
#                 anchored RELATIVE to the vanishing point, so every
#                 perspective->perspective switch (manual or auto)
#                 glides the existing rain to the new view instead of
#                 cutting to a fresh curtain.
#   W PALETTE   — action: jump the color world (band-mapped spans)
#   E BACKDROP  — VOID / ECHO / SCANLINES / PULSEGLOW
#   R RESPONSE  — CALM / ALIVE / HOT / PSYCH. The single JUICE dial:
#                 each level sets BOTH the audio-response gain
#                 (brightness coupling to live audio, head burn) AND
#                 the old phosphor gains (tail glow, head glow, halo
#                 bloom). Cranking R makes the rain brighter, the
#                 falling heads hotter and whiter, and the bloom
#                 heavier — all of it driven harder by the music.
#   T SPEED     — GLIDE / FLOW / RUSH / TEMPEST (fall speed
#                 multiplier on top of the Q personality)
#   Y DENSITY   — SPARSE / STEADY / BUSY / WALL: fraction of columns
#                 raining. Each column carries a stable random
#                 threshold, so density changes fold streams in and
#                 out in place — no rebuild, no pop.
#
# MIGRATION NOTE: converted to the mode_scenes helper style (scenes.md
# §10-§11) — OPTS assembled via standard_opts(). The old R BINDING
# slot was removed per design review; slots remapped Q=FLOW,
# R=RESPONSE (was T), T=SPEED (was Q), Y unchanged. scene_id
# unchanged ("matrix"). The numeric-id entry in shaders.py SCENES is
# retained for legacy saved JSONs (numeric id 17); the registry
# resolves the string id here, so no legacy routing occurs.
import math
import os
import random

from pyglet.window import key as K

from ..base import (Scene, COMMON_GLSL, INTERACT_UNIFORMS,
                    standard_opts, MODE, BACKGROUND, contextual)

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

# --- Q FLOW: FILM is the classic text-rain look, drawn with the
# original sim verbatim in structure; the most populated of the old
# classic presets (old DENSE: full columns, 9.0 speed, 36 tail).
# Flows >= 1 route to the perspective sim. STREAM_PRESETS handles the
# classic draw. ---
STREAM_PRESETS = [
    # name      colFrac  speed    tail
    ("FILM",    1.00,    9.0,     36.0),
]
# classic speed presets still serve T SPEED as a multiplier base
SPEED_PRESETS = [0.6, 1.0, 1.5, 2.4]
SPEED_ACCEL_BASE = 0.35    # s=0 (far) fraction of full speed
SPEED_ACCEL_RANGE = 1.0    # added by s=1 (near)

# --- Q FLOW: vanishing-point targets in uv space for the
# perspective flows (index-aligned: None = classic, use STREAM_PRESETS)
VP_TARGETS = [
    None,            # FILM
    (0.50, 1.45),    # SKYFALL  — straight overhead, deep look-up
    (0.10, 1.35),    # TILT L   — vp high-left
    (0.90, 1.35),    # TILT R   — vp high-right
    None,            # TILT AUTO — swings between L and R (see code)
    None,            # CAMERA AUTO — scripted film->tilt->film
]
# TILT AUTO: the vp target itself oscillates between the L and R
# corners at this rate (Hz); VP_EASE smoothing then rounds off the
# swing so it reads as the sky slowly leaning one way, then the other
TILT_AUTO_HZ = 0.05
VP_EASE = 1.1              # 1/s ease rate of the vp toward its target
# CAMERA AUTO: slower, cinematic pan rate (1/s) for the auto tours
CAM_AUTO_EASE = 0.4
# CAMERA AUTO: how the tour schedule is picked. HOME hold = the FILM
# LOOK via a FAR vanishing point (near-parallel falls, straight on);
# AWAY hold = one tilted corner. Both jittered. Holding the film look
# INSIDE the perspective sim (far vp) is what lets the camera glide
# from film to tilt and back with no cut — a real classic-flow switch
# would rebuild the rain.
CAM_HOME_VP = (0.50, 6.0)      # far overhead vp: straight, parallel
CAM_HOME_PRESET = (2.6, 30.0)  # (speed rows/s, tail rows) at home
CAM_HOME_HOLD = (16.0, 26.0)   # s, uniform range, straight-on
CAM_AWAY_HOLD = (9.0, 16.0)    # s, uniform range, tilted corner
# perspective flows: (speed rows/s at the bottom, tail rows)
PERSP_PRESETS = [
    (4.0, 34.0),     # SKYFALL
    (3.5, 30.0),     # TILT L
    (3.5, 30.0),     # TILT R
]
# how far beyond the screen the anchor spread reaches at the vp edge
# (1.0 = exactly screen width; > 1 widens, filling the sky corners)
PERSP_SPREAD = 1.6
PERSP_ACCEL = 1.6          # fall-speed growth toward the viewer
PERSP_DIM_FAR = 0.35       # brightness at the vp vs 1.0 nearby

# --- STATIC WALL streak (retired; kept for tuning-table lineage) ---
STREAK_RATE = 0.30
STREAK_WIDTH = 0.12
STREAK_BASE = 0.28
STREAK_HEAD = 1.0

# --- look ---
HEAD_ROWS = 1.6            # rows counted as bright head
HEAD_BOOST = 3.8           # head brightness multiplier
HEAD_WHITE = 0.70          # head desaturation toward white
TAIL_CURVE = 1.2           # tail falloff power
TAIL_ROWS = [26.0, 30.0, 34.0, 30.0]   # tail length per T preset
GAP_CHANCE = 0.12          # fraction of strip slots blank
DEPTH_DIM_FACTOR = 0.55    # classic depth dimming (fraction)
DEPTH_DIM_NEAR = 1.0       # perspective dimming: brightness at s=1
DEPTH_DIM_FAR = 0.30       # ...at s=0 (far = dimmer)

# --- R RESPONSE: (resp gain, tail gain, head gain, halo) — the
# single JUICE dial combining the old RESPONSE and PHOSPHOR presets:
# audio coupling AND glow scale together per level ---
RESPONSE_PRESETS = [
    (0.0, 0.85, 1.2, 0.8),       # CALM
    (0.6, 1.15, 1.8, 2.2),       # ALIVE
    (1.2, 1.50, 2.4, 4.0),       # HOT
    (2.0, 1.90, 3.2, 7.0),       # PSYCH
]
RESP_BRIGHT_GAIN = 0.6     # live level -> brightness add
HEAT_HUE_PUSH = 0.09
HEAT_SAT_GAIN = 0.35
# head glow response: R pushes the falling-stream HEAD brighter and
# whiter on top of the tail-wide response (used in both sims)
RESP_HEAD_BOOST = 2.2      # head brightness multiplier at R=2.0
RESP_HEAD_WHITE = 0.55     # extra head whitening at R=2.0
# --- SHOCK PULSES (R >= HOT): on audio transients, a flash races UP
# each falling line from the head toward the tail, boosting glyph
# brightness and partially "head-flashing" the cells it crosses so
# they burn hot with a hue push ---
SHOCK_MIN_RESP = 1.2       # R gain required before shocks spawn
SHOCK_ONSET = 0.10         # live-level rise that counts as a transient
SHOCK_SPEED = 90.0         # rows/s the flash travels up the tail
SHOCK_WIDTH = 2.5          # rows of tail lit by the flash front
SHOCK_BRIGHT = 2.6         # brightness multiplier at the flash front
SHOCK_HEAD_F = 0.65        # pseudo-head amount (partial white burn)
SHOCK_SPAWN_CHANCE = 0.45  # per raining column per transient
# --- ECHO (shader-side, high R): a dim ghost duplicate of the rain
# sampled a few cells to the side, wobbling with the audio ---
ECHO_HUE_SHIFT = 0.08      # ghost tint offset
ECHO_LEVEL = 0.55          # ghost brightness weight at max R
# perspective fall-speed shaping
PERSP_ACCEL_BASE = 0.55    # s=0 (far) fraction of full speed
PERSP_ACCEL_RANGE = 1.45   # added by s=1 (near)

# --- Y DENSITY: fraction of columns raining. Each column carries a
# stable random threshold (rng_draw), so density changes fold streams
# in and out in place — no rebuild, no pop ---
DENSITY_PRESETS = [0.30, 0.55, 0.80, 1.00]
DENSITY_NAMES = ["SPARSE", "STEADY", "BUSY", "WALL"]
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

OPTS = standard_opts(
    MODE("FLOW",
         ["FILM", "SKYFALL", "TILT L", "TILT R",
          "TILT AUTO", "CAMERA AUTO"],
         [0.0, 1.0, 2.0, 3.0, 4.0, 5.0]),
    # W is a PALETTE ACTION (ACTIONS dict), so slot 1 is a placeholder
    # that is never cycled or shown — preserved for index alignment.
    color={"name": "-", "labels": ["-"], "values": [0.0]},
    background=BACKGROUND("BACKDROP",
                          ["VOID", "ECHO", "SCANLINES", "PULSEGLOW"],
                          [0.0, 1.0, 2.0, 3.0]),
    # R takes RESPONSE (the old T slot); historical speed presets
    # move to T below. Slot order preserved so user-persisted
    # indices remap predictably: old T -> R, old Q(speed) -> T.
    responsiveness=contextual("RESPONSE",
                              ["CALM", "ALIVE", "HOT", "PSYCH"],
                              [0.0, 1.0, 2.0, 3.0]),
    extra4=contextual("SPEED",
                      ["GLIDE", "FLOW", "RUSH", "TEMPEST"],
                      [0.0, 1.0, 2.0, 3.0]),
    extra5=contextual("DENSITY",
                      ["SPARSE", "STEADY", "BUSY", "WALL"],
                      [0.0, 1.0, 2.0, 3.0]),
)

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
#define ECHO_HUE_SHIFT  %.3f
#define ECHO_LEVEL      %.3f
#define MASTER_LO       %.3f
#define MASTER_GAIN     %.3f
#define SHOULDER_GAIN   %.3f
#define CAP_VALUE       %.3f
""" % (ATLAS_COLS, ATLAS_ROWS, GRID_W, GRID_H, HEAD_WHITE, HEAT_HUE_PUSH, HEAT_SAT_GAIN,
       HALO_START, SCANLINE_DEPTH, SCAN_FLICKER_HZ, ECHO_GAIN,
       GLOW_GAIN, ECHO_HUE_SHIFT, ECHO_LEVEL, MASTER_LO, MASTER_GAIN,
       SHOULDER_GAIN, CAP_VALUE)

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
    // R RESPONSE burns the head whiter: base HEAD_WHITE plus a
    // response-driven extra desaturation on head glyphs
    float head_white = HEAD_WHITE + 0.30 * u_resp;
    float sat = clamp(u_palSat + HEAT_SAT_GAIN * heat
                      - headF * head_white, 0.0, 1.0);
    float v = ink * bright * u_tailB * 2.0
            + ink * headF * u_headB * (0.5 + band)
            * (1.0 + 0.85 * u_resp);
    vec3 col = hsv(hue, sat, v);

    // ---- ECHO ghost (high R): a dim duplicate of the rain sampled
    // a few cells aside, wobbling vertically with the audio, tinted
    // by a hue shift — reads as the line throwing off echoes ----
    if (u_resp > 0.6) {
        float ek = clamp((u_resp - 0.6) / 1.4, 0.0, 1.0); // 0..1
        float wob = sin((u_time * 1.7) + v_uv.y * 14.0)
                  * (0.6 + live * 1.4) * ek;
        vec2 off = vec2(2.0 + ek * 2.0, wob) / vec2(float(GRID_W),
                                                    float(GRID_H));
        vec4 ghost = texture(u_grid, v_uv + off);
        float g_present = step(0.5, ghost.a);
        float g_ink = glyphInk(inCell, ghost.r * 255.0) * g_present;
        float g_bright = ghost.g;
        float g_hue = fract(u_palHue + u_hueOff + ECHO_HUE_SHIFT
                            + heat * 0.5);
        col += hsv(g_hue, 0.85, 1.0)
             * (g_ink * g_bright * ek * ECHO_LEVEL);
    }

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
    __slots__ = ("active", "head", "speed", "dim", "respawn_at",
                 "anchor", "rng_draw")

    def __init__(self, col_frac, speed, rng):
        self.active = rng.random() < col_frac
        # stagger starts so streams begin top-feeding immediately
        self.head = rng.uniform(-GRID_H, GRID_H * 0.5)
        self.speed = speed * rng.uniform(0.75, 1.25)
        self.dim = rng.random() < DEPTH_DIM_FRACTION
        self.respawn_at = None
        # stable 0..1 draw deciding this column's density membership
        self.rng_draw = rng.random()

# fraction of streams rendered dimmer (depth cue); kept name for the
# tuning table below
DEPTH_DIM_FRACTION = 0.45             # fraction of dim streams

class MatrixScene(Scene):
    scene_id = "matrix"
    display_name = "Matrix"
    default_params = (1.0, 0.33, 0.5, 1.1)
    OPTS = OPTS                 # module-level standard_opts() assembly
    ACTIONS = ACTIONS
    interactive = True
    FRAG_SRC = FRAG_SRC

    def __init__(self):
        super().__init__()
        self.palette = PALETTES[0]
        self.hue_off = 0.0
        self._atlas_tex = None
        self._grid_tex = None
        self.vp = [CAM_HOME_VP[0], CAM_HOME_VP[1]]  # eased vp
        self._flow_idx = -1      # force (re)build on first bind
        # CAMERA AUTO (last Q slot) tour state: scripted film look ->
        # one tilt -> film look, jittered timings. stage: 'home' or
        # 'away'; side: which corner the next/current excursion uses.
        self.cam_stage = 'home'
        self.cam_side = 1        # 0 = TILT L, 1 = TILT R
        self.cam_hold = random.uniform(*CAM_HOME_HOLD)
        self.cam_timer = 0.0
        # eased per-flow (speed, tail) for the perspective family so
        # SKYFALL <-> TILT parameter differences blend on the way over
        self.persp_speed = PERSP_PRESETS[0][0]
        self.persp_tail = PERSP_PRESETS[0][1]
        self.columns = None
        self.density = DENSITY_PRESETS[2]   # eased density (0..1)
        # shock pulses per column: row position of the flash front,
        # active flag, remaining strength (perspective tracks s-space
        # equivalents). Classic-space rows.
        self.shocks = [None] * GRID_W   # [front_row, strength] or None
        self.prev_live = 0.0            # last live level (transients)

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

    def _build_columns(self, stream_idx, rng):
        """Classic flows: the ORIGINAL builder, verbatim."""
        _name, col_frac, speed, _tail = STREAM_PRESETS[stream_idx]
        self.columns = [_Column(col_frac, speed, rng)
                        for _ in range(GRID_W)]

    def _build_persp(self, flow_idx, rng):
        """Perspective flows: columns anchored across a WIDENED
        horizontal band (PERSP_SPREAD), so projecting up toward the
        vanishing point still covers the whole sky — no empty top
        corners. Anchors are stored RELATIVE to the vp x, so any
        perspective -> perspective switch (manual Q or CAMERA AUTO)
        simply moves the vp target and the whole rain glides over
        with it — no rebuild, no cut."""
        speed, tail = PERSP_PRESETS[min(flow_idx - 4,
                                        len(PERSP_PRESETS) - 1)]
        half = 0.5 * PERSP_SPREAD
        if flow_idx in (7, 8) or VP_TARGETS[flow_idx] is None:
            # AUTO flows (and any future None entry): anchored
            # symmetric at screen centre, sharing the TILT height.
            # Defensive — the call site remaps them, but the render
            # loop must never die on a VP table edit.
            center = 0.5          # AUTO modes: anchored symmetric
            vpy = VP_TARGETS[5][1]   # shares the TILT height
        else:
            center = VP_TARGETS[flow_idx][0]
            vpy = VP_TARGETS[flow_idx][1]
        s_top = 1.0 - 1.0 / vpy
        tail_s = tail * (1.0 / (vpy * GRID_H))
        self.columns = []
        for _ in range(GRID_W):
            col = _Column(1.0, speed, rng)
            # anchor OFFSET from the vp, wider than the screen,
            # denser centrally — absolute anchor is derived per frame
            u = rng.random()
            col.anchor = (u * 2.0 - 1.0) * half
            col.head = rng.uniform(s_top - tail_s,
                                   1.0 + tail_s * 2.0)
            self.columns.append(col)

    def _update_sim(self, dt, groups, amts, flow, ti, resp, t):
        """Advance columns and return the RGBA byte grid.

        Classic flows (0-3): the ORIGINAL draw, verbatim in structure
        from the pre-migration scene.
        Perspective flows (4-7): columns anchored across a widened
        band; head tracked in fall parameter s (1 at bottom anchor,
        0 at the vp), projected to screen per frame. Flow 7 (TILT
        AUTO) shares the TILT geometry; its vp target swings between
        the L and R corners over time (handled in bind_uniforms).
        """
        vpx, vpy = self.vp
        gw, gh = float(GRID_W), float(GRID_H)

        if flow < 1:
            # ================= ORIGINAL CLASSIC DRAW ==============
            _name, _cf, base_speed, tail = STREAM_PRESETS[flow]
            live = sum(g * a for g, a in zip(groups, amts)) / 5.0
            # T SPEED acts as a gentle multiplier on the original
            # preset speed (1.0 = exactly the original draw)
            speed_heat = SPEED_PRESETS[ti]
            tail_rows = tail

            # ---- shock pulse management (classic space) ----------
            # spawn on transients when R is hot enough
            if resp >= SHOCK_MIN_RESP and \
                    live - self.prev_live > SHOCK_ONSET:
                for c in range(GRID_W):
                    col = self.columns[c]
                    if (col.active and col.rng_draw < self.density
                            and self.shocks[c] is None
                            and random.random() < SHOCK_SPAWN_CHANCE):
                        # start at the head (large rows), travel UP
                        # the tail (rows decrease)
                        self.shocks[c] = [col.head, 1.0]
            self.prev_live = live
            # advance fronts up the tail; retire past the tail end
            for c in range(GRID_W):
                sh = self.shocks[c]
                if sh is None:
                    continue
                sh[0] -= SHOCK_SPEED * dt
                tail_end = self.columns[c].head - tail_rows
                if sh[0] < tail_end or sh[0] < -1.0:
                    self.shocks[c] = None

            buf = bytearray(GRID_W * GRID_H * 4)
            for c in range(GRID_W):
                col = self.columns[c]
                if not col.active or col.rng_draw >= self.density:
                    continue
                zone = int(c / GRID_W * 5)
                band = groups[zone] * amts[zone]
                spd = col.speed * max(speed_heat, 0.2)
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
                    age = col.head - row   # 0 at head, grows upward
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
                    # R drives the whole stream brighter AND burns
                    # the head harder on top of that
                    hb = 1.0 + (RESP_HEAD_BOOST - 1.0) \
                        * (resp / 2.0)
                    if head_f > 0.0:
                        bright_mul *= hb
                    bright = min(env * bright_mul * 2.0
                                 * (1.0 + RESP_BRIGHT_GAIN * resp
                                    * live * 3.5), 1.0)
                    # shock front passing this cell? flash it hot
                    sh = self.shocks[c]
                    if sh is not None:
                        d = sh[0] - row      # 0 at front, + up-tail
                        if 0.0 <= d <= SHOCK_WIDTH:
                            sw = 1.0 - d / SHOCK_WIDTH
                            boost = 1.0 + sw * (SHOCK_BRIGHT - 1.0) \
                                * sh[1]
                            bright = min(bright * boost, 1.0)
                            if sw > 0.5:
                                head_f = max(head_f, SHOCK_HEAD_F)
                    # buffer row flip: high index = screen top
                    brow = GRID_H - 1 - row
                    i4 = (brow * GRID_W + c) * 4
                    buf[i4] = gidx
                    buf[i4 + 1] = int(bright * 255.0)
                    buf[i4 + 2] = int(head_f * 255.0)
                    buf[i4 + 3] = 255
            return bytes(buf)

        # ================= PERSPECTIVE FLOWS ======================
        # (speed, tail) come from the EASED per-flow scalars so
        # SKYFALL <-> TILT parameter differences blend on the way over
        base_speed = self.persp_speed
        tail_rows = self.persp_tail
        live = sum(g * a for g, a in zip(groups, amts)) / 5.0
        spd_mult = SPEED_PRESETS[ti]

        buf = bytearray(GRID_W * GRID_H * 4)
        ds_row = 1.0 / (vpy * gh)          # s per screen row
        tail_s = tail_rows * ds_row
        s_top = 1.0 - 1.0 / vpy            # top of screen in s

        # ---- shock pulse management (s space) --------------------
        if resp >= SHOCK_MIN_RESP and \
                live - self.prev_live > SHOCK_ONSET:
            for i, col in enumerate(self.columns):
                if (col.rng_draw < self.density
                        and self.shocks[i] is None
                        and random.random() < SHOCK_SPAWN_CHANCE):
                    self.shocks[i] = [col.head, 1.0]
        self.prev_live = live
        for i, col in enumerate(self.columns):
            sh = self.shocks[i]
            if sh is None:
                continue
            sh[0] -= SHOCK_SPEED * ds_row * dt   # up the tail
            if sh[0] < col.head - tail_s or sh[0] < 0.0:
                self.shocks[i] = None

        for col_i, col in enumerate(self.columns):
            if col.rng_draw >= self.density:
                continue
            anchor = vpx + getattr(col, "anchor", 0.0)  # vp-relative
            dx = anchor - vpx              # vp -> anchor (s = 1)

            # head advances downward (s grows), accelerating toward
            # the viewer (s -> 1), scaled by the T SPEED multiplier
            accel = PERSP_ACCEL_BASE + PERSP_ACCEL_RANGE \
                * max(col.head, 0.0)
            col.head += base_speed * col.speed * spd_mult \
                * accel * ds_row * dt
            if col.head - tail_s > 1.0 + abs(1.0 - vpx) * 0.5:
                col.head = s_top - tail_s - random.random() * 0.1

            # window: head at larger s (lower on screen), tail trails
            # ABOVE it at smaller s
            htop = col.head - tail_s
            hbot = col.head
            r_lo = 0
            r_hi = GRID_H - 1
            for r in range(r_lo, r_hi + 1):
                uy = (r + 0.5) / gh   # uv y of row (row0 = screen bottom)
                s = 1.0 - uy / vpy
                if s < htop or s > hbot:
                    continue
                age_s = (hbot - s)         # 0 at head, up the tail
                afrac = min(age_s / tail_s, 1.0)
                env = (1.0 - afrac) ** TAIL_CURVE
                head_f = 1.0 if age_s * (vpy * gh) < HEAD_ROWS \
                    else 0.0
                if head_f > 0.0:
                    env = 1.0
                ux = vpx + dx * s
                cs = int(ux * gw)
                near = PERSP_DIM_FAR + (1.0 - PERSP_DIM_FAR) \
                    * min(max(s, 0.0), 1.0)
                # R drives the whole stream brighter AND burns the
                # head harder on top of that
                hb = 1.0 + (RESP_HEAD_BOOST - 1.0) \
                    * (resp / 2.0)
                if head_f > 0.0:
                    near *= hb
                bright = min(env * near * 2.0
                             * (1.0 + RESP_BRIGHT_GAIN * resp
                                * live * 3.5), 1.0)
                # glyph identity keyed on distance from the head (in
                # screen rows), so characters TRAVEL with the stream
                # like the classic path — keying on s would pin them
                # to the wall and the rain would read as a climbing
                # glow instead of falling text. Floored to int so a
                # glyph keeps its identity as it travels.
                rows_behind = int(age_s / ds_row)
                if 0 <= cs < GRID_W:
                    # glyph identity keyed on the STABLE vp-relative
                    # anchor (keying on the absolute anchor would
                    # re-roll every glyph each frame during a pan)
                    h1 = _stable_hash(col.anchor * 97.0,
                                      rows_behind * 7.31)
                    if h1 >= GAP_CHANCE:
                        gidx = int(h1 * N_GLYPHS) % N_GLYPHS
                        # shock front passing this cell? flash it hot
                        sh = self.shocks[col_i]
                        if sh is not None:
                            d = sh[0] - s     # 0 at front, + up-tail
                            sw_zone = SHOCK_WIDTH * ds_row
                            if 0.0 <= d <= sw_zone:
                                sw = 1.0 - d / sw_zone
                                boost = 1.0 + sw * (SHOCK_BRIGHT - 1.0) \
                                    * sh[1]
                                bright = min(bright * boost, 1.0)
                                if sw > 0.5:
                                    head_f = max(head_f, SHOCK_HEAD_F)
                        i4 = (r * GRID_W + cs) * 4
                        buf[i4] = gidx
                        buf[i4 + 1] = int(bright * 255.0)
                        buf[i4 + 2] = int(head_f * 255.0)
                        buf[i4 + 3] = 255
        return bytes(buf)

    def bind_uniforms(self, prog, app, vals, data, now):
        super().bind_uniforms(prog, app, vals, data, now)
        self._ensure_atlas(app.ctx)
        self._ensure_grid(app.ctx)

        q = int(round(app.mode_value(0))) % len(VP_TARGETS)
        e = int(round(app.mode_value(2))) % 4
        ri = int(round(app.mode_value(3))) % len(RESPONSE_PRESETS)
        ti = int(round(app.mode_value(4))) % len(SPEED_PRESETS)
        di = int(round(app.mode_value(5))) % len(DENSITY_PRESETS)

        # (re)build columns ONLY when crossing the classic/perspective
        # family boundary (or first bind) — the two families use
        # genuinely different simulations. Within the perspective
        # family every switch is a pure vp move: anchors are stored
        # relative to the vp, so the eased vp carries the whole rain
        # to the new view with no cut.
        persp = q >= 1
        persp_before = self._flow_idx >= 1
        if persp != persp_before or self.columns is None:
            rng = random.Random(random.random())
            if persp:
                # AUTO flows (TILT AUTO=4, CAMERA AUTO=5) have no static
                # vanishing point (VP_TARGETS[4]/[5] are None — the vp
                # is computed per frame); build their columns from the
                # SKYFALL anchor like CAMERA AUTO always did. Passing 4
                # straight through crashed _build_persp (VP_TARGETS[4]
                # is None; TypeError every frame, dan 2026-12-16).
                self._build_persp(q if q not in (4, 5) else 1, rng)
            else:
                self._build_columns(q, rng)
            self._flow_idx = q

        # ------ vanishing-point target for this frame --------------
        if q == 4:
            # TILT AUTO: target itself oscillates between the L and R
            # corners on a slow sine; VP_EASE rounds it into a sway
            x_l, y_t = VP_TARGETS[2]
            x_r, _ = VP_TARGETS[3]
            mx = 0.5 + 0.5 * math.sin(now * TILT_AUTO_HZ * 6.2831853)
            tgt = (x_l + (x_r - x_l) * mx, y_t)
        elif q == 5:
            # CAMERA AUTO: scripted cinematic tour. Starts at the
            # film look, holds, drifts over to ONE tilted corner,
            # holds, returns to film. Stage timers jitter, so no two
            # tours read the same.
            dt_b = min(getattr(app, "last_dt", 0.016) or 0.016, 0.05)
            self.cam_timer += dt_b
            if self.cam_timer >= self.cam_hold:
                self.cam_timer = 0.0
                if self.cam_stage == 'home':
                    # leave the film look for ONE corner
                    self.cam_stage = 'away'
                    self.cam_side = random.choice((0, 1))
                    self.cam_hold = random.uniform(*CAM_AWAY_HOLD)
                else:
                    # back to the film look
                    self.cam_stage = 'home'
                    self.cam_hold = random.uniform(*CAM_HOME_HOLD)
            if self.cam_stage == 'home':
                tgt = CAM_HOME_VP              # film look (far vp)
            else:
                tgt = VP_TARGETS[2 + self.cam_side]  # TILT L / R
        else:
            tgt = VP_TARGETS[q]

        # ease the vp toward the target — only perspective flows
        # define one (None = classic, vp unused). CAMERA AUTO pans
        # with a deliberately slower, cinematic ease than manual Q.
        if tgt is not None:
            ease = CAM_AUTO_EASE if q == 8 else VP_EASE
            k = min(1.0, ease * max(app.last_dt, 1e-4))
            self.vp[0] += (tgt[0] - self.vp[0]) * k
            self.vp[1] += (tgt[1] - self.vp[1]) * k

        # ease the perspective (speed, tail) toward the current view's
        # parameters so parameter differences blend on the way over
        # instead of ticking over instantly. CAMERA AUTO's home stage
        # uses its own FILM-LOOK preset (far vp, near-parallel rain).
        if persp:
            if q == 5 and self.cam_stage == 'home':
                tgt_speed, tgt_tail = CAM_HOME_PRESET
            else:
                p_idx = 0 if q in (4, 5) else min(
                    q - 1, len(PERSP_PRESETS) - 1)
                tgt_speed, tgt_tail = PERSP_PRESETS[p_idx]
            kp = min(1.0, VP_EASE * max(app.last_dt, 1e-4))
            self.persp_speed += (tgt_speed - self.persp_speed) * kp
            self.persp_tail += (tgt_tail - self.persp_tail) * kp

        # ease the density toward the Y preset so density changes
        # fold streams in/out smoothly instead of popping
        tgt_density = DENSITY_PRESETS[di]
        kd = min(1.0, VP_EASE * max(app.last_dt, 1e-4))
        self.density += (tgt_density - self.density) * kd

        groups = list(data["groups"])
        amts = getattr(app, "channel_amounts", [1.0] * 5)
        dt = min(vals[0] if isinstance(vals, tuple) and vals
                 else 0.016, 0.05)

        if self._grid_tex is not None:
            resp_val = RESPONSE_PRESETS[ri][0]
            payload = self._update_sim(dt, groups, amts, q, ti,
                                       resp_val, now)
            self._grid_tex.write(payload)
            self._grid_tex.use(0)
            self._set(prog, "u_grid", 0)
        if self._atlas_tex:
            self._atlas_tex.use(1)
            self._set(prog, "u_atlas", 1)

        resp_gain, tailB, headB, halo = RESPONSE_PRESETS[ri]
        self._set(prog, "u_tailB", tailB)
        self._set(prog, "u_headB", headB)
        self._set(prog, "u_halo", halo)
        self._set(prog, "u_back", float(e))
        self._set(prog, "u_resp", resp_gain)
        self._set(prog, "u_palHue", self.palette[0])
        self._set(prog, "u_palSpan", self.palette[1])
        self._set(prog, "u_palSat", self.palette[2])
        self._set(prog, "u_hueOff", self.hue_off)
