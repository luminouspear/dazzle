# etch2.py — TWIN PLOTTER: the etch method, one head at EACH END
#
# Same plotter model as etch.py, same rules and learnings:
#   - Private offscreen "paper", NEVER cleared (180 s persistence cap).
#   - Each frame each HEAD advances and we commit ONLY the new stretch
#     of path — mitered ribbon triangles, MAX blended so overlaps can
#     never accumulate to white.
#   - Fade pass scales the paper per frame for trail modes.
#
# What's new: every "string" has TWO live heads — one at each end.
# Both ends wander under etch's proven steering (arcs/rebound-style),
# modified per Q CONCEPT, and both ends commit ink independently.
# The tether line between the two heads can be stamped onto the paper.
#
# Head A answers to band b, head B answers to band 4-b (complementary
# ends: one low, one high — bass drags one end, treble flicks the other).
#
# CONTROLS:
#   Q CONCEPT — SEEK / MIRROR / CHASE / ELASTIC
#   W COLOR   — BAND ENDS / MONO GREEN / SINGLE TONE / RANDOM /
#               AUTO 10s / WARM / COOL / PASTEL / NEON / AUTO 5s
#   E TRAIL   — INFINITE / TEENY / TINY / SHORT / MEDIUM / LONG
#   R RESPONSE— SAME JAG LADDER AS ETCH (built-in RESPONSIVENESS slot)
#   T LINK    — NONE / BEAT / ALWAYS / GHOST / GRADIENT
#               (GRADIENT: persistent tether, colour blends A->B hue)
#   Y STRINGS — 1 / 2 / 4 / 8  (each string = 2 heads)
#
# NOTE (registration): an experimental legacy `etch2` may still exist.
# The registry rule is FIRST DEFINITION WINS — delete or rename the old
# file so this module owns the id.
#
# User plugin style: absolute-ish import from the package.
from ..base import Scene, standard_opts, MODE, COLOR, contextual, \
                   RESPONSIVENESS

import math
import random

import moderngl
import numpy as np

# ---- head / string geometry ----------------------------------------------
HEADS_MAX = 16               # strings*2 (8 strings max)
NPENS = HEADS_MAX            # keep etch's uniform-array sizing vocabulary
HIST_MAX = 5400              # history samples per head (30 Hz => 180 s)
DRAW_STEP = 1.0 / 30.0
HIST_TELEPORT = 0.15         # never draw across a jump this large

# ---- movement -------------------------------------------------------------
HEAD_SPEED = 0.22            # same as etch: slow, deliberate strokes
JAG_MAX = 0.010
JAG_AUDIO = 0.075
LIFE_S = 30.0
START_JITTER = 5.0
DEATH_JITTER = 5.0
FREEZE_S = 10.0
PERSIST_S = 180.0            # INFINITE trail cap (paper fades over 3 min)

# concept steering strengths (named, §8)
SEEK_PULL = 2.2              # SEEK: course pull toward the other head
CHASE_DRIVE = 3.0            # CHASE: predator closing rate gain
CHASE_FLEE_DIST = 0.32      # CHASE: prey starts fleeing inside this
CHASE_FLEE = 3.5            # CHASE: flee steering gain
ELASTIC_PUSH = 0.35          # ELASTIC: rms-driven separation push
ELASTIC_SPRING = 0.12        # ELASTIC: recenter force toward rest length
ELASTIC_REST = 0.45          # ELASTIC: rest separation
MIRROR_CENTER_DRIFT = 0.03  # MIRROR: center orbit speed
MIRROR_CENTER_BEAT = 0.08    # MIRROR: center jumps toward beat energy
GROW_BASE = 0.045            # line growth: base horizontal speed /s
GROW_GAIN = 6.0              # line growth: stereo channel sensitivity
BOB_AMP = 0.010              # endpoint vertical sway amplitude
FOLLOW_RATE = 3.0            # loser's follow speed toward budget length
ALL_SWITCH_S = 7.0           # ALL mode: seconds per drawing style
STUCK_RADIUS = 0.03          # head counts as parked below this move ...
STUCK_WINDOW = 0.5           # ... over this many seconds (glow off)
ENTER_S = 0.6                # spawn slide-in duration (off-screen -> in)
ENTER_OFF = 0.06             # spawn point beyond the frame edge

# SILKY: deterministic per-band sine lines (verbatim from etch)
SILK_BASE = [0.90, 0.72, 0.54, 0.36, 0.18]
SILK_AMP = [0.055, 0.075, 0.10, 0.13, 0.16]
SILK_FREQ = [1.5, 2.0, 2.5, 3.0, 3.5]
SILK_PHASE = [0.00, 0.30, 0.60, 0.90, 1.20]
SILK_FLOW = 0.6

# SPIRO: per-band lissajous figures (verbatim from etch)
SPIRO_FX = [3.0, 4.0, 5.0, 2.0, 3.0]
SPIRO_FY = [2.0, 3.0, 4.0, 5.0, 7.0]
SPIRO_AX = [0.42, 0.46, 0.40, 0.48, 0.36]
SPIRO_AY = [0.36, 0.32, 0.44, 0.34, 0.46]
SPIRO_DRIFT = 0.35
SPIRO_ROT = 0.15

# ---- tether / link ----------------------------------------------------------
LINK_VAL = 0.30              # tether ink brightness (MAX blend: safe)
LINK_VAL_ALWAYS = 0.10      # ALWAYS mode: faint constant tether
LINK_VAL_GHOST = 0.05        # GHOST mode: barely-there tether
LINK_VAL_GRADIENT = 0.35     # GRADIENT mode: vivid persistent tether
LINK_MIN_BEAT = 0.32         # beat must exceed this to stamp (BEAT mode)
LINK_REARM_BELOW = 0.26

# ---- ink / look (all inherited values from etch) ---------------------------
LINE_HW = 2.5                # line half-width in pixels
INK_BRIGHT = 0.85
BAND_PULSE = 1.2
MONO_HUE = 0.33
TONE_COL = (0.85, 0.95, 1.0)
GLOW_GAIN = 0.55
GLOW_TIGHT = 900.0
SPARK_GAIN = 0.9
SPARK_TIGHT = 2200.0
SPARK_R = 0.045
PAPER_KNEE = 0.30

# ---- colour families (W) — same 10-mode ladder as etch ----------------------
COLOR_MODES = ["BAND ENDS", "MONO GREEN", "SINGLE TONE", "RANDOM",
               "AUTO 10s", "WARM ENDS", "COOL ENDS", "PASTEL ENDS",
               "NEON", "AUTO 5s"]
N_CM = len(COLOR_MODES)
BAND_HUES = [0.00, 0.13, 0.33, 0.55, 0.75]
WARM_BANDS = [0.00, 0.05, 0.10, 0.93, 0.98]
COOL_BANDS = [0.50, 0.56, 0.62, 0.70, 0.80]
PASTEL_BANDS = [0.02, 0.18, 0.42, 0.58, 0.80]
NEON_BANDS = [0.86, 0.30, 0.50, 0.16, 0.62]
EXTRA_FAMILIES = {5: WARM_BANDS, 6: COOL_BANDS,
                  7: PASTEL_BANDS, 8: NEON_BANDS}
COL_BAND, COL_MONO, COL_TONE, COL_RANDOM = 0, 1, 2, 3
CM_AUTO5 = 9
AUTO_COLOR_S = 10.0

TRAILS = [("INFINITE", 120.0), ("TEENY", 0.5), ("TINY", 1.5),
          ("SHORT", 5.0), ("MEDIUM", 15.0), ("LONG", 60.0)]

STRING_COUNTS = [("1", 1.0), ("2", 2.0), ("4", 4.0), ("8", 8.0)]

# ribbon: 6 floats per vertex (pos2 col3 val1), 6 verts per segment
PAPER_SS = 2                 # paper supersample factor
VERT_FLOATS = HEADS_MAX * 24 * 6 * 6   # only NEW ink + tether per frame


def hsv_rgb(h):
    if h is None:
        return TONE_COL
    h = h % 1.0
    i = int(h * 6.0) % 6
    f = h * 6.0 - int(h * 6.0)
    p = 0.0
    q = 1.0 - f
    t = f
    return [(1.0, t, p), (q, 1.0, p), (p, 1.0, t),
            (p, q, 1.0), (t, p, 1.0), (1.0, p, q)][i]


def _assign_hue(head, cm):
    fam = EXTRA_FAMILIES.get(cm)
    if fam is not None:
        head.hue = fam[head.band]
    elif cm == COL_BAND:
        head.hue = BAND_HUES[head.band]
    elif cm == COL_MONO:
        head.hue = MONO_HUE
    elif cm == COL_TONE:
        head.hue = None
    else:
        head.hue = random.random()


# composite: paper with soft-knee exposure + glowing twin heads
_GLSL_DEFS = """
#define GLOW_GAIN    %.3f
#define GLOW_TIGHT   %.1f
#define SPARK_GAIN   %.3f
#define SPARK_TIGHT  %.1f
#define SPARK_R      %.4f
#define PAPER_KNEE   %.3f
""" % (GLOW_GAIN, GLOW_TIGHT, SPARK_GAIN, SPARK_TIGHT,
       SPARK_R, PAPER_KNEE)

FRAG_SRC = """
#version 330
""" + _GLSL_DEFS + """
uniform sampler2D u_paper;
uniform vec2  u_res;
uniform float u_time;
uniform float u_beat;
uniform int   u_pen_n;
uniform vec2  u_head[16];
uniform vec3  u_headcol[16];
in  vec2 v_uv;
out vec4 frag;

void main() {
    vec2 uv = v_uv - 0.5;
    vec2 suv = uv;
    suv.x *= u_res.x / u_res.y;
    vec3 col = texture(u_paper, v_uv).rgb;

    // glowing heads: solid tip + halo per head, pulsing with the
    // beat. Additive, never committed to paper.
    for (int i = 0; i < 16; i++) {
        if (i >= u_pen_n) break;
        vec2 d = suv - u_head[i];
        float r2 = dot(d, d);
        float pulse = 0.75 + 0.75 * u_beat;
        float tip = exp(-r2 * SPARK_TIGHT);
        float halo = exp(-r2 * (GLOW_TIGHT * 0.45)) * 0.30;
        col += u_headcol[i] * (tip * SPARK_GAIN + halo * GLOW_GAIN)
             * pulse;
    }

    // soft-knee exposure: rolls bright ink toward gray, never white
    float mx = max(max(col.r, col.g), col.b);
    if (mx > 1.0 - PAPER_KNEE) {
        float x = max(mx - (1.0 - PAPER_KNEE), 0.0);
        float k = 1.0 - (x * x) / (PAPER_KNEE * PAPER_KNEE + x * x)
                * PAPER_KNEE;
        col *= k;
    }
    frag = vec4(min(col, vec3(1.0)), 1.0);
}
"""

# ribbon shader for committed ink (verbatim from etch)
RIBBON_VERT = """
#version 330
in vec2  in_pos;
in vec3  in_col;
in float in_val;
out vec3 v_col;
out float v_val;
void main() {
    gl_Position = vec4(in_pos, 0.0, 1.0);
    v_col = in_col;
    v_val = in_val;
}
"""

RIBBON_FRAG = """
#version 330
in vec3 v_col;
in float v_val;
out vec4 frag;
void main() {
    frag = vec4(min(v_col * v_val, vec3(1.0)), 1.0);
}
"""

# fullscreen fade pass (verbatim)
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


class _HistRing:
    """Preallocated per-head history ring (verbatim from etch)."""
    __slots__ = ("t", "x", "y", "n", "cap")

    def __init__(self, t0, x0, y0, cap=HIST_MAX):
        self.cap = cap
        self.t = np.empty(cap, dtype="f8")
        self.x = np.empty(cap, dtype="f8")
        self.y = np.empty(cap, dtype="f8")
        self.n = 1
        self.t[0], self.x[0], self.y[0] = t0, x0, y0

    def reset(self, t0, x0, y0):
        self.n = 1
        self.t[0], self.x[0], self.y[0] = t0, x0, y0

    def append(self, t, x, y):
        i = self.n if self.n < self.cap else (self.n % self.cap)
        self.t[i], self.x[i], self.y[i] = t, x, y
        self.n += 1

    def last(self):
        j = (self.n - 1) % self.cap
        return self.t[j], self.x[j], self.y[j]

    def __len__(self):
        return self.n


class _Head:
    __slots__ = ("x", "y", "course", "phase", "hue", "band",
                 "start_at", "hist", "lx", "ly", "drawn_t", "side",
                 "spir_ph", "spir_rot", "chk_x", "chk_y", "chk_t",
                 "moving")


class _String:
    """ONE line with a LEFT and a RIGHT end. Both heads start at the
    same centre point, then GROW: they are pushed apart horizontally
    (edge-stick, no bounce) until their separation hits the trail-
    length budget. One end then WINS (random, biased by L/R audio
    dominance) and roams freely with etch-style wall bouncing while
    the loser trails at exactly the budget distance. Short trail =
    little scurrying line; long trail = two ends roaming like
    independents, tethered."""
    __slots__ = ("a", "b", "cx", "cy", "band", "expire_at", "bob_phase",
                 "mode", "budget", "winner", "style", "switch_at",
                 "retreat_t", "snap_t", "snap_x", "snap_y", "snap_n",
                 "retreat_i", "enter_t", "enter_x")

    def __init__(self, band, now, y):
        self.band = band
        self.cy = y
        # random origin spot along the row — lines don't all start at
        # the screen centre
        self.cx = random.uniform(0.15, 0.85)
        self.bob_phase = random.uniform(0.0, 6.2831853)
        # strings enter from just off-screen, slide in, then draw
        self.mode = "enter"         # "enter" -> "grow" -> "snake"
        self.enter_t = now
        self.enter_x = -ENTER_OFF if random.random() < 0.5 \
            else 1.0 + ENTER_OFF
        self.budget = 1.0           # trail length budget, set per frame
        self.winner = None          # "a" or "b" once free phase begins
        self.style = random.randrange(4)   # ALL-mode style rotation
        self.switch_at = now + ALL_SWITCH_S * random.uniform(0.6, 1.4)
        self.a = self._mk_head(band, now, side=-1)
        self.b = self._mk_head(4 - band, now, side=+1)

    def _mk_head(self, band, now, side):
        h = _Head()
        h.x = self.enter_x           # born off-screen with its twin
        h.y = self.cy
        h.course = 0.0 if side > 0 else math.pi   # +x for right, -x left
        h.side = side
        h.phase = random.uniform(0.0, 6.2831853)
        h.band = band
        h.hue = None          # hsv_rgb(None) -> TONE_COL until recolor
        h.start_at = now + random.uniform(0.0, START_JITTER)
        h.hist = _HistRing(now, h.x, h.y)
        h.lx = None
        h.ly = None
        h.drawn_t = now
        h.spir_ph = random.uniform(0.0, 6.2831853)
        h.spir_rot = random.uniform(0.0, 6.2831853)
        h.chk_x = h.x
        h.chk_y = h.y
        h.chk_t = now
        h.moving = True
        return h

    def heads(self):
        return (self.a, self.b)


OPTS = standard_opts(
    MODE("CONCEPT", ["BAND ROWS", "REBOUND", "ARCS", "PLOTTER",
                     "ALL", "SILKY", "SPIRO"],
         [0.0, 1.0, 2.0, 3.0, 4.0, 5.0, 6.0]),
    color=COLOR("COLOR", COLOR_MODES,
                [float(i) for i in range(N_CM)]),
    # E TRAIL occupies the BACKGROUND slot position (slot 2)
    background=contextual("TRAIL", [t[0] for t in TRAILS],
                          [t[1] for t in TRAILS]),
    # R RESPONSE: bespoke etch2 ladder — NONE adds no audio jitter;
    # CHILL tops out at the level the old built-in CHILL produced
    responsiveness=contextual("RESPONSE",
                              ["NONE", "CALM", "BRISK", "CHILL"],
                              [0.0, 1.0, 2.0, 3.0]),
    extra4=contextual("LINK", ["NONE", "BEAT", "ALWAYS", "GHOST",
                               "GRADIENT"],
                      [0.0, 1.0, 2.0, 3.0, 4.0]),
    extra5=contextual("STRINGS", [c[0] for c in STRING_COUNTS],
                       [c[1] for c in STRING_COUNTS]),
)

ACTIONS = {}


class Etch2Scene(Scene):
    scene_id = "etch2"
    display_name = "Twin Etch (two-headed plotter)"
    default_params = (1.0, 0.30, 0.5, 1.2)
    needs_feedback = False
    interactive = True
    FRAG_SRC = FRAG_SRC

    def on_clear_key(self, app):
        """SPACE wipes the persistent paper (drawn ink vanishes)."""
        self._wipe_paper = True
        return True
    OPTS = OPTS
    ACTIONS = ACTIONS

    def __init__(self):
        super().__init__()
        self.strings = []
        self.acc = 0.0
        self._cm = -1
        self._gl = None
        self._gl_size = None
        self._link_armed = True
        self._last_link_t = None

    # ---------------- string lifecycle --------------------------------
    def _spawn_one(self, now):
        band = len(self.strings) % 5
        # spread lines evenly down the paper
        n = len(self.strings) + 1
        y = 0.5 + (len(self.strings) - (n - 1) / 2.0) * (0.8 / max(n, 1))
        y = min(max(y, 0.08), 0.92)
        s = _String(band, now, y)
        self.strings.append(s)
        # colour new heads with the CURRENT effective colour mode;
        # self._cm is -1 before the first recolor -> fall back to
        # band hues so heads are never invisible/tone-by-accident
        _assign_hue(s.a, self._cm if self._cm >= 0 else 0)
        _assign_hue(s.b, self._cm if self._cm >= 0 else 0)

    def _recolor(self, cm):
        for s in self.strings:
            _assign_hue(s.a, cm)
            _assign_hue(s.b, cm)

    # ---------------- line growth ----------------------------------------
    def _step_string(self, s, q, jag, groups, amts, now,
                     stereo_l, stereo_r):
        a, b = s.a, s.b
        dt = DRAW_STEP
        bass = groups[0] * amts[0]

        # Both ends must be live before ANY ink is committed, so the
        # two trails always meet at the shared origin — one line.
        if now < a.start_at or now < b.start_at:
            return

        # ---------------- ENTER PHASE ----------------
        # the string is born just outside the frame (both heads at one
        # point off-screen, so nothing is visible at spawn) and slides
        # in to its origin point without drawing, then begins the
        # draw-out there. Spawn is therefore never on-screen.
        if s.mode == "enter":
            t = min(1.0, (now - s.enter_t) / ENTER_S)
            # ease-out slide from off-screen x to the origin
            k = 1.0 - (1.0 - t) ** 2
            x = s.enter_x + (s.cx - s.enter_x) * k
            for h in (a, b):
                h.x = x
                h.y = s.cy
                h.hist.reset(now, h.x, h.y)
                h.lx = None
                h.ly = None
                h.drawn_t = now
            if t >= 1.0:
                s.mode = "grow"
                # the draw-out must begin AT the origin: seed BOTH
                # rings with the origin sample (stamped a hair in the
                # past so the first commit picks it up), then let the
                # heads start moving. The two trails meet here —
                # no gap at the centre.
                for h in (a, b):
                    h.hist = _HistRing(now - 1e-3, s.cx, s.cy)
                    h.x, h.y = s.cx, s.cy
                    h.lx, h.ly = None, None
                    h.drawn_t = now - 1e-3
                    h.course = 0.0 if h.side > 0 else math.pi
            return

        # ---------------- GROW PHASE ----------------
        # the snake draws out: BOTH ends trace the Q style in opposite
        # directions from the shared origin (each with its own
        # spir/phase state), until the line reaches max length
        # (= trail budget). Straight-line expansion was a placeholder.
        if s.mode == "grow":
            self._style_move(a, q, jag, groups, amts, now, -1)
            self._style_move(b, q, jag, groups, amts, now, +1)

            # max length reached? switch to snake phase
            if abs(b.x - a.x) + abs(b.y - a.y) >= s.budget:
                s.mode = "snake"
                s.retreat_t = b.hist.last()[0]
                s.retreat_i = 0      # set properly at winner pick
                s.snap_t = s.snap_x = s.snap_y = None
                s.snap_n = 0

        # ---------------- SNAKE PHASE ----------------
        # one head (the winner) keeps drawing in the style; the other
        # UNDRAWS: it retreats back along its own path history to the
        # shared origin, then follows the winner's path history at
        # exactly the line-length (budget) behind it — a two-headed
        # snake whose tail retraces the head's trail.
        else:
            # --- per-string ALL-mode style rotation (etch rule) ---
            steer = q
            if q == 4:
                if now >= s.switch_at:
                    s.style = (s.style + 1) % 4
                    s.switch_at = now + ALL_SWITCH_S \
                        * random.uniform(0.6, 1.4)
                steer = s.style

            if s.winner is None:
                if stereo_l > stereo_r * 1.1:
                    s.winner = "a"
                elif stereo_r > stereo_l * 1.1:
                    s.winner = "b"
                else:
                    s.winner = random.choice(("a", "b"))
                # snapshot the loser's own history: its retreat path.
                # (the live hist keeps appending rendered positions,
                # so the retreat walks a frozen copy)
                l0 = s.b if s.winner == "a" else s.a
                s.snap_t = l0.hist.t.copy()
                s.snap_x = l0.hist.x.copy()
                s.snap_y = l0.hist.y.copy()
                s.snap_n = l0.hist.n
                s.retreat_i = s.snap_n - 1

            w = s.a if s.winner == "a" else s.b
            l = s.b if s.winner == "a" else s.a
            self._style_move(w, steer, jag, groups, amts, now, w.side)

            if s.retreat_i > 0:
                # --- retreat: rewind the loser along its own path,
                # one history sample per step (= drawing speed) ---
                s.retreat_i -= 1
                l.x = s.snap_x[s.retreat_i]
                l.y = s.snap_y[s.retreat_i]
            else:
                # --- follow: sit exactly `budget` of arc length
                # behind the winner's tip. The winner advances
                # HEAD_SPEED per second and one hist sample per
                # DRAW_STEP, so arc-lag maps to a time lag.
                wt, wx, wy = w.hist.last()
                lag_s = s.budget / max(HEAD_SPEED, 1e-4)
                target_t = wt - lag_s
                t0 = w.hist.t[0]
                tt = max(target_t, t0)
                # scan back from the newest sample to find the bracket
                n, cap = w.hist.n, w.hist.cap
                count = min(n, cap)
                px, py = wx, wy
                for k in range(count):
                    j = (n - 1 - k) % cap
                    tj = w.hist.t[j]
                    if tj <= tt:
                        # interpolate between j and j+1 (newer)
                        jn = (j + 1) % cap
                        dtj = w.hist.t[jn] - tj
                        if dtj > 1e-9:
                            f = (tt - tj) / dtj
                            px = w.hist.x[j] + (w.hist.x[jn]
                                                - w.hist.x[j]) * f
                            py = w.hist.y[j] + (w.hist.y[jn]
                                                - w.hist.y[j]) * f
                        else:
                            px, py = w.hist.x[j], w.hist.y[j]
                        break
                l.x, l.y = px, py

    def _emit_split(self, pts, r, g, b, val, hw, ext, arr, base):
        """Emit a sampled path as polyline runs, splitting wherever
        consecutive points jump further than HIST_TELEPORT (wraps and
        teleports in the history). Never bridges a discontinuity, so
        wrap jumps can never become screen-crossing chords."""
        total_v = 0
        run_start = 0
        n = len(pts)

        def emit_run(run):
            nonlocal total_v, base
            if len(run) < 2:
                return
            dec = run[::max(1, len(run) // 400)]
            if dec[-1] != run[-1]:
                dec.append(run[-1])
            cx = [((x - 0.5) * ext, y - 0.5) for x, y in dec]
            if base < arr.size - 36 * len(cx):
                nv, base = self._emit_polyline(
                    cx, r, g, b, val, hw, ext, arr, base)
                total_v += nv

        for k in range(1, n):
            ax, ay = pts[k - 1]
            bx, by = pts[k]
            if abs(bx - ax) + abs(by - ay) > HIST_TELEPORT:
                emit_run(pts[run_start:k])
                run_start = k
        emit_run(pts[run_start:])
        return total_v, base

    def _style_move(self, h, steer, jag, groups, amts, now, dir=1):
        """Move ONE head according to etch drawing style `steer`.
        `dir` = +1/-1 sets the streaming direction for the
        directional styles (BAND ROWS, SILKY) and mirrors SPIRO."""
        dt = DRAW_STEP
        if steer == 0:                      # ---- BAND ROWS ----
            h.x += dir * HEAD_SPEED * dt
            if h.x > 1.0:
                h.x = 0.0
                h.y = random.uniform(0.05, 0.95)
                h.hist = _HistRing(now, h.x, h.y)
                h.lx = None
                h.ly = None
            elif h.x < 0.0:
                h.x = 1.0
                h.y = random.uniform(0.05, 0.95)
                h.hist = _HistRing(now, h.x, h.y)
                h.lx = None
                h.ly = None
            h.y += random.uniform(-jag, jag)
            h.y = max(0.015, min(0.985, h.y))
            h.course = 0.0

        elif steer == 1:                    # ---- REBOUND ----
            h.x += math.cos(h.course) * HEAD_SPEED * dt
            h.y += math.sin(h.course) * HEAD_SPEED * dt
            h.y += random.uniform(-jag, jag)
            hit = False
            if h.x < 0.0 or h.x > 1.0:
                h.x = min(max(h.x, 0.001), 0.999)
                hit = True
            if h.y < 0.015 or h.y > 0.985:
                h.y = min(max(h.y, 0.015), 0.985)
                hit = True
            if hit:
                # anti-corner: relaunch into open space (pure axis
                # reflection resonated with the wander into knots)
                home = math.atan2(0.5 - h.y, 0.5 - h.x)
                h.course = home + random.uniform(-1.1, 1.1)
                h.lx = None

        elif steer == 2:                    # ---- ARCS ----
            g = groups[h.band] * amts[h.band]
            h.course += (math.sin(now * 1.3 + h.phase)
                         * (0.8 + g * 3.0)) * dt
            h.course %= 6.2831853
            h.x += math.cos(h.course) * HEAD_SPEED * dt
            h.y += (math.sin(h.course) * HEAD_SPEED * dt
                    + random.uniform(-jag, jag))
            if h.x < 0.005 or h.x > 0.995:
                h.course = math.pi - h.course
                h.x = min(max(h.x, 0.005), 0.995)
            if h.y < 0.015 or h.y > 0.985:
                h.course = -h.course
                h.y = min(max(h.y, 0.015), 0.985)

        elif steer == 3:                    # ---- PLOTTER ----
            # 90-degree right-angle detours, etch rule
            if random.random() < 0.10:
                h.course += random.choice([-1.0, 1.0]) \
                    * (math.pi / 2.0)
                h.course %= 6.2831853
            h.x += math.cos(h.course) * HEAD_SPEED * dt
            h.y += math.sin(h.course) * HEAD_SPEED * dt
            h.y += random.uniform(-jag, jag) * 0.4
            hit = False
            if h.x < 0.0 or h.x > 1.0:
                h.x = min(max(h.x, 0.001), 0.999)
                hit = True
            if h.y < 0.015 or h.y > 0.985:
                h.y = min(max(h.y, 0.015), 0.985)
                hit = True
            if hit:
                # anti-corner: relaunch inward (reflections resonated
                # with the 90° turns at walls)
                home = math.atan2(0.5 - h.y, 0.5 - h.x)
                h.course = home + random.uniform(-1.1, 1.1)
                h.lx = None

        elif steer == 5:                    # ---- SILKY ----
            bi = min(h.band, 4)
            h.x += dir * HEAD_SPEED * dt
            if h.x > 1.0:
                h.x = 0.0
            elif h.x < 0.0:
                h.x = 1.0
            h.y = SILK_BASE[bi] + SILK_AMP[bi] \
                * math.sin(h.x * 6.2831853 * SILK_FREQ[bi]
                           + now * SILK_FLOW + SILK_PHASE[bi])

        else:                               # ---- SPIRO ----
            bi = min(h.band, 4)
            # dir mirrors the figure horizontally around the centre
            h.spir_ph += SPIRO_DRIFT * dt
            h.x = 0.5 + dir * SPIRO_AX[bi] * math.sin(h.spir_ph
                                                      * SPIRO_FX[bi])
            h.y = 0.5 + SPIRO_AY[bi] \
                * math.sin(h.spir_ph * SPIRO_FY[bi] + h.spir_rot)
            h.spir_rot += SPIRO_ROT * dt

    def _sync_hist(self, h, now):
        # teleport guard + history append (etch rule, verbatim)
        ht, hx, hy = h.hist.last()
        if abs(h.x - hx) + abs(h.y - hy) > HIST_TELEPORT:
            h.hist = _HistRing(now, h.x, h.y)
            h.lx = None
            h.ly = None
        else:
            h.hist.append(now, h.x, h.y)

    # ---------------- CPU step -------------------------------------------
    def update_cpu(self, app, vals, dt, now):
        q = int(round(app.mode_value(0))) % 7
        cm = int(round(app.mode_value(1))) % N_CM
        trail_s = float(app.mode_value(2)) or PERSIST_S
        # R RESPONSE: bespoke etch2 ladder — NONE/CALM/BRISK/CHILL
        resp = max(0.0, float(app.mode_value(3)))
        link_mode = int(round(app.mode_value(4)))
        target = int(round(float(app.mode_value(5)))) or 1

        # AUTO colour rotation (etch rule)
        auto_period = {4: AUTO_COLOR_S, CM_AUTO5: 5.0}.get(cm)
        if auto_period is not None:
            if not hasattr(self, "_auto_at"):
                self._auto_at = now
                self._auto_cm = random.randrange(4)
            elif now >= self._auto_at:
                self._auto_at = now + auto_period
                self._auto_cm = (self._auto_cm + 1) % 4
            cm_eff = self._auto_cm
        else:
            cm_eff = cm
            if hasattr(self, "_auto_at"):
                del self._auto_at
        if cm_eff != self._cm:
            self._recolor(cm_eff)
            self._cm = cm_eff

        while len(self.strings) < target:
            self._spawn_one(now)
        del self.strings[target:]

        groups = list(app.channel_levels)
        amts = getattr(app, "channel_amounts", [1.0] * 5)
        rms = getattr(app, "last_rms", 0.0)
        stereo_l = getattr(app, "stereo_l", rms) or 0.0
        stereo_r = getattr(app, "stereo_r", rms) or 0.0
        live = sum(g * a for g, a in zip(groups, amts)) / 5.0
        audio = rms * 1.8 + live * 0.6
        # jag ladder: NONE adds no audio jitter (pure geometry);
        # CALM/BRISK/CHILL add audio-driven jitter at 0.5/1.0/1.5x —
        # CHILL tops out where the old built-in CHILL (0.5 of
        # JAG_AUDIO) peaked, so HOT/WILD-level shake is gone
        resp_k = {0.0: 0.0, 1.0: 0.5, 2.0: 1.0, 3.0: 1.5}.get(
            round(min(resp, 3.0) * 2.0) / 2.0, 0.5)
        jag = JAG_MAX * 0.15 + JAG_AUDIO * 0.5 * resp_k * audio
        # INFINITE trail flag: drives the directional styles'
        # mirrored-vs-dragged behaviour in the free phase
        self._trail_inf = trail_s >= 60.0

        self._link_mode = link_mode
        beat = getattr(app, "last_beat", 0.0)
        if link_mode == 1:
            if beat > LINK_MIN_BEAT and self._link_armed:
                self._stamp_link = True
                self._link_armed = False
            elif beat < LINK_REARM_BELOW:
                self._link_armed = True
            else:
                self._stamp_link = False
        else:
            self._stamp_link = False

        self.acc += dt
        stepped = False
        while self.acc >= DRAW_STEP:
            self.acc -= DRAW_STEP
            stepped = True
        if not stepped:
            return

        for s in self.strings:
            # budget: normalized distance the pair may span, taken
            # from the TRAIL slot (seconds -> seconds*HEAD_SPEED space)
            s.budget = min(1.0, trail_s * HEAD_SPEED / 3.0)
            self._step_string(s, q, jag, groups, amts, now,
                              stereo_l, stereo_r)
            for h in s.heads():
                if now < h.start_at:
                    continue
                if s.mode == "snake" and h is not (
                        s.a if s.winner == "a" else s.b):
                    # the losing head never draws again: no history
                    # appends, no new ink (it only slides along the
                    # winner's already-committed trail)
                    continue
                self._sync_hist(h, now)

    # ---------------- GL resources (verbatim etch) ----------------------
    def _ensure_gl(self, ctx, w, h):
        try:
            prog = ctx.program(vertex_shader=RIBBON_VERT,
                               fragment_shader=RIBBON_FRAG)
            buf = ctx.buffer(reserve=VERT_FLOATS * 4)
            vao = ctx.vertex_array(
                prog, [(buf, "2f 3f 1f",
                        "in_pos", "in_col", "in_val")])
            tex = ctx.texture((2 * w, 2 * h), 4, dtype="f2")
            tex.filter = (moderngl.LINEAR, moderngl.LINEAR)
            tex.repeat_x = False
            tex.repeat_y = False
            fbo = ctx.framebuffer(color_attachments=[tex])
            fbo.viewport = (0, 0, 2 * w, 2 * h)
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
            print("[etch2] GL setup failed: %r" % (exc,), flush=True)
            self._gl = None
            return False

    def _emit_polyline(self, trail, r, g, b, val, hw, ext, arr, base):
        """Mitered ribbon for a short polyline (verbatim from etch)."""
        n = len(trail)
        max_segs = (arr.size - base) // 36
        segs = 0
        hw = hw * PAPER_SS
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
                    ea = hw * math.sqrt(
                        (1.0 + ca) / max(1e-6, 1.0 - ca))
                    ea = min(ea, hw * 4.0)
                    ax -= (dx / d) * ea
                    ay -= (dy / d) * ea
            if s < n - 2:
                ndx = trail[s + 2][0] - trail[s + 1][0]
                ndy = trail[s + 2][1] - trail[s + 1][1]
                nl = math.hypot(ndx, ndy)
                if nl > 1e-9:
                    ca = (ndx * dx + ndy * dy) / (nl * d)
                    ca = min(1.0, max(-1.0, ca))
                    eb = hw * math.sqrt(
                        (1.0 + ca) / max(1e-6, 1.0 - ca))
                    eb = min(eb, hw * 4.0)
                    bx += (dx / d) * eb
                    by += (dy / d) * eb
            cx0 = (ax - hw * nx) / ext * 2.0
            cy0 = (ay - hw * ny) * 2.0
            cx1 = (bx - hw * nx) / ext * 2.0
            cy1 = (by - hw * ny) * 2.0
            cx2 = (ax + hw * nx) / ext * 2.0
            cy2 = (ay + hw * ny) * 2.0
            cx3 = (bx + hw * nx) / ext * 2.0
            cy3 = (by + hw * ny) * 2.0
            i = base + segs * 36
            arr[i:i + 6] = (cx0, cy0, r, g, b, val)
            arr[i + 6:i + 12] = (cx1, cy1, r, g, b, val)
            arr[i + 12:i + 18] = (cx2, cy2, r, g, b, val)
            arr[i + 18:i + 24] = (cx1, cy1, r, g, b, val)
            arr[i + 24:i + 30] = (cx3, cy3, r, g, b, val)
            arr[i + 30:i + 36] = (cx2, cy2, r, g, b, val)
            segs += 1
        return segs * 6, base + segs * 36

    # ---------------- per-frame: commit new ink --------------------------
    def bind_uniforms(self, prog, app, vals, data, now):
        super().bind_uniforms(prog, app, vals, data, now)

        w, h = app.win.get_framebuffer_size()
        if self._gl is None or self._gl_size != (w, h):
            if not self._ensure_gl(app.ctx, w, h):
                return
            self._wipe_paper = True
        gl = self._gl
        ctx = app.ctx
        ext = app._extent()[0] * 2.0
        hw = max(LINE_HW, 0.5) / float(h)
        trail_s = float(app.mode_value(2)) or PERSIST_S

        groups = list(app.channel_levels)
        amts = getattr(app, "channel_amounts", [1.0] * 5)

        fbo = gl["fbo"]
        fbo.use()
        if getattr(self, "_wipe_paper", False):
            fbo.clear(0.0, 0.0, 0.0, 1.0)
            self._wipe_paper = False
            for s in self.strings:
                for hd in s.heads():
                    hd.lx = None

        # TRAIL fade (etch rule, INFINITE -> 180 s persistence)
        if trail_s > 0.0:
            f = math.exp(-(app.last_dt if app.last_dt > 0 else 1 / 60)
                         / max(trail_s, 0.05))
            ctx.enable(moderngl.BLEND)
            ctx.blend_func = (moderngl.ZERO, moderngl.SRC_COLOR)
            gl["fprog"]["u_f"].value = f
            gl["fvao"].render(moderngl.TRIANGLE_STRIP)
            ctx.disable(moderngl.BLEND)

        # persistent scratch (etch rule)
        if not hasattr(self, "_scratch"):
            self._scratch = np.zeros(VERT_FLOATS, dtype="f4")
            self._scratch.setflags(write=True)
        arr = self._scratch
        total = 0
        base = 0

        link_mode = int(getattr(self, "_link_mode", 0))
        stamp = bool(getattr(self, "_stamp_link", False))

        for s in self.strings:
            # ---- commit each head's new stretch ----
            head_pts = {}
            if now < s.a.start_at or now < s.b.start_at:
                # string not yet live: both heads hidden, no ink
                for hd in s.heads():
                    hd.lx = None
                    hd.ly = None
                continue
            if s.mode == "enter":
                # sliding in from off-screen: no ink yet
                for hd in s.heads():
                    hd.lx = None
                    hd.ly = None
                    hd.drawn_t = now
                continue
            for hd in s.heads():
                if s.mode == "snake" and hd is not (
                        s.a if s.winner == "a" else s.b):
                    # the losing head commits NO ink ever again: its
                    # slide along the winner's trail must not stamp
                    # new ribbon (the trail is already drawn)
                    hd.lx = None
                    continue
                h = hd.hist
                n, cap = h.n, h.cap
                count = min(n, cap)
                if count <= 0:
                    continue
                idx = []
                for k in range(count):
                    j = (n - 1 - k) % cap
                    if h.t[j] <= hd.drawn_t:
                        break
                    idx.append(j)
                if not idx:
                    continue
                idx.reverse()
                pts_uv = []
                if hd.lx is not None:
                    pts_uv.append((hd.lx, hd.ly))
                for j in idx:
                    pts_uv.append((h.x[j], h.y[j]))
                cx = [((x - 0.5) * ext, y - 0.5) for x, y in pts_uv]
                r, g, b = hsv_rgb(hd.hue)
                bi = hd.band % 5
                pg = BAND_PULSE * min(groups[bi] * amts[bi], 1.5)
                val = INK_BRIGHT * (1.0 + pg)
                nv, base = self._emit_polyline(cx, r, g, b, val,
                                               hw, ext, arr, base)
                total += nv
                hd.lx, hd.ly = pts_uv[-1]
                hd.drawn_t = h.t[idx[-1]]
                head_pts[id(hd)] = (pts_uv[-1], (r, g, b))

            # ---- snake body: keep the creature connected ----
            # The trail fade would eat the winner's older path and the
            # loser's retreat path (instantly at TEENY), splitting the
            # snake. Re-stamp the body every frame — strictly the arc
            # between the tail and the tip, never more than `budget`
            # of arc (a longer body is a screen-spanning chord, the
            # "ray" from 0021):
            #   retreating: tail's remaining snapshot path -> junction
            #               -> winner's path since the junction
            #   post:        winner's path slice `budget` arc behind tip
            if s.mode == "snake" and s.winner is not None:
                w = s.a if s.winner == "a" else s.b
                l = s.b if s.winner == "a" else s.a
                h = w.hist
                n, cap = h.n, h.cap
                count = min(n, cap)
                # arc-length budget in samples (30 Hz * seconds)
                budget_n = max(2, int(s.budget / max(HEAD_SPEED, 1e-4)
                                      * (1.0 / DRAW_STEP)))
                body = [(l.x, l.y)]
                if s.retreat_i > 0:
                    # loser's remaining path: retreat point -> junction
                    ri = s.retreat_i
                    take = min(ri, budget_n)
                    step = max(1, take // 200)
                    body.extend((s.snap_x[k], s.snap_y[k])
                                for k in range(ri, ri - take - 1,
                                               -step))
                    body.append((s.snap_x[0], s.snap_y[0]))
                    # winner's path from the junction, only the arc
                    # left inside the budget after the loser part
                    left = max(0, budget_n - take)
                    take2 = min(count, left)
                    step = max(1, take2 // 200)
                    first = (n - take2) % cap
                    last = (n - 1) % cap
                    j = first
                    k = 0
                    while k <= take2 - 1 and take2 > 0:
                        body.append((h.x[j], h.y[j]))
                        if j == last:
                            break
                        j = (j + 1) % cap
                        k += 1
                else:
                    # post-retreat: winner's path slice `budget` arc
                    # behind the tip
                    take2 = min(count, budget_n)
                    step = max(1, take2 // 200)
                    first = (n - take2) % cap
                    last = (n - 1) % cap
                    j = first
                    k = 0
                    while True:
                        body.append((h.x[j], h.y[j]))
                        if j == last or k >= take2 - 1:
                            break
                        j = (j + 1) % cap
                        k += 1
                if len(body) >= 2:
                    wr, wg, wb = hsv_rgb(w.hue)
                    bv = INK_BRIGHT * 0.7
                    if base < arr.size - 36 * len(body):
                        nv, base = self._emit_split(
                            body, wr, wg, wb, bv, hw * 0.8,
                            ext, arr, base)
                        total += nv

            # ---- tether line between the two heads ----
            if len(s.heads()) == 2:
                a, b = s.a, s.b
                if now >= a.start_at and now >= b.start_at:
                    ax, ay = (a.x - 0.5) * ext, a.y - 0.5
                    bx, by = (b.x - 0.5) * ext, b.y - 0.5
                    if math.hypot(bx - ax, by - ay) > 1e-3:
                        lr, lg, lb = hsv_rgb(a.hue if a.hue is not None
                                             else b.hue)
                        lval = 0.0
                        if link_mode == 1:
                            lval = LINK_VAL if stamp else 0.0
                        elif link_mode == 2:
                            lval = LINK_VAL_ALWAYS
                        elif link_mode == 3:
                            lval = LINK_VAL_GHOST
                        elif link_mode == 4:
                            # GRADIENT: persistent tether whose colour
                            # blends A-hue -> B-hue along its length.
                            # Emit in 8 sub-segments, each with its
                            # own interpolated colour; committed ink
                            # persists (no fade) so the line reads as
                            # one long gradient stroke.
                            br, bg, bb = hsv_rgb(b.hue if b.hue
                                                 is not None
                                                 else a.hue)
                            NSEG = 8
                            for k in range(NSEG):
                                t0 = k / NSEG
                                t1 = (k + 1) / NSEG
                                px0 = ax + (bx - ax) * t0
                                py0 = ay + (by - ay) * t0
                                px1 = ax + (bx - ax) * t1
                                py1 = ay + (by - ay) * t1
                                cr = lr + (br - lr) * (t0 + t1) * 0.5
                                cg = lg + (bg - lg) * (t0 + t1) * 0.5
                                cb = lb + (bb - lb) * (t0 + t1) * 0.5
                                if base < arr.size - 36:
                                    nv, base = self._emit_polyline(
                                        [(px0, py0), (px1, py1)],
                                        cr, cg, cb,
                                        LINK_VAL_GRADIENT, hw * 0.8,
                                        ext, arr, base)
                                    total += nv
                        if lval > 0.0 and base < arr.size - 36:
                            nv, base = self._emit_polyline(
                                [(ax, ay), (bx, by)],
                                lr, lg, lb, lval, hw * 0.8,
                                ext, arr, base)
                            total += nv

        if total:
            gl["buf"].write(arr)
            ctx.enable(moderngl.BLEND)
            ctx.blend_func = (moderngl.ONE, moderngl.ONE)
            max_eq = getattr(moderngl, "MAX", None)
            if max_eq is not None:
                ctx.blend_equation = max_eq
            gl["vao"].render(moderngl.TRIANGLES, vertices=total)
            if max_eq is not None:
                ctx.blend_equation = moderngl.FUNC_ADD
            ctx.disable(moderngl.BLEND)

        ctx.screen.use()
        gl["tex"].use(0)

        # ---- head dressing uniforms (both ends visible) ----
        # a string is invisible until BOTH heads are live (its
        # start_at jitter has elapsed): no glow dot sits at the spawn
        # point waiting to draw
        heads = []
        hcols = []
        for s in self.strings:
            live = (now >= s.a.start_at and now >= s.b.start_at)
            if s.mode == "enter":
                # still sliding in from off-screen: no glow yet
                live = False
            for hd in s.heads():
                if not live:
                    heads.append((0.0, 0.0))
                    hcols.append((0.0, 0.0, 0.0))
                    continue
                # glow tracks MOTION, not role: a head that has not
                # moved more than STUCK_RADIUS within STUCK_WINDOW is
                # parked (e.g. the dragged tail waiting at a wall or
                # the loser holding still) — it must not glow, or it
                # reads as a stuck glowing bug
                if now - hd.chk_t >= STUCK_WINDOW:
                    moved = math.hypot(hd.x - hd.chk_x,
                                       hd.y - hd.chk_y)
                    hd.moving = moved > STUCK_RADIUS
                    hd.chk_x, hd.chk_y, hd.chk_t = hd.x, hd.y, now
                if not getattr(hd, "moving", True):
                    heads.append((0.0, 0.0))
                    hcols.append((0.0, 0.0, 0.0))
                    continue
                heads.append(((hd.x - 0.5) * ext, hd.y - 0.5))
                hcols.append(hsv_rgb(hd.hue))
        nh = min(len(heads), HEADS_MAX)
        heads.extend([(0.0, 0.0)] * (HEADS_MAX - len(heads)))
        hcols.extend([(0.0, 0.0, 0.0)] * (HEADS_MAX - len(hcols)))
        self._set(prog, "u_head", tuple(heads))
        self._set(prog, "u_headcol", tuple(hcols))
        self._set(prog, "u_pen_n", nh)
        self._set(prog, "u_paper", 0)
