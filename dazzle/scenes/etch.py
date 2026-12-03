# dazzle/scenes/etch.py
# ETCH-A-SKETCH — flat-ink pens with HISTORY-SAMPLED persistent trails.
# No feedback buffer: each pen keeps a time-stamped position history on
# the CPU (same proven method as Comet Lines); every frame the trail is
# resampled along that history and redrawn as chained sub-segments.
# The trail exists exactly as far back as the history holds — it can
# never be "cleaned up" by the renderer.
#
# T TRAIL controls history depth: 0 = INFINITE (whole history is
# drawn, bounded only by HIST_MAX samples), otherwise the trail spans
# the given number of seconds.
# Pens are INVISIBLE until their (jittered) start time; they draw for
# LIFE_S, freeze, then expire (tail vanishes with the pen).
#
# CONTROLS:
#   Q PATH   — BAND ROWS / REBOUND / ARCS / PLOTTER / ALL (rotates)
#   W COLOR  — BAND MAP / MONO GREEN / SINGLE TONE / RANDOM
#   E BACK   — (unused slot; kept for layout)
#   R JAG    — STRAIGHT / FAINT / LIGHT / LIVELY / SEISMO
#   T TRAIL  — INFINITE / SHORT / MEDIUM / LONG (0 = never trimmed)
#   Y LINES  — 5 / 10 / 15 / 20 pens
import math
import random
from collections import deque

from .base import Scene, COMMON_GLSL

NPENS = 20
TAIL_SEGS = 40             # sub-segments per pen tail (higher = smoother
                           # curvature, more per-frame cost + uniforms)
TP = NPENS * (TAIL_SEGS + 1)   # flattened tail-point uniform count
HIST_MAX = 10800           # history samples kept per pen (at 30 Hz =
                           # 360 s of path); higher = longer INFINITE
DRAW_STEP = 1.0 / 30.0     # history sampling cadence (seconds)
HIST_TELEPORT = 0.15       # jump larger than this resets history (no
                           # trails across wraps/wall-snaps)

LIFE_S = 30.0
START_JITTER = 1.5
DEATH_JITTER = 5.0
FREEZE_S = 10.0
HEAD_SPEED = 0.12
JAG_MAX = 0.010
JAG_AUDIO = 0.075
BASE_Y_TOP = 0.85
BASE_Y_GAP = 0.175
LINE_HW = 2.5              # line half-width in pixels
TAPER_MIN = 0.30           # tail-end brightness floor (0..1)
INK_BRIGHT = 0.85          # line brightness at the head
BAND_PULSE = 1.2           # head brightness added by the pen's own band
JAG_LEVELS = [0.0, 0.25, 0.5, 0.75, 1.0]
BAND_HUES = [0.00, 0.13, 0.33, 0.55, 0.75]
MONO_HUE = 0.33
TONE_COL = (0.85, 0.95, 1.0)
ALL_SWITCH_S = 7.0

TRAILS = [
    ("INFINITE", 0.0),     # 0 = draw the ENTIRE history, never trimmed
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

def _assign_hue(p, cm):
    if cm == COL_BAND:
        p.hue = BAND_HUES[p.band]
    elif cm == COL_MONO:
        p.hue = MONO_HUE
    elif cm == COL_TONE:
        p.hue = None
    else:
        p.hue = random.random()

OPTS = [
    {"name": "PATH", "labels": ["BAND ROWS", "REBOUND", "ARCS",
                                "PLOTTER", "ALL"],
     "values": [0.0, 1.0, 2.0, 3.0, 4.0]},
    {"name": "COLOR", "labels": ["BAND MAP", "MONO GREEN",
                                 "SINGLE TONE", "RANDOM"],
     "values": [0.0, 1.0, 2.0, 3.0]},
    {"name": "BACK", "labels": ["-"], "values": [0.0]},
    {"name": "JAG", "labels": ["STRAIGHT", "FAINT", "LIGHT",
                               "LIVELY", "SEISMO"],
     "values": [0.0, 1.0, 2.0, 3.0, 4.0]},
    {"name": "TRAIL", "labels": [t[0] for t in TRAILS],
     "values": [t[1] for t in TRAILS]},
    {"name": "LINES", "labels": ["5", "10", "15", "20"],
     "values": [5.0, 10.0, 15.0, 20.0]},
]
ACTIONS = {}

_GLSL_DEFS = """
#define NPENS       %d
#define TAIL_SEGS   %d
#define TP          %d
#define LINE_HW     %.2f
#define TAPER_MIN   %.4f
#define INK_BRIGHT  %.4f
#define BAND_PULSE  %.4f
""" % (NPENS, TAIL_SEGS, TP, LINE_HW, TAPER_MIN, INK_BRIGHT, BAND_PULSE)

FRAG_SRC = """
#version 330
""" + COMMON_GLSL + _GLSL_DEFS + """
uniform vec2  u_res;
uniform float u_time;
uniform float u_beat;
uniform float u_rms;
uniform float u_ch[5];
uniform float u_amt[5];
uniform vec2  u_tail_pts[TP];   // per pen: TAIL_SEGS+1 points,
                                // index 0 = tail end ... last = head
uniform float u_pen_band[NPENS];
uniform vec3  u_col[NPENS];
uniform int   u_pen_n;
in  vec2 v_uv;
out vec4 frag;

void main() {
    vec2 uv = v_uv - 0.5;
    uv.x *= u_res.x / u_res.y;      // aspect-corrected, half-height = 0.5

    // rejection radius in centered-units (convert from pixels)
    float rejR = (LINE_HW + 2.0) / u_res.y;

    vec3 col = vec3(0.0);
    for (int i = 0; i < NPENS; i++) {
        if (i >= u_pen_n) break;
        vec3 tint = u_col[i];

        int bi = int(mod(float(i), 5.0));
        float pulseGain = BAND_PULSE
                        * clamp(u_ch[bi] * u_amt[bi], 0.0, 1.5);

        // per-pen contribution: MAX over segments so overlapping
        // chain joints don't sum into bright knots
        vec3 penCol = vec3(0.0);
        int base = i * (TAIL_SEGS + 1);
        for (int s = 0; s < TAIL_SEGS; s++) {
            vec2 a = u_tail_pts[base + s];
            vec2 b = u_tail_pts[base + s + 1];
            vec2 ba = b - a;
            float bb = dot(ba, ba);
            if (bb < 1e-12) continue;            // degenerate stub

            // bounding-sphere early reject: one squared test kills
            // the vast majority of segments far from this pixel
            vec2 mc = uv - (a + 0.5 * ba);       // uv -> seg midpoint
            float rr = 0.5 * sqrt(bb) + rejR;
            if (dot(mc, mc) > rr * rr) continue;

            vec2 pa = uv - a;
            float h = clamp(dot(pa, ba) / bb, 0.0, 1.0);
            float dpx = length(pa - ba * h) * u_res.y;

            if (dpx > LINE_HW + 2.0) continue;   // still outside: skip

            // prog: 0 at the tail end, 1 at the head
            float prog = (float(s) + h) / float(TAIL_SEGS);
            float taper = TAPER_MIN
                        + (1.0 - TAPER_MIN) * prog;
            float pulse = 1.0 + pulseGain;

            float core = 1.0 - smoothstep(LINE_HW, LINE_HW + 2.0, dpx);
            penCol = max(penCol,
                         tint * (core * taper * INK_BRIGHT * pulse));
        }
        col += penCol;
    }
    col = min(col, vec3(0.90));
    frag = vec4(col, 1.0);
}
"""

class _Pen:
    __slots__ = ("x", "y", "px", "py", "course",
                 "phase", "hue", "band",
                 "start_at", "expire_at",
                 "qmode", "switch_at", "hist")

class EtchScene(Scene):
    scene_id = "etch"
    display_name = "Etch a Sketch"
    default_params = (1.0, 0.30, 0.5, 1.2)
    needs_feedback = False       # history-based trails: no FBO ping-pong
    OPTS = OPTS
    ACTIONS = ACTIONS
    interactive = True
    FRAG_SRC = FRAG_SRC

    def __init__(self):
        super().__init__()
        self.pens = []
        self.acc = 0.0
        self._cm = -1

    def _pens_valid(self):
        return all(hasattr(p, "expire_at") and hasattr(p, "hist")
                   for p in self.pens)

    def _spawn_one(self, q, cm, now):
        p = _Pen()
        if q == MODE_ROWS:
            p.x, p.y = 0.0, random.uniform(0.1, 0.9)
            p.band = min(4, int(round((0.9 - p.y) / 0.175)))
        else:
            p.x = random.uniform(0.1, 0.9)
            p.y = random.uniform(0.2, 0.8)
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
        p.hist = deque([(now, p.x, p.y)], maxlen=HIST_MAX)
        self.pens.append(p)
        return p

    def update_cpu(self, app, vals, dt, now):
        q = int(round(app.mode_value(0))) % 5
        cm = int(round(app.mode_value(1))) % 4
        target = int(round(app.mode_value(5)))

        if not self._pens_valid():
            self.pens = []
            self._cm = -1
        if cm != self._cm:
            if self.pens:
                for p in self.pens:
                    _assign_hue(p, cm)
            else:
                for _k in range(target):
                    self._spawn_one(q, cm, now)
            self._cm = cm
        else:
            self.pens = [p for p in self.pens
                         if now < p.expire_at]
            while len(self.pens) < target:
                self._spawn_one(q, cm, now)
            del self.pens[target:]

        jag_lvl = JAG_LEVELS[int(round(app.mode_value(3))) % 5]
        groups = list(app.channel_levels)
        amts = getattr(app, "channel_amounts", [1.0] * 5)
        rms = getattr(app, "last_rms", 0.0)
        live = sum(g * a for g, a in zip(groups, amts)) / 5.0
        jag = (JAG_MAX * jag_lvl
               + JAG_AUDIO * jag_lvl * (rms * 1.8 + live * 0.6))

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
            age = now - p.start_at
            if age > LIFE_S:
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
                p.y += random.uniform(-jag, jag)
                p.y = max(0.08, min(0.92, p.y))
            elif steer == MODE_REBOUND:
                self._move_rebound(p, jag)
            elif steer == MODE_ARCS:
                self._move_arcs(p, jag, groups, amts, now)
            else:
                self._move_plotter(p, jag)

            # history bookkeeping: sample the path; a teleport (wrap,
            # wall-snap) resets the trail so it never draws across
            h = p.hist
            hx, hy = h[-1][1], h[-1][2]
            if abs(p.x - hx) + abs(p.y - hy) > HIST_TELEPORT:
                p.hist = deque([(now, p.x, p.y)], maxlen=HIST_MAX)
            else:
                h.append((now, p.x, p.y))

    def _move_rebound(self, p, jag):
        p.x += math.cos(p.course) * HEAD_SPEED * DRAW_STEP
        p.y += math.sin(p.course) * HEAD_SPEED * DRAW_STEP
        p.y += random.uniform(-jag, jag)
        hit = False
        if p.x < 0.0 or p.x > 1.0:
            p.course = math.pi - p.course
            p.x = min(max(p.x, 0.001), 0.999)
            hit = True
        if p.y < 0.05 or p.y > 0.95:
            p.course = -p.course
            p.y = min(max(p.y, 0.051), 0.949)
            hit = True
        p.y = max(0.05, min(0.95, p.y))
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
        if p.y < 0.05 or p.y > 0.95:
            p.course = -p.course
            p.y = min(max(p.y, 0.051), 0.949)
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
        if p.y < 0.05 or p.y > 0.95:
            p.course = -p.course
            p.y = min(max(p.y, 0.051), 0.949)
            hit = True
        if hit:
            p.py = p.y

    # ---------- history sampling (comets pattern) ----------
    def _sample_hist(self, p, t_target):
        """Position at t_target, lerped between surrounding samples;
        clamps to the oldest sample (that is the INFINITE end stop)."""
        h = p.hist
        if not h:
            return (p.x, p.y)
        if t_target >= h[-1][0]:
            return (h[-1][1], h[-1][2])
        prev = h[-1]
        for entry in reversed(h):
            if entry[0] <= t_target:
                t0, x0, y0 = entry
                t1, x1, y1 = prev
                span = max(t1 - t0, 1e-6)
                f = (t_target - t0) / span
                return (x0 + (x1 - x0) * f, y0 + (y1 - y0) * f)
            prev = entry
        return (h[0][1], h[0][2])

    def bind_uniforms(self, prog, app, vals, data, now):
        super().bind_uniforms(prog, app, vals, data, now)

        trail_s = app.mode_value(4)     # 0 = INFINITE

        pts = []
        cols = []
        bands = []
        for p in self.pens:
            hist_age = now - p.hist[0][0] if p.hist else 0.0
            dur = hist_age if trail_s <= 0.0 else min(trail_s, hist_age)
            for j in range(TAIL_SEGS + 1):   # j=0 tail end ... j=S head
                t_target = now - dur * (TAIL_SEGS - j) / float(TAIL_SEGS)
                px, py = self._sample_hist(p, t_target)
                # convert 0..1 uv pen space -> centered aspect-corrected:
                # shader uses centered coords with half-height = 0.5,
                # so x scale = res.x/res.y = 2 * _extent()[0]
                cx = (px - 0.5) * (app._extent()[0] * 2.0)
                cy = py - 0.5
                pts.append((cx, cy))
            cols.append(hsv_rgb(p.hue) if p.hue is not None
                        else TONE_COL)
            bands.append(float(p.band))

        n = min(len(bands), NPENS)
        need = TP - len(pts)
        if need > 0:
            pts.extend([(0.0, 0.0)] * need)
        if len(cols) < NPENS:
            cols.extend([(0.0, 0.0, 0.0)] * (NPENS - len(cols)))
        if len(bands) < NPENS:
            bands.extend([0.0] * (NPENS - len(bands)))
        self._set(prog, "u_tail_pts", tuple(pts))
        self._set(prog, "u_col", tuple(cols))
        self._set(prog, "u_pen_band", tuple(bands))
        self._set(prog, "u_pen_n", n)