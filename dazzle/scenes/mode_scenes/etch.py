# etch.py — user plugin: PLOTTER-MODEL ETCH-A-SKETCH
#
# Lines are DRAWN ONCE and STAY. This is not a shader trail and not a
# rebuilt-every-frame ribbon: it is exactly how a chart/plotter draws.
#
# MODEL (boring, on purpose):
#   - One private offscreen texture ("paper") that is NEVER cleared.
#   - Each frame, each pen advances and we draw ONLY the new stretch
#     of path since the last frame — a few mitered triangles — onto
#     the paper. Nothing is resampled, nothing is redrawn, nothing can
#     bead, gap or flicker: the line on screen IS the accumulated ink.
#   - Per-frame GPU cost = the new path length only (microseconds).
#   - INFINITE trail = never touched again. SHORT/MEDIUM/LONG apply a
#     gentle exponential fade to the whole paper each frame, so the
#     tail vanishes ~trail seconds behind the head.
#
# CONTROLS:
#   Q PATH   — BAND ROWS / REBOUND / ARCS / PLOTTER / ALL /
#              SILKY / SPIRO
#   W COLOR  — BAND MAP / MONO GREEN / SINGLE TONE / RANDOM
#   E BACK   — (unused slot; kept for layout)
#   R JAG    — STRAIGHT / FAINT / LIGHT / LIVELY / SEISMO
#   T TRAIL  — INFINITE (paper persists ~3 min then fades) / SHORT /
#              MEDIUM / LONG
#   Y LINES  — 5 / 10 / 20 / 40 / 60 pens
#
# User plugins must import absolutely:
from ..base import Scene

import math
import random

import moderngl
import numpy as np

NPENS = 60                     # max pens (LINES option caps the count)
HIST_MAX = 5400                # history samples per pen (30 Hz => 180 s)
DRAW_STEP = 1.0 / 30.0
HIST_TELEPORT = 0.15


class _HistRing:
    """Preallocated per-pen history ring buffer.

    Replaces the old tuple deque: no per-sample Python objects, no
    GC pressure over multi-hour soaks. Holds up to HIST_MAX samples
    of (time, x, y) in three numpy columns; oldest are overwritten
    ring-style, which is fine because consumers only read the newest
    samples back to `drawn_t`.
    """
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
        # once full, index wraps: i = n % cap walks 0,1,2,... over the
        # oldest entries. n always counts total samples written.
        self.t[i], self.x[i], self.y[i] = t, x, y
        self.n += 1

    def last(self):
        j = (self.n - 1) % self.cap
        return self.t[j], self.x[j], self.y[j]

    def __len__(self):
        return self.n
PERSIST_S = 180.0                # INFINITE trail persistence cap (was:
                                 # unbounded; paper now fades over 3 min)

LIFE_S = 30.0
START_JITTER = 5.0
DEATH_JITTER = 5.0
FREEZE_S = 10.0
HEAD_SPEED = 0.22
JAG_MAX = 0.010
JAG_AUDIO = 0.075
LINE_HW = 2.5                  # line half-width in pixels
INK_BRIGHT = 0.85
BAND_PULSE = 1.2
JAG_LEVELS = [0.0, 0.25, 0.5, 0.75, 1.0]
BAND_HUES = [0.00, 0.13, 0.33, 0.55, 0.75]
MONO_HUE = 0.33
TONE_COL = (0.85, 0.95, 1.0)
ALL_SWITCH_S = 7.0
AUTO_COLOR_S = 10.0     # COLOR mode 4: re-roll color scheme interval

# --- head glow / sparkle dressing (composite-pass, not on paper) ---
GLOW_GAIN = 0.55        # core glow brightness
GLOW_TIGHT = 900.0      # core falloff (centered units^-2)
SPARK_GAIN = 0.9        # sparkle mote brightness
SPARK_TIGHT = 2200.0    # mote falloff
SPARK_R = 0.045         # mote orbit radius (centered units)
PAPER_KNEE = 0.30       # soft-knee: higher = stronger anti-white

# SILKY (Q=5): deterministic per-band sine lines. One band per row.

TRAILS = [
    ("INFINITE", 120.0),
    ("TEENY", 0.5),
    ("TINY", 1.5),
    ("SHORT", 5.0),
    ("MEDIUM", 15.0),
    ("LONG", 60.0),
]

MODE_ROWS = 0
MODE_REBOUND = 1
MODE_ARCS = 2
MODE_PLOTTER = 3
COL_BAND = 0
COL_MONO = 1
COL_TONE = 2
COL_RANDOM = 3

# SILKY (Q=5): deterministic per-band sine lines. One band per row.
SILK_BASE = [0.90, 0.72, 0.54, 0.36, 0.18]
SILK_AMP = [0.055, 0.075, 0.10, 0.13, 0.16]
SILK_FREQ = [1.5, 2.0, 2.5, 3.0, 3.5]
SILK_PHASE = [0.00, 0.30, 0.60, 0.90, 1.20]
SILK_FLOW = 0.6

# SPIRO (Q=6): per-band lissajous figures.
SPIRO_FX = [3.0, 4.0, 5.0, 2.0, 3.0]
SPIRO_FY = [2.0, 3.0, 4.0, 5.0, 7.0]
SPIRO_AX = [0.42, 0.46, 0.40, 0.48, 0.36]
SPIRO_AY = [0.36, 0.32, 0.44, 0.34, 0.46]
SPIRO_DRIFT = 0.35
SPIRO_ROT = 0.15

# ribbon: 6 floats per vertex (pos2 col3 val1), 6 verts per segment
PAPER_SS = 2                   # paper supersample factor (AA quality)
VERT_FLOATS = NPENS * 24 * 6 * 6     # small: only NEW path is emitted

WIDTHS = [("HAIR", 1.0), ("THIN", 2.0), ("MEDIUM", 3.5),
          ("BOLD", 6.0), ("MARKER", 8.0)]

# W COLOR — doubled palette families (10)
COLOR_MODES = [
    "BAND MAP", "MONO GREEN", "SINGLE TONE", "RANDOM", "AUTO 10s",
    "WARM BANDS", "COOL BANDS", "PASTEL BANDS", "NEON", "AUTO 5s",
]
N_CM = len(COLOR_MODES)
CM_WARM, CM_COOL, CM_PASTEL, CM_NEON, CM_AUTO5 = 5, 6, 7, 8, 9

# R RESPONSE — encoding: 0 none; mode*3 + level for the rest
RESP_NAMES = ["NONE",
              "JAG LOW", "JAG MID", "JAG HIGH",
              "JAG+W LOW", "JAG+W MID", "JAG+W HIGH",
              "WIDTH LOW", "WIDTH MID", "WIDTH HIGH"]
N_RESP = len(RESP_NAMES)

# E QUANTITY
QUANTITIES = [("5", 5.0), ("10", 10.0), ("20", 20.0),
              ("40", 40.0), ("60", 60.0)]
QTY_NAMES = [q[0] for q in QUANTITIES]
QTY_VALUES = [q[1] for q in QUANTITIES]

# Y GLOW
GLOW_MODES = ["HEAD+TRAIL", "HEAD", "TRAIL", "NONE"]
N_GM = len(GLOW_MODES)

OPTS = [
    {"name": "PATH", "labels": ["BAND ROWS", "REBOUND", "ARCS",
                                "PLOTTER", "ALL", "SILKY", "SPIRO"],
     "values": [0.0, 1.0, 2.0, 3.0, 4.0, 5.0, 6.0]},
    {"name": "COLOR", "labels": COLOR_MODES,
     "values": [float(i) for i in range(N_CM)]},
    {"name": "QUANTITY", "labels": QTY_NAMES,
     "values": QTY_VALUES},
    {"name": "RESPONSE", "labels": RESP_NAMES,
     "values": [float(i) for i in range(N_RESP)]},
    {"name": "TRAIL", "labels": [t[0] for t in TRAILS],
     "values": [t[1] for t in TRAILS]},
    {"name": "GLOW", "labels": GLOW_MODES,
     "values": [float(i) for i in range(N_GM)]},
]
ACTIONS = {}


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


# extra W families (5..9): per-band hue ramps
WARM_BANDS = [0.00, 0.05, 0.10, 0.93, 0.98]   # red→orange→gold
COOL_BANDS = [0.50, 0.56, 0.62, 0.70, 0.80]   # cyan→blue→violet
PASTEL_BANDS = [0.02, 0.18, 0.42, 0.58, 0.80] # soft spread
NEON_BANDS = [0.86, 0.30, 0.50, 0.16, 0.62]   # magenta/green/pink
EXTRA_FAMILIES = {5: WARM_BANDS, 6: COOL_BANDS,
                  7: PASTEL_BANDS, 8: NEON_BANDS}


def _assign_hue(p, cm):
    fam = EXTRA_FAMILIES.get(cm)
    if fam is not None:
        p.hue = fam[p.band]
    elif cm == COL_BAND:
        p.hue = BAND_HUES[p.band]
    elif cm == COL_MONO:
        p.hue = MONO_HUE
    elif cm == COL_TONE:
        p.hue = None
    else:
        p.hue = random.random()


# composite: paper with soft-knee exposure + glowing pen heads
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
uniform vec2  u_head[60];
uniform vec3  u_headcol[60];
in  vec2 v_uv;
out vec4 frag;

vec3 hsv2rgb(float h, float s, float v) {
    vec3 k = mod(vec3(5.0, 3.0, 1.0) + h * 6.0, 6.0);
    return v - v * s * clamp(min(k, 4.0 - k), 0.0, 1.0);
}

void main() {
    vec2 uv = v_uv - 0.5;
    vec2 suv = uv;
    suv.x *= u_res.x / u_res.y;
    vec3 col = texture(u_paper, v_uv).rgb;

    // glowing pen heads: one SOLID point per pen (small intense
    // core = the pen tip, plus a smooth wide glow halo), pulsing
    // with the beat. Additive; never committed to paper.
    for (int i = 0; i < 60; i++) {
        if (i >= u_pen_n) break;
        vec2 d = suv - u_head[i];
        float r2 = dot(d, d);
        float pulse = 0.75 + 0.75 * u_beat;
        // pen tip: tiny, near-solid
        float tip = exp(-r2 * SPARK_TIGHT);
        // glow halo: compact falloff hugging the tip
        float halo = exp(-r2 * (GLOW_TIGHT * 0.45)) * 0.30;
        col += u_headcol[i] * (tip * SPARK_GAIN + halo * GLOW_GAIN)
             * pulse;
    }

    // soft-knee exposure: rolls bright ink toward gray instead of
    // clipping flat white (fights the "builds to white" pileup)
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

# ribbon shader for committed ink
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

# fullscreen fade pass: multiplies the paper by a constant factor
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


class _Pen:
    __slots__ = ("x", "y", "px", "py", "course",
                 "phase", "hue", "band",
                 "start_at", "expire_at",
                 "qmode", "switch_at", "hist",
                 "lx", "ly", "drawn_t")


class EtchScene(Scene):
    scene_id = "etch"
    display_name = "Etch a Sketch 2 (plotter)"
    default_params = (1.0, 0.30, 0.5, 1.2)
    needs_feedback = False
    OPTS = OPTS
    ACTIONS = ACTIONS

    def on_clear_key(self, app):
        """SPACE wipes the persistent paper (drawn ink vanishes)."""
        self._wipe_paper = True
        return True
    interactive = True
    FRAG_SRC = FRAG_SRC

    def __init__(self):
        super().__init__()
        self.pens = []
        self.acc = 0.0
        self._cm = -1
        self._gl = None            # dict of GL objects
        self._gl_size = None
        self._last_trail = None

    def _pens_valid(self):
        return all(hasattr(p, "expire_at") and hasattr(p, "hist")
                   and hasattr(p, "drawn_t") for p in self.pens)

    def _spawn_one(self, q, cm, now):
        p = _Pen()
        if q in (MODE_ROWS, 5):
            # rows / silky: pens stream across a band row
            p.x, p.y = 0.0, random.uniform(0.05, 0.95)
            p.band = min(4, int(round((0.9 - p.y) / 0.175)))
        else:
            p.x = random.uniform(0.05, 0.95)
            p.y = random.uniform(0.05, 0.95)
            p.band = min(4, random.randrange(5))
        p.px, p.py = p.x, p.y
        p.course = random.uniform(-0.6, 0.6)
        p.phase = random.uniform(0.0, 6.2831853)
        _assign_hue(p, cm)
        p.qmode = random.randrange(4)
        p.switch_at = now + ALL_SWITCH_S * random.uniform(0.6, 1.4)
        p.start_at = now + random.uniform(0.0, START_JITTER)
        p.expire_at = (p.start_at + LIFE_S + FREEZE_S
                       + random.uniform(0.0, DEATH_JITTER))
        p.hist = _HistRing(now, p.x, p.y)
        p.lx = None              # nothing committed yet
        p.ly = None
        p.drawn_t = now
        self.pens.append(p)
        return p

    # ---------------- pen simulation (same contract as etch) --------
    def update_cpu(self, app, vals, dt, now):
        q = int(round(app.mode_value(0))) % 7
        cm = int(round(app.mode_value(1))) % N_CM
        target = int(round(app.mode_value(2)))       # E QUANTITY
        trail_s = app.mode_value(4)
        resp_i = min(range(N_RESP),
                     key=lambda k: abs(float(k)
                                       - float(app.mode_value(3))))
        glow_m = min(range(N_GM),
                     key=lambda k: abs(float(k)
                                       - float(app.mode_value(5))))

        # AUTO colour rotation: 10s (cm 4) and 5s (cm 9)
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

        # structural wipe only when pens are stale (GL resize, scene
        # reload). WIDTH/JAG/TRAIL/LINES changes all keep the paper:
        # width/jag affect only future ink, trail only affects fade.
        if not self._pens_valid():
            self.pens = []
            self._cm = -1
            self._wipe_paper = True
        if cm_eff != self._cm:
            # swap pens mid-drawing: existing lines stay, new ink
            # uses the new scheme
            for p in self.pens:
                _assign_hue(p, cm_eff)
            self._cm = cm_eff
        if not self.pens:
            for _k in range(target):
                self._spawn_one(q, cm_eff, now)
        else:
            # pens are immortal: lines never stop drawing
            while len(self.pens) < target:
                self._spawn_one(q, cm_eff, now)
            del self.pens[target:]

        groups = list(app.channel_levels)
        amts = getattr(app, "channel_amounts", [1.0] * 5)
        rms = getattr(app, "last_rms", 0.0)
        live = sum(g * a for g, a in zip(groups, amts)) / 5.0
        audio = rms * 1.8 + live * 0.6

        # RESPONSE state machine: resp 0 = NONE (baseline wiggle +
        # neutral width). Otherwise mode = (resp-1)//3, level=(resp-1)%3
        if resp_i == 0:
            jag = JAG_MAX * 0.25            # gentle constant wiggle
            width_mul = 1.0
        else:
            mode = (resp_i - 1) // 3        # 0 jag, 1 jag+w, 2 width
            lvl = (resp_i - 1) % 3          # 0 low, 1 mid, 2 high
            lvl_k = [0.5, 1.0, 1.8][lvl]
            jag_a = 0.0 if mode == 2 else JAG_AUDIO * lvl_k * audio
            jag = JAG_MAX * 0.15 + jag_a
            width_mul = 1.0 if mode == 0 else \
                (1.0 + 0.85 * lvl_k * min(audio, 1.2))
        self.width_mul = width_mul
        self.glow_m = glow_m

        self.acc += dt
        stepped = False
        while self.acc >= DRAW_STEP:
            self.acc -= DRAW_STEP
            stepped = True
        if not stepped:
            return

        for p in self.pens:
            if now < p.start_at:
                p.px, p.py = p.x, p.y
                continue
            p.px, p.py = p.x, p.y

            steer = q
            if q == 4:
                if now >= p.switch_at:
                    p.qmode = (p.qmode + 1) % 4
                    p.switch_at = now + ALL_SWITCH_S \
                        * random.uniform(0.6, 1.4)
                steer = p.qmode

            if steer == MODE_ROWS:
                p.x += HEAD_SPEED * DRAW_STEP
                if p.x > 1.0:
                    p.x = 0.0
                    p.px = p.x
                    # respawn at a RANDOM row, not the same height —
                    # returning lines scatter across the screen
                    p.y = random.uniform(0.05, 0.95)
                    p.py = p.y
                    p.band = min(4, int(round((0.9 - p.y) / 0.175)))
                    p.hist = _HistRing(now, p.x, p.y)
                    p.lx = None          # never draw across the wrap
                    p.ly = None
                p.y += random.uniform(-jag, jag)
                p.y = max(0.015, min(0.985, p.y))
            elif steer == MODE_REBOUND:
                self._move_rebound(p, jag)
            elif steer == MODE_ARCS:
                self._move_arcs(p, jag, groups, amts, now)
            elif steer == 5:
                f = SILK_FREQ[p.band]
                ph = SILK_PHASE[p.band]
                p.x += HEAD_SPEED * DRAW_STEP
                if p.x > 1.0:
                    p.x = 0.0
                    p.px = p.x
                p.y = SILK_BASE[p.band] \
                    + SILK_AMP[p.band] \
                    * math.sin(p.x * 6.2831853 * f
                               + now * SILK_FLOW + ph)
            elif steer == 6:
                fx, fy = SPIRO_FX[p.band], SPIRO_FY[p.band]
                p.phase += SPIRO_DRIFT * DRAW_STEP
                p.x = 0.5 + SPIRO_AX[p.band] \
                    * math.sin(p.phase * fx)
                p.y = 0.5 + SPIRO_AY[p.band] \
                    * math.sin(p.phase * fy + p.course)
                p.course += SPIRO_ROT * DRAW_STEP
            else:
                self._move_plotter(p, jag)

            h = p.hist
            ht, hx, hy = h.last()
            if abs(p.x - hx) + abs(p.y - hy) > HIST_TELEPORT:
                p.hist = _HistRing(now, p.x, p.y)
                p.lx = None          # never draw across teleports
                p.ly = None
            else:
                h.append(now, p.x, p.y)

    def _move_rebound(self, p, jag):
        p.x += math.cos(p.course) * HEAD_SPEED * DRAW_STEP
        p.y += math.sin(p.course) * HEAD_SPEED * DRAW_STEP
        p.y += random.uniform(-jag, jag)
        hit = False
        if p.x < 0.0 or p.x > 1.0:
            p.course = math.pi - p.course
            p.x = min(max(p.x, 0.001), 0.999)
            hit = True
        if p.y < 0.015 or p.y > 0.985:
            p.course = -p.course
            p.y = min(max(p.y, 0.016), 0.984)
            hit = True
        p.y = max(0.015, min(0.985, p.y))
        if hit:
            p.py = p.y

    def _move_arcs(self, p, jag, groups, amts, now):
        band = groups[p.band] * amts[p.band]
        p.course += math.sin(now * 1.3 + p.phase) \
            * (0.8 + band * 3.0) * DRAW_STEP
        p.course %= 6.2831853
        p.x += math.cos(p.course) * HEAD_SPEED * DRAW_STEP
        p.y += math.sin(p.course) * HEAD_SPEED * DRAW_STEP \
            + random.uniform(-jag, jag)
        if p.x < 0.005 or p.x > 0.995:
            p.course = math.pi - p.course
            p.x = min(max(p.x, 0.005), 0.995)
            p.py = p.y
        if p.y < 0.015 or p.y > 0.985:
            p.course = -p.course
            p.y = min(max(p.y, 0.016), 0.984)
            p.py = p.y

    def _move_plotter(self, p, jag):
        if random.random() < 0.10:
            p.course += random.choice([-1.0, 1.0]) * (math.pi / 2.0)
            p.course %= 6.2831853
        p.x += math.cos(p.course) * HEAD_SPEED * DRAW_STEP
        p.y += math.sin(p.course) * HEAD_SPEED * DRAW_STEP
        p.y += random.uniform(-jag, jag) * 0.4
        hit = False
        if p.x < 0.0 or p.x > 1.0:
            p.course = math.pi - p.course
            p.x = min(max(p.x, 0.001), 0.999)
            hit = True
        if p.y < 0.015 or p.y > 0.985:
            p.course = -p.course
            p.y = min(max(p.y, 0.016), 0.984)
            hit = True
        if hit:
            p.py = p.y

    # ---------------- GL resources -----------------------------------
    def _ensure_gl(self, ctx, w, h):
        try:
            prog = ctx.program(vertex_shader=RIBBON_VERT,
                               fragment_shader=RIBBON_FRAG)
            buf = ctx.buffer(reserve=VERT_FLOATS * 4)
            vao = ctx.vertex_array(
                prog, [(buf, "2f 3f 1f",
                        "in_pos", "in_col", "in_val")])
            # float paper, 2x supersampled: AA edges, tiny cost (only
            # the new ink triangles per frame, not the whole surface)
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
            print("[etch] GL setup failed: %r" % (exc,), flush=True)
            self._gl = None
            return False

    def _emit_polyline(self, trail, r, g, b, val, hw, ext, arr, base):
        """Mitered ribbon for a short polyline (the NEW stretch only).
        Writes vertices starting at float offset `base` in arr.
        Returns (vertices_written, next_base). 0 vertices if the
        stretch degenerated or there is no room."""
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

    # ---------------- per-frame: commit new ink ----------------------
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
        wm = getattr(self, "width_mul", 1.0)
        hw = max(LINE_HW * wm, 0.5) / float(h)        # half-width (px)
        trail_s = app.mode_value(4) or 0.0
        if trail_s <= 0.0:
            trail_s = PERSIST_S      # INFINITE -> 180 s persistence
        groups = list(app.channel_levels)
        amts = getattr(app, "channel_amounts", [1.0] * 5)

        fbo = gl["fbo"]
        fbo.use()
        if getattr(self, "_wipe_paper", False):
            fbo.clear(0.0, 0.0, 0.0, 1.0)
            self._wipe_paper = False
            for p in self.pens:
                p.lx = None

        # TRAIL fade: exponential decay so the tail vanishes ~trail_s
        # behind the head. INFINITE now maps to PERSIST_S (180 s) so
        # the paper cannot accumulate ink forever (hour-long sessions
        # were degrading).
        if trail_s > 0.0:
            f = math.exp(-(app.last_dt if app.last_dt > 0 else 1 / 60)
                         / max(trail_s, 0.05))
            ctx.enable(moderngl.BLEND)
            ctx.blend_func = (moderngl.ZERO, moderngl.SRC_COLOR)
            gl["fprog"]["u_f"].value = f
            gl["fvao"].render(moderngl.TRIANGLE_STRIP)
            ctx.disable(moderngl.BLEND)

        # commit ONLY the new path stretch per pen
        # scratch vertex array is persistent (per scene instance) to
        # avoid a ~200 KB allocation + tobytes() copy every frame.
        if not hasattr(self, "_scratch"):
            self._scratch = np.zeros(VERT_FLOATS, dtype="f4")
            self._scratch.setflags(write=True)
        arr = self._scratch
        total = 0
        base = 0
        for p in self.pens:
            if now < p.start_at:
                p.drawn_t = now
                continue
            if not p.hist:
                continue
            # new stretch: from last committed sample to the current
            # interpolated head. Walk BACKWARD from the newest sample
            # and stop at drawn_t — O(new samples), not O(history).
            h = p.hist
            n = h.n
            cap = h.cap
            count = min(n, cap)              # newest..oldest available
            if count <= 0:
                continue
            # collect indices newest->oldest, stop at drawn_t
            idx = []
            for k in range(count):
                j = (n - 1 - k) % cap
                if h.t[j] <= p.drawn_t:
                    break
                idx.append(j)
            if not idx:
                continue
            idx.reverse()
            # forward polyline: prev committed point first, then the
            # new samples (float() to detach from numpy for speed)
            pts_uv = []
            if p.lx is not None:
                pts_uv.append((p.lx, p.ly))
            for j in idx:
                pts_uv.append((h.x[j], h.y[j]))
            # No splines: with 30 Hz samples + miter joins this is
            # already continuous; smoothness comes from R low jag.
            cx = [((x - 0.5) * ext, y - 0.5) for x, y in pts_uv]
            r, g, b = hsv_rgb(p.hue) if p.hue is not None else TONE_COL
            bi = p.band % 5
            pg = BAND_PULSE * min(groups[bi] * amts[bi], 1.5)
            val = INK_BRIGHT * (1.0 + pg)
            nv, base = self._emit_polyline(cx, r, g, b, val, hw, ext,
                                           arr, base)
            total += nv
            # Y GLOW: TRAIL (+HEAD+TRAIL) imprints a wide soft halo
            # under the fresh ink so the path glows where it was drawn
            gm = getattr(self, "glow_m", 0)
            if gm in (0, 2) and nv > 0 and base < arr.size - 36:
                gv = val * 0.30
                nv2, base = self._emit_polyline(
                    cx, r, g, b, gv, hw * 3.5, ext, arr, base)
                total += nv2
            # record commit point (head = latest sample)
            lx, ly = pts_uv[-1]
            p.lx, p.ly = lx, ly
            p.drawn_t = h.t[idx[-1]]

        if total:
            gl["buf"].write(arr)   # numpy array accepted directly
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

        # ---- pen-head dressing: glow/sparkle uniforms (composite
        # ---- pass, additive, never committed to paper)
        gm = getattr(self, "glow_m", 0)   # 0 head+trail 1 head 2 trail
        heads = []
        hcols = []
        for p in self.pens:
            # waiting pens are INVISIBLE: no head glow until the pen
            # has started drawing
            if now < p.start_at:
                heads.append((0.0, 0.0))
                hcols.append((0.0, 0.0, 0.0))
                continue
            cx = (p.x - 0.5) * ext
            cy = p.y - 0.5
            heads.append((cx, cy))
            if gm == 2:                   # TRAIL only: no head glow
                hcols.append((0.0, 0.0, 0.0))
            else:
                hcols.append(hsv_rgb(p.hue) if p.hue is not None
                             else TONE_COL)
        nh = min(len(heads), 60)
        heads.extend([(0.0, 0.0)] * (60 - len(heads)))
        hcols.extend([(0.0, 0.0, 0.0)] * (60 - len(hcols)))
        self._set(prog, "u_head", tuple(heads))
        self._set(prog, "u_headcol", tuple(hcols))
        self._set(prog, "u_pen_n", nh)
        self._set(prog, "u_paper", 0)
