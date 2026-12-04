# dazzle user scene: SOLITAIRE 2 v6 — THE three principles:
#   1. Gravity floor bounces (true ballistics, elastic floor + wall
#      bounces, impact splashes).
#   2. Solid rectangles, exact 2.5 : 3.5, uniform colors.
#   3. Ghosting after-effect: cards paint the persistent buffer;
#      trail persistence on E (short -> INFINITE).
#
#   Q MODE     — GAME / DRIFT / WALL
#                GAME : klondike layout; deck cards hop & hue-cycle
#                       with the music; pops launch win-screen bounces
#                DRIFT: smooth gliding cards + gentle collisions
#                WALL : every card forms a strict full-screen grid;
#                       each ROW is a filter level with its own color.
#                       Cards periodically pop from the wall, bounce
#                       win-screen style, exit the screen, and their
#                       spot regenerates after a few seconds.
#   W PALETTE  — action: cycle filter-level palettes
#                PASTEL / VIVID / JEWELS / GREYS / RAINBOW
#                (each bundles its own saturation/intensity)
#   E TRAILS   — FADE2S / FADE4S / LONG / VERYLONG / INFINITE
#   R RATE     — launch cadence SLOW..VOLLEY (GAME & WALL)
#   T ENERGY   — launch energy SOFT / NORMAL / HARD / VIOLENT
#   Y MUSIC    — OFF / SPAWN / BOUNCE / BOTH
#                SPAWN : loud music rains cards from the wall
#                BOUNCE: loud music makes bounces springier
import math
import random

import numpy as np
import pyglet
from pyglet.window import key as K

from dazzle.scenes.base import Scene, COMMON_GLSL, INTERACT_UNIFORMS

# ---------------- tuning dials ----------------
N_CARDS = 96

# principle 1: ballistics
GRAVITY = 1.30
BOUNCE_REST = 0.94
WALL_REST = 1.0           # full speed retention at walls
POP_VY = (0.9, 1.6)
POP_VX = (0.25, 0.85)
POP_EVERY = 0.30
CURVE_GAIN = 0.0
SEATED_HOP = 0.035
SEATED_GRAV = 0.9
IMPACT_SPLASH = 0.35
EXIT_MARGIN = 1.35        # offscreen -> wall spot waits, regenerates

FLOOR_Y = -0.46
CEIL_Y = 0.52
WALL_X = 0.96
SIM_STEP = 1.0 / 60.0
COLLIDE_R = 0.052
COLLIDE_ELAST = 0.80

# principle 2: card geometry — EXACT 2.5 : 3.5 (scaled +20%)
CARD_W = 0.060
CARD_H = 0.084

# principle 3: ghosts (feedback persistence)
DECAYS = [0.990, 0.9960, 0.9985, 0.99955, 1.0]
TRAIL_NAMES = ["FADE2S", "FADE4S", "LONG", "VERYLONG", "INFINITE"]

# WALL mode
WALL_COLS = 14            # cells sized to card width -> no gaps
WALL_ROWS = 9             # full-field coverage, no visible felt
WALL_REGEN_S = 3.0
POP_EVERY = 0.20          # faster default wall spawns
ENERGY_MULT = [0.55, 1.0, 1.55, 2.2]   # T energy presets
MUSIC_SPAWN = 1.1         # Y spawn acceleration with loudness
MUSIC_REST = 0.045        # Y springier bounces with loudness

# klondike layout (GAME) — real Klondike: deck stack top-left,
# 4 foundations top-right, 7 growing tableau piles along the bottom
TAB_X0 = -0.78              # leftmost of 7 columns, full spread
TAB_DX = 0.235
TAB_TOP = -0.30             # tableau row sits along the bottom
TAB_DY = 0.022              # fan offset per card in a column
STOCK_POS = (-0.85, 0.36)   # deck: single stack top-left
FOUND_X0 = 0.38
FOUND_DX = 0.145
TOP_ROW_Y = 0.36
GAME_DROP = 0.0

# W palettes: (name, row hues or None=rainbow, saturation, value)
WALL_PALETTES = [
    ("PASTEL",  [0.08, 0.14, 0.45, 0.55, 0.62, 0.92], 0.35, 0.92),
    ("VIVID",   [0.00, 0.13, 0.32, 0.52, 0.70, 0.86], 0.95, 0.95),
    ("JEWELS",  [0.55, 0.63, 0.75, 0.83, 0.92, 0.45], 0.70, 0.80),
    ("GREYS",   [0.0, 0.0, 0.0, 0.0, 0.0, 0.0],       0.05, 0.90),
    ("RAINBOW", None,                                  0.80, 0.95),
]
FELT_RGB = (0.06, 0.36, 0.16)

OPTS = [
    {"name": "MODE",                       # Q
     "labels": ["GAME", "DRIFT", "WALL"],
     "values": [0.0, 1.0, 2.0]},
    {"name": "PALETTE",                    # W action cycles
     "labels": ["-", "PASTEL", "VIVID", "JEWELS", "GREYS",
                "RAINBOW"],
     "values": [0.0, 1.0, 2.0, 3.0, 4.0]},
    {"name": "TRAILS",                     # E
     "labels": TRAIL_NAMES,
     "values": [0.0, 1.0, 2.0, 3.0, 4.0]},
    {"name": "RATE",                       # R
     "labels": ["SLOW", "STEADY", "RAPID", "MAXIMUM", "VOLLEY"],
     "values": [1.2, 0.55, 0.30, 0.12, 0.0]},
    {"name": "ENERGY",                     # T
     "labels": ["SOFT", "NORMAL", "HARD", "VIOLENT"],
     "values": [0.0, 1.0, 2.0, 3.0]},
    {"name": "MUSIC",                      # Y
     "labels": ["OFF", "SPAWN", "BOUNCE", "BOTH"],
     "values": [0.0, 1.0, 2.0, 3.0]},
]

ACTIONS = {K.W: "action_palette"}

_GLSL_DEFS = """
#define N_CARDS        %d
#define CARD_W          %.4f
#define CARD_H          %.4f
#define IMPACT_SPLASH   %.4f
""" % (N_CARDS, CARD_W, CARD_H, IMPACT_SPLASH)

FRAG_SRC = """
#version 330
""" + _GLSL_DEFS + INTERACT_UNIFORMS + """
uniform float u_aspect;
uniform float u_mode;      // 0 game 1 drift 2 wall
uniform float u_decay;
uniform vec4  u_card[N_CARDS];   // xy pos, z = 1 face-on, w unused
uniform vec4  u_col[N_CARDS];    // current card color
uniform vec4  u_splash[16];      // xy, age, size
uniform vec4  u_scol[16];
uniform vec3  u_felt;
uniform int   u_ncard;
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

    // ---------- backdrop: flat felt ----------
    vec3 bg = u_felt;
    bg *= 1.0 + 0.10 * bp;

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
        vec2 d = p - c;
        float m = rectMask(d, CARD_W, CARD_H);
        if (m <= 0.0) continue;
        float edge = smoothstep(0.78, 0.95,
                                max(abs(d.x / CARD_W),
                                    abs(d.y / CARD_H)));
        vec3 face = u_col[i].rgb * m * (1.0 - 0.30 * edge);
        paint = max(paint, face);
    }

    // trails = the cards painted into the feedback buffer
    vec3 col = acc + paint + splash;
    col = col / (1.0 + 0.45 * max(max(col.r, col.g), col.b));
    frag = vec4(min(col, vec3(1.0)), 1.0);
}
"""


class _Card:
    __slots__ = ("x", "y", "vx", "vy", "live", "seated", "home_x",
                 "home_y", "flying", "bounces", "color", "hop_y",
                 "hop_v", "hue", "level", "regen")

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
        self.color = (1.0, 1.0, 1.0)
        self.hop_y = 0.0
        self.hop_v = 0.0
        self.hue = 0.0
        self.level = 0
        self.regen = 0.0


def _hsv_rgb(h, s, v):
    i = int(h * 6.0) % 6
    f = h * 6.0 - int(h * 6.0)
    p = v * (1.0 - s)
    q = v * (1.0 - s + s * f)
    t = v * (1.0 - s + s * (1.0 - f))
    return [(v, t, p), (q, v, p), (p, v, t),
            (p, q, v), (t, p, v), (v, p, q)][i]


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
        self.pal_id = 1                     # start on VIVID
        self.aspect = 16.0 / 9.0
        self.sim_acc = 0.0
        self.cards = [_Card() for _ in range(N_CARDS)]
        self.pop_clock = 0.0
        self._last_groups = [0.2] * 5
        self._last_beat = 0.0
        self._tsel_cache = 3
        self._yen = 0
        self._ten = 1
        self.splashes = []                  # [x, y, age, size, color]
        self._cardb = np.zeros((N_CARDS, 4), dtype="f4")
        self._colb = np.zeros((N_CARDS, 4), dtype="f4")
        self._spb = np.zeros((16, 4), dtype="f4")
        self._scolb = np.zeros((16, 4), dtype="f4")

    def action_palette(self, app):
        self.pal_id = (self.pal_id + 1) % len(WALL_PALETTES)
        self._recolor_all()

    def action_slot_label(self, slot):
        if slot == 1:
            return "PALETTE: %s" % WALL_PALETTES[self.pal_id][0]
        return "-"

    # ---------------- colors ----------------
    def _level_color(self, level, energy=0.0):
        name, hues, sat, val = WALL_PALETTES[self.pal_id]
        if hues is None:                      # RAINBOW: hue by level
            h = (level / 8.0) % 1.0
        else:
            h = hues[level % len(hues)]
        v = min(val + 0.1 * energy, 1.0)
        return _hsv_rgb(h % 1.0, sat, v)

    def _recolor_all(self):
        for c in self.cards:
            if c.seated or not c.flying:
                c.color = self._level_color(
                    c.level, self._last_groups[0])

    # ---------------- klondike layout (GAME) ----------------
    def _game_layout(self, c, i):
        """Real Klondike: deck (28 stacked, single spot, top-left),
        4 foundations top-right, tableau columns GROW 1..7 along
        the bottom row (28 cards distributed)."""
        sx, sy = STOCK_POS
        if i < 28:
            # deck: all at one spot, tiny depth offsets for a stack
            k = i % 4
            c.home_x = sx + k * 0.002
            c.home_y = sy - k * 0.002
        elif i < 32:
            fi = i - 28
            c.home_x = FOUND_X0 + fi * FOUND_DX
            c.home_y = TOP_ROW_Y
        else:
            # tableau: piles of 1,2,3,...,7 cards across 7 columns
            k = i - 32
            # distribute: assign to the column with fewest cards
            # (deterministic: 28 cards = each column gets 4, so
            # arrange 7 piles of 4 but visually increasing depth
            # by column => use pile-major fill with pyramid look)
            pile = k % 7
            depth = k // 7          # 0..3
            c.home_x = TAB_X0 + pile * TAB_DX
            c.home_y = TAB_TOP - depth * TAB_DY
        c.x = c.home_x
        c.y = c.home_y
        c.seated = True
        c.flying = False

    # ---------------- wall layout ----------------
    def _wall_layout(self, c, i):
        col = i % WALL_COLS
        row = i // WALL_COLS
        c.level = row % 6
        span_x = 1.92 * self.aspect     # overscan beyond the edges
        span_y = 1.10                   # so no felt shows through
        cw = span_x / WALL_COLS
        ch = span_y / WALL_ROWS
        c.home_x = -span_x / 2.0 + (col + 0.5) * cw
        c.home_y = span_y / 2.0 - (row + 0.5) * ch
        c.x = c.home_x
        c.y = c.home_y
        c.seated = True
        c.flying = False
        c.regen = 0.0
        c.color = self._level_color(c.level)

    def _mode_reset(self, mode, now):
        for c in self.cards:
            c.seated = False
            c.flying = False
            c.bounces = 0
            c.hop_y = 0.0
            c.hop_v = 0.0
            c.hue = random.random()
            c.regen = 0.0
            c.live = True
        self.splashes = []
        if mode == 0:
            for i, c in enumerate(self.cards):
                self._game_layout(c, i)
        elif mode == 2:
            for i, c in enumerate(self.cards):
                self._wall_layout(c, i)
        else:
            for c in self.cards:
                ang = random.uniform(0, 6.2831853)
                spd = 0.35 * random.uniform(0.4, 1.6)
                c.x = random.uniform(-WALL_X, WALL_X)
                c.y = random.uniform(FLOOR_Y, CEIL_Y * 0.8)
                c.vx = math.cos(ang) * spd
                c.vy = math.sin(ang) * spd * 0.6
                c.color = self._level_color(random.randrange(6))

    # ---------------- pops & ballistics ----------------
    def _launch(self, c, energy):
        c.flying = True
        c.seated = False
        c.bounces = 0
        c.vy = random.uniform(*POP_VY) * energy
        c.vx = random.choice([-1.0, 1.0]) \
            * random.uniform(*POP_VX) * energy
        # flight color = its filter-level color (kept solid)

    def _pop_card(self, energy):
        seated = [c for c in self.cards
                  if c.live and c.seated and not c.flying]
        if not seated:
            return
        self._launch(random.choice(seated), energy)

    def _splash(self, c):
        if len(self.splashes) < 16:
            self.splashes.append([c.x, FLOOR_Y + 0.01, 0.0,
                                  min(0.5 + abs(c.vy) * 0.5, 1.5),
                                  c.color])

    def _step(self, now, dt, mode, bass):
        aspect = WALL_X * self.aspect
        # Y music-driven bounce springiness
        rest = BOUNCE_REST
        if self._yen in (2, 3):
            rest = min(BOUNCE_REST + MUSIC_REST * bass * 3.0, 0.995)
        for c in self.cards:
            if not c.live:
                # wall spot waiting to regenerate
                if mode == 2 and c.regen > 0.0:
                    c.regen -= dt
                    if c.regen <= 0.0:
                        c.live = True
                        c.x = c.home_x
                        c.y = c.home_y
                        c.seated = True
                continue
            if c.flying:
                # principle 1: true ballistics
                c.vy -= GRAVITY * dt
                c.x += c.vx * dt
                c.y += c.vy * dt
                if c.y < FLOOR_Y:
                    c.y = FLOOR_Y
                    c.vy = abs(c.vy) * rest
                    c.bounces += 1
                    self._splash(c)
                if c.y > CEIL_Y:
                    c.y = CEIL_Y
                    c.vy = -abs(c.vy)
                if abs(c.x) > aspect * EXIT_MARGIN:
                    # exited the screen
                    if mode == 2:
                        # wall spot regenerates after a pause
                        c.live = False
                        c.flying = False
                        c.regen = WALL_REGEN_S
                    else:
                        # game/drift: re-seat into its pile slot
                        c.x = c.home_x
                        c.y = c.home_y
                        c.flying = False
                        c.seated = True
                continue
            if mode == 0 and c.seated:
                bassL = self._last_groups[0]
                beat = self._last_beat
                hop_target = (bassL + beat) * SEATED_HOP
                if c.hop_v == 0.0 and hop_target > c.hop_y:
                    c.hop_v = hop_target * 6.0
                if c.hop_v != 0.0 or c.hop_y > 0.0:
                    c.hop_v -= SEATED_GRAV * dt
                    c.hop_y += c.hop_v * dt
                    if c.hop_y < 0.0:
                        c.hop_y = 0.0
                        c.hop_v = 0.0
                c.y = c.home_y + c.hop_y
                energy = bassL + beat * 0.5
                c.hue = (c.hue + dt * (0.03 + 0.25 * energy)) % 1.0
                c.color = _hsv_rgb(c.hue, 0.55,
                                   0.75 + 0.25 * energy)
            elif mode == 1:
                # DRIFT: smooth glide + wall wrap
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
        self._last_groups = groups
        try:
            self._last_beat = app.last_beat
        except Exception:
            self._last_beat = 0.0
        bass = groups[0]
        self._tsel_cache = int(round(app.mode_value(2))) % 5
        rate = app.mode_value(3)              # R launch interval
        self._ten = int(round(app.mode_value(4))) % 4
        self._yen = int(round(app.mode_value(5))) % 4
        energy = ENERGY_MULT[self._ten]

        if mode in (0, 2):
            self.pop_clock += dt
            # Y music-driven spawning
            eff_rate = rate
            if mode == 2:
                eff_rate *= 0.5        # wall pops come faster
            if rate > 0.001 and self._yen in (1, 3):
                eff_rate = rate / (1.0 + MUSIC_SPAWN * bass)
            if mode == 0 and not any(c.flying for c in self.cards):
                self._pop_card(energy)        # blank-guard
            if eff_rate <= 0.001:
                if self.pop_clock >= 6.0:
                    self.pop_clock = 0.0
                    for c in self.cards:
                        if c.live and c.seated:
                            self._launch(c, energy)
            else:
                while self.pop_clock >= eff_rate:
                    self.pop_clock -= eff_rate
                    self._pop_card(energy)

        self.sim_acc += dt
        while self.sim_acc >= SIM_STEP:
            self.sim_acc -= SIM_STEP
            self._step(now, SIM_STEP, mode, bass)

        smax = len(self.splashes)
        i = 0
        while i < smax:
            self.splashes[i][2] += dt / 0.5
            if self.splashes[i][2] >= 1.0:
                self.splashes.pop(i)
                smax -= 1
            else:
                i += 1

    # ---------------- uniforms ----------------
    def bind_uniforms(self, prog, app, vals, data, now):
        super().bind_uniforms(prog, app, vals, data, now)
        app.ping.color_attachments[0].use(0)
        self._set(prog, "u_prev", 0)

        tsel = int(round(app.mode_value(2))) % 5      # E trails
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
