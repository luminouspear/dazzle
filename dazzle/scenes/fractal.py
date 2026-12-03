# dazzle/scenes/fractal.py
# 3: FRACTAL FLIGHT — v5: crisp, mathematical, zero fuzz, zero hard
# resets. EVERY look evolves: the Julia seed glides continuously
# through curated Mandelbrot-boundary waypoints and the shape answers
# the music (interior bands breathe, the set subtly reshapes with
# rms/beat — always well inside the safe hull). "STILL" means the
# CAMERA is still: no zoom, no autonomous rotation — but the fractal
# keeps evolving and Y MOVE can still rotate the view.
#
# CONTROLS (QWERTY, colorbars vocabulary):
#   Q LOOK     — ENDLESS (oscillating gentle dive, evolving seed) /
#                MORPH (locked zoom, seed glides) / DRIFT (glide +
#                soft zoom breath) / STILL (camera frozen, seed
#                evolves — a living painting)
#   W RECOLOR  — action: BANDS / TRAP / ELECTRIC / RANDOM — fresh
#                hue seed per press
#   E DEPTH    — iteration budget: FINE / STANDARD / DEEP / ABYSSAL
#   R RESP     — 7 levels: brightness, shape-breath gain, vein
#                emphasis, morph speed. Subtle at every level.
#   T PACE     — 4 speeds for dive / morph / drift pacing
#   Y MOVE     — FIXED / ROTATE (slow roll) / PAN-45 (Dots-style
#                rotated pan) / STILLS (hold-glide-hold cadence)
#
# BLANK-SCREEN / HARD-RESET DEFENSE: the seed lives on curated
# Mandelbrot-boundary waypoints and moves ONLY by eased interpolation
# plus a bounded audio breath — structure is always on screen and
# never jumps.

from .base import Scene, COMMON_GLSL, INTERACT_UNIFORMS
from pyglet.window import key as K
import math
import random

# ------------------------------------------------------------------
# NAMED CONSTANTS — tuning dials (no magic numbers in logic).
# ------------------------------------------------------------------

# --- Q LOOK indices ---
LOOK_ENDLESS = 0.0        # oscillating gentle dive, evolving seed
LOOK_MORPH   = 1.0        # locked zoom, seed glides
LOOK_DRIFT   = 2.0        # glide + soft zoom breath
LOOK_STILL   = 3.0        # camera frozen, seed evolves

# --- W RECOLOR families ---
FAM_BANDS    = 0.0        # crisp smooth-iteration band ramp
FAM_TRAP     = 1.0        # orbit-trap engraved lines
FAM_ELECTRIC = 2.0        # high-contrast duo-tone
FAM_RANDOM   = 3.0

# --- E DEPTH presets: iteration budget multipliers ---
DEPTH_PRESETS = [0.6, 1.0, 1.6, 2.6]
ITER_BASE     = 200       # max iterations at preset 1.0 (deep!)
ITER_CAP      = 512       # shader loop hard cap (ABYSSAL headroom)

# --- R RESP: 7 levels (brightness / shape breath / veins / speed) --
RESP_LEVELS = 7.0
RESP_BRIGHT = [0.00, 0.06, 0.12, 0.20, 0.30, 0.42, 0.55]
RESP_BREATH = [0.00, 0.20, 0.40, 0.65, 0.90, 1.20, 1.60]  # x SOUNDSHAPE
RESP_VEIN   = [0.00, 0.15, 0.30, 0.50, 0.75, 1.05, 1.40]
RESP_SPEED  = [1.0, 1.0, 1.0, 1.15, 1.3, 1.5, 1.75]  # morph speed x

# --- T PACE ---
PACE_PRESETS  = [0.5, 1.0, 1.8, 3.0]
MORPH_SEG     = 34.0      # seconds per seed glide at PACE 1.0
DRIFT_SEG     = 26.0      # seconds per drift leg at PACE 1.0
DIVE_RATE     = 0.035     # e-folds/s (ENDLESS) at PACE 1.0
DIVE_TWIST    = 0.045     # rad per second log-spiral twist

# --- Y MOVE ---
MOVE_FIXED  = 0.0
MOVE_ROTATE = 1.0
MOVE_PAN45  = 2.0
MOVE_STILLS = 3.0         # hold-glide-hold frame cadence

CAM_SPIN    = 0.05        # rad/s (ROTATE)
PAN_SPEED   = 0.045       # uv/s (PAN-45)
PAN_REROLL  = 14.0        # s between pan direction re-rolls
STILL_HOLD  = 7.0         # s held crisp at each stop (STILLS)
STILL_GLIDE = 2.5         # s of eased glide between holds

# --- curated waypoints (Mandelbrot boundary, all structure) ---
WAYPOINTS = [
    (-0.72690,  0.18890),
    (-0.40000,  0.60000),
    ( 0.28500,  0.01000),
    (-0.83500, -0.23210),
    (-0.70176, -0.38420),
    ( 0.37000,  0.10000),
    (-0.54000,  0.54000),
    (-0.79000,  0.15000),
    (-0.77568,  0.13647),
    (-0.48800,  0.56800),
    ( 0.11031, -0.67037),
    (-0.75032,  0.08343),
    (-0.61800,  0.44000),
    (-0.74430,  0.13140),
]

# --- Julia solver ---
JULIA_BAILOUT = 256.0     # escape radius squared (tight shells)
ESCAPE_NORM   = 30.0      # intensity compression constant
SMOOTH_BIAS   = 4.5
EDGE_GAIN     = 220.0     # distance-estimator edge sharpness
EDGE_MIX      = 0.55      # how strongly edges darken the body

# --- sound-shape: bounded audio reshaping of the seed ---
SOUND_BREATH   = 0.0012   # max seed displacement from rms+beat
SOUND_BREATH_SPD = 0.9    # how fast the breath vector precesses
SOUND_BAND_MOD = 0.18     # interior band modulation depth from rms

# --- ENDLESS zoom: gentle ping-pong, never stuck tiny ---
ENDLESS_RANGE = 2.5       # max dive depth (e-folds): stays legible
DIVE_MIN_ZOOM = 0.08      # absolute floor, safety only

# --- coloring ---
HUE_DRIFT   = 0.004       # very slow global hue drift
BAND_FREQ   = 1.6         # crisp band angular frequency
DUO_A       = 0.58        # electric family: bright band hue offset
DUO_SPLIT   = 0.42        # electric family: dark/light balance
TRAP_LINE_W = 0.045       # trap line thickness (orbit units)
TRAP_SHARP  = 18.0
VEIN_HUE_OFF= 0.5
BG_LUMA     = 0.012       # near-black mathematical backdrop
BRIGHT_GAIN = 0.30
SHOULDER    = 0.30
MAX_LUMA    = 0.95

OPTS = [
    {"name": "LOOK",
     "labels": ["ENDLESS", "MORPH", "DRIFT", "STILL"],
     "values": [LOOK_ENDLESS, LOOK_MORPH, LOOK_DRIFT, LOOK_STILL]},
    {"name": "RECOLOR", "labels": ["-"], "values": [0.0]},  # W action
    {"name": "DEPTH",
     "labels": ["FINE", "STANDARD", "DEEP", "ABYSSAL"],
     "values": [0.0, 1.0, 2.0, 3.0]},
    {"name": "RESP",
     "labels": ["OFF", "HINT", "SOFT", "LITE", "LUSH", "RICH",
                "FULL"],
     "values": [0.0, 1.0, 2.0, 3.0, 4.0, 5.0, 6.0]},
    {"name": "PACE",
     "labels": ["SLOW", "CALM", "STEADY", "BRISK"],
     "values": [0.0, 1.0, 2.0, 3.0]},
    {"name": "MOVE",
     "labels": ["FIXED", "ROTATE", "PAN-45", "STILLS"],
     "values": [MOVE_FIXED, MOVE_ROTATE, MOVE_PAN45, MOVE_STILLS]},
]

# ACTIONS keys must be pyglet key SYMBOLS (ints), not name strings.
ACTIONS = {K.W: "action_recolor"}

_GLSL_DEFS = """
#define LOOK_ENDLESS  %.1f
#define LOOK_MORPH    %.1f
#define LOOK_DRIFT    %.1f
#define LOOK_STILL    %.1f
#define FAM_TRAP      %.1f
#define FAM_ELECTRIC  %.1f
#define FAM_RANDOM    %.1f
#define RESP_LEVELS   %.1f
#define RESP_BRIGHT0  %.3f
#define RESP_BRIGHT6  %.3f
#define RESP_BREATH0  %.3f
#define RESP_BREATH6  %.3f
#define RESP_VEIN0    %.3f
#define RESP_VEIN6    %.3f
#define ITER_BASE     %.1f
#define ITER_CAP      %d
#define JULIA_BAILOUT %.1f
#define ESCAPE_NORM   %.2f
#define SMOOTH_BIAS   %.2f
#define EDGE_GAIN     %.1f
#define EDGE_MIX      %.2f
#define SOUND_BREATH  %.5f
#define SOUND_BREATH_SPD %.3f
#define SOUND_BAND_MOD %.3f
#define ENDLESS_RANGE %.2f
#define DIVE_MIN_ZOOM %.4f
#define MORPH_SEG     %.2f
#define DRIFT_SEG     %.2f
#define DIVE_RATE     %.4f
#define DIVE_TWIST    %.4f
#define CAM_SPIN      %.4f
#define PAN_SPEED     %.4f
#define STILL_HOLD    %.2f
#define STILL_GLIDE   %.2f
#define HUE_DRIFT     %.4f
#define BAND_FREQ     %.2f
#define DUO_A         %.2f
#define DUO_SPLIT     %.2f
#define TRAP_LINE_W   %.3f
#define TRAP_SHARP    %.1f
#define VEIN_HUE_OFF  %.2f
#define BG_LUMA       %.3f
#define BRIGHT_GAIN   %.2f
#define SHOULDER      %.2f
#define MAX_LUMA      %.2f
""" % (LOOK_ENDLESS, LOOK_MORPH, LOOK_DRIFT, LOOK_STILL,
       FAM_TRAP, FAM_ELECTRIC, FAM_RANDOM, RESP_LEVELS,
       RESP_BRIGHT[0], RESP_BRIGHT[6],
       RESP_BREATH[0], RESP_BREATH[6],
       RESP_VEIN[0], RESP_VEIN[6],
       ITER_BASE, ITER_CAP, JULIA_BAILOUT, ESCAPE_NORM, SMOOTH_BIAS,
       EDGE_GAIN, EDGE_MIX, SOUND_BREATH, SOUND_BREATH_SPD,
       SOUND_BAND_MOD, ENDLESS_RANGE, DIVE_MIN_ZOOM, MORPH_SEG,
       DRIFT_SEG, DIVE_RATE, DIVE_TWIST, CAM_SPIN, PAN_SPEED,
       STILL_HOLD, STILL_GLIDE, HUE_DRIFT, BAND_FREQ, DUO_A,
       DUO_SPLIT, TRAP_LINE_W, TRAP_SHARP, VEIN_HUE_OFF, BG_LUMA,
       BRIGHT_GAIN, SHOULDER, MAX_LUMA)

FRAG_SRC = """
#version 330
""" + INTERACT_UNIFORMS + """
uniform float u_look;      // Q: 0 endless / 1 morph / 2 drift
                           //    / 3 still
uniform float u_depth;     // E: iteration multiplier 0.6..2.6
uniform float u_resp;      // R: reactivity level 0..6 (integer)
uniform float u_pace;      // T: pacing multiplier
uniform float u_move;      // Y: 0 fixed / 1 rotate / 2 pan45
                           //    / 3 stills
uniform float u_fam;       // W: 0 bands / 1 trap / 2 electric
                           //    / 3 random
uniform float u_famSeed;   // W: random hue seed per recolor press
uniform vec2  u_cc;        // current Julia seed (CPU, curated hull,
                           //   continuously eased — never snaps)
uniform vec2  u_pandir;    // PAN-45 direction (CPU unit vec)
in  vec2 v_uv;
out vec4 frag;
""" + COMMON_GLSL + _GLSL_DEFS + """

// ---- crisp palette families --------------------------------------
// bands: cosine ramp with high angular frequency => sharp stops
vec3 ftBand(float k) {
    return 0.5 + 0.5 * cos(6.2831853 *
        (BAND_FREQ * k + vec3(0.0, 0.33, 0.67) + u_famSeed));
}

vec3 ftColor(float inten, float trap) {
    if (u_fam < FAM_TRAP - 0.5) {
        // BANDS: crisp smooth-iteration ramp
        return ftBand(inten);
    } else if (u_fam < FAM_ELECTRIC - 0.5) {
        // TRAP: dark field, thin bright engraved lines at the trap
        vec3 tint = hsv(fract(u_famSeed + HUE_DRIFT * u_time),
                        0.7, 1.0);
        float line = exp(-abs(trap - TRAP_LINE_W) * TRAP_SHARP);
        return tint * line * (0.35 + inten * 0.85);
    } else if (u_fam < FAM_RANDOM - 0.5) {
        // ELECTRIC: high-contrast duo-tone
        vec3 hot  = hsv(fract(u_famSeed + DUO_A), 0.9, 1.0);
        vec3 cold = hsv(fract(u_famSeed), 0.6, 0.35);
        float s = smoothstep(DUO_SPLIT - 0.08, DUO_SPLIT + 0.08,
                             inten);
        return mix(cold, hot, s);
    }
    // RANDOM: crisp stepped bands from the recolor seed
    float h = hash11(floor(inten * 10.0) * 13.7 + u_famSeed * 91.7);
    return hsv(fract(h + u_famSeed), 0.8, 0.35 + 0.65 * inten);
}

// ---- one deep Julia escape sample --------------------------------
// returns (intensity, trap); per-pixel smooth iteration count.
vec2 ftJulia(vec2 z, vec2 c, float iterMax, out float trap) {
    float md = 1e9;
    float sm = 0.0;
    float d = 0.0;
    bool escaped = false;
    for (int k = 0; k < ITER_CAP; k++) {
        if (float(k) >= iterMax) break;
        z = vec2(z.x * z.x - z.y * z.y,
                 2.0 * z.x * z.y) + c;
        d = dot(z, z);
        if (d < md) md = d;
        if (d > JULIA_BAILOUT) { escaped = true; break; }
        sm += 1.0;
    }
    trap = sqrt(max(md, 1e-8));
    if (!escaped) return vec2(0.0, trap);      // interior: dark core
    // smooth iteration count, compressed crisp
    float lz = log2(max(d, 2.0)) * 0.5;
    float nu = log2(max(lz, 1e-6));
    float si = sm + SMOOTH_BIAS - nu;
    return vec2(clamp(si / ESCAPE_NORM, 0.0, 1.0), trap);
}

void main() {
    float t = u_time;
    vec2 uv = v_uv - 0.5;
    float asp = u_res.x / u_res.y;
    uv.x *= asp;
    float respK = clamp(u_resp, 0.0, RESP_LEVELS - 1.0)
                / (RESP_LEVELS - 1.0);

    // ---- Y MOVE: view transform (works in every look) ----
    vec2 p = uv;
    if (u_move > 0.5 && u_move < 1.5) {
        p = rot(t * CAM_SPIN * 2.0) * p;
    } else if (u_move > 1.5 && u_move < 2.5) {
        float s45 = 0.70710678;
        p = mat2(s45, -s45, s45, s45) * p;
        p -= u_pandir * t * PAN_SPEED;
    } else if (u_move > 2.5) {
        // STILLS: hold crisp, glide fast between holds
        float cyc = mod(t, STILL_HOLD + STILL_GLIDE);
        float k = clamp((cyc - STILL_HOLD) / STILL_GLIDE, 0.0, 1.0);
        k = k * k * (3.0 - 2.0 * k);
        p = rot(k * 6.2831853 * 0.125) * p;   // eighth-turn per hop
    }

    // ---- zoom + rotation per look ----
    // The CAMERA differs per look; the FRACTAL itself always lives.
    float zz = 1.0;
    float ang = 0.0;
    if (u_look < 0.5) {
        // ENDLESS: gentle breathing dive between full-frame and a
        // modest depth. Ping-pong triangle wave, eased at the tips;
        // never wraps, never snaps, never sticks tiny. Rotation
        // reverses with the dive so the spiral unwinds naturally.
        float travel = t * DIVE_RATE * u_pace;
        float cyc = travel / ENDLESS_RANGE;
        float tri = abs(mod(cyc, 2.0) - 1.0);       // 0..1 ping-pong
        tri = tri * tri * (3.0 - 2.0 * tri);        // ease the tips
        zz = exp(-tri * ENDLESS_RANGE);
        ang = travel * DIVE_TWIST;
    } else if (u_look < 2.5) {
        // MORPH / DRIFT: gentle zoom breath, tight amplitude
        zz = 0.85 + 0.15 * sin(t * 0.13 * u_pace);
        ang = t * DIVE_TWIST * u_pace * 0.5;
    }
    // STILL: zz 1.0, ang 0 — camera frozen; Y MOVE still transforms
    p = rot(ang) * p;

    // ---- sound-shape: the SET reshapes with the music ----
    // bounded breath vector added to the seed inside the solver:
    // always <= SOUND_BREATH, well inside the curated hull.
    float breathGain = mix(RESP_BREATH0, RESP_BREATH6, respK);
    float breathe = (u_rms * 0.6 + u_beat * 0.4) * breathGain;
    vec2 breathDir = vec2(sin(t * SOUND_BREATH_SPD + u_seed * 6.28),
                          cos(t * SOUND_BREATH_SPD * 1.37
                              + u_seed * 3.1));
    vec2 cc = u_cc + breathDir * (breathe * SOUND_BREATH);

    // ---- Julia solve (deep, single continuous seed) ----
    float iterMax = min(ITER_BASE * u_depth, float(ITER_CAP));
    vec2 z0 = p / zz;
    float trap;
    vec2 esc = ftJulia(z0, cc, iterMax, trap);
    // interior band modulation: sound stirs the inside too
    float inten = clamp(esc.x + u_rms * SOUND_BAND_MOD
                        * (1.0 - smoothstep(0.0, 0.25, esc.x)),
                        0.0, 1.0);

    // ---- edge treatment: crisp filament outlines ----
    // thin shell near the mid-trap contour darkens like engraving
    float edge = 1.0 - smoothstep(0.0, 0.035 / zz,
                                  abs(trap - 0.5));
    float de = exp(-trap * EDGE_GAIN * zz);

    // ---- coloring ----
    float bright = 1.0 + mix(RESP_BRIGHT0, RESP_BRIGHT6, respK)
                 * (u_rms * 2.0 + u_beat * 1.2)
                 + inten * 0.15;
    vec3 col = ftColor(inten, trap) * bright;
    // engraved edge darkening: mathematical definition
    col *= mix(1.0, 1.0 - EDGE_MIX * (1.0 - de), edge);

    // veins: subtle orbit-proximity emphasis, only on R request
    float veinAmt = mix(RESP_VEIN0, RESP_VEIN6, respK);
    vec3 veinCol = ftColor(fract(inten + VEIN_HUE_OFF), trap);
    col += veinCol * exp(-trap * 9.0) * veinAmt * 0.6;

    // interior: near-black core, faintly tinted
    col = mix(vec3(BG_LUMA), col,
              smoothstep(0.0, 0.04, inten) * 0.9 + 0.1);

    // background floor
    col += vec3(BG_LUMA);

    // soft shoulder, hard ceiling: no fuzz, no clip boxes
    col = col / (1.0 + SHOULDER * max(max(col.r, col.g), col.b));
    frag = vec4(clamp(col, vec3(0.0), vec3(MAX_LUMA)), 1.0);
}
"""


class FractalScene(Scene):
    scene_id = "fractal"
    display_name = "Fractal Flight"
    default_params = (1.0, 0.10, 0.5, 1.2)
    OPTS = OPTS
    ACTIONS = ACTIONS
    interactive = True
    FRAG_SRC = FRAG_SRC

    def __init__(self):
        super().__init__()
        self.fam = FAM_BANDS
        self.fam_seed = random.random()
        self.wp_a = random.randrange(len(WAYPOINTS))
        self.wp_b = self._pick_next(self.wp_a)
        self.seg_t = 0.0
        self.pandir = (1.0, 0.0)
        self._pan_active = False
        self._pan_timer = 0.0
        self._last_now = None

    # ---- helpers -------------------------------------------------
    def _pick_next(self, not_this):
        nxt = random.randrange(len(WAYPOINTS))
        while nxt == not_this:
            nxt = random.randrange(len(WAYPOINTS))
        return nxt

    @staticmethod
    def _lerp_wp(a, b, k):
        wa, wb = WAYPOINTS[a], WAYPOINTS[b]
        k = k * k * (3.0 - 2.0 * k)          # smoothstep easing
        return (wa[0] + (wb[0] - wa[0]) * k,
                wa[1] + (wb[1] - wa[1]) * k)

    def _pace(self, app):
        return PACE_PRESETS[int(round(app.mode_value(4)))
                            % len(PACE_PRESETS)]

    def _seg_time(self, app):
        look = int(round(app.mode_value(0))) % 4
        base = MORPH_SEG if look == 1 else DRIFT_SEG
        r = int(round(app.mode_value(3))) % int(RESP_LEVELS)
        speed = RESP_SPEED[min(r, len(RESP_SPEED) - 1)]
        return base / (self._pace(app) * speed)

    def _advance_seed(self, app, now):
        """Ease the seed along its glide in EVERY look — the fractal
        is always evolving. Legs chain continuously: crossing a
        waypoint never produces a jump."""
        dt = now - self._last_now if self._last_now else 0.016
        self.seg_t += dt / self._seg_time(app)
        if self.seg_t >= 1.0:
            self.seg_t -= 1.0
            self.wp_a = self.wp_b
            self.wp_b = self._pick_next(self.wp_a)

    # ---- action: cycle palettes, fresh seed per press ----
    def action_recolor(self, app):
        self.fam = (self.fam + 1.0) % 4.0
        self.fam_seed = random.random()

    def action_slot_label(self, slot):
        if slot == 1:
            names = ["BANDS", "TRAP", "ELECTRIC", "RANDOM"]
            return "RECOLOR: %s" % names[int(self.fam) % 4]
        return "-"

    def _roll_pan_dir(self):
        ang = random.random() * 2.0 * math.pi
        self.pandir = (math.cos(ang), math.sin(ang))

    def bind_uniforms(self, prog, app, vals, data, now):
        super().bind_uniforms(prog, app, vals, data, now)
        self._advance_seed(app, now)
        look = int(round(app.mode_value(0))) % 4

        self._set(prog, "u_look", float(look))
        e = int(round(app.mode_value(2))) % len(DEPTH_PRESETS)
        self._set(prog, "u_depth", DEPTH_PRESETS[e])
        r = int(round(app.mode_value(3))) % int(RESP_LEVELS)
        self._set(prog, "u_resp", float(r))
        self._set(prog, "u_pace", self._pace(app))
        mv = int(round(app.mode_value(5))) % 4
        self._set(prog, "u_move", float(mv))
        self._set(prog, "u_fam", self.fam)
        self._set(prog, "u_famSeed", self.fam_seed)

        # one continuously eased seed in every look — the shape
        # evolves even when the camera is frozen
        cur = self._lerp_wp(self.wp_a, self.wp_b, self.seg_t)
        self._set(prog, "u_cc", cur)

        # PAN-45 bookkeeping (Dots vocabulary)
        if mv == 2:
            if not self._pan_active:
                self._pan_active = True
                self._pan_timer = 0.0
                self._roll_pan_dir()
            dt = now - self._last_now if self._last_now else 0.016
            self._pan_timer += dt
            if self._pan_timer >= PAN_REROLL:
                self._pan_timer = 0.0
                self._roll_pan_dir()
        else:
            self._pan_active = False
        self._set(prog, "u_pandir", self.pandir)

        self._last_now = now
