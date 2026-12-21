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
# Q MODE      — SOLAR (model solar system, default) / SATURN
#               (close-up Saturn with rings, storms, moons, tiny sun)
#               / BOHR H (hydrogen atom — proton + neutron nucleus,
#               one electron orbit)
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
TILT_MAX = 0.75           # ~43 degrees hard clamp (safety ceiling)
TILT_LEVEL_GAIN = 1.5     # band level -> knock strength (satur. 0.67)
TILT_BAL_GAIN = 2.5       # balance -> direction soft-clip
TILT_MONO_ROLL_S = 4.0    # mono: re-roll tilt direction interval

# Knock-and-recover dynamics: beats IMPULSE the system out of true;
# springs always pull it back to center (flat plane, circles).
# Responsiveness (R gate) scales the knock strength only.
TILT_KNOCK = 2.2          # beat tilt impulse (rad/s velocity kick)
SPRING_K = 8.0            # spring stiffness: lower = softer easing
SPRING_DAMP = 4.2         # velocity damping (lower = wobblier)
ECC_KNOCK = 0.10          # beat eccentricity added per hit
ECC_KNOCK_MAX = 0.30      # eccentricity ceiling
ECC_RELAX = 0.75          # per-second fraction of eccentricity lost

# ---- cymbal crashes (Saturn 5 / Neptune 7) ----
CYM_LEVEL_GAIN = 3.0      # hi-band level -> crash drive
CYM_TRIG = 0.22           # hi-band rise needed to fire a crash
CYM_DECAY = 2.2           # per-second shimmer decay of the crash
CYM_GATE_LO = 0.6         # R slot below this = crashes fade out
CYM_GATE_HI = 1.4         # R slot above this = full crashes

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
    opt("MODE", ["SOLAR", "SATURN", "BOHR H"],
        [0.0, 1.0, 2.0]),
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
uniform float u_ecc[8];    // per-ring live eccentricity (beat knocks)
uniform float u_eccw[8];   // per-ring perihelion direction (radians)
uniform float u_epoch;     // DEBUG style epoch 0..4 (SPACE cycles)
uniform float u_cym[8];    // cymbal crash envelope (Saturn/Neptune)
uniform float u_mode;      // Q mode: 0 SOLAR / 1 SATURN / 2 BOHR H
uniform float u_satrad[5]; // SATURN rings: per-ring radius multipliers
uniform float u_satsquish[5]; // SATURN rings: per-ring plane squish
uniform float u_satcym[5]; // SATURN rings: per-ring flash envelopes
uniform float u_satsun;    // SATURN sun: independent pulse envelope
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
// Each ring's LIVE eccentricity arrives via u_ecc/u_eccw (CPU-driven:
// beat knocks raise it, springs ease it back to 0 = circle). Radius
// follows the focus-form ellipse r = a(1-e^2)/(1+e*cos(phi-w)), with
// the sun AT THE FOCUS.
float hash1f(float n) { return fract(sin(n) * 43758.5453); }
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
    // near-side contributions (orbit near arcs, front planets) are
    // parked here while drawing, then re-added AFTER the solar
    // occluder — so the sun only hides things behind it
    vec3 frontAcc = vec3(0.0);

    // ============================================================
    // Q MODE DISPATCH — the three scenes share this uniform set.
    // u_mode 0 = SOLAR (falls through to the classic system below),
    // 1 = SATURN (close-up encounter), 2 = BOHR H (hydrogen atom).
    // ============================================================
    if (u_mode > 0.5 && u_mode < 1.5) {
        // ---------- SATURN: close-up encounter ----------
        // Camera trick: Saturn is a BIG planet low-left, seen up
        // close; the sun is a TINY distant star upper-right (same
        // sun logic — just small, forced perspective). Rings are
        // always visible around Saturn and respond to the audio;
        // storms swirl counter-clockwise across the disc; moons
        // orbit; Saturn grows/thumps with the beat and the whole
        // system leans with the treble.
        // Layout (from the Saturn.png diagram): planet low-left,
        // sun upper-right.
        vec3 colS = vec3(0.0);
        float treb = clamp(u_ch[4] * 1.6 + u_ch[3] * 0.7, 0.0, 1.4);
        float midB = clamp(u_ch[2] * 1.8 + u_ch[1] * 0.8, 0.0, 1.4);

        // backdrop (same starfield, slightly dimmer)
        {
            vec2 sg = p * 22.0;
            vec2 cid = floor(sg);
            vec2 cf = fract(sg) - 0.5;
            float h = hash21(cid);
            float star = step(0.92, h)
                       * smoothstep(0.28, 0.0, length(cf))
                       * (0.35 + 0.65 * sin(t * (1.0 + 3.0 * h)
                                            + h * 40.0) * 0.5 + 0.5);
            colS += vec3(star) * (0.14 + 0.10 * rms);
            vec2 sg2 = p * 41.0 + 13.7;
            vec2 cid2 = floor(sg2);
            vec2 cf2 = fract(sg2) - 0.5;
            float h2 = hash21(cid2);
            float star2 = step(0.965, h2)
                        * smoothstep(0.22, 0.0, length(cf2))
                        * (0.4 + 0.6 * sin(t * (1.5 + 4.0 * h2)
                                           + h2 * 60.0) * 0.5 + 0.5);
            colS += vec3(star2) * 0.30;
        }

        // ---- camera: Y (u_tilt) moves the Saturn/sun perspective ----
        // u_tilt is the SOLAR camera elevation ladder (0.18 FLAT ..
        // 1.05 HIGH). For SATURN it drives the view angle on the
        // planet: low = edge-on (rings a thin line, pole hidden),
        // high = looking down (rings open, pole cap visible).
        // poleTilt: tilt of the sphere's north pole toward viewer
        float poleTilt = clamp(0.25 + u_tilt * 1.05, 0.15, 1.25);
        // ring plane squish follows the same view (edge-on -> flat)
        float planeSquish = mix(0.10, 0.62,
                                smoothstep(0.0, 1.2, u_tilt));

        // ---- Saturn body: big, low-left, thumps with the beat ----
        float beatThump = clamp(1.0 + 0.22 * beat + 0.10 * rms, 1.0, 1.5);
        vec2 sc = vec2(-0.42 * u_aspect, -0.20);   // planet center
        float sr = 0.30 * beatThump;                // planet radius
        vec2 relS = p - sc;
        float dsS = length(relS);
        // ring system geometry (in tilted plane coordinates):
        // normalise the screen offset into the ring plane
        vec2 rq = vec2(relS.x, relS.y / planeSquish);

        // ---- backing glow / atmosphere around Saturn ----
        colS += u_cPlOut * exp(-max(dsS - sr, 0.0) / (sr * 0.55))
              * (0.16 + 0.20 * rms + 0.20 * beat);

        // ---- storm bands: spherical, counter-clockwise swirl ----
        // The planet is a SPHERE seen from above: the storm vortex
        // origin sits at the visible TOP (north pole), NOT the disc
        // centre. Sphere model: recover the surface normal for each
        // screen point, then express the point in the tilted pole
        // frame. Latitude = distance from the pole (concentric
        // ovals around the TOP), longitude = azimuth around the
        // pole; +longitude with time = counter-clockwise from above.
        float nx = relS.x / sr;
        float ny = relS.y / sr;
        float r2n = nx * nx + ny * ny;
        float nz = sqrt(max(1.0 - r2n, 0.0));      // toward viewer
        // pole axis: tilted toward the viewer by poleTilt (Y-slot
        // perspective) so the north polar region shows as an oval
        // at the top of the sphere
        float nyP = ny * cos(poleTilt) + nz * sin(poleTilt);
        float nzP = nz * cos(poleTilt) - ny * sin(poleTilt);
        float nxP = nx;
        float polar = acos(clamp(nyP, -1.0, 1.0)); // 0 at N pole
        float lonP = atan(nxP, nzP);
        {
            // LATITUDE bands = parallel rings around the pole
            // (classic Jupiter/Saturn look), with a gentle single-
            // lobe zonal drift: the whole band pattern rotates
            // (counter-clockwise from above the pole) as time
            // advances. No longitude harmonics -> no pole saddle /
            // figure-8 artifact.
            float bandPhase = polar * 16.0 + lonP * 1.0 + t * 0.55;
            float band = 0.5 + 0.5 * sin(bandPhase);
            // secondary softer banding for richness
            band = band * 0.75 + 0.25
                 * (0.5 + 0.5 * sin(polar * 30.0 - t * 0.8 + lonP));
            // storm strength: the PLANET's own rhythm — beat-driven
            // (not treble; the rings own the band voices)
            float storm = mix(0.18, 0.55, clamp(beat, 0.0, 1.0))
                        * band;
            vec3 stormCol = mix(u_cPlIn, u_cPlOut, band);
            colS += stormCol * storm * smoothstep(sr * 1.02, sr * 0.9,
                                                   dsS) * 1.1;
        }

        // ---- ring system: per-ring state + T STYLE ----
        // Each ring is a SOLID annulus (never a hairline) that
        // uses the SAME per-band state as the SOLAR orbits
        // (u_satrad radius, u_satsquish wave, u_satcym flash).
        // The T slot (u_style) restyles the rings like it restyles
        // the orbits — rings stay rings (annuli around Saturn):
        //   0 CLASSIC     thin glowing outline ("line" look)
        //   1 COLOR FILL  soft translucent filled annulus
        //   2 RIBBONS     thick neon band with an energy flow
        //   3 PARTICLES   bead chain circling the ring
        //   4 COMET ARCS  bright head + fading tail, rotating
        // R (u_opt[3]) scales the response: at CHILL/NORMAL the
        // rings hold near rest; HOT/WILD opens the knocks up.
        float rgate = min(max((u_opt[3] - 0.8) / 1.6, 0.0), 1.0);
        for (int rj = 0; rj < 5; rj++) {
            float fr = float(rj);
            // per-ring plane squish (from its own band)
            float sqR = u_satsquish[rj];
            vec2 rqR = vec2(relS.x, relS.y / max(sqR, 0.08));
            float rdR = length(rqR);
            // per-ring radius expansion (its band's swell)
            float rrad = sr * (1.45 + 0.19 * fr) * u_satrad[rj];
            // band extent
            float rIn = rrad - sr * 0.055;
            float rOut = rrad + sr * 0.055;
            // filled band mask (1 inside the annulus)
            float inBand = smoothstep(rIn - sr * 0.012, rIn, rdR)
                         * (1.0 - smoothstep(rOut, rOut + sr * 0.012,
                                             rdR));
            // bright rim at both edges + soft glow centre
            float edge = exp(-abs(rdR - rIn) / (sr * 0.014))
                       + exp(-abs(rdR - rOut) / (sr * 0.014));
            float glow = exp(-pow((rdR - rrad) / (sr * 0.09), 2.0));
            // Cassini gap: clean dark lane between band 2 and 3
            float gap = 1.0 - 0.85 * exp(-pow((rdR - sr * 2.03)
                                             / (sr * 0.055), 2.0));
            // near half a bit brighter (in front of the planet)
            float nearness = clamp(rqR.y * 0.5 + 0.5, 0.0, 1.0);
            // occlusion behind the planet's disc
            float behindPlanet = step(-0.0, -rqR.y)
                               * smoothstep(sr * 1.0, sr * 0.92, dsS);
            // hue: alternate around the ring system (warm/cool mix)
            vec3 rc = mix(u_cPlOut, u_cRing,
                          0.25 + 0.50 * fr / 4.0 + 0.15 * sin(fr * 2.3));
            // the ring's OWN band level + flash envelope
            float flash = u_satcym[rj];
            float angR = atan(rqR.y, rqR.x);
            // the ring's ink, styled by T (same five looks as SOLAR)
            float ink;
            if (u_style < 0.5) {
                // CLASSIC: thin glowing outline (the ring's rim as a
                // hairline); the annulus only faintly filled
                float rw = sr * 0.012;
                float line = exp(-abs(rdR - rrad) / rw);
                ink = line * (0.45 + 0.35 * nearness)
                    + inBand * 0.10;
            } else if (u_style < 1.5) {
                // COLOR FILL: soft translucent filled annulus —
                // the band is filled, glow inside, rim crisp
                ink = inBand * (0.30 + 0.30 * nearness)
                    + edge * 0.25 + glow * 0.20;
            } else if (u_style < 2.5) {
                // RIBBONS: thick neon band, brighter core + energy
                // flowing around the ring
                float flow = 0.75 + 0.25 * sin(angR * 4.0 - t * 2.2
                                               + fr);
                ink = (inBand * (0.55 + 0.25 * flow)
                       + glow * 0.45 * flow) * 1.15;
            } else if (u_style < 3.5) {
                // PARTICLES: bead chain circling the ring
                float beads = 26.0 + fr * 4.0;
                float bph = angR * beads / 6.2831853
                           - t * 0.55 + fr * 0.7;
                float bead = exp(-abs(fract(bph) - 0.5) * 14.0);
                float tw = 0.55 + 0.45 * sin(angR * 3.0 + fr * 1.7
                                             + t * 2.0);
                ink = inBand * bead * tw * 0.9 + glow * 0.12;
            } else {
                // COMET ARCS: bright head + fading tail, rotating
                float head = mod(angR - t * 1.1 - fr * 2.399, 6.2831853);
                float tail = exp(-head * 1.1);
                ink = inBand * tail * 1.1 + edge * 0.15;
            }
            // radial shimmer: fine texture in the band (ice grains),
            // drifting slowly in angle
            float grain = 0.72 + 0.28 * sin(rdR * 70.0
                                            + 3.0 * sin(angR * 3.0
                                                       + t * 0.5));
            // brightness: base + nearness + its own flash, and an
            // R-gated pulse on the ring's band (like SOLAR's)
            float rpulse = 1.0 + 0.30 * rgate * flash;
            float bright = ((0.42 + 0.25 * nearness) * grain
                            + 0.55 * flash) * rpulse;
            colS += rc * (ink * bright
                          + glow * flash * 0.5
                          + edge * 0.6 * (0.4 + 0.6 * flash) * 0.5)
                  * gap * (1.0 - behindPlanet)
                  * mix(0.55, 1.0, nearness);
        }

        // ---- Saturn's disc (opaque body over the rings) ----
        vec3 saturnDisc = vec3(0.0);   // disc colour (hoisted: moons use it)
        {
            // flat comic-ish disc: body colour + band tones, rim
            float disk = 1.0 - smoothstep(sr * 0.98, sr * 1.0, dsS);
            // disc colour: base planet colour with SPHERE storm
            // banding (same pole-frame coordinates as the storms,
            // so the disc reads as the same sphere)
            float band = 0.5 + 0.5 * sin(polar * 16.0
                                        + lonP + t * 0.55);
            band = band * 0.75 + 0.25
                 * (0.5 + 0.5 * sin(polar * 30.0 - t * 0.8 + lonP));
            vec3 body = mix(u_cPlIn, u_cPlOut, 0.35 + 0.45 * band);
            // subtle limb darkening + bright rim
            float limb = smoothstep(sr * 1.0, sr * 0.90, dsS);
            saturnDisc = body * (0.70 + 0.45 * limb);
            float rim = exp(-abs(dsS - sr) / (sr * 0.035));
            saturnDisc += u_cPlOut * rim * 0.55;
            colS = mix(colS, saturnDisc, disk);
            // outer glow bloom around the silhouette
            colS += u_cPlOut * exp(-max(dsS - sr, 0.0) / (sr * 0.14))
                  * 0.30 * (1.0 - disk);
        }

        // ---- north-polar HEXAGON: Saturn's famous hexagonal storm
        // (Cassini image: a soft blue-grey hexagonal CAP at the very
        // top, with a thin bright rim, centred on the pole). It is a
        // FIXED FEATURE OF THE PLANET: it lives in the pole frame,
        // so it rotates WITH the planet — counterclockwise, same
        // sense as the storm swirl. Drawn as a TRUE hexagon SDF in
        // the cap plane (straight edges; a polar-form boundary
        // reads as a circle because its radius barely varies).
        {
            // cap-plane coordinates: the sphere normal's components
            // perpendicular to the pole axis (nxP east-west, nzP in
            // the cap plane). A regular hexagon around the origin
            // in this plane has straight edges.
            float hx = nxP;
            float hy = nzP;
            // planet's rotation: counterclockwise around the north
            // pole (same +longitude sense the storm swirl uses)
            float hexSpin = t * 0.4;
            float cs = cos(hexSpin), sn = sin(hexSpin);
            float xr = hx * cs + hy * sn;
            float yr = -hx * sn + hy * cs;
            float ax = abs(xr), ay = abs(yr);
            // regular hexagon SDF (flat-top), circumradius R
            float hR = 0.21;
            float hexSdf = max(ax * 0.8660254 + ay * 0.5, ay)
                         - hR * 0.8660254;
            float hexLine = exp(-abs(hexSdf) / 0.045);
            float hexIn = 1.0 - smoothstep(-0.05, 0.0, hexSdf);
            // Cassini look: slightly darker bluish cap inside, thin
            // bright rim; tinted from the palette so it stays in
            // the scene's colours
            vec3 capCol = mix(u_cRing, vec3(0.62, 0.72, 0.88), 0.55);
            vec3 rimCol = mix(u_cPlOut, u_cSun, 0.5);
            colS += (capCol * hexIn * 0.35 + rimCol * hexLine * 1.15)
                  * smoothstep(sr * 1.02, sr * 0.9, dsS)
                  * (0.8 + 0.5 * beat);
        }

        // ---- moons orbiting Saturn (on the tilted ring plane) ----
        for (int mj = 0; mj < 4; mj++) {
            float fm = float(mj);
            float mrad = sr * (2.6 + 0.55 * fm);
            float mph = t * (0.5 / (1.0 + 0.5 * fm)) + fm * 1.9;
            vec3 mwp = vec3(mrad * cos(mph), mrad * sin(mph) * planeSquish,
                            mrad * sin(mph));
            vec2 msp = sc + mwp.xy;
            // moon depth: far-side moons are hidden behind the disc
            float mfront = step(0.0, mwp.z);
            float md = length(p - msp);
            float mr = sr * (0.055 - 0.008 * fm);
            float mdisk = 1.0 - smoothstep(mr * 0.9, mr, md);
            float mglow = exp(-md / (mr * 3.0)) * 0.55;
            vec3 mc = mix(vec3(0.92, 0.89, 0.84), u_cPlIn, 0.25)
                    * (1.0 + 0.5 * rms);
            // disc occlusion: a far-side moon (and its glow) is
            // hidden wherever it overlaps Saturn's disc
            float discMask = 1.0 - smoothstep(sr * 0.98, sr * 1.0, dsS);
            float vis = mix(1.0 - discMask, 1.0, mfront);
            colS += mc * mglow * mix(0.6, 1.0, mfront) * vis;
            colS = mix(colS, mc, mdisk * mix(0.7, 1.0, mfront) * vis);
        }

        // ---- the sun: the SAME sun as SOLAR, just tiny (forced
        // perspective). Its pulse is its OWN rhythm (u_satsun) —
        // a slow mid-band swell envelope — so the sun, the planet
        // (beat thump) and the rings (per-band state) never pulse
        // in lockstep. It also bounces around a little: a lazy
        // wandering orbit around its home spot (different periods
        // on x and y so it traces a rosette), plus the Y-perspective
        // drift.
        {
            // home position from the Y perspective: edge-on view =
            // sun lower/left, top-down = higher/right
            vec2 sunHome = vec2((0.36 + 0.14 * u_tilt) * u_aspect,
                                0.10 + 0.28 * u_tilt);
            // bounce-around: two different frequencies -> a slow
            // wandering path (not a plain circle), amplitude ~5%
            // of the frame; the pulse makes the bounce a bit wider
            vec2 bounce = vec2(0.050 * sin(t * 0.31)
                               + 0.020 * sin(t * 0.77 + 1.3),
                               0.035 * sin(t * 0.43 + 0.7)
                               + 0.015 * sin(t * 0.91));
            vec2 sunP = sunHome + bounce * (1.0 + 0.4 * u_satsun);
            float sunRs = 0.021;                  // tiny far-away sun
            float dss = length(p - sunP);
            float sp = u_satsun;                  // independent pulse
            // ---- same sun formula as SOLAR mode, driven by sp ----
            float coronaS = exp(-dss / (sunRs * 2.0))
                          * (0.12 + 0.16 * sp);
            float coreS = exp(-max(dss - sunRs * 0.55, 0.0)
                              * (26.0 - 8.0 * sp));
            colS += u_cSun * (coreS * (0.50 + 0.30 * sp) + coronaS)
                  * 2.2;                          // scale up: the tone
                                               // map eats small-area light
            // bright visible disc + rim (so the tiny sun reads hot)
            float sdisk = 1.0 - smoothstep(sunRs * 0.92, sunRs, dss);
            colS = mix(colS, u_cSun * (1.5 + 0.7 * sp), sdisk);
            // faint lens flare rays (thin) from the tiny sun
            vec2 sr2 = p - sunP;
            float sAng = atan(sr2.y, sr2.x);
            float ray = pow(0.5 + 0.5 * cos(sAng * 6.0 + t * 0.5), 6.0)
                      * exp(-length(sr2) / (sunRs * 5.0));
            colS += u_cSun * ray * (0.18 + 0.15 * sp);
        }

        // tone map: same 1.6 shoulder as SOLAR (so Saturn never
        // exceeds the limits we just set in solar), then a gentle
        // lift so the scene reads brilliant without blowing out
        colS = colS / (1.0 + 1.6 * max(max(colS.r, colS.g), colS.b));
        colS = min(colS * 1.15, vec3(1.0));
        frag = vec4(colS, 1.0);
        return;
    }

    if (u_mode > 1.5) {
        // ---------- BOHR H: hydrogen atom ----------
        // A single hydrogen atom in the Bohr model: nucleus made of
        // one proton + one neutron (two alternate-colour balls, sun
        // logic — pulsing glow), one electron on one orbit ring.
        // The backdrop is more abstract than the solar mode.
        vec3 colB = vec3(0.0);
        vec2 q = p;

        // ---- abstract backdrop: soft colour fields + drifting
        // shimmer (more abstract than the space starfield) ----
        {
            float n1 = fbm(vec3(q * 1.6 + vec2(t * 0.03, 0.0),
                                t * 0.05));
            float n2 = fbm(vec3(q * 2.4 - vec2(0.0, t * 0.02), 7.3));
            colB += mix(u_cRing, u_cPlOut, 0.5) * n1 * n1 * 0.20;
            colB += u_cSun * n2 * n2 * 0.10;
            // slow concentric rings (quantum-ish standing waves)
            float rr = length(q);
            float wave = 0.5 + 0.5 * sin(rr * 40.0 - t * 0.6);
            colB += u_cRing * pow(wave, 8.0) * 0.06
                  * (0.5 + 0.5 * exp(-rr * 3.0));
        }

        // ---- nucleus: proton (blue) + neutron (grey), sun logic ----
        vec2 nc = vec2(0.0, 0.0);
        float nucR = 0.075 + 0.030 * bass + 0.012 * beat;
        // two balls side by side, jittering slightly (bound pair)
        vec2 pOff = vec2(cos(t * 0.9) * 0.045, sin(t * 0.9) * 0.045);
        vec2 nOff = -pOff;
        vec3 colProton = mix(vec3(0.20, 0.45, 1.0), u_cPlIn, 0.25);
        vec3 colNeutron = vec3(0.72, 0.72, 0.74);
        // shared glow
        float dnc = length(q - nc);
        colB += u_cSun * exp(-dnc / (nucR * 2.6))
              * (0.22 + 0.30 * rms + 0.25 * beat);
        // proton ball
        {
            vec2 pp = nc + pOff;
            float dpb = length(q - pp);
            float disk = 1.0 - smoothstep(nucR * 0.88, nucR,
                                          dpb);
            float glow = exp(-dpb / (nucR * 2.0))
                       * (0.40 + 0.40 * rms);
            colB += colProton * glow * 0.5;
            colB = mix(colB, colProton * (0.9 + 0.3 * rms), disk);
            colB += vec3(1.0) * exp(-length(q - pp
                                            + vec2(nucR * 0.35,
                                                   nucR * 0.35))
                                    / (nucR * 0.30)) * disk * 0.5;
        }
        // neutron ball
        {
            vec2 np = nc + nOff;
            float dnb = length(q - np);
            float disk = 1.0 - smoothstep(nucR * 0.88, nucR,
                                          dnb);
            float glow = exp(-dnb / (nucR * 2.0))
                       * (0.35 + 0.35 * rms);
            colB += colNeutron * glow * 0.4;
            colB = mix(colB, colNeutron * (0.85 + 0.25 * rms), disk);
            colB += vec3(1.0) * exp(-length(q - np
                                            + vec2(nucR * 0.35,
                                                   nucR * 0.35))
                                    / (nucR * 0.30)) * disk * 0.4;
        }

        // ---- one electron orbit (tilted ellipse) ----
        float orbA = 0.42;
        float orbSquish = 0.38;
        vec2 eq = vec2(q.x / orbA, q.y / (orbA * orbSquish));
        float eqd = length(eq);
        float ringD = abs(eqd - 1.0) * orbA;
        float eRing = exp(-ringD / 0.0035) * 0.55
                    + exp(-ringD / 0.022) * 0.12;
        colB += u_cRing * eRing * (0.5 + 0.4 * rms);

        // ---- electron: the one particle on the orbit ----
        {
            float thE = t * 1.3;                 // orbit phase
            vec3 ewp = vec3(orbA * cos(thE),
                            orbA * sin(thE) * orbSquish, 0.0);
            vec2 esp = ewp.xy;
            float frontE = step(0.0, sin(thE));
            float eR = 0.022 * (1.0 + 0.25 * rms + 0.2 * beat);
            float dep = length(q - esp);
            vec3 ecol = mix(vec3(0.55, 1.0, 0.75), u_cPlOut, 0.35);
            float eglow = exp(-dep / (eR * 3.5))
                        * (0.5 + 0.8 * rms + 0.6 * beat);
            float ebody = 1.0 - smoothstep(eR * 0.85, eR, dep);
            colB += ecol * eglow * mix(0.45, 1.0, frontE);
            colB = mix(colB, ecol * (1.0 + 0.3 * beat),
                       ebody * mix(0.6, 1.0, frontE));
            // electron glow halo behind the nucleus on the far leg
        }

        colB = colB / (1.0 + 1.15 * max(max(colB.r, colB.g),
                                        colB.b));
        frag = vec4(min(colB, vec3(1.0)), 1.0);
        return;
    }


    // ---------- backdrop ----------
    if (u_bgm > 0.5) {
        // NEBULA: faint fbm wash, mostly dark
        float n = fbm(vec3(p * 1.3, t * 0.03));
        col += u_cRing * n * n * 0.10;
    }
    // ---------- LIVING STARFIELD ----------
    // Three hashed layers with character: slow twinklers, fast
    // sparklers, and rare FLARE stars that pop bright with a
    // cross-spike and audio-reactive timing. Flares drift slowly
    // (galaxy rotation) so different regions of the sky light up.
    {
        // slow background drift so the sky isn't static
        vec2 drift = vec2(t * 0.004, -t * 0.002);

        // --- layer 1: slow twinklers (dense, dim) ---
        vec2 sg = p * 22.0 + drift;
        vec2 cid = floor(sg);
        vec2 cf = fract(sg) - 0.5;
        float h = hash21(cid);
        float star = step(0.92, h)
                   * smoothstep(0.28, 0.0, length(cf))
                   * (0.35 + 0.65 * sin(t * (1.0 + 3.0 * h)
                                        + h * 40.0) * 0.5 + 0.5);
        col += vec3(star) * (0.14 + 0.10 * rms);

        // --- layer 2: sparse bright sparklers ---
        vec2 sg2 = p * 41.0 + 13.7 - drift * 1.7;
        vec2 cid2 = floor(sg2);
        vec2 cf2 = fract(sg2) - 0.5;
        float h2 = hash21(cid2);
        float star2 = step(0.965, h2)
                    * smoothstep(0.22, 0.0, length(cf2))
                    * (0.4 + 0.6 * sin(t * (1.5 + 4.0 * h2)
                                       + h2 * 60.0) * 0.5 + 0.5);
        col += vec3(star2) * 0.30;

        // --- layer 3: FLARES — rare big pops with cross spikes ---
        // each cell rolls a flare clock: a cell goes off for ~0.5s
        // every (4..9)s, phase from its hash; treble energy and
        // beats make flares fire hotter
        vec2 sg3 = p * 9.0 - drift * 0.6;
        vec2 cid3 = floor(sg3);
        vec2 cf3 = fract(sg3) - 0.5;
        float h3 = hash21(cid3 + 71.3);
        // flare window: repeating cycle with random offset
        float cyc = fract(t / (4.0 + 6.0 * h3) + h3 * 7.0);
        float flareWin = smoothstep(0.92, 1.0, cyc)
                       * (1.0 - smoothstep(0.0, 0.06, cyc - 1.0));
        // only some cells ever flare (rarer than the window)
        float isFlare = step(0.82, h3);
        float fpop = flareWin * isFlare;
        // hot core + 4-point cross spike
        float core = smoothstep(0.16, 0.0, length(cf3));
        vec2 ax = abs(cf3);
        float cross = (smoothstep(0.035, 0.0, ax.y) + smoothstep(0.035, 0.0, ax.x))
                    * smoothstep(0.30, 0.05, max(ax.x, ax.y) + min(ax.x, ax.y));
        float fl = fpop * (core * 1.2 + cross * 0.7)
                 * (0.7 + 0.6 * u_ch[4] + 0.5 * beat);
        col += vec3(1.0, 0.97, 0.9) * fl * 0.55;
        // faint blue halo while flaring
        col += vec3(0.6, 0.75, 1.0) * fpop
             * smoothstep(0.45, 0.0, length(cf3)) * 0.18;
    }

    // ---------- geometry ----------
    float ang = u_tilt;
    float squish = max(sin(ang), 0.05);  // projected b/a of the ellipses
    float persp = 2.6;              // perspective strength

    // eccentricity gate (kept for reference; the CPU drives live
    // eccentricity via u_ecc now — no shader-side gate needed)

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
        float e = u_ecc[i];
        float rbar = eccRad(e, u_eccw[i], phi);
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
        // high-responsiveness pulse: rings breathe visibly with
        // their band (subtle at NORMAL, strong at HOT/WILD)
        float rpulse = 1.0 + 0.35 * clamp(u_opt[3] - 0.8, 0.0, 2.0)
                     * lvl;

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
        // split this ring's ink by depth: far half (behind the sun)
        // accumulates into col, near half (in front of the sun)
        // parks in frontAcc for re-add after the occluder
        float backMask = 1.0 - smoothstep(0.0, 0.35, q.y);
        float frontMask = smoothstep(0.0, 0.35, q.y);
        col += ringCol * backMask;
        frontAcc += ringCol * frontMask;
        if (u_epoch > 0.5) {
            // EPOCH OVERLAY (debug): re-stylize each ring's ink.
            // rw is local: the classic-branch line width isn't in
            // scope outside it (and shouldn't depend on the style).
            float erw = 0.0018 * (0.7 + 0.6 * nearness)
                      * (persp / (persp - a * rsquish));
            // 2 BLUEPRINT: dashed drafting line + survey ticks every
            //   30 degrees along the ellipse
            // 3 PHOSPHOR: single bright green trace
            // 4 POPART: heavy black outline
            if (u_epoch < 1.5) {
                float stroke = exp(-ringD / (erw * 5.0))
                             * (0.30 + 0.25 * nearness);
                vec3 ec = vec3(1.0, 0.55, 0.35) * stroke * depthDim;
                col += ec * backMask;
                frontAcc += ec * frontMask;
            } else if (u_epoch < 2.5) {
                float arclen = atan(q.y, q.x * ORB_STRETCH) * 30.0
                             + a * 40.0;
                float dash = step(0.5, fract(arclen / 0.045));
                vec3 ec = vec3(0.35, 0.65, 1.0)
                     * exp(-ringD / (erw * 1.6)) * dash * 0.55 * depthDim;
                // survey tick marks every 30 degrees
                float ta = atan(q.y, q.x * ORB_STRETCH);
                float tick = exp(-abs(fract(ta / 1.0472) - 0.5) * 40.0);
                ec += vec3(0.5, 0.8, 1.0)
                     * exp(-ringD / (erw * 0.9)) * tick * 0.4 * depthDim;
                col += ec * backMask;
                frontAcc += ec * frontMask;
            } else if (u_epoch < 3.5) {
                vec3 ec = vec3(0.1, 1.0, 0.25)
                     * exp(-ringD / (erw * 2.0)) * 0.65 * depthDim;
                col += ec * backMask;
                frontAcc += ec * frontMask;
            } else {
                vec3 ec = vec3(0.05)
                     * exp(-ringD / (erw * 2.4)) * 0.85 * depthDim;
                col += ec * backMask;
                frontAcc += ec * frontMask;
            }
            // pulse overlay: at HOT/WILD the ring ink flashes with
            // its band, colored — works across every epoch
            vec3 ep = rc * exp(-ringD / (erw * 6.0))
                 * (rpulse - 1.0) * 0.9 * depthDim;
            col += ep * backMask;
            frontAcc += ep * frontMask;
        }
    }

    // ---------- sun ----------
    float sunR = 0.085 + 0.035 * bass + 0.015 * beat;
    float ds = length(p);
    // corona: TIGHT halo (2x sun, not 3.2x) and much dimmer —
    // the old wide bright corona dominated half the frame
    float corona = exp(-ds / (sunR * 2.0)) * (0.12 + 0.14 * rms
                                              + 0.10 * beat);
    // core: tight gaussian
    float core = exp(-max(ds - sunR * 0.55, 0.0)
                     * (26.0 - 6.0 * beat));
    col += u_cSun * (core * (0.50 + 0.25 * rms) + corona);
    // tiny surface shimmer
    col += u_cSun * exp(-ds / sunR) * 0.10
         * (0.5 + 0.5 * fbm(vec3(p * 30.0, t * 0.8)));

    // POPART sun (epoch 4): flat comic sphere over the glow —
    // warm disc with the pulse of its own bass, black outline,
    // gloss dot. (Ray petals removed per feedback.)
    if (u_epoch > 3.5) {
        float pulse = 1.0 + 0.15 * bass + 0.06 * beat;
        float disk = 1.0 - smoothstep(sunR * 0.9 * pulse,
                                      sunR * pulse, ds);
        float outline = exp(-abs(ds - sunR * pulse)
                            / (sunR * 0.08));
        float gloss = exp(-length(p - vec2(-sunR * 0.3, sunR * 0.3))
                          / (sunR * 0.30));
        col = col * (1.0 - disk)
            + vec3(1.0, 0.85, 0.30) * disk * 0.95
            + vec3(0.02) * outline * 0.9
            + vec3(1.0) * gloss * 0.85;
    }

    // ---------- SUNBEAMS ----------
    // Volumetric god-rays streaming from the sun: broad soft spokes
    // that rotate slowly and breathe with the bass. All epochs.
    {
        float sa = atan(p.y, p.x);
        float sdist = ds;
        // two counter-rotating beam families (6 + 5 spokes) so the
        // pattern never simply spins rigidly
        float b1 = 0.5 + 0.5 * cos(sa * 6.0 + t * 0.21);
        float b2 = 0.5 + 0.5 * cos(sa * 5.0 - t * 0.16);
        float beams = max(b1 * b1, b2 * b2);
        // sharpen into rays, fade outward
        float beam = pow(beams, 3.0)
                   * smoothstep(sunR * 0.8, sunR * 1.6, sdist)
                   * (1.0 - smoothstep(sunR * 1.6, sunR * 6.5, sdist));
        // audio: bass swells the beams, beats surge them
        float beamGain = 0.07 + 0.20 * bass + 0.16 * beat;
        col += u_cSun * beam * beamGain;
    }

    // ---------- planets (8) ----------
    // Kepler flavor: inner planets orbit faster, omega ~ a^-1.5,
    // normalized so the innermost runs at the base speed.
    for (int i = 0; i < N_ORB; i++) {
        float fi = float(i);
        float a = orbR(fi) * u_rad[i];
        // same per-ring elevation as the ring test above
        float rang = u_tilt + u_rtilt[i];
        float e = u_ecc[i];
        float om = 0.55;                  // one constant rate for all
        float M = t * om + fi * 2.399;    // mean anomaly (uniform)
        // equation of center: planets race through perihelion and
        // drift at aphelion (first order in e)
        float phi = M + 2.0 * e * sin(M - u_eccw[i]);
        float rb = eccRad(e, u_eccw[i], phi);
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

        // per-planet energy: THE ENSEMBLE (always on, independent of
        // the R slot — the orbits may stay calm but the planets
        // always perform their roles):
        //   planets 0-3 (inner): BURN with the treble — high bands
        //     drive their glow hard, small and frantic
        //   Jupiter (4): BOUNCES and THUMPS with the beat — bass
        //     band + beat, biggest body on stage (never > the sun)
        //   Saturn (5) / Neptune (7): the DRUM SECTION — mid-band
        //     punches timed with beats (their mini-rings flash too)
        //   Uranus (6): steady mid-hi support, least dramatic
        float eInner = step(fi, 3.5);
        float eJup   = step(3.5, fi) * step(fi, 4.5);
        float eSat   = step(4.5, fi) * step(fi, 5.5);
        float eUra   = step(5.5, fi) * step(fi, 6.5);
        float eNep   = step(6.5, fi) * step(fi, 7.5);
        float treb = clamp(u_ch[4] * 1.6 + u_ch[3] * 0.7, 0.0, 1.4);
        float bassB = clamp(u_ch[0] * 2.0, 0.0, 1.4);
        float midB  = clamp(u_ch[2] * 1.8 + u_ch[1] * 0.8, 0.0, 1.4);
        float en = clamp(
            eInner * (treb * 3.2 + 0.8 * rms + 0.5 * beat)
          + eJup   * (bassB * 2.6 + 2.2 * beat + 0.4 * rms)
          + eSat   * (midB * 2.4 + 2.0 * beat)
          + eNep   * (midB * 2.4 + 2.0 * beat)
          + eUra   * (midB * 1.4 + treb * 1.0 + 0.6 * beat),
            0.0, 2.4);

        // size grading: small rocky inner planets; Jupiter (4) is
        // the giant of the system — bigger than everything but still
        // well under the sun's radius
        float prBase = 0.014 + 0.018 * pow(fi / float(N_ORB - 1), 1.4);
        prBase = mix(prBase, 0.052, eJup);   // Jupiter ~2.5x bigger
        prBase = min(prBase, 0.058);         // safety: sun is ~0.085+
        float pr = prBase * dk * (1.0 + 0.30 * en);
        float dim = mix(0.45, 1.0, front * 0.5 + 0.5);
        float dp = length(p - sp);
        // halo: tighter (2.2x, was 4x) and capped so stacking
        // planets can't flood the frame
        float halo = exp(-dp / (pr * 2.2)) * min(0.18 + 0.45 * en,
                                                 0.85);
        float body = exp(-max(dp - pr * 0.5, 0.0) * (30.0 - 6.0 * beat));
        vec3 pl = pc * (halo * dim + body * dim * min(0.9 + 0.9 * en,
                                                      2.0));
        // split planet light by depth: back-half light goes into col
        // (occluder will erase it), front-half light parks in
        // frontAcc (re-added after the occluder, on top of the sun)
        {
            col += pl * (1.0 - front);
            frontAcc += pl * front;
        }

        // ---- CYMBAL CRASH (Saturn 5 / Neptune 7) ----
        // On a high-band hit the planet SPLASHES like a struck
        // cymbal: an expanding shockwave ring, shimmering radial
        // spokes, and a bright burst — snapping out instantly and
        // ringing out with the crash envelope (u_cym[i]).
        float cym = u_cym[i];
        if (cym > 0.01) {
            vec2 rel = p - sp;
            float rd = length(rel);
            // expanding ring: radius races out over the crash life,
            // fading as it travels (the "wash")
            float waveR = pr * (1.2 + (1.0 - cym) * 6.0);
            float wave = exp(-abs(rd - waveR) / (pr * 0.55)) * cym;
            // shimmering radial spokes rotating as they expand
            float spokes = 0.5 + 0.5 * cos(atan(rel.y, rel.x) * 14.0
                                           + t * 6.0);
            float shimmer = pow(spokes, 2.0)
                          * smoothstep(pr * 0.6, pr * 1.1, rd)
                          * (1.0 - smoothstep(waveR * 0.6, waveR * 1.5,
                                              rd)) * cym;
            // hot burst right on the body, strongest at the hit
            float burst = exp(-rd / (pr * 1.3)) * cym * cym;
            vec3 cy = mix(pc, vec3(1.0), 0.55)
                    * (wave * 0.5 + shimmer * 0.35 + burst * 0.8);
            col += cy * (1.0 - front);
            frontAcc += cy * front;
        }

        // EPOCH planet overlays (debug): restyle the planet body.
        // No darkening moat: art paints directly over the scene.
        // Depth-aware: the planet's OWN art (disc/outline/gloss/
        // mini-rings) commits to col or frontAcc depending on
        // whether the planet is behind/in front of the sun.
        if (u_epoch > 0.5) {
            // collect the epoch art for this planet into a local
            vec3 art = vec3(0.0);
            float erase = 0.0;   // 1 where art REPLACES the scene
            if (u_epoch < 1.5) {
                // STORYBOOK: flat matte disc + cream rim, tiny 4pt
                // sparkle star when its band is loud
                float disk = 1.0 - smoothstep(pr * 0.85, pr, dp);
                float rim = exp(-abs(dp - pr) / (pr * 0.12));
                art = vec3(0.95, 0.80, 0.55) * disk * 0.9
                    + vec3(1.0, 0.95, 0.8) * rim * 0.8;
                erase = max(erase, disk);
                float spk = exp(-abs(fract(atan(p.y - sp.y,
                                               p.x - sp.x)
                                           + t * 0.7 + fi) - 0.5) * 8.0)
                          * step(0.4, en);
                art += vec3(1.0, 0.9, 0.6) * spk * 0.5 * dim;
            } else if (u_epoch < 2.5) {
                // BLUEPRINT: hollow circle with crosshair ticks
                float ring = exp(-abs(dp - pr) / (pr * 0.10));
                float cr = exp(-(abs(p.x - sp.x) + abs(p.y - sp.y))
                               / (pr * 0.06));
                art = vec3(0.5, 0.85, 1.0)
                    * (ring * 0.9 + cr * 0.35);
            } else if (u_epoch < 3.5) {
                // PHOSPHOR: blip — bright core + faint ring, dim
                float blip = exp(-dp / (pr * 0.8));
                art = vec3(0.2, 1.0, 0.3)
                    * (blip * (1.2 + 0.8 * en)
                       + exp(-abs(dp - pr) / (pr * 0.2)) * 0.25);
            } else {
                // POPART: flat comic disc, black outline, single
                // white gloss dot upper-left; disc size pulses with
                // its band so planets breathe with the music.
                // Saturn (i==5) wears mini-rings in its plane;
                // Neptune (i==7) wears the same mini-rings rotated
                // 90 degrees (vertical hoop). Both react to their
                // band like the main rings (flash + spread).
                float pulse = 1.0 + 0.18 * en;
                float disk = 1.0 - smoothstep(pr * 0.9 * pulse,
                                              pr * pulse, dp);
                float outline = exp(-abs(dp - pr * pulse)
                                    / (pr * 0.09));
                float gloss = exp(-length(p - sp
                                          + vec2(pr * 0.35, pr * 0.35))
                                  / (pr * 0.28));
                art = pc * disk * 0.95
                    + vec3(0.02) * outline * 0.9
                    + vec3(1.0) * gloss * 0.85;
                erase = max(erase, disk);

                // ---- mini planetary rings (Saturn / Neptune) ----
                float isSat = step(4.5, fi) * step(fi, 5.5);
                float isNep = step(6.5, fi) * step(fi, 7.5);
                float hasRings = max(isSat, isNep);
                if (hasRings > 0.5) {
                    // ring plane: Saturn lies in its orbit plane
                    // (elliptical on screen, flattened by sin(rang)
                    // like every other orbit); Neptune's is rotated
                    // 90 degrees: a tall vertical ellipse (x squashed
                    // instead of y)
                    vec2 rel = p - sp;
                    float sq = max(sin(rang), 0.05);
                    vec2 rq = (isNep > 0.5)
                            ? vec2(rel.x / max(sq, 0.01), rel.y)
                            : vec2(rel.x, rel.y / max(sq, 0.01));
                    float rd = length(rq);
                    // 3 mini-bands, audio-pumped: their radius and
                    // brightness follow the planet's band like the
                    // main rings react to theirs
                    for (int mj = 0; mj < 3; mj++) {
                        float mjr = pr * (1.45 + 0.28 * float(mj))
                                  * (1.0 + 0.10 * en);
                        float md = abs(rd - mjr);
                        float mw = pr * 0.085;
                        float mline = exp(-md / mw);
                        float mflash = 0.35 + 0.65 * en
                                     + 0.5 * beat;
                        art += mix(pc, vec3(1.0), 0.3)
                             * mline * mflash * 0.5;
                    }
                }
            }
            // commit: back-side planets are erased+drawn into col
            // (occluder covers them), front-side planets into
            // frontAcc (drawn on top of the sun)
            col = col * (1.0 - erase * (1.0 - front))
                + art * (1.0 - front);
            frontAcc = frontAcc * (1.0 - erase * front)
                     + art * front;
        }

        // comet trail behind the planet (same eccentric curve,
        // earlier mean anomalies so the trail follows the path)
        for (int j = 1; j <= 6; j++) {
            float fj = float(j);
            float tM = M - fj * 0.07;
            float tphi = tM + 2.0 * e * sin(tM - u_eccw[i]);
            float trb = eccRad(e, u_eccw[i], tphi);
            vec3 wt = vec3(a * trb * cos(tphi),
                           a * trb * sin(tphi) * sin(rang),
                           a * trb * sin(tphi) * cos(rang));
            wt.x *= ORB_STRETCH;     // stretch to match the planet path
            vec2 st = project(wt, persp);
            float fade = exp(-fj * 0.5) * (0.3 + 0.4 * en);
            float dt = length(p - st);
            vec3 tl = pc * exp(-dt / (pr * 0.55)) * fade * dim * 0.22;
            col += tl * (1.0 - front);
            frontAcc += tl * front;
        }
    }

    // softer additive heat: given how much light this scene now
    // stacks (rings + planets + beams + starfield), the tone map
    // shoulder compresses hard and the whole frame breathes
    col = col / (1.0 + 1.6 * max(max(col.r, col.g), col.b));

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

    // ---------- SOLAR OCCLUDER (last) ----------
    // The sun is opaque: anything behind it (planets, orbit lines,
    // trails, beams) is hidden by its disc. The occluder color is
    // epoch-aware; a glow rim keeps the corona reading through.
    // NOTE: the frame was already tone-mapped above, so the
    // occluder's own light (sun disc, rim, restored front ink)
    // must pass through the same shoulder so it sits in the same
    // range as everything else instead of gliding over it.
    {
        float occlR = sunR * (u_epoch > 3.5 ? 0.92 : 1.0);
        float od = ds - occlR;
        float occl = 1.0 - smoothstep(0.0, 0.0022, od);
        vec3 sunCore = (u_epoch > 3.5)
            ? vec3(1.0, 0.85, 0.30) * 0.95          // POPART comic
            : u_cSun * (0.55 + 0.45 * rms);         // glowing star
        vec3 rim = u_cSun * exp(-max(od, 0.0) * 260.0)
                 * (0.5 + 0.5 * rms + 0.4 * beat);
        // compress the occluder light through the same shoulder
        vec3 occlLight = sunCore * occl + rim * (1.0 - occl)
                       + frontAcc;
        float L = max(max(occlLight.r, occlLight.g), occlLight.b);
        occlLight /= (1.0 + 1.6 * L);
        // erase the disc, then add the compressed front ink
        col = col * (1.0 - occl) + occlLight;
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
        self._epoch = 4                # style epoch: boot into POPART
        self._tilt_v = [0.0] * N_ORBITS  # per-ring tilt velocity
        self._ecc = [0.0] * N_ORBITS   # per-ring live eccentricity
        self._eccw = [0.0] * N_ORBITS  # per-ring perihelion direction
        self._cym = [0.0] * N_ORBITS   # per-ring cymbal crash envelope
        self._cym_last_hi = [0.0] * N_ORBITS  # hi-band rise detector
        self._last_beat_e = 0.0        # beat rising-edge detector
        # ---- SATURN mode state (5 rings + sun pulse) ----
        self._sat_rad = [1.0] * 5      # per-ring radius multiplier
        self._sat_sq = [0.30] * 5      # per-ring plane squish (y/x)
        self._sat_cym = [0.0] * 5      # per-ring flash envelope
        self._sat_last_hi = [0.0] * 5  # hi-band rise detector
        self._sat_sun = 0.0            # sun pulse (independent rhythm)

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

        # ---- beat detection (rising edge) ----
        try:
            beat_e = max(0.0, min(1.5, float(getattr(
                app, "last_beat", 0.0))))
        except Exception:
            beat_e = 0.0
        beat_hit = beat_e >= 0.25 and beat_e > self._last_beat_e
        self._last_beat_e = beat_e

        # ---- per-ring frequency tilt: KNOCK + EASE HOME ----
        # Beats knock each ring's nod about the east-west axis;
        # between hits every ring constantly eases back to level
        # (spring). Responsiveness scales the knock strength.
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
            # impulse on the beat's rising edge: louder band ->
            # harder knock
            if beat_hit and gate > 0.0:
                knock = (TILT_KNOCK * gate * dirn
                         * min(1.0, lvl * TILT_LEVEL_GAIN)
                         * beat_e)
                self._tilt_v[k] += knock
            # ALWAYS ease toward level (spring): pull ~ springK *
            # angle; velocity damped. Net: knocked out of whack on
            # hits, constantly recovering in between.
            self._tilt_v[k] -= SPRING_K * self._tilt[k] * dt
            self._tilt_v[k] *= math.exp(-SPRING_DAMP * dt)
            self._tilt[k] += self._tilt_v[k] * dt
            # hard clamp so extreme material can't flip the fan
            self._tilt[k] = max(-TILT_MAX, min(TILT_MAX,
                                               self._tilt[k]))

        # ---- per-ring EQ expansion ----
        if gate <= 0.0:
            self._rad = [1.0] * N_ORBITS
        else:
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

        # ---- per-ring eccentricity: KNOCK + EASE HOME ----
        # Beats throw each ring's orbit out of circular; a spring
        # always pulls the eccentricity back to zero (perfect
        # circle). Responsiveness (gate) scales the knock. The
        # perihelion direction re-rolls on strong knocks so the oval
        # points somewhere new each time.
        for k in range(N_ORBITS):
            if EQ_BAND_REVERSED:
                x = 4.0 - k * 4.0 / (N_ORBITS - 1)
            else:
                x = k * 4.0 / (N_ORBITS - 1)
            lo = int(math.floor(x))
            hi = min(lo + 1, 4)
            lvl = bands[lo] + (bands[hi] - bands[lo]) * (x - lo)
            if beat_hit and gate > 0.0:
                self._ecc[k] = min(ECC_KNOCK_MAX, self._ecc[k]
                                   + ECC_KNOCK * gate
                                   * min(1.0, lvl * TILT_LEVEL_GAIN)
                                   * beat_e
                                   * (0.6 + 0.8 * random.random()))
                if self._ecc[k] > 0.04 and random.random() < 0.5:
                    self._eccw[k] = 6.2831853 * random.random()
            # always easing home to a perfect circle
            self._ecc[k] *= math.exp(-ECC_RELAX * dt)

        # ---- cymbal crashes: Saturn (5) / Neptune (7) ----
        # High-band transients (hi-hat / ride / crash hits) fire an
        # instant splash envelope on the drum-section planets: snaps
        # to full on the hit, rings out with a shimmering decay.
        # The crash response fades out below CYM_GATE_LO so at CHILL
        # the section plays quietly (gentle twinkle only).
        for k in (5, 7):
            x = 4.0 - k * 4.0 / (N_ORBITS - 1)  # reversed band pos
            lo = int(math.floor(x))
            hi = min(lo + 1, 4)
            lvl = bands[lo] + (bands[hi] - bands[lo]) * (x - lo)
            hi_drive = min(1.0, lvl * CYM_LEVEL_GAIN)
            # high-band transient: fast rise in the highs this frame
            hi_rise = max(0.0, hi_drive - self._cym_last_hi[k])
            self._cym_last_hi[k] = hi_drive
            # fire the envelope on a detected high transient
            if hi_rise > CYM_TRIG and beat_e > self._last_beat_e:
                self._cym[k] = max(self._cym[k],
                                   min(1.0, hi_drive * 1.3))
            # decay: fast initial splash-out, long shimmer tail
            self._cym[k] *= math.exp(-CYM_DECAY * dt)
            # R gate: crashes fade out below CYM_GATE_LO
            cgate = min(max((resp - CYM_GATE_LO)
                            / (CYM_GATE_HI - CYM_GATE_LO), 0.0), 1.0)
            self._cym[k] *= cgate

        # ---- SATURN mode: rings react like the SOLAR orbits ----
        # 5 rings, each mapped to a band the SAME way the Solar rings
        # are (inner = highs, outer = bass, reversed EQ mapping):
        #   - per-ring RADIUS expansion from its band (u_satrad)
        #   - per-ring PLANE SQUISH (wave-like tilt of the ring plane
        #     from its band, so the rings fan out at their own angle
        #     instead of all pulsing as one)
        #   - per-ring FLASH envelope on hi-band transients
        # R RESPONSIVENESS gates the knocks exactly like SOLAR:
        # CHILL/NORMAL hold the rings at rest; HOT/WILD open the
        # radius + squish knocks up. The planet keeps its own beat
        # thump and the sun has its own pulse — three separate
        # rhythms, never in lockstep.
        for k in range(5):
            if EQ_BAND_REVERSED:
                x = 4.0 - k * 4.0 / 4.0
            else:
                x = k * 4.0 / 4.0
            lo = int(math.floor(x))
            hi = min(lo + 1, 4)
            lvl = bands[lo] + (bands[hi] - bands[lo]) * (x - lo)
            # radius: rest + kick scaled by band energy AND the R
            # gate (same shape as SOLAR's RAD_MAX pull)
            tgt = 1.0 + 0.16 * gate * min(1.0, lvl * 2.4)
            cur = self._sat_rad[k]
            tau = 0.35 if tgt > cur else 1.1
            self._sat_rad[k] = cur + (tgt - cur) * min(dt / tau, 1.0)
            # squish: rest 0.30, band opens the plane up (towards
            # face-on) and it eases back — R-gated like the radius.
            sqt = 0.30 + 0.22 * gate * min(1.0, lvl * 2.2)
            self._sat_sq[k] += (sqt - self._sat_sq[k]) \
                * min(dt / 0.5, 1.0)
            # flash envelope on hi-band transients (cymbal-style)
            hi_drive = min(1.0, lvl * CYM_LEVEL_GAIN)
            hi_rise = max(0.0, hi_drive - self._sat_last_hi[k])
            self._sat_last_hi[k] = hi_drive
            if hi_rise > CYM_TRIG and beat_e > self._last_beat_e:
                self._sat_cym[k] = max(self._sat_cym[k],
                                       min(1.0, hi_drive * 1.3))
            self._sat_cym[k] *= math.exp(-CYM_DECAY * dt)
            self._sat_cym[k] *= cgate

        # ---- SATURN sun: its own third pulse ----
        # A slow independent breathing envelope (not the beat, not
        # the ring bands): driven by mid-band swells with a longer
        # attack/release so the sun shimmers on its own rhythm.
        sdrv = min(1.0, max(0.0, bands[2] * 1.6 + bands[3] * 0.6))
        stau = 0.9 if sdrv > self._sat_sun else 1.6
        self._sat_sun += (sdrv - self._sat_sun) * min(dt / stau, 1.0)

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
        try:
            self._set(prog, "u_ecc",
                      tuple(float(v) for v in self._ecc))
            self._set(prog, "u_eccw",
                      tuple(float(v) for v in self._eccw))
        except Exception:
            self._set(prog, "u_ecc", (0.0,) * N_ORBITS)
            self._set(prog, "u_eccw", (0.0,) * N_ORBITS)
        self._set(prog, "u_epoch", float(self._epoch))
        try:
            self._set(prog, "u_cym",
                      tuple(float(v) for v in self._cym))
        except Exception:
            self._set(prog, "u_cym", (0.0,) * N_ORBITS)
        self._set(prog, "u_bgm",
                  float(int(round(app.mode_value(2))) % 2))
        # Q mode: 0 SOLAR / 1 SATURN / 2 BOHR H
        self._set(prog, "u_mode",
                  float(int(round(app.mode_value(0))) % 3))
        # SATURN ring state (5 rings) + independent sun pulse
        try:
            self._set(prog, "u_satrad",
                      tuple(float(v) for v in self._sat_rad))
            self._set(prog, "u_satsquish",
                      tuple(float(v) for v in self._sat_sq))
            self._set(prog, "u_satcym",
                      tuple(float(v) for v in self._sat_cym))
        except Exception:
            self._set(prog, "u_satrad", (1.0,) * 5)
            self._set(prog, "u_satsquish", (0.30,) * 5)
            self._set(prog, "u_satcym", (0.0,) * 5)
        self._set(prog, "u_satsun", float(self._sat_sun))

    # ---- DEBUG style-epoch cycler (TEMPORARY, SPACE) ----
    # Consumes the clear-canvas SPACE binding while this scene is
    # active (input.py's on_clear_key scene intercept). Cycle: 4
    # POPART (default boot) -> 0 CURRENT -> 1 STORYBOOK ->
    # 2 BLUEPRINT -> 3 PHOSPHOR -> back to 4. Delete with the epoch
    # block before release.
    EPOCH_NAMES = ["CURRENT", "STORYBOOK", "BLUEPRINT", "PHOSPHOR",
                   "POPART"]

    def on_clear_key(self, app):
        self._epoch = (self._epoch + 1) % len(self.EPOCH_NAMES)
        app.preset_toast("EPOCH %d %s" % (self._epoch,
                                          self.EPOCH_NAMES[self._epoch]))
        return True

    def action_slot_label(self, slot):
        return "-"
