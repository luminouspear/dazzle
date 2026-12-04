# dazzle user scene: SOLITAIRE 2 v5 — THE three principles:
#   1. Gravity floor bounces (true ballistics: cards accelerate
#      downhill, decelerate rising, crisp elastic floor hits, wall
#      bounces keep them on screen, splash on every landing).
#   2. Solid rectangles, exact 2.5 : 3.5 ratio, single uniform color.
#   3. Ghosting after-effect: the card's exact rectangle silhouette
#      stamped along its path at distinct intervals; ghosts recolor
#      with each bounce; T controls ghost persistence from a quick
#      ~2s fade up to INFINITE (never-fading accumulation).
#
# Extras from the interview:
#   - Launch from the klondike piles (game layout is the launcher);
#     maximum number of cards airborne at once.
#   - Card color changes on every floor bounce (card AND its fresh
#     ghost stamps recolor together).
#   - Trajectories curve with the music: mids bend paths, calm =
#     clean arcs.
#   - W selects the uniform card color scheme.
#
#   Q MODE     — GAME / DRIFT / BUILDER
#   W COLOR    — IVORY / RED / BLUE / GREEN / RAINBOW-SPIN
#   E FLOOR    — FINE / MID / COARSE / OFF (perspective grid)
#   R WASH     — OFF / DIM / MID / LOUD (bass color wash)
#   T GHOSTS   — FADE2S / FADE4S / LONG / VERYLONG / INFINITE
#   Y SPIN     — NONE / SLOW / FAST (face-on flips in flight)
import math
import random

import numpy as np
import pyglet
from pyglet.window import key as K

from dazzle.scenes.base import Scene, COMMON_GLSL, INTERACT_UNIFORMS

# ---------------- tuning dials ----------------
N_CARDS = 96
N_GHOSTS = 40            # ghost stamps per frame (global pool)
GHOST_EVERY = 0.14       # seconds between stamps (distinct spacing)

# principle 1: ballistics
GRAVITY = 1.30
BOUNCE_REST = 0.94
WALL_REST = 0.92
POP_EVERY = 0.30         # rapid pops -> maximum airborne count
POP_VY = (0.9, 1.6)
POP_VX = (0.25, 0.85)
CURVE_GAIN = 0.0         # pure parabolas (set 0.3 for gentle sway)
SEATED_HOP = 0.035       # deck-card hop height from bass/beat
SEATED_GRAV = 0.9        # hop gravity (snappy little jumps)
IMPACT_SPLASH = 0.35     # splash ring size on landing

FLOOR_Y = -0.46
CEIL_Y = 0.52
WALL_X = 0.96
SIM_STEP = 1.0 / 60.0
COLLIDE_R = 0.052
COLLIDE_ELAST = 0.80

# principle 2: card geometry — EXACT 2.5 : 3.5
CARD_W = 0.050
CARD_H = 0.070

# principle 3: ghosts
DECAYS = [0.990, 0.9960, 0.9985, 0.99955, 1.0]
GHOST_NAMES = ["FADE2S", "FADE4S", "LONG", "VERYLONG", "INFINITE"]

# klondike layout
TAB_X0 = -0.60
TAB_DX = 0.175
TAB_TOP = -0.02
TAB_DY = 0.030
STOCK_POS = (-0.80, 0.34)
WASTE_POS = (-0.62, 0.34)
FOUND_X0 = 0.28
FOUND_DX = 0.105
TOP_ROW_Y = 0.34
GAME_DROP = -0.10

SPINS = [0.0, 0.12, 0.30]

# uniform color schemes (front rgb, ghost-shift step in hue)
COLOR_SCHEMES = [
    ("IVORY",  (0.96, 0.94, 0.88), 0.0),
    ("RED",    (0.92, 0.16, 0.16), 0.0),
    ("BLUE",   (0.16, 0.30, 0.92), 0.0),
    ("GREEN",  (0.16, 0.85, 0.35), 0.0),
    ("RAINBOW", (1.0, 1.0, 1.0),  1.0),
]
SCHEME_NAMES = [s[0] for s in COLOR_SCHEMES]

FLOORS = [0.9, 0.55, 0.3, 0.0]
WASHES = [0.0, 0.35, 0.7, 1.2]

OPTS = [
    {"name": "MODE",                       # Q
     "labels": ["GAME", "DRIFT", "BUILDER"],
     "values": [0.0, 1.0, 2.0]},
    {"name": "COLOR",                      # W action cycles
     "labels": ["-"] + SCHEME_NAMES,
     "values": [0.0, 1.0, 2.0, 3.0, 4.0]},
    {"name": "TRAILS",                     # E
     "labels": GHOST_NAMES,
     "values": [0.0, 1.0, 2.0, 3.0, 4.0]},
    {"name": "LAUNCH RATE",                # R
     "labels": ["SLOW", "STEADY", "RAPID", "MAXIMUM", "VOLLEY"],
     "values": [1.2, 0.55, 0.30, 0.12, 0.0]},
    {"name": "-", "labels": ["-"], "values": [0.0]},   # T spare
    {"name": "-", "labels": ["-"], "values": [0.0]},   # Y spare
]

ACTIONS = {K.W: "action_color"}

_GLSL_DEFS = """
#define N_CARDS        %d
#define N_GHOSTS        %d
#define CARD_W          %.4f
#define CARD_H          %.4f
#define IMPACT_SPLASH   %.4f
""" % (N_CARDS, N_GHOSTS, CARD_W, CARD_H, IMPACT_SPLASH)

# classic felt table color (deep green), music-pulsed slightly
FELT_RGB = (0.06, 0.36, 0.16)

FRAG_SRC = """
#version 330
""" + _GLSL_DEFS + INTERACT_UNIFORMS + """
uniform float u_aspect;
uniform float u_mode;      // 0 game 1 drift 2 builder
uniform float u_decay;
uniform vec4  u_card[N_CARDS];   // xy pos, z = cos(spin), w = unused
uniform vec4  u_col[N_CARDS];    // current card color
uniform vec4  u_splash[16];      // xy, age, size
uniform vec4  u_scol[16];
uniform vec3  u_felt;
uniform int   u_ncard;
uniform int   u_nghost;
uniform int   u_nsplash;
uniform sampler2D u_prev;
in  vec2 v_uv;
out vec4 frag;
""" + COMMON_GLSL + """

// principle 2: solid rectangle mask, exact 2.5:3.5
float rectMask(vec2 d, float cfx, float cfy) {
    vec2 hd = vec2(abs(d.x) / cfx, abs(d.y) / cfy);
    vec2 ex = max(hd - 1.0, 0.0);
    return 1.0 - smoothstep(0.0, 0.008, length(ex));
}

void main() {
    vec2 p = v_uv - 0.5;
    p.x *= u_aspect;
    float bp = pow(u_beat, 1.5);

    vec3 acc = max(texture(u_prev, v_uv), vec4(0.0)).rgb
             * u_decay;

    // ---------- backdrop: flat felt (classic solitaire table) ------
    vec3 bg = u_felt;
    bg *= 1.0 + 0.10 * bp;

    // ---------- principle 3: ghost stamps (disabled; the feedback
    // buffer handles the smear directly from card painting) ----------

    // ---------- impact splashes ----------
    vec3 splash = vec3(0.0);
    for (int s = 0; s < 16; s++) {
        if (s >= u_nsplash) break;
        vec4 sp = u_splash[s];
        float rad = 0.02 + sp.z * sp.w * IMPACT_SPLASH;
        float ring = exp(-abs(length(p - sp.xy) - rad) * 55.0)
                   * (1.0 - sp.z);
        splash += ring * u_scol[s].rgb;
    }

    // ---------- principle 2: solid cards ----------
    vec3 paint = vec3(0.0);
    for (int i = 0; i < N_CARDS; i++) {
        if (i >= u_ncard) break;
        vec2 c = u_card[i].xy;
        if (abs(p.x - c.x) > CARD_W * 2.2
                || abs(p.y - c.y) > CARD_H * 2.2) continue;
        float sq = max(abs(u_card[i].z), 0.10);
        vec2 d = p - c;
        float m = rectMask(d, CARD_W * sq, CARD_H);
        if (m <= 0.0) continue;
        // thin darker border so the solid reads as a card
        float edge = smoothstep(0.78, 0.95,
                                max(abs(d.x / (CARD_W * sq)),
                                    abs(d.y / CARD_H)));
        vec3 face = u_col[i].rgb * m * (1.0 - 0.30 * edge);
        paint = max(paint, face);
    }

    // trails = the cards themselves, painted into the feedback
    // buffer every frame (the classic smear). Ghost stamps gone.
    vec3 col = acc + paint + splash;
    col = col / (1.0 + 0.45 * max(max(col.r, col.g), col.b));
    frag = vec4(min(col, vec3(1.0)), 1.0);
}
"""


class _Card:
    __slots__ = ("x", "y", "vx", "vy", "live", "seated", "home_x",
                 "home_y", "flying", "bounces", "ghost_acc",
                 "color", "splash_clock", "hop_y", "hop_v", "hue",
                 "slot")

    def __init__(self):
        self.live = False
        self.x = 0.0
        self.y = 0.0
        self.vx = 0.0
        self.vy = 0.0
        self.seated = False
        self.home_x = 0.0
        self.home_y = 0.0
        self.flying = False
        self.bounces = 0
        self.ghost_acc = 0.0
        self.color = (1.0, 1.0, 1.0)
        self.splash_clock = 0.0
        self.hop_y = 0.0
        self.hop_v = 0.0
        self.hue = 0.0
        self.slot = None


def _hsv_rgb(h, s, v):
    i = int(h * 6.0) % 6
    f = h * 6.0 - int(h * 6.0)
    p = v * (1.0 - s)
    q = v * (1.0 - s + s * f)
    t = v * (1.0 - s + s * (1.0 - f))
    return [(v, t, p), (q, v, p), (p, v, t),
            (p, q, v), (t, p, v), (v, p, q)][i]


def _rgb_hue(rgb):
    r, g, b = rgb
    mx, mn = max(r, g, b), min(r, g, b)
    d = mx - mn
    if d < 1e-5:
        return 0.0
    if mx == r:
        h = ((g - b) / d) % 6.0
    elif mx == g:
        h = (b - r) / d + 2.0
    else:
        h = (r - g) / d + 4.0
    return (h / 6.0) % 1.0


class Solitaire2Scene(Scene):
    scene_id = "solitaire2"
    display_name = "Solitaire 2"
    default_params = (1.0, 0.15, 0.5, 1.0)
    needs_feedback = True
    OPTS = OPTS
    ACTIONS = ACTIONS
    interactive = True
    FRAG_SRC = FRAG_SRC

    def __init__(self):
        super().__init__()
        self.scheme_id = 0
        self.aspect = 16.0 / 9.0
        self.sim_acc = 0.0
        self.cards = [_Card() for _ in range(N_CARDS)]
        self.tower_slots = []
        self.pop_clock = 0.0
        self._last_groups = [0.2] * 5
        self._last_beat = 0.0
        self.ghosts = []          # retired (kept for safety)
        self.splashes = []        # [x, y, age, size, color]
        self._cardb = np.zeros((N_CARDS, 4), dtype="f4")
        self._colb = np.zeros((N_CARDS, 4), dtype="f4")
        self._ghb = np.zeros((N_GHOSTS, 4), dtype="f4")
        self._gcolb = np.zeros((N_GHOSTS, 4), dtype="f4")
        self._spb = np.zeros((16, 4), dtype="f4")
        self._scolb = np.zeros((16, 4), dtype="f4")

    def action_color(self, app):
        self.scheme_id = (self.scheme_id + 1) % len(SCHEME_NAMES)

    def action_slot_label(self, slot):
        if slot == 1:
            return "COLOR: %s" % SCHEME_NAMES[self.scheme_id]
        return "-"

    # ---------------- klondike layout ----------------
    def _game_layout(self, c, i):
        cx, cy = 0.0, GAME_DROP
        sx, sy = STOCK_POS
        wx, wy = WASTE_POS
        if i < 7 * 4:
            pile = i % 7
            depth = i // 7
            c.home_x = cx + TAB_X0 + pile * TAB_DX
            c.home_y = cy + TAB_TOP - depth * TAB_DY
        elif i < 7 * 4 + 24:
            k = i - 28
            c.home_x = sx + (k % 6) * 0.012
            c.home_y = sy - (k // 6) * 0.012
        elif i < 7 * 4 + 24 + 4:
            fi = i - 52
            c.home_x = FOUND_X0 + fi * FOUND_DX
            c.home_y = TOP_ROW_Y + GAME_DROP
        elif i < 7 * 4 + 24 + 4 + 4:
            wi = i - 56
            c.home_x = wx + wi * 0.012
            c.home_y = wy + GAME_DROP
        else:
            k = i - 60
            c.home_x = sx - 0.03 - (k % 2) * 0.012
            c.home_y = sy - (k // 2) * 0.012
        c.x = c.home_x
        c.y = c.home_y
        c.seated = True
        c.flying = False

    def _mode_reset(self, mode, now):
        base = COLOR_SCHEMES[self.scheme_id][1]
        for c in self.cards:
            c.color = base
            c.seated = False
            c.flying = False
            c.bounces = 0
            c.ghost_acc = 0.0
            c.live = True
        self.ghosts = []
        self.splashes = []
        if mode == 0:
            for i, c in enumerate(self.cards):
                self._game_layout(c, i)
        if mode == 2:
            self.tower_slots = []
            self._pending_seats = []
            for i, c in enumerate(self.cards):
                c.x = -1.1 + (i % 24) * 0.09   # visible staging line
                c.y = CEIL_Y - 0.02
                c.vx = 0.0
                c.vy = 0.0
                c.seated = False
                c.flying = False
                c.slot = None
        else:
            for c in self.cards:
                ang = random.uniform(0, 6.2831853)
                spd = 0.35 * random.uniform(0.4, 1.6)
                c.x = random.uniform(-WALL_X, WALL_X)
                c.y = random.uniform(FLOOR_Y, CEIL_Y * 0.8)
                c.vx = math.cos(ang) * spd
                c.vy = math.sin(ang) * spd * 0.6

    # ---------------- pops & ballistics ----------------
    def _pop_card(self, now):
        seated = [c for c in self.cards
                  if c.live and c.seated and not c.flying]
        if not seated:
            return
        c = random.choice(seated)
        c.flying = True
        c.seated = False
        c.bounces = 0
        c.vy = random.uniform(*POP_VY)
        c.vx = random.choice([-1.0, 1.0]) * random.uniform(*POP_VX)
        c.ghost_acc = 0.0
        # color freezes at pop: stop the seated hue cycling
        c.hop_v = 0.0
        c.hop_y = 0.0

    def _bounce_color(self, c):
        """Principle extra: card AND ghost recolor on each bounce."""
        name, base, rainbow = COLOR_SCHEMES[self.scheme_id]
        if rainbow > 0.0:
            h = (c.bounces * 0.13) % 1.0
            s = 0.8
            v = 0.95
            ii = int(h * 6.0) % 6
            f = h * 6.0 - int(h * 6.0)
            pv = v * (1.0 - s + s * f)
            q = v * (1.0 - s)
            t = v * (1.0 - s + s * (1.0 - f))
            c.color = [(v, t, q), (pv, v, q), (q, v, t),
                       (q, pv, v), (t, q, v), (v, q, pv)][ii]
        else:
            # fixed scheme: nudge brightness per bounce
            k = 1.0 - 0.06 * (c.bounces % 5)
            c.color = (base[0] * k, base[1] * k, base[2] * k)

    def _splash(self, c):
        if len(self.splashes) < 16:
            self.splashes.append([c.x, FLOOR_Y + 0.01, 0.0,
                                  min(0.5 + abs(c.vy) * 0.5, 1.5),
                                  c.color])

    def _step(self, now, dt, mode, mids):
        aspect = WALL_X * self.aspect
        for c in self.cards:
            if not c.live:
                continue
            if mode == 2 and c.seated and not c.flying:
                continue
            if c.flying:
                # principle 1: true ballistics
                c.vy -= GRAVITY * dt
                # music-driven curvature: mids bend the path
                c.vx += CURVE_GAIN * mids * math.sin(now * 2.1
                                                     + c.bounces) * dt
                c.x += c.vx * dt
                c.y += c.vy * dt
                if c.y < FLOOR_Y:
                    c.y = FLOOR_Y
                    c.vy = abs(c.vy) * BOUNCE_REST
                    c.bounces += 1
                    self._splash(c)
                if c.y > CEIL_Y:
                    c.y = CEIL_Y
                    c.vy = -abs(c.vy) * WALL_REST
                if abs(c.x) > aspect:
                    # wall bounces keep cards on screen; full speed
                    # retention so cards never settle into one spot
                    c.x = max(-aspect, min(aspect, c.x))
                    c.vx = -c.vx
                # ghost pool retired: feedback buffer IS the smear
                continue
            if mode == 0 and c.seated:
                # deck cards: music hop + hue cycling
                bass = self._last_groups[0]
                beat = self._last_beat
                hop_target = (bass + beat) * SEATED_HOP
                if c.hop_v == 0.0 and hop_target > c.hop_y:
                    c.hop_v = hop_target * 6.0
                if c.hop_v != 0.0 or c.hop_y > 0.0:
                    c.hop_v -= SEATED_GRAV * dt
                    c.hop_y += c.hop_v * dt
                    if c.hop_y < 0.0:
                        c.hop_y = 0.0
                        c.hop_v = 0.0
                c.y = c.home_y + c.hop_y
                energy = bass + beat * 0.5
                c.hue = (c.hue + dt * (0.03 + 0.25 * energy)) % 1.0
                c.color = _hsv_rgb(c.hue, 0.55,
                                   0.75 + 0.25 * energy)
            elif mode == 1:
                # DRIFT: smooth glide + wall wrap, ghosting too
                c.x += c.vx * dt
                c.y += c.vy * dt
                if c.x > aspect:
                    c.x = -aspect
                elif c.x < -aspect:
                    c.x = aspect
                if c.y > CEIL_Y:
                    c.y = CEIL_Y
                    c.vy = -abs(c.vy)
                elif c.y < FLOOR_Y:
                    c.y = FLOOR_Y
                    c.vy = abs(c.vy)

        # gentle collisions (drift & flying only)
        live_ids = [i for i in range(len(self.cards))
                    if self.cards[i].live
                    and (self.cards[i].flying or mode == 1)]
        for ai in range(len(live_ids)):
            a = self.cards[live_ids[ai]]
            for bi in range(ai + 1, len(live_ids)):
                b = self.cards[live_ids[bi]]
                dx = b.x - a.x
                dy = b.y - a.y
                d2 = dx * dx + dy * dy
                if d2 > COLLIDE_R * COLLIDE_R or d2 < 1e-9:
                    continue
                d = math.sqrt(d2)
                nx, ny = dx / d, dy / d
                ov = (COLLIDE_R - d) * 0.5
                a.x -= nx * ov; a.y -= ny * ov
                b.x += nx * ov; b.y += ny * ov
                avn = a.vx * nx + a.vy * ny
                bvn = b.vx * nx + b.vy * ny
                if avn - bvn >= 0.0:
                    continue
                rel = bvn - avn
                k = (1.0 + COLLIDE_ELAST) * 0.5
                a.vx += nx * rel * k
                a.vy += ny * rel * k
                b.vx -= nx * rel * k
                b.vy -= ny * rel * k

    # ---------------- builder helpers ----------------
    def _free_slot(self):
        used = len(self.tower_slots)
        if used >= 56:
            return None
        lay = min(used // 14, 3)
        slot = (used % 14, lay)
        self.tower_slots.append(slot)
        return slot

    def _builder_seek(self, now, dt):
        # assign each card a slot exactly once
        for c in self.cards:
            if c.live and c.slot is None:
                c.slot = self._free_slot()
        for c in self.cards:
            if not c.live or c.seated or c.slot is None:
                continue
            col, lay = c.slot
            tx = col * 0.132 - 0.45
            ty = FLOOR_Y + 0.02 + lay * 0.052
            dx = tx - c.x
            dy = ty - c.y
            d = math.hypot(dx, dy)
            if d < 0.014:
                c.seated = True
                c.x = tx
                c.y = ty
                c.vx = c.vy = 0.0
            else:
                c.vx += dx * 2.2 * dt
                c.vy += dy * 2.2 * dt
                c.vx *= 0.94
                c.vy *= 0.94
                c.x += c.vx * dt
                c.y += c.vy * dt

    def _builder_collapse(self, now):
        if not self.tower_slots:
            return
        top = max(s[1] for s in self.tower_slots)
        freed = [s for s in self.tower_slots if s[1] == top][:3]
        for slot in freed:
            for c in self.cards:
                if c.slot in freed and c.seated:
                    c.seated = False
                    c.flying = True
                    c.bounces = 0
                    c.ghost_acc = 0.0
                    c.vx = random.uniform(-0.5, 0.5)
                    c.vy = random.uniform(0.1, 0.6)
                    c.slot = None
        for slot in freed:
            if slot in self.tower_slots:
                self.tower_slots.remove(slot)

    # ---------------- main update ----------------
    def update_cpu(self, app, vals, dt, now):
        try:
            w, h = app.size
            self.aspect = w / max(h, 1)
        except Exception:
            pass
        mode = int(round(app.mode_value(0))) % 3
        if mode != getattr(self, "_last_mode", -1):
            self._mode_reset(mode, now)
            self._last_mode = mode
        try:
            groups = list(vals["groups"])
        except Exception:
            groups = [0.2] * 5
        self._tsel_cache = int(round(app.mode_value(4))) % 5
        rate = app.mode_value(3)          # R launch interval
        mids = groups[2] + groups[3]
        self._last_groups = groups
        try:
            self._last_beat = app.last_beat
        except Exception:
            self._last_beat = 0.0

        if mode == 0:
            # launch stream; VOLLEY (0.0) fires everyone at once
            self.pop_clock += dt
            # blank-guard: never let the sky sit empty
            if not any(c.flying for c in self.cards):
                self._pop_card(now)
            if rate <= 0.001:
                if self.pop_clock >= 6.0:
                    self.pop_clock = 0.0
                    for c in self.cards:
                        if c.seated:
                            c.flying = True
                            c.seated = False
                            c.bounces = 0
                            c.vy = random.uniform(*POP_VY)
                            c.vx = (random.choice([-1.0, 1.0])
                                    * random.uniform(*POP_VX))
            else:
                while self.pop_clock >= rate:
                    self.pop_clock -= rate
                    self._pop_card(now)
        if mode == 2:
            self.slam_lock = max(0.0,
                                 getattr(self, "slam_lock", 0.0) - dt)
            if groups[0] > BASS_COLLAPSE and self.slam_lock <= 0.0:
                self._builder_collapse(now)
                self.slam_lock = SLAM_LOCK
            elif self.tower_slots and self.slam_lock <= 0.0 \
                    and random.random() < CASCADE_ODDS * dt:
                self._builder_collapse(now)
            self._builder_seek(now, dt)

        # ghost + splash aging
        gmax = len(self.ghosts)
        i = 0
        while i < gmax:
            self.ghosts[i][2] += dt / 2.0
            if self.ghosts[i][2] >= 1.0:
                self.ghosts.pop(i)
                gmax -= 1
            else:
                i += 1
        smax = len(self.splashes)
        i = 0
        while i < smax:
            self.splashes[i][2] += dt / 0.5
            if self.splashes[i][2] >= 1.0:
                self.splashes.pop(i)
                smax -= 1
            else:
                i += 1

        self.sim_acc += dt
        while self.sim_acc >= SIM_STEP:
            self.sim_acc -= SIM_STEP
            self._step(now, SIM_STEP, mode, mids)

    # ---------------- uniforms ----------------
    def bind_uniforms(self, prog, app, vals, data, now):
        super().bind_uniforms(prog, app, vals, data, now)
        app.ping.color_attachments[0].use(0)
        self._set(prog, "u_prev", 0)

        tsel = int(round(app.mode_value(2))) % 5      # E trails
        rate = app.mode_value(3)                      # R launch rate
        self._set(prog, "u_aspect", self.aspect)
        self._set(prog, "u_mode",
                  int(round(app.mode_value(0))) % 3)
        self._set(prog, "u_decay", DECAYS[tsel])
        self._set(prog, "u_felt", FELT_RGB)

        card = self._cardb
        col = self._colb
        sp = self._spb
        scol = self._scolb
        ncard = 0
        for c in self.cards:
            if not c.live or ncard >= N_CARDS:
                continue
            idx = ncard
            card[idx, 0] = c.x
            card[idx, 1] = c.y
            card[idx, 2] = 1.0          # face-on always
            card[idx, 3] = 0.0
            col[idx, 0] = c.color[0]
            col[idx, 1] = c.color[1]
            col[idx, 2] = c.color[2]
            col[idx, 3] = 1.0
            ncard += 1

        nsplash = 0
        for s in self.splashes[:16]:
            sp[nsplash, 0] = s[0]
            sp[nsplash, 1] = s[1]
            sp[nsplash, 2] = s[2]
            sp[nsplash, 3] = s[3]
            scol[nsplash, 0] = s[4][0]
            scol[nsplash, 1] = s[4][1]
            scol[nsplash, 2] = s[4][2]
            scol[nsplash, 3] = 1.0
            nsplash += 1

        self._set(prog, "u_ncard", ncard)
        self._set(prog, "u_nsplash", nsplash)
        try:
            prog["u_card"].value = card
            prog["u_col"].value = col
            prog["u_splash"].value = sp
            prog["u_scol"].value = scol
        except Exception:
            self._set(prog, "u_card",
                      tuple(tuple(card[i]) for i in range(N_CARDS)))
            self._set(prog, "u_col",
                      tuple(tuple(col[i]) for i in range(N_CARDS)))
            self._set(prog, "u_splash",
                      tuple(tuple(sp[i]) for i in range(16)))
            self._set(prog, "u_scol",
                      tuple(tuple(scol[i]) for i in range(16)))


# ghost rendering gate: FADE2S..INFINITE all render; a T of 0 is
# still FADE2S (rendered) — the mode row always renders ghosts, only
# persistence changes. Kept as a module-level table for the sim gate.
DECAY_ON = [True, True, True, True, True]
BASS_COLLAPSE = 0.72
CASCADE_ODDS = 0.25
SLAM_LOCK = 1.4
