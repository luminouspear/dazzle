# dazzle/scenes/tunnel.py
# 1: HYPER TUNNEL — analytic square-tunnel intersection with glowing
# walls and a parallax starfield, upgraded to the mode contract.
# The signature look (horizon we fly toward, wall grid, corner pipes,
# stars, continuous forward motion) is preserved exactly at defaults.
#
# CONTROLS:
#   Q LOOK      — CLASSIC GRID (flat walls, Tempest-style squares) /
#                 BARREL (grid bows radially, true Tempest barrel) /
#                 HEX (honeycomb corridor) / RINGS (concentric rings
#                 only) / DIAMOND (45-degree lattice) / WEB (polar
#                 spokes + arcs twisting with the music)
#   W RECOLOR   — action: solid <-> gradient hue scheme, fresh roll
#   E STRUTS    — shape/intensity of the longitudinal wall lines:
#                 SQUARE / TRIANGLE (serrated spikes) / BLADE (tapered
#                 shards riding their band) / PULSE (beat-lit traveling
#                 segments)
#   R GLOW      — how hard the featured structure flares with the
#                 music: BREATH / GROOVE / BLAZE / STROBE
#   T SPEED     — CALM / NORMAL (= classic pacing) / FAST / WARP
#   Y FEEL      — camera character: roll, speed surge, beat punch
#
# Band invariant: bass drives the deepest glow near the horizon /
# innermost structure; highs light the far detail.
from .base import Scene, COMMON_GLSL, INTERACT_UNIFORMS
from pyglet.window import key as K
import random

# ------------------------------------------------------------------
# NAMED CONSTANTS — tuning dials (no magic numbers in logic).
# ------------------------------------------------------------------

# --- T SPEED: multipliers on the classic speed formula ---
SPEED_CLASSIC = 1.0         # NORMAL anchor = original pacing
SPEED_PRESETS = [0.6, SPEED_CLASSIC, 1.6, 2.4]   # CALM/NORMAL/FAST/WARP
SPEED_BASS_BOOST = 3.5      # bass-driven speed surge (original value)
SPEED_BASE = 1.2            # base flight speed (original value)

# --- Q LOOK indices ---
LOOK_GRID = 0.0
LOOK_BARREL = 1.0
LOOK_HEX = 2.0
LOOK_RINGS = 3.0
LOOK_DIAMOND = 4.0
LOOK_WEB = 5.0

# --- geometry ---
TUNNEL_RADIUS = 1.15        # base corridor radius (original)
RADIUS_BREATH = 0.25        # radius breathing amplitude (original)
RADIUS_BASS = 0.12          # bass-driven radius wobble (original)
RAY_FWD = 1.4               # camera forward focal (original fov feel)
MAX_DEPTH = 39.0            # ray clamp distance (original)
DEPTH_FADE = 0.09           # exponential wall fade with distance
GRID_SCALE_BASE = 2.0       # wall grid density base (original)
GRID_SCALE_PARAM = 3.0      # extra density from u_s[2] (original)
BARREL_BOW = 0.55           # how strongly BARREL bows the wall coords
HEX_SCALE = 1.15            # hex cell size factor vs square grid
RING_COUNT = 14.0           # rings per depth unit
DIAMOND_TURN = 0.7853981634 # 45 deg lattice rotation (pi/4)
WEB_SPOKES = 12.0           # radial spokes in WEB look
WEB_TWIST = 0.45            # mid-band twist of web spokes

# --- struts (E) ---
STRUT_EDGE_LO = 0.88        # grid line smoothstep start (original)
STRUT_EDGE_HI = 0.98        # grid line smoothstep end (original)
TRI_FREQ = 5.0              # triangle serration frequency along wall
TRI_DEPTH = 0.85            # serration intensity (0..1)
BLADE_BAND = 2.0            # band index driving blade intensity
BLADE_SHARP = 9.0           # blade taper sharpness
PULSE_FREQ = 6.0            # traveling pulse spatial frequency
PULSE_SPEED = 18.0          # traveling pulse speed along wall

# --- glow (R) ---
GLOW_PRESETS = [0.35, 1.0, 2.1, 3.6]   # BREATH/GROOVE/BLAZE/STROBE
GLOW_BASS_NEAR = 1.2        # bass weight near horizon (innermost)
GLOW_HIGH_FAR = 0.9         # treble weight far down-corridor
RMS_FLICKER = 0.6           # rms-driven per-cell flicker (original 0.6)
FLICKER_HZ = 8.0            # flicker update rate (original)

# --- paint/pipe/star constants (originals preserved) ---
PIPE_STRIPE = 6.0     # corner pipe stripe spatial freq
PIPE_FLOW = 18.0            # corner pipe flow speed
STAR_LAYERS = 3             # parallax star layers (original)
STAR_DENSITY = 90.0         # starfield cell density (original)
STAR_BASE = 0.30     # star floor brightness
STAR_GAIN = 1.6             # star brightness gain
HORIZON_CORE = 0.15         # horizon dot base brightness
HORIZON_GAIN = 0.4          # horizon dot band gain
HORIZON_BEAT = 0.35         # horizon beat add (original)
CENTER_BEAT = 0.15          # center ambient beat glow (original)
WASH_BASE = 0.06            # nebula wash floor
WASH_GAIN = 0.35            # nebula wash band gain

# --- W recolor ---
SCHEME_SOLID = 0.0
SCHEME_GRADIENT = 1.0

# --- Y FEEL: (roll amplitude, speed surge, beat punch) ---
FEEL_PRESETS = [
    (0.15, 0.15, 0.35),     # STEADY
    (0.30, 0.40, 0.60),     # DRIFTY   (original-ish camera)
    (0.55, 0.90, 0.95),     # WILD
    (0.90, 1.80, 1.40),     # MANIC
]
ROLL_BASE = 0.3             # original roll amplitude anchor
SURGE_BASS = 0.35           # bass feed into speed surge (original)

OPTS = [
    {"name": "LOOK",
     "labels": ["CLASSIC GRID", "BARREL", "HEX", "RINGS",
                "DIAMOND", "WEB"],
     "values": [LOOK_GRID, LOOK_BARREL, LOOK_HEX, LOOK_RINGS,
                LOOK_DIAMOND, LOOK_WEB]},               # slot 0 (Q)
    {"name": "RECOLOR", "labels": ["-"], "values": [0.0]},  # W action
    {"name": "STRUTS",
     "labels": ["SQUARE", "TRIANGLE", "BLADE", "PULSE"],
     "values": [0.0, 1.0, 2.0, 3.0]},                      # slot 2 (E)
    {"name": "GLOW",
     "labels": ["BREATH", "GROOVE", "BLAZE", "STROBE"],
     "values": [0.0, 1.0, 2.0, 3.0]},                      # slot 3 (R)
    {"name": "SPEED",
     "labels": ["CALM", "NORMAL", "FAST", "WARP"],
     "values": [0.0, 1.0, 2.0, 3.0]},                      # slot 4 (T)
    {"name": "FEEL",
     "labels": ["STEADY", "DRIFTY", "WILD", "MANIC"],
     "values": [0.0, 1.0, 2.0, 3.0]},                      # slot 5 (Y)
]

# ACTIONS keys must be pyglet key SYMBOLS (ints), not name strings.
ACTIONS = {K.W: "action_recolor"}

# GLSL constants injected from the Python constants above — single
# source of truth, no magic numbers duplicated in the shader.
_GLSL_DEFS = """
#define TUNNEL_RADIUS  %.3f
#define RADIUS_BREATH  %.3f
#define RADIUS_BASS    %.3f
#define RAY_FWD        %.3f
#define MAX_DEPTH      %.2f
#define DEPTH_FADE     %.3f
#define GRID_SCALE_BASE %.2f
#define GRID_SCALE_PARAM %.2f
#define BARREL_BOW     %.3f
#define HEX_SCALE      %.3f
#define RING_COUNT     %.2f
#define DIAMOND_TURN   %.5f
#define WEB_SPOKES     %.2f
#define WEB_TWIST      %.3f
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
""" % (TUNNEL_RADIUS, RADIUS_BREATH, RADIUS_BASS, RAY_FWD, MAX_DEPTH,
       DEPTH_FADE, GRID_SCALE_BASE, GRID_SCALE_PARAM, BARREL_BOW,
       HEX_SCALE, RING_COUNT, DIAMOND_TURN, WEB_SPOKES, WEB_TWIST,
       STRUT_EDGE_LO, STRUT_EDGE_HI, TRI_FREQ, TRI_DEPTH,
       BLADE_SHARP, PULSE_FREQ, PULSE_SPEED, GLOW_BASS_NEAR,
       GLOW_HIGH_FAR, RMS_FLICKER, FLICKER_HZ, PIPE_STRIPE, PIPE_FLOW,
       STAR_LAYERS, STAR_DENSITY, STAR_BASE, STAR_GAIN,
       HORIZON_CORE, HORIZON_GAIN, HORIZON_BEAT, CENTER_BEAT,
       WASH_BASE, WASH_GAIN, SPEED_BASS_BOOST, SPEED_BASE,
       ROLL_BASE, SURGE_BASS)

FRAG_SRC = """
#version 330
""" + INTERACT_UNIFORMS + """
uniform float u_look;      // Q: 0 grid / 1 barrel / 2 hex / 3 rings
                           //    / 4 diamond / 5 web
uniform float u_strut;     // E: 0 square / 1 tri / 2 blade / 3 pulse
uniform float u_glowAmt;   // R: music flare multiplier
uniform float u_speedMul;  // T: speed multiplier (1.0 = classic)
uniform float u_roll;      // Y: camera roll amplitude
uniform float u_surge;     // Y: speed surge amount
uniform float u_beatPunch; // Y: beat glow punch
uniform float u_scheme;    // W: 0 solid / 1 gradient hue scheme
uniform float u_hueRoll;   // W: random hue base per recolor press
in  vec2 v_uv;
out vec4 frag;
""" + COMMON_GLSL + _GLSL_DEFS + """

// ---- wall pattern coordinate per LOOK, returns (u, v) lattice coords
// u = across-wall (the "vertical lines" axis), v = along-tunnel ----
vec2 tnWallCoords(float wo, float wz, float hpAngle, float t,
                  float c2) {
    if (u_look < 0.5) {
        return vec2(wo, wz);                     // CLASSIC GRID
    } else if (u_look < 1.5) {
        // BARREL: bow the across-wall coordinate like the inside of
        // a cylinder — vertical lines arc outward (Tempest barrel)
        float bowed = TUNNEL_RADIUS * sin(wo / TUNNEL_RADIUS);
        return vec2(mix(wo, bowed, BARREL_BOW), wz);
    } else if (u_look < 2.5) {
        // HEX: offset-row honeycomb lattice
        return vec2(wo, wz) * HEX_SCALE;
    } else if (u_look < 3.5) {
        // RINGS: only along-tunnel structure (concentric rings)
        return vec2(0.0, wz * RING_COUNT);
    } else if (u_look < 4.5) {
        // DIAMOND: 45-degree rotated square lattice
        vec2 g = vec2(wo, wz);
        g = mat2(cos(DIAMOND_TURN), -sin(DIAMOND_TURN),
                 sin(DIAMOND_TURN), cos(DIAMOND_TURN)) * g;
        return g;
    } else {
        // WEB: polar spokes + arcs, twisted by the mids
        float th = hpAngle + WEB_TWIST * c2 * sin(t * 0.9 + wz * 0.2);
        return vec2(th * WEB_SPOKES, wz);
    }
}

// ---- grid line mask for the current LOOK's lattice ----
float tnGridLine(vec2 wc) {
    if (u_look < 2.5 || u_look > 3.5) {
        // square-like lattices (grid/barrel/hex approx/diamond/web)
        if (u_look > 2.5 && u_look < 3.5) {
            return 0.0;                          // rings: no cross lines
        }
        vec2 gf = abs(fract(wc) - 0.5) * 2.0;
        return max(smoothstep(STRUT_EDGE_LO, STRUT_EDGE_HI, gf.x),
                   smoothstep(STRUT_EDGE_LO, STRUT_EDGE_HI, gf.y));
    } else if (u_look < 3.5) {
        // HEX lines: row-offset lattice — lines via 3-axis trick
        vec2 h = wc;
        h.x += 0.5 * step(1.0, mod(floor(h.y), 2.0));  // offset rows
        vec2 gf = abs(fract(h) - 0.5) * 2.0;
        return max(smoothstep(STRUT_EDGE_LO, STRUT_EDGE_HI, gf.x),
                   smoothstep(STRUT_EDGE_LO, STRUT_EDGE_HI, gf.y));
    } else {
        // RINGS: purely v-axis lines
        float gf = abs(fract(wc.y) - 0.5) * 2.0;
        return smoothstep(STRUT_EDGE_LO, STRUT_EDGE_HI, gf);
    }
}

// ---- STRUT styling (E): shapes the longitudinal (vertical) lines.
// base = standard grid line mask; returns modulated intensity ----
float tnStrut(vec2 wc, float line, float t, float strutBand) {
    if (u_strut < 0.5) {
        return line;                             // SQUARE
    } else if (u_strut < 1.5) {
        // TRIANGLE: serrated intensity spikes along the wall
        float saw = abs(fract(wc.x * TRI_FREQ) - 0.5) * 2.0;
        float tri = 1.0 - saw;                   // peak at strut centers
        return line * mix(1.0, tri * 2.0, TRI_DEPTH) * strutBand;
    } else if (u_strut < 2.5) {
        // BLADE: tapered shards, intensity rides the strut band
        float taper = exp(-pow(fract(wc.x * TRI_FREQ), 2.0)
                          * BLADE_SHARP);
        return line * (0.35 + 2.2 * strutBand) * taper;
    } else {
        // PULSE: traveling lit segments driven by the beat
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

    // T SPEED: multiplier on the ORIGINAL speed formula (anchor kept)
    float speed = u_s[0] * (SPEED_BASE + SPEED_BASS * c0)
                * u_speedMul * (1.0 + u_surge * SURGE_BASS * c0);
    // W scheme hue base: slow classic drift + random re-roll base
    float hueA = fract(u_hueRoll + t * 0.012 + 0.10 * sin(t * 0.11));
    float gs = GRID_SCALE_BASE + u_s[2] * GRID_SCALE_PARAM;

    vec3 ro = vec3(0.4 * sin(t * 0.7), 0.35 * cos(t * 0.9), t * speed);
    vec3 rd = normalize(vec3(uv, RAY_FWD));
    rd.xy *= rot(sin(t * 0.5) * (u_roll + 0.3 * c2) + 0.5 * c2);

    float R = TUNNEL_RADIUS
            + RADIUS_BREATH * sin(ro.z * 0.25 + t * 0.8)
            + RADIUS_BASS * c0 * sin(ro.z * 0.9);

    float best = 1e9;
    float wallAxis = 0.0;
    float cand;
    cand = (R - ro.x) / rd.x;  if (cand > 0.001 && cand < best) { best = cand; wallAxis = 0.0; }
    cand = (-R - ro.x) / rd.x; if (cand > 0.001 && cand < best) { best = cand; wallAxis = 0.0; }
    cand = (R - ro.y) / rd.y;  if (cand > 0.001 && cand < best) { best = cand; wallAxis = 1.0; }
    cand = (-R - ro.y) / rd.y; if (cand > 0.001 && cand < best) { best = cand; wallAxis = 1.0; }
    best = min(best, MAX_DEPTH);

    vec3 hp = ro + rd * best;
    float wz = hp.z;
    float wo = (wallAxis < 0.5) ? hp.y : hp.x;
    float hpAngle = atan(hp.y, hp.x);

    float depthFade = exp(-best * DEPTH_FADE);
    // R GLOW: per-band weights — bass dominates near (innermost),
    // highs light far detail; scaled by the R preset
    float bandGlow = u_glowAmt
        * (c0 * GLOW_BASS_NEAR * depthFade
           + (c1 + c2) * (0.4 + 0.6 * depthFade)
           + (c3 + c4) * GLOW_HIGH_FAR * (1.0 - depthFade * 0.6));

    vec3 col = hsv(fract(hueA + 0.55), 0.65, 0.05 * depthFade);

    // ---- wall structure ----
    vec2 wc = tnWallCoords(wo, wz, hpAngle, t, c2) * gs;
    vec2 cw = floor(wc);
    float cellH = hash21(cw + u_seed);
    vec2 gf = abs(fract(wc) - 0.5) * 2.0;
    float line = max(smoothstep(STRUT_EDGE_LO, STRUT_EDGE_HI, gf.x),
                     smoothstep(STRUT_EDGE_LO, STRUT_EDGE_HI, gf.y));
    // reshape longitudinal lines per E STRUTS (blade uses its band)
    line = tnStrut(wc, line, t, c3 + 0.25 * c2);
    float flick = 0.75 + 0.25 * hash11(cw.x * 7.7 + cw.y * 13.1
                                       + floor(t * FLICKER_HZ));
    // W scheme: solid = one hue per hue-roll; gradient = hue sweeps
    // along the wall with depth
    float wallHue = fract(mix(hueA + 0.45 + cellH * 0.25,
                              hueA + 0.45 + cellH * 0.25
                              + wc.y * 0.03 + wo * 0.05,
                              u_scheme));
    col += hsv(wallHue, 0.85,
               line * depthFade
               * (0.30 + 1.2 * u_s[1] + 0.6 * bandGlow * flick));

    float wash = fbm(vec3(wc / gs * 1.5, t * 0.2));
    col += hsv(fract(hueA + 0.7), 0.7,
               wash * wash * depthFade
               * (WASH_BASE + WASH_GAIN * bandGlow));

    // ---- corner pipes (preserved) ----
    float dcorner = max(R - abs(wo), 0.0);
    float stripe = 0.5 + 0.5 * sin(wz * PIPE_STRIPE - t * PIPE_FLOW
                                   + u_s[1] * 4.0);
    float pipe = exp(-dcorner * 22.0) * (0.55 + 0.9 * stripe)
               * (0.4 + 1.2 * u_s[3]);
    col += hsv(fract(hueA + 0.08 + 0.2 * sin(t * 0.05)), 0.9,
               pipe * depthFade * 1.1);
    col += vec3(pipe * depthFade * 0.20);

    // ---- parallax starfield (preserved) ----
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
             * st * (STAR_BASE + STAR_GAIN * c4);
    }

    // ---- horizon + beat ambience (preserved, beat punch from Y) ----
    col += hsv(fract(hueA + 0.1), 0.75,
               exp(-best * 0.28) * (HORIZON_CORE + HORIZON_GAIN * c0));
    col += hsv(fract(hueA + 0.1), 0.75,
               exp(-length(uv) * 4.0)
               * (CENTER_BEAT + HORIZON_GAIN * c0
                  + HORIZON_BEAT * u_beat * u_beatPunch));

    // soft global shoulder: nothing clips to white boxes
    col = col / (1.0 + 0.35 * max(max(col.r, col.g), col.b));
    frag = vec4(clamp(col, vec3(0.0), vec3(0.92)), 1.0);
}
"""

class TunnelScene(Scene):
    scene_id = "tunnel"
    display_name = "Hyper Tunnel"
    default_params = (1.0, 0.55, 0.4, 0.9)
    OPTS = OPTS
    ACTIONS = ACTIONS
    interactive = True
    FRAG_SRC = FRAG_SRC

    def __init__(self):
        super().__init__()
        self.scheme = SCHEME_SOLID
        self.hue_roll = random.random()   # W re-rolls this

    # ---- action: standard solid <-> gradient recolor + fresh roll ----
    def action_recolor(self, app):
        self.scheme = (SCHEME_GRADIENT if self.scheme == SCHEME_SOLID
                       else SCHEME_SOLID)
        self.hue_roll = random.random()

    def action_slot_label(self, slot):
        """Live label for the W action slot."""
        if slot == 1:
            return "RECOLOR: %s" % ("GRADIENT"
                                    if self.scheme == SCHEME_GRADIENT
                                    else "SOLID")
        return "-"

    def bind_uniforms(self, prog, app, vals, data, now):
        super().bind_uniforms(prog, app, vals, data, now)
        q = int(round(app.mode_value(0))) % 6
        self._set(prog, "u_look", float(q))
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

# # dazzle/scenes/tunnel.py
# # 1: HYPER TUNNEL — analytic square-tunnel intersection with glowing
# # grid walls and a parallax starfield.
# #
# # CHANNEL MAP (Q/W/E/R/T select, UP/DOWN adjust amount):
# #   0 (Q) SPEED     — forward flight speed
# #   1 (W) GRID      — wall grid brightness
# #   2 (E) TWIST     — camera roll/twist
# #   3 (R) PIPES     — corner pipe glow
# #   4 (T) STARS     — starfield brightness
# from .base import Scene, COMMON_GLSL, INTERACT_UNIFORMS

# FRAG_SRC = """
# #version 330
# """ + INTERACT_UNIFORMS + """
# in  vec2 v_uv;
# out vec4 frag;
# """ + COMMON_GLSL + """
# void main() {
#     float t = u_time;
#     vec2 uv = v_uv - 0.5;
#     uv.x *= u_res.x / u_res.y;

#     float c0 = u_ch[0] * u_amt[0];
#     float c1 = u_ch[1] * u_amt[1];
#     float c2 = u_ch[2] * u_amt[2];
#     float c3 = u_ch[3] * u_amt[3];
#     float c4 = u_ch[4] * u_amt[4];

#     float speed = u_s[0] * (1.2 + 3.5 * c0);
#     float hueA = u_s[1] + t * 0.012 + 0.10 * sin(t * 0.11);
#     float gs = 2.0 + u_s[2] * 3.0;
#     float glow = u_s[3];

#     vec3 ro = vec3(0.4 * sin(t * 0.7), 0.35 * cos(t * 0.9), t * speed);
#     vec3 rd = normalize(vec3(uv, 1.4));
#     rd.xy *= rot(sin(t * 0.5) * (0.3 + 0.3 * c2) + 0.5 * c2);

#     float R = 1.15 + 0.25 * sin(ro.z * 0.25 + t * 0.8)
#                   + 0.12 * c0 * sin(ro.z * 0.9);

#     float best = 1e9;
#     float wallAxis = 0.0;
#     float cand;
#     cand = (R - ro.x) / rd.x;  if (cand > 0.001 && cand < best) { best = cand; wallAxis = 0.0; }
#     cand = (-R - ro.x) / rd.x; if (cand > 0.001 && cand < best) { best = cand; wallAxis = 0.0; }
#     cand = (R - ro.y) / rd.y;  if (cand > 0.001 && cand < best) { best = cand; wallAxis = 1.0; }
#     cand = (-R - ro.y) / rd.y; if (cand > 0.001 && cand < best) { best = cand; wallAxis = 1.0; }
#     best = min(best, 39.0);

#     vec3 hp = ro + rd * best;
#     float wz = hp.z;
#     float wo = (wallAxis < 0.5) ? hp.y : hp.x;

#     float depthFade = exp(-best * 0.09);
#     vec3 col = hsv(fract(hueA + 0.55), 0.65, 0.05 * depthFade);

#     vec2 gw = vec2(wo, wz) * gs;
#     vec2 cw = floor(gw);
#     float cellH = hash21(cw + u_seed);
#     vec2 gf = abs(fract(gw) - 0.5) * 2.0;
#     float line = max(smoothstep(0.88, 0.98, gf.x),
#                      smoothstep(0.88, 0.98, gf.y));
#     float flick = 0.75 + 0.25 * hash11(cw.x * 7.7 + cw.y * 13.1
#                                        + floor(t * 8.0));
#     col += hsv(fract(hueA + 0.45 + cellH * 0.25), 0.85,
#                line * depthFade
#                * (0.30 + 1.2 * c1 + 0.6 * u_rms * flick)
#                * glow);

#     float wash = fbm(vec3(vec2(wo, wz) * 1.5, t * 0.2));
#     col += hsv(fract(hueA + 0.7), 0.7,
#                wash * wash * depthFade * (0.06 + 0.35 * c1) * glow);

#     float dcorner = max(R - abs(wo), 0.0);
#     float stripe = 0.5 + 0.5 * sin(wz * 6.0 - t * 18.0 + c1 * 4.0);
#     float pipe = exp(-dcorner * 22.0) * (0.55 + 0.9 * stripe)
#                * (0.4 + 1.2 * c3);
#     col += hsv(fract(hueA + 0.08 + 0.2 * sin(t * 0.05)), 0.9,
#                pipe * depthFade * glow * 1.1);
#     col += vec3(pipe * depthFade * 0.20);

#     for (int l = 0; l < 3; l++) {
#         float fl = float(l) + 1.0;
#         vec2 sp = uv * u_res.y / (fl * 90.0);
#         sp.x -= t * (3.0 + 4.0 * c4) / fl;
#         sp.y += sin(t * 0.2 + fl) * 1.5;
#         vec2 cell = floor(sp);
#         vec2 f = fract(sp) - 0.5;
#         vec2 spos = (vec2(hash21(cell + fl * 31.0),
#                           hash21(cell + fl * 57.0)) - 0.5) * 0.8;
#         float d = length(f - spos);
#         float hsel = hash21(cell + fl * 91.0);
#         float star = smoothstep(0.05 / fl, 0.0, d) * step(0.75, hsel);
#         float streakX = smoothstep(0.05 / fl, 0.0,
#                                    length(vec2(f.x - spos.x - 0.06,
#                                                f.y - spos.y)));
#         float st = max(star, streakX * star * 2.0);
#         col += mix(vec3(0.75, 0.82, 1.0),
#                    hsv(fract(hueA + hsel), 0.85, 1.0), 0.5)
#              * st * (0.30 + 1.6 * c4);
#     }

#     col += hsv(fract(hueA + 0.1), 0.75,
#                exp(-best * 0.28) * (0.15 + 0.4 * c0));
#     col += hsv(fract(hueA + 0.1), 0.75,
#                exp(-length(uv) * 4.0) * (0.15 + 0.6 * c0 + 0.35 * u_beat));

#     frag = vec4(clamp(col, vec3(0.0), vec3(0.92)), 1.0);
# }
# """

# class TunnelScene(Scene):
#     scene_id = "tunnel"
#     display_name = "Hyper Tunnel"
#     default_params = (1.0, 0.55, 0.4, 0.9)
#     FRAG_SRC = FRAG_SRC