# dazzle/scenes/hypertube.py
# HYPERTUBE — the radial cousin of Hyper Tunnel: instead of square
# walls we fly through the inside of a cylindrical "donut" tube,
# rendered with the same cheap analytic trick (no ray-marching) and
# the same aesthetic: glowing grid on the tube wall, longitudinal
# struts, parallax starfield through the open bore, horizon glow, and
# a perceivable horizon line with a few degrees of motorcycle-style
# banking into the curve.
#
# CONTROLS:
#   Q TUBE      — CLASSIC (straight donut, grid wall) / FAT (fat
#                 torus, tight radius) / SKINNY (long hula-hoop) /
#                 SNAKE (the path curves — camera banks and whips
#                 around bends) / NESTED (concentric tubes you fly
#                 between, rings within rings)
#   W RECOLOR   — action: solid <-> gradient hue scheme, fresh roll
#   E STRUTS    — SQUARE / TRIANGLE / BLADE / PULSE (as Tunnel)
#   R GLOW      — BREATH / GROOVE / BLAZE / STROBE (as Tunnel)
#   T SPEED     — CALM / NORMAL / FAST / WARP (as Tunnel)
#   Y FEEL      — STEADY / DRIFTY / WILD / MANIC: roll, speed surge,
#                 beat punch (banking amplitude scales with roll)
#
# Band invariant: bass drives the deepest glow near the horizon;
# highs light the far detail.
from .base import Scene, COMMON_GLSL, INTERACT_UNIFORMS
from pyglet.window import key as K
import random

# ------------------------------------------------------------------
# NAMED CONSTANTS — tuning dials (no magic numbers in logic).
# ------------------------------------------------------------------

# --- Q TUBE indices ---
TUBE_CLASSIC = 0.0        # straight donut tunnel
TUBE_FAT     = 1.0        # fat torus: tight radius, wide bore feel
TUBE_SKINNY  = 2.0        # long hula-hoop: large radius, deep view
TUBE_SNAKE   = 3.0        # curving path, camera banks around bends
TUBE_NESTED  = 4.0        # concentric tubes, nested rings

# --- T SPEED: multipliers on the classic speed formula ---
SPEED_PRESETS = [0.6, 1.0, 1.6, 2.4]   # CALM/NORMAL/FAST/WARP
SPEED_BASS_BOOST = 3.5
SPEED_BASE = 1.2

# --- tube geometry ---
TUBE_R_CLASSIC = 1.30       # classic bore radius (slightly wider
                            # than Tunnel's corridor for roundness)
TUBE_R_FAT     = 0.95       # FAT torus radius
TUBE_R_SKINNY  = 1.90       # SKINNY radius (deep, hoop-like view)
TUBE_R_NEST    = 1.30       # NESTED inner bore
NEST_GAP       = 0.85       # spacing between nested tube shells
RADIUS_BREATH  = 0.22       # radius breathing amplitude
RADIUS_BASS    = 0.14       # bass-driven radius wobble
RAY_FWD        = 1.4        # camera forward focal (fov feel)
MAX_DEPTH      = 39.0       # ray clamp distance
DEPTH_FADE     = 0.09       # exponential wall fade with distance
GRID_SCALE_BASE = 2.0       # wall grid density base
GRID_SCALE_PARAM = 3.0      # extra density from u_s[2]

# --- SNAKE banking: how the path and camera curve ---
SNAKE_BEND    = 1.60        # angular bend rate along the path
SNAKE_BANK    = 0.22        # max camera bank radians into the curve
BANK_ROLL_SCALE = 0.6      # how much Y roll adds to banking
HORIZON_PITCH = 0.06       # horizon line sits slightly above center

# --- struts (E) ---
STRUT_EDGE_LO = 0.88
STRUT_EDGE_HI = 0.98
TRI_FREQ      = 5.0
TRI_DEPTH     = 0.85
BLADE_SHARP   = 9.0
PULSE_FREQ    = 6.0
PULSE_SPEED   = 18.0

# --- glow (R) ---
GLOW_PRESETS   = [0.35, 1.0, 2.1, 3.6]
GLOW_BASS_NEAR = 1.2
GLOW_HIGH_FAR  = 0.9
RMS_FLICKER    = 0.6
FLICKER_HZ     = 8.0

# --- rings/pipe/stars/horizon (Tunnel aesthetics preserved) ---
RING_COUNT    = 14.0        # rings per depth unit
PIPE_STRIPE   = 6.0         # wall seam pipe stripe spatial freq
PIPE_FLOW     = 18.0        # stripe flow speed
STAR_LAYERS   = 3
STAR_DENSITY  = 90.0
STAR_BASE     = 0.30
STAR_GAIN     = 1.6
HORIZON_CORE  = 0.15
HORIZON_GAIN  = 0.4
HORIZON_BEAT  = 0.35
CENTER_BEAT   = 0.15
WASH_BASE     = 0.06
WASH_GAIN     = 0.35

# --- W recolor ---
SCHEME_SOLID    = 0.0
SCHEME_GRADIENT = 1.0

# --- Y FEEL: (roll amplitude, speed surge, beat punch) ---
FEEL_PRESETS = [
    (0.15, 0.15, 0.35),     # STEADY
    (0.30, 0.40, 0.60),     # DRIFTY
    (0.55, 0.90, 0.95),     # WILD
    (0.90, 1.80, 1.40),     # MANIC
]
ROLL_BASE  = 0.3
SURGE_BASS = 0.35

OPTS = [
    {"name": "TUBE",
     "labels": ["CLASSIC", "FAT", "SKINNY", "SNAKE", "NESTED"],
     "values": [TUBE_CLASSIC, TUBE_FAT, TUBE_SKINNY, TUBE_SNAKE,
                TUBE_NESTED]},                          # slot 0 (Q)
    {"name": "RECOLOR", "labels": ["-"], "values": [0.0]},  # W action
    {"name": "STRUTS",
     "labels": ["SQUARE", "TRIANGLE", "BLADE", "PULSE"],
     "values": [0.0, 1.0, 2.0, 3.0]},                   # slot 2 (E)
    {"name": "GLOW",
     "labels": ["BREATH", "GROOVE", "BLAZE", "STROBE"],
     "values": [0.0, 1.0, 2.0, 3.0]},                   # slot 3 (R)
    {"name": "SPEED",
     "labels": ["CALM", "NORMAL", "FAST", "WARP"],
     "values": [0.0, 1.0, 2.0, 3.0]},                   # slot 4 (T)
    {"name": "FEEL",
     "labels": ["STEADY", "DRIFTY", "WILD", "MANIC"],
     "values": [0.0, 1.0, 2.0, 3.0]},                   # slot 5 (Y)
]

ACTIONS = {K.W: "action_recolor"}

_GLSL_DEFS = """
#define TUBE_R_CLASSIC %.3f
#define TUBE_R_FAT     %.3f
#define TUBE_R_SKINNY  %.3f
#define TUBE_R_NEST    %.3f
#define NEST_GAP       %.3f
#define RADIUS_BREATH  %.3f
#define RADIUS_BASS    %.3f
#define RAY_FWD        %.3f
#define MAX_DEPTH      %.2f
#define DEPTH_FADE     %.3f
#define GRID_SCALE_BASE %.2f
#define GRID_SCALE_PARAM %.2f
#define SNAKE_BEND     %.3f
#define SNAKE_BANK     %.3f
#define BANK_ROLL_SCALE %.2f
#define HORIZON_PITCH  %.3f
#define STRUT_EDGE_LO  %.3f
#define STRUT_EDGE_HI  %.3f
#define TRI_FREQ       %.2f
#define TRI_DEPTH      %.2f
#define BLADE_SHARP    %.2f
#define PULSE_FREQ     %.2f
#define PULSE_SPEED    %.2f
#define GLOW_BASS_NEAR %.2f
#define GLOW_HIGH_FAR  %.2f
#define RMS_FLICKER    %.2f
#define FLICKER_HZ     %.1f
#define RING_COUNT     %.2f
#define PIPE_STRIPE    %.2f
#define PIPE_FLOW      %.2f
#define STAR_LAYERS    %d
#define STAR_DENSITY   %.1f
#define STAR_BASE      %.2f
#define STAR_GAIN      %.2f
#define HORIZON_CORE   %.2f
#define HORIZON_GAIN   %.2f
#define HORIZON_BEAT   %.2f
#define CENTER_BEAT    %.2f
#define WASH_BASE      %.2f
#define WASH_GAIN      %.2f
#define SPEED_BASS     %.2f
#define SPEED_BASE     %.2f
#define ROLL_BASE      %.3f
#define SURGE_BASS     %.3f
""" % (TUBE_R_CLASSIC, TUBE_R_FAT, TUBE_R_SKINNY, TUBE_R_NEST,
       NEST_GAP, RADIUS_BREATH, RADIUS_BASS, RAY_FWD, MAX_DEPTH,
       DEPTH_FADE, GRID_SCALE_BASE, GRID_SCALE_PARAM, SNAKE_BEND,
       SNAKE_BANK, BANK_ROLL_SCALE, HORIZON_PITCH, STRUT_EDGE_LO,
       STRUT_EDGE_HI, TRI_FREQ, TRI_DEPTH, BLADE_SHARP, PULSE_FREQ,
       PULSE_SPEED, GLOW_BASS_NEAR, GLOW_HIGH_FAR, RMS_FLICKER,
       FLICKER_HZ, RING_COUNT, PIPE_STRIPE, PIPE_FLOW, STAR_LAYERS,
       STAR_DENSITY, STAR_BASE, STAR_GAIN, HORIZON_CORE, HORIZON_GAIN,
       HORIZON_BEAT, CENTER_BEAT, WASH_BASE, WASH_GAIN,
       SPEED_BASS_BOOST, SPEED_BASE, ROLL_BASE, SURGE_BASS)

FRAG_SRC = """
#version 330
""" + INTERACT_UNIFORMS + """
uniform float u_tube;      // Q: 0 classic / 1 fat / 2 skinny
                           //    / 3 snake / 4 nested
uniform float u_strut;     // E: 0 square / 1 tri / 2 blade / 3 pulse
uniform float u_glowAmt;   // R: music flare multiplier
uniform float u_speedMul;  // T: speed multiplier (1.0 = classic)
uniform float u_roll;      // Y: camera roll/bank amplitude
uniform float u_surge;     // Y: speed surge amount
uniform float u_beatPunch; // Y: beat glow punch
uniform float u_scheme;    // W: 0 solid / 1 gradient hue scheme
uniform float u_hueRoll;   // W: random hue base per recolor press
in  vec2 v_uv;
out vec4 frag;
""" + COMMON_GLSL + _GLSL_DEFS + """

// ---- base tube radius per TUBE mode ----
float tbRadius(float depth) {
    if (u_tube < 0.5)      return TUBE_R_CLASSIC;
    else if (u_tube < 1.5) return TUBE_R_FAT;
    else if (u_tube < 2.5) return TUBE_R_SKINNY;
    else if (u_tube < 3.5) return TUBE_R_CLASSIC;
    return TUBE_R_NEST;                       // NESTED
}

// ---- SNAKE: the path bends; return the angular offset of the tube
// axis at depth z, plus local bend rate for banking ----
float tbPathAngle(float z) {
    if (u_tube > 2.5 && u_tube < 3.5) {
        return SNAKE_BEND * sin(z * 0.35);
    }
    return 0.0;
}

// ---- STRUT styling (E): shapes longitudinal lines, as Tunnel ----
float tbStrut(vec2 wc, float line, float t, float strutBand) {
    if (u_strut < 0.5) {
        return line;
    } else if (u_strut < 1.5) {
        float saw = abs(fract(wc.x * TRI_FREQ) - 0.5) * 2.0;
        float tri = 1.0 - saw;
        return line * mix(1.0, tri * 2.0, TRI_DEPTH) * strutBand;
    } else if (u_strut < 2.5) {
        float taper = exp(-pow(fract(wc.x * TRI_FREQ), 2.0)
                          * BLADE_SHARP);
        return line * (0.35 + 2.2 * strutBand) * taper;
    } else {
        float travel = sin(wc.y * PULSE_FREQ - t * PULSE_SPEED);
        float seg = smoothstep(0.55, 1.0, travel)
                  * (0.4 + 1.3 * strutBand + 0.8 * u_beat);
        return line * (0.45 + seg);
    }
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

    float speed = u_s[0] * (SPEED_BASE + SPEED_BASS * c0)
                * u_speedMul * (1.0 + u_surge * SURGE_BASS * c0);
    float hueA = fract(u_hueRoll + t * 0.012 + 0.10 * sin(t * 0.11));
    float gs = GRID_SCALE_BASE + u_s[2] * GRID_SCALE_PARAM;

    // forward flight; camera drifts slightly off-axis like Tunnel
    float zc = t * speed;
    vec3 ro = vec3(0.30 * sin(t * 0.7), 0.26 * cos(t * 0.9), zc);

    // banking: in SNAKE mode bank into the curve; plus Y-feel roll
    float bend = (u_tube > 2.5 && u_tube < 3.5)
               ? SNAKE_BEND * 0.35 * cos(zc * 0.35) : 0.0;
    float bank = clamp(bend * SNAKE_BANK / max(abs(bend), 0.001)
                       * sin(zc * 0.35) * step(0.5, bend)
                       + (1.0 - step(0.5, bend)) * 0.0,
                       -1.0, 1.0);
    float rollAmt = u_roll * (1.0 + BANK_ROLL_SCALE * abs(bank));
    vec3 rd = normalize(vec3(uv, RAY_FWD));
    rd.xy *= rot(sin(t * 0.5) * rollAmt + bend * 2.2 + 0.3 * c2);

    // breathing bore, wobbling with bass (as Tunnel's R)
    float R = tbRadius(zc)
            + RADIUS_BREATH * sin(zc * 0.25 + t * 0.8)
            + RADIUS_BASS * c0 * sin(zc * 0.9);

    // NESTED: find the nearest enclosing shell beyond the innermost
    float shellR = R;
    if (u_tube > 3.5) {
        float nz = fract(zc / (NEST_GAP * 8.0));
        shellR = TUBE_R_NEST
               + NEST_GAP * 0.5 * (1.0 + sin(nz * 6.2831853));
    }

    // analytic ray/cylinder intersection (radial tube, not square)
    float a = dot(rd.xy, rd.xy);
    float b = dot(ro.xy, rd.xy);
    float cc = dot(ro.xy, ro.xy) - shellR * shellR;
    float disc = b * b - a * cc;
    float best = MAX_DEPTH;
    float hitOk = 0.0;
    if (disc > 0.0 && a > 0.0001) {
        float cand = (-b + sqrt(disc)) / a;   // far wall of the bore
        if (cand > 0.001) { best = cand; hitOk = 1.0; }
    }

    // horizon at the open bore (ray that never hits walls)
    float horizonM = 1.0 - hitOk;

    vec3 hp = ro + rd * best;
    // local polar coords on the tube wall: angle around, depth along
    float angOff = tbPathAngle(hp.z);
    float hpAngle = atan(hp.y - 0.0, hp.x) - angOff;
    float wz = hp.z;
    float wo = hpAngle;                       // across-wall = angular

    float depthFade = exp(-best * DEPTH_FADE) * hitOk;
    float bandGlow = u_glowAmt
        * (c0 * GLOW_BASS_NEAR * depthFade
           + (c1 + c2) * (0.4 + 0.6 * depthFade)
           + (c3 + c4) * GLOW_HIGH_FAR * (1.0 - depthFade * 0.6));

    vec3 col = hsv(fract(hueA + 0.55), 0.65, 0.05 * depthFade);

    // ---- tube wall pattern: polar grid (spokes x rings) ----
    vec2 wc = vec2(hpAngle / 6.2831853 * 24.0, wz * RING_COUNT) * gs;
    vec2 cw = floor(wc);
    float cellH = hash21(cw + u_seed);
    vec2 gf = abs(fract(wc) - 0.5) * 2.0;
    float line = max(smoothstep(STRUT_EDGE_LO, STRUT_EDGE_HI, gf.x),
                     smoothstep(STRUT_EDGE_LO, STRUT_EDGE_HI, gf.y));
    line = tbStrut(wc, line, t, c3 + 0.25 * c2);
    float flick = 0.75 + 0.25 * hash11(cw.x * 7.7 + cw.y * 13.1
                                       + floor(t * FLICKER_HZ));
    float wallHue = fract(mix(hueA + 0.45 + cellH * 0.25,
                              hueA + 0.45 + cellH * 0.25
                              + wc.y * 0.03 + hpAngle * 0.05,
                              u_scheme));
    col += hsv(wallHue, 0.85,
               line * depthFade
               * (0.30 + 1.2 * u_s[1] + 0.6 * bandGlow * flick));

    float wash = fbm(vec3(wc / gs * 1.5, t * 0.2));
    col += hsv(fract(hueA + 0.7), 0.7,
               wash * wash * depthFade
               * (WASH_BASE + WASH_GAIN * bandGlow));

    // ---- seam pipes: longitudinal seams of the tube (as corners) --
    float dseam = 0.5 - 0.5 * cos(hpAngle * 4.0);  // 4 seams
    float stripe = 0.5 + 0.5 * sin(wz * PIPE_STRIPE - t * PIPE_FLOW
                                   + u_s[1] * 4.0);
    float pipe = pow(dseam, 14.0) * (0.55 + 0.9 * stripe)
               * (0.4 + 1.2 * u_s[3]);
    col += hsv(fract(hueA + 0.08 + 0.2 * sin(t * 0.05)), 0.9,
               pipe * depthFade * 1.1);
    col += vec3(pipe * depthFade * 0.20);

    // ---- parallax starfield seen through the open bore ----
    for (int l = 0; l < STAR_LAYERS; l++) {
        float fl = float(l) + 1.0;
        vec2 sp = uv * u_res.y / (fl * STAR_DENSITY);
        sp.x -= t * (3.0 + 4.0 * c4) / fl;
        sp.y += sin(t * 0.2 + fl) * 1.5;
        vec2 cell = floor(sp);
        vec2 f = fract(sp) - 0.5;
        vec2 spos = (vec2(hash21(cell + fl * 31.0),
                          hash21(cell + fl * 57.0)) - 0.5) * 0.8;
        float d = length(f - spos);
        float hsel = hash21(cell + fl * 91.0);
        float star = smoothstep(0.05 / fl, 0.0, d) * step(0.75, hsel);
        float streakX = smoothstep(0.05 / fl, 0.0,
                                   length(vec2(f.x - spos.x - 0.06,
                                               f.y - spos.y)));
        float st = max(star, streakX * star * 2.0);
        col += mix(vec3(0.75, 0.82, 1.0),
                   hsv(fract(hueA + hsel), 0.85, 1.0), 0.5)
             * st * (STAR_BASE + STAR_GAIN * c4)
             * (0.55 + 0.45 * horizonM);
    }

    // ---- horizon: the far end of the bore, glowing with bass ----
    float hd = length(uv - vec2(0.0, HORIZON_PITCH));
    float hor = horizonM * exp(-hd * 3.2)
              * (HORIZON_CORE + HORIZON_GAIN * c0
                 + HORIZON_BEAT * u_beat * u_beatPunch);
    col += hsv(fract(hueA + 0.1), 0.75, hor);
    // horizon LINE: a thin bright arc where walls fade to sky
    col += hsv(fract(hueA + 0.12), 0.7,
               hitOk * exp(-abs(uv.y - HORIZON_PITCH) * 30.0)
               * depthFade * 0.25);
    col += hsv(fract(hueA + 0.1), 0.75,
               exp(-length(uv) * 4.0)
               * (CENTER_BEAT + HORIZON_GAIN * c0
                  + HORIZON_BEAT * u_beat * u_beatPunch));

    col = col / (1.0 + 0.35 * max(max(col.r, col.g), col.b));
    frag = vec4(clamp(col, vec3(0.0), vec3(0.92)), 1.0);
}
"""

class HyperTubeScene(Scene):
    scene_id = "hypertube"
    display_name = "Hyper Tube"
    default_params = (1.0, 0.55, 0.4, 0.9)
    OPTS = OPTS
    ACTIONS = ACTIONS
    interactive = True
    FRAG_SRC = FRAG_SRC

    def __init__(self):
        super().__init__()
        self.scheme = SCHEME_SOLID
        self.hue_roll = random.random()

    def action_recolor(self, app):
        self.scheme = (SCHEME_GRADIENT if self.scheme == SCHEME_SOLID
                       else SCHEME_SOLID)
        self.hue_roll = random.random()

    def action_slot_label(self, slot):
        if slot == 1:
            return "RECOLOR: %s" % ("GRADIENT"
                                    if self.scheme == SCHEME_GRADIENT
                                    else "SOLID")
        return "-"

    def bind_uniforms(self, prog, app, vals, data, now):
        super().bind_uniforms(prog, app, vals, data, now)
        q = int(round(app.mode_value(0))) % 5
        self._set(prog, "u_tube", float(q))
        e = int(round(app.mode_value(2))) % 4
        self._set(prog, "u_strut", float(e))
        r = int(round(app.mode_value(3))) % 4
        self._set(prog, "u_glowAmt", GLOW_PRESETS[r])
        ti = int(round(app.mode_value(4))) % 4
        self._set(prog, "u_speedMul", SPEED_PRESETS[ti])
        y = int(round(app.mode_value(5))) % 4
        roll, surge, punch = FEEL_PRESETS[y]
        self._set(prog, "u_roll", ROLL_BASE * roll)
        self._set(prog, "u_surge", surge)
        self._set(prog, "u_beatPunch", punch)
        self._set(prog, "u_scheme", self.scheme)
        self._set(prog, "u_hueRoll", self.hue_roll)
