# dazzle user scene: SOLITAIRE 2 v7 — THE three principles:
#   1. Gravity floor bounces (true ballistics, elastic floor + wall
#      bounces, impact splashes).
#   2. Solid rectangles, exact 2.5 : 3.5, uniform colors.
#   3. Ghosting after-effect: cards paint the persistent buffer;
#      trail persistence on E (long -> INFINITE).
#
#   Q MODE     — GAME / DRIFT / WALL
#                GAME : real klondike — deck stack top-left, 4
#                       foundations top-right, 7 growing tableau
#                       piles centered along the bottom; deck cards
#                       hop & hue-cycle with the music
#                DRIFT: smooth gliding cards + gentle collisions
#                WALL : seamless full-screen mosaic of cards; each
#                       row is a filter level with its own color.
#                       Cards pop off (win-screen bounces), their
#                       cell shows background until regenerated.
#   W PALETTE  — cycle filter palettes PASTEL/VIVID/JEWELS/GREYS
#                (RAINBOW continues after GREYS)
#   E TRAILS   — FADE2S / FADE4S / LONG / VERYLONG / INFINITE
#   R RATE     — launch cadence SLOW..VOLLEY (GAME & WALL)
#   T ENERGY   — launch energy SOFT / NORMAL / HARD / VIOLENT
#   Y MUSIC    — OFF / SPAWN / BOUNCE / BOTH
import math
import random

import numpy as np
import pyglet
from pyglet.window import key as K

from ..base import Scene, COMMON_GLSL, INTERACT_UNIFORMS

# ---------------- tuning dials ----------------
N_CARDS = 96

# principle 1: ballistics
GRAVITY = 1.30
BOUNCE_REST = 0.94
WALL_REST = 1.0
POP_VY = (0.45, 0.95)     # flatter arcs: horizontal travel dominates
POP_VX = (0.65, 1.25)     # GIF-style fast sweep across the screen
POP_EVERY = 0.30
CURVE_GAIN = 0.0
SEATED_HOP = 0.035
SEATED_GRAV = 0.9
IMPACT_SPLASH = 0.35
EXIT_MARGIN = 1.05        # leave as soon as offscreen (fast sweep)

FLOOR_Y = -0.46
CEIL_Y = 0.52
WALL_X = 0.96
SIM_STEP = 1.0 / 60.0
# Max physics catch-up steps per frame (dan 2026-12-16): bounds the
# worst case after a stall to 5 steps (~83ms of sim) — a stall no
# longer compounds into multi-second frames via the O(n^2) pair loop.
SIM_MAX_CATCHUP = 5
COLLIDE_R = 0.052
COLLIDE_ELAST = 0.80

# principle 2: card geometry — EXACT 2.5 : 3.5 (scaled +20%)
CARD_W = 0.060
CARD_H = 0.084

# principle 3: ghosts (feedback persistence) — fixed mid decay;
# trail length is now the recorded-ghost ladder on Y
DECAYS = [0.9960, 0.9985, 0.99955, 0.99985, 1.0]

# Y trail ladder: seconds for a flying trail to fade; huge = forever
TRAIL_FADES = [0.8, 2.0, 4.0, 8.0, 1.0e9]
TRAIL_NAMES = ["SHORT", "MID", "LONG", "VERYLONG", "FOREVER"]

# recorded trails: points painted as solid dimmed ghost cards,
# independent of the feedback buffer. Fade while flying; freeze
# bright when the card dies, held until it regenerates.
TRAIL_SAMPLE_STEPS = 2      # sim steps between trail points (SHORT)
TRAIL_FADE_S = 2.5          # seconds for a flying trail to fade
TRAIL_HELD_FADE = 0.85      # frozen brightness once card is dead
TRAIL_MAX = 320             # global cap on recorded points
TRAIL_DIM = 0.80            # ghost-card brightness vs live card
WALL_V_BIAS = 0.65          # vertical fraction of launch speed

# WALL mode — overscanned cells; wall cards stretch to cell size
# 12 x 8 = 96 = N_CARDS exactly: full-span wall, no dead row
WALL_COLS = 12
WALL_ROWS = 8
WALL_REGEN_S = 3.0
ENERGY_MULT = [0.55, 1.0, 1.55, 2.2]
MUSIC_SPAWN = 1.1
MUSIC_REST = 0.045

# E pattern set (WALL): shader cell-coordinate patterns
PAT_NAMES = ["ROWS", "COLUMNS", "CHECKER", "DIAGONAL",
             "RINGS", "SCATTER", "NOISE"]
PAT_IDS = [0.0, 1.0, 2.0, 3.0, 4.0, 5.0, 6.0]

# E layout set (GAME)
GAME_LAYOUTS = ["KLONDIKE", "FREECELL", "PYRAMID", "FLOWER"]

# E collision set (DRIFT)
DRIFT_MODES = ["NO COLLISION", "CARDS", "WALL", "BOTH"]

# klondike layout (GAME) — deck between the first two EQ columns,
# foundations top-right, 7 EQ columns along the bottom, cards
# stacking upward
TAB_X0 = -0.72
TAB_DX = 0.24
TAB_BASE = -0.10           # EQ baseline (vertical center-ish)
TAB_DY = 0.088             # vertical card pitch (stacking up)
EQ_BANDS = [0, 1, 2, 3, 4, 1, 2]   # each column's music band
EQ_HEIGHT = 0.55            # max stack rise above baseline at lvl=1


def _eq_cols():
    """X positions of the 7 EQ columns (aspect-corrected roughly)."""
    return set(TAB_X0 + i * TAB_DX for i in range(7))
STOCK_POS = (-0.60, 0.36)   # centered between EQ columns 1 and 2
FOUND_X0 = 0.38
FOUND_DX = 0.145
TOP_ROW_Y = 0.36

# W palettes: (name, row hues or None=rainbow, saturation, value)
WALL_PALETTES = [
    ("PASTEL",  [0.08, 0.14, 0.45, 0.55, 0.62, 0.92], 0.35, 0.92),
    ("VIVID",   [0.00, 0.13, 0.32, 0.52, 0.70, 0.86], 0.95, 0.95),
    ("NEON",    [0.83, 0.58, 0.33, 0.13, 0.47, 0.70], 1.00, 1.00),
    ("DEEP",    [0.61, 0.00, 0.45, 0.99, 0.13, 0.28], 0.85, 0.55),
    ("JEWELS",  [0.55, 0.63, 0.75, 0.83, 0.92, 0.45], 0.70, 0.80),
    ("GREYS",   [0.0, 0.0, 0.0, 0.0, 0.0, 0.0],       0.05, 0.90),
    ("RANDOM",  None,                                  0.90, 0.95),
    ("RAINBOW", None,                                  0.80, 0.95),
]
FELT_RGB = (0.22, 0.62, 0.14)     # bright classic-solitaire green

OPTS = [
    {"name": "MODE",                       # Q
     "labels": ["GAME", "DRIFT", "WALL"],
     "values": [0.0, 1.0, 2.0]},
    {"name": "PALETTE",                    # W (colors only)
     "labels": ["PASTEL", "VIVID", "NEON", "DEEP", "JEWELS",
                "GREYS", "RANDOM", "RAINBOW"],
     "values": [float(i) for i in range(8)]},
    {"name": "PATTERN",                    # E: layout/collision/pattern
     "labels": ["KLONDIKE | NO-COLL", "FREECELL | CARDS",
                "PYRAMID | WALL", "FLOWER | BOTH",
                "ROWS", "COLUMNS", "CHECKER", "DIAGONAL",
                "RINGS", "SCATTER", "NOISE"],
     "values": [float(i) for i in range(11)]},
    {"name": "RATE",                       # R launch interval
     "labels": ["SLOW", "STEADY", "RAPID", "MAXIMUM", "VOLLEY"],
     "values": [1.2, 0.55, 0.30, 0.12, 0.0]},
    {"name": "ENERGY",                     # T
     "labels": ["SOFT", "NORMAL", "HARD", "VIOLENT"],
     "values": [0.0, 1.0, 2.0, 3.0]},
    {"name": "TRAIL",                      # Y: ghost trail ladder
     "labels": TRAIL_NAMES,
     "values": [0.0, 1.0, 2.0, 3.0, 4.0]},
]

ACTIONS = {}

_GLSL_DEFS = """
#define N_CARDS        %d
#define CARD_W          %.4f
#define CARD_H          %.4f
#define IMPACT_SPLASH   %.4f
#define TRAIL_MAX       %d
#define TRAIL_DIM       %.4f
#define TRAIL_ALPHA     %.4f
""" % (N_CARDS, CARD_W, CARD_H, IMPACT_SPLASH, TRAIL_MAX, TRAIL_DIM, 0.60)

FRAG_SRC = """
#version 330
""" + _GLSL_DEFS + INTERACT_UNIFORMS + """
uniform float u_aspect;
uniform float u_mode;      // 0 game 1 drift 2 wall
uniform float u_decay;
uniform vec4  u_card[N_CARDS];   // xy pos, z = width scale, w unused
uniform vec4  u_col[N_CARDS];    // current card color
uniform vec4  u_splash[16];      // xy, age, size
uniform vec4  u_scol[16];
uniform vec4  u_trail[TRAIL_MAX];  // xy pos, wscale, fade 0..1
uniform vec4  u_tcol[TRAIL_MAX];
uniform vec3  u_felt;
uniform float u_pat;       // wall pattern 0 stripes 1 checker 2 diag 3 scatter
uniform float u_wcw;       // wall cell width
uniform float u_wch;       // wall cell height
uniform float u_wsx;       // wall span x
uniform float u_wsy;       // wall span y
uniform int   u_ncard;
uniform int   u_nsplash;
uniform int   u_ntrail;
uniform sampler2D u_prev;
in  vec2 v_uv;
out vec4 frag;
""" + COMMON_GLSL + """

// principle 2: solid rectangle mask; per-card width scale keeps
// the 2.5:3.5 base ratio for flying cards while wall cards can
// stretch to fill their cell exactly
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
        float cfx = CARD_W * u_card[i].z;
        if (abs(p.x - c.x) > cfx * 2.2
                || abs(p.y - c.y) > CARD_H * 2.2) continue;
        vec2 d = p - c;
        float m = rectMask(d, cfx, CARD_H);
        if (m <= 0.0) continue;
        float edge = smoothstep(0.78, 0.95,
                                max(abs(d.x / cfx),
                                    abs(d.y / CARD_H)));
        vec3 face = u_col[i].rgb * m * (1.0 - 0.30 * edge);
        // wall cards (cell-stretched) get the pattern modulation;
        // flying cards (wscale 1) keep their plain color
        if (u_card[i].z > 1.5 && u_pat > 0.5) {
            vec2 cell = vec2(
                floor((c.x + u_wsx * 0.5) / u_wcw),
                floor((u_wsy * 0.5 - c.y) / u_wch));
            float k = 1.0;
            if (u_pat < 1.5) {
                // COLUMNS: vertical bands via per-column tint
                k = mod(cell.x, 3.0) * 0.18 + 0.65;
            } else if (u_pat < 2.5) {
                // CHECKER: alternate cells lighter/darker
                k = mod(cell.x + cell.y, 2.0) * 0.45 + 0.55;
            } else if (u_pat < 3.5) {
                // DIAGONAL stripes over cell coords
                k = mod(cell.x + cell.y, 3.0) * 0.20 + 0.60;
            } else if (u_pat < 4.5) {
                // RINGS: brightness bands by distance from center
                vec2 fc = cell - vec2(6.0, 4.0);
                k = mod(floor(length(fc) * 0.9), 3.0) * 0.20 + 0.60;
            } else if (u_pat < 5.5) {
                // SCATTER: hash-based per-cell brightness tiers
                float h = fract(sin(dot(cell,
                           vec2(127.1, 311.7))) * 43758.5453);
                k = floor(h * 4.0) * 0.20 + 0.55;
            } else {
                // NOISE: finer hash, smoother tier gradient
                float h = fract(sin(dot(cell + 7.0,
                           vec2(269.5, 183.3))) * 43758.5453);
                k = h * 0.5 + 0.5;
            }
            face *= k;
        }
        paint = max(paint, face);
    }

    // ---------- recorded trails: solid dimmed ghost cards ----------
    // composited OVER the card layer: a popped card floats in
    // front of the wall, so its ghost trail occludes the cards
    vec3 tpaint = vec3(0.0);
    float tm = 0.0;
    for (int t = 0; t < TRAIL_MAX; t++) {
        if (t >= u_ntrail) break;
        vec2 c = u_trail[t].xy;
        float cfx = CARD_W * u_trail[t].z;
        if (abs(p.x - c.x) > cfx * 2.2
                || abs(p.y - c.y) > CARD_H * 2.2) continue;
        vec2 d = p - c;
        float m = rectMask(d, cfx, CARD_H);
        if (m <= 0.0) continue;
        vec3 face = u_tcol[t].rgb * u_trail[t].w;
        if (m > tm) {                 // nearest/newest ghost wins
            tpaint = face;
            tm = m;
        }
    }
    // trails sit at 60% opacity over whatever is behind
    tm *= TRAIL_ALPHA;
    paint = mix(paint, tpaint, tm);

    // trails = the cards painted into the feedback buffer
    vec3 col = acc + paint + splash;
    col = col / (1.0 + 0.45 * max(max(col.r, col.g), col.b));
    frag = vec4(min(col, vec3(1.0)), 1.0);
}
"""


class _Card:
    __slots__ = ("x", "y", "vx", "vy", "live", "seated", "home_x",
                 "home_y", "flying", "bounces", "color", "hop_y",
                 "hop_v", "hue", "level", "regen", "wscale", "sidx",
                 "trail", "tsample", "air_t")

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
        self.wscale = 1.0
        self.sidx = 0
        # trail: list of [x, y, wscale, fade, (r,g,b)]
        self.trail = []
        self.tsample = 0
        # consecutive seconds airborne (stuck-guard, dan 2026-12-16)
        self.air_t = 0.0


def _hsv_rgb(h, s, v):
    i = int(h * 6.0) % 6
    f = h * 6.0 - int(h * 6.0)
    p = v * (1.0 - s)
    q = v * (1.0 - s + s * f)
    t = v * (1.0 - s + s * (1.0 - f))
    return [(v, t, p), (q, v, p), (p, v, t),
            (p, q, v), (t, p, v), (v, p, q)][i]


def _wall_wscale(scene):
    """Wall cell width relative to base CARD_W."""
    span_x = 1.94 * scene.aspect
    return (span_x / WALL_COLS) / CARD_W


class SolitaireScene(Scene):
    scene_id = "solitaire"
    display_name = "Solitaire"
    default_params = (1.0, 0.15, 0.5, 1.0)
    needs_feedback = True
    OPTS = OPTS
    ACTIONS = ACTIONS
    interactive = True
    FRAG_SRC = FRAG_SRC

    def __init__(self):
        super().__init__()
        self.pal_id = 0                     # start on PASTEL-ish
        self.pat_id = 0                     # E: pattern / layout
        self.aspect = 16.0 / 9.0
        self.sim_acc = 0.0
        self.cards = [_Card() for _ in range(N_CARDS)]
        self.pop_clock = 0.0
        self._last_groups = [0.2] * 5
        self._last_beat = 0.0
        self._yen = 0
        self._ten = 1
        self.splashes = []                  # [x, y, age, size, color]
        # Stuck-card guard (dan 2026-12-16): a flying card whose
        # horizontal velocity was cancelled by collisions bounces
        # vertically in place FOREVER — it can never reach the exit
        # margin (|x| > EXIT_MARGIN*aspect) and _pop_card only
        # relaunches seated cards. Max airtime bounds the stranding.
        self.max_air_t = 8.0
        self._cardb = np.zeros((N_CARDS, 4), dtype="f4")
        self._colb = np.zeros((N_CARDS, 4), dtype="f4")
        self._spb = np.zeros((16, 4), dtype="f4")
        self._scolb = np.zeros((16, 4), dtype="f4")
        self._trb = np.zeros((TRAIL_MAX, 4), dtype="f4")
        self._tcolb = np.zeros((TRAIL_MAX, 4), dtype="f4")
        self._last_pat = 0
        self._trail_fade = TRAIL_FADES[1]
        self._last_eraw = 0

    @staticmethod
    def _e_index(raw, mode):
        """Effective E index for the current mode: GAME uses the
        layout labels (0-3), WALL the pattern labels (4-10), DRIFT
        the collision labels (0-3). Raw slot value wraps per mode."""
        if mode == 0:
            return int(raw) % 4
        if mode == 2:
            return 4 + int(raw) % 7
        return int(raw) % 4

    def _e_label(self, mode):
        raw = getattr(self, "_last_eraw", 0)
        i = self._e_index(raw, mode)
        if mode == 0:
            return GAME_LAYOUTS[i]
        if mode == 2:
            return PAT_NAMES[i - 4]
        return DRIFT_MODES[i]

    # ---------------- slot / option handling ----------------
    def _apply_pattern(self, pat, mode, now):
        """E slot changed: relayout (GAME) or recolor (WALL)."""
        self._last_pat = pat
        if mode == 0:
            self._mode_reset(0, now)
        elif mode == 2:
            self._recolor_all()

    def action_slot_label(self, slot):
        if slot == 1:
            return "PALETTE: %s" % WALL_PALETTES[self.pal_id][0]
        return "-"

    # ---------------- colors ----------------
    def _level_color(self, level, energy=0.0):
        name, hues, sat, val = WALL_PALETTES[self.pal_id]
        if hues is None:
            if name == "RANDOM":
                h = random.random()   # random hue per card
            else:                     # RAINBOW: hue by level
                h = (level / 8.0) % 1.0
        else:
            h = hues[level % len(hues)]
        v = min(val + 0.1 * energy, 1.0)
        return _hsv_rgb(h % 1.0, sat, v)

    def _recolor_all(self):
        pat = self._last_pat
        for c in self.cards:
            # every card shifts, flying or not
            if pat == 5 and c.seated:       # COLUMNS by cell x
                cw = 1.94 * self.aspect / WALL_COLS
                c.level = int((c.x + 0.97 * self.aspect)
                              // cw) % 6
            elif pat in (9, 10) and c.seated:
                c.level = random.randrange(6)
            c.color = self._level_color(
                c.level, self._last_groups[0])

    # ---------------- klondike layout (GAME) ----------------
    def _game_layout(self, c, i):
        pat = self._last_pat
        if pat == 1:
            self._freecell_layout(c, i)
        elif pat == 2:
            self._pyramid_layout(c, i)
        elif pat == 3:
            self._flower_layout(c, i)
        else:
            self._klondike_layout(c, i)
        c.sidx = 0

    def _klondike_layout(self, c, i):
        sx, sy = STOCK_POS
        if i < 28:
            k = i % 4
            c.home_x = sx + k * 0.002
            c.home_y = sy - k * 0.002
        elif i < 32:
            fi = i - 28
            c.home_x = FOUND_X0 - 0.12 + fi * FOUND_DX
            c.home_y = TOP_ROW_Y - 0.06
        else:
            k = i - 32
            pile = k % 7
            depth = k // 7
            c.sidx = depth
            c.home_x = TAB_X0 + pile * TAB_DX
            # stack upward from the baseline (EQ bars grow up)
            c.home_y = TAB_BASE - 0.06 + depth * TAB_DY
        c.x = c.home_x
        c.y = c.home_y
        c.seated = True
        c.flying = False
        c.wscale = 1.0

    def _freecell_layout(self, c, i):
        # 8 cascades of 6, each column tied to a music band;
        # centered vertically so the whole scene doesn't ride high
        pile = i % 8
        depth = i // 8
        c.sidx = depth
        c.level = EQ_BANDS[pile % 7]
        c.home_x = TAB_X0 + pile * (TAB_DX * 7.0 / 8.0)
        c.home_y = -0.36 + depth * TAB_DY
        c.x = c.home_x
        c.y = c.home_y
        c.seated = True
        c.flying = False
        c.wscale = 1.0

    def _pyramid_layout(self, c, i):
        # two mirrored triangles (39 cards each: 12*13/2 = 78 total
        # split as left/right), remaining 18 form a reserve row
        rows = 12                        # cards per half pyramid
        half = rows * (rows + 1) // 2    # 78 -> but 96 cards, so
        per_pyramid = 39                 # smaller triangles of 8
        if i < 78:
            pid = 0 if i < 39 else 1     # left / right pyramid
            j = i - pid * 39
            # Triangular decomposition into (row, k within row).
            # ROW versus COUNT (bugfix, dan 2026-12-16): r is the
            # cumulative card count of PREVIOUS rows — it must not
            # double as the row index. Using it as both made row
            # offsets run 0,1,3,6,10,... (triangular), stretching the
            # pyramid quadratically off the bottom of the screen
            # (observed: only the top stub visible in PYRAMID mode).
            row = 0
            n = 1                        # cards in the current row
            r = 0                        # cards before this row
            while j >= r + n:
                r += n
                n += 1
                row += 1
            k = j - r
            # GEOMETRY (fix 2, dan 2026-12-16): the old axis
            # (±0.525*aspect) sat OUTSIDE the screen (world x is
            # ±0.5*aspect) and the base pitch made each pyramid wider
            # than half the screen — only the base rows' inner edge
            # clipped into view (screenshot 0006: diagonal staircases
            # hugging the screen edges). Anchor the apex inboard and
            # size the pitch so the 8-card base fits its half:
            #   base width = 8 * 1.55*CARD_W ~= 0.74 world units,
            #   axis = ±0.25*aspect leaves ~0.07 clearance to the
            #   screen edge and ~0.04 to screen centre.
            pitch = CARD_W * 1.55
            axis = (-0.25 * self.aspect if pid == 0
                    else 0.25 * self.aspect)
            c.home_x = axis + (k - (n - 1) * 0.5) * pitch
            # row pitch tightened so row 8 lands just ABOVE the floor
            # (8 * 1.25*CARD_H ~= 0.84 below the top row at
            # CEIL_Y-0.04 -> bottom ~ -0.36 vs FLOOR_Y -0.46).
            c.home_y = CEIL_Y - 0.04 - row * (CARD_H * 1.25)
            c.level = (row + pid * 3) % 6
        else:
            # reserve row: CENTERED (was anchored at -0.9*aspect,
            # pushing half the row off the left edge on wide windows)
            k = i - 78
            pitch_r = CARD_W * 1.4
            c.home_x = (k - 8.5) * pitch_r
            c.home_y = FLOOR_Y + CARD_H * 0.9
            c.level = 0
        c.x = c.home_x
        c.y = c.home_y
        c.seated = True
        c.flying = False
        c.wscale = 1.0

    def _flower_layout(self, c, i):
        # concentric rings of cards around center; center stack
        rings = [(8, 0.14), (16, 0.30), (24, 0.50), (48, 0.74)]
        cum = 0
        placed = False
        for cnt, rad in rings:
            if i < cum + cnt:
                k = i - cum
                ang = 6.2831853 * k / cnt
                c.home_x = math.cos(ang) * rad * self.aspect * 0.55
                c.home_y = math.sin(ang) * rad
                c.hue = (ang / 6.2831853 + 0.0) % 1.0
                c.color = _hsv_rgb(c.hue, 0.75, 0.95)
                c.level = (cum + k) % 6
                placed = True
                break
            cum += cnt
        if not placed:
            k = i - 96 + 12              # center cluster of 12
            c.home_x = (k % 3 - 1) * CARD_W * 2.2
            c.home_y = -(k // 3 - 1.5) * CARD_H * 1.6
            c.level = 2
        c.x = c.home_x
        c.y = c.home_y
        c.seated = True
        c.flying = False
        c.wscale = 1.0

    # ---------------- wall layout ----------------
    def _wall_layout(self, c, i):
        col = i % WALL_COLS
        row = i // WALL_COLS
        pat = self._last_pat
        if pat == 5:                    # COLUMNS: hue by column
            c.level = col % 6
        elif pat in (9, 10):            # SCATTER / NOISE: random hue
            c.level = random.randrange(6)
        else:
            c.level = row % 6
        span_x = 1.94 * self.aspect
        span_y = 1.12
        cw = span_x / WALL_COLS
        ch = span_y / WALL_ROWS
        # stretch width to fill the cell seamlessly; height fills
        # via row pitch (card ratio adjusts per cell)
        c.wscale = cw / CARD_W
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
            c.wscale = 1.0
            c.live = True
        self.splashes = []
        for c in self.cards:
            c.trail = []
            c.tsample = 0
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
    def _launch(self, c, energy, custom=None):
        c.flying = True
        c.seated = False
        c.bounces = 0
        c.air_t = 0.0          # stuck-guard timer restarts on launch
        if custom is None:
            # full random angle so arcs leave in any direction;
            # vertical component tempered so sweeps stay Gif-ish
            ang = random.uniform(0.0, 6.2831853)
            spd = random.uniform(0.5, 1.25) * energy
            c.vy = math.sin(ang) * spd * WALL_V_BIAS
            c.vx = math.cos(ang) * spd
        else:
            c.vy, c.vx = custom
        c.wscale = 1.0        # flight restores exact card ratio
        c.trail = [[c.x, c.y, c.wscale, 1.0, tuple(c.color)]]
        c.tsample = 0
        # color stays: its filter-level color, frozen

    def _pop_card(self, energy):
        seated = [c for c in self.cards
                  if c.live and c.seated and not c.flying]
        if not seated:
            return
        mode = getattr(self, "_last_mode", 0)
        c = random.choice(seated)
        if mode == 0:
            # classic win-screen launch: sequential, from wherever
            # the card sits, biased rightward with long multi-bounce
            # arcs (low vy, strong vx)
            c.vy = random.uniform(0.55, 1.05) * energy
            c.vx = random.uniform(0.65, 1.15) * energy
        else:
            # wall: fully random direction (handled in _launch)
            c.vy = c.vx = 0.0
        self._launch(c, energy, custom=None if mode != 0
                     else (c.vy, c.vx))

    def _splash(self, c, y=None):
        if len(self.splashes) < 16:
            self.splashes.append([c.x, (FLOOR_Y + 0.01) if y is None
                                  else y, 0.0,
                                  min(0.5 + abs(c.vy) * 0.5, 1.5),
                                  c.color])

    def _step(self, now, dt, mode, bass):
        aspect = WALL_X * self.aspect
        rest = min(BOUNCE_REST + MUSIC_REST * bass * 3.0, 0.995)
        wall_ws = _wall_wscale(self)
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
                        c.wscale = wall_ws
                        c.trail = []          # wipe held trail
                        c.tsample = 0
                # trail fades stay frozen until regeneration
                continue
            if c.flying:
                # principle 1: true ballistics
                c.vy -= GRAVITY * dt
                c.x += c.vx * dt
                c.y += c.vy * dt
                # STUCK GUARD (dan 2026-12-16): accumulate airtime;
                # a card stuck bouncing vertically in place (collisions
                # can cancel its vx) never reaches the exit margin and
                # can never be relaunched (only seated cards pop).
                # Send it home once airtime exceeds the cap; near-zero
                # horizontal speed triggers the recall sooner.
                c.air_t += dt
                if (c.air_t > self.max_air_t
                        or (c.air_t > 2.5
                            and abs(c.vx) < 0.05)):
                    c.x = c.home_x
                    c.y = c.home_y
                    c.vx = c.vy = 0.0
                    c.flying = False
                    c.seated = True
                    c.trail = []
                    c.tsample = 0
                    continue
                if c.y < FLOOR_Y:
                    c.y = FLOOR_Y
                    c.vy = abs(c.vy) * rest
                    c.bounces += 1
                    self._splash(c)
                if c.y > CEIL_Y:
                    c.y = CEIL_Y
                    c.vy = -abs(c.vy) * rest
                    c.bounces += 1
                    self._splash(c, CEIL_Y - 0.01)
                c.tsample += 1
                if c.tsample >= self._trail_step:
                    c.tsample = 0
                    if len(c.trail) < TRAIL_MAX:
                        c.trail.append([c.x, c.y, c.wscale,
                                        1.0, tuple(c.color)])
                    else:
                        c.trail.pop(0)
                        c.trail.append([c.x, c.y, c.wscale,
                                        1.0, tuple(c.color)])
                # fade trail points while the card is airborne
                k = dt / max(self._trail_fade, 1e-4)
                for pt in c.trail:
                    pt[3] = max(pt[3] - k, 0.0)
                if c.trail and c.trail[0][3] <= 0.0:
                    c.trail = [pt for pt in c.trail
                               if pt[3] > 0.0]
                if abs(c.x) > aspect * EXIT_MARGIN:
                    if mode == 2:
                        c.live = False
                        c.flying = False
                        c.regen = WALL_REGEN_S
                        # freeze the trail: rescale so the newest
                        # point holds at TRAIL_HELD_FADE
                        if c.trail:
                            top = c.trail[-1][3]
                            s = TRAIL_HELD_FADE / max(top, 1e-4)
                            for pt in c.trail:
                                pt[3] = min(pt[3] * s, 1.0)
                    elif c.bounces < 2:
                        # GAME: bounce off the side wall for the
                        # first couple of impacts, then let it go
                        c.x = math.copysign(aspect * EXIT_MARGIN, c.x)
                        c.vx = -abs(c.vx) * BOUNCE_REST \
                            if c.x > 0 else abs(c.vx) * BOUNCE_REST
                        c.bounces += 1
                        self._splash(c)
                    else:
                        c.x = c.home_x
                        c.y = c.home_y
                        c.flying = False
                        c.seated = True
                        c.trail = []
                        c.tsample = 0
                continue
            if mode == 2 and c.seated:
                # random micro-hops so the wall stays alive even at
                # silence; amplitude grows slightly with bass
                amp = 0.010 + 0.020 * bass
                if (c.hop_v == 0.0 and c.hop_y == 0.0
                        and random.random() < 0.8 * dt):
                    c.hop_v = amp * random.uniform(4.0, 7.0)
                if c.hop_v != 0.0 or c.hop_y > 0.0:
                    c.hop_v -= SEATED_GRAV * dt
                    c.hop_y += c.hop_v * dt
                    if c.hop_y < 0.0:
                        c.hop_y = 0.0
                        c.hop_v = 0.0
                c.y = c.home_y + c.hop_y
            elif mode == 0 and c.seated:
                if c.home_x in _eq_cols():
                    # EQ column: target height from band level
                    col = int(round((c.home_x - TAB_X0) / TAB_DX))
                    band = EQ_BANDS[col] if 0 <= col < 7 else 0
                    lvl = self._last_groups[band]
                    want = TAB_BASE + lvl * EQ_HEIGHT
                    # seat index determines ordering; lower sidx
                    # cards sit lower in the stack
                    target_y = min(want, TAB_BASE + c.sidx * TAB_DY)
                    c.y += (target_y - c.y) * min(1.0, 8.0 * dt)
                    if c.y < TAB_BASE - 0.001:
                        c.y = TAB_BASE
                    # hue cycles with its band energy
                    c.hue = (c.hue
                             + dt * (0.03 + 0.3 * lvl)) % 1.0
                    c.color = _hsv_rgb(c.hue, 0.55,
                                       0.75 + 0.25 * lvl)
                else:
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
                    c.hue = (c.hue
                             + dt * (0.03 + 0.25 * energy)) % 1.0
                    c.color = _hsv_rgb(c.hue, 0.55,
                                       0.75 + 0.25 * energy)
            elif mode == 1:
                # DRIFT: smooth glide; wall behavior per E mode
                # 0 = wrap through edges, 1 = cards only (wrap),
                # 2 = wall bounce, 3 = both
                drift_col = self._last_pat - 4
                c.x += c.vx * dt
                c.y += c.vy * dt
                if drift_col in (0, 1):
                    if c.x > aspect:
                        c.x = -aspect
                    elif c.x < -aspect:
                        c.x = aspect
                    if c.y > CEIL_Y:
                        c.y = FLOOR_Y
                    elif c.y < FLOOR_Y:
                        c.y = CEIL_Y
                else:
                    if c.x > aspect:
                        c.x = aspect
                        c.vx = -abs(c.vx)
                        self._splash(c)
                    elif c.x < -aspect:
                        c.x = -aspect
                        c.vx = abs(c.vx)
                        self._splash(c)
                    if c.y > CEIL_Y:
                        c.y = CEIL_Y
                        c.vy = -abs(c.vy)
                        self._splash(c, CEIL_Y - 0.01)
                    elif c.y < FLOOR_Y:
                        c.y = FLOOR_Y
                        c.vy = abs(c.vy)
                        self._splash(c)

        # gentle collisions (drift & flying only); in DRIFT, card
        # collisions only fire when E mode enables them (1 or 3)
        allow_card_hits = (mode != 1) or self._last_pat in (5, 7)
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
                if not allow_card_hits:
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
                if mode == 1 and len(self.splashes) < 16:
                    mx = (a.x + b.x) * 0.5
                    my = (a.y + b.y) * 0.5
                    self.splashes.append([mx, my, 0.0, 0.9,
                                          b.color])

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
        # PALETTE option (slot 1) drives the color set
        self.pal_id = int(round(app.mode_value(1))) % len(WALL_PALETTES)
        if self.pal_id != getattr(self, "_last_pal_id", -1):
            self._last_pal_id = self.pal_id
            self._recolor_all()
        self._ten = int(round(app.mode_value(4))) % 4
        self._yen = int(round(app.mode_value(5))) % 5   # TRAIL slot
        self._trail_fade = TRAIL_FADES[self._yen]
        # longer ladders sample more sparsely so the recorded
        # trail still spans the whole flight within TRAIL_MAX
        self._trail_step = TRAIL_SAMPLE_STEPS << self._yen
        rate = app.mode_value(3)              # R launch interval
        energy = ENERGY_MULT[self._ten]

        # E slot changed -> relayout / recolor / collision mode;
        # index interpreted per current mode (see _e_index)
        eraw = int(round(app.mode_value(2)))
        self._last_eraw = eraw
        pat = self._e_index(eraw, mode)
        if pat != self._last_pat:
            self._apply_pattern(pat, mode, now)

        if mode in (0, 2):
            self.pop_clock += dt
            eff_rate = rate
            if mode == 2:
                eff_rate *= 0.5               # wall pops faster
            # MUSIC reactions always on: louder bass = faster pops
            if rate > 0.001:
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
                    # prefer popping EQ columns when loud
                    self._pop_card(energy)

        if mode == 0:
            # EQ columns: loud bands push their TOP card off
            for col in range(7):
                band = EQ_BANDS[col]
                lvl = groups[band]
                if lvl > 0.75:
                    cx = TAB_X0 + col * TAB_DX
                    best = None
                    for c in self.cards:
                        if (c.live and c.seated and not c.flying
                                and abs(c.x - cx) < 0.05):
                            if best is None or c.y > best.y:
                                best = c
                    if best is not None:
                        self._launch(best, energy)

        self.sim_acc += dt
        # BOUNDED CATCH-UP (dan 2026-12-16): the old unbounded while
        # loop turned any stalled frame into a death spiral — a 250ms
        # frame queues 15 O(n^2) collision steps, making the next
        # frame slower still (observed: 8.6s frames, watchdog
        # force-exit while the render thread sat inside _step's pair
        # loop). Cap catch-up per frame and discard the backlog: the
        # sim briefly runs slow-motion after a stall instead of
        # freezing the render loop.
        n_steps = 0
        while self.sim_acc >= SIM_STEP and n_steps < SIM_MAX_CATCHUP:
            self.sim_acc -= SIM_STEP
            self._step(now, SIM_STEP, mode, bass)
            n_steps += 1
        if self.sim_acc > SIM_STEP:
            self.sim_acc = 0.0   # drop the backlog; don't carry it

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

        self._set(prog, "u_decay", DECAYS[1])   # fixed mid feedback
        self._set(prog, "u_aspect", self.aspect)
        self._set(prog, "u_mode",
                  mode := int(round(app.mode_value(0))) % 3)
        self._set(prog, "u_felt", FELT_RGB)
        # shader pattern only applies in WALL (effective E index);
        # other modes send 0 = plain colors
        epat = self._e_index(int(round(app.mode_value(2))), mode) \
            if mode == 2 else 0
        self._set(prog, "u_pat", float(PAT_IDS[min(epat, 6)]))
        span_x = 1.94 * self.aspect
        self._set(prog, "u_wcw", span_x / WALL_COLS)
        self._set(prog, "u_wch", 1.12 / WALL_ROWS)
        self._set(prog, "u_wsx", span_x)
        self._set(prog, "u_wsy", 1.12)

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
            card[idx, 2] = c.wscale     # 1.0 flying, cell-fit wall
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

        # pack recorded trails (oldest first so newer draw on top)
        nt = 0
        for c in self.cards:
            for pt in c.trail:
                if nt >= TRAIL_MAX:
                    break
                self._trb[nt, 0] = pt[0]
                self._trb[nt, 1] = pt[1]
                self._trb[nt, 2] = pt[2]
                self._trb[nt, 3] = pt[3]
                tc = pt[4]
                self._tcolb[nt, 0] = tc[0]
                self._tcolb[nt, 1] = tc[1]
                self._tcolb[nt, 2] = tc[2]
                self._tcolb[nt, 3] = 1.0
                nt += 1
        self._set(prog, "u_ntrail", nt)
        try:
            prog["u_card"].value = card
            prog["u_col"].value = col
            prog["u_splash"].value = sp
            prog["u_scol"].value = scol
            prog["u_trail"].value = self._trb
            prog["u_tcol"].value = self._tcolb
        except Exception:
            self._set(prog, "u_card",
                      tuple(tuple(card[i]) for i in range(N_CARDS)))
            self._set(prog, "u_col",
                      tuple(tuple(col[i]) for i in range(N_CARDS)))
            self._set(prog, "u_splash",
                      tuple(tuple(sp[i]) for i in range(16)))
            self._set(prog, "u_scol",
                      tuple(tuple(scol[i]) for i in range(16)))
            self._set(prog, "u_trail",
                      tuple(tuple(self._trb[i])
                            for i in range(TRAIL_MAX)))
            self._set(prog, "u_tcol",
                      tuple(tuple(self._tcolb[i])
                            for i in range(TRAIL_MAX)))
