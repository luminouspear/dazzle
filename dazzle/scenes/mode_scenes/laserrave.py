# dazzle/scenes/laserrave.py
# 8: LASER RAVE — wandering source, sweeping fan lasers, hue hop every
# ~18s, sparkle and beat ring. Strobe softened and channel-gated.
# Converted to the mode contract. The original look is preserved at
# defaults.
#
# CONTROLS:
#   Q BASE      — horizon baseline brightness: DIM / GLOW / LIT / BLAZE
#   W RECOLOR   — action: solid <-> gradient hue scheme, fresh roll
#   E BEAMS     — fan beam count: TRIO / QUAD / FAN / ARRAY
#   R SPARKS    — sparkle field brightness: OFF / DUST / SPARK / SHOWER / WAR
#   T STROBE    — beat strobe intensity (softened): OFF / TAP / FLASH /
#                 THROB
#   Y RING      — expanding pulse ring at the source: OFF / SUBTLE /
#                 CLASSIC / BIG
import random

from pyglet.window import key as K

from .base import Scene, COMMON_GLSL, INTERACT_UNIFORMS

# ------------------------------------------------------------------
# NAMED CONSTANTS — tuning dials (no magic numbers in logic).
# ------------------------------------------------------------------

# --- Q BASE: horizon baseline (original 0.10 + 0.8*c0 + 0.3*beat) ---
BASE_PRESETS = [0.0, 0.4, 0.8, 1.3]   # DIM/GLOW/LIT/BLAZE
BASE_FLOOR = 0.10             # baseline floor (original)
BASE_GAIN = 0.8               # preset gain (original)
BASE_BEAT = 0.3               # beat add (original)
BASE_Y_FALLOFF = 3.5          # vertical falloff of the horizon (orig)

# --- E BEAMS: fan count (original 4.0 + 5.0*s2 + 4.0*c2) ---
BEAM_PRESETS = [0.0, 1.0, 2.0, 3.0]   # TRIO/QUAD/FAN/ARRAY
BEAM_BASE = 4.0               # beam count floor (original)
BEAM_PARAM = 5.0              # u_s[2] contribution (original)
BEAM_GAIN = 1.5               # preset gain per unit (was 4.0*c2 range)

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

# --- T STROBE: softened, gated (original 0.05 + 0.12*c4) ---
STROBE_PRESETS = [0.0, 0.5, 1.0, 1.6]   # OFF/TAP/FLASH/THROB
STROBE_FLOOR = 0.05           # strobe floor (original)
STROBE_GAIN = 0.12            # strobe gain per preset (original)
STROBE_RATE = 8.0             # strobe gate rate Hz (original)
STROBE_THRESHOLD = 0.6        # gate hash threshold (original)
STROBE_BASE_MOD = 0.4         # baseline modulation floor (original)

# --- R SPARKS: sparkle field (original 0.3 + 1.8*c3) ---
SPARK_PRESETS = [0.0, 0.125, .17, .25]   # DUST/SPARK/SHOWER/WAR
SPARK_FLOOR = 0.3             # sparkle floor (original)
SPARK_GAIN = 1.8              # sparkle gain per preset (original)
SPARK_CELL = 7.0              # sparkle cell size (original)
SPARK_RATE = 30.0             # sparkle re-roll rate (original)
SPARK_POW = 16.0              # sparkle rarity power (original)
SPARK_HUE_SCALE = 15.0        # sparkle hue variation (original)

# --- Y RING: expanding pulse ring at the source ---
RING_PRESETS = [0.0, 0.4, 1.0, 1.8]   # OFF/SUBTLE/CLASSIC/BIG
RING_HZ = 0.7                 # ring expansion rate (original)
RING_RADIUS = 1.8             # ring max radius (original)
RING_SHARP = 12.0             # ring falloff sharpness (original)
RING_HUE_OFFSET = 0.3         # ring hue offset (original)
RING_SAT = 0.8                # ring saturation (original)

# --- source wander (originals) ---
SOURCE_X_RANGE = 0.5          # x wander range (original)
SOURCE_X_SLOW = 0.45          # slow x sway amplitude (original)
SOURCE_X_FAST = 0.20          # fast x sway amplitude (original)
SOURCE_X_HZ_SLOW = 0.23       # slow sway rate (original)
SOURCE_X_HZ_FAST = 0.61       # fast sway rate (original)
SOURCE_Y_BASE = -0.25         # y base (original)
SOURCE_Y_HASH = 0.3           # y hash depth (original)
SOURCE_Y_SWAY = 0.22          # y sway amplitude (original)
SOURCE_Y_HZ = 0.17            # y sway rate (original)

# --- hue hop (originals) ---
HUE_HOP_PERIOD = 18.0         # seconds between palette hops
HUE_HOP_SPAN = 0.85           # hop hue span (original)
HUE_HOP_FADE = 2.0            # crossfade window before the hop (orig)
HUE_ROT_SPAN = 0.2            # static hue-rot span (original)

# --- glow / palette (originals) ---
GLOW_MULT = 1.5               # scene glow multiplier
HORIZON_HUE = 0.65            # horizon hue offset (original)
LASER_HUE = 0.1               # laser hue offset (original)
SPARK_SAT = 0.5               # sparkle saturation (original)

# --- W recolor ---
SCHEME_SOLID = 0.0
SCHEME_GRADIENT = 1.0
GRADIENT_DA = 0.15            # gradient: hue sweep along beam angle

OPTS = [
    {"name": "BASE",
     "labels": ["DIM", "GLOW", "LIT", "BLAZE"],
     "values": [0.0, 1.0, 2.0, 3.0]},                       # slot 0 (Q)
    {"name": "RECOLOR", "labels": ["-"], "values": [0.0]},  # W action
    {"name": "BEAMS",
     "labels": ["TRIO", "QUAD", "FAN", "ARRAY"],
     "values": [0.0, 1.0, 2.0, 3.0]},                       # slot 2 (E)
    {"name": "SPARKS",
     "labels": ["OFF", "DUST", "SPARK", "SHOWER", "WAR"],
     "values": [0.0, 1.0, 2.0, 3.0, 4.0]},     
    {"name": "STROBE",
     "labels": ["OFF", "TAP", "FLASH", "THROB"],
     "values": [0.0, 1.0, 2.0, 3.0]},                       # slot 4 (T)
    {"name": "RING",
     "labels": ["OFF", "SUBTLE", "CLASSIC", "BIG"],
     "values": [0.0, 1.0, 2.0, 3.0]},                       # slot 5 (Y)
]

# ACTIONS keys must be pyglet key SYMBOLS (ints), not name strings.
ACTIONS = {K.W: "action_recolor"}

_GLSL_DEFS = """
#define BASE_PRESET     %.3f
#define BASE_FLOOR      %.3f
#define BASE_GAIN       %.3f
#define BASE_BEAT       %.3f
#define BASE_Y_FALLOFF  %.3f
#define BEAM_PRESET     %.3f
#define BEAM_BASE       %.3f
#define BEAM_PARAM      %.3f
#define BEAM_GAIN       %.3f
#define SWEEP_A         %.3f
#define SWEEP_A_GAIN    %.3f
#define SWEEP_B         %.3f
#define SWEEP_B_GAIN    %.3f
#define LASER_POW       %.3f
#define LASER_FLOOR     %.3f
#define LASER_GAIN      %.3f
#define LASER_FALLOFF   %.3f
#define LASER_HUE_DA    %.3f
#define STROBE_PRESET   %.3f
#define STROBE_FLOOR    %.3f
#define STROBE_GAIN     %.3f
#define STROBE_RATE     %.3f
#define STROBE_THRESH   %.3f
#define STROBE_BAS_MOD  %.3f
#define SPARK_PRESET    %.3f
#define SPARK_FLOOR     %.3f
#define SPARK_GAIN      %.3f
#define SPARK_CELL      %.3f
#define SPARK_RATE      %.3f
#define SPARK_POW       %.3f
#define SPARK_HUE_SCALE %.3f
#define RING_PRESET     %.3f
#define RING_HZ         %.3f
#define RING_RADIUS     %.3f
#define RING_SHARP      %.3f
#define RING_HUE_OFF    %.3f
#define RING_SAT        %.3f
#define SRC_X_RANGE     %.3f
#define SRC_X_SLOW      %.3f
#define SRC_X_FAST      %.3f
#define SRC_X_HZ_SLOW   %.3f
#define SRC_X_HZ_FAST   %.3f
#define SRC_Y_BASE      %.3f
#define SRC_Y_HASH      %.3f
#define SRC_Y_SWAY      %.3f
#define SRC_Y_HZ        %.3f
#define HUE_HOP_PERIOD  %.3f
#define HUE_HOP_SPAN    %.3f
#define HUE_HOP_FADE    %.3f
#define HUE_ROT_SPAN    %.3f
#define GLOW_MULT       %.3f
#define HORIZON_HUE     %.3f
#define LASER_HUE       %.3f
#define SPARK_SAT       %.3f
#define GRADIENT_DA     %.3f
""" % (BASE_PRESETS[0], BASE_FLOOR, BASE_GAIN, BASE_BEAT,
       BASE_Y_FALLOFF, BEAM_PRESETS[0], BEAM_BASE, BEAM_PARAM,
       BEAM_GAIN, LASER_SWEEP_A, LASER_SWEEP_A_GAIN, LASER_SWEEP_B,
       LASER_SWEEP_B_GAIN, LASER_POW, LASER_FLOOR, LASER_GAIN,
       LASER_FALLOFF, LASER_HUE_DA, STROBE_PRESETS[0], STROBE_FLOOR,
       STROBE_GAIN, STROBE_RATE, STROBE_THRESHOLD, STROBE_BASE_MOD,
       SPARK_PRESETS[0], SPARK_FLOOR, SPARK_GAIN, SPARK_CELL,
       SPARK_RATE, SPARK_POW, SPARK_HUE_SCALE, RING_PRESETS[0],
       RING_HZ, RING_RADIUS, RING_SHARP, RING_HUE_OFFSET, RING_SAT,
       SOURCE_X_RANGE, SOURCE_X_SLOW, SOURCE_X_FAST, SOURCE_X_HZ_SLOW,
       SOURCE_X_HZ_FAST, SOURCE_Y_BASE, SOURCE_Y_HASH, SOURCE_Y_SWAY,
       SOURCE_Y_HZ, HUE_HOP_PERIOD, HUE_HOP_SPAN, HUE_HOP_FADE,
       HUE_ROT_SPAN, GLOW_MULT, HORIZON_HUE, LASER_HUE, SPARK_SAT,
       GRADIENT_DA)

FRAG_SRC = """
#version 330
""" + INTERACT_UNIFORMS + """
uniform float u_base;      // Q: horizon baseline preset
uniform float u_beams;     // E: beam count preset
uniform float u_sparks;    // R: sparkle preset
uniform float u_strobe;    // T: strobe preset
uniform float u_ring;      // Y: pulse ring preset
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

    // wandering source (original motion preserved)
    float sx = (hash11(u_seed) - 0.5) * SRC_X_RANGE
             + SRC_X_SLOW * sin(t * SRC_X_HZ_SLOW + u_seed * 0.01)
             + SRC_X_FAST * sin(t * SRC_X_HZ_FAST + 2.0);
    float sy = SRC_Y_BASE - SRC_Y_HASH * hash11(u_seed + 4.2)
             + SRC_Y_SWAY * sin(t * SRC_Y_HZ + 1.3);

    // hue hop every ~18s (original machinery; recolor base added)
    float seg = floor(t / HUE_HOP_PERIOD);
    float h0 = hash11(seg + u_seed * 0.001);
    float h1 = hash11(seg + 1.0 + u_seed * 0.001);
    float blend = smoothstep(HUE_HOP_PERIOD - HUE_HOP_FADE,
                             HUE_HOP_PERIOD, mod(t, HUE_HOP_PERIOD));
    float hueA = u_hueRoll + u_s[1] + mix(h0, h1, blend) * HUE_HOP_SPAN
               + h0;

    float hRot = hash11(u_seed + 9.1);
    vec2 src = vec2(sx, sy);
    float r = length(uv - src);
    vec2 dir = uv - src;
    float da = atan(dir.y, dir.x);

    // horizon baseline rides Q (beat add kept)
    vec3 col = hsv(fract(hueA + HORIZON_HUE + hRot * HUE_ROT_SPAN), 0.85,
              (BASE_FLOOR + BASE_GAIN * u_base + BASE_BEAT * u_beat)
              * exp(-abs(uv.y - sy) * BASE_Y_FALLOFF) * glow);

    // fan lasers: beam count rides E; sweep speed keeps band feel
    float nl = BEAM_BASE + u_s[2] * BEAM_PARAM + BEAM_GAIN * u_beams;
    float sweep = sin(da * nl + t * (SWEEP_A + SWEEP_A_GAIN));
    float sweep2 = sin(da * nl - t * (SWEEP_B + SWEEP_B_GAIN) + 2.0);
    float laser = pow(max(sweep, 0.0), LASER_POW)
                + pow(max(sweep2, 0.0), LASER_POW);
    col += hsv(fract(hueA + LASER_HUE + hRot
                     + da * (LASER_HUE_DA
                             + u_scheme * GRADIENT_DA)), 0.9,
               laser * LASER_GAIN * exp(-r * LASER_FALLOFF) * glow);

    // softened, gated strobe rides T
    float strobe = u_beat
                 * step(STROBE_THRESH,
                        hash11(floor(t * STROBE_RATE)));
    col += vec3(strobe * (STROBE_FLOOR + STROBE_GAIN * u_strobe)
                * (STROBE_BAS_MOD + u_base));

    // spark field: darting confetti — positions re-roll on a
    // musical grid, density pops with the beat
    vec2 asp = vec2(u_res.x / u_res.y, 1.0);
    float tick = floor(t * (2.0 + 2.0 * u_beat));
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
        // only a hashed minority of cells is lit this tick,
        // and the beat widens that minority
        float live = step(1.0 - (0.06 + 0.10 * fl
                                 + 0.10 * u_beat), s1);
        vec2 ctr = cell + vec2(s1, s2);
        float d = length(g - ctr);
        sparks += live * exp(-d * d * 40.0)
                * (0.4 + 0.6 * fract(s2 * 7.0 + t * 3.0));
    }
    col += hsv(fract(hueA + hRot
                     + hash21(floor(uv * SPARK_HUE_SCALE))), SPARK_SAT,
               sparks * step(0.01, u_sparks)
               * (SPARK_FLOOR + SPARK_GAIN * u_sparks));

    // expanding pulse ring rides Y (was hardwired to the laser band)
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
        q = int(round(app.mode_value(0))) % len(BASE_PRESETS)
        self._set(prog, "u_base", BASE_PRESETS[q])
        e = int(round(app.mode_value(2))) % len(BEAM_PRESETS)
        self._set(prog, "u_beams", BEAM_PRESETS[e])
        r = int(round(app.mode_value(3))) % len(SPARK_PRESETS)
        self._set(prog, "u_sparks", SPARK_PRESETS[r])
        ti = int(round(app.mode_value(4))) % len(STROBE_PRESETS)
        self._set(prog, "u_strobe", STROBE_PRESETS[ti])
        y = int(round(app.mode_value(5))) % len(RING_PRESETS)
        self._set(prog, "u_ring", RING_PRESETS[y])
        self._set(prog, "u_scheme", self.scheme)
        self._set(prog, "u_hueRoll", self.hue_roll)