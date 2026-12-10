# dazzle/scenes/lightshow.py
# 5: NEBULA LIGHTSHOW — boiling nebula backdrop, orbiting orbs and a
# central ray-star. Converted to the mode contract.
#
# CONTROLS:
#   Q BEAMWORKS — central star/ray geometry: CLASSIC FAN / PINWHEEL /
#                 CROSS STAR / CROWN / STARBURST
#   W RECOLOR   — action: solid <-> gradient hue scheme, fresh roll
#   E BACKDROP  — nebula style: VOID / DUSK / ROLLING / FURNACE
#   R INTENSITY — global drive/glow: FAINT / WARM / BRIGHT / BLAZING
#   T ORBS      — orbiting orb brightness/size: NONE / FEW / LIT / SWARM
#   Y DUST      — sparkle dust: BARREN / DUSTY / SPARKLY / STORM
import random

from pyglet.window import key as K

from ..base import Scene, COMMON_GLSL, INTERACT_UNIFORMS

# --- Q BEAMWORKS ---
BEAM_CLASSIC = 0.0
BEAM_PINWHEEL = 1.0
BEAM_CROSS = 2.0
BEAM_CROWN = 3.0
BEAM_BURST = 4.0
BEAM_POWER = 8.0             # beam sharpness for classic/pinwheel
BEAM_POWER_SHARP = 16.0      # sharpness for cross/crown/burst

# --- E BACKDROP ---
BG_VOID = 0.0                # almost no backdrop
BG_DUSK = 1.0                # soft low clouds
BG_ROLLING = 2.0             # original boiling nebula
BG_FURNACE = 3.0             # hot, high-contrast, rms-reactive
BG_GAINS = [0.15, 0.55, 1.0, 1.35]
BG_CONTRAST = [1.0, 1.2, 1.6, 2.2]

# --- R INTENSITY ---
DRIVE_PRESETS = [0.55, 0.85, 1.2, 1.7]   # FAINT/WARM/BRIGHT/BLAZING

# --- T ORBS ---
ORB_PRESETS = [0.0, 0.5, 1.0, 1.6]   # NONE/FEW/LIT/SWARM
ORB_COUNT_MAX = 5
ORB_TIGHT = 11.0             # orb falloff base
ORB_TIGHT_RELIEF = 3.0       # falloff relief per orb preset
ORB_FLOOR = 0.20
ORB_GAIN = 1.2
ORB_HUE_STEP = 0.12
ORB_HUE_WOBBLE = 0.06
ORB_SPACING = 0.16
ORB_RADIUS_BASE = 0.18
ORB_RADIUS_STEP = 0.16

# --- Y DUST ---
DUST_PRESETS = [0.0, 0.5, 1.4, 2.4]   # BARREN/DUSTY/SPARKLY/STORM
DUST_FLOOR = 0.3
DUST_CELL = 9.0
DUST_RATE = 24.0
DUST_POW = 14.0
DUST_HUE_SCALE = 20.0
DUST_SAT = 0.5
DUST_RMS_FLOOR = 0.3
DUST_RMS_GAIN = 1.0

# --- beams general ---
BEAM_COUNT_BASE = 3.0
BEAM_COUNT_PARAM = 6.0
BEAM_SWEEP_HZ = 1.7
BEAM_SWEEP_BASE = 0.6
BEAM_FALLOFF = 1.6
BEAM_HUE_OFFSET = 0.3
RAY_HUE_SPREAD = 0.30        # rays fan through this hue range
BEAM_SWEEP2_HZ = 0.83        # second sweep frequency (variety)
BEAM_SWEEP2_AMP = 0.45
BEAT_KICK = 0.55             # beat lift on the central star
# orb variety
ORB_SQUASH = 0.42            # elliptical orbit squash range
ORB_HASH_SIZE = 0.30         # per-orb size/brightness variance
# backdrop two-tone
BG_ACCENT_MIX = 0.45         # second-tone marbling depth
BG_ACCENT_HUE = 0.5          # complement offset
# dust
DUST_HUE_VAR = 0.25          # per-ember hue variety
DUST_BEAT_LIFT = 0.8         # beat flicker on embers
# off-centre focal point: the star roams a slow orbit around the
# middle instead of sitting dead-centre
FOCAL_RADIUS = 0.22          # uv units, focal orbit radius
FOCAL_HZ = 0.013             # rad/s — a full lap takes ~8 minutes
FOCAL_WOBBLE = 0.35          # secondary wobble of the focal orbit
FOCAL_HUEVAR_HZ = 0.007      # two focal axes drift at unrelated rates

# --- scene glow / master ---
GLOW_MULT = 1.3
MASTER_LO = 0.65
MASTER_GAIN = 0.55
SHOULDER_GAIN = 0.38

# --- W recolor ---
SCHEME_SOLID = 0.0
SCHEME_GRADIENT = 1.0
GRADIENT_ANGULAR = 0.15      # gradient hue sweep around the frame

OPTS = [
    {"name": "BEAMWORKS",
     "labels": ["CLASSIC FAN", "PINWHEEL", "CROSS STAR",
                "CROWN", "STARBURST"],
     "values": [BEAM_CLASSIC, BEAM_PINWHEEL, BEAM_CROSS,
                BEAM_CROWN, BEAM_BURST]},               # slot 0 (Q)
    {"name": "RECOLOR", "labels": ["-"], "values": [0.0]},  # W action
    {"name": "BACKDROP",
     "labels": ["VOID", "DUSK", "ROLLING", "FURNACE"],
     "values": [BG_VOID, BG_DUSK, BG_ROLLING, BG_FURNACE]},  # slot 2 (E)
    {"name": "INTENSITY",
     "labels": ["FAINT", "WARM", "BRIGHT", "BLAZING"],
     "values": [0.0, 1.0, 2.0, 3.0]},                       # slot 3 (R)
    {"name": "ORBS",
     "labels": ["NONE", "FEW", "LIT", "SWARM"],
     "values": [0.0, 1.0, 2.0, 3.0]},                       # slot 4 (T)
    {"name": "DUST",
     "labels": ["BARREN", "DUSTY", "SPARKLY", "STORM"],
     "values": [0.0, 1.0, 2.0, 3.0]},                       # slot 5 (Y)
]

ACTIONS = {K.W: "action_recolor"}

_GLSL_DEFS = """
#define BEAM_PRESET     %.3f
#define BEAM_POWER      %.3f
#define BEAM_POWER_SHRP %.3f
#define BG_GAIN         %.3f
#define BG_CONTRAST     %.3f
#define DRIVE_PRESET    %.3f
#define ORB_PRESET      %.3f
#define ORB_COUNT_MAX   %d
#define ORB_TIGHT       %.3f
#define ORB_TIGHT_REL   %.3f
#define ORB_FLOOR       %.3f
#define ORB_GAIN        %.3f
#define ORB_HUE_STEP    %.3f
#define ORB_HUE_WOBBLE  %.3f
#define ORB_SPACING     %.3f
#define ORB_RAD_BASE    %.3f
#define ORB_RAD_STEP    %.3f
#define DUST_PRESET     %.3f
#define DUST_FLOOR      %.3f
#define DUST_CELL       %.3f
#define DUST_RATE       %.3f
#define DUST_POW        %.3f
#define DUST_HUE_SCALE  %.3f
#define DUST_SAT        %.3f
#define DUST_RMS_FLOOR  %.3f
#define DUST_RMS_GAIN   %.3f
#define BEAM_CNT_BASE   %.3f
#define BEAM_CNT_PARAM  %.3f
#define BEAM_SWEEP_HZ   %.3f
#define BEAM_SWEEP_BASE %.3f
#define BEAM_FALLOFF    %.3f
#define BEAM_HUE_OFFSET %.3f
#define RAY_HUE_SPREAD  %.3f
#define SWEEP2_HZ       %.3f
#define SWEEP2_AMP      %.3f
#define BEAT_KICK       %.3f
#define ORB_SQUASH      %.3f
#define ORB_HASH_VAR    %.3f
#define BG_ACCENT_MIX   %.3f
#define BG_ACCENT_HUE   %.3f
#define DUST_HUE_VAR    %.3f
#define DUST_BEAT_LIFT  %.3f
#define FOCAL_RADIUS    %.3f
#define FOCAL_HZ        %.3f
#define FOCAL_WOBBLE    %.3f
#define FOCAL_HUEVAR_HZ %.3f
#define GLOW_MULT       %.3f
#define MASTER_LO       %.3f
#define MASTER_GAIN     %.3f
#define SHOULDER_GAIN   %.3f
#define GRADIENT_ANG    %.3f
""" % (BEAM_CLASSIC, BEAM_POWER, BEAM_POWER_SHARP, BG_GAINS[0],
       BG_CONTRAST[0], DRIVE_PRESETS[0], ORB_PRESETS[0],
       ORB_COUNT_MAX, ORB_TIGHT, ORB_TIGHT_RELIEF, ORB_FLOOR,
       ORB_GAIN, ORB_HUE_STEP, ORB_HUE_WOBBLE, ORB_SPACING,
       ORB_RADIUS_BASE, ORB_RADIUS_STEP, DUST_PRESETS[0], DUST_FLOOR,
       DUST_CELL, DUST_RATE, DUST_POW, DUST_HUE_SCALE, DUST_SAT,
       DUST_RMS_FLOOR, DUST_RMS_GAIN, BEAM_COUNT_BASE,
       BEAM_COUNT_PARAM, BEAM_SWEEP_HZ, BEAM_SWEEP_BASE,
       BEAM_FALLOFF, BEAM_HUE_OFFSET,
       RAY_HUE_SPREAD, BEAM_SWEEP2_HZ,
       BEAM_SWEEP2_AMP, BEAT_KICK, ORB_SQUASH,
       ORB_HASH_SIZE, BG_ACCENT_MIX,
       BG_ACCENT_HUE, DUST_HUE_VAR,
       DUST_BEAT_LIFT, FOCAL_RADIUS,
       FOCAL_HZ, FOCAL_WOBBLE,
       FOCAL_HUEVAR_HZ, GLOW_MULT, MASTER_LO,
       MASTER_GAIN, SHOULDER_GAIN, GRADIENT_ANGULAR)

FRAG_SRC = """
#version 330
""" + INTERACT_UNIFORMS + """
uniform float u_beams;     // Q: star/ray geometry
uniform float u_bg;        // E: backdrop style
uniform float u_drive;     // R: global intensity
uniform float u_orbs;      // T: orb preset
uniform float u_dust;      // Y: dust preset
uniform float u_scheme;    // W: 0 solid / 1 gradient
uniform float u_hueRoll;   // W: hue base
in  vec2 v_uv;
out vec4 frag;
""" + COMMON_GLSL + _GLSL_DEFS + """

void main() {
    float t = u_time;
    vec2 uv = v_uv - 0.5;
    uv.x *= u_res.x / u_res.y;

    // OFF-CENTRE FOCAL POINT: the star roams a slow, wobbly orbit
    // around the middle — two axes at unrelated rates so the path
    // never repeats. Everything centers on this focal point.
    float fa = t * FOCAL_HZ;
    float fb = t * FOCAL_HZ * (1.0 + FOCAL_HUEVAR_HZ * 100.0);
    vec2 focal = vec2(
        cos(fa) * FOCAL_RADIUS
      + FOCAL_WOBBLE * 0.4 * sin(t * 0.041) * FOCAL_RADIUS,
        sin(fb) * FOCAL_RADIUS
      + FOCAL_WOBBLE * 0.4 * sin(t * 0.053 + 2.1) * FOCAL_RADIUS);

    float speed = u_s[0];
    float glow = u_s[3] * GLOW_MULT * u_drive;

    // ---- nebula backdrop, style rides E (pivots on focal point) ----
    vec2 p = (uv - focal * 0.5) * (2.0 - 0.5 * u_bg);
    p *= rot(t * 0.05);
    float boil = (0.15 + 0.25 * u_bg) * speed;
    float w1 = fbm(vec3(p * 1.5, t * boil));
    float w2 = fbm(vec3(p * 3.0 + w1 * 2.0, t * boil * 0.9));
    float v = fbm(vec3(p * 2.0 + w2 * 2.5, t * boil * 1.3));
    v = pow(v, BG_CONTRAST);
    // TWO-TONE MARBLING: w2 (a second, slower warp octave) splits
    // the cloud into accent regions tinted at the complementary hue —
    // the backdrop reads as swirling gas, not a single-colour wash
    float marble = smoothstep(0.35, 0.65, w2);
    float bgHue = fract(u_hueRoll + u_s[1] + v * 0.4
                        + BG_ACCENT_MIX * marble * BG_ACCENT_HUE);
    float bgSat = 0.95 - 0.25 * marble;
    float rmsDrive = (0.3 + 0.9 * u_rms * u_bg);
    vec3 col = hsv(bgHue, bgSat,
                   v * BG_GAIN * glow * rmsDrive
                   * (1.0 + 0.18 * marble));

    // polar coords relative to the ROAMING focal point — the star
    // and its rays always read as centred on themselves
    vec2 rel = uv - focal;
    float r = length(rel);
    float a = atan(rel.y, rel.x);

    // ---- orbiting orbs, brightness rides T ----
    for (int o = 0; o < ORB_COUNT_MAX; o++) {
        float fo = float(o);
        float band = u_ch[int(mod(fo + 1.0, 5.0))]
                   * u_amt[int(mod(fo + 1.0, 5.0))];
        // per-orb hashed variety: each orb gets its own speed,
        // phase, elliptical shape and size/brightness — the carousel
        // becomes five distinct wanderers instead of one mechanism
        float hspd = hash11(fo * 31.7 + u_seed);
        float hang = t * (0.2 + 0.13 * fo) * (0.6 + 0.9 * hspd)
                   + fo * 1.26 + hash11(fo * 7.3 + u_seed) * 6.28;
        float sqx = 1.0 - ORB_SQUASH * hash11(fo * 13.1 + u_seed);
        float sqy = 1.0 - ORB_SQUASH * hash11(fo * 17.9 + u_seed);
        vec2 op = focal
                + vec2(cos(hang) * sqx, sin(hang) * sqy)
                * (ORB_RAD_BASE + ORB_RAD_STEP * fo)
                * (0.85 + 0.5 * u_orbs);
        float hvar = 1.0 - ORB_HASH_VAR
                   * hash11(fo * 23.3 + u_seed);
        float orb = exp(-length(uv - op)
                        * (ORB_TIGHT - ORB_TIGHT_REL * u_orbs));
        float hueO = fract(u_hueRoll + u_s[1] + ORB_HUE_STEP * fo
                           + ORB_HUE_WOBBLE * sin(t * 0.1 + fo)
                           + u_scheme * a * GRADIENT_ANG);
        col += hsv(hueO, 0.85,
                   orb * hvar
                   * (ORB_FLOOR + ORB_GAIN * u_orbs * (0.4 + band))
                   * glow);
    }

    // ---- central star / rays, geometry rides Q ----
    float beams = BEAM_CNT_BASE + u_s[2] * BEAM_CNT_PARAM;
    // dual-frequency sweep: two unrelated rhythms never lock into a
    // repeating cycle, so the star's aim always feels fresh
    float sweep = t * BEAM_SWEEP_BASE
                + u_rms * sin(t * BEAM_SWEEP_HZ)
                + SWEEP2_AMP * sin(t * SWEEP2_HZ * 6.2831)
                + w1 * 3.0;
    float ray = 0.0;
    if (u_beams < 0.5) {
        // CLASSIC FAN: original symmetric blades
        ray = pow(abs(sin(a * beams + sweep)), BEAM_POWER);
    } else if (u_beams < 1.5) {
        // PINWHEEL: skewed blades that screw around the center
        ray = pow(abs(sin(a * beams + sweep + r * 6.0)),
                  BEAM_POWER);
    } else if (u_beams < 2.5) {
        // CROSS STAR: few rigid rays, four-fold, pulsing with the beat
        ray = pow(abs(sin(a * 2.0 + sweep * 0.3)), BEAM_POWER_SHRP)
            + 0.6 * pow(abs(sin(a * 2.0 - sweep * 0.3 + 1.57)),
                        BEAM_POWER_SHRP);
    } else if (u_beams < 3.5) {
        // CROWN: rays lift off the horizon band like a corona
        float crown = smoothstep(0.0, 0.35,
                                 -(rel.y + focal.y) + 0.15);
        ray = crown * pow(abs(sin(a * (beams + 2.0) + sweep * 0.5)),
                          BEAM_POWER_SHRP * 0.6);
    } else {
        // STARBURST: fine needle rays firing on the beat
        ray = pow(abs(sin(a * (beams * 3.0) + sweep)), BEAM_POWER_SHRP);
        ray *= 0.5 + 1.5 * u_beat;
    }
    // RAY HUE FAN: each blade carries its own hue sliding around the
    // spectrum — intensity peaks per blade pick their colour
    float bladePhase = fract((a * beams + sweep) / 6.2831853);
    float rayHue = fract(u_hueRoll + u_s[1] + BEAM_HUE_OFFSET
                         + RAY_HUE_SPREAD * bladePhase * 6.2831853
                           / 6.2831853 * 3.14159
                         + u_scheme * a * GRADIENT_ANG);
    float beatKick = 1.0 + BEAT_KICK * u_beat;
    col += hsv(rayHue, 0.9,
               ray * exp(-r * BEAM_FALLOFF) * (0.28 + 1.0 * u_drive)
               * glow * beatKick);

    // dust: rising bokeh embers (small, subtle, OFF-able)
    vec2 asp = vec2(u_res.x / u_res.y, 1.0);
    float embers = 0.0;
    for (int L = 0; L < 2; L++) {
        float fl = float(L);
        float scale = mix(18.0, 32.0, fl);       // dots now << cell size
        float rise = t * mix(0.06, 0.13, fl);
        float sway = sin(t * 0.2 + fl * 2.1) * 0.15;
        vec2 g = (uv + vec2(sway, rise)) * scale * asp;
        vec2 cell = floor(g);
        vec2 offs = vec2(hash11(cell.x * 311.7 + cell.y * 127.1
                                + u_seed),
                         hash11(cell.x * 183.3 + cell.y * 269.5
                                + u_seed));
        // only a hashed minority of cells holds an ember
        float live = step(0.55, hash11(cell.x * 91.7
                                       + cell.y * 47.3 + u_seed));
        vec2 ctr = cell + 0.2 + 0.6 * offs;
        float d = length((g - ctr) / asp);
        float breathe = 0.55 + 0.45
            * sin(t * (0.4 + 0.3 * offs.x) + offs.y * 6.28);
        embers += live * exp(-d * d * mix(45.0, 80.0, fl))
                * breathe * mix(0.5, 0.3, fl);
    }
    // embers carry their own hue slice + flick brighter on beats
    float emberHue = fract(u_hueRoll + u_s[1]
                     + DUST_HUE_VAR
                       * hash21(floor(uv * DUST_HUE_SCALE))
                     + embers * 0.1);
    float emberLift = 1.0 + DUST_BEAT_LIFT * u_beat;
    col += hsv(emberHue, DUST_SAT,
               embers * step(0.01, u_dust) * 0.30 * emberLift
               * (0.25 + 0.75 * u_dust)
               * (DUST_RMS_FLOOR + DUST_RMS_GAIN * u_rms));

    // global soft shoulder: nothing clips to white
    col = col / (1.0 + SHOULDER_GAIN
                 * max(max(col.r, col.g), col.b));
    frag = vec4(clamp(col, vec3(0.0), vec3(0.92)), 1.0);
}
"""

class LightshowScene(Scene):
    scene_id = "lightshow"
    display_name = "Nebula Lightshow"
    default_params = (1.0, 0.05, 0.5, 1.1)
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
            return "%s" % ("GRADIENT"
                                    if self.scheme == SCHEME_GRADIENT
                                    else "SOLID")
        return "-"

    def bind_uniforms(self, prog, app, vals, data, now):
        super().bind_uniforms(prog, app, vals, data, now)
        q = int(round(app.mode_value(0))) % 5
        self._set(prog, "u_beams", float(q))
        e = int(round(app.mode_value(2))) % len(BG_GAINS)
        self._set(prog, "u_bg", float(e))
        r = int(round(app.mode_value(3))) % len(DRIVE_PRESETS)
        self._set(prog, "u_drive", DRIVE_PRESETS[r])
        ti = int(round(app.mode_value(4))) % len(ORB_PRESETS)
        self._set(prog, "u_orbs", ORB_PRESETS[ti])
        y = int(round(app.mode_value(5))) % len(DUST_PRESETS)
        self._set(prog, "u_dust", DUST_PRESETS[y])
        self._set(prog, "u_scheme", self.scheme)
        self._set(prog, "u_hueRoll", self.hue_roll)