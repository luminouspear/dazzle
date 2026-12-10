# dazzle/scenes/plasmatide.py
# 15: PLASMA TIDE — horizontal plasma stripes with randomized heights
# and wobbly organic boundaries. Scroll is CONSTANT (never volume-
# driven); volume lights the dark regions instead. Converted to the
# mode contract. The original look is preserved at defaults.
#
# CONTROLS:
#   Q FLOW      — stripe direction AND scroll speed:
#                 DOWN / LEFT / RIGHT / DIAG (vertical scroll mirroring
#                 horizontally, plus a diagonal cascade) x
#                 GLACIAL / DRIFT / STREAM / RACE (press Q to advance
#                 direction; scroll speed follows the ROLL preset ladder)
#   W COLOR     — action: palette families, fresh roll each press:
#                 SOLID / GRADIENT / ACID / TIE-DYE / OIL-SLICK
#   E WAVY      — boundary waviness depth: SMOOTH / RIPPLE / WAVY / ROUGH
#   R PULSE     — overall brightness breathing: STILL / BREATH / SWELL /
#                 SURGE (rides live RMS)
#   T SHIMMER   — boundary edge-highlight intensity: DULL / SHEEN /
#                 GLISTEN / PRISM
#   Y TEMPER    — boundary envelope temperament: STILL / TWITCH /
#                 SHAKE / STORM (fbm temporal agitation)
import random

from pyglet.window import key as K

from ..base import Scene, COMMON_GLSL, INTERACT_UNIFORMS

# ------------------------------------------------------------------
# NAMED CONSTANTS — tuning dials (no magic numbers in logic).
# ------------------------------------------------------------------

# --- Q ROLL: scroll speed multipliers (original: t * 0.08 * speed) ---
ROLL_PRESETS = [0.4, 1.0, 1.8, 3.0]   # GLACIAL/DRIFT/STREAM/RACE
ROLL_BASE = 0.08             # original roll rate

# --- E WAVY: boundary fbm perturbation (original 0.02 + 0.05*c2) ---
WAVY_PRESETS = [0.0, 0.4, 1.0, 1.8]   # SMOOTH/RIPPLE/WAVY/ROUGH
WAVY_BASE = 0.02             # perturbation floor (original)
WAVY_GAIN = 0.05             # gain per preset unit (original)
WAVY_SCALE = 2.2             # boundary fbm x scale (original)
WAVY_STRIDE = 7.7            # per-stripe fbm offset stride (original)
WAVY_DRIFT = 0.15            # boundary fbm drift rate (original)

# --- Y TEMPER: temporal agitation of the boundary fbm ---
TEMPER_PRESETS = [0.15, 0.5, 1.5, 3.0]   # STILL/TWITCH/SHAKE/STORM
#                               (multiplies the boundary drift rate)

# --- R PULSE: breathing brightness (original 0.82 + 0.25*c3 + rms) ---
PULSE_PRESETS = [0.0, 0.5, 1.0, 1.8]   # STILL/BREATH/SWELL/SURGE
PULSE_FLOOR = 0.82           # brightness floor (original)
PULSE_GAIN = 0.25            # breathing depth per preset unit (orig)
PULSE_RMS = 0.10             # rms add (original)

# --- T SHIMMER: edge highlight (original 0.15 + 0.6*c4) ---
SHIM_PRESETS = [0.0, 0.3, 0.7, 1.2]   # DULL/SHEEN/GLISTEN/PRISM
SHIM_BASE = 0.15             # edge brightness floor (original)
SHIM_GAIN = 0.6              # gain per preset unit (original)
EDGE_LO = 0.47               # edge band lower bound (original)
EDGE_HI = 0.53               # edge band upper bound (original)
EDGE_CORE = 0.5              # edge band center (original)

# --- stripe layout (originals) ---
STRIPE_MIN = 3.0             # min stripe count from complexity
STRIPE_SPAN = 5.0            # complexity contribution (3..8)
STRIPE_MAX = 8               # hard loop cap
WIDTH_FLOOR = 0.35           # min stripe width (original)
WIDTH_SPAN = 0.9             # width hash span (original)
WIDTH_STRIDE = 3.71          # width hash stride (original)
WIDTH_ROUND = 0.25           # width hash rounding (original)

# --- field / plasma (originals) ---
FIELD_SPEED_LO = 0.6         # speed floor (original)
FIELD_SPEED_GAIN = 1.0       # speed gain (original)
WARP_SCALE_A = 2.5           # first fbm x scale (original)
WARP_STRIDE = 9.1            # per-stripe fbm offset (original)
WARP_SCALE_Y = 2.0           # first fbm y scale (original)
WARP_TIME_A = 0.2            # first fbm time rate (original)
WARP_SCALE_B = 3.0           # second fbm x scale (original)
WARP_FEED = 2.0              # domain-warp feedback (original)
WARP_OFFSET = 4.7            # per-stripe second offset (original)
WARP_SCALE_Y2 = 1.5          # second fbm y scale (original)
WARP_TIME_B = 0.25           # second fbm time rate (original)
GATE_DEPTH = 0.15            # band gate depth (original)
GATE_HZ = 1.5                # gate oscillation rate (original)
TONE_SPLIT = 0.5             # two-tone threshold (original)

# --- palette (originals) ---
HUE_DRIFT = 0.012            # slow global hue drift
HUE_SPAN = 0.5               # per-stripe hue span (original)
HUE_WOBBLE = 0.08            # per-stripe hue wobble (original)
HUE_WOB_HZ = 0.06            # hue wobble rate (original)
CA_SAT = 0.8                 # bright tone saturation
CA_V_FLOOR = 0.55            # bright tone value floor
CA_V_GAIN = 0.45             # bright tone value gain from glow
CB_SAT = 0.7                 # dark tone saturation
CB_V_FLOOR = 0.18            # dark tone value floor
CB_V_GAIN = 0.25             # dark tone value gain from glow
HUE_COMPLEMENT = 0.5         # dark tone hue offset (original)

# --- framing (originals) ---
MASK_IN = 0.12               # stripe soft-mask fade-in end
MASK_OUT_START = 0.88        # stripe soft-mask fade-out start
RADIAL_FLOOR = 0.9           # radial vignette floor
RADIAL_GAIN = 0.3            # radial vignette gain
RADIAL_FALLOFF = 1.6         # radial vignette falloff

# --- dark-region volume glow (legacy W=GLOW folded in; rides rms) ---
GLOW_SEG = 7.0               # glow hue re-roll period seconds (orig)
GLOW_HUE_STRIDE = 3.7        # glow hue hash stride (original)
GLOW_BLEND_START = 5.0       # hue crossfade start (original)
GLOW_SAT = 0.85              # glow saturation (original)
GLOW_FLOOR = 0.15            # glow brightness floor (original)
GLOW_GAIN = 0.45             # glow gain (original)
GLOW_RMS_FLOOR = 0.3         # rms response floor (original)
GLOW_RMS_GAIN = 0.7          # rms response gain (original)

# --- Q FLOW: direction (0=DOWN, 1=LEFT, 2=RIGHT, 3=DIAG) ---
FLOW_PRESETS = [0.0, 1.0, 2.0, 3.0]   # DOWN/LEFT/RIGHT/DIAG
ROLL_PRESETS = [0.4, 1.0, 1.8, 3.0]   # GLACIAL/DRIFT/STREAM/RACE speed
ROLL_BASE = 0.08             # original roll rate
DIAG_X_WOBBLE = 0.12         # diagonal wobble of the rotated bands

# --- W COLOR: palette families ---
SCHEME_SOLID = 0.0
SCHEME_GRADIENT = 1.0
SCHEME_ACID = 2.0
SCHEME_TIEDYE = 3.0
SCHEME_OIL = 4.0
SCHEME_COUNT = 5
GRADIENT_SWEEP = 0.18        # gradient hue sweep across x
# acid: electric lime/lemon/magenta clusters on near-black
ACID_SAT = 1.0               # full saturation
ACID_V_FLOOR = 0.62          # bright floor — acid is LOUD
ACID_V_GAIN = 0.38
ACID_DARK_FLOOR = 0.06       # near-black between stripes
ACID_DARK_SAT = 0.9
ACID_HUE_PACK = 0.16         # hues cluster into 3 packs (lime/cyan/pink)
ACID_HUE_SPREAD = 0.34       # spread of the bright hue around pack base
ACID_WOB = 0.05              # per-stripe hue buzz
ACID_GLOW_SAT = 1.0
ACID_GLOW_BOOST = 1.3        # dark-glow gain boost in acid mode
# tie-dye: spiralled folds of 3 hot hues, warped by the stripe fbm
TIEDYE_SWIRL = 2.6           # fold tightness (higher = tighter folds)
TIEDYE_SPREAD = 0.30         # hue separation between dye lots
TIEDYE_SAT = 0.95
TIEDYE_V_FLOOR = 0.55
TIEDYE_V_GAIN = 0.45
# oil-slick: iridescent thin-film rainbow over dark base
OIL_HUE_RATE = 0.10          # sheen crawl speed
OIL_BANDS = 5.5              # thin-film stripe density
OIL_SAT = 0.9
OIL_V_FLOOR = 0.42
OIL_V_GAIN = 0.5
OIL_DARK = 0.22              # dark base brightness multiplier

OPTS = [
    {"name": "FLOW",
     "labels": ["DOWN", "LEFT", "RIGHT", "DIAG"],
     "values": FLOW_PRESETS},                                # slot 0 (Q)
    {"name": "COLOR", "labels": ["-"], "values": [0.0]},    # W action
    {"name": "WAVY",
     "labels": ["SMOOTH", "RIPPLE", "WAVY", "ROUGH"],
     "values": [0.0, 1.0, 2.0, 3.0]},                       # slot 2 (E)
    {"name": "PULSE",
     "labels": ["STILL", "BREATH", "SWELL", "SURGE"],
     "values": [0.0, 1.0, 2.0, 3.0]},                       # slot 3 (R)
    {"name": "SHIMMER",
     "labels": ["DULL", "SHEEN", "GLISTEN", "PRISM"],
     "values": [0.0, 1.0, 2.0, 3.0]},                       # slot 4 (T)
    {"name": "TEMPER",
     "labels": ["STILL", "TWITCH", "SHAKE", "STORM"],
     "values": [0.0, 1.0, 2.0, 3.0]},                       # slot 5 (Y)
]

# ACTIONS keys must be pyglet key SYMBOLS (ints), not name strings.
ACTIONS = {K.W: "action_recolor"}

_GLSL_DEFS = """
#define ROLL_PRESET     %.3f
#define ROLL_BASE       %.3f
#define WAVY_PRESET     %.3f
#define WAVY_BASE       %.3f
#define WAVY_GAIN       %.3f
#define WAVY_SCALE      %.3f
#define WAVY_STRIDE     %.3f
#define WAVY_DRIFT      %.3f
#define TEMPER_PRESET   %.3f
#define PULSE_PRESET    %.3f
#define PULSE_FLOOR     %.3f
#define PULSE_GAIN      %.3f
#define PULSE_RMS       %.3f
#define SHIM_PRESET     %.3f
#define SHIM_BASE       %.3f
#define SHIM_GAIN       %.3f
#define EDGE_LO         %.3f
#define EDGE_HI         %.3f
#define EDGE_CORE       %.3f
#define STRIPE_MIN      %.3f
#define STRIPE_SPAN     %.3f
#define STRIPE_MAX      %d
#define WIDTH_FLOOR     %.3f
#define WIDTH_SPAN      %.3f
#define WIDTH_STRIDE    %.3f
#define WIDTH_ROUND     %.3f
#define FIELD_SPEED_LO  %.3f
#define FIELD_SPEED_GAIN %.3f
#define WARP_SCALE_A    %.3f
#define WARP_STRIDE     %.3f
#define WARP_SCALE_Y    %.3f
#define WARP_TIME_A     %.3f
#define WARP_SCALE_B    %.3f
#define WARP_FEED       %.3f
#define WARP_OFFSET     %.3f
#define WARP_SCALE_Y2   %.3f
#define WARP_TIME_B     %.3f
#define GATE_DEPTH      %.3f
#define GATE_HZ         %.3f
#define TONE_SPLIT      %.3f
#define HUE_DRIFT       %.4f
#define HUE_SPAN        %.3f
#define HUE_WOBBLE      %.3f
#define HUE_WOB_HZ      %.3f
#define CA_SAT          %.3f
#define CA_V_FLOOR      %.3f
#define CA_V_GAIN       %.3f
#define CB_SAT          %.3f
#define CB_V_FLOOR      %.3f
#define CB_V_GAIN       %.3f
#define HUE_COMPLEMENT  %.3f
#define MASK_IN         %.3f
#define MASK_OUT_START  %.3f
#define RADIAL_FLOOR    %.3f
#define RADIAL_GAIN     %.3f
#define RADIAL_FALLOFF  %.3f
#define GLOW_SEG        %.3f
#define GLOW_STRIDE     %.3f
#define GLOW_BLEND      %.3f
#define GLOW_SAT        %.3f
#define GLOW_FLOOR      %.3f
#define GLOW_GAIN       %.3f
#define GLOW_RMS_FLOOR  %.3f
#define GLOW_RMS_GAIN   %.3f
#define DIAG_X_WOBBLE     %.3f
#define ACID_SAT          %.3f
#define ACID_V_FLOOR      %.3f
#define ACID_V_GAIN       %.3f
#define ACID_DARK_FLOOR   %.3f
#define ACID_DARK_SAT     %.3f
#define ACID_HUE_PACK     %.3f
#define ACID_HUE_SPREAD   %.3f
#define ACID_WOB          %.3f
#define ACID_GLOW_SAT     %.3f
#define ACID_GLOW_BOOST   %.3f
#define TIEDYE_SWIRL      %.3f
#define TIEDYE_SPREAD     %.3f
#define TIEDYE_SAT        %.3f
#define TIEDYE_V_FLOOR    %.3f
#define TIEDYE_V_GAIN     %.3f
#define OIL_HUE_RATE      %.3f
#define OIL_BANDS         %.3f
#define OIL_SAT           %.3f
#define OIL_V_FLOOR       %.3f
#define OIL_V_GAIN        %.3f
#define OIL_DARK          %.3f
#define GRADIENT_SWEEP  %.3f
""" % (ROLL_PRESETS[0], ROLL_BASE, WAVY_PRESETS[0], WAVY_BASE,
       WAVY_GAIN, WAVY_SCALE, WAVY_STRIDE, WAVY_DRIFT,
       TEMPER_PRESETS[0], PULSE_PRESETS[0], PULSE_FLOOR, PULSE_GAIN,
       PULSE_RMS, SHIM_PRESETS[0], SHIM_BASE, SHIM_GAIN, EDGE_LO,
       EDGE_HI, EDGE_CORE, STRIPE_MIN, STRIPE_SPAN, STRIPE_MAX,
       WIDTH_FLOOR, WIDTH_SPAN, WIDTH_STRIDE, WIDTH_ROUND,
       FIELD_SPEED_LO, FIELD_SPEED_GAIN, WARP_SCALE_A, WARP_STRIDE,
       WARP_SCALE_Y, WARP_TIME_A, WARP_SCALE_B, WARP_FEED, WARP_OFFSET,
       WARP_SCALE_Y2, WARP_TIME_B, GATE_DEPTH, GATE_HZ, TONE_SPLIT,
       HUE_DRIFT, HUE_SPAN, HUE_WOBBLE, HUE_WOB_HZ, CA_SAT,
       CA_V_FLOOR, CA_V_GAIN, CB_SAT, CB_V_FLOOR, CB_V_GAIN,
       HUE_COMPLEMENT, MASK_IN, MASK_OUT_START, RADIAL_FLOOR,
       RADIAL_GAIN, RADIAL_FALLOFF, GLOW_SEG, GLOW_HUE_STRIDE,
       GLOW_BLEND_START, GLOW_SAT, GLOW_FLOOR, GLOW_GAIN,
       GLOW_RMS_FLOOR, GLOW_RMS_GAIN, GRADIENT_SWEEP,
       DIAG_X_WOBBLE,
       ACID_SAT, ACID_V_FLOOR, ACID_V_GAIN, ACID_DARK_FLOOR,
       ACID_DARK_SAT, ACID_HUE_PACK, ACID_HUE_SPREAD, ACID_WOB,
       ACID_GLOW_SAT, ACID_GLOW_BOOST,
       TIEDYE_SWIRL, TIEDYE_SPREAD, TIEDYE_SAT, TIEDYE_V_FLOOR,
       TIEDYE_V_GAIN,
       OIL_HUE_RATE, OIL_BANDS, OIL_SAT, OIL_V_FLOOR, OIL_V_GAIN,
       OIL_DARK)

FRAG_SRC = """
#version 330
""" + INTERACT_UNIFORMS + """
uniform float u_roll;      // Q: scroll speed preset
uniform float u_flowDir;   // Q: 0 DOWN / 1 LEFT / 2 RIGHT / 3 DIAG
uniform float u_wavy;      // E: boundary waviness preset
uniform float u_pulse;     // R: breathing preset
uniform float u_shim;      // T: edge highlight preset
uniform float u_temper;    // Y: boundary agitation preset
uniform float u_scheme;    // W: 0 solid / 1 gradient hue scheme
uniform float u_hueRoll;   // W: random hue base per recolor press
in  vec2 v_uv;
out vec4 frag;
""" + COMMON_GLSL + _GLSL_DEFS + """

void main() {
    float t = u_time;
    vec2 uv = v_uv - 0.5;
    uv.x *= u_res.x / u_res.y;

    float speed = u_s[0] * (FIELD_SPEED_LO + FIELD_SPEED_GAIN * u_roll);
    float nStripes = clamp(STRIPE_MIN + floor(u_s[2] * STRIPE_SPAN),
                           STRIPE_MIN, float(STRIPE_MAX));
    float glow = u_s[3];

    // scroll is CONSTANT (never volume-driven) — core scene rule.
    // Q FLOW sets the axis: DOWN (original), LEFT/RIGHT (horizontal
    // mirror), DIAG (diagonal cascade). Same roll clock for all.
    float roll = t * ROLL_BASE * speed;
    vec2 axisPos = uv;
    // rotate sampling coordinate so "row" runs along the chosen axis
    if (u_flowDir > 0.5 && u_flowDir < 1.5) {
        // LEFT: rows are vertical, marching left — swap axes
        axisPos = vec2(uv.y, -(uv.x));
    } else if (u_flowDir > 1.5 && u_flowDir < 2.5) {
        // RIGHT: mirrored horizontal
        axisPos = vec2(uv.y, uv.x);
    } else if (u_flowDir > 2.5) {
        // DIAG: rotate the coordinate system 45 degrees — BOTH axes
        // feed the row coordinate so stripes run corner-to-corner and
        // the scroll marches along the tilted normal. Downstream fbm
        // (waviness, warp) samples the same rotated coords, keeping
        // noise coherent with the tilted bands. A slow wobble lets
        // the diagonal breathe instead of sitting dead-straight.
        float c45 = 0.7071;
        float marched = roll * c45;
        axisPos = vec2(uv.x * c45 - uv.y * c45
                       + DIAG_X_WOBBLE * sin(t * 0.3),
                       uv.x * c45 + uv.y * c45 - marched);
    }
    float ypix = 1.0 - (axisPos.y * 0.5 + 0.5) - roll;

    float total = 0.0;
    for (int i = 0; i < STRIPE_MAX; i++) {
        if (float(i) >= nStripes) break;
        float round = floor(ypix);
        total += WIDTH_FLOOR
               + WIDTH_SPAN * hash11(float(i) * WIDTH_STRIDE
                                     + floor(round * WIDTH_ROUND)
                                     + u_seed);
    }

    float acc = 0.0;
    float fi = 0.0;
    float yTop = 0.0;
    float yBot = 0.0;
    float fracYP = fract(ypix);
    for (int i = 0; i < STRIPE_MAX; i++) {
        if (float(i) >= nStripes) break;
        float round = floor(ypix);
        float wi = WIDTH_FLOOR
                 + WIDTH_SPAN * hash11(float(i) * WIDTH_STRIDE
                                       + floor(round * WIDTH_ROUND)
                                       + u_seed);
        // boundary waviness: E preset depth, Y preset agitation rate
        float edge = (acc + wi) / total;
        edge += (WAVY_BASE + WAVY_GAIN * u_wavy)
              * (fbm(vec3(axisPos.x * WAVY_SCALE, float(i) * WAVY_STRIDE,
                          t * WAVY_DRIFT * u_temper)) - 0.5);
        if (fracYP < edge) { fi = float(i); yTop = edge; break; }
        acc += wi;
        yBot = edge;
    }
    if (fi < 0.5 && fracYP >= 1.0) { fi = nStripes - 1.0; }
    float ly = clamp((fracYP - yBot) / max(yTop - yBot, 0.001),
                     0.0, 1.0);

    // band invariant: stripe i rides frequency band i
    float band = u_ch[int(mod(fi, 5.0))] * u_amt[int(mod(fi, 5.0))];

    float w1 = fbm(vec3(axisPos.x * WARP_SCALE_A + fi * WARP_STRIDE,
                        axisPos.y * WARP_SCALE_Y, t * WARP_TIME_A * speed));
    float v = fbm(vec3(axisPos.x * WARP_SCALE_B + w1 * WARP_FEED
                       + fi * WARP_OFFSET,
                       axisPos.y * WARP_SCALE_Y2, t * WARP_TIME_B * speed));

    float gate = v + GATE_DEPTH * band * sin(t * GATE_HZ + fi);
    float tone = step(TONE_SPLIT, gate);

    // base hue: per-stripe family hue from the original roll
    float hueBase = fract(u_hueRoll + HUE_SPAN * hash11(fi * 3.3 + u_seed)
                          + HUE_WOBBLE * sin(t * HUE_WOB_HZ + fi));
    vec3 ca;   // bright tone
    vec3 cb;   // dark tone
    vec3 glowCol;
    float glowBoost = 1.0;

    if (u_scheme > 1.5 && u_scheme < 2.5) {
        // ACID: hues snapped to 3 packs (lime 0.25 / cyan 0.5 /
        // magenta 0.85) with a razor-bright stripe tone over
        // near-black; dark-region glow burns harder
        float pack = fract(floor(hash11(fi * 7.7 + u_seed) * 3.0)
                           / 3.0 + 0.001);
        float packHue = pack < 0.34 ? 0.25 : (pack < 0.67 ? 0.5 : 0.85);
        float hueA = fract(packHue
                           + ACID_HUE_SPREAD * (hash11(fi * 2.9) - 0.5)
                           + ACID_WOB * sin(t * 3.0 + fi * 2.0));
        ca = hsv(hueA, ACID_SAT, ACID_V_FLOOR + ACID_V_GAIN * glow);
        cb = hsv(fract(hueA + HUE_COMPLEMENT), ACID_DARK_SAT,
                 ACID_DARK_FLOOR + 0.05 * glow);
        glowCol = hsv(hueA, ACID_GLOW_SAT, 1.0);
        glowBoost = ACID_GLOW_BOOST;
    } else if (u_scheme > 2.5 && u_scheme < 3.5) {
        // TIE-DYE: dye folds — hue swirls along the stripe-normal with
        // 3 hot lots, warped by the stripe fbm so folds are organic
        float foldPos = axisPos.x * TIEDYE_SWIRL + v * 4.0
                        + t * 0.15;
        float lot = fract(floor(hash11(fi * 5.1 + u_seed) * 3.0)
                          / 3.0 + 0.001);
        float lotHue = fract(u_hueRoll + lot * TIEDYE_SPREAD * 3.0);
        float hueA = fract(lotHue
                           + TIEDYE_SPREAD
                             * sin(foldPos * 3.14159) * 0.5);
        ca = hsv(hueA, TIEDYE_SAT, TIEDYE_V_FLOOR + TIEDYE_V_GAIN * glow);
        cb = hsv(fract(hueA + TIEDYE_SPREAD), TIEDYE_SAT,
                 0.25 + 0.2 * glow);
        glowCol = hsv(lotHue, 1.0, 1.0);
    } else if (u_scheme > 3.5) {
        // OIL-SLICK: iridescent thin-film rainbow crawling over a
        // dark base — hue from high-frequency x bands plus sheen crawl
        float film = fract(axisPos.x * OIL_BANDS
                           + v * 2.0 + t * OIL_HUE_RATE);
        float hueA = fract(film + u_hueRoll);
        ca = hsv(hueA, OIL_SAT, OIL_V_FLOOR + OIL_V_GAIN * glow);
        cb = hsv(fract(hueA + 0.1), OIL_SAT * 0.8,
                 OIL_DARK * (0.6 + 0.4 * glow));
        glowCol = hsv(fract(hueA + 0.5), 0.9, 1.0);
    } else {
        // original two-tone: SOLID (uniform) / GRADIENT (sweep across x)
        float hueP = fract(hueBase
                           + max(u_scheme, 0.0) * uv.x * GRADIENT_SWEEP);
        ca = hsv(hueP, CA_SAT, CA_V_FLOOR + CA_V_GAIN * glow);
        cb = hsv(fract(hueP + HUE_COMPLEMENT), CB_SAT,
                 CB_V_FLOOR + CB_V_GAIN * glow);
        glowCol = hsv(fract(u_hueRoll
                            + hash11(floor(t / GLOW_SEG) * GLOW_STRIDE
                                    + u_seed)),
                      GLOW_SAT, 1.0);
    }
    vec3 sc = mix(cb, ca, tone);

    float edge = smoothstep(EDGE_LO, EDGE_CORE, gate)
               * smoothstep(EDGE_HI, EDGE_CORE, gate);
    sc += vec3(edge * (SHIM_BASE + SHIM_GAIN * u_shim)
               * (0.4 + band));

    sc *= smoothstep(0.0, MASK_IN, ly)
        * smoothstep(1.0, MASK_OUT_START, ly);

    sc *= RADIAL_FLOOR
        + RADIAL_GAIN * exp(-length(uv) * RADIAL_FALLOFF);

    // breathing brightness rides R (smooth, capped)
    sc *= PULSE_FLOOR + PULSE_GAIN * u_pulse + PULSE_RMS * u_rms;

    // volume glow on DARK regions (colour set by the W family above;
    // original families keep the timed re-roll blend)
    if (u_scheme < 0.5 || u_scheme > 1.5) {
        float glowSeg = floor(t / GLOW_SEG);
        float gh0 = hash11(glowSeg * GLOW_STRIDE + u_seed);
        float gh1 = hash11((glowSeg + 1.0) * GLOW_STRIDE + u_seed);
        float gb = smoothstep(GLOW_BLEND, GLOW_SEG, mod(t, GLOW_SEG));
        glowCol = hsv(fract(mix(gh0, gh1, gb)), GLOW_SAT, 1.0);
    }
    float dark = 1.0 - tone;
    sc += glowCol * dark * (GLOW_FLOOR + GLOW_GAIN * u_pulse)
        * glowBoost
        * (GLOW_RMS_FLOOR + GLOW_RMS_GAIN * u_rms);

    frag = vec4(clamp(sc, vec3(0.0), vec3(0.92)), 1.0);
}
"""

class PlasmaTideScene(Scene):
    scene_id = "plasmatide"
    display_name = "Plasma Tide"
    default_params = (1.0, 0.55, 0.5, 1.0)
    OPTS = OPTS
    ACTIONS = ACTIONS
    interactive = True
    FRAG_SRC = FRAG_SRC

    def __init__(self):
        super().__init__()
        self.scheme = SCHEME_SOLID
        self.hue_roll = random.random()

    def action_recolor(self, app):
        # cycle SOLID -> GRADIENT -> ACID -> TIE-DYE -> OIL-SLICK,
        # re-rolling the hue base each press for a fresh family pick
        nxt = {SCHEME_SOLID: SCHEME_GRADIENT,
               SCHEME_GRADIENT: SCHEME_ACID,
               SCHEME_ACID: SCHEME_TIEDYE,
               SCHEME_TIEDYE: SCHEME_OIL,
               SCHEME_OIL: SCHEME_SOLID}
        self.scheme = nxt[self.scheme]
        self.hue_roll = random.random()

    def action_slot_label(self, slot):
        if slot == 1:
            names = {SCHEME_SOLID: "SOLID", SCHEME_GRADIENT: "GRADIENT",
                     SCHEME_ACID: "ACID", SCHEME_TIEDYE: "TIE-DYE",
                     SCHEME_OIL: "OIL-SLICK"}
            return names[self.scheme]
        return "-"

    def bind_uniforms(self, prog, app, vals, data, now):
        super().bind_uniforms(prog, app, vals, data, now)
        q = int(round(app.mode_value(0))) % len(FLOW_PRESETS)
        self._set(prog, "u_flowDir", FLOW_PRESETS[q])
        self._set(prog, "u_roll",
                  ROLL_PRESETS[min(q, len(ROLL_PRESETS) - 1)])
        e = int(round(app.mode_value(2))) % len(WAVY_PRESETS)
        self._set(prog, "u_wavy", WAVY_PRESETS[e])
        r = int(round(app.mode_value(3))) % len(PULSE_PRESETS)
        self._set(prog, "u_pulse", PULSE_PRESETS[r])
        ti = int(round(app.mode_value(4))) % len(SHIM_PRESETS)
        self._set(prog, "u_shim", SHIM_PRESETS[ti])
        y = int(round(app.mode_value(5))) % len(TEMPER_PRESETS)
        self._set(prog, "u_temper", TEMPER_PRESETS[y])
        self._set(prog, "u_scheme", self.scheme)
        self._set(prog, "u_hueRoll", self.hue_roll)

# # dazzle/scenes/plasmatide.py
# # 15: PLASMA TIDE — horizontal plasma stripes with randomized heights
# # and wobbly organic boundaries. Scroll is CONSTANT (never volume-
# # driven); volume lights the dark regions instead.
# #
# # CHANNEL MAP (Q/W/E/R/T select, UP/DOWN adjust amount):
# #   0 (Q) ROLL      — stripe scroll speed
# #   1 (W) GLOW      — volume-glow intensity on dark regions
# #   2 (E) WAVY      — boundary waviness
# #   3 (R) PULSE     — overall brightness breathing
# #   4 (T) SHIMMER   — edge highlight intensity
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

#     float speed = u_s[0] * (0.6 + 1.0 * c0);
#     float nStripes = clamp(3.0 + floor(u_s[2] * 5.0), 3.0, 8.0);
#     int n = int(nStripes);
#     float glow = u_s[3];

#     float hueA = fract(u_s[1] + hash11(u_seed) * 0.97 + t * 0.012);

#     float roll = t * 0.08 * speed;          // constant per channel
#     float ypix = 1.0 - (uv.y * 0.5 + 0.5) - roll;

#     float total = 0.0;
#     for (int i = 0; i < 8; i++) {
#         if (i >= n) break;
#         float fi = float(i);
#         float round = floor(ypix);
#         float wi = 0.35 + 0.9 * hash11(fi * 3.71 + floor(round * 0.25)
#                                         + u_seed);
#         total += wi;
#     }

#     float acc = 0.0;
#     float fi = 0.0;
#     float yTop = 0.0;
#     float yBot = 0.0;
#     float fracYP = fract(ypix);
#     for (int i = 0; i < 8; i++) {
#         if (i >= n) break;
#         float fj = float(i);
#         float round = floor(ypix);
#         float wi = 0.35 + 0.9 * hash11(fj * 3.71 + floor(round * 0.25)
#                                         + u_seed);
#         float edge = (acc + wi) / total;
#         edge += (0.02 + 0.05 * c2) * (fbm(vec3(uv.x * 2.2, fj * 7.7,
#                                                t * 0.15)) - 0.5);
#         if (fracYP < edge) { fi = fj; yTop = edge; break; }
#         acc += wi;
#         yBot = edge;
#     }
#     if (fi < 0.5 && fracYP >= 1.0) { fi = nStripes - 1.0; }
#     float ly = clamp((fracYP - yBot) / max(yTop - yBot, 0.001), 0.0, 1.0);

#     float band = u_ch[int(mod(fi, 5.0))] * u_amt[int(mod(fi, 5.0))];

#     float w1 = fbm(vec3(uv.x * 2.5 + fi * 9.1, uv.y * 2.0, t * 0.2 * speed));
#     float v = fbm(vec3(uv.x * 3.0 + w1 * 2.0 + fi * 4.7,
#                        uv.y * 1.5, t * 0.25 * speed));

#     float gate = v + 0.15 * band * sin(t * 1.5 + fi);
#     float tone = step(0.5, gate);
#     float hueP = fract(hueA + hash11(fi * 3.3 + u_seed) * 0.5
#                        + 0.08 * sin(t * 0.06 + fi));
#     vec3 ca = hsv(hueP, 0.8, 0.55 + 0.45 * glow);
#     vec3 cb = hsv(fract(hueP + 0.5), 0.7, 0.18 + 0.25 * glow);
#     vec3 sc = mix(cb, ca, tone);

#     float edge = smoothstep(0.47, 0.5, gate) * smoothstep(0.53, 0.5, gate);
#     sc += vec3(edge * (0.15 + 0.6 * c4) * (0.4 + band));

#     sc *= smoothstep(0.0, 0.12, ly) * smoothstep(1.0, 0.88, ly);

#     sc *= 0.9 + 0.3 * exp(-length(uv) * 1.6);

#     // breathing brightness rides channel 3 (smooth, capped)
#     sc *= 0.82 + 0.25 * c3 + 0.10 * u_rms;

#     // volume glow on DARK regions: hue re-rolls every ~7s
#     float glowSeg = floor(t / 7.0);
#     float gh0 = hash11(glowSeg * 3.7 + u_seed);
#     float gh1 = hash11((glowSeg + 1.0) * 3.7 + u_seed);
#     float gb = smoothstep(5.0, 7.0, mod(t, 7.0));
#     float glowHue = fract(mix(gh0, gh1, gb));
#     vec3 glowCol = hsv(glowHue, 0.85, 1.0);
#     float dark = 1.0 - tone;
#     sc += glowCol * dark * (0.15 + 0.45 * c1) * (0.3 + 0.7 * u_rms);

#     frag = vec4(clamp(sc, vec3(0.0), vec3(0.92)), 1.0);
# }
# """

# class PlasmaTideScene(Scene):
#     scene_id = "plasmatide"
#     display_name = "Plasma Tide"
#     default_params = (1.0, 0.55, 0.5, 1.0)
#     FRAG_SRC = FRAG_SRC