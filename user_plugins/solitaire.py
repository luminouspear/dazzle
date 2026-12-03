# dazzle user scene: SOLITAIRE — cards bursting out from everywhere,
# bouncing with energy loss until spent, then sliding along the ground
# and out of frame — leaving persistent smear trails the whole way.
# Trails are STRUCTURAL: each frame the shader repaints every card's
# full traveled polyline (decimated path history), so streaks never
# depend on buffer luck. Feedback persistence (Y TRAILS FULL) keeps
# everything painted on screen indefinitely, like the original effect.
#
# CONTROLS:
#   Q SHAPE    — CARDS / DOTS / RIBBON / CONFETTI / MIXED (streak look)
#   W RECOLOR  — action: cycle pip palettes ROYALS/NEON/JEWELS/CANDY/RAND
#   E TABLE    — FELT / DARK / VELOUR (calm backdrops)
#   R RESPONSE — CHILL / NORMAL / HOT / WILD (music reaction ladder)
#   T ORIGINS  — CHAOS / UPHILL / SPRINKLER / MONSOON (launch mixes;
#                walls reflect depending on mode)
#   Y TRAILS   — FULL (permanent) / FADE / SHORT (buffer persistence)
#
# Music hooks: beat pushes the deal clock, bass pumps card size, each
# card maps to a frequency band driving its color/liveliness.
#
# User plugin: drop in <project root>/user_plugins/ (absolute imports).
import math
import random

import pyglet
from pyglet.window import key as K

from dazzle.scenes.base import Scene, COMMON_GLSL, INTERACT_UNIFORMS

# ------------------------------------------------------------------
# NAMED CONSTANTS — tuning dials (no magic numbers in logic).
# ------------------------------------------------------------------

# --- card population / spawn ---
N_CARDS = 80            # cards alive at once
DEAL_RATE = 10.0        # cards launched per second at rest (deal clock)
SPAWN_KEEP = 0.70       # fraction of deal ticks that actually spawn

# --- flight physics ---
SPEED_MEAN = 0.55       # mean horizontal speed (uv / second)
SPEED_SPREAD = 0.55     # speed spread (fraction of SPEED_MEAN)
GRAVITY = 0.9           # downward acceleration (uv / second^2)
REST_LO = 0.40          # lowest bounce restitution (dies quickly)
REST_HI = 0.75          # highest bounce restitution (bounces long)
FLOOR_Y = -0.44         # bounce floor line
CEIL_Y = 0.50           # ceiling line
WALL_X = 0.98           # half wall distance (times aspect)
EXIT_MARGIN = 1.08      # cull when |x| exceeds WALL_X * this

# --- lifecycle: energy exhaustion -> ground slide -> exit ---
SLIDE_VY = 0.14         # below this bounce speed the card settles
SLIDE_FRICTION = 0.10   # ground friction while sliding (per second)
MAX_LIFE = 24.0         # hard lifetime cap (seconds)

# --- trail polyline history ---
TRAIL_SAMPLE_S = 0.09   # seconds between recorded path points
TRAIL_MAX_POINTS = 14   # max recorded points per card (streak length)
MAX_SEGS = 320          # global segment budget (packed vec4 uniform)

# --- randomness / personality ---
TURN_CHANCE = 0.010     # per step: chance of a random course change
TURN_STRENGTH = 0.45    # how much vx changes on a turn
KICK_CHANCE = 0.012     # per step: chance of an extra upward bounce
KICK_VY = 0.65          # upward kick speed when triggered
UPHILL_BIAS = 0.30      # UPHILL: mean launch angle bias upward
SPRINK_ANGLE = 2.4      # SPRINKLER: launch angle spread (radians)
MONSOON_TOP_FRAC = 0.45 # MONSOON: fraction of cards spawning up top
WALL_BOUNCE = 0.0       # CHAOS walls absorb (cards exit); >0 reflects

# --- stamping ---
SIM_STEP = 1.0 / 60.0   # fixed physics step (seconds)

# --- card look ---
CARD_W = 0.045          # card width (uv, aspect-corrected)
CARD_H = 0.070          # card height
DOT_R = 0.028           # DOTS mode radius
RIBBON_W = 0.026        # RIBBON: capsule streak width
CONF_W = 0.016          # CONFETTI: square size
STAMP_PUMP = 0.30       # bass swell on stamp size
EDGE_SOFT = 0.006       # stamp edge softness (uv units)
FACE_V = 0.80           # card face brightness (near-white)
LEAD_BRIGHT = 0.35      # head brightness lift over the streak
TRAIL_MIX = 0.55        # trail color: mix of pip into the white face
BAND_PIP_LIVE = 0.50    # color liveliness from its band
HUE_SHIFT_LVL = 0.16    # hue shift from band loudness
HUE_NORM_RESP = 1.6     # responsiveness where hue shift halves
PIP_BAND_DIM = 0.22     # how much the band dims the white face
PIP_R = 0.013           # pip dot radius on cards
STAMP_PAD = 0.055       # streak bbox reject margin (uv)
HEAD_PAD = 0.09         # head bbox reject margin (uv)

# --- buffer persistence (Y TRAILS), decay applied in-shader ---
FADE_DECAY = 0.9985     # FADE: slow fade (~visible 20+ s)
SHORT_DECAY = 0.985     # SHORT: comet trails

# --- audio interaction ---
BEAT_PUSH = 0.35        # deal-clock speed-up from beat envelope
BEAT_JUMP = 0.06        # instant deal-clock jump per beat rising edge

# --- FELT table ---
FELT_H = 0.40           # felt hue (green)
FELT_S = 0.50           # felt saturation
FELT_V = 0.09           # felt base brightness
FELT_BEAT = 0.06        # felt music response (bass/beat breathing)

# --- DARK table ---
DARK_V = 0.045          # near-black field brightness
DARK_VIGN = 0.35        # vignette pull toward the edges
DARK_BEAT = 0.045       # subtle beat pulse in the vignette floor

# --- VELOUR table ---
VEL_H = 0.68            # velour hue (deep blue-purple)
VEL_S = 0.55            # velour saturation
VEL_V = 0.09            # velour base brightness
VEL_FOLD = 3.5          # curtain fold frequency across x
VEL_FOLD_V = 0.030      # fold shading amplitude

# --- palettes (h, s, v) triples; cards sample these per band ---
PAL_ROYALS = [(0.99, 0.85, 0.85), (0.02, 0.80, 0.60), (0.60, 0.10, 0.90)]
PAL_NEON = [(0.85, 0.95, 0.95), (0.33, 0.95, 0.95), (0.55, 0.90, 0.95)]
PAL_JEWELS = [(0.55, 0.85, 0.85), (0.66, 0.85, 0.90), (0.45, 0.80, 0.85)]
PAL_CANDY = [(0.90, 0.75, 0.95), (0.50, 0.85, 0.95), (0.16, 0.85, 0.95)]
PALETTES = [PAL_ROYALS, PAL_NEON, PAL_JEWELS, PAL_CANDY]
PAL_NAMES = ["ROYALS", "NEON", "JEWELS", "CANDY", "RAND"]

# --- tone ---
SHOULDER_GAIN = 0.5
CAP_VALUE = 0.88

OPTS = [
    {"name": "SHAPE",
     "labels": ["CARDS", "DOTS", "RIBBON", "CONFETTI", "MIXED"],
     "values": [0.0, 1.0, 2.0, 3.0, 4.0]},                  # slot 0 (Q)
    {"name": "-", "labels": ["-"], "values": [0.0]},        # slot 1 (W action)
    {"name": "TABLE",
     "labels": ["FELT", "DARK", "VELOUR"],
     "values": [0.0, 1.0, 2.0]},                            # slot 2 (E)
    {"name": "RESPONSE",
     "labels": ["CHILL", "NORMAL", "HOT", "WILD"],
     "values": [0.5, 1.0, 1.6, 2.4]},                       # slot 3 (R)
    {"name": "ORIGINS",
     "labels": ["CHAOS", "UPHILL", "SPRINKLER", "MONSOON"],
     "values": [0.0, 1.0, 2.0, 3.0]},                       # slot 4 (T)
    {"name": "TRAILS",
     "labels": ["FULL", "FADE", "SHORT"],
     "values": [0.0, 1.0, 2.0]},                            # slot 5 (Y)
]

ACTIONS = {K.W: "action_recolor"}

_GLSL_DEFS = """
#define N_CARDS        %d
#define MAX_SEGS        %d
#define CARD_W          %.4f
#define CARD_H          %.4f
#define DOT_R           %.4f
#define RIBBON_W        %.4f
#define CONF_W          %.4f
#define EDGE_SOFT       %.4f
#define FACE_V          %.4f
#define LEAD_BRIGHT     %.4f
#define TRAIL_MIX       %.4f
#define HUE_SHIFT_LVL   %.4f
#define HUE_NORM_RESP   %.4f
#define BAND_PIP_LIVE   %.4f
#define PIP_BAND_DIM    %.4f
#define PIP_R           %.4f
#define STAMP_PAD       %.4f
#define HEAD_PAD        %.4f
#define FADE_DECAY      %.4f
#define SHORT_DECAY     %.4f
#define FELT_H          %.4f
#define FELT_S          %.4f
#define FELT_V          %.4f
#define FELT_BEAT       %.4f
#define DARK_V          %.4f
#define DARK_VIGN       %.4f
#define DARK_BEAT       %.4f
#define VEL_H           %.4f
#define VEL_S           %.4f
#define VEL_V           %.4f
#define VEL_FOLD        %.4f
#define VEL_FOLD_V      %.4f
#define SHOULDER_GAIN   %.4f
#define CAP_VALUE       %.4f
""" % (N_CARDS, MAX_SEGS, CARD_W, CARD_H, DOT_R, RIBBON_W, CONF_W,
       EDGE_SOFT, FACE_V, LEAD_BRIGHT, TRAIL_MIX, HUE_SHIFT_LVL,
       HUE_NORM_RESP, BAND_PIP_LIVE, PIP_BAND_DIM, PIP_R,
       STAMP_PAD, HEAD_PAD,
       FADE_DECAY, SHORT_DECAY, FELT_H, FELT_S, FELT_V, FELT_BEAT,
       DARK_V, DARK_VIGN, DARK_BEAT, VEL_H, VEL_S, VEL_V, VEL_FOLD,
       VEL_FOLD_V, SHOULDER_GAIN, CAP_VALUE)

FRAG_SRC = """
#version 330
""" + _GLSL_DEFS + INTERACT_UNIFORMS + """
uniform float u_pump;      // card size pump from bass
uniform float u_resp;      // R: response ladder 0.5..2.4
uniform float u_shape;     // Q: 0 cards 1 dots 2 ribbon 3 confetti 4 mixed
uniform float u_table;     // E: 0 felt 1 dark 2 velour
uniform float u_trail;     // Y: 0 full 1 fade 2 short (buffer decay)
uniform float u_aspect;    // width / height (cpu space matches)
uniform float u_hueShift;  // CPU-rolled base hue offset (W recolor)
uniform vec4  u_pcols[5];  // color per band (h, s, v, spare)
uniform vec2  u_head[N_CARDS];    // card center (the live head)
uniform float u_headmode[N_CARDS];// per-card shape (MIXED rolls these)
uniform float u_band[N_CARDS];    // frequency band level per card
uniform vec4  u_segs[MAX_SEGS];   // streak segments packed (ax,ay,bx,by)
uniform float u_segcard[MAX_SEGS];// card index owning each segment
uniform int   u_nseg;      // number of streak segments this frame
uniform int   u_ncard;     // active card count
uniform sampler2D u_prev;  // feedback: everything painted so far
in  vec2 v_uv;
out vec4 frag;
""" + COMMON_GLSL + """

float segDist(vec2 p, vec2 a, vec2 b) {
    vec2 pa = p - a;
    vec2 ba = b - a;
    float h = clamp(dot(pa, ba) / max(dot(ba, ba), 1e-8), 0.0, 1.0);
    return length(pa - ba * h);
}

// streak cross-section for a shape mode (half-extent across travel)
float streakHalf(float mode, float pump) {
    if (mode < 0.5 || mode > 3.5) return 0.5 * CARD_H * pump;
    if (mode < 1.5) return DOT_R * pump;
    if (mode < 2.5) return RIBBON_W * pump;
    return CONF_W * 1.4 * pump;
}

// squared-cap trail for CARDS: the union of upright card rectangles
// swept along the path (axis-aligned span + card cross-section),
// matching the original effect where cards never rotate
float streakMask(vec2 p, vec2 a, vec2 b, float hw, float mode,
                 float pump) {
    if (mode < 0.5 || mode > 3.5) {
        // CARDS: axis-aligned box around the swept span, extended by
        // the card rectangle itself (square ends, not round caps)
        vec2 lo = min(a, b);
        vec2 hi = max(a, b);
        vec2 c = (lo + hi) * 0.5;
        vec2 he = vec2(max(hi.x - lo.x, CARD_W * pump),
                       max(hi.y - lo.y, CARD_H * pump)) * 0.5;
        vec2 d = abs(p - c) - he;
        return 1.0 - smoothstep(hw, hw + EDGE_SOFT, length(max(d, 0.0)));
    }
    float d = segDist(p, a, b);
    return 1.0 - smoothstep(hw, hw + EDGE_SOFT, d);
}


// original effect — cards never rotate), circles/squares otherwise
float headMask(vec2 d, float mode, float pump) {
    if (mode < 0.5 || mode > 3.5) {
        // CARDS: crisp upright rectangle
        float nx = abs(d.x) / (CARD_W * pump);
        float ny = abs(d.y) / (CARD_H * pump);
        vec2 ex = max(vec2(nx, ny) - 1.0, 0.0);
        return 1.0 - smoothstep(0.0, EDGE_SOFT / (CARD_H * pump),
                                length(ex));
    } else if (mode < 1.5) {
        float r = length(d) / (DOT_R * pump);
        return 1.0 - smoothstep(0.7, 1.0, r);
    } else if (mode < 2.5) {
        float rx = abs(d.x) / (CARD_W * pump);
        float ry = abs(d.y) / (RIBBON_W * pump);
        return 1.0 - smoothstep(0.85, 1.0, max(rx, ry));
    }
    float s = max(abs(d.x), abs(d.y)) / (CONF_W * 1.6 * pump);
    return 1.0 - smoothstep(0.85, 1.0, s);
}

void main() {
    vec2 p = v_uv - 0.5;
    p.x *= u_aspect;

    float resp = u_resp;
    float bp = pow(u_beat, 1.5);

    // ---- feedback buffer:FULL keeps everything, FADE/SHORT decay ----
    vec4 prevP = max(texture(u_prev, v_uv), vec4(0.0));
    float decay = 1.0;
    if (u_trail > 0.5 && u_trail < 1.5) decay = FADE_DECAY;
    else if (u_trail > 1.5) decay = SHORT_DECAY;
    vec3 acc = prevP.rgb * decay;

    // ---- fresh paint this frame ----
    vec3 paint = vec3(0.0);
    float cover = 0.0;

    // ---- per-card colors computed ONCE (not per segment/pixel) ----
    vec3 cFace[N_CARDS];
    vec3 cPip[N_CARDS];
    for (int k = 0; k < N_CARDS; k++) {
        float lvl = u_band[k];
        vec3 pipBase = u_pcols[k % 5].rgb;
        float hueAmt = clamp(HUE_SHIFT_LVL * lvl
                       * (2.4 - resp) / HUE_NORM_RESP,
                       0.0, HUE_SHIFT_LVL);
        vec3 pipCol = hsv(fract(pipBase.x + hueAmt + u_hueShift),
                          pipBase.y, pipBase.z);
        pipCol *= 0.55 + BAND_PIP_LIVE * lvl * resp + 0.20 * bp * resp;
        cPip[k] = pipCol;
        cFace[k] = vec3(FACE_V * (1.0 - PIP_BAND_DIM * lvl));
    }

    // ---- streaks: repaint each card's whole traveled path ----
    for (int s = 0; s < MAX_SEGS; s++) {
        if (s >= u_nseg) break;
        vec4 ab = u_segs[s];
        vec2 a = ab.xy;
        vec2 b = ab.zw;
        int ci = int(u_segcard[s] + 0.5);
        float mode = u_headmode[ci];

        // cheap bounding-box reject before any distance math
        vec2 lo = min(a, b);
        vec2 hi = max(a, b);
        if (p.x < lo.x - STAMP_PAD || p.x > hi.x + STAMP_PAD
            || p.y < lo.y - STAMP_PAD || p.y > hi.y + STAMP_PAD) {
            continue;
        }

        vec3 pipCol = cPip[ci];
        vec3 faceCol = cFace[ci];
        vec3 streakCol = mix(faceCol, pipCol, TRAIL_MIX);

        float hw = streakHalf(mode, u_pump);
        float m = streakMask(p, a, b, hw, mode, u_pump);
        if (m > 0.0) {
            paint = mix(paint, streakCol, m);
            cover = max(cover, m);
        }
    }

    // ---- heads: the cards themselves at the live end ----
    for (int k = 0; k < N_CARDS; k++) {
        if (k >= u_ncard) break;
        vec2 c = u_head[k];
        float mode = u_headmode[k];

        vec3 pipCol = cPip[k];
        vec3 faceCol = cFace[k];

        // head bbox reject before silhouette math
        if (abs(p.x - c.x) > HEAD_PAD || abs(p.y - c.y) > HEAD_PAD) {
            continue;
        }
        float hm = headMask(p - c, mode, u_pump);
        if (hm > 0.0) {
            vec3 headCol;
            if (mode > 0.5 && mode < 1.5) headCol = pipCol;
            else if (mode < 0.5 || mode > 3.5) {
                // card face carries a pip at its center
                float pip = 1.0 - smoothstep(PIP_R,
                                PIP_R + EDGE_SOFT, length(p - c));
                headCol = mix(faceCol, pipCol, pip);
            } else {
                headCol = mix(faceCol, pipCol, TRAIL_MIX);
            }
            headCol *= 1.0 + LEAD_BRIGHT;
            paint = mix(paint, headCol, hm);
            cover = max(cover, hm);
        }
    }

    vec3 col = acc + paint * cover;

    // ---- table backdrop: visible where nothing is painted ----
    vec3 table;
    if (u_table < 0.5) {
        float v = FELT_V + FELT_BEAT * (u_ch[0] * u_amt[0] + bp) * resp
                + 0.02 * fbm(vec3(p * 2.0, u_time * 0.05));
        table = hsv(FELT_H + u_hueShift * 0.5, FELT_S, v);
    } else if (u_table < 1.5) {
        float vig = 1.0 - DARK_VIGN * length(v_uv - 0.5) * 0.9;
        table = vec3(DARK_V * vig + DARK_BEAT * bp * resp * vig);
    } else {
        float fold = sin(p.x * VEL_FOLD * 6.2831853 + 0.7 * p.y);
        float v = VEL_V + VEL_FOLD_V * (0.5 + 0.5 * fold)
                + 0.03 * bp * resp;
        table = hsv(VEL_H + u_hueShift * 0.3, VEL_S, v);
    }
    col = max(col, table * (1.0 - min(cover * 1.5, 1.0)));

    // soft global shoulder, then cap — no white blowout
    col = col / (1.0 + SHOULDER_GAIN
                 * max(max(col.r, col.g), col.b));
    frag = vec4(clamp(col, vec3(0.0), vec3(CAP_VALUE)), 1.0);
}
"""


class _Card:
    __slots__ = ("x", "y", "vx", "vy", "rest", "sliding", "band",
                 "born", "live", "shape", "trail", "sample_acc")

    def __init__(self):
        self.live = False
        self.trail = []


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
        self.hue = 0.0
        self.palette_id = 0
        self.colors = list(PAL_ROYALS)
        self.deal_clock = 0.0
        self.sim_acc = 0.0
        self._prev_beat = 0.0
        self.aspect = 16.0 / 9.0
        self.cards = [_Card() for _ in range(N_CARDS)]

    # ---- W recolor: fixed families + a truly random roll ----
    def action_recolor(self, app):
        self.palette_id = (self.palette_id + 1) % (len(PALETTES) + 1)
        if self.palette_id < len(PALETTES):
            self.colors = list(PALETTES[self.palette_id])
            self.hue = 0.0
        else:
            hs = random.sample(range(10), 3)
            self.colors = [(h / 10.0 + random.uniform(-0.03, 0.03),
                            random.uniform(0.65, 0.95),
                            random.uniform(0.75, 0.95))
                           for h in hs]
            self.hue = random.random()
        self._deconflict()

    def _deconflict(self):
        """Ensure palette hues stay mutually distinct."""
        hs = [c[0] for c in self.colors]
        for i in range(len(hs)):
            for j in range(i + 1, len(hs)):
                d = abs(hs[i] - hs[j])
                d = min(d, 1.0 - d)
                if d < 0.08:
                    hs[j] = (hs[j] + 0.33) % 1.0
        self.colors = [(h, c[1], c[2]) for h, c in zip(hs, self.colors)]

    def action_slot_label(self, slot):
        if slot == 1:
            return "RECOLOR: %s" % PAL_NAMES[self.palette_id]
        return "-"

    # ---- spawn / physics ----
    def _roll_shape(self):
        return random.randrange(5)

    def _spawn(self, omode, now):
        for c in self.cards:
            if c.live:
                continue
            c.x = random.uniform(-WALL_X, WALL_X) * 0.9
            if omode == 3 and random.random() < MONSOON_TOP_FRAC:
                c.y = random.uniform(0.30, CEIL_Y * 0.9)
                spd = SPEED_MEAN * (1.0 + SPEED_SPREAD
                                    * random.uniform(-1, 1))
                c.vx = spd * (1.0 if random.random() < 0.7 else -1.0)
                c.vy = -random.uniform(0.1, 0.4)
            else:
                c.y = random.uniform(FLOOR_Y * 0.8, 0.10)
                ang = random.uniform(-0.35, 0.35)
                if omode == 1:
                    ang += UPHILL_BIAS * random.choice([1.0, 0.5])
                if omode == 2:
                    ang = random.uniform(-SPRINK_ANGLE / 2,
                                         SPRINK_ANGLE / 2)
                spd = SPEED_MEAN * (1.0 + SPEED_SPREAD
                                    * random.uniform(-1, 1))
                dirsign = 1.0 if random.random() < 0.7 else -1.0
                c.vx = math.cos(ang) * spd * dirsign
                c.vy = math.sin(ang) * spd
            # per-card bounce personality: low rest dies fast, high
            # rest bounces long before exhausting its energy
            c.rest = random.uniform(REST_LO, REST_HI)
            c.sliding = False
            c.shape = self._roll_shape()
            c.band = random.randrange(5)
            c.trail = [(c.x, c.y)]
            c.sample_acc = 0.0
            c.born = now
            c.live = True
            return

    def _step(self, now, dt):
        aspect = self.aspect
        wallx = WALL_X * aspect
        for c in self.cards:
            if not c.live:
                continue
            if now - c.born > MAX_LIFE:
                c.live = False
                continue

            if c.sliding:
                # spent: slide along the ground with friction until
                # it exits the frame
                c.x += c.vx * dt
                c.vx *= max(0.0, 1.0 - SLIDE_FRICTION * dt)
                c.y = FLOOR_Y
            else:
                c.vy -= GRAVITY * dt
                c.x += c.vx * dt
                c.y += c.vy * dt
                if random.random() < TURN_CHANCE:
                    c.vx *= (1.0 + TURN_STRENGTH
                             * random.uniform(-1.0, 1.0))
                    c.vx = max(-1.4, min(1.4, c.vx))
                if random.random() < KICK_CHANCE and c.vy < 0.1:
                    c.vy = KICK_VY * random.uniform(0.6, 1.2)
                if c.y < FLOOR_Y:
                    c.y = FLOOR_Y
                    c.vy = abs(c.vy) * c.rest * random.uniform(0.9, 1.1)
                    if c.vy < SLIDE_VY:
                        # energy spent: settle into the ground slide
                        c.sliding = True
                        c.vy = 0.0
                if c.y > CEIL_Y:
                    c.y = CEIL_Y
                    c.vy = -abs(c.vy) * c.rest
                # walls: CHAOS lets cards exit, other modes reflect
                if abs(c.x) > wallx:
                    if self._wall_reflect():
                        c.x = max(-wallx, min(wallx, c.x))
                        c.vx = -c.vx
                    elif c.sliding or abs(c.x) > wallx * EXIT_MARGIN:
                        c.live = False
                        continue

            # decimated path history for the persistent streak
            c.sample_acc += dt
            if c.sample_acc >= TRAIL_SAMPLE_S:
                c.sample_acc -= TRAIL_SAMPLE_S
                c.trail.append((c.x, c.y))
                if len(c.trail) > TRAIL_MAX_POINTS:
                    c.trail.pop(0)

    def _wall_reflect(self):
        # CHAOS (mode 0): cards fly out of frame. Other modes keep
        # them bouncing between the walls.
        omode = self._omode
        return omode != 0

    def update_cpu(self, app, vals, dt, now):
        try:
            w, h = app.size
            self.aspect = w / max(h, 1)
        except Exception:
            pass

        self._omode = int(round(app.mode_value(4))) % 4
        smode = int(round(app.mode_value(0))) % 5

        resp = app.mode_value(3)
        beat = app.last_beat
        rate = DEAL_RATE * (1.0 + BEAT_PUSH * beat * resp)
        self.deal_clock += dt * rate
        if beat >= 0.5 and self._prev_beat < 0.5:
            self.deal_clock += BEAT_JUMP * resp
        self._prev_beat = beat
        while self.deal_clock >= 1.0:
            self.deal_clock -= 1.0
            if random.random() < SPAWN_KEEP:
                self._spawn(self._omode, now)

        # MIXED keeps cards dominant: force ~60% to card shape
        if smode == 4:
            for c in self.cards:
                if c.live and random.random() < 0.10:
                    c.shape = 0 if random.random() < 0.6 \
                        else random.randrange(1, 5)

        self.sim_acc += dt
        while self.sim_acc >= SIM_STEP:
            self.sim_acc -= SIM_STEP
            self._step(now, SIM_STEP)

    def bind_uniforms(self, prog, app, vals, data, now):
        super().bind_uniforms(prog, app, vals, data, now)
        app.ping.color_attachments[0].use(0)
        self._set(prog, "u_prev", 0)

        self._set(prog, "u_trail", app.mode_value(5))
        resp = app.mode_value(3)
        pump = 1.0 + STAMP_PUMP * data["groups"][0] * resp
        self._set(prog, "u_pump", pump)
        self._set(prog, "u_resp", resp)
        self._set(prog, "u_shape", app.mode_value(0))
        self._set(prog, "u_table", app.mode_value(2))
        self._set(prog, "u_aspect", self.aspect)
        self._set(prog, "u_hueShift", self.hue)
        cols = [self.colors[i % len(self.colors)] for i in range(5)]
        self._set(prog, "u_pcols",
                  tuple((h, s, v, 0.0) for (h, s, v) in cols[:5]))

        groups = data["groups"]
        amts = [1.0] * 5
        try:
            amts = list(app.channel_amounts)
        except Exception:
            pass

        smode = app.mode_value(0)
        heads, headmodes, bands = [], [], []
        segs, segcard = [], []
        live_idx = {}
        for c in self.cards:
            if not c.live:
                continue
            idx = len(heads)
            shape = c.shape if smode > 3.5 else int(round(smode))
            heads.append((c.x, c.y))
            headmodes.append(shape)
            bands.append(groups[c.band] * amts[c.band])
            live_idx[id(c)] = idx
            # whole traveled path as decimated packed segments
            pts = c.trail + [(c.x, c.y)]
            for i in range(len(pts) - 1):
                if len(segs) >= MAX_SEGS:
                    break
                ax, ay = pts[i]
                bx, by = pts[i + 1]
                segs.append((ax, ay, bx, by))
                segcard.append(float(idx))
            if len(segs) >= MAX_SEGS:
                break

        ncard = len(heads)
        nh = N_CARDS - ncard
        heads += [(0.0, 0.0)] * nh
        headmodes += [0] * nh
        bands += [0.0] * nh
        nseg = len(segs)
        ns = MAX_SEGS - nseg
        segs += [(0.0, 0.0, 0.0, 0.0)] * ns
        segcard += [0.0] * ns
        self._set(prog, "u_head", tuple(heads))
        self._set(prog, "u_headmode", tuple(headmodes))
        self._set(prog, "u_band", tuple(bands))
        self._set(prog, "u_segs", tuple(segs))
        self._set(prog, "u_segcard", tuple(segcard))
        self._set(prog, "u_nseg", nseg)
        self._set(prog, "u_ncard", ncard)
