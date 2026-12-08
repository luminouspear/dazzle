# dazzle/scenes/dots.py
# 28: DOTS — fields of soft blobs bound to invisible cells, dressed in
# curated pop-art palettes. Each dot belongs to its own frequency band
# and responds to that band rather than the whole board pulsing at
# once, so the scene breathes in patches instead of flashing.
#
# CONTROLS:
#   Q KIND     — SMALL / MED / LARGE / SWIRL / ANGLE / RADIAL
#   W RECOLOR  — action: roll a new curated palette (TRIAD / DENIM /
#                OLIVE / DUO / SEPIA)
#   E BACKDROP — CANDY / PLASMA / DRIFT
#   R RESPONSE — ZEN / CALM / STEADY / LIVELY / HOT
#   T SHAPE    — DOT / DIAMOND / SQUARE / STAR / FLOWER /
#                RAND ALL (all dots re-roll shape together on the
#                beat) / RAND BANDS (one band group re-rolls its
#                shape per beat)
#   Y MOVEMENT — FIXED / SCROLL / STAGGER
#
# NOTE: OPTS is index-aligned to the MODE_KEYS letters (Q=0 W=1 E=2
# R=3 T=4 Y=5). W is claimed by ACTIONS, so slot 1 is a placeholder.
import math
import random

import pyglet
from pyglet.window import key as K

from .base import Scene, COMMON_GLSL, INTERACT_UNIFORMS

# ------------------------------------------------------------------
# NAMED CONSTANTS — tuning dials (no magic numbers in logic).
# ------------------------------------------------------------------

# --- Q KIND variant sentinels ---
KIND_SMALL = 0.0        # dense grid
KIND_MED = 1.0          # medium grid
KIND_LARGE = 2.0        # sparse grid
KIND_SWIRL = 3.0        # fbm-displaced lattice
KIND_ANGLE = 4.0        # 45-degree rotated lattice
KIND_RADIAL = 5.0       # polar ring lattice

# --- lattice ---
GRID_BASE = 9.0         # base cells across the minor axis
HEX_X = 0.866           # hexagonal cell aspect (sqrt(3)/2)
TRI_ASPECT = 0.5        # triangular lattice row offset factor

# --- blob sizing / motion ---
BLOB_FILL = 0.32        # blob outline radius as fraction of cell
BLOB_MAX_FILL = 0.3    # hard ceiling: blob can never exceed this
                        # fraction of the cell, so swollen blobs on
                        # HOT response can never touch and merge
DOT_EDGE_SOFT = 0.06    # edge softness in shape-space units
WIG_MID_TIGHT = 0.05    # tight-orbit positional wiggle amplitude
JIG_PHASE = 3.0         # jiggle wave spatial frequency (local orbit)
JIG_SPEED = 0.8         # jiggle temporal speed

# --- per-dot audio response ---
BAND_BASS_PUMP = 0.22   # band-level radius pump for the dot's band
BAND_BRIGHT = 0.35      # band-level brightness lift for the dot's band
GLOBAL_BEAT_KICK = 0.06 # residual whole-board beat kick (cohesion)
GLOBAL_MIDS_WIGGLE = 0.8 # how much mids feed the positional jiggle
JIG_HI = 0.08           # high-driven fast shimmer (per-cell flicker)

# --- blob brightness ---
DYN_V_LOW = 0.30        # blob brightness at rest
DYN_V_SPAN = 0.25       # brightness range driven by band + beat
BLOB_V_CAP = 0.72       # blob brightness ceiling (no blowout)

# --- echo pulses (expanding ghost copies of each blob) ---
PULSE_COUNT = 3         # echo copies per blob
PULSE_GAP = 0.35        # spacing between echoes (shape-space units)
PULSE_ALPHA = 0.18      # echo strength of the innermost copy (soft)
PULSE_FADE = 0.45       # strength multiplier per additional echo
PULSE_RATE = 0.45       # baseline pulse cycles per second (slow)

# --- R RESPONSE levels (multipliers; HOT = old energy) ---
RESP_LEVELS = [0.35, 0.55, 0.75, 1.0, 1.25]

# --- T SHAPE sentinels ---
SHAPE_DOT = 0.0
SHAPE_DIAMOND = 1.0
SHAPE_SQUARE = 2.0
SHAPE_STAR = 3.0
SHAPE_FLOWER = 4.0
SHAPE_RND_ALL = 5.0     # all dots re-roll shape together on the beat
SHAPE_RND_GROUP = 6.0   # one band group re-rolls its shape per beat
SHAPE_KINDS = 5         # number of fixed shapes (dot..flower)

# --- beat-driven shape randomizer ---
SHAPE_BEAT_THRESH = 0.5   # beat envelope rising-edge threshold
SHAPE_SHIFT_MIN_GAP = 0.15  # seconds between shape shifts (debounce)

# --- Y MOVEMENT sentinels ---
MOVE_FIXED = 0.0
MOVE_SCROLL = 1.0
MOVE_STAGGER = 2.0
SCROLL_SPEED = 0.08     # scroll pan speed (uv units per second)
SCROLL_REROLL = 12.0    # seconds between scroll-direction re-rolls
STAGGER_PERIOD = 1.6    # seconds between stagger hops
STAGGER_PROB = 0.18     # fraction of dots hopping each period
STAGGER_DIST = 0.35     # hop distance in cell fractions

# --- palettes ---
PAL_ID_TRIAD = 0        # magenta / yellow / cyan (the hot original)
PAL_ID_DENIM = 1        # dusty blue / rust orange / slate (complementary)
PAL_ID_OLIVE = 2        # sage / cream / terracotta (70s poster)
PAL_ID_DUO = 3          # monochrome: deep / mid / pale of one hue
PAL_ID_SEPIA = 4        # mustard / brick warm duotone
PAL_ID_VIBRANT = 5      # electric lime / hot pink / azure (max saturation)
PAL_ID_PASTEL = 6       # mint / peach / lavender (high value, soft sat)
PAL_ID_SORBET = 7       # coral / lemon / sky (pastel-leaning primaries)
PALETTES = [
    [(0.87, 0.75, 0.75), (0.13, 0.75, 0.75), (0.52, 0.75, 0.75)],
    [(0.58, 0.55, 0.55), (0.06, 0.65, 0.60), (0.62, 0.30, 0.75)],
    [(0.28, 0.45, 0.55), (0.12, 0.35, 0.85), (0.03, 0.60, 0.55)],
    [],                                        # DUO: generated at roll
    [(0.12, 0.70, 0.70), (0.02, 0.60, 0.50), (0.02, 0.60, 0.50)],
    [(0.33, 1.00, 0.95), (0.90, 1.00, 0.95), (0.55, 1.00, 0.95)],
    [(0.40, 0.55, 0.92), (0.07, 0.50, 0.92), (0.75, 0.45, 0.92)],
    [(0.99, 0.70, 0.85), (0.16, 0.75, 0.85), (0.55, 0.65, 0.85)],
]
DUO_V_STEPS = (0.35, 0.60, 0.85)   # deep / mid / pale tone ladder
DUO_S_RANGE = (0.45, 0.70)         # muted saturation range for DUO
PAL_NAMES = {PAL_ID_TRIAD: "TRIAD", PAL_ID_DENIM: "DENIM",
             PAL_ID_OLIVE: "OLIVE", PAL_ID_DUO: "DUO",
             PAL_ID_SEPIA: "SEPIA", PAL_ID_VIBRANT: "VIBRANT",
             PAL_ID_PASTEL: "PASTEL", PAL_ID_SORBET: "SORBET"}

# --- backdrop ---
BG_V_CANDY = 0.10       # candy backdrop darkness (same palette hues)
BG_V_PLASMA = 0.30      # plasma backdrop brightness (flat field)
BG_V_DRIFT = 0.20       # drift backdrop brightness (hybrid of the two)
BG_SAT = 0.50           # backdrop saturation

# --- tone ---
SHOULDER_GAIN = 0.5
CAP_VALUE = 0.88

# --- hue field dressing (kept very slow: palettes lead, not rainbows) ---
HUE_DOT_STEP = 0.06     # hue offset per dot row (zone rhythm)
HUE_JITTER = 0.03       # per-cell hue jitter (blended, no borders)
HUE_DRIFT = 0.004       # barely-perceptible global hue drift

# --- E BACKDROP sentinels ---
COLORMODE_CANDY = 0.0
COLORMODE_PLASMA = 1.0
COLORMODE_DRIFT = 2.0

OPTS = [
    {"name": "KIND",
     "labels": ["SMALL", "MED", "LARGE", "SWIRL", "ANGLE", "RADIAL"],
     "values": [KIND_SMALL, KIND_MED, KIND_LARGE, KIND_SWIRL,
                KIND_ANGLE, KIND_RADIAL]},                  # slot 0 (Q)
    {"name": "-", "labels": ["-"], "values": [0.0]},       # slot 1 (W action)
    {"name": "BACKDROP",
     "labels": ["CANDY", "PLASMA", "DRIFT"],
     "values": [COLORMODE_CANDY, COLORMODE_PLASMA,
                COLORMODE_DRIFT]},                          # slot 2 (E)
    {"name": "RESPONSE",
     "labels": ["ZEN", "CALM", "STEADY", "LIVELY", "HOT"],
     "values": list(RESP_LEVELS)},                          # slot 3 (R)
    {"name": "SHAPE",
     "labels": ["DOT", "DIAMOND", "SQUARE", "STAR", "FLOWER",
                "RAND ALL", "RAND BANDS"],
     "values": [SHAPE_DOT, SHAPE_DIAMOND, SHAPE_SQUARE, SHAPE_STAR,
                SHAPE_FLOWER, SHAPE_RND_ALL, SHAPE_RND_GROUP]},  # slot 4 (T)
    {"name": "MOVEMENT",
     "labels": ["FIXED", "SCROLL", "STAGGER"],
     "values": [MOVE_FIXED, MOVE_SCROLL, MOVE_STAGGER]},    # slot 5 (Y)
]

ACTIONS = {K.W: "action_recolor"}

_GLSL_DEFS = """
#define GRID_BASE     %.4f
#define HEX_X         %.4f
#define TRI_ASPECT    %.4f
#define BLOB_FILL     %.4f
#define BLOB_MAX_FILL %.4f
#define DOT_EDGE_SOFT %.4f
#define WIG_MID_TIGHT %.4f
#define JIG_PHASE     %.4f
#define JIG_SPEED     %.4f
#define BAND_BASS_PUMP %.4f
#define BAND_BRIGHT   %.4f
#define GLOBAL_BEAT_KICK %.4f
#define GLOBAL_MIDS_WIGGLE %.4f
#define JIG_HI        %.4f
#define DYN_V_LOW     %.4f
#define DYN_V_SPAN    %.4f
#define BLOB_V_CAP    %.4f
#define PULSE_COUNT   %d
#define PULSE_GAP     %.4f
#define PULSE_ALPHA   %.4f
#define PULSE_FADE    %.4f
#define PULSE_RATE    %.4f
#define BG_V_CANDY    %.4f
#define BG_V_PLASMA   %.4f
#define BG_V_DRIFT    %.4f
#define BG_SAT        %.4f
#define SCROLL_SPEED  %.4f
#define STAGGER_PERIOD %.4f
#define STAGGER_PROB  %.4f
#define STAGGER_DIST  %.4f
#define SHOULDER_GAIN %.4f
#define CAP_VALUE     %.4f
#define HUE_DOT_STEP  %.4f
#define HUE_JITTER    %.4f
#define HUE_DRIFT     %.4f
""" % (GRID_BASE, HEX_X, TRI_ASPECT,
       BLOB_FILL, BLOB_MAX_FILL, DOT_EDGE_SOFT, WIG_MID_TIGHT,
       JIG_PHASE, JIG_SPEED,
       BAND_BASS_PUMP, BAND_BRIGHT, GLOBAL_BEAT_KICK,
       GLOBAL_MIDS_WIGGLE, JIG_HI,
       DYN_V_LOW, DYN_V_SPAN, BLOB_V_CAP,
       PULSE_COUNT, PULSE_GAP, PULSE_ALPHA, PULSE_FADE, PULSE_RATE,
       BG_V_CANDY, BG_V_PLASMA, BG_V_DRIFT, BG_SAT, SCROLL_SPEED,
       STAGGER_PERIOD, STAGGER_PROB, STAGGER_DIST,
       SHOULDER_GAIN, CAP_VALUE, HUE_DOT_STEP, HUE_JITTER, HUE_DRIFT)

FRAG_SRC = """
#version 330
""" + INTERACT_UNIFORMS + """
uniform float u_hueShift;
uniform float u_kind;     // Q: small/med/large/swirl/angle/radial
uniform float u_resp;     // R: response multiplier
uniform float u_shape;    // T: 0..4 fixed, 5 rand-all, 6 rand-bands
uniform float u_move;     // Y: 0 fixed, 1 scroll, 2 stagger
uniform float u_color;    // E: 0 candy, 1 plasma, 2 drift
uniform vec2  u_scrolldir; // scroll direction (CPU-chosen unit vec)
uniform vec4  u_anchors[3]; // active palette anchors (h, s, v)
uniform float u_bshapes[5]; // shape per frequency band (CPU-driven)
in  vec2 v_uv;
out vec4 frag;
""" + COMMON_GLSL + _GLSL_DEFS + """

// hue of a single lattice cell: row stripes + gentle per-cell jitter
float hueOfCell(vec2 c) {
    return c.y * HUE_DOT_STEP + (hash21(c) - 0.5) * HUE_JITTER;
}

// bilinear, smoothstepped blend of the 4 surrounding cell hues —
// region colors bleed into each other with no visible cell borders
float hueAt(vec2 g) {
    vec2 c = floor(g);
    vec2 f = fract(g);
    vec2 w = f * f * (3.0 - 2.0 * f);
    float h00 = hueOfCell(c);
    float h10 = hueOfCell(c + vec2(1.0, 0.0));
    float h01 = hueOfCell(c + vec2(0.0, 1.0));
    float h11 = hueOfCell(c + vec2(1.0, 1.0));
    return mix(mix(h00, h10, w.x), mix(h01, h11, w.x), w.y);
}

// circular distance between two hues on the 0..1 wheel
float palDist(float h, float a) {
    float d = abs(fract(h) - a);
    return min(d, 1.0 - d);
}

// pick the palette anchor nearest (in hue space) to the blended
// field hue; returns its (h,s,v). For DUO the anchors share one hue
// but differ in value, giving deep/mid/pale tone zones.
vec3 palAnchor(float h) {
    vec3 best = u_anchors[0].xyz;
    float bd = palDist(h, u_anchors[0].x);
    float d = palDist(h, u_anchors[1].x);
    if (d < bd) { bd = d; best = u_anchors[1].xyz; }
    d = palDist(h, u_anchors[2].x);
    if (d < bd) { bd = d; best = u_anchors[2].xyz; }
    return best;
}

// normalized shape distance field in CELL-FRACTION space (q spans
// roughly +/-0.5 inside a cell): returns the fraction of the blob
// radius the point sits at. 0 at center, 1.0 at the outline.
// Shapes: 0 dot, 1 diamond, 2 rounded square, 3 four-point star,
// 4 six-petal flower.
float shapeField(vec2 q, float sh) {
    if (sh < 0.5) {
        return length(q) / BLOB_FILL;                // dot
    } else if (sh < 1.5) {
        return (abs(q.x) + abs(q.y)) / BLOB_FILL;    // diamond
    } else if (sh < 2.5) {
        // rounded square (SDF box with corner rounding) — trimmed
        // slightly vs. the round shapes: boxes cover more area at
        // the same nominal radius and read as "blown out" when they
        // swell toward the cell edge
        vec2 w = abs(q) - BLOB_FILL * 0.68;
        float d = length(max(w, 0.0)) + min(max(w.x, w.y), 0.0);
        return (d + BLOB_FILL * 0.15) / BLOB_FILL;
    } else if (sh < 3.5) {
        // four-point star: radius pinched on the diagonals
        float a = atan(q.y, q.x);
        float pinch = pow(abs(cos(a * 2.0)), 3.0);
        return length(q) / (BLOB_FILL * (0.72 + 0.38 * pinch));
    }
    // six-petal flower: scalloped circle
    float a = atan(q.y, q.x);
    float scallop = 0.86 + 0.14 * cos(a * 6.0);
    return length(q) / (BLOB_FILL * scallop);
}

void main() {
    float t = u_time;
    vec2 uv = v_uv - 0.5;
    uv.x *= u_res.x / u_res.y;

    float c0 = u_ch[0] * u_amt[0];
    float c1 = u_ch[1] * u_amt[1];
    float c2 = u_ch[2] * u_amt[2];
    float c3 = u_ch[3] * u_amt[3];
    float c4 = u_ch[4] * u_amt[4];

    float hueA = u_s[1];
    float bp = pow(u_beat, 1.5);

    // ---- movement: scroll pans the whole lattice ----
    vec2 p = uv;
    if (u_move > 0.5 && u_move < 1.5)
        p -= u_scrolldir * t * SCROLL_SPEED;

    // ---- lattice setup: geometry from Q ----
    float densDiv = 1.0;
    if (u_kind < 0.5) densDiv = 0.6;          // SMALL (dense)
    else if (u_kind < 1.5) densDiv = 1.0;     // MED
    else if (u_kind < 2.5) densDiv = 1.6;     // LARGE (sparse)
    float dens = GRID_BASE / densDiv;

    if (u_kind > 3.5 && u_kind < 4.5) {
        // ANGLE: rotate the lattice 45 degrees
        float s45 = 0.70710678;
        p = mat2(s45, -s45, s45, s45) * p;
    }

    vec2 g = p * dens;

    // warped arrangements
    if (u_kind > 2.5 && u_kind < 3.5) {
        // SWIRL: fbm displacement (slow rolling warp)
        g += 0.9 * vec2(fbm(vec3(g * 0.10, t * 0.12)),
                        fbm(vec3(g * 0.10 + 31.0, t * 0.1)));
    } else if (u_kind > 4.5) {
        // RADIAL: warp into polar rings
        float rr = length(uv) * dens * 0.55;
        float aa = atan(uv.y, uv.x) * 1.5;
        g = vec2(rr, aa + t * 0.35);
    }

    // ---- per-cell identity and its assigned frequency band ----
    vec2 cell = floor(g);
    vec2 f = fract(g) - 0.5;
    float rn = hash21(cell);
    float bandIdx = floor(hash21(cell + 17.3) * 5.0);
    float cb = bandIdx < 0.5 ? c0
             : bandIdx < 1.5 ? c1
             : bandIdx < 2.5 ? c2
             : bandIdx < 3.5 ? c3
             : c4;                                    // this dot's band

    // ---- resolve the shape for this dot ----
    // u_shape 0..4: fixed shape for everyone. 5 (RAND ALL): every
    // dot uses the shared CPU-rolled shape (band 0 slot). 6 (RAND
    // BANDS): each band uses its own CPU-rolled shape.
    float shSel = u_shape;
    if (u_shape > 4.5 && u_shape < 5.5) {
        shSel = u_bshapes[0];
    } else if (u_shape > 5.5) {
        shSel = bandIdx < 0.5 ? u_bshapes[0]
              : bandIdx < 1.5 ? u_bshapes[1]
              : bandIdx < 2.5 ? u_bshapes[2]
              : bandIdx < 3.5 ? u_bshapes[3]
              : u_bshapes[4];
    }

    // ---- per-dot motion ----
    // tight local orbit (mid-driven) ...
    vec2 jig = vec2(
        sin(t * JIG_SPEED * (0.7 + rn) + cell.x * JIG_PHASE),
        cos(t * JIG_SPEED * (0.6 + rn * 0.8) + cell.y * JIG_PHASE));
    jig *= WIG_MID_TIGHT * (0.4 + GLOBAL_MIDS_WIGGLE * c2 * u_resp);
    vec2 fpos = f - jig;

    // ... or a stagger hop: some dots jump off-grid briefly
    if (u_move > 1.5) {
        float stepN = floor(t / STAGGER_PERIOD);
        float phase = fract(t / STAGGER_PERIOD);
        float trig = step(1.0 - STAGGER_PROB,
                          hash21(cell * 1.7 + stepN * 3.1));
        float hop = trig * sin(phase * 3.14159);
        vec2 hopDir = normalize(vec2(hash11(rn * 7.1) - 0.5,
                                     hash11(rn * 13.3) - 0.5) + 0.01);
        fpos += hopDir * hop * STAGGER_DIST;
    }

    // ---- blob radius: mostly THIS dot's band, small global kick ----
    // clamped to BLOB_MAX_FILL so an audio-swollen blob can never
    // reach its cell border — no matter how hot the response level
    // or the band level, neighboring blobs stay separated
    float rad = min(BLOB_FILL
              * (1.0 + BAND_BASS_PUMP * cb * u_resp
                     + GLOBAL_BEAT_KICK * bp * u_resp)
              + JIG_HI * c4 * u_resp * hash11(rn * 43.7
                                              + floor(t * 12.0)),
              BLOB_MAX_FILL);

    // ---- blob color: blended field snapped to the palette ----
    float rawHue = hueA + u_hueShift + t * HUE_DRIFT
                 + hueAt(g) + 0.10 * c1;
    vec3 anchor = palAnchor(rawHue);
    // brightness: the dot's own band leads, beat only assists
    float dyn = clamp(BAND_BRIGHT * cb * u_resp
                      + 0.15 * bp * u_resp, 0.0, 1.0);
    float blobV = min(DYN_V_LOW + DYN_V_SPAN * dyn, BLOB_V_CAP);
    vec3 blobCol = hsv(anchor.x, anchor.y, blobV);

    // ---- backdrop: palette hue, heavily darkened, never pulsing ----
    float bgN = fbm(vec3(uv * 1.4 + t * 0.04, t * 0.1));
    float bgV = BG_V_CANDY;
    if (u_color > 1.5) bgV = BG_V_DRIFT + 0.10 * bgN;
    else if (u_color > 0.5) bgV = BG_V_PLASMA + 0.06 * bgN;
    vec3 col = hsv(anchor.x, BG_SAT, bgV);

    // ---- draw the blob in its shape ----
    // shapeField returns distance as a FRACTION of the blob radius,
    // so the outline is at 1.0 in shape-space regardless of rad.
    float sf = shapeField(fpos, shSel) * (BLOB_FILL / rad);
    float body = 1.0 - smoothstep(1.0 - DOT_EDGE_SOFT,
                                  1.0 + DOT_EDGE_SOFT, sf);
    col = mix(col, blobCol, clamp(body, 0.0, 1.0));

    // ---- echo copies: soft ghost outlines, driven by the band ----
    float drive = clamp(0.25 + 0.75 * cb, 0.0, 1.0) * u_resp;
    float ph = fract(t * PULSE_RATE + rn * 2.0);    // per-cell phase
    for (int k = 1; k <= PULSE_COUNT; k++) {
        float fk = float(k);
        float outline = 1.0 + PULSE_GAP * (fk - 1.0 + ph);
        float echo = 1.0 - smoothstep(outline - DOT_EDGE_SOFT,
                                      outline + DOT_EDGE_SOFT, sf);
        float fade = PULSE_ALPHA * pow(PULSE_FADE, fk - 1.0)
                   * drive * (1.0 - ph);
        col = mix(col, blobCol, clamp(echo * fade, 0.0, 1.0));
    }

    // soft global shoulder, then cap — no white blowout
    col = col / (1.0 + SHOULDER_GAIN
                 * max(max(col.r, col.g), col.b));
    frag = vec4(clamp(col, vec3(0.0), vec3(CAP_VALUE)), 1.0);
}
"""


class DotsScene(Scene):
    scene_id = "dots"
    display_name = "Dots"
    default_params = (1.0, 0.70, 0.5, 1.1)
    OPTS = OPTS
    ACTIONS = ACTIONS
    interactive = True
    FRAG_SRC = FRAG_SRC

    def __init__(self):
        super().__init__()
        self.hue = 0.0
        self.palette_id = PAL_ID_TRIAD
        self.anchors = PALETTES[PAL_ID_TRIAD]
        self.scroll_dir = (0.0, 0.0)
        self._scroll_active = False
        self._scroll_timer = 0.0
        # beat-driven shape randomizer state (one shape slot per band)
        self.band_shapes = [float(random.randrange(SHAPE_KINDS))
                            for _ in range(5)]
        self._prev_beat = 0.0
        self._last_shift = -1.0e9
        self._roll_palette()

    # ---- palette rolling ----
    @staticmethod
    def _gen_duo_anchors():
        """Monochrome palette: one muted hue in three value tones."""
        h = random.random()
        s = random.uniform(*DUO_S_RANGE)
        return [(h, s, v) for v in DUO_V_STEPS]

    def _roll_palette(self):
        self.palette_id = random.randrange(len(PALETTES))
        if self.palette_id == PAL_ID_DUO:
            self.anchors = self._gen_duo_anchors()
        else:
            self.anchors = list(PALETTES[self.palette_id])
        # always exactly 3 anchors for the u_anchors[3] uniform
        while len(self.anchors) < 3:
            self.anchors.append(self.anchors[-1])
    def _roll_scroll_dir(self):
        ang = random.random() * 2.0 * math.pi
        self.scroll_dir = (math.cos(ang), math.sin(ang))

    # ---- beat-driven shape randomizer ----
    def _update_shape_randomizer(self, app, now):
        """On each beat rising edge: RAND ALL re-rolls every band to
        one shared random shape; RAND BANDS re-rolls a single random
        band's shape and leaves the others alone."""
        mode = app.mode_value(4)
        if mode <= 4.5:
            self._prev_beat = app.last_beat
            return
        beat = app.last_beat
        rising = (beat >= SHAPE_BEAT_THRESH
                  and self._prev_beat < SHAPE_BEAT_THRESH)
        if rising and (now - self._last_shift) >= SHAPE_SHIFT_MIN_GAP:
            self._last_shift = now
            if mode < 5.5:
                # RAND ALL: one shared shape across every band
                s = float(random.randrange(SHAPE_KINDS))
                self.band_shapes = [s] * 5
            else:
                # RAND BANDS: one band group swaps, the rest hold
                b = random.randrange(5)
                self.band_shapes[b] = float(random.randrange(SHAPE_KINDS))
        self._prev_beat = beat

    # ---- interactions ----
    def action_recolor(self, app):
        self._roll_palette()
        self.hue = random.choice([0.0, random.random()])

    def action_slot_label(self, slot):
        if slot == 1:
            return "RECOLOR: %s" % PAL_NAMES.get(self.palette_id, "?")
        return "-"

    def update_cpu(self, app, vals, dt, now):
        # Y SCROLL: pick a random direction when the mode is entered,
        # then re-roll it every SCROLL_REROLL seconds
        mode = app.mode_value(5)
        if mode > 0.5 and mode < 1.5:
            if not self._scroll_active:
                self._scroll_active = True
                self._scroll_timer = 0.0
                self._roll_scroll_dir()
            else:
                self._scroll_timer += dt
                if self._scroll_timer >= SCROLL_REROLL:
                    self._scroll_timer = 0.0
                    self._roll_scroll_dir()
        else:
            self._scroll_active = False

        # T SHAPE rand modes: swap shapes on beat rising edges
        self._update_shape_randomizer(app, now)

    def bind_uniforms(self, prog, app, vals, data, now):
        super().bind_uniforms(prog, app, vals, data, now)
        self._set(prog, "u_hueShift", self.hue)
        self._set(prog, "u_kind", app.mode_value(0))
        self._set(prog, "u_resp", app.mode_value(3))
        self._set(prog, "u_shape", app.mode_value(4))
        self._set(prog, "u_move", app.mode_value(5))
        self._set(prog, "u_color", app.mode_value(2))
        self._set(prog, "u_scrolldir", self.scroll_dir)
        self._set(prog, "u_anchors",
                  tuple((h, s, v, 0.0) for (h, s, v) in self.anchors[:3]))
        self._set(prog, "u_bshapes", tuple(self.band_shapes))
