# user_plugins/glassworks.py
# GLASSWORKS - a shimmering triangular glass mosaic (posterized).
#
# The mosaic is an equilateral-triangle lattice evaluated directly in
# the fragment shader (O(1) per pixel, no CPU Voronoi, no array
# uniforms). Each triangle gets a hash-derived band assignment and
# band-driven hue (bass warm -> treble cool), posterized flat fills,
# dark leading between panes, sparkly shimmer on loud bands, and a
# warm backlight. Wedge folding (E FOLDS) mirrors it kaleidoscopically.
#
# CONTROLS (each change is STARK by design):
#   Q CUT     - MOSAIC / CATHEDRAL / FILIGREE / SHARDS: triangle scale,
#               irregularity, and band-coloring character.
#   W RECAST  - action: re-roll the mosaic's random seed with a pop.
#               (slot shows PRESS=W; recolorable hue rides the seed)
#   E FOLDS   - symmetry wedges: 4 / 6 / 8 / 12 / AUTO.
#   R LIGHT   - audio response strength: STILL / BREATH / SWAY / SURGE.
#   T MORPH   - seed re-roll cadence: NEVER / SLOW / RESTLESS / ON BEAT.
#   Y DEPTH   - recursive interior echo: OFF / WHISPER / ECHO / VAULT.
import math
import random

from pyglet.window import key as K

from ..base import Scene, COMMON_GLSL

TRACE_MODES = False         # temporary: prints mode/action changes

# ------------------------------------------------------------------
# NAMED CONSTANTS - all tuning dials.
# ------------------------------------------------------------------

AUTO_FOLD_IDX = 4           # E-slot index of the AUTO sentinel

# --- Q CUT: (name, tri scale, wobble, band center-pull, gem odds) ---
CUT_PRESETS = [
    # name        scale  wobble  pull   gems
    ("MOSAIC",     0.16,  0.10,   0.35,  0.18),
    ("CATHEDRAL",  0.30,  0.06,   0.55,  0.12),
    ("FILIGREE",   0.09,  0.05,   0.20,  0.25),
    ("SHARDS",     0.22,  0.45,   0.10,  0.30),
]

# --- E FOLDS ---
FOLD_PRESETS = [4, 6, 8, 12]        # AUTO is a separate sentinel index

# --- R LIGHT: (brightness gain, shimmer gain) ---
LIGHT_PRESETS = [
    (1.10, 0.90),                   # STILL
    (1.80, 1.60),                   # BREATH
    (2.60, 2.40),                   # SWAY
    (3.80, 3.40),                   # SURGE
]


# --- T MORPH ---
MORPH_INTERVALS = [0.0, 8.0, 4.0, 0.0]      # NEVER/SLOW/RESTLESS/BEAT
MORPH_BEAT = 3                              # index of ON BEAT mode

# --- Y DEPTH: (recursion strength, trail decay) ---
DEPTH_PRESETS = [
    (0.00, 0.75),                   # OFF
    (0.25, 0.88),                   # WHISPER
    (0.45, 0.94),                   # ECHO
    (0.70, 0.97),                   # VAULT
]

# --- coloring / shaping ---
POP_SCALE = 1.230            # band pop on cell brightness
SHIMMER_RATE = 14.0         # sparkle twinkle rate (Hz-ish)
SHIMMER_POWER = 14.0        # sparkle sharpness (lower = more sparkles)
BACKLIGHT = 0.40            # warm glow shining through from behind

LEADING_DARK = 0.07         # leading (grout) brightness
LEADING_W = 0.10            # leading width fraction of triangle size
BASE_BRI = 0.38             # cell fill at silence (more headroom to pop)
POP_EXP = 1.6               # band-level exponent: quiet bands stay quiet,
                            # loud bands surge (responsiveness curve shape)
PULSE_DEPTH = 0.55          # beat-driven global pulse on fill brightness
PULSE_TREBLE = 0.35         # high-band triangles pulse harder on beat
SATURATION = 0.95           # glass saturation
GEM_HUE_GAP = 0.45          # gem accent sits this far from the band hue
HUE_BAND_STEP = 0.13        # hue advance per frequency band (warm->cool)
HUE_DRIFT = 0.010           # continuous hue drift (per second)
SHIMMER_SCALE = 5.0         # sparkle brightness multiplier
BEAT_SPARKLE = 0.9          # extra shimmer burst on the beat itself
SPIN_RATE = 0.05            # ambient rotation (rad/sec)
BREATH_SCALE = 0.035        # bass radial breathingWHITEFLASH = 0.05           # W-press / morph flash pop (kept subtle)
WHITEFLASH = 0.10           # W-press / morph flash pop (kept subtle)
WHITEFLASH_DECAY = 0.85     # per-frame (matches old W pop behavior)

# --- tonemapping / feedback safety (lessons from kaleidoscope.py) ---
FB_CAP = 0.82
HAZE_FLOOR = 0.02
SAT_MIX = 1.10
TONE_SHOULDER = 0.55
FLASH_SCALE = 0.8

OPTS = [
    {"name": "CUT",
     "labels": [p[0] for p in CUT_PRESETS],
     "values": [float(i) for i in range(len(CUT_PRESETS))]},   # Q
    # W action (RECAST): named slot + live hook label — scenes.md §12
    # forbids an empty "[ - ]" render on any mapped key.
    {"name": "RECAST", "labels": ["PRESS"], "values": [0.0]},  # W action
    {"name": "FOLDS",
     "labels": ["4", "6", "8", "12", "AUTO"],
     "values": [0.0, 1.0, 2.0, 3.0, 4.0]},                     # E
    {"name": "LIGHT",
     "labels": ["STILL", "BREATH", "SWAY", "SURGE"],
     "values": [0.0, 1.0, 2.0, 3.0]},                          # R
    {"name": "MORPH",
     "labels": ["NEVER", "SLOW", "RESTLESS", "ON BEAT"],
     "values": [0.0, 1.0, 2.0, 3.0]},                          # T
    {"name": "DEPTH",
     "labels": ["OFF", "WHISPER", "ECHO", "VAULT"],
     "values": [0.0, 1.0, 2.0, 3.0]},                          # Y
]

ACTIONS = {K.W: "action_recast"}

_GLSL_DEFS = """
#define LEADING_DARK  %.2f
#define LEADING_W      %.2f
#define BASE_BRI       %.2f
#define POP_SCALE      %.2f
#define POP_EXP        %.2f
#define PULSE_DEPTH    %.2f
#define PULSE_TREBLE   %.2f
#define SATURATION     %.2f
#define GEM_HUE_GAP    %.2f
#define HUE_BAND_STEP  %.3f
#define HUE_DRIFT      %.4f
#define SHIMMER_RATE   %.1f
#define SHIMMER_POWER  %.1f
#define SHIMMER_SCALE  %.1f
#define BEAT_SPARKLE   %.2f
#define BACKLIGHT      %.2f
#define BREATH_SCALE   %.3f
#define FB_CAP         %.2f
#define HAZE_FLOOR     %.3f
#define SAT_MIX        %.2f
#define TONE_SHOULDER  %.2f
#define FLASH_SCALE    %.2f
""" % (LEADING_DARK, LEADING_W, BASE_BRI, POP_SCALE, POP_EXP,
       PULSE_DEPTH, PULSE_TREBLE, SATURATION, GEM_HUE_GAP,
       HUE_BAND_STEP, HUE_DRIFT, SHIMMER_RATE, SHIMMER_POWER,
       SHIMMER_SCALE, BEAT_SPARKLE, BACKLIGHT, BREATH_SCALE,
       FB_CAP, HAZE_FLOOR, SAT_MIX, TONE_SHOULDER, FLASH_SCALE)

FRAG_SRC = """
#version 330
""" + _GLSL_DEFS + """
uniform sampler2D u_prev;
uniform vec2  u_res;
uniform float u_time;
uniform float u_rms;
uniform float u_beat;
uniform float u_spin;
uniform float u_folds;
uniform float u_scale;        // triangle height (Q)
uniform float u_wobble;       // lattice irregularity (Q)
uniform float u_pull;         // bass-centers the bands (Q)
uniform float u_gems;         // gem accent odds (Q)
uniform float u_lightgain;    // R: brightness gain
uniform float u_shimgain;     // R: shimmer gain
uniform float u_depthgain;    // Y: recursion strength
uniform float u_decay;        // Y: trail decay
uniform float u_beatflash;    // 1.0 when T == ON BEAT
uniform float u_whiteflash;   // W/morph white pop (decays on CPU)
uniform float u_seed;         // re-rolled on morph/recast
uniform float u_ch[5];
uniform float u_amt[5];
in  vec2 v_uv;
out vec4 frag;
""" + COMMON_GLSL + """
// hash a triangle id (vec2) plus an extra salt into [0,1)
float triHash(vec2 id, float salt) {
    return hash21(id + salt * 371.7 + u_seed * 91.3);
}

void main() {
    vec2 uv = v_uv;
    vec2 lc = uv - 0.5;
    lc.x *= u_res.x / u_res.y;      // aspect-corrected space
    float lr = length(lc);
    float la = atan(lc.y, lc.x);

    // ---- fold into the base wedge ----
    float folds = max(u_folds, 4.0);
    float seg = 6.2831853 / folds;
    la = mod(la + u_spin * u_time + u_seed * 0.7, seg);
    vec2 fc = vec2(cos(la), sin(la)) * lr;
    // bass radial breathing
    fc *= 1.0 + BREATH_SCALE * u_ch[0] * u_amt[0] * u_lightgain;
    lr = length(fc);
    // global beat pulse: whole window swells briefly on beats
    fc *= 1.0 + 0.018 * u_beat * u_beat * u_lightgain;
    lr = length(fc);
    
    // ---- equilateral triangle lattice (basis e0=(1,0) e1=(.5,.866))
    float h = u_scale;
    vec2 sk = vec2(fc.x - 0.57735 * fc.y, 1.15470 * fc.y) / h;
    // wobble: irregular mosaic when u_wobble > 0
    if (u_wobble > 0.001) {
        vec2 cell0 = floor(sk);
        vec2 wob = vec2(hash21(cell0 + 7.1), hash21(cell0 + 19.7)) - 0.5;
        sk += wob * u_wobble * 0.55;
    }
    vec2 cid = floor(sk);
    vec2 f = fract(sk);
    // diagonal split of the parallelogram: two triangles per cell
    float ssum = f.x + f.y;
    float upper = step(1.0, ssum);          // 0 = lower tri, 1 = upper
    vec2 tid = cid * 2.0 + vec2(upper);

    // distance to the three edges of this triangle (screen units).
    float dEdge = min(min(f.x, f.y), abs(ssum - 1.0) * 0.5) * h;

    // ---- per-triangle attributes ----
    float r1 = triHash(tid, 1.0);
    float r2 = triHash(tid, 2.0);
    // band assignment: hashed, pulled toward low bands near center
    // so bass colors pool in the middle, treble sparkles at the rim
    float radial = clamp(lr * 2.4, 0.0, 1.0);
    float bandF = floor(mod(r1 * 5.0
                            + (radial - 0.5) * 3.0 * u_pull + 5.0, 5.0));
    int band = int(bandF);
    // band level with soft saturation + responsiveness curve:
    // quiet bands stay quiet, loud bands surge (POP_EXP shaping)
    float rawlvl = clamp(u_ch[band] * u_amt[band] * u_lightgain,
                         0.0, 2.0);
    float lvl = 2.0 * (1.0 - exp(-pow(rawlvl, POP_EXP)));

    // ---- beat pulse: global swell, high-band panes kick harder ----
    float pulse = PULSE_DEPTH * u_beat
                * (1.0 + PULSE_TREBLE * float(band) / 4.0);

    // gem accents push hue out of the band family
    float isGem = step(1.0 - u_gems, r2);
    float hoff = (r2 * 2.0 - 1.0) * 0.10 + isGem * GEM_HUE_GAP
               * (step(0.5, r2 * 2.0) * 2.0 - 1.0);
    float hue = fract(HUE_BAND_STEP * bandF + u_seed * 0.618
                      + HUE_DRIFT * u_time + hoff);

    // ---- posterized flat fill with audio pop + beat pulse ----
    vec3 col = hsv(hue, SATURATION,
                   BASE_BRI + lvl * POP_SCALE + pulse * POP_SCALE);

    // ---- shimmer: sharp sparkles on loud bands (treble-weighted) --
    float tw = triHash(tid, floor(u_time * SHIMMER_RATE) + 3.0);
    float beatSpark = BEAT_SPARKLE * u_beat * u_beat;
    float spark = pow(tw, SHIMMER_POWER)
                * (0.30 + rawlvl + beatSpark)
                * u_shimgain * SHIMMER_SCALE;
    col += vec3(1.0, 0.97, 0.85) * spark;

    // ---- leading (grout) ----
    float lead = 1.0 - smoothstep(LEADING_W * 0.35,
                                  LEADING_W, dEdge / h);
    col = mix(col, vec3(LEADING_DARK), lead);

    // bright inner rim: sunlight on the beveled glass edge
    float rim = smoothstep(LEADING_W, LEADING_W * 2.2, dEdge / h)
              * (1.0 - smoothstep(LEADING_W * 2.2, LEADING_W * 5.0,
                                  dEdge / h));
    col += vec3(1.0, 0.95, 0.8) * rim * 0.24
         * (0.4 + lvl * u_shimgain + pulse);

    // ---- warm backlight glowing through from behind ----
    float back = BACKLIGHT * (1.0 + 0.8 * u_rms) * (1.0 - lr * 0.6);
    col += vec3(1.0, 0.72, 0.38) * back * (1.0 - lead) * 0.4;

    // ---- recursive interior echo: the previous frame sampled inside
    // the glass, scaled so bright moments nest without muddying ----
    vec2 ruv = lc * (1.0 - u_depthgain * 0.35) + 0.5;
    vec3 prev = texture(u_prev, clamp(ruv, vec2(0.002),
                                      vec2(0.998))).rgb;
    col = col * (1.0 - u_depthgain * 0.5) + prev * u_depthgain * 0.5;
    col = max(col, prev * u_decay * (1.0 - lead));

    // ---- beat flash (T == ON BEAT) + white pop (W / morph) ----
    if (u_beatflash > 0.5) {
        col += col * u_beat * FLASH_SCALE * (1.0 - col);
    }
    col += vec3(u_whiteflash);

    // ---- tonemap/feedback hygiene (kaleidoscope lessons) ----
    float m = max(max(col.r, col.g), col.b);
    if (m > FB_CAP) col *= FB_CAP / m;
    float pm = max(max(col.r, col.g), col.b);
    col = max(col - HAZE_FLOOR * (1.0 - pm), vec3(0.0));
    float lum = dot(col, vec3(0.299, 0.587, 0.114));
    col = clamp(mix(vec3(lum), col, SAT_MIX), 0.0, 0.95);
    col = col / (1.0 + m * TONE_SHOULDER);

    frag = vec4(clamp(col, vec3(0.0), vec3(0.95)), 1.0);
}
"""

class GlassworksScene(Scene):
    scene_id = "glassworks"
    display_name = "Glassworks"
    default_params = (1.0, 0.55, 0.5, 1.0)
    needs_feedback = True
    OPTS = OPTS
    ACTIONS = ACTIONS
    interactive = True
    FRAG_SRC = FRAG_SRC

    def __init__(self):
        super().__init__()
        self.seed = random.random()
        self.fold_idx = 1                      # 6 folds default
        self.auto_folds = False
        self.morph_timer = 0.0
        self.white_flash = 0.0
        self._beat_latch = 0
        self._last_beat = 0.0
        self.cut_idx = 0
        self._last_e_mode = 1
        self._last_modes = None

    # ---- W action -------------------------------------------------
    def action_recast(self, app):
        self.seed = random.random()
        self.white_flash = WHITEFLASH
        self._trace("W recast (re-seed)")

    def action_slot_label(self, slot):
        # scenes.md §12 empty-slot rule: the W action slot must show a
        # live label, not "[ - ]". RECAST is one-shot, so the label
        # names the action; the flash fading after a press is feedback.
        if slot == 1:
            return "PRESS=W"
        return "-"

    def _trace(self, msg):
        if TRACE_MODES:
            print("TRACE glassworks: %s" % msg, flush=True)

    def update_cpu(self, app, vals, dt, now):
        # --- morph scheduler (cheap now: just re-rolls u_seed) ---
        ti = int(round(app.mode_value(4))) % 4
        if ti == MORPH_BEAT:
            if self._last_beat > 0.5 and self._beat_latch != 1:
                self._do_morph()
                self._beat_latch = 1
            elif self._last_beat <= 0.5:
                self._beat_latch = 0
        elif ti > 0:
            self.morph_timer += dt
            if self.morph_timer > MORPH_INTERVALS[ti]:
                self.morph_timer = 0.0
                self._do_morph()

        # --- white flash decay ---
        self.white_flash *= WHITEFLASH_DECAY

    def _do_morph(self):
        # in AUTO folds drift within the legal range
        ei = self._last_e_mode
        if ei == AUTO_FOLD_IDX:
            self.auto_folds = True
            idx = self.fold_idx + random.choice((-2, -1, 1, 2))
            self.fold_idx = max(0, min(len(FOLD_PRESETS) - 1, idx))
        self.seed = random.random()
        self.white_flash = WHITEFLASH
        self._trace("morph (seed=%.3f)" % self.seed)

    def bind_uniforms(self, prog, app, vals, data, now):
        super().bind_uniforms(prog, app, vals, data, now)
        app.ping.color_attachments[0].use(0)
        self._set(prog, "u_prev", 0)

        # track beat for update_cpu (which lacks the data dict)
        self._last_beat = data.get("beat", 0.0)

        # Q CUT
        cut = int(round(app.mode_value(0))) % len(CUT_PRESETS)
        if cut != self.cut_idx:
            self.cut_idx = cut
            self._trace("Q cut -> %s" % CUT_PRESETS[cut][0])
        _, scale, wobble, pull, gems = CUT_PRESETS[self.cut_idx]

        # E FOLDS (5 options incl. AUTO)
        ei = int(round(app.mode_value(2))) % (len(FOLD_PRESETS) + 1)
        self._last_e_mode = ei
        if ei == AUTO_FOLD_IDX:
            self.auto_folds = True
            folds = float(FOLD_PRESETS[self.fold_idx])
        else:
            self.auto_folds = False
            self.fold_idx = ei
            folds = float(FOLD_PRESETS[ei])

        # R LIGHT
        ri = int(round(app.mode_value(3))) % len(LIGHT_PRESETS)
        lg, sg = LIGHT_PRESETS[ri]

        # T MORPH
        ti = int(round(app.mode_value(4))) % 4

        # Y DEPTH
        yi = int(round(app.mode_value(5))) % len(DEPTH_PRESETS)
        dg, dec = DEPTH_PRESETS[yi]

        self._set(prog, "u_spin", SPIN_RATE)
        self._set(prog, "u_folds", folds)
        self._set(prog, "u_scale", scale)
        self._set(prog, "u_wobble", wobble)
        self._set(prog, "u_pull", pull)
        self._set(prog, "u_gems", gems)
        self._set(prog, "u_lightgain", lg)
        self._set(prog, "u_shimgain", sg)
        self._set(prog, "u_depthgain", dg)
        self._set(prog, "u_decay", dec)
        self._set(prog, "u_beatflash", 1.0 if ti == MORPH_BEAT else 0.0)
        self._set(prog, "u_whiteflash", self.white_flash)
        self._set(prog, "u_rms", data["rms"])
        self._set(prog, "u_beat", data["beat"])
        self._set(prog, "u_ch", tuple(data["groups"]))
        self._set(prog, "u_amt", tuple(app.channel_amounts))
        self._set(prog, "u_seed", self.seed)