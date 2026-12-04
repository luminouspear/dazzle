# dazzle user scene: SOLITAIRE v3 — kinetic-art cards, expanded:
# 192 upright cards with real ranks & suits, bounce impact bursts,
# scorch marks, drop shadows, light sheen sweep, audio-pumped trails,
# card-card collisions. R RESPONSE is now the music-physics master
# (bounce energy, per-band behaviour, beat-hop en masse, visual
# intensity); T ORIGINS adds WAVES / SIDEWALLS / EPICENTER launch
# mixes; Y TRAILS adds STREAK / RIBBONS / GHOST styles.
#
# CONTROLS:
#   Q SHAPE    — CARDS / DOTS / DIAMOND / HEART / CONFETTI / MIXED
#   W RECOLOR  — action: toggle trail color (white <-> gradient) and
#                cycle pip palettes ROYALS/NEON/JEWELS/CANDY/RAND
#   E TABLE    — FELT / DARK / VELOUR (sheen works on all three)
#   R RESPONSE — CHILL / NORMAL / HOT / WILD (music-physics master)
#   T ORIGINS  — CHAOS / UPHILL / WAVES / EPICENTER / SIDEWALLS /
#                GRID (wall of cards that pops apart and regenerates)
#                (walls reflect in every mode except CHAOS)
#   Y TRAILS   — FULL / FADE / SHORT / STREAK / RIBBONS / GHOST
#
# EFFICIENCY: all array uniforms upload via preallocated numpy buffers
# (direct moderngl path, tuple fallback only); per-frame Python churn
# removed; per-card colors packed CPU-side (register budget).
#
# User plugin: drop in <project root>/user_plugins/ (absolute imports).
import math
import random

import numpy as np
import pyglet
from pyglet.window import key as K

from dazzle.scenes.base import Scene, COMMON_GLSL, INTERACT_UNIFORMS

# ------------------------------------------------------------------
# NAMED CONSTANTS — tuning dials.
# ------------------------------------------------------------------

N_CARDS = 96            # cards alive at once (perf-tuned for smooth)
DEAL_RATE = 18.0
SPAWN_KEEP = 0.70

SPEED_MEAN = 1.05
SPEED_SPREAD = 0.55
GRAVITY = 1.25
REST_LO = 0.48
REST_HI = 0.85
FLOOR_Y = -0.44
CEIL_Y = 0.50
WALL_X = 0.98
EXIT_MARGIN = 1.08

SLIDE_VY = 0.14
SLIDE_FRICTION = 0.10
MAX_LIFE = 24.0

TRAIL_SAMPLE_S = 0.09
TRAIL_MAX_POINTS = 14
MAX_SEGS = 128          # downsized with the cast for smooth framerates

TURN_CHANCE = 0.010
TURN_STRENGTH = 0.45
KICK_CHANCE = 0.018
KICK_VY = 0.85
UPHILL_BIAS = 0.30
SPRINK_ANGLE = 2.4
MONSOON_TOP_FRAC = 0.45

SIM_STEP = 1.0 / 60.0

COLLIDE_R = 0.052
COLLIDE_ELAST = 0.75

# --- R RESPONSE v3: the music-physics master ---
RESP_HOP = 0.65         # beat rising-edge: fraction of grounded cards
                        # that hop back airborne, scaled by resp
HOP_MIN_REST = 0.55     # hop impulse as fraction of card's rest
RESP_BAND_DIFF = 0.30   # per-band bounce/hang-time differentiation
RESP_VISUAL = 0.45      # trail/ring/scorch intensity scaling

# --- T ORIGINS v3: wave/epicenter/sidewalls additions ---
WAVE_GROUP_S = 1.15     # wave launch burst duration
WAVE_QUIET_S = 0.9      # quiet gap between waves
EPICENTER_SPEED = 0.11  # epicenter wander speed (uv/s)
EPICENTER_R = 0.28      # launch radius around the epicenter
SIDE_SPAWN_BAND = 0.18  # vertical spread on the side walls

# --- T ORIGINS mode 5: GRID wall drain/regenerate cycle ---
GRID_POP_S = 0.26       # seconds between grid pops (wall drains in ~25s)
GRID_REGEN_HOLD = 2.0   # quiet pause after full drain before rebuild
GRID_POP_MIN_VY = 1.1   # pop impulse upward (velocity units)
GRID_POP_VX = 0.45      # sideways velocity range on pop

# --- Y TRAILS v3: STREAK / RIBBONS / GHOST additions ---
GHOST_ALPHA = 0.35      # ghost afterimage brightness
GHOST_STEP = 0.18       # seconds between ghost afterimages
GHOST_MAX = 6           # ghosts per card max (packed into seg array)

CARD_W = 0.045
CARD_H = 0.070
DOT_R = 0.028
CONF_W = 0.016
STAMP_PUMP = 0.30
EDGE_SOFT = 0.006
FACE_V = 0.80
LEAD_BRIGHT = 0.35
TRAIL_MIX = 0.55
TRAIL_PUMP = 1.2
HUE_SHIFT_LVL = 0.16
HUE_NORM_RESP = 1.6
PIP_BAND_DIM = 0.22
STAMP_PAD = 0.055
HEAD_PAD = 0.09

# --- ranks & suits ---
RANK_GW = 0.030
RANK_GH = 0.020
RANK_OX = 0.28
RANK_OY = 0.28
SUIT_R = 0.55
SUIT_INK = 0.85

# --- impact bursts ---
RING_LIFE = 0.9
N_RINGS = 12
RING_HIT_V = 0.30
RING_BASE = 0.45
RING_BAND_GAIN = 1.1
RING_MAX_R = 0.16

# --- scorch marks ---
N_SCORCH = 12
SCORCH_LIFE = 4.0
SCORCH_HIT_V = 0.55
SCORCH_R = 0.045

# --- drop shadows ---
SHADOW_OFF = (0.010, -0.014)
SHADOW_STR = 0.35
SHADOW_SOFT = 0.030

# --- light sheen sweep ---
SHEEN_PERIOD = 11.0
SHEEN_WIDTH = 0.55
SHEEN_GAIN = 0.28

FADE_DECAY = 0.9985
SHORT_DECAY = 0.985

BEAT_PUSH = 0.35
BEAT_JUMP = 0.06

FELT_H = 0.40
FELT_S = 0.50
FELT_V = 0.09
FELT_BEAT = 0.06

DARK_V = 0.045
DARK_VIGN = 0.35
DARK_BEAT = 0.045

VEL_H = 0.68
VEL_S = 0.55
VEL_V = 0.09
VEL_FOLD = 3.5
VEL_FOLD_V = 0.030

PAL_ROYALS = [(0.99, 0.85, 0.85), (0.02, 0.80, 0.60), (0.60, 0.10, 0.90)]
PAL_NEON = [(0.85, 0.95, 0.95), (0.33, 0.95, 0.95), (0.55, 0.90, 0.95)]
PAL_JEWELS = [(0.55, 0.85, 0.85), (0.66, 0.85, 0.90), (0.45, 0.80, 0.85)]
PAL_CANDY = [(0.90, 0.75, 0.95), (0.50, 0.85, 0.95), (0.16, 0.85, 0.95)]
PALETTES = [PAL_ROYALS, PAL_NEON, PAL_JEWELS, PAL_CANDY]
PAL_NAMES = ["ROYALS", "NEON", "JEWELS", "CANDY", "RAND"]

SHOULDER_GAIN = 0.5
CAP_VALUE = 0.88

OPTS = [
    {"name": "SHAPE",
     "labels": ["CARDS", "DOTS", "DIAMOND", "HEART", "CONFETTI",
                "MIXED"],
     "values": [0.0, 1.0, 2.0, 3.0, 4.0, 5.0]},              # Q
    {"name": "-", "labels": ["-"], "values": [0.0]},         # W action
    {"name": "TABLE",
     "labels": ["FELT", "DARK", "VELOUR"],
     "values": [0.0, 1.0, 2.0]},                             # E
    {"name": "RESPONSE",
     "labels": ["CHILL", "NORMAL", "HOT", "WILD"],
     "values": [0.6, 1.0, 1.5, 2.2]},                        # R
    {"name": "ORIGINS",
     "labels": ["CHAOS", "UPHILL", "WAVES", "EPICENTER",
                "SIDEWALLS", "GRID"],
     "values": [0.0, 1.0, 2.0, 3.0, 4.0, 5.0]},              # T
    {"name": "TRAILS",
     "labels": ["FULL", "FADE", "SHORT", "STREAK", "RIBBONS",
                "GHOST"],
     "values": [0.0, 1.0, 2.0, 3.0, 4.0, 5.0]},              # Y
]

ACTIONS = {K.W: "action_recolor"}

# ---- 4x5 rank glyph font, packed 20 bits per rank ----
def _pack_rank(rows):
    pat = 0
    for i, row in enumerate(rows):
        v = 0
        for cidx in range(4):
            v |= int(row[cidx]) << (3 - cidx)
        pat |= v << (16 - 4 * i)
    return pat

_RANK_ROWS = [
    ["0111", "1001", "1111", "1001", "1001"],   # A
    ["0111", "0001", "1111", "1000", "1111"],   # 2
    ["1111", "0001", "0111", "0001", "1111"],   # 3
    ["1001", "1001", "1111", "0001", "0001"],   # 4
    ["1111", "1000", "1111", "0001", "1111"],   # 5
    ["1111", "1000", "1111", "1001", "1111"],   # 6
    ["1111", "0001", "0010", "0100", "0100"],   # 7
    ["1111", "1001", "1111", "1001", "1111"],   # 8
    ["1111", "1001", "1111", "0001", "1111"],   # 9
    ["1111", "1101", "1101", "1101", "1111"],   # 10
    ["0111", "0001", "0001", "1001", "0110"],   # J
    ["1111", "1001", "1001", "1011", "0111"],   # Q
    ["1001", "1010", "1100", "1010", "1001"],   # K
]
_RANK_PATS = [_pack_rank(r) for r in _RANK_ROWS]

RIBBON_W2 = 0.020   # ribbon half-width, injected in _GLSL_DEFS

_GLSL_DEFS = """
#define N_CARDS        %d
#define MAX_SEGS        %d
#define RIBBON_W2       %.4f
#define CARD_W          %.4f
#define CARD_H          %.4f
#define DOT_R           %.4f
#define CONF_W          %.4f
#define EDGE_SOFT       %.4f
#define FACE_V          %.4f
#define LEAD_BRIGHT     %.4f
#define TRAIL_MIX       %.4f
#define TRAIL_PUMP      %.4f
#define HUE_SHIFT_LVL   %.4f
#define HUE_NORM_RESP   %.4f
#define PIP_BAND_DIM    %.4f
#define STAMP_PAD       %.4f
#define HEAD_PAD        %.4f
#define RANK_GW         %.4f
#define RANK_GH         %.4f
#define RANK_OX         %.4f
#define RANK_OY         %.4f
#define SUIT_R          %.4f
#define SUIT_INK        %.4f
#define RING_MAX_R      %.4f
#define SCORCH_R        %.4f
#define SHADOW_OX       %.4f
#define SHADOW_OY       %.4f
#define SHADOW_STR      %.4f
#define SHADOW_SOFT     %.4f
#define SHEEN_PERIOD    %.4f
#define SHEEN_GAIN      %.4f
#define GHOST_ALPHA     %.4f
#define FADE_DECAY      %.4f
#define SHORT_DECAY     %.4f
#define FELT_H          %.4f
#define FELT_S          %.4f
#define FELT_V          %.4f
#define FELT_BEAT       %.4f
#define DARK_V          %.4f
#define DARK_VIGN       %.4f
#define DARK_BEAT       %.4f
#define VEL_H           %.4f
#define VEL_S           %.4f
#define VEL_V           %.4f
#define VEL_FOLD        %.4f
#define VEL_FOLD_V      %.4f
#define SHOULDER_GAIN   %.4f
#define CAP_VALUE       %.4f
""" % (N_CARDS, MAX_SEGS, RIBBON_W2, CARD_W, CARD_H, DOT_R, CONF_W,
       EDGE_SOFT, FACE_V, LEAD_BRIGHT, TRAIL_MIX, TRAIL_PUMP,
       HUE_SHIFT_LVL, HUE_NORM_RESP, PIP_BAND_DIM,
       STAMP_PAD, HEAD_PAD,
       RANK_GW, RANK_GH, RANK_OX, RANK_OY, SUIT_R, SUIT_INK,
       RING_MAX_R, SCORCH_R,
       SHADOW_OFF[0], SHADOW_OFF[1], SHADOW_STR, SHADOW_SOFT,
       SHEEN_PERIOD, SHEEN_GAIN,
       GHOST_ALPHA,
       FADE_DECAY, SHORT_DECAY, FELT_H, FELT_S, FELT_V, FELT_BEAT,
       DARK_V, DARK_VIGN, DARK_BEAT, VEL_H, VEL_S, VEL_V, VEL_FOLD,
       VEL_FOLD_V, SHOULDER_GAIN, CAP_VALUE)

FRAG_SRC = """
#version 330
""" + _GLSL_DEFS + INTERACT_UNIFORMS + """
uniform float u_pump;
uniform float u_resp;
uniform float u_table;
uniform float u_trail;     // Y: 0..5 (3=streak 4=ribbons 5=ghost)
uniform float u_aspect;
uniform float u_hueShift;
uniform float u_tgrad;     // trail color mode: 0 white, 1 gradient
uniform vec4  u_pcols[5];
uniform vec2  u_head[N_CARDS];
uniform float u_headmode[N_CARDS];
uniform float u_rankpat[N_CARDS];  // packed glyph*4 + suit
uniform vec4  u_pcol[N_CARDS];     // per-card pip rgb + face luminance
uniform vec4  u_segs[MAX_SEGS];
uniform vec4  u_segcol[MAX_SEGS];  // per-segment: card idx, style
                                   // flag, extra thickness, spare
uniform vec4  u_rings[12];
uniform vec4  u_scorch[12];
uniform int   u_nrings;
uniform int   u_nscorch;
uniform int   u_nseg;
uniform int   u_ncard;
uniform sampler2D u_prev;
in  vec2 v_uv;
out vec4 frag;
""" + COMMON_GLSL + """

float segDist(vec2 p, vec2 a, vec2 b) {
    vec2 pa = p - a;
    vec2 ba = b - a;
    float h = clamp(dot(pa, ba) / max(dot(ba, ba), 1e-8), 0.0, 1.0);
    return length(pa - ba * h);
}

// STREAK (3): trails are only bright where the card moved fast —
// length/width grow with segment speed. RIBBONS (4): wide translucent
// bands. Others: standard capsule/box streaks.
float streakHalf(float mode, float pump, float style) {
    if (style > 2.5 && style < 3.5) return 0.5 * CARD_H * pump;
    if (style > 3.5 && style < 4.5) return RIBBON_W2 * pump;
    if (mode < 0.5 || mode > 4.5) return 0.5 * CARD_H * pump;
    if (mode < 1.5) return DOT_R * pump;
    if (mode < 2.5) return CARD_W * 0.75 * pump;
    if (mode < 3.5) return CARD_H * 0.50 * pump;
    return CONF_W * 1.4 * pump;
}

float streakMask(vec2 p, vec2 a, vec2 b, float hw, float mode,
                 float pump, float style, float thick) {
    float w = hw * thick;
    if (mode < 0.5 || mode > 4.5) {
        vec2 lo = min(a, b);
        vec2 hi = max(a, b);
        vec2 c = (lo + hi) * 0.5;
        vec2 he = vec2(max(hi.x - lo.x, CARD_W * pump),
                       max(hi.y - lo.y, CARD_H * pump)) * 0.5;
        vec2 dd = abs(p - c) - he;
        return 1.0 - smoothstep(w, w + EDGE_SOFT,
                                length(max(dd, 0.0)));
    }
    if (style > 2.5 && style < 3.5) {
        // STREAK: teardrop — wide at the head end (b), tapering to a
        // needle at the tail (a)
        vec2 dir = b - a;
        float len = max(length(dir), 1e-5);
        vec2 dn = dir / len;
        float tp = clamp(dot(p - a, dn) / len, 0.0, 1.0);
        float w2 = w * mix(0.08, 1.0, tp);
        float d = segDist(p, a, b);
        return 1.0 - smoothstep(w2, w2 + EDGE_SOFT, d);
    }
    // cheap capsule: distance to the segment, no taper terms
    float d = segDist(p, a, b);
    return 1.0 - smoothstep(w, w + EDGE_SOFT, d);
}

float headMask(vec2 d, float mode, float pump) {
    if (mode < 0.5 || mode > 4.5) {
        float nx = abs(d.x) / (CARD_W * pump);
        float ny = abs(d.y) / (CARD_H * pump);
        vec2 ex = max(vec2(nx, ny) - 1.0, 0.0);
        return 1.0 - smoothstep(0.0, EDGE_SOFT / (CARD_H * pump),
                                length(ex));
    } else if (mode < 1.5) {
        float r = length(d) / (DOT_R * pump);
        return 1.0 - smoothstep(0.7, 1.0, r);
    } else if (mode < 2.5) {
        float dm = (abs(d.x) / (CARD_W * 0.75 * pump)
                    + abs(d.y) / (CARD_H * 0.60 * pump)) - 0.95;
        return 1.0 - smoothstep(-0.05, 0.05, dm);
    } else if (mode < 3.5) {
        vec2 q = d / (CARD_H * 0.60 * pump);
        float lobes = min(length(q - vec2(-0.38, 0.32)),
                          length(q - vec2(0.38, 0.32))) - 0.40;
        float cone = q.y - 1.55 * abs(q.x) + 0.62;
        return 1.0 - smoothstep(-0.06, 0.06, min(lobes, -cone));
    }
    float s = max(abs(d.x), abs(d.y)) / (CONF_W * 1.6 * pump);
    return 1.0 - smoothstep(0.85, 1.0, s);
}

// rank glyph alpha at offset d from card centre (both corners)
float rankAlpha(vec2 d, float pat) {
    float a = 0.0;
    for (int c = 0; c < 2; c++) {
        vec2 sgn = (c == 0) ? vec2(-1.0, 1.0) : vec2(1.0, -1.0);
        vec2 o = vec2(CARD_W * RANK_OX, CARD_H * RANK_OY) * sgn;
        vec2 q = (d - o)
               / vec2(CARD_W * RANK_GW, CARD_H * RANK_GH);
        if (abs(q.x) < 1.0 && abs(q.y) < 1.0) {
            vec2 g = q * 0.5 + 0.5;
            vec2 cell = floor(g * vec2(4.0, 5.0));
            float idx = cell.y * 4.0 + (3.0 - cell.x);
            float bit = mod(floor(pat / exp2(idx) + 0.001), 2.0);
            vec2 fpx = fract(g * vec2(4.0, 5.0)) - 0.5;
            float px = 1.0 - smoothstep(0.32, 0.5, max(abs(fpx.x),
                                                      abs(fpx.y)));
            a = max(a, bit * px);
        }
    }
    return a;
}

// centre suit alpha: 0 heart, 1 diamond, 2 club, 3 spade
float suitAlpha(vec2 d, float suit) {
    vec2 q = d / (CARD_H * SUIT_R);
    float s = int(suit + 0.5);
    float a = 0.0;
    if (s < 0.5 || s > 2.5) {
        vec2 lc = (s < 0.5) ? vec2(-0.38, 0.32) : vec2(-0.38, -0.32);
        vec2 rc = (s < 0.5) ? vec2(0.38, 0.32) : vec2(0.38, -0.32);
        float lobes = min(length(q - lc), length(q - rc)) - 0.40;
        float cone = (q.y * ((s < 0.5) ? 1.0 : -1.0))
                   - 1.55 * abs(q.x) + 0.62;
        a = (1.0 - smoothstep(-0.06, 0.06, min(lobes, -cone)))
          * step(abs(q.x), 1.0) * step(abs(q.y), 1.0);
        if (s > 2.5) {
            float stem = max(abs(q.x * 2.2 + q.y * 1.1),
                             abs(q.y * 2.4 - 1.7)) - 0.5;
            a = max(a, 1.0 - smoothstep(-0.05, 0.05, stem));
        }
    } else if (s < 1.5) {
        float dm = (abs(q.x) + abs(q.y * 1.35)) - 0.95;
        a = 1.0 - smoothstep(-0.05, 0.05, dm);
    } else {
        float lobes = min(min(length(q - vec2(0.0, 0.42)),
                              length(q - vec2(-0.38, -0.10))),
                           length(q - vec2(0.38, -0.10))) - 0.38;
        float stem = max(abs(q.x * 2.2 + q.y * 1.1),
                         abs(q.y * 2.4 - 1.7)) - 0.5;
        a = (1.0 - smoothstep(-0.06, 0.06, min(lobes, stem)))
          * step(abs(q.x), 1.0) * step(abs(q.y), 1.0);
    }
    return a;
}

void main() {
    vec2 p = v_uv - 0.5;
    p.x *= u_aspect;

    float resp = u_resp;
    float bp = pow(u_beat, 1.5);

    vec4 prevP = max(texture(u_prev, v_uv), vec4(0.0));
    float decay = 1.0;
    if (u_trail > 0.5 && u_trail < 1.5) decay = FADE_DECAY;
    else if (u_trail > 1.5 && u_trail < 2.5) decay = SHORT_DECAY;
    vec3 acc = prevP.rgb * decay;

    vec3 paint = vec3(0.0);
    float cover = 0.0;
    float shadow = 0.0;
    float scorchMask = 0.0;

    // ---- streaks ----
    for (int s = 0; s < MAX_SEGS; s++) {
        if (s >= u_nseg) break;
        vec4 ab = u_segs[s];
        vec2 a = ab.xy;
        vec2 b = ab.zw;
        vec4 sc = u_segcol[s];
        int ci = int(sc.x + 0.5);
        float style = sc.y;
        float thick = sc.z;
        float mode = u_headmode[ci];

        vec2 lo = min(a, b);
        vec2 hi = max(a, b);
        if (p.x < lo.x - STAMP_PAD || p.x > hi.x + STAMP_PAD
            || p.y < lo.y - STAMP_PAD || p.y > hi.y + STAMP_PAD) {
            continue;
        }

        vec3 streakCol = (u_tgrad > 0.5)
            ? hsv(fract(u_hueShift
                        + (a.x + a.y) * 0.4), 0.8, 1.0)
            : mix(u_pcol[ci].rgb, vec3(u_pcol[ci].a), TRAIL_MIX);
        float pumpVis = 1.0 + TRAIL_PUMP * sc.w * resp;
        // GHOST (5) afterimages: dim card-shaped ghosts packed as
        // segments with a style flag — drawn as soft rectangles
        float hw = streakHalf(mode, u_pump, style);
        float m;
        if (style > 4.5) {
            // ghost: soft rounded rectangle at the segment midpoint
            vec2 gc = (a + b) * 0.5;
            vec2 gd = p - gc;
            float gmask = headMask(gd, mode, u_pump);
            m = gmask * GHOST_ALPHA * thick;
            paint = mix(paint, mix(u_pcol[ci].rgb,
                                   vec3(u_pcol[ci].a), 0.5),
                        clamp(m, 0.0, 1.0));
            cover = max(cover, m * 0.6);
            continue;
        }
        m = streakMask(p, a, b, hw, mode, u_pump, style, thick);
        if (m > 0.0) {
            // RIBBONS (4): translucent layering
            float alpha = (style > 3.5 && style < 4.5) ? 0.55 : 1.0;
            paint = mix(paint, streakCol * pumpVis, m * alpha);
            cover = max(cover, m * alpha);
        }
    }

    // ---- impact bursts: expanding rings ----
    for (int r = 0; r < 12; r++) {
        if (r >= u_nrings) break;
        vec4 rg = u_rings[r];
        float k = rg.z;
        float rad = 0.012 + k * RING_MAX_R;
        float ring = exp(-abs(length(p - rg.xy) - rad) * 60.0)
                   * (1.0 - k) * rg.w;
        paint += hsv(fract(u_hueShift + 0.5), 0.4, ring);
        cover = max(cover, ring * 0.5);
    }

    // ---- scorches ----
    for (int scc = 0; scc < 12; scc++) {
        if (scc >= u_nscorch) break;
        vec4 sm = u_scorch[scc];
        float fade = 1.0 - sm.z;
        float d = length(p - sm.xy) / SCORCH_R;
        float blob = (1.0 - smoothstep(0.5, 1.2, d))
                   * (0.55 + 0.45
                      * fbm(vec3(sm.xy * 30.0, float(scc) * 7.0)));
        paint *= 1.0 - blob * fade * 0.55;
        scorchMask = max(scorchMask, blob * fade);
    }

    // ---- heads: shadows first, then the faces with rank+suit ----
    for (int k = 0; k < N_CARDS; k++) {
        if (k >= u_ncard) break;
        vec2 c = u_head[k];
        float mode = u_headmode[k];

        vec2 sc2 = c + vec2(SHADOW_OX, SHADOW_OY);
        float sd = length((p - sc2)
                  / vec2(CARD_W * 1.25, CARD_H * 1.05) / u_pump);
        shadow = max(shadow, (1.0 - smoothstep(0.6, 0.6
                          + SHADOW_SOFT * 30.0, sd)));

        if (abs(p.x - c.x) > HEAD_PAD || abs(p.y - c.y) > HEAD_PAD) {
            continue;
        }
        vec2 d = p - c;
        float hm = headMask(d, mode, u_pump);
        if (hm > 0.0) {
            vec3 pipCol = u_pcol[k].rgb;
            vec3 faceCol = vec3(u_pcol[k].a);
            vec3 headCol;
            if (mode > 0.5 && mode < 1.5) {
                headCol = pipCol;
            } else if (mode < 0.5 || mode > 4.5) {
                headCol = faceCol;
                float suitId = mod(floor(u_rankpat[k] + 0.001), 4.0);
                float ink = max(rankAlpha(d, floor(u_rankpat[k] / 4.0
                                                    + 0.001)),
                                suitAlpha(d, suitId)) * SUIT_INK;
                headCol = mix(headCol, pipCol, clamp(ink, 0.0, 1.0));
            } else {
                headCol = pipCol;
            }
            headCol *= 1.0 + LEAD_BRIGHT;
            paint = mix(paint, headCol, hm);
            cover = max(cover, hm);
        }
    }

    vec3 col = acc + paint * cover;
    col *= 1.0 - SHADOW_STR * shadow * (1.0 - cover);

    float sheen = sin((p.x + p.y) * 1.4 - u_time * 6.2831853
                      / SHEEN_PERIOD);
    sheen = smoothstep(0.55, 1.0, sheen) * SHEEN_GAIN;
    vec3 table;
    if (u_table < 0.5) {
        float v = FELT_V + FELT_BEAT * (u_ch[0] * u_amt[0] + bp) * resp
                + 0.02 * fbm(vec3(p * 2.0, u_time * 0.05));
        table = hsv(FELT_H + u_hueShift * 0.5, FELT_S, v);
    } else if (u_table < 1.5) {
        float vig = 1.0 - DARK_VIGN * length(v_uv - 0.5) * 0.9;
        table = vec3(DARK_V * vig + DARK_BEAT * bp * resp * vig);
    } else {
        float fold = sin(p.x * VEL_FOLD * 6.2831853 + 0.7 * p.y);
        float v = VEL_V + VEL_FOLD_V * (0.5 + 0.5 * fold)
                + 0.03 * bp * resp;
        table = hsv(VEL_H + u_hueShift * 0.3, VEL_S, v);
    }
    table *= 1.0 + sheen;
    table *= 1.0 - 0.6 * scorchMask * (1.0 - min(cover * 1.5, 1.0));
    col = max(col, table * (1.0 - min(cover * 1.5, 1.0)));

    col = col / (1.0 + SHOULDER_GAIN
                 * max(max(col.r, col.g), col.b));
    frag = vec4(clamp(col, vec3(0.0), vec3(CAP_VALUE)), 1.0);
}
"""

class _Card:
    __slots__ = ("x", "y", "vx", "vy", "rest", "sliding", "band",
                 "born", "live", "shape", "trail", "sample_acc",
                 "rank", "suit", "ghost_acc")

    def __init__(self):
        self.live = False
        self.trail = []
        self.ghost_acc = 0.0


class SolitaireScene(Scene):
    scene_id = "solitaire"
    display_name = "Solitaire"
    default_params = (1.0, 0.15, 0.5, 1.0)
    needs_feedback = True
    OPTS = OPTS
    ACTIONS = ACTIONS
    interactive = True
    FRAG_SRC = FRAG_SRC

    def __init__(self):
        super().__init__()
        self.hue = 0.0
        self.palette_id = 0
        self.colors = list(PAL_ROYALS)
        self.tgrad = 0.0
        self.deal_clock = 0.0
        self.sim_acc = 0.0
        self._prev_beat = 0.0
        self.aspect = 16.0 / 9.0
        self.cards = [_Card() for _ in range(N_CARDS)]
        self.impacts = []
        self.scorches = []
        # wave launch state
        self.wave_active = 0.0
        self.epicenter = [0.0, 0.0]
        self.epicenter_ang = random.uniform(0, 6.2831853)
        # GRID cycle state
        self.grid_state = "empty"   # empty -> run -> hold -> empty
        self.grid_pop_acc = 0.0
        self.grid_hold_acc = 0.0
        # ---- preallocated uniform buffers ----
        self._head = np.zeros((N_CARDS, 2), dtype="f4")
        self._headmode = np.zeros(N_CARDS, dtype="f4")
        self._rankpat = np.zeros(N_CARDS, dtype="f4")
        self._pcol = np.zeros((N_CARDS, 4), dtype="f4")
        self._segs = np.zeros((MAX_SEGS, 4), dtype="f4")
        self._segcol = np.zeros((MAX_SEGS, 4), dtype="f4")
        self._rings = np.zeros((N_RINGS, 4), dtype="f4")
        self._scorch = np.zeros((N_SCORCH, 4), dtype="f4")

    def action_recolor(self, app):
        self.tgrad = 1.0 - self.tgrad
        self.palette_id = (self.palette_id + 1) % (len(PALETTES) + 1)
        if self.palette_id < len(PALETTES):
            self.colors = list(PALETTES[self.palette_id])
            self.hue = 0.0
        else:
            hs = random.sample(range(10), 3)
            self.colors = [(h / 10.0 + random.uniform(-0.03, 0.03),
                            random.uniform(0.65, 0.95),
                            random.uniform(0.75, 0.95))
                           for h in hs]
            self.hue = random.random()
        self._deconflict()

    def _deconflict(self):
        hs = [c[0] for c in self.colors]
        for i in range(len(hs)):
            for j in range(i + 1, len(hs)):
                d = abs(hs[i] - hs[j])
                d = min(d, 1.0 - d)
                if d < 0.08:
                    hs[j] = (hs[j] + 0.33) % 1.0
        self.colors = [(h, c[1], c[2]) for h, c in zip(hs, self.colors)]

    def action_slot_label(self, slot):
        if slot == 1:
            return "RECOLOR: %s %s" % (
                PAL_NAMES[self.palette_id],
                "GRAD" if self.tgrad > 0.5 else "WHITE")
        return "-"

    def _roll_shape(self):
        return random.randrange(6)

    # ---- GRID wall cycle -------------------------------------------
    def _grid_cols_rows(self, n):
        """Even rectangular grid layout for n cards."""
        aspect = self.aspect
        cols = max(1, int(round(math.sqrt(n * aspect * 0.62))))
        rows = max(1, (n + cols - 1) // cols)
        return cols, rows

    def _grid_build(self, now):
        """Snap all cards into an even wall."""
        n = N_CARDS
        cols, rows = self._grid_cols_rows(n)
        span_x = 1.72 * self.aspect / 2.0
        span_y = 1.06 / 2.0
        i = 0
        for r in range(rows):
            for cc in range(cols):
                if i >= n:
                    break
                c = self.cards[i]
                c.x = -span_x + (cc + 0.5) * (2.0 * span_x / cols)
                c.y = span_y - (r + 0.5) * (2.0 * span_y / rows)
                c.vx = 0.0
                c.vy = 0.0
                c.sliding = False
                c.rest = random.uniform(REST_LO, REST_HI)
                c.shape = self._roll_shape()
                c.band = random.randrange(5)
                c.rank = float(random.randrange(13))
                c.suit = float(random.randrange(4))
                c.trail = [(c.x, c.y)]
                c.sample_acc = 0.0
                c.ghost_acc = 0.0
                c.born = now
                c.live = True
                i += 1
        for k in range(i, n):
            self.cards[k].live = False
        self.grid_state = "run"
        self.grid_pop_acc = 0.0
        self.grid_hold_acc = 0.0

    def _grid_pop(self, now):
        """Eject one live card from the wall."""
        import random as _r
        live = [c for c in self.cards if c.live and c.vy == 0.0
                and c.vx == 0.0 and not c.sliding]
        if not live:
            # everything is already moving; wall drained enough
            n_live = sum(1 for c in self.cards if c.live)
            if n_live == 0:
                self.grid_state = "hold"
                self.grid_hold_acc = 0.0
            return
        c = _r.choice(live)
        c.vy = GRID_POP_MIN_VY * _r.uniform(0.9, 1.3)
        c.vx = GRID_POP_VX * _r.uniform(-1.0, 1.0)

    def _spawn(self, omode, now, burst=False):
        """Spawn one card per the origin mode. burst=True during a
        WAVES launch window (higher speed)."""
        for c in self.cards:
            if c.live:
                continue
            if omode == 4:
                # SIDEWALLS: enter horizontally from left or right
                side = 1.0 if random.random() < 0.5 else -1.0
                c.x = -WALL_X * 1.02 * side
                c.y = random.uniform(-SIDE_SPAWN_BAND,
                                     SIDE_SPAWN_BAND)
                spd = SPEED_MEAN * (1.0 + SPEED_SPREAD
                                    * random.uniform(-1, 1))
                c.vx = spd * side
                c.vy = random.uniform(-0.10, 0.10)
            elif omode == 3:
                # EPICENTER: launch outward from the wandering source
                ang = random.uniform(0, 6.2831853)
                rad = EPICENTER_R * math.sqrt(random.random())
                c.x = self.epicenter[0] + math.cos(ang) * rad
                c.y = self.epicenter[1] + math.sin(ang) * rad
                c.x = max(-WALL_X * 0.95, min(WALL_X * 0.95, c.x))
                c.y = max(FLOOR_Y, min(CEIL_Y * 0.9, c.y))
                vang = random.uniform(-0.5, 0.5)
                spd = SPEED_MEAN * (1.0 + SPEED_SPREAD
                                    * random.uniform(-1, 1))
                c.vx = math.cos(vang) * spd
                c.vy = abs(math.sin(vang)) * spd + 0.15
            elif omode == 2:
                # WAVES handled by the burst window in update_cpu;
                # standard launch but faster during the burst
                c.x = random.uniform(-WALL_X, WALL_X) * 0.9
                c.y = random.uniform(FLOOR_Y * 0.8, 0.10)
                ang = random.uniform(-0.35, 0.35)
                spd = SPEED_MEAN * (1.0 + SPEED_SPREAD
                                    * random.uniform(-1, 1))
                if burst:
                    spd *= 1.5
                dirsign = 1.0 if random.random() < 0.7 else -1.0
                c.vx = math.cos(ang) * spd * dirsign
                c.vy = math.sin(ang) * spd
            elif omode == 1:
                c.x = random.uniform(-WALL_X, WALL_X) * 0.9
                c.y = random.uniform(FLOOR_Y * 0.8, 0.10)
                ang = random.uniform(-0.35, 0.35)
                ang += UPHILL_BIAS * random.choice([1.0, 0.5])
                spd = SPEED_MEAN * (1.0 + SPEED_SPREAD
                                    * random.uniform(-1, 1))
                dirsign = 1.0 if random.random() < 0.7 else -1.0
                c.vx = math.cos(ang) * spd * dirsign
                c.vy = math.sin(ang) * spd
            else:
                c.x = random.uniform(-WALL_X, WALL_X) * 0.9
                if omode == 0 and random.random() < MONSOON_TOP_FRAC:
                    c.y = random.uniform(0.30, CEIL_Y * 0.9)
                    spd = SPEED_MEAN * (1.0 + SPEED_SPREAD
                                        * random.uniform(-1, 1))
                    c.vx = spd * (1.0 if random.random() < 0.7
                                  else -1.0)
                    c.vy = -random.uniform(0.1, 0.4)
                else:
                    c.y = random.uniform(FLOOR_Y * 0.8, 0.10)
                    ang = random.uniform(-0.35, 0.35)
                    spd = SPEED_MEAN * (1.0 + SPEED_SPREAD
                                        * random.uniform(-1, 1))
                    dirsign = 1.0 if random.random() < 0.7 else -1.0
                    c.vx = math.cos(ang) * spd * dirsign
                    c.vy = math.sin(ang) * spd
            c.rest = random.uniform(REST_LO, REST_HI)
            c.sliding = False
            c.shape = self._roll_shape()
            c.band = random.randrange(5)
            c.rank = float(random.randrange(13))
            c.suit = float(random.randrange(4))
            c.trail = [(c.x, c.y)]
            c.sample_acc = 0.0
            c.ghost_acc = 0.0
            c.born = now
            c.live = True
            return

    def _step(self, now, dt, resp):
        aspect = self.aspect
        wallx = WALL_X * aspect
        beat_hop_now = self._hop_pending
        self._hop_pending = False
        for c in self.cards:
            if not c.live:
                continue
            grid_mode = (self._omode == 5)
            seated = (grid_mode and c.vx == 0.0 and c.vy == 0.0
                      and not c.sliding)
            if not grid_mode and now - c.born > MAX_LIFE:
                c.live = False
                continue
            if seated:
                # wall card waiting to pop: hold position exactly
                c.trail = [(c.x, c.y)]
                c.sample_acc = 0.0
                c.ghost_acc += dt
                continue

            # R band differentiation: loud-band cards hang longer,
            # quiet-band cards die faster (scaled by resp)
            band_bonus = (c.band - 2) * RESP_BAND_DIFF * resp * 0.10

            if c.sliding:
                c.x += c.vx * dt
                c.vx *= max(0.0, 1.0 - SLIDE_FRICTION * dt)
                c.y = FLOOR_Y
            else:
                eff_grav = GRAVITY * (1.0 - band_bonus)
                c.vy -= eff_grav * dt
                c.x += c.vx * dt
                c.y += c.vy * dt
                if random.random() < TURN_CHANCE:
                    c.vx *= (1.0 + TURN_STRENGTH
                             * random.uniform(-1.0, 1.0))
                    c.vx = max(-1.4, min(1.4, c.vx))
                if random.random() < KICK_CHANCE and c.vy < 0.1 \
                        and not grid_mode:
                    c.vy = (KICK_VY + RESP_HOP * 0.2 * resp) \
                        * random.uniform(0.6, 1.2)
                if c.y < FLOOR_Y:
                    impact = abs(c.vy)
                    c.y = FLOOR_Y
                    c.vy = impact * c.rest * random.uniform(0.9, 1.1)
                    if impact > RING_HIT_V \
                            and not grid_mode \
                            and len(self.impacts) < N_RINGS:
                        self.impacts.append((c.x, FLOOR_Y, now,
                                             c.band,
                                             RING_BASE
                                             + RING_BAND_GAIN
                                             * min(impact, 1.2)))
                    if impact > SCORCH_HIT_V \
                            and len(self.scorches) < N_SCORCH:
                        pass  # scorches retired in v4
                    if c.vy < SLIDE_VY:
                        if grid_mode:
                            # landed from its pop: recycle out
                            c.live = False
                            continue
                        c.sliding = True
                        c.vy = 0.0
                if c.y > CEIL_Y:
                    c.y = CEIL_Y
                    c.vy = -abs(c.vy) * c.rest
                if abs(c.x) > wallx:
                    if self._wall_reflect():
                        c.x = max(-wallx, min(wallx, c.x))
                        c.vx = -c.vx
                    elif c.sliding or abs(c.x) > wallx * EXIT_MARGIN:
                        c.live = False
                        continue

            c.sample_acc += dt
            if c.sample_acc >= TRAIL_SAMPLE_S:
                c.sample_acc -= TRAIL_SAMPLE_S
                c.trail.append((c.x, c.y))
                if len(c.trail) > TRAIL_MAX_POINTS:
                    c.trail.pop(0)
            c.ghost_acc += dt

        # ---- beat-hop en masse: grounded cards leap on beats ----
        if beat_hop_now:
            for c in self.cards:
                if (c.live and c.sliding
                        and random.random() < RESP_HOP * 0.45):
                    c.sliding = False
                    c.vy = HOP_MIN_REST * c.rest * 2.2
                    c.vx *= random.uniform(0.8, 1.3)

        # ---- card-card collisions ----
        n_live = [i for i in range(len(self.cards))
                  if self.cards[i].live]
        for ai in range(len(n_live)):
            a = self.cards[n_live[ai]]
            for bi in range(ai + 1, len(n_live)):
                b = self.cards[n_live[bi]]
                dx = b.x - a.x
                dy = b.y - a.y
                d2 = dx * dx + dy * dy
                if d2 > COLLIDE_R * COLLIDE_R or d2 < 1e-9:
                    continue
                d = math.sqrt(d2)
                nx, ny = dx / d, dy / d
                overlap = COLLIDE_R - d
                a.x -= nx * overlap * 0.5
                a.y -= ny * overlap * 0.5
                b.x += nx * overlap * 0.5
                b.y += ny * overlap * 0.5
                avn = a.vx * nx + a.vy * ny
                bvn = b.vx * nx + b.vy * ny
                if avn - bvn < 0.0:
                    continue
                mid = (avn + bvn) * 0.5
                a.vx += (mid * COLLIDE_ELAST - avn) * nx
                a.vy += (mid * COLLIDE_ELAST - avn) * ny
                b.vx += (mid * COLLIDE_ELAST - bvn) * nx
                b.vy += (mid * COLLIDE_ELAST - bvn) * ny

    def _wall_reflect(self):
        return self._omode != 0

    def update_cpu(self, app, vals, dt, now):
        try:
            w, h = app.size
            self.aspect = w / max(h, 1)
        except Exception:
            pass

        self._omode = int(round(app.mode_value(4))) % 5
        smode = int(round(app.mode_value(0))) % 6
        resp = app.mode_value(3)
        beat = app.last_beat

        # ---- beat-hop detection (rising edge) ----
        self._hop_pending = (beat >= 0.5 and self._prev_beat < 0.5
                             and resp > 0.8)
        self._prev_beat = beat

        # ---- deal clock / GRID drain-regenerate cycle ----
        if self._omode == 5:
            # safety: everything gone -> hold (rebuild next)
            if (self.grid_state == "run"
                    and not any(c.live for c in self.cards)):
                self.grid_state = "hold"
                self.grid_hold_acc = 0.0
            if self.grid_state == "empty":
                self._grid_build(now)
            elif self.grid_state == "run":
                self.grid_pop_acc += dt
                if self.grid_pop_acc >= GRID_POP_S:
                    self.grid_pop_acc = 0.0
                    self._grid_pop(now)
            elif self.grid_state == "hold":
                self.grid_hold_acc += dt
                if self.grid_hold_acc >= GRID_REGEN_HOLD:
                    self._grid_build(now)
        elif self._omode == 2:
            # wave burst window followed by a quiet gap
            if self.wave_active > 0.0:
                self.wave_active -= dt
                self.deal_clock += dt * DEAL_RATE * 2.2
            else:
                self.deal_clock += dt * DEAL_RATE * 0.15
                if self.deal_clock >= WAVE_QUIET_S * DEAL_RATE * 0.15:
                    self.deal_clock = 0.0
                    self.wave_active = WAVE_GROUP_S
        else:
            rate = DEAL_RATE * (1.0 + BEAT_PUSH * beat * resp)
            self.deal_clock += dt * rate
        if self._omode != 5:
            while self.deal_clock >= 1.0:
                self.deal_clock -= 1.0
                if random.random() < SPAWN_KEEP:
                    self._spawn(self._omode, now,
                                burst=(self._omode == 2
                                       and self.wave_active > 0.0))

        # ---- EPICENTER wanders ----
        if self._omode == 3:
            self.epicenter_ang += dt * EPICENTER_SPEED * 2.4
            self.epicenter[0] = 0.45 * math.cos(self.epicenter_ang) \
                * self.aspect * 0.55
            self.epicenter[1] = 0.30 * math.sin(self.epicenter_ang
                                                * 1.37)

        if smode == 5:
            for c in self.cards:
                if c.live and random.random() < 0.10:
                    c.shape = 0 if random.random() < 0.6 \
                        else random.randrange(1, 6)

        self.sim_acc += dt
        while self.sim_acc >= SIM_STEP:
            self.sim_acc -= SIM_STEP
            self._step(now, SIM_STEP, resp)

        self.impacts = [im for im in self.impacts
                        if now - im[2] < RING_LIFE]
        self.scorches = [sc for sc in self.scorches
                         if now - sc[2] < SCORCH_LIFE]

    def bind_uniforms(self, prog, app, vals, data, now):
        super().bind_uniforms(prog, app, vals, data, now)
        app.ping.color_attachments[0].use(0)
        self._set(prog, "u_prev", 0)

        self._set(prog, "u_trail", app.mode_value(5))
        resp = app.mode_value(3)
        pump = 1.0 + STAMP_PUMP * data["groups"][0] * resp
        self._set(prog, "u_pump", pump)
        self._set(prog, "u_resp", resp)
        self._set(prog, "u_table", app.mode_value(2))
        self._set(prog, "u_aspect", self.aspect)
        self._set(prog, "u_hueShift", self.hue)
        self._set(prog, "u_tgrad", self.tgrad)
        cols = [self.colors[i % len(self.colors)] for i in range(5)]
        self._set(prog, "u_pcols",
                  tuple((h, s, v, 0.0) for (h, s, v) in cols[:5]))

        groups = data["groups"]
        amts = [1.0] * 5
        try:
            amts = list(app.channel_amounts)
        except Exception:
            pass

        smode = app.mode_value(0)
        head = self._head
        headmode = self._headmode
        rankpat = self._rankpat
        pcol = self._pcol
        segs = self._segs
        segcol = self._segcol
        bp = pow(data.get("beat", 0.0), 1.5)
        style = app.mode_value(5)
        nseg = 0
        ncard = 0
        for c in self.cards:
            if not c.live or ncard >= N_CARDS:
                continue
            idx = ncard
            shape = c.shape if smode > 4.5 else int(round(smode))
            head[idx, 0] = c.x
            head[idx, 1] = c.y
            headmode[idx] = shape
            lvl = groups[c.band] * amts[c.band]
            pb = self.colors[c.band % len(self.colors)]
            hueAmt = min(HUE_SHIFT_LVL * lvl * (2.4 - resp)
                         / HUE_NORM_RESP, HUE_SHIFT_LVL)
            h = (pb[0] + hueAmt + self.hue) % 1.0
            s = pb[1]
            v = pb[2]
            i = int(h * 6.0) % 6
            f = h * 6.0 - int(h * 6.0)
            pv = v * (1.0 - s + s * f)
            q = v * (1.0 - s)
            t = v * (1.0 - s + s * (1.0 - f))
            rgbrgb = [(v, t, q), (pv, v, q), (q, v, t),
                      (q, pv, v), (t, q, v), (v, q, pv)][i]
            mul = 0.55 + 0.50 * lvl * resp + 0.20 * bp * resp
            pcol[idx, 0] = rgbrgb[0] * mul
            pcol[idx, 1] = rgbrgb[1] * mul
            pcol[idx, 2] = rgbrgb[2] * mul
            pcol[idx, 3] = FACE_V * (1.0 - PIP_BAND_DIM * lvl)
            rankpat[idx] = (float(_RANK_PATS[int(c.rank)]) * 4.0
                            + c.suit)
            ncard += 1

            pts = c.trail + [(c.x, c.y)]
            thick = 1.0
            for si in range(len(pts) - 1):
                if nseg >= MAX_SEGS:
                    break
                ax, ay = pts[si]
                bx, by = pts[si + 1]
                speed = math.hypot(bx - ax, by - ay) / TRAIL_SAMPLE_S
                if style > 2.5 and style < 3.5:
                    thick = min(0.25 + speed * 1.2, 2.2)
                segs[nseg, 0] = ax
                segs[nseg, 1] = ay
                segs[nseg, 2] = bx
                segs[nseg, 3] = by
                segcol[nseg, 0] = float(idx)
                segcol[nseg, 1] = style
                segcol[nseg, 2] = thick
                segcol[nseg, 3] = lvl          # band level per segment
                nseg += 1
            # GHOST: pack card-silhouette afterimages as zero-length
            # segments sampled along the recent path
            if style > 4.5:
                gstep = max(1, len(pts) // 4)
                for gi in range(0, len(pts) - 1, gstep):
                    if nseg >= MAX_SEGS:
                        break
                    gx, gy = pts[gi]
                    segs[nseg, 0] = gx
                    segs[nseg, 1] = gy
                    segs[nseg, 2] = gx
                    segs[nseg, 3] = gy
                    segcol[nseg, 0] = float(idx)
                    segcol[nseg, 1] = style
                    segcol[nseg, 2] = GHOST_ALPHA
                    nseg += 1
            if nseg >= MAX_SEGS:
                break

        rings = self._rings
        nrings = 0
        for (rx, ry, t0, rband, strength) in self.impacts[:N_RINGS]:
            boost = 0.6 + 0.8 * groups[rband] * resp
            rings[nrings, 0] = rx
            rings[nrings, 1] = ry
            rings[nrings, 2] = min((now - t0) / RING_LIFE, 1.0)
            rings[nrings, 3] = strength * boost
            nrings += 1

        scorch = self._scorch
        nscorch = 0
        for (sx, sy, t0, strength) in self.scorches[:N_SCORCH]:
            scorch[nscorch, 0] = sx
            scorch[nscorch, 1] = sy
            scorch[nscorch, 2] = min((now - t0) / SCORCH_LIFE, 1.0)
            scorch[nscorch, 3] = strength
            nscorch += 1

        self._set(prog, "u_nseg", nseg)
        self._set(prog, "u_ncard", ncard)
        self._set(prog, "u_nrings", nrings)
        self._set(prog, "u_nscorch", nscorch)
        try:
            prog["u_head"].value = head
            prog["u_headmode"].value = headmode
            prog["u_rankpat"].value = rankpat
            prog["u_segs"].value = segs
            prog["u_segcol"].value = segcol
            prog["u_rings"].value = rings
            prog["u_scorch"].value = scorch
            prog["u_pcol"].value = pcol
        except Exception:
            self._set(prog, "u_head",
                      tuple(tuple(head[i]) for i in range(N_CARDS)))
            self._set(prog, "u_headmode",
                      tuple(float(headmode[i]) for i in range(N_CARDS)))
            self._set(prog, "u_rankpat",
                      tuple(float(rankpat[i]) for i in range(N_CARDS)))
            self._set(prog, "u_segs",
                      tuple(tuple(segs[i]) for i in range(MAX_SEGS)))
            self._set(prog, "u_segcol",
                      tuple(tuple(segcol[i]) for i in range(MAX_SEGS)))
            self._set(prog, "u_rings",
                      tuple(tuple(rings[i]) for i in range(N_RINGS)))
            self._set(prog, "u_scorch",
                      tuple(tuple(scorch[i]) for i in range(N_SCORCH)))
            self._set(prog, "u_pcol",
                      tuple(tuple(pcol[i]) for i in range(N_CARDS)))
