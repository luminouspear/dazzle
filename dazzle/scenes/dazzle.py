# dazzle/scenes/dazzle.py
# DAZZLE — the app's signature effect. Neon shape systems over a dynamic grid, feedback-buffer
# ghosts (cheap: <= 64 segments per frame; history lives in the buf).
#
# CONTROLS:
#   Q SYSTEM    — shape system on screen:
#                 NETS (2 large bouncing polygon nets — the classic)
#                 TRIADS (6 small drifting triangles, flutter-spinning)
#                 ORBS (8 glowing rings, pulsing with their bands)
#                 BATONS (12 radial batons on a drifting hub — each
#                 baton is mapped to a frequency band and its length
#                 springs 66%..125% of a NET edge with that band,
#                 juicy attack, elastic release; hub radius constant)
#                 SWARMLINE (14 short glowing dashes ricocheting)
#   W RECOLOR   — action: hue reshuffle + solid <-> gradient scheme
#   E GRID      — grid style: FAN / RINGS / LATTICE / SPIRAL / HEX /
#                 WAVES (bright, beat-flash driven, rms-fueled).
#                 HEX: receding honeycomb, ring = band, cells flare
#                 on beats. WAVES: oscilloscope sea of 7 horizontal
#                 lines, each riding its own band, amplitude from
#                 bass/rms.
#   R GHOSTS    — ghosting effect: STREAK / SMEAR / PULL / SHIMMER
#   T TRAILS    — decay depth: GHOST / PENCIL / INK / ETERNAL
#   Y EASE      — motion: LINEAR / GLIDE / SPRING / PENDULUM
import math
import random

from pyglet.window import key as K

from .base import Scene, COMMON_GLSL

# ------------------------------------------------------------------
# NAMED CONSTANTS — tuning dials (no magic numbers in logic).
# ------------------------------------------------------------------

MAXE = 64                   # per-frame segment capacity

# --- Q SYSTEM ids ---
SYS_NETS = 0
SYS_TRIADS = 1
SYS_ORBS = 2
SYS_BATONS = 3
SYS_SWARMLINE = 4

# system descriptor: (count, sides, edges/shape est, size, speed mult)
SYSTEMS = {
    SYS_NETS:     (2, 4, 0, 1.00, 1.00),   # closed polygons, big
    SYS_TRIADS:   (6, 3, 0, 0.16, 1.60),   # small triangles, frantic
    SYS_ORBS:     (5, 1, 0, 0.10, 0.70),  # 12-gon rings, lazy drift
    SYS_BATONS:   (12, 0, 0, 1.00, 0.55),  # 12 radial batons, band-spoked
    SYS_SWARMLINE:(14, 2, 0, 0.22, 2.20),  # 2-point dashes, fast
}

# --- T TRAILS ---
TRAIL_DECAY = [0.98, 0.985, 0.99, 0.995]
FRESH_PAINT = 0.85

# --- motion ---
MOTION_BASE = 0.22
BOUNCE_KEEP = -1.0
SHAPE_PAD = 0.08            # size in uv units per system-size unit

# --- ORBS specifics ---
ORBS_PULSE_GAIN = 0.5       # band -> ring radius swell
ORBS_PULSE_BASE = 1.0

# --- BATONS specifics (Q mode 4: replaces CASCADE) ---
BATON_COUNT = 12            # radial batons; bands wrap around 5 groups
BATON_RADIUS = 0.20         # hub radius in uv units (stays constant)
BATON_LEN_MIN = 0.66        # baton length at zero band level,
                            # as a multiple of the NET edge length
BATON_LEN_MAX = 1.25        # ...at full band level
BATON_ATK = 14.0            # spring envelope attack (1/s): juicy snap
BATON_REL = 3.2             # spring envelope release (1/s): juicy fall
BATON_OVERSHOOT = 1.35      # spring overshoot clamp on the envelope
BATON_ROT_HZ = 0.05         # slow rotation of the whole baton fan
BATON_REF_LEN = 0.28        # baton-length reference: the average NET
                            # edge measured in uv units, so the
                            # MIN/MAX factors are relative to NETS

# --- TRIADS specifics ---
TRIAD_SPIN = 1.9            # rad/s self-spin
TRIAD_SPIN_JITTER = 2.1

# --- SWARMLINE specifics ---
SWARM_STRETCH = 1.0         # dash length (seconds of travel)

# --- E GRID (user-tuned hot constants) ---
GRID_FAN = 0.0
GRID_RINGS = 1.0
GRID_LATTICE = 2.0
GRID_SPIRAL = 3.0
GRID_HEX = 4.0
GRID_WAVES = 5.0
GRID_SCROLL = 0.35
GRID_ROWS = 12
GRID_HORIZON = 0.0
GRID_BASE = 0.25
GRID_BASS_GAIN = 0.50
GRID_BEAT_GAIN = 0.32
GRID_BEAT_FLASH = 0.35
GRID_RMS_GAIN = 0.20
GRID_RESP = 1.0             # grid audio responsiveness (independent)
GRID_TINT_HUE = 0.62
GRID_HUE_BEAT = 0.10
GRID_ROW_PERSP = 0.55
GRID_BASS_FLOW = 0.9
# --- HEX specifics ---
HEX_SIZE = 0.045            # hex cell radius (uv y units)
HEX_LIT_GAIN = 0.55         # beat/bass -> lit-cell brightness add
HEX_LIT_BASE = 0.30         # resting wire brightness
# --- WAVES specifics ---
WAVES_COUNT = 7.0           # number of horizontal wave lines
WAVES_AMP = 0.05            # resting wave amplitude (uv)
WAVES_MUSIC_AMP = 0.16      # added amplitude at full band level
WAVES_HZ = 0.35             # resting drift rate of the wave phase
WAVES_LINE_TIGHT = 260.0    # line thinness (higher = thinner)

# --- R GHOST modes ---
GHOST_STREAK = 0.0
GHOST_SMEAR = 1.0
GHOST_PULL = 2.0
GHOST_SHIMMER = 3.0
R_GHOST_MAP = [GHOST_STREAK, GHOST_SMEAR, GHOST_PULL, GHOST_SHIMMER]

# --- R RESPONSE (grid/audio trim rides ghost selection; shape
# response uses its own constant) ---
RESPONSE_PRESETS = [0.5, 1.0, 1.6, 2.4]
BAND_PAINT_GAIN = 0.35
BAND_SPEED_GAIN = 0.5

# --- beat ---
BEAT_PAINT_LIFT = 0.6
BEAT_SPEED_SURGE = 0.6

# --- Y EASE ---
EASE_GLIDE_HZ = 0.25
EASE_SPRING_RELAX = 6.0
EASE_PEND_HZ = 0.18
EASE_DEPTH = 0.75

# --- colors: unconstrained full-wheel palette ---
HUE_START = [0.52, 0.85, 0.10, 0.66]    # one hue slot per agent
HUE_JUMP = 0.31
HUE_DRIFT = 0.045           # continuous wheel drift per second
HUE_EDGE_SPREAD = 0.16      # hue spread across a shape's edges
HUE_WOBBLE = 0.03
HUE_WOBBLE_HZ = 0.23
HUE_SYSTEM_SHIFT = 0.11     # hue offset between systems on Q change
HUE_SAT = 0.90
GRADIENT_AGE = 0.35

SHOULDER_GAIN = 0.01
CAP_VALUE = 1.0

OPTS = [
    {"name": "SYSTEM",
     "labels": ["NETS", "TRIADS", "ORBS", "BATONS", "SWARMLINE"],
     "values": [SYS_NETS, SYS_TRIADS, SYS_ORBS, SYS_BATONS,
                SYS_SWARMLINE]},                        # slot 0 (Q)
    {"name": "RECOLOR", "labels": ["-"], "values": [0.0]},  # W action
    {"name": "GRID",
     "labels": ["FAN", "RINGS", "LATTICE", "SPIRAL", "HEX", "WAVES"],
     "values": [GRID_FAN, GRID_RINGS, GRID_LATTICE, GRID_SPIRAL,
                GRID_HEX, GRID_WAVES]},                # slot 2 (E)
    {"name": "GHOSTS",
     "labels": ["STREAK", "SMEAR", "PULL", "SHIMMER"],
     "values": [0.0, 1.0, 2.0, 3.0]},                       # slot 3 (R)
    {"name": "TRAILS",
     "labels": ["GHOST", "PENCIL", "INK", "ETERNAL"],
     "values": [0.0, 1.0, 2.0, 3.0]},                       # slot 4 (T)
    {"name": "EASE",
     "labels": ["LINEAR", "GLIDE", "SPRING", "PENDULUM"],
     "values": [0.0, 1.0, 2.0, 3.0]},                       # slot 5 (Y)
]

ACTIONS = {K.W: "action_recolor"}

_GLSL_DEFS = """
#define MAXE            %d
#define FRESH_PAINT     %.3f
#define GRID_SCROLL     %.3f
#define GRID_ROWS       %d
#define GRID_HORIZON    %.3f
#define GRID_BASE       %.3f
#define GRID_RESP       %.3f
#define GRID_BASS_GAIN  %.3f
#define GRID_BEAT_GAIN  %.3f
#define GRID_BEAT_FLASH %.3f
#define GRID_RMS_GAIN   %.3f
#define GRID_TINT_HUE   %.3f
#define GRID_HUE_BEAT   %.3f
#define GRID_ROW_PERSP  %.3f
#define GRID_BASS_FLOW  %.3f
#define HEX_SIZE        %.3f
#define HEX_LIT_GAIN    %.3f
#define HEX_LIT_BASE    %.3f
#define WAVES_COUNT     %.3f
#define WAVES_AMP       %.3f
#define WAVES_MUSIC_AMP %.3f
#define WAVES_HZ        %.3f
#define WAVES_TIGHT     %.3f
#define HUE_SAT         %.3f
#define GRADIENT_AGE    %.3f
#define BEAT_PAINT_LIFT %.3f
#define BAND_PAINT_GAIN %.3f
#define SHOULDER_GAIN   %.3f
#define CAP_VALUE       %.3f
""" % (MAXE, FRESH_PAINT, GRID_SCROLL, GRID_ROWS, GRID_HORIZON,
       GRID_BASE, GRID_RESP, GRID_BASS_GAIN, GRID_BEAT_GAIN, GRID_BEAT_FLASH,
       GRID_RMS_GAIN, GRID_TINT_HUE, GRID_HUE_BEAT, GRID_ROW_PERSP,
       GRID_BASS_FLOW, HEX_SIZE, HEX_LIT_GAIN, HEX_LIT_BASE,
       WAVES_COUNT, WAVES_AMP, WAVES_MUSIC_AMP, WAVES_HZ,
       WAVES_LINE_TIGHT, HUE_SAT, GRADIENT_AGE, BEAT_PAINT_LIFT,
       BAND_PAINT_GAIN, SHOULDER_GAIN, CAP_VALUE)

FRAG_SRC = """
#version 330
""" + COMMON_GLSL + _GLSL_DEFS + """
uniform sampler2D u_prev;
uniform vec2  u_res;
uniform float u_time;
uniform float u_rms;
uniform float u_beat;
uniform float u_decay;
uniform float u_ghost;
uniform float u_ch[5];
uniform float u_amt[5];
uniform float u_scheme;
uniform float u_gstyle;
uniform float u_sens;
uniform int   u_nedges;
uniform vec4  u_seg[MAXE];
uniform float u_ebri[MAXE];
uniform float u_ehue[MAXE];
in  vec2 v_uv;
out vec4 frag;

float gsegDist(vec2 p, vec2 a, vec2 b, float aspect) {
    vec2 pa = vec2((p.x - a.x) * aspect, p.y - a.y);
    vec2 pb = vec2((p.x - b.x) * aspect, p.y - b.y);
    vec2 ab = pb - pa;
    float h = clamp(dot(pa, ab) / max(dot(ab, ab), 1e-9),
                    0.0, 1.0);
    return length(pa - ab * h);
}

void main() {
    float aspect = u_res.x / u_res.y;

    // ---- bright dynamic grid ----
    vec3 col = vec3(0.0);
    float gridLv = u_ch[0] * u_amt[0];
    float lean = 0.09 * sin(u_time * 0.11)
               + 0.05 * sin(u_time * 0.23 + 1.7);
    float vanishX = 0.5 + lean;
    float vanishY = GRID_HORIZON - 0.012 * sin(u_time * 0.17 + 3.1);
    float dy = v_uv.y - vanishY;
    float persp = max(dy, 0.002);
    float below = step(vanishY, v_uv.y);
    float gx = v_uv.x - vanishX;

    float vphase = gx / persp * 0.42 + lean * 3.0;
    float fan = abs(fract(vphase) - 0.5) * 2.0;
    float rows = GRID_ROW_PERSP * log(max(persp, 0.02))
               * float(GRID_ROWS)
               + u_time * GRID_SCROLL * (1.0 + GRID_BASS_FLOW * gridLv);
    float frows = abs(fract(rows) - 0.5) * 2.0;
    float fanMask = max(smoothstep(0.90, 1.0, 1.0 - fan),
                        smoothstep(0.90, 1.0, 1.0 - frows)) * below;

    float rr = length(vec2(gx * 1.4, dy * 2.2));
    float rings = abs(fract(rr * 7.0
                            - u_time * GRID_SCROLL * 2.0) - 0.5) * 2.0;
    float ringMask = smoothstep(0.88, 1.0, 1.0 - rings) * below;

    float lx = (gx * 3.0 - dy * 1.2) * 9.0 + u_time * GRID_SCROLL;
    float ly = rows * 0.9;
    float lat = max(abs(fract(lx) - 0.5) * 2.0,
                    abs(fract(ly) - 0.5) * 2.0);
    float latMask = smoothstep(0.90, 1.0, 1.0 - lat) * below;

    float ang = atan(gx, persp) + 2.0 * log(max(persp, 0.02))
              + u_time * 0.15;
    float spiral = abs(fract(ang * 3.0 / 6.2831853) - 0.5) * 2.0;
    float spMask = smoothstep(0.90, 1.0, 1.0 - spiral)
                 * smoothstep(0.88, 1.0, 1.0 - frows) * below;

    // ---- HEX: concentric honeycomb rings; cells light on beat ----
    // axial-ish hex lattice around the vanishing point, scaled by
    // distance so it reads as a receding honeycomb floor
    vec2 hp = vec2(gx * aspect / max(persp, 0.05),
                   1.0 / max(persp, 0.05)) * HEX_SIZE;
    hp += vec2(u_time * 0.05, u_time * GRID_SCROLL
               * (1.0 + GRID_BASS_FLOW * gridLv));
    // hex distance: two offset rectangular grids interleaved
    vec2 hhalf = vec2(1.5, 0.866) * 1.0;
    vec2 ha = fract(hp) - 0.5;
    vec2 hb = fract(hp + 0.5 * hhalf) - 0.5;
    // approximate hex cell metric: distance to nearest cell center
    // in a stretched hex norm
    float dxa = abs(ha.x) * 1.5 + abs(ha.y) * 0.866;
    float dxb = abs(hb.x) * 1.5 + abs(hb.y) * 0.866;
    vec2 hbest = (dxa < dxb) ? ha : hb;
    float dcell = min(dxa, dxb);
    // hexagon edge distance (0 at edge, 1 at center), classic trick
    float hexEdge = 1.0 - smoothstep(0.30, 0.52, dcell);
    // band selection via ternary chain (GLSL cannot index uniform
    // arrays dynamically — scenes.md §3)
    float ringSel = min(floor(length(hp) * 0.5), 4.0);
    float ringBand = (ringSel < 0.5) ? u_ch[0] * u_amt[0]
                   : (ringSel < 1.5) ? u_ch[1] * u_amt[1]
                   : (ringSel < 2.5) ? u_ch[2] * u_amt[2]
                   : (ringSel < 3.5) ? u_ch[3] * u_amt[3]
                                     : u_ch[4] * u_amt[4];
    float cellPop = HEX_LIT_BASE + HEX_LIT_GAIN * ringBand
                  + GRID_BEAT_FLASH * u_beat * ringBand;
    // sparkle: on strong beats a few cells flare via hash
    float spark = step(0.93, hash21(floor(hbest * 57.0)
                  + floor(u_time * 8.0)))
                * GRID_BEAT_FLASH * u_beat * 1.5;
    float hexMask = hexEdge * (cellPop + spark) * below;

    // ---- WAVES: oscilloscope sea of horizontal lines ----
    float waveAmp = WAVES_AMP + WAVES_MUSIC_AMP
                  * (gridLv * GRID_BASS_GAIN + u_rms * 0.5) * 3.0;
    float wmask = 0.0;
    for (int wi = 0; wi < 7; wi++) {
        float fw = float(wi);
        float wy = (fw + 0.5) / WAVES_COUNT;       // line's rest y
        float phase = u_time * WAVES_HZ * 6.2831853
                    + fw * 1.7;
        // each line rides its own frequency band
        float wb = u_ch[wi] * u_amt[wi];
        float amp = waveAmp * (0.55 + wb);
        float waveY = wy + amp * sin(v_uv.x * (5.0 + fw)
                      * 6.2831853 * 0.35 + phase);
        // secondary chop for texture
        waveY += amp * 0.4 * sin(v_uv.x * (11.0 - fw * 0.7)
                   * 6.2831853 - phase * 1.6);
        float dline = abs(v_uv.y - waveY);
        // lowest lines = bass = hottest: brightness by band
        float lineGlow = WAVES_TIGHT;
        wmask += exp(-dline * dline * lineGlow)
               * (0.30 + BAND_PAINT_GAIN * 2.0 * wb);
    }
    float wavesMask = wmask * below;

    float gmask = (u_gstyle < 0.5) ? fanMask
                : (u_gstyle < 1.5) ? ringMask
                : (u_gstyle < 2.5) ? latMask
                : (u_gstyle < 3.5) ? spMask
                : (u_gstyle < 4.5) ? hexMask : wavesMask;

    float depthFade = smoothstep(0.0, 0.05, dy)
                    * smoothstep(1.2, 0.35, dy);
    float wavefront = fract(u_time * 0.5);
    float wave = exp(-abs(persp - wavefront * 0.9) * 6.0)
               * GRID_BEAT_GAIN * u_beat * GRID_RESP;
    float flash = GRID_BEAT_FLASH * u_beat;
    float gridGlow = (GRID_BASE + GRID_BASS_GAIN * gridLv * GRID_RESP
                      + GRID_RMS_GAIN * u_rms)
                   * (1.0 + wave) * (1.0 + flash);
    float gridHue = fract(GRID_TINT_HUE + 0.08 * gridLv * GRID_RESP
                          + GRID_HUE_BEAT * u_beat);
    col += hsv(gridHue, 0.75, gmask * gridGlow * depthFade);

    // ---- shape systems: only this frame's segments ----
    for (int i = 0; i < MAXE; i++) {
        if (i >= u_nedges) break;
        vec4 sg = u_seg[i];
        float d = gsegDist(v_uv, sg.xy, sg.zw, aspect);
        float bri = u_ebri[i];
        if (bri <= 0.001) continue;
        float line = exp(-d * d * 2500.0)
                   + exp(-d * d * 400.0) * 0.18;
        col += hsv(u_ehue[i], HUE_SAT, line * bri);
    }

    // ---- ghost modes ----
    vec3 prev;
    if (u_ghost < 0.5) {
        prev = texture(u_prev, v_uv).rgb;
    } else if (u_ghost < 1.5) {
        vec2 px = vec2(3.0) / u_res;
        prev = (texture(u_prev, v_uv + vec2(px.x, 0)).rgb
              + texture(u_prev, v_uv - vec2(px.x, 0)).rgb
              + texture(u_prev, v_uv + vec2(0, px.y)).rgb
              + texture(u_prev, v_uv - vec2(0, px.y)).rgb) * 0.25;
    } else if (u_ghost < 2.5) {
        vec2 c = v_uv - 0.5;
        prev = texture(u_prev, 0.5 + c * 0.985).rgb;
    } else {
        float nz = hash21(floor(v_uv * u_res / 6.0)
                          + floor(u_time * 24.0));
        prev = texture(u_prev, v_uv).rgb * step(0.35, nz);
    }
    col = max(col, prev * u_decay);

    col = col / (1.0 + SHOULDER_GAIN * max(max(col.r, col.g), col.b));
    frag = vec4(clamp(col, vec3(0.0), vec3(CAP_VALUE)), 1.0);
}
"""

class _Agent:
    __slots__ = ("x", "y", "vx", "vy", "bounceAge", "spinPhase")

    def __init__(self, rng):
        self.x = rng.uniform(0.2, 0.8)
        self.y = rng.uniform(0.2, 0.8)
        ang = rng.uniform(0, 2 * math.pi)
        self.vx = math.cos(ang)
        self.vy = math.sin(ang)
        self.bounceAge = 1.0
        self.spinPhase = rng.uniform(0, 2 * math.pi)

class DazzleScene(Scene):
    scene_id = "dazzle"
    display_name = "Dazzle"
    default_params = (1.0, 0.6, 0.5, 1.1)
    needs_feedback = True
    OPTS = OPTS
    ACTIONS = ACTIONS
    interactive = True
    FRAG_SRC = FRAG_SRC

    def __init__(self):
        super().__init__()
        self.scheme = 0.0
        self.hues = list(HUE_START)
        self.net_phase = [0.0] * len(HUE_START)
        self.agents = []
        self.sys_hue_shift = 0.0
        for _s in range(16):        # capacity for the largest system
            rng = random.Random(random.random())
            self.agents.append(
                [_Agent(rng) for _v in range(12)])
            
    def update_cpu(self, app, vals, dt, now):
        """Capture the real frame dt for bind_uniforms (which doesn't
        receive dt from the app)."""
        self.dt_real = min(dt, 0.05)
        
    # ---- W: full-wheel reshuffle + scheme flip ----
    def action_recolor(self, app):
        self.scheme = 1.0 - self.scheme
        for i in range(len(self.hues)):
            self.hues[i] = ((self.hues[i] + HUE_JUMP
                             + random.random()
                             * (1.0 - 2.0 * HUE_JUMP)) % 1.0)

    def action_slot_label(self, slot):
        if slot == 1:
            return "RECOLOR: %s" % ("GRADIENT"
                                    if self.scheme > 0.5 else "SOLID")
        return "-"

    def _ease_factor(self, ease_mode, agents):
        t = self.ease_clock
        if ease_mode == 0.0:
            return 1.0
        if ease_mode == 1.0:        # GLIDE
            return 1.0 - EASE_DEPTH * 0.5 * (
                1.0 - math.sin(t * EASE_GLIDE_HZ * 2 * math.pi))
        if ease_mode == 2.0:        # SPRING
            age = min(ag.bounceAge for ag in agents)
            return 1.0 + EASE_DEPTH * math.exp(-age
                                               * EASE_SPRING_RELAX)
        ph = math.sin(t * EASE_PEND_HZ * 2 * math.pi)   # PENDULUM
        return 1.0 - EASE_DEPTH * 0.5 * (1.0 - abs(ph))

    def _step_agent(self, ag, spd, dt, size):
        ag.x += ag.vx * spd * dt
        ag.y += ag.vy * spd * dt
        ag.bounceAge += dt
        hit = False
        lo, hi = 0.03 + size, 0.97 - size
        if ag.x < lo or ag.x > hi:
            ag.vx *= BOUNCE_KEEP
            ag.x = min(max(ag.x, lo), hi)
            hit = True
        if ag.y < lo or ag.y > hi:
            ag.vy *= BOUNCE_KEEP
            ag.y = min(max(ag.y, lo), hi)
            hit = True
        if hit:
            ag.bounceAge = 0.0

    def _emit_polygon(self, cx, cy, size, n, rot, segs, ebris, ehues,
                      bri, base_hue):
        pts = []
        for v in range(n):
            a = rot + 2.0 * math.pi * v / n
            pts.append((cx + size * math.cos(a),
                        cy + size * math.sin(a)))
        for v in range(n):
            x0, y0 = pts[v]
            x1, y1 = pts[(v + 1) % n]
            if len(segs) >= MAXE:
                break
            frac = v / max(n, 1)
            segs.append((x0, y0, x1, y1))
            ebris.append(bri)
            ehues.append((base_hue + frac * HUE_EDGE_SPREAD
                          + HUE_WOBBLE * math.sin(
                              self.now * HUE_WOBBLE_HZ * 2
                              * math.pi + v * 2.4)) % 1.0)

    def _emit_dash(self, x, y, vx, vy, segs, ebris, ehues,
                   bri, base_hue, idx):
        ln = SWARM_STRETCH * 0.06
        nrm = math.hypot(vx, vy) or 1.0
        dx, dy = vx / nrm * ln, vy / nrm * ln
        if len(segs) >= MAXE:
            return
        segs.append((x - dx, y - dy, x + dx, y + dy))
        ebris.append(bri)
        ehues.append((base_hue + idx * HUE_EDGE_SPREAD * 0.4) % 1.0)

    def bind_uniforms(self, prog, app, vals, data, now):
        super().bind_uniforms(prog, app, vals, data, now)
        app.ping.color_attachments[0].use(0)
        self._set(prog, "u_prev", 0)
        self.now = now

        qi = int(round(app.mode_value(0))) % len(OPTS[0]["labels"])
        sys_id = int(OPTS[0]["values"][qi])
        ri = int(round(app.mode_value(2))) % len(OPTS[2]["labels"])
        gi = int(round(app.mode_value(3))) % len(R_GHOST_MAP)
        ti = int(round(app.mode_value(4))) % len(TRAIL_DECAY)
        ei = int(round(app.mode_value(5))) % 4
        count, sides, _ee, ssize, smult = SYSTEMS[sys_id]

        groups = data["groups"]
        amts = getattr(app, "channel_amounts", [1.0] * 5)
        bass = groups[0] * amts[0]
        sens = RESPONSE_PRESETS[gi]      # ghost slot doubles as trim

        dt = min(getattr(self, "dt_real", 0.016), 0.05)
        self.ease_clock = getattr(self, "ease_clock", 0.0) + dt
        # color drift (free palette)
        for i in range(len(self.hues)):
            self.net_phase[i] = ((self.net_phase[i] + HUE_DRIFT * dt)
                                 % 1.0)

        easeMul = self._ease_factor(float(ei), self.agents[0])
        speed = MOTION_BASE * smult * easeMul * (
            1.0 + BAND_SPEED_GAIN * sens * bass
            + BEAT_SPEED_SURGE * bass * sens)
        paint = FRESH_PAINT * (1.0 + BEAT_PAINT_LIFT
                               * data["beat"] * sens)
        sys_hue = (self.sys_hue_shift) % 1.0

        segs, ebris, ehues = [], [], []

        if sys_id == SYS_NETS:
            # two large closed polygon nets, band-locked per vertex
            for s in range(count):
                hue_base = (self.net_phase[s]
                            + self.hues[s]) % 1.0
                pts = []
                for v in range(sides + 2):
                    ag = self.agents[s][v]
                    bi = (v + s) % 5
                    band = groups[bi] * amts[bi]
                    spd = speed * (1.0 + BAND_SPEED_GAIN * sens
                                   * band)
                    self._step_agent(ag, spd, dt, ssize * 0.3)
                    pts.append((ag.x, ag.y))
                n = sides + 2                  # hexagon-capable nets
                for v in range(n):
                    x0, y0 = pts[v]
                    x1, y1 = pts[(v + 1) % n]
                    if len(segs) >= MAXE:
                        break
                    band = groups[(v + s) % 5] * amts[(v + s) % 5]
                    segs.append((x0, y0, x1, y1))
                    ebris.append(paint * (0.7 + BAND_PAINT_GAIN
                                          * sens * band))
                    ehues.append((hue_base
                                  + self.scheme * GRADIENT_AGE
                                  * v / n) % 1.0)

        elif sys_id == SYS_TRIADS:
            # six small spinning triangles, each rides its own band
            for s in range(count):
                ag = self.agents[s][0]
                bi = s % 5
                band = groups[bi] * amts[bi]
                spd = speed * (1.0 + BAND_SPEED_GAIN * sens * band)
                self._step_agent(ag, spd, dt, ssize)
                ag.spinPhase += (TRIAD_SPIN
                                 + TRIAD_SPIN_JITTER * band) * dt
                size = ssize * (1.0 + 0.3 * band)
                bri = paint * (0.7 + BAND_PAINT_GAIN * sens * band)
                hue_base = (self.net_phase[s % len(self.net_phase)]
                            + self.hues[s % len(self.hues)]
                            + sys_hue) % 1.0
                self._emit_polygon(ag.x, ag.y, size, 3, ag.spinPhase,
                                   segs, ebris, ehues, bri, hue_base)

        elif sys_id == SYS_ORBS:
            # eight rings breathing with their bands
            for s in range(count):
                ag = self.agents[s][0]
                bi = s % 5
                band = groups[bi] * amts[bi]
                spd = speed * (1.0 + 0.3 * sens * band)
                self._step_agent(ag, spd, dt, ssize)
                pop = ORBS_PULSE_BASE + ORBS_PULSE_GAIN * band
                size = ssize * pop
                bri = paint * (0.6 + BAND_PAINT_GAIN * sens * band)
                hue_base = (self.net_phase[s % len(self.net_phase)]
                            + self.hues[s % len(self.hues)]
                            + sys_hue * 2.0
                            + bi * 0.06) % 1.0
                self._emit_polygon(ag.x, ag.y, size, 12,
                                   now * 0.2 + ag.spinPhase,
                                   segs, ebris, ehues, bri, hue_base)

        elif sys_id == SYS_BATONS:
            # twelve radial batons on a shared drifting hub; each
            # baton is mapped to a frequency band (wrapping around
            # the 5 groups) and its LENGTH springs between
            # BATON_LEN_MIN and BATON_LEN_MAX of the NET edge length
            # with that band's level. Hub radius stays constant;
            # length change is the show.
            cxag = self.agents[0][0]
            spd0 = speed * (1.0 + BAND_SPEED_GAIN * sens * bass)
            self._step_agent(cxag, spd0, dt, 0.05)
            cx, cy = cxag.x, cxag.y

            # per-baton spring envelopes (persistent state)
            envs = getattr(self, "baton_env", None)
            if envs is None or len(envs) != BATON_COUNT:
                envs = self.baton_env = [0.0] * BATON_COUNT
            vels = getattr(self, "baton_vel", None)
            if vels is None or len(vels) != BATON_COUNT:
                vels = self.baton_vel = [0.0] * BATON_COUNT

            edge_len = BATON_REF_LEN            # NET edge reference
            rot0 = now * BATON_ROT_HZ * 2.0 * math.pi
            for b in range(BATON_COUNT):
                bi = b % 5
                band = groups[bi] * amts[bi]
                # spring envelope: fast snap up, elastic settle down
                target = band
                k = min(1.0, (BATON_ATK if band > envs[b]
                              else BATON_REL) * dt)
                # critically-damped-ish spring toward the band with
                # overshoot: velocity carried across frames
                force = (target - envs[b]) * (BATON_ATK
                          if band > envs[b] else BATON_REL)
                vels[b] = (vels[b] + force * dt) * 0.92
                envs[b] += vels[b] * dt
                envs[b] = min(max(envs[b], 0.0), BATON_OVERSHOOT)

                length = edge_len * (BATON_LEN_MIN
                          + (BATON_LEN_MAX - BATON_LEN_MIN)
                          * min(envs[b], 1.2))
                ang = rot0 + 2.0 * math.pi * b / BATON_COUNT
                # inner point sits ON the constant hub radius ring,
                # outer point extends outward by the spring length
                ix = cx + BATON_RADIUS * math.cos(ang)
                iy = cy + BATON_RADIUS * math.sin(ang)
                ox = cx + (BATON_RADIUS + length) * math.cos(ang)
                oy = cy + (BATON_RADIUS + length) * math.sin(ang)
                if len(segs) >= MAXE:
                    break
                bri = paint * (0.55 + BAND_PAINT_GAIN * sens * band)
                hue_b = (self.net_phase[b % len(self.net_phase)]
                         + self.hues[b % len(self.hues)]
                         + b * 0.075 + sys_hue) % 1.0
                segs.append((ix, iy, ox, oy))
                ebris.append(bri)
                ehues.append(hue_b)

        else:  # SYS_SWARMLINE
            for s in range(count):
                ag = self.agents[s][0]
                bi = s % 5
                band = groups[bi] * amts[bi]
                spd = speed * (1.0 + BAND_SPEED_GAIN * sens * band)
                self._step_agent(ag, spd, dt, 0.04)
                bri = paint * (0.65 + BAND_PAINT_GAIN * sens * band)
                hue_base = (self.net_phase[s % len(self.net_phase)]
                            + self.hues[s % len(self.hues)]) % 1.0
                self._emit_dash(ag.x, ag.y, ag.vx, ag.vy,
                                segs, ebris, ehues, bri, hue_base, s)

        n = len(segs)
        import numpy as np

        n = len(segs)
        seg_arr = np.zeros((MAXE, 4), dtype="f4")
        bri_arr = np.zeros(MAXE, dtype="f4")
        hue_arr = np.zeros(MAXE, dtype="f4")
        for i in range(n):
            seg_arr[i, 0], seg_arr[i, 1], seg_arr[i, 2], seg_arr[i, 3] = segs[i]
            bri_arr[i] = ebris[i]
            hue_arr[i] = ehues[i]

        self._set(prog, "u_nedges", n)          # scalar int: fine via _set
        try:
            prog["u_seg"].value = seg_arr       # vec4[64]: needs (64, 4) shape
            prog["u_ebri"].value = bri_arr      # float[64]: needs (64,) shape
            prog["u_ehue"].value = hue_arr
        except Exception as exc:
            print("[dazzle] segment uniform upload failed: %r" % (exc,),
                  flush=True)
        self._set(prog, "u_decay", TRAIL_DECAY[ti])
        self._set(prog, "u_ghost", float(gi))
        self._set(prog, "u_gstyle", OPTS[2]["values"][ri])
        self._set(prog, "u_sens", sens)
        self._set(prog, "u_rms", data["rms"])
        self._set(prog, "u_beat", data["beat"])
        self._set(prog, "u_scheme", self.scheme)