# dazzle/scenes/starfield.py
# 5: STARFIELD VORTEX — v6 "Feeding Stars". A deep star field and
# nebula backdrop (kept plain — no global distortions) with roaming
# FEEDING ORBS: plasma spots bound to the rhythm bands that pull star
# particles into visible inflow trajectories, saturate, and detonate.
#
# CONTROLS (QWERTY):
#   Q ORB LOOK  — PLASMA / HIDDEN / LENS / SUNSPOT / CRYSTAL /
#                 STORMCELL. Each look also carries its own BURST
#                 style (nova ring / silent scatter / lens pulse /
#                 double ring / shatter spikes / lightning burst).
#   W RECOLOR   — action: SOLID <-> GRADIENT hue scheme, fresh roll
#   E SPIN      — STATIONARY (spiral OFF) / ROTATE / SWIRL / CYCLONE
#                 / GALAXY (spiral-arm field only)
#   R STREAK    — DOTS / SHORT / LONG / COMET — particle motion-streak
#   T NEBULA    — VOID / HAZE / GLOW / INFERNO backdrop
#   Y ORBS      — 1 ORB / 2 ORBS / 5 ORBS / 8 ORBS / BURST.
#                 BURST: ONE huge orb that feeds fast, detonates
#                 spectacularly, then vanishes for ORB_RESPAWN_S
#                 seconds before reappearing.
#
# SILENCE: orbs dim to embers and feeding stops — the scene relaxes
# into floating through stars and gas. Nothing ever goes fully blank.
#
# PERFORMANCE: particles are cell-sampled in-shader (one particle per
# cell, 3 parallax layers); orb state (8 vec4 + 8 float) is the only
# per-frame upload. No extra passes.
import math
import random

import numpy as np

from pyglet.window import key as K

from ..base import Scene, COMMON_GLSL, INTERACT_UNIFORMS

# ------------------------------------------------------------------
# NAMED CONSTANTS — tuning dials.
# ------------------------------------------------------------------

ORB_POOL = 8                # shader array size (max Y count)
ORB_CHARGE_MAX = 1.0        # detonate at this charge
ORB_DET_DECAY = 0.20        # charge left after a nova
ORB_DET_DURATION = 1.1      # shockwave lifetime (s)
ORB_MIN_BRIGHT = 0.12       # ember floor in silence
ORB_SAT = 0.75
ORB_DET_LOCKOUT = 0.8       # min seconds between one orb's novas
ORB_FEED_RATE = 0.85        # band level -> charge per second
ORB_BEAT_BOOST = 0.20       # extra charge per beat
ORB_RESPAWN_S = 6.0         # BURST mode absence after detonation
ORB_BURST_RADIUS = 2.1      # BURST orb size multiplier
ORB_BIG_DET_MULT = 1.6      # BURST shock ring brightness mult
NOVA_RAD_VAR = 0.30         # ring max radius varies +-30% per nova
NOVA_POS_JITTER = 0.035     # ring centre drifts up to this (uv) per nova
NOVA_SZ_JITTER = 0.45       # ring thickness/softness varies (hash)

# per-orb roam clocks (audio-independent): ellipse semi-axes, rates
# per-orb z-depth: stable random scale per orb slot (depth cue)
_ORB_Z = None                  # filled lazily at init

ORB_ROAM_RX = (0.30, 0.24, 0.28, 0.20, 0.33, 0.26, 0.31, 0.23)
ORB_ROAM_RY = (0.20, 0.26, 0.16, 0.24, 0.18, 0.27, 0.17, 0.25)
ORB_ROAM_RATE = (0.11, 0.087, 0.143, 0.101, 0.076,
                 0.121, 0.093, 0.158)
ORB_ROAM_PHASE = (0.0, 1.3, 2.6, 3.9, 5.2, 0.7, 4.4, 2.0)

# Q LOOK presets
LOOK_NAMES = ["PLASMA", "HIDDEN", "LENS", "SUNSPOT", "CRYSTAL",
              "STORMCELL"]
LOOK_PLASMA = 0
LOOK_HIDDEN = 1
LOOK_LENS = 2
LOOK_SUNSPOT = 3
LOOK_CRYSTAL = 4
LOOK_STORM = 5
LENS_STRENGTH = 0.06        # backdrop lens displacement scale
LENS_FALLOFF = 6.0

# particle attraction
PART_CELL_SCALES = (34.0, 20.0, 12.0)   # cells across per layer
PART_SELECT = 0.55                       # sparsity (hash threshold)
PART_DOT_RAD = 0.10
PART_PULL = 0.45                         # max in-cell pull offset
PART_KICK = 0.55                         # nova outward kick (g units)
PART_STREAK = 0.8

# --- E SPIN ---
SPIN_GALAXY = 4.0                     # GALAXY slot value marker
SPIN_BASE = 0.25

# --- T NEBULA ---
NEBULA_PRESETS = [0.25, 0.7, 1.2, 1.8]  # VOID/HAZE/GLOW/INFERNO
NEBULA_A_FLOOR = 0.35
NEBULA_A_GAIN = 1.4
NEBULA_B_FLOOR = 0.22
NEBULA_B_GAIN = 1.0
NEBULA_RMS_FLOOR = 0.55
NEBULA_RMS_GAIN = 0.7
NEBULA_SCALE_A = 2.5
NEBULA_SCALE_B = 5.0
NEBULA_TIME_A = 0.15
NEBULA_TIME_B = 0.1
NEBULA_HUE_VAR = 0.5
NEBULA_HUE_OFF_B = 0.5

# --- field geometry (backdrop grid stars + galaxy arms) ---
TWIST_FOCAL = 2.5
TWIST_R_CLIP = 0.2
ARM_TIGHTNESS = 3.2
ARM_COUNT = 2.0
ARM_SHARP = 5.0
ARM_FLOW = 1.4
HUE_DRIFT = 0.01
LAYER_MIN_SCALE = 30.0
LAYER_MAX_SCALE = 4.0
LAYER_SCALE_DIV = 0.5
STAR_DOT_RAD = 0.09
STAR_OFFSET = 0.62             # full-cell random seat (was 0.25:
                               # near-lattice rhythm is gone)
STAR_STAGGER_JITTER = 0.18     # extra per-cell jitter on the seat
STAR_DEPTH_LAYERS = 3          # backdrop parallax layers
STAR_DEPTH_SCALE = 1.9         # z-depth size range multiplier
STAR_DEPTH_DIM = 0.55          # far stars are dimmer (depth cue)

# orb detonation z-depth (per orb, hashed once)
ORB_Z_MIN = 0.55               # deepest orb scale (smaller = farther)
ORB_Z_RANGE = 0.85             # nearest orbs full size
STAR_SELECT = 0.62
STAR_MIN_BRI = 0.55
STAR_GAIN = 1.2           # backdrop star brightness gain (shader)
STAR_TINT_A = (0.7, 0.8, 1.0)
STAR_TINT_MIX = 0.6
STAR_SAT = 0.9

# --- W recolor ---
SCHEME_SOLID = 0.0
SCHEME_GRADIENT = 1.0
GRADIENT_RADIAL = 0.35

OPTS = [
    {"name": "ORB LOOK",
     "labels": LOOK_NAMES,
     "values": [float(i) for i in range(len(LOOK_NAMES))]},
                                                            # slot 0 (Q)
    {"name": "RECOLOR", "labels": ["-"], "values": [0.0]},  # W action
    {"name": "SPIN",
     "labels": ["STATIONARY", "ROTATE", "SWIRL", "CYCLONE",
                "GALAXY"],
     "values": [0.0, 1.0, 2.0, 3.0, SPIN_GALAXY]},          # slot 2 (E)
    {"name": "STREAK",
     "labels": ["DOTS", "SHORT", "LONG", "COMET"],
     "values": [0.0, 0.5, 1.1, 1.9]},                       # slot 3 (R)
    {"name": "NEBULA",
     "labels": ["VOID", "HAZE", "GLOW", "INFERNO"],
     "values": [0.0, 1.0, 2.0, 3.0]},                       # slot 4 (T)
    {"name": "ORBS",
     "labels": ["1 ORB", "2 ORBS", "5 ORBS", "8 ORBS", "BURST"],
     "values": [1.0, 2.0, 5.0, 8.0, 0.0]},                  # slot 5 (Y)
]

ACTIONS = {K.W: "action_recolor"}

# GLSL constants injected from Python. NAME CONTRACT: every identifier
# used in FRAG_SRC must appear in this template VERBATIM (the v4/v5
# compile errors were this contract being violated — audit both sides
# after any change).
_GLSL_DEFS = """
#define ORB_POOL        8
#define ORB_DET_DUR     %.3f
#define ORB_MIN_BRIGHT  %.3f
#define ORB_SAT         %.3f
#define ORB_BIG_DET     %.3f
#define NOVA_RAD_VAR    %.3f
#define NOVA_POS_JIT    %.3f
#define NOVA_SZ_JIT     %.3f
#define PART_SEL        %.3f
#define PART_DOT_RAD    %.3f
#define PART_PULL       %.3f
#define PART_KICK       %.3f
#define PART_STREAK     %.3f
#define PART_SCALE0     %.3f
#define PART_SCALE1     %.3f
#define PART_SCALE2     %.3f
#define LENS_STRENGTH   %.3f
#define LENS_FALLOFF    %.3f
#define SPIN_BASE       %.3f
#define SPIN_GALAXY     %.1f
#define NEB_A_FLOOR     %.3f
#define NEB_A_GAIN      %.3f
#define NEB_B_FLOOR     %.3f
#define NEB_B_GAIN      %.3f
#define NEB_RMS_FLOOR   %.3f
#define NEB_RMS_GAIN    %.3f
#define NEB_SCALE_A     %.3f
#define NEB_SCALE_B     %.3f
#define NEB_TIME_A      %.3f
#define NEB_TIME_B      %.3f
#define NEB_HUE_VAR     %.3f
#define NEB_HUE_OFF_B   %.3f
#define TWIST_FOCAL     %.3f
#define TWIST_R_CLIP    %.3f
#define ARM_TIGHT       %.3f
#define ARM_COUNT_F     %.1f
#define ARM_SHARP       %.3f
#define ARM_FLOW        %.3f
#define HUE_DRIFT       %.4f
#define LAYER_MIN_SCALE %.3f
#define LAYER_MAX_SCALE %.3f
#define LAYER_SCALE_DIV %.3f
#define STAR_DOT_RAD    %.3f
#define STAR_OFFSET     %.3f
#define STAR_JIT        %.3f
#define STAR_DEPTH_SCALE %.3f
#define STAR_DEPTH_DIM  %.3f
#define ORB_Z_MIN       %.3f
#define ORB_Z_RANGE     %.3f
#define STAR_SELECT     %.3f
#define STAR_MIN_BRI    %.3f
#define STAR_GAIN       %.3f
#define STAR_TINT_R     %.3f
#define STAR_TINT_G     %.3f
#define STAR_TINT_B     %.3f
#define STAR_TINT_MIX   %.3f
#define STAR_SAT        %.3f
#define GRADIENT_RADIAL %.3f
""" % (ORB_DET_DURATION,
       ORB_MIN_BRIGHT,
       ORB_SAT,
       ORB_BIG_DET_MULT,
       NOVA_RAD_VAR,
       NOVA_POS_JITTER,
       NOVA_SZ_JITTER,
       PART_SELECT,
       PART_DOT_RAD,
       PART_PULL,
       PART_KICK,
       PART_STREAK,
       PART_CELL_SCALES[0],
       PART_CELL_SCALES[1],
       PART_CELL_SCALES[2],
       LENS_STRENGTH,
       LENS_FALLOFF,
       SPIN_BASE,
       SPIN_GALAXY,
       NEBULA_A_FLOOR,
       NEBULA_A_GAIN,
       NEBULA_B_FLOOR,
       NEBULA_B_GAIN,
       NEBULA_RMS_FLOOR,
       NEBULA_RMS_GAIN,
       NEBULA_SCALE_A,
       NEBULA_SCALE_B,
       NEBULA_TIME_A,
       NEBULA_TIME_B,
       NEBULA_HUE_VAR,
       NEBULA_HUE_OFF_B,
       TWIST_FOCAL,
       TWIST_R_CLIP,
       ARM_TIGHTNESS,
       ARM_COUNT,
       ARM_SHARP,
       ARM_FLOW,
       HUE_DRIFT,
       LAYER_MIN_SCALE,
       LAYER_MAX_SCALE,
       LAYER_SCALE_DIV,
       STAR_DOT_RAD,
       STAR_OFFSET,
       STAR_STAGGER_JITTER,
       STAR_DEPTH_SCALE,
       STAR_DEPTH_DIM,
       ORB_Z_MIN,
       ORB_Z_RANGE,
       STAR_SELECT,
       STAR_MIN_BRI,
       STAR_GAIN,
       STAR_TINT_A[0],
       STAR_TINT_A[1],
       STAR_TINT_A[2],
       STAR_TINT_MIX,
       STAR_SAT,
       GRADIENT_RADIAL)
FRAG_SRC = """
#version 330
""" + INTERACT_UNIFORMS + """
uniform float u_look;      // Q: orb look id 0..5
uniform float u_spin;      // E: spin preset (4.0 = GALAXY)
uniform float u_streak;    // R: streak preset
uniform float u_nebula;    // T: nebula preset
uniform float u_scheme;    // W: 0 solid / 1 gradient
uniform float u_hueRoll;   // W: hue base
uniform int   u_norb;      // Y: active orb count (0 = BURST)
uniform vec4  u_orb[8];    // per orb: xy pos, z charge 0..1,
                           // w detPhase (0 none, else secs since nova)
uniform float u_orbR[8];   // per orb: radius multiplier
in  vec2 v_uv;
out vec4 frag;
""" + COMMON_GLSL + _GLSL_DEFS + """

// nearest charged ACTIVE orb to point p; outputs pos/charge/nova
float nearestOrb(vec2 p, out vec2 opos, out float och,
                 out float odet) {
    float bd = 1e9;
    opos = vec2(0.0); och = 0.0; odet = 0.0;
    for (int i = 0; i < ORB_POOL; i++) {
        float ch = u_orb[i].z;
        float dp = u_orb[i].w;
        if (ch < 0.01 && dp < 0.001) continue;   // inactive slot
        float w = ch + 0.15;                     // weight by charge
        float d = length(p - u_orb[i].xy) / max(w, 0.2);
        if (d < bd) { bd = d; opos = u_orb[i].xy; och = ch;
                      odet = dp; }
    }
    return bd;
}

void main() {
    float t = u_time;
    vec2 uv = v_uv - 0.5;
    uv.x *= u_res.x / u_res.y;

    float c0 = u_ch[0] * u_amt[0];
    float c1 = u_ch[1] * u_amt[1];
    float c3 = u_ch[3] * u_amt[3];
    float c4 = u_ch[4] * u_amt[4];

    float hueA = u_hueRoll + u_s[1] + t * HUE_DRIFT;

    int lk = int(u_look + 0.5);
    bool hiddenLook = (lk == 1);

    // ---- per-orb space warps BEFORE the backdrop is sampled:
    // local vortex (charge-scaled) + LENS look displacement ----
    vec2 suv = uv;
    for (int vi = 0; vi < ORB_POOL; vi++) {
        float ch = u_orb[vi].z;
        if (ch < 0.02) continue;
        vec2 op = u_orb[vi].xy;
        vec2 dv = suv - op;
        float dr = length(dv);
        // local vortex whirl, live rotation, per-orb direction
        float infl = exp(-dr * 5.5);
        float swirl = ch * infl * 2.4
                    * sin(t * 1.3 + float(vi) * 2.5);
        float cs = cos(swirl), sn = sin(swirl);
        suv = op + vec2(dv.x * cs - dv.y * sn,
                        dv.x * sn + dv.y * cs);
        // LENS look: Einstein-ring-ish radial displacement
        if (lk == 2) {
            float lensAmt = LENS_STRENGTH * ch
                          * exp(-dr * LENS_FALLOFF);
            suv -= normalize(dv + 1e-5) * lensAmt;
        }
    }

    // ---- spin: GALAXY arm field only (global shear is gone) ----
    float r = length(suv);
    float gal = (u_spin > SPIN_GALAXY - 0.5) ? 1.0 : 0.0;
    float armPhase = 0.0;
    float ang = atan(suv.y, suv.x);
    if (gal > 0.5) {
        float spinAmt = SPIN_BASE + 0.6 * c1;
        armPhase = ARM_TIGHT * log(max(r, 0.05))
                 - ARM_COUNT_F * ang + t * spinAmt * ARM_FLOW;
        float aw = ang + sin(armPhase) * 0.35 * exp(-r * 1.2);
        suv = vec2(cos(aw), sin(aw)) * r;
    }

    vec3 col = vec3(0.0);

    // ============================================================
    // LAYER 1: backdrop grid stars (deep cosmos, kept plain)
    // ============================================================
    for (int l = 0; l < 3; l++) {
        float fl = float(l) + 1.0;
        float cl = u_ch[l] * u_amt[l];
        float z = fract(t * 0.03 * fl + hash11(fl));
        float scale = mix(LAYER_MIN_SCALE, LAYER_MAX_SCALE, z)
                    / (LAYER_SCALE_DIV + fl);
        vec2 g = suv * scale;
        vec2 cell = floor(g);
        vec2 f = fract(g) - 0.5;
        float h = hash21(cell + fl * 17.0);
        // IRREGULAR SEAT: each star sits anywhere in its cell, plus
        // a second-order jitter so neighbours never align on rows
        vec2 offs = STAR_OFFSET
                  * (vec2(hash21(cell + 3.1), hash21(cell + 7.7)) - 0.5)
                  + STAR_JIT
                  * (vec2(hash21(cell * 1.71 + fl),
                          hash21(cell * 2.93 + fl)) - 0.5);
        // Z-DEPTH: hash a per-star depth; deep stars are smaller and
        // dimmer, near stars bigger and brighter — parallax in size
        float zd = hash21(cell * 4.19 + fl * 5.7);
        float depth = mix(1.0 / STAR_DEPTH_SCALE, 1.0, zd);
        float dimK = mix(STAR_DEPTH_DIM, 1.0, zd);
        float dotR = STAR_DOT_RAD * depth;
        vec2 fo = f - offs;
        if (gal > 0.5) { fo.y /= 2.2; dotR *= 1.25; }
        float star = smoothstep(dotR, 0.0, length(fo))
                   * step(STAR_SELECT, h);
        float sbri = mix(STAR_MIN_BRI, 1.0,
                         hash21(cell + 11.3 + fl)) * dimK;
        vec3 scol = mix(vec3(STAR_TINT_R, STAR_TINT_G, STAR_TINT_B),
                        hsv(fract(hueA + h
                                  + u_scheme * r * GRADIENT_RADIAL),
                            STAR_SAT, 1.0), STAR_TINT_MIX);
        col += scol * star * (0.55 + STAR_GAIN * cl) * sbri;
    }

    // ============================================================
    // LAYER 2: the FEEDING PARTICLES — one star per cell per layer,
    // streaming with visible trajectories toward its nearest orb.
    // ============================================================
    for (int Lq = 0; Lq < 3; Lq++) {
        float fl = float(Lq);
        float pScale = (Lq == 0) ? PART_SCALE0 :
                       ((Lq == 1) ? PART_SCALE1 : PART_SCALE2);
        float band = u_ch[Lq + 1] * u_amt[Lq + 1];
        vec2 g = suv * pScale + vec2(t * 0.05 * (fl + 1.0), 0.0);
        vec2 cell = floor(g);
        vec2 f = fract(g) - 0.5;
        float h = hash21(cell + fl * 23.7);
        if (h < PART_SEL) continue;
        vec2 pw = (cell + 0.5 + f) / pScale;
        vec2 opos; float och; float odet;
        nearestOrb(pw, opos, och, odet);
        if (och < 0.01 && odet < 0.001) continue;
        vec2 toOrb = opos - pw;
        float dOrb = max(length(toOrb), 0.05);
        vec2 pullDir = toOrb / dOrb;
        float proximity = exp(-dOrb * 2.2);
        float pull = och * PART_PULL * proximity / pScale;
        // nova kick: outward burst decaying over the shock lifetime
        float kick = 0.0;
        if (odet > 0.001) {
            float k = 1.0 - odet / ORB_DET_DUR;
            kick = PART_KICK * 0.18 * proximity
                 * (1.0 - k) * sin(k * 3.14159) / pScale;
        }
        vec2 disp = pullDir * (pull - kick);
        vec2 pf = clamp(f + disp, vec2(-0.45), vec2(0.45));
        // motion streak: elongate along the pull/kick direction
        float motion = (pull + kick) * pScale;
        float streakA = 1.0 + PART_STREAK * u_streak
                      * min(abs(motion) * 6.0, 3.0);
        vec2 el = pf;
        el -= dot(el, pullDir) * pullDir * (1.0 - 1.0 / streakA);
        float spr = smoothstep(PART_DOT_RAD * 1.4, 0.0, length(el));
        float bri = (0.4 + 0.6 * och) * (0.5 + band);
        vec3 pcol = hsv(fract(hueA + h * 0.3 + 0.55), 0.8, 1.0);
        col += pcol * spr * bri;
    }

    // ============================================================
    // ORBS: look-specific rendering + per-look burst style
    // ============================================================
    for (int i = 0; i < ORB_POOL; i++) {
        if (i >= u_norb && u_norb > 0) break;    // BURST uses slot 0
        vec2 op = u_orb[i].xy;
        float ch = u_orb[i].z;
        float det = u_orb[i].w;
        float radm = u_orbR[i];
        if (ch < 0.005 && det < 0.001) continue;
        vec2 d = uv - op;
        float rr = length(d);
        float aa = atan(d.y, d.x);
        float bodyR = (0.055 + 0.05 * ch) * radm;

        if (!hiddenLook) {
            float cl = u_ch[i % 5] * u_amt[i % 5];
            if (lk == 0 || lk == 5) {
                // PLASMA / STORMCELL: turbulent shell + core
                float surf = fbm(vec3(d * 14.0 * radm,
                                      t * 1.4 + float(i) * 3.0));
                float shell = exp(-abs(rr - bodyR) * 26.0 / radm);
                float plasma = shell * (0.35 + 0.65 * surf)
                             * (ORB_MIN_BRIGHT + ch * 1.3);
                float tendPow = (lk == 5) ? 5.0 : 3.0;
                float tend = pow(abs(sin(aa * 6.0 + t * 2.0
                                          + float(i) * 2.1)),
                                 tendPow)
                           * exp(-rr * 9.0 / radm)
                           * 0.35 * (0.3 + c4);
                col += hsv(fract(hueA + 0.55 + float(i) * 0.06),
                           ORB_SAT, (plasma + tend));
                float core = exp(-rr * 30.0 / radm) * (0.25 + ch);
                col += vec3(1.0, 0.96, 0.88) * core
                     * (ORB_MIN_BRIGHT + ch);
                if (lk == 5) {
                    // STORMCELL strobe
                    float strobe = 0.5 + 0.5
                                 * sin(t * 17.0 + float(i));
                    col += hsv(fract(hueA + 0.55), 0.6,
                               shell * strobe * 0.5 * ch);
                }
            } else if (lk == 3) {
                // SUNSPOT: warm granulated fireball
                float surf = fbm(vec3(d * 20.0 * radm,
                                      t * 0.9 + float(i)));
                float body = exp(-rr * 16.0 / radm)
                           * (ORB_MIN_BRIGHT + ch * 1.4);
                col += hsv(fract(hueA + 0.08 + surf * 0.05), 0.85,
                           body * (0.5 + 0.5 * surf));
                float core = exp(-rr * 24.0 / radm) * (0.3 + ch);
                col += vec3(1.0, 0.85, 0.6) * core;
            } else if (lk == 4) {
                // CRYSTAL: faceted hard-edged glow ring
                float facet = pow(abs(cos(aa * 3.0
                                         + float(i) * 0.5)), 8.0);
                float shell = exp(-abs(rr - bodyR) * 60.0 / radm);
                col += hsv(fract(hueA + 0.5 + float(i) * 0.06),
                           0.5,
                           shell * (facet * 0.7 + 0.3)
                           * (ORB_MIN_BRIGHT + ch * 1.5));
                float core = exp(-rr * 40.0 / radm)
                           * (0.2 + ch * 0.8);
                col += vec3(0.9, 0.97, 1.0) * core;
            } else {
                // LENS: only a faint refracted rim visible
                float rim = exp(-abs(rr - bodyR) * 30.0 / radm);
                col += hsv(fract(hueA + 0.55), 0.4,
                           rim * 0.25 * (ORB_MIN_BRIGHT + ch));
            }
        }

        // ---- per-look BURST style ----
        if (det > 0.001) {
            float k = det / ORB_DET_DUR;         // 0..1
            // per-nova variation: hash the nova's start time + orb
            // index so EACH detonation gets its own size/position —
            // the same nova stays consistent while its ring expands
            float nseed = hash21(vec2(float(i) * 3.71,
                                      floor((u_time - det) * 5.0)));
            float radVar = 1.0 + NOVA_RAD_VAR * (nseed - 0.5) * 2.0;
            float szVar = 1.0 + NOVA_SZ_JIT * (nseed - 0.5) * 2.0;
            vec2 joff = (vec2(hash21(vec2(nseed, float(i) + 1.0)),
                              hash21(vec2(nseed, float(i) + 7.0)))
                         - 0.5) * 2.0 * NOVA_POS_JIT;
            vec2 dj = uv - (op + joff);
            float rrj = length(dj);
            float rad = (0.05 * radm + k * 0.85 * radm) * radVar;
            float bigm = (radm > 1.5) ? ORB_BIG_DET : 1.0;
            if (lk == 0 || lk == 5) {
                // nova ring
                float ring = exp(-abs(rrj - rad)
                                 * 18.0 / radm / szVar)
                           * (1.0 - k);
                col += vec3(1.0, 0.97, 0.9) * ring * 0.25 * bigm;
            } else if (lk == 1) {
                // silent scatter: particles kick only, no ring
            } else if (lk == 2) {
                // lens pulse: ring + temporary refraction flash
                float ring = exp(-abs(rrj - rad)
                                 * 20.0 / radm / szVar)
                           * (1.0 - k);
                col += vec3(0.8, 0.95, 1.0) * ring * 0.20 * bigm;
                col += hsv(fract(hueA + 0.5), 0.6,
                           ring * ring * 0.16 * bigm);
            } else if (lk == 3) {
                // double ring
                float r1 = exp(-abs(rrj - rad)
                               * 18.0 / radm / szVar) * (1.0 - k);
                float r2 = exp(-abs(rrj - rad * 0.7)
                               * 22.0 / radm / szVar) * (1.0 - k);
                col += vec3(1.0, 0.8, 0.5) * (r1 + r2 * 0.7)
                     * 0.22 * bigm;
            } else if (lk == 4) {
                // shatter spikes: radial crystal shards flash out
                float spikes = pow(abs(sin(aa * 8.0
                                          + float(i))), 6.0);
                float shard = exp(-abs(rrj - rad)
                                  * 10.0 / radm / szVar)
                            * (1.0 - k) * spikes;
                col += vec3(0.9, 0.97, 1.0) * shard * 0.30 * bigm;
            }
        }
    }

    // ============================================================
    // NEBULA (survives everywhere — the "floating through gas" base)
    // ============================================================
    float n = fbm(vec3(suv * NEB_SCALE_A, t * NEB_TIME_A));
    float n2 = fbm(vec3(suv * NEB_SCALE_B + 10.0, t * NEB_TIME_B));
    float nebA = n * n * (NEB_A_FLOOR + NEB_A_GAIN * u_nebula)
               * (NEB_RMS_FLOOR + NEB_RMS_GAIN * u_rms);
    float nebB = n2 * (NEB_B_FLOOR + NEB_B_GAIN * u_nebula);
    col += hsv(fract(hueA + n * NEB_HUE_VAR), 1.0, nebA);
    col += hsv(fract(hueA + NEB_HUE_OFF_B + n2 * NEB_HUE_VAR),
               0.95, nebB);
    if (gal > 0.5) {
        float arm = exp(-abs(sin(armPhase)) * ARM_SHARP);
        col += hsv(fract(hueA + 0.1), 0.8,
                   arm * n * 0.25 * (0.5 + c3));
    }

    // global soft shoulder
    col = col / (1.0 + 0.38 * max(max(col.r, col.g), col.b));
    frag = vec4(clamp(col, vec3(0.0), vec3(0.92)), 1.0);
}
"""


class StarfieldScene(Scene):
    scene_id = "starfield"
    display_name = "Starfield Vortex"
    default_params = (1.0, 0.60, 0.5, 1.2)
    OPTS = OPTS
    ACTIONS = ACTIONS
    interactive = True
    FRAG_SRC = FRAG_SRC

    def __init__(self):
        super().__init__()
        # per-orb z-depth factors (stable per slot, random per launch)
        global _ORB_Z
        if _ORB_Z is None:
            rnd = random.Random()
            _ORB_Z = [ORB_Z_MIN + ORB_Z_RANGE * rnd.random()
                      for _ in range(ORB_POOL)]
        self.scheme = SCHEME_SOLID
        self.hue_roll = random.random()
        # ---- orbs: pool of 8 slots; charge accumulates from the
        # slot's band, detonates at max. BURST mode uses slot 0 only
        # with a big radius and a 6s absence after each nova. ----
        self.orb_charge = [0.2] * ORB_POOL
        self.orb_det_t = [-10.0] * ORB_POOL    # last nova time
        self.burst_gone_t = -10.0              # BURST respawn timer
        self._orb_arr = np.zeros((ORB_POOL, 4), dtype="f4")
        self._orb_r = np.ones(ORB_POOL, dtype="f4")

    # ---- action: solid <-> gradient recolor + fresh roll ----
    def action_recolor(self, app):
        self.scheme = (SCHEME_GRADIENT if self.scheme == SCHEME_SOLID
                       else SCHEME_SOLID)
        self.hue_roll = random.random()

    def action_slot_label(self, slot):
        if slot == 1:
            return "%s" % ("GRADIENT"
                                    if self.scheme == SCHEME_GRADIENT
                                    else "SOLID")
        return "-"

    def bind_uniforms(self, prog, app, vals, data, now):
        super().bind_uniforms(prog, app, vals, data, now)
        dt = max(app.last_dt, 1e-4)
        yi = int(round(app.mode_value(5))) % 5
        burst_mode = (yi == 4)
        active_n = 0 if burst_mode else int(
            [1.0, 2.0, 5.0, 8.0, 0.0][yi])
        beat = data.get("beat", 0.0)

        # ---- per-orb charging + detonation ----
        for i in range(ORB_POOL):
            band = vals[i % 5] * app.channel_amounts[i % 5]
            ch = self.orb_charge[i]
            active = (i < active_n) or (burst_mode and i == 0)
            if burst_mode and i == 0 and self.burst_gone_t > now:
                # BURST: gone until respawn
                self.orb_charge[i] = 0.0
                self.orb_det_t[i] = -10.0
                continue
            if active:
                ch += (band * ORB_FEED_RATE
                       + ORB_BEAT_BOOST * beat) * dt
                ch -= 0.02 * dt                       # idle leak
                ch = max(0.0, min(ch, ORB_CHARGE_MAX))
                # detonate when saturated
                if (ch >= ORB_CHARGE_MAX
                        and now - self.orb_det_t[i] > ORB_DET_LOCKOUT):
                    self.orb_det_t[i] = now
                    ch = ORB_DET_DECAY
                    if burst_mode:
                        self.burst_gone_t = now + ORB_RESPAWN_S
            else:
                # inactive / silence ember decay
                ch = max(0.0, ch - 0.3 * dt)
            self.orb_charge[i] = ch

        # ---- orb positions: slow audio-independent Lissajous roams -
        wa = self._orb_arr
        wr = self._orb_r
        for i in range(ORB_POOL):
            ox = (ORB_ROAM_RX[i]
                  * math.cos(now * ORB_ROAM_RATE[i]
                             + ORB_ROAM_PHASE[i]))
            oy = (ORB_ROAM_RY[i]
                  * math.sin(now * ORB_ROAM_RATE[i] * 1.31
                             + ORB_ROAM_PHASE[i] + 0.8))
            det_age = now - self.orb_det_t[i]
            det_phase = det_age if det_age < ORB_DET_DURATION else 0.0
            wa[i, 0] = ox
            wa[i, 1] = oy
            wa[i, 2] = self.orb_charge[i]
            wa[i, 3] = det_phase
            zfac = _ORB_Z[i] if _ORB_Z else 1.0
            wr[i] = zfac * (ORB_BURST_RADIUS
                            if (burst_mode and i == 0) else 1.0)

        look_i = int(round(app.mode_value(0))) % len(LOOK_NAMES)
        self._set(prog, "u_look", float(look_i))
        e = int(round(app.mode_value(2))) % 5      # 4 == GALAXY
        self._set(prog, "u_spin", float(e))
        r = int(round(app.mode_value(3))) % 4
        self._set(prog, "u_streak", [0.0, 0.5, 1.1, 1.9][r])
        ti = int(round(app.mode_value(4))) % len(NEBULA_PRESETS)
        self._set(prog, "u_nebula", NEBULA_PRESETS[ti])
        self._set(prog, "u_scheme", self.scheme)
        self._set(prog, "u_hueRoll", self.hue_roll)
        self._set(prog, "u_norb",
                  0 if burst_mode else active_n)   # 0 = BURST
        # orbs upload via preallocated numpy arrays (direct path, with
        # tuple fallback) — the tuple-only path can silently fail on
        # array uniforms (the u_pts/mystify incident).
        try:
            prog["u_orb"].value = wa
            prog["u_orbR"].value = wr
        except Exception:
            self._set(prog, "u_orb",
                      tuple(tuple(wa[i]) for i in range(ORB_POOL)))
            self._set(prog, "u_orbR",
                      tuple(float(wr[i]) for i in range(ORB_POOL)))

