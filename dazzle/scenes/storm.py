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
#   W COLOR     — action: cycle MONO / RAMP / DISTINCT / PULSE /
#                 OCEAN (continuous hue+value blend across the five
#                 sea layers, one gradient body of water)
#   E PRESET    — paired rain+lightning+sky condition, one per key:
#                 BLANK / DRIZZLE / STORM / TEMPEST / CATACLYSM.
#                 Density ramps drop count and volley frequency;
#                 lightning grows rate, fork count and brightness.
#   R RESPONSE  — CALM / LIVE / HOT / GHOSTED (global music response)
#   T WIND      — OFF / BALANCE (wind slant follows the stereo
#                 balance; mono audio = calm, never stuck center) /
#                 SLANT W / SLANT E / HARD W / HARD E
#                 Rain lean, sea drift and cloud drift all follow.
#   Y GLOW      — DIM / FAINT / GLOW / RADIANT (background mood gain)
#
# NOTE: OPTS is index-aligned to the MODE_KEYS letters (Q=0 W=1 E=2
# R=3 T=4 Y=5). W is claimed by ACTIONS, so slot 1 is a placeholder.
import math
import random
import re
import moderngl as moderngl_module
import numpy as np

from pyglet.window import key as K

from .base import Scene, COMMON_GLSL, INTERACT_UNIFORMS

# ------------------------------------------------------------------
# NAMED CONSTANTS — tuning dials (no magic numbers in logic).
# ------------------------------------------------------------------

MAXE = 256                # CATACLYSM: bolts + forks + dense rain need
                          # more headroom (rain truncates first)
                          # budget at TEMPEST: 5 bolts x 14 = 70 +
                          # rain up to ~40 = ~110, fits with margin.
                          # (was 150: register pressure hurt occupancy)
RAIN_CAP = 64             # max simultaneous raindrops
RIP_SLOTS = 20            # splash slots (rain + bolt groundings)
SPK_SLOTS = 24            # impact spark slots
SPK_LIFE = 0.30           # spark lifetime (seconds)
POP_SLOTS = 24            # rebound droplet slots
POP_LIFE = 0.5            # pop lifetime (matches SPLASH_POP_LIFE)
POP_GAIN = 0.9            # rebound brightness (mirrors POP const)
TRAIL_KEEP = 40           # remembered landing points (det targets)
TRAIL_TTL = 1.6           # seconds a landing point stays det-target
BEAT_DET_COOL = 0.3       # min seconds between beat detonations

# --- vertical layout ---
HORIZON = 0.38            # sea surface starts 38% up
SEA_FLOOR = 0.16          # crest base of the FRONT sea layer
SEA_BOTTOM = 0.02         # front-zone floor (pass-through)
FRONT_DP = 1.01            # no pass-through zone: every drop lands
                           # on ITS OWN sea layer and splashes there

# --- weather modes (E) ---
# E now cycles PAIRED PRESETS: density + lightning + sky in one key
WX_BLANK = 0.0
WX_DRIZZLE = 1.0
WX_STORM = 2.0
WX_TEMPEST = 3.0
WX_CATACLYSM = 4.0
# Retired standalone WX_* values kept as numeric aliases so old saved
# configs don't break: sunrise/starlit/stormnight/aurora live on T now
WX_SUNRISE = 1.0           # legacy id only
WX_STARLIT = 2.0           # legacy id only
WX_RAIN = 2.0              # legacy -> STORM
WX_BOLTS = 3.0             # legacy -> TEMPEST
WX_STORMNIGHT = 3.0        # legacy -> TEMPEST
WX_AURORA = 1.0            # legacy -> DRIZZLE

# Per-preset parameters (rain count multiplier, volley gain, bolt
# rate multiplier, bolt fork count, sky id)
PRESETS = [
    # name        rain  volley bolts (layer-lightning rate multiplier)
    ("BLANK",     0.00, 0.00,  0.0),
    ("DRIZZLE",   0.35, 0.35,  0.0),
    ("STORM",     0.65, 0.70,  0.8),
    ("TEMPEST",   0.90, 1.00,  1.6),
    ("CATACLYSM", 1.00, 1.30,  2.6),
]
# sky ids: 0 = plain dark, 1 = stormnight gradient (dusk + cold glow)

# --- rain look (rebuilt: classic streaks with trails) ---
RAIN_CAP = 64              # max simultaneous raindrops
RAIN_STREAK_K = 0.075      # streak length factor (longer dashes)
RAIN_STREAK_MAX = 0.11     # streak cap: clearly visible tails
RAIN_TRAIL_LIFE_MIN = 0.30 # trail residue lifetime floor
RAIN_TRAIL_LIFE_MAX = 0.90 # trail residue lifetime ceiling
RAIN_TRAIL_FADE = 0.55     # trail brightness vs the head
RAIN_VOLLEY_COOL = 0.55    # min seconds between beat volleys
RAIN_VOLLEY_MAX = 14       # max drops in one beat volley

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
SEA_BODY_FAR = 0.20        # back (horizon) layer value: visibly
                           # blue, not black — the far bands must
                           # still read as colored water against
                           # the dark sky
SEA_BODY_NEAR = 0.45       # front layer value: light; the far->near
                           # ramp gives the light-to-dark depth
                           # gradient across the five sea layers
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
SEA_BLEND_HUE_SPAN = 0.30 # OCEAN mode: total hue walk across the five
                          # layers (front -> back); one continuous
                          # gradient instead of 5 discrete bands
SEA_BLEND_VAL_SPAN = 0.06 # OCEAN mode: extra value gradient layered
                          # on the base body ramp for smoother blend
SEA_FOAM_GAIN = 1.1       # whitecap brightness boost on band energy
                          # (lowered: foam + body must never cross
                          # the 0.9 cel-rounding white band)
SEA_FOAM_WHITE = 0.30     # how far contours push toward white
                          # (lowered for the same reason)
SEA_SHAPE_SHARP = 1.35     # shark-fin crest shaping: higher = flatter
                           # troughs and sharper, more angular crests
SEA_SHAPE_MIX = 0.40       # blend between natural sine-ish waves (0)
                           # and fully square-shaped crests (1)

# --- stormnight sky palette ---
SN_SKY_TOP = 0.70         # charcoal-indigo hue at the top of the sky
SN_SKY_HORIZON = 0.58     # cold pale-blue hue at the horizon
SN_SKY_SAT = 0.55
SN_GLOW_GAIN = 0.30       # cold horizon glow intensity
SN_GLOW_H = 0.06          # glow falloff height above horizon

# --- aurora sky palette ---
AU_CURTAIN_HUE = 0.35     # ghostly green-silver
AU_CURTAIN_SAT = 0.35
AU_CURTAIN_GAIN = 0.22    # max curtain brightness
AU_CURTAIN_N = 3          # curtain bands across the sky
AU_CURTAIN_HZ = 0.15      # curtain drift/sway rate
AU_SKY_DIM = 0.10         # faint ambient sky lift so curtains have
                          # something to sit on

# --- sky/sea contrast guarantee ---
SKY_SEA_CONTRAST = 0.45   # sky horizon hue is pushed this far from
                          # the sea hue family (warm-vs-cool split)

# --- dynamic sea color (band-driven) ---
SEA_HUE_ROT = 0.30        # sea hue rotates this far with band level:
                          # layers lit by their band slide along the
                          # spectrum (teal->violet range), so the water
                          # shimmers in color as the music moves
SEA_HUE_DRIFT_HZ = 0.02   # slow global hue crawl so the palette never
                          # sits still even in quiet passages
SEA_BAND_HUE_SPREAD = 0.12# adjacent layers offset by this much hue,
                          # fanning the spectrum across depth
SEA_SAT_DYNAMIC = 0.15    # extra saturation on loud bands

# --- treble-reactive sky energy ---
SKY_TWINKLE_N = 14        # energy motes drifting in the sky
SKY_TWINKLE_HZ = 0.4      # drift speed of the mote field
SKY_TWINKLE_GAIN = 0.35   # max mote brightness (at full treble)
SKY_TWINKLE_SIZE = 0.012  # mote radius (uv)
SKY_FLASH_GAIN = 0.15     # whole-sky treble flash: brightens the dusk
                          # (low: sky additive stack must stay under
                          # the 0.9 cel-rounding white band)
                          # gradient when treble spikes

# --- cel shading ---
CEL_STEPS = 5.0

# lightning removed entirely per user request

# --- rain physics ---
RAIN_SIZE = 0.1            # raindrop thickness: hairline. wk kernel =
                           # 36000/RAIN_SIZE, so 0.1 is 10x thinner
                           # than the old 1.0 (drops were far too fat)
RAIN_GRAV = 0.55
RAIN_V0 = 0.10
RAIN_SPEED_LO = 0.55
RAIN_SPEED_HI = 1.35
RAIN_DENS_LO = 0.95
RAIN_DENS_HI = 0.65
RAIN_DEPTH_SPEED = 0.5
RAIN_DEPTH_DIM = 0.3
RAIN_DEPTH_STREAK = 0.35
RAIN_GAIN = 0.5
RAIN_SPAWN_TOP = 1.12
RAIN_SPAWN_SPAN = 0.30
RAIN_SPAWN_MARGIN = 0.10
RAIN_STREAK_CHANCE = 0.20
RAIN_HUE_JITTER = 0.12    # widened rain tint spread
# (streak/trail look constants live in the PRESETS block above —
# RAIN_STREAK_K/MAX and RAIN_TRAIL_* are the rebuilt classic-look set)

# --- rebound splash look ---
SPLASH_POP_V0 = 0.20       # rebound droplet initial upward speed
SPLASH_POP_N = 3           # rebound droplets per impact
SPLASH_POP_SPREAD = 0.018  # horizontal spread of rebound droplets
SPLASH_POP_LIFE = 0.5      # seconds a rebound droplet lives
SPLASH_POP_GAIN = 0.9      # rebound brightness vs the strike dot

# --- wind sweep / sea drift ---
WIND_SWEEP_GAIN = 0.55
DRIFT_SLEW = 1.2          # 1/s: sea drift eases toward its target
DRIFT_GAIN = 1.6          # wind x intensity x this = sea drift
WIND_BALANCE_GAIN = 0.45  # stereo balance -> slant: full hard pan
                          # maps to about a HARD-ish lean; mono
                          # (|balance| ~ 0) yields calm vertical rain
WIND_BALANCE_DEAD = 0.04  # deadzone around mono so quiet/mono tracks
                          # don't jitter the rain around center

# --- splash rings ---
RIP_LIFE = 1.1
SPLASH_Y_OFFSET = 0.012    # impact dots bias below the wave crest:
                           # small nudge so dots hug the drawn crest
                           # line (too large and they detach from the
                           # line and look like sky hits)
IMPACT_Y_MAX = 0.45        # hard ceiling: ABOVE the maximum wave
                           # heave (~0.44) — a pure safety net. Waves
                           # legitimately heave above the horizon and
                           # the shader draws them there; a dot ON
                           # such a crest is on the wave, not the sky.
                           # Clamping at ~0.37 detaches dots from
                           # heaved crests — do not lower this below
                           # the heave maximum.
IMPACT_FIELD_SHIFT = -0.06  # whole impact-dots field shifted DOWN by
                           # ~50px on a 900px-tall window (50/900
                           # ≈ 0.056 uv): all splash dots, sparks and
                           # ripple centers spawn this much lower,
                           # and the band extends 50px further down
IMPACT_FIELD_EXPAND = 0.055 # ~50px extra downward reach: with the
                           # shift, the usable impact band grows
                           # ~50px toward the bottom of the screen
IMPACT_Y_MIN = 0.04 + IMPACT_FIELD_SHIFT + IMPACT_FIELD_EXPAND
POOL_R_NEAR = 0.035        # max splash-ring radius at the front layer;
                           # was 0.13 — rings/dots looked ~10x too big
                           # next to the new hairline drops
POOL_R_FAR = 0.012
POOL_ELLIPSE_NEAR = 0.55
POOL_ELLIPSE_FAR = 0.16
POOL_RING = 110.0
POOL_FILL = 8.0

# --- layer lightning (7 layers: far sky, far sea, 5 waves) ---
LT_RATE_BASE = 0.85        # strikes/sec at STORM; scales with preset
LT_COOLDOWN = 0.28         # min seconds between strikes
LT_LIFE = 0.42             # channel visibility lifetime (s)
LT_SEGS = 12               # segments per bolt (subdivided to 24)
LT_SUBDIV = 2              # midpoint-subdivision passes per segment
LT_STEP_CHANCE = 0.28      # sharp lateral jog chance (stepped leader)
LT_STEP_AMP = 0.035        # jog size (uv)
LT_MICRO = 0.005           # fine wiggle on every segment
LT_SERP_AMP = 0.045        # serpentine meander amplitude
LT_SERP_F = 2.1            # serpentine wave count down the channel
LT_CORE_GAIN = 0.55        # channel brightness (ceiling-guarded)
LT_PEAK = 0.44             # hard cap: safely below the white cel band
LT_HALO_K_IN = 9000.0      # inner halo kernel
LT_HALO_K_OUT = 1100.0     # wide halo kernel
LT_HALO_GAIN = 0.26        # halo brightness vs core
LT_LOCAL_FLASH = 0.10      # gentle local sky lift while a bolt lives
LT_DIM_FAR = 0.55          # far-layer bolts dim to this fraction
LT_BAND_BIAS = 0.70        # 70% of strikes follow the dominant band
LT_HUE_JITTER = 0.10       # tint spread around the scene hue
LT_ATTACK_PULSE = 1.6      # brief launch brightness kick (x multiplier)
LT_LAUNCH_K = 14.0         # 1/s: attack kick decay rate
LT_X_JITTER = 0.30         # strike x spread around its layer anchor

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
COLOR_MODES = ["MONO", "RAMP", "DISTINCT", "PULSE", "OCEAN"]

# --- Y glow levels (background mood gain) ---
GLOW_LEVELS = [0.35, 0.7, 1.0, 1.5]

OPTS = [
    {"name": "INTENSITY",
     "labels": ["LIGHT", "STORM", "HEAVY", "TEMPEST"],
     "values": [0.5, 0.8, 1.1, 1.45]},                    # slot 0 (Q)
    {"name": "-", "labels": ["-"], "values": [0.0]},     # slot 1 (W action)
    {"name": "PRESET",
     "labels": ["BLANK", "DRIZZLE", "STORM", "TEMPEST", "CATACLYSM"],
     "values": [WX_BLANK, WX_DRIZZLE, WX_STORM,
                WX_TEMPEST, WX_CATACLYSM]},               # slot 2 (E)
    {"name": "RESPONSE",
     "labels": ["CALM", "LIVE", "HOT", "GHOSTED"],
     "values": [0.3, 0.75, 1.2, 1.8]},                    # slot 3 (R)
    {"name": "WIND",
     "labels": ["OFF", "BALANCE", "SLANT W", "SLANT E",
                "HARD W", "HARD E"],
     "values": [9.0, 8.5, 0.28, -0.28, 0.55, -0.55]},
                                                          # slot 4 (T)
    {"name": "GLOW",
     "labels": ["DIM", "FAINT", "GLOW", "RADIANT"],
     "values": GLOW_LEVELS},                              # slot 5 (Y)
]

ACTIONS = {K.W: "action_cycle_color"}


# --- CPU replica of the shader's sea-crest heave --------------------
# The shader computes crest = crestBase - (fbm2(...) - 0.5) * 2 * amp.
# To land drops ON the visible wave surface, the CPU evaluates the
# same fbm2 (same hash/noise math, ported from base.py COMMON_GLSL).

def _h11(n):
    return math.fmod(math.sin(n) * 43758.5453, 1.0)


def _noise3(x, y, z):
    ix, iy, iz = math.floor(x), math.floor(y), math.floor(z)
    fx, fy, fz = x - ix, y - iy, z - iz
    fx = fx * fx * (3.0 - 2.0 * fx)
    fy = fy * fy * (3.0 - 2.0 * fy)
    fz = fz * fz * (3.0 - 2.0 * fz)
    n = ix + iy * 57.0 + iz * 113.0

    def _lerp(a, b, t):
        return a + (b - a) * t

    return _lerp(
        _lerp(_lerp(_h11(n), _h11(n + 1.0), fx),
              _lerp(_h11(n + 57.0), _h11(n + 58.0), fx), fy),
        _lerp(_lerp(_h11(n + 113.0), _h11(n + 114.0), fx),
              _lerp(_h11(n + 170.0), _h11(n + 171.0), fx), fy),
        fz)


def _fbm2(x, y, z):
    v = 0.5 * _noise3(x, y, z)
    v += 0.25 * _noise3(x * 2.03, y * 2.03, z * 2.03)
    return v * 1.3333


def _floor_y(scene, layer_i, beat):
    """Guaranteed-submerged y for layer layer_i: the LOWEST possible
    crest (crestBase - max heave). Anything spawned at or below this
    is visually inside the water for every x at every time — impact
    dots can never float above the wave line."""
    di = layer_i / float(STORM_SEA_N - 1)
    band = scene._last_groups[layer_i] * scene._last_resp
    amp = (0.016 + (0.055 - 0.016) * di) * STORM_ROLL \
        * (1.0 + STORM_AMP_PULSE * band + 0.4 * pow(beat, 1.5))
    crest_base = STORM_HORIZON * 0.98 + (STORM_SEA_FLOOR
                                         - STORM_HORIZON * 0.98) * di
    return crest_base - 2.0 * amp


def _crest_y(scene, x_uv, layer_i, now, beat):
    """Actual wave-surface y for layer layer_i at x_uv, mirroring the
    shader's sea loop (crest = crestBase - (rg-0.5)*2*amp)."""
    di = layer_i / float(STORM_SEA_N - 1)
    fr = STORM_SF_FAR + (STORM_SF_NEAR - STORM_SF_FAR) * di
    sp = STORM_SS_FAR + (STORM_SS_NEAR - STORM_SS_FAR) * di
    band = scene._last_groups[layer_i] * scene._last_resp
    amp = (0.016 + (0.055 - 0.016) * di) * STORM_ROLL \
        * (1.0 + STORM_AMP_PULSE * band + 0.4 * pow(beat, 1.5))
    crest_base = STORM_HORIZON * 0.98 + (STORM_SEA_FLOOR
                                         - STORM_HORIZON * 0.98) * di
    xn_x = (x_uv - 0.5) * scene._last_aspect + 0.5
    plx = 0.10 + (0.10 * STORM_DRIFT_PLX - 0.10) * di
    rg = _fbm2(xn_x * fr + now * sp + layer_i * STORM_PHASE_STEP
               + scene.drift_s * now * plx,
               layer_i * 7.3, now * 0.06)
    # mirror the shader's SHAPE remap so splashes land on the
    # visible shark-fin crest, not the unshaped field
    shaped = (rg - 0.5) * 2.0
    sharp = math.copysign(abs(shaped) ** (1.0 / STORM_SHAPE_SHARP),
                          shaped)
    shaped = shaped + (sharp - shaped) * STORM_SHAPE_MIX
    return crest_base - shaped * 2.0 * amp


STORM_SEA_N = SEA_N
STORM_SF_FAR, STORM_SF_NEAR = SEA_FREQ_FAR, SEA_FREQ_NEAR
STORM_SS_FAR, STORM_SS_NEAR = SEA_SPD_FAR, SEA_SPD_NEAR
STORM_ROLL = SEA_ROLL
STORM_AMP_PULSE = SEA_AMP_PULSE
STORM_HORIZON = HORIZON
STORM_SEA_FLOOR = SEA_FLOOR
STORM_DRIFT_PLX = SEA_DRIFT_PARALLAX
STORM_PHASE_STEP = SEA_PHASE_STEP
STORM_SHAPE_SHARP = SEA_SHAPE_SHARP
STORM_SHAPE_MIX = SEA_SHAPE_MIX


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
#define POP_SLOTS        %d
#define POP_LIFE         %.4f
#define POP_GAIN         %.4f
#define RIP_LIFE         %.4f
#define HORIZON          %.4f
#define SEA_FLOOR        %.4f
#define HUE_SAT          %.3f
#define CEL_STEPS        %.2f
#define LT_CORE_GAIN     %.4f
#define LT_PEAK          %.4f
#define LT_HALO_K_IN     %.1f
#define LT_HALO_K_OUT    %.1f
#define LT_HALO_GAIN     %.4f
#define LT_LOCAL_FLASH   %.4f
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
#define SEA_BLEND_HUE    %.4f
#define SEA_BLEND_VAL    %.4f
#define SEA_FOAM_GAIN    %.4f
#define SEA_FOAM_WHITE   %.4f
#define SEA_SHAPE_SHARP  %.4f
#define SEA_SHAPE_MIX    %.4f
#define SN_SKY_TOP       %.4f
#define SN_SKY_HOR       %.4f
#define SN_SKY_SAT       %.4f
#define SN_GLOW_GAIN     %.4f
#define SN_GLOW_H        %.4f
#define AU_CURT_HUE      %.4f
#define AU_CURT_SAT      %.4f
#define AU_CURT_GAIN     %.4f
#define AU_CURT_N        %d
#define AU_CURT_HZ       %.4f
#define AU_SKY_DIM       %.4f
#define SKY_SEA_CONTRAST %.4f
#define SEA_HUE_ROT      %.4f
#define SEA_HUE_DRIFT_HZ %.4f
#define SEA_BAND_SPREAD  %.4f
#define SEA_SAT_DYN      %.4f
#define SKY_TW_N         %d
#define SKY_TW_HZ        %.4f
#define SKY_TW_GAIN      %.4f
#define SKY_TW_SIZE      %.4f
#define SKY_FLASH_GAIN   %.4f
#define POOL_ELL_NEAR    %.4f
#define POOL_ELL_FAR     %.4f
#define POOL_RING        %.2f
#define POOL_FILL        %.2f
#define TRAIL_FLOOR      %.4f
#define SHOULDER_GAIN    %.3f
#define CAP_VALUE        %.3f
""" % (MAXE,
       RAIN_SIZE, RIP_SLOTS, SPK_SLOTS, SPK_LIFE,
       POP_SLOTS, POP_LIFE, POP_GAIN, RIP_LIFE,
       HORIZON, SEA_FLOOR, HUE_SAT, CEL_STEPS,
       LT_CORE_GAIN, LT_PEAK, LT_HALO_K_IN, LT_HALO_K_OUT,
       LT_HALO_GAIN, LT_LOCAL_FLASH,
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
       SEA_BLEND_HUE_SPAN, SEA_BLEND_VAL_SPAN, SEA_FOAM_GAIN,
       SEA_FOAM_WHITE, SEA_SHAPE_SHARP, SEA_SHAPE_MIX,
       SN_SKY_TOP, SN_SKY_HORIZON, SN_SKY_SAT, SN_GLOW_GAIN,
       SN_GLOW_H, AU_CURTAIN_HUE, AU_CURTAIN_SAT, AU_CURTAIN_GAIN,
       AU_CURTAIN_N, AU_CURTAIN_HZ, AU_SKY_DIM, SKY_SEA_CONTRAST,
       SEA_HUE_ROT, SEA_HUE_DRIFT_HZ, SEA_BAND_HUE_SPREAD,
       SEA_SAT_DYNAMIC, SKY_TWINKLE_N, SKY_TWINKLE_HZ,
       SKY_TWINKLE_GAIN, SKY_TWINKLE_SIZE, SKY_FLASH_GAIN,
       POOL_ELLIPSE_NEAR, POOL_ELLIPSE_FAR, POOL_RING, POOL_FILL,
       TRAIL_FLOOR, SHOULDER_GAIN, CAP_VALUE)

FRAG_SRC = """
#version 330
""" + INTERACT_UNIFORMS + COMMON_GLSL + _GLSL_DEFS + """
uniform sampler2D u_prev;
uniform int   u_pass;      // 0 = half-res environment pass, 1 = full-res composite
uniform sampler2D u_env;    // environment (sky+sea+clouds) rendered at half resolution
uniform float u_hueShift;   // base hue (sea/rain/bolt tint)
uniform float u_dim;        // global brightness (GLOW param)
uniform float u_resp;       // R: global responsiveness
uniform float u_ghost;      // 1.0 => GHOSTED response level
uniform float u_bgGain;     // Y: background mood gain
uniform float u_weather;    // E: 0 blank .. 4 cataclysm
uniform float u_wetsky;     // 0 plain dark, 1 stormnight dusk gradient
uniform float u_treble;     // treble band level (sky energy driver)
uniform float u_hueDrift;   // slow global hue crawl (CPU-eased)
// (u_flash removed: full-screen flash was a photosensitivity hazard)
uniform float u_cmode;      // W: sea color mode (0 mono .. 3 pulse)
uniform float u_drift;      // slewed sea drift (wind x intensity)
uniform float u_wind;       // raw wind slant (rain lean, clouds)
uniform float u_ripple;     // reserved (was splash gain; kept so the
                            // uniform slot layout stays stable)
uniform float u_trail;      // Y: per-frame trail decay (0 = off)
uniform int   u_nedges;
uniform vec4  u_seg[MAXE];  // xy = head, zw = tail
uniform float u_ebri[MAXE]; // bri<0 => bolt (hard-masked, no trail)
uniform float u_ehue[MAXE];
// (impact uniforms retired: u_rip/u_spk/u_pop removed from the
// interface; the impact effect passes were deleted above)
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

    if (u_pass < 0.5) {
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
    // Presets: BLANK = plain dark; DRIZZLE..CATACLYSM share the
    // stormnight dusk gradient (u_wetsky = 1). The retired standalone
    // sky modes (SUNRISE/STARLIT/STORMNIGHT/AURORA guards) are gone;
    // their looks live in other scenes' T slots going forward.
    if (uv.y > HORIZON) {
        if (u_wetsky > 0.5) {
            // stormnight: indigo-to-charcoal dusk with cold
            // pale-blue horizon glow; hue family pushed away from
            // the sea hue (SKY_SEA_CONTRAST) so sky/sea split
            float hgt = clamp((uv.y - HORIZON)
                              / (1.0 - HORIZON), 0.0, 1.0);
            float seaHue = fract(hue + SKY_SEA_CONTRAST);
            float skyHue = mix(SN_SKY_HOR, SN_SKY_TOP, hgt);
            float skySat = SN_SKY_SAT * (0.55 + 0.45 * hgt);
            float skyVal = mix(SN_GLOW_GAIN + 0.22, 0.05, hgt);
            // TREBLE FLASH: the whole dusk gradient lifts when
            // treble spikes — the sky crackles with high-frequency
            // energy while staying a night scene
            skyVal += SKY_FLASH_GAIN * u_treble * resp
                    * (0.35 + 0.65 * hgt);
            // AMBIENT FULL-SCREEN LIGHTNING FLASH REMOVED: whole-
            // screen brightness spikes are a photosensitivity
            // hazard (WCAG 2.3.1 / Harding guideline territory).
            // Bolts light their surroundings only via the halo
            // passes on the channel geometry itself.
            col += hsv(fract(skyHue), skySat, skyVal)
                 * u_bgGain * u_dim;
            // cold horizon line glow, breathing with bass
            float glow = exp(-abs(uv.y - HORIZON) / SN_GLOW_H)
                       * (SN_GLOW_GAIN * (0.75 + 0.5 * bass * resp));
            col += hsv(fract(SN_SKY_HOR), 0.30, 1.0)
                 * glow * u_bgGain;
            // ENERGY MOTES: drifting specks that ignite with treble.
            // Grid-hash placement, slow drift, per-mote twinkle
            // phase; at zero treble they vanish entirely.
            vec2 tg = vec2(xn.x * (10.0 / max(aspect, 0.01)),
                           uv.y * 10.0);
            for (int m = 0; m < 16; m++) {
                if (m >= SKY_TW_N) break;
                float fm = float(m);
                vec2 seed = vec2(fm * 7.31, fm * 3.17);
                vec2 pos = vec2(
                    hash21(seed) + t * SKY_TW_HZ
                        * (0.4 + hash11(fm * 13.7)),
                    HORIZON + hash21(seed + 4.2) * (1.0 - HORIZON));
                pos.x = fract(pos.x);
                vec2 d = vec2((uv.x - pos.x) * aspect,
                              uv.y - pos.y);
                float md2 = dot(d, d);
                float tw = 0.5 + 0.5
                    * sin(t * (3.0 + 4.0 * hash11(fm * 5.3))
                          + fm * 2.4);
                float lit = u_treble * resp * tw;
                col += hsv(fract(SN_SKY_HOR + 0.08), 0.4, 1.0)
                     * exp(-md2 / (SKY_TW_SIZE * SKY_TW_SIZE))
                     * lit * SKY_TW_GAIN * u_bgGain;
            }
        }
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
    // PERF: per-layer skip — a wave whose crest can never reach
    // this pixel contributes nothing; skip its fbm entirely.
    float heaveMax = 0.055 * SEA_ROLL
                   * (1.0 + SEA_AMP_PULSE + 0.4);
    for (int i = 0; i < SEA_N; i++) {
        float diPre = float(i) / float(SEA_N - 1);
        float crestTop = mix(HORIZON * 0.98, SEA_FLOOR, diPre) + heaveMax;
        if (uv.y > crestTop) continue;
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
        // SHAPE: shark-fin crests. Remap the fbm field so troughs
        // flatten and crests sharpen into angular, square-ish fins.
        // mix() blends natural roll (0) with fully shaped (1).
        float shaped = (rg - 0.5) * 2.0;              // -1..1
        float sharp = sign(shaped) * pow(abs(shaped),
                                         1.0 / SEA_SHAPE_SHARP);
        shaped = mix(shaped, sharp, SEA_SHAPE_MIX);
        float crest = crestBase - shaped * 2.0 * amp;
        float inWater = step(uv.y, crest);

        float bodyV = mix(SEA_BODY_FAR, SEA_BODY_NEAR, di);
        // DYNAMIC SEA COLOR: base hue crawls slowly (never static);
        // each layer's own band level rotates its hue further along
        // the spectrum and adds saturation, so the water visibly
        // shifts color with the music, layer by layer
        float bodyH = fract(hue + u_hueDrift
                            + di * SEA_BAND_SPREAD
                            + band * SEA_HUE_ROT);
        float sat = clamp(SEA_SAT + band * SEA_SAT_DYN, 0.0, 1.0);
        if (u_cmode > 0.5 && u_cmode < 1.5) {          // RAMP
            bodyV = mix(SEA_BODY_FAR + SEA_TONE_STEP * 3.5,
                        SEA_BODY_NEAR, di);
        } else if (u_cmode > 1.5 && u_cmode < 2.5) {   // DISTINCT
            bodyH = fract(bodyH + di * SEA_HUE_STEP * 4.0);
        } else if (u_cmode > 2.5 && u_cmode < 3.5) {   // PULSE
            bodyH = fract(bodyH + band * SEA_PULSE_HUE * resp);
        } else {                                       // OCEAN (>=3.5)
            // one continuous hue+value gradient front -> back; the
            // sky side carries the contrast guarantee (see the sky
            // section) so the sea keeps the user's base hue family
            float span = SEA_BLEND_HUE;
            bodyH = fract(bodyH + span * (0.5 - di));
            bodyV = mix(SEA_BODY_FAR, SEA_BODY_NEAR, di)
                  + SEA_BLEND_VAL * (0.5 - di);
        }
        col = mix(col,
                  hsv(fract(bodyH), sat, clamp(bodyV, 0.0, 1.0)
                      * u_dim),
                  inWater * SEA_ALPHA);
        for (int k = 0; k < SEA_CNT_N; k++) {
            float fk = float(k);
            float yl = crest - fk * SEA_CNT_GAP;
            float g = exp(-abs(uv.y - yl) * 700.0) * inWater;
            float cel = floor((1.0 - fk * SEA_CNT_DECAY)
                              * (0.6 + 0.9 * band) * 3.0) / 3.0;
            float acc = SEA_ACCENT * float(k) / float(SEA_CNT_N - 1);
            // FOAM: contours lift toward white with band energy
            // instead of just brightening in the layer hue
            float foam = clamp(cel * g * SEA_FOAM_GAIN
                               * (0.5 + 0.5 * band + 0.3 * bp),
                               0.0, 1.0);
            vec3 foamCol = hsv(fract(bodyH + acc * 0.5), HUE_SAT,
                               foam);
            foamCol = mix(foamCol, vec3(1.0),
                          SEA_FOAM_WHITE * foam);
            col += foamCol;
        }
    }
    }   // end sea region guard (below horizon + crest margin)

    // ---- splash rings REMOVED: impacts retired. The sea reads on
    // its own body color dynamics now (band hue rotation + foam). ----

    // ---- clouds: DARK COMPLEMENTARY SILHOUETTES. Shapes drift
    // with the raw wind; the tint sits opposite the sea hue so the
    // water pops against them; translucent so sky modes show. ----
    // PERF: banks live in the top band only; skip the 5 fbm
    // evaluations everywhere outside it (plus rim-light margin).
    if (uv.y > CLD_REGION_LO) {
    // PERF: per-bank skip — a bank whose edge can never dip below
    // this pixel contributes nothing; skip its fbm3 entirely.
    float cldMaxAmp = CLD_AMP_NEAR * 1.4;
    for (int j = 0; j < CLD_N; j++) {
        float fj = float(j);
        float dj = fj / float(CLD_N - 1);
        float edgeBase = mix(CLD_BASE_FAR, CLD_BASE_NEAR, dj);
        if (uv.y < edgeBase - cldMaxAmp) continue;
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


    // ENV PASS END: clamp to the white-band guard ceiling; the
    // composite re-applies guard + cel + shoulder over the sum.
    col = min(col, vec3((CEL_STEPS - 0.5) / CEL_STEPS));
    frag = vec4(col, 1.0);
    return;
    }

    // COMPOSITE PASS: upscale the half-res environment and lay the
    // crisp full-res elements (rain, bolts, trails) over it. `col`
    // was declared at function scope so both passes share the name.
    col = texture(u_env, uv).rgb;
    vec4 prev4 = texture(u_prev, uv);

    // (lightning removed: no bolt pass) ----
    // ---- layer lightning: MAX-blend channel, core + two halos,
    // hard-capped under the white cel band (LT_PEAK = 0.38) ----
    vec3 boltAcc = vec3(0.0);
    float boltA = 0.0;
    for (int i = 0; i < MAXE; i++) {
        if (i >= u_nedges) break;
        float bri = u_ebri[i];
        if (bri >= -0.001) continue;
        if (-bri * (1.0 + LT_HALO_GAIN * 1.4) < 0.006) break;
        vec4 sg = u_seg[i];
        float d = segDist(uv, sg.xy, sg.zw, aspect);
        float core = exp(-d * d * 72000.0);
        float haloIn = exp(-d * d * LT_HALO_K_IN);
        float haloOut = exp(-d * d * LT_HALO_K_OUT);
        float mag = min((-bri) * (core + haloIn * LT_HALO_GAIN
                                  + haloOut * LT_HALO_GAIN * 0.4),
                        LT_PEAK);
        vec3 lc = hsv(fract(u_ehue[i]), HUE_SAT * 0.4, min(mag, 1.0));
        lc += vec3(1.0, 0.99, 0.95) * core * mag * mag * 0.5;
        boltAcc = max(boltAcc, lc);
        boltA = max(boltA, clamp(mag, 0.0, 1.0));
    }
    // gentle local sky lift while a bolt lives (no full-screen pop)
    if (boltA > 0.01) {
        float hgt = clamp((uv.y - HORIZON)
                          / max(1.0 - HORIZON, 0.01), 0.0, 1.0);
        col += hsv(fract(comp), 0.25, 1.0)
             * boltA * LT_LOCAL_FLASH * (0.30 + 0.70 * (1.0 - hgt))
             * u_bgGain;
    }

    // ---- rain: background pass (hairline, additive) ----
    for (int i = 0; i < MAXE; i++) {
        if (i >= u_nedges) break;
        float bri = u_ebri[i];
        if (bri <= 0.001 || bri > 1.5) continue;
        if (bri < 0.006) break;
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

    // ---- splash rings REMOVED: impacts retired. The sea reads on
    // its own body color dynamics now (band hue rotation + foam). ----

    // ---- rain: foreground pass (over the sea) ----
    for (int i = 0; i < MAXE; i++) {
        if (i >= u_nedges) break;
        float bri = u_ebri[i];
        if (bri <= 1.5) continue;
        if (bri - 2.0 < 0.006) break;
        vec4 sg = u_seg[i];
        float d = segDist(uv, sg.xy, sg.zw, aspect);
        bri -= 2.0;
        float wk = 36000.0 / RAIN_SIZE;   // same hairline scale as
                                          // the background rain pass
        float line = exp(-d * d * wk)
                   + exp(-d * d * wk * 0.25) * 0.08;
        vec3 lc = hsv(fract(u_ehue[i]), HUE_SAT, line * bri);
        lc += vec3(1.0, 0.99, 0.95)
            * exp(-d * d * wk * 1.78) * bri * bri * 0.6;
        col += lc;
    }

    // ---- bolt composited LAST: flat opacity over everything ----
    // (gentle local flash already applied above; channel now:)
    col = max(col, boltAcc);
    // WHITE-BAND GUARD: clamp BEFORE cel posterization. Any pixel
    // above (CEL_STEPS-0.5)/CEL_STEPS would round to a flat 1.0
    // white band; keeping col under the halfway point of the top
    // band makes a full-white cel impossible.
    col = min(col, vec3((CEL_STEPS - 0.5) / CEL_STEPS));
    // ---- cel posterization: flat colour bands ----
    col = floor(col * CEL_STEPS + 0.5) / CEL_STEPS;

    col = col / (1.0 + SHOULDER_GAIN * max(max(col.r, col.g), col.b));
    // ALPHA MUST STAY 1.0: cutting alpha around bolts punches
    // transparent holes in the scene and the framebuffer composite
    // reads as full-screen white flashes (photosensitivity hazard).
    frag = vec4(clamp(col, vec3(0.0), vec3(CAP_VALUE)), 1.0);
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
        # each drop BELONGS to one of the five sea layers: dp is
        # quantized to the layer depths (di = fi/(SEA_N-1)) with a
        # little jitter, so the drop lands visually ON that wave
        # layer and splashes there — a sky drop becomes a wave hit
        layer = rng.randrange(SEA_N)
        di = layer / float(SEA_N - 1)
        self.dp = min(max(di + rng.uniform(-0.04, 0.04), 0.0), 1.0)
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
    _env_fbo = None
    _env_tex = None
    _env_vao = None
    _env_vao_prog = None
    display_name = "The Storm"
    default_params = (1.0, 0.62, 0.5, 1.1)
    needs_feedback = True
    OPTS = OPTS
    ACTIONS = ACTIONS
    interactive = True
    FRAG_SRC = FRAG_SRC

    @classmethod
    def validate(cls):
        # TEMPLATE-ALIGNMENT GUARD: the FRAG template fills defines
        # positionally; a future edit that inserts a define without
        # its arg silently swaps values (the CEL_STEPS=0.1 black-
        # screen incident). Fail loudly instead.
        base_check = super().validate()
        defs = [l.split()[1] for l in _GLSL_DEFS.splitlines()
                if l.startswith('#define')]
        # FROZEN-SAFE SOURCE READ: in a PyInstaller build __file__
        # points inside the bundle (_internal/...), where the raw .py
        # does not exist — validate() runs at scene registration, so
        # open() there crashed FIRST LAUNCH (FileNotFoundError on
        # storm.py after install). Fall back to skipping the
        # template-alignment check when the source file is absent:
        # the guard is a dev-time edit sanity check; the shipped
        # bundle's shader was compiled from this exact file at build
        # time, so alignment was verified during development.
        src_path = __file__.replace('.pyc', '.py')
        try:
            src = open(src_path).read()
        except OSError:
            return base_check
        i = src.index('""" % (')
        block = src[i + 7:]
        block = block[:block.index(')')]
        args = re.findall(r'[A-Z_][A-Z0-9_]*', block)
        if len(defs) != len(args):
            return ("GLSL template misalignment: %d defines vs %d args"
                    % (len(defs), len(args)))
        return base_check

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
        self.last_strike_t = -9.0
        self.last_volley_t = -9.0
        self._last_rms = 0.0
        self._last_balance = 0.0
        self._hue_drift = 0.0
        self.flash_level = 0.0
        self.lt_bolts = []        # live layer-lightning bolts
        self.lt_last_t = -9.0
        # safe defaults so the crest evaluator works before the first
        # bind_uniforms call
        self._last_groups = [0.0] * SEA_N
        self._last_resp = 1.0
        self._last_beat = 0.0
        self._last_aspect = 1.77

    # ---- W action: cycle the sea color rule ----
    def action_cycle_color(self, app):
        self.cmode = (self.cmode + 1) % len(COLOR_MODES)

    # ---- layer lightning (7 layers) ----
    # Layer index L: 0 = far sky bank, 1 = far sea, 2..6 = the five
    # wave lines front-to-back (layer 2 = nearest wave). Each strike
    # descends from its layer's cloud/edge bank and grounds on that
    # layer's LIVE crest line (wave layers) or horizon (layers 0/1).
    LT_LAYERS = 7

    def _lt_layer_targets(self):
        """(start_y, ground_y, depth01, band_index) per layer.
        depth01: 0 = farthest, 1 = nearest (drives dim + width).
        band_index: which EQ band nominally owns the layer."""
        tgts = []
        # layer 0: far background — from the far cloud bank down to
        # the horizon (a distant intra-cloud / horizon strike)
        tgts.append((cloud_base(0.0), HORIZON, 0.0, 4))
        # layer 1: far sea — horizon down to the backmost wave line
        tgts.append((cloud_base(0.25), sea_y(0.0), 0.25, 3))
        # layers 2..6: the five wave lines, back to front; start is
        # derived from the LIVE crest at strike time (see _lt_step),
        # so this only stores the nominal ground + depth
        for wl in range(SEA_N):
            di = wl / float(SEA_N - 1)          # 0 = back, 1 = front
            tgts.append((sea_y(di) + 0.12 + 0.15 * di,
                         sea_y(di), di, wl % 5))
        return tgts

    def _choose_lt_layer(self, rnd, groups):
        """70%: layer whose owning band is hottest (weighted);
        30%: uniform random spice."""
        if rnd.random() < LT_BAND_BIAS and groups:
            weights = []
            for (_, _, _, bi) in self._lt_layer_targets():
                weights.append(0.08 + groups[bi])
            total = sum(weights) or 1.0
            r = rnd.random() * total
            acc = 0.0
            for i, w in enumerate(weights):
                acc += w
                if r <= acc:
                    return i
            return len(weights) - 1
        return rnd.randrange(self.LT_LAYERS)

    def _lt_channel(self, rnd, sx, sy, gy, depth):
        """Stepped-leader / serpentine channel from (sx, sy) down to
        (gy) — same mixed-style generator as before, midpoint
        subdivided so no segment reads as a stick."""
        n = LT_SEGS
        span = sy - gy
        serp = rnd.random() < 0.45
        phase = rnd.uniform(0.0, 6.28)
        pts = [(sx, sy)]
        x = sx
        lean = rnd.uniform(-0.6, 0.6) * LT_STEP_AMP
        for i in range(1, n + 1):
            f = i / float(n)
            y = sy - span * f
            if serp:
                amp = LT_SERP_AMP * (0.35 + 0.65 * f) * (0.5 + depth)
                x = sx + math.sin(phase + f * 6.28 * LT_SERP_F) * amp \
                    + math.sin(phase * 1.7 + f * 6.28 * LT_SERP_F * 2.7) \
                    * amp * 0.4
            else:
                if rnd.random() < LT_STEP_CHANCE:
                    x += rnd.choice([-1.0, 1.0]) \
                        * rnd.uniform(0.4, 1.0) * LT_STEP_AMP
                else:
                    x += lean * 0.25
            x += (rnd.random() - 0.5) * LT_MICRO
            x = min(0.97, max(0.03, x))
            pts.append((x, y))
        # midpoint subdivision: isotropic on 16:9 (x pre-scaled)
        segs = list(zip(pts[:-1], pts[1:]))
        for _ in range(LT_SUBDIV):
            out = []
            for (a, b) in segs:
                mx, my = (a[0] + b[0]) * 0.5, (a[1] + b[1]) * 0.5
                dx, dy = b[0] - a[0], b[1] - a[1]
                ln = max(math.hypot(dx * 1.77, dy), 1e-6)
                nx, ny = -dy / ln, (dx * 1.77) / ln
                off = (rnd.random() - 0.5) * LT_MICRO * 1.5
                m2 = (mx + nx * off, my + ny * off)
                out.extend([(a, m2), (m2, b)])
            segs = out
        return segs

    def _lt_step(self, segs, ebris, ehues, dt, now, intensity, groups,
                 beat, resp, rate_mul):
        """Spawn and draw layer-grounded lightning bolts."""
        # retire expired bolts
        self.lt_bolts = [b for b in self.lt_bolts
                         if now - b["born"] < LT_LIFE]
        if rate_mul > 0.01 \
                and now - self.lt_last_t > LT_COOLDOWN / max(rate_mul, 0.01) \
                and random.random() < LT_RATE_BASE * rate_mul * dt * 60.0:
            rnd = random.Random(random.randrange(1 << 30))
            li = self._choose_lt_layer(rnd, groups)
            targets = self._lt_layer_targets()
            depth = targets[li][2]
            x_hint = min(0.9, max(0.1, 0.5
                          + self._last_balance * 0.25
                          + rnd.uniform(-LT_X_JITTER, LT_X_JITTER)))
            # ground on the LIVE crest for wave layers; start sits a
            # fixed sky-gap above whatever the crest is at strike time
            if 2 <= li < self.LT_LAYERS:
                gy = _crest_y(self, x_hint, li - 2, now, beat)
                sy = gy + 0.14 + 0.10 * depth
            else:
                gy = targets[li][1]
                sy = targets[li][0]
            band_lvl = groups[li - 2] if (2 <= li < self.LT_LAYERS
                                          and groups) else (
                max(groups) if groups else 0.5)
            energy = 0.55 + 0.45 * band_lvl \
                + 0.25 * beat + 0.15 * resp * 0.3
            self.lt_bolts.append({
                "born": now, "x": x_hint, "sy": sy, "gy": gy,
                "depth": depth, "energy": energy,
                "layer": li,
                "hue": self.hue
                + rnd.uniform(-LT_HUE_JITTER, LT_HUE_JITTER),
                "ch": self._lt_channel(rnd, x_hint, sy, gy, depth),
            })
            self.lt_last_t = now
        # draw live bolts (negative bri = bolt channel for the shader)
        for b in self.lt_bolts:
            age = now - b["born"]
            fade = max(0.0, 1.0 - age / LT_LIFE)
            pulse = 1.0 + LT_ATTACK_PULSE * max(0.0, 1.0 - age * LT_LAUNCH_K)
            dim = LT_DIM_FAR + (1.0 - LT_DIM_FAR) * b["depth"]
            paint = LT_CORE_GAIN * b["energy"] * dim * fade * pulse
            for (a, c) in b["ch"]:
                if len(segs) >= MAXE:
                    return
                segs.append((a[0], a[1], c[0], c[1]))
                ebris.append(-paint)
                ehues.append(b["hue"] % 1.0)

    # ---- legacy hooks kept for slot contract ----

    def action_slot_label(self, slot):
        if slot == 1:
            return "SEA: %s" % COLOR_MODES[self.cmode]
        return "-"

    def _emit(self, segs, ebris, ehues, x0, y0, x1, y1, bri, hue,
              front=False):
        if len(segs) >= MAXE:
            return
        segs.append((x0, y0, x1, y1))
        ebris.append(bri + (2.0 if front else 0.0))
        ehues.append(hue % 1.0)

    # (_spawn_splash/_spawn_spark/_spawn_rebound/_pops_step retired
    # with the impact system)

    def _rain_step(self, segs, ebris, ehues, dt, slant, intensity,
                   lowmid, mid, resp, rain_mul, volley_mul):
        """DECOPLED rain (rebuilt): sky streaks fall independently of
        the sea; splashes spawn on their own schedule at wave-crest
        strike points. Bands choose which layer receives impacts
        (band 0 = front ... band 4 = back); loudness drives speed and
        brightness; beats trigger volleys of new streaks."""
        speed_m = (RAIN_SPEED_LO
                   + (RAIN_SPEED_HI - RAIN_SPEED_LO)
                   * max(min((intensity - 0.5) / 0.95, 1.0), 0.0)) \
            * (0.7 + 0.3 * resp) * (0.6 + 0.8 * self._last_rms)
        dens = RAIN_DENS_LO + (RAIN_DENS_HI - RAIN_DENS_LO) \
            * max(min((intensity - 0.5) / 0.95, 1.0), 0.0)
        active = int(RAIN_CAP * dens * rain_mul)
        rng = random.Random()

        # ---- beat volleys: a beat triggers a burst of new streaks,
        # scaled by the preset's volley gain ----
        if (volley_mul > 0.01 and self._last_beat > 0.5
                and self.now - self.last_volley_t > RAIN_VOLLEY_COOL):
            self.last_volley_t = self.now
            for _ in range(int(RAIN_VOLLEY_MAX * volley_mul)):
                dr = self.drops[rng.randrange(len(self.drops))]
                dr.reset(rng)

        # ---- band -> layer routing: the strongest band biases which
        # layer the NEXT spawned drops belong to ----
        groups = self._last_groups
        if groups and max(groups) > 0.01:
            hot = groups.index(max(groups))   # 0=bass .. 4=treble
        else:
            hot = rng.randrange(SEA_N)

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
            # recycled drops adopt the currently-hot band's layer so
            # the hits migrate toward the dominant frequency region
            if dr.y < RAIN_SPAWN_TOP - RAIN_SPAWN_SPAN:
                dr.reset(rng)
                dr.dp = min(max(hot / float(SEA_N - 1)
                                + rng.uniform(-0.1, 0.1), 0.0), 1.0)
                continue
            fl = min(dr.vy * speed_s * streak_s * RAIN_STREAK_K,
                     RAIN_STREAK_MAX)
            bri = (RAIN_GAIN
                   * (RAIN_DEPTH_DIM
                      + (1.0 - RAIN_DEPTH_DIM) * dr.dp)
                   * (0.55 + 0.5 * lowmid + 0.4 * mid))
            self._emit(segs, ebris, ehues,
                       dr.x, dr.y, dr.x - slant * fl, dr.y + fl,
                       bri, self.hue + dr.hue)

        # ---- independent splashes RETIRED with the impact system.
        # Crest strikes still append to trails (beat detonations use
        # them? — retired too). Nothing spawns here anymore. ----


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
        # treble for sky-energy; slow eased hue crawl for the sea
        groups_arr = data.get("groups")
        treble = 0.0
        if groups_arr is not None and len(groups_arr) > 4:
            treble = float(groups_arr[4])
        self._set(prog, "u_treble", treble)
        self._hue_drift += SEA_HUE_DRIFT_HZ * self.dt_real
        self._set(prog, "u_hueDrift", self._hue_drift)
        # ambient lightning flash REMOVED: full-screen brightness
        # spikes are a photosensitivity hazard. Bolts glow via the
        # core+halo passes only, at a hard brightness cap.
        # sky: presets 1+ share the stormnight gradient (dusk + cold
        # horizon glow); BLANK stays plain dark. Legacy numeric ids
        # collapse onto this id space cleanly (1,2,3 -> >=1).
        self._set(prog, "u_wetsky", 0.0 if weather < 0.5 else 1.0)
        dt = min(getattr(self, "dt_real", 0.016), 0.05)
        windv = app.mode_value(4)
        groups = data["groups"]
        amts = getattr(app, "channel_amounts", [1.0] * 5)
        bass = groups[0] * amts[0]
        lowmid = groups[1] * amts[1]
        mid = groups[2] * amts[2]
        beat = data["beat"]

        # ---- WIND: fixed slant, BALANCE-driven, or calm ----
        if 8.0 < windv < 9.0:       # BALANCE: slant follows stereo
            bal = getattr(app, "audio_balance", 0.0)
            if abs(bal) < WIND_BALANCE_DEAD:
                bal = 0.0           # mono/quiet: calm vertical rain
            wind = bal * WIND_BALANCE_GAIN
        elif windv >= 9.0:          # OFF/CALM: vertical rain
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
        # cache state for the CPU-side crest evaluator (_crest_y):
        # groups/resp/beat/aspect mirror the shader's wave heave
        groups = data.get("groups")
        self._last_groups = [float(g) for g in groups] if groups is not None \
            else [0.0] * SEA_N
        self._last_resp = resp
        self._last_beat = beat
        self._last_rms = float(data.get("rms", 0.0) or 0.0)
        self._last_balance = float(getattr(app, "audio_balance", 0.0)
                                   or 0.0)
        w, h = app.win.get_framebuffer_size()
        self._last_aspect = w / max(h, 1)

        segs, ebris, ehues = [], [], []

        # ---- preset parameters: density, volleys, bolts ----
        pi = min(int(weather + 0.5), len(PRESETS) - 1)
        _, rain_mul, volley_mul, bolt_mul = PRESETS[pi]

        # ---- segment packing priority: bolts first, rain after ----
        if bolt_mul > 0.01:
            self._lt_step(segs, ebris, ehues, dt, now, intensity,
                          self._last_groups, beat, resp, bolt_mul)
        room = MAXE - len(segs)
        rain_segs, rain_bri, rain_hue = [], [], []
        if room < 0:
            room = 0

        # rain runs in every wet preset (DRIZZLE upward)
        if rain_mul > 0.01 and room > 0:
            self._rain_step(rain_segs, rain_bri, rain_hue, dt, wind,
                            intensity, lowmid, mid, resp, rain_mul,
                            volley_mul)
            segs.extend(rain_segs[:room])
            ebris.extend(rain_bri[:room])
            ehues.extend(rain_hue[:room])

        n = len(segs)
        # PERF: sort by brightness descending so the shader's segment
        # loops can early-break once contributions fall below the
        # visible floor (most dim rain segments contribute nothing).
        order = sorted(range(n), key=lambda i: -abs(ebris[i]))
        segs = [segs[i] for i in order]
        ebris = [ebris[i] for i in order]
        ehues = [ehues[i] for i in order]
        while len(segs) < MAXE:
            segs.append((0.0, 0.0, 0.0, 0.0))
            ebris.append(0.0)
            ehues.append(0.0)

        # vec4[MAXE] / float[MAXE]: properly-shaped numpy arrays,
        # built VECTORIZED (the per-element Python loop cost ~1.5ms
        # per frame in the bench — 18% of the entire frame budget).
        # Scene._set's tuple fallbacks can silently fail on array
        # uniforms and blank rain/bolts entirely (see the mystify
        # u_seg incident); failures here log loudly every frame.
        seg_arr = np.zeros((MAXE, 4), dtype="f4")
        bri_arr = np.zeros(MAXE, dtype="f4")
        hue_arr = np.zeros(MAXE, dtype="f4")
        if n:
            seg_arr[:] = np.asarray(segs, dtype="f4").reshape(MAXE, 4)
            bri_arr[:] = np.asarray(ebris, dtype="f4").reshape(MAXE)
            hue_arr[:] = np.asarray(ehues, dtype="f4").reshape(MAXE)
        self._set(prog, "u_nedges", n)
        try:
            prog["u_seg"].value = seg_arr
            prog["u_ebri"].value = bri_arr
            prog["u_ehue"].value = hue_arr
        except Exception as exc:
            print("[storm] segment uniform upload failed: %r" % (exc,),
                  flush=True)
        # ---- splash/spark/pop arrays RETIRED with the impact
        # system; the shader no longer declares those uniforms ----

        # ---- beat detonation RETIRED with the impact system. Trails
        # no longer tracked; nothing spawns on beats here. ----

        # ---- HALF-RES ENVIRONMENT PRE-PASS ----
        # The env shader branch (u_pass=0) renders sky+sea+clouds into
        # a scene-owned half-resolution FBO; the app's regular draw
        # then runs the composite branch (u_pass=1) at full res,
        # upscaling the env and laying rain/bolts/trails on top.
        # Setting u_pass back to 1 before returning is essential: the
        # app's subsequent vao.render() must run the composite branch.
        ctx = getattr(app, "ctx", None)
        if ctx is None:
            return
        w, h = app.win.get_framebuffer_size()
        ew, eh = max(2, w // 2), max(2, h // 2)
        need = (self._env_fbo is None
                or self._env_fbo.width != ew or self._env_fbo.height != eh)
        if need:
            if self._env_fbo is not None:
                self._env_fbo.release()
            tex = ctx.texture((ew, eh), 4)
            tex.filter = (moderngl_module.LINEAR, moderngl_module.LINEAR)
            tex.repeat_x = tex.repeat_y = False
            self._env_tex = tex
            self._env_fbo = ctx.framebuffer(tex)
        if self._env_vao is None or self._env_vao_prog is not prog:
            quad = getattr(app, "quad", None)
            if quad is None:
                quad = ctx.buffer(np.array(
                    [-1, -1, 1, -1, -1, 1, 1, 1], dtype="f4").tobytes())
            self._env_vao = ctx.vertex_array(prog, [(quad, "2f", "in_pos")])
            self._env_vao_prog = prog
        try:
            self._set(prog, "u_pass", 0)
            self._set(prog, "u_env", 1)
            self._env_tex.use(1)
            self._env_fbo.use()
            self._env_vao.render(moderngl_module.TRIANGLE_STRIP)
        except Exception as exc:
            print("[storm] env pre-pass failed: %r" % (exc,), flush=True)
        finally:
            self._set(prog, "u_pass", 1)
        # composite will read u_env on unit 1; re-bind after the env
        # pass stole the binding
        self._env_tex.use(1)
