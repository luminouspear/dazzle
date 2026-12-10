# dazzle/scenes/comets.py
# COMET LINES — etch2-style trail-buffer rewrite (the original
# analytic-fragment-shader comets engine is retired; see
# retired/comets_original.py at the repo root).
#
# WHY: comets.py shades every pixel against up to 42 comets x 8 tail
# segments analytically each frame (~336 point-segment tests + exp
# auras per pixel). This scene moves the tails OUT of the fragment
# shader entirely, using the same architecture as mode_scenes/etch2:
#
#   * A persistent additive "trail" FBO remembers committed ink.
#   * Each frame, ONLY the new stretch of each comet's path is drawn
#     as a small mitered ribbon into that FBO (O(new geometry), not
#     O(all geometry x pixels)).
#   * A fullscreen fade pass multiplies the trail by exp(-dt/trail_s)
#     — the decaying buffer IS the comet tail, arcing perfectly since
#     it is the true path.
#   * The composite shader is cheap: trail texture fetch + per-comet
#     head glow splats (<=64 exp points) + audio response + knee.
#
# Teleports (edge wraps, meteor respawns) reset the commit point so a
# ribbon is never drawn across the screen.
#
# CONTROLS (same slots as comets.py):
#   Q MODE     — DRIFT / METEORS / ORBIT
#   W RECOLOR  — action: cycle SOLID <-> GRADIENT
#   E STREAK   — NONE / SHORT / MIXED / LONG (maps to trail half-life)
#   R RESPONSE — GENTLE / NORMAL / HOT / HAIRTRIGGER (head glow + band)
#   T SIZE     — UNIFORM / SUBTLE / VARIED / WILD (ribbon width)
#   Y SPEED    — SLOW / CRUISE / FAST / HYPER
import math
import random
from collections import deque
import numpy as np
import moderngl
import pyglet
from pyglet.window import key as K

from .base import Scene, COMMON_GLSL, INTERACT_UNIFORMS

# ------------------------------------------------------------------
# NAMED CONSTANTS (positions/lengths centered uv units, 0,0 centre,
# aspect-corrected x; half height = 0.5 — same as comets.py)
# ------------------------------------------------------------------

NUM_COMETS = 42           # active comet count
CSLOTS = 64               # composite head-glow capacity
NUM_ORBIT = 64
HIST_MAX = 120            # position-history samples per comet

SPAWN_MARGIN = 0.06
FLIGHT_SPEED = 0.14
DT_CLAMP = 0.10

# METEORS mode
METEOR_SPREAD = 0.35

# ORBIT mode
ORBIT_GM = 0.055
ORBIT_MIN_R = 0.10
ORBIT_MIN_PUSH = 0.45
ORBIT_VARIANCE = 1.0
ORBIT_R_MIN_FRAC = 0.10
ORBIT_R_MAX_FRAC = 0.95

# ORBIT audio-response breathing (R makes the well's gravity swing)
ORBIT_RESP_SWING = 0.35   # rms-driven GM swing factor at R=1.0
ORBIT_RESP_PHASE = 0.30   # per-comet sinusoidal desync amplitude
ORBIT_ESCAPE_R = 1.8      # slingshot recycle radius (x half-heights)
# EXAGGERATION: high R (HOT/HAIRTRIGGER) widens the whole swing range
# — the gravity well surges on loud passages, comets plunge inward
# and slingshot out on wild elliptical arcs. Zero at GENTLE/NORMAL.
ORBIT_RESP_EXAG = 0.9     # extra GM swing multiplier at R=HAIRTRIGGER

# FOUNTAIN mode
FOUNT_NOZZLE_Y = 1.25     # nozzle Y below the screen (x half-heights)
FOUNT_G = 0.9             # downward gravity
FOUNT_UP = 1.15           # launch speed from the nozzle
FOUNT_SPREAD = 0.35       # lateral launch spread (radians)

# FIREWORKS mode (ascent from below screen + beat-triggered bursts)
FW_LAUNCH_V = 1.5         # ascent speed (fraction of half-height / s)
FW_BURST_N = 24           # sparks per beat volley
FW_BURST_V = 0.85         # radial spark speed at detonation
FW_BURST_G = 0.35         # spark gravity (lighter than fountain shells)
FW_DRAG = 1.4             # per-second spark velocity damping
FW_PAD_SPREAD = 0.85      # launch-pad x spread across the baseline
                           # (fraction of half-width; was +-0.06 centre)
FW_CHAIN_P = 0.20         # chance a detonation spawns a SECONDARY
                           # firework at the burst point (which rolls
                           # the same chance again — recursive chains)
FW_CHAIN_MAXDEPTH = 4    # hard cap: generation depth of chains
FW_CHAIN_V = 1.1          # secondary ascent speed (fraction of the
                           # parent burst's spark speed)

# VORTEX mode
VORT_W = 1.4              # base angular speed (rad/s)
VORT_INHALE = 0.015       # slow inward spiral speed (fraction/s)

# BOUNCE mode
BOUNCE_M = 0.02           # reflection inset from the frame edges

# LISSAJOUS mode
LISS_X = 0.42             # horizontal amplitude (half-width fracs)
LISS_Y = 0.38             # vertical amplitude (half-height fracs)
LISS_FREQS = [1.0, 2.0, 2.0, 3.0, 3.0]
LISS_FREQS_B = [2.0, 3.0, 1.0, 4.0, 2.0]
LISS_DRIFT = 0.11         # phase drift speed (rad/s)
LISS_X_RMS = 1.0          # horizontal amplitude at max response (edge)
LISS_RMS_KICK = 0.25      # extra transient width kick on loud hits

# CHASE mode (roaming attractor)
CHASE_PULL = 2.2          # steering acceleration toward the target
CHASE_VMAX = 1.2          # pursuit speed ceiling
CHASE_ROAM_S = 4.0        # seconds per roam waypoint
CHASE_JITTER = 0.35       # per-comet wander strength

# SWARM mode (mutual attraction, cheap sampled flock)
SWARM_PULL = 0.55         # attraction to the swarm centroid
SWARM_JITTER = 0.9        # per-comet random course noise
SWARM_VMAX = 1.0          # swarm speed ceiling

# tails: trail-buffer half-lives, seconds (E presets). NONE decays in
# ~1 frame; LONG lingers about as long as comets.py's LONG streaks.
TRAIL_S_PRESETS = [0.02, 0.30, 0.55, 1.10]
STREAK_NAMES = ["NONE", "SHORT", "MIXED", "LONG"]

# sizes
SIZE_VAR_LO = 0.45
SIZE_VAR_HI = 6.00

# speed factor spread
SPEED_VAR_LO = 0.60
SPEED_VAR_HI = 1.50

# ribbon look (world units, half height = 0.5)
INK_HW = 0.0035           # base ribbon half-width at size 1
INK_BRIGHT = 0.55         # committed ink brightness
BAND_PULSE = 1.2          # band pulse on ink brightness at commit

# head glow (composite shader tuning)
HEAD_R = 0.010            # head splat core radius (uv-ish)
SPARK_GAIN = 3.4          # pen-tip sparkle gain (raised: hot heads)
SPARK_TIGHT = 900.0
GLOW_TIGHT = 200.0
GLOW_GAIN = 1.6           # head halo gain (raised: bright corona)
PAPER_KNEE = 0.30
TONE_COL = (0.85, 0.95, 1.0)

# ---- hot head ink -------------------------------------------------
# The freshest stretch of each comet's trail commits HOTTER ink with
# an exponential ramp back to baseline, so the head of the trail
# reads brighter than the aging body behind it.
HEAD_HOT_GAIN = 2.0      # ink brightness multiplier at the newest point
HEAD_HOT_TAU = 0.22      # seconds of exponential decay to baseline

# ---- posterize (baseline grade) ------------------------------------
# Quantizes brightness into discrete steps AFTER tone mapping, mixed
# with the smooth image. Subtle by default: flattens gradients into
# banded plates without crushing the streak cores.
POSTER_STEPS = 7.0        # brightness levels (higher = subtler)
POSTER_MIX = 0.45         # 0 = off, 1 = full hard quantize

# ---- size boost (bigger bodies + bigger heads, same trail) --------
SIZE_BOOST = 2.2          # ribbon half-width multiplier (comet bodies)
HEAD_BOOST = 2.6          # composite head-splat radius multiplier
CAP_SCALE = 2.3          # round head-cap radius, ribbon half-widths
CAP_BRIGHT = 1.35         # round head-cap brightness multiplier

# ---- color space (matches original comets' saturated palette) -----
COL_SAT = 0.85            # HSV saturation for comet colors
COL_VAL = 1.0             # HSV value (brightness)

# ---- W color schemes ----------------------------------------------
# SCHEME 0: SOLID (shared drifting hue)
# SCHEME 1: GRADIENT (per-comet stable golden-ratio hues)
# SCHEMES 2..: PALETTE bands (each comet picks a member hue of the
#              palette, staggered along the flock)
# SCHEME last: RANDOM (fresh random scheme family each W press)
PALETTES = [
    # hue stops per palette; comets pick a member + jitter
    ("EMBER",    [0.02, 0.06, 0.10, 0.13]),        # reds/oranges
    ("AURORA",   [0.33, 0.40, 0.45, 0.52]),        # greens/teals
    ("CANDY",    [0.83, 0.88, 0.93, 0.97]),        # magentas/pinks
    ("OCEANIC",  [0.50, 0.55, 0.60, 0.66]),        # cyans/blues
    ("SUNSET",   [0.95, 0.02, 0.07, 0.12]),        # pink-red-orange
    ("IRIS",     [0.60, 0.66, 0.72, 0.78]),        # violets/blues
]
PALETTE_SPREAD = 0.05     # hue jitter inside a palette member

SCHEME_NAMES = ["SOLID", "GRADIENT"] \
    + [name for name, _ in PALETTES] + ["RANDOM"]
N_SCHEME = len(SCHEME_NAMES)              # last = RANDOM roller

MODE_NAMES = ["DRIFT", "METEORS", "ORBIT", "FOUNTAIN", "VORTEX",
              "BOUNCE", "LISSAJOUS", "CHASE", "SWARM", "FIREWORKS"]
RESP_PRESETS = [0.7, 1.4, 2.4, 3.8]
RESP_NAMES = ["GENTLE", "NORMAL", "HOT", "HAIRTRIGGER"]

# ---- R RESPONSE juice (composite + physics) ------------------------
CJ_TRAIL_SWELL = 0.55     # whole-trail brightness swell per rms×resp
CJ_BEAT_FLASH = 0.55      # global beat flash multiplier
CJ_HEAD_SWELL = 0.55      # head radius inflation per resp (band+beat)
CJ_SPEED_PULSE = 0.06     # rms pulses comet speed (physics juice)
CJ_WIGGLE = 0.02          # rms-driven course jitter (drunk flight)
CJ_BAND_THRUST = 0.033    # per-comet thrust along heading from band
SIZE_PRESETS = [0.0, 0.30, 0.65, 1.0]
SIZE_NAMES = ["UNIFORM", "SUBTLE", "VARIED", "WILD"]
SPEED_PRESETS = [0.6, 1.0, 1.6, 2.4]
SPEED_NAMES = ["SLOW", "CRUISE", "FAST", "HYPER"]

OPTS = [
    {"name": "MODE", "labels": MODE_NAMES,
     "values": [float(i) for i in range(len(MODE_NAMES))]},  # slot 0 (Q)
    {"name": "RECOLOR", "labels": SCHEME_NAMES,
     "values": [float(i) for i in range(N_SCHEME)]},  # slot 1 (W action)
    {"name": "STREAK", "labels": STREAK_NAMES,
     "values": TRAIL_S_PRESETS},                        # slot 2 (E)
    {"name": "RESPONSE", "labels": RESP_NAMES,
     "values": RESP_PRESETS},                           # slot 3 (R)
    {"name": "SIZE", "labels": SIZE_NAMES,
     "values": SIZE_PRESETS},                           # slot 4 (T)
    {"name": "SPEED", "labels": SPEED_NAMES,
     "values": SPEED_PRESETS},                          # slot 5 (Y)
]
ACTIONS = {K.W: "action_recolor"}

# ribbon vertex layout: pos2 col3 val1 uv2 = 8 floats per vertex,
# 6 vertices (2 triangles) per segment; uv=(0,-2) = body segment,
# uv in -1..1 = round cap disc (only the head cap is emitted)
RV = 8
MAX_NEW_SEGS = NUM_ORBIT * 8              # per-frame emission budget
MAX_CAPS = 256                            # per-frame round-cap budget
VERT_FLOATS = (MAX_NEW_SEGS + MAX_CAPS) * RV * 6

_GLSL_DEFS = """
#define CSLOTS       %d
#define HEAD_R        %.4f
#define GLOW_GAIN     %.3f
#define GLOW_TIGHT    %.1f
#define SPARK_GAIN    %.3f
#define SPARK_TIGHT   %.1f
#define PAPER_KNEE    %.3f
#define HEAD_BOOST    %.3f
#define POSTER_STEPS  %.1f
#define POSTER_MIX    %.3f
#define CJ_TRAIL_SWELL %.3f
#define CJ_BEAT_FLASH  %.3f
#define CJ_HEAD_SWELL  %.3f
""" % (CSLOTS, HEAD_R, GLOW_GAIN, GLOW_TIGHT, SPARK_GAIN, SPARK_TIGHT,
       PAPER_KNEE, HEAD_BOOST, POSTER_STEPS, POSTER_MIX,
       CJ_TRAIL_SWELL, CJ_BEAT_FLASH, CJ_HEAD_SWELL)

# composite: trail texture + head glows + response + knee. NO tail
# geometry here — the trail buffer carries it.
FRAG_SRC = """
#version 330
""" + INTERACT_UNIFORMS + _GLSL_DEFS + """
uniform sampler2D u_trail;
uniform int   u_comet_n;
uniform vec2  u_head[CSLOTS];
uniform vec3  u_headcol[CSLOTS];
uniform float u_resp;      // R scalar
uniform float u_hueShift;
in  vec2 v_uv;
out vec4 frag;
""" + COMMON_GLSL + """
void main() {
    vec2 uv = v_uv;
    vec2 suv = uv - 0.5;
    suv.x *= u_res.x / u_res.y;

    vec3 col = texture(u_trail, uv).rgb;

    // ---- R RESPONSE juice: three stacked layers --------------------
    //  1. whole-trail swell: rms swells the entire scene brightness
    //  2. beat flash: heads and trail bloom hard on every beat
    //  3. band-split trails: each comet's tail brightens with its
    //     own frequency band's live level (per-comet pulse color-coded)
    float beat = pow(u_beat, 1.5);
    float swell = CJ_TRAIL_SWELL * u_resp * u_rms;      // layer 1
    float flash = 1.0 + CJ_BEAT_FLASH * beat * (0.4 + 0.3 * u_resp);
    col *= (1.0 + swell) * flash;

    // glowing heads: small intense core + smooth halo, pulsing with
    // each comet's own band; R scales both pulse depth and head SIZE
    for (int i = 0; i < CSLOTS; i++) {
        if (i >= u_comet_n) break;
        int bi = int(mod(float(i), 5.0));
        float band = clamp(u_ch[bi] * u_amt[bi], 0.0, 1.5);
        vec2 d = suv - u_head[i];
        // R now also swells the head radius — heads visibly inflate
        float hr = 1.0 + CJ_HEAD_SWELL * u_resp
                 * (0.5 * band + 0.8 * beat);
        float r2 = dot(d, d) / (HEAD_R * HEAD_R * HEAD_BOOST
                                * HEAD_BOOST * hr * hr);
        float pulse = (0.55 + 1.4 * u_resp * (band + 0.35 * beat))
                    * (0.75 + 0.5 * beat);
        float tip = exp(-r2 * SPARK_TIGHT);
        float halo = exp(-r2 * (GLOW_TIGHT * 0.45)) * 0.30;
        col += u_headcol[i] * (tip * SPARK_GAIN + halo * GLOW_GAIN)
             * pulse;
    }

    // soft-knee exposure (matches etch2/comets tonemap character)
    float mx = max(max(col.r, col.g), col.b);
    if (mx > 1.0 - PAPER_KNEE) {
        float x = max(mx - (1.0 - PAPER_KNEE), 0.0);
        float k = 1.0 - (x * x) / (PAPER_KNEE * PAPER_KNEE + x * x)
                * PAPER_KNEE;
        col *= k;
    }

    // posterize grade: quantize brightness into steps, hue preserved
    // (chromaticity kept, luminance banded), blended with the smooth
    // image so edges stay soft rather than crunchy
    float lum = dot(col, vec3(0.2126, 0.7152, 0.0722));
    float q = floor(lum * POSTER_STEPS + 0.5) / POSTER_STEPS;
    vec3 poster = (lum > 1e-5) ? col * (q / lum) : col;
    col = mix(col, poster, POSTER_MIX);

    frag = vec4(min(col, vec3(1.0)), 1.0);
}
"""

# ribbon shader: flat colored value-modulated triangles
RIBBON_VERT = """
#version 330
in vec2  in_pos;
in vec3  in_col;
in float in_val;
in vec2  in_uv;
out vec3 v_col;
out float v_val;
out vec2 v_uv;
void main() {
    gl_Position = vec4(in_pos, 0.0, 1.0);
    v_col = in_col;
    v_val = in_val;
    v_uv = in_uv;
}
"""

RIBBON_FRAG = """
#version 330
in vec3 v_col;
in float v_val;
in vec2 v_uv;
out vec4 frag;
void main() {
    // round cap mode: |v_uv| <= 1 is a disc (anti-aliased edge);
    // body segments carry v_uv.y < -1.5 and skip the discard
    if (v_uv.y > -1.5) {
        float rr = dot(v_uv, v_uv);
        if (rr > 1.0) discard;
        float aa = smoothstep(1.0, 0.85, rr);
        frag = vec4(min(v_col * v_val * aa, vec3(1.0)), 1.0);
        return;
    }
    frag = vec4(min(v_col * v_val, vec3(1.0)), 1.0);
}
"""

# fullscreen fade pass for the trail buffer
FADE_VERT = """
#version 330
in vec2 in_pos;
void main() { gl_Position = vec4(in_pos, 0.0, 1.0); }
"""

FADE_FRAG = """
#version 330
uniform float u_f;
out vec4 frag;
void main() { frag = vec4(u_f, u_f, u_f, 1.0); }
"""


def hsv_rgb(h):
    """Saturated HSV->RGB matching the original comets' color space
    (COL_SAT saturation, full value)."""
    if h is None:
        return TONE_COL
    h = h % 1.0
    i = int(h * 6.0) % 6
    f = h * 6.0 - int(h * 6.0)
    p = 0.0
    q = COL_VAL - COL_VAL * COL_SAT * f
    t = COL_VAL - COL_VAL * COL_SAT * (1.0 - f)
    return [(COL_VAL, t, p), (q, COL_VAL, p), (p, COL_VAL, t),
            (p, q, COL_VAL), (t, p, COL_VAL), (COL_VAL, p, q)][i]


class _Pen:
    __slots__ = ("x", "y", "vx", "vy", "speed0", "tailvar", "szvar",
                 "hist", "lx", "ly", "hue", "band", "drawn_t",
                 "liss_a", "liss_b", "theta", "radi", "well",
                 "phase", "target", "state")


class CometsScene(Scene):
    scene_id = "comets"
    display_name = "Comet Lines"
    default_params = (1.0, 0.60, 0.5, 1.2)
    OPTS = OPTS
    ACTIONS = ACTIONS
    interactive = True
    FRAG_SRC = FRAG_SRC

    def __init__(self):
        super().__init__()
        self.agents = []
        self.mode = -1
        self.hue = 0.0
        self.scheme = 1.0             # W: 1 = per-comet gradient
        self.family_name = "GRADIENT"
        self._pal_idx = [random.randint(0, 3) for _ in range(64)]
        self.spd_mul = 1.0
        self._now = 0.0
        self._gl = None
        self._gl_size = None
        self._wipe_trail = False

    # ---------- W action ----------
    def action_recolor(self, app):
        # W: cycle SOLID -> GRADIENT -> each palette -> RANDOM, with a
        # fresh hue roll per press; RANDOM resolves to a random family
        self.scheme = (self.scheme + 1.0) % N_SCHEME
        fam = SCHEME_NAMES[int(self.scheme)]
        self.family_name = fam
        if fam == "RANDOM":
            pick = random.randint(0, N_SCHEME - 2)
            self.scheme = float(pick)
            self.family_name = SCHEME_NAMES[pick]
        self.hue = random.choice([0.0, random.random()])
        # no trail wipe — color changes apply to NEW ink only, so
        # existing comets keep their glow and recolor in place

    def action_slot_label(self, slot):
        if slot == 1:
            return "RECOLOR: %s" % self.family_name
        return "-"

    # ---------- agents ----------
    def _spawn_at(self, x, y):
        ang = random.uniform(0.0, 6.2831853)
        p = _Pen()
        p.x, p.y = x, y
        p.vx = math.cos(ang) * FLIGHT_SPEED
        p.vy = math.sin(ang) * FLIGHT_SPEED
        p.speed0 = random.uniform(SPEED_VAR_LO, SPEED_VAR_HI)
        p.tailvar = random.uniform(0.5, 1.6)
        p.szvar = random.uniform(SIZE_VAR_LO, SIZE_VAR_HI)
        p.hist = deque(maxlen=HIST_MAX)
        p.lx = None                   # last committed ink point
        p.drawn_t = 0.0
        p.hue = None                  # filled per-frame by color mode
        p.band = len(self.agents) % 5
        p.liss_a = 1.0                # LISSAJOUS x-frequency index
        p.liss_b = 2.0                # LISSAJOUS y-frequency index
        p.theta = random.uniform(0.0, 6.2831853)   # VORTEX angle
        p.radi = random.uniform(0.15, 0.85)        # VORTEX radius frac
        p.well = 0                    # ORBIT well assignment
        p.phase = random.uniform(0.0, 6.2831853)   # motion personality
        p.target = None               # CHASE roaming attractor pos
        p.state = 0                   # FIREWORKS: 0=ascending 1=spark
        return p

    def _fill_flock(self, hw, hh, count):
        while len(self.agents) < count:
            self.agents.append(self._spawn_at(
                random.uniform(-hw, hw), random.uniform(-hh, hh)))
        if len(self.agents) > count:
            del self.agents[count:]

    def _retarget(self, mode):
        for p in self.agents:
            sp = FLIGHT_SPEED * p.speed0
            if mode == 1:                       # METEORS
                ang = -math.pi / 2.0 + random.uniform(
                    -METEOR_SPREAD, METEOR_SPREAD)
                p.vx = math.cos(ang) * sp
                p.vy = math.sin(ang) * sp
            elif mode == 2:                     # ORBIT: tangential
                dx, dy = p.x, p.y
                r = max(math.hypot(dx, dy), ORBIT_MIN_R)
                v = math.sqrt(ORBIT_GM / r) \
                    * (1.0 + ORBIT_VARIANCE * (p.speed0 - 1.0))
                p.vx = -dy / r * v
                p.vy = dx / r * v
            elif mode == 3:                     # FOUNTAIN: up the middle
                ang = random.uniform(-FOUNT_SPREAD, FOUNT_SPREAD)
                p.vx = math.sin(ang) * FOUNT_UP * p.speed0
                p.vy = math.cos(ang) * FOUNT_UP * p.speed0
            elif mode == 4:                     # VORTEX: tangential ring
                dx, dy = p.x, p.y
                r = max(math.hypot(dx, dy), 1e-4)
                v = VORT_W * r
                p.vx = -dy / r * v
                p.vy = dx / r * v
            elif mode == 6:                     # LISSAJOUS: seed phases
                p.theta = random.uniform(0.0, 6.2831853)
                p.vx = p.vy = 0.0
            elif mode == 7:                     # CHASE: mild scatter
                ang = random.uniform(0.0, 6.2831853)
                p.vx = math.cos(ang) * sp
                p.vy = math.sin(ang) * sp
            else:                               # DRIFT/BOUNCE/SWARM
                ang = random.uniform(0.0, 6.2831853)
                p.vx = math.cos(ang) * sp
                p.vy = math.sin(ang) * sp

    def update_cpu(self, app, vals, dt, now):
        dt = min(dt, DT_CLAMP)
        mode = int(round(app.mode_value(0))) % len(MODE_NAMES)
        spdMul = SPEED_PRESETS[int(round(app.mode_value(5))) % 4]
        resp = RESP_PRESETS[int(round(app.mode_value(3))) % 4]
        self.spd_mul = spdMul
        hw, hh = app._extent()
        self._now = now
        self._fill_flock(hw, hh, NUM_ORBIT if mode == 2 else NUM_COMETS)

        if mode != self.mode:
            self._retarget(mode)
            if mode == 2:
                self._seed_orbits(hw, hh)
            elif mode == 3:
                self._seed_fountain(hw, hh)
            elif mode == 6:
                self._seed_lissajous(hw, hh)
            elif mode == 9:
                self._seed_fireworks(hw, hh)
            self.mode = mode
            self._wipe_trail = True       # mode switch: clear old ink

        edge = SPAWN_MARGIN
        span_x = 2.0 * hw + 2.0 * edge
        span_y = 2.0 * hh + 2.0 * edge

        if mode == 2:
            # ORBIT: music breathes the well's gravity (R response).
            # rms swells GM within ORBIT_RESP_SWING, and a per-comet
            # phase offset staggers the breathing so orbits desync and
            # go funky rather than pumping in lockstep.
            rms = float(getattr(app, "last_rms", 0.0) or 0.0)
            breathe = 1.0 + ORBIT_RESP_SWING * resp * rms
            for p in self.agents:
                dx, dy = p.x, p.y
                r = max(math.hypot(dx, dy), 1e-5)
                # EXAGGERATION: the R response widens the whole GM
                # swing range so high-R orbits plunge and slingshot on
                # wild ellipses instead of gently breathing circles
                exag = 1.0 + ORBIT_RESP_EXAG * (resp - 1.0)
                gm = ORBIT_GM * breathe \
                    * (1.0 + ORBIT_RESP_PHASE * resp * exag * rms
                       * math.sin(now * 2.1 + p.phase))
                acc = -gm / (r * r * r)
                ax, ay = dx * acc, dy * acc
                if r < ORBIT_MIN_R:
                    ax -= dx / r * ORBIT_MIN_PUSH
                    ay -= dy / r * ORBIT_MIN_PUSH
                p.vx += ax * dt
                p.vy += ay * dt
                p.x += p.vx * spdMul * dt
                p.y += p.vy * spdMul * dt
                # slingshot recycle: energy breathed in by the music
                # can eject a comet; re-seed it on a fresh ring so the
                # flock stays on screen
                rr = math.hypot(p.x, p.y)
                if rr > ORBIT_ESCAPE_R * hh:
                    a = random.uniform(0.0, 6.2831853)
                    nr = random.uniform(ORBIT_R_MIN_FRAC,
                                        ORBIT_R_MAX_FRAC) * hh
                    p.x = math.cos(a) * nr
                    p.y = math.sin(a) * nr
                    v = math.sqrt(ORBIT_GM / nr)
                    p.vx = -math.sin(a) * v
                    p.vy = math.cos(a) * v
                    p.lx = None
                    p.hist.clear()
                p.hist.append((now, p.x, p.y))
        elif mode == 9:
            # FIREWORKS: ascend from below the screen like fountain
            # shells; on each beat a volley detonates into radial
            # sparks (light gravity + drag => classic burst)
            beat = float(getattr(app, "last_beat", 0.0) or 0.0)
            if beat > 0.45:
                # detonate a volley: the FW_BURST_N highest ascending
                # comets burst this frame
                asc = sorted((q for q in self.agents if q.state == 0),
                             key=lambda q: -q.y)[:FW_BURST_N]
                chains = []          # queued secondary detonations
                for q in asc:
                    q.state = 1
                    a0 = random.uniform(0.0, 6.2831853)
                    v = FW_BURST_V * random.uniform(0.7, 1.3)
                    q.vx = math.cos(a0) * v
                    q.vy = math.sin(a0) * v
                    q.lx = None
                    q.hist.clear()
                    # CHAIN: a burst has a chance to spawn a secondary
                    # firework at the detonation point (which rolls the
                    # same chance for ITS burst, recursively, bounded)
                    if random.random() < FW_CHAIN_P:
                        chains.append((q.x, q.y, 1))
                self._fw_chains = chains
            pad_y = -hh * FOUNT_NOZZLE_Y
            for p in self.agents:
                if p.state == 0:
                    # ascent: slight lateral sway, no gravity yet
                    p.y += FW_LAUNCH_V * spdMul * dt
                    p.x += (math.sin(now * 2.0 + p.phase) * 0.06
                            * spdMul) * dt
                    apex = random.uniform(0.3, 0.9) * hh
                    if p.y > apex:
                        p.state = 1     # reached apogee: burst anyway
                        a0 = random.uniform(0.0, 6.2831853)
                        v = FW_BURST_V * random.uniform(0.7, 1.3)
                        p.vx = math.cos(a0) * v
                        p.vy = math.sin(a0) * v
                        p.lx = None
                        p.hist.clear()
                        # apogee bursts roll the chain chance too
                        if random.random() < FW_CHAIN_P:
                            self._fw_chains.append((p.x, p.y, 1))
                else:
                    # spark: radial coast with drag and light gravity
                    p.vx *= math.exp(-FW_DRAG * dt)
                    p.vy = p.vy * math.exp(-FW_DRAG * dt) \
                        - FW_BURST_G * dt
                    p.x += p.vx * spdMul * dt
                    p.y += p.vy * spdMul * dt
                    # dead spark: recruit into a queued chain burst if
                    # one is waiting (secondary firework), else recycle
                    # to the launch pad
                    if p.y < pad_y:
                        if getattr(self, "_fw_chains", None):
                            cx, cy, depth = self._fw_chains.pop(0)
                            p.state = 1      # burst in place, mid-air
                            p.x = cx
                            p.y = cy
                            a0 = random.uniform(0.0, 6.2831853)
                            v = FW_BURST_V * FW_CHAIN_V \
                                * random.uniform(0.7, 1.3)
                            p.vx = math.cos(a0) * v
                            p.vy = math.sin(a0) * v
                            if random.random() < FW_CHAIN_P \
                                    and depth < FW_CHAIN_MAXDEPTH:
                                self._fw_chains.append(
                                    (cx, cy, depth + 1))
                        else:
                            p.state = 0
                            p.x = random.uniform(-hw, hw) \
                                * FW_PAD_SPREAD
                            p.y = pad_y
                        p.lx = None
                        p.hist.clear()
                p.hist.append((now, p.x, p.y))
        elif mode == 3:
            # FOUNTAIN: launch from below the bottom edge, ballistic
            # arc, respawn at the nozzle after falling out
            pad_y = -hh * FOUNT_NOZZLE_Y
            for p in self.agents:
                p.vy -= FOUNT_G * dt
                p.x += p.vx * spdMul * dt
                p.y += p.vy * spdMul * dt
                if p.y < pad_y or abs(p.x) > hw + edge:
                    p.x = random.uniform(-0.05, 0.05)
                    p.y = pad_y
                    ang = random.uniform(-FOUNT_SPREAD, FOUNT_SPREAD)
                    sp = FOUNT_UP * random.uniform(0.8, 1.25) * p.speed0
                    p.vx = math.sin(ang) * sp
                    p.vy = math.cos(ang) * sp
                    p.lx = None
                    p.hist.clear()
                p.hist.append((now, p.x, p.y))
        elif mode == 4:
            # VORTEX: angular rotation with a slow inward inhale;
            # respawn at a random radius when sucked past the centre
            for p in self.agents:
                p.theta += VORT_W * p.speed0 * spdMul * dt
                p.radi = max(p.radi - VORT_INHALE * dt * spdMul, 0.02)
                if p.radi <= 0.021:
                    p.radi = random.uniform(0.55, 0.95)
                    p.theta = random.uniform(0.0, 6.2831853)
                r = p.radi * hh
                px = math.cos(p.theta) * r * 1.2
                py = math.sin(p.theta) * r
                p.x += (px - p.x) * min(dt * 6.0, 1.0)
                p.y += (py - p.y) * min(dt * 6.0, 1.0)
                p.hist.append((now, p.x, p.y))
        elif mode == 6:
            # LISSAJOUS: phase-driven figure paths (smooth & curvy).
            # R response swells the horizontal amplitude up to the
            # screen edge (LISS_X_RMS at rms=1), and rms adds a
            # transient kick on top so loud passages sweep wider.
            rms = float(getattr(app, "last_rms", 0.0) or 0.0)
            amp_x = LISS_X + (LISS_X_RMS - LISS_X) \
                * min(resp * rms, 1.0)
            amp_x = min(amp_x * (1.0 + LISS_RMS_KICK * rms), 1.0) * hw
            amp_y = LISS_Y * (1.0 + 0.35 * resp * rms) * hh
            for p in self.agents:
                fx = LISS_FREQS[int(p.liss_a) % len(LISS_FREQS)]
                fy = LISS_FREQS_B[int(p.liss_b) % len(LISS_FREQS_B)]
                ph = p.theta + now * LISS_DRIFT * spdMul
                px = math.cos(ph * fx + p.phase) * amp_x
                py = math.sin(ph * fy) * amp_y
                p.x += (px - p.x) * min(dt * 5.0, 1.0)
                p.y += (py - p.y) * min(dt * 5.0, 1.0)
                p.hist.append((now, p.x, p.y))
        elif mode == 7:
            # CHASE: flock steers toward a roaming attractor point
            tw = (now // CHASE_ROAM_S) * CHASE_ROAM_S
            tx = math.sin(tw * 0.61) * hw * 0.8
            ty = math.sin(tw * 0.83 + 1.7) * hh * 0.75
            for p in self.agents:
                dx, dy = tx - p.x, ty - p.y
                d = max(math.hypot(dx, dy), 1e-4)
                p.vx += (dx / d * CHASE_PULL
                         + random.uniform(-CHASE_JITTER,
                                          CHASE_JITTER)) * dt
                p.vy += (dy / d * CHASE_PULL
                         + random.uniform(-CHASE_JITTER,
                                          CHASE_JITTER)) * dt
                v = math.hypot(p.vx, p.vy)
                if v > CHASE_VMAX:
                    p.vx *= CHASE_VMAX / v
                    p.vy *= CHASE_VMAX / v
                p.x += p.vx * spdMul * dt
                p.y += p.vy * spdMul * dt
                p.hist.append((now, p.x, p.y))
        elif mode == 8:
            # SWARM: attraction to the flock centroid + wander noise
            cx = sum(q.x for q in self.agents) / max(len(self.agents), 1)
            cy = sum(q.y for q in self.agents) / max(len(self.agents), 1)
            for p in self.agents:
                p.vx += ((cx - p.x) * SWARM_PULL
                         + random.uniform(-SWARM_JITTER,
                                          SWARM_JITTER)) * dt
                p.vy += ((cy - p.y) * SWARM_PULL
                         + random.uniform(-SWARM_JITTER,
                                          SWARM_JITTER)) * dt
                v = math.hypot(p.vx, p.vy)
                if v > SWARM_VMAX:
                    p.vx *= SWARM_VMAX / v
                    p.vy *= SWARM_VMAX / v
                p.x += p.vx * spdMul * dt
                p.y += p.vy * spdMul * dt
                p.hist.append((now, p.x, p.y))
        else:
            # DRIFT/METEORS/BOUNCE/SWARM physics juice (R-driven):
            #  * speed pulses with rms (flock surges with the music)
            #  * per-comet thrust along heading from its own band
            #  * drunk-flight wiggle: course jitter scaled by rms×resp
            rms_now = float(getattr(app, "last_rms", 0.0) or 0.0)
            beat_now = float(getattr(app, "last_beat", 0.0) or 0.0)
            speed_now = spdMul * (1.0 + CJ_SPEED_PULSE * resp * rms_now)
            groups = list(getattr(app, "channel_levels",
                                  [0.0] * 5))[:5]
            amts = getattr(app, "channel_amounts", [1.0] * 5)
            for p in self.agents:
                # band thrust: comet accelerates along its heading
                # proportional to its own band's live level
                bi = p.band % 5
                band_lvl = min(groups[bi] * amts[bi], 1.5)
                sp0 = FLIGHT_SPEED * p.speed0
                vx0, vy0 = p.vx, p.vy
                vlen = max(math.hypot(vx0, vy0), 1e-6)
                thrust = CJ_BAND_THRUST * resp * band_lvl * dt
                p.vx += vx0 / vlen * thrust
                p.vy += vy0 / vlen * thrust
                # drunk flight: rms-scaled course jitter
                wig = CJ_WIGGLE * resp * rms_now * dt * 6.0
                if wig > 1e-6:
                    a = random.uniform(-wig, wig)
                    ca, sa = math.cos(a), math.sin(a)
                    nvx = p.vx * ca - p.vy * sa
                    nvy = p.vx * sa + p.vy * ca
                    p.vx, p.vy = nvx, nvy
                p.x += p.vx * speed_now * dt
                p.y += p.vy * speed_now * dt
                teleport = False
                if mode == 1:
                    if p.y < -(hh + edge) or p.x < -(hw + edge) \
                            or p.x > hw + edge:
                        p.x = random.uniform(-hw, hw)
                        p.y = hh + edge
                        ang = -math.pi / 2.0 + random.uniform(
                            -METEOR_SPREAD, METEOR_SPREAD)
                        sp = FLIGHT_SPEED * p.speed0
                        p.vx = math.cos(ang) * sp
                        p.vy = math.sin(ang) * sp
                        teleport = True
                elif mode == 5:
                    # BOUNCE: reflect off inner walls, no wrap
                    xm, ym = hw - BOUNCE_M, hh - BOUNCE_M
                    if p.x > xm:
                        p.x = xm
                        p.vx = -abs(p.vx)
                    elif p.x < -xm:
                        p.x = -xm
                        p.vx = abs(p.vx)
                    if p.y > ym:
                        p.y = ym
                        p.vy = -abs(p.vy)
                    elif p.y < -ym:
                        p.y = -ym
                        p.vy = abs(p.vy)
                else:
                    if p.x > hw + edge:
                        p.x -= span_x
                        teleport = True
                    elif p.x < -(hw + edge):
                        p.x += span_x
                        teleport = True
                    if p.y > hh + edge:
                        p.y -= span_y
                        teleport = True
                    elif p.y < -(hh + edge):
                        p.y += span_y
                        teleport = True
                if teleport:
                    p.lx = None           # no ink across teleports
                    p.hist.clear()
                p.hist.append((now, p.x, p.y))

    def _seed_orbits(self, hw, hh):
        hh_max = max(hh, 1e-4)
        r_lo = ORBIT_R_MIN_FRAC * hh_max
        r_hi = ORBIT_R_MAX_FRAC * hh_max
        for p in self.agents:
            r = random.uniform(r_lo, r_hi)
            a = random.uniform(0.0, 6.2831853)
            p.x = math.cos(a) * r
            p.y = math.sin(a) * r
            v = math.sqrt(ORBIT_GM / r) \
                * (1.0 + ORBIT_VARIANCE * (p.speed0 - 1.0))
            p.vx = -math.sin(a) * v
            p.vy = math.cos(a) * v
            p.lx = None
            p.hist.clear()

    def _seed_fountain(self, hw, hh):
        """FOUNTAIN starts with a live plume already arcing (nozzle
        sits below the bottom of the screen)."""
        pad_y = -hh * FOUNT_NOZZLE_Y
        for p in self.agents:
            p.x = random.uniform(-0.06, 0.06)
            p.y = pad_y + random.uniform(0.0, 0.8) * hh * 0.9
            ang = random.uniform(-FOUNT_SPREAD, FOUNT_SPREAD)
            sp = FOUNT_UP * random.uniform(0.8, 1.25) * p.speed0
            p.vx = math.sin(ang) * sp
            p.vy = math.cos(ang) * sp
            p.lx = None
            p.hist.clear()

    def _seed_lissajous(self, hw, hh):
        """LISSAJOUS spreads comets over random phases so the figure
        starts populated rather than bunching at one point."""
        for p in self.agents:
            p.theta = random.uniform(0.0, 6.2831853)
            p.lx = None
            p.hist.clear()

    def _seed_fireworks(self, hw, hh):
        """FIREWORKS: stagger launch pads and ascent progress so the
        sky starts populated instead of waiting for the first volley."""
        pad_y = -hh * FOUNT_NOZZLE_Y
        for p in self.agents:
            p.state = 0
            p.x = random.uniform(-hw, hw) * FW_PAD_SPREAD
            p.y = pad_y + random.uniform(0.0, 0.8) * hh
            p.lx = None
            p.hist.clear()
        self._fw_chains = []

    # ---------------- GL resources -----------------------------------
    def _ensure_gl(self, ctx, w, h):
        try:
            prog = ctx.program(vertex_shader=RIBBON_VERT,
                               fragment_shader=RIBBON_FRAG)
            buf = ctx.buffer(reserve=VERT_FLOATS * 4)
            vao = ctx.vertex_array(
                prog, [(buf, "2f 3f 1f 2f",
                        "in_pos", "in_col", "in_val", "in_uv")])
            # trail buffer at native res, f2: plenty of precision for
            # additive ink, half the bandwidth of f4
            tex = ctx.texture((w, h), 4, dtype="f2")
            tex.filter = (moderngl.LINEAR, moderngl.LINEAR)
            tex.repeat_x = False
            tex.repeat_y = False
            fbo = ctx.framebuffer(color_attachments=[tex])
            fbo.viewport = (0, 0, w, h)
            fprog = ctx.program(vertex_shader=FADE_VERT,
                                fragment_shader=FADE_FRAG)
            quad = ctx.buffer(np.array(
                [-1, -1, 1, -1, -1, 1, 1, 1], dtype="f4").tobytes())
            fvao = ctx.vertex_array(fprog, [(quad, "2f", "in_pos")])
            self._gl = {"prog": prog, "buf": buf, "vao": vao,
                        "tex": tex, "fbo": fbo,
                        "fprog": fprog, "fvao": fvao}
            self._gl_size = (w, h)
            return True
        except Exception as exc:
            print("[comets] GL setup failed: %r" % (exc,), flush=True)
            self._gl = None
            return False

    def _emit_polyline(self, trail, r, g, b, val, hw_px, ext, arr,
                       base):
        """Mitered ribbon for a short polyline (NEW stretch only).
        Writes vertices at float offset `base` in arr.
        Returns (vertices_written, next_base)."""
        n = len(trail)
        max_segs = (arr.size - base) // 36
        segs = 0
        for s in range(n - 1):
            if segs >= max_segs:
                break
            ax, ay = trail[s]
            bx, by = trail[s + 1]
            dx, dy = bx - ax, by - ay
            d = math.hypot(dx, dy)
            if d < 1e-9:
                continue
            nx, ny = -dy / d, dx / d
            if s > 0:
                pdx = trail[s][0] - trail[s - 1][0]
                pdy = trail[s][1] - trail[s - 1][1]
                pl = math.hypot(pdx, pdy)
                if pl > 1e-9:
                    ca = (pdx * dx + pdy * dy) / (pl * d)
                    ca = min(1.0, max(-1.0, ca))
                    ea = hw_px * math.sqrt(
                        (1.0 + ca) / max(1e-6, 1.0 - ca))
                    ea = min(ea, hw_px * 4.0)
                    ax -= (dx / d) * ea
                    ay -= (dy / d) * ea
            if s < n - 2:
                ndx = trail[s + 2][0] - trail[s + 1][0]
                ndy = trail[s + 2][1] - trail[s + 1][1]
                nl = math.hypot(ndx, ndy)
                if nl > 1e-9:
                    ca = (ndx * dx + ndy * dy) / (nl * d)
                    ca = min(1.0, max(-1.0, ca))
                    eb = hw_px * math.sqrt(
                        (1.0 + ca) / max(1e-6, 1.0 - ca))
                    eb = min(eb, hw_px * 4.0)
                    bx += (dx / d) * eb
                    by += (dy / d) * eb
            cx0 = (ax - hw_px * nx) / ext * 2.0
            cy0 = (ay - hw_px * ny) * 2.0
            cx1 = (bx - hw_px * nx) / ext * 2.0
            cy1 = (by - hw_px * ny) * 2.0
            cx2 = (ax + hw_px * nx) / ext * 2.0
            cy2 = (ay + hw_px * ny) * 2.0
            cx3 = (bx + hw_px * nx) / ext * 2.0
            cy3 = (by + hw_px * ny) * 2.0
            # body segment marker uv: y = -2 (shader skips cap logic)
            uvs = ((0.0, -2.0), (0.0, -2.0), (0.0, -2.0),
                   (0.0, -2.0), (0.0, -2.0), (0.0, -2.0))
            i = base + segs * 6 * RV
            for vi in range(6):
                o = i + vi * RV
                arr[o:o + 2] = (cx0, cy0) if vi == 0 else \
                    (cx1, cy1) if vi == 1 else \
                    (cx2, cy2) if vi == 2 else \
                    (cx1, cy1) if vi == 3 else \
                    (cx3, cy3) if vi == 4 else (cx2, cy2)
                arr[o + 2:o + 5] = (r, g, b)
                arr[o + 5] = val
                arr[o + 6:o + 8] = uvs[vi]
            segs += 1
        return segs * 6, base + segs * 6 * RV

    def _emit_cap(self, x, y, rad, r, g, b, val, ext, arr, base):
        """Round head cap: one billboard quad covering the disc
        centred on the comet head, uv -1..1 = disc extent."""
        if base >= arr.size:
            return 0, base
        cx = (x / ext) * 2.0
        cy = y * 2.0
        rx = rad / ext * 2.0
        ry = rad * 2.0
        corners = ((-1, -1), (1, -1), (-1, 1),
                   (1, -1), (1, 1), (-1, 1))
        i = base
        for (cu, cv) in corners:
            arr[i:i + 2] = (cx + cu * rx, cy + cv * ry)
            arr[i + 2:i + 5] = (r, g, b)
            arr[i + 5] = val
            arr[i + 6:i + 8] = (cu, cv)
            i += RV
        return 6, i

    # ---------------- per-frame: fade + commit new ink ---------------
    def bind_uniforms(self, prog, app, vals, data, now):
        super().bind_uniforms(prog, app, vals, data, now)

        w, h = app.win.get_framebuffer_size()
        if self._gl is None or self._gl_size != (w, h):
            if not self._ensure_gl(app.ctx, w, h):
                return
            self._wipe_trail = True
        gl = self._gl
        ctx = app.ctx
        ext = app._extent()[0] * 2.0
        trail_s = float(app.mode_value(2))
        sizeMix = SIZE_PRESETS[int(round(app.mode_value(4))) % 4]
        resp = RESP_PRESETS[int(round(app.mode_value(3))) % 4]
        groups = list(app.channel_levels)
        amts = getattr(app, "channel_amounts", [1.0] * 5)
        dt = app.last_dt if app.last_dt > 0 else 1 / 60

        fbo = gl["fbo"]
        fbo.use()
        if getattr(self, "_wipe_trail", False):
            fbo.clear(0.0, 0.0, 0.0, 1.0)
            self._wipe_trail = False
            for p in self.agents:
                p.lx = None

        # TRAIL fade: exponential decay; the fading buffer IS the tail
        if trail_s > 0.0:
            f = math.exp(-dt / max(trail_s, 0.02))
            ctx.enable(moderngl.BLEND)
            ctx.blend_func = (moderngl.ZERO, moderngl.SRC_COLOR)
            gl["fprog"]["u_f"].value = f
            gl["fvao"].render(moderngl.TRIANGLE_STRIP)
            ctx.disable(moderngl.BLEND)

        # commit ONLY the new path stretch per comet
        arr = np.zeros(VERT_FLOATS, dtype="f4")
        total = 0
        base = 0
        solid_hue = (self.hue + now * 0.010) % 1.0
        for idx, p in enumerate(self.agents):
            if not p.hist:
                continue
            since = [e for e in p.hist if e[0] > p.drawn_t]
            if p.lx is None and len(since) < 2:
                p.lx = (p.x, p.y)
                p.drawn_t = now
                continue
            if not since:
                continue
            pts = [(e[1], e[2]) for e in since]
            if p.lx is not None:
                pts.insert(0, p.lx)
            # color: SOLID = one shared drifting hue;
            # GRADIENT = per-comet stable golden-ratio hue;
            # PALETTES = comet picks a member hue (+ jitter, drifting)
            si = int(self.scheme)
            if si == 0:
                hue = solid_hue
            elif si == 1:
                hue = ((idx * 0.6180339887) + self.hue
                       + now * 0.010) % 1.0
            else:
                pal = PALETTES[si - 2][1]
                base_h = pal[self._pal_idx[idx % len(self._pal_idx)]]
                hue = (base_h
                       + random.uniform(-PALETTE_SPREAD,
                                        PALETTE_SPREAD)
                       + now * 0.010) % 1.0
            r, g, b = hsv_rgb(hue)
            bi = p.band % 5
            pg = BAND_PULSE * min(groups[bi] * amts[bi], 1.5)
            val = INK_BRIGHT * (1.0 + pg)
            # hot head: ink brightness ramps exponentially from the
            # newest sample (full HEAD_HOT_GAIN) back over HEAD_HOT_TAU
            # seconds, so the leading edge of every trail is hotter
            # than the aging body behind it
            head_t = since[-1][0]
            hot = math.exp(-(head_t - p.drawn_t) / HEAD_HOT_TAU)
            val *= 1.0 + HEAD_HOT_GAIN * max(hot - 0.15, 0.0)
            hw_px = INK_HW * SIZE_BOOST \
                * (1.0 + (p.szvar - 1.0) * sizeMix) / ext
            nv, base = self._emit_polyline(pts, r, g, b, val, hw_px,
                                           ext, arr, base)
            total += nv
            # round head cap at the newest point: slightly wider than
            # the ribbon so the head reads as a disc, not a stub
            cap_val = min(val * CAP_BRIGHT, 2.0)
            nc, base = self._emit_cap(p.x, p.y, hw_px * CAP_SCALE, r,
                                      g, b, cap_val, ext, arr, base)
            total += nc
            p.lx = pts[-1]
            p.drawn_t = since[-1][0]

        if total:
            gl["buf"].write(arr.tobytes())
            ctx.enable(moderngl.BLEND)
            ctx.blend_func = (moderngl.ONE, moderngl.ONE)
            gl["vao"].render(moderngl.TRIANGLES, vertices=total)
            ctx.disable(moderngl.BLEND)

        ctx.screen.use()
        gl["tex"].use(0)

        # ---- head dressing uniforms (composite pass, additive) ----
        heads = []
        hcols = []
        beat = pow(float(data.get("beat", 0.0)), 1.3)
        for idx, p in enumerate(self.agents):
            cx = (p.x - 0.5) * ext
            cy = p.y - 0.5
            heads.append((cx, cy))
            si = int(self.scheme)
            if si == 0:
                hue = solid_hue
            elif si == 1:
                hue = ((idx * 0.6180339887) + self.hue
                       + now * 0.010) % 1.0
            else:
                pal = PALETTES[si - 2][1]
                hue = (pal[self._pal_idx[idx % len(self._pal_idx)]]
                       + now * 0.010) % 1.0
            rr, gg, bb = hsv_rgb(hue)
            hf = 0.6 * beat
            hcols.append((min(rr * (1.0 + hf) + 0.3 * beat, 1.0),
                          min(gg * (1.0 + hf) + 0.3 * beat, 1.0),
                          min(bb * (1.0 + hf) + 0.3 * beat, 1.0)))
        nh = min(len(heads), CSLOTS)
        heads.extend([(0.0, 0.0)] * (CSLOTS - len(heads)))
        hcols.extend([(0.0, 0.0, 0.0)] * (CSLOTS - len(hcols)))
        self._set(prog, "u_head", tuple(heads))
        self._set(prog, "u_headcol", tuple(hcols))
        self._set(prog, "u_comet_n", nh)
        self._set(prog, "u_resp", resp)
        self._set(prog, "u_hueShift", self.hue)
        self._set(prog, "u_trail", 0)
