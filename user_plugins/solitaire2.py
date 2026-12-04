# dazzle user scene: SOLITAIRE 2 v3 — Windows-solitaire win screen
# homage with a Klondike layout.
#
#   Q MODE     — GAME / DRIFT / BUILDER
#                GAME    : klondike layout, low and centered (stock,
#                          waste, 4 foundations, 7 fanned tableau
#                          columns). Cards constantly pop out of the
#                          piles and bounce along the floor
#                          solitaire-1 style, leaving colored
#                          afterimage trails. Many bounce at once.
#                DRIFT   : calm smooth floating + gentle collisions
#                BUILDER : 4-layer towers that bass collapses
#   W SKIN     — CYAN / MAGENTA / GOLD / MINT / MIX
#   E FLOOR    — FINE / MID / COARSE / OFF (perspective grid)
#   R WASH     — OFF / DIM / MID / LOUD (bass color wash)
#   T TRAILS   — NONE / SHORT / MEDIUM / LONG / INFINITE
#                (afterimage persistence; trails always draw on top)
#   Y SPIN     — flip rotation speed (SLOW / STEADY / FAST)
#
# CARDS: solid front color, contrasting solid back — no stripes.
# The trail color rotates in sync with each card's flip phase.
# MOTION: no random impulses — constant launch velocity + gravity +
# elastic bounces, exactly like the win screen.
import math
import random

import numpy as np
import pyglet
from pyglet.window import key as K

from dazzle.scenes.base import Scene, COMMON_GLSL, INTERACT_UNIFORMS

# ---------------- tuning dials ----------------
N_CARDS = 96
MAX_SEGS = 160

GRAVITY = 1.05
BOUNCE_REST = 0.97          # win-screen bounces barely decay
POP_EVERY = 0.55            # seconds between pops (many airborne)
POP_VY = (0.85, 1.45)
POP_VX = (0.20, 0.70)
EXIT_MARGIN = 1.40          # offscreen -> re-seat into its pile

CARD_W = 0.050
CARD_H = 0.075

# Klondike layout (aspect-corrected x units, centered, lowered)
TAB_X0 = -0.60              # leftmost tableau column
TAB_DX = 0.175              # column spacing (7 columns)
TAB_TOP = -0.02             # tableau top row
TAB_DY = 0.030              # fan offset per card in a column
STOCK_POS = (-0.80, 0.34)   # stock (aspect-corrected x)
WASTE_POS = (-0.62, 0.34)   # waste next to stock
FOUND_X0 = 0.28             # foundations row
FOUND_DX = 0.105
TOP_ROW_Y = 0.34
GAME_DROP = -0.10           # whole layout sits low

SPIN_SLOW = 0.08
SPIN_STEADY = 0.20
SPIN_FAST = 0.38
SPINS = [SPIN_SLOW, SPIN_STEADY, SPIN_FAST]

TRAIL_SAMPLE_S = 0.09
TRAIL_MAX = 14
DECAYS = [0.0, 0.965, 0.990, 0.9985, 1.0]   # NONE/SHORT/MED/LONG/INF
TRAIL_NAMES = ["NONE", "SHORT", "MEDIUM", "LONG", "INFINITE"]

COLLIDE_R = 0.052
COLLIDE_ELAST = 0.80
FLOOR_Y = -0.46
CEIL_Y = 0.52
WALL_X = 0.96
SIM_STEP = 1.0 / 60.0

TOWER_LAYERS = 4
GAP_X = 0.066
GAP_Y = 0.052
BASS_COLLAPSE = 0.72
CASCADE_ODDS = 0.25
SLAM_LOCK = 1.4

SKIMS = [("CYAN", 0.52), ("MAGENTA", 0.86), ("GOLD", 0.13),
         ("MINT", 0.38), ("MIX", -1.0)]
FLOORS = [0.9, 0.55, 0.3, 0.0]
WASHES = [0.0, 0.35, 0.7, 1.2]

OPTS = [
    {"name": "MODE",                       # Q
     "labels": ["GAME", "DRIFT", "BUILDER"],
     "values": [0.0, 1.0, 2.0]},
    {"name": "SKIN",                       # W action cycles
     "labels": ["-", "CYAN", "MAGENTA", "GOLD", "MINT", "MIX"],
     "values": [0.0, 0.52, 0.86, 0.13, 0.38, -1.0]},
    {"name": "FLOOR",                      # E
     "labels": ["FINE", "MID", "COARSE", "OFF"],
     "values": [0.9, 0.55, 0.3, 0.0]},
    {"name": "WASH",                       # R
     "labels": ["OFF", "DIM", "MID", "LOUD"],
     "values": [0.0, 0.35, 0.7, 1.2]},
    {"name": "TRAILS",                     # T
     "labels": TRAIL_NAMES,
     "values": [0.0, 1.0, 2.0, 3.0, 4.0]},
    {"name": "SPIN",                       # Y
     "labels": ["SLOW", "STEADY", "FAST"],
     "values": [0.0, 1.0, 2.0]},
]

ACTIONS = {K.W: "action_skin"}

_GLSL_DEFS = """
#define N_CARDS        %d
#define MAX_SEGS        %d
#define CARD_W          %.4f
#define CARD_H          %.4f
""" % (N_CARDS, MAX_SEGS, CARD_W, CARD_H)

FRAG_SRC = """
#version 330
""" + _GLSL_DEFS + INTERACT_UNIFORMS + """
uniform float u_aspect;
uniform float u_mode;      // 0 game 1 drift 2 builder
uniform float u_skin;
uniform float u_floor;
uniform float u_wash;
uniform float u_decay;
uniform vec4  u_card[N_CARDS];   // xy pos, z = flip cos, w = band
uniform vec4  u_col[N_CARDS];    // rgb front color
uniform vec4  u_back[N_CARDS];   // rgb back color
uniform vec4  u_segs[MAX_SEGS];
uniform vec4  u_segcol[MAX_SEGS]; // idx, thick, spare, spare
uniform int   u_nseg;
uniform int   u_ncard;
uniform sampler2D u_prev;
in  vec2 v_uv;
out vec4 frag;
""" + COMMON_GLSL + """

float segDist(vec2 p, vec2 a, vec2 b) {
    vec2 pa = p - a;
    vec2 ba = b - a;
    float h = clamp(dot(pa, ba) / max(dot(ba, ba), 1e-8), 0.0, 1.0);
    return length(pa - ba * h);
}

void main() {
    vec2 p = v_uv - 0.5;
    p.x *= u_aspect;
    float bp = pow(u_beat, 1.5);

    vec3 acc = max(texture(u_prev, v_uv), vec4(0.0)).rgb
             * u_decay;

    // ---------- backdrop: color wash + perspective grid ----------
    vec3 bg = vec3(0.0);
    if (u_wash > 0.001) {
        float w1 = fbm(vec3(p * 1.3 + vec2(u_time * 0.05, 0.0),
                            u_time * 0.08));
        vec3 wa = hsv(fract(u_skin < 0.0 ? u_time * 0.05 : u_skin),
                      0.85, w1);
        bg = wa * u_wash * (0.25 + 1.4 * u_amt[0] + 0.5 * bp);
    }
    if (u_floor > 0.001) {
        float fy = p.y + 0.36;
        if (fy < 0.0) {
            float depth = 1.0 / max(-fy, 0.02);
            float gx = fract(p.x * u_floor * 2.0 * depth);
            float gz = fract(depth * 0.7 - u_time * 0.35);
            float gl = max(abs(gx - 0.5) * 2.0 - 0.94,
                           abs(gz - 0.5) * 2.0 - 0.94);
            float line = 1.0 - smoothstep(0.0, 0.12, gl);
            float fade = smoothstep(0.0, 0.18, -fy);
            vec3 gc = hsv(fract(u_skin < 0.0 ? 0.55 + u_time * 0.02
                              : u_skin + 0.05), 0.9,
                          line * fade * (0.35 + 0.5 * u_amt[1]));
            bg += gc * 0.5;
        }
    }

    // ---------- trail segments (solitaire-1 style: wide solid
    // capsules, card color mixed with white, pumped by the band) ----
    vec3 trail = vec3(0.0);
    for (int s = 0; s < MAX_SEGS; s++) {
        if (s >= u_nseg) break;
        vec4 ab = u_segs[s];
        vec4 sc = u_segcol[s];
        int ci = int(sc.x + 0.5);
        float band = u_card[ci].w;
        float pump = 1.0 + 1.2 * u_amt[int(band + 0.5)];
        float d = segDist(p, ab.xy, ab.zw);
        float w = 0.5 * CARD_H * sc.y * pump;
        float m = 1.0 - smoothstep(w, w + 0.012, d);
        // taper slightly toward the tail like v1
        vec2 dir = ab.zw - ab.xy;
        float len = max(length(dir), 1e-5);
        float tp = clamp(dot(p - ab.xy, dir) / len, 0.0, 1.0);
        m *= mix(0.55, 1.0, tp);
        vec3 tc = mix(u_col[ci].rgb, vec3(1.0), 0.55);
        trail = max(trail, m * tc);
    }

    // ---------- cards: solid front / contrasting solid back ----------
    vec3 paint = vec3(0.0);
    for (int i = 0; i < N_CARDS; i++) {
        if (i >= u_ncard) break;
        vec2 c = u_card[i].xy;
        if (abs(p.x - c.x) > CARD_W * 2.4
                || abs(p.y - c.y) > CARD_H * 2.4) continue;
        float fc = u_card[i].z;               // cos of flip angle
        float sq = max(abs(fc), 0.10);
        float cfx = CARD_W * max(sq, 0.55);
        vec2 d = p - c;
        vec2 hd = vec2(abs(d.x) / cfx, abs(d.y) / CARD_H);
        vec2 ex = max(hd - 1.0, 0.0);
        float m = 1.0 - smoothstep(0.0, 0.010, length(ex));
        if (m <= 0.0) continue;
        vec3 cc = u_col[i].rgb;
        vec3 face = cc * m;
        // v1-style: bright card body with a thin colored edge
        float edge = smoothstep(0.70, 0.92,
                                max(abs(d.x / cfx),
                                    abs(d.y / CARD_H)));
        face = mix(face * 1.35, face * 0.55, edge);
        paint = max(paint, face);
    }

    // trails blend additively OVER the accumulated history,
    // then cards draw solid on top of everything
    vec3 col = acc + trail + bg * (1.0 - min(length(trail), 1.0));
    col = max(col, paint);
    col = col / (1.0 + 0.45 * max(max(col.r, col.g), col.b));
    frag = vec4(min(col, vec3(1.0)), 1.0);
}
"""


class _Card:
    __slots__ = ("x", "y", "vx", "vy", "live", "band", "hue_off",
                 "spin_phase", "spin_rate", "seated", "home_x",
                 "home_y", "flying", "bounces", "trail",
                 "sample_acc")

    def __init__(self):
        self.live = False
        self.x = 0.0
        self.y = 0.0
        self.vx = 0.0
        self.vy = 0.0
        self.band = 0
        self.hue_off = 0.0
        self.spin_phase = random.random()
        self.spin_rate = 1.0
        self.seated = False
        self.home_x = 0.0
        self.home_y = 0.0
        self.flying = False
        self.bounces = 0
        self.trail = []
        self.sample_acc = 0.0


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
        self.skin_id = 0
        self.aspect = 16.0 / 9.0
        self.sim_acc = 0.0
        self.cards = [_Card() for _ in range(N_CARDS)]
        self.slam_lock = 0.0
        self.tower_slots = []
        self.pop_clock = 0.0
        self._cardb = np.zeros((N_CARDS, 4), dtype="f4")
        self._colb = np.zeros((N_CARDS, 4), dtype="f4")
        self._backb = np.zeros((N_CARDS, 4), dtype="f4")
        self._segs = np.zeros((MAX_SEGS, 4), dtype="f4")
        self._segcol = np.zeros((MAX_SEGS, 4), dtype="f4")

    def action_skin(self, app):
        self.skin_id = (self.skin_id + 1) % len(SKIMS)

    def action_slot_label(self, slot):
        if slot == 1:
            return "SKIN: %s" % SKIMS[self.skin_id][0]
        return "-"

    # ---------------- klondike layout ----------------
    def _game_layout(self, c, i):
        cx, cy = 0.0, GAME_DROP
        sx, sy = STOCK_POS
        wx, wy = WASTE_POS
        if i < 7 * 4:
            # 7 tableau columns, 4 cards fanned each
            pile = i % 7
            depth = i // 7
            c.home_x = cx + TAB_X0 + pile * TAB_DX
            c.home_y = cy + TAB_TOP - depth * TAB_DY
        elif i < 7 * 4 + 24:
            # stock: stacked square, slight offsets
            k = i - 28
            c.home_x = sx + (k % 6) * 0.012
            c.home_y = sy - (k // 6) * 0.012
        elif i < 7 * 4 + 24 + 4:
            # foundations
            fi = i - 52
            c.home_x = FOUND_X0 + fi * FOUND_DX
            c.home_y = TOP_ROW_Y + GAME_DROP
        elif i < 7 * 4 + 24 + 4 + 4:
            # waste small stack
            wi = i - 56
            c.home_x = wx + wi * 0.012
            c.home_y = wy + GAME_DROP
        else:
            # remaining 8: hidden reserve behind the stock
            k = i - 60
            c.home_x = sx - 0.03 - (k % 2) * 0.012
            c.home_y = sy - (k // 2) * 0.012
        c.x = c.home_x
        c.y = c.home_y
        c.seated = True
        c.flying = False

    def _mode_reset(self, mode, now, spin_idx=1):
        for c in self.cards:
            c.band = random.randrange(5)
            c.hue_off = random.random() * 0.10
            c.spin_phase = random.random()
            c.spin_rate = SPINS[spin_idx]
            c.trail = []
            c.sample_acc = 0.0
            c.seated = False
            c.flying = False
            c.bounces = 0
            c.live = True
        if mode == 0:
            for i, c in enumerate(self.cards):
                self._game_layout(c, i)
        elif mode == 2:
            self.tower_slots = []
            for c in self.cards:
                c.x = random.uniform(-WALL_X, WALL_X)
                c.y = CEIL_Y + 0.2
                c.vx = 0.0
                c.vy = 0.0
        else:
            for c in self.cards:
                ang = random.uniform(0, 6.2831853)
                spd = 0.35 * random.uniform(0.4, 1.6)
                c.x = random.uniform(-WALL_X, WALL_X)
                c.y = random.uniform(FLOOR_Y, CEIL_Y * 0.8)
                c.vx = math.cos(ang) * spd
                c.vy = math.sin(ang) * spd * 0.6

    # ---------------- pops & physics ----------------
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
        c.trail = [(c.x, c.y)]
        c.sample_acc = 0.0

    def _step(self, now, dt, mode):
        aspect = WALL_X * self.aspect
        for c in self.cards:
            if not c.live:
                continue
            if mode == 2 and c.seated and not c.flying:
                continue
            if c.flying:
                # win-screen ballistic: constant vx, gravity bounce
                c.vy -= GRAVITY * dt
                c.x += c.vx * dt
                c.y += c.vy * dt
                if c.y < FLOOR_Y:
                    c.y = FLOOR_Y
                    c.vy = abs(c.vy) * BOUNCE_REST
                    c.bounces += 1
                if c.y > CEIL_Y:
                    c.y = CEIL_Y
                    c.vy = -abs(c.vy) * 0.7
                if abs(c.x) > aspect * EXIT_MARGIN:
                    # re-seat into its pile slot (win-screen respawn)
                    c.x = c.home_x
                    c.y = c.home_y
                    c.flying = False
                    c.seated = True
                    c.trail = []
                else:
                    c.sample_acc += dt
                    if c.sample_acc >= TRAIL_SAMPLE_S:
                        c.sample_acc -= TRAIL_SAMPLE_S
                        c.trail.append((c.x, c.y))
                        if len(c.trail) > TRAIL_MAX:
                            c.trail.pop(0)
                c.spin_phase = (c.spin_phase
                                + c.spin_rate * dt) % 1.0
                continue
            if mode == 0 and c.seated:
                # near-still breathing on its pile spot
                c.y = c.home_y + math.sin(now * 0.6
                                          + c.band * 1.3) * 0.0022
                c.spin_phase = (c.spin_phase + c.spin_rate * 0.4
                                * dt) % 1.0
            elif mode == 1:
                # DRIFT: smooth constant glide + wall wraps
                c.x += c.vx * dt
                c.y += c.vy * dt
                c.spin_phase = (c.spin_phase + c.spin_rate
                                * dt) % 1.0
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
                c.sample_acc += dt
                if c.sample_acc >= TRAIL_SAMPLE_S:
                    c.sample_acc -= TRAIL_SAMPLE_S
                    c.trail.append((c.x, c.y))
                    if len(c.trail) > TRAIL_MAX:
                        c.trail.pop(0)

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
        lay = min(used // 14, TOWER_LAYERS - 1)
        slot = (used % 14, lay)
        self.tower_slots.append(slot)
        return slot

    def _builder_seek(self, now, dt):
        for c in self.cards:
            if not c.live or c.seated:
                continue
            slot = self._free_slot()
            if slot is None:
                continue
            col, lay = slot
            tx = col * GAP_X * 2.0 - 0.45
            ty = FLOOR_Y + 0.02 + lay * GAP_Y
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
                if c.seated:
                    # top layer sheds: free every top-layer card
                    c.seated = False
                    c.flying = True
                    c.bounces = 0
                    c.trail = []
                    c.vx = random.uniform(-0.5, 0.5)
                    c.vy = random.uniform(0.1, 0.6)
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
        spin_idx = int(round(app.mode_value(5))) % 3
        if mode != getattr(self, "_last_mode", -1):
            self._mode_reset(mode, now, spin_idx)
            self._last_mode = mode
        try:
            groups = list(vals["groups"])
        except Exception:
            groups = [0.2] * 5

        spin = SPINS[spin_idx]
        for c in self.cards:
            c.spin_rate = spin * random.uniform(0.8, 1.25)

        if mode == 0:
            # constant stream of pops -> many cards airborne
            self.pop_clock += dt
            while self.pop_clock >= POP_EVERY:
                self.pop_clock -= POP_EVERY
                self._pop_card(now)
        if mode == 2:
            self.slam_lock = max(0.0, self.slam_lock - dt)
            if groups[0] > BASS_COLLAPSE and self.slam_lock <= 0.0:
                self._builder_collapse(now)
                self.slam_lock = SLAM_LOCK
            elif self.tower_slots and self.slam_lock <= 0.0 \
                    and random.random() < CASCADE_ODDS * dt:
                self._builder_collapse(now)
            self._builder_seek(now, dt)

        self.sim_acc += dt
        while self.sim_acc >= SIM_STEP:
            self.sim_acc -= SIM_STEP
            self._step(now, SIM_STEP, mode)

    # ---------------- uniforms ----------------
    def bind_uniforms(self, prog, app, vals, data, now):
        super().bind_uniforms(prog, app, vals, data, now)
        app.ping.color_attachments[0].use(0)
        self._set(prog, "u_prev", 0)

        groups = data["groups"]
        name, base = SKIMS[self.skin_id]
        tsel = int(round(app.mode_value(4))) % 5
        mode = int(round(app.mode_value(0))) % 3
        self._set(prog, "u_skin", base)
        self._set(prog, "u_aspect", self.aspect)
        self._set(prog, "u_mode", mode)
        self._set(prog, "u_floor",
                  FLOORS[int(round(app.mode_value(2))) % 4])
        self._set(prog, "u_wash",
                  WASHES[int(round(app.mode_value(3))) % 4])
        self._set(prog, "u_decay", DECAYS[tsel])

        card = self._cardb
        col = self._colb
        back = self._backb
        segs = self._segs
        segcol = self._segcol
        nseg = 0
        ncard = 0
        bp = pow(data.get("beat", 0.0), 1.5)
        for c in self.cards:
            if not c.live or ncard >= N_CARDS:
                continue
            idx = ncard
            card[idx, 0] = c.x
            card[idx, 1] = c.y
            card[idx, 2] = math.cos(c.spin_phase * 6.2831853)
            card[idx, 3] = float(c.band)
            bandLvl = groups[c.band] if c.band < len(groups) else 0.2
            if name == "MIX":
                hue = (0.16 * c.band + 0.08
                       * math.sin(now * 0.3 + c.band)) % 1.0
            else:
                hue = base
            # trail color rotates IN SYNC with the flip phase
            h = (hue + c.hue_off + 0.33 * c.spin_phase) % 1.0
            hb = (h + 0.5) % 1.0            # contrasting back hue
            s = 0.85
            v = min(0.55 + 0.5 * bandLvl + 0.2 * bp, 1.0)

            def _rgb(hh):
                ii = int(hh * 6.0) % 6
                f = hh * 6.0 - int(hh * 6.0)
                pv = v * (1.0 - s + s * f)
                q = v * (1.0 - s)
                t = v * (1.0 - s + s * (1.0 - f))
                return [(v, t, q), (pv, v, q), (q, v, t),
                        (q, pv, v), (t, q, v), (v, q, pv)][ii]

            fr = _rgb(h)
            bk = _rgb(hb)
            col[idx, 0] = fr[0]
            col[idx, 1] = fr[1]
            col[idx, 2] = fr[2]
            back[idx, 0] = bk[0] * 0.7
            back[idx, 1] = bk[1] * 0.7
            back[idx, 2] = bk[2] * 0.7
            ncard += 1

            pts = c.trail + [(c.x, c.y)]
            if tsel > 0 and (c.flying or mode == 1) \
                    and len(pts) > 1:
                for si in range(len(pts) - 1):
                    if nseg >= MAX_SEGS:
                        break
                    ax, ay = pts[si]
                    bx, by = pts[si + 1]
                    segs[nseg, 0] = ax
                    segs[nseg, 1] = ay
                    segs[nseg, 2] = bx
                    segs[nseg, 3] = by
                    segcol[nseg, 0] = float(idx)
                    segcol[nseg, 1] = 0.7 + 0.3 * si / max(
                        len(pts) - 1, 1)
                    segcol[nseg, 2] = 0.0
                    segcol[nseg, 3] = 0.0
                    nseg += 1
            if nseg >= MAX_SEGS:
                break

        self._set(prog, "u_nseg", nseg)
        self._set(prog, "u_ncard", ncard)
        try:
            prog["u_card"].value = card
            prog["u_col"].value = col
            prog["u_back"].value = back
            prog["u_segs"].value = segs
            prog["u_segcol"].value = segcol
        except Exception:
            self._set(prog, "u_card",
                      tuple(tuple(card[i]) for i in range(N_CARDS)))
            self._set(prog, "u_col",
                      tuple(tuple(col[i]) for i in range(N_CARDS)))
            self._set(prog, "u_back",
                      tuple(tuple(back[i]) for i in range(N_CARDS)))
            self._set(prog, "u_segs",
                      tuple(tuple(segs[i]) for i in range(MAX_SEGS)))
            self._set(prog, "u_segcol",
                      tuple(tuple(segcol[i]) for i in range(MAX_SEGS)))
