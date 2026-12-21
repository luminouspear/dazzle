# tetrifall.py — TETRIS BRICKS, FIVE END-WORLD MODES
#
# Pieces fall from the top and land on the floor or the stack; each
# piece owns one of the five audio bands (its colorway pulses with
# that band). At count 1 the scene plays itself:
# the piece steers toward the emptiest landing spot and rotates on a
# timer, like a cautious player. Any full row clears and everything
# above drops (in every mode). End-world behavior is Q:
#
#   CLEAR     — the stack slides down at fall rate while new pieces
#               keep falling and land on its (descending) top
#   ENDLESS   — the filled layer freezes into the background, hue
#               inverted on alternate generations; new pieces fall in
#               front of it
#   GRAVITY   — each landing has a 10% chance to knock out every brick
#               below it in its columns; the knocked bricks tumble
#               down and out over time
#   FILLED    — the whole screen (no letterbox bars) is a permanent
#               mono grid; pieces build and wipe in front of it
#   PERPETUAL — pieces never land; switching in makes the existing
#               stack start falling at fall rate alongside the stream
#
# CONTROLS:
#   Q MODE    — CLEAR / ENDLESS / GRAVITY / FILLED / PERPETUAL
#   W COLOR   — ALL BANDS / LOW / LOW-MID / MID / HIGH-MID / HIGH / MONO
#   E LOOK    — FLAT / ROUND / BEVEL / 3D / PILLOW / OUTLINE /
#               GEM / PIXEL / CRACK / SKETCH (brick styles)
#   R RESPONSE— CHILL / NORMAL / HOT / WILD (band pulse + accel depth)
#   T SCALE   — TINY / MEDIUM / BIG / HUGE (brick size = board resolution)
#   Y COUNT   — 1 / 2 / 4 / 6 / 12 (simultaneous falling pieces)
#
from ..base import (Scene, COMMON_GLSL, INTERACT_UNIFORMS,
                    standard_opts, MODE, COLOR, BACKGROUND, RESPONSIVENESS,
                    contextual)

import math
import random
import struct

# ---- board (largest resolution sizes the cell buffer) ----------------------
CELL_MAX = 8192           # worst case: ultrawide HUGE grid
                          # (96x40) + full stack + 12 pieces
SCALE_ROWS = [13, 20, 30, 40]   # TINY/MEDIUM/BIG/HUGE: board rows;
                                # columns derive from the screen aspect
                                # so the grid ALWAYS spans the full width
COUNT_PRESETS = [1, 2, 4, 6, 12]        # simultaneous pieces: Y slot
SPAWN_PAUSE = 0.5          # pause after a landing before next spawn
REFILL_PAUSE = 0.15        # stagger between consecutive refills
SPAWN_ABOVE = 2            # rows above the well where pieces animate in
FILL_FRAC = 0.90           # occupied fraction that counts as "full"

# ---- responsiveness ----------------------------------------------------------
BASS_FALL_GAIN = 5.0       # UNUSED (fall speed no longer audio-modulated)
TRAIL_GAP = 0.05           # UNUSED (stamping is distance-based now)
TRAIL_STEP = 1.6           # cells fallen between trail snapshots; must
                           # exceed 2x the 0.5-cell brick extent so the
                           # ghost/live nearest-cell boundary always
                           # lands in the black gap BETWEEN bricks —
                           # inside that range it truncates brick faces
                           # (the V-notch warping artifact)
TRAIL_LIFE = 0.90          # trail ghost lifetime (s)
TRAIL_ALPHA = 0.55         # peak ghost brightness (x R)
IMPACT_T = 0.35            # impact ring lifetime (s)
IMPACT_RADIUS = 5.5        # impact ring max radius (cells)
IMPACT_GAIN = 1.1          # impact ring brightness (x strength)
BAND_PULSE = 0.55          # per-band brightness pulse depth (x R)
LAND_FLASH_T = 0.30        # landing flash duration (s)
LAND_FLASH_GAIN = 0.9      # landing flash brightness (x R)
CLEAR_FLASH_GAIN = 0.85    # line-clear brightness burst (x R)
EDGE_GLOW_MAX = 0.55       # max screen-edge glow at rms=1 (x R)
BAND_HUES = [0.02, 0.13, 0.55, 0.80, 0.45]
GRAVITY_KNOCK = 0.10       # chance a landing knocks out its columns
KNOCK_FALL_MULT = 1.5      # knocked-brick tumble speed vs fall rate

# ---- count-1 "player" AI ---------------------------------------------------
AI_TICK = 0.14              # seconds between AI decisions
W_LINES = 700.0            # completed lines reward (dominant)
W_HOLES = 420.0            # buried-hole penalty
W_BUMPY = 48.0             # surface bumpiness penalty
W_HEIGHT = 22.0            # stack height penalty
W_WELL = 14.0              # penalty: deep uncovered 1-wide well

# ---- look -------------------------------------------------------------------
SHOULDER_GAIN = 0.40
OUT_CEIL = 0.90
MASTER_GAIN = 0.95
LANDED_BRIGHT = 0.62       # bricks (falling, landed, knocked alike)
BG_BRIGHT = 0.34           # background-layer bricks (ENDLESS/FILLED)
BG_MONO_HUE = 0.58         # FILLED background brick hue
FLUSH_MARK = 1.0           # brightness for cells currently flushing

SHAPES = [
    [(0, 0), (1, 0), (2, 0), (3, 0)],        # I
    [(0, 0), (1, 0), (2, 0), (1, 1)],        # T
    [(0, 0), (1, 0), (2, 0), (0, 1)],        # J
    [(0, 0), (1, 0), (2, 0), (2, 1)],        # L
    [(0, 0), (1, 0), (1, 1), (2, 1)],        # S
    [(1, 0), (2, 0), (0, 1), (1, 1)],        # Z
    [(0, 0), (1, 0), (0, 1), (1, 1)],        # O
]

FRAG_SRC = """
#version 330
""" + INTERACT_UNIFORMS + """
in vec2 v_uv;
out vec4 frag;
""" + COMMON_GLSL + """

const float SHLD = """ + str(SHOULDER_GAIN) + """;
const float CEIL = """ + str(OUT_CEIL) + """;
const float BG_B     = """ + str(BG_BRIGHT) + """;

uniform sampler2D u_celtex;   // 1D: (cx, cy, hue, bright) per texel
                             // bright < 0 marks a BACKGROUND cell
uniform int  u_cell_n;
uniform float u_bw;           // board width in cells
uniform float u_gh;           // board height in cells
uniform float u_fill;         // FILLED mode: grid covers whole screen
uniform float u_bg_hue;       // FILLED backdrop hue (follows W mode)
uniform float u_look;         // 0 flat 1 round 2 bevel 3 3d
                              // 4 pillow 5 outline 6 gem 7 pixel
                              // 8 crack 9 sketch
uniform float u_impacts[20];  // 4 x (cx, cy, t0, strength, hue); t0 far
                              // past = inactive

vec3 hsv2rgb(float h, float s, float v) {
    vec3 k = mod(vec3(5.0, 3.0, 1.0) + h * 6.0, 6.0);
    return v - v * s * clamp(min(k, 4.0 - k), 0.0, 1.0);
}

void main() {
    vec2 uv = v_uv;
    // EVERY mode: the board spans the full screen. The CPU builds
    // exactly ceil(screen-aspect x rows) columns and hands that count
    // over as u_bw; the shader MUST use u_bw (not re-derive from the
    // aspect) or the two drift apart and edge bricks straddle cells.
    float bw = u_bw;
    float gh = u_gh;
    vec2 buv = uv;
    // board y: 0 at TOP (pieces fall down), so flip
    vec2 gc = vec2(buv.x * bw, (1.0 - buv.y) * gh);

    // black background. nothing else.
    vec3 col = vec3(0.0);

    // two-layer nearest search: foreground (bright > 0) wins over
    // background (bright < 0) — no blending of the layers.
    float bestF = 1e9;
    vec4 winF = vec4(0.0);
    float bestB = 1e9;
    vec4 winB = vec4(0.0);
    for (int i = 0; i < u_cell_n; i++) {
        vec4 c = texelFetch(u_celtex, ivec2(i, 0), 0);
        vec2 dd = abs(vec2(c.x, c.y) - gc);
        // square metric: squared Chebyshev distance. Matches the paint
        // gate so a brick's corners belong to it too (Euclidean
        // selection here was the second half of the round-corner bug).
        float dist2 = max(dd.x, dd.y) * max(dd.x, dd.y);
        if (c.w > 0.0) {
            if (dist2 < bestF) { bestF = dist2; winF = c; }
        } else {
            if (dist2 < bestB) { bestB = dist2; winB = c; }
        }
    }

    // foreground wins ONLY when its winning cell actually covers this
    // pixel; otherwise the background layer renders. (The previous
    // "any fg exists -> use fg" ternary made the whole screen black
    // wherever no fg brick was near, hiding the background grid.)
    vec4 bestC = winB;
    float best = bestB;
    if (bestF < 0.25) {          // cheb^2 of 0.5 = full square coverage
        bestC = winF;
        best = bestF;
    }

    // inside-cell gate on CHEBYSHEV distance (max axis offset < 0.5):
    // a true SQUARE test. The previous Euclidean gate (dist^2 < 0.46^2)
    // silently cropped every corner into a circle — that is why every
    // look looked round. ROUND below does its own radial alpha.
    vec2 bd2 = abs(vec2(gc.x - bestC.x, gc.y - bestC.y));
    float cheb = max(bd2.x, bd2.y);
    if (abs(bestC.w) > 0.01 && cheb < 0.50) {
        vec2 bd = bd2;
        float m = cheb;
        // local coords in the brick (-0.5..0.5)
        vec2 lp = vec2(gc.x - bestC.x, gc.y - bestC.y);
        float hue = fract(bestC.z + u_s[1]);
        vec3 brick = hsv2rgb(hue, 0.7, 1.0);
        float alpha = 0.0;
        float shade = 1.0;
        if (u_look < 0.5) {
            // FLAT: full square, thin aa edge
            alpha = smoothstep(0.50, 0.47, m);
        } else if (u_look < 1.5) {
            // ROUND: circle inscribed in the cell
            float r = length(lp);
            alpha = smoothstep(0.50, 0.42, r);
            shade = 1.0 - 0.25 * r;   // slight sphere shading
        } else if (u_look < 2.5) {
            // BEVEL: square with light top-left, dark bottom-right
            alpha = smoothstep(0.50, 0.47, m);
            float d = (lp.x - lp.y);          // -1..1 diagonal
            shade = 1.0 + 0.35 * clamp(d, -1.0, 1.0);
            // inner face slightly recessed
            float inner = smoothstep(0.36, 0.30, m);
            shade = mix(shade, 0.85 + 0.2 * clamp(d, -1.0, 1.0),
                        1.0 - inner * 0.4);
        } else if (u_look < 4.5) {
            // PILLOW: square with soft vertical shading (lit top,
            // shaded bottom) — the NES-block feel without hard bevels
            alpha = smoothstep(0.50, 0.47, m);
            float vgrad = 1.0 - clamp(lp.y + 0.5, 0.0, 1.0) * 0.55;
            shade = 0.75 + 0.55 * vgrad;
        } else if (u_look < 5.5) {
            // OUTLINE: square with a darker inset frame and bright core
            alpha = smoothstep(0.50, 0.47, m);
            float frame = smoothstep(0.50, 0.44, m)
                        * smoothstep(0.34, 0.40, m);
            shade = 1.0 - 0.55 * frame;
        } else if (u_look < 6.5) {
            // GEM: square with a bright diagonal facet — two triangles
            // meeting at the center, like a cut stone
            alpha = smoothstep(0.50, 0.47, m);
            float diag = lp.x + lp.y;          // -1..1
            float facet = step(diag, 0.0);     // which triangle
            shade = mix(1.35, 0.80, facet);
        } else if (u_look < 7.5) {
            // PIXEL: square with a stepped 2x2 inner shading — the
            // low-res dithered 8-bit look
            alpha = smoothstep(0.50, 0.47, m);
            vec2 q = step(vec2(0.0), lp);      // quadrant select
            float quad = q.x * 2.0 + q.y;
            shade = vec4(1.2, 0.9, 1.05, 0.85)[int(quad)];
        } else if (u_look < 8.5) {
            // CRACK: square with a jagged dark fissure from the top
            // edge wandering down (hashed per cell so it varies)
            alpha = smoothstep(0.50, 0.47, m);
            float wob = fract(sin(dot(bestC.xy, vec2(12.9898, 78.233)))
                              * 43758.5453);
            float crackX = (fract(wob * 7.0) - 0.5) * 0.4;
            float cdist = abs(lp.x - crackX * (0.5 - lp.y));
            float crack = smoothstep(0.05, 0.0, cdist)
                        * smoothstep(-0.5, 0.2, lp.y + 0.4);
            shade = 1.0 - 0.7 * crack;
        } else if (u_look < 9.5) {
            // SKETCH: square with a hand-drawn double contour — an
            // outer square and an inner one, slightly offset
            alpha = smoothstep(0.50, 0.47, m);
            float wob = fract(sin(dot(bestC.xy, vec2(93.989, 67.233)))
                              * 24634.6345);
            vec2 off1 = vec2(wob - 0.5, fract(wob * 3.0) - 0.5) * 0.08;
            float inner = max(abs(lp.x - off1.x), abs(lp.y - off1.y));
            float line1 = smoothstep(0.06, 0.02, abs(inner - 0.30));
            shade = 1.0 + 0.5 * line1;   // sketchy inner highlight
        } else {
            // PSEUDO-3D: front face shrunk, darker right+bottom walls
            alpha = smoothstep(0.50, 0.47, m);
            float face = step(max(abs(lp.x) + 0.10, abs(lp.y) + 0.10),
                              0.42);
            // extrusion walls: right wall when near right edge,
            // bottom wall when near bottom edge
            float rightW = smoothstep(0.30, 0.40, lp.x)
                         * smoothstep(0.44, 0.30, abs(lp.y));
            float downW = smoothstep(0.30, 0.40, -lp.y)
                        * smoothstep(0.44, 0.30, abs(lp.x));
            shade = mix(0.55, 1.0, face);           // walls dark
            shade = mix(shade, 1.25, rightW * 0.0); // keep it simple
            shade = mix(shade, 1.0, downW * 0.0);
            brick = brick * mix(0.55, 1.15, face);  // lit front face
        }
        col += brick * shade * alpha * abs(bestC.w);
    }
    float brickAlpha = 0.0;
    if (abs(bestC.w) > 0.01 && cheb < 0.50) {
        brickAlpha = 1.0;   // this pixel belongs to a brick face
    }

    // ---- impact rings ----
    // warm expanding ring at each landing point, strength already
    // carries R and the beat (packed on the CPU at hit time); the
    // ring color is the falling piece's own hue. Drawn ONLY over
    // background pixels: a brick interior must never change with
    // motion or impact, so the ring fades to nothing over bricks.
    if (brickAlpha < 0.05) {
    for (int i = 0; i < 4; i++) {
        vec2 ic = vec2(u_impacts[i * 5 + 0], u_impacts[i * 5 + 1]);
        float it0 = u_impacts[i * 5 + 2];
        float ist = u_impacts[i * 5 + 3];
        float ihue = u_impacts[i * 5 + 4];
        if (it0 <= -1.0e2) continue;       // inactive slot
        float age = (u_time - it0) / """ + str(IMPACT_T) + """;
        if (age < 0.0 || age > 1.0) continue;
        float r = length(gc - ic);
        float rad = age * """ + str(IMPACT_RADIUS) + """;
        // sharp expanding ring, softening as it grows
        float ring = smoothstep(rad + 0.8, rad, r)
                   * smoothstep(rad - 1.2, rad, r);
        float wobble = 1.0 + 0.18 * sin(r * 2.5 + age * 12.0);
        float e = ring * wobble * (1.0 - age) * ist;
        vec3 ringc = hsv2rgb(ihue, 0.55, 1.0);
        ringc = mix(ringc, vec3(1.0), 0.35);   // hotter core tone
        col += ringc * e * """ + str(IMPACT_GAIN) + """;
    }
    }

    col *= """ + str(MASTER_GAIN) + """ * clamp(u_s[3], 0.3, 2.0);
    col = col / (1.0 + SHLD * max(max(col.r, col.g), col.b));
    frag = vec4(clamp(col, vec3(0.0), vec3(CEIL)), 1.0);
}
"""

W_LABELS = ["ALL BANDS", "LOW", "LOW-MID", "MID", "HIGH-MID", "HIGH",
            "MONO"]
W_VALUES = [0.0, 1.0, 2.0, 3.0, 4.0, 5.0, 6.0]


class TetriFallScene(Scene):
    scene_id = "tetrifall"
    display_name = "Tetri-Fall"
    FRAG_SRC = FRAG_SRC
    default_params = (1.0, 0.55, 0.5, 1.0)

    # class-level fallback: cached/reloaded scene instances predating
    # the even-spacing scheduler would lack _next_spawn entirely
    # (their __init__ ran before it existed), causing AttributeError.
    _next_spawn = -10.0

    OPTS = standard_opts(
        MODE("MODE", ["CLEAR", "ENDLESS", "GRAVITY", "FILLED", "PERPETUAL"],
             [0.0, 1.0, 2.0, 3.0, 4.0]),
        color=COLOR("COLOR", W_LABELS, W_VALUES),
        background=BACKGROUND("LOOK",
                              ["FLAT", "ROUND", "BEVEL", "3D",
                               "PILLOW", "OUTLINE", "GEM", "PIXEL",
                               "CRACK", "SKETCH"],
                              [float(i) for i in range(10)]),
        extra4=contextual("SCALE", ["TINY", "MEDIUM", "BIG", "HUGE"],
                          [0.0, 1.0, 2.0, 3.0]),
        extra5=contextual("COUNT", ["1", "2", "4", "6", "12"],
                          COUNT_PRESETS),
    )

    def __init__(self):
        super().__init__()
        self.mode = 0
        self.board = {}        # foreground stack: (x, y) -> (hue, band)
        self.bg_layers = []    # ENDLESS: frozen generations, newest last;
                               # each dict (x, y) -> (hue, band)
        self.bg_gen = 0        # ENDLESS generation parity
        self.pieces = []       # active falling [xs, ys_float, hue, band]
        self.knocked = []      # GRAVITY tumbling [x, y_float, hue, band]
        self.trail = []        # after-images: [x, y, hue, born, boost]
        self._impacts = []     # landing rings: [cx, cy, t0, strength, hue]
        self.bag = []
        self.flushing = False
        self.flush_off = 0.0   # stack-down offset during CLEAR flush
        self._land_t = -10.0
        self._flash_t = -10.0     # last landing for flash burst
        self._clear_flash_t = -10.0
        self._spawn_hold = False
        self._hold_until = -10.0   # no spawns during flush + 1s settle
        self._cm = 0
        self._band_rr = 0
        self._mode_prev = -1
        self._ai_t = -10.0
        self._plan = None      # (target_px, target_rel_cells) for AI
        self._next_spawn = -10.0   # even-spacing spawn scheduler clock
        self._ctx = None
        self._tex = None
        self._gh = SCALE_ROWS[1]                 # MEDIUM default
        self._bw = 24
        self._scale_i = 1
        self._last_aspect = None

    def program(self, ctx):
        self._ctx = ctx
        return super().program(ctx)

    # ---- pieces -------------------------------------------------------
    def _schedule_next_spawn(self, now, speed, target_n):
        """Even-spacing spawn clock: the next piece enters after one
        count-th of the time a piece takes to cross the board. Faster
        music -> shorter intervals; count 12 -> 12 evenly spaced
        entries instead of a 0.15 s trickle."""
        if target_n <= 1 or speed <= 0.01:
            self._next_spawn = now + SPAWN_PAUSE   # count 1: classic gap
            return
        crossing = self._gh / speed                # s to fall the board
        self._next_spawn = now + max(0.08, crossing / target_n)

    def _next_shape(self):
        if not self.bag:
            self.bag = list(range(len(SHAPES)))
            random.shuffle(self.bag)
        return SHAPES[self.bag.pop()]

    def _spawn(self, band):
        self._plan = None
        shape = self._next_shape()
        if self._cm == 0:
            hue = BAND_HUES[band]
        elif 1 <= self._cm <= 5:
            hue = BAND_HUES[self._cm - 1]
        else:
            hue = 0.33
        if self.mode == 1 and self.bg_gen % 2 == 1:
            hue = (hue + 0.5) % 1.0    # ENDLESS odd generation: inverted
        wshape = max(dx for dx, dy in shape) + 1
        # avoid columns already occupied by airborne pieces so spawns
        # never overlap each other
        taken = set()
        for other in self.pieces:
            for ox in other[0]:
                taken.add(int(ox))
        px = None
        for _ in range(12):
            cand = random.randrange(0, max(1, self._bw - wshape + 1))
            if not any(cand <= c < cand + wshape for c in taken):
                px = cand
                break
        if px is None:
            px = random.randrange(0, max(1, self._bw - wshape + 1))
        # tempo-scaled spawn stagger: faster music -> wider vertical
        # spread between simultaneous pieces, so a batch never spawns
        # (and therefore never lands) in lockstep.
        sp = max(0.0, float(getattr(self, "_last_speed", 3.0)))
        stagger = SPAWN_ABOVE + random.uniform(0.0, 3.0 + 4.0 * min(
            1.0, sp / 10.0))
        self.pieces.append([[px + dx for dx, dy in shape],
                            [float(dy) - stagger for dx, dy in shape],
                            hue, band])

    def _fits(self, xs, ys):
        for x, y in zip(xs, ys):
            if not (0 <= int(x) < self._bw and 0 <= int(y) < self._gh):
                return False
            if (int(x), int(y)) in self.board:
                return False
        return True

    def _rotate_piece(self, piece):
        """90deg CW (y-down). Never lets the piece rise."""
        xs, ys, hue, band = piece[:4]
        bx, by = min(xs), min(ys)
        # round(), not int(): int() truncates, merging cells whose
        # fractional positions differ by <1 (the "lost squares" bug)
        rel = [(int(round(x - bx)), int(round(y - by)))
               for x, y in zip(xs, ys)]
        rot = self._normalize([(
            max(dy for _, dy in rel) - dy, dx) for dx, dy in rel])
        if sorted(rot) == sorted(rel):
            return                      # symmetric piece (O): no-op
        ny0 = min(by + dy for dx, dy in rot)
        if ny0 < by:
            return                      # never move the piece upward
        nx = [bx + dx for dx, dy in rot]
        ny = [by + dy for dx, dy in rot]
        # cells are on the integer lattice after a rotation: rebuild
        # from the UNIQUE rel set so a piece can never lose/gain cells
        uniq = sorted(set(rot))
        if len(uniq) != 4:
            return                      # degenerate: abort rotation
        for shift in (0, -1, 1, -2, 2):
            cand_x = [bx + shift + dx for dx, dy in uniq]
            cand_y = [float(by + dy) for dx, dy in uniq]
            if self._fits(cand_x, cand_y):
                piece[0] = cand_x
                piece[1] = cand_y
                return

    def _steer_piece(self, piece):
        """Nudge one column toward the emptier landing slot."""
        xs, ys, hue, band = piece[:4]

        def occupancy(dx):
            n = 0
            for x, y in zip(xs, ys):
                cx = int(x) + dx
                if not (0 <= cx < self._bw):
                    return 999
                for yy in range(max(0, int(y)), self._gh):
                    if (cx, yy) in self.board:
                        n += 1
                        break
            return n

        left, right = occupancy(-1), occupancy(1)
        if left == 999 and right == 999:
            return
        if left == right:
            dx = random.choice((-1, 1))
        else:
            dx = -1 if left < right else 1
        cand = [x + dx for x in xs]
        if self._fits(cand, ys):
            piece[0] = cand

    def _landed_under(self, xs, ys, foff=0.0):
        """Support check. foff: flush offset — stack cells are drawn at
        y + foff and the floor descends with them, so both the piece
        and the stack live in the shifted frame during a flush."""
        for x, y in zip(xs, ys):
            iy = int(round(y - foff))
            if iy >= self._gh - 1:
                return True
            if (int(x), iy + 1) in self.board:
                return True
        return False

    def _clear_lines(self):
        """Global rule: full rows clear and everything above drops."""
        rows = {}
        for (x, y) in self.board:
            rows[y] = rows.get(y, 0) + 1
        full = sorted(y for y, n in rows.items() if n >= self._bw)
        if full:
            import time as _t
            self._clear_flash_t = _t.perf_counter()
        for y in full:
            self.board = {(x, yy + 1 if yy < y else yy): v
                          for (x, yy), v in self.board.items()
                          if yy != y}
        return len(full)

    def _filled(self):
        return len(self.board) >= FILL_FRAC * self._bw * self._gh

    def _begin_flush(self):
        self.flushing = True
        self.flush_off = 0.0
        self._spawn_hold = True

    def on_clear_key(self, app):
        """SPACE in a clearing mode (CLEAR/GRAVITY/FILLED): start the
        same flush a board-full triggers. ENDLESS/PERPETUAL return
        False so the global clear-canvas binding applies."""
        if self.mode in (0, 2, 3) and not self.flushing:
            self._begin_flush()
            import time as _t
            now = _t.perf_counter() - app.t0    # scene clock
            self._clear_flash_t = now
            self._next_spawn = now + 1.0
            self._hold_until = now + 1.0
            return True
        return False

    def _max_bg_layers(self):
        return max(1, (CELL_MAX - 200) // (self._bw * self._gh))

    def _endless_freeze(self):
        # freeze this generation as a NEW background layer (accumulates
        # — nothing blinks away); hue inverted on odd generations.
        inv = 0.5 * (self.bg_gen % 2)
        layer = {(x, y): ((hue + inv) % 1.0, band)
                 for (x, y), (hue, band) in self.board.items()}
        self.bg_layers.append(layer)
        while len(self.bg_layers) > self._max_bg_layers():
            self.bg_layers.pop(0)     # retire the oldest generation
        self.bg_gen += 1
        self.board = {}

    def _gravity_knock(self, xs):
        """Knock out the columns below the landed piece; the bricks
        tumble down and out over time."""
        for x in set(int(x) for x in xs):
            for y in range(self._gh):
                cell = self.board.pop((x, y), None)
                if cell is not None:
                    self.knocked.append([float(x), float(y),
                                         cell[0], cell[1]])

    def _convert_stack_to_drift(self):
        """PERPETUAL switch-in: the existing stack starts falling."""
        for (x, y), (hue, band) in self.board.items():
            self.knocked.append([float(x), float(y), hue, band])
        self.board = {}

    def _stamp_trail(self, now, resp):
        """Distance-based trail: a piece leaves a ghost only after it
        has fallen TRAIL_STEP cells since its last stamp. Ghost cells
        are snapped to the lattice so each renders as a clean whole
        brick, and the step exceeds the 1-cell brick extent so the
        ghost/live nearest-cell boundary always lands in black space
        (never truncating a brick face)."""
        beat = float(getattr(self._ctx_app, "last_beat", 0.0) or 0.0)
        boost = resp * (0.55 + 0.85 * beat)
        # prune dead ghosts
        self.trail = [g for g in self.trail
                      if now - g[3] < TRAIL_LIFE]
        for piece in self.pieces:
            xs, ys, hue, band = piece[:4]
            top = min(ys)
            last = piece[4] if len(piece) > 4 else None
            if last is not None and (top - last) < TRAIL_STEP:
                continue
            for x, y in zip(xs, ys):
                ix, iy = int(round(x)), int(round(y))
                if 0 <= iy < self._gh:
                    self.trail.append([float(ix), float(iy), hue,
                                       now, boost])
            if len(piece) > 4:
                piece[4] = top
            else:
                piece.append(top)
        # hard cap: ghosts are transient
        if len(self.trail) > 400:
            self.trail = self.trail[-400:]

    def _sync_board_width(self):
        """Board spans the FULL screen width in every mode: columns
        = ceil(screen aspect x rows). Re-run when the aspect changes
        (window resize / monitor switch) — that restarts the build,
        which is unavoidable since a stack can't reflow."""
        try:
            w, h = self._fb_size
        except Exception:
            w, h = 1280, 800
        aspect = w / max(1, h)
        if (self._last_aspect is not None
                and abs(aspect - self._last_aspect) < 0.001):
            return
        self._last_aspect = aspect
        import math as _m
        want_bw = max(12, int(_m.ceil(aspect * self._gh)))
        if want_bw != self._bw:
            self._bw = want_bw
            self.board.clear()
            self.bg_layers = []
            self.pieces = []
            self.knocked = []
            self.trail = []
            self._impacts = []
            self.bag = []
            self.flushing = False
            self.flush_off = 0.0

    def _ensure_filled_bg(self):
        """FILLED mode: permanent mono grid covering the WHOLE screen
        (square cells, no letterbox bars)."""
        fbw = self._bw            # already aspect-derived (full width)
        want = {(x, y): (BG_MONO_HUE, 2)
                for x in range(fbw)
                for y in range(self._gh)}
        if not self.bg_layers or want.keys() != self.bg_layers[-1].keys():
            self.bg_layers = [want]

    # ---- count-1 Tetris AI ----
    def _normalize(self, cells):
        bx = min(x for x, y in cells)
        by = min(y for x, y in cells)
        return [(x - bx, y - by) for x, y in cells]

    def _rotations(self, rel):
        """The four y-down CW rotations of a normalized shape."""
        out = [rel]
        cur = rel
        for _ in range(3):
            maxy = max(dy for dx, dy in cur)
            rot = [(maxy - dy, dx) for dx, dy in cur]
            rot = self._normalize(rot)
            cur = rot
            out.append(cur)
        return out

    def _column_tops(self):
        """First free y per column (smaller = taller stack)."""
        tops = [self._gh] * self._bw
        for (x, y) in self.board:
            if y < tops[x]:
                tops[x] = y
        return tops

    def _compute_plan(self, piece):
        """Evaluate every rotation x column placement, pick the best
        (lines made, holes avoided, flat surface, low stack)."""
        xs, ys, hue, band = piece[:4]
        rel0 = self._normalize([(int(x), int(y)) for x, y in zip(xs, ys)])
        rots = self._rotations(rel0)
        tops = [int(t) for t in self._column_tops()]
        rowc = {}
        for (x, y) in self.board:
            rowc[y] = rowc.get(y, 0) + 1
        best = None
        for ri, rel in enumerate(rots):
            w = max(dx for dx, dy in rel) + 1
            dy_cols = {}
            for dx, dy in rel:
                dy_cols.setdefault(dx, []).append(dy)
            for px in range(0, self._bw - w + 1):
                # resting gy: every column's lowest cell sits on its top
                gy = 0
                for dx, dys in dy_cols.items():
                    bot = max(dys)
                    gy = max(gy, tops[px + dx] - bot - 1)
                cells = [(px + dx, gy + dy) for dx, dy in rel]
                if any(y < 0 for x, y in cells):
                    continue                  # would poke above ceiling
                # lines made
                newrows = {}
                for x, y in cells:
                    newrows[y] = newrows.get(y, 0) + 1
                lines = sum(1 for y, add in newrows.items()
                            if rowc.get(y, 0) + add >= self._bw)
                # resulting column heights
                heights = tops[:]
                for dx, dys in dy_cols.items():
                    heights[px + dx] = gy + min(dys)
                # holes: empty cells below each column's top
                holes = 0
                for cx in range(self._bw):
                    seen = 0
                    for cy in range(heights[cx], self._gh):
                        if (cx, cy) in self.board:
                            seen += 1
                    holes += (self._gh - heights[cx]) - seen
                bump = sum(abs(heights[i] - heights[i + 1])
                           for i in range(self._bw - 1))
                mh = self._gh - min(heights)
                # near-complete rows: nudge the AI to keep stacking
                # toward flushes instead of leaving ragged rows
                near = sum(1 for y, add in newrows.items()
                           if rowc.get(y, 0) + add >= self._bw - 2)
                # deepest 1-wide well AFTER this placement (covered by
                # a piece = gone from the count). Deep uncovered wells
                # are future I-piece droughts: penalize.
                well = 0
                for cx in range(self._bw):
                    lh = heights[cx - 1] if cx > 0 else self._gh
                    rh = heights[cx + 1] if cx + 1 < self._bw else self._gh
                    cover = min(lh, rh) - heights[cx]
                    if cover > well:
                        well = cover
                score = (lines * W_LINES + near * 40.0
                         - holes * W_HOLES
                         - bump * W_BUMPY - mh * W_HEIGHT
                         - well * W_WELL)
                if best is None or score > best[0]:
                    best = (score, ri, px, rel)
        if best is None:
            return None
        return (best[1], best[2], best[3])   # (rot_idx, px, rel)

    def _ai_step(self, piece):
        """One AI decision: rotate toward plan, then glide to column."""
        if self._plan is None:
            self._plan = self._compute_plan(piece)
            if self._plan is None:
                return
        _, tpx, trel = self._plan
        xs, ys, hue, band = piece[:4]
        rel_now = self._normalize(list(zip(xs, ys)))
        if rel_now != trel:
            self._rotate_piece(piece)
            return
        cx = min(xs)
        if cx < tpx:
            cand = [x + 1 for x in xs]
            if self._fits(cand, piece[1]):
                piece[0] = cand
        elif cx > tpx:
            cand = [x - 1 for x in xs]
            if self._fits(cand, piece[1]):
                piece[0] = cand
        else:
            self._plan = None        # in position: let it drop

    def _pick_band(self):
        if self._cm == 0:
            band = self._band_rr % 5
            self._band_rr += 1
        elif 1 <= self._cm <= 5:
            band = self._cm - 1
        else:
            band = 0
        return band

    def update_cpu(self, app, vals, dt, now):
        mode = int(round(app.mode_value(0))) % 5
        self._cm = int(round(app.mode_value(1))) % len(W_LABELS)
        look_i = int(round(app.mode_value(2))) % 10
        self._look = look_i
        resp = max(0.3, float(app.mode_value(3)))
        si = int(round(app.mode_value(4))) % len(SCALE_ROWS)
        # slot value IS the count (UI stores preset values 1/2/4/6/12);
        # stale values from older builds snap to the nearest preset
        raw = float(app.mode_value(5))
        target_n = min(COUNT_PRESETS,
                       key=lambda c: abs(c - max(1.0, raw)))

        try:
            self._fb_size = app.win.get_framebuffer_size()
        except Exception:
            self._fb_size = (1280, 800)
        self._ctx_app = app

        # board geometry: full-width, aspect-derived
        if si != self._scale_i:
            self._scale_i = si
            self._gh = SCALE_ROWS[si]
            self._last_aspect = None       # force recompute + wipe
        self._sync_board_width()

        # ---- mode change bookkeeping ----
        if mode != self._mode_prev:
            if mode == 4 and self._mode_prev != -1:
                self._convert_stack_to_drift()   # stack starts falling
            if mode == 3:
                self._ensure_filled_bg()
            elif mode != 1:
                self.bg_layers = []
            self._mode_prev = mode
        self.mode = mode

        # ---- FILLED backdrop ----
        if mode == 3:
            self._ensure_filled_bg()
        elif mode != 1:
            self.bg_layers = []   # other modes carry no backdrop

        # fall rate derives from audio tempo: idle (bpm 0) = 3/10,
        # slow music (<=70 bpm) = 1/10, reaches 10/10 at ~140 bpm
        # (steeper than the old 160-bpm ramp: pieces used to crawl).
        # The score IS rows/sec.
        bpm = float(getattr(app, "audio_bpm", 0.0) or 0.0)
        if bpm <= 0.0:
            tempo_score = 3.0
        else:
            tempo_score = 1.0 + 9.0 * min(1.0, max(0.0,
                                                   (bpm - 70.0) / 70.0))
        speed = tempo_score
        # GLOBAL PACE (dan): the bpm->rows/s ramp bottoms out too low —
        # a 100 bpm track maps to ~4.9 rows/s which crawls on a 30-row
        # board. Scale the whole curve up so idle is ~5 rows/s and a
        # 140 bpm track hits ~16.
        speed = speed * 1.6
        self._last_speed = speed
        try:
            spd = float(app.vis["params"].get("speed", 1.0))
        except Exception:
            spd = 1.0
        speed = speed * max(0.1, min(3.0, spd))
        if mode == 4 and target_n != 1:
            speed *= 2.0                     # PERPETUAL double rate

        # ---- knocked bricks tumble down and out (all modes) ----
        if self.knocked:
            for k in self.knocked:
                k[1] += speed * KNOCK_FALL_MULT * dt
            self.knocked = [k for k in self.knocked
                            if k[1] < self._gh + 1]

        # ---- playful mid-fall rotation: in multi-piece modes a piece
        # has a 5% per-second chance to spin while falling (never the
        # square O piece; never in count-1 where the AI owns rotation).
        # Roll once per decision tick per piece.
        if target_n != 1 and self.pieces and not self.flushing:
            if now - self._ai_t >= AI_TICK:
                self._ai_t = now
                for piece in self.pieces:
                    rel = sorted(set(zip(piece[0], piece[1])))
                    if len(rel) < 4:
                        continue          # degenerate: skip
                    bx = min(x for x, y in rel)
                    by = min(y for x, y in rel)
                    if (max(x for x, y in rel) - bx == 1
                            and max(y for x, y in rel) - by == 1):
                        continue          # O piece: 2x2, skip
                    if random.random() < 0.05 * AI_TICK:
                        self._rotate_piece(piece)

        # ---- CLEAR/GRAVITY flush: stack slides out; pieces keep
        # falling and land on its descending top. The flush descends at
        # LEAST the fastest current piece fall (incl. band accel), so a
        # falling piece can never collide with the descending floor.
        if self.flushing:
            fastest = speed
            self.flush_off += fastest * dt
            gone = [k for k in self.board
                    if k[1] + self.flush_off >= self._gh]
            for k in gone:
                del self.board[k]
            if not self.board:
                self.flushing = False
                self.flush_off = 0.0
                self._land_t = now
                self._next_spawn = now + 1.0   # settle beat after the drop
                self._hold_until = now + 1.0   # settle beat after the drop

        # ---- PERPETUAL: pieces never land ----
        if mode == 4:
            if (len(self.pieces) < target_n
                    and now >= self._hold_until
                    and now >= self._next_spawn):
                self._spawn(self._pick_band())
                self._schedule_next_spawn(now, speed, target_n)
                return
            survivors = []
            self._stamp_trail(now, resp)
            for piece in self.pieces:
                xs, ys, hue, band = piece[:4]
                fall = speed
                piece[1] = [y + fall * dt for y in ys]
                if min(piece[1]) < self._gh + 2:
                    survivors.append(piece)
            self.pieces = survivors
            return

        # ---- count-1 Tetris AI: evaluate placements, rotate + steer
        # the piece toward the best one on a decision clock ----
        if target_n == 1 and self.pieces and not self.flushing:
            if now - self._ai_t >= AI_TICK:
                self._ai_step(self.pieces[0])
                self._ai_t = now

        # ---- hard cap: at count 1 exactly one piece may exist ----
        if target_n == 1 and len(self.pieces) > 1:
            self.pieces = self.pieces[:1]

        # ---- refill: EVEN-SPACING scheduler (dan). The old trickle
        # spawned one piece every REFILL_PAUSE (0.15 s), which made a
        # full wave arrive near-lockstep. Pieces now spawn at intervals
        # of (board-crossing time / count), so each wave spreads evenly
        # across the whole fall and the interval shrinks automatically
        # as the music speeds up. Spawn stagger in _spawn adds the
        # random jitter on top. Held during flushes + 1s settle. ----
        if (len(self.pieces) < target_n
                and now >= self._hold_until
                and now >= self._next_spawn):
            self._spawn(self._pick_band())
            self._schedule_next_spawn(now, speed, target_n)
            return

        # ---- advance and land pieces. During a flush pieces free-fall
        # in the NORMAL screen frame (always visible from the top) and
        # do not land until the flush is done. ----
        survivors = []
        self._stamp_trail(now, resp)
        for piece in self.pieces:
            xs, ys, hue, band = piece[:4]
            fall = speed
            piece[1] = [y + fall * dt for y in ys]
            if self.flushing:
                if min(piece[1]) < self._gh + 2:
                    survivors.append(piece)
                continue
            if self._landed_under(piece[0], piece[1]):
                landed_top = False
                for x, y in zip(piece[0], piece[1]):
                    iy = int(round(y))
                    if iy < 0:
                        landed_top = True   # could not fit: board full
                        continue
                    iy = min(self._gh - 1, iy)
                    self.board[(int(x), iy)] = (piece[2], piece[3])
                if mode == 2 and random.random() < GRAVITY_KNOCK:
                    self._gravity_knock(piece[0])
                if landed_top or self._filled():
                    if mode == 1:
                        self._endless_freeze()
                    else:
                        self._begin_flush()
                self._land_t = now
                self._flash_t = now   # juice: landing flash
                self._flash_x = sum(xs) / len(xs)   # flash center col
                # impact effect: strength rides R and the beat AT hit time
                beat = float(getattr(app, "last_beat", 0.0) or 0.0)
                self._impacts.append([
                    sum(xs) / len(xs),
                    max(y for y in piece[1] if y < self._gh)
                    if any(y < self._gh for y in piece[1]) else self._gh - 1.0,
                    now,
                    resp * (0.6 + 0.8 * beat),
                    piece[2],
                ])
                if len(self._impacts) > 8:
                    self._impacts = self._impacts[-8:]
            else:
                survivors.append(piece)
        self.pieces = survivors

        # ---- global rule: full rows clear, above drops ----
        if not self.flushing:
            self._clear_lines()

    def bind_uniforms(self, prog, app, vals, data, now):
        super().bind_uniforms(prog, app, vals, data, now)
        resp = max(0.3, float(app.mode_value(3)))
        now_age = now - getattr(self, "_flash_t", -10.0)
        land_flash = (max(0.0, 1.0 - now_age / LAND_FLASH_T)
                      * LAND_FLASH_GAIN * resp) if now_age < LAND_FLASH_T else 0.0
        clear_age = now - getattr(self, "_clear_flash_t", -10.0)
        clear_flash = (max(0.0, 1.0 - clear_age / LAND_FLASH_T)
                       * CLEAR_FLASH_GAIN * resp) if clear_age < LAND_FLASH_T else 0.0
        land_x = getattr(self, "_flash_x", None)
        cells = []
        # background layers: NEGATIVE bright marks them for the shader;
        # every frozen generation stays, older ones dimmer (0.72^n)
        # FILLED backdrop hue follows the W color mode (band hues for
        # band modes, mono hue otherwise) so the wall never stays
        # stuck on one color
        bg_hue_override = None
        if self.mode == 3:
            if self._cm == 0:
                bg_hue_override = ("band",)
            elif 1 <= self._cm <= 5:
                bg_hue_override = ("hue", BAND_HUES[self._cm - 1])
            else:
                bg_hue_override = ("hue", 0.33)
        for li, layer in enumerate(self.bg_layers):
            age = len(self.bg_layers) - 1 - li
            dim = BG_BRIGHT * (0.72 ** age)
            for (x, y), (hue, band) in layer.items():
                h = hue
                if bg_hue_override is not None:
                    if bg_hue_override[0] == "band":
                        h = BAND_HUES[min(4, x * 5 // max(1, self._bw))]
                    else:
                        h = bg_hue_override[1]
                cells.append((float(x) + 0.5, float(y) + 0.5, h, -dim))
        # flushing stack: shifted down by the flush offset
        foff = self.flush_off if self.flushing else 0.0
        for (x, y), (hue, band) in self.board.items():
            fy = y + foff
            if fy < self._gh:
                lvl = vals[band] if band < len(vals) else 0.0
                bright = FLUSH_MARK if self.flushing else \
                    LANDED_BRIGHT * (1.0 + BAND_PULSE * lvl * resp)
                # landing flash: radial boost around the land point
                if land_flash > 0.0 and land_x is not None:
                    dcol = abs(x - land_x)
                    boost = land_flash * max(0.0, 1.0 - dcol / 6.0)
                    bright += boost
                # clear flash: brightened burst over everything (short)
                bright += clear_flash * 0.6
                cells.append((float(x) + 0.5, fy + 0.5, hue, bright))
        # falling pieces: ALWAYS the normal screen frame, so a piece
        # that spawns during a flush enters at the top of the screen
        for piece in self.pieces:
            xs, ys, hue, band = piece[:4]
            lvl = vals[band] if band < len(vals) else 0.0
            # falling bricks read EXACTLY like landed ones: same base
            # brightness and same band pulse, so motion changes nothing
            bright = LANDED_BRIGHT * (1.0 + BAND_PULSE * lvl * resp)
            bright += clear_flash * 0.3
            for x, y in zip(xs, ys):
                if -1.0 < y < self._gh:
                    cells.append((float(x) + 0.5, y + 0.5, hue, bright))
        # tumbling knocked bricks
        for k in self.knocked:
            cells.append((k[0] + 0.5, k[1] + 0.5, k[2], LANDED_BRIGHT))
        # after-image trail ghosts (fade out over their life; brightness
        # was stamped with R x beat at birth). NEGATIVE bright = the
        # background layer: live/landed bricks (foreground) always win
        # their full extent, so a ghost can never alter a brick
        # interior — it only shows in the black around it.
        for gx, gy, ghue, born, boost in reversed(self.trail):
            age = now - born
            if age >= TRAIL_LIFE:
                continue
            fade = 1.0 - age / TRAIL_LIFE
            b = TRAIL_ALPHA * fade * fade * fade * boost
            cells.append((gx + 0.5, gy + 0.5, ghue, -b))
        cells = cells[:CELL_MAX]
        flat = []
        for cx, cy, hue, bright in cells:
            flat += [cx, cy, hue, bright]
        flat += [0.0, 0.0, 0.0, 0.0] * (CELL_MAX - len(cells))
        data_bytes = struct.pack("<%df" % len(flat), *flat)
        if self._tex is None:
            self._tex = self._ctx.texture((CELL_MAX, 1), 4, dtype="f4")
            self._tex.filter = (self._ctx.NEAREST, self._ctx.NEAREST)
        self._tex.write(data_bytes)
        self._tex.use(0)
        self._set(prog, "u_celtex", 0)
        self._set(prog, "u_cell_n", len(cells))
        self._set(prog, "u_bw", float(self._bw))
        self._set(prog, "u_gh", float(self._gh))
        self._set(prog, "u_fill", 1.0 if self.mode == 3 else 0.0)
        self._set(prog, "u_look",
                  float(getattr(self, "_look", 0)))
        # impact rings: pack up to 4 as (cx, cy, t0, strength, hue);
        # stale entries pruned on the CPU each frame. Strength carries
        # R x beat and hue the piece's color, both packed at hit time.
        self._impacts = [im for im in self._impacts
                         if now - im[2] < IMPACT_T]
        imp = [[0.0, 0.0, -1.0e3, 0.0, 0.0]] * 4
        for i, (cx, cy, t0, strength, hue) in enumerate(
                self._impacts[:4]):
            imp[i] = [cx, cy, t0, strength, hue]
        imp_flat = [v for row in imp for v in row]
        self._set(prog, "u_impacts", imp_flat)
