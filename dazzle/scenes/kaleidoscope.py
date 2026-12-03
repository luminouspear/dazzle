# dazzle/scenes/kaleidoscope.py
# KALEIDOSCOPE — feedback-buffer system, mode-driven rewrite.
#
# CONTROLS (each change is STARK by design):
#   Q SEGMENTS  — PLAIN / 4-WEDGE / 6-WEDGE / 8-WEDGE / MONO / BLOOM /
#                 STARBURST. Each mode also flips zoom + rotation
#                 direction + palette warmth so the switch is
#                 unmistakable.
#   W RECOLOR   — action: solid <-> gradient scheme AND full hue
#                 reshuffle, with a white flash pop on press.
#   E MOTION    — spin speed, pull strength AND zoom per preset.
#   R PAINT MIX — part families; each mix also re-weights which
#                 bands dominate (audibly different driver).
#   T RESPONSE  — band sensitivity 0.4x..3.5x + beat-driven hue whip.
#   Y FEEL      — trail decay 0.80..0.99 + strong beat flash punch.
#
# ANTI-BLOWOUT: RESPONSE x PAINT-MIX gains are capped so PSYCH +
# CORE+RINGS cannot stack to ~7.7x and pin every band at max; band
# levels are soft-saturated so a pinned band paints ~1.26-equivalent
# instead of flooding; aggregate paint is divided by active part
# count so 16 overlapping parts cannot stack.
#
# NEVER-BLANK GUARANTEE: every band carries a small AMBIENT_FLOOR so
# parts always paint, even when the audio tap delivers flat zeros.
# Silence renders a slow dim kaleidoscope, never a bare background.
#
# TRACE: every mode change / action prints one TRACE line (temporary
# diagnostic — set TRACE_MODES = False once verified).
import math
import random

import numpy as np
import pyglet
from pyglet.window import key as K

from ..constants import MAX_PARTS
from .base import Scene, COMMON_GLSL

TRACE_MODES = False         # diagnostic: prints mode/action changes

PART_TYPE_INDEX = {n: i for i, n in enumerate(
    ["core", "ring", "spiral", "streaks", "plasma", "sparks",
     "petals", "shell"])}

# ------------------------------------------------------------------
# NAMED CONSTANTS — all tuning dials (no magic numbers in logic).
# ------------------------------------------------------------------

# --- Q SEGMENTS: (kaleido wedges, zoom, spin direction, warmth) ---
# warmth shifts the whole palette hue base so Q also changes color.
SEG_MONO_SENTINEL = -1.0
SEG_PRESETS = [
    # name        wedges          zoom  dir   warmth
    # NOTE: STARBURST first — it is the launch default (slot 0, Q).
    ("STARBURST", 3.0,            1.40, -1.0, 0.90),
    ("PLAIN",     0.0,            1.10, +1.0, 0.00),
    ("4-WEDGE",   4.0,            0.90, -1.0, 0.33),
    ("6-WEDGE",   6.0,            1.25, +1.0, 0.55),
    ("8-WEDGE",   8.0,            0.80, -1.0, 0.78),
    ("MONO",      SEG_MONO_SENTINEL, 1.00, +1.0, 0.00),
    ("BLOOM",     12.0,           0.70, +1.0, 0.62),
]
SEG_MONO_WEDGES = 6.0       # wedge count used by the MONO look

# --- W RECOLOR ---
SCHEME_SOLID = 0.0
SCHEME_GRADIENT = 1.0
RECOLOR_HUE_GAP = 0.15      # minimum hue distance from previous roll
RECOLOR_FLASH = 0.35        # white flash pop on each W press (seconds)
HUE_ROLL_RANGE = 0.33       # re-roll picks hue within this arc of old

# --- E MOTION: (spin turns/sec, pull, zoom) ---
MOTION_PRESETS = [
    (0.06, 0.05, 0.85),     # GENTLE  (slow, wide)
    (0.22, 0.15, 1.05),     # FLOW
    (0.50, 0.30, 1.30),     # SWIRL   (fast, pulled in)
    (1.00, 0.50, 0.70),     # MAELSTROM (violent, punched out)
]
MOTION_AUDIO_SPIN = 0.60    # extra spin fraction from mid band

# --- R PAINT MIX: (families, band emphasis multiplier per band) ---
MIX_FAMILIES = {
    0: ((0, 1, 2, 3), (1.0, 1.0, 1.0, 1.0, 1.0)),   # FULL SPECTRUM
    1: ((0,),         (2.2, 0.5, 0.4, 0.4, 0.4)),   # CORE+RINGS (bass-led)
    2: ((1,),         (0.4, 1.6, 2.0, 0.6, 0.5)),   # SPIRAL STORM (mids)
    3: ((2, 3),       (0.3, 0.4, 0.6, 1.8, 2.4)),   # FIELDS+PETALS (treble)
}

# --- T RESPONSE: (sensitivity, beat hue-whip strength) ---
RESPONSE_PRESETS = [
    (0.4, 0.0),             # CALM
    (1.2, 0.10),            # ALIVE
    (2.2, 0.25),            # HOT
    (3.5, 0.50),            # PSYCH
]

# --- Y FEEL: (decay, beat flash) ---
FEEL_PRESETS = [
    (0.80, 0.35),           # CRISP  (short trails, hard punches)
    (0.90, 0.50),           # BALANCED
    (0.96, 0.65),           # LUSH
    (0.99, 0.80),           # DREAMY (endless trails, big blooms)
]

# --- part recipe: (type, family, band, P.x, P.y, gain) ---
# band 0 (bass) = innermost parts; bass -> center invariant.
PART_RECIPE = [
    ("core",    0, 0, 0.55, 2.2, 1.00),
    ("core",    0, 0, 0.90, 2.8, 0.70),
    ("ring",    0, 0, 0.22, 0.035, 0.90),
    ("ring",    0, 1, 0.34, 0.030, 0.80),
    ("ring",    0, 2, 0.47, 0.026, 0.75),
    ("shell",   3, 0, 0.16, 0.020, 0.80),
    ("shell",   3, 1, 0.40, 0.022, 0.70),
    ("spiral",  1, 1, 6.0, 1.5, 0.85),
    ("spiral",  1, 2, 9.0, 2.0, 0.75),
    ("spiral",  1, 3, 14.0, 2.6, 0.65),
    ("streaks", 1, 3, 5.0, 1.8, 0.80),
    ("streaks", 1, 4, 8.0, 2.4, 0.70),
    ("plasma",  2, 2, 4.5, 0.8, 0.85),
    ("plasma",  2, 3, 6.5, 1.2, 0.75),
    ("sparks",  2, 4, 0.35, 0.60, 0.90),
    ("sparks",  2, 4, 0.55, 0.45, 0.70),
]

# --- rendering constants (injected into GLSL as #defines) ---
# DIMMING PASS: the kaleidoscope washed out to white too easily.
# PAINT_LIFT cuts incoming paint, FB_CAP cuts the trail ceiling,
# SAT_MIX keeps less oversaturation, TONE_SHOULDER rolls highlights
# off harder. Raise PAINT_LIFT/FB_CAP if it ever feels TOO dark.
PAINT_LIFT = 1.7        # was 1.9, then 1.1 (too dim) — mid-road
PAINT_SAT = 0.60        # was 0.45 — stronger compression per unit paint
FB_CAP = 0.80           # hue-preserving ceiling: scale-down, not min()
HAZE_FLOOR = 0.022      # per-frame floor subtraction: residue dies to
                        # black instead of parking as milky gray
CENTER_GLOW = 0.12
SAT_MIX = 1.05          # was 0.90 — chroma-preserving tonemap lets us
                        # afford more saturation
FLASH_SCALE = 0.8
TONE_SHOULDER = 0.65
BAND_POP_SCALE = 0.8    # was 1.2 — less radius-driven flood
GAIN_CAP = 2.5          # FIX: max effective sens x mixw product
PAINT_COUNT_DIV = 0.35  # FIX: paint divider strength per extra part
AMBIENT_FLOOR = 0.25    # never-blank: minimum raw band level per band


OPTS = [
    {"name": "SEGMENTS",
     "labels": [p[0] for p in SEG_PRESETS],
     "values": [float(i) for i in range(len(SEG_PRESETS))]},  # slot 0 (Q)
    {"name": "-", "labels": ["-"], "values": [0.0]},       # slot 1 (W action)
    {"name": "MOTION",
     "labels": ["GENTLE", "FLOW", "SWIRL", "MAELSTROM"],
     "values": [0.0, 1.0, 2.0, 3.0]},                      # slot 2 (E)
    {"name": "PAINT MIX",
     "labels": ["FULL SPECTRUM", "CORE+RINGS", "SPIRAL STORM",
                "FIELDS+PETALS"],
     "values": [0.0, 1.0, 2.0, 3.0]},                      # slot 3 (R)
    {"name": "RESPONSE",
     "labels": ["CALM", "ALIVE", "HOT", "PSYCH"],
     "values": [0.0, 1.0, 2.0, 3.0]},                      # slot 4 (T)
    {"name": "FEEL",
     "labels": ["CRISP", "BALANCED", "LUSH", "DREAMY"],
     "values": [0.0, 1.0, 2.0, 3.0]},                      # slot 5 (Y)
]

ACTIONS = {K.W: "action_recolor"}

_GLSL_DEFS = """
#define PAINT_LIFT    %.2f
#define PAINT_SAT     %.2f
#define FB_CAP        %.2f
#define HAZE_FLOOR    %.3f
#define CENTER_GLOW   %.2f
#define SAT_MIX       %.2f
#define FLASH_SCALE   %.2f
#define TONE_SHOULDER %.2f
#define BAND_POP      %.2f
#define PAINT_COUNT_DIV %.2f
#define AMBIENT_FLOOR %.2f
""" % (PAINT_LIFT, PAINT_SAT, FB_CAP, HAZE_FLOOR, CENTER_GLOW,
       SAT_MIX, FLASH_SCALE, TONE_SHOULDER, BAND_POP_SCALE,
       PAINT_COUNT_DIV, AMBIENT_FLOOR)
FRAG_SRC = """
#version 330
#define MAXP 16
""" + _GLSL_DEFS + """
uniform sampler2D u_prev;
uniform vec2  u_res;
uniform float u_time;
uniform float u_decay;
uniform float u_beat_flash;
uniform float u_whiteflash;   // W-press white pop (decays on CPU)
uniform float u_rms;
uniform float u_beat;
uniform float u_zoom;
uniform float u_spin;
uniform float u_pull;
uniform float u_whip;         // beat hue-whip strength (T)
uniform float u_scheme;       // 0 solid / 1 gradient (W)
uniform float u_mono;
uniform float u_warmth;       // palette base rotation (Q)
uniform float u_kaleido;
uniform float u_seed;
uniform float u_ch[5];
uniform float u_amt[5];
uniform float u_gain[5];      // T x R: capped per-band effective gain
uniform float u_alive;        // smoothed audio activity 0..1 (silence dimming)
uniform int   u_np;
uniform int   u_pt[16];
uniform int   u_pb[16];
uniform float u_ph[16];
uniform vec4  u_pp[16];
in  vec2 v_uv;
out vec4 frag;
""" + COMMON_GLSL + """

float pkSchemeHue(float baseHue, float lr, float la) {
    // W scheme: SOLID = shared baseHue, GRADIENT = hue varies with
    // radius + angle (blended by u_scheme)
    float g = fract(baseHue + lr * 0.9 + la * 0.25);
    return fract(mix(baseHue, g, u_scheme));
}

vec3 kaleidoscopeColor(float t) {
    vec2 uv = v_uv;
    vec2 lc = uv - 0.5;
    lc.x *= u_res.x / u_res.y;
    float lr = length(lc);
    float la = atan(lc.y, lc.x);

    float ambientSpin = t * 0.05;

    float petalMask = 1.0;
    if (u_kaleido >= 2.0) {
        float seg = 6.2831853 / u_kaleido;
        la += ambientSpin;
        la = mod(la + u_spin * t, seg);
        la = abs(la - seg * 0.5);
        float clusterPos = (la / seg) * 2.0;
        float drift = sin(t * 0.21 + u_seed * 0.01) * 0.5
                    + u_ch[3] * u_amt[3] * 0.3;
        petalMask = pow(0.5 + 0.5 * sin(clusterPos * 6.2831853
                                       + drift * 6.2831853
                                       + lr * 9.0), 2.0);
        petalMask *= 0.35 + 0.65 * (0.5 + 0.5 * sin(lr * 14.0 - t * 0.4));
    } else {
        la += ambientSpin + u_spin * t
            + u_ch[2] * u_amt[2] * 0.4 * sin(t * 1.7);
        lr *= (1.0 - u_pull * (0.5 + u_ch[0] * u_amt[0]));
    }
    lr *= u_zoom;

    vec2 wc = vec2(cos(la), sin(la)) * lr;
    wc.x /= u_res.x / u_res.y;
    vec2 prev_uv = wc + 0.5;
    vec3 prev = texture(u_prev, clamp(prev_uv, vec2(0.002),
                                      vec2(0.998))).rgb;
    prev = prev * prev;

    // band levels: per-band CAPPED effective gain (T x R). The
    // product is limited on the CPU, so PSYCH + CORE+RINGS cannot
    // stack to ~7.7x and pin every band at the ceiling.
    // The raw level then passes through a soft saturator — small
    // levels pass linearly; a level pinned at the 2.0 clamp paints
    // as ~1.26-equivalent instead of a full flood.
    // AMBIENT_FLOOR: the raw level can never fall below a small
    // always-on minimum, so parts always paint even on silence.
    float band[5];
    for (int b = 0; b < 5; b++) {
        float raw = clamp(u_ch[b] * u_amt[b] * u_gain[b], 0.0, 2.0);
        // silence dimming: the ambient floor breathes down with
        // u_alive but keeps SILENCE_DIM fraction of itself, so the
        // idle scene never goes fully dark.
        float floorLive = AMBIENT_FLOOR
            * (0.45 + 0.55 * clamp(u_alive, 0.0, 1.0));
        raw = max(raw, floorLive);
        band[b] = 2.0 * (1.0 - exp(-raw));
    }

    // count active parts so aggregate paint can be divided by
    // participation — 16 overlapping parts cannot stack 16x.
    float nActive = 0.0;

    vec3 paint = vec3(0.0);
    for (int i = 0; i < MAXP; i++) {
        if (i >= u_np) break;
        float ch = band[u_pb[i]];
        if (ch <= 0.0001) continue;
        nActive += 1.0;
        // hue: W scheme + Q warmth + T beat-whip on the bass
        float hue = pkSchemeHue(fract(u_ph[i] + u_warmth
                                      + u_whip * u_beat), lr, la);
        if (u_mono > 0.5) hue = 0.0;
        vec4 P = u_pp[i];
        float ds = hash11(float(i) * 12.9 + u_seed);
        vec3 add = vec3(0.0);
        float lr2 = lr;
        float pm = (u_kaleido >= 2.0) ? petalMask : 1.0;
        // BAND POP: the owning band's live level physically expands
        // this part's radius — instant, visible per-band response
        float pop = 1.0 + ch * BAND_POP;

        if (u_pt[i] == 0) {
            add = hsv(hue, 1.0, exp(-lr2 * P.x / pop)
                      * P.y * ch * 0.8);
        } else if (u_pt[i] == 1) {
            float g = exp(-abs(lr2 - P.x * pop * (0.6 + 0.4 * ch))
                          / max(P.y, 0.004));
            add = hsv(hue, 1.0, g * P.w * ch * 0.9);
        } else if (u_pt[i] == 2) {
            float wind = sin(t * (0.15 + 0.25 * ds) + ds * 6.28) * 0.6;
            float s = sin(la * P.x + lr2 * P.y - t * (1.0 + ch) + wind);
            add = hsv(hue, 1.0, pow(max(s, 0.0), 2.0)
                      * exp(-lr2 * 2.5) * P.w * ch * 1.0 * pm);
        } else if (u_pt[i] == 3) {
            float s = pow(max(sin(la * P.x), 0.0), P.y) * exp(-lr2 * 2.0)
                    * P.w * ch;
            add = hsv(hue, 1.0, s * 0.9 * pm);
        } else if (u_pt[i] == 4) {
            // ---- DRIFT PARTICLES: two parallax layers of smoothly
            // moving hashed points. Each grid cell owns one particle
            // at a hashed offset; cells slide slowly, so particles
            // wander instead of blinking. Audio pop widens them.
            vec2 asp = vec2(u_res.x / u_res.y, 1.0);
            float vshape = 0.0;
            for (int L = 0; L < 2; L++) {
                float fl = float(L);                    // 0, 1
                float scale = mix(22.0, 9.0, fl);       // cells across
                float speed = mix(0.02, 0.05, fl);      // drift speed
                vec2 drift = vec2(
                    sin(t * speed * (1.3 + 0.7 * ds) + ds * 6.28),
                    cos(t * speed * (0.9 + 0.6 * ds) + ds * 4.0))
                    * 0.35;
                vec2 g = (uv + drift) * scale * asp;
                vec2 cell = floor(g);
                vec2 offs = vec2(hash11(cell.x * 127.1
                                        + cell.y * 311.7 + u_seed),
                                 hash11(cell.x * 269.5
                                        + cell.y * 183.3 + u_seed));
                // wrap the offset drift so particles stay in-cell
                vec2 ctr = cell + 0.15 + 0.7 * offs + drift * scale;
                float d = length((g - ctr) / asp);
                float twinkle = 0.6 + 0.4
                    * sin(t * (0.6 + ds) + offs.x * 6.28);
                vshape += exp(-d * d * mix(18.0, 9.0, fl))
                        * twinkle * mix(0.6, 1.0, fl);
            }
            add = hsv(hue, 0.7, vshape * P.w * ch * 0.9 * pm);
        } else if (u_pt[i] == 5) {
            // ---- SPARKS: same particle principle, tiny + fast,
            // audio-reactive pop, no cell quantization flicker
            vec2 asp = vec2(u_res.x / u_res.y, 1.0);
            float vshape = 0.0;
            for (int L = 0; L < 2; L++) {
                float fl = float(L);
                float scale = mix(34.0, 18.0, fl);
                vec2 drift = vec2(
                    sin(t * (0.10 + 0.25 * ds) + ds * 6.28),
                    cos(t * (0.12 + 0.20 * ds) + ds * 4.0)) * 0.5;
                vec2 g = (uv + drift) * scale * asp;
                vec2 cell = floor(g);
                vec2 offs = vec2(hash11(cell.x * 451.7
                                        + cell.y * 217.9 + u_seed),
                                 hash11(cell.x * 133.3
                                        + cell.y * 389.1 + u_seed));
                vec2 ctr = cell + 0.2 + 0.6 * offs;
                float d = length(g - ctr);
                float spark = step(1.0 - (0.15 + 0.35 * ch), offs.y);
                vshape += spark * exp(-d * d * 30.0)
                        * (0.5 + 0.5 * sin(t * 3.0 + offs.x * 6.28));
            }
            add = hsv(hue, 0.85, vshape * (1.0 - P.x * 0.5)
                      * P.y * ch * 1.1);
        } else if (u_pt[i] == 6) {
            float s = pow(abs(sin(la * P.x * 0.5)), 1.0 / max(P.y, 0.1));
            float g = s * exp(-abs(lr2 - (0.18 + 0.25 * ch) * pop) * 6.0);
            add = hsv(hue, 1.0, g * P.w * ch * 0.9 * pm);
        } else {
            float g = exp(-abs(lr2 - P.x * pop) / max(P.y, 0.004));
            add = hsv(hue, 1.0, g * P.w * ch * 0.9 * pm);
        }
        paint += add;
    }
    paint += vec3(exp(-length(uv - 0.5) * 6.0) * u_rms * CENTER_GLOW);

    // divide paint by participation so many overlapping parts cannot
    // stack — a lone part paints at full strength, N parts converge
    // toward a shared headroom.
    paint /= max(1.0, nActive * PAINT_COUNT_DIV);

    // soft-limit aggregate paint: many overlapping parts can never
    // push the frame onto the tonemapper plateau — variation survives
    float pl = max(max(paint.r, paint.g), paint.b);
    paint *= pl / (1.0 + pl) / max(pl, 1e-4);
    paint *= PAINT_LIFT;
    paint = paint / (1.0 + PAINT_SAT * paint);

    // feedback with a HUE-PRESERVING ceiling. Scaling all channels by
    // the same factor keeps color ratios intact: hot pixels stay
    // colored, never wash to gray.
    vec3 acc = prev * u_decay + paint;
    vec3 col = acc;
    float accMax = max(max(acc.r, acc.g), acc.b);
    if (accMax > FB_CAP) {
        col *= FB_CAP / accMax;
    }
    // HAZE_FLOOR: every frame, unlit pixels shed a fixed slice of
    // residue so old trails decay to BLACK, not to a milky plateau
    float paintMax = max(max(paint.r, paint.g), paint.b);
    col = max(col - HAZE_FLOOR * (1.0 - paintMax), vec3(0.0));

    if (u_mono > 0.5) {
        float lum = dot(col, vec3(0.299, 0.587, 0.114));
        col = vec3(lum) * vec3(0.96, 1.0, 1.05);
    } else {
        float lum = dot(col, vec3(0.299, 0.587, 0.114));
        col = clamp(mix(vec3(lum), col, SAT_MIX), 0.0, 0.92);
    }

    return col;
}

void main() {
    vec3 col = kaleidoscopeColor(u_time);
    col += col * u_beat_flash * u_beat * FLASH_SCALE * (1.0 - col);
    col += vec3(u_whiteflash);
    // CHROMA-PRESERVING shoulder: scaling by a single scalar computed
    // from the max component rolls off brightness while keeping the
    // color ratios — bright stays saturated, never milky.
    float outMax = max(max(col.r, col.g), col.b);
    col = col / (1.0 + outMax * TONE_SHOULDER);
    frag = vec4(clamp(col, vec3(0.0), vec3(0.92)), 1.0);
}
"""

class KaleidoscopeScene(Scene):
    scene_id = "kaleidoscope"
    display_name = "Kaleidoscope"
    default_params = (1.0, 0.0, 0.5, 1.0)
    needs_feedback = True
    OPTS = OPTS
    ACTIONS = ACTIONS
    interactive = True
    FRAG_SRC = FRAG_SRC

    def __init__(self):
        super().__init__()
        self.seed = 1234.0
        rng = random.Random(self.seed)
        self.parts = []
        prev_hue = -1.0
        for (typ, fam, band, px, py, pw) in PART_RECIPE:
            hue = rng.random()
            while abs(hue - prev_hue) < RECOLOR_HUE_GAP:
                hue = rng.random()
            prev_hue = hue
            self.parts.append({
                "type": typ, "family": fam, "band": band,
                "hue": hue, "p": (px, py, 0.0, pw)})
        self.scheme = SCHEME_SOLID
        self.white_flash = 0.0
        self._last_modes = None
        self.alive = 0.0            # smoothed audio activity 0..1 (silence dimming)

    # silence behaviour: smooth a 0..1 "alive" factor from the audio
    # band values. On silence the scene dims toward an ambient floor
    # and the spin slows — breathing down to a gentle idle pulse,
    # never going fully dark.
    SILENCE_DIM_FLOOR = 0.35   # fraction of ambient floor kept at zero-alive
    SILENCE_SPIN_FLOOR = 0.30  # fraction of spin speed kept at zero-alive
    def update_cpu(self, app, vals, dt, now):
        try:
            target = min(1.0, max(vals) * 4.0)
        except Exception:
            target = 0.0
        self.alive += (target - self.alive) * min(1.0, dt * 2.0)

    def _trace(self, msg):
        if TRACE_MODES:
            print("TRACE parts: %s" % msg, flush=True)

    # ---- W action: scheme flip + hue reshuffle + white pop ----
    def action_recolor(self, app):
        self.scheme = (SCHEME_GRADIENT if self.scheme == SCHEME_SOLID
                       else SCHEME_SOLID)
        rng = random.Random(random.random())
        prev = -1.0
        for part in self.parts:
            h = rng.random()
            while abs(h - prev) < RECOLOR_HUE_GAP:
                h = rng.random()
            prev = h
            part["hue"] = h
        self.white_flash = RECOLOR_FLASH
        self._trace("W recolor -> scheme=%s, hues re-rolled"
                    % ("GRADIENT" if self.scheme == SCHEME_GRADIENT
                       else "SOLID"))

    def _active_parts(self, mix_mode):
        fams = MIX_FAMILIES.get(int(mix_mode), MIX_FAMILIES[0])[0]
        return [p for p in self.parts if p["family"] in fams]

    def _mix_weights(self, mix_mode):
        return MIX_FAMILIES.get(int(mix_mode),
                                MIX_FAMILIES[0])[1]

    def bind_uniforms(self, prog, app, vals, data, now):
        super().bind_uniforms(prog, app, vals, data, now)
        app.ping.color_attachments[0].use(0)
        self._set(prog, "u_prev", 0)

        # ---- TRACE: report every mode-slot change ----
        modes = tuple(round(app.mode_value(i), 3) for i in (0, 2, 3, 4, 5))
        if modes != self._last_modes:
            if self._last_modes is not None:
                self._trace("modes Q=%s E=%s R=%s T=%s Y=%s" % modes)
            self._last_modes = modes

        # Everything below is guarded: a malformed mode value or a
        # failed uniform upload must degrade loudly in the console,
        # never kill the frame (the paint-loop wrapper suppresses
        # tracebacks, so silent death is not an option here).
        try:
            # Q SEGMENTS: wedges + zoom + spin direction + warmth
            qi = int(round(app.mode_value(0))) % len(SEG_PRESETS)
            name, wedges, zoom, sdir, warmth = SEG_PRESETS[qi]
            if wedges == SEG_MONO_SENTINEL:
                self._set(prog, "u_kaleido", SEG_MONO_WEDGES)
                self._set(prog, "u_mono", 1.0)
            else:
                self._set(prog, "u_kaleido", wedges)
                self._set(prog, "u_mono", 0.0)
            self._set(prog, "u_warmth", warmth)

            # E MOTION: spin (direction-flipped by Q, slowed by silence)
            em = int(round(app.mode_value(2))) % len(MOTION_PRESETS)
            spin, pull, ezoom = MOTION_PRESETS[em]
            spin_scale = self.SILENCE_SPIN_FLOOR \
                + (1.0 - self.SILENCE_SPIN_FLOOR) * self.alive
            spin_live = sdir * spin * spin_scale \
                * (1.0 + MOTION_AUDIO_SPIN * data["groups"][2])
            self._set(prog, "u_spin", spin_live)
            self._set(prog, "u_pull", pull)
            self._set(prog, "u_zoom", zoom * ezoom)

            # R PAINT MIX + T RESPONSE -> per-band CAPPED gain.
            # The sens x mixw PRODUCT is limited on the CPU: the
            # loudest pair (PSYCH 3.5 x CORE+RINGS bass 2.2 = 7.7)
            # compresses gently instead of hard-clipping so the
            # preset ladder still feels different.
            rm = int(round(app.mode_value(3))) % len(MIX_FAMILIES)
            tm = int(round(app.mode_value(4))) % len(RESPONSE_PRESETS)
            sens, whip = RESPONSE_PRESETS[tm]
            mixw = self._mix_weights(rm)
            gain = []
            for w in mixw:
                product = sens * w
                gain.append(GAIN_CAP * math.tanh(product / GAIN_CAP))
            self._set(prog, "u_gain", tuple(gain))

            # Y FEEL
            ym = int(round(app.mode_value(5))) % len(FEEL_PRESETS)
            decay, flash = FEEL_PRESETS[ym]
            self._set(prog, "u_decay", decay)
            self._set(prog, "u_beat_flash", flash)

            # W white pop decay (CPU-side envelope)
            self.white_flash *= 0.85
            self._set(prog, "u_whiteflash", self.white_flash)

            self._set(prog, "u_scheme", self.scheme)
            self._set(prog, "u_seed", self.seed)
            self._set(prog, "u_rms", data["rms"])
            self._set(prog, "u_beat", data["beat"])
            self._set(prog, "u_ch", tuple(data["groups"]))
            self._set(prog, "u_amt", tuple(app.channel_amounts))
            self._set(prog, "u_whip", whip)
            # silence dimming: scale the ambient floor by the smoothed
            # "alive" factor so the idle scene breathes down but the
            # floor never reaches zero (never fully dark)
            self._set(prog, "u_alive", self.alive)

            parts = self._active_parts(app.mode_value(3))[:MAX_PARTS]
            n = len(parts)
            self._set(prog, "u_np", n)

            # Per-part arrays upload as properly-shaped numpy arrays.
            # Scene._set's tuple fallbacks can silently fail on array
            # uniforms and blank whole features (see the mystify u_seg
            # incident): u_pt=0 renders every part as a type-0 polyline
            # and u_ph=0 forces hue red. Failures here log every frame.
            pt_arr = np.zeros(MAX_PARTS, dtype="i4")
            pb_arr = np.zeros(MAX_PARTS, dtype="i4")
            ph_arr = np.zeros(MAX_PARTS, dtype="f4")
            pp_arr = np.zeros((MAX_PARTS, 4), dtype="f4")
            for i in range(n):
                pt_arr[i] = PART_TYPE_INDEX[parts[i]["type"]]
                pb_arr[i] = parts[i]["band"]
                ph_arr[i] = parts[i]["hue"]
                pp_arr[i, :] = parts[i]["p"]
            try:
                prog["u_pt"].value = pt_arr
                prog["u_pb"].value = pb_arr
                prog["u_ph"].value = ph_arr
                prog["u_pp"].value = pp_arr
            except Exception as exc:
                print("[kaleidoscope] part uniform upload failed: %r"
                      % (exc,), flush=True)
        except Exception as exc:
            print("[kaleidoscope] bind_uniforms degraded: %r"
                  % (exc,), flush=True)

