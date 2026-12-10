# dazzle/scenes/mode_scenes/vortexstorm.py
# VORTEX STORM 2 — mode-flip SHOWPIECE. Perpetual spiral flow; the
# remixed contract makes every key a stark transformation:
#
# CONTROLS (QWERTY):
#   Q FLOWFIELD — CLASSIC / HELIX / SUPERNOVA / JETSTREAM / MAELSTROM /
#                 TWIN (two orbiting throats with interchanged arms)
#                 Each variant carries its OWN flow speed, hue offset,
#                 sharpness and gain, so flipping Q changes the whole
#                 personality of the storm, not just geometry. ALL
#                 variants get a slow lazy ORBIT of the vortex centre
#                 so the composition drifts instead of a locked
#                 bullseye.
#   W RECOLOR   — action (not a cycler): SOLID <-> RADIAL/ANGULAR
#                 dressing, fresh hue roll per press
#   E TEMPO     — motion personality: CRAWL / MARCH / STAMPEDE /
#                 FRENZY. Controls base pace, bass-surge reactivity
#                 and micro-jitter (tamed: slow + gentle, no twitch).
#   R ARMFORM   — arm SHAPE (count baked in):
#                 4 SPIRES / 6 BOLTS / 8 ARCS / 5 BRAIDS
#   T SPARKS    — OFF / FAINT / LIVELY / FIRESTORM (outward racers)
#   Y SHOCK     — OFF / SOFT / PULSE / STORM. The ring REFRACTS the
#                 flow field behind it, not just an additive halo.
#
# MIGRATION NOTE: converted to the mode_scenes helper style (scenes.md
# §10-§11) — OPTS assembled via standard_opts(); slot order, labels
# and values preserved exactly from the legacy hand-written list so
# persisted scene_settings indices keep landing on the same looks.
# scene_id unchanged ("vortexstorm") so BUILTINS references and
# scene_settings keys stay valid. The numeric-id entry in shaders.py
# SCENES is retained for legacy saved JSONs (numeric id 11); the
# registry resolves the string id here, so no legacy routing occurs
# for new visualizations.
#
# GALAXY DRESSING (always on):
#   * complementary hue alternation between neighbouring arms
#   * dust-lane darkening between arms (like galaxy photos)
#   * arm glow drives local hue warmth
#
# DRAMATIC EVENTS (audio-triggered, CPU envelopes, cheap):
#   * EYE IGNITION — a big bass+beat hit flares the throat white-hot
#     (fast attack, ~1.5s decay); also briefly boosts arm brightness.
#   * SPIN REVERSAL — sustained strong bass flips the rotation
#     direction. The reversal eases in (the flow stalls then runs
#     backward), so it reads as the storm inhaling, never a snap.
#
# AUDIO COUPLING:
#   * Bass-breathing pitch: sustained bass slowly tightens the spiral.
#   * Flow refraction: the Y shockwave bends the arm field locally.
#   * Structural motion (orbit pace, base flow rate) does NOT depend
#     on audio; music adds glow/pulse/events on top.
#
# NOTE: OPTS is index-aligned to the MODE_KEYS letters (Q=0 W=1 E=2
# R=3 T=4 Y=5). W is claimed by ACTIONS, so slot 1 is a placeholder
# that is never cycled or shown.
import math
import random

import pyglet
from pyglet.window import key as K

from ..base import (Scene, COMMON_GLSL, INTERACT_UNIFORMS,
                    standard_opts, MODE, BACKGROUND, RESPONSIVENESS,
                    contextual)

# ------------------------------------------------------------------
# NAMED CONSTANTS — tuning dials (no magic numbers in logic).
# ------------------------------------------------------------------

# --- Q FLOWFIELD variant sentinels ---
FF_CLASSIC = 0.0
FF_HELIX = 1.0
FF_SUPERNOVA = 2.0
FF_JETSTREAM = 3.0
FF_MAELSTROM = 4.0
FF_TWIN = 5.0

# Per-variant personality (stark differentiation):
#   speed multiplier, hue offset, arm sharpness, field gain
FF_PROFILE = {
    FF_CLASSIC:   (1.00, 0.00, 3.0, 1.00),   # the original feel
    FF_HELIX:     (1.20, 0.07, 2.2, 0.95),   # faster, softer weave
    FF_SUPERNOVA: (0.85, 0.45, 4.0, 1.15),   # punchy, hot-shifted
    FF_JETSTREAM: (1.45, 0.62, 1.6, 0.80),   # fastest, cool, silky
    FF_MAELSTROM: (0.75, 0.25, 3.5, 1.25),   # slow churn, dense
    FF_TWIN:      (0.95, 0.18, 2.8, 1.05),   # dual-vortex dance
}

# --- wandering centre (all variants): lazy orbit of the vortex ---
CTR_ORBIT_AX = 0.20      # orbit semi-axis, screen-x fraction
CTR_ORBIT_AY = 0.14      # orbit semi-axis, screen-y fraction
CTR_RATE_A = 0.11        # slow orbit angular rates (rad/s)
CTR_RATE_B = 0.071
CTR_RATE_C = 0.047       # tertiary wobble rate (keeps it organic)

# --- dramatic events ---
IGNITE_THRESH = 0.62     # bass level that triggers ignition
IGNITE_ATK = 6.0         # envelope attack (1/s)
IGNITE_REL = 0.9         # envelope decay (1/s)
IGNITE_CORE_R = 0.10     # throat flare radius
IGNITE_CORE_GAIN = 2.2   # flare brightness
IGNITE_ARM_GAIN = 0.8    # arm brightness boost during ignition
IGNITE_LOCKOUT = 1.2     # min seconds between ignition triggers
REVERSE_THRESH = 0.58    # sustained bass level that flips the spin
REVERSE_LOCKOUT = 9.0    # min seconds between flips
REVERSE_EASE = 0.55      # ease rate (1/s) through the stall

# --- galaxy coloring ---
COMP_HUE_SHIFT = 0.5     # complementary hue offset (odd arms)
PARITY_SOFT = 2.0        # arm-parity blend softness
DUST_DEPTH = 0.30        # dust-lane darkening between arms
DUST_POWER = 2.0

# --- E TEMPO: motion personality ---
# (base pace multiplier, bass-surge multiplier, jitter amount)
# jitter amounts are TAMED: slow-rate + reduced amplitude (anti-twitch)
TEMPO_PRESETS = [
    (0.35, 0.25, 0.00),   # CRAWL     — sluggish, dreamy
    (0.70, 0.60, 0.02),   # MARCH     — steady, military pulse
    (1.05, 1.10, 0.05),   # STAMPEDE  — herd energy
    (1.45, 1.90, 0.12),   # FRENZY    — rushing but not spastic
]
JITTER_RATE_A = 3.1      # slow jitter rates (was 7.3/11.1 — twitchy)
JITTER_RATE_B = 4.7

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

OPTS = standard_opts(
    MODE("FLOWFIELD",
         ["CLASSIC", "HELIX", "SUPERNOVA", "JETSTREAM",
          "MAELSTROM", "TWIN"],
         [FF_CLASSIC, FF_HELIX, FF_SUPERNOVA, FF_JETSTREAM,
          FF_MAELSTROM, FF_TWIN]),
    # W is a RECOLOR ACTION (ACTIONS dict), so slot 1 is a placeholder
    # that is never cycled or shown — preserved for index alignment.
    color={"name": "-", "labels": ["-"], "values": [0.0]},
    background=BACKGROUND("TEMPO",
                          ["CRAWL", "MARCH", "STAMPEDE", "FRENZY"],
                          [0.0, 1.0, 2.0, 3.0]),
    # R ARMFORM was a structural slot in this scene, not audio
    # reactivity; keep the historical name/labels/values in place.
    responsiveness=contextual("ARMFORM",
                              [p[0] for p in ARMFORM_PRESETS],
                              [0.0, 1.0, 2.0, 3.0]),
    extra4=contextual("SPARKS",
                      ["OFF", "FAINT", "LIVELY", "FIRESTORM"],
                      [0.0, 0.3, 0.65, 1.2]),
    extra5=contextual("SHOCK",
                      ["OFF", "SOFT", "PULSE", "STORM"],
                      [0.0, 0.35, 0.7, 1.2]),
)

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
#define COMP_HUE_SHIFT  %.3f
#define PARITY_SOFT     %.3f
#define DUST_DEPTH      %.3f
#define DUST_POWER      %.3f
#define IGNITE_CORE_R   %.3f
#define IGNITE_CORE_GAIN %.3f
#define IGNITE_ARM_GAIN %.3f
#define JITTER_RATE_A   %.3f
#define JITTER_RATE_B   %.3f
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
       HUE_DRIFT, HUE_SHELL_OFFSET, HUE_SPARK_STEP,
       COMP_HUE_SHIFT, PARITY_SOFT, DUST_DEPTH, DUST_POWER,
       IGNITE_CORE_R, IGNITE_CORE_GAIN, IGNITE_ARM_GAIN,
       JITTER_RATE_A, JITTER_RATE_B)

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
uniform vec2  u_ctr;       // wandering vortex centre (uv space)
uniform vec2  u_ctr2;      // TWIN second throat
uniform float u_ignite;    // eye-ignition envelope 0..1
uniform float u_rev;       // spin direction -1..+1 (eased reversal)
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
// rev>0 forward spin; negative values run the field backward (the
// reversal eases through a stall so it never snaps).
float vsArmField(float r, float a, float t, float arms,
                 float flowSpeed, float beat, float breath) {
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

    // wandering centre: everything (arms, shell, sparks) is anchored
    // to the orbiting throat, so the composition drifts organically
    vec2 uvv = uv - u_ctr;

    float r = length(uvv) + 1e-4;
    float a = atan(uvv.y, uvv.x);

    // ---- Q variant personality ----
    int ffi = int(round(u_ff));
    float vSpeed = 1.0; float vHue = 0.0; float vPow = 3.0;
    float vGain = 1.0; float vSweep = 0.0;   // vSweep: supernova radial hue spread
    if (ffi == 0) { vSpeed=1.00; vHue=0.00; vPow=3.0; vGain=1.00; }
    else if (ffi == 1) { vSpeed=1.20; vHue=0.07; vPow=2.2; vGain=0.95; }
    else if (ffi == 2) { vSpeed=0.85; vHue=0.45; vPow=4.0; vGain=1.60; vSweep=0.38; }
    else if (ffi == 3) { vSpeed=1.45; vHue=0.62; vPow=1.6; vGain=0.80; }
    else if (ffi == 4) { vSpeed=0.75; vHue=0.25; vPow=3.5; vGain=1.25; }
    else { vSpeed=0.95; vHue=0.18; vPow=2.8; vGain=1.05; }

    // ---- E tempo personality: pace, surge, tamed jitter ----
    float jitter = u_jitter
                 * (0.6 * sin(t * JITTER_RATE_A)
                    + 0.4 * sin(t * JITTER_RATE_B));
    float flowSpeed = u_s[0]
        * ((FLOW_FLOOR + u_surge * c0 + FLOW_BEAT_SURGE * u_beat)
           * u_pace + jitter)
        * vSpeed * u_rev;          // eased spin reversal

    // ---- shockwave refraction: pinch the sample space behind the
    // ring so the spiral visibly bends as the pulse passes ----
    float rp = fract(t * SHOCK_HZ);
    float rs = SHOCK_INNER + rp * SHOCK_RADIUS;
    float shockAmp = SHOCK_GAIN * c4 * u_beat * u_shock
                   * smoothstep(FADE_IN, FADE_OUT, r);
    float push = shockAmp * SHOCK_REFRACT
               * exp(-pow((r - rs) * SHOCK_REFRACT_W, 2.0));
    vec2 uvw = uvv - normalize(uvv) * push;      // refracted coords
    float rw = length(uvw) + 1e-4;
    float aw = atan(uvw.y, uvw.x);

    float armGlow = vsArmField(rw, aw, t, arms, flowSpeed, u_beat,
                               u_breath);
    // TWIN variant: second orbiting throat with interchanged arms —
    // the two fields compete for the same screen, weaving together.
    if (ffi == 5) {
        vec2 uv2 = uv - u_ctr2;
        float r2 = length(uv2) + 1e-4;
        float a2 = atan(uv2.y, uv2.x);
        float g2 = vsArmField(r2, a2, t, arms * 0.5 + 2.0,
                              flowSpeed * 0.8, u_beat, u_breath);
        armGlow = max(armGlow * 0.85, g2 * 0.75)
                * smoothstep(0.02, 0.12, r2);
    }
    armGlow = pow(armGlow, 1.0 / max(vPow * 0.34, 0.5)) // variant sharp.
            * vGain * (1.0 + IGNITE_ARM_GAIN * u_ignite);
    float centerFade = smoothstep(FADE_IN, FADE_OUT, r);
    armGlow *= centerFade;

    // energy: floored so silence still breathes
    float energy = ENERGY_FLOOR + ENERGY_GAIN * c1
                 + ENERGY_RMS * u_rms;

    float radial = armGlow * (ARM_RADIAL + ARM_RAD_ENERGY * energy)
                 * (ARM_RAD_DEPTH + (1.0 - ARM_RAD_DEPTH)
                    * exp(-rw * 1.1))
                 * u_glowv;

    // ---- galaxy coloring: complementary hue alternation between
    // neighbouring arms (odd arms shift complementary) ----
    float parity = 0.5 + 0.5 * sin(aw * arms * 0.5);
    parity = smoothstep(0.5 - PARITY_SOFT * 0.5,
                        0.5 + PARITY_SOFT * 0.5, parity);
    float hueArm = fract(hueA + u_hueShift + vHue
                         + COMP_HUE_SHIFT * parity
                         + armGlow * 0.12
                         + r * (HUE_R_SWEEP + vSweep)
                         + t * HUE_DRIFT);
    vec3 col = vsShade(hsv(hueArm, 0.9,
                           radial * u_s[3] * GLOW_SCALE), uv);

    // ---- dust lanes: darken BETWEEN arms like galaxy photos ----
    float lane = pow(1.0 - armGlow, DUST_POWER);
    col *= 1.0 - DUST_DEPTH * lane * centerFade;

    // faint counter-swirl shimmer
    float phase2 = a * (arms + 2.0) + FLOW_LOG_GAIN * log(r)
                 + t * flowSpeed * 0.7;
    col += vsShade(hsv(fract(hueArm + 0.45), 0.85,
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
        float d = exp(-length(uvv - sp) * SPARK_TIGHT) * (1.0 - sr)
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

    // ---- EYE IGNITION: big bass+beat flare the throat white-hot ----
    col += vec3(1.0, 0.93, 0.80)
         * u_ignite * IGNITE_CORE_GAIN
         * exp(-abs(r - THROAT_RADIUS * 0.5) / IGNITE_CORE_R);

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
    OPTS = OPTS                 # module-level standard_opts() assembly
    ACTIONS = ACTIONS
    interactive = True
    FRAG_SRC = FRAG_SRC

    def __init__(self):
        super().__init__()
        self.hue = 0.0               # W hue-shift (0 = canonical tones)
        self.scheme = SCHEME_SOLID   # 0 solid / 1 radial / 2 angular
        self.breath = 0.0            # slow bass envelope (pitch)
        # events
        self.ignite = 0.0            # eye-ignition envelope 0..1
        self.rev = 1.0               # eased spin direction -1..+1
        self._dir = 1.0              # target spin direction
        self._last_ignite = -10.0
        self._last_flip = -10.0

    # ---- action: cycle SOLID <-> RADIAL/ANGULAR dressing, fresh hue
    def action_recolor(self, app):
        if self.scheme < 0.5:
            self.scheme = float(random.randint(1, 2))
        else:
            self.scheme = SCHEME_SOLID
        self.hue = random.choice([0.0, random.random()])

    def action_slot_label(self, slot):
        if slot == 1:
            return "%s" % (
                "RADIAL" if self.scheme == SCHEME_RADIAL else
                ("ANGULAR" if self.scheme == SCHEME_ANGULAR
                 else "SOLID"))
        return "-"

    def bind_uniforms(self, prog, app, vals, data, now):
        super().bind_uniforms(prog, app, vals, data, now)
        c0 = vals[0] * app.channel_amounts[0]
        dt = max(app.last_dt, 1e-4)

        # bass-breathing envelope: fast attack, slow release
        rate = (FLOW_BREATH_ATK if c0 > self.breath
                else FLOW_BREATH_REL) * dt
        self.breath += (c0 - self.breath) * min(1.0, rate)

        # ---- EYE IGNITION: big bass + beat => white-hot throat flare
        beat = data.get("beat", 0.0)
        if (c0 > IGNITE_THRESH and beat > 0.5
                and now - self._last_ignite > IGNITE_LOCKOUT):
            self.ignite = 1.0
            self._last_ignite = now
        # exponential decay toward 0
        self.ignite *= max(0.0, 1.0 - IGNITE_REL * dt)

        # ---- SPIN REVERSAL: sustained strong bass flips direction.
        # The eased envelope (u_rev) passes through 0, so the flow
        # stalls and runs backward — an inhale, never a snap.
        if (c0 > REVERSE_THRESH
                and now - self._last_flip > REVERSE_LOCKOUT):
            self._dir = -self._dir
            self._last_flip = now
        self.rev += (self._dir - self.rev) * min(1.0, REVERSE_EASE * dt)

        # ---- wandering centre: slow lazy orbit (time-based, free) --
        cx = (CTR_ORBIT_AX * math.sin(now * CTR_RATE_A)
              + 0.4 * CTR_ORBIT_AX * math.sin(now * CTR_RATE_C + 1.1))
        cy = (CTR_ORBIT_AY * math.sin(now * CTR_RATE_B + 0.7)
              + 0.4 * CTR_ORBIT_AY * math.cos(now * CTR_RATE_C * 1.3))
        # TWIN: second throat orbits opposite, tighter
        cx2 = -cx * 0.6 + 0.10 * math.sin(now * 0.19 + 2.0)
        cy2 = -cy * 0.6 + 0.07 * math.cos(now * 0.16 + 0.4)

        self._set(prog, "u_hueShift", self.hue)
        self._set(prog, "u_glowv", 1.0)  # pinned: was wrongly slaved to slot 2 (TEMPO)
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
        self._set(prog, "u_ctr", (cx, cy))
        self._set(prog, "u_ctr2", (cx2, cy2))
        self._set(prog, "u_ignite", self.ignite)
        self._set(prog, "u_rev", self.rev)
