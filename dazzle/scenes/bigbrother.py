# dazzle/scenes/bigbrother.py
# BIG BROTHER — a watching eye through a feedback buffer, nine looks.
# The pupil tracks a CPU-computed ENERGY value (fast attack, musical
# release) mixing all five audio bands. W rolls a random COLOR SCHEME:
# solid, radial gradient, or angular gradient, with a fresh hue,
# applied to every look (CHROMA-SPLIT, ANGRY SUN and FLUID ORB keep
# their own palettes / use scheme colors only where noted).
#
# FLASH SAFETY: the raw beat is never used directly. The CPU smooths
# it into a slow envelope (u_beatenv: attack dt*10, release dt*3) and
# every flare term derives from beat_env^2 with modest coefficients.
# The final frame is tonemapped with a soft knee and clamped to 0.78 —
# it can never flash to white.
#
# CONTROLS:
#   Q LOOK      — REFLECTIVE / SUN DISC / RIM-FIRE / PRISM SHATTER /
#                 HAL-9000 / PHOSPHOR-SCOPE / CHROMA-SPLIT / ANGRY SUN /
#                 FLUID ORB
#   W           — action: RECOLOR — cycle SOLID <-> GRADIENT color
#                 mode, choosing randomly within the target mode
#                 (radial or angular), with a fresh hue, applied to
#                 every look
#   E INTENSITY — DIM / NORMAL / BRIGHT / SEARING
#   R REACT     — FLAT / SUBTLE / LIVE / PUNCHY (scales energy response)
#   T GAZE      — CENTER / DRIFT / FOLLOW-RHYTHM (HAL + CHROMA lock center)
#   Y RINGS     — number of rings / rays / shards / flares: 2 / 4 / 6
#
# NOTE: OPTS is index-aligned to the MODE_KEYS letters (Q=0 W=1 E=2
# R=3 T=4 Y=5). W is claimed by ACTIONS (an action, not a cycling
# mode), so slot 1 is a placeholder that is never cycled — but its
# label is shown in the HUD as "(W) RECOLOR".
import math
import random
import time

import pyglet
from pyglet.window import key as K

from .base import Scene, COMMON_GLSL

OPTS = [
    {"name": "LOOK",
     "labels": ["REFLECTIVE", "SUN DISC", "RIM-FIRE", "PRISM SHATTER",
                "HAL-9000", "PHOSPHOR-SCOPE", "CHROMA-SPLIT", "ANGRY SUN",
                "FLUID ORB"],
     "values": [0.0, 1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0]},  # slot 0 (Q)
    {"name": "RECOLOR",                                    # slot 1 (W = action)
     "labels": ["RECOLOR"],
     "values": [0.0]},
    {"name": "INTENSITY",
     "labels": ["DIM", "NORMAL", "BRIGHT", "SEARING"],
     "values": [0.16, 0.24, 0.34, 0.44]},                    # slot 2 (E)
    {"name": "REACT", "labels": ["FLAT", "SUBTLE", "LIVE", "PUNCHY"],
     "values": [0.1, 0.23, .46, .58]},                      # slot 3 (R)
    {"name": "GAZE", "labels": ["CENTER", "DRIFT", "FOLLOW-RHYTHM"],
     "values": [0.0, 1.0, 2.0]},                           # slot 4 (T)
    {"name": "RINGS", "labels": ["2", "4", "6"],
     "values": [2.0, 4.0, 6.0]},                           # slot 5 (Y)
]

# ACTIONS keys must be pyglet key SYMBOLS (ints), not names — input.py
# checks `symbol in scene_obj.ACTIONS` against the raw pressed key.
ACTIONS = {K.W: "action_recolor"}

FRAG_SRC = """
#version 330
uniform vec2  u_res;
uniform float u_time;
uniform float u_beat;
uniform float u_beatenv;  // CPU-smoothed beat envelope, flash-safe
uniform float u_rms;
uniform float u_dt;
uniform float u_seed;
uniform float u_s[4];
uniform float u_ch[5];    // live frequency-band levels 0..1
uniform float u_amt[5];
uniform float u_opt[8];
uniform float u_energy;   // CPU-smoothed all-band energy, 0..~1.5
uniform vec2  u_gaze;
uniform vec2  u_gaze_prev;
uniform float u_hue;      // scheme base hue
uniform float u_scheme;   // 0 = solid, 1 = radial gradient, 2 = angular
uniform float u_intensity;
uniform float u_react;
uniform float u_rings;
uniform float u_look;
uniform sampler2D u_prev;
in  vec2 v_uv;
out vec4 frag;
""" + COMMON_GLSL + """

// ---- color scheme: every element pulls its color through here ----
vec3 schemeColor(float off, float r, float ang, float shift) {
    float h;
    if (u_scheme < 0.5) {
        h = u_hue + off;                            // solid family
    } else if (u_scheme < 1.5) {
        h = u_hue + r * 0.55 + off;                 // radial gradient
    } else {
        h = u_hue + ang * 0.25 + off;               // angular gradient
    }
    return hsv(fract(h + shift), 0.75, 1.0);
}

// fire palette: deep red -> orange -> yellow-white
vec3 fireColor(float t) {
    float h = mix(0.995, 0.11, clamp(t, 0.0, 1.0));
    float s = mix(1.0, 0.35, clamp(t * t, 0.0, 1.0));
    return hsv(fract(h), s, 1.0);
}

// raw band level k — softened gain, capped, flash-safe
float bandLevel(int k, float react) {
    float b = u_ch[int(mod(float(k), 5.0))] * u_amt[int(mod(float(k), 5.0))];
    return clamp(b * (0.6 + 1.0 * react), 0.0, 1.6);
}

// cheap layered-sine turbulence (no noise textures needed)
float turbulence(vec2 p, float t) {
    float n = 0.0;
    n += sin(p.x * 21.0 + t * 1.7 + sin(p.y * 17.0 - t * 1.1)) * 0.5;
    n += sin(p.y * 33.0 - t * 2.3 + sin(p.x * 27.0 + t * 1.9)) * 0.3;
    n += sin((p.x + p.y) * 47.0 + t * 3.1) * 0.2;
    return n;                                       // ~ -1 .. 1
}

// ridged variant: sharp crests, good for flame tongues
float ridge(vec2 p, float t) {
    float n = 1.0 - abs(turbulence(p, t));
    return n * n;
}

// ---------- LOOK 0: REFLECTIVE (feedback phosphor eye) ----------
vec3 lookReflective(vec2 uv, float energy, float pupilR, float flare) {
    vec3 prev = texture(u_prev, v_uv).rgb;
    vec2 back = uv * 1.006;
    vec3 old = texture(u_prev, back + 0.5).rgb;
    vec3 kept = min(prev, old) * 0.955;

    float p = fract(u_time * 0.01);
    vec3 rotated = vec3(old.b * (1.0 - p) + old.r * p,
                        old.r * (1.0 - p) + old.g * p,
                        old.g * (1.0 - p) + old.b * p);
    kept = mix(kept, rotated, 0.4);

    vec2 ep = uv - u_gaze;
    float r = length(ep);
    float ang = atan(ep.y, ep.x);

    float treb = bandLevel(4, u_react);

    float rim = exp(-abs(r - pupilR) * 46.0)
              * (0.10 + 0.7 * energy + 0.35 * flare);
    vec3 ink = schemeColor(0.0, r, ang, energy * 0.25 + treb * 0.2)
             * rim * u_intensity;

    vec3 rings = vec3(0.0);
    int nr = int(u_rings);
    for (int k = 0; k < 6; k++) {
        if (k >= nr) break;
        float fk = float(k);
        float b = bandLevel(k, u_react);
        float phase = fract(u_time * (0.06 + 0.02 * fk));
        float base = pupilR + 0.10 + fk * 0.11 + phase * 0.12;
        float ringGain = 0.10 + 0.35 * u_react;
        if (mod(fk, 2.0) < 0.5) {
            float rr = base + b * 0.12 + flare * 0.05 + energy * 0.03;
            float ring = exp(-abs(r - rr) * 40.0)
                       * (1.0 - phase) * ringGain
                       * (0.4 + b * 1.0 + energy * 0.6 + flare * 0.9);
            rings += schemeColor(0.08 + fk * 0.05, r, ang, 0.0)
                   * ring * u_intensity;
        } else {
            float ring = exp(-abs(r - base) * 28.0)
                       * (1.0 - phase) * ringGain
                       * (0.3 + b * 1.7 + energy * 0.8 + flare * 1.0);
            vec3 rc = schemeColor(0.08 + fk * 0.05, r, ang,
                                  b * 0.35 + energy * 0.15);
            rings += rc * ring * u_intensity;
        }
    }

    float skirt = exp(-r * 5.0)
                * (0.03 + 0.24 * energy) * u_intensity;
    vec3 amb = schemeColor(0.5, r, ang, 0.0) * skirt;

    vec3 raw = kept + ink + rings + amb;
    vec3 col = raw / (1.0 + raw * 0.75);
    float pupil = smoothstep(pupilR, pupilR - 0.006, r);
    col = mix(col, vec3(0.004), pupil);
    return col;
}

// ---------- LOOK 1: SUN DISC (slow-breathing giant star) ----------
vec3 lookSunDisc(vec2 uv, float energy, float pupilR, float flare) {
    vec2 ep = uv - u_gaze;
    float r = length(ep);

    float bass = bandLevel(0, u_react);

    float breathe = 0.04 * sin(u_time * 0.5) * (0.5 + energy);
    float surfR = pupilR * (3.2 + 0.6 * energy) + breathe * pupilR;

    float t = u_time * 0.30 + u_seed;
    float turb = turbulence(ep * (2.2 + 0.8 * energy), t) * 0.7
               + turbulence(ep * 5.5, t * 1.7) * 0.3;
    float gran = 1.0 + 0.20 * turb * (0.5 + 0.5 * bass + energy * 0.4);

    float disc = smoothstep(surfR, surfR * 0.55, r);
    float limb = smoothstep(surfR, surfR * 0.75, r);
    float temp = clamp(0.45 + 0.25 * energy + 0.30 * turb
                       - 0.35 * (1.0 - limb), 0.0, 1.0);
    vec3 col = fireColor(temp) * disc * gran
             * (0.30 + 0.45 * energy) * u_intensity;

    float prom = exp(-abs(r - surfR * 1.06) * 18.0)
               * (0.5 + 0.5 * turb)
               * (0.10 + 0.30 * energy + 0.2 * flare) * u_intensity;
    col += fireColor(0.55) * prom;

    float corona = exp(-r * (2.6 - 0.5 * energy))
                 * (0.04 + 0.10 * energy) * u_intensity;
    col += fireColor(0.35) * corona;

    col = col / (1.0 + col * 0.8);
    return col;
}

// ---------- LOOK 2: RIM-FIRE (flares erupting around the rim) ----------
vec3 lookRimFire(vec2 uv, float energy, float pupilR, float flare) {
    vec2 ep = uv - u_gaze;
    float r = length(ep);
    float a = atan(ep.y, ep.x);

    float treb = bandLevel(4, u_react);

    float surfR = pupilR * (1.5 + 0.3 * energy);
    float body = smoothstep(surfR, surfR - 0.01, r);
    float rim = exp(-abs(r - surfR) * 30.0)
              * (0.15 + 0.6 * energy + 0.3 * flare);
    vec3 col = fireColor(0.25) * body * 0.35 * u_intensity
             + fireColor(0.65) * rim * u_intensity;

    int nf = int(u_rings) * 3 + 3;
    vec3 flares = vec3(0.0);
    for (int k = 0; k < 21; k++) {
        if (k >= nf) break;
        float fk = float(k);
        float band = bandLevel(int(mod(fk, 5.0)), u_react);
        float fa = fk * 6.2831853 / float(nf)
                 + u_time * 0.10 + u_hue * 6.2831853;
        vec2 dir = vec2(cos(fa), sin(fa));
        float along = dot(ep, dir) - surfR;
        float side = abs(dot(ep, vec2(-dir.y, dir.x)));
        float len = 0.05 + 0.16 * energy + 0.20 * band + 0.08 * flare;
        float tongue = exp(-max(along, 0.0) / len)
                     * exp(-side * (30.0 - 10.0 * band))
                     * step(-0.01, along)
                     * (0.10 + 0.45 * energy + 0.5 * band + 0.25 * flare)
                     * u_intensity;
        flares += fireColor(0.55 + 0.25 * band * 0.5 + treb * 0.1) * tongue;
    }
    col += flares;

    float glow = exp(-r * (2.4 - 0.5 * energy)) * (0.04 + 0.08 * energy);
    col += fireColor(0.35) * glow * u_intensity;

    col = col / (1.0 + col * 0.8);
    return col;
}

// ---------- LOOK 3: PRISM SHATTER (eye broken into orbiting shards) ---
vec3 lookPrism(vec2 uv, float energy, float pupilR, float flare) {
    vec2 ep = uv - u_gaze;
    float r = length(ep);
    float a = atan(ep.y, ep.x);

    float mid = bandLevel(2, u_react);
    float treb = bandLevel(4, u_react);

    int ns = int(u_rings) * 3 + 4;
    float spin = u_time * (0.15 + 0.45 * mid + 0.2 * energy)
               + u_hue * 6.2831853;
    float seg = 6.2831853 / float(ns);
    float fa = mod(a + spin, seg) - seg * 0.5;
    float shard = smoothstep(seg * 0.5, seg * 0.25, abs(fa));

    vec3 col = vec3(0.0);
    for (int k = 0; k < 5; k++) {
        float fk = float(k);
        float band = bandLevel(k, u_react);
        float jit = 0.01 * sin(u_time * (2.0 + fk) + fk * 7.0)
                  * (0.3 + treb);
        float rr = pupilR * (1.4 + fk * 0.9) + band * 0.10 + energy * 0.02 + jit;
        float ring = exp(-abs(r - rr) * 34.0)
                   * (0.12 + 0.5 * band + 0.25 * energy + 0.2 * flare)
                   * u_intensity;
        vec3 tint = schemeColor(0.06 * fk + fa * 0.15, r, a,
                                band * 0.3 + energy * 0.1);
        col += tint * ring * shard;
    }

    float pupil = smoothstep(pupilR, pupilR - 0.008, r);
    col = mix(col, vec3(0.006), pupil);
    float glint = exp(-length(ep - vec2(0.02, 0.02)) * 60.0)
                * (0.2 + 0.5 * treb) * u_intensity;
    col += vec3(glint) * (1.0 - pupil);

    float edge = exp(-abs(r - pupilR * 2.2) * 40.0) * shard;
    col += vec3(edge * 0.5, edge * 0.25, edge * 0.6)
         * (0.15 + 0.35 * energy) * u_intensity;

    col = col / (1.0 + col * 0.75);
    return col;
}

// ---------- LOOK 4: HAL-9000 — maximum audio coupling ----------
vec3 lookHal(vec2 uv, float energy, float flare) {
    float r = length(uv);
    float ang = atan(uv.y, uv.x);

    float bass = bandLevel(0, u_react);
    float hear = clamp(u_rms * 2.5, 0.0, 1.5);

    float dotR = 0.018 * (1.0 + 1.8 * energy + 0.6 * flare + 0.3 * bass);
    float body = smoothstep(dotR, dotR - 0.004, r);

    vec3 layers = vec3(0.0);
    for (int k = 0; k < 5; k++) {
        float b = bandLevel(k, u_react);
        if (b < 0.03) continue;
        float rr = dotR + 0.035 + float(k) * 0.045 + b * 0.14;
        float g = exp(-abs(r - rr) * 34.0)
                * b * (0.4 + 0.9 * b) * u_intensity;
        layers += schemeColor(0.07 * float(k), r, ang, 0.0) * g;
    }

    float glow = exp(-r * (6.0 - 3.2 * energy - 1.5 * bass - 1.0 * flare))
               * (0.04 + 0.45 * energy + 0.10 * hear + 0.25 * flare)
               * u_intensity;

    vec3 col = schemeColor(0.0, r, ang, 0.0) * glow * 4.0;
    col = col / (1.0 + col * 0.7);
    col += layers;
    col += schemeColor(0.0, r, ang, 0.0) * body * u_intensity * 0.9;

    col += vec3(0.010, 0.016, 0.020) * exp(-r * 1.2) * u_intensity;
    return col;
}

// ---------- LOOK 5: PHOSPHOR-SCOPE (CRT oscilloscope eye) ----------
vec3 lookPhosphor(vec2 uv, float energy, float pupilR, float flare) {
    vec3 prev = texture(u_prev, v_uv).rgb;
    vec2 back = uv * 1.003;
    vec3 old = texture(u_prev, back + 0.5).rgb;
    vec3 keptRaw = min(prev, old) * 0.985;
    vec3 kept = min(keptRaw, vec3(0.55));

    vec2 ep = uv - u_gaze;
    float r = length(ep);
    float a = atan(ep.y, ep.x);

    float bass = bandLevel(0, u_react);
    float mid = bandLevel(2, u_react);
    float treb = bandLevel(4, u_react);

    float wave = sin(a * 3.0 + u_time * 1.3) * 0.35
               + sin(a * 7.0 - u_time * 2.1) * 0.25
               + sin(a * 13.0 + u_time * 0.7) * 0.15;
    float amp = 0.010 + 0.030 * bass + 0.020 * mid + 0.012 * treb;
    float irisR = pupilR * 2.4 + wave * amp + energy * 0.015;
    float trace = exp(-abs(r - irisR) * 120.0)
                * (0.35 + 0.9 * energy + 0.3 * flare) * u_intensity;
    vec3 green = vec3(0.25, 1.0, 0.45);
    vec3 col = kept * green;
    col += green * trace * 0.55;
    col += green * trace * trace * 0.6;

    float scan = 0.94 + 0.06 * sin(v_uv.y * u_res.y * 3.14159);
    col *= scan;

    float ph = fract(u_time * 0.07);
    float sweep = exp(-abs(v_uv.y - ph) * 180.0) * 0.10 * u_intensity;
    col += green * sweep;

    col += vec3(0.02, 0.06, 0.03) * exp(-r * 2.5) * u_intensity;

    float face = smoothstep(0.55, 0.45, r);
    col *= face;

    col = col / (1.0 + col * 0.8);
    return col;
}

// ---------- LOOK 6: CHROMA-SPLIT (white core splitting into RGB) ------
vec3 lookChroma(vec2 uv, float energy, float pupilR, float flare) {
    float r = length(uv);

    float mid = bandLevel(2, u_react);
    float treb = bandLevel(4, u_react);

    float caDir = u_time * 0.20 + u_seed;
    vec2 axis = vec2(cos(caDir), sin(caDir));
    float sep = pupilR * (0.4 + 1.4 * energy + 0.8 * mid + 0.5 * treb
                          + 0.3 * flare);

    float coreR = pupilR * (0.8 + 0.5 * energy);
    float amp = (0.30 + 0.5 * energy + 0.2 * flare) * u_intensity;

    float caR = exp(-dot(uv - axis * sep, uv - axis * sep)
                    / (coreR * coreR));
    float caG = exp(-dot(uv, uv) / (coreR * coreR));
    float caB = exp(-dot(uv + axis * sep, uv + axis * sep)
                    / (coreR * coreR));

    vec3 col = vec3(caR * amp, caG * amp * 1.05, caB * amp);

    vec2 axis2 = vec2(cos(caDir + 2.094), sin(caDir + 2.094));
    float sep2 = sep * 0.5;
    float d2R = exp(-dot(uv + axis2 * sep2, uv + axis2 * sep2)
                    / (coreR * coreR * 0.5));
    float d2B = exp(-dot(uv - axis2 * sep2, uv - axis2 * sep2)
                    / (coreR * coreR * 0.5));
    col += vec3(d2R * amp * 0.30, 0.0, d2B * amp * 0.30);

    float kern = exp(-dot(uv, uv) / (coreR * coreR * 0.12));
    col += vec3(kern) * (0.25 + 0.35 * energy) * u_intensity;

    float ang = atan(uv.y, uv.x);
    col += schemeColor(0.0, r, ang, 0.0)
         * exp(-r * 4.0) * 0.05 * u_intensity;

    col = col / (1.0 + col * 0.85);
    return col;
}

// ---------- LOOK 7: ANGRY SUN — threshold-poster fire silhouette ------
// A solid BLAZING sun whose silhouette is jagged flame points: ~12
// irregular flame lobes with sharp triangular tips and concave
// valleys, like the sun drawn with the threshold setting on. The body
// fills to a flat white-hot plateau; the background stays black.
// Band energy stretches the points unevenly, the smoothed beat makes
// the whole silhouette lurch wider, and the lobes slowly rotate.
vec3 lookAngrySun(vec2 uv, float energy, float pupilR, float flare) {
    vec2 ep = uv - u_gaze;
    float r = length(ep);
    float a = atan(ep.y, ep.x);

    float bass = bandLevel(0, u_react);
    float mid = bandLevel(2, u_react);
    float treb = bandLevel(4, u_react);

    // anger drives everything: silhouette savagery + heat
    float anger = clamp(0.35 + energy * 0.8 + flare * 0.7, 0.0, 1.8);

    // slow rotation of the whole silhouette (drift, not strobe)
    float rot = a - u_time * 0.15 - u_seed * 0.7;

    // ---- silhouette: irregular flame points around the disc ----
    // twelve lobes; each has its own pseudo-random base length from
    // its index + seed, modulated live by its own audio band.
    float edgeR = 0.0;
    float wSum = 0.0;
    for (int k = 0; k < 12; k++) {
        float fk = float(k);
        // hash-ish per-lobe variation, stable for the session
        float h = fract(sin((fk + 1.0) * 12.9898 + u_seed * 7.77) * 43758.5453);
        float lobeA = fk * 6.2831853 / 12.0;
        // angular proximity to this lobe's center: pointed tip profile
        float d = abs(mod(rot - lobeA + 3.14159265, 6.2831853) - 3.14159265);
        float tip = max(1.0 - d * 12.0 / 3.14159265, 0.0);   // sharp triangle
        tip = tip * tip * (3.0 - 2.0 * tip);                  // smooth the tip
        // valleys between lobes dip below the disc radius
        float valley = 0.35 + 0.65 * (1.0 - tip);
        float baseLen = 0.55 + 0.75 * h;                      // irregularity
        float band = bandLevel(int(mod(fk, 5.0)), u_react);
        float lobeLen = baseLen * (0.7 + 0.7 * anger + 0.55 * band + 0.30 * flare);
        edgeR += tip * lobeLen + valley * (1.0 - tip);
        wSum += tip + (1.0 - tip);
    }
    edgeR /= wSum;

    // final silhouette radius in absolute units
    float surfR = pupilR * (1.5 + 0.25 * energy)
                + edgeR * pupilR * (1.1 + 0.9 * anger);

    // ---- blazing body: flat white-hot plateau with a soft edge ----
    float body = 1.0 - smoothstep(surfR * 0.92, surfR, r);
    float hot = body * (2.6 + 1.2 * anger);              // deep into tonemap
    vec3 col = fireColor(0.92) * hot * u_intensity;

    // faint inner structure: subtle darker mottling so it isn't dead flat
    float t = u_time * 0.6 + u_seed;
    float mottle = turbulence(ep * 6.0, t) * 0.5
                 + turbulence(ep * 13.0, t * 1.4) * 0.5;
    col *= 1.0 - 0.10 * max(mottle, 0.0) * body;

    // tips run hottest: white tongue cores just past the edge
    float tipGlow = exp(-max(r - surfR, 0.0) * 55.0)
                  * body * (0.4 + 0.6 * anger);
    col += vec3(1.0, 0.98, 0.90) * tipGlow * 0.5 * u_intensity;

    // tight orange rim just outside the silhouette (thin, not glowy)
    float rim = exp(-abs(r - surfR) * 90.0)
              * (0.20 + 0.35 * anger) * u_intensity;
    col += fireColor(0.65) * rim * 0.5;

    // very restrained ambient heat — the poster look keeps space black
    float halo = exp(-r * (3.4 - 0.6 * anger))
               * (0.03 + 0.05 * anger) * u_intensity;
    col += fireColor(0.30) * halo;

    col = col / (1.0 + col * 0.6);

    // faint warm floor in the void
    col += fireColor(0.15) * 0.008 * u_intensity * exp(-r * 2.0);
    return col;
}

// ---------- LOOK 8: FLUID ORB (Diablo potion jar) ----------
// A glass orb filled with liquid: the fill level rises with energy and
// sloshes with the bass, the surface carries a wobbling meniscus,
// bubbles rise through the fluid, colored currents swirl inside, and
// a glass rim catches a moving specular highlight. Uses the scheme
// palette for the liquid so W recolors the potion.
vec3 lookFluidOrb(vec2 uv, float energy, float pupilR, float flare) {
    vec2 ep = uv - u_gaze;
    float r = length(ep);
    float a = atan(ep.y, ep.x);

    float bass = bandLevel(0, u_react);
    float mid = bandLevel(2, u_react);
    float treb = bandLevel(4, u_react);

    // orb geometry: radius breathes gently with energy
    float orbR = pupilR * (3.0 + 0.4 * energy);
    float sphere = smoothstep(orbR, orbR - 0.012, r);

    // fake 3D normal on the sphere front face for shading
    vec3 n = vec3(ep / orbR, sqrt(max(1.0 - dot(ep, ep) / (orbR * orbR), 0.0)));

    // ---- liquid fill: energy raises the level, bass + beat slosh it ----
    float slosh = sin(u_time * 2.2) * 0.25 + sin(u_time * 3.7 + 1.3) * 0.15;
    float waveH = (0.010 + 0.045 * bass + 0.020 * flare)
                * sin(a * 3.0 + u_time * (1.5 + bass))
                * (0.4 + slosh * 0.5)
               + 0.006 * sin(a * 7.0 - u_time * 2.3) * (0.3 + treb);
    float fill = mix(-orbR * 0.85, orbR * 0.55,
                     clamp(0.45 + 0.40 * energy + 0.10 * flare, 0.0, 1.0));
    float surfY = fill + waveH;
    float liquid = smoothstep(surfY + 0.004, surfY - 0.004, ep.y) * sphere;

    // ---- internal swirling currents: domain-warped noise in liquid ----
    float t = u_time * 0.5 + u_seed;
    vec2 fc = ep * (2.8 / orbR);
    vec2 fq = fc + vec2(turbulence(fc * 1.4, t), turbulence(fc * 1.4 + 5.1, t * 1.2))
            * (0.30 + 0.25 * mid);
    float fluid = turbulence(fq, t * 0.8) * 0.6
                + turbulence(fq * 2.3 + 4.2, t * 1.3) * 0.4;

    // liquid color: darker deep, brighter near surface, audio-lit
    float depth = clamp((surfY - ep.y) / (2.0 * orbR), 0.0, 1.0);
    vec3 liqCol = schemeColor(0.0, r, a,
                              fluid * 0.10 + energy * 0.10);
    vec3 col = liqCol
             * (0.18 + 0.30 * (1.0 - depth) + 0.35 * energy + 0.25 * fluid * fluid)
             * u_intensity;

    // meniscus: bright line right at the liquid surface
    float meniscus = exp(-abs(ep.y - surfY) * (90.0 + 60.0 * (1.0 - sphere)))
                   * (0.25 + 0.45 * energy + 0.3 * flare)
                   * sphere * u_intensity;
    col += liqCol * meniscus * 1.6;

    // ---- bubbles: rising, band-driven streams ----
    float bubbles = 0.0;
    for (int k = 0; k < 3; k++) {
        float fk = float(k);
        float speed = 0.25 + 0.15 * fk + 0.2 * bass;
        float bx = sin(fk * 2.7 + u_seed) * 0.35 * orbR;
        float rise = fract(u_time * speed + fk * 0.37);
        float by = mix(surfY, -orbR * 0.9, rise);
        bx += sin(rise * 18.0 + fk * 9.0) * 0.03 * orbR * (0.3 + mid);
        float br = (0.006 + 0.010 * fract(fk * 0.61)) * orbR
                 * (0.7 + 0.5 * treb);
        bubbles += exp(-dot(ep - vec2(bx, by), ep - vec2(bx, by))
                       / (br * br))
                 * step(ep.y, surfY) * sphere
                 * (0.15 + 0.25 * treb) * u_intensity;
    }
    col += liqCol * 2.0 * bubbles;

    // ---- glass shell: fresnel-ish rim, specular ----
    float fres = pow(1.0 - n.z, 2.5);
    float rimBand = smoothstep(orbR * 0.86, orbR * 0.99, r);
    vec3 glass = vec3(0.30, 0.34, 0.40) * fres * rimBand
               * (0.35 + 0.3 * energy) * u_intensity;

    vec3 ldir = normalize(vec3(cos(u_time * 0.4) * 0.6,
                               0.7, sin(u_time * 0.4) * 0.6));
    float spec = pow(max(dot(n, normalize(ldir + vec3(0.0, 0.0, 1.0))), 0.0), 40.0)
               * (0.30 + 0.25 * energy) * u_intensity;
    glass += vec3(spec);

    // caustic: bright spot at the orb bottom where light focuses
    float caustic = exp(-dot(ep - vec2(0.0, -orbR * 0.55),
                             ep - vec2(0.0, -orbR * 0.55))
                         / (orbR * orbR * 0.06))
                  * liquid * (0.10 + 0.20 * energy) * u_intensity;
    col += liqCol * caustic;

    // empty-air part of the orb: faint glassy tint so it reads hollow
    vec3 airPart = vec3(0.05, 0.06, 0.08) * sphere * u_intensity * 0.6;

    col = col * liquid + airPart * (1.0 - liquid) * sphere + glass;

    // pedestal glow under the orb (potion shelf vibe)
    col += schemeColor(0.4, r, a, 0.0)
         * exp(-length(ep - vec2(0.0, -orbR * 1.25)) * 14.0)
         * (0.06 + 0.10 * energy) * u_intensity;

    col = col / (1.0 + col * 0.85);
    return col;
}

void main() {
    vec2 uv = v_uv - 0.5;
    uv.x *= u_res.x / u_res.y;

    // flash-safe flare: smoothed beat envelope, squared, modest gain
    float flare = u_beatenv * u_beatenv * (0.25 + 0.50 * u_react);
    float pupilR = 0.075 * (0.6 + 1.1 * u_energy);

    vec3 col;
    if (u_look < 0.5) {
        col = lookReflective(uv, u_energy, pupilR, flare);
    } else if (u_look < 1.5) {
        col = lookSunDisc(uv, u_energy, pupilR, flare);
    } else if (u_look < 2.5) {
        col = lookRimFire(uv, u_energy, pupilR, flare);
    } else if (u_look < 3.5) {
        col = lookPrism(uv, u_energy, pupilR, flare);
    } else if (u_look < 4.5) {
        col = lookHal(uv, u_energy, flare);
    } else if (u_look < 5.5) {
        col = lookPhosphor(uv, u_energy, pupilR, flare);
    } else if (u_look < 6.5) {
        col = lookChroma(uv, u_energy, pupilR, flare);
    } else if (u_look < 7.5) {
        col = lookAngrySun(uv, u_energy, pupilR, flare);
    } else {
        col = lookFluidOrb(uv, u_energy, pupilR, flare);
    }

    // gentle global beat lift (was 0.18 raw-beat — strobe risk)
    col *= 1.0 + u_beatenv * u_react * 0.07;

    // soft knee then hard clamp well below white: no full-frame flash
    col = col / (1.0 + max(col - vec3(0.45), vec3(0.0)) * 1.4);
    frag = vec4(clamp(col, vec3(0.0), vec3(0.78)), 1.0);
}
"""


class BigBrotherScene(Scene):
    scene_id = "bigbrother"
    display_name = "Big Brother"
    default_params = (0.6, 0.85, 0.5, 0.8)
    OPTS = OPTS
    ACTIONS = ACTIONS
    needs_feedback = True
    FRAG_SRC = FRAG_SRC

    def __init__(self):
        super().__init__()
        self.hue = 0.55              # scheme base hue
        self.scheme = 0.0            # 0 solid / 1 radial / 2 angular
        self.gaze_x = 0.0
        self.gaze_y = 0.0
        self.prev_gx = 0.0
        self.prev_gy = 0.0
        self.energy = 0.0            # smoothed all-band energy 0..~1.5
        self.beat_env = 0.0          # smoothed beat envelope (flash-safe)
        self.recolor_flash = 0.0     # brief W-press feedback pulse
        self._drift_seed = random.uniform(0.0, 100.0)

    # ---- action: cycle SOLID <-> GRADIENT color mode, choosing
    # randomly within the target mode, with a fresh hue ----
    def action_recolor(self, app):
        if self.scheme < 0.5:
            # currently solid -> jump to a random gradient flavor
            self.scheme = float(random.randint(1, 2))
        else:
            # currently gradient -> back to solid
            self.scheme = 0.0
        self.hue = random.random()
        # brief pulse so the press is visible even on silent audio;
        # injected via the beat envelope (already flash-smoothed)
        self.recolor_flash = 1.0

    def update_cpu(self, app, vals, dt, now):
        react = app.mode_value(3)
        gaze_mode = app.mode_value(4)
        look = app.mode_value(0)

        # ---- energy: fast attack, musical release, all five bands ----
        raw = sum(min(v, 1.5) for v in vals) / 5.0
        raw = min(raw * (0.9 + 1.1 * react), 1.5)      # REACT scales UP
        if raw > self.energy:
            self.energy += (raw - self.energy) * min(1.0, dt * 16.0)
        else:
            self.energy += (raw - self.energy) * min(1.0, dt * 4.0)

        # ---- beat envelope: smoothed, never spiky (flash safety) ----
        beat = getattr(app, "last_beat", 0.0)
        if beat > self.beat_env:
            self.beat_env += (beat - self.beat_env) * min(1.0, dt * 10.0)
        else:
            self.beat_env += (beat - self.beat_env) * min(1.0, dt * 3.0)

        # W-recolor feedback: a gentle, slow-decaying bump on the
        # envelope so the recolor is visible immediately (flash-safe).
        if self.recolor_flash > 0.0:
            self.recolor_flash = max(0.0, self.recolor_flash - dt * 2.0)
            if self.beat_env < self.recolor_flash:
                self.beat_env += (self.recolor_flash - self.beat_env) \
                    * min(1.0, dt * 10.0)

        # HAL (4) and CHROMA-SPLIT (6): gaze locked dead center, hue parked
        if 1.5 < look < 2.5 or 3.5 < look < 4.5 or 5.5 < look < 6.5:
            self.prev_gx, self.prev_gy = self.gaze_x, self.gaze_y
            self.gaze_x += (0.0 - self.gaze_x) * min(1.0, dt * 3.0)
            self.gaze_y += (0.0 - self.gaze_y) * min(1.0, dt * 3.0)
            return
        if gaze_mode < 0.5:                     # CENTER
            tx, ty = 0.0, 0.0
        elif gaze_mode < 1.5:                   # DRIFT
            tx = 0.20 * math.sin(now * 0.21 + self._drift_seed)
            ty = 0.14 * math.sin(now * 0.34 + self._drift_seed * 2.0)
        else:                                   # FOLLOW-RHYTHM
            tx = 0.16 * math.sin(now * 2.1) * (0.3 + self.beat_env)
            ty = 0.11 * math.cos(now * 1.7) * (0.3 + self.beat_env)
        ease = min(1.0, dt * (1.2 + 2.0 * (1.0 - min(react, 1.0))))
        self.prev_gx, self.prev_gy = self.gaze_x, self.gaze_y
        self.gaze_x += (tx - self.gaze_x) * ease
        self.gaze_y += (ty - self.gaze_y) * ease

        # hue wanders WITH the energy: loud pushes the wheel, silence parks
        self.hue = (self.hue + dt * (0.004 + 0.05 * self.energy)) % 1.0

    def bind_uniforms(self, prog, app, vals, data, now):
        super().bind_uniforms(prog, app, vals, data, now)
        # feedback source: the app's ping FBO (swapped after render)
        app.ping.color_attachments[0].use(0)
        self._set(prog, "u_prev", 0)
        self._set(prog, "u_dt", min(getattr(app, "last_dt", 1 / 60.0), 0.25))
        self._set(prog, "u_gaze", (self.gaze_x, self.gaze_y))
        self._set(prog, "u_gaze_prev", (self.prev_gx, self.prev_gy))
        self._set(prog, "u_hue", self.hue)
        self._set(prog, "u_scheme", self.scheme)
        self._set(prog, "u_intensity", app.mode_value(2))
        self._set(prog, "u_react", app.mode_value(3))
        self._set(prog, "u_rings", app.mode_value(5))
        self._set(prog, "u_look", app.mode_value(0))
        self._set(prog, "u_energy", self.energy)
        self._set(prog, "u_beatenv", self.beat_env)
