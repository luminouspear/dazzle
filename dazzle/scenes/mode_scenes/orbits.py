# dazzle mode scene: ORBITS — SOLAR SYSTEM
# Concept: a model solar system in fake-3D. A sun sits at the center;
# eight orbit rings (circles in 3D, tilted by the camera elevation, so
# they project to perspective ellipses) each carry a glowing planet.
# Inner planets orbit faster (Kepler-style speeds) and listen to the
# bass; outer planets are bigger, slower and react to treble — so a
# kick ripples outward through the system. Depth is sold with
# foreshortening (planets shrink/dim passing behind the sun) and a
# near/far brightness split on the rings. The background is deep
# black space with a faint procedural starfield. The whole system
# nods about the east-west axis with the stereo image: a hard-panned
# track leans the rings up to ~3.5 degrees (magnitude from L/R
# spread, sign from balance).
#
# Q MODE      — SOLAR (model solar system) — more systems to come
# W COLOR     — palette for sun/planet/ring
# E BACKDROP  — SPACE (black + starfield) / NEBULA (fbm wash)
# R RESPONSE  — audio reactivity strength (CHILL..WILD)
# T STYLE     — orbit style: CLASSIC (thin outlines) / COLOR FILL
#               (translucent audio-tinted discs) / RIBBONS (thick
#               neon bands) / PARTICLES (bead chains) / COMET ARCS
#               (bright head + fading tail per ring)
# Y TILT      — camera elevation: FLAT / LOW / MID / HIGH / CYCLE
#               (preset changes ease over ~1s; CYCLE glides
#               continuously between angles, 4s per segment)
#               (orbital speed is a fixed stately constant)
#
# EQ RING EXPANSION: at R >= HOT each ring maps to its own EQ band
# (interpolated across the 5 published bands); a strong band swells
# that ring's radius up to ~20% wider, which then eases back home.
# Rings, planets and trails scale together.
#
# ECCENTRIC ORBITS: at R >= HOT each ring's orbit becomes an ellipse
# (e up to ~0.22, perihelion direction randomized per ring) with the
# sun at the focus; planets speed up near perihelion (equation of
# center). At CHILL/NORMAL every orbit is a perfect circle.
#
# DEBUG (TEMPORARY): SPACE cycles five complete STYLE EPOCHS —
# 0 CURRENT (everything above), 1 STORYBOOK (flat pastel vector,
# chunky outlines, sparkles), 2 BLUEPRINT (drafting: dashed lines,
# survey ticks, grid), 3 PHOSPHOR (green monochrome CRT + scanlines),
# 4 POPART (bold flat comic, halftone shading, black frame). Geometry
# is shared by all epochs; delete this block before release.
import math
import random

import numpy as np

from ..base import (Scene, COMMON_GLSL, INTERACT_UNIFORMS, standard_opts,
                    COLOR, BACKGROUND, RESPONSIVENESS, contextual, opt)

# Per-ring frequency tilt: each orbit nods about the east-west axis
# (equivalent to shifting its own camera elevation) by up to TILT_MAX,
# proportional to its mapped EQ band's level, gated by the R slot.
# Direction: stereo balance for all rings alike; on mono sources a
# random direction is re-rolled every TILT_MONO_ROLL_S seconds.
TILT_MAX = 0.75           # ~28.6 degrees max nod (full-band hit)
TILT_LEVEL_GAIN = 1.5     # band level -> tilt drive (saturates ~0.67)
TILT_BAL_GAIN = 2.5       # balance -> direction soft-clip
TILT_ATTACK = 0.15        # seconds to swing toward the kicked tilt
TILT_RELEASE = 0.60       # seconds to ease back to level
TILT_MONO_ROLL_S = 4.0    # mono: re-roll tilt direction interval

# Y-slot camera elevation easing: preset changes glide to the new
# angle instead of snapping; the CYCLE preset sweeps continuously.
TILT_EASE_S = 1.0         # seconds to ease between preset angles
TILT_CYCLE_STEP_S = 4.0   # CYCLE: seconds per segment of the sweep
TILTS = [0.18, 0.42, 0.72, 1.05]
TILT_NAMES = ["FLAT", "LOW", "MID", "HIGH"]
# Y slot values: 0-3 = presets, 4 = CYCLE (auto sweep)
TILT_CYCLE_IDX = 4

# EQ-driven ring expansion: each ring tracks its own interpolated EQ
# band; at high responsiveness (R slot) a strong band kicks the ring
# radius wider by up to RAD_MAX, then eases back to rest. Attack is
# fast (follow the hit), release slow (graceful ease home).
RAD_MAX = 0.20            # max radius widening (fraction of radius)
RAD_ATTACK = 0.35         # seconds to swell toward the kicked size
RAD_RELEASE = 1.10        # seconds to ease back to rest radius
RAD_GATE_LO = 1.2         # R value where expansion starts ramping
RAD_GATE_HI = 2.4         # R value where expansion is fully active

# ---- ORBIT LAYOUT (fully adjustable) ----
# 4 tightly-packed inner orbits, then the gas giants strung out:
# gap, gap, 1.5x gap, 2x gap. Radii are computed here and baked
# into the shader as a const array.
INNER_COUNT = 4           # inner planets before the first big gap
INNER_R0 = 0.120          # innermost orbit radius
INNER_STEP = 0.035        # radius step inside the inner cluster
OUTER_GAP = 0.060         # first outer gap (outermost inner -> Jupiter)
OUTER_GAP_MUL = (1.0, 1.0, 1.5, 2.0)   # successive gap multipliers
ORBIT_RADII = ([INNER_R0 + i * INNER_STEP
                for i in range(INNER_COUNT)])
for gm in OUTER_GAP_MUL:
    ORBIT_RADII.append(ORBIT_RADII[-1] + OUTER_GAP * gm)
assert len(ORBIT_RADII) == 8

# ---- EQ band mapping (ring 0 = innermost) ----
# HIGHS on the inner-most orbits, BASS on the widest outer orbits:
# band position runs 4 -> 0 as the ring index rises.
EQ_BAND_REVERSED = True

# Horizontal stretch of the orbit ellipses: the east-west (X) axis of
# each orbit is scaled by this factor, widening the system across the
# screen without pushing the near/far sides closer to the camera.
ORB_STRETCH = 1.30

# W palette families: (name, sun_hue, planet_hue, ring_hue, sat, val)
PALETTES = [
    ("SOLAR",   0.09, 0.55, 0.58, 0.85, 1.00),   # amber sun, teal planet
    ("OCEAN",   0.55, 0.13, 0.52, 0.80, 0.95),
    ("NEON",    0.80, 0.45, 0.62, 0.90, 1.00),
    ("VIOLET",  0.72, 0.35, 0.55, 0.85, 0.95),
    ("GOLD",    0.11, 0.02, 0.60, 0.75, 1.00),
    ("ION",     0.33, 0.90, 0.47, 0.85, 0.95),
]

OPTS = standard_opts(
    opt("MODE", ["SOLAR"], [0.0]),
    color=opt("COLOR", [p[0] for p in PALETTES],
              [float(i) for i in range(len(PALETTES))]),
    background=opt("BACKDROP", ["SPACE", "NEBULA"], [0.0, 1.0]),
    extra4=contextual("STYLE", ["CLASSIC", "COLOR FILL", "RIBBONS",
                                "PARTICLES", "COMET ARCS"],
                      [0.0, 1.0, 2.0, 3.0, 4.0]),
    extra5=contextual("TILT", TILT_NAMES + ["CYCLE"],
                      [0.0, 1.0, 2.0, 3.0, 4.0]),
)

ACTIONS = {}

# 8 simulated orbits (must match the shader's N_ORB)
N_ORBITS = 8

_GLSL_DEFS = """
#define N_PAL %d
#define N_ORB 8
#define ORB_STRETCH %.2f
const float ORB_R[8] = float[](%s);
""" % (len(PALETTES), ORB_STRETCH,
       ", ".join("%.4f" % r for r in ORBIT_RADII))

FRAG_SRC = """
#version 330
""" + _GLSL_DEFS + INTERACT_UNIFORMS + """
uniform float u_aspect;
uniform vec3  u_cSun;
uniform vec3  u_cPlIn;     // innermost planet color
uniform vec3  u_cPlOut;    // outermost planet color (hue lerp across)
uniform vec3  u_cRing;
uniform float u_tilt;      // camera elevation (radians)
uniform float u_style;     // T orbit style 0..4
uniform float u_bgm;       // E backdrop 0 space / 1 nebula
uniform float u_rad[8];    // per-ring radius multipliers (EQ kicks)
uniform float u_rtilt[8];  // per-ring nod offsets (radians, EQ tilt)
uniform float u_epoch;     // DEBUG style epoch 0..4 (SPACE cycles)
in  vec2 v_uv;
out vec4 frag;
""" + COMMON_GLSL + """

// orbit radius table (computed in Python, baked in at compile):
// 4 packed inner orbits + gas giants with growing gaps
float orbR(float i) {
    if (i < 0.5) return ORB_R[0];
    if (i < 1.5) return ORB_R[1];
    if (i < 2.5) return ORB_R[2];
    if (i < 3.5) return ORB_R[3];
    if (i < 4.5) return ORB_R[4];
    if (i < 5.5) return ORB_R[5];
    if (i < 6.5) return ORB_R[6];
    return ORB_R[7];
}

// project a point on the orbit plane to screen units. Pinhole-ish:
// closer points (positive z toward viewer) scale up, far points
// scale down.
vec2 project(vec3 p, float persp) {
    float k = persp / (persp - p.z);
    return p.xy * k;
}

// orbit point in 3D: circle of radius r in the xz plane, seen from a
// camera elevated by ang: screen x = r*cos, screen y = r*sin*sin(ang)
// depth z = r*sin*cos(ang) (positive = near side)
vec3 orbitPoint(float r, float th, float ang) {
    float cx = cos(th), sx = sin(th);
    return vec3(r * cx,
                r * sx * sin(ang),
                r * sx * cos(ang));
}

// ---- eccentric orbits (active at high responsiveness) ----
// Each ring has its own eccentricity e and perihelion direction w
// (derived from its index). Radius follows the focus-form ellipse
// r = a(1-e^2)/(1+e*cos(phi-w)), with the sun AT THE FOCUS.
// Scaling a ring's e by 0 keeps the perfect circle.
float hash1f(float n) { return fract(sin(n) * 43758.5453); }
float eccE(float i) { return 0.10 + 0.12 * hash1f(i * 17.13 + 3.7); }
float eccW(float i) { return 6.2831853 * hash1f(i * 29.71 + 11.13); }
float eccRad(float e, float w, float phi) {
    return (1.0 - e * e) / (1.0 + e * cos(phi - w));
}

void main() {
    vec2 uv = v_uv - 0.5;
    vec2 p = vec2(uv.x * u_aspect, uv.y);

    float t = u_time;
    float resp = clamp(u_opt[3], 0.1, 3.0);      // R responsiveness
    float rms  = clamp(u_rms * 2.0 * resp, 0.0, 1.5);
    float beat = clamp(u_beat * resp, 0.0, 1.0);
    float bass = clamp(u_ch[0] * 2.0 * resp, 0.0, 1.5);

    vec3 col = vec3(0.0);

    // ---------- backdrop ----------
    if (u_bgm > 0.5) {
        // NEBULA: faint fbm wash, mostly dark
        float n = fbm(vec3(p * 1.3, t * 0.03));
        col += u_cRing * n * n * 0.10;
    }
    // starfield: two layers of hashed points, twinkle slowly,
    // brighten a touch with overall energy
    {
        vec2 sg = p * 22.0;
        vec2 cid = floor(sg);
        vec2 cf = fract(sg) - 0.5;
        float h = hash21(cid);
        float star = step(0.92, h)
                   * smoothstep(0.28, 0.0, length(cf))
                   * (0.35 + 0.65 * sin(t * (1.0 + 3.0 * h)
                                        + h * 40.0) * 0.5 + 0.5);
        col += vec3(star) * (0.20 + 0.15 * rms);
        vec2 sg2 = p * 41.0 + 13.7;
        vec2 cid2 = floor(sg2);
        vec2 cf2 = fract(sg2) - 0.5;
        float h2 = hash21(cid2);
        float star2 = step(0.965, h2)
                    * smoothstep(0.22, 0.0, length(cf2))
                    * (0.4 + 0.6 * sin(t * (1.5 + 4.0 * h2)
                                       + h2 * 60.0) * 0.5 + 0.5);
        col += vec3(star2) * 0.4;
    }

    // ---------- geometry ----------
    float ang = u_tilt;
    float squish = max(sin(ang), 0.05);  // projected b/a of the ellipses
    float persp = 2.6;              // perspective strength

    // eccentricity gate: same ramp as the ring expansion. R slot
    // values 0.5/1.0/1.6/2.4 -> eMix 0 below 1.2, full by 2.4
    float eMix = clamp((u_opt[3] - 1.2) / 1.2, 0.0, 1.0);

    // ---------- orbit rings (8), styled by T slot ----------
    for (int i = 0; i < N_ORB; i++) {
        float fi = float(i);
        // per-ring elevation: base camera tilt + this ring's own
        // frequency-driven nod about the east-west axis
        float rang = u_tilt + u_rtilt[i];
        float rsquish = max(sin(rang), 0.05);
        float a = orbR(fi) * u_rad[i];
        // analytic orbit curve: in q space the ring is the polar
        // curve rbar(phi); with e=0 it reduces to the unit circle
        // (X is stretched by ORB_STRETCH, unsquashed by the /S)
        vec2 q = vec2(p.x / (a * ORB_STRETCH), p.y / (a * rsquish));
        float phi = atan(q.y, q.x);
        float e = eccE(fi) * eMix;
        float rbar = eccRad(e, eccW(fi), phi);
        float qd = length(q);
        float ringD = abs(qd - rbar) * a;
        // near half of the ring (y>0 side = close to camera) glows
        // more; perspective widens it slightly
        float nearness = clamp(q.y * 0.5 + 0.5, 0.0, 1.0);
        // per-ring band level (bass inner -> treble outer)
        int bi = int(floor((float(N_ORB) - 1.0 - fi)
                           * 4.0 / float(N_ORB - 1)));
        float lvl = clamp(u_ch[bi], 0.0, 1.0);
        // outer rings slightly dimmer overall (depth cue)
        float depthDim = 1.0 - 0.30 * fi / float(N_ORB - 1);
        // hue drift across the rings for fill/particle variety
        vec3 rc = mix(u_cRing, u_cPlIn, fi / float(N_ORB - 1) * 0.6);
        vec3 ringCol = vec3(0.0);

        if (u_style < 0.5) {
            // CLASSIC: thin glowing outlines
            float rw = 0.0018 * (0.7 + 0.6 * nearness)
                     * (persp / (persp - a * rsquish));
            float line = exp(-ringD / rw)
                       + exp(-ringD / (rw * 7.0)) * 0.35;
            ringCol = rc * line * (0.13 + 0.32 * nearness)
                    * (1.0 + 0.5 * lvl);
        } else if (u_style < 1.5) {
            // COLOR FILL: flat translucent discs. Mask on qd vs the
            // polar orbit curve rbar(phi): 1 strictly INSIDE the
            // ellipse with a soft edge at the rim. Alternating
            // warm/cool tint per ring keeps the stack legible; band
            // energy lifts opacity.
            float inside = 1.0 - smoothstep(rbar * 0.972,
                                            rbar * 0.998, qd);
            vec3 fc = mix(rc, u_cPlIn, mod(fi, 2.0) * 0.45);
            float fill = inside * (0.085 + 0.16 * lvl);
            float rim = exp(-ringD / 0.0018) * (0.20 + 0.35 * nearness);
            ringCol = fc * (fill + rim) * depthDim;
        } else if (u_style < 2.5) {
            // RIBBONS: thick soft neon bands with a bright core, and
            // a gentle energy flow circulating along the band
            float rw = 0.010 * (0.8 + 0.5 * nearness);
            float band = exp(-ringD / rw);
            float ph = atan(q.y, q.x * ORB_STRETCH);
            float flow = 0.75 + 0.25 * sin(ph * 4.0 - t * 2.2 + fi);
            float coreL = exp(-ringD / (rw * 0.28)) * 0.9;
            ringCol = rc * (band * (0.10 + 0.18 * nearness)
                          + coreL * flow * (0.35 + 0.45 * nearness))
                    * (1.0 + 0.7 * lvl) * depthDim;
        } else if (u_style < 3.5) {
            // PARTICLES: bead chains along the ring, beads slide with
            // the orbital motion, pulse with their band and swell on
            // strong beats
            float ph = atan(q.y, q.x * ORB_STRETCH);
            float beads = 26.0 + fi * 4.0;
            float bphase = ph * beads / 6.2831853
                         - t * 0.55 + fi * 0.7;
            float bead = exp(-abs(fract(bphase) - 0.5) * 14.0);
            float w = exp(-ringD / (0.0022 + 0.0010 * lvl + 0.0008 * beat));
            float tw = 0.55 + 0.45 * sin(ph * 3.0 + fi * 1.7 + t * 2.0);
            ringCol = rc * w * bead * tw
                    * (0.35 + 0.55 * lvl + 0.2 * nearness) * depthDim;
        } else {
            // COMET ARCS: each ring is mostly dark with a bright
            // rotating head and a long fading tail (phases staggered)
            float ph = atan(q.y, q.x * ORB_STRETCH);
            float head = mod(ph - t * 1.1 - fi * 2.399, 6.2831853);
            float tail = exp(-head * 1.1);
            float rim = exp(-ringD / 0.0012) * 0.35;
            float w = 0.0035 * (0.8 + 0.6 * nearness);
            float arc = exp(-ringD / w);
            ringCol = rc * (arc * tail * (1.0 + 0.9 * lvl)
                          + rim * (0.10 + 0.22 * tail))
                    * (0.4 + 0.6 * nearness) * depthDim;
        }
        col += ringCol;
        if (u_epoch > 0.5) {
            // EPOCH OVERLAY (debug): re-stylize each ring's ink.
            // rw is local: the classic-branch line width isn't in
            // scope outside it (and shouldn't depend on the style).
            float erw = 0.0018 * (0.7 + 0.6 * nearness)
                      * (persp / (persp - a * rsquish));
            // 1 STORYBOOK: chunky crayon stroke (double-width, warm)
            // 2 BLUEPRINT: dashed drafting line + survey ticks every
            //   30 degrees along the ellipse
            // 3 PHOSPHOR: single bright green trace
            // 4 POPART: heavy black outline
            if (u_epoch < 1.5) {
                float stroke = exp(-ringD / (erw * 5.0))
                             * (0.30 + 0.25 * nearness);
                col += vec3(1.0, 0.55, 0.35) * stroke * depthDim;
            } else if (u_epoch < 2.5) {
                float arclen = atan(q.y, q.x * ORB_STRETCH) * 30.0
                             + a * 40.0;
                float dash = step(0.5, fract(arclen / 0.045));
                col += vec3(0.35, 0.65, 1.0)
                     * exp(-ringD / (erw * 1.6)) * dash * 0.55 * depthDim;
                // survey tick marks every 30 degrees
                float ta = atan(q.y, q.x * ORB_STRETCH);
                float tick = exp(-abs(fract(ta / 1.0472) - 0.5) * 40.0);
                col += vec3(0.5, 0.8, 1.0)
                     * exp(-ringD / (erw * 0.9)) * tick * 0.4 * depthDim;
            } else if (u_epoch < 3.5) {
                col += vec3(0.1, 1.0, 0.25)
                     * exp(-ringD / (erw * 2.0)) * 0.65 * depthDim;
            } else {
                col += vec3(0.05)
                     * exp(-ringD / (erw * 2.4)) * 0.85 * depthDim;
            }
        }
    }

    // ---------- sun ----------
    float sunR = 0.085 + 0.035 * bass + 0.015 * beat;
    float ds = length(p);
    // corona: wide soft halo, hot on beats
    float corona = exp(-ds / (sunR * 3.2)) * (0.20 + 0.28 * rms
                                              + 0.22 * beat);
    // core: tight gaussian
    float core = exp(-max(ds - sunR * 0.55, 0.0)
                     * (26.0 - 6.0 * beat));
    col += u_cSun * (core * (0.65 + 0.35 * rms) + corona);
    // tiny surface shimmer
    col += u_cSun * exp(-ds / sunR) * 0.15
         * (0.5 + 0.5 * fbm(vec3(p * 30.0, t * 0.8)));

    // ---------- planets (8) ----------
    // Kepler flavor: inner planets orbit faster, omega ~ a^-1.5,
    // normalized so the innermost runs at the base speed.
    for (int i = 0; i < N_ORB; i++) {
        float fi = float(i);
        float a = orbR(fi) * u_rad[i];
        // same per-ring elevation as the ring test above
        float rang = u_tilt + u_rtilt[i];
        float e = eccE(fi) * eMix;
        float om = 0.55;                  // one constant rate for all
        float M = t * om + fi * 2.399;    // mean anomaly (uniform)
        // equation of center: planets race through perihelion and
        // drift at aphelion (first order in e)
        float phi = M + 2.0 * e * sin(M - eccW(fi));
        float rb = eccRad(e, eccW(fi), phi);
        float r = a * rb;

        // world position on the (possibly eccentric) orbit — same
        // mapping the ring test uses, so planets ride the drawn curve
        vec3 wp = vec3(a * rb * cos(phi),
                       a * rb * sin(phi) * sin(rang),
                       a * rb * sin(phi) * cos(rang));
        wp.x *= ORB_STRETCH;         // widen to match the drawn rings
        vec2 sp = project(wp, persp);
        float depth = wp.z / a;                   // -1 far .. +1 near
        float front = step(0.0, depth);
        float dk = persp / (persp - wp.z);

        // planet color: hue lerp from inner to outer palette color
        vec3 pc = mix(u_cPlIn, u_cPlOut, fi / float(N_ORB - 1));

        // per-planet energy: its band + global rms/beat
        int bi = int(floor((float(N_ORB) - 1.0 - fi)
                           * 4.0 / float(N_ORB - 1)));
        float en = clamp(u_opt[3] * (u_ch[bi] * 1.1 + 0.4 * rms
                         + 0.2 * beat), 0.0, 0.9);

        // size grading: small rocky inner planets, big gas giants out
        float pr = (0.014 + 0.018 * pow(fi / float(N_ORB - 1), 1.4))
                 * dk * (1.0 + 0.22 * en);
        float dim = mix(0.45, 1.0, front * 0.5 + 0.5);
        float dp = length(p - sp);
        float halo = exp(-dp / (pr * 4.0)) * (0.18 + 0.35 * en);
        float body = exp(-max(dp - pr * 0.5, 0.0) * (30.0 - 6.0 * beat));
        col += pc * (halo * dim + body * dim * (0.75 + 0.55 * en));

        // EPOCH planet overlays (debug): restyle the planet body.
        if (u_epoch > 0.5) {
            if (u_epoch < 1.5) {
                // STORYBOOK: flat matte disc + cream rim, tiny 4pt
                // sparkle star when its band is loud
                float disk = 1.0 - smoothstep(pr * 0.85, pr, dp);
                float rim = exp(-abs(dp - pr) / (pr * 0.12));
                col = col * 0.4
                    + vec3(0.95, 0.80, 0.55) * disk * 0.9
                    + vec3(1.0, 0.95, 0.8) * rim * 0.8;
                float spk = exp(-abs(fract(atan(p.y - sp.y,
                                               p.x - sp.x)
                                           + t * 0.7 + fi) - 0.5) * 8.0)
                          * step(0.4, en);
                col += vec3(1.0, 0.9, 0.6) * spk * 0.5 * dim;
            } else if (u_epoch < 2.5) {
                // BLUEPRINT: hollow circle with crosshair ticks
                float ring = exp(-abs(dp - pr) / (pr * 0.10));
                float cr = exp(-(abs(p.x - sp.x) + abs(p.y - sp.y))
                               / (pr * 0.06));
                col = col * 0.35 + vec3(0.5, 0.85, 1.0)
                    * (ring * 0.9 + cr * 0.35);
            } else if (u_epoch < 3.5) {
                // PHOSPHOR: blip — bright core + faint ring, dim
                float blip = exp(-dp / (pr * 0.8));
                col = col * 0.25 + vec3(0.2, 1.0, 0.3)
                    * (blip * (1.2 + 0.8 * en)
                       + exp(-abs(dp - pr) / (pr * 0.2)) * 0.25);
            } else {
                // POPART: flat comic disc, black outline, single
                // white gloss dot upper-left
                float disk = 1.0 - smoothstep(pr * 0.9, pr, dp);
                float outline = exp(-abs(dp - pr) / (pr * 0.09));
                float gloss = exp(-length(p - sp
                                          + vec2(pr * 0.35, pr * 0.35))
                                  / (pr * 0.28));
                col = col * 0.3
                    + pc * disk * 0.95
                    + vec3(0.02) * outline * 0.9
                    + vec3(1.0) * gloss * 0.85;
            }
        }

        // comet trail behind the planet (same eccentric curve,
        // earlier mean anomalies so the trail follows the path)
        for (int j = 1; j <= 6; j++) {
            float fj = float(j);
            float tM = M - fj * 0.07;
            float tphi = tM + 2.0 * e * sin(tM - eccW(fi));
            float trb = eccRad(e, eccW(fi), tphi);
            vec3 wt = vec3(a * trb * cos(tphi),
                           a * trb * sin(tphi) * sin(rang),
                           a * trb * sin(tphi) * cos(rang));
            wt.x *= ORB_STRETCH;     // stretch to match the planet path
            vec2 st = project(wt, persp);
            float fade = exp(-fj * 0.5) * (0.3 + 0.4 * en);
            float dt = length(p - st);
            col += pc * exp(-dt / (pr * 0.55)) * fade * dim * 0.22;
        }

        // planet passing behind the sun: sink it into the corona
        if (front < 0.5) {
            float occ = exp(-ds / (sunR * 1.4));
            col -= pc * halo * dim * occ * 0.55;
        }
    }

    // firmer tone map: soft shoulder keeps cores from blowing out to
    // flat white while preserving contrast
    col = col / (1.0 + 0.85 * max(max(col.r, col.g), col.b));

    // ---------- EPOCH backdrops (debug) ----------
    // Paper/cardboard replaces the starfield per epoch; planets,
    // orbits, suns get a poster-panel treatment. Geometry unchanged.
    if (u_epoch > 0.5) {
        vec3 bg;
        if (u_epoch < 1.5) {
            // STORYBOOK: warm cream card + chunky rounded vignette +
            // slow twinkle sprinkles drawn as 4pt stars
            bg = vec3(0.98, 0.94, 0.86);
            vec2 vg = abs(p) - vec2(0.62 * u_aspect, 0.62);
            bg *= 1.0 - smoothstep(0.0, 0.35, max(vg.x, vg.y)) * 0.18;
            vec2 sg = p * 9.0;
            vec2 cid = floor(sg);
            vec2 cf = fract(sg) - 0.5;
            float h = hash21(cid);
            float tw = step(0.93, h)
                     * smoothstep(0.24, 0.0, length(cf))
                     * (0.55 + 0.45 * sin(t * 2.0 + h * 40.0));
            bg = mix(bg, vec3(1.0, 0.9, 0.5), tw * 0.7);
            col = bg * (1.0 - smoothstep(0.0, 0.9, max(max(
                      col.r, col.g), col.b))) + col;
        } else if (u_epoch < 2.5) {
            // BLUEPRINT: deep drafting blue + faint cm grid
            bg = vec3(0.06, 0.16, 0.38);
            vec2 gg = abs(fract(p * 12.0) - 0.5);
            float grid = exp(-min(gg.x, gg.y) * 60.0) * 0.10;
            bg += vec3(0.4, 0.6, 1.0) * grid;
            vec2 vg2 = abs(p) - vec2(0.64 * u_aspect, 0.64);
            bg *= 1.0 - smoothstep(0.0, 0.4, max(vg2.x, vg2.y)) * 0.25;
            col = bg * (1.0 - smoothstep(0.0, 0.9, max(max(
                      col.r, col.g), col.b))) + col;
        } else if (u_epoch < 3.5) {
            // PHOSPHOR: near-black CRT with scanlines + green vignette
            bg = vec3(0.015, 0.05, 0.02);
            float scan = 0.5 + 0.5 * sin(v_uv.y * u_res.y * 3.14159);
            bg *= 0.7 + 0.3 * scan;
            vec2 vg3 = abs(p) - vec2(0.60 * u_aspect, 0.60);
            bg += vec3(0.0, 0.10, 0.03)
                * smoothstep(0.0, 0.5, max(vg3.x, vg3.y));
            col = bg + col * vec3(0.3, 1.0, 0.45);
        } else {
            // POPART: flat b+w checker + thick black rounded frame
            bg = vec3(0.96);
            vec2 ck = floor(mod(p * 4.0, 2.0));
            bg *= 1.0 - 0.35 * abs(ck.x - ck.y);
            vec2 vg4 = abs(p) - vec2(0.55 * u_aspect, 0.55);
            float frame = smoothstep(0.0, 0.035, max(vg4.x, vg4.y));
            bg *= frame;   // leaves a black border band
            col = bg * (1.0 - smoothstep(0.0, 0.9, max(max(
                      col.r, col.g), col.b))) + col;
        }
    }

    frag = vec4(min(col, vec3(1.0)), 1.0);
}
"""


class OrbitsScene(Scene):
    scene_id = "orbits"
    display_name = "Orbits"
    default_params = (1.0, 0.55, 0.5, 1.0)
    needs_feedback = False
    OPTS = OPTS
    ACTIONS = ACTIONS
    interactive = True
    FRAG_SRC = FRAG_SRC

    def __init__(self):
        super().__init__()
        self._tilt = [0.0] * N_ORBITS  # per-ring frequency tilt (rad)
        self._rad = [1.0] * N_ORBITS   # per-ring radius multipliers
        self._mono_t = 0.0             # mono direction re-roll timer
        self._mono_dir = 1.0           # current mono tilt direction
        self._cam = TILTS[0]           # eased camera elevation (rad)
        self._cycle_t = 0.0            # CYCLE sweep progress timer
        self._epoch = 0                # DEBUG style epoch (SPACE)

    def update_cpu(self, app, vals, dt, now):
        # ---- shared audio inputs ----
        try:
            bal = max(-1.0, min(1.0, float(app.audio_balance)))
        except Exception:
            bal = 0.0
        try:
            corr = float(app.audio_corr)
        except Exception:
            corr = 1.0
        try:
            resp = float(app.mode_value(3))
        except Exception:
            resp = 1.0
        bands = list(app.channel_levels)[:5] or [0.0] * 5
        while len(bands) < 5:
            bands.append(0.0)
        # R responsiveness gate (expansion + eccentricity only)
        gate = min(max((resp - RAD_GATE_LO)
                       / (RAD_GATE_HI - RAD_GATE_LO), 0.0), 1.0)

        # ---- Y camera elevation: eased presets + CYCLE sweep ----
        try:
            yi = int(round(app.mode_value(5)))
        except Exception:
            yi = 0
        # CYCLE sweeps CONTINUOUSLY through the ping-pong sequence
        # (0123210...) at constant angular velocity — no discrete
        # targets, so it never lurches. Full segment takes
        # TILT_CYCLE_STEP_S seconds.
        if yi % 5 == TILT_CYCLE_IDX:
            self._cycle_t += dt
            nseg = 2 * len(TILTS) - 2          # 6 segments for 4 angles
            phase = (self._cycle_t / TILT_CYCLE_STEP_S) % nseg
            i0 = int(phase)
            f = phase - float(i0)
            a0 = TILTS[i0 if i0 < len(TILTS)
                       else 2 * len(TILTS) - 2 - i0]
            i1 = (i0 + 1)
            a1 = TILTS[i1 if i1 < len(TILTS)
                       else 2 * len(TILTS) - 2 - i1]
            tgt_tilt = a0 + (a1 - a0) * f
        else:
            self._cycle_t = 0.0
            ti = yi % len(TILTS)
            tgt_tilt = TILTS[ti]
        # smooth toward the target (exponential ease: fast start, soft
        # landing, settles in ~TILT_EASE_S). In CYCLE the target moves
        # continuously so this just adds a touch of inertia.
        self._cam = self._cam + (tgt_tilt - self._cam) \
            * (1.0 - math.exp(-3.0 * dt / TILT_EASE_S))

        # ---- per-ring frequency tilt ----
        # Each ring nods about the east-west axis by up to TILT_MAX
        # radians, proportional to ITS OWN EQ band level (highs tilt
        # the inner rings, bass the outer ones). Stereo balance sets
        # the direction for EVERY ring alike; MONO sources re-roll a
        # random direction every TILT_MONO_ROLL_S seconds (same
        # direction for all rings — the whole fan leans one way,
        # alternating).
        mono = corr > 0.995
        if mono:
            self._mono_t += dt
            if self._mono_t >= TILT_MONO_ROLL_S:
                self._mono_t = 0.0
                self._mono_dir = 1.0 if random.random() < 0.5 else -1.0
            dirn = self._mono_dir
        else:
            dirn = math.tanh(TILT_BAL_GAIN * bal)
            self._mono_t = 0.0
        for k in range(N_ORBITS):
            # fractional interpolation across the 5 published bands.
            # HIGHS on the inner-most rings, BASS on the widest outer
            # rings (EQ_BAND_REVERSED flips the natural low->high
            # inward order).
            if EQ_BAND_REVERSED:
                x = 4.0 - k * 4.0 / (N_ORBITS - 1)
            else:
                x = k * 4.0 / (N_ORBITS - 1)
            lo = int(math.floor(x))
            hi = min(lo + 1, 4)
            lvl = bands[lo] + (bands[hi] - bands[lo]) * (x - lo)
            # target tilt: direction * max angle * band energy.
            # Quadratic curve: quiet bands barely nod (near-flat
            # plane), full-scale bands slam the whole ~28deg range —
            # maximum contrast from silence to hottest signal.
            drv = min(1.0, lvl * TILT_LEVEL_GAIN)
            tgt = TILT_MAX * dirn * drv * drv
            cur = self._tilt[k]
            tau = TILT_ATTACK if abs(tgt) > abs(cur) else TILT_RELEASE
            self._tilt[k] = cur + (tgt - cur) * min(dt / tau, 1.0)

        # ---- per-ring EQ expansion ----
        if gate <= 0.0:
            self._rad = [1.0] * N_ORBITS
            return
        for k in range(N_ORBITS):
            if EQ_BAND_REVERSED:
                x = 4.0 - k * 4.0 / (N_ORBITS - 1)
            else:
                x = k * 4.0 / (N_ORBITS - 1)
            lo = int(math.floor(x))
            hi = min(lo + 1, 4)
            lvl = bands[lo] + (bands[hi] - bands[lo]) * (x - lo)
            # target size: rest + kick scaled by band energy
            tgt = 1.0 + RAD_MAX * gate * min(1.0, lvl * 2.2)
            cur = self._rad[k]
            tau = RAD_ATTACK if tgt > cur else RAD_RELEASE
            self._rad[k] = cur + (tgt - cur) * min(dt / tau, 1.0)

    def bind_uniforms(self, prog, app, vals, data, now):
        super().bind_uniforms(prog, app, vals, data, now)
        w, h = app.win.get_framebuffer_size()
        self._set(prog, "u_aspect", w / max(h, 1))

        pal = PALETTES[int(round(app.mode_value(1))) % len(PALETTES)]
        _, hSun, hPl, hRing, sat, val = pal

        def _hsv(hh, s, v):
            # mirror the GLSL hsv() from COMMON_GLSL
            k = np.mod(np.array([5.0, 3.0, 1.0]) + hh * 6.0, 6.0)
            c = v - v * s * np.clip(np.minimum(k, 4.0 - k), 0.0, 1.0)
            return (float(c[0]), float(c[1]), float(c[2]))

        self._set(prog, "u_cSun", _hsv(hSun, sat * 0.65, val))
        self._set(prog, "u_cPlIn",
                  _hsv(hPl + 0.03, sat, val))          # innermost
        self._set(prog, "u_cPlOut",
                  _hsv(hRing + 0.10, sat * 0.9, val))  # outermost
        self._set(prog, "u_cRing", _hsv(hRing, sat * 0.85, val * 0.9))

        self._set(prog, "u_tilt", self._cam)
        self._set(prog, "u_style",
                  float(int(round(app.mode_value(4))) % 5))
        try:
            self._set(prog, "u_rad",
                      tuple(float(v) for v in self._rad))
        except Exception:
            self._set(prog, "u_rad", (1.0,) * N_ORBITS)
        try:
            self._set(prog, "u_rtilt",
                      tuple(float(v) for v in self._tilt))
        except Exception:
            self._set(prog, "u_rtilt", (0.0,) * N_ORBITS)
        self._set(prog, "u_epoch", float(self._epoch))
        self._set(prog, "u_bgm",
                  float(int(round(app.mode_value(2))) % 2))

    # ---- DEBUG style-epoch cycler (TEMPORARY, SPACE) ----
    # Consumes the clear-canvas SPACE binding while this scene is
    # active (input.py's on_clear_key scene intercept). Cycle: 0
    # CURRENT -> 1 STORYBOOK -> 2 BLUEPRINT -> 3 PHOSPHOR ->
    # 4 POPART -> back to 0. Delete with the epoch block before
    # release.
    EPOCH_NAMES = ["CURRENT", "STORYBOOK", "BLUEPRINT", "PHOSPHOR",
                   "POPART"]

    def on_clear_key(self, app):
        self._epoch = (self._epoch + 1) % len(self.EPOCH_NAMES)
        app.preset_toast("EPOCH %d %s" % (self._epoch,
                                          self.EPOCH_NAMES[self._epoch]))
        return True

    def action_slot_label(self, slot):
        return "-"
