# dazzle/scenes/plasmawarp.py
# 14: PLASMA WARP — directional plasma CURRENTS. Deliberately distinct
# from Plasma Swirl (centered radial spiral): this scene has NO radial
# symmetry. Layered horizontal banks shear past each other, driven by
# the low bands, and the two-tone split runs ALONG the flow.
#
# CONTROLS:
#   Q CURRENT   — flow character: SHEAR / CROSSCURRENT / CONFLUENCE /
#                 CASCADE (direction and layering of the banks)
#   W RECOLOR   — action: solid <-> gradient hue scheme, fresh roll
#   E FLOW      — current speed: STASIS / AMBLE / BRISK / TORRENT
#   R GATE      — audio two-tone gate depth: FLAT / RIPPLE / CHOP /
#                 SURGE (rides live RMS)
#   T EDGE      — current-boundary line glow: DIM / LINE / HOT / NEON
#   Y TREBLE    — high-band sparkle lift on the bright current:
#                 OFF / LIFT / SHINE / GLINT
import random

from pyglet.window import key as K

from .base import Scene, COMMON_GLSL, INTERACT_UNIFORMS

# --- Q CURRENT: per-preset warp direction pair (dx, dy, shear) ---
CURRENT_SHEAR = 0.0         # horizontal banks shearing past each other
CURRENT_CROSS = 1.0         # two crossing current systems
CURRENT_CONFLUENCE = 2.0    # banks converge toward the middle
CURRENT_CASCADE = 3.0       # steep diagonal cascade
CURRENT_DX = 0.35           # horizontal drift of the warp field
CURRENT_DY = 0.12           # vertical drift
CURRENT_SHEAR_AMT = 0.30    # y-dependent x shear strength

# --- E FLOW ---
FLOW_PRESETS = [0.4, 1.0, 1.8, 3.0]   # STASIS/AMBLE/BRISK/TORRENT
FLOW_BASE = 0.22            # base drift rate (original-ish)

# --- R GATE (original 0.12 + 0.20*c2) ---
GATE_PRESETS = [0.0, 0.6, 1.0, 1.7]   # FLAT/RIPPLE/CHOP/SURGE
GATE_BASE = 0.12
GATE_GAIN = 0.20
GATE_HZ = 2.2

# --- T EDGE (original 0.12 + 0.6*c3) ---
EDGE_PRESETS = [0.0, 0.3, 0.65, 1.1]   # DIM/LINE/HOT/NEON
EDGE_BASE = 0.12
EDGE_GAIN = 0.6
EDGE_RMS_FLOOR = 0.3
EDGE_RMS_GAIN = 1.0
EDGE_LO = 0.48
EDGE_HI = 0.52
EDGE_CORE = 0.5

# --- Y TREBLE (original 1.0 + 0.3*c4) ---
TREBLE_PRESETS = [0.0, 1.0, 2.0, 3.2]   # OFF/LIFT/SHINE/GLINT
TREBLE_GAIN = 0.3

# --- field geometry (originals, restructured) ---
FIELD_SCALE = 1.5
WARP_LAYER_FREQ = 3.0       # bank frequency (original sway freq)
WARP_TIME_A = 0.18
WARP_SCALE_A = 1.3
WARP_SCALE_B = 2.2
WARP_FEED = 2.2
WARP_TIME_B = 0.22
TONE_SPLIT = 0.5

# --- palette (originals) ---
HUE_DRIFT = 0.015
CA_HUE_WOBBLE = 0.10        # bright tone hue wobble (original)
CA_HUE_WB_HZ = 0.09
CB_HUE_WOBBLE = 0.10        # dark tone hue wobble (original)
CB_HUE_WB_HZ = 0.07
CA_SAT = 0.8
CA_V_FLOOR = 0.6
CA_V_GAIN = 0.4
CB_SAT = 0.7
CB_V_FLOOR = 0.16
CB_V_GAIN = 0.24
HUE_COMPLEMENT = 0.5
MASTER_LO = 0.85
MASTER_GAIN = 0.25
SHOULDER_GAIN = 0.38

# --- W recolor ---
SCHEME_SOLID = 0.0
SCHEME_GRADIENT = 1.0
GRADIENT_Y = 0.25           # gradient hue sweep down the current flow

OPTS = [
    {"name": "CURRENT",
     "labels": ["SHEAR", "CROSSCURRENT", "CONFLUENCE", "CASCADE"],
     "values": [CURRENT_SHEAR, CURRENT_CROSS, CURRENT_CONFLUENCE,
                CURRENT_CASCADE]},                      # slot 0 (Q)
    {"name": "RECOLOR", "labels": ["-"], "values": [0.0]},  # W action
    {"name": "FLOW",
     "labels": ["STASIS", "AMBLE", "BRISK", "TORRENT"],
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

ACTIONS = {K.W: "action_recolor"}

_GLSL_DEFS = """
#define CURR_PRESET     %.3f
#define CURR_DX         %.3f
#define CURR_DY         %.3f
#define CURR_SHEAR      %.3f
#define FLOW_PRESET     %.3f
#define FLOW_BASE       %.3f
#define GATE_PRESET     %.3f
#define GATE_BASE       %.3f
#define GATE_GAIN       %.3f
#define GATE_HZ         %.3f
#define EDGE_PRESET     %.3f
#define EDGE_BASE       %.3f
#define EDGE_GAIN       %.3f
#define EDGE_RMS_FLOOR  %.3f
#define EDGE_RMS_GAIN   %.3f
#define EDGE_LO         %.3f
#define EDGE_HI         %.3f
#define EDGE_CORE       %.3f
#define TREBLE_PRESET   %.3f
#define TREBLE_GAIN     %.3f
#define FIELD_SCALE     %.3f
#define BANK_FREQ       %.3f
#define WARP_TIME_A     %.3f
#define WARP_SCALE_A    %.3f
#define WARP_SCALE_B    %.3f
#define WARP_FEED       %.3f
#define WARP_TIME_B     %.3f
#define TONE_SPLIT      %.3f
#define HUE_DRIFT       %.4f
#define CA_HUE_WOBBLE   %.3f
#define CA_HUE_WB_HZ    %.3f
#define CB_HUE_WOBBLE   %.3f
#define CB_HUE_WB_HZ    %.3f
#define CA_SAT          %.3f
#define CA_V_FLOOR      %.3f
#define CA_V_GAIN       %.3f
#define CB_SAT          %.3f
#define CB_V_FLOOR      %.3f
#define CB_V_GAIN       %.3f
#define HUE_COMPLEMENT  %.3f
#define MASTER_LO       %.3f
#define MASTER_GAIN     %.3f
#define SHOULDER_GAIN   %.3f
#define GRADIENT_Y      %.3f
""" % (CURRENT_SHEAR, CURRENT_DX, CURRENT_DY, CURRENT_SHEAR_AMT,
       FLOW_PRESETS[0], FLOW_BASE, GATE_PRESETS[0], GATE_BASE,
       GATE_GAIN, GATE_HZ, EDGE_PRESETS[0], EDGE_BASE, EDGE_GAIN,
       EDGE_RMS_FLOOR, EDGE_RMS_GAIN, EDGE_LO, EDGE_HI, EDGE_CORE,
       TREBLE_PRESETS[0], TREBLE_GAIN, FIELD_SCALE, WARP_LAYER_FREQ,
       WARP_TIME_A, WARP_SCALE_A, WARP_SCALE_B, WARP_FEED,
       WARP_TIME_B, TONE_SPLIT, HUE_DRIFT, CA_HUE_WOBBLE,
       CA_HUE_WB_HZ, CB_HUE_WOBBLE, CB_HUE_WB_HZ, CA_SAT,
       CA_V_FLOOR, CA_V_GAIN, CB_SAT, CB_V_FLOOR, CB_V_GAIN,
       HUE_COMPLEMENT, MASTER_LO, MASTER_GAIN, SHOULDER_GAIN,
       GRADIENT_Y)

FRAG_SRC = """
#version 330
""" + INTERACT_UNIFORMS + """
uniform float u_curr;      // Q: current character
uniform float u_flow;      // E: flow speed preset
uniform float u_gate;      // R: gate depth preset
uniform float u_edge;      // T: edge glow preset
uniform float u_treble;    // Y: treble lift preset
uniform float u_scheme;    // W: 0 solid / 1 gradient
uniform float u_hueRoll;   // W: hue base
in  vec2 v_uv;
out vec4 frag;
""" + COMMON_GLSL + _GLSL_DEFS + """

// per-current-character warp displacement for one bank
vec2 pwBankDisplace(float y, float preset, float t, float bass) {
    vec2 d = vec2(CURR_DX * sin(y * BANK_FREQ + t * 0.7),
                  CURR_DY * cos(y * BANK_FREQ * 1.2 - t * 0.6))
           * (0.5 + 2.0 * bass);
    if (preset < 0.5) {
        // SHEAR: y-dependent x offset, banks slide past each other
        d.x += CURR_SHEAR * sin(y * 2.0 + t * 0.4);
    } else if (preset < 1.5) {
        // CROSSCURRENT: second system moving the other way
        d += vec2(CURR_SHEAR * sin(-y * BANK_FREQ - t * 0.5),
                  CURR_DY * cos(x_dummy));
        d.y = CURR_DY * sin(y * BANK_FREQ + t * 0.5);
    } else if (preset < 2.5) {
        // CONFLUENCE: banks squeeze toward the middle line
        d.y += CURR_SHEAR * (0.5 - y) * 0.8;
    } else {
        // CASCADE: steep diagonal drift
        d += vec2(CURR_SHEAR * y * 0.6, CURR_DY * 2.0);
    }
    return d;
}

void main() {
    float t = u_time;
    vec2 uv = v_uv - 0.5;
    uv.x *= u_res.x / u_res.y;

    float bass = u_ch[0] * u_amt[0];
    float flow = u_flow;

    // layered current banks: each sheared by live bass, flowing at
    // the E preset — no radial structure anywhere
    vec2 p = uv * FIELD_SCALE;
    p += pwBankDisplace(uv.y, u_curr, t, bass) * FLOW_PRESET;
    p.y += t * FLOW_BASE * (0.5 + flow);
    float w = fbm(vec3(p * WARP_SCALE_A, t * WARP_TIME_A * (0.5 + flow)));
    float v = fbm(vec3(p * WARP_SCALE_B + w * WARP_FEED + uv.x * 2.0,
                       t * WARP_TIME_B * (0.5 + flow)));

    // two-tone gate rides R x live RMS, split runs ALONG the flow
    float gate = v + (GATE_BASE + GATE_GAIN * u_gate) * u_rms
               * sin(t * GATE_HZ + v * 6.0);
    float tone = step(TONE_SPLIT, gate);

    float hueA = fract(u_hueRoll + u_s[1] + t * HUE_DRIFT);
    // W scheme: gradient shifts hue down the flow; solid is uniform
    float schemeSweep = u_scheme * (uv.y + 0.5) * GRADIENT_Y;
    vec3 ca = hsv(fract(hueA + CA_HUE_WOBBLE * sin(t * CA_HUE_WB_HZ)
                        + schemeSweep), CA_SAT,
                  CA_V_FLOOR + CA_V_GAIN * u_s[3]);
    vec3 cb = hsv(fract(hueA + schemeSweep + HUE_COMPLEMENT
                        + CB_HUE_WOBBLE * cos(t * CB_HUE_WB_HZ)),
                  CB_SAT, CB_V_FLOOR + CB_V_GAIN * u_s[3]);
    vec3 col = mix(cb, ca, tone);

    // current-boundary glow rides T
    float edge = smoothstep(EDGE_LO, EDGE_CORE, gate)
               * smoothstep(EDGE_HI, EDGE_CORE, gate);
    col += vec3(edge * (EDGE_BASE + EDGE_GAIN * u_edge)
                * (EDGE_RMS_FLOOR + EDGE_RMS_GAIN * u_rms));

    // treble sparkle on the bright current
    col *= 1.0 + TREBLE_GAIN * u_treble * tone;

    col *= MASTER_LO + MASTER_GAIN * u_rms;
    col = col / (1.0 + SHOULDER_GAIN
                 * max(max(col.r, col.g), col.b));

    frag = vec4(clamp(col, vec3(0.0), vec3(0.92)), 1.0);
}
""".replace("x_dummy", "0.0")

class PlasmaWarpScene(Scene):
    scene_id = "plasmawarp"
    display_name = "Plasma Warp"
    default_params = (1.0, 0.35, 0.5, 1.0)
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
        q = int(round(app.mode_value(0))) % 4
        self._set(prog, "u_curr", float(q))
        e = int(round(app.mode_value(2))) % len(FLOW_PRESETS)
        self._set(prog, "u_flow", FLOW_PRESETS[e])
        r = int(round(app.mode_value(3))) % len(GATE_PRESETS)
        self._set(prog, "u_gate", GATE_PRESETS[r])
        ti = int(round(app.mode_value(4))) % len(EDGE_PRESETS)
        self._set(prog, "u_edge", EDGE_PRESETS[ti])
        y = int(round(app.mode_value(5))) % len(TREBLE_PRESETS)
        self._set(prog, "u_treble", TREBLE_PRESETS[y])
        self._set(prog, "u_scheme", self.scheme)
        self._set(prog, "u_hueRoll", self.hue_roll)