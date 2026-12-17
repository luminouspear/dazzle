# dazzle/scenes/mode_scenes/parametric.py
# 25: PARAMETRIC GALLERY — celebration of procedural line drawing.
#
# CONCEPT (user-directed full rethink):
#   The scene is a GALLERY OF DRAWING MACHINES. Each exhibit is a
#   machine-drawn figure — spirograph (hypotrochoid/epitrochoid),
#   lissajous, harmonograph, rose, star polygon — inked as a thin,
#   crisp, saturated-color line in the exact etch manner:
#     - line core NEVER white (brightness capped below saturation)
#     - crossings brighten naturally (additive core) -> sparkle points
#     - a moderate soft bloom sits UNDER the crisp line (baked into
#       the paper, ~3.5x line width, low gain)
#     - everything else is black space
#   Audio survives as: bass breathing (shape scale swells) and a
#   beat/bloom pulse in the post pass.
#
# RENDER MODEL (etch-engine):
#   Each exhibit owns a PRIVATE offscreen "paper". The whole curve is
#   committed once (mitered ribbon triangles, the etch technique,
#   2x supersampled) — composite cost is ONE textured quad per
#   exhibit + a light bloom/knee post pass.
#
# QWERTY CONTRACT:
#   Q LAYOUT  — TOUR / RING / SCATTER / GRID  (gallery arrangement)
#   W COLOR   — action: re-roll machine seeds + palette shift
#   E MACHINE — SPIRO / EPITROCHOID / LISSAJOUS / HARMONOGRAPH /
#               ROSE / STAR / AUTO
#   R GLOW    — OFF / HAZE / GLOW / BLAZE (post bloom gain)
#   T WEIGHT  — FINE / NORMAL / BOLD / FAT
#   Y HUE     — CANDY / SUNSET / RAINBOW / ICE / NEON / EMBER
#
# NOTE: OPTS assembled via standard_opts (helper style, scenes.md §2).
import math
import random

import numpy as np
import moderngl
from pyglet.window import key as K

from ..base import (Scene, INTERACT_UNIFORMS,
                    standard_opts, MODE, COLOR, BACKGROUND,
                    RESPONSIVENESS, contextual)

TAU = math.tau

# --- Q LAYOUT sentinels ---
LAY_TOUR = 0.0        # one large machine at a time, auto-touring
LAY_RING = 1.0        # exhibits arranged on a slowly-rotating ring
LAY_SCATTER = 2.0     # random constellation, mixed sizes
LAY_GRID = 3.0        # neat gallery grid

# --- E MACHINE sentinels ---
M_SPIRO = 0.0         # hypotrochoid (classic spirograph)
M_EPITRO = 1.0        # epitrochoid
M_LISSAJOUS = 2.0
M_HARMONO = 3.0       # damped pendulum figures
M_ROSE = 4.0
M_STAR = 5.0          # {n/k} star polygons
M_AUTO = 10.0

NUM_MACH = 6

VIEW_SCALE = 0.9

# ---- curve sampling / paper ----
BAKE_SEGMENTS = 220      # polyline samples per exhibit (budget)
CURVATURE_WEIGHT = 3.0    # curvature weighting for adaptive resampling
                         # (higher = more samples packed into tight
                         # lobes; 0 = uniform arc-length)
PAPER_TEX = 512
PAPER_SS = 2

# ---- ink (ETCH DISCIPLINE: thin, saturated, never white) ----
INK_HALF = 0.0075        # core half-width as fraction of curve radius
CORE_BR = 0.85           # core brightness ceiling (<1: no white ink)
BLOOM_WIDE = 3.5         # under-bloom width multiplier
BLOOM_BR = 0.22          # under-bloom gain (raised: dense figures
                         # pack near-parallel strokes whose AA tails
                         # leave dark slivers BETWEEN lines -- the
                         # haze must bridge those gaps or they read
                         # as black lines)
EDGE_AA = 0.5            # ribbon edge softness

# ---- post bloom (moderate; pulses with music) ----
BLOOM_RAD = 5.0
BLOOM_CURVE = 0.55
BLOOM_PULSE_BEAT = 0.6
BLOOM_PULSE_RMS = 0.35
KNEE = 0.30
TINT_LIFT = 0.0          # disabled: tint lift read as white haze
HAZE_FILL = 0.85          # unconditional gap-fill haze gain (kills
                          # black slivers between dense strokes;
                          # 0 = old raw-black gaps)

GLOW_GAINS = [0.0, 0.55, 1.0, 1.7]   # OFF / HAZE / GLOW / BLAZE

# ---- Y HUE palettes ----
HUE_CANDY = 0.0
HUE_SUNSET = 1.0
HUE_RAINBOW = 2.0
HUE_ICE = 3.0
HUE_NEON = 4.0
HUE_EMBER = 5.0

# ---- gallery pacing ----
EXH_DRAW = 7.0           # seconds the pen takes to ink an exhibit
EXH_HOLD = 8.0
EXH_FADE = 6.0
TOUR_GAP = 1.2           # seconds between tour exhibits

RING_N = 10
RING_R = 0.55
RING_ROT = 0.05          # rad/s ring rotation
SCATTER_N = 12
GRID_COLS = 4
GRID_ROWS = 3

SCL_TOUR = 0.55
SCL_RING = 0.20
SCL_SCATTER = 0.26
SCL_GRID = 0.19

# ---- audio coupling ----
BASS_BREATHE = 0.14
BEAT_KICK = 0.08

GLOW_NAMES = ["OFF", "HAZE", "GLOW", "BLAZE"]

OPTS = standard_opts(
    MODE("LAYOUT", ["TOUR", "RING", "SCATTER", "GRID"],
         [LAY_TOUR, LAY_RING, LAY_SCATTER, LAY_GRID]),
    extra4=contextual("WEIGHT", ["FINE", "NORMAL", "BOLD", "FAT"],
                      [0.6, 1.0, 1.6, 2.4]),
    extra5=contextual("HUE", ["CANDY", "SUNSET", "RAINBOW", "ICE",
                              "NEON", "EMBER"],
                      [HUE_CANDY, HUE_SUNSET, HUE_RAINBOW, HUE_ICE,
                       HUE_NEON, HUE_EMBER]),
    background=contextual("MACHINE",
                          ["SPIRO", "EPITRO", "LISSAJ", "HARMONO",
                           "ROSE", "STAR", "AUTO"],
                          [M_SPIRO, M_EPITRO, M_LISSAJOUS, M_HARMONO,
                           M_ROSE, M_STAR, M_AUTO]),
    responsiveness=contextual("GLOW", GLOW_NAMES, [0.0, 1.0, 2.0, 3.0]),
)

ACTIONS = {K.W: "action_recolor"}

# ------------------------------------------------------------------
# GL programs
# ------------------------------------------------------------------

RIBBON_VERT = """
#version 330
uniform float u_half;
in vec2  in_pos;
in vec3  in_col;
in float in_w;
in float in_u;           // arc parameter 0..1 along the curve
out vec3 v_col;
out float v_w;
out float v_u;
void main() {
    gl_Position = vec4(in_pos / u_half - 1.0, 0.0, 1.0);
    v_col = in_col;
    v_w = in_w;
    v_u = in_u;
}
"""

RIBBON_FRAG = """
#version 330
in vec3 v_col;
in float v_w;
in float v_u;
out vec4 frag;
void main() {
    float d = abs(v_w - 0.5) * 2.0;
    float a = 1.0 - smoothstep(%(edge_lo).3f, 1.0, d);
    // RGB = ink color, A = arc parameter (drives progressive reveal)
    frag = vec4(v_col * a, v_u);
}
""" % {"edge_lo": 1.0 - EDGE_AA}

QUAD_VERT = """
#version 330
in vec2 in_pos;
in vec2 in_uv;
in float in_alpha;
out vec2 v_uv;
out float v_alpha;
void main() {
    v_uv = in_uv;
    v_alpha = in_alpha;
    gl_Position = vec4(in_pos, 0.0, 1.0);
}
"""

QUAD_FRAG = """
#version 330
uniform sampler2D u_tex;
in vec2 v_uv;
in float v_alpha;
out vec4 frag;
void main() {
    frag = texture(u_tex, v_uv) * v_alpha;
}
"""

# reveal pass: copy the master ink into the reveal paper, but only
# fragments whose baked arc parameter is behind the pen (u_prog).
_GLSL_DEFS = """
#define BLOOM_RAD     %.3f
#define BLOOM_CURVE   %.3f
#define BLOOM_PULSE_BEAT %.3f
#define BLOOM_PULSE_RMS  %.3f
#define KNEE          %.3f
#define HAZE_FILL     %.3f
""" % (BLOOM_RAD, BLOOM_CURVE, BLOOM_PULSE_BEAT, BLOOM_PULSE_RMS,
       KNEE, HAZE_FILL)

FRAG_SRC = """
#version 330
""" + INTERACT_UNIFORMS + _GLSL_DEFS + """
uniform sampler2D u_frame;
uniform float u_glowgain;
in  vec2 v_uv;
out vec4 frag;

void main() {
    vec3 col = texture(u_frame, v_uv).rgb;
    float lum = dot(col, vec3(0.2126, 0.7152, 0.0722));

    // moderate bloom: 8-tap ring, gated so dim regions stay black
    vec2 px = 1.0 / vec2(textureSize(u_frame, 0));
    vec3 bl = vec3(0.0);
    for (int i = 0; i < 8; i++) {
        float a = 6.28318 * float(i) / 8.0 + u_time * 0.15;
        vec2 o = vec2(cos(a), sin(a)) * px * BLOOM_RAD;
        bl += texture(u_frame, v_uv + o).rgb;
    }
    bl *= 0.125;
    float bl_lum = dot(bl, vec3(0.2126, 0.7152, 0.0722));
    float pulse = (1.0 - BLOOM_PULSE_BEAT)
                + BLOOM_PULSE_BEAT * pow(u_beat, 1.5)
                + BLOOM_PULSE_RMS * clamp(u_rms, 0.0, 1.0);
    col += bl * u_glowgain * pulse * BLOOM_CURVE
         * smoothstep(0.05, 0.6, bl_lum);

    // GAP FILL: near-parallel dense strokes (starbursts, tight
    // spiro coils) leave dark slivers between lines that read as
    // black seams even with additive inking. An unconditional,
    // colour-preserving haze floor bridges them: it lifts ONLY the
    // shadow side of a bright neighbour (bl carries the neighbour's
    // colour), so the paper between lines glows faintly instead of
    // sitting at black. Independent of the R GLOW setting.
    col += bl * HAZE_FILL * smoothstep(0.02, 0.5, bl_lum);

    // soft knee then cap — protects the no-white discipline
    float mx = max(max(col.r, col.g), col.b);
    if (mx > 1.0 - KNEE) {
        float x = max(mx - (1.0 - KNEE), 0.0);
        float k = 1.0 - (x * x) / (KNEE * KNEE + x * x) * KNEE;
        col *= k;
    }
    frag = vec4(clamp(col, vec3(0.0), vec3(0.92)), 1.0);
}
"""

# ------------------------------------------------------------------
# DRAWING MACHINES — each returns points normalized to max radius 1
# ------------------------------------------------------------------

def _rng_h(seed, k):
    h = math.sin(k * 127.1 + seed * 311.7) * 43758.5453
    return h - math.floor(h)


def _norm_scale(pts):
    r = max(math.hypot(x, y) for x, y in pts) or 1.0
    return [(x / r, y / r) for x, y in pts]


def _resample_curve(pts, n=BAKE_SEGMENTS):
    """Curvature-adaptive resampling of a closed-ish polyline.

    Uniform sample counts cut chords across tight lobes: consecutive
    mitered ribbon quads then fail to sum to full coverage on the
    inside of sharp bends, leaving dark wedge seams alongside the ink
    (read as 'black lines' on dense figures). We redistribute the
    same sample budget by arc length weighted toward curvature so
    high-curvature regions get dense samples and straights get few.
    """
    P = np.asarray(pts, dtype="f4")
    if len(P) < 4:
        return pts
    d = np.diff(P, axis=0)
    seg = np.linalg.norm(d, axis=1)
    L = float(seg.sum())
    if L < 1e-9:
        return pts
    # discrete curvature at interior points via the turning angle
    k = np.zeros(len(P), dtype="f4")
    if len(P) >= 3:
        v0 = d[:-1] / np.maximum(np.linalg.norm(d[:-1], axis=1),
                                 1e-9)[:, None]
        v1 = d[1:] / np.maximum(np.linalg.norm(d[1:], axis=1),
                                1e-9)[:, None]
        cross = v0[:, 0] * v1[:, 1] - v0[:, 1] * v1[:, 0]
        dot = np.clip((v0 * v1).sum(axis=1), -1.0, 1.0)
        turn = np.abs(np.arctan2(cross, dot))
        k[1:-1] = turn
        # endpoints inherit their nearest neighbour's curvature so the
        # first/last lobes are also densely sampled
        k[0] = k[1] if len(k) > 1 else 0.0
        k[-1] = k[-2] if len(k) > 2 else 0.0
    w = seg * (1.0 + CURVATURE_WEIGHT * k[:-1]) + 1e-9
    cw = np.concatenate(([0.0], np.cumsum(w)))
    total = float(cw[-1])
    targets = np.linspace(0.0, total, n)
    idx = np.searchsorted(cw, targets, side="right") - 1
    idx = np.clip(idx, 0, len(w) - 1)
    t = (targets - cw[idx]) / np.maximum(w[idx], 1e-9)
    out = P[idx] + d[idx] * t[:, None]
    return [tuple(pt) for pt in out]


def machine_spiro(seed):
    """Hypotrochoid: gear inside gear. Params rolled from seed."""
    R = 1.0
    r = 0.18 + 0.42 * _rng_h(seed, 1)
    d = r * (0.55 + 0.55 * _rng_h(seed, 2))
    # lobes = R/gcd-ish: revolutions until closure
    k = R / r
    rev = int(round(r / _gcd_frac(R, r))) if r > 0 else 1
    rev = max(1, min(rev, 12))
    pts = []
    thmax = TAU * rev * r / _gcd1(R, r)
    for i in range(BAKE_SEGMENTS):
        th = thmax * i / (BAKE_SEGMENTS - 1)
        x = (R - r) * math.cos(th) + d * math.cos((R - r) / r * th)
        y = (R - r) * math.sin(th) - d * math.sin((R - r) / r * th)
        pts.append((x, y))
    return _norm_scale(pts)


def _gcd1(a, b):
    while b > 1e-9:
        a, b = b, math.fmod(a, b)
    return max(a, 1e-9)


def _gcd_frac(a, b):
    return _gcd1(a, b)


def machine_epitro(seed):
    R = 1.0
    r = 0.15 + 0.35 * _rng_h(seed, 3)
    d = r * (0.8 + 0.8 * _rng_h(seed, 4))
    rev = max(1, min(int(round(1.0 / r)), 10))
    thmax = TAU * rev
    pts = []
    for i in range(BAKE_SEGMENTS):
        th = thmax * i / (BAKE_SEGMENTS - 1)
        x = (R + r) * math.cos(th) - d * math.cos((R + r) / r * th)
        y = (R + r) * math.sin(th) - d * math.sin((R + r) / r * th)
        pts.append((x, y))
    return _norm_scale(pts)


def machine_lissajous(seed):
    a = random.Random(seed * 7919).randint(1, 5)
    b = random.Random(seed * 104729).randint(1, 5)
    delta = TAU * _rng_h(seed, 5)
    pts = []
    for i in range(BAKE_SEGMENTS):
        t = TAU * i / (BAKE_SEGMENTS - 1)
        x = math.sin(a * t + delta)
        y = math.sin(b * t)
        pts.append((x, y))
    return _norm_scale(pts)


def machine_harmono(seed):
    f1 = 1 + int(_rng_h(seed, 6) * 4)
    f2 = 1 + int(_rng_h(seed, 7) * 4)
    p1 = TAU * _rng_h(seed, 8)
    p2 = TAU * _rng_h(seed, 9)
    d1 = 0.08 + 0.25 * _rng_h(seed, 10)
    d2 = 0.08 + 0.25 * _rng_h(seed, 11)
    pts = []
    for i in range(BAKE_SEGMENTS):
        t = TAU * 1.5 * i / (BAKE_SEGMENTS - 1)
        x = math.sin(f1 * t + p1) * math.exp(-d1 * t)
        y = math.sin(f2 * t + p2) * math.exp(-d2 * t)
        pts.append((x, y))
    return _norm_scale(pts)


def machine_rose(seed):
    k = random.Random(seed * 15485863).choice(
        (2, 3, 4, 5, 6, 7, 8))
    swing = (_rng_h(seed, 12) - 0.5) * 0.6
    pts = []
    for i in range(BAKE_SEGMENTS):
        th = TAU * i / (BAKE_SEGMENTS - 1)
        r = math.cos(k * th + swing)
        pts.append((math.cos(th) * r, math.sin(th) * r))
    return _norm_scale(pts)


def machine_star(seed):
    n = random.Random(seed * 32452843).randint(5, 12)
    k = random.Random(seed * 49979687).randint(2, max(2, n // 2))
    while math.gcd(n, k) != 1:
        k = 2 if k >= n - 1 else k + 1
    pts = []
    steps = n * k
    for i in range(steps + 1):
        j = (i * k) % n
        th = TAU * j / n + TAU * (i * k // n) * 0.0
        # star polygon walk: connect every k-th vertex
        a = TAU * (i * k % n) / n
        pts.append((math.cos(a), math.sin(a)))
    return _norm_scale(pts)


MACHINES = {
    M_SPIRO: machine_spiro,
    M_EPITRO: machine_epitro,
    M_LISSAJOUS: machine_lissajous,
    M_HARMONO: machine_harmono,
    M_ROSE: machine_rose,
    M_STAR: machine_star,
}


def hsv_triplet(h):
    h = h % 1.0
    i = int(h * 6.0) % 6
    f = h * 6.0 - int(h * 6.0)
    p, q, t = 0.0, 1.0 - f, f
    return [(1.0, t, p), (q, 1.0, p), (p, 1.0, t),
            (p, q, 1.0), (t, p, 1.0), (1.0, p, q)][i]


# ------------------------------------------------------------------
# Scene
# ------------------------------------------------------------------

class ParametricScene(Scene):
    scene_id = "parametric"
    display_name = "Parametric Gallery"
    default_params = (1.0, 0.45, 0.5, 1.0)
    OPTS = OPTS
    ACTIONS = ACTIONS
    interactive = True
    FRAG_SRC = FRAG_SRC

    def __init__(self):
        super().__init__()
        self.hue_shift = 0.0
        self.wseed = random.random()
        self._beat = 0.0
        self._exhibits = []
        self._last_machine = None
        self._gl = None
        self._gl_size = None
        self._next_spawn = 0.0

    # ---- palette ----
    _PAL_ANCHORS = {
        HUE_CANDY:  [(1.00, 0.30, 0.65), (1.00, 0.62, 0.18),
                     (0.15, 0.95, 0.75), (1.00, 0.95, 0.40)],
        HUE_SUNSET: [(1.00, 0.20, 0.75), (1.00, 0.45, 0.25),
                     (0.55, 0.20, 0.95), (1.00, 0.85, 0.30)],
        HUE_ICE:    [(0.20, 0.95, 1.00), (0.95, 0.99, 1.00),
                     (0.25, 0.45, 1.00), (0.55, 1.00, 0.90)],
        HUE_NEON:   [(0.10, 1.00, 0.45), (1.00, 0.10, 0.60),
                     (0.15, 0.75, 1.00), (1.00, 1.00, 0.25)],
        HUE_EMBER:  [(0.55, 0.05, 0.02), (1.00, 0.35, 0.05),
                     (1.00, 0.80, 0.15), (1.00, 0.97, 0.85)],
    }

    def _curve_col(self, u, huemode):
        """Color along the curve; u in 0..1. Saturated, never white.
        W's hue_shift rotates EVERY palette (h component in HSV),
        not just RAINBOW."""
        hs = self.hue_shift
        if huemode == HUE_RAINBOW:
            return hsv_triplet(u + hs)
        anchors = self._PAL_ANCHORS.get(huemode,
                                        self._PAL_ANCHORS[HUE_CANDY])
        s = u * 4.0
        i = int(s) % 4
        f = s - int(s)
        a, b = anchors[i], anchors[(i + 1) % 4]
        h = (a[0] + (b[0] - a[0]) * f + hs) % 1.0
        sat = a[1] + (b[1] - a[1]) * f
        val = a[2] + (b[2] - a[2]) * f
        # lift dark palette values: nothing inks below 0.55 value
        val = 0.55 + 0.45 * val
        rgb = hsv_triplet(h)
        return tuple(c * val for c in rgb)

    def action_recolor(self, app):
        # recolor IN PLACE: rotate the palette hue and re-ink every
        # committed exhibit with the new color — no resets, no
        # repositioning, no new shapes.
        self.hue_shift = random.random()
        ctx = getattr(self, "_ctx_hint", None)
        if self._gl and ctx is not None:
            for c in list(self._exhibits):
                if not c["committed"]:
                    continue
                # re-bake master + reveal copy with the new palette
                pts = MACHINES[c["machine"]](c["seed"])
                weight = float(self._app_hint.mode_value(4)) \
                    if hasattr(self, "_app_hint") else 1.0
                self._commit_curve(
                    ctx, self._paper_for(ctx, c["paper_tag"]),
                    self._paper_for(ctx, c["master_tag"], comps=4),
                    pts, weight, int(round(
                        self._app_hint.mode_value(5))) % 6)
                # _commit_curve CLEARS the reveal paper; rewind the
                # draw-in bookkeeping so the normal per-frame
                # accumulate path re-inks it with the new palette up
                # to the exhibit's CURRENT pen progress (fully-drawn
                # exhibits re-stamp whole in one frame). Without
                # this, committed exhibits go BLANK on recolor —
                # the cleared reveal paper was never refilled.
                c["drawn_seg"] = 0
                c["stamped"] = False

    def action_slot_label(self, slot):
        return "-" if slot == 1 else None

    def on_clear(self):
        self._reset_all()

    def _reset_all(self):
        if self._gl:
            for c in self._exhibits:
                self._drop_paper(c["paper_tag"])
        self._exhibits = []
        self._next_spawn = 0.0

    # ---------------- GL resources -------------------------------
    def _ensure_gl(self, ctx, w, h):
        try:
            prog = ctx.program(vertex_shader=RIBBON_VERT,
                               fragment_shader=RIBBON_FRAG)
            inkbuf = ctx.buffer(reserve=BAKE_SEGMENTS * 2 * 6 * 7 * 4)
            inkvao = ctx.vertex_array(
                prog, [(inkbuf, "2f 3f 1f 1f",
                        "in_pos", "in_col", "in_w", "in_u")])
            qprog = ctx.program(vertex_shader=QUAD_VERT,
                                fragment_shader=QUAD_FRAG)
            qbuf = ctx.buffer(reserve=32 * 6 * 5 * 4)
            qvao = ctx.vertex_array(
                qprog, [(qbuf, "2f 2f 1f",
                         "in_pos", "in_uv", "in_alpha")])
            ftex = ctx.texture((w, h), 3, dtype="f2")
            ftex.filter = (moderngl.LINEAR, moderngl.LINEAR)
            ffbo = ctx.framebuffer(color_attachments=[ftex])
            self._gl = {"prog": prog, "inkbuf": inkbuf,
                        "inkvao": inkvao,
                        "qprog": qprog, "qbuf": qbuf, "qvao": qvao,
                        "ftex": ftex, "ffbo": ffbo,
                        "papers": {}}
            self._gl_size = (w, h)
            return True
        except Exception as exc:
            print("[parametric] GL setup failed: %r" % (exc,),
                  flush=True)
            self._gl = None
            return False

    # ---------------- papers --------------------------------------
    def _paper_for(self, ctx, tag, comps=3):
        papers = self._gl["papers"]
        if tag in papers:
            return papers[tag]
        tex = ctx.texture((PAPER_TEX * PAPER_SS, PAPER_TEX * PAPER_SS),
                          comps, dtype="f2")
        tex.filter = (moderngl.LINEAR, moderngl.LINEAR)
        fbo = ctx.framebuffer(color_attachments=[tex])
        fbo.viewport = (0, 0, PAPER_TEX * PAPER_SS,
                        PAPER_TEX * PAPER_SS)
        papers[tag] = {"tex": tex, "fbo": fbo}
        return papers[tag]

    def _drop_paper(self, tag):
        papers = self._gl["papers"]
        if tag in papers:
            papers[tag]["tex"].release()
            papers[tag]["fbo"].release()
            del papers[tag]

    # ---------------- ink emission (etch technique) ---------------
    def _seg_density(self, poly, hw, window=14):
        """Per-segment ink-overlap count: how many other segments
        pass within one glow-radius of each segment (vectorized).
        Used to normalize additive brightness so tight coils stay
        saturated color instead of compounding to white."""
        P = np.asarray(poly[:-1], dtype="f4")
        Q = np.asarray(poly[1:], dtype="f4")
        D = Q - P                                    # segment vecs
        L = np.linalg.norm(D, axis=1)                # lengths
        Ls = np.maximum(L, 1e-9)
        U = D / Ls[:, None]                          # unit dirs
        M = (P + Q) * 0.5                            # midpoints
        n = len(M)
        # pairwise midpoint distances (n<=220 so this is cheap)
        diff = M[:, None, :] - M[None, :, :]
        dist = np.linalg.norm(diff, axis=2)
        # project neighbor midpoint onto own axis
        rel = np.einsum("ijk,ik->ij", diff, U)       # proj length
        near = (dist < hw * 5.0) & (np.abs(rel) < L[:, None] * 0.5
                                    + hw * 5.0)
        np.fill_diagonal(near, False)
        return 1.0 + near.sum(axis=1)

    def _emit_poly(self, pts, hw, brs, huemode, arr, base):
        """Mitered ribbon triangles in paper pixel space.
        brs: per-segment brightness array (len n-1).
        Vertex layout 7 floats: pos(2) col(3) w(1) u(1).
        The u channel carries the arc parameter for reveal."""
        n = len(pts)
        idx = 0
        for s in range(n - 1):
            ax, ay = pts[s]
            bx, by = pts[s + 1]
            dx, dy = bx - ax, by - ay
            d = math.hypot(dx, dy)
            if d < 1e-9:
                continue
            nx, ny = -dy / d, dx / d
            br = brs[s]
            # miter joins: weld consecutive segments shut
            ext_a = hw
            if s > 0:
                pdx, pdy = ax - pts[s - 1][0], ay - pts[s - 1][1]
                pl = math.hypot(pdx, pdy)
                if pl > 1e-9:
                    ca = (pdx * dx + pdy * dy) / (pl * d)
                    ca = min(1.0, max(-1.0, ca))
                    ext_a = min(hw * math.sqrt(
                        (1.0 + ca) / max(1e-6, 1.0 - ca)), hw * 4.0)
            ext_b = hw
            if s < n - 2:
                ndx, ndy = pts[s + 2][0] - bx, pts[s + 2][1] - by
                nl = math.hypot(ndx, ndy)
                if nl > 1e-9:
                    cb = (ndx * dx + ndy * dy) / (nl * d)
                    cb = min(1.0, max(-1.0, cb))
                    ext_b = min(hw * math.sqrt(
                        (1.0 + cb) / max(1e-6, 1.0 - cb)), hw * 4.0)
            ux, uy = dx / d, dy / d
            u0 = s / (n - 1)
            u1 = (s + 1) / (n - 1)
            c0 = self._curve_col(u0, huemode)
            c1 = self._curve_col(u1, huemode)
            quad = ((ax - ux * ext_a + nx * hw,
                     ay - uy * ext_a + ny * hw),
                    (bx + ux * ext_b + nx * hw,
                     by + uy * ext_b + ny * hw),
                    (bx + ux * ext_b - nx * hw,
                     by + uy * ext_b - ny * hw),
                    (ax - ux * ext_a - nx * hw,
                     ay - uy * ext_a - ny * hw))
            cols = (c0, c1, c1, c0)
            ws = (1.0, 1.0, 0.0, 0.0)
            us = (u0, u1, u1, u0)
            for tri in ((0, 1, 2), (0, 2, 3)):
                for vi in tri:
                    o = base + idx * 7
                    arr[o + 0] = quad[vi][0]
                    arr[o + 1] = quad[vi][1]
                    arr[o + 2] = cols[vi][0] * br
                    arr[o + 3] = cols[vi][1] * br
                    arr[o + 4] = cols[vi][2] * br
                    arr[o + 5] = ws[vi]
                    arr[o + 6] = us[vi]
                    idx += 1
        return base + idx * 7

    def _commit_curve(self, ctx, paper, master, pts, weight, huemode):
        """Bake the COMPLETE machine curve into the MASTER paper.
        Returns the (poly, hw_core, weight, huemode) bake params so
        draw-in can ACCUMULATE ink segment-by-segment into the
        reveal paper (no arc gating — the gate put black gaps at
        every self-crossing during draw-in on dense figures)."""
        texsize = PAPER_TEX * PAPER_SS
        half = texsize * 0.5
        span = 1.0 + INK_HALF * (BLOOM_WIDE + 1) * 1.2
        scale = half / span
        hw_core = INK_HALF * scale * (1.0 + 0.35 * weight)

        # curvature-adaptive resampling BEFORE scaling: pack the
        # sample budget into tight lobes so chords don't cut corners
        pts = _resample_curve(pts)
        poly = [(p[0] * scale + half, p[1] * scale + half)
                for p in pts]
        bake = (poly, hw_core, weight, huemode)

        arr = np.zeros(BAKE_SEGMENTS * 2 * 6 * 7, dtype="f4")
        nseg = len(poly) - 1
        base = self._emit_poly(poly, hw_core * BLOOM_WIDE,
                               [BLOOM_BR * (0.7 + 0.5 * weight)] * nseg,
                               huemode, arr, 0)
        bloom_bytes = arr[:base].tobytes()
        # uniform core brightness: density compensation made dense
        # coils render dim (read as black scribbles). The whole-curve
        # calibration below is the blowout guardrail; crossings
        # still sparkle via additive stacking.
        br0 = [(CORE_BR * (0.8 + 0.3 * weight))] * nseg

        gl = self._gl
        # --- bake master: RGB ink + alpha=arc ---
        master["fbo"].use()
        master["fbo"].clear(0.0, 0.0, 0.0, 0.0)
        gl["prog"]["u_half"].value = float(texsize * 0.5)
        # RGB additive (crossings sparkle), alpha OVERWRITE: the arc
        # channel must stay a clean parameter, never summed — the
        # reveal shader thresholds on it.
        ctx.enable(moderngl.BLEND)
        ctx.blend_func = (moderngl.ONE, moderngl.ONE,
                          moderngl.ONE, moderngl.ZERO)
        core0 = self._emit_poly(poly, hw_core, br0, huemode, arr, 0)
        gl["inkbuf"].write(arr[:core0].tobytes())
        gl["inkvao"].render(moderngl.TRIANGLES, vertices=core0 // 7)
        gl["inkbuf"].write(bloom_bytes)
        gl["inkvao"].render(moderngl.TRIANGLES,
                            vertices=len(bloom_bytes) // 28)

        # calibration probe on the master's rgb (peak over core)
        size = PAPER_TEX * PAPER_SS
        probe = np.frombuffer(
            master["fbo"].read(components=4, dtype="f2"),
            dtype="f2").reshape(size, size, 4)
        peak = float(probe[:, :, :3].max())
        if peak > 1.05:
            master["fbo"].clear(0.0, 0.0, 0.0, 0.0)
            import numpy as _np
            br1 = [b * (1.05 / peak) for b in br0]
            core1 = self._emit_poly(poly, hw_core, br1, huemode,
                                    arr, 0)
            gl["inkbuf"].write(arr[:core1].tobytes())
            gl["inkvao"].render(moderngl.TRIANGLES, vertices=core1 // 7)
            gl["inkbuf"].write(bloom_bytes)
            gl["inkvao"].render(moderngl.TRIANGLES,
                                vertices=len(bloom_bytes) // 28)
        ctx.disable(moderngl.BLEND)

        # --- reveal paper starts EMPTY; draw-in accumulates ink ---
        paper["fbo"].use()
        paper["fbo"].clear(0.0, 0.0, 0.0, 1.0)
        return bake

    def _accumulate_ink(self, ctx, paper, c, upto_seg):
        """Append ink for segments [drawn_seg, upto_seg) into the
        reveal paper ADDITIVELY — same geometry/brightness as the
        master bake, so the growing image is pixel-identical to the
        finished figure, just partially drawn. No gating, no arc
        tricks, therefore no black gaps at self-crossings."""
        if upto_seg <= c["drawn_seg"]:
            return
        poly, hw_core, weight, huemode = c["bake"]
        a = c["drawn_seg"]
        b = min(upto_seg, len(poly) - 1)
        if b <= a:
            return
        arr = np.zeros(BAKE_SEGMENTS * 2 * 6 * 7, dtype="f4")
        nsub = b - a
        gl = self._gl
        paper["fbo"].use()
        gl["prog"]["u_half"].value = float(PAPER_TEX * PAPER_SS * 0.5)
        ctx.enable(moderngl.BLEND)
        ctx.blend_func = (moderngl.ONE, moderngl.ONE)
        # under-bloom first, then core — same order/levels as bake
        base0 = self._emit_poly(poly[a:b + 1], hw_core * BLOOM_WIDE,
                                [BLOOM_BR * (0.7 + 0.5 * weight)] * nsub,
                                huemode, arr, 0)
        gl["inkbuf"].write(arr[:base0].tobytes())
        gl["inkvao"].render(moderngl.TRIANGLES, vertices=base0 // 7)
        base1 = self._emit_poly(poly[a:b + 1], hw_core,
                                [CORE_BR * (0.8 + 0.3 * weight)] * nsub,
                                huemode, arr, 0)
        gl["inkbuf"].write(arr[:base1].tobytes())
        gl["inkvao"].render(moderngl.TRIANGLES, vertices=base1 // 7)
        ctx.disable(moderngl.BLEND)
        c["drawn_seg"] = b

    def _new_exhibit(self, now, machine, x, y, scl, ang=0.0):
        tag = "p%d" % random.randrange(1 << 20)
        mtag = "m%d" % random.randrange(1 << 20)
        seed = (self.wseed * 997 + random.random() * 131) % 8191
        return {
            "machine": machine,
            "seed": seed,
            "x": x, "y": y, "scl": scl, "ang": ang,
            "va": random.uniform(-0.06, 0.06),
            "birth": now,
            "alpha": 0.0,
            "target_alpha": 1.0,
            "paper_tag": tag,
            "master_tag": mtag,
            "committed": False,
            "pen": 0.0,
            "exit": random.random() < 0.45,   # ghost-exit flavor
            "hx": x, "hy": y,                 # home anchor
            "dx": random.uniform(-0.010, 0.010),
            "dy": random.uniform(-0.008, 0.008),
            "phase": random.uniform(0, TAU),
        }

    def _commit_exhibit(self, ctx, c, weight, huemode):
        pts = MACHINES[c["machine"]](c["seed"])
        master = self._paper_for(ctx, c["master_tag"], comps=4)
        c["bake"] = self._commit_curve(
            ctx, self._paper_for(ctx, c["paper_tag"]),
            master, pts, weight, huemode)
        c["drawn_seg"] = 0
        c["committed"] = True

    # ---------------- layout placement ------------------------------
    def _layout_spot(self, layout, i, now, aspect=16.0/9.0):
        """Positions in centered-aspect units (y half-height = 0.5;
        x expressed in the same units BEFORE the /aspect mapping,
        i.e. multiplied by aspect here so shapes span the screen)."""
        def xa(v):      # convert height-units to pre-aspect x
            return v * aspect
        if layout == LAY_TOUR:
            return (0.0, 0.0, SCL_TOUR, now * 0.05)
        if layout == LAY_RING:
            if i == 0:      # hub: a large machine at the center
                return (0.0, 0.0, SCL_TOUR, now * 0.05)
            a = TAU * (i - 1) / (RING_N - 1) + now * RING_ROT
            return (xa(math.cos(a) * RING_R), math.sin(a) * RING_R,
                    SCL_RING, a + math.pi * 0.5)
        if layout == LAY_SCATTER:
            rr = random.Random(int(i * 31337 + self.wseed * 9973))
            return (xa(rr.uniform(-0.85, 0.85)),
                    rr.uniform(-0.36, 0.36),
                    SCL_SCATTER * rr.uniform(0.5, 1.2),
                    rr.uniform(0, TAU))
        # grid
        col = i % GRID_COLS
        row = (i // GRID_COLS) % GRID_ROWS
        gx = (col + 0.5) / GRID_COLS * 2.0 - 1.0
        gy = (row + 0.5) / GRID_ROWS * 2.0 - 1.0
        return (xa(gx * 0.75), gy * 0.40, SCL_GRID,
                (col + row) * 0.4)

    def _layout_count(self, layout):
        return {LAY_TOUR: 1, LAY_RING: RING_N + 1,
                LAY_SCATTER: SCATTER_N,
                LAY_GRID: GRID_COLS * GRID_ROWS}.get(layout, 8)

    # ---------------- CPU step ------------------------------------
    def update_cpu(self, app, vals, dt, now):
        self._dt_real = min(dt, 0.05)
        self._beat = float(getattr(app, "last_beat", 0.0) or 0.0)

    # ---------------- render + uniform step -------------------------
    def bind_uniforms(self, prog, app, vals, data, now):
        ctx = app.ctx
        self._ctx_hint = ctx
        self._app_hint = app
        w, h = app.win.get_framebuffer_size()
        if self._gl is None or self._gl_size != (w, h):
            if not self._ensure_gl(ctx, w, h):
                return
        gl = self._gl

        huemode = int(round(app.mode_value(5))) % 6
        glowidx = max(0, min(int(round(app.mode_value(3))),
                             len(GLOW_NAMES) - 1))
        glow_gain = GLOW_GAINS[glowidx]
        weight = float(app.mode_value(4))
        machv = float(app.mode_value(2))
        auto = machv >= M_AUTO - 0.25
        layout = min(int(round(app.mode_value(0))), 3)

        groups = list(data.get("groups", [0.0] * 5))
        amts = getattr(app, "channel_amounts", [1.0] * 5)
        bass = groups[0] * amts[0]
        rms = float(data.get("rms", 0.0) or 0.0)
        bp = self._beat
        breathe = 1.0 + BASS_BREATHE * bass + BEAT_KICK * bp

        # -------- gallery curation --------
        want = self._layout_count(layout)
        mach_pick = (lambda: random.randrange(NUM_MACH)) if auto \
            else (lambda: min(int(machv + 0.5), NUM_MACH - 1))

        # drop extras if layout changed to fewer slots
        if len(self._exhibits) > want:
            for c in self._exhibits:
                if c.get("slot", 0) >= want and not c.get("dying"):
                    c["target_alpha"] = 0.0
                    c["dying"] = True

        # fill empty slots on the stagger clock. Slots are STABLE:
        # each exhibit remembers its slot index, so when a veteran
        # retires its slot is reused by the replacement (fixed spots
        # per layout) instead of every newcomer claiming slot 0+ and
        # piling into the center.
        n_alive = len([c for c in self._exhibits
                       if not c.get("dying")])
        used = set(c.get("slot") for c in self._exhibits
                   if not c.get("dying"))
        while n_alive < want and now >= self._next_spawn:
            slot = next(k for k in range(want) if k not in used)
            used.add(slot)
            n_alive += 1
            aspect0 = w / h
            x, y, scl, ang = self._layout_spot(layout, slot, now,
                                               aspect=aspect0)
            c = self._new_exhibit(now, mach_pick(), x, y, scl, ang)
            c["slot"] = slot
            self._exhibits.append(c)
            self._next_spawn = now + (TOUR_GAP if layout == LAY_TOUR
                                      else EXH_DRAW * 0.22)

        # lifecycle: progressive pen reveal during EXH_DRAW, then a
        # hold scaled by size (BIG shapes bow out sooner — they
        # dominate the frame, so they retire faster), then exit
        for c in list(self._exhibits):
            age = now - c["birth"]
            if age < 0:
                continue
            sz = min(1.0, c["scl"] / SCL_TOUR)
            hold = EXH_HOLD * (1.7 - 1.05 * sz)
            fade = EXH_FADE * (1.4 - 0.8 * sz)
            if age < EXH_DRAW:
                c["target_alpha"] = 1.0
                c["pen"] = age / EXH_DRAW
            elif age < EXH_DRAW + hold:
                c["pen"] = 1.0
                c["target_alpha"] = 1.0
            elif age < EXH_DRAW + hold + fade:
                c["pen"] = 1.0
                f = (age - EXH_DRAW - hold) / fade
                if c["exit"]:
                    # ghost flavor: sink to a dim ghost
                    c["target_alpha"] = 1.0 - f * 0.82
                else:
                    c["target_alpha"] = 1.0 - f
            else:
                c["done"] = True

        # draw-in: ACCUMULATE ink for newly-reached segments (no gate
        # — the gated copy was the source of black gaps at every
        # self-crossing during draw-in on dense figures)
        for c in self._exhibits:
            if not c.get("committed"):
                continue
            paper = gl["papers"].get(c["paper_tag"])
            if paper is None:
                continue
            if c["pen"] < 1.0:
                upto = int(c["pen"] * (len(c["bake"][0]) - 1) + 0.5)
                self._accumulate_ink(ctx, paper, c, upto)
            elif not c.get("stamped"):
                # pen finished: draw any remainder, mark complete
                upto = len(c["bake"][0]) - 1
                self._accumulate_ink(ctx, paper, c, upto)
                c["stamped"] = True

        # retire finished (drop BOTH papers)
        for c in list(self._exhibits):
            if c.get("done"):
                self._drop_paper(c["paper_tag"])
                self._drop_paper(c["master_tag"])
                self._exhibits.remove(c)
                continue
            if not c["committed"] and now >= c["birth"]:
                self._commit_exhibit(ctx, c, weight, huemode)

        # motion: exhibits DRIFT freely around their home anchor
        # (gentle wander + slow orbital sway), bouncing off soft
        # bounds — the gallery breathes instead of sitting pinned
        adt = self._dt_real
        for c in self._exhibits:
            c["ang"] += c["va"] * adt
            c["x"] += c["dx"] * adt
            c["y"] += c["dy"] * adt
            # slow sway around home
            sway = 0.05 * adt
            c["x"] += sway * math.sin(now * 0.21 + c["phase"])
            c["y"] += sway * math.cos(now * 0.17 + c["phase"])
            # soft bounds around home: ±0.14 wide, ±0.11 tall
            bx, by = 0.14, 0.11
            hx, hy = c["hx"], c["hy"]
            if c["x"] > hx + bx: c["dx"] = -abs(c["dx"])
            elif c["x"] < hx - bx: c["dx"] = abs(c["dx"])
            if c["y"] > hy + by: c["dy"] = -abs(c["dy"])
            elif c["y"] < hy - by: c["dy"] = abs(c["dy"])
            k = min(1.0, adt * 2.0)
            c["alpha"] += (c["target_alpha"] - c["alpha"]) * k

        # -------- assemble frame FBO: one quad per exhibit ----------
        aspect = w / h
        ffbo = gl["ffbo"]
        ffbo.use()
        ffbo.clear(0.0, 0.0, 0.0, 1.0)
        ctx.enable(moderngl.BLEND)
        ctx.blend_func = (moderngl.ONE, moderngl.ONE)

        verts = []
        draws = []
        for c in self._exhibits:
            paper = gl["papers"].get(c["paper_tag"])
            if paper is None:
                continue
            a = c["alpha"]
            if a < 0.02:
                continue
            # ETCH RULE: a not-yet-drawn exhibit is INVISIBLE — do
            # not composite its quad at all until real ink exists on
            # the paper (prevents any silhouette/black-line preview
            # of the undrawn shape, esp. over other exhibits)
            if c.get("drawn_seg", 0) <= 0:
                continue
            span = 1.0 + INK_HALF * (BLOOM_WIDE + 1) * 1.2
            ext = span * c["scl"] * breathe * VIEW_SCALE
            ey_ext = ext
            ex_h = ext * aspect
            ca, sa = math.cos(c["ang"]), math.sin(c["ang"])
            x, y = c["x"], c["y"]
            corners = []
            for ddx, ddy in ((-1, -1), (1, -1), (-1, 1), (1, 1)):
                lx = ca * ddx * ex_h - sa * ddy * ey_ext
                ly = sa * ddx * ex_h + ca * ddy * ey_ext
                ccx = (x + lx) / aspect
                ccy = y + ly
                corners.append((ccx * 2.0, ccy * 2.0))
            uvs = ((0, 0), (1, 0), (0, 1), (1, 1))
            order = (0, 1, 2, 1, 3, 2)
            start = len(verts) // 5
            for oi in order:
                px, py = corners[oi]
                u, v = uvs[oi]
                verts.extend((px, py, u, v, a))
            draws.append((start, paper["tex"]))
        if verts:
            varr = np.array(verts, dtype="f4")
            gl["qbuf"].write(varr.tobytes())
            qprog = gl["qprog"]
            for start, tex in draws:
                tex.use(0)
                qprog["u_tex"].value = 0
                gl["qvao"].render(moderngl.TRIANGLES, vertices=6,
                                  first=start)
        ctx.disable(moderngl.BLEND)
        if getattr(ctx, "screen", None):
            ctx.screen.use()
        gl["ftex"].use(0)
        self._set(prog, "u_frame", 0)
        self._set(prog, "u_glowgain", glow_gain)
