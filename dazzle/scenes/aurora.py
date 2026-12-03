# dazzle/scenes/aurora.py
# 7: AURORA DRIFT — five curtains of light waving over a moving dark
# backdrop. Each curtain binds to its index-matched band; backdrop
# stays dark but drifts and rotates (never static). Converted to the
# mode contract. The original look is preserved at defaults.
#
# CONTROLS:
#   Q FLOW      — curtain sway speed + backdrop drift:
#                 LULL / BREEZE / CURRENT / GALE
#   W RECOLOR   — action: solid <-> gradient hue scheme, fresh roll
#   E RAYS      — vertical ray striation contrast:
#                 DIFFUSE / STREAK / RAYED / NEEDLE
#   R DRIFT     — backdrop visibility/glow: ABYSS / DUSK / GLOW / AURORA
#   T STARSHOW  — 6 levels of dynamic star field:
#                 OFF / FAINT / TWINKLE / GLITTER / METEORS /
#                 SUPERNOVA — two parallax layers, per-star twinkle
#                 phases, star-class colors, treble-responsive
#                 shimmer, beat-driven sparkle; higher levels add
#                 shooting stars and rare supernova blooms
#   Y SHAPE     — curtain shape family: STRAIGHT / S-CURVE / BRAIDED /
#                 ZIGZAG
import random

from pyglet.window import key as K

from .base import Scene, COMMON_GLSL, INTERACT_UNIFORMS

# ------------------------------------------------------------------
# NAMED CONSTANTS — tuning dials (no magic numbers in logic).
# ------------------------------------------------------------------

# --- Q FLOW: sway/backdrop speed multipliers ---
FLOW_PRESETS = [0.4, 1.0, 1.7, 2.6]   # LULL/BREEZE/CURRENT/GALE
BACKDROP_DRIFT = (0.06, 0.03)    # original backdrop drift (x, y)
BACKDROP_FLOW_GAIN = (0.10, 0.05)  # drift add per flow preset unit
BACKDROP_ROT = 0.03              # backdrop rotation rate (original)
BACKDROP_TIME = 0.12             # backdrop fbm time rate (original)
SWAY_BASE = 0.3                  # curtain sway floor (original)
SWAY_GAIN = 0.15                 # sway per-curtain step (original)
SWAY_PHASE = 1.8                 # sway phase stride (original)
WAVE_FREQ_MIN = 4.0              # wave x-frequency floor (original)
WAVE_FREQ_STEP = 1.5             # wave x-frequency per curtain (orig)
WAVE_SPEED = 0.6                 # wave speed (original, doubled in orig)
WAVE_WARP = 0.08                 # wave fbm warp (original)
WAVE_WARP_SCALE = 2.0            # wave fbm scale (original)
WAVE_WARP_TIME = 0.3             # wave fbm time rate (original)

# --- E RAYS: striation contrast (original pow 2.0 + 6.0*c2) ---
RAYS_PRESETS = [0.0, 0.4, 1.0, 1.7]   # DIFFUSE/STREAK/RAYED/NEEDLE
RAYS_EXP_BASE = 2.0              # exponent floor (original)
RAYS_EXP_GAIN = 6.0              # exponent gain per preset (original)
RAYS_FREQ = 30.0                 # ray spatial frequency (original)
RAYS_FREQ_BAND = 20.0            # band-driven frequency add (original)
RAYS_HZ = 2.0                    # ray flicker rate (original)
RAYS_PHASE = 5.0                 # per-curtain ray phase (original)

# --- Y SHAPE: curtain shape families ---
SHAPE_STRAIGHT = 0.0             # original single sine wave
SHAPE_SCURVE = 1.0               # secondary slower counter-wave
SHAPE_BRAID = 2.0                # two interleaved ribbons per band
SHAPE_ZIGZAG = 3.0               # triangularized (abs) wave
SCURVE_FREQ = 1.7                # s-curve secondary frequency
SCURVE_AMP = 0.06                # s-curve secondary amplitude
BRAID_SPLIT = 0.05               # braid ribbon separation
ZIGZAG_GAIN = 3.0                # zigzag sharpening gain

# --- R DRIFT: backdrop glow (original floors 0.03 / 0.02) ---
DRIFT_PRESETS = [0.0, 0.5, 1.0, 1.8]   # ABYSS/DUSK/GLOW/AURORA
DRIFT_GAIN_A = 0.25              # layer-1 gain per preset (original)
DRIFT_FLOOR_A = 0.03             # layer-1 floor (original)
DRIFT_GAIN_B = 0.15              # layer-2 gain per preset (original)
DRIFT_FLOOR_B = 0.02             # layer-2 floor (original)
DRIFT_RMS_FLOOR = 0.3            # rms response floor (original)
DRIFT_RMS_GAIN = 0.5             # rms response gain (original)
DRIFT_HUE_A = 0.55               # layer-1 hue offset (original)
DRIFT_HUE_B = 0.20               # layer-2 hue offset (original)

# --- T STARSHOW: the dynamic star field engine ---
# levels: 0 OFF / 1 FAINT / 2 TWINKLE / 3 GLITTER / 4 METEORS /
#         5 SUPERNOVA (each level includes everything below it)
SHOW_OFF      = 0
SHOW_FAINT    = 1
SHOW_TWINKLE  = 2
SHOW_GLITTER  = 3
SHOW_METEORS  = 4
SHOW_SUPERNOVA = 5

STAR_LAYERS   = 2                # parallax star layers
STAR_GRID_FAR = 130.0            # far layer grid density
STAR_GRID_NEAR = 78.0            # near layer (fewer, bigger stars)
STAR_SIZE_FAR = 0.050            # far star dot radius (cell units)
STAR_SIZE_NEAR = 0.085
STAR_SELECT = 0.62               # cell presence threshold
STAR_BRI_FAR = 0.55              # far layer brightness floor
STAR_BRI_NEAR = 0.85             # near layer brightness floor
TWINKLE_SPD_LO = 0.6             # per-star twinkle rate range
TWINKLE_SPD_HI = 2.8
TWINKLE_AMP = 0.55               # twinkle depth at TWINKLE+
GLITTER_BEAT = 1.6               # beat sparkle gain at GLITTER+
TREBLE_GAIN = 1.3                # treble shimmer responsiveness
MET_PERIOD = 5.5                 # seconds per meteor attempt
MET_LIFE_FRAC = 0.55             # meteor visible portion of period
MET_LEN = 0.75                   # meteor travel distance (uv units)
MET_TRAIL = 0.045                # meteor streak half-width
MET_SHARP = 90.0                 # meteor trail falloff
MET_BRI = 1.4                    # meteor peak brightness
NOVA_RATE = 0.05                 # supernova chance per star per s scale
NOVA_BRI = 1.1                   # supernova bloom brightness
NOVA_HALO = 0.16                 # supernova halo radius
STAR_TINT_MIX = 0.55             # star-class color mixing
STAR_SEED = 7.0                  # star hash seed (kept from original)

# --- curtain body (legacy W=CURTAIN folded into fixed gain) ---
BODY_TIGHT = 15.0                # falloff base (original)
BODY_TIGHT_BAND = 4.0            # falloff relief per band (original)
BODY_FLOOR = 0.18                # body brightness floor (original)
BODY_GAIN = 1.8                  # body gain (original)
BODY_BAND_SCALE = 0.4            # band-scaled gain floor (original)
CURTAIN_STRIDE = 0.22            # vertical spacing per curtain (orig)
CURTAIN_BASE = -0.55             # bottom curtain y (original)
CURTAIN_BAND_LIFT = 0.24         # band-driven y lift (original)
CURTAIN_HUE_STEP = 0.09          # hue step per curtain (original)
CURTAIN_HUE_WOBBLE = 0.12        # hue wobble amplitude (original)
CURTAIN_HUE_WOB_HZ = 0.07        # hue wobble rate (original)
CURTAIN_SAT = 0.8                # curtain saturation (original)
GLOW_MULT = 1.2                  # scene glow multiplier (original)

# --- W recolor ---
SCHEME_SOLID = 0.0
SCHEME_GRADIENT = 1.0
GRADIENT_SWEEP = 0.22            # gradient hue sweep across x

OPTS = [
    {"name": "FLOW",
     "labels": ["LULL", "BREEZE", "CURRENT", "GALE"],
     "values": [0.0, 1.0, 2.0, 3.0]},                       # slot 0 (Q)
    {"name": "RECOLOR", "labels": ["-"], "values": [0.0]},  # W action
    {"name": "RAYS",
     "labels": ["DIFFUSE", "STREAK", "RAYED", "NEEDLE"],
     "values": [0.0, 1.0, 2.0, 3.0]},                       # slot 2 (E)
    {"name": "DRIFT",
     "labels": ["ABYSS", "DUSK", "GLOW", "AURORA"],
     "values": [0.0, 1.0, 2.0, 3.0]},                       # slot 3 (R)
    {"name": "STARSHOW",
     "labels": ["OFF", "FAINT", "TWINKLE", "GLITTER",
                "METEORS", "SUPERNOVA"],
     "values": [0.0, 1.0, 2.0, 3.0, 4.0, 5.0]},             # slot 4 (T)
    {"name": "SHAPE",
     "labels": ["STRAIGHT", "S-CURVE", "BRAIDED", "ZIGZAG"],
     "values": [0.0, 1.0, 2.0, 3.0]},                       # slot 5 (Y)
]

# ACTIONS keys must be pyglet key SYMBOLS (ints), not name strings.
ACTIONS = {K.W: "action_recolor"}

_GLSL_DEFS = """
#define FLOW_PRESET      %.3f
#define BKDRIFT_X        %.3f
#define BKDRIFT_Y        %.3f
#define BKDRIFT_FX       %.3f
#define BKDRIFT_FY       %.3f
#define BKROT            %.3f
#define BKTIME           %.3f
#define SWAY_BASE        %.3f
#define SWAY_GAIN        %.3f
#define SWAY_PHASE       %.3f
#define WAVE_FREQ_MIN    %.3f
#define WAVE_FREQ_STEP   %.3f
#define WAVE_SPEED       %.3f
#define WAVE_WARP        %.3f
#define WAVE_WARP_SCALE  %.3f
#define WAVE_WARP_TIME   %.3f
#define RAYS_PRESET      %.3f
#define RAYS_EXP_BASE    %.3f
#define RAYS_EXP_GAIN    %.3f
#define RAYS_FREQ        %.3f
#define RAYS_FREQ_BAND   %.3f
#define RAYS_HZ          %.3f
#define RAYS_PHASE       %.3f
#define SHAPE_PRESET     %.3f
#define SCURVE_FREQ      %.3f
#define SCURVE_AMP       %.3f
#define BRAID_SPLIT      %.3f
#define ZIGZAG_GAIN      %.3f
#define DRIFT_PRESET     %.3f
#define DRIFT_GAIN_A     %.3f
#define DRIFT_FLOOR_A    %.3f
#define DRIFT_GAIN_B     %.3f
#define DRIFT_FLOOR_B    %.3f
#define DRIFT_RMS_FLOOR  %.3f
#define DRIFT_RMS_GAIN   %.3f
#define DRIFT_HUE_A      %.3f
#define DRIFT_HUE_B      %.3f
#define SHOW_FAINT       %.1f
#define SHOW_TWINKLE     %.1f
#define SHOW_GLITTER     %.1f
#define SHOW_METEORS     %.1f
#define SHOW_SUPERNOVA   %.1f
#define STAR_LAYERS      %d
#define STAR_GRID_FAR    %.2f
#define STAR_GRID_NEAR   %.2f
#define STAR_SIZE_FAR    %.3f
#define STAR_SIZE_NEAR   %.3f
#define STAR_SELECT      %.3f
#define STAR_BRI_FAR     %.3f
#define STAR_BRI_NEAR    %.3f
#define TWINK_SPD_LO     %.3f
#define TWINK_SPD_HI     %.3f
#define TWINK_AMP        %.3f
#define GLITTER_BEAT     %.3f
#define TREBLE_GAIN      %.3f
#define MET_PERIOD       %.3f
#define MET_LIFE_FRAC    %.3f
#define MET_LEN          %.3f
#define MET_TRAIL        %.3f
#define MET_SHARP        %.2f
#define MET_BRI          %.3f
#define NOVA_RATE        %.3f
#define NOVA_BRI         %.3f
#define NOVA_HALO        %.3f
#define STAR_TINT_MIX    %.3f
#define STAR_SEED        %.3f
#define BODY_TIGHT       %.3f
#define BODY_TIGHT_BAND  %.3f
#define BODY_FLOOR       %.3f
#define BODY_GAIN        %.3f
#define BODY_BAND_SCALE  %.3f
#define CURTAIN_STRIDE   %.3f
#define CURTAIN_BASE     %.3f
#define CURTAIN_BAND_LIFT %.3f
#define CURTAIN_HUE_STEP %.3f
#define CURTAIN_HUE_WOB  %.3f
#define CURTAIN_HUE_WBHZ %.3f
#define CURTAIN_SAT      %.3f
#define GLOW_MULT        %.3f
#define HUE_DRIFT        %.4f
#define GRADIENT_SWEEP   %.3f
""" % (FLOW_PRESETS[0], BACKDROP_DRIFT[0], BACKDROP_DRIFT[1],
       BACKDROP_FLOW_GAIN[0], BACKDROP_FLOW_GAIN[1], BACKDROP_ROT,
       BACKDROP_TIME, SWAY_BASE, SWAY_GAIN, SWAY_PHASE,
       WAVE_FREQ_MIN, WAVE_FREQ_STEP, WAVE_SPEED, WAVE_WARP,
       WAVE_WARP_SCALE, WAVE_WARP_TIME, RAYS_PRESETS[0],
       RAYS_EXP_BASE, RAYS_EXP_GAIN, RAYS_FREQ, RAYS_FREQ_BAND,
       RAYS_HZ, RAYS_PHASE, SHAPE_STRAIGHT, SCURVE_FREQ, SCURVE_AMP,
       BRAID_SPLIT, ZIGZAG_GAIN, DRIFT_PRESETS[0], DRIFT_GAIN_A,
       DRIFT_FLOOR_A, DRIFT_GAIN_B, DRIFT_FLOOR_B, DRIFT_RMS_FLOOR,
       DRIFT_RMS_GAIN, DRIFT_HUE_A, DRIFT_HUE_B, SHOW_FAINT,
       SHOW_TWINKLE, SHOW_GLITTER, SHOW_METEORS, SHOW_SUPERNOVA,
       STAR_LAYERS, STAR_GRID_FAR, STAR_GRID_NEAR, STAR_SIZE_FAR,
       STAR_SIZE_NEAR, STAR_SELECT, STAR_BRI_FAR, STAR_BRI_NEAR,
       TWINKLE_SPD_LO, TWINKLE_SPD_HI, TWINKLE_AMP, GLITTER_BEAT,
       TREBLE_GAIN, MET_PERIOD, MET_LIFE_FRAC, MET_LEN, MET_TRAIL,
       MET_SHARP, MET_BRI, NOVA_RATE, NOVA_BRI, NOVA_HALO,
       STAR_TINT_MIX, STAR_SEED, BODY_TIGHT, BODY_TIGHT_BAND,
       BODY_FLOOR, BODY_GAIN, BODY_BAND_SCALE, CURTAIN_STRIDE,
       CURTAIN_BASE, CURTAIN_BAND_LIFT, CURTAIN_HUE_STEP,
       CURTAIN_HUE_WOBBLE, CURTAIN_HUE_WOB_HZ, CURTAIN_SAT,
       GLOW_MULT, 0.008, GRADIENT_SWEEP)

FRAG_SRC = """
#version 330
""" + INTERACT_UNIFORMS + """
uniform float u_flow;      // Q: sway/backdrop speed preset
uniform float u_rays;      // E: striation contrast preset
uniform float u_drift;     // R: backdrop glow preset
uniform float u_show;      // T: starshow level 0..5 (integer)
uniform float u_shape;     // Y: curtain shape family
uniform float u_scheme;    // W: 0 solid / 1 gradient hue scheme
uniform float u_hueRoll;   // W: random hue base per recolor press
in  vec2 v_uv;
out vec4 frag;
""" + COMMON_GLSL + _GLSL_DEFS + """

// curtain y offset per shape family
float auShape(float wy, float shape, float fc) {
    if (shape < 0.5) {
        return wy;                               // STRAIGHT (original)
    } else if (shape < 1.5) {
        return wy + SCURVE_AMP * sin(wy * SCURVE_FREQ + fc);
    } else if (shape < 2.5) {
        return wy + BRAID_SPLIT * step(0.5, fract(fc * 0.5))
                  * sin(wy * 2.0 + fc * 3.0);    // BRAIDED offset
    }
    return (wy + 0.5 * sin(wy * ZIGZAG_GAIN)) - 0.5
         * abs(sin(wy * ZIGZAG_GAIN)) * 2.0;     // ZIGZAG sharpen
}

// star-class color: blue O through red M, hashed per star
vec3 auStarColor(float h) {
    float cls = floor(h * 6.0);
    vec3 bb;
    if (cls < 0.5)      bb = vec3(0.72, 0.82, 1.00);  // O blue
    else if (cls < 1.5) bb = vec3(0.88, 0.92, 1.00);  // B
    else if (cls < 2.5) bb = vec3(1.00, 0.98, 0.94);  // A white
    else if (cls < 3.5) bb = vec3(1.00, 0.94, 0.80);  // F/G
    else if (cls < 4.5) bb = vec3(1.00, 0.80, 0.55);  // K orange
    else                bb = vec3(1.00, 0.62, 0.45);  // M red
    return bb;
}

// distance from p to segment a->b (aspect-corrected)
float auSegDist(vec2 p, vec2 a, vec2 b, float aspect) {
    vec2 pa = vec2((p.x - a.x) * aspect, p.y - a.y);
    vec2 pb = vec2((p.x - b.x) * aspect, p.y - b.y);
    vec2 ab = pb - pa;
    float hh = clamp(dot(pa, ab) / max(dot(ab, ab), 1e-9), 0.0, 1.0);
    return length(pa - ab * hh);
}

// ---- the dynamic star field (T STARSHOW) ----
vec3 auStars(vec2 suv, float t, float lvl, float treble,
             float beat, float aspect) {
    if (lvl < 0.5) return vec3(0.0);              // OFF: nothing
    vec3 acc = vec3(0.0);

    // level gates
    float twOk  = step(SHOW_TWINKLE - 0.5, lvl);
    float glOk  = step(SHOW_GLITTER - 0.5, lvl);
    float metOk = step(SHOW_METEORS - 0.5, lvl);
    float novOk = step(SHOW_SUPERNOVA - 0.5, lvl);
    // overall brightness ramps with level (FAINT is deliberately dim)
    float briMul = mix(0.45, 1.25,
                       clamp((lvl - 1.0) / 4.0, 0.0, 1.0));

    for (int lay = 0; lay < STAR_LAYERS; lay++) {
        float fl = float(lay);
        float grid = (fl < 0.5) ? STAR_GRID_FAR : STAR_GRID_NEAR;
        vec2 g = suv * grid + STAR_SEED + fl * 13.0;
        vec2 cell = floor(g);
        vec2 f = fract(g) - 0.5;
        float h = hash21(cell + fl * 61.0);
        if (h <= STAR_SELECT) continue;           // empty cell
        vec2 offs = (vec2(hash21(cell + 3.1),
                          hash21(cell + 7.7)) - 0.5) * 0.7;
        float d = length(f - offs);
        float size = (fl < 0.5) ? STAR_SIZE_FAR : STAR_SIZE_NEAR;
        size *= 0.7 + 0.6 * hash21(cell + 11.0);
        float core = smoothstep(size, 0.0, d);
        // per-star brightness floor + class color
        float sbri = (fl < 0.5) ? STAR_BRI_FAR : STAR_BRI_NEAR;
        sbri *= mix(0.5, 1.0, hash21(cell + 19.0));
        vec3 scol = mix(vec3(1.0), auStarColor(h), STAR_TINT_MIX);
        // twinkle: per-star phase and rate (TWINKLE and up);
        // treble breathes extra shimmer into every star
        float ph = hash21(cell + 17.0) * 6.2831853;
        float spd = mix(TWINK_SPD_LO, TWINK_SPD_HI,
                        hash21(cell + 23.0));
        float tw = 1.0;
        tw = mix(1.0,
                 1.0 - TWINK_AMP
                 + TWINK_AMP * (0.5 + 0.5 * sin(t * spd + ph))
                 + treble * TREBLE_GAIN * 0.3,
                 twOk);
        // beat glitter: hash-picked stars flash on strong beats
        float glit = glOk * GLITTER_BEAT * beat
                   * step(0.85, hash21(cell + 31.0));
        acc += scol * core * sbri * (tw + glit) * briMul;

        // supernova: rare per-star rhythmic bloom (SUPERNOVA level)
        if (novOk > 0.5) {
            float nh = hash21(cell + 41.0);
            float cyc = fract(t * NOVA_RATE * (0.5 + nh)
                              + nh * 6.2831853);
            float flash = pow(max(0.0, 1.0 - cyc * 2.2), 3.0)
                        * step(0.93, nh);         // only rare stars
            float halo = exp(-d / NOVA_HALO);
            acc += scol * flash * halo * NOVA_BRI;
        }
    }

    // meteors: one shooting star per period, hash-placed, with a
    // fading streak trail (METEORS and up)
    if (metOk > 0.5) {
        float mslot = floor(t / MET_PERIOD);
        float mh = hash11(mslot * 7.13 + STAR_SEED);
        float mp = fract(t / MET_PERIOD);
        if (mh > 0.30 && mp < MET_LIFE_FRAC) {    // some slots skip
            float k = mp / MET_LIFE_FRAC;         // 0..1 progress
            vec2 m0 = vec2(hash11(mslot * 3.1) * 1.4 - 0.7,
                           0.55 + hash11(mslot * 5.7) * 0.4);
            vec2 md = normalize(vec2(mh - 0.5,
                                     -0.7 - hash11(mslot * 9.3) * 0.5));
            vec2 m1 = m0 + md * MET_LEN;
            vec2 pos = mix(m0, m1, k);
            float dseg = auSegDist(suv, pos - md * MET_TRAIL * 6.0,
                                   pos, aspect);
            float trail = exp(-dseg * dseg * MET_SHARP);
            float fade = sin(k * 3.14159);        // in/out life
            acc += vec3(1.0, 0.98, 0.94) * trail * fade * MET_BRI;
        }
    }
    return acc;
}

void main() {
    float t = u_time;
    vec2 uv = v_uv - 0.5;
    uv.x *= u_res.x / u_res.y;
    float aspect = u_res.x / u_res.y;

    float hueA = u_hueRoll + u_s[1] + t * HUE_DRIFT;
    float glow = u_s[3] * GLOW_MULT;
    float treble = u_ch[4] * u_amt[4];

    vec3 col = vec3(0.0);

    // moving, slowly rotating dark backdrop (two drifting fbm layers)
    vec2 bp = uv * 1.8 + vec2(t * (BKDRIFT_X + BKDRIFT_FX * u_flow),
                              t * (BKDRIFT_Y + BKDRIFT_FY * u_flow));
    bp *= rot(t * BKROT);
    float bn = fbm(vec3(bp, t * BKTIME));
    float bn2 = fbm(vec3(bp * 2.3 + 4.0, t * BKTIME * 0.67));
    col += hsv(fract(hueA + DRIFT_HUE_A + bn * 0.35 + t * 0.02), 0.75,
               bn * bn * (DRIFT_FLOOR_A + DRIFT_GAIN_A * u_drift)
               * (DRIFT_RMS_FLOOR + DRIFT_RMS_GAIN * u_rms) * glow);
    col += hsv(fract(hueA + DRIFT_HUE_B + bn2 * 0.5 - t * 0.015), 0.7,
               bn2 * (DRIFT_FLOOR_B + DRIFT_GAIN_B * u_drift) * glow);

    // dynamic star field rides T STARSHOW (behind the curtains)
    col += auStars(uv, t, u_show, treble, u_beat, aspect);

    for (int c = 0; c < 5; c++) {
        float fc = float(c);
        // band invariant: curtain c rides frequency band c
        float band = u_ch[c] * u_amt[c];
        float hueC = fract(hueA + CURTAIN_HUE_STEP * fc
                           + CURTAIN_HUE_WOB
                             * sin(t * CURTAIN_HUE_WBHZ + fc * 1.7)
                           + u_scheme * uv.x * GRADIENT_SWEEP);
        float yBase = CURTAIN_BASE + CURTAIN_STRIDE * fc
                    + SWAY_BASE * sin(t * (SWAY_BASE + SWAY_GAIN * fc)
                                      * FLOW_PRESET * 2.0
                                      + fc * SWAY_PHASE)
                    + CURTAIN_BAND_LIFT * band;
        float wave = uv.y - yBase
                   - WAVE_WARP * sin(uv.x
                                     * (WAVE_FREQ_MIN + WAVE_FREQ_STEP * fc)
                                     + t * WAVE_SPEED * (1.0 + u_flow))
                   - WAVE_WARP * fbm(vec3(uv.x * WAVE_WARP_SCALE, fc,
                                          t * WAVE_WARP_TIME));
        wave = auShape(wave, u_shape, fc);
        // body intensity rides band (legacy W folded into gain)
        float body = exp(-abs(wave) * (BODY_TIGHT
                                       - BODY_TIGHT_BAND * band));
        // ray striation contrast rides E
        float rays = 0.5 + 0.5 * sin(uv.x * (RAYS_FREQ
                                             + RAYS_FREQ_BAND * band)
                                     + t * RAYS_HZ + fc * RAYS_PHASE);
        rays = pow(rays, RAYS_EXP_BASE + RAYS_EXP_GAIN * u_rays);
        col += hsv(hueC, CURTAIN_SAT,
                   body * (BODY_FLOOR
                           + BODY_GAIN * (BODY_BAND_SCALE + band))
                        * (0.4 + rays) * glow);
    }

    frag = vec4(clamp(col, vec3(0.0), vec3(0.92)), 1.0);
}
"""


class AuroraScene(Scene):
    scene_id = "aurora"
    display_name = "Aurora Drift"
    default_params = (1.0, 0.35, 0.5, 1.2)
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
        q = int(round(app.mode_value(0))) % len(FLOW_PRESETS)
        self._set(prog, "u_flow", FLOW_PRESETS[q])
        e = int(round(app.mode_value(2))) % len(RAYS_PRESETS)
        self._set(prog, "u_rays", RAYS_PRESETS[e])
        r = int(round(app.mode_value(3))) % len(DRIFT_PRESETS)
        self._set(prog, "u_drift", DRIFT_PRESETS[r])
        ti = int(round(app.mode_value(4))) % 6
        self._set(prog, "u_show", float(ti))     # starshow level 0..5
        y = int(round(app.mode_value(5))) % 4
        self._set(prog, "u_shape", float(y))
        self._set(prog, "u_scheme", self.scheme)
        self._set(prog, "u_hueRoll", self.hue_roll)
