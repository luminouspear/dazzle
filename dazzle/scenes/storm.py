# dazzle/scenes/storm.py
# 27: THE STORM — weather-mode storm over a neon sea.
# E (WEATHER) picks conditions: BLANK (sea only), SUNRISE (horizon
# glow + faint god rays from the not-yet-risen sun), STARLIT (evening
# gradient + treble-twinkling stars), RAIN, RAIN+BOLTS.
# Q (INTENSITY) scales everything active: rain speed/density, sea
# heave, wind strength — and the number of concurrent bolts (1 at
# LIGHT up to 5 at TEMPEST). R (RESPONSE) is the single global
# responsiveness dial for whatever is on screen (highest adds sea
# ghosting). T (WIND) is wind direction — rain leans with it, sea
# drifts with it (scaled by intensity and slewed so the water feels
# heavy); calm wind leaves the sea rolling in place. Bolts still pair
# cloud banks to sea layers front-to-back, shrink and dim with depth,
# max-blend, and never trail; raindrops streak-trail briefly.
# Colors: app HUE tints the sea/rain/bolts with a much wider spread;
# W cycles the sea color rule (MONO / RAMP / DISTINCT / PULSE) now
# with stronger per-layer separation and complementary accents;
# clouds are dark complementary silhouettes. Y (GLOW) dims/brightens
# the background mode's mood (sun, stars, sky gradient).
#
# CONTROLS:
#   Q INTENSITY — LIGHT / STORM / HEAVY / TEMPEST (global scale +
#                 bolt count 1..5)
#   W COLOR     — action: cycle MONO / RAMP / DISTINCT / PULSE
#   E WEATHER   — BLANK / SUNRISE / STARLIT / RAIN / RAIN+BOLTS
#   R RESPONSE  — CALM / LIVE / HOT / GHOSTED (global music response)
#   T WIND      — OFF / FALL / SLANT W / SLANT E / HARD W / HARD E /
#                 RANDOM (rain + sea drift; RANDOM swings with music)
#   Y GLOW      — DIM / FAINT / GLOW / RADIANT (background mood gain)
#
# NOTE: OPTS is index-aligned to the MODE_KEYS letters (Q=0 W=1 E=2
# R=3 T=4 Y=5). W is claimed by ACTIONS, so slot 1 is a placeholder.
import math
import random
import numpy as np

from pyglet.window import key as K

from .base import Scene, COMMON_GLSL, INTERACT_UNIFORMS

# ------------------------------------------------------------------
# NAMED CONSTANTS — tuning dials (no magic numbers in logic).
# ------------------------------------------------------------------

MAXE = 128                # segment capacity per frame (bolt + rain)
                          # budget at TEMPEST: 5 bolts x 14 = 70 +
                          # rain up to ~40 = ~110, fits with margin.
                          # (was 150: register pressure hurt occupancy)
RAIN_CAP = 64             # max simultaneous raindrops
RIP_SLOTS = 20            # splash slots (rain + bolt groundings)
SPK_SLOTS = 24            # impact spark slots
SPK_LIFE = 0.30           # spark lifetime (seconds)
TRAIL_KEEP = 40           # remembered landing points (det targets)
TRAIL_TTL = 1.6           # seconds a landing point stays det-target
BEAT_DET_COOL = 0.3       # min seconds between beat detonations

# --- vertical layout ---
HORIZON = 0.38            # sea surface starts 38% up
SEA_FLOOR = 0.16          # crest base of the FRONT sea layer
SEA_BOTTOM = 0.02         # front-zone floor (pass-through)
FRONT_DP = 0.85           # drops deeper than this pass through

# --- weather modes (E) ---
WX_BLANK = 0.0
WX_SUNRISE = 1.0
WX_STARLIT = 2.0
WX_RAIN = 3.0
WX_BOLTS = 4.0

# --- sunrise (horizon glow + faint god rays) ---
SUN_GLOW_H = 0.09         # vertical reach of the horizon glow
SUN_GLOW_GAIN = 0.35
SUN_HUE_OFF = 0.08        # warm offset from the base hue
RAY_FREQ = 90.0           # angular frequency of the light shafts
RAY_WOBBLE = 2.3          # spatial wobble of the shafts
RAY_REACH = 0.45          # how far rays climb above the horizon
RAY_GAIN = 0.10           # max ray brightness (faint)

# --- starlit sky ---
SKY_GRAD = 0.045          # evening gradient (dark top -> lit horizon)
STAR_DENSITY = 0.55
STAR_SIZE = 0.0022
STAR_GRID = 160.0

# --- clouds (dark complementary silhouettes) ---
CLD_N = 5
CLD_TOP = 1.10
CLD_BASE_FAR = 0.90
CLD_BASE_NEAR = 1.00
CLD_REGION_LO = 0.84     # lowest y clouds can reach (region guard)
CLD_AMP_FAR = 0.010
CLD_AMP_NEAR = 0.028
CLD_FREQ = 2.6
CLD_SPEED = 0.06
CLD_VAL = 0.10            # silhouette darkness (value)
CLD_SAT = 0.45            # complementary tint saturation
CLD_ALPHA = 0.70          # translucency (sea shows through)

# --- sea layers (one per EQ band, far -> near) ---
SEA_N = 5
SEA_FREQ_FAR = 1.6
SEA_FREQ_NEAR = 3.2
SEA_SPD_FAR = 0.06
SEA_SPD_NEAR = 0.30
SEA_PHASE_STEP = 1.7
SEA_DRIFT_PARALLAX = 2.2
SEA_BODY_FAR = 0.055
SEA_BODY_NEAR = 0.14
SEA_TONE_STEP = 0.055     # widened per-layer tone spread (RAMP)
SEA_HUE_STEP = 0.075      # widened per-layer hue shift (DISTINCT)
SEA_PULSE_HUE = 0.22      # widened hue wobble (PULSE)
SEA_SAT = 0.8
SEA_ALPHA = 0.88
SEA_CNT_GAP = 0.010
SEA_CNT_N = 3
SEA_CNT_DECAY = 0.5
SEA_AMP_PULSE = 0.8
SEA_ROLL = 1.6
SEA_CREST_MARGIN = 0.10   # sky-side margin for the highest sea crest
SEA_GHOST_SMEAR = 4
SEA_GHOST_GAIN = 0.25
SEA_ACCENT = 0.45         # complementary accent mix on contours

# --- cel shading ---
CEL_STEPS = 5.0

# --- lightning ---
BOLT_SEGS = 26
BOLT_WOBBLE = 0.014
BOLT_WOBBLE_MAX = 0.020
BOLT_LEAN = 0.005
BOLT_DEPTH_DIM = 0.55
BOLT_SCALE_MIN = 0.35
BOLT_SEGS = 14            # was 26: 5 bolts x 26 blew past MAXE (96);
                          # 14 keeps bolts whole inside the budget
MAX_BOLTS = 5              # hard ceiling at TEMPEST (per header: 1..5)
STRIKE_LIFE = 0.55
STRIKE_PULSE = 1.2
STRIKE_RATE_BASE = 4.2
STRIKE_COOLDOWN = 0.9
BOLT_HUE_JITTER = 0.22    # widened bolt tint spread

# --- rain physics ---
RAIN_SIZE = 1.0
RAIN_GRAV = 0.55
RAIN_V0 = 0.10
RAIN_SPEED_LO = 0.55
RAIN_SPEED_HI = 1.35
RAIN_DENS_LO = 0.95
RAIN_DENS_HI = 0.65
RAIN_STREAK_K = 0.030
RAIN_STREAK_MAX = 0.075
RAIN_DEPTH_SPEED = 0.5
RAIN_DEPTH_DIM = 0.3
RAIN_DEPTH_STREAK = 0.35
RAIN_GAIN = 0.5
RAIN_SPAWN_TOP = 1.12
RAIN_SPAWN_SPAN = 0.30
RAIN_SPAWN_MARGIN = 0.10
RAIN_STREAK_CHANCE = 0.20
RAIN_TRAIL_LIFE_MIN = 0.10
RAIN_TRAIL_LIFE_MAX = 0.50
RAIN_HUE_JITTER = 0.12    # widened rain tint spread

# --- wind sweep / sea drift ---
WIND_SWEEP_GAIN = 0.55
DRIFT_SLEW = 1.2          # 1/s: sea drift eases toward its target
DRIFT_GAIN = 1.6          # wind x intensity x this = sea drift

# --- splash rings ---
RIP_LIFE = 1.1
RIP_STR_RAIN = 1.0
RIP_STR_BEAT = 1.6
RIP_STR_BOLT = 2.0
POOL_R_NEAR = 0.13
POOL_R_FAR = 0.02
POOL_ELLIPSE_NEAR = 0.55
POOL_ELLIPSE_FAR = 0.16
POOL_RING = 110.0
POOL_FILL = 8.0

# --- bolt brightness ---
PAINT_BASE = 0.9
PAINT_BASS = 0.55
BEAT_PAINT = 0.28

HUE_SAT = 0.8
SHOULDER_GAIN = 0.05
CAP_VALUE = 0.95
TRAIL_FLOOR = 0.005

# --- Y trails: per-frame decay factors (LINGER ~ 0.5 s) ---
TRAIL_OFF = 0.0
TRAIL_SHORT = 0.10
TRAIL_TRACE = 0.55
TRAIL_LINGER = 0.72

# --- W color modes ---
COLOR_MODES = ["MONO", "RAMP", "DISTINCT", "PULSE"]

# --- Y glow levels (background mood gain) ---
GLOW_LEVELS = [0.35, 0.7, 1.0, 1.5]

OPTS = [
    {"name": "INTENSITY",
     "labels": ["LIGHT", "STORM", "HEAVY", "TEMPEST"],
     "values": [0.5, 0.8, 1.1, 1.45]},                    # slot 0 (Q)
    {"name": "-", "labels": ["-"], "values": [0.0]},     # slot 1 (W action)
    {"name": "WEATHER",
     "labels": ["BLANK", "SUNRISE", "STARLIT", "RAIN",
                "RAIN+BOLTS"],
     "values": [WX_BLANK, WX_SUNRISE, WX_STARLIT,
                WX_RAIN, WX_BOLTS]},                      # slot 2 (E)
    {"name": "RESPONSE",
     "labels": ["CALM", "LIVE", "HOT", "GHOSTED"],
     "values": [0.3, 0.75, 1.2, 1.8]},                    # slot 3 (R)
    {"name": "WIND",
     "labels": ["OFF", "FALL", "SLANT W", "SLANT E",
                "HARD W", "HARD E", "RANDOM"],
     "values": [9.0, 0.0, 0.28, -0.28, 0.55, -0.55, 7.5]},
                                                          # slot 4 (T)
    {"name": "GLOW",
     "labels": ["DIM", "FAINT", "GLOW", "RADIANT"],
     "values": GLOW_LEVELS},                              # slot 5 (Y)
]

ACTIONS = {K.W: "action_cycle_color"}


def sea_y(dp):
    """Sea-surface y for a depth proxy dp (0 = horizon, 1 = front)."""
    return HORIZON * (1.0 - (HORIZON - SEA_FLOOR) * dp)


def cloud_base(depth):
    """Cloud-bank bottom edge for depth (1 = nearest, 0 = farthest)."""
    return CLD_BASE_FAR + (CLD_BASE_NEAR - CLD_BASE_FAR) * depth


_GLSL_DEFS = """
#define MAXE             %d
#define RAIN_SIZE        %.4f
#define RIP_SLOTS        %d
#define SPK_SLOTS        %d
#define SPK_LIFE         %.4f
#define RIP_LIFE         %.4f
#define HORIZON          %.4f
#define SEA_FLOOR        %.4f
#define HUE_SAT          %.3f
#define CEL_STEPS        %.2f
#define WX_STARLIT       %.1f
#define WX_RAIN          %.1f
#define WX_BOLTS         %.1f
#define SUN_GLOW_H       %.4f
#define SUN_GLOW_GAIN    %.4f
#define SUN_HUE_OFF      %.4f
#define RAY_FREQ         %.2f
#define RAY_WOBBLE       %.2f
#define RAY_REACH        %.4f
#define RAY_GAIN         %.4f
#define SKY_GRAD         %.4f
#define STAR_DENSITY     %.4f
#define STAR_SIZE        %.4f
#define STAR_GRID        %.2f
#define CLD_N            %d
#define CLD_TOP          %.4f
#define CLD_BASE_FAR     %.4f
#define CLD_BASE_NEAR    %.4f
#define CLD_AMP_FAR      %.4f
#define CLD_AMP_NEAR     %.4f
#define CLD_REGION_LO    %.4f
#define CLD_FREQ         %.4f
#define CLD_SPEED        %.4f
#define CLD_VAL          %.4f
#define CLD_SAT          %.4f
#define CLD_ALPHA        %.4f
#define SEA_N            %d
#define SEA_FREQ_FAR     %.4f
#define SEA_FREQ_NEAR    %.4f
#define SEA_SPD_FAR      %.4f
#define SEA_SPD_NEAR     %.4f
#define SEA_PHASE_STEP   %.4f
#define SEA_DRIFT_PLX    %.4f
#define SEA_BODY_FAR     %.4f
#define SEA_BODY_NEAR    %.4f
#define SEA_TONE_STEP    %.4f
#define SEA_HUE_STEP     %.4f
#define SEA_PULSE_HUE    %.4f
#define SEA_SAT          %.4f
#define SEA_CNT_GAP      %.4f
#define SEA_CNT_N        %d
#define SEA_CNT_DECAY    %.4f
#define SEA_AMP_PULSE    %.4f
#define SEA_ROLL         %.4f
#define SEA_CREST_MARGIN %.4f

// 2-octave fbm: sea/cloud shaping only needs broad forms; dropping
// the 3rd octave saves 8 hash evaluations per call and the sea +
// cloud loops together run this 10x per pixel.
float fbm2(vec3 p) {
    float v = 0.5 * noise(p);
    p *= 2.03;
    v += 0.25 * noise(p);
    return v * 1.3333;      // renormalize to the fbm(3-oct) range
}
// 3-octave = base fbm, kept under its own name for clouds so the
// silhouette stays as rich as before
float fbm3(vec3 p) { return fbm(p); }
#define SEA_ALPHA        %.4f
#define SEA_GHOST_SMEAR  %d
#define SEA_GHOST_GAIN   %.4f
#define SEA_ACCENT       %.4f
#define POOL_ELL_NEAR    %.4f
#define POOL_ELL_FAR     %.4f
#define POOL_RING        %.2f
#define POOL_FILL        %.2f
#define TRAIL_FLOOR      %.4f
#define SHOULDER_GAIN    %.3f
#define CAP_VALUE        %.3f
""" % (MAXE, RAIN_SIZE, RIP_SLOTS, SPK_SLOTS, SPK_LIFE, RIP_LIFE,
       HORIZON, SEA_FLOOR, HUE_SAT, CEL_STEPS,
       WX_STARLIT, WX_RAIN, WX_BOLTS,
       SUN_GLOW_H, SUN_GLOW_GAIN, SUN_HUE_OFF,
       RAY_FREQ, RAY_WOBBLE, RAY_REACH, RAY_GAIN,
       SKY_GRAD, STAR_DENSITY, STAR_SIZE, STAR_GRID,
       CLD_N, CLD_TOP, CLD_BASE_FAR, CLD_BASE_NEAR, CLD_AMP_FAR,
       CLD_AMP_NEAR, CLD_REGION_LO, CLD_FREQ, CLD_SPEED, CLD_VAL,
       CLD_SAT, CLD_ALPHA,
       SEA_N, SEA_FREQ_FAR, SEA_FREQ_NEAR, SEA_SPD_FAR, SEA_SPD_NEAR,
       SEA_PHASE_STEP, SEA_DRIFT_PARALLAX, SEA_BODY_FAR, SEA_BODY_NEAR,
       SEA_TONE_STEP, SEA_HUE_STEP, SEA_PULSE_HUE, SEA_SAT,
       SEA_CNT_GAP, SEA_CNT_N, SEA_CNT_DECAY, SEA_AMP_PULSE,
       SEA_ROLL, SEA_CREST_MARGIN, SEA_ALPHA, SEA_GHOST_SMEAR,
       SEA_GHOST_GAIN,
       SEA_ACCENT,
       POOL_ELLIPSE_NEAR, POOL_ELLIPSE_FAR, POOL_RING, POOL_FILL,
       TRAIL_FLOOR, SHOULDER_GAIN, CAP_VALUE)

FRAG_SRC = """
#version 330
""" + INTERACT_UNIFORMS + COMMON_GLSL + _GLSL_DEFS + """
uniform sampler2D u_prev;
uniform float u_hueShift;   // base hue (sea/rain/bolt tint)
uniform float u_dim;        // global brightness (GLOW param)
uniform float u_resp;       // R: global responsiveness
uniform float u_ghost;      // 1.0 => GHOSTED response level
uniform float u_bgGain;     // Y: background mood gain
uniform float u_weather;    // E: 0 blank .. 4 rain+bolts
uniform float u_cmode;      // W: sea color mode (0 mono .. 3 pulse)
uniform float u_drift;      // slewed sea drift (wind x intensity)
uniform float u_wind;       // raw wind slant (rain lean, clouds)
uniform float u_ripple;     // splash gain
uniform float u_trail;      // Y: per-frame trail decay (0 = off)
uniform int   u_nedges;
uniform vec4  u_seg[MAXE];  // xy = head, zw = tail
uniform float u_ebri[MAXE]; // bri<0 => bolt (hard-masked, no trail)
uniform float u_ehue[MAXE];
uniform vec4  u_rip[RIP_SLOTS];    // x,y,radius,age frac (<0 = off)
uniform float u_ripHue[RIP_SLOTS];
uniform float u_ripStr[RIP_SLOTS];
uniform vec4  u_spk[SPK_SLOTS];    // sparks: x,y,age frac,hue
in  vec2 v_uv;
out vec4 frag;

float segDist(vec2 p, vec2 a, vec2 b, float aspect) {
    vec2 pa = vec2((p.x - a.x) * aspect, p.y - a.y);
    vec2 pb = vec2((p.x - b.x) * aspect, p.y - b.y);
    vec2 ab = pb - pa;
    float h = clamp(dot(pa, ab) / max(dot(ab, ab), 1e-9), 0.0, 1.0);
    return length(pa - ab * h);
}

void main() {
    float aspect = u_res.x / u_res.y;
    float t = u_time;
    vec2 uv = v_uv;
    vec2 xn = vec2((uv.x - 0.5) * aspect + 0.5, uv.y);

    float bass = u_ch[0] * u_amt[0];
    float treble = u_ch[4] * u_amt[4];
    float c2 = u_ch[2] * u_amt[2];
    float bp = pow(u_beat, 1.5);
    float hue = fract(u_hueShift);
    float comp = fract(hue + 0.5);            // complementary hue
    float resp = clamp(u_resp, 0.3, 1.8);

    vec3 col = vec3(0.0);

    // ---- ghost bleed (RESPONSE = GHOSTED): previous frame smears
    // sideways through the sea only. Bolt alpha masks it out. ----
    vec4 prev4 = texture(u_prev, uv);
    if (u_ghost > 0.5) {
        vec2 gdir = vec2(u_drift * 0.004, -0.0015);
        vec3 smear = vec3(0.0);
        for (int s = 1; s <= SEA_GHOST_SMEAR; s++) {
            smear += texture(u_prev, fract(uv + gdir * float(s))).rgb;
        }
        col = max(col,
                  smear * (SEA_GHOST_GAIN / float(SEA_GHOST_SMEAR))
                  * (1.0 - step(HORIZON, uv.y)));
    }

    // ---- background modes (E): sky above the horizon ----
    if (uv.y > HORIZON) {
        // SUNRISE: warm horizon glow from the not-yet-risen sun,
        // pulsing gently with bass, plus faint vertical god rays
        if (u_weather > 0.5 && u_weather < 1.5) {
            float sh = fract(hue + SUN_HUE_OFF);
            float glow = exp(-abs(uv.y - HORIZON)
                             * (1.0 / SUN_GLOW_H))
                       * (SUN_GLOW_GAIN
                          * (0.75 + 0.5 * bass * resp));
            col += hsv(sh, 0.6, 1.0) * glow * u_bgGain * u_dim;
            // god rays: vertical shafts, wobbling slightly, fading
            // with height, cel-flavored via a posterized width
            float rayPh = xn.x * RAY_FREQ
                        + sin(xn.x * RAY_WOBBLE + t * 0.3) * 2.0;
            float shaft = 0.5 + 0.5 * sin(rayPh);
            shaft = floor(shaft * 3.0) / 3.0;    // cel-stepped shafts
            float reach = 1.0 - (uv.y - HORIZON) / RAY_REACH;
            reach = clamp(reach, 0.0, 1.0);
            col += hsv(sh, 0.5, 1.0)
                 * shaft * reach * reach
                 * RAY_GAIN * (0.7 + 0.6 * bass) * u_bgGain;
        }
        // STARLIT: evening gradient (dark at top, lifting toward
        // the horizon) + tiny treble-twinkling stars
        if (u_weather > 1.5 && u_weather < 2.5) {
            float grad = (uv.y - HORIZON) * SKY_GRAD;
            col += hsv(comp, 0.25, 1.0) * grad * u_bgGain * u_dim;
            vec2 g = vec2(uv.x * STAR_GRID * aspect,
                          uv.y * STAR_GRID);
            vec2 cell = floor(g);
            vec2 offs = vec2(hash21(cell), hash21(cell + 7.3));
            float sd = length(g - (cell + offs));
            float tw = 0.35 + 0.65 * hash11(cell.x * 91.7 + cell.y);
            float lum = tw * (0.25 + 1.4 * treble * resp)
                      * smoothstep(STAR_SIZE * 2.2, 0.0, sd);
            col += vec3(lum) * u_bgGain
                 * step(STAR_DENSITY, hash21(cell + 3.1));
        }
    }

    // ---- bolt pass: MAX-blend (flat self-overlap), depth dimming
    // baked into bri on the CPU side. ----
    vec3 boltAcc = vec3(0.0);
    float boltA = 0.0;
    for (int i = 0; i < MAXE; i++) {
        if (i >= u_nedges) break;
        float bri = u_ebri[i];
        if (bri >= -0.001) continue;
        vec4 sg = u_seg[i];
        float d = segDist(uv, sg.xy, sg.zw, aspect);
        float line = exp(-d * d * 26000.0)
                   + exp(-d * d * 7000.0) * 0.10;
        float mag = line * (-bri);
        vec3 lc = hsv(fract(u_ehue[i]), HUE_SAT, min(mag, 1.0));
        lc += vec3(1.0, 0.99, 0.95)
            * exp(-d * d * 48000.0) * min(mag * mag, 1.0) * 0.8;
        boltAcc = max(boltAcc, lc);
        boltA = max(boltA, clamp(mag, 0.0, 1.0));
    }

    // ---- rain: background pass (hairline, additive) ----
    for (int i = 0; i < MAXE; i++) {
        if (i >= u_nedges) break;
        float bri = u_ebri[i];
        if (bri <= 0.001 || bri > 1.5) continue;
        vec4 sg = u_seg[i];
        float d = segDist(uv, sg.xy, sg.zw, aspect);
        float wk = 36000.0 / RAIN_SIZE;
        float line = exp(-d * d * wk)
                   + exp(-d * d * wk * 0.25) * 0.08;
        vec3 lc = hsv(fract(u_ehue[i]), HUE_SAT, line * bri);
        lc += vec3(1.0, 0.99, 0.95)
            * exp(-d * d * wk * 1.78) * bri * bri * 0.6;
        col += lc;
    }

    // ---- rain streak trails: residue of streaker drops builds
    // UNDER the active layers and decays fast (0.1-0.5 s). Bolt
    // pixels are masked out of history: lightning never trails. ----
    if (u_trail > 0.001) {
        vec3 prev = prev4.rgb * prev4.a;
        col = max(col, prev * u_trail - TRAIL_FLOOR);
    }

    // ---- the sea: five tightly grouped rolling layers, one per
    // EQ band. Vertical heave always responds to audio x RESPONSE;
    // lateral drift = slewed wind x intensity (parallax). Wide
    // color rules on W with a complementary accent on contours. ----
    // PERF: sea is computed ONLY below the horizon + a margin for
    // the highest possible crest (wave heave can rise above the
    // nominal horizon line). Above that, sea contribution is zero,
    // so skipping the 5 fbm evaluations halves the per-pixel cost
    // for sky pixels.
    float below = step(uv.y, HORIZON);
    if (uv.y < HORIZON + SEA_CREST_MARGIN) {
    for (int i = 0; i < SEA_N; i++) {
        float fi = float(i);
        float di = fi / float(SEA_N - 1);
        float band = u_ch[i] * u_amt[i] * resp;
        float fr = mix(SEA_FREQ_FAR, SEA_FREQ_NEAR, di);
        float sp = mix(SEA_SPD_FAR, SEA_SPD_NEAR, di);
        float amp = mix(0.016, 0.055, di) * SEA_ROLL
                  * (1.0 + SEA_AMP_PULSE * band + 0.4 * bp);
        float crestBase = mix(HORIZON * 0.98, SEA_FLOOR, di);
        float rg = fbm2(vec3(xn.x * fr + t * sp + fi * SEA_PHASE_STEP
                             + u_drift * t
                               * mix(0.10, 0.10 * SEA_DRIFT_PLX, di),
                             fi * 7.3, t * 0.06));
        float crest = crestBase - (rg - 0.5) * 2.0 * amp;
        float inWater = step(uv.y, crest);

        float bodyV = mix(SEA_BODY_FAR, SEA_BODY_NEAR, di);
        float bodyH = hue;
        if (u_cmode > 0.5 && u_cmode < 1.5) {          // RAMP
            bodyV = mix(SEA_BODY_FAR + SEA_TONE_STEP * 3.5,
                        SEA_BODY_NEAR, di);
        } else if (u_cmode > 1.5 && u_cmode < 2.5) {   // DISTINCT
            bodyH = fract(hue + di * SEA_HUE_STEP * 4.0);
        } else if (u_cmode > 2.5) {                    // PULSE
            bodyH = fract(hue + band * SEA_PULSE_HUE * resp);
        }
        col = mix(col,
                  hsv(fract(bodyH), SEA_SAT, bodyV * u_dim),
                  inWater * SEA_ALPHA);
        for (int k = 0; k < SEA_CNT_N; k++) {
            float fk = float(k);
            float yl = crest - fk * SEA_CNT_GAP;
            float g = exp(-abs(uv.y - yl) * 700.0) * inWater;
            float cel = floor((1.0 - fk * SEA_CNT_DECAY)
                              * (0.6 + 0.9 * band) * 3.0) / 3.0;
            float acc = SEA_ACCENT * float(k) / float(SEA_CNT_N - 1);
            col += hsv(fract(bodyH + acc * 0.5), HUE_SAT,
                       cel * g * (0.5 + 0.5 * band + 0.3 * bp));
        }
    }
    }   // end sea region guard (below horizon + crest margin)

    // ---- impact sparks: bright sizzle dots where drops hit ----
    for (int i = 0; i < SPK_SLOTS; i++) {
        vec4 sp = u_spk[i];
        if (sp.z < 0.0 || sp.z > 1.0) continue;
        vec2 sd = vec2((uv.x - sp.x) * aspect, uv.y - sp.y);
        float d2 = dot(sd, sd);
        float fade = 1.0 - sp.z;
        float dot_ = exp(-d2 * 90000.0) * fade;
        float flick = 0.6 + 0.6
            * hash11(floor(t * 40.0) + float(i) * 17.0);
        col += mix(hsv(fract(sp.w), HUE_SAT, 1.0),
                   vec3(1.0, 0.99, 0.95), 0.5)
             * dot_ * flick;
    }

    // ---- splash rings on the sea (rain landings + groundings) ----
    for (int i = 0; i < RIP_SLOTS; i++) {
        vec4 rp = u_rip[i];
        if (rp.w < 0.0 || rp.w > 1.0) continue;
        float prox = clamp((HORIZON - rp.y) / HORIZON, 0.0, 1.0);
        float ell = mix(POOL_ELL_FAR, POOL_ELL_NEAR, prox);
        float pdist = length(vec2((uv.x - rp.x) * aspect,
                                  (uv.y - rp.y) / ell));
        float env = smoothstep(0.0, 0.06, rp.w)
                  * (1.0 - smoothstep(0.55, 1.0, rp.w));
        float rad = rp.z * pow(rp.w, 0.6);
        float ring = exp(-pow((pdist - rad) * POOL_RING, 2.0))
                   * (1.0 - rp.w * 0.5);
        float fill = exp(-pdist * pdist
                         / max(rp.z * rp.z, 1e-6) * POOL_FILL) * 0.45;
        float gain = (ring + fill) * env * u_ripStr[i];
        col += hsv(fract(u_ripHue[i]), HUE_SAT, 1.0)
             * gain * u_ripple * (0.6 + 0.8 * c2);
        col += vec3(1.0, 0.99, 0.95)
             * exp(-pow((pdist - rad) * 150.0, 2.0))
             * (1.0 - rp.w) * 0.7 * u_ripple;
    }

    // ---- rain: foreground pass (over the sea) ----
    for (int i = 0; i < MAXE; i++) {
        if (i >= u_nedges) break;
        float bri = u_ebri[i];
        if (bri <= 1.5) continue;
        vec4 sg = u_seg[i];
        float d = segDist(uv, sg.xy, sg.zw, aspect);
        bri -= 2.0;
        float line = exp(-d * d * 36000.0)
                   + exp(-d * d * 9000.0) * 0.08;
        vec3 lc = hsv(fract(u_ehue[i]), HUE_SAT, line * bri);
        lc += vec3(1.0, 0.99, 0.95)
            * exp(-d * d * 64000.0) * bri * bri * 0.6;
        col += lc;
    }

    // ---- clouds: DARK COMPLEMENTARY SILHOUETTES. Shapes drift
    // with the raw wind; the tint sits opposite the sea hue so the
    // water pops against them; translucent so sky modes show. ----
    // PERF: banks live in the top band only; skip the 5 fbm
    // evaluations everywhere outside it (plus rim-light margin).
    if (uv.y > CLD_REGION_LO) {
    for (int j = 0; j < CLD_N; j++) {
        float fj = float(j);
        float dj = fj / float(CLD_N - 1);
        float edgeBase = mix(CLD_BASE_FAR, CLD_BASE_NEAR, dj);
        float ampJ = mix(CLD_AMP_FAR, CLD_AMP_NEAR, dj)
                   * (1.0 + 0.4 * resp * u_ch[j] * u_amt[j]);
        float rg = fbm3(vec3(xn.x * CLD_FREQ
                            + t * CLD_SPEED * (0.8 + 1.6 * dj)
                            + u_wind * t
                              * mix(0.05, 0.05 * SEA_DRIFT_PLX, dj),
                            fj * 11.1 + dj * 4.0, t * 0.04));        float edge = edgeBase - (rg - 0.5) * 2.0 * ampJ;
        float inCld = step(edge, uv.y) * step(uv.y, CLD_TOP);
        // each bank steps slightly lighter toward the viewer so the
        // group reads as layered depth rather than a flat bar
        float valJ = CLD_VAL + dj * 0.05;
        vec3 cldCol = hsv(comp, CLD_SAT, valJ * u_dim);
        col = mix(col, cldCol, inCld * CLD_ALPHA);
        float rim = exp(-abs(uv.y - edge) * 500.0);
        col += hsv(comp, 0.3, 1.0)
             * rim * 0.08 * inCld * u_dim;    // faint cool rim light
    }
    }   // end cloud region guard

    // ---- bolt composited LAST: flat opacity over everything ----
    col = max(col, boltAcc);
    // ---- cel posterization: flat colour bands ----
    col = floor(col * CEL_STEPS + 0.5) / CEL_STEPS;

    col = col / (1.0 + SHOULDER_GAIN * max(max(col.r, col.g), col.b));
    frag = vec4(clamp(col, vec3(0.0), vec3(CAP_VALUE)),
                1.0 - clamp(boltA * 3.0, 0.0, 1.0));
}
"""


class _Drop:
    __slots__ = ("x", "y", "vy", "dp", "vary", "hue")

    def __init__(self, rng):
        self.reset(rng, initial=True)

    def reset(self, rng, initial=False):
        # spawn with margin beyond both edges so slanted rain wraps
        # across the full screen width (no dead zones at the sides)
        self.x = rng.uniform(-RAIN_SPAWN_MARGIN,
                             1.0 + RAIN_SPAWN_MARGIN)
        self.vy = RAIN_V0 * rng.uniform(0.7, 1.3)
        self.dp = rng.random() ** 0.9
        self.vary = rng.uniform(0.8, 1.3)
        # wide tint spread around the base hue
        self.hue = rng.uniform(-RAIN_HUE_JITTER, RAIN_HUE_JITTER)
        if initial:
            self.y = rng.uniform(sea_y(self.dp),
                                 RAIN_SPAWN_TOP + RAIN_SPAWN_SPAN)
        else:
            self.y = rng.uniform(RAIN_SPAWN_TOP,
                                 RAIN_SPAWN_TOP + RAIN_SPAWN_SPAN)


class StormScene(Scene):
    scene_id = "storm"
    display_name = "The Storm"
    default_params = (1.0, 0.62, 0.5, 1.1)
    needs_feedback = True
    OPTS = OPTS
    ACTIONS = ACTIONS
    interactive = True
    FRAG_SRC = FRAG_SRC

    def __init__(self):
        super().__init__()
        self.hue = 0.62           # overwritten each frame from app HUE
        self.dim = 1.0
        self.cmode = 0            # W sea color mode index
        self.wind_sweep = 0.0     # live slant while WIND = RANDOM
        self.drift_s = 0.0        # slewed sea drift (heavy-water feel)
        self.now = 0.0
        rng = random.Random(4242)
        self.drops = [_Drop(rng) for _ in range(RAIN_CAP)]
        self.rips = [[0.0, 0.0, 0.0, RIP_LIFE + 1.0, 0.0, 0.0]
                     for _ in range(RIP_SLOTS)]
        self.spks = [[0.0, 0.0, SPK_LIFE + 1.0, 0.0]
                     for _ in range(SPK_SLOTS)]
        self.strikes = []         # live bolts (at most MAX_BOLTS)
        self.last_strike_t = -9.0
        self.trails = []          # [x, dp, t] landing points
        self.last_det = -9.0

    # ---- W action: cycle the sea color rule ----
    def action_cycle_color(self, app):
        self.cmode = (self.cmode + 1) % len(COLOR_MODES)

    def action_slot_label(self, slot):
        if slot == 1:
            return "SEA: %s" % COLOR_MODES[self.cmode]
        return "-"

    def _emit(self, segs, ebris, ehues, x0, y0, x1, y1, bri, hue,
              front=False, bolt=False):
        if len(segs) >= MAXE:
            return
        segs.append((x0, y0, x1, y1))
        b = bri + (2.0 if front else 0.0)
        ebris.append(-b if bolt else b)
        ehues.append(hue % 1.0)

    def _spawn_splash(self, x, y, r, hue, strength):
        best = 0
        oldest = -1.0
        for i, rp in enumerate(self.rips):
            if rp[3] > RIP_LIFE:
                best = i
                break
            if rp[3] > oldest:
                oldest = rp[3]
                best = i
        self.rips[best] = [x, y, r, 0.0, hue % 1.0, strength]

    def _spawn_spark(self, x, y, hue):
        best = 0
        oldest = -1.0
        for i, sp in enumerate(self.spks):
            if sp[2] > SPK_LIFE:
                best = i
                break
            if sp[2] > oldest:
                oldest = sp[2]
                best = i
        self.spks[best] = [x, y, 0.0, hue % 1.0]

    def _walk(self, rng, x, y, vx, vy, n, wobble, wobble_max):
        pts = [(x, y)]
        for _i in range(n):
            vx += (rng.random() - 0.5) * wobble
            vy += (rng.random() - 0.5) * wobble * 0.4
            vx = max(min(vx, wobble_max), -wobble_max)
            x += vx
            y += vy
            pts.append((x, y))
        return pts

    def _build_bolt(self, k, depth, energy, bass, beat, x_hint):
        """One bolt from cloud bank j (depth 1 = nearest) grounding
        on the paired sea layer. Nearest bolts are widest/brightest;
        farther ones shrink (BOLT_SCALE_MIN) and dim (BOLT_DEPTH_DIM)."""
        rng = random.Random(k)
        segs, ebris, ehues = [], [], []
        scale = BOLT_SCALE_MIN + (1.0 - BOLT_SCALE_MIN) * depth
        dim = BOLT_DEPTH_DIM + (1.0 - BOLT_DEPTH_DIM) * depth
        base_hue = self.hue + rng.uniform(-BOLT_HUE_JITTER,
                                          BOLT_HUE_JITTER)
        lx = min(0.97, max(0.03, x_hint + rng.uniform(-0.06, 0.06)))
        paint = (PAINT_BASE * energy * dim
                 * (1.0 + PAINT_BASS * bass + BEAT_PAINT * beat))
        cloud_y = cloud_base(depth)
        j_f = (CLD_N - 1) * depth          # 0..4 fractional
        ly = sea_y(j_f / (SEA_N - 1.0))
        vx = (rng.random() - 0.5) * 2.0 * BOLT_LEAN
        pts = self._walk(rng, lx, cloud_y,
                         vx, (ly - cloud_y) / BOLT_SEGS,
                         BOLT_SEGS, BOLT_WOBBLE * scale,
                         BOLT_WOBBLE_MAX * scale)
        n = len(pts)
        for i in range(n - 1):
            x0, y0 = pts[i]
            x1, y1 = pts[i + 1]
            frac = i / max(n - 1, 1)
            self._emit(segs, ebris, ehues, x0, y0, x1, y1,
                       paint * (1.0 - 0.15 * frac), base_hue, bolt=True)
        return segs, ebris, ehues, base_hue, lx, ly, j_f / (SEA_N - 1.0)

    def _bolt_cap(self, intensity):
        """Concurrent-bolt ceiling from intensity: 1 at LIGHT up to
        MAX_BOLTS at TEMPEST."""
        temper = max(min((intensity - 0.5) / 0.95, 1.0), 0.0)
        return max(1, min(MAX_BOLTS,
                          1 + int(round(temper * (MAX_BOLTS - 1)))))

    def _strike_step(self, segs, ebris, ehues, dt, now, intensity,
                     bass, beat, resp):
        """Maintain bolts while WEATHER = RAIN+BOLTS. Intensity sets
        the concurrency ceiling (1..5); spawns pick a random cloud
        bank and ground on the paired sea layer."""
        cap = self._bolt_cap(intensity)
        self.strikes = [s for s in self.strikes
                        if now - s["born"] < STRIKE_LIFE]
        if (random.random() < dt * STRIKE_RATE_BASE * intensity
                and now - self.last_strike_t > STRIKE_COOLDOWN
                and len(self.strikes) < cap):
            depth = random.choice([0.0, 0.25, 0.5, 0.75, 1.0])
            x_hint = random.uniform(0.08, 0.92)
            k = random.randrange(1 << 30)
            bs = self._build_bolt(k, depth, intensity,
                                  bass, beat, x_hint)
            self.strikes.append({
                "segs": bs[0], "ebris": bs[1], "ehues": bs[2],
                "hue": bs[3], "x": bs[4], "y": bs[5],
                "dp": bs[6], "born": now})
            self.last_strike_t = now
        pulse = 1.0 + STRIKE_PULSE * resp * bass
        for s in self.strikes:
            age = now - s["born"]
            fade = 1.0 - age / STRIKE_LIFE
            for i in range(len(s["segs"])):
                self._emit(segs, ebris, ehues, *s["segs"][i],
                           s["ebris"][i] * fade * pulse, s["ehues"][i])
            if age < dt * 1.5:
                r = (POOL_R_FAR + (POOL_R_NEAR - POOL_R_FAR)
                     * s["dp"]) * 1.4
                self._spawn_splash(s["x"], s["y"], r, s["hue"],
                                   RIP_STR_BOLT)
                for _sp in range(2):
                    self._spawn_spark(
                        s["x"] + random.uniform(-0.03, 0.03),
                        s["y"] + random.uniform(-0.01, 0.01), s["hue"])
                self.trails.append([s["x"], s["dp"], now])

    def _rain_step(self, segs, ebris, ehues, dt, slant, intensity,
                   lowmid, mid, resp):
        """Drops lean with the raw wind and fall faster/denser with
        intensity; speed scale also follows the global response."""
        speed_m = (RAIN_SPEED_LO
                   + (RAIN_SPEED_HI - RAIN_SPEED_LO)
                   * max(min((intensity - 0.5) / 0.95, 1.0), 0.0)) \
            * (0.7 + 0.3 * resp)
        dens = RAIN_DENS_LO + (RAIN_DENS_HI - RAIN_DENS_LO) \
            * max(min((intensity - 0.5) / 0.95, 1.0), 0.0)
        active = int(RAIN_CAP * dens)
        rng = random.Random()
        for idx, dr in enumerate(self.drops):
            if idx >= active:
                continue
            speed_s = (RAIN_DEPTH_SPEED
                       + (1.0 - RAIN_DEPTH_SPEED) * dr.dp)
            streak_s = (RAIN_DEPTH_STREAK
                        + (1.0 - RAIN_DEPTH_STREAK) * dr.dp)
            dr.vy += RAIN_GRAV * dt
            dy = dr.vy * speed_s * dr.vary * speed_m * dt
            dr.y -= dy
            dr.x = (dr.x + slant * dy + 1.0 + RAIN_SPAWN_MARGIN) \
                % (1.0 + 2.0 * RAIN_SPAWN_MARGIN) \
                - RAIN_SPAWN_MARGIN
            front = dr.dp > FRONT_DP
            floor_y = SEA_BOTTOM if front else sea_y(dr.dp)
            if dr.y <= floor_y:
                if not front:
                    r = (POOL_R_FAR + (POOL_R_NEAR - POOL_R_FAR)
                         * dr.dp) * rng.uniform(0.8, 1.2)
                    drop_hue = self.hue + dr.hue
                    self._spawn_splash(dr.x, floor_y, r, drop_hue,
                                       RIP_STR_RAIN)
                    self._spawn_spark(dr.x, floor_y, drop_hue)
                    self.trails.append([dr.x, dr.dp, self.now])
                    if len(self.trails) > TRAIL_KEEP:
                        self.trails.pop(0)
                dr.reset(rng)
                continue
            fl = min(dr.vy * speed_s * streak_s * RAIN_STREAK_K,
                     RAIN_STREAK_MAX)
            bri = (RAIN_GAIN
                   * (RAIN_DEPTH_DIM
                      + (1.0 - RAIN_DEPTH_DIM) * dr.dp)
                   * (0.55 + 0.5 * lowmid + 0.4 * mid))
            self._emit(segs, ebris, ehues,
                       dr.x, dr.y, dr.x - slant * fl, dr.y + fl,
                       bri, self.hue + dr.hue, front=front)


    def update_cpu(self, app, vals, dt, now):
        """Capture the real frame dt for bind_uniforms (which doesn't
        receive dt from the app)."""
        self.dt_real = min(dt, 0.05)

    def bind_uniforms(self, prog, app, vals, data, now):
        super().bind_uniforms(prog, app, vals, data, now)
        self.now = now
        # base hue + brightness from the app's standard params
        params = getattr(app.vis, "params", None) or app.vis["params"]
        self.hue = float(params["hue"])
        glowv = float(params.get("glow", 1.0))
        self.dim = max(0.3, min(glowv, 1.5))
        app.ping.color_attachments[0].use(0)
        self._set(prog, "u_prev", 0)
        self._set(prog, "u_hueShift", self.hue)
        self._set(prog, "u_dim", self.dim)
        self._set(prog, "u_cmode", float(self.cmode))
        resp = app.mode_value(3)
        self._set(prog, "u_resp", resp)
        self._set(prog, "u_ghost", 1.0 if resp >= 1.7 else 0.0)
        self._set(prog, "u_bgGain", app.mode_value(5))
        self._set(prog, "u_ripple", app.mode_value(5))
        self._set(prog, "u_trail", 0.0)   # trails folded into GLOW;
                                          # streak residue now fades
                                          # via RAIN_TRAIL_LIFE only
        weather = app.mode_value(2)
        self._set(prog, "u_weather", weather)
        dt = min(getattr(self, "dt_real", 0.016), 0.05)
        windv = app.mode_value(4)
        groups = data["groups"]
        amts = getattr(app, "channel_amounts", [1.0] * 5)
        bass = groups[0] * amts[0]
        lowmid = groups[1] * amts[1]
        mid = groups[2] * amts[2]
        beat = data["beat"]

        # ---- WIND: fixed slant, or a music-swept random slant ----
        if 7.0 < windv < 8.0:       # RANDOM: swings with the music
            target = math.sin(now * 0.35 + bass * 2.0) \
                * WIND_SWEEP_GAIN * (0.5 + bass)
            self.wind_sweep += (target - self.wind_sweep) \
                * min(1.0, dt * 2.5)
            wind = self.wind_sweep
        elif windv >= 8.0:          # OFF/CALM: vertical rain
            wind = 0.0
        else:
            wind = windv

        intensity = app.mode_value(0)
        intens_n = max(min((intensity - 0.5) / 0.95, 1.0), 0.0)

        # ---- sea drift: wind x intensity, slewed so the water
        # feels heavy. Calm wind -> zero drift (sea rolls in place);
        # heavier weather pushes the sea with the wind. ----
        drift_target = wind * intens_n * DRIFT_GAIN
        self.drift_s += (drift_target - self.drift_s) \
            * min(1.0, dt * DRIFT_SLEW)
        self._set(prog, "u_drift", self.drift_s)
        self._set(prog, "u_wind", wind)   # raw wind: rain + clouds

        segs, ebris, ehues = [], [], []

        # ---- segment packing priority: bolts first, rain after.
        # MAXE holds 96; at TEMPEST+full rain demand can exceed it,
        # so bolts (bright, rare) must never be starved by rain. ----
        bolt_segs, bolt_bri, bolt_hue = [], [], []
        if weather >= WX_BOLTS - 0.01:
            self._strike_step(bolt_segs, bolt_bri, bolt_hue, dt, now,
                              intensity, bass, beat, resp)
            segs.extend(bolt_segs[:MAXE])
            ebris.extend(bolt_bri[:MAXE])
            ehues.extend(bolt_hue[:MAXE])
        room = MAXE - len(segs)
        rain_segs, rain_bri, rain_hue = [], [], []
        if room < 0:
            room = 0

        # rain runs in RAIN and RAIN+BOLTS weather
        if weather >= WX_RAIN - 0.01 and room > 0:
            self._rain_step(rain_segs, rain_bri, rain_hue, dt, wind,
                            intensity, lowmid, mid, resp)
            segs.extend(rain_segs[:room])
            ebris.extend(rain_bri[:room])
            ehues.extend(rain_hue[:room])

        n = len(segs)
        while len(segs) < MAXE:
            segs.append((0.0, 0.0, 0.0, 0.0))
            ebris.append(0.0)
            ehues.append(0.0)

        # vec4[MAXE] / float[MAXE]: properly-shaped numpy arrays.
        # Scene._set's tuple fallbacks can silently fail on array
        # uniforms and blank rain/bolts entirely (see the mystify
        # u_seg incident); failures here log loudly every frame.
        seg_arr = np.zeros((MAXE, 4), dtype="f4")
        bri_arr = np.zeros(MAXE, dtype="f4")
        hue_arr = np.zeros(MAXE, dtype="f4")
        for i in range(n):
            seg_arr[i, 0], seg_arr[i, 1], seg_arr[i, 2], seg_arr[i, 3] = segs[i]
            bri_arr[i] = ebris[i]
            hue_arr[i] = ehues[i]
        self._set(prog, "u_nedges", n)
        try:
            prog["u_seg"].value = seg_arr
            prog["u_ebri"].value = bri_arr
            prog["u_ehue"].value = hue_arr
        except Exception as exc:
            print("[storm] segment uniform upload failed: %r" % (exc,),
                  flush=True)
        # ---- splash slots: batch numpy arrays (single upload per
        # array instead of 100 individual _set calls per frame) ----
        rip_arr = np.zeros((RIP_SLOTS, 4), dtype="f4")
        rip_hue_arr = np.zeros(RIP_SLOTS, dtype="f4")
        rip_str_arr = np.zeros(RIP_SLOTS, dtype="f4")
        spk_arr = np.zeros((SPK_SLOTS, 4), dtype="f4")
        for i, rp in enumerate(self.rips):
            rp[3] += dt
            if rp[3] <= RIP_LIFE:
                rip_arr[i] = (rp[0], rp[1], rp[2], rp[3] / RIP_LIFE)
                rip_hue_arr[i] = rp[4]
                rip_str_arr[i] = rp[5]
            else:
                rip_arr[i] = (0.0, 0.0, 0.0, -1.0)
        for i, sp in enumerate(self.spks):
            sp[2] += dt
            if sp[2] <= SPK_LIFE:
                spk_arr[i] = (sp[0], sp[1], sp[2] / SPK_LIFE, sp[3])
            else:
                spk_arr[i] = (0.0, 0.0, -1.0, 0.0)
        try:
            prog["u_rip"].value = rip_arr
            prog["u_ripHue"].value = rip_hue_arr
            prog["u_ripStr"].value = rip_str_arr
            prog["u_spk"].value = spk_arr
        except Exception as exc:
            print("[storm] splash/spark upload failed: %r" % (exc,),
                  flush=True)

        # ---- beat detonation: Missile-Command splash on a recent
        # landing point ----
        self.trails = [tr for tr in self.trails
                       if now - tr[2] <= TRAIL_TTL]
        if (beat > 0.5 and self.trails
                and now - self.last_det > BEAT_DET_COOL
                and self.dim > 0.01):
            tr = random.choice(self.trails)
            r = (POOL_R_FAR + (POOL_R_NEAR - POOL_R_FAR)
                 * tr[1]) * random.uniform(1.2, 1.7)
            self._spawn_splash(tr[0], sea_y(tr[1]), r,
                               self.hue + random.uniform(-0.06, 0.06),
                               RIP_STR_BEAT)
            self._spawn_spark(tr[0], sea_y(tr[1]), self.hue)
            self.last_det = now
