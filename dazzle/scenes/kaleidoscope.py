# dazzle/scenes/kaleidoscope.py
# KALEIDOSCOPE — cheap single-pass angular-mirror kaleidoscope.
#
# HOW IT WORKS (one fullscreen pass, no feedback buffer):
#   * uv -> polar coords -> mirrored-fold angle into one wedge
#   * the folded coordinate samples an animated "ink" field (cheap
#     fbm-ish layered sine noise) whose look is driven by the music
#   * the result is the classic symmetric mandala: every wedge is the
#     same picture, mirrored seam-to-seam, rotating and morphing with
#     the audio.
#
# CONTROLS (QWERTY):
#   Q SEGMENTS  — 3 / 5 / 8 / 12 mirror wedges (+ ROTARY variants with
#                 counter-rotating inner rings)
#   W COLOR     — color family anchor; W key = RECOLOR action (random
#                 hue reshuffle INSIDE the family + white flash pop)
#   E MOTION    — GENTLE / FLOW / SWIRL / MAELSTROM: spin + morph speed
#   R INK       — which ink field drives the pattern (soft blobs /
#                 strings / rays / lattice) — audibly different shapes
#   T RESPONSE  — audio sensitivity of the ink field + beat punch
#   Y FEEL      — SOFT / CLEAN / DEEP / PSYCH: softness, contrast and
#                 glow handling of the ink
import math
import random

import pyglet.window.key as K

from .base import (Scene, standard_opts, MODE, COLOR, BACKGROUND,
                   contextual)

# --- E MOTION: (spin rad/s, morph speed mult) ---
MOTION_PRESETS = [
    (0.15, 0.6),        # GENTLE
    (0.45, 1.0),        # FLOW
    (0.9, 1.6),         # SWIRL
    (1.7, 2.6),         # MAELSTROM
]

# --- R INK: which procedural field paints the wedge ---
INK_MODES = ["BLOBS", "STRINGS", "RAYS", "LATTICE"]

# --- T RESPONSE: (sensitivity, beat punch) ---
RESPONSE_PRESETS = [
    (0.6, 0.05),        # CALM
    (1.2, 0.15),        # ALIVE
    (2.0, 0.35),        # HOT
    (3.0, 0.6),         # PSYCH
]

# --- Y FEEL: (contrast, glow, softness) — exponents kept LOW so no
# feel can crush mid-level ink to black (the old 2.4 exponent blanked
# BLOBS+PSYCH); PSYCH expresses intensity via glow, not contrast ---
FEEL_PRESETS = [
    (1.0, 0.30, 0.65),  # SOFT
    (1.15, 0.25, 0.35),  # CLEAN
    (1.3, 0.55, 0.15),  # DEEP
    (1.3, 1.0, 0.10),  # PSYCH
]

# --- W COLOR: base-hue anchors the W-recolor wheel lands in; the
# random reshuffle draws near the family so W feels intentional yet
# varied (scenes.md §12: no slot may render "[ - ]") ---
COLOR_FAMILIES = ["EMBER", "OCEAN", "NEON", "VIOLET", "GOLD"]
COLOR_HUES = [0.02, 0.55, 0.80, 0.72, 0.11]
HUE_SPREAD = 0.12                     # +/- recolor window per family

# --- Q SEGMENTS: mirror count per Q index; index >= ROTARY_FIRST is
# the counter-rotating inner-ring variant of the same count ---
SEGMENT_COUNTS = (3.0, 5.0, 8.0, 12.0, 8.0, 12.0)
ROTARY_FIRST = 4                       # first Q index using ROTARY

# --- CPU-side dynamics (no magic numbers, scenes.md §8) ---
FLASH_DECAY = 0.88                    # per-frame W-flash multiplier
SPIN_RMS_GAIN = 1.4                   # audio adds up to +140% spin
MORPH_RMS_GAIN = 1.8                 # audio adds up to +180% morph

OPTS = standard_opts(
    MODE("SEGMENTS",
         ["3", "5", "8", "12", "8 ROTARY", "12 ROTARY"],
         [0.0, 1.0, 2.0, 3.0, 4.0, 5.0]),
    # W: color-family selector. K.W REMAINS the recolor ACTION; the
    # chosen family steers where the random reshuffle lands.
    color=COLOR("COLOR", COLOR_FAMILIES, COLOR_HUES),
    background=BACKGROUND("MOTION",
                          ["GENTLE", "FLOW", "SWIRL", "MAELSTROM"],
                          [0.0, 1.0, 2.0, 3.0]),
    # R carries the scene's INK selector under the fixed slot role.
    responsiveness={"name": "INK", "labels": INK_MODES,
                   "values": [0.0, 1.0, 2.0, 3.0]},
    extra4=contextual("RESPONSE",
                      ["CALM", "ALIVE", "HOT", "PSYCH"],
                      [0.0, 1.0, 2.0, 3.0]),
    extra5=contextual("FEEL",
                      ["SOFT", "CLEAN", "DEEP", "PSYCH"],
                      [0.0, 1.0, 2.0, 3.0]),
)

ACTIONS = {K.W: "action_recolor"}

FRAG_SRC = """
#version 330

#define PI 3.14159265359
#define TWO_PI 6.28318530718

uniform vec2  u_res;
uniform float u_time;
uniform float u_angle;        // accumulated spin (rad)
uniform float u_morph;        // accumulated morph phase
uniform float u_segs;         // mirror segment count (3..12)
uniform float u_rotary;       // 1.0 = counter-rotating inner ring
uniform float u_ink;          // ink field selector
uniform float u_beat;         // 0..1 beat envelope
uniform float u_pulse;        // W-press flash pop 0..1
uniform float u_hue;          // base hue (W recolor target)
uniform float u_contrast;     // Y FEEL live values
uniform float u_glow;
uniform float u_soft;
uniform float u_levels[5];
in  vec2 v_uv;
out vec4 frag;

// --- hash / noise: cheap value noise, no textures ---
float hash21(vec2 p) {
    p = fract(p * vec2(234.34, 435.345));
    p += dot(p, p + 34.23);
    return fract(p.x * p.y);
}

float vnoise(vec2 p) {
    vec2 i = floor(p);
    vec2 f = fract(p);
    f = f * f * (3.0 - 2.0 * f);
    float a = hash21(i);
    float b = hash21(i + vec2(1.0, 0.0));
    float c = hash21(i + vec2(0.0, 1.0));
    float d = hash21(i + vec2(1.0, 1.0));
    return mix(mix(a, b, f.x), mix(c, d, f.x), f.y);
}

float fbm(vec2 p) {
    float v = 0.0;
    float amp = 0.55;
    for (int i = 0; i < 4; i++) {
        v += amp * vnoise(p);
        p = p * 2.03 + vec2(11.7, 5.3);
        amp *= 0.5;
    }
    return v;
}

vec3 huergb(float h) {
    // smooth psychometric-ish hue wheel without hard HSV branches
    vec3 c = abs(mod(h * 6.0 + vec3(0.0, 4.0, 2.0), 6.0) - 3.0);
    return clamp(c - 1.0, 0.0, 1.0);
}

// the ink field: what the mirrored wedge reveals.
// Music drives density + brightness; u_morph makes it evolve.
float inkfield(vec2 p) {
    float t = u_morph;
    float drive = 0.35 + 0.65 * clamp(u_levels[0] + u_levels[2] * 0.7, 0.0, 1.5);
    float v = 0.0;
    int mode = int(u_ink + 0.5);

    if (mode == 0) {                       // BLOBS: soft cellular blooms
        vec2 q = p * (1.8 + 0.8 * u_levels[1]);
        v = fbm(q + t * 0.35);
        v = smoothstep(0.35, 0.85, v * drive + 0.2);
    } else if (mode == 1) {                // STRINGS: flowing filaments
        float f = fbm(p * 1.5 + vec2(0.0, t * 0.5));
        v = sin((p.y * 6.0 + f * 8.0 + t * 1.2));
        v = smoothstep(0.2, 0.95, abs(v) * drive);
    } else if (mode == 2) {                // RAYS: radial spokes
        float ang = atan(p.y, p.x);
        float r = length(p);
        float spokes = sin(ang * 9.0 + t * 0.8
                           + fbm(vec2(r * 2.0 - t * 0.6)) * 5.0);
        v = smoothstep(0.1, 0.9, abs(spokes) * (0.4 + drive));
        v *= smoothstep(1.4, 0.1, r);      // fade with radius
    } else {                               // LATTICE: woven grid
        vec2 q = p * 4.0;
        q += vec2(fbm(p * 1.2 + t * 0.3), fbm(p * 1.2 - t * 0.3)) * 2.0;
        vec2 g = abs(fract(q) - 0.5);
        float lines = min(g.x, g.y);
        v = smoothstep(0.28, 0.02, lines) * (0.35 + 0.65 * drive);
    }

    // global breathing with the beat
    v *= 0.75 + 0.35 * u_beat;
    return clamp(v, 0.0, 1.0);
}

void main() {
    vec2 uv = v_uv;
    vec2 c = uv - 0.5;
    float aspect = u_res.x / u_res.y;
    c.x *= aspect;

    float r = length(c);
    float ang = atan(c.y, c.x) + u_angle;

    // ---- mirror-fold into one wedge ----
    float segs = max(u_segs, 2.0);
    float wedge = TWO_PI / segs;
    float a = mod(ang, wedge);
    a = abs(a - wedge * 0.5);              // mirror seam-to-seam
    // reconstruct folded coordinate (radius unchanged)
    vec2 fc = vec2(cos(a), sin(a)) * r;

    // radial breathing: music swells the mandala outward
    float zoom = 1.0 / (1.0 + 0.22 * u_levels[0] + 0.18 * u_beat);
    vec2 ip = fc * 2.4 * zoom;

    // ---- rotary variant: inner disc counter-rotates ----
    float v = 0.0;
    if (u_rotary > 0.5) {
        float inner = smoothstep(0.55, 0.45, r);
        float outerA = a;
        float innerA = a - u_angle * 1.7;   // counter-spin the core
        vec2 oc = vec2(cos(outerA), sin(outerA)) * r;
        vec2 ic = vec2(cos(innerA), sin(innerA)) * r * 1.6;
        float vo = inkfield(oc * 2.4 * zoom);
        float vi = inkfield(ic * 2.4 * zoom);
        v = mix(vo, vi, inner);
    } else {
        v = inkfield(ip);
    }

    // ---- color: multi-stop hue spread so the pattern shows
    // VARIED colors (radius + ink value + time all shift hue) ----
    float hueShift = u_hue
        + 0.15 * u_levels[1]
        + 0.08 * sin(u_morph * 0.11);
    vec3 col = huergb(fract(hueShift
        + 0.45 * r                       // radius rainbow (core -> rim)
        + 0.35 * v                       // ink-value banding
        + 0.10 * u_beat));

    // ---- shaping (Y FEEL): contrast + softness + glow ----
    float lum = pow(v, u_contrast);
    lum *= 0.85 + 0.3 * u_beat;
    // FLOOR under contrast: no FEEL setting can fully blank the ink
    lum = max(lum, 0.08 * v);
    // softness: blend between sharp ink and its blurred self
    float softv = mix(lum, lum * 0.6 + 0.4 * v, u_soft);
    vec3 outc = col * softv;
    // glow: add the ink's own hue, scaled hot on the beat
    outc += col * u_glow * v * v * (0.7 + 0.6 * u_beat);

    // W white flash pop
    outc = mix(outc, vec3(1.0), u_pulse * 0.85);

    // gentle vignette keeps the edges seated
    outc *= 1.0 - 0.45 * smoothstep(0.45, 0.95, r);

    frag = vec4(clamp(outc, 0.0, 1.0), 1.0);
}
"""

class KaleidoscopeScene(Scene):
    scene_id = "kaleidoscope"
    display_name = "Kaleidoscope"
    default_params = (1.0, 0.55, 0.5, 1.0)
    OPTS = OPTS
    ACTIONS = ACTIONS
    interactive = True
    FRAG_SRC = FRAG_SRC

    def __init__(self):
        super().__init__()
        self.angle = 0.0
        self.morph = 0.0
        self.white_flash = 0.0
        self.scheme = random.random()

    def action_recolor(self, app):
        # Reshuffle within the W-selected color FAMILY (± spread), so
        # pressing W feels intentional but still varies press-to-press.
        family = float(app.mode_value(1))
        self.scheme = (family + (random.random() * 2.0 - 1.0)
                       * HUE_SPREAD) % 1.0
        self.white_flash = 1.0
        app.preset_toast("RECOLOR")

    def action_slot_label(self, slot):
        return "-"

    def update_cpu(self, app, vals, dt, now):
        try:
            em = int(round(app.mode_value(2))) % len(MOTION_PRESETS)
            spin, morph_speed = MOTION_PRESETS[em]
        except Exception:
            spin, morph_speed = MOTION_PRESETS[1]
        try:
            data = app.last_audio_data or {}
        except Exception:
            data = {}
        rms = float(data.get("rms", 0.0) or 0.0)
        beat = float(data.get("beat", 0.0) or 0.0)
        # audio accelerates the spin and the morph
        self.angle += dt * spin * (1.0 + SPIN_RMS_GAIN * rms)
        self.morph += dt * morph_speed * (1.0 + MORPH_RMS_GAIN * rms)
        self.white_flash *= FLASH_DECAY

    def bind_uniforms(self, prog, app, vals, data, now):
        super().bind_uniforms(prog, app, vals, data, now)
        try:
            groups = [float(x) for x in data.get("groups", (0.0,) * 5)]
        except Exception:
            groups = [0.0] * 5
        while len(groups) < 5:
            groups.append(0.0)
        rms = float(data.get("rms", 0.0) or 0.0)
        beat = float(data.get("beat", 0.0) or 0.0)

        qm = int(round(app.mode_value(0))) % len(SEGMENT_COUNTS)
        segs = SEGMENT_COUNTS[qm]
        rotary = 1.0 if qm >= ROTARY_FIRST else 0.0

        tm = int(round(app.mode_value(4))) % len(RESPONSE_PRESETS)
        sens, _punch = RESPONSE_PRESETS[tm]

        ym = int(round(app.mode_value(5))) % len(FEEL_PRESETS)
        contrast, glow, soft = FEEL_PRESETS[ym]

        rm = int(round(app.mode_value(3))) % len(INK_MODES)

        self._set(prog, "u_angle", self.angle)
        self._set(prog, "u_morph", self.morph)
        self._set(prog, "u_segs", segs)
        self._set(prog, "u_rotary", rotary)
        self._set(prog, "u_ink", float(rm))
        self._set(prog, "u_beat", beat)
        self._set(prog, "u_pulse", self.white_flash)
        self._set(prog, "u_hue", self.scheme)
        self._set(prog, "u_levels", tuple(min(g * sens, 1.5)
                                          for g in groups))

        # contrast/glow/soft as per-frame uniforms: the template
        # defines are compile-time only, so pass live copies too.
        self._set(prog, "u_contrast", contrast)
        self._set(prog, "u_glow", glow)
        self._set(prog, "u_soft", soft)
