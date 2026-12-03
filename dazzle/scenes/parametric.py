# dazzle/scenes/parametric.py
# 25: PARAMETRIC BEATS — a celebration of parametric curves:
# lemniscate, roses (even/odd petals), Archimedean spiral, the
# classic heart, the butterfly curve, cardioid, astroid and
# deltoid. Bright candy-gradient line art on black.
#
# RENDER MODES:
#   TRACE — 8 copies spread across the WHOLE screen at various
#           depths, fully drawn, bouncing/drifting; each copy is
#           periodically REPLACED by a freshly-rolled one that
#           fades in while the old fades out (gentle, unhurried).
#   DRAW  — copies are BORN on a long stagger (~30s for the first
#           wave), draw over ~12s, then STAY on screen and slowly
#           fade out over ~25s before their slot rolls a new copy.
#   SPIRO — starts EMPTY: one live drawing at center, completed
#           laps snapshot into drifting ghosts.
#   SKETCH— DRAW with hand jitter.
#
# CALMER RESPONSE: audio coupling gains are trimmed and the frame
# is capped lower — background no longer flashes hard on beats.
# LINES ARE ADDITIVE and colored continuously along the curve.
# SPACE (clear canvas) resets everything via scene.on_clear().
#
# CONTROLS:
#   Q RENDER  W RECOLOR (action)  E SHAPE  R FILL  T EDGE  Y HUE
#
# NOTE: OPTS is index-aligned to the MODE_KEYS letters (Q=0 W=1 E=2
# R=3 T=4 Y=5). W is claimed by ACTIONS, so slot 1 is a placeholder.
import math
import random

import pyglet
from pyglet.window import key as K

from .base import Scene, COMMON_GLSL, INTERACT_UNIFORMS

TAU = math.tau

# --- Q RENDER variant sentinels ---
RENDER_TRACE = 0.0
RENDER_DRAW = 1.0
RENDER_SPIRO = 2.0
RENDER_SKETCH = 3.0
VIEW_SCALE = 0.85

# --- E SHAPE family sentinels ---
SH_LEMNISCATE = 0.0
SH_ROSE_EVEN = 1.0
SH_ROSE_ODD = 2.0
SH_SPIRAL = 3.0
SH_HEART = 4.0
SH_BUTTERFLY = 5.0
SH_CARDIOID = 6.0
SH_ASTROID = 7.0
SH_DELTOID = 8.0
SH_AUTO = 10.0

NUM_FAMS = 9
FAM_FIT = (1.00, 1.00, 1.00, 1.00, 1.00, 0.85, 0.95, 1.00, 1.00)
OPEN_FAMS = (3, 5)       # spiral, butterfly: no closing segment

# --- Y HUE palettes ---
HUE_CANDY = 0.0
HUE_SUNSET = 1.0
HUE_RAINBOW = 2.0
HUE_ICE = 3.0
HUE_NEON = 4.0
HUE_EMBER = 5.0

# --- curve sampling ---
MAX_SEGMENTS = 192
MAX_GHOSTS = 3
MAX_ECHOES = 3
MAX_COPIES = 8           # swimmers + ghosts + echoes, shader bound

# --- spirograph ghosts ---
GHOST_FADE = 0.55
SPIRO_ROT_STEP = 0.35
SPIRO_PULSE = 0.05
SPIRO_LAPS = 8.0         # completed laps before the ghost gallery
MORPH_AMP = 0.035
MORPH_RATE_X = 0.55
MORPH_RATE_Y = 0.40

# --- swimmer lifecycle (DRAW) ---
DRAW_DURATION = 12.0     # seconds a swimmer takes to draw
DRAW_STAGGER_SPREAD = 26.0   # births spread over this window
DRAW_HOLD = 12.0         # stay fully-visible after finishing
DRAW_FADE = 25.0         # then fade out over this long
DRAW_REBIRTH_DELAY = 6.0 # dark gap before the slot re-rolls

# --- swimmer lifecycle (TRACE: steady state w/ replacement) ---
TRACE_FADE = 10.0        # old copy fades out this long
TRACE_FADEIN = 8.0       # replacement fades in this long
TRACE_REPLACE_EVERY = 7.0  # average seconds between replacements

# --- swimmer swarm (spread across screen, bouncing) ---
SWARM_N = 8
SWIM_SCL_MIN = 0.28
SWIM_SCL_MAX = 0.80
SWIM_VEL_MIN = 0.020
SWIM_VEL_MAX = 0.070
SWIM_BOUND_X = 0.72      # usable half-width of the screen
SWIM_BOUND_Y = 0.44      # usable half-height
SWIM_BOUND_SCL = 0.30    # bound shrinks with copy size
SWIM_ROT_DRIFT = 0.20
DEPTH_DIM_MIN = 0.35

# --- beat echoes ---
ECHO_LIFE = 1.6
EPOCH_COOL = 0.45
ECHO_THRESHOLD = 0.55
ECHO_POP = 0.10
ECHO_ALPHA = 0.55
ECHO_JITTER = 0.30

# --- audio coupling (CALMED DOWN) ---
BASS_BREATHE = 0.10
BEAT_KICK = 0.05
TREBLE_HOT = 0.7
MID_GLOW = 1.2
PULSE_GAIN = 0.03
FILL_BASS = 1.0
FILL_BEAT = 0.7
SPIN_CALM = 0.05
FILL_IN_GAIN = 0.70
FILL_OUT_GAIN = 0.25

# --- drawing ---
EDGE_CORE = 0.004
EDGE_GLOW = 0.020
FILL_FALLOFF = 7.0

# --- white-hot tip (softened) ---
TIP_WINDOW = 0.05
TIP_GAIN = 0.85
TIP_CRACKLE_RATE = 14.0

# --- sketch feel ---
SKETCH_JITTER = 0.010

# --- shape math ---
ROSE_EVEN_N = 4.0
ROSE_ODD_N = 5.0
SPIRAL_TURNS = 3.0
SPIRAL_RMAX = 0.62
BFLY_TURNS = 2.0
BFLY_SCALE = 0.16
CARD_SCALE = 0.30
CARD_YOFF = 0.26
AST_SCALE = 0.60
DEL_SCALE = 0.62
LEMN_SCALE = 0.62
HEART_SCALE = 0.62
HEART_Y_CENTER = 6.0

DETUNE_MAX = 0.35

# --- backdrop (much gentler) ---
BG_PULSE_BASE = 0.004
BG_PULSE_BEAT = 0.015
BG_FBM_SCALE = 2.0
BG_TINT_GAIN = 0.35

# --- tone ---
SHOULDER_GAIN = 0.60
CAP_VALUE = 0.80         # brightness ceiling lowered

OPTS = [
    {"name": "RENDER",
     "labels": ["TRACE", "DRAW", "SPIRO", "SKETCH"],
     "values": [RENDER_TRACE, RENDER_DRAW, RENDER_SPIRO,
                RENDER_SKETCH]},                            # slot 0 (Q)
    {"name": "-", "labels": ["-"], "values": [0.0]},         # slot 1 (W action)
    {"name": "SHAPE",
     "labels": ["LEMNI", "ROSE-8", "ROSE-5", "SPIRAL", "HEART",
                "BUTTERFLY", "CARDIOID", "ASTROID", "DELTOID",
                "AUTO"],
     "values": [SH_LEMNISCATE, SH_ROSE_EVEN, SH_ROSE_ODD,
                SH_SPIRAL, SH_HEART, SH_BUTTERFLY, SH_CARDIOID,
                SH_ASTROID, SH_DELTOID, SH_AUTO]},           # slot 2 (E)
    {"name": "FILL",
     "labels": ["OFF", "HAZE", "GLOW", "BLAZE"],
     "values": [0.0, 0.45, 0.8, 1.2]},                       # slot 3 (R)
    {"name": "EDGE",
     "labels": ["FINE", "NORMAL", "BOLD", "FAT"],
     "values": [0.6, 1.0, 1.6, 2.4]},                        # slot 4 (T)
    {"name": "HUE",
     "labels": ["CANDY", "SUNSET", "RAINBOW", "ICE",
                "NEON", "EMBER"],
     "values": [HUE_CANDY, HUE_SUNSET, HUE_RAINBOW, HUE_ICE,
                HUE_NEON, HUE_EMBER]},                       # slot 5 (Y)
]

ACTIONS = {K.W: "action_recolor"}

_GLSL_DEFS = """
#define RENDER_TRACE  %.1f
#define RENDER_DRAW   %.1f
#define RENDER_SPIRO  %.1f
#define RENDER_SKETCH %.1f
#define MAX_SEGMENTS  %d
#define GHOST_FADE    %.4f
#define SPIN_CALM     %.4f
#define TREBLE_HOT    %.4f
#define MID_GLOW      %.4f
#define PULSE_GAIN    %.4f
#define FILL_IN_GAIN  %.4f
#define FILL_OUT_GAIN %.4f
#define FILL_BASS     %.4f
#define FILL_BEAT     %.4f
#define EDGE_CORE     %.5f
#define EDGE_GLOW     %.5f
#define FILL_FALLOFF  %.4f
#define TIP_WINDOW    %.4f
#define TIP_GAIN      %.4f
#define TIP_CRACKLE_RATE %.2f
#define BG_PULSE_BASE %.4f
#define BG_PULSE_BEAT %.4f
#define BG_FBM_SCALE  %.4f
#define BG_TINT_GAIN  %.4f
#define SHOULDER_GAIN %.4f
#define CAP_VALUE     %.4f
""" % (RENDER_TRACE, RENDER_DRAW, RENDER_SPIRO, RENDER_SKETCH,
       MAX_SEGMENTS, GHOST_FADE,
       SPIN_CALM, TREBLE_HOT, MID_GLOW, PULSE_GAIN,
       FILL_IN_GAIN, FILL_OUT_GAIN, FILL_BASS, FILL_BEAT,
       EDGE_CORE, EDGE_GLOW, FILL_FALLOFF,
       TIP_WINDOW, TIP_GAIN, TIP_CRACKLE_RATE,
       BG_PULSE_BASE, BG_PULSE_BEAT, BG_FBM_SCALE, BG_TINT_GAIN,
       SHOULDER_GAIN, CAP_VALUE)

FRAG_SRC = """
#version 330
""" + COMMON_GLSL + _GLSL_DEFS + INTERACT_UNIFORMS + """
uniform float u_hueShift;
uniform float u_render;      // TRACE / DRAW / SPIRO / SKETCH
uniform float u_fill;
uniform float u_edge;
uniform float u_huemode;
uniform float u_nl;          // active copy count (1..8)
uniform float u_closed;      // 1.0 = close last->first
uniform float u_pts[384];    // shared polyline: x0,y0,x1,y1,...
uniform float u_cAng[8];     // per-copy rotation (rad)
uniform float u_cScl[8];     // per-copy scale
uniform vec2  u_cOff[8];     // per-copy position offset
uniform float u_cProg[8];    // per-copy draw progress 0..1
uniform float u_cAlpha[8];   // per-copy brightness
uniform float u_cPulse[8];   // per-copy audio-react gain (by age)
uniform float u_curveR;      // max curve radius in uv (CPU-measured)
in  vec2 v_uv;
out vec4 frag;

vec3 palAnchors(float u, int set) {
    u = fract(u);
    float s = u * 4.0;
    vec3 a0, a1, a2, a3;
    if (set == 0) {          // CANDY
        a0 = vec3(1.0, 0.30, 0.65);
        a1 = vec3(1.0, 0.62, 0.18);
        a2 = vec3(0.15, 0.95, 0.75);
        a3 = vec3(1.0, 0.95, 0.40);
    } else if (set == 1) {   // SUNSET
        a0 = vec3(1.0, 0.20, 0.75);
        a1 = vec3(1.0, 0.45, 0.25);
        a2 = vec3(0.55, 0.20, 0.95);
        a3 = vec3(1.0, 0.85, 0.30);
    } else if (set == 2) {   // ICE
        a0 = vec3(0.20, 0.95, 1.0);
        a1 = vec3(0.95, 0.99, 1.0);
        a2 = vec3(0.25, 0.45, 1.0);
        a3 = vec3(0.55, 1.0, 0.90);
    } else if (set == 3) {   // NEON
        a0 = vec3(0.10, 1.0, 0.45);
        a1 = vec3(1.0, 0.10, 0.60);
        a2 = vec3(0.15, 0.75, 1.0);
        a3 = vec3(1.0, 1.0, 0.25);
    } else {                 // EMBER
        a0 = vec3(0.55, 0.05, 0.02);
        a1 = vec3(1.0, 0.35, 0.05);
        a2 = vec3(1.0, 0.80, 0.15);
        a3 = vec3(1.0, 0.97, 0.85);
    }
    vec3 c = mix(a0, a1, clamp(s, 0.0, 1.0));
    c = mix(c, a2, clamp(s - 1.0, 0.0, 1.0));
    c = mix(c, a3, clamp(s - 2.0, 0.0, 1.0));
    c = mix(c, a0, clamp(s - 3.0, 0.0, 1.0));   // cyclic wrap: seamless
    return c;
}

vec3 palette(float u) {
    if (u_huemode < 0.5) return palAnchors(u, 0);
    if (u_huemode < 1.5) return palAnchors(u, 1);
    if (u_huemode < 2.5)
        return hsv(fract(u + u_hueShift + u_time * 0.03), 0.85, 1.0);
    if (u_huemode < 3.5) return palAnchors(u, 2);
    if (u_huemode < 4.5) return palAnchors(u, 3);
    return palAnchors(u, 4);
}

vec2 segDist(vec2 a, vec2 b, vec2 p) {
    vec2 ab = b - a;
    float h = clamp(dot(p - a, ab) / max(dot(ab, ab), 1e-8),
                    0.0, 1.0);
    return p - (a + ab * h);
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
    float treb = c3 + c4;
    float bp = pow(u_beat, 1.5);

    float hueA = u_s[1];

    float bgv = BG_PULSE_BASE + BG_PULSE_BEAT * bp
              + BG_TINT_GAIN * 0.008 * c1;
    vec2 nb = uv * BG_FBM_SCALE + vec2(t * 0.05, -t * 0.03);
    float bgN = fbm(vec3(nb, t * 0.15));
    vec3 col = palette(0.55 + 0.1 * bgN) * (bgv * (0.3 + 0.7 * bgN));

    float spin = t * SPIN_CALM;
    float ca = cos(spin), sa = sin(spin);
    vec2 ruv = mat2(ca, -sa, sa, ca) * uv;

    bool spiroMode = (u_render > 1.5 && u_render < 2.5);
    int nl = int(u_nl + 0.5);

    float dmin = 1e9;
    float dtip = 1e9;   // white-tip distance (live drawing), outer decl
    float cd[8];
    int liveIdx = -1;

    // ---- pass 1: per-copy distance ----
    for (int L = 0; L < 8; L++) {
        if (L >= nl) { cd[L] = 1e9; continue; }
        // bounding reject: pixel outside this copy's disc — skip the
        // whole 192-segment walk (0.45 margin covers the fill halo)
        if (length(ruv - u_cOff[L]) > u_curveR * u_cScl[L]
                * (1.0 + PULSE_GAIN * bp * u_cPulse[L]) + 0.45) {
            cd[L] = 1e9; continue;
        }
        float ang = u_cAng[L];
        float scl = u_cScl[L] * (1.0 + PULSE_GAIN * bp * u_cPulse[L]);
        vec2 off = u_cOff[L];
        float prog = u_cProg[L];
        float cg = cos(ang), sg = sin(ang);

        vec2 prev = vec2(0.0);
        vec2 first = vec2(0.0);
        bool havePrev = false;
        float dgmin = 1e9;
        bool isLive = (u_cAlpha[L] > 0.99 && prog < 0.999);
        if (isLive && liveIdx < 0) liveIdx = L;

        for (int i = 0; i < MAX_SEGMENTS; i++) {
            float pp = (float(i) + 0.5) / float(MAX_SEGMENTS);
            if (pp > prog) { havePrev = false; continue; }
            vec2 pt = vec2(u_pts[i * 2], u_pts[i * 2 + 1]) * scl;
            pt = mat2(cg, -sg, sg, cg) * pt + off;
            if (havePrev) {
                float dseg = length(segDist(prev, pt, ruv));
                if (false) {   // tip lives in the outline pass
                    if (dseg < dtip) dtip = dseg;
                }
                if (dseg < dgmin) dgmin = dseg;
            } else {
                first = pt;
            }
            prev = pt;
            havePrev = true;
        }
        if (u_closed > 0.5 && havePrev) {
            float dseg = length(segDist(prev, first, ruv));
            if (dseg < dgmin) dgmin = dseg;
        }

        cd[L] = dgmin;
        if (dgmin < dmin) dmin = dgmin;
    }

    // ---- interior glow: smooth distance falloff ----
    float rimGlow = exp(-dmin * FILL_FALLOFF);
    vec3 fillC = palette(fract(hueA * 0.3 + 0.12));
    float kiss = rimGlow * (0.10 + 0.20 * c0)
               * (0.55 + FILL_BEAT * bp) * u_fill;
    col = mix(col, fillC, clamp(kiss, 0.0, 0.3));
    float anyComplete = 0.0;
    for (int L = 0; L < 8; L++) {
        if (L < nl && u_cProg[L] >= 0.999) anyComplete = 1.0;
    }
    float fillAmt = anyComplete * rimGlow
        * mix(FILL_OUT_GAIN, FILL_IN_GAIN, smoothstep(0.06, 0.0, dmin))
        * (0.25 + FILL_BASS * c0)
        * (0.55 + FILL_BEAT * bp) * u_fill;
    col += fillC * fillAmt * 0.5;

    // ---- outlines: ADDITIVE per-segment painting ----
    float midBoost = spiroMode ? (1.0 + MID_GLOW * c2) : 1.0;
    // (dtip declared near dmin above)
    float wq = EDGE_CORE * u_edge;
    float gq = EDGE_GLOW * u_edge;
    float hot = (0.55 + TREBLE_HOT * treb) * (0.7 + u_s[3]);

    for (int L = 0; L < 8; L++) {
        if (L >= nl) break;
        // bounding reject (same disc test as pass 1)
        if (length(ruv - u_cOff[L]) > u_curveR * u_cScl[L]
                * (1.0 + PULSE_GAIN * bp * u_cPulse[L]) + 0.25) continue;
        float alpha = u_cAlpha[L];
        if (alpha < 0.01) continue;
        float ang = u_cAng[L];
        float scl = u_cScl[L] * (1.0 + PULSE_GAIN * bp * u_cPulse[L]);
        vec2 off = u_cOff[L];
        float prog = u_cProg[L];
        float cg = cos(ang), sg = sin(ang);

        vec2 prev = vec2(0.0);
        vec2 first = vec2(0.0);
        bool havePrev = false;

        for (int i = 0; i < MAX_SEGMENTS; i++) {
            float pp = (float(i) + 0.5) / float(MAX_SEGMENTS);
            if (pp > prog) { havePrev = false; continue; }
            vec2 pt = vec2(u_pts[i * 2], u_pts[i * 2 + 1]) * scl;
            pt = mat2(cg, -sg, sg, cg) * pt + off;
            float hu = fract(pp + float(L) * 0.13
                             + u_hueShift + hueA * 0.3);
            if (havePrev) {
                float dseg = length(segDist(prev, pt, ruv));
                if (L == liveIdx && pp > prog - TIP_WINDOW
                        && dseg < dtip) dtip = dseg;   // outline-pass tip
                float core = exp(-dseg * dseg / (wq * wq));
                float skirt = exp(-dseg / gq) * 0.5;
                float gain = (core + skirt * 0.6)
                           * hot * alpha * midBoost;
                col += palette(hu) * gain;
            } else {
                first = pt;
            }
            prev = pt;
            havePrev = true;
        }
        if (u_closed > 0.5 && havePrev) {
            float dseg = length(segDist(prev, first, ruv));
            float core = exp(-dseg * dseg / (wq * wq));
            float skirt = exp(-dseg / gq) * 0.5;
            float hu = fract(1.0 + float(L) * 0.13
                             + u_hueShift + hueA * 0.3);
            col += palette(hu) * (core + skirt * 0.6)
                 * hot * alpha * midBoost;
        }
    }

    // ---- white-hot crackling tip on the live drawing ----
    if (liveIdx >= 0 && dtip < 1e8) {
        // tip loop body: dtip now comes from the outline pass above
        // dtip: from outline pass; walk removed
        float ang = u_cAng[liveIdx];        // live-copy angle (restored)
        float scl = u_cScl[liveIdx] * (1.0 + PULSE_GAIN * bp * u_cPulse[liveIdx]);
                                       // walk removed (was u_cPulse term)
        vec2 off = u_cOff[liveIdx];
        float prog = u_cProg[liveIdx];
        float cg = cos(ang), sg = sin(ang);
        vec2 prev2 = vec2(0.0);
        bool have2 = false;
        for (int i = 0; i < MAX_SEGMENTS; i++) {
            float pp = (float(i) + 0.5) / float(MAX_SEGMENTS);
            if (pp > prog) { have2 = false; continue; }
            vec2 pt = vec2(u_pts[i * 2], u_pts[i * 2 + 1]) * scl;
            pt = mat2(cg, -sg, sg, cg) * pt + off;
            if (false) {   // tip measurement moved to outline pass
                float dseg = length(segDist(prev2, pt, ruv));
                if (dseg < dtip) dtip = dseg;
            }
            prev2 = pt;
            have2 = true;
        }
        float twq = wq * 1.6;
        float spark = noise(vec3(ruv * 40.0, t * TIP_CRACKLE_RATE));
        float crackle = 0.55 + 0.9 * spark;
        float white = exp(-dtip * dtip / (twq * twq))
                    * crackle * TIP_GAIN * (0.5 + treb);
        col += vec3(white);
    }

    col = col / (1.0 + SHOULDER_GAIN
                 * max(max(col.r, col.g), col.b));
    frag = vec4(clamp(col, vec3(0.0), vec3(CAP_VALUE)), 1.0);
}
"""

# ------------------------------------------------------------------
# CPU-side curve evaluation (once per frame, not per pixel)
# ------------------------------------------------------------------

def _detune(k, wseed):
    h = math.sin(k * 3.1 * 127.1 + wseed * 311.7) * 43758.5453
    return (h - math.floor(h) - 0.5) * 2.0 * DETUNE_MAX

def _shape_point(fam, p, wseed):
    if fam < 0.5:
        th = TAU * p
        den = 1.0 + math.sin(th) ** 2
        return (math.cos(th) * LEMN_SCALE / den,
                math.sin(th) * math.cos(th) * LEMN_SCALE / den)
    if fam < 1.5:
        th = TAU * p
        r = math.cos(ROSE_EVEN_N * th + _detune(1.0, wseed))
        return (math.cos(th) * 0.62 * r, math.sin(th) * 0.62 * r)
    if fam < 2.5:
        th = math.pi * p
        r = math.cos(ROSE_ODD_N * th + _detune(2.0, wseed))
        return (math.cos(th) * 0.66 * r, math.sin(th) * 0.66 * r)
    if fam < 3.5:
        th = TAU * SPIRAL_TURNS * p
        r = SPIRAL_RMAX * p
        return (math.cos(th) * r, math.sin(th) * r)
    if fam < 4.5:
        # classic heart: x = 16 sin^3 t,
        # y = 13 cos t - 5 cos 2t - 2 cos 3t - cos 4t
        tt = TAU * p
        x = 16.0 * math.sin(tt) ** 3
        y = (13.0 * math.cos(tt)
             - 5.0 * math.cos(2.0 * tt)
             - 2.0 * math.cos(3.0 * tt)
             - math.cos(4.0 * tt))
        s = HEART_SCALE / 17.0
        return (x * s, (y + HEART_Y_CENTER) * s)
    if fam < 5.5:
        th = TAU * BFLY_TURNS * p
        r = (math.exp(math.sin(th)) - 2.0 * math.cos(4.0 * th)
             + math.sin((2.0 * th - math.pi) / 24.0) ** 5)
        return (math.cos(th) * r * BFLY_SCALE,
                math.sin(th) * r * BFLY_SCALE + 0.10)
    if fam < 6.5:
        th = TAU * p
        r = CARD_SCALE * (1.0 - math.sin(th))
        return (math.cos(th) * r,
                math.sin(th) * r + CARD_YOFF)
    if fam < 7.5:
        th = TAU * p
        cx, sy = math.cos(th), math.sin(th)
        return (cx * cx * cx * AST_SCALE, sy * sy * sy * AST_SCALE)
    th = TAU * p
    s = DEL_SCALE / 3.0
    return ((2.0 * math.cos(th) + math.cos(2.0 * th)) * s,
            (2.0 * math.sin(th) - math.sin(2.0 * th)) * s)


class ParametricScene(Scene):
    scene_id = "parametric"
    display_name = "Parametric Beats"
    default_params = (1.0, 0.45, 0.5, 1.0)
    OPTS = OPTS
    ACTIONS = ACTIONS
    interactive = True
    FRAG_SRC = FRAG_SRC

    def __init__(self):
        super().__init__()
        self.hue_shift = 0.0
        self.wseed = random.random()
        self.autofam = SH_LEMNISCATE
        self._pts = [0.0] * (MAX_SEGMENTS * 2)
        self._c_ang = [0.0] * MAX_COPIES
        self._c_scl = [1.0] * MAX_COPIES
        self._c_offx = [0.0] * MAX_COPIES
        self._c_offy = [0.0] * MAX_COPIES
        self._c_prog = [1.0] * MAX_COPIES
        self._c_alpha = [1.0] * MAX_COPIES
        self._c_pulse = [1.0] * MAX_COPIES
        self._nl = 1
        self._beat = 0.0
        self._prev_beat = 0.0
        self._last_echo = -10.0
        self._draw_t0 = None
        self._last_fam = None
        # swimmer swarm: full lifecycle per slot (birth/hold/fade/rebirth)
        self._swim = []
        self._next_replace = 0.0
        # spiro ghosts
        self._ghost_scl = []
        self._ghost_ang = []
        self._lap_count = 0
        self._snap_ang = 0.0
        self._snap_rscl = 1.0
        self._echoes = []
        self._curve_r = 0.7   # curve bounding radius, remeasured/frame
        self._init_swarm()
        self._last_now = 0.0

    def action_recolor(self, app):
        self.hue_shift = random.random()
        self.wseed = random.random()
        self.autofam = float(random.randint(0, NUM_FAMS - 1))

    def action_slot_label(self, slot):
        return "RECOLOR" if slot == 1 else "-"

    def on_clear(self):
        self._draw_t0 = None
        self._last_fam = None
        self._init_swarm()
        self._echoes = []
        self._ghost_scl = []
        self._ghost_ang = []
        self._lap_count = 0
        self._snap_ang = 0.0
        self._last_echo = -10.0
        self._next_replace = 0.0

    # ---- swimmer lifecycle ------------------------------------------
    def _roll_slot(self, birth):
        """Fresh swimmer: geometry + lifecycle clock. Random spread
        across the WHOLE screen (x in [-0.72, 0.72], y in [-0.44,
        0.44]), any depth."""
        scl = SWIM_SCL_MIN + (SWIM_SCL_MAX - SWIM_SCL_MIN) \
            * random.random() ** 1.3
        speed = random.uniform(SWIM_VEL_MIN, SWIM_VEL_MAX)
        va = random.uniform(0, TAU)
        return {
            "scl": scl,
            "x": random.uniform(-SWIM_BOUND_X, SWIM_BOUND_X),
            "y": random.uniform(-SWIM_BOUND_Y, SWIM_BOUND_Y),
            "vx": math.cos(va) * speed,
            "vy": math.sin(va) * speed,
            "ang": random.uniform(-math.pi, math.pi),
            "va": random.uniform(-SWIM_ROT_DRIFT, SWIM_ROT_DRIFT),
            "birth": birth,               # scene-relative birth time
            "draw_dur": DRAW_DURATION * random.uniform(0.8, 1.3),
            "hold": DRAW_HOLD * random.uniform(0.7, 1.3),
            "fade": DRAW_FADE * random.uniform(0.8, 1.2),
            "rebirth": DRAW_REBIRTH_DELAY,
        }

    def _init_swarm(self):
        """Initial births staggered so the first wave completes
        roughly over ~30s (births spread + draw times)."""
        self._swim = []
        base = 0.0
        for i in range(SWARM_N):
            if i == 0:
                b = base
            else:
                base += DRAW_STAGGER_SPREAD / (SWARM_N - 1.0) \
                    * random.uniform(0.6, 1.4)
                b = base
            self._swim.append(self._roll_slot(b))

    def _swim_age(self, s, now):
        """Age of this swimmer since birth; negative = unborn."""
        return now - s["birth"]

    # ---- per-frame CPU build ---------------------------------------
    def update_cpu(self, app, vals, dt, now):
        render = float(app.mode_value(0))
        spiro = abs(render - RENDER_SPIRO) < 0.25
        sketch = abs(render - RENDER_SKETCH) < 0.25
        gated = spiro or abs(render - RENDER_DRAW) < 0.25 or sketch

        fam = float(app.mode_value(2))
        if fam >= SH_AUTO - 0.25:
            fam = self.autofam
        fam = min(int(fam + 0.5), NUM_FAMS - 1)
        if fam != self._last_fam:
            self._last_fam = fam
            self._draw_t0 = now
            self._ghost_scl = []
            self._ghost_ang = []
            self._lap_count = 0

        if self._draw_t0 is None:
            self._draw_t0 = now
        t_scene = now - self._draw_t0    # scene-relative timeline

        c0 = app.channel_levels[0] * app.channel_amounts[0]
        bp = self._beat ** 1.5
        R = (1.0 + BASS_BREATHE * c0 + BEAT_KICK * bp) \
            * FAM_FIT[fam] * VIEW_SCALE

        # ---- swim: bounce inside the FULL screen ----
        for s in self._swim:
            bound_x = max(SWIM_BOUND_X - s["scl"] * SWIM_BOUND_SCL, 0.20)
            bound_y = max(SWIM_BOUND_Y - s["scl"] * SWIM_BOUND_SCL, 0.14)
            s["x"] += s["vx"] * dt
            s["y"] += s["vy"] * dt
            if s["x"] > bound_x:
                s["x"] = bound_x; s["vx"] = -abs(s["vx"])
            elif s["x"] < -bound_x:
                s["x"] = -bound_x; s["vx"] = abs(s["vx"])
            if s["y"] > bound_y:
                s["y"] = bound_y; s["vy"] = -abs(s["vy"])
            elif s["y"] < -bound_y:
                s["y"] = -bound_y; s["vy"] = abs(s["vy"])
            s["ang"] += s["va"] * dt

        # ---- beat echo spawning ----
        if (self._beat > ECHO_THRESHOLD
                and self._beat >= self._prev_beat
                and now - self._last_echo > EPOCH_COOL
                and len(self._echoes) < MAX_ECHOES):
            self._echoes.append({
                "age": 0.0,
                "scl": R * (1.0 + ECHO_POP) * random.uniform(0.5, 1.0),
                "ang": random.uniform(-math.pi, math.pi),
                "ox": random.uniform(-ECHO_JITTER, ECHO_JITTER),
                "oy": random.uniform(-ECHO_JITTER, ECHO_JITTER),
            })
            self._last_echo = now
        self._prev_beat = self._beat
        alive = []
        for e in self._echoes:
            e["age"] += dt
            if e["age"] < ECHO_LIFE:
                alive.append(e)
        self._echoes = alive

        # ---- spiro ghosts: starts empty, snapshot per lap ----
        draw_elapsed = now - self._draw_t0
        lap = int(draw_elapsed / DRAW_DURATION)

        # ---- swimmer lifecycle per mode ----
        if not spiro:
            for s in self._swim:
                age = self._swim_age(s, t_scene)
                if age < 0.0:
                    # unborn yet: roll geometry ahead of birth so it's
                    # ready; invisible until its moment
                    continue
            # rebirth: fully-faded slots re-roll
            for i, s in enumerate(self._swim):
                age = self._swim_age(s, t_scene)
                total = s["draw_dur"] + s["hold"] + s["fade"]
                if age > total + s["rebirth"]:
                    self._swim[i] = self._roll_slot(t_scene)
            # TRACE: steady-state replacement — one slot at a time
            # fades out and a fresh one fades in, unhurried.
            if abs(render - RENDER_TRACE) < 0.25 \
                    and t_scene >= self._next_replace:
                # pick the oldest-most-faded slot to recycle
                oldest = max(range(len(self._swim)),
                             key=lambda i: self._swim_age(
                                 self._swim[i], t_scene))
                s = self._swim[oldest]
                # recast as a replacement: quick fade-out then rebirth
                total = s["draw_dur"] + s["hold"]
                s["hold"] = max(0.0, total - self._swim_age(s, t_scene))
                s["fade"] = TRACE_FADE
                s["rebirth"] = TRACE_FADEIN
                s["birth"] = t_scene    # restart its clock NOW
                self._next_replace = t_scene + TRACE_REPLACE_EVERY \
                    * random.uniform(0.7, 1.3)

        # ---- spiro lap bookkeeping ----
        if spiro and lap != self._lap_count:
            if self._lap_count >= SPIRO_LAPS:
                self._ghost_scl = []
                self._ghost_ang = []
                self._snap_ang = 0.0
            else:
                self._ghost_scl.append(self._snap_rscl)
                self._ghost_ang.append(self._snap_ang)
                del self._ghost_scl[:-MAX_GHOSTS]
                del self._ghost_ang[:-MAX_GHOSTS]
                self._snap_ang = (self._ghost_ang[-1] + SPIRO_ROT_STEP
                                  if self._ghost_ang else SPIRO_ROT_STEP)
            self._snap_rscl = R * (1.0 + SPIRO_PULSE * math.sin(now * 0.6))
            self._lap_count = lap

        # ---- shared geometry ----
        wob_x = math.sin(now * MORPH_RATE_X) * MORPH_AMP
        wob_y = math.sin(now * MORPH_RATE_Y) * MORPH_AMP
        for i in range(MAX_SEGMENTS):
            p = (i + 0.5) / MAX_SEGMENTS
            x, y = _shape_point(fam, p, self.wseed)
            ph = p * TAU
            x += wob_x * math.cos(ph)
            y += wob_y * math.sin(ph)
            if sketch:
                jn = SKETCH_JITTER * 2.0
                x += (random.random() - 0.5) * jn
                y += (random.random() - 0.5) * jn
            self._pts[i * 2] = x * R
            self._pts[i * 2 + 1] = y * R
        # bounding radius of the drawn curve (max point norm) plus the
        # widest edge glow margin — used by the shader's per-copy reject
        rmax = 0.0
        for i in range(MAX_SEGMENTS):
            x = self._pts[i * 2]
            y = self._pts[i * 2 + 1]
            rr = x * x + y * y
            if rr > rmax:
                rmax = rr
        self._curve_r = math.sqrt(rmax) + EDGE_GLOW * 6.0

        # ---- per-copy transforms: alpha/prog from lifecycle ----
        copies = []   # (scl_rel, ang, ox, oy, prog, alpha, pulse)
        if not spiro:
            draw_mode = abs(render - RENDER_DRAW) < 0.25 or sketch
            for s in self._swim:
                age = self._swim_age(s, t_scene)
                if age < 0.0:
                    continue                      # not born yet
                if gated:
                    prog = min(age / max(s["draw_dur"], 1e-6), 1.0)
                else:
                    prog = 1.0
                # alpha: fade in over first 20% of the draw, hold,
                # then fade out after hold period, then vanish
                fade_in = min(age / max(0.2 * s["draw_dur"], 1e-6), 1.0)
                fade_start = s["draw_dur"] + s["hold"]
                if age <= fade_start:
                    fade_out = 1.0
                else:
                    fade_out = 1.0 - (age - fade_start) / max(s["fade"], 1e-6)
                fade_out = max(fade_out, 0.0)
                alpha = fade_in * fade_out
                if alpha <= 0.01:
                    continue
                # depth: smaller = further = dimmer
                depth = (s["scl"] - SWIM_SCL_MIN) \
                    / max(SWIM_SCL_MAX - SWIM_SCL_MIN, 1e-6)
                depth_dim = DEPTH_DIM_MIN + (1.0 - DEPTH_DIM_MIN) * depth
                # TRACE in ungated mode is always fully drawn
                if not draw_mode:
                    alpha *= depth_dim
                else:
                    alpha *= 0.75 + 0.25 * depth_dim
                copies.append((s["scl"], s["ang"], s["x"], s["y"],
                               prog, alpha, 0.6))
        for gi in range(len(self._ghost_scl)) if spiro else []:
            gs = self._ghost_scl[gi]
            ga = self._ghost_ang[gi]
            gen = len(self._ghost_scl) - gi
            copies.append((gs / max(R, 1e-6), ga, 0.0, 0.0,
                           1.0, GHOST_FADE ** gen,
                           0.5 * GHOST_FADE ** (gen - 1)))
        for e in self._echoes:
            k = e["age"] / ECHO_LIFE
            fade = 1.0 - k
            copies.append((e["scl"] / max(R, 1e-6), e["ang"],
                           e["ox"], e["oy"], 1.0,
                           ECHO_ALPHA * fade * fade,
                           fade))
        # live drawing LAST: always on top
        if spiro:
            prog = min(draw_elapsed / DRAW_DURATION, 1.0) if gated else 1.0
            copies.append((1.0, self._snap_ang, 0.0, 0.0,
                           prog, 1.0, 1.0))
        else:
            copies.append((1.0, 0.0, 0.0, 0.0, 1.0, 1.0, 1.0))

        self._nl = min(len(copies), MAX_COPIES)
        for ci in range(MAX_COPIES):
            if ci < self._nl:
                scl, ang, ox, oy, pr, al, pu = copies[ci]
                self._c_scl[ci] = scl
                self._c_ang[ci] = ang
                self._c_offx[ci] = ox
                self._c_offy[ci] = oy
                self._c_prog[ci] = pr
                self._c_alpha[ci] = al
                self._c_pulse[ci] = pu
            else:
                self._c_prog[ci] = 0.0
                self._c_alpha[ci] = 0.0
                self._c_pulse[ci] = 0.0

    def bind_uniforms(self, prog, app, vals, data, now):
        super().bind_uniforms(prog, app, vals, data, now)
        try:
            self._beat = float(data.get("beat", 0.0))
        except (AttributeError, TypeError, KeyError):
            self._beat = 0.0
        fam = float(app.mode_value(2))
        if fam >= SH_AUTO - 0.25:
            fam = self.autofam
        fam_i = min(int(fam + 0.5), NUM_FAMS - 1)
        closed = 0.0 if fam_i in OPEN_FAMS else 1.0
        self._set(prog, "u_hueShift", self.hue_shift)
        self._set(prog, "u_curveR", self._curve_r)
        self._set(prog, "u_render", float(app.mode_value(0)))
        self._set(prog, "u_nl", float(self._nl))
        self._set(prog, "u_closed", closed)
        self._set(prog, "u_pts", tuple(self._pts))
        self._set(prog, "u_cAng", tuple(self._c_ang))
        self._set(prog, "u_cScl", tuple(self._c_scl))
        self._set(prog, "u_cOff",
                  tuple((self._c_offx[i], self._c_offy[i])
                        for i in range(MAX_COPIES)))
        self._set(prog, "u_cProg", tuple(self._c_prog))
        self._set(prog, "u_cAlpha", tuple(self._c_alpha))
        self._set(prog, "u_cPulse", tuple(self._c_pulse))
        self._set(prog, "u_fill", float(app.mode_value(3)))
        self._set(prog, "u_edge", float(app.mode_value(4)))
        self._set(prog, "u_huemode", float(app.mode_value(5)))
# TAIL-CLEANED
        self._set(prog, "u_huemode", float(app.mode_value(5)))
        self._set(prog, "u_huemode", float(app.mode_value(5)))
