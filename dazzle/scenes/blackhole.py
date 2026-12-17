# pyvis/scenes/blackhole.py
# BLACK HOLE — a cinematic, music-driven gravitational lens.
# The frame is NEVER static: camera sweeps and sways, logarithmic
# spiral arms shear through the disk, filaments rain inward, every
# beat detonates a shockwave ring through the disk, jets erupt on
# strong hits, a hot plasma ring streams around the hole, and the
# photon ring itself ripples and bulges with the music.
#
# PROPORTIONAL DISCS: the accretion disk's inner AND outer radii
# scale with the current shadow radius, so the hole and its discs
# grow and shrink together and the composition stays balanced.
#
# INTENSITY: E PULSE sets brightness; above NORMAL it also pulls the
# shadow tighter while adding jitter — morphing outline, fast twitch,
# arm morphing, camera twitch, jet wobble — in every look.
#
# CONTROLS:
#   Q LOOK      — INFERNAL (golden, Interstellar) / DEVOURER (ruby
#                 close-up) / PHANTOM (teal frame-drag spiral) /
#                 PRECESS (disk tumbles about its Z axis) /
#                 QUASAR (face-on spin + colossal energy jets)
#   W PALETTE   — PLAIN / SINGULARITY / IRIDESCENT; the W key is also
#                 the RECOLOR action: hue shuffle inside the palette
#                 (scenes.md §12: no slot may render "[ - ]")
#   E PULSE     — DIM / NORMAL / BRIGHT / SEARING (brightness; higher
#                 intensity = tighter, twitchier hole in all looks)
#   R ROTATE    — LAZY / STEADY / FRENZIED / RELENTLESS
#   T CAMERA    — LOCKED / DRIFT / ORBIT / WILD
#   Y LENS      — WEAK / NORMAL / STRONG / EXTREME
#
# NOTE: OPTS is index-aligned to the MODE_KEYS letters (Q=0 W=1 E=2
# R=3 T=4 Y=5). W selects the PALETTE; the W key is also the RECOLOR
# action (hue shuffle inside the palette, scenes.md §12).
import math
import random

import pyglet
from pyglet.window import key as K

from .base import Scene, COMMON_GLSL

# --- W PALETTE: value = u_scheme (shader thresholds: <0.5 PLAIN,
# <1.5 SINGULARITY, else IRIDESCENT) ---
PALETTE_LABELS = ["PLAIN", "SINGULARITY", "IRIDESCENT"]
PALETTE_VALUES = [0.0, 1.0, 2.0]
# recolor shuffles the base hue within +/- this window (scenes.md §12)
HUE_SHUFFLE_SPREAD = 0.25

OPTS = [
    {"name": "LOOK",
     "labels": ["INFERNAL", "DEVOURER", "PHANTOM",
                "PRECESS", "QUASAR"],
     "values": [0.0, 1.0, 2.0, 3.0, 4.0]},                 # slot 0 (Q)
    {"name": "PALETTE",
     "labels": PALETTE_LABELS,
     "values": PALETTE_VALUES},                            # slot 1 (W)
    {"name": "PULSE",
     "labels": ["DIM", "NORMAL", "BRIGHT", "SEARING"],
     "values": [0.35, 0.6, 0.9, 1.2]},                     # slot 2 (E)
    {"name": "ROTATE", "labels": ["LAZY", "STEADY", "FRENZIED",
                                  "RELENTLESS"],
     "values": [0.25, 0.55, 1.1, 2.0]},                    # slot 3 (R)
    {"name": "CAMERA", "labels": ["LOCKED", "DRIFT", "ORBIT", "WILD"],
     "values": [0.0, 1.0, 2.0, 3.0]},                      # slot 4 (T)
    {"name": "LENS", "labels": ["WEAK", "NORMAL", "STRONG", "EXTREME"],
     "values": [0.6, 1.0, 1.5, 2.2]},                      # slot 5 (Y)
]

ACTIONS = {K.W: "action_recolor"}

FRAG_SRC = """
#version 330
uniform vec2  u_res;
uniform float u_time;
uniform float u_beat;
uniform float u_rms;
uniform float u_ch[5];
uniform float u_amt[5];
uniform float u_energy;   // CPU-smoothed all-band energy
uniform float u_spin;     // accumulated Keplerian flow phase
uniform float u_yaw;      // camera orbit angle
uniform float u_tilt;     // camera height above the disk plane
uniform float u_prec;     // precession phase (Z-axis tumble)
uniform float u_jet;      // CPU-tracked jet burst energy (beats)
uniform float u_shock[2]; // ages (s) of the last two beat shockwaves
uniform float u_hue;
uniform float u_scheme;
uniform float u_intensity;
uniform float u_react;
uniform float u_lens;
uniform float u_look;     // 0-2 classic looks, 3 PRECESS, 4 QUASAR
in  vec2 v_uv;
out vec4 frag;
""" + COMMON_GLSL + """

// ---- helpers (bh_ prefixed to avoid COMMON_GLSL collisions) ----
float bh_hash(vec2 p) {
    p = fract(p * vec2(234.34, 435.345));
    p += dot(p, p + 34.23);
    return fract(p.x * p.y);
}
float bh_noise(vec2 p) {
    vec2 i = floor(p);
    vec2 f = fract(p);
    f = f * f * (3.0 - 2.0 * f);
    float a = bh_hash(i);
    float b = bh_hash(i + vec2(1.0, 0.0));
    float c = bh_hash(i + vec2(0.0, 1.0));
    float d = bh_hash(i + vec2(1.0, 1.0));
    return mix(mix(a, b, f.x), mix(c, d, f.x), f.y);
}
float bh_fbm(vec2 p) {
    float v = 0.0;
    float amp = 0.5;
    for (int i = 0; i < 4; i++) {
        v += amp * bh_noise(p);
        p = p * 2.03 + vec2(17.3, 9.1);
        amp *= 0.5;
    }
    return v;
}


vec3 bhHueRot(vec3 c, float dh) {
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

// ---- LOOK PALETTES (t: 0 cool outer, 1 white-hot) ----
vec3 bhPalette(float t) {
    vec3 c;
    if (u_look < 0.5) {          // INFERNAL
        c = mix(vec3(0.62, 0.10, 0.01), vec3(1.00, 0.58, 0.10),
                smoothstep(0.0, 0.55, t));
        c = mix(c, vec3(1.00, 0.95, 0.78), smoothstep(0.55, 1.0, t));
    } else if (u_look < 1.5) {   // DEVOURER
        c = mix(vec3(0.42, 0.01, 0.06), vec3(1.00, 0.08, 0.30),
                smoothstep(0.0, 0.6, t));
        c = mix(c, vec3(1.00, 0.88, 0.88), smoothstep(0.62, 1.0, t));
    } else if (u_look < 2.5) {   // PHANTOM
        c = mix(vec3(0.01, 0.30, 0.32), vec3(0.08, 0.95, 0.62),
                smoothstep(0.0, 0.55, t));
        c = mix(c, vec3(0.88, 1.00, 0.92), smoothstep(0.6, 1.0, t));
    } else if (u_look < 3.5) {   // PRECESS — icy platinum/violet
        c = mix(vec3(0.10, 0.06, 0.30), vec3(0.55, 0.65, 1.00),
                smoothstep(0.0, 0.55, t));
        c = mix(c, vec3(1.00, 1.00, 1.00), smoothstep(0.55, 1.0, t));
    } else {                     // QUASAR — electric blue/white
        c = mix(vec3(0.02, 0.10, 0.45), vec3(0.15, 0.55, 1.00),
                smoothstep(0.0, 0.55, t));
        c = mix(c, vec3(0.95, 0.98, 1.00), smoothstep(0.55, 1.0, t));
    }
    return bhHueRot(c, u_hue);
}

vec3 shade(vec3 base, float r, float ang, float hot) {
    if (u_scheme < 0.5) return base;
    if (u_scheme < 1.5) return bhHueRot(base, (r - 0.30) * 0.30);
    return bhHueRot(base, ang * 0.10);
}

float bandLevel(int k, float react) {
    float b = u_ch[int(mod(float(k), 5.0))]
            * u_amt[int(mod(float(k), 5.0))];
    return clamp(b * (0.6 + 1.4 * react), 0.0, 2.0);
}

// ---- ACTIVE STARFIELD: 5 parallax layers + shooting stars ----
vec3 starfield(vec2 sv, float twinkle) {
    vec3 col = vec3(0.0);
    for (int layer = 0; layer < 5; layer++) {
        float fl = float(layer);
        float scale = 6.0 + fl * 5.5;
        vec2 drift = vec2(u_time * (0.004 + fl * 0.003),
                          -u_time * (0.003 + fl * 0.002));
        vec2 g = (sv + drift) * scale;
        vec2 cell = floor(g);
        vec2 f = fract(g);
        float rnd = bh_hash(cell + fl * 71.3);
        if (rnd > 0.972) {
            vec2 spos = vec2(bh_hash(cell + 3.7 + fl),
                             bh_hash(cell + 9.1 + fl));
            float d = length(f - spos);
            float br = pow(max(1.0 - d * 2.4, 0.0), 7.0);
            float tw = 0.45 + 0.55 * sin(u_time
                       * (1.5 + rnd * 6.0) + rnd * 40.0
                       + twinkle * 8.0);
            float mag = (rnd - 0.972) / 0.028;
            vec3 sc = mix(vec3(0.65, 0.78, 1.0),
                          vec3(1.0, 0.85, 0.65),
                          bh_hash(cell + 5.5));
            sc = mix(sc, vec3(1.0), bh_hash(cell + 11.2) * 0.6);
            col += br * tw * (0.30 + 1.0 * mag)
                 * (0.5 + 0.5 * twinkle) * sc;
        }
    }
    // rare shooting stars: one streak every few seconds
    float sh = step(0.93, bh_hash(vec2(floor(u_time * 0.2), 3.7)));
    if (sh > 0.5) {
        float ph = fract(u_time * 0.2);
        vec2 tail = sv - vec2(mix(-0.8, 0.8, ph) * 1.4,
                              mix(0.7, -0.7, ph) * 0.9);
        float streak = exp(-abs(tail.y + tail.x * 0.55) * 60.0)
                     * exp(-abs(ph - clamp(
                           (sv.x + 0.7) / 1.4, 0.0, 1.0)) * 8.0)
                     * exp(-ph * 3.0);
        col += vec3(0.9, 0.95, 1.0) * streak * 1.4;
    }
    return col;
}
// ---- intensity factor: 0 at DIM/NORMAL, rising to ~1.0 at SEARING.
// Drives a gentle tightening and SLOW, liquid morphing — not strobe
// twitch. Kept low so high PULSE reads as fluid, not flashy. ----
float bhJit() {
    return clamp((u_intensity - 0.6) * 1.6, 0.0, 1.0);
}
// ---- hot plasma ring: wide annulus of streaming filaments ----
vec3 plasmaRing(vec2 uv, float flow, float bass, float flare,
                float energy, float shadowR) {
    float r = length(uv);
    float ang = atan(uv.y, uv.x);

    // ring sits at ~1.8x the shadow radius and spans wide
    float ringR = shadowR * 1.8;
    float width = shadowR * 1.45;
    float band = smoothstep(width, width * 0.25, abs(r - ringR));

    // stretch the noise ALONG the flow: sample in (angle, radius)
    // space with radius compressed — streaks become circumferential
    float flowA = ang + flow * (0.55 + 0.45 / (r + 0.15));
    vec2 ns = vec2(flowA * 3.0, (r - ringR) * 30.0);
    float n = bh_fbm(ns);
    // a second finer octave adds filament detail
    float n2 = bh_fbm(ns * vec2(2.6, 1.8) + vec2(0.0, flow * 0.1));
    float streaks = mix(0.55, 1.6, n) * mix(0.6, 1.3, n2);

    // hottest on the inner edge, Doppler-boosted side
    float innerHot = smoothstep(ringR + width * 0.6, ringR, r);
    float dopplerSide = 0.65 + 0.35 * sin(flowA);
    float amt = band * streaks * innerHot * dopplerSide
              * (0.10 + 0.65 * bass + 0.35 * energy
                 + 0.45 * flare) * u_intensity;

    // beat shockwaves also ride the plasma ring
    float sr = 0.0;
    for (int i = 0; i < 2; i++) {
        float age = (i == 0) ? u_shock[0] : u_shock[1];
        float ringAge = ringR + age * 0.30;
        sr += exp(-abs(r - ringAge) * 16.0) * exp(-age * 1.5);
    }
    amt *= 1.0 + sr * (0.8 + 0.9 * u_react);

    vec3 pc = bhPalette(0.30 + 0.55 * innerHot);
    return pc * amt;
}

// ---- accretion disk in tilted plane coords ----
// sScale = current shadow radius / its base value: the disk's inner
// and outer radii scale with it so both discs stay proportional.
vec3 disk(vec2 uv, float yScale, float energy, float flare,
          float bass, float doppler, float s0, float s1,
          float lowerRed, float yaw, float sScale) {
    float thick, outer, innerBase, arms;
    if (u_look < 0.5)      { thick = 0.050; outer = 0.48;
                             innerBase = 0.150; arms = 3.0; }
    else if (u_look < 1.5) { thick = 0.075; outer = 0.55;
                             innerBase = 0.180; arms = 2.0; }
    else if (u_look < 2.5) { thick = 0.038; outer = 0.50;
                             innerBase = 0.145; arms = 4.0; }
    else if (u_look < 3.5) { thick = 0.046; outer = 0.52;
                             innerBase = 0.150; arms = 3.0; }
    else                   { thick = 0.060; outer = 0.58;
                             innerBase = 0.160; arms = 2.5; }

    // proportional scaling: track the shadow radius so the disc
    // compensates whenever the hole grows or shrinks
    innerBase *= sScale;
    outer *= sScale;

    vec2 dq = vec2(uv.x, uv.y / max(yScale, 0.06));
    float r = length(dq);
    float ang = atan(dq.y, dq.x) + yaw;

    // intensity jitter: arms twitch and morph (every look)
    float jit = bhJit();
    ang += (bh_noise(vec2(u_time * 11.0, r * 30.0)) - 0.5)
         * 0.8 * jit;

    float flow = u_spin * (0.4 + 1.1 / (r * r + 0.05));

    float spiral = ang * arms - log(r + 0.06) * 5.5 - flow * 1.15;
    float armMod = 0.50 + 0.50 * cos(spiral);

    float n1 = bh_fbm(vec2(ang * 3.0 + flow, r * 11.0 - flow * 0.3));
    float n2 = bh_fbm(vec2(ang * 6.0 - flow * 1.6, r * 17.0));
    float tn = mix(n1, n2, 0.45);
    float matter = pow(armMod, 1.6)
                 * mix(0.35, 1.9, pow(max(tn, 0.0), 1.4));

    float infall = pow(max(bh_fbm(vec2(r * 26.0 + flow * 2.6,
                                       ang * 9.0 + flow * 0.4)), 0.0),
                       3.0)
                 * smoothstep(outer, innerBase, r) * 1.6;
    matter += infall;

    float inner = innerBase * (0.90 + 0.20 * bass
                               + 0.12 * flare + 0.10 * energy);
    float band = smoothstep(inner - thick * 0.7, inner + thick * 0.5, r)
               * smoothstep(outer + 0.10, outer - 0.20, r);
    if (band <= 0.001) return vec3(0.0);

    float hot = pow(smoothstep(outer, inner + thick * 0.5, r), 1.25);
    float bright = band * matter
                 * (0.34 + 1.05 * energy + 0.70 * flare
                    + 0.45 * hot + 0.30 * bass)
                 * u_intensity;

    float sr = 0.0;
    float age = s0;
    for (int i = 0; i < 2; i++) {
        if (i == 1) age = s1;
        float ringR = 0.13 + age * 0.34;
        sr += exp(-abs(r - ringR) * 14.0) * exp(-age * 1.7);
    }
    bright *= 1.0 + sr * (0.9 + 1.0 * u_react);

    bright *= 1.0 + doppler * 1.1 * sin(ang);

    vec3 c = shade(bhPalette(hot), r, ang, hot) * bright;
    c += vec3(1.0, 0.97, 0.92) * pow(hot, 3.0) * bright * 0.8;
    c += shade(bhPalette(0.95), r, ang, 0.95)
       * exp(-abs(r - inner) * 70.0) * band
       * (0.30 + 1.2 * flare + 0.5 * energy) * u_intensity;
    c = mix(c, c * vec3(1.25, 0.42, 0.50), lowerRed * 0.85);
    return c;
}

// ---- relativistic jets along the spin axis ----
vec3 jets(vec2 uv, float bass, float flare, float energy,
          float hot3) {
    float jw, jLen;
    if (u_look < 3.5) { jw = 55.0;  jLen = 0.14; }
    else              { jw = 38.0;  jLen = 0.30; }

    // helical wobble of the beam axis; intensity jitter adds a
    // faster, irregular component (all looks)
    float jit = bhJit();
    float wob = (0.012 * (2.0 + u_look) + 0.018 * jit)
              * sin(uv.y * 14.0 + u_time * 2.4 + jit * u_time * 3.0);
    float jx = uv.x - wob;
    float core = exp(-abs(jx) * jw);
    // broad beam glow + knotty structure racing outward
    float knots = 0.6 + 0.4 * bh_noise(vec2(
        abs(uv.y) * 22.0 - u_time * (2.5 + u_energy * 3.0), 4.2));
    float beam = exp(-abs(abs(uv.y) - jLen) * (2.2 - u_look * 0.15))
               * smoothstep(0.015, 0.09, abs(uv.y))
               * smoothstep(jLen * 2.6, jLen * 0.4, abs(uv.y));
    float power = (0.05 + 0.60 * bass * (0.5 + u_react)
                  + 0.35 * flare + 0.30 * energy
                  + u_jet * (1.2 + u_react));
    float j = core * beam * knots * power * 2.2;
    vec3 jc = shade(bhPalette(0.75), abs(jx),
                    atan(uv.y, uv.x), 0.75);
    // white-hot spine
    j += exp(-abs(jx) * (jw * 2.2)) * beam * power
       * hot3 * 0.9;
    return jc * j * u_intensity;
}

void main() {
    vec2 uv = v_uv - 0.5;
    uv.x *= u_res.x / u_res.y;

    float energy = u_energy;
    float flare = pow(u_beat, 2.0) * (0.4 + 0.8 * u_react);
    float bass = bandLevel(0, u_react);
    float mids = bandLevel(2, u_react);
    float treb = bandLevel(4, u_react);

    // intensity: above NORMAL the hole tightens and morphs — slow,
    // liquid ripples instead of fast twitches
    float jit = bhJit();
    float shrink = 1.0 - 0.38
                 * clamp((u_intensity - 0.6) / 0.6, 0.0, 1.0);

    float shadowBase;
    if (u_look < 0.5)      shadowBase = 0.135;
    else if (u_look < 1.5) shadowBase = 0.165;
    else if (u_look < 2.5) shadowBase = 0.135;
    else if (u_look < 3.5) shadowBase = 0.140;
    else                   shadowBase = 0.120;

    // ---- camera; PRECESS tumbles the disk about Z ----
    float yScale = u_tilt * (1.0 + 0.18 * flare);
    float yaw = u_yaw + 0.06 * flare * sin(u_time * 3.1)
              + jit * 0.020 * sin(u_time * 1.9)
              + jit * 0.014 * sin(u_time * 3.7 + 1.3);
    float prec = 0.0;
    if (u_look > 2.5 && u_look < 3.5) {
        // precession: disk plane rotates about Z while its opening
        // angle nods — a slow gyroscope wobble
        prec = u_prec;
        float nod = 0.30 + 0.22 * sin(prec * 0.7);
        yScale = nod * (1.0 + 0.15 * flare);
        yaw += 0.55 * sin(prec);
    } else if (u_look > 3.5) {
        // QUASAR: face-on, fast spin
        yScale = 0.85 * (1.0 + 0.10 * flare);
        yaw += u_time * 0.22;
    }
    // apply Z precession rotation to the sample position
    float pc = cos(prec), ps = sin(prec);
    vec2 uvP = mat2(pc, -ps, ps, pc) * uv;

    // ---- gravitationally warped sample position ----
    // b/dir/def are computed HERE so the warped photon ring below
    // and the disk-plane vortex can both use them.
    float b = max(length(uv), 1e-4);
    vec2 dir = uv / b;
    float def = u_lens * 0.016 / (b + 0.025);
    def = min(def, b * 0.92);

    // ---- shadow + photon ring, LIQUID MORPH ----
    // Slow, low-frequency azimuthal noise makes the silhouette
    // wobble like a drop of water; two slow traveling ripples
    // (few Hz, low amplitude) glide around the rim; NO fast twitch.
    float mang = atan(uv.y, uv.x);
    float liquid = (bh_noise(vec2(mang * 1.8,
                                  u_time * 0.55)) - 0.5)
                 * (0.020 + 0.055 * jit);
    float rimW1 = sin(mang * 4.0 - u_time * 1.6) * 0.010
                * (0.5 + 0.8 * jit + 0.5 * mids);
    float rimW2 = sin(mang * 7.0 + u_time * 2.3) * 0.007
                * (0.4 + 0.7 * jit + 0.5 * mids);
    float bulgeAng = mang - u_time * 2.2;
    float bulge = 0.045 * flare * u_react;
    float shadowR = shadowBase
                  * (0.92 + 0.18 * energy)
                  * (1.0 + 0.16 * bass + 0.10 * flare)
                  * shrink
                  + shadowBase * liquid
                  + rimW1 + rimW2
                  + bulge * max(cos(bulgeAng), 0.0);
    // proportional scale for the discs: current shadow vs its base
    float sScale = max(shadowR / shadowBase, 0.30);
    float shadow = smoothstep(shadowR, shadowR - 0.008, b);
    // gentler photon ring: brightness capped, no flicker term
    float ring = exp(-abs(b - shadowR) * 160.0)
               * (0.45 + 0.75 * mids * (0.5 + u_react)
                  + 0.5 * flare + 0.4 * energy)
               * min(1.0, 0.9 + 0.10 * u_intensity);
    vec3 ringCol = shade(bhPalette(0.95), b, mang, 0.95)
                 * ring * min(u_intensity, 1.0);
    // soft wide halo — pulled back hard so SEARING cannot white out
    ringCol += shade(bhPalette(0.80), b, mang, 0.80)
             * exp(-abs(b - shadowR) * 22.0)
             * (0.08 + 0.22 * energy + 0.15 * flare)
             * min(u_intensity, 1.0);

    // ---- DISK-PLANE VORTEX: stars spiral INTO the hole ----
    float vswirl = u_lens * (1.4 + 0.8 * step(1.5, u_look));
    vec2 dq = vec2(uv.x, uv.y / max(yScale, 0.06));
    float dr = length(dq);
    float dang = atan(dq.y, dq.x);
    float inspiral = vswirl * 0.10 / (dr + 0.05)
                   + u_spin * 0.35 / (dr * dr + 0.05)
                   + jit * 0.08 * sin(u_time * 1.3) / (dr + 0.10);
    vec2 vpos = vec2(cos(dang + inspiral), sin(dang + inspiral))
              * max(dr - u_spin * 0.02, dr * 0.25) * yScale;
    float swirlA = vswirl * 0.016 / (dr + 0.025);
    mat2 vrot = mat2(cos(swirlA), -sin(swirlA),
                     sin(swirlA), cos(swirlA));
    vpos = vrot * vpos;
    float twinkle = treb * u_react;
    float einstein = 1.0 + 0.9 * u_lens * 0.004 / (b * b + 0.004);
    vec3 bg = vec3(0.0);
    for (int s = 0; s < 6; s++) {
        float fs = float(s);
        float tap = def * (fs / 5.0) * 0.55;
        vec2 sv = vpos - dir * (def - tap);
        float w = 1.0 - fs * 0.12;
        bg += starfield(sv, twinkle) * w;
    }
    bg *= einstein / 3.6;

    // ---- disk + arcs (in precessed coords for PRECESS/QUASAR) ----
    float doppler = 0.6 + 0.4 * u_react;
    float lowerRed = 0.0;
    vec3 diskCol = disk(uvP, yScale, energy, flare, bass, doppler,
                        u_shock[0], u_shock[1], lowerRed, yaw,
                        sScale);
    float ae = length(vec2(uvP.x, uvP.y / 0.85));
    float arcR = shadowR * (1.16 + 0.06 * u_lens);
    // arcs softened: intensity saturates at 1.0 like the ring
    float arcBright = (0.45 + 0.90 * energy + 0.60 * flare
                       + 0.30 * bass)
                    * min(u_intensity, 1.0);
    float upMask = smoothstep(-0.02, 0.10, uvP.y);
    vec3 arcCol = shade(bhPalette(0.85), ae, atan(uvP.y, uvP.x), 0.85)
                * exp(-abs(ae - arcR) * 55.0) * upMask * arcBright;
    arcCol += shade(bhPalette(0.70), ae, atan(uvP.y, uvP.x), 0.70)
            * exp(-abs(ae - arcR * 1.22) * 90.0) * upMask
            * arcBright * 0.45;
    float dnMask = smoothstep(0.02, -0.10, uvP.y);
    vec3 arc2Col = shade(bhPalette(0.60), ae, atan(uvP.y, uvP.x), 0.60)
                 * exp(-abs(ae - shadowR * 1.10) * 70.0) * dnMask
                 * arcBright * 0.55 * vec3(1.25, 0.42, 0.50);

    // ---- hot plasma ring around everything ----
    float flowG = u_spin * (0.5 + 0.9 * energy);
    vec3 dustCol = plasmaRing(uv, flowG, bass, flare, energy,
                              shadowR);

    // ---- jets ----
    float hotJet = 0.4 + 0.6 * u_react;
    vec3 jetCol = jets(uv, bass, flare, energy, hotJet);

    // ---- compose ----
    float occl = 1.0 - shadow;
    vec3 col = bg * occl
             + diskCol * occl
             + arcCol + arc2Col
             + ringCol
             + jetCol * occl
             + dustCol * occl;
    col += shade(bhPalette(0.2), b, mang, 0.0)
         * exp(-b * 6.0) * (0.025 + 0.16 * energy)
         * min(u_intensity, 1.0);

    col = col / (1.0 + col * 0.30);
    col *= 1.0 + flare * 0.30;
    col = mix(col, vec3(0.0), shadow);
    frag = vec4(clamp(col, vec3(0.0), vec3(0.92)), 1.0);
}
"""

class BlackHoleScene(Scene):
    scene_id = "blackhole"
    display_name = "Black Hole"
    default_params = (0.6, 0.6, 0.5, 0.9)
    OPTS = OPTS
    ACTIONS = ACTIONS
    needs_feedback = False
    FRAG_SRC = FRAG_SRC

    def __init__(self):
        super().__init__()
        self.hue = 0.0
        # palette follows the W slot (set on sync/update below);
        # init to SINGULARITY to match the old default look
        self.scheme = 1.0
        self.energy = 0.0
        self.spin = 0.0
        self.yaw = 0.0
        self.tilt = 0.45
        self.prec = 0.0             # precession phase (Z tumble)
        self.jet = 0.0              # smoothed jet burst energy
        self.shocks = [9.0, 9.0]
        self._shock_i = 0
        self._prev_beat = 0.0

    def action_recolor(self, app):
        # RECOLOR (W press): keep the W-selected PALETTE, shuffle the
        # base hue within +/- HUE_SHUFFLE_SPREAD of the current hue.
        self.hue = (self.hue
                    + (random.random() * 2.0 - 1.0)
                    * HUE_SHUFFLE_SPREAD) % 1.0

    def update_cpu(self, app, vals, dt, now):
        react = app.mode_value(3)
        cam = app.mode_value(4)
        look = app.mode_value(0)
        # W PALETTE slot drives the shader scheme every frame
        self.scheme = app.mode_value(1)

        # ---- energy: fast attack, musical release ----
        raw = sum(min(v, 1.5) for v in vals) / 5.0
        raw = min(raw * (0.9 + 1.1 * react), 1.5)
        if raw > self.energy:
            self.energy += (raw - self.energy) * min(1.0, dt * 16.0)
        else:
            self.energy += (raw - self.energy) * min(1.0, dt * 4.0)

        # ---- Keplerian spin (R); QUASAR spins much faster ----
        rot = app.mode_value(3)
        qBoost = 1.8 if look > 3.5 else 1.0
        self.spin += dt * rot * (0.35 + 0.65 * self.energy) * qBoost

        # ---- precession phase advance (PRECESS only) ----
        if look > 2.5 and look < 3.5:
            self.prec += dt * (0.25 + 0.30 * rot)
            self.tilt = 0.45   # shader drives yScale from u_prec

        # ---- camera sweep (T) — skipped for PRECESS/QUASAR ----
        if look < 2.5:
            if cam < 0.5:
                tilt_t = 0.45 + 0.07 * math.sin(now * 0.10)
                yaw_v = 0.02
            elif cam < 1.5:
                tilt_t = 0.45 + 0.20 * math.sin(now * 0.13)
                yaw_v = 0.05
            elif cam < 2.5:
                tilt_t = 0.40 + 0.22 * math.sin(now * 0.23)
                yaw_v = 0.16
            else:
                tilt_t = (0.45 + 0.28 * math.sin(now * 0.8)
                          + 0.22 * math.sin(now * 0.37))
                yaw_v = 0.10 + 0.50 * self.energy
            beat = getattr(app, "last_beat", 0.0) if \
                hasattr(app, "last_beat") else 0.0
            tilt_t += 0.10 * beat
            self.tilt += (tilt_t - self.tilt) * min(1.0, dt * 3.0)
            self.yaw += dt * yaw_v * (0.6 + 0.8 * rot)
        else:
            self.yaw += dt * 0.04 * rot

        # ---- shockwaves on beats ----
        for i in range(2):
            self.shocks[i] = min(self.shocks[i] + dt, 9.0)
        beat = getattr(app, "last_beat", 0.0) if \
            hasattr(app, "last_beat") else 0.0
        if beat > 0.6 and self._prev_beat <= 0.6:
            self.shocks[self._shock_i] = 0.0
            self._shock_i = (self._shock_i + 1) % 2
            # strong beats charge the jets (decays slowly after)
            self.jet = min(self.jet + 0.55 + 0.45 * beat, 1.6)
        self._prev_beat = beat
        # jet energy: instant attack, slow release
        self.jet = max(self.jet - dt * 0.45, 0.0)

    def bind_uniforms(self, prog, app, vals, data, now):
        super().bind_uniforms(prog, app, vals, data, now)
        self._set(prog, "u_energy", self.energy)
        self._set(prog, "u_spin", self.spin)
        self._set(prog, "u_yaw", self.yaw)
        self._set(prog, "u_tilt", self.tilt)
        self._set(prog, "u_prec", self.prec)
        self._set(prog, "u_jet", self.jet)
        self._set(prog, "u_shock", tuple(self.shocks))
        self._set(prog, "u_hue", self.hue)
        self._set(prog, "u_scheme", self.scheme)
        self._set(prog, "u_intensity", app.mode_value(2))
        self._set(prog, "u_react", app.mode_value(3))
        self._set(prog, "u_lens", app.mode_value(5))
        self._set(prog, "u_look", app.mode_value(0))