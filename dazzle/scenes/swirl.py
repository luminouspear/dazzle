# dazzle/scenes/swirl.py
# 9: PLASMA SWIRL — two-tone vector plasma twisting around the center.
# Converted to the mode contract (scenes.md). The original look is
# preserved at defaults.
#
# CONTROLS:
#   Q TWIST     — spiral twist strength: GENTLE / FLOW / COIL / VORTEX
#   W RECOLOR   — action: solid <-> gradient hue scheme, fresh roll
#   E ROTATE    — field rotation speed: STILTED / AMBLE / BRISK / FRENZY
#   R GATE      — depth of the audio-driven two-tone gating:
#                 FLAT / RIPPLE / CHOP / SURGE
#   T EDGE      — edge-line glow intensity: DIM / LINE / HOT / NEON
#   Y TREBLE    — high-band shimmer lift: OFF / LIFT / SHINE / GLINT
import random

from pyglet.window import key as K

from .base import Scene, COMMON_GLSL, INTERACT_UNIFORMS

# ------------------------------------------------------------------
# NAMED CONSTANTS — tuning dials (no magic numbers in logic).
# ------------------------------------------------------------------

# --- Q TWIST: twist strength presets (original base 1.0 + 3.0*c0) ---
TWIST_PRESETS = [0.0, 0.4, 1.0, 2.0]   # GENTLE/FLOW/COIL/VORTEX
TWIST_BASE = 1.0             # original twist base
TWIST_PARAM = 4.0            # u_s[2] contribution (original)
TWIST_GAIN = 3.0             # preset gain (original channel-0 gain)
TWIST_RING = 0.4             # twist radial origin offset (original)

# --- E ROTATE: rotation speed multipliers ---
ROT_PRESETS = [0.4, 1.0, 1.8, 3.0]   # STILTED/AMBLE/BRISK/FRENZY
ROT_BASE = 0.4               # original rotation floor
ROT_GAIN = 0.5               # preset gain (original channel-1 gain)
ROT_DRIFT = 0.006            # slow hue drift floor (original)
ROT_DRIFT_GAIN = 0.01        # hue drift per preset unit (original)
ROT_HUE_WOBBLE = 0.10        # hue wobble amplitude (original)
ROT_HUE_WOB_HZ = 0.05        # hue wobble rate (original)

# --- R GATE: audio gate depth (original 0.12 + 0.20*c2) ---
GATE_PRESETS = [0.0, 0.6, 1.0, 1.7]   # FLAT/RIPPLE/CHOP/SURGE
GATE_BASE = 0.12             # gate floor (original)
GATE_GAIN = 0.20             # gate gain per preset unit (original)
GATE_HZ = 2.0                # gate oscillation rate (original)

# --- T EDGE: edge-line glow (original 0.15 + 0.7*c3) ---
EDGE_PRESETS = [0.0, 0.35, 0.8, 1.3]   # DIM/LINE/HOT/NEON
EDGE_BASE = 0.15             # edge floor (original)
EDGE_GAIN = 0.7              # edge gain per preset unit (original)
EDGE_RMS_FLOOR = 0.3         # rms response floor (original)
EDGE_RMS_GAIN = 1.0          # rms response gain (original)
EDGE_LO = 0.48               # edge band lower bound (original)
EDGE_HI = 0.52               # edge band upper bound (original)
EDGE_CORE = 0.5              # edge band center (original)

# --- Y TREBLE: high-band lift (original 1.0 + 0.35*c4 on lit tone) ---
TREBLE_PRESETS = [0.0, 1.0, 2.0, 3.2]   # OFF/LIFT/SHINE/GLINT
TREBLE_GAIN = 0.35           # lift gain per preset unit (original)

# --- field geometry (originals) ---
FIELD_SCALE = 1.6            # uv scale entering the twist (original)
FIELD_RING = 0.4             # twist radial offset (original)
WARP_SCALE_A = 1.2           # first fbm scale (original)
WARP_SCALE_B = 2.0           # second fbm scale (original)
WARP_FEED = 1.8              # domain-warp feedback (original)
WARP_DRIFT_X = 0.1           # first fbm x drift (original)
WARP_TIME_A = 0.15           # first fbm time rate (original)
WARP_TIME_B = 0.2            # second fbm time rate (original)
TONE_SPLIT = 0.5             # two-tone threshold (original)

# --- palette (originals) ---
CA_SAT = 0.75                # bright tone saturation
CA_V_FLOOR = 0.55            # bright tone value floor
CA_V_GAIN = 0.45             # bright tone value gain from glow
CB_SAT = 0.65                # dark tone saturation
CB_V_FLOOR = 0.18            # dark tone value floor
CB_V_GAIN = 0.25             # dark tone value gain from glow
HUE_COMPLEMENT = 0.5         # dark tone hue offset (original)

# --- master (originals) ---
MASTER_LO = 0.85             # master dim floor
MASTER_GAIN = 0.25           # master rms gain

# --- W recolor ---
SCHEME_SOLID = 0.0
SCHEME_GRADIENT = 1.0
GRADIENT_SWEEP = 0.20        # gradient hue sweep across the field

OPTS = [
    {"name": "TWIST",
     "labels": ["GENTLE", "FLOW", "COIL", "VORTEX"],
     "values": [0.0, 1.0, 2.0, 3.0]},                       # slot 0 (Q)
    {"name": "RECOLOR", "labels": ["-"], "values": [0.0]},  # W action
    {"name": "ROTATE",
     "labels": ["STILTED", "AMBLE", "BRISK", "FRENZY"],
     "values": [0.0, 1.0, 2.0, 3.0]},                       # slot 2 (E)
    {"name": "GATE",
     "labels": ["FLAT", "RIPPLE", "CHOP", "SURGE"],
     "values": [0.0, 1.0, 2.0, 3.0]},                       # slot 3 (R)
    {"name": "EDGE",
     "labels": ["DIM", "LINE", "HOT", "NEON"],
     "values": [0.0, 1.0, 2.0, 3.0]},                       # slot 4 (T)
    {"name": "TREBLE",
     "labels": ["OFF", "LIFT", "SHINE", "GLINT"],
     "values": [0.0, 1.0, 2.0, 3.0]},                       # slot 5 (Y)
]

# ACTIONS keys must be pyglet key SYMBOLS (ints), not name strings.
ACTIONS = {K.W: "action_recolor"}

# GLSL constants injected from the Python constants above — single
# source of truth, no magic numbers duplicated in the shader.
_GLSL_DEFS = """
#define TWIST_PRESET   %.3f
#define TWIST_BASE     %.3f
#define TWIST_PARAM    %.3f
#define TWIST_GAIN     %.3f
#define TWIST_RING     %.3f
#define ROT_PRESET     %.3f
#define ROT_BASE       %.3f
#define ROT_GAIN       %.3f
#define ROT_DRIFT      %.4f
#define ROT_DRIFT_GAIN %.4f
#define ROT_HUE_WOB    %.3f
#define ROT_HUE_WOB_HZ %.3f
#define GATE_PRESET    %.3f
#define GATE_BASE      %.3f
#define GATE_GAIN      %.3f
#define GATE_HZ        %.3f
#define EDGE_PRESET    %.3f
#define EDGE_BASE      %.3f
#define EDGE_GAIN      %.3f
#define EDGE_RMS_FLOOR %.3f
#define EDGE_RMS_GAIN  %.3f
#define EDGE_LO        %.3f
#define EDGE_HI        %.3f
#define EDGE_CORE      %.3f
#define TREBLE_PRESET  %.3f
#define TREBLE_GAIN    %.3f
#define FIELD_SCALE    %.3f
#define FIELD_RING     %.3f
#define WARP_SCALE_A   %.3f
#define WARP_SCALE_B   %.3f
#define WARP_FEED      %.3f
#define WARP_DRIFT_X   %.3f
#define WARP_TIME_A    %.3f
#define WARP_TIME_B    %.3f
#define TONE_SPLIT     %.3f
#define CA_SAT         %.3f
#define CA_V_FLOOR     %.3f
#define CA_V_GAIN      %.3f
#define CB_SAT         %.3f
#define CB_V_FLOOR     %.3f
#define CB_V_GAIN      %.3f
#define HUE_COMPLEMENT %.3f
#define MASTER_LO      %.3f
#define MASTER_GAIN    %.3f
#define GRADIENT_SWEEP %.3f
""" % (TWIST_PRESETS[0], TWIST_BASE, TWIST_PARAM, TWIST_GAIN,
       TWIST_RING, ROT_PRESETS[0], ROT_BASE, ROT_GAIN, ROT_DRIFT,
       ROT_DRIFT_GAIN, ROT_HUE_WOBBLE, ROT_HUE_WOB_HZ, GATE_PRESETS[0],
       GATE_BASE, GATE_GAIN, GATE_HZ, EDGE_PRESETS[0], EDGE_BASE,
       EDGE_GAIN, EDGE_RMS_FLOOR, EDGE_RMS_GAIN, EDGE_LO, EDGE_HI,
       EDGE_CORE, TREBLE_PRESETS[0], TREBLE_GAIN, FIELD_SCALE,
       FIELD_RING, WARP_SCALE_A, WARP_SCALE_B, WARP_FEED, WARP_DRIFT_X,
       WARP_TIME_A, WARP_TIME_B, TONE_SPLIT, CA_SAT, CA_V_FLOOR,
       CA_V_GAIN, CB_SAT, CB_V_FLOOR, CB_V_GAIN, HUE_COMPLEMENT,
       MASTER_LO, MASTER_GAIN, GRADIENT_SWEEP)

FRAG_SRC = """
#version 330
""" + INTERACT_UNIFORMS + """
uniform float u_twist;     // Q: spiral twist strength
uniform float u_rot;       // E: rotation speed preset
uniform float u_gate;      // R: audio gate depth
uniform float u_edge;      // T: edge-line glow gain
uniform float u_treble;    // Y: shimmer lift
uniform float u_scheme;    // W: 0 solid / 1 gradient hue scheme
uniform float u_hueRoll;   // W: random hue base per recolor press
in  vec2 v_uv;
out vec4 frag;
""" + COMMON_GLSL + _GLSL_DEFS + """

void main() {
    float t = u_time;
    vec2 uv = v_uv - 0.5;
    uv.x *= u_res.x / u_res.y;

    // twist: preset scales the ORIGINAL formula (base + complexity +
    // channel gain); the radial offset pulls the spiral eye inward
    float twist = TWIST_BASE + u_s[2] * TWIST_PARAM
                + TWIST_GAIN * u_twist;
    // rotation: preset scales the original angular speed; also feeds
    // the slow hue drift so faster fields feel livelier
    float hueA = fract(u_hueRoll + u_s[1]
                       + ROT_DRIFT * sin(t * ROT_HUE_WOB_HZ)
                       + t * (ROT_DRIFT + ROT_DRIFT_GAIN * u_rot)
                       + ROT_HUE_WOB * sin(t * ROT_HUE_WOB_HZ * 3.0));

    vec2 p = uv * FIELD_SCALE;
    float ang = twist * (length(p) - TWIST_RING * u_twist)
              - t * (ROT_BASE + ROT_GAIN * u_rot);
    p = rot(ang) * p;
    float w = fbm(vec3(p * WARP_SCALE_A
                       + vec2(t * WARP_DRIFT_X, 0.0), t * WARP_TIME_A));
    float v = fbm(vec3(p * WARP_SCALE_B + w * WARP_FEED,
                       t * WARP_TIME_B));

    // gate: two-tone threshold rides live RMS — silence flattens the
    // field, transients chop it; preset sets the depth of the chop
    float gate = v + (GATE_BASE + GATE_GAIN * u_gate) * u_rms
               * sin(t * GATE_HZ);
    float tone = step(TONE_SPLIT, gate);
    // W scheme: gradient sweeps hue across the field; solid is uniform
    float schemeHue = u_scheme * uv.x * GRADIENT_SWEEP;
    vec3 ca = hsv(fract(hueA + schemeHue), CA_SAT,
                  CA_V_FLOOR + CA_V_GAIN * u_s[3]);
    vec3 cb = hsv(fract(hueA + schemeHue + HUE_COMPLEMENT), CB_SAT,
                  CB_V_FLOOR + CB_V_GAIN * u_s[3]);
    vec3 col = mix(cb, ca, tone);

    // edge-line glow rides T: bright contour where the tone flips
    float edge = smoothstep(EDGE_LO, EDGE_CORE, gate)
               * smoothstep(EDGE_HI, EDGE_CORE, gate);
    col += vec3(edge * (EDGE_BASE + EDGE_GAIN * u_edge)
                * (EDGE_RMS_FLOOR + EDGE_RMS_GAIN * u_rms));

    // treble shimmer lifts the bright tone's value
    col *= 1.0 + TREBLE_GAIN * u_treble * tone;

    col *= MASTER_LO + MASTER_GAIN * u_rms;

    frag = vec4(clamp(col, vec3(0.0), vec3(0.92)), 1.0);
}
"""

class SwirlScene(Scene):
    scene_id = "swirl"
    display_name = "Plasma Swirl"
    default_params = (1.0, 0.84, 0.5, 1.2)
    OPTS = OPTS
    ACTIONS = ACTIONS
    interactive = True
    FRAG_SRC = FRAG_SRC

    def __init__(self):
        super().__init__()
        self.scheme = SCHEME_SOLID
        self.hue_roll = random.random()   # W re-rolls this

    # ---- action: standard solid <-> gradient recolor + fresh roll ----
    def action_recolor(self, app):
        self.scheme = (SCHEME_GRADIENT if self.scheme == SCHEME_SOLID
                       else SCHEME_SOLID)
        self.hue_roll = random.random()

    def action_slot_label(self, slot):
        """Live label for the W action slot."""
        if slot == 1:
            return "RECOLOR: %s" % ("GRADIENT"
                                    if self.scheme == SCHEME_GRADIENT
                                    else "SOLID")
        return "-"

    def bind_uniforms(self, prog, app, vals, data, now):
        super().bind_uniforms(prog, app, vals, data, now)
        q = int(round(app.mode_value(0))) % len(TWIST_PRESETS)
        self._set(prog, "u_twist", TWIST_PRESETS[q])
        e = int(round(app.mode_value(2))) % len(ROT_PRESETS)
        self._set(prog, "u_rot", ROT_PRESETS[e])
        r = int(round(app.mode_value(3))) % len(GATE_PRESETS)
        self._set(prog, "u_gate", GATE_PRESETS[r])
        ti = int(round(app.mode_value(4))) % len(EDGE_PRESETS)
        self._set(prog, "u_edge", EDGE_PRESETS[ti])
        y = int(round(app.mode_value(5))) % len(TREBLE_PRESETS)
        self._set(prog, "u_treble", TREBLE_PRESETS[y])
        self._set(prog, "u_scheme", self.scheme)
        self._set(prog, "u_hueRoll", self.hue_roll)