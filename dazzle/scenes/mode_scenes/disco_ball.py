# dazzle/scenes/mode_scenes/disco_ball.py
#
# MIRROR BALL — a faceted sphere of mirror tiles, lit by sweeping club
# spotlights. Each facet catches the light when a beat-aligned beam passes
# over it; band 0 (bass) lights the deep floor-facing facets, higher bands
# flicker the top half. Beat flash sweeps a spotlight around the ball.
#
# The ball reads like a chrome mirror ball (bright tile lattice, dark
# glassy tiles, long soft light rays), and each active spotlight casts a
# scatter of small glowing colour dots around the ball that spin with its
# rotation.
#
# Rendered as an analytic sphere impostor in the fragment shader; facet
# grid via cell hashing. No geometry stage, cheap and portable.
#
# CONTROLS:
#   (Q) VIEW     [ SPIN | ZOOM | GRID | PAIR ] — how the ball is presented
#                SPIN = normal rotation, ZOOM = camera pushed into the ball,
#                GRID = ball flattened into a full-screen tile grid,
#                PAIR = a second ball orbiting the main one behind
#   (W) COLOR    [ SILVER | GOLD | PRISM | NEON | RANDOM ]
#   (E) BG       [ VOID | BALLROOM | FLOOR GLOW ]
#   (R) RESPONSE [ CALM | NORMAL | HOT | WILD ] — sparkle gain
#   (T) SHOW     [ ORBS | BEAMS | LASERS | PARTY ]
#                ORBS = flying light balls, BEAMS = ray fan,
#                LASERS = beams that hit and reflect off the ball,
#                PARTY = all of them plus the underlight
#   (Y) DENSITY  [ SPARSE | FINE | FINER | FINEST ] — tile grid density
#
from ..base import (Scene, COMMON_GLSL, INTERACT_UNIFORMS,
                    standard_opts, MODE, COLOR, BACKGROUND, RESPONSIVENESS,
                    contextual)

# ---- Geometry -----------------------------------------------------------
FACET_COLS = 14.0           # mirror tiles around the equator (larger tiles)
FACET_ROWS = 10.0           # mirror tiles pole to pole
FACET_GIRT = 0.07           # thin dark seams between tiles (subtle grid)
SPHERE_R = 0.36             # ball radius in screen units

# ---- Light rig ------------------------------------------------------------
LIGHT_SWEEP_HZ = 0.5        # scan-mode sweep speed
PULSE_FLASH_CAP = 0.55      # PULSE mode whole-ball flash ceiling (flash-safe)
MADNESS_STROBE_HZ = 7.0     # MADNESS strobe rate (brightness stays capped)
LIGHT_BRIGHT = 0.85         # spotlight peak brightness

# ---- Audio response ---------------------------------------------------------
TOP_BAND_GAIN = 1.4         # treble -> top-half facet flicker gain
IDLE_GLINT = 0.06           # baseline glint so the ball always shimmers
ENERGY_SPIN_GAIN = 0.8      # overall energy eases spin up

# ---- Ball look (mirror-facet lighting) ---------------------------------------
TILE_LIGHT_BASE = 0.35      # tile brightness in silence (dark glassy mirror)
TILE_LIGHT_ENERGY = 1.35    # extra tile brightness from live energy (u_rms)
LATTICE_GAIN = 0.85         # brightness of the bright silver tile-edge lattice
LATTICE_RIM_BOOST = 0.9     # extra lattice brightness toward the rim (db1 look)
RAY_GAIN = 0.55             # brightness of the long radial light rays
RAY_LEN = 1.15              # ray length in screen units
RAY_BUMP = 0.45             # extra ray brightness at high energy
RAY_COUNT = 18.0            # beams in the radial ray fan (glitter rays; not the Y-slot count)
RAY_SPREAD = 0.9            # angular spread of the ray fan around the highlight (radians)
HOLD_SECS = 3.5             # beam hold duration on one spot before switching (3-5 s)

# ---- Look ---------------------------------------------------------------------
HUE_SPIN_HZ = 0.05          # RANDOM palette rotation speed
SHOULDER_GAIN = 0.40        # global soft shoulder (contract §5)
OUT_CEIL = 0.90             # nothing clips to pure white (contract §4)
MASTER_GAIN = 0.95          # master output gain (scaled by u_s[3] glow)

# ---- Cast light dots (db2 look) -------------------------------------------------
DOT_GAIN = 1.05             # brightness of the cast colour dots
DOT_RADIUS = 0.030          # dot core radius in screen units
DOT_HALO = 2.6              # halo size relative to the dot core
DOT_COUNT = 1.0             # dot density multiplier (scaled by complexity)
DOT_SPIN = 1.0              # how strongly the dot field spins with the ball
RING_TILT = 0.45            # equator ring tilt (0 = flat line, 1 = full circle)
DENSITY_MIN = 1.0           # Y-slot tile density at FINE (the 14x10 grid)
DENSITY_RANGE = 1.6         # Y-slot density range (MICRO adds this: ~36x26)


FRAG_SRC = """
#version 330
""" + INTERACT_UNIFORMS + """
out vec4 frag;
in vec2 v_uv;
""" + COMMON_GLSL + """

const float TAU = 6.283185307179586;
const float PI = 3.14159265358979;
const float SHLD = """ + str(SHOULDER_GAIN) + """;
const float CEIL = """ + str(OUT_CEIL) + """;
const float FCOLS = """ + str(FACET_COLS) + """;
const float FROWS = """ + str(FACET_ROWS) + """;
const float GIRT = """ + str(FACET_GIRT) + """;
const float SR = """ + str(SPHERE_R) + """;
const float SWEEP_HZ = """ + str(LIGHT_SWEEP_HZ) + """;
const float FLASH_CAP = """ + str(PULSE_FLASH_CAP) + """;
const float STROBE_HZ = """ + str(MADNESS_STROBE_HZ) + """;
const float LIGHT_BR = """ + str(LIGHT_BRIGHT) + """;
const float TOPG = """ + str(TOP_BAND_GAIN) + """;
const float IDLE_G = """ + str(IDLE_GLINT) + """;
const float ESPIN = """ + str(ENERGY_SPIN_GAIN) + """;
const float HUE_SPIN = """ + str(HUE_SPIN_HZ) + """;
const float MGAIN = """ + str(MASTER_GAIN) + """;
const float TLB = """ + str(TILE_LIGHT_BASE) + """;
const float TLE = """ + str(TILE_LIGHT_ENERGY) + """;
const float LATT = """ + str(LATTICE_GAIN) + """;
const float LATR = """ + str(LATTICE_RIM_BOOST) + """;
const float RAYG = """ + str(RAY_GAIN) + """;
const float RAYL = """ + str(RAY_LEN) + """;
const float RAYB = """ + str(RAY_BUMP) + """;
const float RAYN = """ + str(RAY_COUNT) + """;
const float RAYS = """ + str(RAY_SPREAD) + """;
const float HOLDT = """ + str(HOLD_SECS) + """;
const float DOTG = """ + str(DOT_GAIN) + """;
const float DOTR = """ + str(DOT_RADIUS) + """;
const float DOTH = """ + str(DOT_HALO) + """;
const float DOTCNT = """ + str(DOT_COUNT) + """;
const float DOTSPIN = """ + str(DOT_SPIN) + """;
const float RTILT = """ + str(RING_TILT) + """;
const float DENSLO = """ + str(DENSITY_MIN) + """;
const float DENSHI = """ + str(DENSITY_MIN + DENSITY_RANGE) + """;

vec3 pal(float pi, float x, float seed) {
    if (pi < 0.5)      return mix(vec3(0.35,0.38,0.45), vec3(0.95,0.97,1.0), x); // SILVER
    else if (pi < 1.5) return mix(vec3(0.45,0.28,0.08), vec3(1.0,0.88,0.55), x); // GOLD
    else if (pi < 2.5) return hsv(fract(0.6 + x*0.45 + u_s[1] + u_time*0.03), 0.7, 1.0);  // PRISM
    else if (pi < 3.5) return mix(vec3(0.05,0.10,0.30), vec3(0.20,0.75,1.0), x); // NEON
    return hsv(fract(seed + x*0.6 + u_s[1] + u_time*HUE_SPIN), 0.6, 1.0);        // RANDOM
}

// spotlight direction helper (still used by rig presets)
vec3 light_dir(float k, float n, float t) {
    float base = t * SWEEP_HZ * TAU / max(n, 1.0);
    float ph = base + k * TAU / n + u_beat * TAU * 0.25;
    return normalize(vec3(cos(ph), 0.25 + 0.4 * sin(t * 0.7 + k * 2.1), sin(ph)));
}

// ---- real 3D beam geometry -----------------------------------------------
// The virtual camera sits at CAMZ looking down +z; each pixel is a ray.
// beamHit returns the 3D distance from the pixel's camera-ray to a beam
// segment (origin po, direction pd, usable length len); att fades the
// beam along its travel so distant stretches die out naturally.
const float CAMZ = -1.6;

float beamHit(vec3 ro, vec3 rd, vec3 po, vec3 pd, float len,
              out float att) {
    vec3 w0 = ro - po;
    float b = dot(rd, pd);
    float d = dot(rd, w0);
    float e = dot(pd, w0);
    float den = max(1.0 - b * b, 1e-4);
    float tCam = (e * b - d) / den;      // param along the camera ray
    float sBeam = e + tCam * b;          // param along the beam
    tCam = max(tCam, 0.0);
    sBeam = clamp(sBeam, 0.0, len);
    vec3 pA = ro + rd * tCam;
    vec3 pB = po + pd * sBeam;
    att = exp(-sBeam * 0.35);
    return length(pA - pB);
}

void main() {
    float t = u_time * clamp(u_s[0], 0.1, 3.0);
    vec2 uv = v_uv - 0.5;
    uv.x *= u_res.x / u_res.y;
    float r = length(uv);
    float gain = u_opt[3];
    float energy = clamp(u_rms * gain, 0.0, 1.5);
    float bp = pow(u_beat, 1.5);          // beat envelope, shared throughout
    // camera ray through this pixel: origin at the virtual camera, each
    // pixel a unit direction — all beam effects use this real geometry
    vec3 ro = vec3(0.0, 0.0, CAMZ);
    vec3 rd = normalize(vec3(uv, -CAMZ));
    // Steady one-direction spin: the rate NEVER follows audio — perfectly
    // even rotation, no twitching back and forth. Q slot = VIEW mode.
    float spd = 0.55;
    float spin = t * spd;
    float cs = cos(spin);
    float sn = sin(spin);
    float view = u_opt[0];

    // how many lights (T rig): SPOT=1 PAIR=2 QUAD=4 CLUB=8
    float nl = (u_opt[4] < 0.5) ? 1.0 : (u_opt[4] < 1.5) ? 2.0
             : (u_opt[4] < 2.5) ? 4.0 : 8.0;
    float rigMode = u_opt[4];

    vec3 col = vec3(0.0);

    // ---- cast light dots: light balls shot out from the ball (T: ORBS) ----
    // Each orb is re-born at the ball's surface and flies outward along its
    // own radius (a fixed 3D direction), then loops. phase in [0,1): small =
    // just left the ball, near 1 = far out. So the ball continually throws
    // new light balls that stream away radially; a stretched glow trails
    // back toward the ball to sell the "shooting out" motion. Orbs heading
    // toward the viewer (z>0) are drawn in front of the ball, others behind.
    float show = u_opt[4];                    // ORBS/BEAMS/LASERS/PARTY
    vec3 dotsBack = vec3(0.0);
    vec3 dotsFront = vec3(0.0);
    if (show < 0.5 || show > 2.5) {
    int nOrbs = int(clamp(36.0 * DOTCNT * mix(0.7, 1.6, clamp(u_s[2], 0.0, 1.0)),
                          16.0, 64.0));
    for (int k = 0; k < 64; k++) {
        if (k >= nOrbs) break;
        float fk = float(k);
        float a0 = hash11(fk * 3.17 + 1.3) * TAU;
        float rr0 = hash11(fk * 7.9 + 4.2);
        // per-orb loop phase: continually recycles from 0 -> 1
        float phase = fract(t * (0.35 + 0.5 * hash11(fk * 5.7 + 2.1))
                            + hash11(fk * 2.3 + 9.1));
        // radial direction (fixed per orb). Every third orb is a
        // camera-dive: its direction tilts strongly toward the viewer, so
        // it flies at the camera, blooms wide and washes past. The rest
        // scatter sideways/backwards as before.
        float dive = step(0.5, fract(fk / 3.0));           // 0 sideways, 1 dive
        float zx = mix(sin(a0), 0.75 + 0.25 * hash11(fk * 6.1 + 3.3), dive);
        vec3 dir = normalize(vec3(cos(a0) * (1.0 - 0.8 * dive),
                                  sin(a0) * RTILT * (1.0 - 0.6 * dive),
                                  zx));
        // distance: starts at the ball surface, flies out to ~2.2x radius
        float rr = SR * (1.02 + phase * (1.1 + 1.1 * rr0));
        vec3 p3 = dir * rr;
        float persp = 1.0 / (1.0 - p3.z * 0.55);          // near = bigger & closer
        vec2 pos = vec2(p3.x, p3.y) * persp;
        // orb shrinks a little as it flies out, and fades at the end of life
        float rad = DOTR * persp * (1.0 + 0.9 * (1.0 - phase)) * 0.6;
        float dd = length(uv - pos);
        if (dd > rad * 6.0) continue;
        float zn = dir.z;                              // -1 far .. +1 near
        float diffuse = smoothstep(-0.2, 0.9, zn);
        // camera-dives: small bright highlight that expands but never
        // becomes a huge soft disc — cap the bloom, keep a bead-like core
        float diveBloom = diffuse * diffuse * (0.6 + 0.8 * dive);
        // stretch the orb into a streak pointing back along its radius
        vec2 radial = normalize(vec2(dir.x, dir.y) * persp + vec2(1e-4));
        vec2 rel = uv - pos;
        float along = dot(rel, radial);
        float across = length(rel - radial * along);
        float streak = exp(-(along * along) / (rad * rad * 1.2)
                           - (across * across) / (rad * rad * 0.20));
        float core = smoothstep(rad, rad * mix(0.55, 0.15, diffuse), dd)
                   * (1.0 - 0.45 * diffuse) * (1.0 - 0.3 * diveBloom);
        float halo = exp(-dd * dd / (rad * rad * DOTH
                                     * (1.0 + 2.2 * diffuse + 1.4 * diveBloom)));
        float haloW = mix(0.22, 0.85, diffuse) * (1.0 - 0.35 * diveBloom);
        float fade = smoothstep(1.0, 0.75, phase);     // fade out at end of life
        float tw = 0.75 + 0.25 * sin(t * (2.0 + 3.0 * hash11(fk * 2.3))
                                     + fk * 1.7);
        vec3 dc = hsv(fract(hash11(fk * 4.9 + 0.7) * 7.3
                            + 0.15 * u_s[1]), 0.85, 1.0);
        float vis = (0.45 + 0.55 * energy) * tw * fade * (0.55 + 0.45 * zn);
        vec3 c = dc * (core + halo * haloW
                       + streak * 0.95) * vis * 1.35;
        if (p3.z < 0.0) dotsBack += c * 0.55;   // farther = dimmer
        else            dotsFront += c;
    }
    }                                        // end ORBS gate
    dotsBack *= DOTG * (0.45 + 0.6 * gain);
    dotsBack = dotsBack / (1.0 + dotsBack);
    col += dotsBack;

    // ---- light rig (T slot): beams from along the bottom, real geometry ---
    // Every beam originates from a point along the bottom of the room (a
    // row of off-screen uplights). Each beam strikes ONE facet tile on the
    // ball's front hemisphere and reflects off the TRUE sphere normal in
    // 3D; beams are 3D segments measured against the pixel's camera ray.
    // A beam holds steady on its spot for HOLDT secs while the ball turns
    // beneath it, then switches off and a new one takes over.
    float beamGate = (show > 0.5 && show < 2.5) ? 1.0 : 0.35;
    vec3 flareSum = vec3(0.0);                  // weighted hit-point sum
    float flareW = 0.0;
    float beams = 0.0;
    int nB = 8;
    for (int k = 0; k < 12; k++) {
        if (k >= nB) break;
        float fk = float(k);
        float cycLen = HOLDT + 0.8;
        float slot = floor(t / cycLen + hash11(fk * 11.3 + 5.2));
        float ph = fract(t / cycLen + hash11(fk * 11.3 + 5.2));
        float on = smoothstep(0.0, 0.08, ph) * (1.0 - smoothstep(0.88, 0.96, ph));
        // origin: along the bottom, off screen, spread across the floor
        vec3 em3 = vec3(-1.6 + 3.2 * (fk + 0.5) / float(nB), -1.15, 0.4);
        // hit point: on the ball's front hemisphere, fixed per slot
        float hitA = hash11(slot * 7.77 + fk * 3.71) * PI - PI * 0.5
                   + 0.35 * sin(slot * 2.3 + fk);
        float hz = 0.25 + 0.4 * hash11(slot * 5.19 + fk * 1.7);
        vec3 hn3 = normalize(vec3(cos(hitA), sin(hitA), hz));
        vec3 hp3 = hn3 * SR;                    // ON the sphere surface
        // incident segment: floor emitter -> sphere hit
        vec3 inc3 = normalize(hp3 - em3);
        // reflect off the TRUE sphere normal; always leaves away
        vec3 refl3 = reflect(inc3, hn3);
        if (dot(refl3, hn3) < 0.0) refl3 = -refl3;
        // broad soft beams: true 3D ray-to-ray distance from this pixel
        float attI, attR;
        float dInc = beamHit(ro, rd, em3, inc3, distance(em3, hp3), attI);
        float dRef = beamHit(ro, rd, hp3, refl3, 3.0, attR);
        float beam = exp(-dInc * dInc * 260.0) * attI
                   + exp(-dRef * dRef * 260.0) * attR;
        beams += beam * on;
        // flare anchors at the held hit point, weighted by its gate
        flareSum += hp3 * on;
        flareW += on;
    }
    beams *= beamGate * 0.5 * (0.45 + 0.35 * gain) * (0.55 + RAYB * energy)
           * (0.6 + 0.4 * u_beat);
    beams = beams / (1.0 + beams);
    col += mix(vec3(0.85, 0.92, 1.0), pal(u_opt[1], 0.5, u_seed), 0.35) * beams;

    // hot specular highlight at the held beams' hit point, projected to
    // screen from the real 3D position on the sphere
    if (flareW > 1e-3) {
        vec2 flp = flareSum.xy / flareW * (1.0 / (1.0 - flareSum.z / flareW * 0.4));
        float hd = length(uv - flp);
        float flare = exp(-hd * hd / (SR * SR * 0.09));
        flare *= (0.55 + 1.3 * energy + 0.9 * u_beat) * (0.6 + gain);
        col += vec3(0.92, 0.96, 1.0) * flare;
    }

    // ---- the ball ---------------------------------------------------------
    // Q VIEW mode transforms the sampling coordinate:
    //   SPIN  = the ball as-is at screen centre
    //   ZOOM  = camera inside the ball: each pixel is a view direction at
    //           the mirrored interior; facets sweep past continuously
    //   GRID  = the sphere unwrapped flat: a full-screen mirror-tile wall
    //   PAIR  = ball at centre plus a smaller ball orbiting behind it
    vec2 buv = uv;                    // coordinate used to sample the ball
    float bR = SR;                    // effective ball radius at that coord
    bool inBall = true;               // does this pixel hit the ball body?
    vec2 pairNear = vec2(0.0);        // PAIR: near-ball centre (screen)
    vec2 pairFar = vec2(0.0);         // PAIR: far-ball centre (screen)
    float pairNearR = SR * 0.72;      // PAIR: near-ball radius
    float pairFarR = SR * 0.72;       // PAIR: far-ball radius
    if (view > 0.5 && view < 1.5) {
        // ZOOM: pixel -> view direction inside the ball. The camera looks
        // forward from near the centre; the interior facet field spins with
        // the ball so the whole screen slides like a mirror tunnel.
        vec2 d2 = uv / SR;                    // normalised screen direction
        vec3 vd = normalize(vec3(d2, 0.55));  // forward-view direction
        vec3 rv = vec3(cs * vd.x + sn * vd.z, vd.y, -sn * vd.x + cs * vd.z);
        // sample the interior facet field by the swept direction
        buv = rv.xy * 0.9;
        bR = 1.0;                             // every pixel is "inside"
    } else if (view > 1.5 && view < 2.5) {
        // GRID: unwrap the full sphere surface to the whole screen
        buv = (uv + vec2(0.5)) * vec2(2.4, 1.2);   // lon/lat sheet
        bR = 1.0;
    } else if (view > 2.5) {
        // PAIR: two equal balls mutually orbiting their shared midpoint in
        // a plane tilted INTO the screen. Angle oa swings each ball along
        // an ellipse whose minor axis is depth: when a ball's z > 0 it is
        // nearer the camera (larger radius, brighter); z < 0 recedes.
        // The main ball branch below samples the NEAR ball; the FAR ball
        // is composited afterwards.
        float oa = spin * 0.7;
        float ox = cos(oa);                    // shared orbit x (screen)
        float oz = sin(oa);                    // shared orbit depth (-1..1)
        pairNear = vec2(ox * 0.62, oz * 0.10);   // ball A screen pos
        pairNearR = SR * (0.72 + 0.26 * oz);     // bigger when near
        pairFar = -pairNear;                     // ball B is antipodal
        pairFarR = SR * (0.72 - 0.26 * oz);
        buv = uv - pairNear;                     // sample around ball A
        bR = pairNearR;
    }
    float rb = length(buv);
    if (inBall && rb < bR * 1.02) {
        vec3 n;
        if (view > 0.5 && view < 2.5) {
            // ZOOM/GRID: buv is an interior view direction; sample the
            // facet field on a virtual dome so normals stay well-defined
            n = normalize(vec3(buv, 0.55 + sqrt(max(1.0 - rb * rb, 0.05))));
        } else {
            // analytic sphere hit; view normal with z toward the viewer
            float z = sqrt(max(bR * bR - rb * rb, 0.0));
            n = normalize(vec3(buv, z + 1e-4));
        }

        // rotate the normal around Y by the ball spin
        vec3 rn = vec3(cs * n.x + sn * n.z, n.y, -sn * n.x + cs * n.z);

        // mosaic of active mirror tiles: each facet has its own brightness
        // and slight tint variation; seams are a whisper, not black lines
        float dens = mix(DENSLO, DENSHI, u_opt[5]);   // Y slot: tile density
        float phi = atan(rn.z, rn.x) / TAU + 0.5;              // 0..1 longitude
        float theta = acos(clamp(rn.y, -1.0, 1.0)) / 3.14159;  // 0=poletop 1=bottom
        vec2 fc = vec2(phi * FCOLS * dens, theta * FROWS * dens);
        vec2 fid = floor(fc);
        vec2 flc = fract(fc);
        float grout = max(abs(flc.x - 0.5), abs(flc.y - 0.5)) * 2.0;
        // ultra-soft seam: only the innermost 12% darkens, and only slightly
        float seam = smoothstep(0.82, 1.0, grout) * 0.30;

        // per-facet seed: stable per tile, NO rapid re-roll (glassy calm,
        // not glitter-noise); tracks the ball's rotation implicitly via fid
        float gseed = hash21(fid);
        // per-tile activity variance: the mosaic feel — neighbouring tiles
        // catch light differently even under the same beam
        float bvar = 0.62 + 0.38 * hash21(fid + 43.7);

        // lat-dependent band weighting: theta 1 = bottom of the ball, so
        // bass lights the floor-facing facets (contract: bottom = bass)
        float bandmix = clamp(theta * 2.0, 0.0, 0.999);
        float bl = (bandmix < 0.2) ? u_ch[4]
                 : (bandmix < 0.4) ? u_ch[3]
                 : (bandmix < 0.6) ? u_ch[2]
                 : (bandmix < 0.8) ? u_ch[1] : u_ch[0];
        float bl_treble = (u_ch[3] + u_ch[4]) * 0.5;
        float glint = max(bl, bl_treble * TOPG * theta) + IDLE_G;

        // lighting: beams rise from along the bottom, strike the ball's
        // face, and reflect off the sphere. Each holds steady for HOLDT
        // seconds on its spot while the ball rotates beneath it, then
        // switches to a new spot. Lit = sum of held beams near their hits.
        float lit = 0.0;
        for (int k = 0; k < 12; k++) {
            if (float(k) >= nl) break;
            float fk = float(k);
            float slot = floor(t / (HOLDT + 0.8) + hash11(fk * 11.3 + 5.2));
            float ph = fract(t / (HOLDT + 0.8) + hash11(fk * 11.3 + 5.2));
            float on = smoothstep(0.0, 0.08, ph)
                     * (1.0 - smoothstep(0.88, 0.96, ph));
            float hitA = hash11(slot * 7.77 + fk * 3.71) * PI - PI * 0.5
                       + 0.35 * sin(slot * 2.3 + fk);
            vec3 hn3 = normalize(vec3(cos(hitA), sin(hitA), 0.35));
            vec3 hp3 = hn3 * SR;
            vec2 hp2 = hp3.xy;
            vec2 em2 = vec2(-1.6 + 3.2 * (fk + 0.5) / float(nl), -1.15);
            vec2 inc2 = normalize(hp2 - em2);
            float dInc = abs(dot(uv - em2, vec2(-inc2.y, inc2.x)));
            float sInc = dot(uv - em2, inc2);
            float incSeg = step(0.0, sInc) * step(sInc, distance(em2, hp2));
            vec3 em3 = vec3(em2, -0.5);
            vec3 inc3 = normalize(hp3 - em3);
            vec3 refl3 = reflect(inc3, hn3);
            if (dot(refl3, hn3) < 0.0) refl3 = -refl3;
            // spot brightness: broad pool around the struck facet that
            // rolls across the ball as it spins under the held beam
            float face = max(dot(rn, hn3), 0.0);
            float pool = exp(-(1.0 - face) * 9.0);
            float segHit = incSeg * exp(-dInc * dInc * 260.0);
            lit = max(lit, (pool + segHit * 0.6) * on);
        }

        // mirror-facet brightness: base tile is dark glass, energized tiles
        // and beam hits flare; smooth specular by energy — no twitching
        float tileBase = TLB + TLE * energy * gain;
        float facetLight = (tileBase + lit * LIGHT_BR)
                         + glint * (0.4 + TLE * energy) * gain;

        // mosaic: per-tile brightness variance, whisper seams, tint spark
        vec3 pc = pal(u_opt[1], gseed, u_seed);
        vec3 silver = mix(vec3(0.72, 0.78, 0.86), vec3(0.95, 0.98, 1.0), gseed);
        vec3 ballCol = pc * facetLight * bvar
                     + silver * facetLight * 0.30 * bvar
                     - seam * facetLight;
        ballCol = ballCol / (1.0 + ballCol * 0.7);        // soft shoulder

        if (view > 0.5 && view < 2.5) {
            // ZOOM/GRID: full-screen mirror wall; slight vignette only
            col = ballCol * (1.0 - 0.25 * length(uv));
        } else if (view > 2.5) {
            // PAIR: the main branch drew the NEAR ball. Composite the FAR
            // ball only where the near ball doesn't already cover it.
            float pd = length(uv - pairFar);
            if (pd > rb - 1e-3 && pd < pairFarR * 1.02) {
                vec2 fv = uv - pairFar;
                float fr = length(fv);
                float fz = sqrt(max(pairFarR * pairFarR - fr * fr, 0.0));
                vec3 fn = normalize(vec3(fv, fz + 1e-4));
                vec3 frn = vec3(cs * fn.x + sn * fn.z, fn.y,
                                -sn * fn.x + cs * fn.z);
                float fphi = atan(frn.z, frn.x) / TAU + 0.5;
                float fth = acos(clamp(frn.y, -1.0, 1.0)) / PI;
                vec2 ffc = vec2(fphi * FCOLS * dens, fth * FROWS * dens);
                float fgrout = max(abs(fract(ffc.x) - 0.5),
                                   abs(fract(ffc.y) - 0.5)) * 2.0;
                float fseam = smoothstep(0.82, 1.0, fgrout) * 0.30;
                vec2 ffid = floor(ffc);
                float fbvar = 0.62 + 0.38 * hash21(ffid + 43.7);
                float fgseed = hash21(ffid);
                float fbase = TLB + TLE * energy * gain
                            + lit * LIGHT_BR * 0.6;
                vec3 fsilver = mix(vec3(0.72, 0.78, 0.86),
                                   vec3(0.95, 0.98, 1.0), fgseed);
                vec3 fcol = pal(u_opt[1], fgseed, u_seed)
                          * (fbase + 0.4 * energy) * fbvar
                          + fsilver * (fbase + 0.4 * energy) * 0.30 * fbvar
                          - fseam * fbase;
                fcol = fcol / (1.0 + fcol * 0.7);
                fcol *= smoothstep(pairFarR * 1.02, pairFarR * 0.70, fr);
                col = mix(col, fcol * 0.62, smoothstep(rb * 1.0, rb * 0.98, rb));
            }
        } else {
            // rim darken so the ball reads spherical (scales with the
            // effective ball radius — fixes PAIR's distorted twin)
            ballCol *= smoothstep(bR * 1.02, bR * 0.72, rb);
            col = ballCol;                                // ball over backdrop
        }
    }

    // ---- front pass: near-side orbs draw over the ball --------------------
    dotsFront *= DOTG * (0.45 + 0.6 * gain);
    dotsFront = dotsFront / (1.0 + dotsFront);
    col += dotsFront;

    // ---- FX (Y slot): underlight (kept; lasers moved to the SHOW slot) -----
    // OFF=none | UNDER=club underlight bouncing off the ball's underside
    // LASER=reflective lasers instead of UNDER | BOTH=both
    float fx = u_opt[5];
    if (fx > 0.5 && fx < 2.5) {
        // UNDER: a bright hot spot below the ball throws light back up;
        // the ball's lower half catches it as a warm bounce glow
        float under = exp(-(uv.y + SR * 1.35) * (uv.y + SR * 1.35) * 90.0);
        under *= (0.35 + 0.65 * bp) * (0.6 + gain);
        col += pal(u_opt[1], 0.15, u_seed) * vec3(1.0, 0.75, 0.45) * under * 0.9;
        // bounce sheen on the underside of the ball itself
        float underBall = exp(-((uv.y + SR * 0.55) * (uv.y + SR * 0.55)) * 60.0)
                        * smoothstep(SR * 1.02, SR * 0.9, r);
        col += pal(u_opt[1], 0.15, u_seed) * vec3(1.0, 0.8, 0.55)
             * underBall * (0.25 + 0.5 * bp);
    }

    // ---- reflective lasers (SHOW: LASERS or PARTY), real geometry ----------
    // 2-3 lasers, each with its own off-screen vertex, gated on/off with
    // the rhythm. A beam enters, strikes a FACET TILE on the ball's front
    // hemisphere, and reflects off the TRUE sphere normal in 3D; beams are
    // 3D segments measured against the pixel's camera ray, so they read as
    // physically beamed and bounced. The reflected beam takes the struck
    // tile's hue blended with the beam's own (yellow + blue -> green),
    // resampled live as the ball spins tiles under the hit point.
    if (show > 1.5) {
        for (int k = 0; k < 3; k++) {
            float lk = float(k);
            // steady hold: locked on its spot for HOLDT secs, then off
            float cycLen = HOLDT + 0.8;
            float slot = floor(t / cycLen + hash11(lk * 9.7 + 3.1));
            float ph = fract(t / cycLen + hash11(lk * 9.7 + 3.1));
            float gate = smoothstep(0.0, 0.08, ph)
                       * (1.0 - smoothstep(0.88, 0.96, ph));
            // hit point: on the ball's front hemisphere, fixed per slot
            float ha = hash11(slot * 5.41 + lk * 3.7) * TAU;
            float he = 0.25 + 0.55 * hash11(slot * 6.7 + lk * 8.2 + 2.0);
            vec3 n3 = normalize(vec3(cos(ha) * cos(he), sin(he),
                                     sin(ha) * cos(he)));
            vec3 hit3 = n3 * SR;
            // facet tile under the hit, in the BALL'S rotating frame (same
            // rn rotation as the render) -> resamples as the ball spins
            vec3 rhn = vec3(cs * n3.x + sn * n3.z, n3.y,
                            -sn * n3.x + cs * n3.z);
            float hphi = atan(rhn.z, rhn.x) / TAU + 0.5;
            float hth = acos(clamp(rhn.y, -1.0, 1.0)) / PI;
            float ldens = mix(DENSLO, DENSHI, u_opt[5]);   // same Y density
            vec2 hfc = floor(vec2(hphi * FCOLS, hth * FROWS) * ldens);
            float hgseed = hash21(hfc + 43.7);
            vec3 tileCol = pal(u_opt[1], hgseed, u_seed);
            float tmx = max(tileCol.r, max(tileCol.g, tileCol.b));
            float tmn = min(tileCol.r, min(tileCol.g, tileCol.b));
            float thue = fract((tmx == tileCol.b)
                               ? (4.0 + (tileCol.r - tileCol.g)
                                  / max(tmx - tmn, 1e-4))
                               : (tmx == tileCol.g)
                               ? (2.0 + (tileCol.b - tileCol.r)
                                  / max(tmx - tmn, 1e-4))
                               : ((tileCol.g - tileCol.b)
                                  / max(tmx - tmn, 1e-4)) / 6.0);
            // each laser's own off-screen vertex, positioned on the far
            // side of the room from the hit
            float emA = ha + PI + (hash11(lk * 5.3 + 2.9) - 0.5) * 1.2
                      + 0.1 * sin(t * 0.25 + lk);
            float emR = 2.4 + 0.6 * hash11(lk * 7.1 + 4.4);
            vec3 em3 = vec3(cos(emA) * emR, sin(emA) * emR, -0.3);
            // 3D incidence and TRUE sphere reflection, leaving away
            vec3 inc3 = normalize(hit3 - em3);
            vec3 refl3 = reflect(inc3, n3);
            if (dot(refl3, n3) < 0.0) refl3 = -refl3;
            // thin sharp beams against the pixel's camera ray
            float attI, attR;
            float dInc = beamHit(ro, rd, em3, inc3, distance(em3, hit3), attI);
            float dRef = beamHit(ro, rd, hit3, refl3, 3.0, attR);
            float beam = exp(-dInc * dInc * 2600.0) * attI
                       + exp(-dRef * dRef * 2600.0) * attR;
            // hit glow at the struck tile, projected to screen
            float hpersp = 1.0 / (1.0 - hit3.z * 0.4);
            vec2 hitP = hit3.xy * hpersp;
            float hitGlow = exp(-distance(uv, hitP) * distance(uv, hitP)
                                / (SR * SR * 0.012));
            // colour rule: in-stroke = beam hue, out-stroke = hue average
            // of beam and struck tile (yellow + blue -> green)
            float bhue = fract(lk / 3.0 + 0.15 * u_s[1]);
            vec2 hv = vec2(cos(TAU * bhue), sin(TAU * bhue))
                    + vec2(cos(TAU * thue), sin(TAU * thue));
            float rhue = fract(atan(hv.y, hv.x) / TAU);
            vec3 beamCol = hsv(bhue, 0.9, 1.0);
            vec3 reflCol = hsv(rhue, 0.9, 1.0);
            col += (beamCol * exp(-dInc * dInc * 2600.0) * attI * 0.8
                    + reflCol * exp(-dRef * dRef * 2600.0) * attR * 0.9
                    + reflCol * hitGlow * 1.2)
                 * gate * (0.5 + gain);
        }
    }

    // ---- background (E), pulsing with the main beat ----
    if (u_opt[2] < 0.5) {
        col += vec3(0.006, 0.006, 0.010) * (1.0 + bp);                 // VOID
    } else if (u_opt[2] < 1.5) {                                       // BALLROOM
        float wall = 0.05 + 0.10 * exp(-abs(uv.y - 0.45) * 3.0);
        col += pal(u_opt[1], 0.2, u_seed) * wall * (0.5 + bp * 1.2);
    } else {                                                           // FLOOR GLOW
        float floorl = exp(-abs(uv.y + 0.55) * 4.0);
        col += pal(u_opt[1], 0.35, u_seed) * floorl * (0.12 + bp * 0.9
                                                       + u_ch[0] * 0.35);
    }

    col *= MGAIN * clamp(u_s[3], 0.3, 2.0);
    col = col / (1.0 + SHLD * max(max(col.r, col.g), col.b));
    frag = vec4(clamp(col, vec3(0.0), vec3(CEIL)), 1.0);
}
"""

W_LABELS = ["SILVER", "GOLD", "PRISM", "NEON", "RANDOM"]
W_VALUES = [0.0, 1.0, 2.0, 3.0, 4.0]
E_LABELS = ["VOID", "BALLROOM", "FLOOR GLOW"]
E_VALUES = [0.0, 1.0, 2.0]
SPIN_LABELS = ["SPIN", "ZOOM", "GRID", "PAIR"]
SPIN_VALUES = [0.0, 1.0, 2.0, 3.0]
SHOW_LABELS = ["ORBS", "BEAMS", "LASERS", "PARTY"]
SHOW_VALUES = [0.0, 1.0, 2.0, 3.0]
Y_LABELS = ["FINE", "FINER", "FINEST", "MICRO"]
Y_VALUES = [0.0, 0.33, 0.66, 1.0]


class DiscoBallScene(Scene):
    scene_id = "disco"
    display_name = "Disco Ball"
    FRAG_SRC = FRAG_SRC
    default_params = (1.0, 0.55, 0.5, 1.1)

    OPTS = standard_opts(
        MODE("VIEW", SPIN_LABELS, SPIN_VALUES),
        color=COLOR("COLOR", W_LABELS, W_VALUES),
        background=BACKGROUND("BG", E_LABELS, E_VALUES),
        extra4=contextual("SHOW", SHOW_LABELS, SHOW_VALUES),
        extra5=contextual("DENSITY", Y_LABELS, Y_VALUES),
    )
