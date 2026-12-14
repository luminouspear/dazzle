# dazzle/scenes/mode_scenes/laserrave.py
# LASER RAVE — sweeping fan lasers from a moving source, hue hop every
# ~18s, ambient dust sparkles, beat ring. Strobe softened and gated.
#
# CONTROLS:
#   Q SOURCE    — laser source behaviour: WANDER / CORNER / SEARCH
#                 WANDER: source drifts around the lower half (original)
#                 CORNER: source snaps to one corner per 18s palette hop,
#                         rotating through all four
#                 SEARCH: source parks centre-top, fan narrows, sweeps
#                         left-right like a club searchlight
#   W COLOR     — action: solid <-> gradient hue scheme, fresh roll
#   E BASE      — horizon baseline brightness: DIM / GLOW / LIT / BLAZE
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
# Sparkles are an ambient dust field (not a slot): slow re-roll,
# low density, soft bloom. The whole backdrop pulses with the beat.
import random

from pyglet.window import key as K

from ..base import (Scene, COMMON_GLSL, INTERACT_UNIFORMS,
                    standard_opts, MODE, BACKGROUND, RESPONSIVENESS,
                    contextual)

# ------------------------------------------------------------------
# NAMED CONSTANTS — tuning dials (no magic numbers in logic).
# ------------------------------------------------------------------

# --- Q SOURCE: source behaviour preset (0 wander / 1 corner / 2 search)
SOURCE_PRESETS = [0.0, 1.0, 2.0]   # WANDER/CORNER/SEARCH
SOURCE_CYCLE_PERIOD = 18.0         # corner rotation = palette hop period

# --- E BASE: horizon baseline (original 0.10 + 0.8*c0 + 0.3*beat) ---
BASE_PRESETS = [0.0, 0.4, 0.8, 1.3]   # DIM/GLOW/LIT/BLAZE
BASE_FLOOR = 0.10             # baseline floor (original)
BASE_GAIN = 0.8               # preset gain (original)
BASE_BEAT = 0.3               # beat add (original)
BASE_Y_FALLOFF = 3.5          # vertical falloff of the horizon (orig)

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

# --- ambient dust: fixed field, no slot (demoted from R SPARKS) ---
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
RING_RADIUS = 1.8             # ring max radius (original)
RING_SHARP = 12.0             # ring falloff sharpness (original)
RING_HUE_OFFSET = 0.3         # ring hue offset (original)
RING_SAT = 0.8                # ring saturation (original)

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

# --- Q=CORNER: source parks in one corner per palette hop ---
CORNER_MARGIN = 0.38          # corner distance from centre (x and y)
CORNER_Y_SIGN = 1.0           # corners sit at top+bottom edges (mixed)

# --- Q=SEARCH: source parked centre-top, fan swept side to side ---
SEARCH_X = 0.0                # searchlight x position
SEARCH_Y = 0.22               # searchlight y position (above centre)
SEARCH_POINT = -1.5708        # aim straight down (-pi/2) at rest

# --- hue hop (originals) ---
HUE_HOP_PERIOD = 18.0         # seconds between palette hops
HUE_HOP_SPAN = 0.85           # hop hue span (original)
HUE_HOP_FADE = 2.0            # crossfade window before the hop (orig)
HUE_ROT_SPAN = 0.2            # static hue-rot span (original)

# --- glow / palette (originals) ---
GLOW_MULT = 1.5               # scene glow multiplier
HORIZON_HUE = 0.65            # horizon hue offset (original)
LASER_HUE = 0.1               # laser hue offset (original)

# --- R RESPONSE: global audio gain (contract §2 fixed slot) ---
RESPONSE_BASE = 0.65          # gain multiplier floor (CHILL keeps alive)
RESPONSE_GAIN = 0.55          # extra gain per preset unit
#   effective response = RESPONSE_BASE + RESPONSE_GAIN * preset
#   CHILL 0.5 -> 0.93, NORMAL 1.0 -> 1.2, HOT 1.6 -> 1.53,
#   WILD 2.4 -> 1.97

# --- W recolor ---
SCHEME_SOLID = 0.0
SCHEME_GRADIENT = 1.0
GRADIENT_DA = 0.15            # gradient: hue sweep along beam angle

OPTS = standard_opts(
    MODE("SOURCE",
         ["WANDER", "CORNER", "SEARCH"],
         SOURCE_PRESETS),
    background=BACKGROUND("BASE",
                          ["DIM", "GLOW", "LIT", "BLAZE"],
                          BASE_PRESETS),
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
#define SRC_X_RANGE      %.3f
#define SRC_X_SLOW       %.3f
#define SRC_X_FAST       %.3f
#define SRC_X_HZ_SLOW    %.3f
#define SRC_X_HZ_FAST    %.3f
#define SRC_Y_BASE       %.3f
#define SRC_Y_HASH       %.3f
#define SRC_Y_SWAY       %.3f
#define SRC_Y_HZ         %.3f
#define CORNER_MARGIN    %.3f
#define SEARCH_X         %.3f
#define SEARCH_Y         %.3f
#define SEARCH_POINT     %.3f
#define HUE_HOP_PERIOD   %.3f
#define HUE_HOP_SPAN     %.3f
#define HUE_HOP_FADE     %.3f
#define HUE_ROT_SPAN     %.3f
#define GLOW_MULT        %.3f
#define HORIZON_HUE      %.3f
#define LASER_HUE        %.3f
#define RESPONSE_BASE    %.3f
#define RESPONSE_GAIN    %.3f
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
       SOURCE_X_RANGE, SOURCE_X_SLOW, SOURCE_X_FAST, SOURCE_X_HZ_SLOW,
       SOURCE_X_HZ_FAST, SOURCE_Y_BASE, SOURCE_Y_HASH, SOURCE_Y_SWAY,
       SOURCE_Y_HZ, CORNER_MARGIN, SEARCH_X, SEARCH_Y, SEARCH_POINT,
       HUE_HOP_PERIOD, HUE_HOP_SPAN, HUE_HOP_FADE, HUE_ROT_SPAN,
       GLOW_MULT, HORIZON_HUE, LASER_HUE, RESPONSE_BASE,
       RESPONSE_GAIN, SPARK_SAT, GRADIENT_DA)

FRAG_SRC = """
#version 330
""" + INTERACT_UNIFORMS + """
uniform float u_source;    // Q: 0 wander / 1 corner / 2 search
uniform float u_base;      // E: horizon baseline preset (brightness)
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

    // CORNER: park in one corner per 18s palette hop, rotating
    // through all four (period exactly matches the hue hop so the
    // corner change lands with the colour change)
    float seg = floor(t / CYCLE_PERIOD);
    float corner = mod(seg, 4.0);
    float cx = (mod(corner, 2.0) < 0.5 ? -1.0 : 1.0) * CORNER_MARGIN;
    float cy = (corner < 2.0 ? 1.0 : -1.0) * CORNER_MARGIN;

    // SEARCH: parked centre-top, aimed down; the fan head pans
    float px = SEARCH_X;
    float py = SEARCH_Y;

    // pick per preset (no dynamic indexing — ternary chains)
    float sx = u_source < 0.5 ? wx : (u_source < 1.5 ? cx : px);
    float sy = u_source < 0.5 ? wy : (u_source < 1.5 ? cy : py);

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

    // horizon baseline rides E (beat add kept) — backdrop rides the
    // main beat with a pow(beat,1.5) envelope (contract §6)
    float beatEnv = pow(u_beat, 1.5);
    float baseGain = BASE_FLOOR + BASE_GAIN * u_base
                   + BASE_BEAT * u_beat;
    vec3 col = hsv(fract(hueA + HORIZON_HUE + hRot * HUE_ROT_SPAN),
                   0.85,
                   baseGain * exp(-abs(uv.y - sy) * BASE_Y_FALLOFF)
                   * glow * (BACKDROP_FLOOR + BACKDROP_BEAT * beatEnv));

    // fan lasers: sweep speed rides band 3, gain rides band 2 mid;
    // R RESPONSE scales the audio-driven components
    float nl = BEAM_BASE + u_s[2] * BEAM_PARAM;
    // SEARCH narrows the fan so it reads as one broad beam head
    nl *= (u_source > 1.5 ? FAN_NARROW : 1.0);
    // SEARCH: panning head — bias the sweep toward the pan angle so
    // beams swing side to side around the downward aim
    float pan = SEARCH_POINT + SEARCH_SWEEP_AMP
              * sin(t * SEARCH_SWEEP_HZ * 6.2831);
    float sweepBias = u_source > 1.5 ? (da - pan) : da;
    float sweepRateA = (SWEEP_A + SWEEP_A_GAIN * u_ch[3] * u_resp);
    float sweepRateB = (SWEEP_B + SWEEP_B_GAIN * u_ch[3] * u_resp);
    float sweep = sin(sweepBias * nl + t * sweepRateA);
    float sweep2 = sin(sweepBias * nl - t * sweepRateB + 2.0);
    float laser = pow(max(sweep, 0.0), LASER_POW)
                + pow(max(sweep2, 0.0), LASER_POW);
    float laserGain = LASER_FLOOR + LASER_GAIN * u_ch[2] * u_resp;
    col += hsv(fract(hueA + LASER_HUE + hRot
                     + da * (LASER_HUE_DA
                             + u_scheme * GRADIENT_DA)), 0.9,
               laser * laserGain * exp(-r * LASER_FALLOFF) * glow);

    // softened, gated strobe rides Y; weight rides bass band 0
    float strobe = u_beat
                 * step(STROBE_THRESH, hash11(floor(t * STROBE_RATE)));
    float strobeAmt = strobe * (STROBE_FLOOR + STROBE_GAIN * u_strobe)
                    * (STROBE_BAS_MOD + u_base)
                    * (0.6 + 0.8 * u_ch[0]);
    col += vec3(strobeAmt * u_resp);

    // ambient dust: positions re-roll SLOWLY (musical grid but far
    // less twitchy than the old confetti); density pops gently with
    // the beat; brightness rides treble band 4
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
               sparks * (SPARK_TREBLE + u_ch[4] * 1.5 * u_resp));

    // expanding pulse ring rides T (aimed from wherever the source is)
    col += hsv(fract(hueA + RING_HUE_OFF + hRot), RING_SAT,
               exp(-abs(r - fract(t * RING_HZ) * RING_RADIUS)
                   * RING_SHARP) * u_ring);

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
        e = int(round(app.mode_value(2))) % len(BASE_PRESETS)
        self._set(prog, "u_base", BASE_PRESETS[e])
        resp = RESPONSE_BASE + RESPONSE_GAIN * app.mode_value(3)
        self._set(prog, "u_resp", resp)
        t_ = int(round(app.mode_value(4))) % len(RING_PRESETS)
        self._set(prog, "u_ring", RING_PRESETS[t_])
        y = int(round(app.mode_value(5))) % len(STROBE_PRESETS)
        self._set(prog, "u_strobe", STROBE_PRESETS[y])
        self._set(prog, "u_scheme", self.scheme)
        self._set(prog, "u_hueRoll", self.hue_roll)
