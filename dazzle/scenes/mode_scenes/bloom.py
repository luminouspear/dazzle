# dazzle/scenes/bloom.py
# 13: NEBULA BLOOM — radial flower of light. Mode contract, rebuilt
# around per-band COLOR: each petal ring is hue-locked to its frequency
# band and its chroma/brightness respond to that band's live level, so
# the flower's palette paints the spectrum instead of wobbling.
#
# CONTROLS:
#   Q STRUCTURE — petal geometry: ROSETTE / DAHLIA / STARBURST / HELIX
#   W RECOLOR   — action: solid <-> gradient scheme, fresh roll
#   E SPREAD    — how far the rings sit from the core: TIGHT / OPEN /
#                 WIDE / FARFIELD
#   R SPECTRUM  — band-color response strength: MUTED / TINTED / VIVID /
#                 PRISM (higher = rings repaint with their band)
#   T SHIMMER   — fine treble shimmer across petals
#   Y CORE      — core heat style: EMBER / PULSE / WHITEHOT / VOID
import random

from pyglet.window import key as K

from ..base import Scene, COMMON_GLSL, INTERACT_UNIFORMS

# --- Q STRUCTURE ---
STRUCT_ROSETTE = 0.0        # original concentric sine petals
STRUCT_DAHLIA = 1.0         # many thin pointed petals, layered tips
STRUCT_STARBURST = 2.0      # few rigid spikes, sharp, beat-flash
STRUCT_HELIX = 3.0          # spiral-arm petals winding outward
PETAL_SHARP_BASE = 2.0
PETAL_SHARP_BAND = 4.0
DAHLIA_PETALS = 12.0
DAHLIA_SHARP = 6.0
BURST_SPIKES = 6.0
BURST_POWER = 24.0
HELIX_WIND = 3.0
HELIX_TURNS = 9.0

# --- E SPREAD ---
SPREAD_PRESETS = [0.6, 0.85, 1.1, 1.45]   # TIGHT/OPEN/WIDE/FARFIELD
SPREAD_BASE = 0.85
RING_RADIUS_BASE = 0.18
RING_RADIUS_STEP = 0.16
RING_BAND_LIFT = 0.13
RING_BREATH_AMP = 0.05
RING_BREATH_HZ = 0.5

# --- R SPECTRUM: band-color mixing strength ---
SPECTRUM_PRESETS = [0.0, 0.5, 1.0, 1.6]   # MUTED/TINTED/VIVID/PRISM
SPECTRUM_HUE_LOCK = 0.5     # fraction of ring hue stolen from its band
SPECTRUM_CHROMA_GAIN = 1.2  # chroma add per band unit
PETAL_BRIGHT_FLOOR = 0.20
PETAL_BRIGHT_GAIN = 1.5
PETAL_BAND_SCALE = 0.4

# --- T SHIMMER ---
SHIM_SPATIAL = 4.0
SHIM_HZ = 2.0
SHIM_GAIN = 0.5

# --- Y CORE ---
CORE_EMBER = 0.0            # slow boiling heat
CORE_PULSE = 1.0            # beat-punched core
CORE_WHITEHOT = 2.0         # bright steady center
CORE_VOID = 3.0             # dark throat, petals carry the light
CORE_GAINS = [1.0, 1.0, 1.6, 0.35]
CORE_RMS_FLOOR = 0.18
CORE_RMS_GAIN = 1.1
CORE_BEAT_GAIN = 0.35
CORE_HUE_VARIANCE = 0.45

# --- general ---
RING_TIGHT = 16.0
RING_TIGHT_BAND = 5.0
CORE_RAD_FALLOFF = 6.0
CORE_RAD_BASE = 0.15
RING_HZ = 0.5
RING_RADIUS = 1.2
RING_SHARP = 13.0
RING_GAIN = 0.5
MASTER_LO = 0.65
MASTER_GAIN = 0.55
GLOW_MULT = 1.3
SHOULDER_GAIN = 0.38
HUE_DRIFT = 0.012
# vibrancy + variety pass
PETAL_SAT = 0.96              # petal saturation (was 0.88 inline)
PETAL_SHINE = 0.30            # specular sheen riding each petal crest
PETAL_SHINE_HZ = 0.8          # sheen travel speed around the rim
PER_RING_TWIST = 0.22         # per-ring geometry phase variety
RING_R_AND_S = 0.11           # per-ring radius variance
START_ROAM_R = 0.16           # start-position: core roams this radius
START_ROAM_HZ = 0.017         # rad/s, a lap takes ~6 min
START_ROAM_WOBBLE = 0.4       # secondary wobble of the roam
RING_COUNT = 5

# --- W recolor: SOLID / GRADIENT / TIE-DYE / RAINBOW / OIL-SLICK ---
SCHEME_SOLID = 0.0
SCHEME_GRADIENT = 1.0
SCHEME_TIEDYE = 2.0         # swirled multi-hue cloth look
SCHEME_RAINBOW = 3.0        # clean spectral arcs per ring
SCHEME_OILSLICK = 4.0       # iridescent dark film, hue on normal angle
SCHEME_LABELS = ["SOLID", "GRADIENT", "TIE-DYE", "RAINBOW", "OIL-SLICK"]
GRADIENT_RADIAL = 0.30      # gradient hue sweep with radius
TIEDYE_SWIRL = 5.5          # swirl tightness (log-spiral folds)
TIEDYE_BANDS = 3.0          # number of dye colours folded in
TIEDYE_TURB = 0.9           # fold irregularity from the fbm field
TIEDYE_SPREAD = 0.30        # hue width of each dye region
OIL_HUE_RATE = 0.35         # iridescence shift speed
OIL_BANDS = 0.22            # film thickness stripes

OPTS = [
    {"name": "STRUCTURE",
     "labels": ["ROSETTE", "DAHLIA", "STARBURST", "HELIX"],
     "values": [STRUCT_ROSETTE, STRUCT_DAHLIA, STRUCT_STARBURST,
                STRUCT_HELIX]},                         # slot 0 (Q)
    {"name": "RECOLOR", "labels": ["-"], "values": [0.0]},  # W action
    {"name": "SPREAD",
     "labels": ["TIGHT", "OPEN", "WIDE", "FARFIELD"],
     "values": [0.0, 1.0, 2.0, 3.0]},                       # slot 2 (E)
    {"name": "SPECTRUM",
     "labels": ["MUTED", "TINTED", "VIVID", "PRISM"],
     "values": [0.0, 1.0, 2.0, 3.0]},                       # slot 3 (R)
    {"name": "SHIMMER",
     "labels": ["STILL", "SOFT", "ALIVE", "ELECTRIC"],
     "values": [0.0, 1.0, 2.0, 3.0]},                       # slot 4 (T)
    {"name": "CORE",
     "labels": ["EMBER", "PULSE", "WHITEHOT", "VOID"],
     "values": [0.0, 1.0, 2.0, 3.0]},                       # slot 5 (Y)
]

ACTIONS = {K.W: "action_recolor"}

_GLSL_DEFS = """
#define STRUCT_PRESET    %.3f
#define PETAL_SHARP_BASE %.3f
#define PETAL_SHARP_BAND %.3f
#define DAHLIA_PETALS    %.3f
#define DAHLIA_SHARP     %.3f
#define BURST_SPIKES     %.3f
#define BURST_POWER      %.3f
#define HELIX_WIND       %.3f
#define HELIX_TURNS      %.3f
#define SPREAD_PRESET    %.3f
#define SPREAD_BASE      %.3f
#define RING_RAD_BASE    %.3f
#define RING_RAD_STEP    %.3f
#define RING_BAND_LIFT   %.3f
#define RING_BREATH_AMP  %.3f
#define RING_BREATH_HZ   %.3f
#define SPECTRUM_PRESET  %.3f
#define SPEC_HUE_LOCK    %.3f
#define SPEC_CHROMA_GAIN %.3f
#define PETAL_BR_FLOOR   %.3f
#define PETAL_BR_GAIN    %.3f
#define PETAL_BAND_SCALE %.3f
#define SHIM_SPATIAL     %.3f
#define SHIM_HZ          %.3f
#define SHIM_GAIN        %.3f
#define CORE_PRESET      %.3f
#define CORE_GAIN        %.3f
#define CORE_RMS_FLOOR   %.3f
#define CORE_RMS_GAIN    %.3f
#define CORE_BEAT_GAIN   %.3f
#define CORE_HUE_VAR     %.3f
#define RING_TIGHT       %.3f
#define RING_TIGHT_BAND  %.3f
#define CORE_RAD_FALLOFF %.3f
#define CORE_RAD_BASE    %.3f
#define RING_HZ          %.3f
#define RING_RADIUS      %.3f
#define RING_SHARP       %.3f
#define RING_GAIN        %.3f
#define MASTER_LO        %.3f
#define MASTER_GAIN      %.3f
#define GLOW_MULT        %.3f
#define SHOULDER_GAIN    %.3f
#define HUE_DRIFT        %.4f
#define RING_COUNT       %d
#define TIEDYE_SWIRL      %.3f
#define TIEDYE_BANDS      %.3f
#define TIEDYE_TURB       %.3f
#define TIEDYE_SPREAD     %.3f
#define OIL_HUE_RATE      %.3f
#define OIL_BANDS         %.3f
#define GRADIENT_RADIAL  %.3f
#define PETAL_SAT        %.3f
#define PETAL_SHINE      %.3f
#define PETAL_SHINE_HZ   %.3f
#define PER_RING_TWIST   %.3f
#define RING_R_AND_S     %.3f
#define START_ROAM_R     %.3f
#define START_ROAM_HZ     %.3f
#define START_ROAM_WOBB  %.3f
""" % (STRUCT_ROSETTE, PETAL_SHARP_BASE, PETAL_SHARP_BAND,
       DAHLIA_PETALS, DAHLIA_SHARP, BURST_SPIKES, BURST_POWER,
       HELIX_WIND, HELIX_TURNS, SPREAD_PRESETS[0], SPREAD_BASE,
       RING_RADIUS_BASE, RING_RADIUS_STEP, RING_BAND_LIFT,
       RING_BREATH_AMP, RING_BREATH_HZ, SPECTRUM_PRESETS[0],
       SPECTRUM_HUE_LOCK, SPECTRUM_CHROMA_GAIN, PETAL_BRIGHT_FLOOR,
       PETAL_BRIGHT_GAIN, PETAL_BAND_SCALE, SHIM_SPATIAL, SHIM_HZ,
       SHIM_GAIN, CORE_EMBER, CORE_GAINS[0], CORE_RMS_FLOOR,
       CORE_RMS_GAIN, CORE_BEAT_GAIN, CORE_HUE_VARIANCE, RING_TIGHT,
       RING_TIGHT_BAND, CORE_RAD_FALLOFF, CORE_RAD_BASE, RING_HZ,
       RING_RADIUS, RING_SHARP, RING_GAIN, MASTER_LO, MASTER_GAIN,
       GLOW_MULT, SHOULDER_GAIN, HUE_DRIFT, RING_COUNT,
       PETAL_SAT, PETAL_SHINE, PETAL_SHINE_HZ,
       PER_RING_TWIST, RING_R_AND_S, START_ROAM_R,
       START_ROAM_HZ, START_ROAM_WOBBLE,
       TIEDYE_SWIRL, TIEDYE_BANDS, TIEDYE_TURB,
       TIEDYE_SPREAD, OIL_HUE_RATE, OIL_BANDS,
       GRADIENT_RADIAL)

FRAG_SRC = """
#version 330
""" + INTERACT_UNIFORMS + """
uniform float u_struct;    // Q: petal geometry
uniform float u_spread;    // E: spread preset
uniform float u_spectrum;  // R: band-color response preset
uniform float u_shim;      // T: shimmer preset
uniform float u_core;      // Y: core style
uniform float u_scheme;    // W: 0 solid / 1 gradient
uniform float u_hueRoll;   // W: hue base
in  vec2 v_uv;
out vec4 frag;
""" + COMMON_GLSL + _GLSL_DEFS + """

void main() {
    float t = u_time;
    vec2 uv = v_uv - 0.5;
    uv.x *= u_res.x / u_res.y;

    // START POSITION: the flower's core roams a slow wobbly orbit
    // instead of spawning dead-centre every time
    vec2 focal = vec2(
        cos(t * START_ROAM_HZ) * START_ROAM_R
      + START_ROAM_WOBB * 0.4 * sin(t * 0.037) * START_ROAM_R,
        sin(t * START_ROAM_HZ * 1.31) * START_ROAM_R
      + START_ROAM_WOBB * 0.4 * sin(t * 0.049 + 1.7) * START_ROAM_R);
    vec2 rel = uv - focal;

    float glow = u_s[3] * GLOW_MULT;
    float r = length(rel);
    float a = atan(rel.y, rel.x);
    float hueA = u_hueRoll + u_s[1] + t * HUE_DRIFT;

    vec2 p = rel * 1.7;
    p *= rot(t * 0.06);
    float w1 = fbm(vec3(p * 1.6, t * 0.25));
    float v = fbm(vec3(p * 2.4 + w1 * 2.0, t * 0.3));

    // ---- colour scheme: W cycles SOLID/GRADIENT/TIE-DYE/RAINBOW/OIL
    // tieDyeHue: log-spiral dye folds warped by the fbm field -- the
    // classic bunched-cloth spiral, irregular and organic
    float swirlA = a + log(max(r, 0.05)) * TIEDYE_SWIRL
                 + TIEDYE_TURB * (v - 0.5) * 3.0;
    float tieDyeHue = fract(hueA
        + floor(swirlA / 6.2831 * TIEDYE_BANDS) * TIEDYE_SPREAD
        + swirlA * 0.08);
    // rainbowHue: clean spectral arcs fanning with radius per ring
    float rainbowHue = fract(hueA + r * 2.2);
    // oilHue: iridescent film -- hue follows the fbm surface with
    // thin thickness stripes, sheen crawling like petrol on water
    float oilNormal = w1 * 6.2831 + a * 2.0;
    float oilHue = fract(hueA + oilNormal
                         + t * OIL_HUE_RATE
                         + sin(r * 40.0) * OIL_BANDS);
    // scheme-weighted hue used everywhere hueA fed a colour
    float schemeHue;
    if (u_scheme < 0.5)      schemeHue = hueA;
    else if (u_scheme < 1.5) schemeHue = hueA;
    else if (u_scheme < 2.5) schemeHue = tieDyeHue;
    else if (u_scheme < 3.5) schemeHue = rainbowHue;
    else                     schemeHue = oilHue;

    // ---- core, style rides Y ----
    float coreGain = CORE_GAIN
                   * (CORE_RMS_FLOOR + CORE_RMS_GAIN * u_rms)
                   * (1.0 + CORE_BEAT_GAIN * u_beat
                      * step(0.5, u_core));
    vec3 col = hsv(fract(schemeHue + v * CORE_HUE_VAR), 0.95,
                   pow(v, 1.7) * (CORE_RAD_BASE + 1.1 * coreGain)
                   * glow);

    // ---- petal rings: geometry rides Q, color rides R x band ----
    float spread = SPREAD_BASE + 0.5 * u_spread;
    for (int o = 0; o < RING_COUNT; o++) {
        float fo = float(o);
        // band invariant: ring o rides frequency band o
        float band = u_ch[o] * u_amt[o];
        float pet = 0.0;
        if (u_struct < 0.5) {
            // ROSETTE: original concentric sine petals
            float petN = 4.0 + fo * 2.0;
            pet = sin(a * petN + t * (0.15 + 0.08 * fo) + fo * 1.9);
            pet = pow(max(pet, 0.0),
                      PETAL_SHARP_BASE + PETAL_SHARP_BAND * band);
        } else if (u_struct < 1.5) {
            // DAHLIA: many thin layered points
            float ph = sin(a * DAHLIA_PETALS + t * 0.3 + fo * 2.4);
            pet = pow(max(ph, 0.0), DAHLIA_SHARP - band);
            pet *= 0.6 + 0.4 * sin(r * 8.0 - t + fo);
        } else if (u_struct < 2.5) {
            // STARBURST: rigid spikes, flash on the beat
            pet = pow(abs(sin(a * BURST_SPIKES + fo * 1.3)),
                      BURST_POWER * (1.0 - 0.3 * band));
            pet *= 0.6 + 1.2 * u_beat;
        } else {
            // HELIX: spiral arms winding outward per ring
            float wind = a * HELIX_WIND
                       + log(max(r, 0.05)) * HELIX_TURNS
                       - t * (0.4 + 0.1 * fo);
            pet = pow(max(sin(wind + fo * 1.9), 0.0), 3.0);
        }
        // per-ring variety: hashed radius offset so no two rings
        // feel stamped from the same mold
        float rr = (RING_RAD_BASE + RING_RAD_STEP * fo
                    + RING_R_AND_S
                      * (hash11(fo * 17.3 + u_seed) - 0.5) * 2.0)
                   * spread + RING_BAND_LIFT * band
                   + RING_BREATH_AMP * sin(t * RING_BREATH_HZ + fo);
        float g = exp(-abs(r - rr) * (RING_TIGHT - RING_TIGHT_BAND * band))
                * pet;
        // specular sheen: a bright crest travelling around the rim
        float shine = 1.0 + PETAL_SHINE
                    * sin(a * 12.0 + t * PETAL_SHINE_HZ * 6.2831
                          + fo * 2.1);
        // spectrum color: ring hue leans toward its band's live level
        float bandHue = fract(schemeHue + 0.09 * fo
                              + band * SPEC_HUE_LOCK);
        float shim = 1.0 + SHIM_GAIN * u_shim
                   * sin(a * (DAHLIA_PETALS * SHIM_SPATIAL)
                         + t * SHIM_HZ * (1.0 + u_shim));
        col += hsv(bandHue, PETAL_SAT,
                   g * (PETAL_BR_FLOOR
                        + PETAL_BR_GAIN * (PETAL_BAND_SCALE + band)
                          * (0.7 + SPEC_CHROMA_GAIN * u_spectrum))
                        * shim * shine * glow);
    }

    col += hsv(fract(schemeHue), 0.6,
               exp(-r * CORE_RAD_FALLOFF)
               * (CORE_RAD_BASE + 0.7 * coreGain));

    // beat ring (unchanged role, capped)
    float rp = fract(t * RING_HZ);
    col += hsv(fract(schemeHue + 0.5), 0.7,
               exp(-abs(r - rp * RING_RADIUS) * RING_SHARP)
               * RING_GAIN * u_beat);

    col *= MASTER_LO + MASTER_GAIN * u_rms;
    col = col / (1.0 + SHOULDER_GAIN * max(max(col.r, col.g), col.b));
    frag = vec4(clamp(col, vec3(0.0), vec3(0.92)), 1.0);
}
"""

class BloomScene(Scene):
    scene_id = "bloom"
    display_name = "Nebula Bloom"
    default_params = (1.0, 0.10, 0.5, 1.1)
    OPTS = OPTS
    ACTIONS = ACTIONS
    interactive = True
    FRAG_SRC = FRAG_SRC

    def __init__(self):
        super().__init__()
        self.scheme = SCHEME_SOLID
        self.hue_roll = random.random()

    def action_recolor(self, app):
        # cycle SOLID -> GRADIENT -> TIE-DYE -> RAINBOW -> OIL-SLICK,
        # re-rolling the hue base each time for a fresh palette
        nxt = {SCHEME_SOLID: SCHEME_GRADIENT,
               SCHEME_GRADIENT: SCHEME_TIEDYE,
               SCHEME_TIEDYE: SCHEME_RAINBOW,
               SCHEME_RAINBOW: SCHEME_OILSLICK,
               SCHEME_OILSLICK: SCHEME_SOLID}
        self.scheme = nxt[self.scheme]
        self.hue_roll = random.random()

    def action_slot_label(self, slot):
        if slot == 1:
            idx = int(round(self.scheme))
            label = (SCHEME_LABELS[idx]
                     if 0 <= idx < len(SCHEME_LABELS) else "?")
            return "%s" % label
        return "-"

    def bind_uniforms(self, prog, app, vals, data, now):
        super().bind_uniforms(prog, app, vals, data, now)
        q = int(round(app.mode_value(0))) % 4
        self._set(prog, "u_struct", float(q))
        e = int(round(app.mode_value(2))) % len(SPREAD_PRESETS)
        self._set(prog, "u_spread", SPREAD_PRESETS[e])
        r = int(round(app.mode_value(3))) % len(SPECTRUM_PRESETS)
        self._set(prog, "u_spectrum", SPECTRUM_PRESETS[r])
        ti = int(round(app.mode_value(4))) % 4
        self._set(prog, "u_shim", float(ti))
        y = int(round(app.mode_value(5))) % len(CORE_GAINS)
        self._set(prog, "u_core", float(y))
        self._set(prog, "u_scheme", self.scheme)
        self._set(prog, "u_hueRoll", self.hue_roll)
        

# # dazzle/scenes/bloom.py
# # 13: NEBULA BLOOM — a radial flower of light; five petal rings each
# # breathing with an interaction channel, over a slowly boiling core.
# #
# # CHANNEL MAP (Q/W/E/R/T select, UP/DOWN adjust amount):
# #   0 (Q) CORE      — core nebula heat
# #   1 (W) PETALS    — petal brightness response
# #   2 (E) BLOOM     — petal spread (how far rings sit from center)
# #   3 (R) RING      — expanding beat-ring intensity
# #   4 (T) SHIMMER   — fine treble shimmer across petals
# from ..base import Scene, COMMON_GLSL, INTERACT_UNIFORMS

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

#     float hueA = u_s[1] + t * 0.012;
#     float glow = u_s[3] * 1.3;

#     float r = length(uv);
#     float a = atan(uv.y, uv.x);

#     vec2 p = uv * 1.7;
#     p *= rot(t * 0.06);
#     float w1 = fbm(vec3(p * 1.6, t * 0.25));
#     float v = fbm(vec3(p * 2.4 + w1 * 2.0, t * 0.3));

#     // core heat rides channel 0
#     vec3 col = hsv(fract(hueA + v * 0.45), 0.95,
#                    pow(v, 1.7) * (0.18 + 1.1 * c0) * glow);

#     // petal spread scales ring radii by channel 2
#     float spread = 0.85 + 0.5 * c2;

#     for (int o = 0; o < 5; o++) {
#         float fo = float(o);
#         float band = u_ch[int(mod(fo + 1.0, 5.0))]
#                    * u_amt[int(mod(fo + 1.0, 5.0))];
#         float petN = 4.0 + floor(fo) * 2.0;
#         float pet = sin(a * petN + t * (0.15 + 0.08 * fo) + fo * 1.9);
#         float rr = (0.18 + 0.16 * fo) * spread
#                  + 0.13 * band + 0.05 * sin(t * 0.5 + fo);
#         float g = exp(-abs(r - rr) * (16.0 - 5.0 * band))
#                 * pow(max(pet, 0.0), 2.0 + 4.0 * band);
#         // petal brightness rides channel 1; fine shimmer rides 4
#         float shim = 1.0 + 0.5 * c4 * sin(a * (petN * 4.0)
#                                           + t * (2.0 + 4.0 * c4));
#         col += hsv(fract(hueA + 0.09 * fo + 0.08 * sin(t * 0.1 + fo)),
#                    0.88, g * (0.20 + 1.5 * c1 * (0.4 + band))
#                         * shim * glow);
#     }

#     col += hsv(fract(hueA), 0.6,
#                exp(-r * 6.0) * (0.15 + 0.7 * c0 + 0.35 * u_beat));

#     // beat ring rides channel 3 (capped)
#     float rp = fract(t * 0.5);
#     col += hsv(fract(hueA + 0.5), 0.7,
#                exp(-abs(r - rp * 1.2) * 13.0) * (0.25 + 0.5 * c3) * u_beat);

#     col *= 0.65 + 0.55 * u_rms;

#     frag = vec4(clamp(col, vec3(0.0), vec3(0.92)), 1.0);
# }
# """

# class BloomScene(Scene):
#     scene_id = "bloom"
#     display_name = "Nebula Bloom"
#     default_params = (1.0, 0.10, 0.5, 1.1)
#     FRAG_SRC = FRAG_SRC