# dazzle/scenes/soundwave.py
# 18: SOUND WAVE — five frequency-driven waveforms. One line per
# band, each moving only with its band, over a clean black field.
#
# CONTROLS:
#   Q LOOK      — WAVEFORM (live waveform per band, capped so lines
#                 hold their lanes; snare flashes the backdrop) /
#                 HARMONICS (five smooth ribbon waves, one per band) /
#                 MONO (stark black & white version) /
#                 SPECTRUM (five frequency mountain ridges with
#                 re-expanded dynamics)
#   W PALETTE   — PASTEL / NEON / STARK / RANDOM / CANDY families
#   E FILL      — NONE (lines as they are) / GLOW (hue gradient
#                 sliding along each line + intensified aura) /
#                 DITHER (psych-strength hue rotation applied to the
#                 lines through an ordered Bayer dither pattern)
#   R BLOOM     — OFF / SOFT / HARD (beat-triggered frame bloom)
#   T COLOR SHIFT— how hard the palette shifts with the music
#   Y BEND      — SILKY / JAGGED / STEPPED / SQUARE (line bend
#                 character: smooth sine folds, sharp V crests,
#                 quantized staircase, or clipped oscilloscope flats)
#
# RESPONSE is no longer a mode: sensitivity is fixed at the old HOT
# gain (2.6), and line displacement passes through a soft tanh cap so
# every level stays lively while crests can never sweep across the
# whole screen or cross into far lanes.
#
# NOTE: OPTS is index-aligned to the MODE_KEYS letters (Q=0 W=1 E=2
# R=3 T=4 Y=5). W is claimed by ACTIONS, so slot 1 is a placeholder
# that is never cycled or shown.
import math
import random

import pyglet
from pyglet.window import key as K

from .base import Scene, COMMON_GLSL, INTERACT_UNIFORMS

OPTS = [
    {"name": "LOOK",
     "labels": ["WAVEFORM", "HARMONICS", "MONO", "SPECTRUM"],
     "values": [0.0, 1.0, 2.0, 3.0]},                      # slot 0 (Q)
    {"name": "-", "labels": ["-"], "values": [0.0]},       # slot 1 (W = action)
    {"name": "FILL",
     "labels": ["NONE", "GLOW", "DITHER"],
     "values": [0.0, 1.0, 2.0]},                           # slot 2 (E)
    {"name": "BLOOM", "labels": ["OFF", "SOFT", "HARD"],
     "values": [0.0, 1.0, 2.0]},                           # slot 3 (R)
    {"name": "COLOR SHIFT",
     "labels": ["FROZEN", "GENTLE", "ALIVE", "PSYCH"],
     "values": [0.0, 0.3, 0.8, 1.6]},                      # slot 4 (T)
    {"name": "BEND",
     "labels": ["SILKY", "JAGGED", "STEPPED", "SQUARE"],
     "values": [0.0, 1.0, 2.0, 3.0]},                      # slot 5 (Y)
]

# ACTIONS keys must be pyglet key SYMBOLS (ints), not names — input.py
# checks `symbol in scene_obj.ACTIONS` against the raw pressed key.
ACTIONS = {K.W: "action_palette"}

FRAG_SRC = """
#version 330
""" + INTERACT_UNIFORMS + """
uniform float u_look;     // 0 waveform / 1 harmonics / 2 mono / 3 spectrum
uniform float u_fill;     // fill mode (E): 0 none / 1 glow / 2 dither
uniform float u_cshift;   // color-shift mode (T)
uniform float u_bloom;    // bloom mode (R)
uniform float u_bend;     // bend style (Y): 0 silky 1 jagged 2 stepped 3 square
uniform float u_pal;      // palette family index (W): 0..4
uniform float u_palSeed;  // fresh random seed per palette roll
in  vec2 v_uv;
out vec4 frag;
""" + COMMON_GLSL + """

// ---- hue-rotation matrix (Y color-shift style), angle in turns ----
mat3 swHueRot(float turns) {
    float a = turns * 6.2831853;
    float c = cos(a);
    float s = sin(a);
    return mat3(0.299 + 0.701 * c + 0.168 * s,
                0.587 - 0.587 * c + 0.330 * s,
                0.114 - 0.114 * c - 0.497 * s,
                0.299 - 0.299 * c - 0.328 * s,
                0.587 + 0.413 * c + 0.035 * s,
                0.114 - 0.114 * c + 0.292 * s,
                0.299 - 0.300 * c + 1.250 * s,
                0.587 - 0.588 * c - 1.050 * s,
                0.114 + 0.886 * c - 0.203 * s);
}

// ---- 4x4 Bayer ordered-dither threshold, uv in 0..1 screen space --
float swBayer(vec2 suv) {
    vec2 p = floor(suv * u_res) * 0.25;
    p = floor(mod(p, 4.0));
    float bayer[16] = float[16](
        0.0,  8.0,  2.0, 10.0,
        12.0,  4.0, 14.0,  6.0,
        3.0, 11.0,  1.0,  9.0,
        15.0,  7.0, 13.0,  5.0);
    int idx = int(p.y) * 4 + int(p.x);
    return bayer[idx] / 16.0;
}

// ---- palette families (W). x = pick position 0..1 ----
vec3 swPal(float x) {
    float xi = floor(x * 5.999);
    float pick = xi / 5.0 + hash11(xi * 7.1 + u_palSeed * 13.7) * 0.16;
    vec3 c;
    if (u_pal < 0.5) {
        c = hsv(pick, 0.35, 0.92);               // PASTEL
    } else if (u_pal < 1.5) {
        c = hsv(pick, 0.95, 1.0);                // NEON
    } else if (u_pal < 2.5) {
        c = mix(vec3(1.0), hsv(pick, 0.5, 1.0), 0.12);   // STARK
    } else if (u_pal < 3.5) {
        c = hsv(hash11(xi * 3.3 + u_palSeed * 91.3 + x * 17.0),
                0.9, 1.0);                        // RANDOM
    } else {
        c = hsv(0.78 + 0.55 * fract(pick * 1.6), 0.55, 1.0);  // CANDY
    }
    return c;
}

// ---- soft displacement cap: linear response below CAP, gently
// limited above it, so hot lines wiggle hard but stay near their
// lanes. Small levels pass through untouched — dynamics preserved.
float swCap(float lv) {
    const float CAP = 0.34;
    return CAP * tanh(lv / CAP);
}

// ---- band waveform: per-band carrier complexity rises with the
// band index = frequency. Amplitude is the (capped) band level;
// silence -> exactly 0 displacement.
float swWave(float x, float lv, float band, float t, float detail) {
    float f = detail;
    float w1 = sin(x * f + t * (0.5 + band * 0.6));
    float w2 = sin(x * f * 2.3 + t * 0.8) * 0.5;
    float w3 = sin(x * f * 4.1 - t * 0.6) * 0.25;
    float raw = w1 + w2 + w3;
    // jagged fold: sharpens crests without pixel-blocks
    float fold = abs(sin(x * f * 0.5 + t * 0.3)) * 2.0 - 1.0;
    fold = fold * 0.8 + w2 * 0.4;
    // bend shaping (Y):
    float shaped;
    if (u_bend < 0.5) {
        shaped = raw;                            // SILKY: pure sine sums
    } else if (u_bend < 1.5) {
        shaped = fold;                           // JAGGED: sharp V folds
    } else if (u_bend < 2.5) {
        shaped = floor(raw * 4.5) / 4.5;         // STEPPED: 9-level staircase
    } else {
        shaped = clamp(raw * 3.2, -1.0, 1.0);    // SQUARE: clipped flats
    }
    return shaped * lv;
}

// ---- FILL (E): restyle a line contribution color.
// c = base contribution, bandX = band pick position for the palette,
// lv = band level (drives dither density), pixel = v_uv.
vec3 swFill(vec3 c, float bandX, float lv, vec2 pixel, float t) {
    if (u_fill < 0.5) {
        return c;                                // NONE: untouched
    } else if (u_fill < 1.5) {
        // GLOW: hue gradient sliding along the line + brightness lift
        float g = fract(pixel.x * 1.5 + bandX * 0.2 - t * 0.07);
        vec3 gc = swHueRot((g - 0.5) * 0.45) * c;
        return gc * 1.35;
    } else {
        // DITHER: psych-strength hue rotation, gated by an ordered
        // Bayer pattern whose threshold opens with the band level —
        // louder bands carry denser dot coverage
        vec3 dc = swHueRot(0.62) * c;
        float th = swBayer(pixel);
        float gate = step(th, 0.30 + 0.55 * clamp(lv, 0.0, 1.0));
        return dc * (0.35 + 0.65 * gate);
    }
}

// ---- SPECTRUM dynamic re-expansion ----
// Upstream AGC pins levels near the top; squash back into 0..1 and
// apply a square-law curve so quiet passages read quiet.
float swDyn(float lv) {
    return pow(clamp(lv * 0.5, 0.0, 1.0), 1.7);
}

void main() {
    float t = u_time;
    vec2 uv = v_uv - 0.5;
    float glow = u_s[3] * 1.2;

    // band levels at FIXED hot sensitivity, per-band gain compensation:
    // highs are spectrally weaker, boost them so every band MOVES
    float bg_[5];
    bg_[0] = u_ch[0] * u_amt[0];
    bg_[1] = u_ch[1] * u_amt[1];
    bg_[2] = u_ch[2] * u_amt[2];
    bg_[3] = u_ch[3] * u_amt[3];
    bg_[4] = u_ch[4] * u_amt[4];
    float boost[5];
    boost[0] = 3.0; boost[1] = 1.6; boost[2] = 1.3;
    boost[3] = 1.7; boost[4] = 2.6;
    float bands[5];
    float bandsCapped[5];
    // global scene sensitivity (was 2.6 = old "HOT" gain; lowered so
    // typical listening levels sit mid-range instead of pinning the
    // 2.0 clamp on every band). Tune this one constant to taste.
    const float SW_GAIN = 1.1;
    for (int i = 0; i < 5; i++) {
        bands[i] = clamp(bg_[i] * boost[i] * SW_GAIN, 0.0, 2.0);
        bandsCapped[i] = swCap(bands[i]);
    }

    float energy = clamp((bands[0] + bands[1] + bands[2]
                          + bands[3] + bands[4]) * 0.30, 0.0, 1.5);
    float snare = clamp(bands[3] * 1.2 + u_beat * 0.4, 0.0, 1.5);

    vec3 col = vec3(0.0);
    float waveX = uv.x * u_res.x / u_res.y;   // aspect-corrected x

    // ---- LOOK 0: WAVEFORM — capped line per band ----
    if (u_look < 0.5) {
        for (int b = 0; b < 5; b++) {
            float fb = float(b);
            float lv = bandsCapped[b];        // capped, lane-safe
            float y = -0.36 + fb * 0.18
                    + swWave(waveX, lv, fb, t,
                             4.0 + fb * 3.0) * 0.55;
            float d = abs(uv.y - y);
            vec3 lc = swPal(fb * 0.2 + 0.05)
                    * (0.35 + 1.4 * bands[b]) * glow;
            lc = swFill(lc, fb * 0.2 + 0.05, lv, v_uv, t);
            col += lc * smoothstep(0.011 + 0.015 * lv, 0.002, d);
            vec3 aura = lc * exp(-d * 20.0) * 0.25 * bands[b];
            col += aura / (1.0 + aura);
        }
        col += swPal(0.5) * snare * snare * 0.14 * glow
             * exp(-length(uv) * 1.2);
    }
    // ---- LOOK 1: HARMONICS — five capped ribbons, honest amplitude ----
    else if (u_look < 1.5) {
        for (int b = 0; b < 5; b++) {
            float fb = float(b);
            float lv = bandsCapped[b];
            float y = -0.40 + fb * 0.20
                    + swWave(waveX, lv, fb, t,
                             5.0 + fb * 4.0) * 0.60;
            float d = abs(uv.y - y);
            float thick = 0.009 + 0.012 * bands[b];
            float line = smoothstep(thick, thick * 0.25, d);
            float aura = exp(-d * 26.0) * 0.4;
            vec3 wc = swPal(fb * 0.2 + 0.08);
            float inten = (0.40 + 1.2 * bands[b]) * glow;
            wc = swFill(wc * inten, fb * 0.2 + 0.08, lv, v_uv, t);
            col += wc * line;
            vec3 at = wc * aura * 0.5;
            col += at / (1.0 + at);
        }
    }
    // ---- LOOK 2: MONO — stark version of WAVEFORM ----
    else if (u_look < 2.5) {
        for (int b = 0; b < 5; b++) {
            float fb = float(b);
            float lv = bandsCapped[b];
            float y = -0.36 + fb * 0.18
                    + swWave(waveX, lv, fb, t,
                             4.0 + fb * 3.0) * 0.55;
            float d = abs(uv.y - y);
            float line = smoothstep(0.012 + 0.016 * bands[b],
                                    0.002, d);
            vec3 mc = vec3((0.55 + 1.5 * bands[b]) * glow);
            mc = swFill(mc, fb * 0.2 + 0.05, lv, v_uv, t);
            col += mc * line;
            float at = exp(-d * 22.0) * 0.22 * bands[b] * glow;
            col += vec3(at / (1.0 + at));
        }
        col = mix(col, col * swPal(0.0), 0.25);
    }
    // ---- LOOK 3: SPECTRUM — five frequency mountain ridges ----
    else {
        for (int b = 0; b < 5; b++) {
            float fb = float(b);
            float lv = swDyn(bands[b]);
            float slot = 0.19;
            float yBase = -0.42 + fb * slot;
            float modulation = 0.55 + 0.45
                * sin(waveX * (6.0 + fb * 3.0)
                      + hash11(fb * 7.7) * 6.28);
            float prof = 0.03
                + 0.52 * lv * modulation
                + 0.16 * lv * fbm(vec3(waveX * 5.0, fb * 9.0,
                                       t * 0.35));
            prof = min(prof, slot * 0.88);
            float d = uv.y - yBase;
            float mtn = smoothstep(prof, prof - 0.02, d)
                      * smoothstep(-0.05, 0.06, d);
            vec3 fillC = swPal(fb * 0.2 + 0.05)
                       * (0.30 + 1.0 * lv);
            fillC = swFill(fillC, fb * 0.2 + 0.05, lv, v_uv, t);
            col = mix(col, fillC * glow, mtn * 0.55);
            vec3 crest = swPal(fb * 0.2 + 0.5)
                       * smoothstep(0.012, 0.0, abs(d - prof))
                       * (0.20 + 1.4 * lv) * glow;
            crest = swFill(crest, fb * 0.2 + 0.5, lv, v_uv, t);
            col += crest / (1.0 + crest);
        }
    }

    // ---- COLOR SHIFT (T): palette rotation driven by loudness ----
    if (u_cshift > 0.01) {
        float rot = u_cshift * 0.12
                  * (energy * sin(t * 0.5) + snare * 0.5);
        col = swHueRot(rot) * col;
    }

    // ---- BLOOM (R) ----
    float kick = 1.0 + u_bloom * (u_beat * 0.16 + snare * 0.08);
    col *= kick;

    // soft global shoulder
    col = col / (1.0 + 0.38 * max(max(col.r, col.g), col.b));
    frag = vec4(clamp(col, vec3(0.0), vec3(0.90)), 1.0);
}
"""

class SoundwaveScene(Scene):
    scene_id = "soundwave"
    display_name = "Sound Wave"
    default_params = (1.0, 0.55, 0.5, 1.2)
    OPTS = OPTS
    ACTIONS = ACTIONS
    interactive = True
    FRAG_SRC = FRAG_SRC

    def __init__(self):
        super().__init__()
        self.pal = 0.0               # palette family index (W)
        self.pal_seed = random.random()

    # ---- action: next palette FAMILY, with a fresh random pick ----
    def action_palette(self, app):
        self.pal = (self.pal + 1.0) % 5.0
        self.pal_seed = random.random()

    def bind_uniforms(self, prog, app, vals, data, now):
        super().bind_uniforms(prog, app, vals, data, now)
        self._set(prog, "u_look", app.mode_value(0))
        self._set(prog, "u_fill", app.mode_value(2))
        self._set(prog, "u_bloom", app.mode_value(3))
        self._set(prog, "u_cshift", app.mode_value(4))
        self._set(prog, "u_bend", app.mode_value(5))
        self._set(prog, "u_pal", self.pal)
        self._set(prog, "u_palSeed", self.pal_seed)
