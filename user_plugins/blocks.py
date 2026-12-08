# user_plugins/blocks.py
# BLOCKS — sample user scene (checkerboard grid, audio-driven).
#
# REFERENCE EXAMPLE for dazzle scene plugins. Demonstrates:
#   1. The fixed mode-key contract (Q/W/E/R/T/Y) via standard_opts().
#   2. The five-band EQ mapping: u_ch[0..4] are pre-normalized,
#      pre-smoothed groups (SUB/BASS ... TREBLE). Band 0 is ALWAYS
#      bass. Columns map to bands left to right.
#   3. Dynamic-range discipline: levels are shaped and scaled so
#      audio differences stay visible (never saturate to flat).
#   4. Idle-life: the grid breathes even in silence — a scene must
#      never be fully static.
#
# CONTROLS:
#   Q TONE     - MOODY / NORMAL / BRIGHT / BLAZE
#   W COLOR    - EMBER / OCEAN / NEON / VIOLET / GOLD
#   E EDGE     - FLUSH / THIN / GUTTER / OUTLINE
#   R RESPONSE - CHILL / NORMAL / HOT / WILD
#   T SKEW     - NONE / LEAN X / LEAN Y / TRAPEZOID
#   Y CAMERA   - STATIC / DRIFT / ORBIT / PULSE
#
# NOTE: user plugins live OUTSIDE the dazzle package, so imports must
# be absolute (dazzle.scenes.base), never relative (.base).
from dazzle.scenes.base import (Scene, COMMON_GLSL, INTERACT_UNIFORMS,
                               standard_opts, MODE, COLOR, BACKGROUND,
                               RESPONSIVENESS, contextual)

# ------------------------------------------------------------------
# NAMED CONSTANTS — tuning dials (no magic numbers in logic).
# ------------------------------------------------------------------
GRID = 9.0            # blocks across the minor axis
SKEW_AMT = 0.35       # trapezoid shear magnitude per skew unit
CAM_DRIFT_AMP = 0.15  # drift camera wander amplitude
CAM_ORBIT_AMP = 0.18  # orbit camera radius
CAM_ORBIT_HZ = 0.2    # orbit rate
CAM_PULSE_ZOOM = 0.25 # pulse camera zoom per beat
HUE_VAR = 0.12        # per-block hue variation span
HUE_ROW = 0.01        # hue drift per grid row
HUE_WAVE_SPAN = 0.06  # slow hue wave rolling across the grid

# Q TONE presets: brightness floor and audio gain per TONE setting
TONE_FLOOR = (0.05, 0.10, 0.16, 0.24)   # MOODY/NORMAL/BRIGHT/BLAZE
TONE_GAIN = (0.5, 0.8, 1.1, 1.5)

# E EDGE presets: block inset fraction + gutter line dimmer
EDGE_INSET = (0.0, 0.04, 0.12, 0.06)
EDGE_LINE_DIM = (0.0, 0.55, 0.18, 0.9)

# audio mixing: how the block level blends band / beat / rms
BAND_SHARE = 0.70     # share of level from the column's EQ band
BEAT_SHARE = 0.20     # share from the beat envelope
RMS_SHARE = 0.10      # share from overall loudness (grid swell)
BEAT_GATE = 0.35      # only blocks with rnd >= this pop on beats
POP_BEAT_POW = 1.5    # beat curve shaping
DRIVE_POW = 1.4       # band-level shaping (>1 = punchier contrast)

# size pop: blocks GROW with their level (fraction of cell size)
POP_SIZE_MAX = 0.16   # max growth at full level

# idle life: continuous breathing so the scene is never static
IDLE_BREATH_HZ = 0.9  # breathing rate per block (phase-offset)
IDLE_BREATH_AMP = 0.06  # brightness wobble at idle
IDLE_SIZE_AMP = 0.03  # size wobble at idle
IDLE_BAND_BOOST = 0.06  # brightness floor every block gets at idle

GLOW_MULT = 1.2       # scene glow multiplier
MAX_BRIGHT = 0.90     # mandatory clamp ceiling

OPTS = standard_opts(
    MODE("TONE", ["MOODY", "NORMAL", "BRIGHT", "BLAZE"],
         [0.0, 1.0, 2.0, 3.0]),
    color=COLOR(),
    background=BACKGROUND("EDGE", ["FLUSH", "THIN", "GUTTER", "OUTLINE"],
                          [0.0, 1.0, 2.0, 3.0]),
    responsiveness=RESPONSIVENESS(),
    extra4=contextual("SKEW", ["NONE", "LEAN X", "LEAN Y", "TRAPEZOID"],
                      [0.0, 1.0, 2.0, 3.0]),
    extra5=contextual("CAMERA", ["STATIC", "DRIFT", "ORBIT", "PULSE"],
                      [0.0, 1.0, 2.0, 3.0]),
)

# GLSL-side constants: Python tuning dials injected as #defines so the
# shader and Python share one source of truth (same pattern as the
# builtin scenes, e.g. laserrave.py).
_GLSL_DEFS = """
#define GRID           %.3f
#define SKEW_AMT       %.3f
#define CAM_DRIFT_AMP  %.3f
#define CAM_ORBIT_AMP  %.3f
#define CAM_ORBIT_HZ   %.3f
#define CAM_PULSE_ZOOM %.3f
#define HUE_VAR        %.3f
#define HUE_ROW        %.4f
#define HUE_WAVE_SPAN  %.3f
#define TONE0_FLOOR    %.3f
#define TONE1_FLOOR    %.3f
#define TONE2_FLOOR    %.3f
#define TONE3_FLOOR    %.3f
#define TONE0_GAIN     %.3f
#define TONE1_GAIN     %.3f
#define TONE2_GAIN     %.3f
#define TONE3_GAIN     %.3f
#define EDGE0_INSET    %.3f
#define EDGE1_INSET    %.3f
#define EDGE2_INSET    %.3f
#define EDGE3_INSET    %.3f
#define EDGE0_DIM      %.3f
#define EDGE1_DIM      %.3f
#define EDGE2_DIM      %.3f
#define EDGE3_DIM      %.3f
#define BAND_SHARE     %.3f
#define BEAT_SHARE     %.3f
#define RMS_SHARE      %.3f
#define BEAT_GATE      %.3f
#define POP_BEAT_POW   %.3f
#define DRIVE_POW      %.3f
#define POP_SIZE_MAX   %.3f
#define IDLE_BREATH_HZ %.3f
#define IDLE_BREATH_AMP %.3f
#define IDLE_SIZE_AMP  %.3f
#define IDLE_BAND_BOOST %.3f
#define GLOW_MULT      %.3f
#define MAX_BRIGHT     %.3f
""" % (GRID, SKEW_AMT, CAM_DRIFT_AMP, CAM_ORBIT_AMP, CAM_ORBIT_HZ,
       CAM_PULSE_ZOOM, HUE_VAR, HUE_ROW, HUE_WAVE_SPAN,
       TONE_FLOOR[0], TONE_FLOOR[1], TONE_FLOOR[2], TONE_FLOOR[3],
       TONE_GAIN[0], TONE_GAIN[1], TONE_GAIN[2], TONE_GAIN[3],
       EDGE_INSET[0], EDGE_INSET[1], EDGE_INSET[2], EDGE_INSET[3],
       EDGE_LINE_DIM[0], EDGE_LINE_DIM[1], EDGE_LINE_DIM[2],
       EDGE_LINE_DIM[3],
       BAND_SHARE, BEAT_SHARE, RMS_SHARE, BEAT_GATE, POP_BEAT_POW,
       DRIVE_POW, POP_SIZE_MAX,
       IDLE_BREATH_HZ, IDLE_BREATH_AMP, IDLE_SIZE_AMP,
       IDLE_BAND_BOOST, GLOW_MULT, MAX_BRIGHT)

FRAG_SRC = """
#version 330
""" + INTERACT_UNIFORMS + """
in  vec2 v_uv;
out vec4 frag;
""" + COMMON_GLSL + _GLSL_DEFS + """

// ------------------------------------------------------------
// THE FIVE-BAND EQ SYSTEM
//
// u_ch[5] carries the five smoothed frequency groups, low to high:
//   u_ch[0] = SUB/BASS   u_ch[1] = LOW-MID   u_ch[2] = MID
//   u_ch[3] = HIGH-MID   u_ch[4] = TREBLE
// Already normalized + smoothed — consume raw. This scene maps
// block COLUMN x to band (x mod 5). Dynamic indexing of a uniform
// array is illegal in GLSL, hence the ternary chain.
// ------------------------------------------------------------
float band_level(vec2 id) {
    int bi = int(mod(id.x, 5.0) + 0.5);
    return bi == 0 ? u_ch[0] : (bi == 1 ? u_ch[1]
         : (bi == 2 ? u_ch[2] : (bi == 3 ? u_ch[3] : u_ch[4])));
}

void main() {
    float t = u_time;
    vec2 uv = v_uv - 0.5;
    uv.x *= u_res.x / u_res.y;

    float glow = u_s[3] * GLOW_MULT;
    float cam = u_opt[5];

    // ---- Y CAMERA ----
    float zoom = 1.0;
    vec2 off = vec2(0.0);
    if (cam > 0.5 && cam < 1.5) {
        off = vec2(sin(t * 0.13), cos(t * 0.11)) * CAM_DRIFT_AMP;
    } else if (cam >= 1.5 && cam < 2.5) {
        off = vec2(cos(t * CAM_ORBIT_HZ), sin(t * CAM_ORBIT_HZ))
            * CAM_ORBIT_AMP;
    } else if (cam >= 2.5) {
        zoom = 1.0 + CAM_PULSE_ZOOM * pow(u_beat, POP_BEAT_POW);
    }
    vec2 p = uv * zoom + off;

    // ---- T SKEW (trapezoid shear) ----
    float sk = u_opt[4];
    if (sk > 0.5 && sk < 1.5) {
        p.x += p.y * SKEW_AMT;
    } else if (sk >= 1.5 && sk < 2.5) {
        p.y += p.x * SKEW_AMT;
    } else if (sk >= 2.5) {
        p.x += p.y * SKEW_AMT;
        p.y += p.x * SKEW_AMT * 0.6;
    }

    // ---- grid ----
    vec2 q = p * GRID;
    vec2 id = floor(q);
    vec2 f = fract(q);
    float rnd = hash21(id + u_seed);

    // ---- Q TONE ----
    float tone = u_opt[0];
    float ti = tone < 0.5 ? 0.0 : (tone < 1.5 ? 1.0
             : (tone < 2.5 ? 2.0 : 3.0));
    float floorB = ti < 0.5 ? TONE0_FLOOR : (ti < 1.5 ? TONE1_FLOOR
                 : (ti < 2.5 ? TONE2_FLOOR : TONE3_FLOOR));
    float gainB = ti < 0.5 ? TONE0_GAIN : (ti < 1.5 ? TONE1_GAIN
                : (ti < 2.5 ? TONE2_GAIN : TONE3_GAIN));

    // ---- W COLOR ----
    float pal = u_opt[1];
    float ph;
    float ps;
    if (pal < 0.5)       { ph = 0.02; ps = 0.90; }   // EMBER
    else if (pal < 1.5)  { ph = 0.55; ps = 0.80; }   // OCEAN
    else if (pal < 2.5)  { ph = 0.80; ps = 0.85; }   // NEON
    else if (pal < 3.5)  { ph = 0.72; ps = 0.70; }   // VIOLET
    else                 { ph = 0.11; ps = 0.85; }   // GOLD

    // ---- audio-driven block level ----
    // Dynamic-range discipline: the AGC parks group levels near
    // ~0.5, so raw level + a large floor saturates everything to
    // the same brightness (the "static wall" bug). Shaping the
    // band level through pow() expands contrast, the lower floors
    // leave headroom, and the mix keeps bass visible in the left
    // columns and hats in the right.
    float bandLvl = band_level(id);
    float drive = pow(bandLvl, DRIVE_POW);   // expand contrast
    float resp = u_opt[3];                   // R: 0.5 / 1.0 / 1.6 / 2.4
    float audio = BAND_SHARE * drive * (0.4 + 0.8 * rnd)
                + BEAT_SHARE * pow(u_beat, POP_BEAT_POW)
                  * step(BEAT_GATE, rnd)
                + RMS_SHARE * u_rms;

    // ---- idle life: the scene NEVER sits still ----
    // Phase-offset per-block breathing (brightness + size), always
    // running, plus a slow hue wave crossing the grid.
    float phase = rnd * 6.2831 + (id.x + id.y) * 0.7;
    float breathe = sin(t * IDLE_BREATH_HZ * 6.2831 + phase);
    float idle = IDLE_BAND_BOOST
               + IDLE_BREATH_AMP * breathe;

    float lvl = floorB + gainB * resp * max(audio, 0.0) + idle;
    lvl *= glow;

    // ---- block SIZE pops with level (growth, not just glow) ----
    // Size reacts stronger than brightness and reads at any tone.
    float pop = clamp(drive * resp * 0.5 + u_beat * 0.35 * resp
                      + IDLE_SIZE_AMP * breathe * 4.0, 0.0,
                      POP_SIZE_MAX + IDLE_SIZE_AMP);

    // ---- block color: palette + per-block hue variation ----
    float hueWave = sin(uv.x * 2.0 + uv.y * 1.5 + t * 0.25)
                  * HUE_WAVE_SPAN;
    float hue = fract(ph + u_s[1] * 0.2
                      + (rnd - 0.5) * HUE_VAR
                      + id.y * HUE_ROW
                      + hueWave);
    vec3 blockCol = hsv(hue, ps, clamp(lvl, 0.0, MAX_BRIGHT));

    // ---- E EDGE: block inset / grid lines ----
    float em = u_opt[2];
    float inset = em < 0.5 ? EDGE0_INSET : (em < 1.5 ? EDGE1_INSET
                : (em < 2.5 ? EDGE2_INSET : EDGE3_INSET));
    float lineDim = em < 0.5 ? EDGE0_DIM : (em < 1.5 ? EDGE1_DIM
                  : (em < 2.5 ? EDGE2_DIM : EDGE3_DIM));
    vec2 d = abs(f - 0.5);
    // block half-size shrinks with pop (block grows); clamp keeps
    // FLUSH mode from erasing the gaps entirely
    float bh = max(0.5 - inset - pop, 0.5 - inset - 0.5
                     * (0.5 - inset));
    float inBlock = step(max(d.x, d.y), bh);
    // gutter keeps a whisper of the block color so lines tint with
    // the palette; OUTLINE mode brightens the seams instead
    vec3 lineCol = hsv(hue, ps, clamp(lvl * lineDim, 0.0, MAX_BRIGHT));
    if (em >= 2.5) {
        lineCol = hsv(fract(hue + 0.5), ps * 0.5,
                      clamp(0.15 + u_rms * 0.5, 0.0, MAX_BRIGHT));
    }

    vec3 col = mix(lineCol, blockCol, inBlock);

    // soft shoulder against clipping, then the mandatory clamp
    col += col / (1.0 + max(max(col.r, col.g), col.b));
    frag = vec4(clamp(col, vec3(0.0), vec3(MAX_BRIGHT)), 1.0);
}
"""

class BlocksScene(Scene):
    scene_id = "blocks"
    display_name = "Blocks"
    default_params = (1.0, 0.55, 0.5, 1.1)
    OPTS = OPTS
    interactive = True
    FRAG_SRC = FRAG_SRC