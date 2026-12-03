# dazzle/scenes/colorbars.py
# COLOR BARS — an ode to the CRT test pattern: a modern vector-
# illustration take on the SMPTE color bars that gains analog grit
# (glitch, grain, static, chromatic tear) as the music moves it.
#
# CONTROLS:
#   Q SCREEN    — CLASSIC (full-frame SMPTE) / STRIP (classic +
#                 authentic bottom strip with mini spectrum) /
#                 TOGGLE (squares switch off/on over time) /
#                 MASONRY (brick grid of bars) / POWER (the TV keeps
#                 trying to shut off; audio fights it open; silence
#                 completes the classic collapse-to-a-dot) /
#                 ABSTRACT (fbm-warped flowing bars)
#   W RECOLOR   — action: VIBRANT / MONO / GRUNGE / RANDOM families,
#                 fresh seed re-roll per press
#   E INSET     — how far the bars inset, exposing the off-black
#                 background (which stays music-responsive)
#   R RESP      — responsiveness/juice: pulse-vs-wobble blend scaled
#                 here; square corners pulse outward, round corners
#                 wiggle in time with the music
#   T CORNER    — corner radius of the squares in 5 settings (also
#                 blends pulse -> wobble per R)
#   Y MOVE      — FIXED / SCANLINE (slow black sweep displaying the
#                 frequency bands as it travels down) / PAN-45
#                 (45-degree rotated grid panning, Dots-style) /
#                 STAGGER (occasional per-square hops, Dots-style)
#
# Band mapping: 5 audio bands rotate across the 7 columns on a
# 55-second cycle (ROT_CYCLE), so every square meets every frequency;
# in TOGGLE mode the unpaired squares are the ones that blink off.
from .base import Scene, COMMON_GLSL, INTERACT_UNIFORMS
from pyglet.window import key as K
import math
import random

# ------------------------------------------------------------------
# NAMED CONSTANTS — tuning dials (no magic numbers in logic).
# ------------------------------------------------------------------

# --- Q SCREEN indices ---
SCREEN_CLASSIC = 0.0        # full-frame SMPTE bars
SCREEN_STRIP   = 1.0        # SMPTE bars + authentic bottom strip
SCREEN_TOGGLE  = 2.0        # squares of bars switch off/on over time
SCREEN_MASONRY = 3.0        # brick/masonry grid of colored squares
SCREEN_POWER   = 4.0        # TV power-struggle shutdown vs. audio
SCREEN_ABSTRACT = 5.0       # warped flowing abstract bars

# --- Y MOVE indices ---
MOVE_FIXED   = 0.0
MOVE_SCAN    = 1.0          # black scanline sweep with band readout
MOVE_PAN45   = 2.0          # 45-deg grid, pans (Dots vocabulary)
MOVE_STAGGER = 3.0          # occasional square hops (Dots vocabulary)

# --- W RECOLOR families ---
FAM_VIBRANT = 0.0
FAM_MONO    = 1.0
FAM_GRUNGE  = 2.0
FAM_RANDOM  = 3.0

# --- E INSET: fraction of cell given to background per level ---
INSET_PRESETS = [0.0, 0.06, 0.12, 0.20, 0.30]

# --- T CORNER: corner radius as fraction of half-cell ---
CORNER_PRESETS = [0.0, 0.15, 0.35, 0.60, 0.90]

# --- R RESP: overall juice multiplier per level ---
RESP_PRESETS = [0.3, 0.7, 1.2, 1.8, 2.5]

# --- layout / band rotation ---
COLS        = 7.0           # SMPTE columns
BANDS       = 5.0           # audio bands available
ROT_CYCLE   = 55.0          # seconds for band assignments to cycle
ROT_STEPS   = 5.0           # rotations within the cycle (11 s each)
TOGGLE_ROWS = 5.0           # rows in TOGGLE mode
TOGGLE_PERIOD = 2.4         # seconds per toggle step
TOGGLE_ON_FRAC = 0.72       # fraction of squares on each step
MASONRY_ROWS  = 6.0         # rows in MASONRY mode

# --- motion (Dots-derived vocabulary) ---
SCROLL_SPEED   = 0.08       # PAN-45 pan speed (uv units / second)
SCROLL_REROLL  = 12.0       # seconds between pan-direction re-rolls
STAGGER_PERIOD = 1.6        # seconds per stagger step
STAGGER_PROB   = 0.18       # fraction of squares hopping per step
STAGGER_DIST   = 0.35       # hop distance (cell fractions)
SWEEP_SPEED    = 0.045      # scanline sweep cycles per second (down)
SWEEP_H        = 0.14       # scanline band height (uv units)

# --- pulse / wobble (R x T interplay) ---
PULSE_GAIN   = 0.18         # square-corner outward pulse per band level
PULSE_BEAT   = 0.25         # extra pulse from the beat envelope
WIGGLE_GAIN  = 0.030        # rounded-corner wiggle amplitude per band
WIGGLE_SPD_LO = 2.1         # low-band wiggle speed (smooth, rolling)
WIGGLE_SPD_HI = 9.0         # high-band wiggle speed (fast, intricate)
HALO_GAIN    = 0.55         # outward glow halo when pulsing hard
EDGE_SOFT    = 0.035        # rounded-rect edge softness

# --- color / CRT dressing ---
SMPTE_LUMEN = 0.75          # base brightness of classic bars
MONO_TONE_SAT = 0.65        # mono family saturation
GRUNGE_DIM  = 0.55          # grunge family brightness scale
GRUNGE_GRAY = 0.35          # grunge desaturation toward gray
RANDOM_SAT  = 0.85          # random family saturation
BG_BASE     = 0.030         # off-black background floor
BG_TINT_RMS = 0.55          # rms-driven background tint gain
BG_TINT_BEAT = 0.35         # beat-driven background tint gain
BRIGHT_GAIN = 0.45          # music brightness lift on the bars
GRAIN_AMT   = 0.16          # grain strength at bar fringes
GRAIN_HZ    = 14.0          # grain refresh rate
GLITCH_BEAT = 0.55          # beat envelope threshold for RGB split
AB_SPLIT    = 0.020         # chromatic aberration split width
HUE_DRIFT   = 0.010         # slow hue drift of tinted families

# --- power struggle (Q = POWER); envelope runs CPU-side ---
SHUT_DECAY_OPEN  = 0.55     # how fast audio pushes the TV open (per s)
SHUT_DECAY_CLOSE = 0.22     # how fast quiet passages sag it closed
SHUT_DRIVE_RMS   = 2.2      # rms contribution to "keep open" drive
SHUT_DRIVE_BEAT  = 0.9      # beat contribution to "keep open" drive
SHUT_MIN_DRIVE   = 0.06     # floor below which the TV completes shutdown
SHUT_LINE_AT     = 0.12     # openness below which the white line shows
SHUT_DOT_AT      = 0.03     # openness below which only the dot remains
SHUT_WHITE_GAIN  = 1.6      # white line/dot peak brightness

OPTS = [
    {"name": "SCREEN",
     "labels": ["CLASSIC", "STRIP", "TOGGLE", "MASONRY",
                "POWER", "ABSTRACT"],
     "values": [SCREEN_CLASSIC, SCREEN_STRIP, SCREEN_TOGGLE,
                SCREEN_MASONRY, SCREEN_POWER, SCREEN_ABSTRACT]},
    {"name": "RECOLOR", "labels": ["-"], "values": [0.0]},   # W action
    {"name": "INSET",
     "labels": ["FLUSH", "SLIM", " EVEN", " WIDE", "BORDER"],
     "values": [0.0, 1.0, 2.0, 3.0, 4.0]},
    {"name": "RESP",
     "labels": ["LAID", "GENTLE", "JUICY", "SNAPPY", "PUNCHY"],
     "values": [0.0, 1.0, 2.0, 3.0, 4.0]},
    {"name": "CORNER",
     "labels": ["SHARP", "SOFT", "ROUND", "PLUMP", "PIP"],
     "values": [0.0, 1.0, 2.0, 3.0, 4.0]},
    {"name": "MOVE",
     "labels": ["FIXED", "SCANLINE", "PAN-45", "STAGGER"],
     "values": [MOVE_FIXED, MOVE_SCAN, MOVE_PAN45, MOVE_STAGGER]},
]

# ACTIONS keys must be pyglet key SYMBOLS (ints), not name strings.
ACTIONS = {K.W: "action_recolor"}

_GLSL_DEFS = """
#define COLS           %.1f
#define BANDS          %.1f
#define ROT_CYCLE      %.1f
#define ROT_STEPS      %.1f
#define TOGGLE_ROWS    %.1f
#define TOGGLE_PERIOD  %.2f
#define TOGGLE_ON_FRAC %.2f
#define MASONRY_ROWS   %.1f
#define SCROLL_SPEED   %.3f
#define STAGGER_PERIOD %.2f
#define STAGGER_PROB   %.2f
#define STAGGER_DIST   %.2f
#define SWEEP_SPEED    %.3f
#define SWEEP_H        %.3f
#define PULSE_GAIN     %.3f
#define PULSE_BEAT     %.3f
#define WIGGLE_GAIN    %.3f
#define WIGGLE_SPD_LO  %.2f
#define WIGGLE_SPD_HI  %.2f
#define HALO_GAIN      %.2f
#define EDGE_SOFT      %.3f
#define SMPTE_LUMEN    %.2f
#define MONO_TONE_SAT  %.2f
#define GRUNGE_DIM     %.2f
#define GRUNGE_GRAY    %.2f
#define RANDOM_SAT     %.2f
#define BG_BASE        %.3f
#define BG_TINT_RMS    %.2f
#define BG_TINT_BEAT   %.2f
#define BRIGHT_GAIN    %.2f
#define GRAIN_AMT      %.2f
#define GRAIN_HZ       %.1f
#define GLITCH_BEAT    %.2f
#define AB_SPLIT       %.3f
#define HUE_DRIFT      %.4f
#define SHUT_LINE_AT   %.2f
#define SHUT_DOT_AT    %.3f
#define SHUT_WHITE_GAIN %.2f
""" % (COLS, BANDS, ROT_CYCLE, ROT_STEPS, TOGGLE_ROWS, TOGGLE_PERIOD,
       TOGGLE_ON_FRAC, MASONRY_ROWS, SCROLL_SPEED, STAGGER_PERIOD,
       STAGGER_PROB, STAGGER_DIST, SWEEP_SPEED, SWEEP_H, PULSE_GAIN,
       PULSE_BEAT, WIGGLE_GAIN, WIGGLE_SPD_LO, WIGGLE_SPD_HI,
       HALO_GAIN, EDGE_SOFT, SMPTE_LUMEN, MONO_TONE_SAT, GRUNGE_DIM,
       GRUNGE_GRAY, RANDOM_SAT, BG_BASE, BG_TINT_RMS, BG_TINT_BEAT,
       BRIGHT_GAIN, GRAIN_AMT, GRAIN_HZ, GLITCH_BEAT, AB_SPLIT,
       HUE_DRIFT, SHUT_LINE_AT, SHUT_DOT_AT, SHUT_WHITE_GAIN)

FRAG_SRC = """
#version 330
""" + INTERACT_UNIFORMS + """
uniform float u_screen;    // Q: 0 classic / 1 strip / 2 toggle
                           //    / 3 masonry / 4 power / 5 abstract
uniform float u_inset;     // E: background reveal fraction 0..0.30
uniform float u_resp;      // R: juice multiplier
uniform float u_corner;    // T: corner radius fraction 0..0.90
uniform float u_move;      // Y: 0 fixed / 1 scanline / 2 pan45
                           //    / 3 stagger
uniform float u_fam;       // W: 0 vibrant / 1 mono / 2 grunge
                           //    / 3 random
uniform float u_famSeed;   // W: random seed per recolor press
uniform float u_shut;      // power-struggle openness 0..1 (CPU)
uniform vec2  u_scrolldir; // PAN-45 direction (CPU-chosen unit vec)
in  vec2 v_uv;
out vec4 frag;
""" + COMMON_GLSL + _GLSL_DEFS + """

// ---- SMPTE base colors, columns 0..6 (white,yellow,cyan,green,
// magenta,red,blue) ----
vec3 cbSmpte(float i) {
    i = mod(floor(i + 0.5), 7.0);
    if (i < 0.5) return vec3(0.75);
    if (i < 1.5) return vec3(0.75, 0.75, 0.0);
    if (i < 2.5) return vec3(0.0, 0.75, 0.75);
    if (i < 3.5) return vec3(0.0, 0.75, 0.0);
    if (i < 4.5) return vec3(0.75, 0.0, 0.75);
    if (i < 5.5) return vec3(0.75, 0.0, 0.0);
    return vec3(0.0, 0.0, 0.75);
}

float cbLum(float i) {
    i = mod(floor(i + 0.5), 7.0);
    if (i < 0.5) return 0.85;
    if (i < 1.5) return 0.72;
    if (i < 2.5) return 0.68;
    if (i < 3.5) return 0.55;
    if (i < 4.5) return 0.52;
    if (i < 5.5) return 0.42;
    return 0.30;
}

// ---- palette per W family ----
vec3 cbPal(float idx) {
    if (u_fam < 0.5) {
        // VIBRANT: classic bars lifted a touch, hue-rolled softly
        vec3 base = cbSmpte(idx);
        float dr = HUE_DRIFT * u_time;
        return base * (1.0 + 0.15 * sin(dr + idx));
    } else if (u_fam < 1.5) {
        // MONO: one hue, luminance carries the bar identity
        float hue = fract(u_famSeed + u_time * HUE_DRIFT);
        return hsv(hue, MONO_TONE_SAT, 1.0) * cbLum(idx) / 0.75;
    } else if (u_fam < 2.5) {
        // GRUNGE: darkened, desaturated toward dirty gray
        vec3 g = vec3(cbLum(idx)) * GRUNGE_GRAY;
        return mix(cbSmpte(idx) * GRUNGE_DIM, g, GRUNGE_GRAY);
    }
    // RANDOM: fresh hue per bar from the recolor seed
    float h = hash11(idx * 17.31 + u_famSeed * 91.7);
    return hsv(fract(h + u_famSeed), RANDOM_SAT, 0.9);
}

// ---- column (bar identity) for pattern position q, per screen mode.
// Pattern space: q.x in [-0.5*aspect, 0.5*aspect], q.y in [-0.5,0.5].
// The 7 columns live in normalized x: cx = q.x/asp mapped to 0..COLS
// after mode-specific reshaping. Returns color index 0..6.
float cbIdx(vec2 q, float asp, float rotT) {
    float cx;
    if (u_screen < 0.5 || u_screen > 3.5 || u_screen > 4.5) {
        // CLASSIC / POWER / ABSTRACT: plain 7 columns
        cx = (q.x / asp + 0.5) * COLS;
    } else if (u_screen < 1.5) {
        // STRIP: columns above the strip; strip handled in main
        cx = (q.x / asp + 0.5) * COLS;
    } else if (u_screen < 2.5) {
        // TOGGLE: grid of squares, 7 across, TOGGLE_ROWS down
        vec2 cell = floor(vec2((q.x / asp + 0.5) * COLS,
                               (q.y + 0.5) * TOGGLE_ROWS));
        float stepN = floor(u_time / TOGGLE_PERIOD);
        float r = hash21(cell * 3.73 + stepN * 5.11 + u_famSeed);
        float on = step(r, TOGGLE_ON_FRAC);
        // off squares read as 'background', signalled by idx = -1
        cx = mix(-1.0, mod(cell.x, COLS), on);
    } else if (u_screen < 3.5) {
        // MASONRY: brick rows with varying widths, offset per row
        float row = floor((q.y + 0.5) * MASONRY_ROWS);
        float rowH = 1.0 / MASONRY_ROWS;
        float nb = 3.0 + floor(hash11(row * 7.77 + u_famSeed) * 4.0);
        float bw = 1.0 / nb;
        float xoff = 0.5 * bw * mod(row, 2.0);
        float brick = floor((q.x + xoff) / bw);
        cx = mod(brick + row * 3.0, COLS);
    }
    // band rotation: identity rotated across the 5 bands over the
    // 55 s cycle; idx 5/6 share neighbors (the 5/7 problem — the
    // unpaired squares are exactly those that blink in TOGGLE)
    if (cx >= 0.0) {
        float bi = mod(cx, BANDS);
        // deterministic per-column band pairing, rotated by rotT
        cx = mod(bi + rotT, COLS);
    }
    return cx;
}

void main() {
    float t = u_time;
    vec2 uv = v_uv - 0.5;
    uv.x *= u_res.x / u_res.y;
    float asp = u_res.x / u_res.y;
    vec2 p = uv;

    float c0 = u_ch[0] * u_amt[0];
    float c1 = u_ch[1] * u_amt[1];
    float c2 = u_ch[2] * u_amt[2];
    float c3 = u_ch[3] * u_amt[3];
    float c4 = u_ch[4] * u_amt[4];

    // band rotation step across the 55 s cycle
    float rotT = mod(floor(t / ROT_CYCLE * ROT_STEPS), ROT_STEPS);

    // ---- Y movement ----
    if (u_move > 1.5 && u_move < 2.5) {
        // PAN-45: rotate the whole pattern 45 degrees, then pan it
        float s45 = 0.70710678;
        p = mat2(s45, -s45, s45, s45) * p;
        p -= u_scrolldir * t * SCROLL_SPEED;
    }
    // STAGGER: occasional per-square hops (needs a stable cell frame)
    if (u_move > 2.5) {
        vec2 cellM = floor(vec2((p.x / asp + 0.5) * COLS,
                                (p.y + 0.5) * TOGGLE_ROWS));
        float stepN = floor(t / STAGGER_PERIOD);
        float phase = fract(t / STAGGER_PERIOD);
        float trig = step(1.0 - STAGGER_PROB,
                          hash21(cellM * 1.71 + stepN * 3.13));
        float hop = trig * sin(phase * 3.14159);
        float rn = hash21(cellM * 4.97 + stepN);
        vec2 hopDir = normalize(vec2(hash11(rn * 7.13) - 0.5,
                                     hash11(rn * 13.7) - 0.5) + 0.01);
        p += hopDir * hop * STAGGER_DIST
           * vec2(asp / COLS, 1.0 / TOGGLE_ROWS);
    }

    // ---- ABSTRACT: warp the pattern space with fbm flow ----
    if (u_screen > 4.5) {
        float w = fbm(vec3(p * 3.0, t * 0.25));
        p.x += (w - 0.5) * 0.35;
        p.y += (fbm(vec3(p * 2.4 + 9.1, t * 0.31)) - 0.5) * 0.22;
    }

    // ---- R x T interplay: square corners pulse outward, round
    // corners wiggle; blended by the corner radius ----
    float pulseAmt = u_resp * (1.0 - u_corner);
    float wigAmt   = u_resp * u_corner;
    // per-column band level (bass maps to the lowest column, per
    // invariant: bottom-left -> low frequency)
    float idxC = cbIdx(p, asp, rotT);
    float bi = mod(max(idxC, 0.0), BANDS);
    float fq;
    if (bi < 0.5)      fq = c0;
    else if (bi < 1.5) fq = c1;
    else if (bi < 2.5) fq = c2;
    else if (bi < 3.5) fq = c3;
    else               fq = c4;

    float pulse = 1.0 + pulseAmt * (fq * PULSE_GAIN * 5.0
                                    + u_beat * PULSE_BEAT);
    vec2 wig = vec2(
        sin(t * mix(WIGGLE_SPD_LO, WIGGLE_SPD_HI, bi / BANDS)
            + idxC * 1.7),
        cos(t * mix(WIGGLE_SPD_LO, WIGGLE_SPD_HI, bi / BANDS) * 1.31
            + idxC * 2.3)) * wigAmt * fq * WIGGLE_GAIN * 8.0;
    p += wig;

    // ---- background: off-black, music-responsive tint ----
    float hueA = fract(u_famSeed + t * HUE_DRIFT);
    vec3 bgTint = hsv(fract(hueA + 0.33), 0.85, 1.0);
    vec3 col = vec3(BG_BASE)
             + bgTint * (u_rms * BG_TINT_RMS
                         + u_beat * u_beat * BG_TINT_BEAT);

    // ---- pattern evaluation ----
    float glitch = step(GLITCH_BEAT, u_beat);
    float abOff = AB_SPLIT * glitch;
    // chromatic-split identities: only evaluated on glitch frames —
    float idxR = idxC;   // two extra cbIdx() calls were the dominant
    // per-pixel waste otherwise; guarded behind the glitch branch
    float idxB = idxC;
    if (glitch > 0.5) {
        idxR = cbIdx(p + vec2(abOff, 0.0), asp, rotT);
        idxB = cbIdx(p - vec2(abOff, 0.0), asp, rotT);
    }

    float shut = u_shut;
    float shutK = 1.0;
    float bright = 1.0 + BRIGHT_GAIN
                 * (fq * 2.0 + 0.5 * u_rms + 0.8 * u_beat);

    if (u_screen > 3.5 && u_screen < 4.5) {
        // POWER: squeeze the whole pattern vertically into the open
        // shutter; below SHUT_LINE_AT show the white collapse line,
        // below SHUT_DOT_AT only the phosphor dot remains.
        shutK = max(shut, 0.004);
        bright *= mix(1.0, 3.0, 1.0 - shut);
    }

    // local cell coordinates for the square mask
    vec2 cellPos;
    if (u_screen < 2.5 || u_screen > 3.5) {
        cellPos = vec2(fract((p.x / asp + 0.5) * COLS),
                       fract(p.y + 0.5));
    } else if (u_screen < 3.5) {
        // MASONRY: brick-local coords
        float row = floor((p.y + 0.5) * MASONRY_ROWS);
        float nb = 3.0 + floor(hash11(row * 7.77 + u_famSeed) * 4.0);
        float bw = 1.0 / nb;
        float xoff = 0.5 * bw * mod(row, 2.0);
        cellPos = vec2(fract((p.x + xoff) / bw),
                       fract((p.y + 0.5) * MASONRY_ROWS));
    }

    // TOGGLE: off squares contribute nothing
    float onMask = (abs(idxC + 1.0) < 0.5) ? 0.0 : 1.0;

    // rounded-rect mask with E inset; pulse scales the square outward
    float inset = u_inset;
    float rad = u_corner * (0.5 - inset) * 0.9;
    float lo = inset + 0.002;
    float hi = 1.0 - inset - 0.002;
    vec2 lc = (cellPos - 0.5) / pulse + 0.5;   // outward pulse
    vec2 cc = max(lo + rad - lc, lc - (hi - rad));
    float dd = max(cc.x, cc.y);
    float mask = smoothstep(0.0, EDGE_SOFT, -dd) * onMask;

    // ---- colors (with RGB split on big drops) ----
    float brightFq = fq;
    vec3 sqCol = cbPal(idxC);
    if (glitch > 0.5) {
        sqCol.r = cbPal(idxR).r;
        sqCol.b = cbPal(idxB).b;
    }
    sqCol *= bright;

    // alpha-composite the square over the background
    col = mix(col, sqCol, mask);

    // outward halo when pulsing hard (square corners, per R)
    float halo = (1.0 - mask)
               * exp(-abs(dd) * 6.0)
               * pulseAmt * (fq + u_beat) * HALO_GAIN;
    col += sqCol * halo;

    // ---- grain at the bar fringes ----
    float g = hash21(p * u_res * 0.5
                     + floor(t * GRAIN_HZ) * 17.0);
    float fringe = mask * (1.0 - mask) * 4.0;
    col += (g - 0.5) * GRAIN_AMT * fringe * (0.5 + u_rms);

    // ---- STRIP mode: authentic bottom strip with mini spectrum ----
    if (u_screen > 0.5 && u_screen < 1.5) {
        float stripTop = -0.5 + 0.24;   // strip occupies the bottom 24%
        if (p.y < stripTop) {
            float sy = (p.y - (-0.5)) / 0.24;          // 0..1 in strip
            // left: mini band bars (5 bands across 5/7 of width)
            float bx = (p.x / asp + 0.5) * (COLS / BANDS);
            float seg = floor(bx);
            float bsel = clamp(seg, 0.0, BANDS - 1.0);
            float bh;
            if (bsel < 0.5)      bh = c0;
            else if (bsel < 1.5) bh = c1;
            else if (bsel < 2.5) bh = c2;
            else if (bsel < 3.5) bh = c3;
            else                 bh = c4;
            float inBars = step(0.05, fract(bx)) * step(fract(bx), 0.95);
            float barUp = smoothstep(bh * 0.85, bh * 0.85 + 0.05, sy)
                        * inBars * step(0.12, sy);
            vec3 barCol = cbPal(bsel + rotT * 0.0) * (0.6 + bh * 2.0);
            // right: castellation / PLUGE-ish stepping blocks
            float plug = step(0.72, bx) * step(fract(bx * 9.0), 0.5)
                       * step(sy, 0.6);
            col = mix(col, vec3(0.02), 0.85);          // strip shadow
            col = mix(col, barCol, barUp * (1.0 - plug * 0.0));
            col = mix(col, cbPal(6.0) * 0.5, plug * 0.6);
        }
    }

    // ---- Y SCANLINE: black sweep descending, bands displayed on it ----
    if (u_move > 0.5 && u_move < 1.5) {
        float sweepY = 0.5 - fract(t * SWEEP_SPEED);  // moves downward
        float swD = abs(p.y - sweepY);
        float inSweep = smoothstep(SWEEP_H, SWEEP_H * 0.5, swD);
        col = mix(col, vec3(0.015), inSweep * 0.9);
        float seg = floor((p.x / asp + 0.5) * BANDS);
        float bsel = clamp(seg, 0.0, BANDS - 1.0);
        float bh2;
        if (bsel < 0.5)      bh2 = c0;
        else if (bsel < 1.5) bh2 = c1;
        else if (bsel < 2.5) bh2 = c2;
        else if (bsel < 3.5) bh2 = c3;
        else                 bh2 = c4;
        float onBand = step(abs(p.y - sweepY), SWEEP_H * 0.4 * bh2
                            + SWEEP_H * 0.08);
        col += cbPal(bsel + 0.0) * onBand * inSweep * (0.6 + bh2 * 2.0);
        col += vec3(0.9, 0.93, 1.0) * inSweep * smoothstep(0.004, 0.0,
                    abs(swD - SWEEP_H * 0.5)) * 0.4;
    }

    // ---- POWER collapse dressing: white line + phosphor dot ----
    if (u_screen > 3.5 && u_screen < 4.5) {
        // pattern is sampled vertically squeezed into the shutter band
        float py = p.y / shutK;
        float inShutter = step(abs(p.y), shutK);
        float idxS = cbIdx(vec2(p.x, py * 0.5), asp, rotT);
        vec3 shutCol = cbPal(idxS) * bright;
        col = mix(col * 0.15, shutCol, inShutter
                  * smoothstep(0.0, EDGE_SOFT,
                      1.0 - abs(fract(py + 0.5) - 0.5) * 2.0));
        if (shut < SHUT_LINE_AT) {
            // white horizontal line shrinking with openness
            float lw = mix(0.004, 0.02, shut / SHUT_LINE_AT);
            float lineM = smoothstep(lw, 0.0, abs(p.y))
                        * (1.0 - smoothstep(0.0, 0.4 * asp, abs(p.x)));
            col += vec3(1.0, 0.97, 0.9) * lineM * SHUT_WHITE_GAIN;
        }
        if (shut < SHUT_DOT_AT) {
            float dt = shut / SHUT_DOT_AT;             // 1 -> 0 fade
            float dotM = smoothstep(0.012, 0.0,
                                    length(p / max(dt, 0.05)));
            col += vec3(0.95, 0.97, 1.0) * dotM * dt * SHUT_WHITE_GAIN;
        }
    }

    // soft global shoulder: nothing clips to white boxes
    col = col / (1.0 + 0.38 * max(max(col.r, col.g), col.b));
    frag = vec4(clamp(col, vec3(0.0), vec3(0.90)), 1.0);
}
"""

class ColorBarsScene(Scene):
    scene_id = "colorbars"
    display_name = "Color Bars"
    default_params = (1.0, 0.55, 0.4, 1.0)
    OPTS = OPTS
    ACTIONS = ACTIONS
    interactive = True
    FRAG_SRC = FRAG_SRC

    def __init__(self):
        super().__init__()
        self.fam = FAM_VIBRANT
        self.fam_seed = random.random()
        self.scroll_dir = (1.0, 0.0)
        self._scroll_active = False
        self._scroll_timer = 0.0
        self.shut = 1.0            # power-struggle openness (1 = on)
        self._last_now = None

    # ---- action: cycle color families with a fresh seed per press ----
    def action_recolor(self, app):
        self.fam = (self.fam + 1.0) % 4.0
        self.fam_seed = random.random()

    def action_slot_label(self, slot):
        if slot == 1:
            names = ["VIBRANT", "MONO", "GRUNGE", "RANDOM"]
            return "RECOLOR: %s" % names[int(self.fam) % 4]
        return "-"

    def _roll_scroll_dir(self):
        ang = random.random() * 2.0 * math.pi
        self.scroll_dir = (math.cos(ang), math.sin(ang))

    def bind_uniforms(self, prog, app, vals, data, now):
        super().bind_uniforms(prog, app, vals, data, now)
        q = int(round(app.mode_value(0))) % 6
        self._set(prog, "u_screen", float(q))          # <-- was missing
        e = int(round(app.mode_value(2))) % 5
        self._set(prog, "u_inset", INSET_PRESETS[e])
        r = int(round(app.mode_value(3))) % 5
        self._set(prog, "u_resp", RESP_PRESETS[r])
        ti = int(round(app.mode_value(4))) % 5
        self._set(prog, "u_corner", CORNER_PRESETS[ti])
        self._set(prog, "u_fam", self.fam)
        self._set(prog, "u_famSeed", self.fam_seed)

        # Y movement bookkeeping (Dots vocabulary)
        mv = app.mode_value(5)
        self._set(prog, "u_move", float(mv))           # <-- was missing
        if mv > 0.5 and mv < 1.5:
            # SCANLINE: sweep is driven by u_time in-shader; nothing
            # to track CPU-side except keeping pan bookkeeping off
            self._scroll_active = False
        elif mv > 1.5 and mv < 2.5:
            if not self._scroll_active:
                self._scroll_active = True
                self._scroll_timer = 0.0
                self._roll_scroll_dir()
            dt_scroll = (now - self._last_now) if self._last_now \
                        else 0.016
            self._scroll_timer += dt_scroll
            if self._scroll_timer >= SCROLL_REROLL:
                self._scroll_timer = 0.0
                self._roll_scroll_dir()
        else:
            self._scroll_active = False
        self._set(prog, "u_scrolldir", self.scroll_dir)

        # ---- power-struggle envelope: audio holds the TV open,
        # quiet passages sag it closed, silence completes shutdown ----
        rms = float(data.get("rms", 0.0))
        beat = float(data.get("beat", 0.0))
        dt = now - self._last_now if self._last_now else 0.016
        self._last_now = now
        drive = min(1.0, rms * SHUT_DRIVE_RMS + beat * SHUT_DRIVE_BEAT)
        if drive > SHUT_MIN_DRIVE:
            target = max(drive, self.shut)
            self.shut += (target - self.shut) * min(1.0,
                                                    SHUT_DECAY_OPEN * dt)
        else:
            self.shut -= SHUT_DECAY_CLOSE * dt
        self.shut = max(0.0, min(1.0, self.shut))
        self._set(prog, "u_shut", self.shut)
