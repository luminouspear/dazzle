# dazzle/scenes/mode_scenes/laserrave.py
# LASER RAVE — sweeping fan lasers from a moving source, hue hop every
# ~18s, ambient dust sparkles, beat ring. Strobe softened and gated.
#
# CONTROLS:
#   Q SOURCE    — laser source behaviour: WANDER / CORNER WANDER /
#                 SEARCH / TOP L / TOP R / BOT L / BOT R / TOP MID
#                 WANDER: source drifts around the lower half (original)
#                 CORNER WANDER: source snaps to one corner per 18s
#                         palette hop, rotating through all four
#                 SEARCH: source parks centre-top, fan narrows, sweeps
#                         left-right like a club searchlight
#                 TOP L / TOP R / BOT L / BOT R: source pinned STATIC
#                         just off-screen at one specific corner — no
#                         hopping, beams fan in steadily from that
#                         corner until you change Q
#                 TOP MID: source pinned STATIC just off-screen above
#                         frame centre — a held "sunbeam from above"
#                         position, no hopping, same overhang as the
#                         corner pins
#   W COLOR     — action: solid <-> gradient hue scheme, fresh roll
#   E SKY       — backdrop treatment: PLAIN / HAZE / SPARKLE /
#                 HAZE+SPARKLE
#                 PLAIN: the original horizon baseline only
#                 HAZE: adds distant-searchlight atmosphere —
#                       beams soften and fade into a sky glow
#                       (strongest effect in SEARCH mode)
#                 SPARKLE: adds the ambient dust field
#                 HAZE+SPARKLE: both layers together
#   R RESPONSE  — audio reactivity strength: CHILL/NORMAL/HOT/WILD
#                 scales laser gain, sweep speed, strobe and ring
#   T RING      — expanding pulse ring at the source:
#                 OFF / SUBTLE / CLASSIC / BIG
#   Y STROBE    — beat strobe intensity (softened, gated):
#                 OFF / TAP / FLASH / THROB
#
# Audio band mapping (mirrors the legacy shader):
#   band 0 bass  -> horizon baseline + strobe weight
#   band 2 mid   -> laser gain
#   band 3 mid-hi-> sweep speed
#   band 4 treble-> sparkle brightness
#
# The horizon baseline keeps its original brightness ladder inside the
# SKY PLAIN/HAZE choices (E used to be the brightness slot; its DIM/
# GLOW/LIT/BLAZE presets now live as the horizon gain, still driven by
# the E slot index).
import random

from pyglet.window import key as K

from ..base import (Scene, COMMON_GLSL, INTERACT_UNIFORMS,
                    standard_opts, MODE, BACKGROUND, RESPONSIVENESS,
                    contextual)

# ------------------------------------------------------------------
# NAMED CONSTANTS — tuning dials (no magic numbers in logic).
# ------------------------------------------------------------------

# --- Q SOURCE: source behaviour preset (0 wander / 1 corner-hop /
# 2 search / 3..6 static corner pins: TL, TR, BL, BR /
# 7 static top-middle pin) ---
SOURCE_PRESETS = [0.0, 1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0]
SOURCE_CYCLE_PERIOD = 18.0         # corner rotation = palette hop period

# --- E SKY: horizon gain still rides the E slot index (was the BASE
# brightness slot); backdrop style is now a 4-way cycle ---
BASE_PRESETS = [0.0, 0.4, 0.8, 1.3]   # horizon gain ladder (DIM..BLAZE)
BASE_FLOOR = 0.10             # baseline floor (original)
BASE_GAIN = 0.8               # preset gain (original)
BASE_BEAT = 0.3               # beat add (original)
BASE_Y_FALLOFF = 3.5          # vertical falloff of the horizon (orig)
SKY_PLAIN = 0.0
SKY_HAZE = 1.0
SKY_SPARKLE = 2.0
SKY_BOTH = 3.0
SKY_LABELS = ["PLAIN", "HAZE", "SPARKLE", "HAZE+SPARKLE"]
SKY_VALUES = [SKY_PLAIN, SKY_HAZE, SKY_SPARKLE, SKY_BOTH]

# --- beat pulse on the backdrop (contract §6, pow(beat,1.5) envelope) ---
BACKDROP_BEAT = 0.12          # extra backdrop gain on beat hits
BACKDROP_FLOOR = 1.0          # neutral at rest so defaults look original

# --- E BEAMS: fan count (original 4.0 + 5.0*s2 + 4.0*c2) ---
BEAM_BASE = 4.0               # beam count floor (original)
BEAM_PARAM = 5.0              # u_s[2] contribution (original)
FAN_NARROW = 1.8              # beam-count multiplier in SEARCH mode

# --- laser sweep (originals) ---
LASER_SWEEP_A = 0.8           # sweep-A rate floor (original)
LASER_SWEEP_A_GAIN = 1.4      # sweep-A band gain (original)
LASER_SWEEP_B = 1.0           # sweep-B rate floor (original)
LASER_SWEEP_B_GAIN = 1.0      # sweep-B band gain (original)
LASER_POW = 20.0              # beam sharpness power (original)
LASER_FLOOR = 0.35            # laser brightness floor (original)
LASER_GAIN = 1.8              # laser gain (original)
LASER_FALLOFF = 1.1           # radial falloff from source (original)
LASER_HUE_DA = 0.05           # hue drift along angle (original)
SEARCH_SWEEP_HZ = 0.5         # searchlight left-right sweep rate
SEARCH_SWEEP_AMP = 0.9        # searchlight sweep angular amplitude

# --- T/Y STROBE: softened, gated (original 0.05 + 0.12*c4) ---
STROBE_PRESETS = [0.0, 0.5, 1.0, 1.6]   # OFF/TAP/FLASH/THROB
STROBE_FLOOR = 0.05           # strobe floor (original)
STROBE_GAIN = 0.12            # strobe gain per preset (original)
STROBE_RATE = 8.0             # strobe gate rate Hz (original)
STROBE_THRESHOLD = 0.6        # gate hash threshold (original)
STROBE_BASE_MOD = 0.4         # baseline modulation floor (original)

# --- ambient dust: backdrop style 2/3 (was always-on) ---
SPARK_CELL = 7.0              # sparkle cell size (original)
SPARK_RATE_FLOOR = 6.0        # slow re-roll floor (was 30: twitchy)
SPARK_RATE_BEAT = 6.0         # extra re-roll rate on strong beats
SPARK_POW = 16.0              # sparkle rarity power (original)
SPARK_HUE_SCALE = 15.0        # sparkle hue variation (original)
SPARK_SAT = 0.5               # sparkle saturation (original)
SPARK_DENSITY = 0.010         # cells lit per layer at rest (ambient)
SPARK_DENSITY_BEAT = 0.04     # extra cells on strong beats
SPARK_BLOOM = 28.0            # soft bloom width (was 40: twitchy)
SPARK_TREBLE = 0.5            # brightness floor from treble band

# --- T RING: expanding pulse ring at the source ---
RING_PRESETS = [0.0, 0.4, 1.0, 1.8]   # OFF/SUBTLE/CLASSIC/BIG
RING_HZ = 0.7                 # ring expansion rate (original)
RING_RADIUS = 0.55            # ring max radius (was 1.8: full-frame
                              # sweep — now stays near the core, and
                              # pairs with RING_FADE_OUT so it dissolves
                              # before leaving the source area)
RING_SHARP = 12.0             # ring falloff sharpness (original)
RING_HUE_OFFSET = 0.3         # ring hue offset (original)
RING_SAT = 0.8                # ring saturation (original)
RING_SPEED_LO = 0.15          # expansion-rate floor at silence
RING_SPEED_BAND = 2.0         # extra expansion rate per unit of ring
                              # drive (rms+beat), scaled by u_resp —
                              # the ring races on loud music, crawls
                              # when quiet (was constant RING_HZ)
RING_FADE_OUT = 0.55          # ring radius fraction where the fade
                              # begins (before it reaches the camera);
                              # fully faded at RING_RADIUS
RING_DRIVE_LO = 0.25          # brightness floor: ring stays faintly
                              # visible in silence
RING_DRIVE_GAIN = 1.4         # brightness gain from the audio drive

# --- source wander (originals; Q=WANDER) ---
SOURCE_X_RANGE = 0.5          # x wander range (original)
SOURCE_X_SLOW = 0.45          # slow x sway amplitude (original)
SOURCE_X_FAST = 0.20          # fast x sway amplitude (original)
SOURCE_X_HZ_SLOW = 0.23       # slow sway rate (original)
SOURCE_X_HZ_FAST = 0.61       # fast sway rate (original)
SOURCE_Y_BASE = -0.25         # y base (original)
SOURCE_Y_HASH = 0.3           # y hash depth (original)
SOURCE_Y_SWAY = 0.22          # y sway amplitude (original)
SOURCE_Y_HZ = 0.17            # y sway rate (original)

# --- Q=CORNER: source parks OFF-SCREEN in one corner per palette hop;
# only beams fanning in from outside the frame are visible ---
CORNER_EXTRA_X = 0.12         # x distance beyond the frame edge (in
                              # aspect units — added to 0.5*aspect)
CORNER_EXTRA_Y = 0.10         # y distance beyond the frame edge

# --- Q=SEARCH: source parked BELOW the frame, aimed up into the sky;
# only beams rising from the "floor" are visible, waggling in
# pseudo-3D as the head pans (perspective parallax on x with height)
SEARCH_X = 0.0                # searchlight x position
SEARCH_Y = -0.68              # below the frame (uv.y spans ±0.5)
SEARCH_AIM = 1.5708           # aim straight up (+pi/2) at rest
SEARCH_PARALLAX = 0.35        # pseudo-3D: head x drifts with height
                              # (beams lean like distant towers)

# --- E SKY HAZE: distant-searchlight atmosphere (from tuning exps) ---
HAZE_TOP = 0.20               # beam brightness remaining at frame top
HAZE_POW = 0.6                # haze curve: >1 piles haze near the top
HAZE_SHIMMER_HZ = 0.07        # haze shimmer rate
HAZE_SKY_GLOW = 0.22          # pale atmospheric skyglow under beams
HAZE_SAT = 0.45               # skyglow saturation (desaturated air)

# --- hue hop (originals) ---
HUE_HOP_PERIOD = 18.0         # seconds between palette hops
HUE_HOP_SPAN = 0.85           # hop hue span (original)
HUE_HOP_FADE = 2.0            # crossfade window before the hop (orig)
HUE_ROT_SPAN = 0.2            # static hue-rot span (original)

# --- glow / palette (originals) ---
GLOW_MULT = 1.1              # scene glow multiplier
HORIZON_HUE = 0.65            # horizon hue offset (original)
LASER_HUE = 0.1               # laser hue offset (original)

# --- R RESPONSE: global audio gain (contract §2 fixed slot) ---
# Direct per-preset gain ladder — no additive base. The old
# BASE + GAIN*preset curve collapsed all presets into the same
# perceptual band (CHILL was 78% of NORMAL). Wide, evenly-spaced
# steps make each press clearly felt.
RESPONSE_VALUES = [0.01, 0.05, .25, .33]   # CHILL/NORMAL/HOT/WILD
RESPONSE_GAINS = [0.05, 0.25, .3,  .35]
#   CHILL -> 0.05, NORMAL -> 0.25, HOT -> 0.30, WILD -> 0.35
RESPONSE_FLOOR = 0.20        # ambient scaling at zero gain: all the
#   CONSTANT light terms (beam floor, horizon baseline, sky glow,
#   sparkle floor) are multiplied by amb = mix(FLOOR, 1, resp). Without
#   this, R only scales the music-driven deltas and the frame stays
#   bright at every R setting (see screenshots 0011/0012: WILD vs
#   CHILL nearly identical brightness).

# --- W recolor ---
SCHEME_SOLID = 0.0
SCHEME_GRADIENT = 1.0
GRADIENT_DA = 0.15            # gradient: hue sweep along beam angle

OPTS = standard_opts(
    MODE("SOURCE",
         ["WANDER", "CORNER WANDER", "SEARCH",
          "TOP L", "TOP R", "BOT L", "BOT R", "TOP MID"],
         SOURCE_PRESETS),
    background=BACKGROUND("SKY",
                          SKY_LABELS,
                          SKY_VALUES),
    extra4=contextual("RING",
                      ["OFF", "SUBTLE", "CLASSIC", "BIG"],
                      RING_PRESETS),
    extra5=contextual("STROBE",
                      ["OFF", "TAP", "FLASH", "THROB"],
                      STROBE_PRESETS),
)

# ACTIONS keys must be pyglet key SYMBOLS (ints), not name strings.
ACTIONS = {K.W: "action_recolor"}

_GLSL_DEFS = """
#define SOURCE_PRESET   %.3f
#define CYCLE_PERIOD     %.3f
#define BASE_FLOOR       %.3f
#define BASE_GAIN        %.3f
#define BASE_BEAT        %.3f
#define BASE_Y_FALLOFF   %.3f
#define BACKDROP_BEAT    %.3f
#define BACKDROP_FLOOR   %.3f
#define BEAM_BASE        %.3f
#define BEAM_PARAM       %.3f
#define FAN_NARROW       %.3f
#define SWEEP_A          %.3f
#define SWEEP_A_GAIN     %.3f
#define SWEEP_B          %.3f
#define SWEEP_B_GAIN     %.3f
#define LASER_POW        %.3f
#define LASER_FLOOR      %.3f
#define LASER_GAIN       %.3f
#define LASER_FALLOFF    %.3f
#define LASER_HUE_DA     %.3f
#define SEARCH_SWEEP_HZ  %.3f
#define SEARCH_SWEEP_AMP %.3f
#define STROBE_PRESET    %.3f
#define STROBE_FLOOR     %.3f
#define STROBE_GAIN      %.3f
#define STROBE_RATE      %.3f
#define STROBE_THRESH    %.3f
#define STROBE_BAS_MOD   %.3f
#define SPARK_CELL       %.3f
#define SPARK_RATE_FLOOR %.3f
#define SPARK_RATE_BEAT  %.3f
#define SPARK_POW        %.3f
#define SPARK_HUE_SCALE  %.3f
#define SPARK_DENSITY    %.3f
#define SPARK_DENS_BEAT  %.3f
#define SPARK_BLOOM      %.3f
#define SPARK_TREBLE     %.3f
#define RING_PRESET      %.3f
#define RING_HZ          %.3f
#define RING_RADIUS      %.3f
#define RING_SHARP       %.3f
#define RING_HUE_OFF     %.3f
#define RING_SAT         %.3f
#define RING_SPEED_LO    %.3f
#define RING_SPEED_BAND  %.3f
#define RING_FADE_OUT    %.3f
#define RING_DRIVE_LO    %.3f
#define RING_DRIVE_GAIN  %.3f
#define SRC_X_RANGE      %.3f
#define SRC_X_SLOW       %.3f
#define SRC_X_FAST       %.3f
#define SRC_X_HZ_SLOW    %.3f
#define SRC_X_HZ_FAST    %.3f
#define SRC_Y_BASE       %.3f
#define SRC_Y_HASH       %.3f
#define SRC_Y_SWAY       %.3f
#define SRC_Y_HZ         %.3f
#define CORNER_OFF_X     %.3f
#define CORNER_OFF_Y     %.3f
#define SEARCH_X         %.3f
#define SEARCH_Y         %.3f
#define SEARCH_AIM       %.3f
#define SEARCH_PARALLAX  %.3f
#define HAZE_TOP         %.3f
#define HAZE_POW         %.3f
#define HAZE_SHIMMER_HZ  %.3f
#define HAZE_SKY_GLOW    %.3f
#define HAZE_SAT         %.3f
#define RESPONSE_FLOOR   %.3f
#define HUE_HOP_PERIOD   %.3f
#define HUE_HOP_SPAN     %.3f
#define HUE_HOP_FADE     %.3f
#define HUE_ROT_SPAN     %.3f
#define GLOW_MULT        %.3f
#define HORIZON_HUE      %.3f
#define LASER_HUE        %.3f
#define SPARK_SAT        %.3f
#define GRADIENT_DA      %.3f
""" % (SOURCE_PRESETS[0], SOURCE_CYCLE_PERIOD, BASE_FLOOR,
       BASE_GAIN, BASE_BEAT, BASE_Y_FALLOFF, BACKDROP_BEAT,
       BACKDROP_FLOOR, BEAM_BASE, BEAM_PARAM, FAN_NARROW,
       LASER_SWEEP_A, LASER_SWEEP_A_GAIN, LASER_SWEEP_B,
       LASER_SWEEP_B_GAIN, LASER_POW, LASER_FLOOR, LASER_GAIN,
       LASER_FALLOFF, LASER_HUE_DA, SEARCH_SWEEP_HZ,
       SEARCH_SWEEP_AMP, STROBE_PRESETS[0], STROBE_FLOOR,
       STROBE_GAIN, STROBE_RATE, STROBE_THRESHOLD, STROBE_BASE_MOD,
       SPARK_CELL, SPARK_RATE_FLOOR, SPARK_RATE_BEAT, SPARK_POW,
       SPARK_HUE_SCALE, SPARK_DENSITY, SPARK_DENSITY_BEAT,
       SPARK_BLOOM, SPARK_TREBLE, RING_PRESETS[0], RING_HZ,
       RING_RADIUS, RING_SHARP, RING_HUE_OFFSET, RING_SAT,
       RING_SPEED_LO, RING_SPEED_BAND, RING_FADE_OUT, RING_DRIVE_LO,
       RING_DRIVE_GAIN,
       SOURCE_X_RANGE, SOURCE_X_SLOW, SOURCE_X_FAST, SOURCE_X_HZ_SLOW,
       SOURCE_X_HZ_FAST, SOURCE_Y_BASE, SOURCE_Y_HASH, SOURCE_Y_SWAY,
       SOURCE_Y_HZ, CORNER_EXTRA_X, CORNER_EXTRA_Y, SEARCH_X, SEARCH_Y,
       SEARCH_AIM, SEARCH_PARALLAX,
       HAZE_TOP, HAZE_POW, HAZE_SHIMMER_HZ, HAZE_SKY_GLOW, HAZE_SAT,
       RESPONSE_FLOOR,
       HUE_HOP_PERIOD, HUE_HOP_SPAN, HUE_HOP_FADE, HUE_ROT_SPAN,
       GLOW_MULT, HORIZON_HUE, LASER_HUE, SPARK_SAT, GRADIENT_DA)

FRAG_SRC = """
#version 330
""" + INTERACT_UNIFORMS + """
uniform float u_source;    // Q: 0 wander / 1 corner-hop / 2 search /
                           //    3..6 pins TL,TR,BL,BR / 7 top-mid
uniform float u_sky;       // E: 0 plain / 1 haze / 2 sparkle / 3 both
uniform float u_resp;      // R: global audio gain multiplier
uniform float u_ring;      // T: pulse ring preset
uniform float u_strobe;    // Y: strobe preset
uniform float u_scheme;    // W: 0 solid / 1 gradient hue scheme
uniform float u_hueRoll;   // W: random hue base per recolor press
in  vec2 v_uv;
out vec4 frag;
""" + COMMON_GLSL + _GLSL_DEFS + """

void main() {
    float t = u_time;
    vec2 uv = v_uv - 0.5;
    uv.x *= u_res.x / u_res.y;

    float glow = u_s[3] * GLOW_MULT;

    // ---- source position by Q preset ----
    // WANDER: original drift around the lower half
    float wx = (hash11(u_seed) - 0.5) * SRC_X_RANGE
             + SRC_X_SLOW * sin(t * SRC_X_HZ_SLOW + u_seed * 0.01)
             + SRC_X_FAST * sin(t * SRC_X_HZ_FAST + 2.0);
    float wy = SRC_Y_BASE - SRC_Y_HASH * hash11(u_seed + 4.2)
             + SRC_Y_SWAY * sin(t * SRC_Y_HZ + 1.3);

    // CORNER: park OFF-SCREEN in one corner per 18s palette hop,
    // rotating through all four. X offset scales with the real frame
    // aspect so the source is always just beyond the edge (uv.x spans
    // ±0.5·aspect, uv.y spans ±0.5).
    float seg = floor(t / CYCLE_PERIOD);
    float ax = 0.5 * u_res.x / u_res.y;
    float corner = mod(seg, 4.0);
    float cx = (mod(corner, 2.0) < 0.5 ? -1.0 : 1.0)
             * (ax + CORNER_OFF_X);
    float cy = (corner < 2.0 ? 1.0 : -1.0)
             * (0.5 + CORNER_OFF_Y);

    // STATIC PINS (Q 3..7): the SAME off-screen spots as the hop,
    // but FIXED — selected by the Q preset value, no rotation
    // (u_source 3=TL 4=TR 5=BL 6=BR 7=top-middle).
    float pinSel = u_source - 3.0;           // 0..4 when pinning
    float pxTL = -(ax + CORNER_OFF_X);
    float pyTL = 0.5 + CORNER_OFF_Y;
    bool isTopMid = u_source > 6.5;          // 7 = TOP MID pin
    float pinX = pxTL
               + (mod(pinSel, 2.0) > 0.5 ? 2.0 : 0.0)
               * (ax + CORNER_OFF_X);        // L -> R
    pinX = isTopMid ? 0.0 : pinX;            // top-mid: frame centre
    float pinY = pyTL - (pinSel > 1.5 && !isTopMid ? 1.0 : 0.0)
               * (1.0 + 2.0 * CORNER_OFF_Y); // T -> B (corners only)

    // SEARCH: parked BELOW the frame, aimed up into the sky — beams
    // rise from the "floor" like searchlights probing the night.
    float px = SEARCH_X;
    float py = SEARCH_Y;

    // pick per preset (no dynamic indexing — ternary chains)
    float sx = u_source < 0.5 ? wx
             : (u_source < 1.5 ? cx
             : (u_source < 2.5 ? px : pinX));
    float sy = u_source < 0.5 ? wy
             : (u_source < 1.5 ? cy
             : (u_source < 2.5 ? py : pinY));

    // ---- hue hop every ~18s (original machinery; recolor base added)
    float h0 = hash11(seg + u_seed * 0.001);
    float h1 = hash11(seg + 1.0 + u_seed * 0.001);
    float blend = smoothstep(CYCLE_PERIOD - HUE_HOP_FADE,
                             CYCLE_PERIOD, mod(t, CYCLE_PERIOD));
    float hueA = u_hueRoll + u_s[1] + mix(h0, h1, blend) * HUE_HOP_SPAN
               + h0;

    float hRot = hash11(u_seed + 9.1);
    vec2 src = vec2(sx, sy);
    float r = length(uv - src);
    vec2 dir = uv - src;
    float da = atan(dir.y, dir.x);

    // horizon baseline (brightness follows the E slot INDEX as the
    // gain ladder; the backdrop STYLE is the SKY choice)
    // amb: R also scales the CONSTANT light — at CHILL the whole
    // frame drops toward a faint floor instead of only the music
    // deltas shrinking (screenshots 0011 vs 0012 showed no difference)
    float eIdx = u_sky;   // E slot value doubles as the horizon preset
    float amb = mix(RESPONSE_FLOOR, 1.0, clamp(u_resp, 0.0, 1.0));
    float beatEnv = pow(u_beat, 1.5);
    float baseGain = BASE_FLOOR * amb + BASE_GAIN * eIdx
                   + BASE_BEAT * u_beat * u_resp;
    vec3 col = hsv(fract(hueA + HORIZON_HUE + hRot * HUE_ROT_SPAN),
                   0.85,
                   baseGain * exp(-abs(uv.y - sy) * BASE_Y_FALLOFF)
                   * glow * (BACKDROP_FLOOR + BACKDROP_BEAT * beatEnv));

    // fan lasers: sweep speed rides band 3, gain rides band 2 mid;
    // R RESPONSE scales the audio-driven components
    float nl = BEAM_BASE + u_s[2] * BEAM_PARAM;
    // SEARCH narrows the fan so it reads as one broad beam head
    nl *= (u_source > 1.5 && u_source < 2.5 ? FAN_NARROW : 1.0);
    // SEARCH: panning head — bias the sweep toward the pan angle so
    // beams swing side to side around the UPWARD aim (+pi/2).
    // Pseudo-3D: the head also drifts sideways with height (parallax),
    // so beams lean as they climb like distant towers swaying.
    // HAZE mode: distant-searchlight atmosphere — beams soften toward
    // the frame top into a shimmer and a pale sky glow washes the
    // lower frame (strongest in SEARCH, mild in other modes).
    float pan = SEARCH_AIM + SEARCH_SWEEP_AMP
              * sin(t * SEARCH_SWEEP_HZ * 6.2831);
    // parallax: sample angle toward a head-position that leans with
    // height — approximated by shifting the sweep bias by the pan x
    // drift scaled by the vertical distance from the source
    float parallaxX = SEARCH_PARALLAX
                    * sin(t * SEARCH_SWEEP_HZ * 6.2831 + 1.1);
    // SEARCH-only behaviors: panning sweep bias + searchlight beam
    // softening. Static corner pins keep the WANDER-style fan.
    bool isSearch = u_source > 1.5 && u_source < 2.5;
    float sweepBias = isSearch
                    ? (da - pan) + parallaxX * (uv.y - sy)
                    : da;
    float sweepRateA = (SWEEP_A + SWEEP_A_GAIN * u_ch[3] * u_resp);
    float sweepRateB = (SWEEP_B + SWEEP_B_GAIN * u_ch[3] * u_resp);
    float sweep = sin(sweepBias * nl + t * sweepRateA);
    float sweep2 = sin(sweepBias * nl - t * sweepRateB + 2.0);
    float laser = pow(max(sweep, 0.0), LASER_POW)
                + pow(max(sweep2, 0.0), LASER_POW);
    // constant beam floor now scales with amb too — CHILL dims the
    // resting beams, not just the music surges
    float laserGain = LASER_FLOOR * amb + LASER_GAIN * u_ch[2] * u_resp;
    float hazeMul = 1.0;
    if (u_sky > 0.5 && u_sky < 2.5) {          // HAZE or HAZE+SPARKLE
        float hgt = clamp((uv.y + 0.5), 0.0, 1.0);
        hazeMul = pow(mix(1.0, HAZE_TOP, hgt), HAZE_POW)
                * (1.0 + 0.05 * sin(t * HAZE_SHIMMER_HZ * 6.2831
                                    + uv.x * 2.0));
        // soften beams in haze mode ( SEARCH gets the soft-shaft look,
        // other modes keep sharper beams but still fade with height)
        float beamPow = isSearch ? 7.0 : LASER_POW;
        laser = pow(max(sweep, 0.0), beamPow)
              + pow(max(sweep2, 0.0), beamPow);
        laserGain += exp(-abs(sweepBias) * 2.5)
                   * 0.8 * (0.5 + 0.5 * u_ch[2] * u_resp);
        // atmospheric sky glow, stronger toward the bottom of frame;
        // constant part rides amb so CHILL dims the wash
        col += hsv(fract(hueA + HORIZON_HUE), HAZE_SAT,
                   HAZE_SKY_GLOW * (0.55 * amb + 0.45 * u_rms * u_resp)
                   * (0.4 + 0.6 * (1.0 - hgt)));
    }
    col += hsv(fract(hueA + LASER_HUE + hRot
                     + da * (LASER_HUE_DA
                             + u_scheme * GRADIENT_DA)), 0.9,
               laser * laserGain * hazeMul
               * exp(-r * LASER_FALLOFF) * glow);

    // softened, gated strobe rides Y; weight rides bass band 0
    float strobe = u_beat
                 * step(STROBE_THRESH, hash11(floor(t * STROBE_RATE)));
    float strobeAmt = strobe * (STROBE_FLOOR + STROBE_GAIN * u_strobe)
                    * (STROBE_BAS_MOD + u_sky)
                    * (0.6 + 0.8 * u_ch[0]);
    col += vec3(strobeAmt * u_resp);

    // ambient dust: positions re-roll SLOWLY; only in SPARKLE /
    // HAZE+SPARKLE sky styles; density pops gently with the beat;
    // brightness rides treble band 4
    if (u_sky > 1.5) {
    vec2 asp = vec2(u_res.x / u_res.y, 1.0);
    float tick = floor(t * (SPARK_RATE_FLOOR
                            + SPARK_RATE_BEAT * u_beat));
    float sparks = 0.0;
    for (int L = 0; L < 2; L++) {
        float fl = float(L);
        float scale = mix(20.0, 36.0, fl);
        vec2 g = uv * scale * asp;
        vec2 cell = floor(g);
        float s1 = hash11(cell.x * 451.7 + cell.y * 217.9
                          + u_seed + tick * 0.37);
        float s2 = hash11(cell.x * 133.3 + cell.y * 389.1
                          + u_seed - tick * 0.61);
        // only a hashed minority of cells is lit this tick; the
        // beat widens that minority gently
        float live = step(1.0 - (SPARK_DENSITY
                                 + SPARK_DENS_BEAT * u_beat), s1);
        vec2 ctr = cell + vec2(s1, s2);
        float d = length(g - ctr);
        // soft ambient bloom, slower twinkle than the old field
        float twinkle = 0.55 + 0.45 * fract(s2 * 7.0 + t * 0.8);
        sparks += live * exp(-d * d * SPARK_BLOOM) * twinkle;
    }
    col += hsv(fract(hueA + hRot
                     + hash21(floor(uv * SPARK_HUE_SCALE))), SPARK_SAT,
               sparks * (SPARK_TREBLE * amb
                         + u_ch[4] * 1.5 * u_resp));
    }   // end sparkle gate

    // expanding pulse ring rides T (aimed from wherever the source is)
    // Speed rides the audio: quiet = slow crawl (RING_SPEED_LO),
    // loud = racing (R scales the audio drive). Brightness follows
    // the same drive so silent frames keep only a faint ripple. The
    // ring FADES OUT over the outer part of its travel so it never
    // slams into the camera at full brightness (metronomic rings
    // were fatiguing).
    float drive = clamp(u_rms + u_beat * 0.5, 0.0, 1.0) * u_resp;
    float ringSpeed = RING_SPEED_LO + RING_SPEED_BAND * drive;
    float ringPhase = fract(t * ringSpeed);
    float ringR = ringPhase * RING_RADIUS;
    float ringFade = 1.0 - smoothstep(RING_FADE_OUT, 1.0, ringPhase);
    float ringBright = (RING_DRIVE_LO + RING_DRIVE_GAIN * drive)
                     * ringFade;
    col += hsv(fract(hueA + RING_HUE_OFF + hRot), RING_SAT,
               exp(-abs(r - ringR) * RING_SHARP) * u_ring * ringBright);

    frag = vec4(clamp(col, vec3(0.0), vec3(0.92)), 1.0);
}
"""

class LaserRaveScene(Scene):
    scene_id = "laserrave"
    display_name = "Laser Rave"
    default_params = (1.0, 0.80, 0.5, 1.2)
    OPTS = OPTS
    ACTIONS = ACTIONS
    interactive = True
    FRAG_SRC = FRAG_SRC

    def __init__(self):
        super().__init__()
        self.scheme = SCHEME_SOLID
        self.hue_roll = random.random()

    def action_recolor(self, app):
        self.scheme = (SCHEME_GRADIENT if self.scheme == SCHEME_SOLID
                       else SCHEME_SOLID)
        self.hue_roll = random.random()

    def action_slot_label(self, slot):
        if slot == 1:
            return "RECOLOR: %s" % ("GRADIENT"
                                    if self.scheme == SCHEME_GRADIENT
                                    else "SOLID")
        return "-"

    def bind_uniforms(self, prog, app, vals, data, now):
        super().bind_uniforms(prog, app, vals, data, now)
        q = int(round(app.mode_value(0))) % len(SOURCE_PRESETS)
        self._set(prog, "u_source", SOURCE_PRESETS[q])
        e = int(round(app.mode_value(2))) % len(SKY_VALUES)
        self._set(prog, "u_sky", SKY_VALUES[e])
        ri = int(round(app.mode_value(3)))
        resp = RESPONSE_GAINS[ri % len(RESPONSE_GAINS)]
        self._set(prog, "u_resp", resp)
        t_ = int(round(app.mode_value(4))) % len(RING_PRESETS)
        self._set(prog, "u_ring", RING_PRESETS[t_])
        y = int(round(app.mode_value(5))) % len(STROBE_PRESETS)
        self._set(prog, "u_strobe", STROBE_PRESETS[y])
        self._set(prog, "u_scheme", self.scheme)
        self._set(prog, "u_hueRoll", self.hue_roll)
