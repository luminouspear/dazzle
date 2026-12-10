# dazzle/scenes/digitalfire.py
# 29: DIGITAL FIRE — a voxel-classic flame field, rebuilt as a
# shader fbm fire, now with a FIELD slot of four bottom-up audio
# bodies: classic flames, a slow sinister lava lamp (blobs rise in
# from BELOW the screen and inflate as they bubble up out of the
# ground), a lazy cinder-drift windstorm, and EQ FLAMES — five
# fire columns, one per frequency band, left to right, each with
# its own response character, resting low so the full tips stay
# on-screen and jumping taller with the beat. All modes ride the
# bass/beat. Heat palette from deep red through orange to
# yellow-white tips, recolorable across eight families (two are
# non-monochromatic). Flame modes carry rising embers — bright
# flickering cores in fuzzy halos, sized by depth.
#
# CONTROLS:
#   Q FIELD     — CAMPFIRE / LAVA LAMP / CINDER DRIFT / EQ FLAMES
#                 (EQ: 5 columns, band 0..4 left to right)
#   W RECOLOR   — action: re-roll palette family (CLASSIC /
#                 POISON / COLD / INFERNAL / EMBER / SPECTRAL /
#                 DUNE-TEAL / TRIAD EMBER, fresh nearby shade
#                 each press; the DUO/TRIAD families tint the
#                 depth layers AND the EQ columns differently)
#   E TURBULENCE— SMOOTH / FLICKERY / WILD / CHAOTIC (field chaos;
#                 in the lamp it melts/frays the blobs, in the
#                 drift it gusts the wind)
#   R FUEL      — LOW / STEADY / RICH / SURGING (bass feed amount;
#                 blob emission in the lamp, flame height elsewhere)
#   T BAND MAP  — how EQ bands map onto the flame field:
#                 LEFT-RIGHT / RIGHT-LEFT / CENTER-OUT /
#                 EDGES-IN / SCATTER / CYCLE L-R / CYCLE R-L
#                 (CYCLE presets shift colours horizontally)
#   Y HEAT      — ASHES / WARM / HOT / WHITE-HOT (tip temperature)
#
# NOTE: OPTS is index-aligned to the MODE_KEYS letters (Q=0 W=1 E=2
# R=3 T=4 Y=5). W is claimed by ACTIONS, so slot 1 is a placeholder.
import random

import pyglet
from pyglet.window import key as K

from ..base import Scene, COMMON_GLSL, INTERACT_UNIFORMS

# ------------------------------------------------------------------
# NAMED CONSTANTS — tuning dials (no magic numbers in logic).
# ------------------------------------------------------------------

# --- fire field geometry ---
BASE_HEIGHT = 0.42      # resting flame height (uv units)
HEIGHT_BASS = 0.4      # bass-driven flame growth
HEIGHT_BEAT = 0.16      # beat leap (pow(beat,1.5) applied)
TOP_MARGIN = 1.10        # flames always terminate past screen top
LATERAL_SLOPE = 2.2     # lateral falloff steepness at the TIP
BASE_WIDEN = 1.30       # base is this factor wider than the tip
FOOT_EXTRA = 1.85       # extra foot widening at fy=0 (bias-curved)
FOOT_HOLD = 0.32        # fraction of flame height holding wide foot

# --- EQ flames (five band-mapped columns) ---
EQ_COLUMNS = 24         # infinity-field columns (bands map by pattern)
EQ_SPACING = 0.082      # column pitch in uv x units (dense field)
EQ_NARROW = 1.35        # columns are slimmer than the campfire
EQ_BAND_GAIN = 1.10     # band -> height gain (columns GROW loud)
EQ_REST_MULT = 0.62      # columns rest tall enough to exit frame
EQ_TOP_MARGIN = 1.00     # EQ tip ceiling (past screen top)
# per-column response character: columns differ in gain, jumpiness
# (beat sensitivity), noise tempo and slimness so the row reads as
# five instruments, not five clones. Index 0 = bass (lazy, tall).
EQ_GAINS = [1.0, 0.95, 1.05, 1.15, 1.3]
EQ_JUMP = [0.22, 0.36, 0.58, 0.8, 1.1]   # beat sensitivity scale
EQ_NOISE_TEMPO = [0.7, 0.85, 1.0, 1.25, 1.6]  # noise speed mult
EQ_SLIM = [1.0, 1.05, 1.15, 1.3, 1.5]   # extra slimness per column

# --- rising embers (flame modes) ---
EMBER_COUNT = 8         # rising glowing embers (fixed loop count)
EMBER_RISE = 0.16       # base rise speed (heights per second)
EMBER_RISE_SPAN = 0.10  # rise speed spread between embers
EMBER_RAD_LO = 0.008    # smallest (farthest) ember radius
EMBER_RAD_SPAN = 0.034  # radius spread (bigger = closer); wide
EMBER_GLOW = 1.1        # brightness gained as the ember climbs
EMBER_CORE = 2400.0     # tight bright core sharpness
EMBER_HALO = 220.0      # fuzzy halo sharpness (much softer)
EMBER_HALO_BOOST = 0.35 # halo strength vs core
EMBER_X_SPAN = 1.6      # horizontal spawn range (uv x units)

# --- lava lamp ---
POOL_BASE = 0.12        # molten pool resting height
POOL_BEAT = 0.035        # beat swell of the pool
POOL_BASS = 0.03        # bass swell of the pool
LAMP_BLOBS = 20          # rising globs (fixed shader loop count)
BLOB_X_SPAN = 1.7       # horizontal spawn range (uv x units)
BLOB_SPAWN_Y = -0.72    # spawn BELOW the screen (bottom edge -0.5)
BLOB_TRAVEL = 1.5       # total climb from spawn to apex
BLOB_SPEED_LO = 0.055   # slowest glob rise speed (heights per sec)
BLOB_SPEED_SPAN = 0.05  # rise speed spread between globs
BLOB_RAD_LO = 0.16      # smallest glob radius (before layer scale)
BLOB_RAD_SPAN = 0.14    # radius spread (large globs get BIG)
BLOB_BIRTH = 0.18       # fraction of life spent inflating (birth)
BLOB_WOBBLE = 0.081      # steady fbm wobble of blob centers
BLOB_WOBBLE_RATE = 0.15 # wobble time scale (slow drift, no twitch)
BLOB_KERNEL = 1.0       # gaussian blob width (lower = rounder edges)
ISO_LO = 0.55           # field level where a blob edge begins
ISO_HI = 0.95           # field level where a blob core saturates
AUDIO_GROW = 0.04       # beat/bass radius growth (kept SUBTLE)
AUDIO_HEAT = 0.06       # audio-driven warmth shift on near blobs

# depth layers: FAR renders smaller + dimmer behind MID, MID behind
# NEAR. Parallax makes far blobs wobble less (they're further away).
# Depth grading: near blobs are LIGHTER (full brightness, slight
# warmth), far blobs DARKER (dimmed, cooled toward ash).
LAYER_COUNT = 3         # FAR=0 MID=1 NEAR=2
LAYER_RADIUS = [0.65, 0.85, 1.10]   # radius scale per layer
LAYER_DIM = [0.30, 0.62, 1.00]      # brightness scale per layer
LAYER_PARALLAX = [0.5, 0.8, 1.15]   # wobble amplitude per layer
LAYER_COOL = [-0.02, -0.01, 0.0]    # hue cool-down per layer (far)
LAYER_LIFT = [0.0, 0.06, 0.14]      # heat-ramp lift per layer (near)

# --- cinder drift ---
WIND_LEAN = 0.35        # how much the burn shears sideways
WIND_SCROLL = 0.35      # noise scroll speed along the wind
SMOKE_OPACITY = 0.55    # drift burn transparency (lower = thinner)
SMOKE_CONTRAST = 1.35   # sharpen the cloud (less blurry mist)
CINDER_COUNT = 26        # bright drifting hotspots
CINDER_SPEED = 0.30     # cinder crossing speed (cloud is ~0.7/2.4)
CINDER_SPEED_SPAN = 0.12  # speed spread between cinders
ASH_SPEED_MULT = 1.7    # ash flecks ride faster than cinders
CINDER_Y_SPAN = 2.0     # cinders/flecks spawn across ALL y heights
CINDER_CORE = 1200.0    # cinder bright flickering core sharpness
CINDER_HALO = 160.0     # fuzzy halo around the core
CINDER_FLICK = 4.2      # how hard audio flickers the core (drums)
ASH_TIGHT = 300.0       # dark ash fleck sharpness
ASH_STRENGTH = 0.45     # how hard ash flecks darken the frame

# --- turbulence ---
TURB_FREQ = 3.4         # fbm base frequency (higher = finer tongues)
TURB_SCROLL = 1.8       # upward scroll speed of the noise field
TURB_AMP = 0.35         # lateral distortion amplitude
TURB_HI = 0.20          # treble flicker on distortion

# --- heat ramp (palette control points, 0..1 fire intensity) ---
HEAT_RED_AT = 0.25      # where deep red dominates
HEAT_ORANGE_AT = 0.55   # where orange dominates
HEAT_YELLOW_AT = 0.82   # where yellow-white tips appear

# --- tone ---
SHOULDER_GAIN = 0.5
CAP_VALUE = 0.88
FLAME_ALPHA_CAP = 0.82  # composite cap (less blown-out)

# --- full-scene sparkle (all FIELD modes) ---
SPARKLE_COUNT = 26      # glints scattered across the whole frame
SPARK_COLS = 6
SPARK_ROWS = 3

# --- hue dressing ---
PAL_HUE_SPAN = 0.02     # tiny hue jitter across the fire body
HUE_BG_TINT = 0.30      # background tint offset from fire hue

# --- recolor families (W action) ---
FAMILY_NAMES = ["CLASSIC", "POISON", "COLD", "INFERNAL",
                "EMBER", "SPECTRAL", "DUNE-TEAL", "TRIAD EMBER"]
FAMILY_HUE = [0.0, 1.0 / 3.0, 0.5, 2.0 / 3.0, 0.985, 0.58,
              0.115, 0.06]
FAMILY_LAYER_OFF = [
    (0.0, 0.0, 0.0),           # CLASSIC
    (0.0, 0.0, 0.0),           # POISON
    (0.0, 0.0, 0.0),           # COLD
    (0.0, 0.0, 0.0),           # INFERNAL
    (0.0, 0.0, 0.0),           # EMBER
    (0.0, 0.0, 0.0),           # SPECTRAL
    (0.42, 0.20, 0.0),         # DUNE-TEAL: far teal, near amber
    (-0.10, 0.16, 0.34),       # TRIAD EMBER: crimson/gold/plum
]
FAMILY_SAT = [1.0, 1.0, 1.0, 1.0, 1.0, 0.35, 0.85, 0.9]
FAMILY_JITTER = 0.02    # fresh-shade wiggle around the family anchor
SPECTRAL_INDEX = 5      # the desaturated family
SAT_NORMAL = 1.0
SAT_SPECTRAL = 0.35

OPTS = [
    {"name": "FIELD",
     "labels": ["CAMPFIRE", "LAVA LAMP", "CINDER DRIFT",
                "EQ FLAMES"],
     "values": [0.0, 1.0, 3.0, 4.0]},                    # slot 0 (Q)
    {"name": "-", "labels": ["-"], "values": [0.0]},     # slot 1 (W action)
    {"name": "TURBULENCE",
     "labels": ["SMOOTH", "FLICKERY", "WILD", "CHAOTIC"],
     "values": [0.5, 1.0, 1.8, 2.6]},                    # slot 2 (E)
    {"name": "FUEL",
     "labels": ["LOW", "STEADY", "RICH", "SURGING"],
     "values": [0.3, 0.65, 1.0, 1.5]},                   # slot 3 (R)
    {"name": "BAND MAP",
     "labels": ["LEFT-RIGHT", "RIGHT-LEFT", "CENTER-OUT",
                "EDGES-IN", "SCATTER", "CYCLE L-R", "CYCLE R-L"],
     "values": [0.0, 1.0, 2.0, 3.0, 4.0, 5.0, 6.0]},     # slot 4 (T)
    {"name": "HEAT",
     "labels": ["ASHES", "WARM", "HOT", "WHITE-HOT"],
     "values": [0.55, 0.75, 0.95, 1.25]},                # slot 5 (Y)
]

ACTIONS = {K.W: "action_recolor"}

_GLSL_DEFS = """
#define LAYER_COUNT   %d
#define BASE_HEIGHT   %.4f
#define HEIGHT_BASS   %.4f
#define HEIGHT_BEAT   %.4f
#define TOP_MARGIN    %.4f
#define LAT_SLOPE     %.4f
#define BASE_WIDEN    %.4f
#define FOOT_EXTRA    %.4f
#define FOOT_HOLD     %.4f
#define EQ_COLUMNS    %d
#define EQ_SPACING    %.4f
#define EQ_NARROW     %.4f
#define EQ_BAND_GAIN  %.4f
#define EQ_REST_MULT  %.4f
#define EQ_TOP_MARGIN %.4f
#define EQ_GAIN_0     %.4f
#define EQ_GAIN_1     %.4f
#define EQ_GAIN_2     %.4f
#define EQ_GAIN_3     %.4f
#define EQ_GAIN_4     %.4f
#define EQ_JUMP_0     %.4f
#define EQ_JUMP_1     %.4f
#define EQ_JUMP_2     %.4f
#define EQ_JUMP_3     %.4f
#define EQ_JUMP_4     %.4f
#define EQ_TEMPO_0    %.4f
#define EQ_TEMPO_1    %.4f
#define EQ_TEMPO_2    %.4f
#define EQ_TEMPO_3    %.4f
#define EQ_TEMPO_4    %.4f
#define EQ_SLIM_0     %.4f
#define EQ_SLIM_1     %.4f
#define EQ_SLIM_2     %.4f
#define EQ_SLIM_3     %.4f
#define EQ_SLIM_4     %.4f
#define EMBER_COUNT   %d
#define EMBER_RISE    %.4f
#define EMBER_RISE_SP %.4f
#define EMBER_RAD_LO  %.4f
#define EMBER_RAD_SP  %.4f
#define EMBER_GLOW    %.4f
#define EMBER_CORE    %.1f
#define EMBER_HALO    %.1f
#define EMBER_HBOOST  %.4f
#define EMBER_X_SPAN  %.4f
#define POOL_BASE     %.4f
#define POOL_BEAT     %.4f
#define POOL_BASS     %.4f
#define LAMP_BLOBS    %d
#define BLOB_X_SPAN   %.4f
#define BLOB_SPAWN_Y  %.4f
#define BLOB_TRAVEL   %.4f
#define BLOB_SPD_LO   %.4f
#define BLOB_SPD_SPAN %.4f
#define BLOB_RAD_LO   %.4f
#define BLOB_RAD_SPAN %.4f
#define BLOB_BIRTH    %.4f
#define BLOB_WOBBLE   %.4f
#define BLOB_WOB_RATE %.4f
#define BLOB_KERNEL   %.4f
#define ISO_LO        %.4f
#define ISO_HI        %.4f
#define AUDIO_GROW    %.4f
#define AUDIO_HEAT    %.4f
#define FAR_RADIUS    %.4f
#define MID_RADIUS    %.4f
#define NEAR_RADIUS   %.4f
#define FAR_DIM       %.4f
#define MID_DIM       %.4f
#define NEAR_DIM      %.4f
#define FAR_PARALLAX  %.4f
#define MID_PARALLAX  %.4f
#define NEAR_PARALLAX %.4f
#define FAR_COOL      %.4f
#define MID_COOL      %.4f
#define NEAR_COOL     %.4f
#define FAR_LIFT      %.4f
#define MID_LIFT      %.4f
#define NEAR_LIFT     %.4f
#define WIND_LEAN     %.4f
#define WIND_SCROLL   %.4f
#define SMOKE_OPAC    %.4f
#define SMOKE_CONTR   %.4f
#define CINDER_COUNT  %d
#define CINDER_SPEED  %.4f
#define CINDER_SPREAD %.4f
#define ASH_SPEED_MUL %.4f
#define CINDER_Y_SPAN %.4f
#define CINDER_CORE   %.1f
#define CINDER_HALO   %.1f
#define CINDER_FLICK  %.4f
#define ASH_TIGHT     %.1f
#define ASH_STRENGTH  %.4f
#define TURB_FREQ     %.4f
#define TURB_SCROLL   %.4f
#define TURB_AMP      %.4f
#define TURB_HI       %.4f
#define HEAT_RED_AT   %.4f
#define HEAT_ORANGE   %.4f
#define HEAT_YELLOW   %.4f
#define SHOULDER_GAIN %.4f
#define CAP_VALUE     %.4f
#define FLAME_CAP     %.4f
#define SPARKLE_COUNT %d
#define SPARK_COLS    %d
#define SPARK_ROWS    %d
#define PAL_HUE_SPAN  %.4f
#define HUE_BG_TINT   %.4f
""" % (LAYER_COUNT,
       BASE_HEIGHT, HEIGHT_BASS, HEIGHT_BEAT, TOP_MARGIN,
       LATERAL_SLOPE, BASE_WIDEN, FOOT_EXTRA, FOOT_HOLD,
       EQ_COLUMNS, EQ_SPACING, EQ_NARROW, EQ_BAND_GAIN,
       EQ_REST_MULT, EQ_TOP_MARGIN,
       EQ_GAINS[0], EQ_GAINS[1], EQ_GAINS[2], EQ_GAINS[3],
       EQ_GAINS[4],
       EQ_JUMP[0], EQ_JUMP[1], EQ_JUMP[2], EQ_JUMP[3], EQ_JUMP[4],
       EQ_NOISE_TEMPO[0], EQ_NOISE_TEMPO[1], EQ_NOISE_TEMPO[2],
       EQ_NOISE_TEMPO[3], EQ_NOISE_TEMPO[4],
       EQ_SLIM[0], EQ_SLIM[1], EQ_SLIM[2], EQ_SLIM[3], EQ_SLIM[4],
       EMBER_COUNT, EMBER_RISE, EMBER_RISE_SPAN,
       EMBER_RAD_LO, EMBER_RAD_SPAN, EMBER_GLOW,
       EMBER_CORE, EMBER_HALO, EMBER_HALO_BOOST, EMBER_X_SPAN,
       POOL_BASE, POOL_BEAT, POOL_BASS,
       LAMP_BLOBS, BLOB_X_SPAN, BLOB_SPAWN_Y, BLOB_TRAVEL,
       BLOB_SPEED_LO, BLOB_SPEED_SPAN,
       BLOB_RAD_LO, BLOB_RAD_SPAN, BLOB_BIRTH,
       BLOB_WOBBLE, BLOB_WOBBLE_RATE,
       BLOB_KERNEL, ISO_LO, ISO_HI, AUDIO_GROW, AUDIO_HEAT,
       LAYER_RADIUS[0], LAYER_RADIUS[1], LAYER_RADIUS[2],
       LAYER_DIM[0], LAYER_DIM[1], LAYER_DIM[2],
       LAYER_PARALLAX[0], LAYER_PARALLAX[1], LAYER_PARALLAX[2],
       LAYER_COOL[0], LAYER_COOL[1], LAYER_COOL[2],
       LAYER_LIFT[0], LAYER_LIFT[1], LAYER_LIFT[2],
       WIND_LEAN, WIND_SCROLL, SMOKE_OPACITY, SMOKE_CONTRAST,
       CINDER_COUNT, CINDER_SPEED, CINDER_SPEED_SPAN,
       ASH_SPEED_MULT, CINDER_Y_SPAN,
       CINDER_CORE, CINDER_HALO, CINDER_FLICK,
       ASH_TIGHT, ASH_STRENGTH,
       TURB_FREQ, TURB_SCROLL, TURB_AMP, TURB_HI,
       HEAT_RED_AT, HEAT_ORANGE_AT, HEAT_YELLOW_AT,
       SHOULDER_GAIN, CAP_VALUE, FLAME_ALPHA_CAP,
       SPARKLE_COUNT, SPARK_COLS, SPARK_ROWS,
       PAL_HUE_SPAN, HUE_BG_TINT)

# Low-end-GPU hardened noise: the shared sin()-hash in base.fbm
# quantizes into visible plateaus on weaker drivers (2060 "blocky"
# fire). These replacements are pure multiply hashes (precision-
# stable everywhere) with quintic blending and rotated octaves.
# Contained to the CAMPFIRE Q mode — other fields still call fbm().
NOISE_HARDENED = """
// precision-stable hash (Dave Hoskins style, no sin())
float dh11(float n) {
    n = fract(n * 0.1031);
    n *= n + 33.33;
    n *= n + n;
    return fract(n);
}
float dh21(vec2 p) {
    vec3 p3 = fract(vec3(p.xyx) * 0.1031);
    p3 += dot(p3, p3.yzx + 33.33);
    return fract((p3.x + p3.y) * p3.z);
}
// value noise on the dh21 lattice, quintic interpolation
float dnoise(vec3 x) {
    vec3 i = floor(x), f = fract(x);
    f = f * f * f * (f * (f * 6.0 - 15.0) + 10.0);
    float n = i.x + i.y * 157.0 + i.z * 113.0;
    float a = dh11(n);
    float b = dh11(n + 1.0);
    float c = dh11(n + 157.0);
    float d = dh11(n + 158.0);
    float e = dh11(n + 113.0);
    float g = dh11(n + 114.0);
    float h = dh11(n + 270.0);
    float k = dh11(n + 271.0);
    return mix(mix(mix(a, b, f.x), mix(c, d, f.x), f.y),
               mix(mix(e, g, f.x), mix(h, k, f.x), f.y), f.z);
}
// octave-rotating fbm: each octave's lattice is turned 37 deg
// so cell squares never align; octave count scales with u_q
// (high 4 / med-low 3) for tier-adaptive cost
const mat2 DROT = mat2(0.7986, 0.6018, -0.6018, 0.7986);
float dfbm(vec3 p) {
    float v = 0.0, a = 0.5;
    vec2 q = p.xy;
    int occ = (u_q > 0.8) ? 4 : 3;
    for (int i = 0; i < occ; i++) {
        v += a * dnoise(vec3(q, p.z));
        q = DROT * q * 2.03;
        a *= 0.5;
    }
    return v;
}
"""

FRAG_SRC = """
#version 330
""" + INTERACT_UNIFORMS + """
uniform float u_field;    // Q: 0 campfire 1 lamp 3 drift 4 eq
uniform float u_hueShift; // W: palette family base hue
uniform float u_sat;      // W: 1.0 normal, low = spectral desat
uniform vec3  u_layerHue; // W: per-layer hue offsets (far,mid,near)
uniform float u_turb;     // E: turbulence preset
uniform float u_fuel;     // R: fuel preset
uniform float u_dis;      // T: dissolve preset
uniform float u_heat;     // Y: tip temperature preset
uniform float u_disp;     // T: band-map pattern (EQ field layout)
in  vec2 v_uv;
out vec4 frag;
""" + COMMON_GLSL + _GLSL_DEFS + NOISE_HARDENED + """

// fire heat ramp: intensity 0..1 -> ash-red -> orange -> yellow-white
vec3 dfHeat(float e, float hoff) {
    e = clamp(e, 0.0, 1.0);
    vec3 ash    = hsv(fract(0.02 + hoff), 0.92, 0.55);
    vec3 orange = hsv(fract(0.07 + hoff), 0.95, 1.00);
    vec3 yellow = hsv(fract(0.12 + hoff), 0.55, 1.00);
    vec3 white  = vec3(1.0, 0.97, 0.90);
    vec3 c = mix(ash, orange, smoothstep(HEAT_RED_AT, HEAT_ORANGE, e));
    c = mix(c, yellow, smoothstep(HEAT_ORANGE, HEAT_YELLOW, e));
    c = mix(c, white, smoothstep(HEAT_YELLOW, 1.0, e * u_heat));
    // SPECTRAL family: collapse saturation, keep the ramp shape
    float g = dot(c, vec3(0.299, 0.587, 0.114));
    return mix(vec3(g), c, u_sat);
}

// per-column response traits: gain, jump, tempo, slim
float eqGain(int j) {
    return (j == 0) ? EQ_GAIN_0 : (j == 1) ? EQ_GAIN_1
         : (j == 2) ? EQ_GAIN_2 : (j == 3) ? EQ_GAIN_3 : EQ_GAIN_4;
}
float eqJump(int j) {
    return (j == 0) ? EQ_JUMP_0 : (j == 1) ? EQ_JUMP_1
         : (j == 2) ? EQ_JUMP_2 : (j == 3) ? EQ_JUMP_3 : EQ_JUMP_4;
}
float eqTempo(int j) {
    return (j == 0) ? EQ_TEMPO_0 : (j == 1) ? EQ_TEMPO_1
         : (j == 2) ? EQ_TEMPO_2 : (j == 3) ? EQ_TEMPO_3 : EQ_TEMPO_4;
}
float eqSlim(int j) {
    return (j == 0) ? EQ_SLIM_0 : (j == 1) ? EQ_SLIM_1
         : (j == 2) ? EQ_SLIM_2 : (j == 3) ? EQ_SLIM_3 : EQ_SLIM_4;
}

// full-scene sparkle: tiny audio-flickering glints scattered across
// the whole frame (all four FIELD modes), same voice as the embers
float renderSparkle(vec2 uv, float t, float sd, float heat,
                    float bright, float hueoff) {
    float acc = 0.0;
    for (int i = 0; i < SPARKLE_COUNT; i++) {
        float fi = float(i);
        float r1 = hash11(fi * 127.1 + sd * 517.0);
        float r2 = hash11(fi * 311.7 + sd * 113.0);
        float r3 = hash11(fi * 74.7 + sd * 269.0);
        float r4 = hash11(fi * 269.5 + sd * 383.0);
        // grid-cell anchor so sparkles tile the whole frame evenly
        float gx = mod(fi, SPARK_COLS) + r1;
        float gy = floor(fi / SPARK_COLS) + r2;
        vec2 anchor = vec2(gx / SPARK_COLS, gy / SPARK_ROWS)
                    - 0.5;
        anchor.x *= u_res.x / u_res.y;   // aspect-correct spread
        // slow individual drift
        anchor += vec2(sin(t * (0.2 + 0.4 * r3) + r4 * 9.0),
                       cos(t * (0.15 + 0.3 * r3) + r2 * 7.0))
                * 0.06;
        // audio-driven blink: each sparkle has its own phase and
        // rate; treble/beat push instantaneous brightness
        float blinkRate = 3.0 + 8.0 * r3;
        float blink = pow(max(sin(t * blinkRate + r4 * 40.0),
                              0.0), 4.0);
        float energy = bright * (0.4 + 0.6 * blink)
                     * (0.5 + 0.5 * heat);
        if (energy > 0.01) {
            vec2 dv = uv - anchor;
            float d2 = dot(dv, dv);
            float rad = 0.004 + 0.006 * r2;
            float core = exp(-d2 / (rad * rad) * 900.0);
            float halo = exp(-d2 / (rad * rad) * 90.0);
            acc += (core + 0.3 * halo) * energy;
        }
    }
    return acc;
}

void main() {
    float t = u_time;
    vec2 uv = v_uv - 0.5;
    uv.x *= u_res.x / u_res.y;

    float c0 = u_ch[0] * u_amt[0];
    float c1 = u_ch[1] * u_amt[1];
    float c2 = u_ch[2] * u_amt[2];
    float c4 = u_ch[4] * u_amt[4];

    float hueA = u_s[1];
    float bp = pow(u_beat, 1.5);
    float hoff = u_hueShift;
    float sd = fract(u_seed * 0.000731);   // per-seed scatter

    // ---- dark smoky backdrop with a warm pulsing glow ----
    vec3 col = hsv(fract(hueA + u_hueShift + HUE_BG_TINT
                         + PAL_HUE_SPAN * uv.y),
                   0.5,
                   0.018 + 0.05 * bp + 0.02 * c1);

    if (u_field > 3.5) {
        // ===============================================
        // EQ FLAMES — five flame columns left to right,
        // each mapped to its own frequency band (ch 0..4).
        // Columns REST short so the full tips stay inside
        // the frame; loud bands GROW the columns up toward
        // the top, and beats make them jump. Distinct
        // per-column character (bass lazy/tall, treble
        // slim/jumpy/fast). Embers launch with flickering
        // cores.
        // ===============================================
        float flick = TURB_HI * c4 * u_turb;
        float fire = 0.0;
        vec3 fireAcc = vec3(0.0);   // ADDITIVE: every column's light
        float colFx = 0.0;      // x of the winning column (embers)
        float colBand = 0.0;    // band of the winning column
        float colHueOff = 0.0;  // hue offset of the winning column
        float colHgt = 0.0;     // height of the winning column
        // BAND MAP (T): pattern position of each column 0..1
        // (which end of the spectrum a column represents, laid out
        // left-right / right-left / center-out / edges-in /
        // scatter). Bands 0..4 are interpolated smoothly across
        // the pattern so 24 columns ride 5 measurements richly,
        // distant columns dissolve into small flickers.
        for (int j = 0; j < EQ_COLUMNS; j++) {
            float fj = float(j);
            float w = fj / float(EQ_COLUMNS - 1);   // 0..1 along row
            // pattern position per T preset (u_disp = T value)
            float pi_ = w;
            if (u_disp > 0.5 && u_disp < 1.5) pi_ = 1.0 - w;
            else if (u_disp > 1.5 && u_disp < 2.5)
                pi_ = 1.0 - abs(w * 2.0 - 1.0);
            else if (u_disp > 2.5 && u_disp < 3.5)
                pi_ = abs(w * 2.0 - 1.0);
            else if (u_disp > 3.5 && u_disp < 4.5)
                pi_ = fract(w * 7.31 + u_seed * 0.0037);
            // CYCLE presets: band position scrolls horizontally,
            // sending the band-colour gradient sweeping across
            else if (u_disp > 4.5 && u_disp < 5.5)
                pi_ = fract(w + t * 0.12);
            else if (u_disp > 5.5)
                pi_ = fract(w - t * 0.12);
            // interpolate the 5 real bands along the pattern
            float bf = pi_ * 4.0;
            int b0 = int(min(bf, 3.0));
            float bw = clamp(bf - float(b0), 0.0, 1.0);
            float band = mix(u_ch[b0] * u_amt[b0],
                             u_ch[b0 + 1] * u_amt[b0 + 1], bw);
            float cxj = (w - 0.5) * float(EQ_COLUMNS - 1)
                      * EQ_SPACING;
            float lu = uv.x - cxj;

            // per-column character: gain + beat jumpiness
            // (interpolated along the pattern for continuity)
            float gjf = pi_ * 4.0;
            int gi = int(min(gjf, 3.0));
            float gw = clamp(gjf - float(gi), 0.0, 1.0);
            float gJ = mix(eqGain(gi), eqGain(gi + 1), gw);
            float jump = mix(eqJump(gi), eqJump(gi + 1), gw);
            float tempo = mix(eqTempo(gi), eqTempo(gi + 1), gw);
            float slim = mix(eqSlim(gi), eqSlim(gi + 1), gw)
                       * EQ_NARROW;

            // REST short (EQ_REST_MULT); bands + beats GROW it
            float height = BASE_HEIGHT * EQ_REST_MULT
                         + HEIGHT_BASS * u_fuel * band * gJ
                           * EQ_BAND_GAIN
                         + HEIGHT_BEAT * bp * jump
                           * (0.6 + 0.5 * band)
                         + 0.03 * u_rms;
            // staggered ceiling: per-column noise offset tips the
            // height cap so no shared horizontal shelf forms
            float cap = EQ_TOP_MARGIN
                      * (0.84 + 0.18 * hash11(fj * 911.7 + sd * 13.0))
                      + 0.06 * (hash11(fj * 47.3 + t * 0.11) - 0.5);
            height = min(height, cap);

            float fyC = clamp((uv.y + 0.5)
                             / max(height + 0.5, 0.05), 0.0, 1.2);

            // DISTANCE DISSOLVE: columns near the pattern ends
            // shrink to little flickering lights (thin, dim,
            // short) — the field fades into sparks at its edges
            float edge = smoothstep(0.0, 0.28, pi_)
                       * smoothstep(1.0, 0.72, pi_);
            slim *= mix(2.6, 1.0, edge);
            float dim = mix(0.22, 1.0, edge);
            height *= mix(0.35, 1.0, edge);

            // per-column noise: own seed offset AND own tempo,
            // so the bass column churns slowly while treble
            // flickers rapidly
            vec2 fp = vec2(lu, uv.y + 0.5 - t * TURB_SCROLL * 0.25);
            float n = fbm(vec3(fp * vec2(TURB_FREQ * 0.8, TURB_FREQ)
                               + vec2(0.0, -t * TURB_SCROLL * 0.35)
                               + vec2(fj * 13.7, fj * 7.1),
                               t * (0.8 + u_turb * 0.5) * tempo
                               + flick * 8.0 + fj * 3.3));

            float warp = (n - 0.5) * TURB_AMP * u_turb
                       * (0.4 + 0.8 * fyC);
            float xs = lu + warp;

            // campfire lateral rule (wide-foot curve), per column
            float fw = smoothstep(0.0, FOOT_HOLD, fyC);
            float widthFac = mix(1.0 / (BASE_WIDEN * FOOT_EXTRA),
                                 1.0, fw);
            float slope = LAT_SLOPE * slim * widthFac;
            float lateral = 1.0 - clamp(abs(xs) * slope, 0.0, 1.0);
            lateral = pow(lateral, 1.5);
            // feathered tip: long soft falloff + high-frequency
            // nibble so the top edge dissolves into wisps
            // asymptotic tip: never exactly zero, no visible
            // horizontal termination line anywhere
            float vert = (0.035 + 0.965
                          * (1.0 - smoothstep(0.45, 1.18, fyC)))
                       * (0.85 + 0.15
                          * hash11(floor(fyC * 22.0) * 7.31
                                   + fj * 3.1));
            // fine detail: a fast high-frequency field adds the
            // fibrous inner texture (tongue striations) that
            // separates real flame from a smooth blob
            float det = fbm(vec3(lu * 9.0, uv.y * 14.0
                                       - t * TURB_SCROLL * 1.1,
                                 t * 1.7 + fj * 2.9));
            float ragged = 0.55 + 0.6 * n
                         + 0.35 * (det - 0.5)
                         + u_dis * 0.45 * (n - 0.5);
            float cf = lateral * vert * ragged;
            // DRUMS PUMP EVERYTHING: full percussion energy
            // (bass + mid + beat) drives the body, voice/mids
            // carry the flame, treble adds crackle on top
            cf *= 0.65 + 0.55 * (c1 + 0.5 * c0 + 0.4 * bp);
            cf *= (0.9 + 0.4 * u_fuel) * (0.55 + 0.9 * band);
            cf *= dim;
            // each column tints its own light, added into the
            // shared pool — overlaps GLOW instead of occluding
            float cHue = mix(mix(u_layerHue.x, u_layerHue.y,
                                 w * 2.0),
                             u_layerHue.z,
                             max(w * 2.0 - 1.0, 0.0));
            fireAcc += dfHeat(cf * 1.35, hoff + cHue) * cf;
            if (cf > fire) {
                fire = cf;
                colFx = cxj;
                colBand = band;
                colHgt = height;
                colHueOff = cHue;
            }

            if (cf > fire) {
                fire = cf;
                colFx = cxj;
                colBand = band;
                colHgt = height;
                float w = fj / float(EQ_COLUMNS - 1);
                colHueOff = mix(mix(u_layerHue.x, u_layerHue.y,
                                    w * 2.0),
                                u_layerHue.z,
                                max(w * 2.0 - 1.0, 0.0));
            }
        }

        // central master flame: one broad campfire-style flame
        // anchored mid-screen behind the band field — fills the
        // hole where the interpolated bands sag in the middle
        float masterH = BASE_HEIGHT * 0.9
                      + HEIGHT_BASS * u_fuel * c1 * 0.9
                      + HEIGHT_BEAT * bp * 0.8;
        float fyM = clamp((uv.y + 0.5) / max(masterH + 0.5, 0.05),
                          0.0, 1.2);
        float mn = fbm(vec3(uv.x * TURB_FREQ * 0.8,
                            uv.y * TURB_FREQ
                            - t * TURB_SCROLL * 0.35,
                            t * (0.8 + u_turb * 0.5)));
        float mwarp = (mn - 0.5) * TURB_AMP * u_turb
                    * (0.4 + 0.8 * fyM);
        float mxs = uv.x + mwarp;
        float mslope = LAT_SLOPE
                     * mix(1.0 / (BASE_WIDEN * FOOT_EXTRA), 1.0,
                           smoothstep(0.0, FOOT_HOLD, fyM));
        float mlateral = 1.0 - clamp(abs(mxs) * mslope, 0.0, 1.0);
        mlateral = pow(mlateral, 1.5);
        float mvert = 0.035 + 0.965
                    * (1.0 - smoothstep(0.45, 1.18, fyM));
        float mcf = mlateral * mvert * (0.55 + 0.6 * mn);
        mcf *= 0.65 + 0.55 * (c1 + 0.5 * c0 + 0.4 * bp);
        mcf *= (0.9 + 0.4 * u_fuel);
        fireAcc += dfHeat(mcf * 1.35, hoff) * mcf * 0.9;

        // additive composite: the pooled light of ALL columns
        // (overlapping flames brighten together, no cut-out
        // occlusion), with a soft normal-blend floor so dark
        // pixels never wash out
        col = mix(col, col + fireAcc, FLAME_CAP);
        // hot inner core: strongest where combined light peaks
        float coreIn = exp(-abs(uv.x - colFx) * 18.0);
        col += dfHeat(min(fire * 1.9, 1.0), hoff + colHueOff)
             * coreIn * (0.3 + 0.5 * colBand) * 0.6;

        // ---- rising embers: bright flickering core + fuzzy
        // halo, sized by depth, tinted by their column hue
        for (int i = 0; i < EMBER_COUNT; i++) {
            float fi = float(i);
            float eh1 = hash11(fi * 311.47 + sd * 97.0);
            float eh2 = hash11(fi * 467.31 + sd * 139.0);
            float eh3 = hash11(fi * 601.73 + sd * 211.0);
            float depth = eh2;
            float rad = EMBER_RAD_LO + EMBER_RAD_SP * depth;
            float spd = (EMBER_RISE + EMBER_RISE_SP * eh1)
                      * (0.7 + 0.6 * depth)
                      * (0.6 + 0.7 * u_fuel);
            float life = fract(t * spd + eh3 * 7.0);
            float homeC = floor(eh1 * float(EQ_COLUMNS));
            homeC = min(homeC, float(EQ_COLUMNS - 1));
            float hcx = (homeC - 0.5 * float(EQ_COLUMNS - 1))
                      * EQ_SPACING;
            float ex = hcx
                     + sin(life * 9.0 + eh3 * 40.0)
                       * 0.07 * (0.4 + 0.6 * u_turb);
            float band2 = u_ch[int(homeC + 0.5)]
                        * u_amt[int(homeC + 0.5)];
            float eH = BASE_HEIGHT * EQ_REST_MULT
                     + HEIGHT_BASS * u_fuel * band2
                       * eqGain(int(homeC + 0.5)) * EQ_BAND_GAIN
                     + HEIGHT_BEAT * bp;
            float ey = -0.42 + life * (eH + 0.75);
            float fade = smoothstep(0.0, 0.12, life)
                       * (1.0 - smoothstep(0.75, 1.0, life));
            // flicker with the audio: treble + beat modulate
            float flic = 1.0 + CINDER_FLICK
                       * (0.5 * c4 + 0.5 * bp)
                       * sin(t * (14.0 + 9.0 * eh3) + eh3 * 80.0);
            float glow = (0.25 + EMBER_GLOW * life) * flic
                       * (0.55 + 0.45 * band2 + 0.15 * bp);
            float w2 = homeC / float(EQ_COLUMNS - 1);
            float eHue = hoff + mix(mix(u_layerHue.x, u_layerHue.y,
                                        w2 * 2.0),
                                    u_layerHue.z,
                                    max(w2 * 2.0 - 1.0, 0.0));
            float d2 = dot(uv - vec2(ex, ey), uv - vec2(ex, ey));
            // radius-scaled: bigger embers get fuzzier halos too
            float coreS = EMBER_CORE / (rad * rad * 2500.0 + 1.0);
            float haloS = EMBER_HALO / (rad * rad * 2500.0 + 1.0);
            col += dfHeat(clamp(glow, 0.0, 1.0), eHue)
                 * exp(-d2 * coreS) * fade * 1.2;
            col += dfHeat(clamp(glow * 0.7, 0.0, 1.0), eHue)
                 * exp(-d2 * haloS) * fade * EMBER_HBOOST;
        }
    } else if (u_field > 2.5) {
        // ===============================================
        // CINDER DRIFT — lazy windstorm. The smoke cloud is
        // contrast-sharpened (less blurry mist). Cinders are
        // bright points with a flickering audio-driven core
        // inside a fuzzy halo. Ash flecks move fastest.
        // ===============================================
        vec2 dp = vec2(uv.x + WIND_LEAN * uv.y, uv.y);
        vec2 fp = vec2(dp.x * 2.4 - t * WIND_SCROLL * 2.0,
                       uv.y * 3.0 - 0.5);
        float flick = TURB_HI * c4 * u_turb;
        float n2 = fbm(vec3(fp, t * 0.5 + flick * 4.0 + sd * 37.0));
        // sharpen: push the field away from mid-values
        n2 = clamp((n2 - 0.5) * SMOKE_CONTR + 0.5, 0.0, 1.0);
        float vert = 1.0 - smoothstep(0.15, 0.95, uv.y + 0.5);
        float gust = 1.0 + 0.35 * c4 * u_turb;
        float fire = vert * max(n2 - 0.30, 0.0) * 2.2
                   * gust * (0.7 + 0.6 * c1) * (1.0 + 0.25 * bp);
        vec3 flame = dfHeat(fire * 1.2, hoff);
        col = mix(col, flame,
                  clamp(fire * FLAME_CAP * SMOKE_OPAC, 0.0,
                        FLAME_CAP * SMOKE_OPAC));

        // drifting cinders (bright core + halo) + ash flecks
        for (int i = 0; i < CINDER_COUNT; i++) {
            float fi = float(i);
            float ph  = hash11(fi * 23.7 + sd * 5.0);
            float ph2 = hash11(fi * 71.3 + sd * 191.0);
            float ph3 = hash11(fi * 131.9 + sd * 277.0);
            float cSpd = CINDER_SPEED
                       + CINDER_SPREAD * (ph2 - 0.5) * 2.0;
            float life = fract(t * cSpd + ph * 9.0);
            float cx = -1.1 + life * 2.2
                     + WIND_LEAN * (hash11(fi * 3.3 + sd) - 0.5);
            float cy = (ph3 - 0.5) * CINDER_Y_SPAN
                     + sin(life * 7.0 + ph * 40.0) * 0.06;
            float fade = (1.0 - life) * life * 4.0;
            float dc = length(uv - vec2(cx, cy));
            float pick = ph2 * 2.5 - 0.25;
            vec3 lh = (pick < 0.5) ? vec3(u_layerHue.x)
                    : (pick < 1.5) ? vec3(u_layerHue.y)
                                   : vec3(u_layerHue.z);
            float cHue = hoff + lh.x
                       + (cy * 0.5) * (u_layerHue.z - u_layerHue.x);
            // audio-flickering bright core: treble and beat
            // pump a fast stutter on top of a steady point
            float flic = 1.0 + CINDER_FLICK
                       * (0.5 * c4 + 0.5 * bp)
                       * sin(t * (16.0 + 10.0 * ph) + ph * 90.0);
            float bright = 0.9 * flic * (0.4 + 0.6 * c0)
                         * (0.5 + 0.6 * u_dis);
            col += dfHeat(clamp(bright, 0.0, 1.0), cHue)
                 * exp(-dc * dc * CINDER_CORE) * fade;
            col += dfHeat(clamp(bright * 0.5, 0.0, 1.0), cHue)
                 * exp(-dc * dc * CINDER_HALO) * fade
                 * (0.25 + 0.35 * u_dis);
            // ash fleck: same lane, faster life phase
            float aLife = fract(t * cSpd * ASH_SPEED_MUL
                                + ph * 9.0 + 0.4);
            float ax = -1.1 + aLife * 2.2
                     + WIND_LEAN * (hash11(fi * 3.3 + sd) - 0.5);
            float ay = cy + 0.15;
            float da = length(uv - vec2(ax, ay));
            col *= 1.0 - ASH_STRENGTH
                      * exp(-da * da * ASH_TIGHT) * fade * u_dis;
        }
    } else if (u_field > 0.5 && u_field < 1.5) {
        // ===============================================
        // LAVA LAMP — molten pool at the base, globs in
        // three depth layers rising slowly and wobbling in
        // a shared coherent field. Blobs SPAWN BELOW THE
        // SCREEN and INFLATE smoothly through their first
        // moments (BLOB_BIRTH) — they float in from off-
        // screen and read as bubbling up out of the ground,
        // never popping into existence. Audio response is
        // subtle: whisper of radius growth and a slight
        // warmth shift on the near layer only.
        // ===============================================
        float poolH = POOL_BASE + POOL_BEAT * bp + POOL_BASS * c0;
        float pm = clamp(1.0 - (uv.y + 0.5) / poolH, 0.0, 1.0);
        float poolGlow = pm * pm * (0.5 + 0.6 * c0);
        col = mix(col, dfHeat(clamp(0.35 + 0.5 * poolGlow, 0.0, 1.0),
                              hoff),
                  clamp(poolGlow, 0.0, 0.9));

        vec2 wob = vec2(
            fbm(vec3(0.0, uv.y * 0.8, t * BLOB_WOB_RATE + sd * 61.0)),
            fbm(vec3(5.2, uv.y * 0.8, t * BLOB_WOB_RATE + sd * 17.0))
        ) - 0.5;

        float fLayer[LAYER_COUNT];
        fLayer[0] = 0.0; fLayer[1] = 0.0; fLayer[2] = 0.0;

        for (int i = 0; i < LAMP_BLOBS; i++) {
            float fi = float(i);
            float r1 = hash11(fi * 137.31 + sd * 517.0);
            float r2 = hash11(fi * 271.83 + sd * 113.0);
            float r3 = hash11(fi * 397.79 + sd * 269.0);
            float r4 = hash11(fi * 541.93 + sd * 383.0);
            float layer = floor(r1 * 3.0 + 0.5 * fract(fi * 0.618));
            layer = clamp(layer, 0.0, 2.0);

            float spd = BLOB_SPD_LO + BLOB_SPD_SPAN * r2;
            float life = fract(t * spd + r3 * 7.0);
            float bx = (r4 - 0.5) * BLOB_X_SPAN;
            // spawn BELOW the screen; the climb carries it in
            float by = BLOB_SPAWN_Y + life * BLOB_TRAVEL;

            float lRad, lPar;
            if (layer < 0.5)      { lRad = FAR_RADIUS;
                                    lPar = FAR_PARALLAX; }
            else if (layer < 1.5) { lRad = MID_RADIUS;
                                    lPar = MID_PARALLAX; }
            else                  { lRad = NEAR_RADIUS;
                                    lPar = NEAR_PARALLAX; }

            vec2 wc = wob * BLOB_WOBBLE * lPar
                    * (0.3 + life) * (0.6 + 0.8 * u_turb);
            // birth envelope: inflate smoothly over the first
            // BLOB_BIRTH of life — bubbling up out of the ground
            float birth = smoothstep(0.0, BLOB_BIRTH, life);
            float rad = (BLOB_RAD_LO + BLOB_RAD_SPAN * r2)
                      * lRad
                      * birth
                      * (1.0 + AUDIO_GROW * (0.6 * bp + 0.5 * c0))
                      * (1.0 - 0.3 * life * u_dis);
            vec2 dv = uv - (vec2(bx, by) + wc);
            float q = dot(dv, dv) / (rad * rad + 1e-5);
            float contrib = exp(-q * BLOB_KERNEL);
            int li = int(layer + 0.5);
            fLayer[li] += contrib;
        }

        float tn = fbm(vec3(uv * 5.0, t * 0.6)) - 0.5;

        float hFar = hoff + u_layerHue.x + FAR_COOL;
        float hMid = hoff + u_layerHue.y + MID_COOL;
        float hNear = hoff + u_layerHue.z + NEAR_COOL;

        float bFar = smoothstep(ISO_LO, ISO_HI,
                                fLayer[0] - u_dis * tn * 0.8);
        col = mix(col, dfHeat(clamp(bFar * 0.9 + FAR_LIFT, 0.0, 1.0),
                              hFar) * FAR_DIM,
                  clamp(bFar * 0.7, 0.0, 0.7));
        float bMid = smoothstep(ISO_LO, ISO_HI,
                                fLayer[1] - u_dis * tn * 0.8);
        col = mix(col, dfHeat(clamp(bMid * 0.9 + MID_LIFT, 0.0, 1.0),
                              hMid) * MID_DIM,
                  clamp(bMid * 0.8, 0.0, 0.8));
        float bNear = smoothstep(ISO_LO, ISO_HI,
                                 fLayer[2] - u_dis * tn * 0.8);
        float e2 = clamp(bNear * 0.85 + NEAR_LIFT
                         + AUDIO_HEAT * u_heat * (0.4 * bp + 0.4 * c0),
                         0.0, 1.0);
        col = mix(col, dfHeat(e2, hNear),
                  clamp(bNear * 0.9, 0.0, 0.9));
        col += dfHeat(min(e2 + 0.3, 1.0), hNear)
             * smoothstep(1.0, 1.8, fLayer[2]) * 0.2 * c0;
    } else {
        // ===============================================
        // CAMPFIRE — fbm flame field from the bottom edge.
        // Widened foot, unchanged tip. Rising embers with
        // bright flickering cores in fuzzy halos, sized by
        // depth, tinted by the palette layers.
        // ===============================================
        float height = BASE_HEIGHT
                     + HEIGHT_BASS * u_fuel * c0
                     + HEIGHT_BEAT * bp
                     + 0.03 * u_rms;
        height = min(height, TOP_MARGIN);

        float fy = clamp((uv.y + 0.5) / max(height + 0.5, 0.05),
                         0.0, 1.2);

        float flick = TURB_HI * c4 * u_turb;
        vec2 fp = vec2(uv.x, uv.y + 0.5 - t * TURB_SCROLL * 0.25);
        float n = dfbm(vec3(fp * vec2(TURB_FREQ * 0.8, TURB_FREQ)
                           + vec2(0.0, -t * TURB_SCROLL * 0.35),
                           t * (0.8 + u_turb * 0.5) + flick * 8.0));

        float warp = (n - 0.5) * TURB_AMP * u_turb
                   * (0.4 + 0.8 * fy);
        float xs = uv.x + warp;

        // asymmetric width: wide foot held over FOOT_HOLD of the
        // height, easing to the UNCHANGED tip width above it —
        // reads as a grounded fire blending into its foundation
        float fw = smoothstep(0.0, FOOT_HOLD, fy);
        float widthFac = mix(1.0 / (BASE_WIDEN * FOOT_EXTRA), 1.0, fw);
        float slope = LAT_SLOPE * widthFac;
        float lateral = 1.0 - clamp(abs(xs) * slope, 0.0, 1.0);
        lateral = pow(lateral, 1.5);
        // asymptotic tip: the falloff never reaches exactly zero,
        // so the flame can never draw a visible horizontal edge —
        // it just fades into invisibility
        float vert = 0.035 + 0.965 * (1.0 - smoothstep(0.55, 1.05, fy));
        float det = fbm(vec3(uv.x * 9.0, uv.y * 14.0
                             - t * TURB_SCROLL * 1.1,
                             t * 1.7));
        float ragged = 0.55 + 0.6 * n
                     + 0.35 * (det - 0.5)
                     + u_dis * 0.45 * (n - 0.5);
        float fire = lateral * vert * ragged;
        // DRUMS PUMP EVERYTHING (max-crackle calibration):
        // percussion (bass + beat) pumps the body, mids/voice
        // carry the flame, treble crackles on top
        fire *= 0.65 + 0.7 * (c1 + 0.5 * c0 + 0.4 * bp);
        fire *= (0.9 + 0.4 * u_fuel);

        vec3 flame = dfHeat(fire * 1.35, hoff);
        col = mix(col, flame, clamp(fire * FLAME_CAP, 0.0, FLAME_CAP));

        float coreIn = exp(-abs(xs) * 26.0) * vert;
        col += dfHeat(min(fire * 1.9 + coreIn * 0.4, 1.0), hoff)
             * coreIn * (0.3 + 0.5 * c0) * 0.6;

        // ---- rising embers: bright flickering core + fuzzy
        // halo, sized by depth, tinted by family layers
        for (int i = 0; i < EMBER_COUNT; i++) {
            float fi = float(i);
            float eh1 = hash11(fi * 311.47 + sd * 97.0);
            float eh2 = hash11(fi * 467.31 + sd * 139.0);
            float eh3 = hash11(fi * 601.73 + sd * 211.0);
            float depth = eh2;
            float rad = EMBER_RAD_LO + EMBER_RAD_SP * depth;
            float spd = (EMBER_RISE + EMBER_RISE_SP * eh1)
                      * (0.7 + 0.6 * depth)
                      * (0.6 + 0.7 * u_fuel);
            float life = fract(t * spd + eh3 * 7.0);
            float lx = (eh1 - 0.5) * 0.5;
            float ex = lx
                     + sin(life * 9.0 + eh3 * 40.0)
                       * 0.07 * (0.4 + 0.6 * u_turb);
            float ey = -0.42 + life * (height + 0.75);
            float fade = smoothstep(0.0, 0.12, life)
                       * (1.0 - smoothstep(0.75, 1.0, life));
            // audio-flickering core
            float flic = 1.0 + CINDER_FLICK
                       * (0.5 * c4 + 0.5 * bp)
                       * sin(t * (14.0 + 9.0 * eh3) + eh3 * 80.0);
            float glow = (0.25 + EMBER_GLOW * life) * flic
                       * (0.55 + 0.45 * c0 + 0.15 * bp);
            float pick = clamp(depth * 2.0 + life * 0.6, 0.0, 2.0);
            float eHue = hoff + mix(mix(u_layerHue.x, u_layerHue.y,
                                        min(pick, 1.0)),
                                    u_layerHue.z,
                                    max(pick - 1.0, 0.0));
            float d2 = dot(uv - vec2(ex, ey), uv - vec2(ex, ey));
            // radius-scaled: bigger embers get fuzzier halos too
            float coreS = EMBER_CORE / (rad * rad * 2500.0 + 1.0);
            float haloS = EMBER_HALO / (rad * rad * 2500.0 + 1.0);
            col += dfHeat(clamp(glow, 0.0, 1.0), eHue)
                 * exp(-d2 * coreS) * fade * 1.2;
            col += dfHeat(clamp(glow * 0.7, 0.0, 1.0), eHue)
                 * exp(-d2 * haloS) * fade * EMBER_HBOOST;
        }
    }

    // ---- full-scene sparkle: glints over the whole frame ----
    {
        float sparkE = 0.62 + 1.0 * bp + 1.25 * c4;
        float sparkle = renderSparkle(uv, t, sd, u_heat * 0.4,
                                      sparkE, hoff);
        vec3 sparkC = dfHeat(clamp(sparkE * 0.8, 0.0, 1.0), hoff);
        col += sparkC * sparkle;
    }

    // soft global shoulder, then cap — no white blowout
    col = col / (1.0 + SHOULDER_GAIN
                 * max(max(col.r, col.g), col.b));
    frag = vec4(clamp(col, vec3(0.0), vec3(CAP_VALUE)), 1.0);
}
"""

class DigitalFireScene(Scene):
    scene_id = "digitalfire"
    display_name = "Digital Fire"
    default_params = (1.0, 0.07, 0.5, 1.2)
    OPTS = OPTS
    ACTIONS = ACTIONS
    interactive = True
    FRAG_SRC = FRAG_SRC

    def __init__(self):
        super().__init__()
        self.family = 0       # index into FAMILY_NAMES
        self.jitter = 0.0     # fresh-shade wiggle per re-roll

    def action_recolor(self, app):
        self.family = random.randrange(len(FAMILY_NAMES))
        self.jitter = random.uniform(-FAMILY_JITTER, FAMILY_JITTER)

    def action_slot_label(self, slot):
        if slot == 1:
            return "%s" % FAMILY_NAMES[self.family]
        return "-"

    def bind_uniforms(self, prog, app, vals, data, now):
        super().bind_uniforms(prog, app, vals, data, now)
        fam = self.family
        self._set(prog, "u_field", app.mode_value(0))
        self._set(prog, "u_hueShift", FAMILY_HUE[fam] + self.jitter)
        off = FAMILY_LAYER_OFF[fam]
        self._set(prog, "u_layerHue", (off[0], off[1], off[2]))
        self._set(prog, "u_sat", FAMILY_SAT[fam])
        self._set(prog, "u_turb", app.mode_value(2))
        self._set(prog, "u_fuel", app.mode_value(3))
        self._set(prog, "u_dis", app.mode_value(4))
        self._set(prog, "u_heat", app.mode_value(5))
        self._set(prog, "u_disp", app.mode_value(4))
