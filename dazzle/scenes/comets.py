# dazzle/scenes/comets.py
# 1: COMET LINES — CPU-simulated comets rendered as glowing streaks.
# Three behaviour modes (Q), curved velocity-traced tails of varying
# length (E), solid/gradient recolor (W), audio glow response (R),
# size uniformity (T) and global speed (Y).
#
# CURVED TAILS: each comet keeps a position history; the tail is
# rendered as TAIL_SEGS chained sub-segments sampled along the real
# path, so tails ARC correctly when comets curve around the gravity
# well in ORBIT mode (and bend in drift/metors too). Wrapping and
# meteor respawns clear the history so a teleport never draws a tail
# across the screen.
#
# AUDIO PULSE: each comet is bound to band (index mod 5) with a
# per-band BOOST (highs are spectrally weaker, so they are lifted —
# same compensation pattern as Sound Wave). In GRADIENT mode every
# comet has its own hue AND its own band, so at high R you can see
# different comets pulsing at different rates with the music.
#
# CONTROLS (mode slots, persisted per-scene):
#   Q MODE     — DRIFT (free flight, edge wrap) /
#                METEORS (rain down from the top) /
#                ORBIT (curved paths around a central gravity well)
#   W RECOLOR  — action: cycle SOLID <-> GRADIENT color mode, choosing
#                randomly within the target mode, with a fresh hue
#   E STREAK   — NONE / SHORT / MIXED / LONG (tail length; per-comet
#                random variation inside every level)
#   R RESPONSE — GENTLE / NORMAL / HOT / HAIRTRIGGER (glow reaction
#                to each comet's own frequency band)
#   T SIZE     — UNIFORM / SUBTLE / VARIED / WILD (size spread)
#   Y SPEED    — SLOW / CRUISE / FAST / HYPER (global speed)
import math
import random
from collections import deque
import numpy as np
import pyglet
from pyglet.window import key as K

from .base import Scene, COMMON_GLSL, INTERACT_UNIFORMS

# ------------------------------------------------------------------
# NAMED CONSTANTS
# Positions/lengths are centered uv units: 0,0 = screen centre,
# aspect-corrected x (half height = 0.5).
# ------------------------------------------------------------------

NUM_COMETS = 42           # active comet count (slot array is CSLOTS)
CSLOTS = 64               # shader per-comet slot capacity
TAIL_SEGS = 8             # sub-segments per tail (higher = smoother
NUM_ORBIT = 64
                          # curvature, more per-pixel cost)
HIST_MAX = 120            # position-history samples kept per comet

SPAWN_MARGIN = 0.06       # extra margin beyond the edges for wrap/
                          # respawn (higher = later off-screen death)

# shared flight speed (units/sec before per-agent and Y scaling)
FLIGHT_SPEED = 0.14       # higher = faster base flight
DT_CLAMP = 0.10           # max integrated timestep per frame (stability)

# METEORS mode
METEOR_SPREAD = 0.35      # rain cone half-angle around straight down
                          # (higher = more scattered trajectories)

# ORBIT mode
ORBIT_GM = 0.055           # gravity well strength: higher = tighter,
                          # faster orbits (v = sqrt(GM / r))
ORBIT_MIN_R = 0.10        # inner soft wall radius (prevents plunge)
ORBIT_MIN_PUSH = 0.45     # outward nudge inside the soft wall
ORBIT_VARIANCE = 1.0      # how much per-agent speed factor bends
ORBIT_R_MIN_FRAC = 0.10   # closest orbit as a fraction of half-height
ORBIT_R_MAX_FRAC = 0.95   # farthest orbit ring (0.95 = just on screen) # orbits elliptical (0 = perfect circles)

# tails: length in world units + sampled arc duration
TAIL_BASE = 0.21          # tail length at STREAK=1.0, per agent x1
TAIL_VAR_LO = 0.50        # shortest per-comet tail factor
TAIL_VAR_HI = 1.60        # longest per-comet tail factor
TAIL_DUR_MIN = 0.06       # min sampled arc duration, seconds
TAIL_DUR_MAX = 1.10       # max sampled arc duration (longer = tails
                          # lag farther behind on slow comets)

# sizes
SIZE_VAR_LO = 0.45        # smallest per-comet size factor
SIZE_VAR_HI = 6.00        # largest per-comet size factor

# speed factor spread (per-agent personality)
SPEED_VAR_LO = 0.60       # slowest agent (relative)
SPEED_VAR_HI = 1.50       # fastest agent (relative)

# ---- slot presets ------------------------------------------------
MODE_NAMES = ["DRIFT", "METEORS", "ORBIT"]

STREAK_PRESETS = [0.0, 0.8, 1.6, 2.8]
STREAK_NAMES = ["NONE", "SHORT", "MIXED", "LONG"]

RESP_PRESETS = [0.7, 1.4, 2.4, 3.8]
RESP_NAMES = ["GENTLE", "NORMAL", "HOT", "HAIRTRIGGER"]

SIZE_PRESETS = [0.0, 0.30, 0.65, 1.0]
SIZE_NAMES = ["UNIFORM", "SUBTLE", "VARIED", "WILD"]

SPEED_PRESETS = [0.5, 1.0, 1.8, 3.0]
SPEED_NAMES = ["SLOW", "CRUISE", "FAST", "HYPER"]

# ---- GLSL tunables (hoisted per the no-magic-numbers rule) ------
LINE_AA_SOFT = 0.42       # core edge softness (lower = sharper core)
HUE_SAT = 0.85            # comet color saturation
HUE_DRIFT = 0.01          # slow shared hue drift speed (cycles/s)
LINE_R_BASE = 0.0042      # core half-width at size 1.0 (higher =
                          # chunkier comet bodies)
LINE_BAND_BUMP = 0.0015   # extra core width from the band level
AURA_RATE = 130.0         # tight-halo falloff rate (higher = tighter)
AURA_SZ_MIN = 0.40        # size-floor for aura falloff so big comets
                          # keep proportionally bigger halos
AURA_FLOOR = 0.20         # minimum aura strength (silence glow floor)
AURA_GAIN = 0.45          # tight-halo response to band level x R
AURA2_RATE = 20.0         # broad-halo falloff (lower = wider glow)
AURA2_GAIN = 0.16         # broad soft glow strength (the "comet
                          # coma" — raises overall glowiness)
CORE_GAIN = 0.95          # core brightness gain
TAPER_MIN = 0.35          # tail-end dimming floor (0..1)
GLINT_GAIN = 1.10         # head sparkle gain (distance-gated by core)
BEAT_HEAD_KICK = 0.75     # head brightness kick on the beat envelope
BAND_PULSE_POW = 0.70     # extra band^2 glow term: makes pulse rates
                          # pop at high R (0 = linear only)
BAND_CLAMP = 1.5          # band level ceiling after per-band boost
# per-band boost: highs are spectrally weaker; lift them so every
# comet's band visibly moves (same idea as Sound Wave's boost[])
BAND_BOOST = [1.0, 1.05, 1.20, 1.70, 2.40]
TONE_CEIL = 0.80          # soft-shoulder ceiling for aura/glint terms
TONE_MAP = 0.38           # final global tone-map divisor strength
OUTPUT_CEIL = 0.90        # hard output clamp (never pure white)

CP = CSLOTS * (TAIL_SEGS + 1)   # flattened tail-point uniform count

_GLSL_DEFS = """
#define CSLOTS         %d
#define TAIL_SEGS      %d
#define LINE_R_BASE     %.4f
#define LINE_BAND_BUMP  %.4f
#define LINE_AA_SOFT    %.4f
#define AURA_RATE       %.1f
#define AURA_SZ_MIN     %.4f
#define AURA_FLOOR      %.4f
#define AURA_GAIN       %.4f
#define AURA2_RATE      %.1f
#define AURA2_GAIN      %.4f
#define CORE_GAIN       %.4f
#define TAPER_MIN       %.4f
#define GLINT_GAIN      %.4f
#define BEAT_HEAD_KICK  %.4f
#define HUE_SAT         %.4f
#define HUE_DRIFT       %.4f
#define BAND_PULSE_POW  %.4f
#define BAND_CLAMP      %.4f
#define BB0             %.4f
#define BB1             %.4f
#define BB2             %.4f
#define BB3             %.4f
#define BB4             %.4f
#define TONE_CEIL       %.4f
#define TONE_MAP        %.4f
#define OUTPUT_CEIL     %.4f
""" % (CSLOTS, TAIL_SEGS, LINE_R_BASE, LINE_BAND_BUMP, LINE_AA_SOFT,
       AURA_RATE, AURA_SZ_MIN, AURA_FLOOR, AURA_GAIN,
       AURA2_RATE, AURA2_GAIN, CORE_GAIN, TAPER_MIN, GLINT_GAIN,
       BEAT_HEAD_KICK, HUE_SAT, HUE_DRIFT,
       BAND_PULSE_POW, BAND_CLAMP,
       BAND_BOOST[0], BAND_BOOST[1], BAND_BOOST[2], BAND_BOOST[3],
       BAND_BOOST[4], TONE_CEIL, TONE_MAP, OUTPUT_CEIL)

OPTS = [
    {"name": "MODE", "labels": MODE_NAMES,
     "values": [0.0, 1.0, 2.0]},                        # slot 0 (Q)
    {"name": "RECOLOR", "labels": ["-"], "values": [0.0]},  # slot 1 (W = action)
    {"name": "STREAK", "labels": STREAK_NAMES,
     "values": STREAK_PRESETS},                         # slot 2 (E)
    {"name": "RESPONSE", "labels": RESP_NAMES,
     "values": RESP_PRESETS},                           # slot 3 (R)
    {"name": "SIZE", "labels": SIZE_NAMES,
     "values": SIZE_PRESETS},                           # slot 4 (T)
    {"name": "SPEED", "labels": SPEED_NAMES,
     "values": SPEED_PRESETS},                          # slot 5 (Y)
]
# ACTIONS keys must be pyglet key SYMBOLS (ints), not names.
ACTIONS = {K.W: "action_recolor"}

FRAG_SRC = """
#version 330
""" + INTERACT_UNIFORMS + _GLSL_DEFS + """
uniform vec2  u_comet_pts[CSLOTS * (TAIL_SEGS + 1)];
                                  // per comet: TAIL_SEGS+1 points,
                                  // index 0 = tail end ... last = head
uniform float u_comet_sz[CSLOTS]; // size factor per comet
uniform int   u_comet_n;
uniform float u_resp;     // R: glow response scalar
uniform float u_streak;   // E: tail length scale (0 = dot mode)
uniform float u_scheme;   // W: 0 solid, 1 per-comet gradient hues
uniform float u_hueShift; // W: fresh hue roll
in  vec2 v_uv;
out vec4 frag;
""" + COMMON_GLSL + """

// early-reject distance: the widest term is the aura2 halo;
// contributions below ~1/1024 of peak are invisible on 8-bit output,
// so anything past HALO_CUT_K * max(sz, AURA_SZ_MIN) is skipped
// entirely. Identical output, just skips smoothstep/exp/colour on
// segments that cannot light this pixel.
#define HALO_CUT_K      0.1875

// soft shoulder: caps a color term below ceil without a hard clip
vec3 cmSoft3(vec3 c, float ceil) {
    c = max(c, vec3(0.0));
    return ceil * c / (c + vec3(ceil));
}

// band boost per index (highs lifted so every band visibly moves)
float cmBoost(int b) {
    if (b == 0) return BB0;
    if (b == 1) return BB1;
    if (b == 2) return BB2;
    if (b == 3) return BB3;
    return BB4;
}

void main() {
    float t = u_time;
    vec2 uv = v_uv - 0.5;
    uv.x *= u_res.x / u_res.y;

    float beat = pow(u_beat, 1.5);
    vec3 col = vec3(0.0);

    for (int i = 0; i < CSLOTS; i++) {
        if (i >= u_comet_n) break;


        // per-comet frequency band drives the glow; boost lifts the
        // spectrally weak high bands so every pulse rate shows
        int bi = int(mod(float(i), 5.0));
        float band = clamp(u_ch[bi] * u_amt[bi] * cmBoost(bi),
                           0.0, BAND_CLAMP);

        float sz = max(u_comet_sz[i], 0.15);
        float lineR = (LINE_R_BASE + LINE_BAND_BUMP * band) * sz;
        float auraFall = max(sz, AURA_SZ_MIN);
        float cutDist = HALO_CUT_K * auraFall;
        float punch = BAND_PULSE_POW * band * band;
        float glowBase = u_s[3] * (0.50 + u_resp * (band + punch));

        // W dressing: solid = one shared drifting hue;
        // gradient = per-comet hue rolled from the index hash
        float hue;
        if (u_scheme < 0.5) {
            hue = fract(u_hueShift + t * HUE_DRIFT);
        } else {
            hue = fract(u_hueShift + hash11(float(i) * 7.91) * 0.9
                        + t * HUE_DRIFT);
        }
        vec3 tint = hsv(hue, HUE_SAT, 1.0);

        // ---- chained sub-segments along the comet's true path ----
        int base = i * (TAIL_SEGS + 1);
        for (int s = 0; s < TAIL_SEGS; s++) {
            vec2 a = u_comet_pts[base + s];
            vec2 b = u_comet_pts[base + s + 1];
            vec2 ba = b - a;
            float bb = dot(ba, ba);
            if (bb < 1e-10) continue;            // degenerate stub

            // point-to-segment distance; prog: 0 tail end, 1 head
            vec2 pa = uv - a;
            float hcap = clamp(dot(pa, ba) / max(bb, 1e-8), 0.0, 1.0);
            float dist = length(pa - ba * hcap);
            if (dist >= cutDist) continue;   // beyond every halo: skip
            float prog = (float(s) + hcap) / float(TAIL_SEGS);

            // partition-of-unity hat weight: each segment's halo fades
            // to 0.5 at its endpoints, so overlapping neighbours sum to
            // exactly 1 along the tail — kills the bright overlap dots
            // at segment joints and makes the streak read as one line
            float hat = clamp(1.0 - abs(prog * float(TAIL_SEGS)
                                        - (float(s) + 0.5)), 0.0, 1.0);

            // dot mode (E = NONE): full brightness along the body;
            // streak mode: head brightest, tail dimming to TAPER_MIN
            float taper = (u_streak < 0.01)
                ? 1.0
                : TAPER_MIN + (1.0 - TAPER_MIN) * prog;

            // glow: scene glow x response scalar x live band,
            // with a band^2 punch so high R shows distinct pulse
            // rates per comet, plus a beat kick biased to the head
            // (band punch hoisted per comet above)
            float glow = glowBase
                       * (1.0 + BEAT_HEAD_KICK * beat * prog);

            float core = smoothstep(lineR, lineR * LINE_AA_SOFT, dist)
                       * hat;
            float aura = exp(-dist * AURA_RATE / auraFall) * hat
                       * (AURA_FLOOR + AURA_GAIN * u_resp * band);
            float aura2 = exp(-dist * AURA2_RATE / auraFall)
                        * AURA2_GAIN * hat;

            col += tint * core * taper * glow * CORE_GAIN;
            col += cmSoft3(tint * aura * taper * glow, TONE_CEIL);
            col += cmSoft3(tint * aura2 * taper * glow, TONE_CEIL);

            // glinting head tip: DISTANCE-GATED by the segment core
            // (ungated glint poured light across the whole frame)
            if (s == TAIL_SEGS - 1) {
                float glint = pow(prog, 3.0) * GLINT_GAIN
                            * (0.4 + band) * glow;
                col += cmSoft3(vec3(glint * core), TONE_CEIL);
            }
        }
    }

    // final global tone map, then hard clamp — never pure white
    col = col / (1.0 + TONE_MAP * max(max(col.r, col.g), col.b));
    frag = vec4(clamp(col, vec3(0.0), vec3(OUTPUT_CEIL)), 1.0);
}
"""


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
        self.mode = -1                # last-seen Q value (-1 = force init)
        self.hue = 0.0                # W hue roll
        self.scheme = 1.0             # W: 1 = per-comet gradient (original look)
        self.family_name = "GRADIENT"
        self.spd_mul = 1.0            # last Y speed multiplier (tail timing)

    # ---------- W action ----------
    def action_recolor(self, app):
        # cycle SOLID <-> GRADIENT, rolling a fresh hue per press
        if self.scheme < 0.5:
            self.scheme = 1.0
            self.family_name = "GRADIENT"
        else:
            self.scheme = 0.0
            self.family_name = "SOLID"
        self.hue = random.choice([0.0, random.random()])

    def action_slot_label(self, slot):
        if slot == 1:
            return "RECOLOR: %s" % self.family_name
        return "-"

    # ---------- agents ----------
    def _spawn_at(self, x, y):
        """Create an agent at a given position with a random heading."""
        ang = random.uniform(0.0, 6.2831853)
        return {
            "x": x, "y": y,
            "vx": math.cos(ang) * FLIGHT_SPEED,
            "vy": math.sin(ang) * FLIGHT_SPEED,
            "speed0": random.uniform(SPEED_VAR_LO, SPEED_VAR_HI),
            "tailvar": random.uniform(TAIL_VAR_LO, TAIL_VAR_HI),
            "szvar": random.uniform(SIZE_VAR_LO, SIZE_VAR_HI),
            "hist": deque([(0.0, x, y)], maxlen=HIST_MAX),
        }

    def _reset_hist(self, c, now):
        """Teleport bookkeeping: drop the trail so a jump never draws
        a tail across the screen."""
        c["hist"] = deque([(now, c["x"], c["y"])], maxlen=HIST_MAX)

    def _fill_flock(self, hw, hh, count):
        while len(self.agents) < count:
            self.agents.append(self._spawn_at(
                random.uniform(-hw, hw), random.uniform(-hh, hh)))
        if len(self.agents) > count:
            del self.agents[count:]

    def _retarget(self, mode):
        """Re-aim velocities for a new Q mode, keeping positions (and
        trails) so the transition bends the motion, not teleports."""
        for c in self.agents:
            sp = FLIGHT_SPEED * c["speed0"]
            if mode == 1:                       # METEORS: rain downward
                ang = -math.pi / 2.0 + random.uniform(
                    -METEOR_SPREAD, METEOR_SPREAD)
                c["vx"] = math.cos(ang) * sp
                c["vy"] = math.sin(ang) * sp
            elif mode == 2:                     # ORBIT: tangential launch
                dx, dy = c["x"], c["y"]
                r = max(math.hypot(dx, dy), ORBIT_MIN_R)
                v = math.sqrt(ORBIT_GM / r) \
                    * (1.0 + ORBIT_VARIANCE * (c["speed0"] - 1.0))
                c["vx"] = -dy / r * v
                c["vy"] = dx / r * v
            else:                               # DRIFT: free heading
                ang = random.uniform(0.0, 6.2831853)
                c["vx"] = math.cos(ang) * sp
                c["vy"] = math.sin(ang) * sp

    def update_cpu(self, app, vals, dt, now):
        """Advance the comet agents for the current Q mode."""
        dt = min(dt, DT_CLAMP)
        mode = int(round(app.mode_value(0))) % 3
        spdMul = SPEED_PRESETS[int(round(app.mode_value(5))) % 4]
        self.spd_mul = spdMul
        hw, hh = app._extent()
        self._now = now
        self._fill_flock(hw, hh, NUM_ORBIT if mode == 2 else NUM_COMETS)

        if mode != self.mode:
            self._retarget(mode)
            if mode == 2:
                self._seed_orbits(hw, hh)   # pack the new flock on screen
            self.mode = mode

        edge = SPAWN_MARGIN
        span_x = 2.0 * hw + 2.0 * edge
        span_y = 2.0 * hh + 2.0 * edge

        if mode == 2:
            # ORBIT: leapfrog gravity integration around the centre
            for c in self.agents:
                dx, dy = c["x"], c["y"]
                r = max(math.hypot(dx, dy), 1e-5)
                acc = -ORBIT_GM / (r * r * r)
                ax, ay = dx * acc, dy * acc
                if r < ORBIT_MIN_R:
                    # soft inner wall: nudge outward instead of plunging
                    ax -= dx / r * ORBIT_MIN_PUSH
                    ay -= dy / r * ORBIT_MIN_PUSH
                c["vx"] += ax * dt
                c["vy"] += ay * dt
                c["x"] += c["vx"] * spdMul * dt
                c["y"] += c["vy"] * spdMul * dt
                c["hist"].append((now, c["x"], c["y"]))
        else:
            for c in self.agents:
                c["x"] += c["vx"] * spdMul * dt
                c["y"] += c["vy"] * spdMul * dt
                if mode == 1:
                    # METEORS: respawn above the top once fallen out
                    if c["y"] < -(hh + edge) or c["x"] < -(hw + edge) \
                            or c["x"] > hw + edge:
                        c["x"] = random.uniform(-hw, hw)
                        c["y"] = hh + edge
                        ang = -math.pi / 2.0 + random.uniform(
                            -METEOR_SPREAD, METEOR_SPREAD)
                        sp = FLIGHT_SPEED * c["speed0"]
                        c["vx"] = math.cos(ang) * sp
                        c["vy"] = math.sin(ang) * sp
                        self._reset_hist(c, now)
                else:
                    # DRIFT: wrap at the edges (history resets so the
                    # wrap teleport can never draw a tail across)
                    if c["x"] > hw + edge:
                        c["x"] -= span_x
                        self._reset_hist(c, now)
                    elif c["x"] < -(hw + edge):
                        c["x"] += span_x
                        self._reset_hist(c, now)
                    if c["y"] > hh + edge:
                        c["y"] -= span_y
                        self._reset_hist(c, now)
                    elif c["y"] < -(hh + edge):
                        c["y"] += span_y
                        self._reset_hist(c, now)
                c["hist"].append((now, c["x"], c["y"]))

    # ---------- tail sampling ----------
    def _sample_hist(self, c, t_target, default):
        """Position at t_target from the history buffer, lerped
        between surrounding samples; clamps to the oldest sample."""
        hist = c["hist"]
        if not hist:
            return default
        if t_target >= hist[-1][0]:
            return (hist[-1][1], hist[-1][2])
        prev = hist[-1]
        for entry in reversed(hist):
            if entry[0] <= t_target:
                t0, x0, y0 = entry
                t1, x1, y1 = prev
                span = max(t1 - t0, 1e-6)
                f = (t_target - t0) / span
                return (x0 + (x1 - x0) * f, y0 + (y1 - y0) * f)
            prev = entry
        return (hist[0][1], hist[0][2])
    
    def _seed_orbits(self, hw, hh):
        """Place every comet on an orbit ring inside the frame: pick
        a random radius in [min,max] per comet, random angle, and
        launch tangentially. Called on entering ORBIT mode (and once
        for late arrivals) so the mode starts PACKED on screen."""
        hh_max = max(hh, 1e-4)
        r_lo = ORBIT_R_MIN_FRAC * hh_max
        r_hi = ORBIT_R_MAX_FRAC * hh_max
        for c in self.agents:
            r = random.uniform(r_lo, r_hi)
            a = random.uniform(0.0, 6.2831853)
            c["x"] = math.cos(a) * r
            c["y"] = math.sin(a) * r
            v = math.sqrt(ORBIT_GM / r) \
                * (1.0 + ORBIT_VARIANCE * (c["speed0"] - 1.0))
            c["vx"] = -math.sin(a) * v
            c["vy"] = math.cos(a) * v
            self._reset_hist(c, self._now)
    # ---------- frame ----------
    def bind_uniforms(self, prog, app, vals, data, now):
        super().bind_uniforms(prog, app, vals, data, now)

        streak = STREAK_PRESETS[int(round(app.mode_value(2))) % 4]
        resp = RESP_PRESETS[int(round(app.mode_value(3))) % 4]
        sizeMix = SIZE_PRESETS[int(round(app.mode_value(4))) % 4]

        pts = []
        szs = []
        segs = TAIL_SEGS
        for c in self.agents:
            # tail duration: arc length / effective speed, clamped.
            # Faster comets stretch their tail over MORE distance per
            # second — physically right for comet tails.
            eff = math.hypot(c["vx"], c["vy"]) * self.spd_mul
            tail_len = TAIL_BASE * streak * c["tailvar"]
            dur = tail_len / max(eff, 1e-4)
            dur = max(TAIL_DUR_MIN, min(TAIL_DUR_MAX, dur))
            hx, hy = c["x"], c["y"]
            for j in range(segs + 1):        # j=0 tail end ... j=S head
                t_target = now - dur * (segs - j) / float(segs)
                px, py = self._sample_hist(c, t_target, (hx, hy))
                pts.append((px, py))
            szs.append(1.0 + (c["szvar"] - 1.0) * sizeMix)

        n = min(len(szs), CSLOTS)

        # vec2[CP] and float[CSLOTS]: upload as properly-shaped numpy
        # arrays. Scene._set's tuple fallbacks can silently fail on
        # array uniforms (suppressed after 3 warnings), which blanks
        # the whole scene - see the mystify u_seg incident. Failures
        # here are logged loudly, every frame.
        pts_arr = np.zeros((CP, 2), dtype="f4")
        for i in range(min(len(pts), CP)):
            pts_arr[i, 0] = pts[i][0]
            pts_arr[i, 1] = pts[i][1]
        sz_arr = np.zeros(CSLOTS, dtype="f4")
        for i in range(min(len(szs), CSLOTS)):
            sz_arr[i] = szs[i]
        try:
            prog["u_comet_pts"].value = pts_arr
            prog["u_comet_sz"].value = sz_arr
        except Exception as exc:
            print("[comets] array uniform upload failed: %r" % (exc,),
                  flush=True)
        self._set(prog, "u_comet_n", n)
        self._set(prog, "u_resp", resp)
        self._set(prog, "u_streak", streak)
        self._set(prog, "u_scheme", self.scheme)
        self._set(prog, "u_hueShift", self.hue)