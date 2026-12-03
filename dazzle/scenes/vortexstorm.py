# dazzle/scenes/vortexstorm.py
# 11: VORTEX STORM 2 — mode-flip SHOWPIECE. Perpetual outward spiral
# flow; the remixed contract makes every key a stark transformation:
#
# CONTROLS:
#   Q FLOWFIELD — CLASSIC / HELIX / SUPERNOVA / JETSTREAM / MAELSTROM
#                 Each variant now carries its OWN flow speed, hue
#                 offset and sharpness, so flipping Q changes the
#                 whole personality of the storm, not just geometry.
#   W RECOLOR   — action: SOLID <-> RADIAL/ANGULAR dressing, fresh hue
#   E TEMPO     — motion personality: CRAWL / MARCH / STAMPEDE /
#                 FRENZY. Controls base pace, bass-surge reactivity
#                 and micro-jitter — the storm's heartbeat.
#   R ARMFORM   — arm SHAPE (count baked in):
#                 4 SPIRES / 6 BOLTS / 8 ARCS / 5 BRAIDS
#   T SPARKS    — OFF / FAINT / LIVELY / FIRESTORM (outward racers)
#   Y SHOCK     — OFF / SOFT / PULSE / STORM. The ring now REFRACTS
#                 the flow field behind it (pinches the spiral as it
#                 passes), not just an additive halo.
#
# AUDIO COUPLING:
#   * Bass-breathing pitch: sustained bass slowly tightens the spiral
#     pitch — the vortex visibly 'breathes' with the track.
#   * Flow refraction: the Y shockwave bends the arm field locally.
#
# NOTE: OPTS is index-aligned to the MODE_KEYS letters (Q=0 W=1 E=2
# R=3 T=4 Y=5). W is claimed by ACTIONS, so slot 1 is a placeholder
# that is never cycled or shown.
import random

import pyglet
from pyglet.window import key as K

from .base import Scene, COMMON_GLSL, INTERACT_UNIFORMS

# ------------------------------------------------------------------
# NAMED CONSTANTS — tuning dials (no magic numbers in logic).
# ------------------------------------------------------------------

# --- Q FLOWFIELD variant sentinels ---
FF_CLASSIC = 0.0
FF_HELIX = 1.0
FF_SUPERNOVA = 2.0
FF_JETSTREAM = 3.0
FF_MAELSTROM = 4.0

# Per-variant personality (stark differentiation):
#   speed multiplier, hue offset, arm sharpness, field gain
FF_PROFILE = {
    FF_CLASSIC:   (1.00, 0.00, 3.0, 1.00),   # the original feel
    FF_HELIX:     (1.20, 0.07, 2.2, 0.95),   # faster, softer weave
    FF_SUPERNOVA: (0.85, 0.45, 4.0, 1.15),   # punchy, hot-shifted
    FF_JETSTREAM: (1.45, 0.62, 1.6, 0.80),   # fastest, cool, silky
    FF_MAELSTROM: (0.75, 0.25, 3.5, 1.25),   # slow churn, dense
}

# --- E TEMPO: motion personality ---
# (base pace multiplier, bass-surge multiplier, jitter amount)
TEMPO_PRESETS = [
    (0.35, 0.25, 0.00),   # CRAWL     — sluggish, dreamy
    (0.70, 0.60, 0.00),   # MARCH     — steady, military pulse
    (1.05, 1.10, 0.08),   # STAMPEDE  — herd energy
    (1.45, 1.90, 0.28),   # FRENZY    — spasming rush
]

# --- R ARMFORM: (label, arm count, shape code) ---
SHAPE_SPIRE = 0            # logarithmic spiral (original)
SHAPE_BOLT = 1             # straight rigid spokes
SHAPE_ARC = 2              # broken dashed arcs racing outward
SHAPE_BRAID = 3            # counter-rotating interference braid
ARMFORM_PRESETS = [
    ("4 SPIRES",  4.0, SHAPE_SPIRE),
    ("6 BOLTS",   6.0, SHAPE_BOLT),
    ("8 ARCS",    8.0, SHAPE_ARC),
    ("6 BRAIDS",  6.0, SHAPE_BRAID),
]

# --- flow / speed ---
FLOW_PHASE_RATE = 0.96      # base rotation feel
FLOW_LOG_GAIN = 6.0         # spiral pitch (modulated by bass breath)
FLOW_BREATH_DEPTH = 0.35    # how much sustained bass tightens pitch
FLOW_BREATH_ATK = 1.5       # breath env attack (1/s)
FLOW_BREATH_REL = 0.3       # breath env release (1/s)
FLOW_BEAT_SURGE = 0.25
FLOW_FLOOR = 0.55

# --- energy / glow ---
ENERGY_FLOOR = 0.18
ENERGY_GAIN = 0.6
ENERGY_RMS = 0.18
ARM_RADIAL = 0.32
ARM_RADIAL_ENERGY = 0.7
ARM_RADIAL_DEPTH = 0.35
CENTER_FADE_IN = 0.10
CENTER_FADE_OUT = 0.30
GLOW_SCALE = 0.75

# --- shimmer / shell / sparks / shock ---
SHIMMER_GAIN = 0.08
SHELL_TIGHT = 10.0
SHELL_BASE = 0.18
SHELL_GAIN = 0.6
SHELL_RADIUS = 0.55
SHELL_BAND = 0.2
SPARK_COUNT = 3
SPARK_TIGHT = 26.0
SPARK_RATE_A = 0.08
SPARK_RATE_STEP = 0.05
SPARK_RADIUS_IN = 0.25
SPARK_RADIUS_SPAN = 0.85
SPARK_BASE = 0.25
SPARK_GAIN = 1.1
SHOCK_HZ = 0.5
SHOCK_RADIUS = 1.2
SHOCK_INNER = 0.15
SHOCK_SHARP = 12.0
SHOCK_GAIN = 0.6
SHOCK_REFRACT = 0.12        # flow pinch strength behind the ring
SHOCK_REFRACT_W = 9.0       # refraction spatial width
THROAT_TIGHT = 16.0
THROAT_RADIUS = 0.14
THROAT_BASE = 0.06
THROAT_GAIN = 0.3
THROAT_BEAT = 0.15
ARC_DASHES = 3.0            # dash count along an ARC arm

# --- master tone ---
SHOULDER_GAIN = 0.55
CAP_VALUE = 0.88

# --- hue dressing ---
HUE_RADIUS_SWEEP = 0.30
HUE_ANGULAR_SWEEP = 0.10
HUE_DRIFT = 0.04
HUE_SHELL_OFFSET = 0.5
HUE_SPARK_STEP = 0.2
HUE_THROAT_OFFSET = 0.0

# --- W recolor ---
SCHEME_SOLID = 0.0
SCHEME_RADIAL = 1.0
SCHEME_ANGULAR = 2.0

OPTS = [
    {"name": "FLOWFIELD",
     "labels": ["CLASSIC", "HELIX", "SUPERNOVA", "JETSTREAM",
                "MAELSTROM"],
     "values": [FF_CLASSIC, FF_HELIX, FF_SUPERNOVA, FF_JETSTREAM,
                FF_MAELSTROM]},                         # slot 0 (Q)
    {"name": "-", "labels": ["-"], "values": [0.0]},   # slot 1 (W action)
    {"name": "TEMPO",
     "labels": ["CRAWL", "MARCH", "STAMPEDE", "FRENZY"],
     "values": [0.0, 1.0, 2.0, 3.0]},                      # slot 2 (E)
    {"name": "ARMFORM",
     "labels": [p[0] for p in ARMFORM_PRESETS],
     "values": [0.0, 1.0, 2.0, 3.0]},                      # slot 3 (R)
    {"name": "SPARKS",
     "labels": ["OFF", "FAINT", "LIVELY", "FIRESTORM"],
     "values": [0.0, 0.3, 0.65, 1.2]},                     # slot 4 (T)
    {"name": "SHOCK", "labels": ["OFF", "SOFT", "PULSE", "STORM"],
     "values": [0.0, 0.35, 0.7, 1.2]},                     # slot 5 (Y)
]

# ACTIONS keys must be pyglet key SYMBOLS (ints), not name strings.
ACTIONS = {K.W: "action_recolor"}

# GLSL constants injected from the Python constants above.
_GLSL_DEFS = """
#define FLOW_RATE       %.3f
#define FLOW_LOG_GAIN   %.3f
#define BREATH_DEPTH    %.3f
#define FLOW_BEAT_SURGE %.3f
#define FLOW_FLOOR      %.3f
#define ENERGY_FLOOR    %.3f
#define ENERGY_GAIN     %.3f
#define ENERGY_RMS      %.3f
#define ARM_RADIAL      %.3f
#define ARM_RAD_ENERGY  %.3f
#define ARM_RAD_DEPTH   %.3f
#define FADE_IN         %.3f
#define FADE_OUT        %.3f
#define GLOW_SCALE      %.3f
#define SHIMMER_GAIN    %.3f
#define SHELL_TIGHT     %.3f
#define SHELL_RADIUS    %.3f
#define SHELL_BAND      %.3f
#define SHELL_BASE      %.3f
#define SHELL_GAIN      %.3f
#define SPARK_COUNT     %d
#define SPARK_TIGHT     %.3f
#define SPARK_RATE_A    %.3f
#define SPARK_RATE_STEP %.3f
#define SPARK_RAD_IN    %.3f
#define SPARK_RAD_SPAN  %.3f
#define SPARK_BASE      %.3f
#define SPARK_GAIN      %.3f
#define SHOCK_HZ        %.3f
#define SHOCK_INNER     %.3f
#define SHOCK_RADIUS    %.3f
#define SHOCK_SHARP     %.3f
#define SHOCK_GAIN      %.3f
#define SHOCK_REFRACT   %.3f
#define SHOCK_REFRACT_W %.3f
#define THROAT_TIGHT    %.3f
#define THROAT_RADIUS   %.3f
#define THROAT_BASE     %.3f
#define THROAT_GAIN     %.3f
#define THROAT_BEAT     %.3f
#define ARC_DASHES      %.3f
#define SHOULDER_GAIN   %.3f
#define CAP_VALUE       %.3f
#define HUE_R_SWEEP     %.3f
#define HUE_A_SWEEP     %.3f
#define HUE_DRIFT       %.4f
#define HUE_SHELL_OFF   %.3f
#define HUE_SPARK_STEP  %.3f
""" % (FLOW_PHASE_RATE, FLOW_LOG_GAIN, FLOW_BREATH_DEPTH,
       FLOW_BEAT_SURGE, FLOW_FLOOR, ENERGY_FLOOR, ENERGY_GAIN,
       ENERGY_RMS, ARM_RADIAL, ARM_RADIAL_ENERGY, ARM_RADIAL_DEPTH,
       CENTER_FADE_IN, CENTER_FADE_OUT, GLOW_SCALE, SHIMMER_GAIN,
       SHELL_TIGHT, SHELL_RADIUS, SHELL_BAND, SHELL_BASE, SHELL_GAIN,
       SPARK_COUNT, SPARK_TIGHT, SPARK_RATE_A, SPARK_RATE_STEP,
       SPARK_RADIUS_IN, SPARK_RADIUS_SPAN, SPARK_BASE, SPARK_GAIN,
       SHOCK_HZ, SHOCK_INNER, SHOCK_RADIUS, SHOCK_SHARP, SHOCK_GAIN,
       SHOCK_REFRACT, SHOCK_REFRACT_W, THROAT_TIGHT, THROAT_RADIUS,
       THROAT_BASE, THROAT_GAIN, THROAT_BEAT, ARC_DASHES,
       SHOULDER_GAIN, CAP_VALUE, HUE_RADIUS_SWEEP, HUE_ANGULAR_SWEEP,
       HUE_DRIFT, HUE_SHELL_OFFSET, HUE_SPARK_STEP)

FRAG_SRC = """
#version 330
""" + INTERACT_UNIFORMS + """
uniform float u_hueShift;  // W hue-shift
uniform float u_scheme;    // 0 solid, 1 radial, 2 angular
uniform float u_ff;        // Q: flow-field variant
uniform float u_pace;      // E: tempo base multiplier
uniform float u_surge;     // E: bass-surge multiplier
uniform float u_jitter;    // E: micro-jitter amount
uniform float u_arms;      // R: arm count
uniform float u_shape;     // R: arm shape code
uniform float u_spark;     // T: sparks preset
uniform float u_shock;     // Y: shockwave preset
uniform float u_breath;    // slow bass envelope (pitch breathing)
uniform float u_glowv;
in  vec2 v_uv;
out vec4 frag;
""" + COMMON_GLSL + _GLSL_DEFS + """

// rgb -> hsv hue rotation (W's shift applies to every color)
vec3 vsHueRot(vec3 c, float dh) {
    if (abs(dh) < 0.0005) return c;
    float mx = max(max(c.r, c.g), c.b);
    float mn = min(min(c.r, c.g), c.b);
    float v = mx;
    float s = (mx - mn) / max(mx, 1e-5);
    float h = 0.0;
    float d = mx - mn;
    if (d > 1e-5) {
        if (mx == c.r) h = (c.g - c.b) / d;
        else if (mx == c.g) h = 2.0 + (c.b - c.r) / d;
        else h = 4.0 + (c.r - c.g) / d;
        h /= 6.0;
    }
    h = fract(h + dh);
    vec3 k = mod(vec3(5.0, 3.0, 1.0) + h * 6.0, 6.0);
    vec3 f = clamp(min(k, 4.0 - k), 0.0, 1.0);
    return v * mix(vec3(1.0), f, s);
}

// W color-mode dressing
vec3 vsShade(vec3 base, vec2 uv) {
    if (u_scheme < 0.5) return base;
    float r = length(uv);
    float ang = atan(uv.y, uv.x);
    if (u_scheme < 1.5) return vsHueRot(base, r * HUE_R_SWEEP);
    return vsHueRot(base, ang * HUE_A_SWEEP);
}

// arm intensity field; SHAPE (u_shape) decides the profile, arms the
// multiplicity, breath tightens the pitch, flowSpeed drives motion.
float vsArmField(float r, float a, float t, float arms,
                 float flowSpeed, float beat, float breath) {
    // per-sharpness comes from the Q profile via main(); here the
    // shape profiles:
    if (u_shape < 0.5) {
        // SPIRE: log-spiral, pitch tightened by bass breath
        float pitch = FLOW_LOG_GAIN * (1.0 + BREATH_DEPTH * breath);
        float phase = a * arms + pitch * log(r)
                    - t * flowSpeed * FLOW_RATE;
        return pow(0.5 + 0.5 * sin(phase), 3.0);
    } else if (u_shape < 1.5) {
        // BOLT: straight rigid spokes, hard edges, slight twist
        float phase = a * arms + r * 1.2
                    - t * flowSpeed * FLOW_RATE * 0.4;
        return pow(abs(sin(phase * 0.5)), 6.0) * 1.1;
    } else if (u_shape < 2.5) {
        // ARC: broken dashes racing outward along spoke channels
        float spoke = pow(abs(sin(a * arms * 0.5)), 4.0);
        float dash = step(0.45, fract(r * ARC_DASHES
                                      - t * flowSpeed * 0.6));
        return spoke * dash * 1.2;
    }
    // BRAID: counter-rotating interference, fixed-count weave
    float p1 = a * arms + FLOW_LOG_GAIN * log(r)
             - t * flowSpeed * FLOW_RATE;
    float p2 = -a * (arms * 0.5) + FLOW_LOG_GAIN * log(r)
             + t * flowSpeed * FLOW_RATE * 0.7;
    return pow(0.5 + 0.5 * sin(p1), 3.0) * 0.7
         + pow(0.5 + 0.5 * sin(p2), 3.0) * 0.5;
}

void main() {
    float t = u_time;
    vec2 uv = v_uv - 0.5;
    uv.x *= u_res.x / u_res.y;

    float c0 = u_ch[0] * u_amt[0];
    float c1 = u_ch[1] * u_amt[1];
    float c3 = u_ch[3] * u_amt[3];
    float c4 = u_ch[4] * u_amt[4];

    float hueA = u_s[1];
    float arms = u_arms;

    float r = length(uv) + 1e-4;
    float a = atan(uv.y, uv.x);

    // ---- Q variant personality ----
    int ffi = int(round(u_ff));
    float vSpeed = 1.0; float vHue = 0.0; float vPow = 3.0;
    float vGain = 1.0;
    if (ffi == 0) { vSpeed=1.00; vHue=0.00; vPow=3.0; vGain=1.00; }
    else if (ffi == 1) { vSpeed=1.20; vHue=0.07; vPow=2.2; vGain=0.95; }
    else if (ffi == 2) { vSpeed=0.85; vHue=0.45; vPow=4.0; vGain=1.15; }
    else if (ffi == 3) { vSpeed=1.45; vHue=0.62; vPow=1.6; vGain=0.80; }
    else { vSpeed=0.75; vHue=0.25; vPow=3.5; vGain=1.25; }

    // ---- E tempo personality: pace, surge, jitter ----
    float jitter = u_jitter
                 * (sin(t * 7.3) + 0.5 * sin(t * 11.1));
    float flowSpeed = u_s[0]
        * ((FLOW_FLOOR + u_surge * c0 + FLOW_BEAT_SURGE * u_beat)
           * u_pace + jitter)
        * vSpeed;

    // ---- shockwave refraction: pinch the sample space behind the
    // ring so the spiral visibly bends as the pulse passes ----
    float rp = fract(t * SHOCK_HZ);
    float rs = SHOCK_INNER + rp * SHOCK_RADIUS;
    float shockAmp = SHOCK_GAIN * c4 * u_beat * u_shock
                   * smoothstep(FADE_IN, FADE_OUT, r);
    float push = shockAmp * SHOCK_REFRACT
               * exp(-pow((r - rs) * SHOCK_REFRACT_W, 2.0));
    vec2 uvw = uv - normalize(uv) * push;      // refracted coords
    float rw = length(uvw) + 1e-4;
    float aw = atan(uvw.y, uvw.x);

    float armGlow = vsArmField(rw, aw, t, arms, flowSpeed, u_beat,
                               u_breath);
    armGlow = pow(armGlow, 1.0 / max(vPow * 0.34, 0.5)) // variant sharp.
            * vGain;
    float centerFade = smoothstep(FADE_IN, FADE_OUT, r);
    armGlow *= centerFade;

    // energy: floored so silence still breathes
    float energy = ENERGY_FLOOR + ENERGY_GAIN * c1
                 + ENERGY_RMS * u_rms;

    float radial = armGlow * (ARM_RADIAL + ARM_RAD_ENERGY * energy)
                 * (ARM_RAD_DEPTH + (1.0 - ARM_RAD_DEPTH)
                    * exp(-rw * 1.1))
                 * u_glowv;

    vec3 col = vsShade(hsv(fract(hueA + u_hueShift + vHue
                                 + r * HUE_R_SWEEP
                                 + t * HUE_DRIFT + armGlow * 0.12),
                           0.9, radial * u_s[3] * GLOW_SCALE), uv);

    // faint counter-swirl shimmer
    float phase2 = a * (arms + 2.0) + FLOW_LOG_GAIN * log(r)
                 + t * flowSpeed * 0.7;
    col += vsShade(hsv(fract(hueA + u_hueShift + 0.45 + vHue), 0.85,
                       pow(max(sin(phase2), 0.0), 4.0)
                       * SHIMMER_GAIN * energy * u_glowv
                       * u_s[3] * GLOW_SCALE * centerFade), uv);

    // reactive outer shell
    float ring = exp(-abs(r - (SHELL_RADIUS + SHELL_BAND * c1))
                     * SHELL_TIGHT)
               * (SHELL_BASE + SHELL_GAIN * c1) * u_glowv;
    col += vsShade(hsv(fract(hueA + u_hueShift + HUE_SHELL_OFF + vHue),
                       0.85,
                       ring * u_s[3] * GLOW_SCALE), uv);

    // outward-racing sparks: intensity rides T mode + channel 3
    for (int i = 0; i < SPARK_COUNT; i++) {
        float fi = float(i);
        float ph = hash11(fi * 7.3);
        float sr = fract(t * (SPARK_RATE_A + SPARK_RATE_STEP * fi)
                         * (0.6 + 0.5 * c0) + ph);
        float sa = sr * 9.0 + ph * 6.2831853 + t * 0.3;
        vec2 sp = vec2(cos(sa), sin(sa))
                * (SPARK_RAD_IN + sr * SPARK_RAD_SPAN);
        float d = exp(-length(uv - sp) * SPARK_TIGHT) * (1.0 - sr)
                * (SPARK_BASE + SPARK_GAIN * c3) * u_spark;
        col += vsShade(hsv(fract(hueA + u_hueShift + 0.1 + vHue
                                 + fi * HUE_SPARK_STEP), 0.9,
                           d * u_s[3] * GLOW_SCALE), uv);
    }

    // expanding shockwave halo (visual) rides Y mode + channel 4
    col += vsShade(hsv(fract(hueA + u_hueShift + HUE_SHELL_OFF), 0.7,
                       exp(-abs(r - rs) * SHOCK_SHARP)
                       * shockAmp), uv);

    // whisper of glow at the throat rim
    col += vsShade(hsv(fract(hueA + u_hueShift), 0.7,
                       exp(-abs(r - THROAT_RADIUS) * THROAT_TIGHT)
                       * (THROAT_BASE + THROAT_GAIN * c0
                          + THROAT_BEAT * u_beat)), uv);

    // soft global shoulder: no clipping into hard white
    col = col / (1.0 + SHOULDER_GAIN
                 * max(max(col.r, col.g), col.b));
    frag = vec4(clamp(col, vec3(0.0), vec3(CAP_VALUE)), 1.0);
}
"""

class VortexStormScene(Scene):
    scene_id = "vortexstorm"
    display_name = "Vortex Storm 2"
    default_params = (1.0, 0.75, 0.5, 1.2)
    OPTS = OPTS
    ACTIONS = ACTIONS
    interactive = True
    FRAG_SRC = FRAG_SRC

    def __init__(self):
        super().__init__()
        self.hue = 0.0               # W hue-shift (0 = canonical tones)
        self.scheme = SCHEME_SOLID   # 0 solid / 1 radial / 2 angular
        self.breath = 0.0            # slow bass envelope (pitch)

    # ---- action: cycle SOLID <-> RADIAL/ANGULAR dressing, fresh hue
    def action_recolor(self, app):
        if self.scheme < 0.5:
            self.scheme = float(random.randint(1, 2))
        else:
            self.scheme = SCHEME_SOLID
        self.hue = random.choice([0.0, random.random()])

    def action_slot_label(self, slot):
        if slot == 1:
            return "RECOLOR: %s" % (
                "RADIAL" if self.scheme == SCHEME_RADIAL else
                ("ANGULAR" if self.scheme == SCHEME_ANGULAR
                 else "SOLID"))
        return "-"

    def bind_uniforms(self, prog, app, vals, data, now):
        super().bind_uniforms(prog, app, vals, data, now)
        # bass-breathing envelope: fast attack, slow release
        c0 = vals[0] * app.channel_amounts[0]
        rate = (FLOW_BREATH_ATK if c0 > self.breath
                else FLOW_BREATH_REL) * app.last_dt
        self.breath += (c0 - self.breath) * min(1.0, rate)

        self._set(prog, "u_hueShift", self.hue)
        self._set(prog, "u_glowv", app.mode_value(2))
        self._set(prog, "u_scheme", self.scheme)
        self._set(prog, "u_ff", float(app.mode_value(0)))
        tempo = TEMPO_PRESETS[
            int(round(app.mode_value(2))) % len(TEMPO_PRESETS)]
        self._set(prog, "u_pace", tempo[0])
        self._set(prog, "u_surge", tempo[1])
        self._set(prog, "u_jitter", tempo[2])
        form = ARMFORM_PRESETS[
            int(round(app.mode_value(3))) % len(ARMFORM_PRESETS)]
        self._set(prog, "u_arms", form[1])
        self._set(prog, "u_shape", float(form[2]))
        self._set(prog, "u_spark", app.mode_value(4))
        self._set(prog, "u_shock", app.mode_value(5))
        self._set(prog, "u_breath", self.breath)
