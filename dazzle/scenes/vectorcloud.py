# dazzle/scenes/vectorcloud.py
# 26: VECTOR CLOUDS — METHOD TESTBED: three silhouette engines on Q.
# Shared: one hand-authored SVG-style cloud OUTLINE (closed polygon,
# flat bottom edge), three-tone palette, sparkle stars, stylized
# beat pulse (ghost echo + brightness lift — NO geometric pulse).
#
# Q METHOD — silhouette engine:
#   0 PATH (SHADER): polygon points live in the shader; per-pixel
#     even-odd fill + edge-distance AA. Static.
#   1 CPU GEOMETRY: Python recomputes the polygon every frame
#     (gentle audio lift on top points) and uploads it; same fill
#     evaluator — CPU-driven deformation feel.
#   2 SPRITE BAKE: the polygon is rendered ONCE at startup into an
#     offscreen texture; the shader samples the sprite (ghost via
#     UV offset). Pre-rendered look.
#
# Other slots: W RECOLOR / E PULSE / R SWAY / T STARS / Y ACCENT.
#
# NOTE on uniform upload: a vec2[] uniform must be passed to
# moderngl as a sequence of ROWS: ((x0,y0),(x1,y1),...) — NOT a
# flat tuple of floats.
import math
import random
import struct

import moderngl
import pyglet
from pyglet.window import key as K

from .base import Scene, COMMON_GLSL, INTERACT_UNIFORMS, VERT_SRC

# ------------------------------------------------------------------
# NAMED CONSTANTS — tuning dials.
# ------------------------------------------------------------------

# --- authored cloud outline (SVG-path style, clockwise, flat base) ---
# x spans roughly +/-1.06 cloud units; y = 0 is the flat bottom line.
OUTLINE = [
    (-1.04, 0.00), (-1.02, 0.18), (-0.92, 0.32), (-0.76, 0.40),
    (-0.58, 0.44), (-0.46, 0.40), (-0.36, 0.56), (-0.18, 0.72),
    ( 0.06, 0.78), ( 0.28, 0.68), ( 0.40, 0.52), ( 0.52, 0.46),
    ( 0.68, 0.42), ( 0.86, 0.32), ( 0.98, 0.18), ( 1.04, 0.00),
]
CP_N = 24               # uniform array slots (rest padded far away)
PAD_PT = (0.0, -200.0)  # padding point below the ray-cast horizon

# --- placement / scale ---
CLOUD_SCALE = 0.62      # uv units per cloud-unit
CLOUD_CENTER_Y = -0.14  # bottom line height in frame (uv-y)
EDGE_AA = 0.0022        # edge feather (~2-3 px)

# --- sprite bake region (method C) ---
SPR_W = 2.8             # baked texture spans x in [-SPR_W/2, SPR_W/2]
SPR_H = 1.0             # and y in [0, SPR_H]
SPR_RES = (512, 288)    # bake resolution

# --- stylized pulse (non-geometric) ---
GHOST_OFFSET = 0.016    # ghost echo offset (uv units, at full pulse)
GHOST_ALPHA = 0.45
GHOST_HUE_SHIFT = 0.10
BRIGHT_PULSE = 0.12     # fill brightness lift at full beat
CPU_LIFT = 0.06         # method 1: max top-point lift (cloud units)
CPU_LIFT_BAND = 0.30    # lateral falloff exponent of the lift

# --- sway / bob (slow, not beat) ---
SWAY_MAX = 0.020        # max lateral sway (uv units)
BOB_AMP = 0.012
BOB_HZ = 0.35

# --- sky / three-tone palette ---
SKY_VAL = 0.12
SKY_VAL_GRAD = 0.05
SKY_SAT = 0.55
ACCENT_VAL = 0.32
ACCENT_SAT = 0.60
ACCENT_BAND_C = 0.38
ACCENT_BAND_W = 0.20
CLOUD_VAL = 0.90
CLOUD_SAT = 0.22
HUE_ACCENT_OFF = 0.09
HUE_CLOUD_OFF = 0.16
SKY_HUE_DRIFT = 0.003

# --- sparkle stars ---
STAR_GRID = 10.0
STAR_PRESENT = 0.48
STAR_SIZE_MIN = 0.10
STAR_SIZE_SPAN = 0.42
STAR_SIZE_POW = 2.2
STAR_AST_POW = 0.55
STAR_EDGE = 0.010
STAR_TIP_ROUND = 0.18
STAR_PARALLAX = 0.010
STAR_TW_HZ = 0.9
STAR_TW_DEPTH = 0.35
STAR_BLEND = 0.62
STAR_OPACITY = 0.62
STAR_ROT_AUDIO_DEG = 1.5
STAR_ROT_BASE_DEG = 0.3
STAR_BAND_SCALE = [1.45, 1.25, 1.10, 1.0, 0.9]

# --- tone ---
SHOULDER_GAIN = 0.40
CAP_VALUE = 0.88

SCHEME_OFFSETS = [0.0, 0.33, 0.66]

METHOD_LABELS = ["PATH (SHADER)", "CPU GEOMETRY", "SPRITE BAKE"]

OPTS = [
    {"name": "METHOD", "labels": METHOD_LABELS,
     "values": [0.0, 1.0, 2.0]},                         # slot 0 (Q)
    {"name": "-", "labels": ["-"], "values": [0.0]},     # slot 1 (W action)
    {"name": "PULSE",
     "labels": ["OFF", "SOFT", "GROOVE", "WILD"],
     "values": [0.0, 0.35, 0.75, 1.3]},                  # slot 2 (E)
    {"name": "SWAY",
     "labels": ["CALM", "GENTLE", "DANCING", "WILD"],
     "values": [0.0, 0.35, 0.70, 1.0]},                  # slot 3 (R)
    {"name": "STARS",
     "labels": ["NONE", "FEW", "FIELD", "GALAXY"],
     "values": [0.0, 0.30, 0.62, 1.0]},                  # slot 4 (T)
    {"name": "ACCENT",
     "labels": ["HIDDEN", "FAINT", "BAND", "BOLD"],
     "values": [0.0, 0.4, 0.8, 1.2]},                    # slot 5 (Y)
]

ACTIONS = {K.W: "action_recolor"}

_GLSL_DEFS = """
#define CP_N          %d
#define PAD_X         %.4f
#define PAD_Y         %.4f
#define CLOUD_SCALE   %.4f
#define CLOUD_CENTER_Y %.4f
#define EDGE_AA       %.4f
#define SPR_W         %.4f
#define SPR_H         %.4f
#define GHOST_OFF     %.4f
#define GHOST_ALPHA   %.4f
#define GHOST_HUE_SH  %.4f
#define BRIGHT_PULSE  %.4f
#define SWAY_MAX      %.4f
#define BOB_AMP       %.4f
#define BOB_HZ        %.4f
#define SKY_VAL       %.4f
#define SKY_VAL_GRAD  %.4f
#define SKY_SAT       %.4f
#define ACCENT_VAL    %.4f
#define ACCENT_SAT    %.4f
#define ACCENT_BAND_C %.4f
#define ACCENT_BAND_W %.4f
#define CLOUD_VAL     %.4f
#define CLOUD_SAT     %.4f
#define HUE_ACCENT_OFF %.4f
#define HUE_CLOUD_OFF %.4f
#define SKY_HUE_DRIFT %.4f
#define STAR_GRID     %.2f
#define STAR_PRESENT  %.4f
#define STAR_SIZE_MIN %.4f
#define STAR_SIZE_SPAN %.4f
#define STAR_SIZE_POW %.4f
#define STAR_AST_POW  %.4f
#define STAR_EDGE     %.4f
#define STAR_TIP_ROUND %.4f
#define STAR_PARALLAX %.4f
#define STAR_TW_HZ    %.4f
#define STAR_TW_DEPTH %.4f
#define STAR_BLEND    %.4f
#define STAR_OPACITY  %.4f
#define STAR_ROT_AUD  %.4f
#define STAR_ROT_BASE %.4f
#define SHOULDER_GAIN %.4f
#define CAP_VALUE     %.4f
""" % (CP_N, PAD_PT[0], PAD_PT[1],
       CLOUD_SCALE, CLOUD_CENTER_Y, EDGE_AA,
       SPR_W, SPR_H, GHOST_OFFSET, GHOST_ALPHA, GHOST_HUE_SHIFT,
       BRIGHT_PULSE, SWAY_MAX, BOB_AMP, BOB_HZ,
       SKY_VAL, SKY_VAL_GRAD, SKY_SAT,
       ACCENT_VAL, ACCENT_SAT, ACCENT_BAND_C, ACCENT_BAND_W,
       CLOUD_VAL, CLOUD_SAT, HUE_ACCENT_OFF, HUE_CLOUD_OFF,
       SKY_HUE_DRIFT, STAR_GRID, STAR_PRESENT, STAR_SIZE_MIN,
       STAR_SIZE_SPAN, STAR_SIZE_POW, STAR_AST_POW, STAR_EDGE,
       STAR_TIP_ROUND, STAR_PARALLAX, STAR_TW_HZ, STAR_TW_DEPTH,
       STAR_BLEND, STAR_OPACITY,
       math.radians(STAR_ROT_AUDIO_DEG), math.radians(STAR_ROT_BASE_DEG),
       SHOULDER_GAIN, CAP_VALUE)

_STAR_SCALE_GLSL = "\n".join(
    "#define STAR_SCALE_%d %.4f" % (i, v)
    for i, v in enumerate(STAR_BAND_SCALE))

# header WITHOUT the sized-array uniform; CP_N must be defined
# before u_poly is declared, so u_poly lives in the body block.
FRAG_HEAD = """
#version 330
""" + INTERACT_UNIFORMS + """
uniform float u_shift;
uniform float u_mode;      // 0 path / 1 cpu-geometry / 2 sprite
uniform float u_pulse;
uniform float u_sway;      // 0..1 sway preset scalar
uniform float u_stars;
uniform float u_accent;
in  vec2 v_uv;
out vec4 frag;
""" + COMMON_GLSL + _GLSL_DEFS + _STAR_SCALE_GLSL

FRAG_BODY = """
uniform vec2  u_poly[CP_N]; // cloud outline points (cloud units)
uniform sampler2D u_sprite; // baked cloud sprite (method 2)

// even-odd fill of the closed polygon + distance to its real edges.
// returns fill flag; edgeDist = distance to nearest real segment.
float polyFill(vec2 p, out float edgeDist) {
    float cross_ = 0.0;
    float dmin = 1e9;
    for (int i = 0; i < CP_N; i++) {
        vec2 a = u_poly[i];
        vec2 b = u_poly[(i + 1) % CP_N];
        if ((a.y > p.y) != (b.y > p.y)) {
            float xI = a.x + (p.y - a.y) * (b.x - a.x)
                     / (b.y - a.y);
            if (xI > p.x) { cross_ += 1.0; }
        }
        // distance only on REAL segments (padding sits at PAD_Y)
        if (min(a.y, b.y) > -50.0) {
            vec2 pa = p - a;
            vec2 ba = b - a;
            float h = clamp(dot(pa, ba)
                            / max(dot(ba, ba), 1e-9), 0.0, 1.0);
            dmin = min(dmin, length(pa - ba * h));
        }
    }
    edgeDist = dmin;
    return (mod(cross_, 2.0) > 0.5) ? 1.0 : 0.0;
}

// antialiased polygon mask at point p
float polyMask(vec2 p) {
    float d;
    float ins = polyFill(p, d);
    float sd = (ins > 0.5) ? d : -d;
    return smoothstep(-EDGE_AA, EDGE_AA, sd);
}

// four-pointed sparkle: concave astroid edges + ROUND soft tips
float sparkle(vec2 f, float armLen) {
    vec2 a = abs(f);
    float dd = pow(a.x, STAR_AST_POW) + pow(a.y, STAR_AST_POW);
    float r = pow(max(armLen, 1e-4), STAR_AST_POW);
    float astroid = 1.0 - smoothstep(r - STAR_EDGE, r + STAR_EDGE, dd);
    float cap = 1.0 - smoothstep(armLen * (1.0 - STAR_TIP_ROUND),
                                 armLen, length(f));
    return astroid * cap;
}

void main() {
    float t = u_time;
    vec2 uv = v_uv - 0.5;
    uv.x *= u_res.x / u_res.y;

    float c0 = u_ch[0] * u_amt[0];
    float c1 = u_ch[1] * u_amt[1];
    float c2 = u_ch[2] * u_amt[2];
    float c3 = u_ch[3] * u_amt[3];
    float c4 = u_ch[4] * u_amt[4];

    float hueA = u_s[1];
    float bp = pow(clamp(u_beat, 0.0, 1.0), 1.5);

    // ---- three-tone palette ----
    float skyHue = fract(hueA + u_shift + t * SKY_HUE_DRIFT);
    vec3 skyCol = hsv(skyHue, SKY_SAT,
                      SKY_VAL + SKY_VAL_GRAD * (-uv.y + 0.5));
    vec3 accentCol = hsv(fract(skyHue + HUE_ACCENT_OFF), ACCENT_SAT,
                         ACCENT_VAL);
    vec3 cloudCol = hsv(fract(skyHue + HUE_CLOUD_OFF), CLOUD_SAT,
                        CLOUD_VAL * (1.0 + BRIGHT_PULSE
                                     * bp * u_pulse));

    vec3 col = skyCol;

    // ---- sparkle stars: banded, rotating, sky-blended ----
    if (u_stars > 0.01) {
        vec2 g = uv * STAR_GRID;
        vec2 cell = floor(g);
        vec2 f = fract(g) - 0.5;
        float h = hash21(cell);
        if (h > STAR_PRESENT) {
            float bh = hash11(h * 17.3);
            int band = int(clamp(bh * 5.0, 0.0, 4.0));
            float lvl = (band == 0) ? c0 : (band == 1) ? c1
                      : (band == 2) ? c2 : (band == 3) ? c3 : c4;
            vec2 offs = (vec2(hash11(h * 91.3),
                              hash11(h * 37.7)) - 0.5) * 0.5;
            float tierScale = (band == 0) ? STAR_SCALE_0
                            : (band == 1) ? STAR_SCALE_1
                            : (band == 2) ? STAR_SCALE_2
                            : (band == 3) ? STAR_SCALE_3
                            : STAR_SCALE_4;
            float arm = (STAR_SIZE_MIN
                       + STAR_SIZE_SPAN * pow(h, STAR_SIZE_POW))
                      * tierScale;
            vec2 par = STAR_PARALLAX
                     * (arm / (STAR_SIZE_MIN + STAR_SIZE_SPAN))
                     * vec2(sin(t * 0.13 + h * 6.2),
                            cos(t * 0.11 + h * 9.7));
            float energy = clamp(lvl * 1.4 + bp * 0.5, 0.0, 1.0);
            float rotAmt = STAR_ROT_BASE
                         + STAR_ROT_AUD * energy
                         * (0.4 + 0.6 * hash11(h * 23.1));
            float ang = rotAmt * sin(t * 0.7 + h * 9.0);
            float cs = cos(ang), sn = sin(ang);
            vec2 fs = mat2(cs, -sn, sn, cs) * (f - offs - par);
            float shape = sparkle(fs, arm);
            float tw = 1.0 - STAR_TW_DEPTH
                     * (0.5 + 0.5 * sin(t * STAR_TW_HZ
                                        * (0.5 + 1.3 * h)
                                        + h * 41.0))
                     * (0.55 + 0.45 * energy);
            vec3 starCol = mix(vec3(1.0), skyCol, STAR_BLEND);
            col += starCol * shape * tw * STAR_OPACITY * u_stars;
        }
    }

    // ---- accent band ----
    if (u_accent > 0.01) {
        float band = 1.0 - smoothstep(ACCENT_BAND_W * 0.55,
                                      ACCENT_BAND_W,
                                      abs(uv.y + ACCENT_BAND_C));
        col = mix(col, accentCol, band * u_accent * 0.6);
    }

    // ---- cloud-space point ----
    vec2 cp = uv;
    cp.x -= SWAY_MAX * u_sway * sin(t * 1.1);
    cp.y += BOB_AMP * sin(t * BOB_HZ * u_s[0]);
    cp.y -= CLOUD_CENTER_Y;
    cp /= CLOUD_SCALE;                 // now in cloud units

    float cm = 0.0;
    if (u_mode < 1.5) {
        // ---- methods 0/1: polygon fill ----
        cm = polyMask(cp);
    } else {
        // ---- method 2: sprite sample ----
        vec2 sprUV = vec2(cp.x / SPR_W + 0.5, cp.y / SPR_H);
        cm = texture(u_sprite, sprUV).a;
    }

    // ---- beat GHOST echo (stylized pulse; offsets, no reshape) --
    if (u_pulse > 0.01 && bp > 0.02) {
        vec2 gOff = GHOST_OFF * u_pulse * bp * vec2(0.8, 0.5)
                  / CLOUD_SCALE;
        float gm = 0.0;
        if (u_mode < 1.5) {
            gm = polyMask(cp - gOff);
        } else {
            vec2 sprUV = vec2(cp.x / SPR_W + 0.5, cp.y / SPR_H);
            gm = texture(u_sprite, sprUV
                         - gOff * vec2(1.0 / SPR_W, 1.0 / SPR_H)).a;
        }
        vec3 ghostCol = hsv(fract(skyHue + HUE_CLOUD_OFF
                                  + GHOST_HUE_SH), CLOUD_SAT,
                            CLOUD_VAL * 0.75);
        col = mix(col, ghostCol, gm * (1.0 - cm)
                  * GHOST_ALPHA * u_pulse * bp);
    }

    col = mix(col, cloudCol, cm);

    // soft global shoulder, then cap — no white blowout
    col = col / (1.0 + SHOULDER_GAIN
                 * max(max(col.r, col.g), col.b));
    frag = vec4(clamp(col, vec3(0.0), vec3(CAP_VALUE)), 1.0);
}
"""

FRAG_SRC = FRAG_HEAD + FRAG_BODY

# bake shader: renders the white cloud silhouette into the sprite
# (defs BEFORE the sized uniform — CP_N must exist first)
BAKE_SRC = """
#version 330
""" + _GLSL_DEFS + """
uniform vec2 u_poly[CP_N];
in  vec2 v_uv;
out vec4 frag;

float polyFill(vec2 p, out float edgeDist) {
    float cross_ = 0.0;
    float dmin = 1e9;
    for (int i = 0; i < CP_N; i++) {
        vec2 a = u_poly[i];
        vec2 b = u_poly[(i + 1) % CP_N];
        if ((a.y > p.y) != (b.y > p.y)) {
            float xI = a.x + (p.y - a.y) * (b.x - a.x)
                     / (b.y - a.y);
            if (xI > p.x) { cross_ += 1.0; }
        }
        if (min(a.y, b.y) > -50.0) {
            vec2 pa = p - a;
            vec2 ba = b - a;
            float h = clamp(dot(pa, ba)
                            / max(dot(ba, ba), 1e-9), 0.0, 1.0);
            dmin = min(dmin, length(pa - ba * h));
        }
    }
    edgeDist = dmin;
    return (mod(cross_, 2.0) > 0.5) ? 1.0 : 0.0;
}

void main() {
    // bake region: x in [-SPR_W/2, SPR_W/2], y in [0, SPR_H]
    vec2 cc = vec2((v_uv.x - 0.5) * SPR_W, v_uv.y * SPR_H);
    float d;
    float ins = polyFill(cc, d);
    float sd = (ins > 0.5) ? d : -d;
    float a = smoothstep(-EDGE_AA * 4.0, EDGE_AA * 4.0, sd);
    frag = vec4(1.0, 1.0, 1.0, a);
}
"""


def _pad_poly(points):
    """Pad the outline to CP_N entries with the far-away pad point.
    Returns a sequence of (x, y) ROWS, the format moderngl expects
    for a vec2[] uniform upload."""
    pts = [tuple(map(float, p)) for p in points]
    while len(pts) < CP_N:
        pts.append(PAD_PT)
    return tuple(pts)


class VectorCloudsScene(Scene):
    scene_id = "vectorclouds"
    display_name = "Vector Clouds"
    default_params = (1.0, 0.58, 0.5, 1.0)
    OPTS = OPTS
    ACTIONS = ACTIONS
    interactive = True
    FRAG_SRC = FRAG_SRC

    def __init__(self):
        super().__init__()
        self.shift = 0.0
        self._sprite_tex = None
        self._last_pts = None      # skip redundant uploads

    # ---- action: re-roll the 3-tone family ----
    def action_recolor(self, app):
        self.shift = random.choice(SCHEME_OFFSETS + [random.random()])

    def action_slot_label(self, slot):
        if slot == 1:
            return "RECOLOR: family hue %.2f" % self.shift
        return "-"

    # ---- polygon assembly (shared by upload and bake) ----
    def _poly_points(self, mode, data):
        pts = list(OUTLINE)
        if mode == 1 and data is not None:
            # CPU GEOMETRY: gentle audio lift on top points only
            bp = pow(max(data.get("beat", 0.0), 0.0), 1.5)
            rms = data.get("rms", 0.0)
            pulse = data.get("_pulse", 0.0)
            amp = CPU_LIFT * pulse * (0.6 * bp + 0.4 * rms)
            out = []
            for (x, y) in pts:
                if y > 0.12:
                    env = max(0.0, 1.0
                              - pow(abs(x) / 1.06, CPU_LIFT_BAND))
                    wob = 0.6 + 0.4 * math.sin(x * 9.0 + y * 5.0)
                    out.append((x, y + amp * env * wob))
                else:
                    out.append((x, y))   # bottom edge: untouched
            pts = out
        return _pad_poly(pts)

    # ---- method C: bake the sprite once ----
    def program(self, ctx):
        prog = super().program(ctx)
        if self._sprite_tex is None:
            try:
                self._bake_sprite(ctx)
            except Exception:
                self._sprite_tex = False   # fallback: polygon path
        return prog

    def _bake_sprite(self, ctx):
        tex = ctx.texture(SPR_RES, 4)
        tex.filter = (moderngl.LINEAR, moderngl.LINEAR)
        tex.repeat_x = False
        tex.repeat_y = False
        fbo = ctx.framebuffer(color_attachments=[tex])
        bprog = ctx.program(vertex_shader=VERT_SRC,
                            fragment_shader=BAKE_SRC)
        verts = (-1.0, -1.0, 1.0, -1.0, -1.0, 1.0,
                 1.0, -1.0, 1.0, 1.0, -1.0, 1.0)
        buf = ctx.buffer(struct.pack("%df" % len(verts), *verts))
        vao = ctx.vertex_array(bprog, [(buf, "2f", "in_pos")])
        bprog["u_poly"].value = _pad_poly(OUTLINE)
        fbo.use()
        fbo.viewport = (0, 0, SPR_RES[0], SPR_RES[1])
        fbo.clear(0.0, 0.0, 0.0, 0.0)
        vao.render()
        ctx.screen.use()
        self._sprite_tex = tex

    def bind_uniforms(self, prog, app, vals, data, now):
        super().bind_uniforms(prog, app, vals, data, now)
        mode = int(round(app.mode_value(0))) % 3
        self._set(prog, "u_shift", self.shift)
        self._set(prog, "u_mode", float(mode))
        self._set(prog, "u_pulse", app.mode_value(2))
        self._set(prog, "u_sway", app.mode_value(3))
        self._set(prog, "u_stars", app.mode_value(4))
        self._set(prog, "u_accent", app.mode_value(5))
        # polygon upload: sequence of (x, y) rows. Static for 0/2
        # (skip re-upload when unchanged), animated for 1.
        if data is not None:
            data["_pulse"] = app.mode_value(2)
        pts = self._poly_points(mode, data)
        if pts != self._last_pts:
            self._set(prog, "u_poly", pts)
            self._last_pts = pts
        if mode == 2 and self._sprite_tex:
            self._sprite_tex.use(0)
