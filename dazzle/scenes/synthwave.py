# dazzle/scenes/synthwave.py
# 17: SYNTHWAVE DRIVE — high-fidelity neon highway. Framing: the sun
# renders in CENTERED coordinates (aspect-corrected, always a perfect
# circle). Every track concept centres the driver: a strong left AND
# right line always flanks the seating position. Road line colours
# VARY with depth (hue travels near->far, saturation rises with music
# energy). Y cycles star styles — all circular points of light.
#
# MOUNTAINS (R slot, v2 — WIREFRAME RIDGES): BARREN / LOW / MED / HIGH.
# Smooth multi-octave ridgelines (value noise, not raw hash spikes),
# drawn as TRON-STYLE WIREFRAME: dark body fill + glowing contour
# lines running ALONG the ridge at fixed heights, rim-lit where they
# face the sun. Layers are theme-hued with a HAZE gradient (farmer =
# paler/cooler), so the range reads as believable distance layers.
# The audio reaction is smooth (low-passed band levels) and ranges
# appear from the FIRST preset (off/low/medium/high = 0/1/2/3 layers
# with rising amplitude — no more nothing-until-max).
#
# SUNRAY_END: where the sun's scanline rays terminate, as a fraction
# of the sun's height measured from the sun's bottom edge (0.62 =
# classic look; 1.0 = full-disc rays; lower = stubbier rays).
#
# Q = eight track concepts (v2 rework of the new four; the original
# four keep their polished geometry):
#   GRIDWAY / FREEWAY / CANYON / RIBBON  — originals (polished)
#   SPLIT  — dual carriageway with median LIGHT BARS and proper
#            lanes/lights per side (reads as a real divided highway)
#   SPIRAL — gentle S-ribbon lanes INSIDE a fixed pair of rails (the
#            twist lives in the lane lines, not the whole world —
#            reads as a spiral descent without warping everything)
#   RINGS  — bold glowing depth-arcs with pulse ENVELOPES (each arc
#            carries one of five bands; hits travel outward as a
#            radar sweep — thin crisper lines, flash then decay)
#   BRIDGE — suspension causeway rebuilt in screen space: the cable
#            curve is evaluated per depth-slice in world height and
#            projected exactly like the road lines, so cables/strands
#            sit correctly; strands connect rail->cable vertically.
#
# CONTROLS:
#   Q TRACK     — 8 concepts above
#   W RECOLOR   — action: roll a new palette family
#   E SUNMOVE   — MANUAL / CENTER / DRIFT / HOT (sun behaviour)
#   R SCENERY   — BARREN / LOW / MED / HIGH (mountains + pylons)
#   T PULSE     — STILL / ALIVE / ELECTRIC / SOLAR FLARE (audio punch)
#   Y STARS     — PIXEL / PINPOINT / TWINKLE / NOVA (star styles)
import math
import random

import pyglet
from pyglet.window import key as K

from .base import Scene, COMMON_GLSL, INTERACT_UNIFORMS

# ------------------------------------------------------------------
# NAMED CONSTANTS
# Heights are v_uv units: 0.0 = bottom of frame, 1.0 = top.
# x is CENTERED: 0.0 = screen centre, aspect-scaled.
# ------------------------------------------------------------------

HORIZON_H = 0.30          # horizon: 30% up the frame
HORIZON_DIPS = 0.030      # horizon dip amplitude at full wave
HORIZON_OCCLUDE = 0.9     # horizon-seam occlusion opacity on the sun
BANK_ANGLE = 0.10         # camera bank in curves, radians (~5.7 deg)
BANK_GAIN = 1.0           # bank response to the tilt signal
BANK_SMOOTH = 3.0         # bank smoothing rate (higher = snappier)

SUN_RADIUS = 0.195        # sun radius — ~39% frame height
SUN_CENTER_H = 0.44       # sun centre height

# E slot: sun behaviour
SUNMOVE_NAMES = ["MANUAL", "CENTER", "DRIFT", "HOT"]
DRIFT_AMPL = 0.34         # drift excursion each side (centered units)
DRIFT_OMEGA = 0.09        # drift angular speed (rad/s) — very slow
HOT_BOOST = 2.1           # HOT: sun brightness multiplier
HOT_WHITE = 0.45          # HOT: whiteness blended into the sun colour
HOT_PULSE = 0.35          # HOT: extra audio-driven flare depth

# Q slot: track concepts
TRACK_NAMES = ["GRIDWAY", "FREEWAY", "CANYON", "RIBBON",
               "SPLIT", "SPIRAL", "RINGS", "BRIDGE"]
GRID_HUE_SPAN = 0.32      # hue travel from near lines to far lines
GRID_HUE_DRIFT = 0.05     # slow autonomous hue wobble amplitude
GRID_SAT_BASE = 0.55      # saturation floor (silence)
GRID_SAT_RANGE = 0.40     # saturation rise with energy
FW_LANE_IN = 1.9          # FREEWAY inner dividers
FW_LANE_OUT = 5.7         # FREEWAY outer dividers
CAN_RAIL = 4.2            # canyon rail distance from centre
CAN_WALL_OUT = 5.8        # outer edge of the glowing wall band
CAN_WALL_BAL = 0.75       # wall band glow strength
RIB_RAIL = 3.4            # ribbon rail distance from centre
RIB_DASH_PERIOD = 14.0
RIB_DASH_LEN = 3.4
# SPLIT (v2): each side is a full mini-road: 2 lanes + edge rails +
# median light bars that pulse with the bass
SPLIT_ROAD_C = 3.6        # carriageway centre offset from screen mid
SPLIT_ROAD_HW = 3.0       # carriageway half-width
SPLIT_LANES = 1.5         # inner lane divider offsets per side
SPLIT_BAR_PULSE = 0.9     # median bar brightness from bass
SPLIT_BAR_GAP = 2.2       # light bar dash period along depth
# SPIRAL (v2): rails stay parallel; the LANE lines spiral
SPIRAL_RAILS = 3.2        # fixed rail distance from centre
SPIRAL_TWIST = 0.55       # lane-line lateral swing amplitude (world)
SPIRAL_TWISTS = 2         # full swings along the visible depth
SPIRAL_FLEX = 0.45        # music flex of the swing (x mid band)
# RINGS (v2): crisp arcs + travelling pulse envelopes
RING_PERIOD = 2.8         # world units between arcs
RING_LINE_W = 0.055       # arc line half-width (world units)
RING_TRAVEL = 0.45        # arcs drift toward the driver (speed)
RING_FLASH = 1.9          # band-hit flash strength
RING_DECAY = 2.2          # flash decay rate (larger = snappier)
RING_SPOKE_BAL = 0.10     # radial spoke faintness
# BRIDGE (v2): proper screen-space projection of the cable system
BRG_RAIL = 3.0            # rail distance from centre
BRG_CABLE_H = 1.45        # cable top height above the road (world)
BRG_SAG = 0.85            # catenary sag depth (world units)
BRG_SAG_SWAY = 0.40       # music sway of the sag (x mid band)
BRG_SPAN = 12.0           # pylon-to-pylon span along depth
BRG_STRAND_GAP = 1.5      # strand spacing along depth
BRG_STRAND_W = 0.05       # strand half-width (world units)

# sun scanlines: scroll upward and fade out as they rise.
SCAN_SPLIT = 0.62
SUNRAY_END = 0.32
SCAN_COUNT = 11.0
SCAN_SCROLL = 0.22
SCAN_FADE = 0.85
SCAN_AA = 1.3

# sun audio
SUN_MID_PULSE = 0.55
SUN_BEAT_KICK = 0.10
SUN_WARP_QUAKE = 0.22
SUN_QUAKE_RING = 1.4
QUAKE_RING_SPEED = 1.6
WARP_DEPTH = 0.012
WARP_FREQ = 5.0
SUN_CORE = 0.92
GLOW_IN = 0.22
GLOW_OUT = 0.16
SHIMMER_DEPTH = 0.35
SHIMMER_SPEED = 8.0
SKY_TOP = 0.055

ROAD_SCALE = 0.30
CELL_Z = 2.6
CELL_X = 2.6
ROAD_HALF = 9.0
LINE_AA = 1.3
GRID_PHASE_X = 0.5
LANE_OFFSET = 3.4
MARKER_WIDTH = 0.13
DASH_LEN = 2.2
DASH_PERIOD = 5.2

TILT_MAX = 26.0
TILT_GAIN = 1.0
TILT_SMOOTH = 2.5
CURVE_FIXED_AMPL = 0.9

BAND_NEAR_Z = 1.5
BAND_FAR_Z = 26.0
ENERGY_BASE = 0.50
BAND_PUNCH = 2.1
BEAT_PUNCH = 1.4
PULSE_SWEEP = 0.35
HORIZON_PULSE = 0.9

HILL_OMEGA = 0.16
HILL_SPEED_SCALE = 0.6
ROLL_FIXED = 1.0
ROLL_CREST_ENERGY = 0.25

# stars — all styles are CIRCULAR points of light
STAR_TREBLE_GAIN = 1.6
STAR_FLOOR = 0.18
STAR_BRIGHT = 0.85
PIX_DENS = 42.0
PIX_DOT_R = 0.20
PIX_HALO_R = 0.55
PIX_HALO_BAL = 0.30
PIN_DENS = 56.0
PIN_DOT_R = 0.06
PIN_BRIGHT = 0.70
TWK_DENS = 26.0
TWK_DOT_R = 0.09
TWK_FLARE = 1.6
NOVA_DENS = 30.0
NOVA_DOT_R = 0.11
NOVA_HALO_R = 0.50
NOVA_FLARE = 0.55
NOVA_ENV_POW = 2.0
NOVA_SURGE_CAP = 0.45

# mountains (R slot, v2 — WIREFRAME RIDGES):
# BARREN / LOW / MED / HIGH = 0/1/2/3 layers, amplitude scaling.
MTN_ON = 1.0              # master kill-switch (0.0 = never render)
MTN_AMP = [0.02, 0.07, .18, .22]   # height multiplier per R preset
MTN_LAYERS = [0, 4, 8, 16]            # visible ranges per R preset
MTN_NEAR_H = 0.135        # near ridge base height (v_uv units)
MTN_MID_H = 0.095
MTN_FAR_H = 0.062
MTN_BASS_GAIN = 0.65      # smooth bass heave on the near range
MTN_MID_GAIN = 0.40
MTN_TREBLE_GAIN = 0.35
MTN_BEAT_HEAVE = 0.26     # gentle beat punch (smoothed by shader)
MTN_CONTOUR_H = 7.0       # wireframe contour lines per ridge height
MTN_CONTOUR_W = 0.0001    # contour line half-width (v_uv units)
MTN_BODY = 0.10           # body fill darkness (vs pure silhouette)
MTN_SPEED = 0.05          # slow horizontal drift of the range
MTN_RIM = 0.85            # sunlit rim-light strength
MTN_HUE_SEP = 0.14        # hue step between layers (theme spread)
MTN_SAT = 0.70            # wireframe line saturation
MTN_HAZE = 0.15           # far layers wash toward the sky colour
MTN_RESP_GATE = 0.35      # min audio level before heave engages

PYLON_GAP = 6.0
PYLON_H = 1.1
PYLON_W = 0.11

PALETTE_FAMILIES = [
    {"name": "SUNSET", "sun": (0.02, 0.07), "grid": (0.50, 0.60)},
    {"name": "MAGMA",  "sun": (0.98, 0.03), "grid": (0.95, 0.02)},
    {"name": "NEON",   "sun": (0.55, 0.62), "grid": (0.83, 0.90)},
    {"name": "CANDY",  "sun": (0.88, 0.95), "grid": (0.30, 0.40)},
    {"name": "ACID",   "sun": (0.35, 0.45), "grid": (0.70, 0.80)},
    {"name": "CHROME", "mono": True},
]

SPEED_FIXED = 16.0

PYLON_PRESETS = [0.0, 0.35, 0.65, 0.95]
SCENERY_NAMES = ["BARREN", "LOW", "MED", "HIGH"]

RESP_PRESETS = [0.5, 1.0, 1.8, 2.8]
RESP_NAMES = ["STILL", "ALIVE", "ELECTRIC", "SOLAR FLARE"]

NBANDS = 5

_GLSL_DEFS = """
#define HORIZON_H    %.4f
#define HORIZON_DIPS %.4f
#define HORIZON_OCCLUDE %.4f
#define SUN_RADIUS   %.4f
#define SUN_CENTER_H %.4f
#define DRIFT_AMPL   %.4f
#define DRIFT_OMEGA  %.4f
#define HOT_BOOST    %.4f
#define HOT_WHITE    %.4f
#define HOT_PULSE    %.4f
#define GRID_HUE_SPAN %.4f
#define GRID_HUE_DRIFT %.4f
#define GRID_SAT_BASE %.4f
#define GRID_SAT_RANGE %.4f
#define FW_LANE_IN   %.4f
#define FW_LANE_OUT  %.4f
#define CAN_RAIL     %.4f
#define CAN_WALL_OUT %.4f
#define CAN_WALL_BAL %.4f
#define RIB_RAIL     %.4f
#define RIB_DASH_PERIOD %.4f
#define RIB_DASH_LEN %.4f
#define SPLIT_ROAD_C %.4f
#define SPLIT_ROAD_HW %.4f
#define SPLIT_LANES  %.4f
#define SPLIT_BAR_PULSE %.4f
#define SPLIT_BAR_GAP %.4f
#define SPIRAL_RAILS %.4f
#define SPIRAL_TWIST %.4f
#define SPIRAL_TWISTS %d
#define SPIRAL_FLEX  %.4f
#define RING_PERIOD  %.4f
#define RING_LINE_W  %.4f
#define RING_TRAVEL  %.4f
#define RING_FLASH   %.4f
#define RING_DECAY   %.4f
#define RING_SPOKE_BAL %.4f
#define BRG_RAIL     %.4f
#define BRG_CABLE_H  %.4f
#define BRG_SAG      %.4f
#define BRG_SAG_SWAY %.4f
#define BRG_SPAN     %.4f
#define BRG_STRAND_GAP %.4f
#define BRG_STRAND_W %.4f
#define SCAN_SPLIT   %.4f
#define SUNRAY_END   %.4f
#define SCAN_COUNT   %.2f
#define SCAN_SCROLL  %.4f
#define SCAN_FADE    %.4f
#define SCAN_AA      %.2f
#define SUN_MID_PULSE %.4f
#define SUN_BEAT_KICK %.4f
#define SUN_WARP_QUAKE %.4f
#define SUN_QUAKE_RING %.4f
#define QUAKE_RING_SPEED %.4f
#define WARP_DEPTH   %.4f
#define WARP_FREQ    %.2f
#define SUN_CORE     %.4f
#define GLOW_IN      %.4f
#define GLOW_OUT     %.4f
#define SHIMMER_DEPTH %.4f
#define SHIMMER_SPEED %.2f
#define SKY_TOP      %.4f
#define ROAD_SCALE   %.4f
#define CELL_Z       %.4f
#define CELL_X       %.4f
#define ROAD_HALF    %.4f
#define LINE_AA      %.2f
#define GRID_PHASE_X %.4f
#define LANE_OFFSET  %.4f
#define MARKER_WIDTH %.4f
#define DASH_LEN     %.4f
#define DASH_PERIOD  %.4f
#define BAND_NEAR_Z  %.4f
#define BAND_FAR_Z   %.4f
#define ENERGY_BASE  %.4f
#define BAND_PUNCH   %.4f
#define BEAT_PUNCH   %.4f
#define PULSE_SWEEP  %.4f
#define HORIZON_PULSE %.4f
#define TILT_MAX     %.4f
#define CURVE_FIXED_AMPL %.4f
#define HILL_OMEGA   %.4f
#define HILL_SPEED_SCALE %.4f
#define ROLL_FIXED   %.4f
#define ROLL_CREST_ENERGY %.4f
#define STAR_TREBLE_GAIN %.4f
#define STAR_FLOOR   %.4f
#define STAR_BRIGHT  %.4f
#define PIX_DENS     %.2f
#define PIX_DOT_R    %.4f
#define PIX_HALO_R   %.4f
#define PIX_HALO_BAL %.4f
#define PIN_DENS     %.2f
#define PIN_DOT_R    %.4f
#define PIN_BRIGHT   %.4f
#define TWK_DENS     %.2f
#define TWK_DOT_R    %.4f
#define TWK_FLARE    %.4f
#define NOVA_DENS    %.2f
#define NOVA_DOT_R   %.4f
#define NOVA_HALO_R  %.4f
#define NOVA_FLARE   %.4f
#define NOVA_ENV_POW %.4f
#define NOVA_SURGE_CAP %.4f
#define MTN_ON       %.4f
#define MTN_AMP_0    %.4f
#define MTN_AMP_1    %.4f
#define MTN_AMP_2    %.4f
#define MTN_AMP_3    %.4f
#define MTN_NEAR_H   %.4f
#define MTN_MID_H    %.4f
#define MTN_FAR_H    %.4f
#define MTN_BASS_GAIN %.4f
#define MTN_MID_GAIN %.4f
#define MTN_TREBLE_GAIN %.4f
#define MTN_BEAT_HEAVE %.4f
#define MTN_CONTOUR_H %.2f
#define MTN_CONTOUR_W %.4f
#define MTN_BODY     %.4f
#define MTN_SPEED    %.4f
#define MTN_RIM      %.4f
#define MTN_HUE_SEP  %.4f
#define MTN_SAT      %.4f
#define MTN_HAZE     %.4f
#define MTN_RESP_GATE %.4f
#define PYLON_GAP    %.4f
#define PYLON_H      %.4f
#define PYLON_W      %.4f
#define NBANDS       %d
""" % (HORIZON_H, HORIZON_DIPS, HORIZON_OCCLUDE, SUN_RADIUS,
       SUN_CENTER_H, DRIFT_AMPL, DRIFT_OMEGA, HOT_BOOST, HOT_WHITE,
       HOT_PULSE, GRID_HUE_SPAN, GRID_HUE_DRIFT, GRID_SAT_BASE,
       GRID_SAT_RANGE, FW_LANE_IN, FW_LANE_OUT, CAN_RAIL,
       CAN_WALL_OUT, CAN_WALL_BAL, RIB_RAIL, RIB_DASH_PERIOD,
       RIB_DASH_LEN,
       SPLIT_ROAD_C, SPLIT_ROAD_HW, SPLIT_LANES, SPLIT_BAR_PULSE,
       SPLIT_BAR_GAP,
       SPIRAL_RAILS, SPIRAL_TWIST, SPIRAL_TWISTS, SPIRAL_FLEX,
       RING_PERIOD, RING_LINE_W, RING_TRAVEL, RING_FLASH, RING_DECAY,
       RING_SPOKE_BAL,
       BRG_RAIL, BRG_CABLE_H, BRG_SAG, BRG_SAG_SWAY, BRG_SPAN,
       BRG_STRAND_GAP, BRG_STRAND_W,
       SCAN_SPLIT, SUNRAY_END, SCAN_COUNT, SCAN_SCROLL, SCAN_FADE,
       SCAN_AA, SUN_MID_PULSE, SUN_BEAT_KICK, SUN_WARP_QUAKE,
       SUN_QUAKE_RING, QUAKE_RING_SPEED,
       WARP_DEPTH, WARP_FREQ, SUN_CORE, GLOW_IN, GLOW_OUT,
       SHIMMER_DEPTH, SHIMMER_SPEED, SKY_TOP,
       ROAD_SCALE, CELL_Z, CELL_X, ROAD_HALF, LINE_AA, GRID_PHASE_X,
       LANE_OFFSET, MARKER_WIDTH, DASH_LEN, DASH_PERIOD,
       BAND_NEAR_Z, BAND_FAR_Z, ENERGY_BASE, BAND_PUNCH, BEAT_PUNCH,
       PULSE_SWEEP, HORIZON_PULSE, TILT_MAX, CURVE_FIXED_AMPL,
       HILL_OMEGA, HILL_SPEED_SCALE, ROLL_FIXED, ROLL_CREST_ENERGY,
       STAR_TREBLE_GAIN, STAR_FLOOR, STAR_BRIGHT,
       PIX_DENS, PIX_DOT_R, PIX_HALO_R, PIX_HALO_BAL,
       PIN_DENS, PIN_DOT_R, PIN_BRIGHT,
       TWK_DENS, TWK_DOT_R, TWK_FLARE,
       NOVA_DENS, NOVA_DOT_R, NOVA_HALO_R, NOVA_FLARE,
       NOVA_ENV_POW, NOVA_SURGE_CAP,
       MTN_ON, MTN_AMP[0], MTN_AMP[1], MTN_AMP[2], MTN_AMP[3],
       MTN_NEAR_H, MTN_MID_H, MTN_FAR_H,
       MTN_BASS_GAIN, MTN_MID_GAIN, MTN_TREBLE_GAIN, MTN_BEAT_HEAVE,
       MTN_CONTOUR_H, MTN_CONTOUR_W, MTN_BODY, MTN_SPEED, MTN_RIM,
       MTN_HUE_SEP, MTN_SAT, MTN_HAZE, MTN_RESP_GATE,
       PYLON_GAP, PYLON_H, PYLON_W, NBANDS)

OPTS = [
    {"name": "TRACK", "labels": TRACK_NAMES,
     "values": [0.0, 1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0]},
    {"name": "RECOLOR", "labels": ["-"], "values": [0.0]},
    {"name": "SUNMOVE", "labels": SUNMOVE_NAMES,
     "values": [0.0, 1.0, 2.0, 3.0]},
    {"name": "SCENERY", "labels": SCENERY_NAMES,
     "values": [0.0, 1.0, 2.0, 3.0]},
    {"name": "PULSE", "labels": RESP_NAMES,
     "values": [0.0, 1.0, 2.0, 3.0]},
    {"name": "STARS", "labels": ["PIXEL", "PINPOINT", "TWINKLE", "NOVA"],
     "values": [0.0, 1.0, 2.0, 3.0]},
]

ACTIONS = {K.W: "action_recolor"}

FRAG_SRC = """
#version 330
""" + INTERACT_UNIFORMS + """
uniform float u_speed;   // steady forward speed (fixed, audio-free)
uniform float u_tilt;    // smoothed spectral tilt (road bend)
uniform float u_bank;    // camera bank angle, radians (curve lean)
uniform float u_pyl;     // scenery preset: pylons + mountain layers
uniform float u_resp;    // pulse scalar (T)
uniform float u_sunmove; // sun behaviour mode (E)
uniform float u_manual;  // manual sun x offset
uniform float u_track;   // track concept (Q)
uniform float u_stars;   // star style (Y)
uniform vec3  u_pal;     // sunHue, gridHue, skyHue
uniform float u_mono;    // monochrome flag
in  vec2 v_uv;
out vec4 frag;
""" + COMMON_GLSL + _GLSL_DEFS + """

// antialiased line profile with pixel-accurate softness
float aaLine(float d, float halfWidth) {
    float aa = LINE_AA / (u_res.y * 0.5);
    return 1.0 - smoothstep(halfWidth - aa, halfWidth + aa, d);
}

// circular point of light: soft radial falloff, round on screen
float dotGlow(float d, float r) {
    return exp(-(d * d) / max(r * r, 1e-6));
}

// chunkier round dot: hard-ish core with a soft skirt
float dotRound(float d, float coreR, float skirtR) {
    return smoothstep(coreR, coreR * 0.45, d)
         + smoothstep(skirtR, coreR, d) * 0.35;
}

// value-noise ridgeline: smooth, believable mountain profile
// (two octaves of interpolated hash noise, sharpened mildly)
float vnoise(float x) {
    float i = floor(x);
    float f = fract(x);
    f = f * f * (3.0 - 2.0 * f);           // smoothstep interpolation
    return mix(hash11(i), hash11(i + 1.0), f);
}

float ridgeH(float xw, float feat) {
    float n = vnoise(xw * feat) * 0.65
            + vnoise(xw * feat * 2.3 + 13.7) * 0.25
            + vnoise(xw * feat * 5.1 + 41.3) * 0.10;
    return pow(n, 1.25);
}

void main() {
    float t = u_time;
    float bass = u_ch[0] * u_amt[0];
    float lowmid = u_ch[1] * u_amt[1];
    float mid  = u_ch[2] * u_amt[2];
    float highmid = u_ch[3] * u_amt[3];
    float high = u_ch[4] * u_amt[4];
    float beat = pow(u_beat, 1.5);

    // ------------------------------------------------------------
    // steady forward glide; camera banks slightly into curves
    // ------------------------------------------------------------
    float dist = t * u_speed;
    float curveOff = u_tilt * TILT_MAX * 0.010
        + CURVE_FIXED_AMPL * 0.10 * sin(t * 0.11);

    float aspect = u_res.x / u_res.y;
    float xc = (v_uv.x - 0.5) * aspect;
    float yc = v_uv.y;
    float px = 1.0 / u_res.y;

    // bank: rotate the whole frame a few degrees around the horizon
    float bankC = cos(-u_bank);
    float bankS = sin(-u_bank);
    vec2 bc = vec2(xc, yc - HORIZON_H);
    bc = mat2(bankC, -bankS, bankS, bankC) * bc;
    xc = bc.x;
    float ycB = bc.y + HORIZON_H;

    // terrain: v12-style plane warp
    float hillPhase = dist * HILL_OMEGA * HILL_SPEED_SCALE;
    float nearWave = sin(hillPhase) * ROLL_FIXED;
    float roadHorizon = HORIZON_H + nearWave * HORIZON_DIPS;

    // ------------------------------------------------------------
    // SUN X POSITION — E slot
    // ------------------------------------------------------------
    float sunX = 0.0;
    if (u_sunmove < 0.5) {
        sunX = u_manual;
    } else if (u_sunmove < 1.5) {
        sunX = 0.0;
    } else {
        sunX = DRIFT_AMPL * sin(t * DRIFT_OMEGA);
    }

    // ------------------------------------------------------------
    // LAYER 1: SKY + STARS
    // ------------------------------------------------------------
    vec3 col = vec3(0.0);
    float skyT = clamp((ycB - HORIZON_H) / (1.0 - HORIZON_H),
                       0.0, 1.0);
    vec3 skyBot = hsv(fract(u_pal.z + 0.15), 0.65, 0.26);
    vec3 skyTop = hsv(fract(u_pal.z + 0.62), 0.80, SKY_TOP);
    col += mix(skyBot, skyTop, pow(skyT, 0.75));

    float starZone = smoothstep(HORIZON_H + 0.12,
                                HORIZON_H + 0.30, ycB);
    if (starZone > 0.001) {
        float ign = STAR_FLOOR + STAR_TREBLE_GAIN * high;
        float starSum = 0.0;

        if (u_stars < 0.5) {
            vec2 sgv = vec2(PIX_DENS);
            vec2 gid = floor(vec2(xc, ycB) * sgv);
            vec2 gf = fract(vec2(xc, ycB) * sgv) - 0.5;
            float h1 = hash21(gid + 3.1);
            vec2 sofs = vec2(hash21(gid + 7.7),
                             hash21(gid + 9.3)) - 0.5;
            float dStar = length(gf - sofs * 0.6);
            float tw = 0.6 + 0.4 * sin(t * 1.8 + h1 * 6.2831);
            float br = pow(h1, 12.0) * STAR_BRIGHT
                     * clamp(ign * tw, 0.0, 1.4);
            starSum = dotRound(dStar, PIX_DOT_R, PIX_HALO_R)
                    * (1.0 + PIX_HALO_BAL) * br;
        } else if (u_stars < 1.5) {
            vec2 sgv = vec2(PIN_DENS);
            vec2 gid = floor(vec2(xc, ycB) * sgv);
            vec2 gf = fract(vec2(xc, ycB) * sgv) - 0.5;
            float h1 = hash21(gid + 3.1);
            vec2 sofs = vec2(hash21(gid + 7.7),
                             hash21(gid + 9.3)) - 0.5;
            float dStar = length(gf - sofs * 0.6);
            float tw = 0.7 + 0.3 * sin(t * 2.4 + h1 * 6.2831);
            float br = pow(h1, 10.0) * PIN_BRIGHT
                     * clamp(ign * tw, 0.0, 1.2);
            starSum = dotGlow(dStar, PIN_DOT_R) * br;
        } else if (u_stars < 2.5) {
            vec2 sgv = vec2(TWK_DENS);
            vec2 gid = floor(vec2(xc, ycB) * sgv);
            vec2 gf = fract(vec2(xc, ycB) * sgv) - 0.5;
            float h1 = hash21(gid + 3.1);
            vec2 sofs = vec2(hash21(gid + 7.7),
                             hash21(gid + 9.3)) - 0.5;
            float dStar = length(gf - sofs * 0.6);
            float ph = fract(h1 * 7.31 + t * 0.22);
            float flick = smoothstep(0.55, 0.95, sin(ph * 6.2831)
                                     * 0.5 + 0.5);
            float flare = flick * (0.35 + TWK_FLARE * u_resp
                                   * (mid * 0.6 + high * 0.8));
            float br = (STAR_FLOOR * 0.6 + flare)
                     * pow(h1, 6.0) * STAR_BRIGHT;
            starSum = dotGlow(dStar, TWK_DOT_R)
                    * (1.0 + 0.3 * flare) * br;
        } else {
            vec2 sgv = vec2(NOVA_DENS);
            vec2 gid = floor(vec2(xc, ycB) * sgv);
            vec2 gf = fract(vec2(xc, ycB) * sgv) - 0.5;
            float h1 = hash21(gid + 3.1);
            vec2 sofs = vec2(hash21(gid + 7.7),
                             hash21(gid + 9.3)) - 0.5;
            float dStar = length(gf - sofs * 0.6);
            float delay = h1 * 0.35;
            float env = clamp((u_beat - delay) / (1.0 - delay),
                              0.0, 1.0);
            float surge = min(pow(env, NOVA_ENV_POW) * NOVA_FLARE
                              * u_resp, NOVA_SURGE_CAP);
            float br = (STAR_FLOOR + surge * 0.5)
                     * pow(h1, 10.0) * STAR_BRIGHT
                     * clamp(ign, 0.0, 1.3);
            float core = dotGlow(dStar, NOVA_DOT_R);
            float halo = dotGlow(dStar, NOVA_HALO_R);
            starSum = (core + halo * 0.35 * (1.0 + surge)) * br;
        }
        col += vec3(starSum * starZone);
    }

    // ------------------------------------------------------------
    // LAYER 2: SUN (circle guaranteed: aspect-corrected upstream)
    // ------------------------------------------------------------
    vec2 sunC = vec2(sunX, SUN_CENTER_H);
    vec2 sd = vec2(xc, ycB) - sunC;
    float sr = length(sd);

    float midPulse = 1.0 + SUN_MID_PULSE * u_resp
                   * (mid + 0.25 * sin(t * SHIMMER_SPEED) * mid);

    float hotMode = step(2.5, u_sunmove);
    float kick = SUN_BEAT_KICK * beat
               + SUN_WARP_QUAKE * hotMode * beat * beat;
    float ringGlow = 0.0;
    if (hotMode > 0.5) {
        float ringR = (1.0 - beat) * QUAKE_RING_SPEED * SUN_RADIUS;
        ringGlow = exp(-abs(sr - ringR) * 24.0)
                 * SUN_QUAKE_RING * beat * step(0.001, ringR);
    }
    float rad = SUN_RADIUS * (1.0 + kick
               + 0.08 * (midPulse - 1.0));

    vec3 sunCol = hsv(fract(u_pal.x + 0.02 * sin(t * 0.05)),
                      0.88 * (1.0 - HOT_WHITE * hotMode
                              * (0.4 + 0.6 * beat)),
                      1.0);

    float ang = atan(sd.y, sd.x);
    float warp = WARP_DEPTH * u_resp
        * (0.6 * bass * sin(ang * WARP_FREQ + t * 3.1)
           + 0.4 * high * sin(ang * WARP_FREQ * 2.0 - t * 4.7));
    float edgeAA = SCAN_AA * px;
    float disc = 1.0 - smoothstep(rad - edgeAA, rad + edgeAA,
                                  sr + warp * 0.5);

    float sunBot = sunC.y - SUN_RADIUS;
    float yn = (ycB - sunBot) / (2.0 * SUN_RADIUS);
    float zone = 1.0 - smoothstep(SUNRAY_END - 0.10,
                                  SUNRAY_END, yn);
    float bandY = sunBot + yn * 2.0 * SUN_RADIUS;
    float sf = SCAN_COUNT / (SUN_RADIUS * SCAN_SPLIT * 2.0);
    float saw = fract(bandY * sf + t * SCAN_SCROLL * sf);
    float rise = 1.0 - SCAN_FADE * yn / SCAN_SPLIT;
    float bandEdge = SCAN_AA * px * sf;
    float band = smoothstep(0.38 - bandEdge, 0.38 + bandEdge, saw)
               * rise;
    float scanMask = 1.0 - (1.0 - band) * zone;

    float hotBoost = 1.0 + hotMode * (HOT_BOOST - 1.0
        + HOT_PULSE * u_resp * (bass + 0.5 * high));

    vec3 sunAcc = sunCol * disc * scanMask
                * (SUN_CORE * midPulse * (1.0 + 0.3 * kick)
                   * hotBoost);
    float sink = smoothstep(HORIZON_H + 0.02, HORIZON_H - 0.03, ycB);
    sunAcc *= 1.0 - sink * HORIZON_OCCLUDE;
    col += sunAcc;

    col += sunCol * ringGlow * (1.0 - sink * HORIZON_OCCLUDE);

    col += sunCol * exp(-sr * 6.4) * GLOW_IN * u_resp * midPulse
         * (1.0 + kick) * step(HORIZON_H - 0.01, ycB)
         * (1.0 - sink * HORIZON_OCCLUDE) * hotBoost;
    col += sunCol * exp(-sr * 8.8) * GLOW_OUT
         * (0.5 + 0.5 * midPulse) * (1.0 + 0.7 * kick) * hotBoost;

    // ------------------------------------------------------------
    // LAYER 2.5: MOUNTAINS v2 — WIREFRAME RIDGES.
    // u_pyl picks preset 0..3: BARREN / LOW / MED / HIGH ->
    // 0/1/2/3 ranges with rising amplitude (visible from LOW!).
    // Smooth multi-octave ridgelines; TRON wireframe = dark body
    // + glowing horizontal contour lines + sunlit rim on the crest.
    // Layers take theme hues stepped by MTN_HUE_SEP; far layers
    // haze toward the sky colour. Audio reaction is SMOOTH: the
    // heave gates on MTN_RESP_GATE so silence sits calm.
    // ------------------------------------------------------------
    float mPreset = floor(u_pyl * 3.0 + 0.5);       // 0..3
    float mAmp;                                      // per-preset amp
    if (mPreset < 0.5)      { mAmp = MTN_AMP_0; }
    else if (mPreset < 1.5) { mAmp = MTN_AMP_1; }
    else if (mPreset < 2.5) { mAmp = MTN_AMP_2; }
    else                    { mAmp = MTN_AMP_3; }
    int mLayers = int(mPreset);

    if (MTN_ON > 0.5 && mLayers > 0 && ycB > HORIZON_H - 0.01) {
        // smooth audio drives: gate small noise, keep heave fluid
        float gBass = smoothstep(MTN_RESP_GATE, 1.0, bass);
        float gMid  = smoothstep(MTN_RESP_GATE, 1.0, mid);
        float gHigh = smoothstep(MTN_RESP_GATE, 1.0, high);
        for (int mi = 0; mi < 3; mi++) {
            if (mi >= mLayers) { continue; }
            // layer 0 = FAR (drawn first); nearer paints over
            bool isNear = (mi == int(mLayers) - 1);
            bool isFar  = (mi == 0);
            float mBase = isNear ? MTN_NEAR_H
                        : (isFar ? MTN_FAR_H : MTN_MID_H);
            float bandLvl = isNear ? gBass
                          : (isFar ? gHigh : gMid);
            float mGain = isNear ? MTN_BASS_GAIN
                        : (isFar ? MTN_TREBLE_GAIN : MTN_MID_GAIN);
            float feat = 4.5 * (1.0 + float(mi) * 0.55);
            float mx = xc * (1.0 + float(mi) * 0.30)
                     + t * MTN_SPEED * (1.0 + float(mi));
            float peak = ridgeH(mx, feat);
            float heave = 1.0 + mGain * u_resp * bandLvl
                        + (isNear ? MTN_BEAT_HEAVE * beat : 0.0);
            float hgt = HORIZON_H + mBase * mAmp
                      * (0.35 + peak * 1.5) * heave;
            float body = step(ycB, hgt)
                       * step(HORIZON_H - 0.01, ycB);
            // dark body fill (not pure black — wireframe reads on top)
            vec3 hazeCol = mix(skyBot, skyTop, skyT);
            float hazeK = MTN_HAZE * (1.0 - float(mi)
                                      / float(max(mLayers, 1)));
            vec3 layCol0 = hsv(fract(u_pal.x + MTN_HUE_SEP
                                     * float(mi)),
                               MTN_SAT, 0.14 + 0.05 * float(mi));
            vec3 silCol = mix(layCol0, hazeCol, hazeK * 0.8);
            col = mix(col, silCol, body * (1.0 - MTN_BODY)
                      + MTN_BODY * 0.0);
            // ---- wireframe: glowing contour lines along the body
            // (fixed height steps, Tron-style) + crest rim
            float ct = ycB / max(mBase * mAmp * 0.30, 1e-4);
            float ctStep = abs(fract(ct * MTN_CONTOUR_H
                                     / (peak + 0.35)) - 0.5);
            float contour = aaLine(ctStep * (mBase * mAmp),
                                   MTN_CONTOUR_W);
            vec3 wireCol = hsv(fract(u_pal.x + MTN_HUE_SEP
                                     * float(mi) + 0.04),
                               MTN_SAT, 1.0);
            float wireBright = (0.35 + 0.45 * u_resp * bandLvl)
                             * (1.0 - hazeK * 0.5);
            col += wireCol * contour * body * wireBright;
            // crest rim light (sun-facing edge)
            float rim = exp(-abs(ycB - hgt) * 260.0) * MTN_RIM;
            col += sunCol * rim * body * (0.55 + 0.45 * midPulse);
            // thin glowing outline at the silhouette edge
            col += wireCol * aaLine(abs(ycB - hgt), MTN_CONTOUR_W * 1.4)
                 * (0.6 + 0.4 * beat) * (1.0 - hazeK * 0.4);
        }
    }

    // ------------------------------------------------------------
    // LAYER 3: ROAD — eight concepts (Q). Originals polished
    // (edgePulse beat kick, band-crawling dividers). New four reworked.
    // ------------------------------------------------------------
    if (ycB < roadHorizon) {
        float rd = max(roadHorizon - ycB, 1e-5);
        float zFlat = ROAD_SCALE / rd;
        float zCam = zFlat;
        float z = zCam + dist;
        float xw = xc * zCam / ROAD_SCALE
                 - curveOff * zCam * zCam;

        float fog = exp(-zCam * 0.045);

        float bn = clamp((z - BAND_NEAR_Z)
                         / (BAND_FAR_Z - BAND_NEAR_Z), 0.0, 1.0);
        float lvl = mix(bass, 0.5 * (highmid + high), bn);
        lvl = max(lvl, lowmid * (1.0 - bn) * 0.8 + mid * 0.6);

        float energy = ENERGY_BASE
            + BAND_PUNCH * u_resp * lvl
            + BEAT_PUNCH * u_resp * beat;
        energy *= 0.85 + 0.15 * sin(z * 0.9 - t * PULSE_SWEEP * 8.0);
        energy *= 1.0 + ROLL_CREST_ENERGY * ROLL_FIXED
                 * abs(cos(hillPhase));

        float lineHue = fract(u_pal.y + bn * GRID_HUE_SPAN
                              + GRID_HUE_DRIFT * sin(t * 0.13 + bn * 2.0));
        float lineSat = clamp(GRID_SAT_BASE + GRID_SAT_RANGE
                              * (energy - ENERGY_BASE), 0.0, 1.0);
        vec3 lineCol = hsv(lineHue, lineSat, 1.0);
        vec3 markCol = hsv(fract(lineHue + 0.45), lineSat * 0.9, 1.0);
        float edgePulse = 1.0 + 0.45 * beat * u_resp;
        float divHue = fract(lineHue + 0.45
                             + 0.10 * lowmid * sin(t * 1.7 + bn * 3.0));
        vec3 divCol = hsv(divHue, lineSat * 0.9, 1.0);

        float dashPhase = fract(z / DASH_PERIOD);
        float dash = smoothstep(DASH_PERIOD - DASH_LEN,
                                DASH_PERIOD - DASH_LEN * 0.5,
                                dashPhase);

        if (u_track < 0.5) {
            // ---- GRIDWAY (original) ----
            float fz = fract(z / CELL_Z);
            float fx = fract(xw / CELL_X + GRID_PHASE_X);
            float aaScale = zCam * ROAD_SCALE / (rd * rd) * px;
            float lw = max(0.014, aaScale * 0.50);
            float lz = min(fz, 1.0 - fz) * CELL_Z;
            float lx = min(fx, 1.0 - fx) * CELL_X;
            float lineZ = aaLine(lz, lw);
            float lineX = aaLine(lx, lw * 0.8);
            col += lineCol * max(lineZ * 1.0, lineX * 0.72)
                 * fog * energy;

            float laneL = aaLine(abs(xw + LANE_OFFSET), MARKER_WIDTH);
            float laneR = aaLine(abs(xw - LANE_OFFSET), MARKER_WIDTH);
            col += divCol
                 * max(laneL, laneR) * dash * fog * energy * 1.35;

            float edgeD = abs(abs(xw) - ROAD_HALF);
            float edgeLine = aaLine(edgeD, MARKER_WIDTH * 1.7);
            col += hsv(fract(lineHue + 0.48), 0.85, 1.0)
                 * edgeLine * fog * energy * 1.15 * edgePulse;

            if (u_pyl > 0.001) {
                float pz = floor(z / PYLON_GAP);
                float pfrac = fract(z / PYLON_GAP);
                float hp = hash11(pz * 13.7);
                float lit = step(1.0 - u_pyl, hp);
                float pyD = abs(abs(xw) - (ROAD_HALF + 0.55));
                float body = aaLine(pyD, PYLON_W)
                           * step(PYLON_H, pfrac)
                           * step(pfrac, PYLON_H + 0.55);
                float lampZ = abs(pfrac - PYLON_H);
                float lamp = aaLine(pyD * 2.2, PYLON_W * 2.6)
                           * (1.0 - smoothstep(0.0, 0.10, lampZ));
                vec3 pyCol = hsv(fract(lineHue + 0.5 + hp * 0.3),
                                 0.75, 1.0);
                col += pyCol * (body * 0.35 + lamp * 1.4)
                     * lit * fog * energy * 1.4;
            }
        } else if (u_track < 1.5) {
            // ---- FREEWAY (original, polished) ----
            float laneInL = aaLine(abs(xw + FW_LANE_IN),
                                   MARKER_WIDTH * 0.85);
            float laneInR = aaLine(abs(xw - FW_LANE_IN),
                                   MARKER_WIDTH * 0.85);
            float laneOutL = aaLine(abs(xw + FW_LANE_OUT),
                                    MARKER_WIDTH * 0.85);
            float laneOutR = aaLine(abs(xw - FW_LANE_OUT),
                                    MARKER_WIDTH * 0.85);
            col += divCol * max(max(laneInL, laneInR),
                                 max(laneOutL, laneOutR))
                 * dash * fog * energy * 1.3;

            float edgeD = abs(abs(xw) - ROAD_HALF);
            float edgeLine = aaLine(edgeD, MARKER_WIDTH * 1.7);
            col += hsv(fract(lineHue + 0.48), 0.85, 1.0)
                 * edgeLine * fog * energy * 1.2 * edgePulse;

            float fzo = fract(z / (CELL_Z * 2.0));
            float lzo = aaLine(min(fzo, 1.0 - fzo) * CELL_Z * 2.0,
                               MARKER_WIDTH * 0.5);
            col += lineCol * lzo * fog * energy * 0.25;

            if (u_pyl > 0.001) {
                float pz = floor(z / PYLON_GAP);
                float pfrac = fract(z / PYLON_GAP);
                float hp = hash11(pz * 13.7);
                float lit = step(1.0 - u_pyl, hp);
                float pyD = abs(abs(xw) - (ROAD_HALF + 0.55));
                float body = aaLine(pyD, PYLON_W)
                           * step(PYLON_H, pfrac)
                           * step(pfrac, PYLON_H + 0.55);
                float lampZ = abs(pfrac - PYLON_H);
                float lamp = aaLine(pyD * 2.2, PYLON_W * 2.6)
                           * (1.0 - smoothstep(0.0, 0.10, lampZ));
                vec3 pyCol = hsv(fract(lineHue + 0.5 + hp * 0.3),
                                 0.75, 1.0);
                col += pyCol * (body * 0.35 + lamp * 1.4)
                     * lit * fog * energy * 1.4;
            }
        } else if (u_track < 2.5) {
            // ---- CANYON (original, bass-pumped walls) ----
            float railD = abs(abs(xw) - CAN_RAIL);
            float rails = aaLine(railD, MARKER_WIDTH * 1.9);
            col += hsv(fract(lineHue + 0.48), 0.85, 1.0)
                 * rails * fog * energy * 1.7 * edgePulse;

            float wallBreath = 1.0 + 0.8 * bass * u_resp
                             + 0.5 * beat;
            float wallBand = smoothstep(CAN_RAIL + 0.10,
                                        CAN_RAIL + 0.45,
                                        abs(xw))
                           * (1.0 - smoothstep(CAN_RAIL + 0.45,
                                               CAN_WALL_OUT,
                                               abs(xw)));
            col += markCol * wallBand * CAN_WALL_BAL
                 * fog * (energy * 0.8 + 0.2) * wallBreath;

            float dashC = smoothstep(DASH_PERIOD - DASH_LEN,
                                     DASH_PERIOD - DASH_LEN * 0.5,
                                     fract(z / (DASH_PERIOD * 1.6)));
            float laneL = aaLine(abs(xw + LANE_OFFSET * 0.6),
                                 MARKER_WIDTH * 0.7);
            float laneR = aaLine(abs(xw - LANE_OFFSET * 0.6),
                                 MARKER_WIDTH * 0.7);
            col += lineCol * max(laneL, laneR) * dashC
                 * fog * energy * 1.1;

            if (u_pyl > 0.001) {
                float pz = floor(z / PYLON_GAP);
                float pfrac = fract(z / PYLON_GAP);
                float hp = hash11(pz * 13.7);
                float lit = step(1.0 - u_pyl, hp);
                float pyD = abs(abs(xw) - (CAN_RAIL + 0.35));
                float body = aaLine(pyD, PYLON_W)
                           * step(PYLON_H, pfrac)
                           * step(pfrac, PYLON_H + 0.55);
                float lampZ = abs(pfrac - PYLON_H);
                float lamp = aaLine(pyD * 2.2, PYLON_W * 2.6)
                           * (1.0 - smoothstep(0.0, 0.10, lampZ));
                vec3 pyCol = hsv(fract(lineHue + 0.5 + hp * 0.3),
                                 0.75, 1.0);
                col += pyCol * (body * 0.35 + lamp * 1.4)
                     * lit * fog * energy * 1.4;
            }
        } else if (u_track < 3.5) {
            // ---- RIBBON (original, rms sheen) ----
            float railD = abs(abs(xw) - RIB_RAIL);
            float rails = aaLine(railD, MARKER_WIDTH * 1.4);
            col += hsv(fract(lineHue + 0.48), 0.85, 1.0)
                 * rails * fog * energy * 1.6 * edgePulse;

            float dashR = smoothstep(RIB_DASH_PERIOD - RIB_DASH_LEN,
                                     RIB_DASH_PERIOD
                                     - RIB_DASH_LEN * 0.5,
                                     fract(z / RIB_DASH_PERIOD));
            float laneL = aaLine(abs(xw + RIB_RAIL * 0.5),
                                 MARKER_WIDTH * 0.6);
            float laneR = aaLine(abs(xw - RIB_RAIL * 0.5),
                                 MARKER_WIDTH * 0.6);
            col += markCol * max(laneL, laneR) * dashR
                 * fog * energy * 1.2;

            float sheenAmt = 0.10 + 0.22 * u_rms * u_resp;
            float sheen = (1.0 - smoothstep(RIB_RAIL * 0.9,
                                            RIB_RAIL, abs(xw)))
                        * sheenAmt;
            col += lineCol * sheen * fog * energy;
        } else if (u_track < 4.5) {
            // ---- SPLIT v2: two REAL mini-roads, one each side of
            // a median of BASS-PULSING light bars. Each carriageway:
            // two edge rails, an inner lane divider, dashed lane
            // centres, asphalt sheen — a genuine divided highway.
            float splitCenter = SPLIT_ROAD_C
                * (1.0 + 0.22 * bass * u_resp + 0.10 * beat);
            // per-side distance: |x| mirrored around the median
            float sxc = abs(xw) - splitCenter;
            float edgeIn = aaLine(abs(sxc + SPLIT_ROAD_HW),
                                  MARKER_WIDTH * 1.4);
            float edgeOut = aaLine(abs(sxc - SPLIT_ROAD_HW),
                                   MARKER_WIDTH * 1.4);
            col += hsv(fract(lineHue + 0.48), 0.85, 1.0)
                 * max(edgeIn, edgeOut) * fog * energy
                 * 1.45 * edgePulse;
            // inner lane divider per side (solid, dimmer)
            float laneDiv = aaLine(abs(sxc), MARKER_WIDTH * 0.6);
            col += lineCol * laneDiv * fog * energy * 0.7;
            // dashed lane centres between divider and rails
            float dshS = smoothstep(SPLIT_BAR_GAP - 1.0,
                                    SPLIT_BAR_GAP - 0.5,
                                    fract(z / SPLIT_BAR_GAP));
            float laneDashL = aaLine(abs(sxc + SPLIT_LANES),
                                     MARKER_WIDTH * 0.55);
            float laneDashR = aaLine(abs(sxc - SPLIT_LANES),
                                     MARKER_WIDTH * 0.55);
            col += divCol * max(laneDashL, laneDashR) * dshS
                 * fog * energy * 1.05;
            // median light bars: bright pulses riding the bass
            float barDash = smoothstep(SPLIT_BAR_GAP - 0.9,
                                       SPLIT_BAR_GAP - 0.4,
                                       fract(z / SPLIT_BAR_GAP));
            float barPulse = 1.0 + SPLIT_BAR_PULSE * bass * u_resp
                           + 0.6 * beat;
            vec3 barCol = hsv(fract(lineHue + 0.5),
                              0.9, 1.0);
            float barLine = aaLine(abs(xw), MARKER_WIDTH * 0.75);
            col += barCol * barLine * barDash * fog * energy
                 * 1.6 * barPulse;
            // median ground glow beneath the bars
            float medGlow = (1.0 - smoothstep(0.4, 1.6, abs(xw)))
                          * 0.14 * barPulse;
            col += barCol * medGlow * fog * energy;
            // asphalt sheen inside each carriageway
            float inRoad = step(abs(sxc), SPLIT_ROAD_HW);
            col += lineCol * inRoad * 0.045 * fog * energy;
        } else if (u_track < 5.5) {
            // ---- SPIRAL v2: FIXED parallel rails (clean world),
            // and the LANE lines themselves wind in gentle S-curves
            // between them. Flexes with the mid band without
            // distorting the whole scene.
            float railD5 = abs(abs(xw) - SPIRAL_RAILS);
            float rails5 = aaLine(railD5, MARKER_WIDTH * 1.5);
            col += hsv(fract(lineHue + 0.48), 0.85, 1.0)
                 * rails5 * fog * energy * 1.6 * edgePulse;
            // winding lane lines: lateral offset follows a slow
            // sine along depth; two nested lanes spiral together
            float swing = SPIRAL_TWIST
                * (1.0 + SPIRAL_FLEX * mid * u_resp);
            float ph = z * (6.2831853 / max(
                BAND_FAR_Z * 0.55, 1e-4)) + t * 0.35;
            float laneA = sin(ph) * swing;
            float laneB = sin(ph + 3.14159) * swing;
            float laD = abs(abs(xw - laneA) - SPIRAL_RAILS * 0.55);
            float lbD = abs(abs(xw - laneB) - SPIRAL_RAILS * 0.55);
            float laL = aaLine(laD, MARKER_WIDTH * 0.8);
            float lbL = aaLine(lbD, MARKER_WIDTH * 0.8);
            col += markCol * max(laL, lbL) * fog * energy * 1.2;
            // centre helix thread on the axis, dashed
            float axD = abs(abs(xw - 0.5 * (laneA + laneB)));
            float axL = aaLine(axD, MARKER_WIDTH * 0.55);
            col += lineCol * axL * dash * fog * energy * 1.0;
            // faint depth ribs keep the descent sensation
            float fz5 = fract(z / (CELL_Z * 1.6));
            float rib5 = aaLine(min(fz5, 1.0 - fz5) * CELL_Z * 1.6,
                                MARKER_WIDTH * 0.45);
            col += lineCol * rib5 * fog * energy * 0.3;
        } else if (u_track < 6.5) {
            // ---- RINGS v2: crisp thin arcs drifting toward the
            // driver, each carrying ONE of five bands. A band hit
            // flashes its arc bright, then decays — pulses visibly
            // travel outward like radar sweeps. Quiet = calm rings.
            float rz = z * (1.0 + RING_TRAVEL * 0.0)
                     - t * u_speed * 0.0;      // arcs anchored to z
            float ringPh = (z - t * u_speed * RING_TRAVEL)
                         / RING_PERIOD;
            float ringIdx = floor(ringPh);
            float rf = fract(ringPh);
            float ringLine = aaLine(min(rf, 1.0 - rf)
                                    * RING_PERIOD, RING_LINE_W);
            float rBand = mod(ringIdx, 5.0);
            float rLvl = (rBand < 0.5) ? bass
                       : (rBand < 1.5) ? lowmid
                       : (rBand < 2.5) ? mid
                       : (rBand < 3.5) ? highmid : high;
            // pulse envelope: flash on hit, exponential decay
            float env = exp(-RING_DECAY * (1.0 - rLvl * u_resp));
            float flash = 0.45 + RING_FLASH * env * rLvl * u_resp;
            vec3 ringCol = hsv(fract(lineHue + rBand * 0.12),
                               clamp(lineSat + 0.30, 0.0, 1.0), 1.0);
            col += ringCol * ringLine * fog * energy * flash;
            // sparse radial spokes, very faint (arena cue)
            float spkAng = atan(xc, max(rd, 1e-4));
            float spk = aaLine(abs(fract(spkAng * 2.5 + 0.5) - 0.5)
                               * rd * 0.7, MARKER_WIDTH * 0.4);
            col += lineCol * spk * fog * energy * RING_SPOKE_BAL;
        } else {
            // ---- BRIDGE v2: cable projected through the SAME
            // perspective as the road. For each depth slice, the
            // cable hangs at world height h(z); screen y = roadH -
            // h * ROAD_SCALE / rd. Strands are vertical ticks
            // between cable and rails at every gap. Catenary sways
            // with the mids; strand brightness follows the beat.
            float railD6 = abs(abs(xw) - BRG_RAIL);
            float rails6 = aaLine(railD6, MARKER_WIDTH * 1.5);
            col += hsv(fract(lineHue + 0.48), 0.85, 1.0)
                 * rails6 * fog * energy * 1.5 * edgePulse;

            // cable: world height above road at this depth
            float span = z / BRG_SPAN;
            float spanIdx = floor(span);
            float sp = fract(span);
            float sag = BRG_SAG * (1.0 + BRG_SAG_SWAY * mid * u_resp
                                   + 0.20 * beat);
            // catenary approx: cosine hump, zero at pylons
            float hang = sag * (0.5 - 0.5 * cos(sp * 6.2831853));
            float hWorld = BRG_CABLE_H - hang;
            float cableY = roadHorizon
                         - hWorld * ROAD_SCALE / rd;
            // two cables at x = ±BRG_RAIL * 0.45 (above the rails)
            float cabX = BRG_RAIL * 0.45;
            float cdL = length(vec2(xc
                          * (zCam / ROAD_SCALE) - -cabX, 0.0));
            // simpler: line test in world-x at cable height band
            float inCableX = aaLine(abs(abs(xw) - cabX),
                                    MARKER_WIDTH * 1.1);
            float cableBand = aaLine(abs(ycB - cableY),
                                     MARKER_WIDTH * 1.0);
            float cableVisible = step(cableY, roadHorizon - 0.001)
                               * step(0.02, hWorld);
            vec3 cabCol = hsv(fract(lineHue + 0.30), 0.9, 1.0);
            float cabPulse = 0.7 + 0.5 * beat + 0.3 * mid * u_resp;
            col += cabCol * inCableX * cableBand * cableVisible
                 * fog * energy * 1.5 * cabPulse;
            // suspension strands: vertical ticks at each gap,
            // between rail height and cable height at that depth
            float stPh = fract(z / BRG_STRAND_GAP);
            float stTick = aaLine(min(stPh, 1.0 - stPh)
                                  * BRG_STRAND_GAP, BRG_STRAND_W);
            float strandTop = roadHorizon
                - (BRG_CABLE_H - sag * 0.5 * (0.5 - 0.5
                   * cos(sp * 6.2831853))) * ROAD_SCALE / rd;
            float inStrandY = step(cableY, ycB)
                            * step(ycB, strandTop + 0.05);
            float inStrandX = aaLine(abs(abs(xw) - cabX),
                                     BRG_STRAND_W * 1.6);
            col += cabCol * inStrandX * stTick * inStrandY
                 * fog * energy * (0.55 + 0.45 * beat);
        }
    }

    // ------------------------------------------------------------
    // LAYER 4: HORIZON SEAM — drawn LAST; variable glowing band.
    // ------------------------------------------------------------
    float hz = exp(-abs(ycB - roadHorizon) * 110.0);
    float seam = hz * (0.55 + 0.65 * u_resp) * (0.6 + 0.9 * u_rms);
    vec3 seamCol = hsv(fract(u_pal.y + 0.30), 0.65, 1.0);
    col = mix(col, seamCol, clamp(seam * HORIZON_OCCLUDE, 0.0, 1.0));
    col += seamCol * seam * (1.0 - HORIZON_OCCLUDE) * 0.5;
    col += hsv(fract(u_pal.z + 0.35), 0.55, 1.0)
         * exp(-abs(ycB - HORIZON_H) * 90.0) * 0.12;

    col = col / (1.0 + 0.38 * max(max(col.r, col.g), col.b));
    float lum = dot(col, vec3(0.299, 0.587, 0.114));
    col = mix(col, vec3(lum), u_mono);
    frag = vec4(clamp(col, vec3(0.0), vec3(0.90)), 1.0);
}
"""

class SynthwaveScene(Scene):
    scene_id = "synthwave"
    display_name = "Synthwave Drive"
    default_params = (1.0, 0.85, 0.5, 1.2)
    OPTS = OPTS
    ACTIONS = ACTIONS
    interactive = True
    FRAG_SRC = FRAG_SRC

    def __init__(self):
        super().__init__()
        self.palette = (0.05, 0.55, 0.72)
        self.mono = 0.0
        self.family_name = "SUNSET"
        self.tilt_smoothed = 0.0
        self.bank_smoothed = 0.0
        self.manual_pos = 0.0
        self._last_now = None

    # ---------- W action ----------
    def action_recolor(self, app):
        fam = PALETTE_FAMILIES[random.randrange(len(PALETTE_FAMILIES))]
        self.family_name = fam["name"]
        if fam.get("mono"):
            self.mono = 1.0
            self.palette = (random.random(), 0.5, 0.5)
        else:
            self.mono = 0.0
            slo, shi = fam["sun"]
            glo, ghi = fam["grid"]
            self.palette = (random.uniform(slo, shi),
                            random.uniform(glo, ghi),
                            random.uniform(0.60, 0.80))

    def action_slot_label(self, slot):
        if slot == 1:
            return "RECOLOR: %s" % self.family_name
        return "-"

    # ---------- frame ----------
    def bind_uniforms(self, prog, app, vals, data, now):
        super().bind_uniforms(prog, app, vals, data, now)

        track = int(round(app.mode_value(0))) % 8
        e_raw = app.mode_value(2)
        e = int(round(e_raw)) % 4
        r = int(round(app.mode_value(3))) % 4
        t = int(round(app.mode_value(4))) % 4
        y = int(round(app.mode_value(5))) % 4

        if e == 0:
            if abs(e_raw - round(e_raw)) < 1e-6:
                preset_map = [0.0, -0.28, 0.28, 0.0]
                self.manual_pos = preset_map[min(3, max(0,
                    int(round(e_raw))))]
            else:
                self.manual_pos = max(-0.45, min(0.45,
                                                 e_raw * 0.45))

        if self._last_now is None:
            self._last_now = now
        dt = min(now - self._last_now, 0.1)
        self._last_now = now

        bass = data["groups"][0]
        treb = data["groups"][4]

        raw_tilt = (treb - bass) / max(treb + bass, 1e-4)
        self.tilt_smoothed += (raw_tilt - self.tilt_smoothed) \
            * min(1.0, TILT_SMOOTH * dt)
        self.bank_smoothed += (self.tilt_smoothed * BANK_GAIN
                               - self.bank_smoothed) \
            * min(1.0, BANK_SMOOTH * dt)

        # NOTE: u_pyl carries BOTH pylon density and the mountain
        # preset (0..3 = BARREN/LOW/MED/HIGH drives layer count +
        # amplitude; the raw value still gates pylon lighting).
        self._set(prog, "u_speed", SPEED_FIXED)
        self._set(prog, "u_tilt", self.tilt_smoothed * TILT_GAIN)
        self._set(prog, "u_bank", self.bank_smoothed * BANK_ANGLE)
        self._set(prog, "u_pyl", PYLON_PRESETS[r])
        self._set(prog, "u_resp", RESP_PRESETS[t])
        self._set(prog, "u_sunmove", float(e))
        self._set(prog, "u_manual", self.manual_pos)
        self._set(prog, "u_track", float(track))
        self._set(prog, "u_stars", float(y))
        self._set(prog, "u_pal", tuple(self.palette))
        self._set(prog, "u_mono", self.mono)
