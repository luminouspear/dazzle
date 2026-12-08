# user_plugins/strings.py
# STRINGS — eleven strings twanging with the music.
#
# Each string reads one of the five EQ bands (spread across the set,
# low strings left, treble right) and vibrates as a standing wave:
# amplitude rides the band level, pitch rides the T (TWANG) slot,
# and the whole feel rides R (RESPONSE).
#
# CONTROLS:
#   Q ENERGY   - SLEEPY / GROOVE / SURGE / FRENZY
#   W COLOR    - EMBER / OCEAN / NEON / VIOLET / GOLD
#   E BACKDROP - VOID / HAZE / BARS / ECHO
#   R RESPONSE - CHILL / NORMAL / HOT / WILD  (juice dial)
#   T TWANG    - NYLON / STEEL / BASS / SITAR (pitch + decay feel)
#   Y FX       - CLEAN / GLOW / HARMONICS / STARBURST
#
# TECHNIQUES shown (reference for plugin authors):
#   - band spread lookup: string index -> u_ch group (ternary chain,
#     since GLSL can't index uniform arrays dynamically)
#   - standing-wave displacement drawn analytically per pixel
#   - hue shifted by displacement (chromatic twang)
#   - beat envelope as a global strike, band level as sustain
from dazzle.scenes.base import (Scene, COMMON_GLSL, INTERACT_UNIFORMS,
                               standard_opts, MODE, COLOR, BACKGROUND,
                               RESPONSIVENESS, contextual)

N_STRINGS = 11.0       # strings top to bottom
AMP_BASE = 0.010       # resting wobble amplitude
AMP_GAIN = 0.085       # amplitude per unit band level
NODES = 2.0            # standing-wave nodes at rest
FREQ_LO = 14.0         # slowest vibration (rad/s), NYLON
FREQ_HI = 42.0         # fastest vibration, BASS/SITAR territory
CORE_K = 2600.0        # string core sharpness (gauss)
GLOW_K = 90.0          # halo falloff (gauss)
GLOW_MULT = 1.6        # scene glow multiplier
CHROMA = 0.35          # hue shift per unit displacement
BEAT_STRIKE = 0.35     # global strike brightness on beats
BEAT_AMP = 0.5         # extra amplitude share from the beat
BARS_H = 12.0          # BARS backdrop: eq bar count
HAZE_SCALE = 3.0       # HAZE backdrop fbm scale
SPARK_RATE = 24.0      # STARBURST sparkle re-roll rate
SPARK_DENS = 0.92      # STARBURST rarity
MAX_BRIGHT = 0.90      # mandatory clamp ceiling

# Q ENERGY: (band gain, wave-speed multiplier)
ENERGY_GAIN = (0.5, 1.0, 1.6, 2.3)
ENERGY_SPEED = (0.7, 1.0, 1.35, 1.8)

# T TWANG: (vibration frequency, node count, brightness)
TWANG_FREQ = (FREQ_LO, 30.0, FREQ_HI, 26.0)
TWANG_NODES = (1.0, 2.0, 1.0, 4.0)
TWANG_BRIGHT = (0.8, 1.0, 1.25, 0.95)

OPTS = standard_opts(
    MODE("ENERGY", ["SLEEPY", "GROOVE", "SURGE", "FRENZY"],
         [0.0, 1.0, 2.0, 3.0]),
    color=COLOR(),
    background=BACKGROUND("BACKDROP", ["VOID", "HAZE", "BARS", "ECHO"],
                          [0.0, 1.0, 2.0, 3.0]),
    responsiveness=RESPONSIVENESS(),
    extra4=contextual("TWANG", ["NYLON", "STEEL", "BASS", "SITAR"],
                      [0.0, 1.0, 2.0, 3.0]),
    extra5=contextual("FX", ["CLEAN", "GLOW", "HARMONICS", "STARBURST"],
                      [0.0, 1.0, 2.0, 3.0]),
)

_GLSL_DEFS = """
#define N_STRINGS     %.3f
#define AMP_BASE      %.4f
#define AMP_GAIN      %.4f
#define NODES         %.3f
#define CORE_K        %.1f
#define GLOW_K        %.1f
#define GLOW_MULT     %.3f
#define CHROMA        %.3f
#define BEAT_STRIKE   %.3f
#define BEAT_AMP      %.3f
#define BARS_H        %.3f
#define HAZE_SCALE    %.3f
#define SPARK_RATE    %.3f
#define SPARK_DENS    %.3f
#define MAX_BRIGHT    %.3f
""" % (N_STRINGS, AMP_BASE, AMP_GAIN, NODES, CORE_K, GLOW_K, GLOW_MULT,
       CHROMA, BEAT_STRIKE, BEAT_AMP, BARS_H, HAZE_SCALE, SPARK_RATE,
       SPARK_DENS, MAX_BRIGHT)

FRAG_SRC = """
#version 330
""" + INTERACT_UNIFORMS + """
in  vec2 v_uv;
out vec4 frag;
""" + COMMON_GLSL + _GLSL_DEFS + """

// ------------------------------------------------------------
// FIVE-BAND EQ: strings spread across the spectrum. String index
// 0..10 -> group 0..4 (SUB/BASS ... TREBLE). Dynamic uniform-array
// indexing is illegal, hence the ternary chain — this is THE idiom
// for reading u_ch from computed indices.
// ------------------------------------------------------------
float band_level(float bi) {
    return bi < 0.5 ? u_ch[0] : (bi < 1.5 ? u_ch[1]
         : (bi < 2.5 ? u_ch[2] : (bi < 3.5 ? u_ch[3] : u_ch[4])));
}

void main() {
    float t = u_time;
    vec2 uv = v_uv;                       // 0..1, strings span full Y
    float glow = u_s[3] * GLOW_MULT;

    // ---- slot values ----
    float qi = u_opt[0];                  // ENERGY 0..3
    float pal = u_opt[1];                 // COLOR
    float bg = u_opt[2];                  // BACKDROP
    float resp = u_opt[3];                // RESPONSE 0.5..2.4 (juice)
    float tw = u_opt[4];                  // TWANG 0..3
    float fx = u_opt[5];                  // FX 0..3

    float ti = qi < 0.5 ? 0.0 : (qi < 1.5 ? 1.0
             : (qi < 2.5 ? 2.0 : 3.0));
    float eGain = ti < 0.5 ? 0.5 : (ti < 1.5 ? 1.0
                : (ti < 2.5 ? 1.6 : 2.3));
    float eSpeed = ti < 0.5 ? 0.7 : (ti < 1.5 ? 1.0
                 : (ti < 2.5 ? 1.35 : 1.8));

    float wi = tw < 0.5 ? 0.0 : (tw < 1.5 ? 1.0
             : (tw < 2.5 ? 2.0 : 3.0));
    float vibF = wi < 0.5 ? 14.0 : (wi < 1.5 ? 30.0
               : (wi < 2.5 ? 42.0 : 26.0));
    float nodes = wi < 0.5 ? 1.0 : (wi < 1.5 ? 2.0
               : (wi < 2.5 ? 1.0 : 4.0));
    float wBright = wi < 0.5 ? 0.8 : (wi < 1.5 ? 1.0
                  : (wi < 2.5 ? 1.25 : 0.95));

    // ---- W COLOR ----
    float ph;
    float ps;
    if (pal < 0.5)       { ph = 0.02; ps = 0.90; }   // EMBER
    else if (pal < 1.5)  { ph = 0.55; ps = 0.80; }   // OCEAN
    else if (pal < 2.5)  { ph = 0.80; ps = 0.85; }   // NEON
    else if (pal < 3.5)  { ph = 0.72; ps = 0.70; }   // VIOLET
    else                 { ph = 0.11; ps = 0.85; }   // GOLD

    // ---- simple background (drawn first, strings add over it) ----
    vec3 col = vec3(0.012, 0.010, 0.018);
    if (bg > 0.5 && bg < 1.5) {
        // HAZE: slow nebula fbm, tinted by the palette
        float h = fbm(vec3(uv * HAZE_SCALE, t * 0.05));
        col += hsv(fract(ph + u_s[1] * 0.1), 0.5,
                   h * 0.10 * glow) * 0.6;
    } else if (bg >= 1.5 && bg < 2.5) {
        // BARS: horizontal spectrum silhouette behind the strings
        float xi = uv.x * BARS_H;
        float band = floor(xi);
        float bcol = band_level(band);
        float bar = smoothstep(0.0, 0.05, uv.y) *
                    step(uv.y, bcol * 0.7 + 0.02);
        float inBar = step(0.25, fract(xi)) * step(fract(xi), 0.75);
        col += hsv(fract(ph + band * 0.06), ps * 0.6,
                   bar * inBar * (0.10 + bcol * 0.35) * glow);
    }

    // ---- strings ----
    // aspect-correct x so spacing looks even
    float aspect = u_res.x / u_res.y;
    float px = (uv.x - 0.5) * aspect;     // -0.5a..0.5a
    float stringGap = aspect / N_STRINGS;

    for (int i = 0; i < 11; i++) {
        float fi = float(i);
        float bi = clamp(floor(fi * 0.45), 0.0, 4.0);   // spread bands
        float bandL = band_level(bi);

        // envelope: band = sustain, beat = global strike
        float env = clamp(bandL * eGain * resp
                          + u_beat * BEAT_AMP * resp, 0.0, 1.2);

        // string rest position (top to bottom? left to right;
        // 11 strings across the view)
        float restX = (-aspect * 0.5 + stringGap * (fi + 0.5));

        // standing wave displacement along the string (uv.y = 0..1)
        float s = uv.y;
        float phase = hash11(fi * 7.31 + u_seed) * 6.2831;
        float wave = sin(3.14159 * s * nodes)
                   * sin(t * vibF * eSpeed + phase);
        // HARMONICS FX: add 2nd + 3rd partials for a richer shape
        if (fx > 1.5 && fx < 2.5) {
            wave += 0.45 * sin(3.14159 * s * (nodes + 2.0))
                  * sin(t * vibF * 1.5 * eSpeed + phase * 1.7)
                  + 0.25 * sin(3.14159 * s * (nodes + 4.0))
                  * sin(t * vibF * 2.02 * eSpeed + phase * 0.6);
            wave *= 0.7;
        }
        float dx = (AMP_BASE + AMP_GAIN * env) * wave
                 * stringGap * 8.0;

        // distance to the displaced string center at this height
        float d = abs(px - (restX + dx));

        // string color: hue shifts with displacement (chromatic
        // twang) and brightens at antinodes; hotter when louder
        float hue = fract(ph + u_s[1] * 0.1 + fi * 0.018
                          + dx * CHROMA * 4.0);
        float anti = abs(sin(3.14159 * s * nodes));  // 0 node..1 anti
        float core = exp(-d * d * CORE_K);
        float halo = exp(-d * d * GLOW_K) * 0.35;

        // STARBURST FX: sparkle motes around loud strings
        if (fx > 2.5) {
            vec2 g = vec2(px * 24.0, s * 40.0);
            float tick = floor(t * SPARK_RATE * (0.5 + bandL));
            float r1 = hash21(floor(g) + tick * 0.113 + fi);
            float live = step(SPARK_DENS - bandL * 0.25, r1);
            float dd = length(g - (floor(g) + vec2(r1, fract(r1 * 7.0))));
            core += live * exp(-dd * dd * 30.0) * bandL * resp;
        }

        vec3 scol = hsv(hue, ps,
                        clamp((0.10 + 0.9 * env) * wBright, 0.0, 1.0))
                  * (core + halo * glow)
                  * (0.75 + anti * 0.5 + u_beat * BEAT_STRIKE * resp);

        // GLOW FX: push extra halo into the accumulator
        if (fx > 0.5 && fx < 1.5) {
            scol *= 1.0 + glow * 0.8 * exp(-d * d * (GLOW_K * 0.15));
        }
        // ECHO backdrop: ghost images of the string at rest offset
        if (bg > 2.5) {
            float dg = abs(px - restX);
            scol += hsv(hue, ps * 0.7, 0.05)
                  * exp(-dg * dg * GLOW_K) * glow * 0.5;
        }

        col += scol;
    }

    // soft shoulder against clipping, then the mandatory clamp
    col += col / (1.0 + max(max(col.r, col.g), col.b));
    frag = vec4(clamp(col, vec3(0.0), vec3(MAX_BRIGHT)), 1.0);
}
"""

class StringsScene(Scene):
    scene_id = "strings"
    display_name = "Strings"
    default_params = (1.0, 0.55, 0.5, 1.2)
    OPTS = OPTS
    interactive = True
    FRAG_SRC = FRAG_SRC