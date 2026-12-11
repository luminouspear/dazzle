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
#                 re-expanded dynamics) /
#                 OSCILLOSCOPE (classic CRT scope: five sharp traces
#                 whose vertical placement is stereo-driven — the top
#                 two lines lean on the LEFT channel, the bottom two
#                 on the RIGHT, the center line is the BALANCE and
#                 slides toward whichever side is louder; loud
#                 passages bunch the lanes together; fully one-sided
#                 material flattens the opposite pair and pulls the
#                 balance line up/down to intersect the live pair)
#   W PALETTE   — PASTEL / NEON / STARK / RANDOM / CANDY families,
#                 plus classic mono scope looks: PHOSPHOR (green CRT) /
#                 AMBER (amber CRT) / ICE (pale blue-white scope)
#   E FILL      — NONE (lines as they are) / GLOW (hue gradient
#                 sliding along each line + intensified aura) /
#                 DITHER (psych-strength hue rotation applied to the
#                 lines through an ordered Bayer dither pattern)
#   R ECHO      — OFF / SOFT / HARD / SHIFT / SOFT+SHIFT /
#                 HARD+SHIFT (responsiveness mode: SOFT/HARD throw a
#                 beat-triggered fading "burst" of the lines away
#                 from the trace; SHIFT variants add the palette
#                 rotation formerly on T)
#   T DRIFT     — OFF / SHALLOW / WIDE (oscilloscope: each line
#                 slowly oscillates within its own narrow y band,
#                 unique phase/rate per line; low bands drift wider
#                 and slower so the bass pair can sweep the whole
#                 bottom range over time)
#   Y BEND      — SILKY / JAGGED / STEPPED / SQUARE (line bend
#                 character: smooth sine folds, sharp V crests,
#                 quantized staircase, or clipped oscilloscope flats)
#
# RESPONSE is no longer a mode: sensitivity is fixed at the old HOT
# gain (2.6), and line displacement passes through a soft tanh cap so
# every level stays lively while crests can never sweep across the
# whole screen or cross into far lanes.
#
# OSCILLOSCOPE geometry (LOOK 4):
#   lane_t   = i/4 for band lines i = 0 (top) .. 4 (bottom)
#   dominance= clamp(-(r_rms - l_rms) / (l_rms + r_rms), -1, 1)
#              (+1 = fully left, -1 = fully right)
#   weight_i = clamp(0.5 + dominance * (1 - 2*lane_t), 0, 1)
#              -> per-line channel weighting of the band amplitude
#   spread   = 1 - 0.45 * energy      (lanes bunch with loudness)
#   center   = +dominance * SCOPE_CENTER_SHIFT (balance line slide)
#   drift    = per-line slow y wander (T): band-specific rate and
#              amplitude, low bands wide + slow, highs tight + quick
#
# NOTE: OPTS is index-aligned to the MODE_KEYS letters (Q=0 W=1 E=2
# R=3 T=4 Y=5). W is claimed by ACTIONS, so slot 1 is a placeholder
# that is never cycled or shown.
import math
import random

import pyglet
from pyglet.window import key as K

from .base import Scene, COMMON_GLSL, INTERACT_UNIFORMS


# per-ECHO-mode decay of the previous-frame echo (per frame at 60fps
# reference): 0 = off; SOFT decays fast (~0.35 s visible tail), HARD
# lingers (~1 s) and gates open harder on beats. Applied CPU-side so
# the value tracks actual frame pacing. SHIFT variants (3..5) add the
# palette hue rotation formerly on slot 4 (T).
ECHO_DECAY = {0: 0.0, 1: 0.90, 2: 0.965, 3: 0.0, 4: 0.90, 5: 0.965}
# HARD-mode-family beat gate boost: echo strength momentarily rises
# on beats
ECHO_BEAT_LIFT = 0.25

# palette family names for the overlay (action_slot_label)
PALETTE_NAMES = ["PASTEL", "NEON", "STARK", "RANDOM", "CANDY",
                 "PHOSPHOR", "AMBER", "ICE"]

# DRIFT (T) per-line parameters: (rate, amplitude fraction of the
# lane's free y range). Rates are slow, unique per line; amplitude
# scales so the LOW pair can sweep its whole half-screen range while
# highs barely leave their lanes. Index = screen line 0 (top)..4.
DRIFT_PARAMS = [
    (0.043, 0.55),   # top    (high band): shallow, gentle
    (0.061, 0.70),   # upper-mid
    (0.037, 0.45),   # center/balance: keeps its balancing role
    (0.089, 0.95),   # lower-mid: wide
    (0.026, 1.00),   # bottom (bass): slowest, full-range sweep
]

OPTS = [
    {"name": "LOOK",
     "labels": ["WAVEFORM", "HARMONICS", "MONO", "SPECTRUM",
                "OSCILLOSCOPE"],
     "values": [0.0, 1.0, 2.0, 3.0, 4.0]},                # slot 0 (Q)
    {"name": "PALETTE", "labels": ["-"], "values": [0.0]},  # slot 1 (W = action)
    {"name": "FILL",
     "labels": ["NONE", "GLOW", "DITHER"],
     "values": [0.0, 1.0, 2.0]},                           # slot 2 (E)
    {"name": "ECHO",
     "labels": ["OFF", "SOFT", "HARD", "SHIFT", "SOFT+SHIFT",
                "HARD+SHIFT"],
     "values": [0.0, 1.0, 2.0, 3.0, 4.0, 5.0]},            # slot 3 (R)
    {"name": "DRIFT",
     "labels": ["OFF", "SHALLOW", "WIDE"],
     "values": [0.0, 1.0, 2.0]},                           # slot 4 (T)
    {"name": "BEND",
     "labels": ["SILKY", "JAGGED", "STEPPED", "SQUARE"],
     "values": [0.0, 1.0, 2.0, 3.0]},                      # slot 5 (Y)
]

# ACTIONS keys must be pyglet key SYMBOLS (ints), not names — input.py
# checks `symbol in scene_obj.ACTIONS` against the raw pressed key.
ACTIONS = {K.W: "action_palette"}

# number of palette families (5 classic + 3 mono CRT looks)
PAL_COUNT = 8.0

FRAG_SRC = """
#version 330
""" + INTERACT_UNIFORMS + """
uniform float u_look;     // 0 waveform / 1 harmonics / 2 mono /
                          // 3 spectrum / 4 oscilloscope
uniform float u_fill;     // fill mode (E): 0 none / 1 glow / 2 dither
uniform float u_bend;     // bend style (Y): 0 silky 1 jagged 2 stepped 3 square
uniform float u_pal;      // palette family index (W): 0..7
uniform float u_palSeed;  // fresh random seed per palette roll
uniform float u_lrm;      // left-channel RMS
uniform float u_rrm;      // right-channel RMS
uniform float u_bal;      // stereo balance -1..+1 (+1 = right)
uniform float u_echo;     // echo decay 0..1 (0 = ECHO off)
uniform float u_shift;    // color-shift strength 0..1.6 (SHIFT variants)
uniform float u_drift;    // drift amount 0 / 1 / 2 (T)
uniform sampler2D u_prev; // previous frame (feedback)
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
// Families 5..7 are the classic mono oscilloscope looks: one fixed
// hue for every line, graded only by intensity.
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
    } else if (u_pal < 4.5) {
        c = hsv(0.78 + 0.55 * fract(pick * 1.6), 0.55, 1.0);  // CANDY
    } else if (u_pal < 5.5) {
        c = vec3(0.28, 1.0, 0.45);               // PHOSPHOR (green CRT)
    } else if (u_pal < 6.5) {
        c = vec3(1.0, 0.70, 0.22);               // AMBER (amber CRT)
    } else {
        c = vec3(0.72, 0.86, 1.0);               // ICE (blue-white scope)
    }
    return c;
}

// true when the current palette is one of the mono CRT looks (5..7):
// the scope uses a single shared color instead of per-line picks.
bool swMonoPal() {
    return u_pal > 4.5;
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

// ---- oscilloscope trace: BEND (Y) selectable character, silence ->
// flat line. 0 SILKY: smooth sine sums. 1 JAGGED: hard triangle
// zigzag (EKG). 2 STEPPED: quantized staircase. 3 SQUARE: clipped
// flats. Low smooth noise jitter keeps traces solid in all styles.
float swTri(float x) {
    // 2*(|frac|-0.5) inverted = triangle wave, -1..1, period 1
    return abs(fract(x) * 2.0 - 1.0) * 2.0 - 1.0;
}
float swScope(float x, float lv, float band, float t) {
    if (lv < 0.003) return 0.0;
    float f = 6.0 + band * 3.5;
    float s1 = sin(x * f + t * (0.6 + band * 0.5));
    float s2 = sin(x * f * 2.6 - t * 0.9) * 0.42;
    float s3 = sin(x * f * 4.9 + t * 0.45) * 0.22;
    float jit = noise(vec3(x * (14.0 + band * 8.0), band * 9.0,
                           t * 1.7)) * 2.0 - 1.0;
    float raw;
    if (u_bend < 0.5) {
        // SILKY: smooth harmonic sines
        raw = s1 + s2 + s3 + jit * 0.06;
    } else if (u_bend < 1.5) {
        // JAGGED: hard triangle zigzag, corner-sharpened fold
        float z1 = swTri(x * f + t * (0.6 + band * 0.5));
        float z2 = swTri(x * f * 2.6 - t * 0.9) * 0.42;
        float z3 = swTri(x * f * 4.9 + t * 0.45) * 0.22;
        float tri = z1 + z2 + z3 + jit * 0.10;
        float shaped = abs(fract(tri * 0.5 + 0.5) * 2.0 - 1.0)
                     * 2.0 - 1.0;
        raw = mix(tri, shaped, 0.55);
    } else if (u_bend < 2.5) {
        // STEPPED: quantized staircase of the harmonic sines
        raw = floor((s1 + s2 + s3) * 4.5) / 4.5 + jit * 0.04;
    } else {
        // SQUARE: clipped flats
        raw = clamp((s1 + s2 + s3) * 3.2, -1.0, 1.0);
    }
    return raw * lv;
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

// ---- waveform dynamic re-expansion (all line looks) ----
// Same problem as SPECTRUM: AGC pins band levels in the upper range,
// and the tanh cap then flattens everything to the same max
// displacement. Square-ish curve restores visible variation between
// loud and quiet passages while 2.0 (the clamp ceiling) still maps
// just past the cap limit so peaks remain full-scale.
float swVis(float lv) {
    return 0.38 * pow(clamp(lv * 0.5, 0.0, 1.0), 2.2);
}

// ---- DRIFT (T) per-line parameters (screen line 0 = top .. 4 =
// bottom). Rates in Hz (very slow); amplitudes as fraction of the
// line's free y range — bass (bottom) sweeps widest, highs tightest.
const float DRIFT_RATES[5] = float[5](
    0.043, 0.061, 0.037, 0.089, 0.026);
const float DRIFT_AMPS[5] = float[5](
    0.14, 0.18, 0.10, 0.24, 0.30);
const float DRIFT_PHASES[5] = float[5](
    0.0, 2.09, 4.19, 1.31, 3.77);   // prime-ish phase spread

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
                    + swWave(waveX, swVis(bands[b]), fb, t,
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
            float vis = swVis(bands[b]);
            float y = -0.40 + fb * 0.20
                    + swWave(waveX, vis, fb, t,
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
            float vis = swVis(bands[b]);
            float y = -0.36 + fb * 0.18
                    + swWave(waveX, vis, fb, t,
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
    else if (u_look < 3.5) {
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
    // ---- LOOK 4: OSCILLOSCOPE — stereo-driven sharp CRT traces ----
    // Five band lines; top two lean on LEFT channel, bottom two on
    // RIGHT; center line slides with balance; lanes bunch with
    // loudness. Thin, hard-edged traces, no aura.
    else {
        // per-channel RMS, scaled into the band-level range
        float lr = clamp(u_lrm * 3.6 * SW_GAIN, 0.0, 2.0);
        float rr = clamp(u_rrm * 3.6 * SW_GAIN, 0.0, 2.0);
        float tot = lr + rr;
        // dominance: +1 = fully left, -1 = fully right
        float dom = (tot > 0.01) ? clamp((lr - rr) / tot, -1.0, 1.0)
                                 : 0.0;
        float lrC = swCap(lr);
        float rrC = swCap(rr);

        // lane geometry: two grouped pairs pulled toward center so
        // even fully-displaced outer lines stay on screen.
        //   fi 0,1: +PAIR_GAP .. +2*PAIR_GAP above center
        //   fi   2: on the balance line (center)
        //   fi 3,4: -PAIR_GAP .. -2*PAIR_GAP below center
        const float PAIR_GAP = 0.10;   // gap INSIDE a pair (UV)
        const float GROUP_GAP = 0.22;  // gap BETWEEN the two pairs
        float spread = 1.0 - 0.45 * clamp(energy, 0.0, 1.0);
        const float CENTER_SHIFT = 0.30;   // max balance-line slide (UV)

        // shared mono-CRT color (single pick; graded by intensity)
        vec3 monoC = swPal(0.05);
        float driftY = 0.0;   // per-line drift offset (T)

        for (int i = 0; i < 5; i++) {
            float fi = float(i);
            // frequency mapping: TOP of screen = HIGH band, BOTTOM =
            // LOW band. Bands arrive 0=low .. 4=high, so line i reads
            // the reversed band index (4 - i).
            float bi = 4.0 - fi;
            int ib = 4 - i;
            float laneT = fi * 0.25;             // 0 top .. 1 bottom
            // per-line channel weighting (see header)
            float w = clamp(0.5 + dom * (1.0 - 2.0 * laneT), 0.0, 1.0);
            // band amplitude x channel presence on this line
            float lv = bandsCapped[ib] * w;
            // dynamics-restored visual amplitude (displacement only;
            // brightness keeps using lv)
            float vis = swVis(bands[ib]) * w;

            float sgn = (fi <= 1.5) ? 1.0 : (fi >= 3.5 ? -1.0 : 0.0);
            float step2 = ((i == 0) || (i == 3)) ? 2.0 : 1.0;
            float yBase = sgn * (GROUP_GAP * spread
                                 + PAIR_GAP * spread * step2);
            // balance line (center, i == 2) slides toward live side,
            // clamped so it can never jump past the outer pair
            if (i == 2) {
                yBase = clamp(dom * CENTER_SHIFT,
                              -(GROUP_GAP * spread + PAIR_GAP * spread),
                              GROUP_GAP * spread + PAIR_GAP * spread);
            }

            // DRIFT (T): slow unique y wander per line — prime-phase
            // offsets and per-line rates/amplitudes (defined as consts
            // above) so lines never sync; the bass line's band is the
            // widest, letting it slowly sweep the whole bottom range.
            if (u_drift > 0.01) {
                float amt = (u_drift < 1.5) ? 0.55 : 1.0; // SHALLOW/WIDE
                // multitone wander: two incommensurate sines per line
                driftY = DRIFT_AMPS[i] * amt * (
                    sin(t * DRIFT_RATES[i] * 6.2831 + DRIFT_PHASES[i])
                    + 0.35 * sin(t * DRIFT_RATES[i] * 6.2831 * 2.71
                                 + DRIFT_PHASES[i] * 1.7)) * 0.74;
                yBase += driftY;
            }

            // wave displacement 0.55, but lanes already end at
            // 2*(PAIR+GROUP)=0.64 — shrink amplitude with lane distance
            float room = 1.0 - (abs(yBase) / 0.64) * 0.45;
            float y = yBase + swScope(waveX, vis, bi, t) * 0.55
                    * clamp(room, 0.45, 1.0);

            float d = abs(uv.y - y);

            // sharp trace: thin hard edge, brightness follows level
            float line = smoothstep(0.0075, 0.0015, d);
            vec3 lc = monoC;
            if (!swMonoPal()) {
                lc = swPal(bi * 0.2 + 0.05);
            }
            // center/balance line slightly brighter so it reads
            float boostI = (i == 2) ? 1.25 : 1.0;
            lc = swFill(lc * (0.30 + 1.3 * lv) * boostI * glow,
                        bi * 0.2 + 0.05, lv, v_uv, t);
            col += lc * line;
            // faint tight halo keeps faint traces visible on black
            float halo = exp(-d * 60.0) * 0.06 * lv * glow;
            col += (lc * halo) / (1.0 + lc * halo);
        }
    }

    // ---- ECHO (R): beat-triggered BURST. Instead of a lingering
    // trail, the afterimage is pushed outward from the lines: each
    // frame samples the previous frame displaced along the away-from-
    // line normal (negated brightness-gradient direction... the
    // gradient points INTO the line, so sampling along +grad walks
    // back toward the line core, and the feedback ring propagates
    // outward). Displacement grows as the beat decays; strength is
    // beat-gated so bursts fire on hits and die quickly after.
    if (u_echo > 0.001) {
        vec2 px = 1.0 / u_res;
        vec3 prev = max(texture(u_prev, v_uv), 0.0).rgb;
        float lum = dot(prev, vec3(0.299, 0.587, 0.114));
        float lx1 = dot(max(texture(u_prev, v_uv + vec2(px.x, 0.0)),
                            0.0).rgb, vec3(0.299, 0.587, 0.114));
        float lx0 = dot(max(texture(u_prev, v_uv - vec2(px.x, 0.0)),
                            0.0).rgb, vec3(0.299, 0.587, 0.114));
        float ly1 = dot(max(texture(u_prev, v_uv + vec2(0.0, px.y)),
                            0.0).rgb, vec3(0.299, 0.587, 0.114));
        float ly0 = dot(max(texture(u_prev, v_uv - vec2(0.0, px.y)),
                            0.0).rgb, vec3(0.299, 0.587, 0.114));
        vec2 grad = vec2(lx1 - lx0, ly1 - ly0);
        // outward displacement: starts tight at the hit, expands as
        // the beat envelope falls — the ring visibly leaves the line
        float disp = 0.006 + (1.0 - u_beat) * 0.045;
        vec3 burst = max(texture(u_prev, v_uv
                                 + normalize(grad + 1e-5) * disp),
                         0.0).rgb;
        // beat-gated strength: bright on the hit, fast fade after
        float strength = u_echo * (0.30 + 0.85 * u_beat);
        vec3 echo = burst * strength - 0.015;
        col = max(col, echo);
    }

    // ---- COLOR SHIFT (moved into ECHO/RESP as SHIFT variants) ----
    if (u_shift > 0.01) {
        float rot = u_shift * 0.12
                  * (energy * sin(t * 0.5) + snare * 0.5);
        col = swHueRot(rot) * col;
    }

    // (BLOOM retired: slot 3 is now ECHO — fading frame afterimage.)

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
    needs_feedback = True
    FRAG_SRC = FRAG_SRC

    def __init__(self):
        super().__init__()
        self.pal = 0.0               # palette family index (W)
        self.pal_seed = random.random()
        self.echo_s = 0.0            # smoothed echo decay

    # ---- action: next palette FAMILY, with a fresh random pick ----
    def action_palette(self, app):
        self.pal = (self.pal + 1.0) % PAL_COUNT
        self.pal_seed = random.random()

    def action_slot_label(self, slot):
        if slot == 1:
            return "PALETTE: %s" % PALETTE_NAMES[
                int(round(self.pal)) % len(PALETTE_NAMES)]
        return "-"

    def update_cpu(self, app, vals, dt, now):
        # frame-rate-corrected echo decay, slewed so toggling the
        # mode fades gracefully instead of snapping. Modes: 0 OFF,
        # 1 SOFT, 2 HARD, 3 SHIFT (no burst), 4 SOFT+SHIFT,
        # 5 HARD+SHIFT — burst strength derives from the burst decay
        # value alone (SHIFT adds palette rotation, bound separately).
        mode = int(round(app.mode_value(3)))
        mode = min(max(mode, 0), 5)
        base = ECHO_DECAY[mode]
        target = min(max(base, 0.0), 0.99)
        self.echo_s += (target - self.echo_s) * min(1.0, dt * 8.0)

    def bind_uniforms(self, prog, app, vals, data, now):
        super().bind_uniforms(prog, app, vals, data, now)
        app.ping.color_attachments[0].use(0)
        self._set(prog, "u_prev", 0)
        self._set(prog, "u_look", app.mode_value(0))
        self._set(prog, "u_fill", app.mode_value(2))
        self._set(prog, "u_bloom", 0.0)   # retired (slot 3 = ECHO now)
        # slot 3 (R) ECHO: burst strength from decay state; color
        # shift folded in — SHIFT variants (3..5) rotate the palette
        self._set(prog, "u_shift",
                  (app.mode_value(3) >= 3.0) * 0.4)
        self._set(prog, "u_drift", app.mode_value(4))
        self._set(prog, "u_bend", app.mode_value(5))
        self._set(prog, "u_pal", self.pal)
        self._set(prog, "u_palSeed", self.pal_seed)
        self._set(prog, "u_echo", self.echo_s)
        # appended stereo signals (scalar form — this moderngl build
        # rejects array-form uploads of extras)
        self._set(prog, "u_lrm",
                  float(getattr(app, "stereo_l", 0.0) or 0.0))
        self._set(prog, "u_rrm",
                  float(getattr(app, "stereo_r", 0.0) or 0.0))
        self._set(prog, "u_bal",
                  float(getattr(app, "audio_balance", 0.0) or 0.0))
