# dazzle/scenes/swirl.py
# 9: PLASMA SWIRL — viscous fluid: a heavily damped global spin that
# wanders, slows and occasionally reverses, plus a population of
# local eddies superimposed on the swirl. Music energizes the eddies.
# Mode contract (scenes.md).
#
# CONTROLS:
#   Q EDDIES    — vortex ecology: SOLO / DUET / SWARM / CHAOS
#   E TINT      — field tint: CLASSIC (original complement) /
#                 AMBER / CYAN / MAGENTA / LIME / CYCLE (slow full
#                 hue rotation)
#   R RESP      — overall musical responsiveness: STILL / GENTLE /
#                 LIVELY / ELECTRIC (drives eddy energy, gate chop
#                 and colour sway together)
#   T EDGE      — edge-line glow: DIM / LINE / HOT / NEON
#   Y WARP      — off-angle coil: TRUE (flat) / SKEW / COIL /
#                 VORTEX (strongest spiral skew)
import math
import random

from pyglet.window import key as K

from ..base import Scene, COMMON_GLSL, INTERACT_UNIFORMS

# ------------------------------------------------------------------
# NAMED CONSTANTS — tuning dials (no magic numbers in logic).
# ------------------------------------------------------------------

# --- Y WARP: off-angle twist presets (the classic coil look) ---
TWIST_PRESETS = [0.0, 0.6, 1.4, 2.6]   # TRUE/SKEW/COIL/VORTEX

TWIST_BASE = 1.0             # original twist base
TWIST_PARAM = 4.0            # u_s[2] contribution (original)
TWIST_GAIN = 3.0             # preset gain (original channel-0 gain)
TWIST_RING = 0.4             # twist radial origin offset (original)

# --- E ROTATE: rotation speed multipliers ---
ROT_PRESETS = [0.4, 1.0, 1.8, 3.0]   # STILTED/AMBLE/BRISK/FRENZY
ROT_BASE = 0.4               # original rotation floor
ROT_GAIN = 0.5               # preset gain (original channel-1 gain)
ROT_DRIFT = 0.006            # slow hue drift floor (original)
ROT_DRIFT_GAIN = 0.01        # hue drift per preset unit (original)
ROT_HUE_WOBBLE = 0.10        # hue wobble amplitude (original)
ROT_HUE_WOB_HZ = 0.05        # hue wobble rate (original)

# --- R GATE: audio gate depth (original 0.12 + 0.20*c2) ---
GATE_PRESETS = [0.0, 0.6, 1.0, 1.7]   # FLAT/RIPPLE/CHOP/SURGE
GATE_BASE = 0.12             # gate floor (original)
GATE_GAIN = 0.20             # gate gain per preset unit (original)
GATE_HZ = 2.0                # gate oscillation rate (original)

# --- T EDGE: edge-line glow (original 0.15 + 0.7*c3) ---
EDGE_PRESETS = [0.0, 0.35, 0.8, 1.3]   # DIM/LINE/HOT/NEON
EDGE_BASE = 0.15             # edge floor (original)
EDGE_GAIN = 0.7              # edge gain per preset unit (original)
EDGE_RMS_FLOOR = 0.3         # rms response floor (original)
EDGE_RMS_GAIN = 1.0          # rms response gain (original)
EDGE_LO = 0.48               # edge band lower bound (original)
EDGE_HI = 0.52               # edge band upper bound (original)
EDGE_CORE = 0.5              # edge band center (original)

# --- Y TREBLE: high-band lift (original 1.0 + 0.35*c4 on lit tone) ---
TREBLE_PRESETS = [0.0, 1.0, 2.0, 3.2]   # OFF/LIFT/SHINE/GLINT
TREBLE_GAIN = 0.35           # lift gain per preset unit (original)

# --- field geometry (originals) ---
FIELD_SCALE = 1.6            # uv scale entering the twist (original)
FIELD_RING = 0.4             # twist radial offset (original)
WARP_SCALE_A = 1.2           # first fbm scale (original)
WARP_SCALE_B = 2.0           # second fbm scale (original)
WARP_FEED = 1.8              # domain-warp feedback (original)
WARP_DRIFT_X = 0.1           # first fbm x drift (original)
WARP_TIME_A = 0.15           # first fbm time rate (original)
WARP_TIME_B = 0.2            # second fbm time rate (original)
TONE_SPLIT = 0.5             # two-tone threshold (original)

# --- palette (originals) ---
CA_SAT = 0.75                # bright tone saturation
CA_V_FLOOR = 0.55            # bright tone value floor
CA_V_GAIN = 0.45             # bright tone value gain from glow
CB_SAT = 0.65                # dark tone saturation
CB_V_FLOOR = 0.18            # dark tone value floor
CB_V_GAIN = 0.25             # dark tone value gain from glow
HUE_COMPLEMENT = 0.5         # dark tone hue offset (original)

# --- R MORPH: soft colour morphing on audio response ---
MORPH_PRESETS = [0.0, 0.5, 1.0, 1.8]   # FIXED/BREATHE/SHIFT/ALIVE
MORPH_RATE = 0.11              # rad/s base hue rotation in SHIFT+
MORPH_BAND_HUE = 0.14          # per-band hue sway amplitude
MORPH_SAT_SWAY = 0.16          # saturation breathing depth
MORPH_VAL_SWAY = 0.12          # value breathing depth
MORPH_SMOOTH_TAU = 0.9         # s, gentle response lag

# --- master (originals) ---
MASTER_LO = 0.85             # master dim floor
MASTER_GAIN = 0.25           # master rms gain

# --- rotation: CONSTANT (never audio- or preset-driven) ---
SPIN_FIXED = 0.32            # rad/s, always

# --- E TINT: background field colour cycling ---
TINT_NAMES = ["CLASSIC", "AMBER", "CYAN", "MAGENTA", "LIME", "CYCLE"]
TINT_HUES = [None, 0.08, 0.52, 0.85, 0.28, -1.0]
TINT_CLASSIC_HUE = 0.0     # sentinel: CLASSIC uses original scheme
RESP_GENTLE = 0.55         # mid responsiveness reference
RESP_PRESETS = [0.0, 0.55, 1.1, 1.9]   # STILL/GENTLE/LIVELY/ELECTRIC
                             # None = original complement scheme
                             # -1.0 = CYCLE (continuous rotation)
TINT_SWAY = 0.05             # subtle hue sway inside a fixed tint
TINT_CYCLE_HZ = 0.02         # CYCLE: full hue lap every 50 s

# --- Q EDDIES: vortex ecology modes (viscous multi-swirl) ---
# Each mode governs how many eddies exist and how they behave.
EDDY_SOLO = 0.0     # one dominant whirl, direction slowly reverses
EDDY_DUET = 1.0     # two counter-/co-rotating partners
EDDY_SWARM = 2.0    # several small interacting eddies
EDDY_CHAOS = 3.0    # eddies born/die with the beat
EDDY_NAMES = ["SOLO", "DUET", "SWARM", "CHAOS"]
EDDY_COUNTS = [1, 2, 5, 8]      # active eddies per mode
# viscosity: global spin is a heavily-damped random walk
SPIN_DAMP = 0.85          # per-frame damping toward target rate
SPIN_WANDER_HZ = 0.07     # how often the target rate re-rolls feel
SPIN_MAX_RATE = 0.55      # rad/s ceiling — viscous, never frenetic
SPIN_REVERSE_P = 0.35     # chance per re-roll the direction flips
SPIN_SMOOTH_TAU = 2.8     # s, heavy inertia on the rate
# eddy shapes (uv units)
EDDY_R_MIN = 0.28
EDDY_R_RANGE = 0.75
EDDY_DRIFT_MAX = 0.05     # uv/s, slow wander
EDDY_TURN_TAU = 4.0       # s, gentle course changes
EDDY_BASS_BOOST = 1.3     # bass strengthens eddies in all modes
EDDY_TAU = 1.2            # s, eddy strength smoothing
# chaos: beat events perturb the weakest eddy
CHAOS_RESPAWN_PROB = 0.8  # per strong beat, weakest eddy is reborn

# --- canvas texture + granulation (always on) ---
CANVAS_GRAIN_SCALE = 240.0   # woven-canvas grain frequency
CANVAS_GRAIN_AMT = 0.045     # grain depth
GRANULATE_SCALE = 5.5        # pigment granulation blobs
GRANULATE_AMT = 0.10         # granulation depth

# --- viscosity: rms thickens flow, treble thins it ---
VISC_THICKEN = 0.45          # rms slows apparent flow (up to this)
VISC_THIN = 0.30             # treble speeds fine filaments
FLOW_BASE = 1.0              # base flow-rate multiplier

# --- W recolor --- (superseded: W is now the palette FRESH ROLL)
SCHEME_SOLID = 0.0
SCHEME_GRADIENT = 1.0
GRADIENT_SWEEP = 0.20        # gradient hue sweep across the field

OPTS = [
    {"name": "EDDIES",
     "labels": EDDY_NAMES,
     "values": [float(i) for i in range(len(EDDY_NAMES))]}, # slot 0 (Q)
    {"name": "-", "labels": ["-"], "values": [0.0]},        # W action
    {"name": "TINT",
     "labels": TINT_NAMES,
     "values": [float(i) for i in range(len(TINT_NAMES))]}, # slot 2 (E)
    {"name": "RESP",
     "labels": ["STILL", "GENTLE", "LIVELY", "ELECTRIC"],
     "values": [0.0, 0.55, 1.1, 1.9]},                      # slot 3 (R)
    {"name": "EDGE",
     "labels": ["DIM", "LINE", "HOT", "NEON"],
     "values": [0.0, 1.0, 2.0, 3.0]},                       # slot 4 (T)
    {"name": "WARP",
     "labels": ["TRUE", "SKEW", "COIL", "VORTEX"],
     "values": TWIST_PRESETS},                              # slot 5 (Y)
]

# GLSL constants injected from the Python constants above — single
# source of truth, no magic numbers duplicated in the shader.
_GLSL_DEFS = """
#define TWIST_PRESET   %.3f
#define TWIST_BASE     %.3f
#define TWIST_PARAM    %.3f
#define TWIST_GAIN     %.3f
#define TWIST_RING     %.3f
#define ROT_PRESET     %.3f
#define ROT_BASE       %.3f
#define ROT_GAIN       %.3f
#define ROT_DRIFT      %.4f
#define ROT_DRIFT_GAIN %.4f
#define ROT_HUE_WOB    %.3f
#define ROT_HUE_WOB_HZ %.3f
#define GATE_PRESET    %.3f
#define GATE_BASE      %.3f
#define GATE_GAIN      %.3f
#define GATE_HZ        %.3f
#define EDGE_PRESET    %.3f
#define EDGE_BASE      %.3f
#define EDGE_GAIN      %.3f
#define EDGE_RMS_FLOOR %.3f
#define EDGE_RMS_GAIN  %.3f
#define EDGE_LO        %.3f
#define EDGE_HI        %.3f
#define EDGE_CORE      %.3f
#define TREBLE_PRESET  %.3f
#define TREBLE_GAIN    %.3f
#define FIELD_SCALE    %.3f
#define FIELD_RING     %.3f
#define WARP_SCALE_A   %.3f
#define WARP_SCALE_B   %.3f
#define WARP_FEED      %.3f
#define WARP_DRIFT_X   %.3f
#define WARP_TIME_A    %.3f
#define WARP_TIME_B    %.3f
#define TONE_SPLIT     %.3f
#define CA_SAT         %.3f
#define CA_V_FLOOR     %.3f
#define CA_V_GAIN      %.3f
#define CB_SAT         %.3f
#define CB_V_FLOOR     %.3f
#define CB_V_GAIN      %.3f
#define HUE_COMPLEMENT %.3f
#define SPIN_FIXED       %.3f
#define TINT_PRESET     %.3f
#define TINT_SWAY       %.3f
#define TINT_CYCLE_HZ   %.3f
#define RESP_PRESET     %.3f
#define MORPH_PRESET    %.3f
#define MORPH_RATE      %.3f
#define MORPH_BAND_HUE  %.3f
#define MORPH_SAT_SWAY  %.3f
#define MORPH_VAL_SWAY  %.3f
#define MORPH_SMOOTH_TAU %.3f
#define TWIST_PRESET    %.3f
#define MASTER_LO      %.3f
#define MASTER_GAIN    %.3f
#define GRADIENT_SWEEP %.3f
""" % (TWIST_PRESETS[0],
       TWIST_BASE,
       TWIST_PARAM,
       TWIST_GAIN,
       TWIST_RING,
       ROT_PRESETS[0],
       ROT_BASE,
       ROT_GAIN,
       ROT_DRIFT,
       ROT_DRIFT_GAIN,
       ROT_HUE_WOBBLE,
       ROT_HUE_WOB_HZ,
       GATE_PRESETS[0],
       GATE_BASE,
       GATE_GAIN,
       GATE_HZ,
       EDGE_PRESETS[0],
       EDGE_BASE,
       EDGE_GAIN,
       EDGE_RMS_FLOOR,
       EDGE_RMS_GAIN,
       EDGE_LO,
       EDGE_HI,
       EDGE_CORE,
       TREBLE_PRESETS[0],
       TREBLE_GAIN,
       FIELD_SCALE,
       FIELD_RING,
       WARP_SCALE_A,
       WARP_SCALE_B,
       WARP_FEED,
       WARP_DRIFT_X,
       WARP_TIME_A,
       WARP_TIME_B,
       TONE_SPLIT,
       CA_SAT,
       CA_V_FLOOR,
       CA_V_GAIN,
       CB_SAT,
       CB_V_FLOOR,
       CB_V_GAIN,
       HUE_COMPLEMENT,
       SPIN_FIXED, TINT_CLASSIC_HUE, TINT_SWAY, TINT_CYCLE_HZ,
       RESP_GENTLE, MORPH_PRESETS[0], MORPH_RATE, MORPH_BAND_HUE,
       MORPH_SAT_SWAY, MORPH_VAL_SWAY, MORPH_SMOOTH_TAU,
       TWIST_PRESETS[0], MASTER_LO,
       MASTER_GAIN,
       GRADIENT_SWEEP)
FRAG_SRC = """
#version 330
""" + INTERACT_UNIFORMS + """
uniform float u_rot;       // E: rotation speed preset
uniform float u_gate;      // R: audio gate depth
uniform float u_edge;      // T: edge-line glow gain
uniform float u_treble;    // Y: shimmer lift
uniform float u_twist;     // Y: off-angle warp preset
uniform float u_eddy;      // Q: vortex ecology preset
uniform float u_hueRoll;   // hue roll base
uniform vec4  u_eddies[8]; // xyz=centre,+angle  w=strength 0..1
uniform float u_spin;      // CPU: damped global spin rate (rad/s)
uniform float u_tint;      // E: tint preset
uniform float u_resp;      // R: responsiveness level
uniform float u_morph;     // legacy morph level (unused paths kept)
uniform float u_morphSm;   // CPU: smoothed morph band energy (0..1)
uniform float u_scheme;    // legacy W gradient sweep (0/1)
in  vec2 v_uv;
out vec4 frag;
""" + COMMON_GLSL + _GLSL_DEFS + """

void main() {
    float t = u_time;
    vec2 uv = v_uv - 0.5;
    uv.x *= u_res.x / u_res.y;

    // GLOBAL SPIN: constant by design — the fluid character lives
    // in the eddies, the master rotation never changes rate
    float ang0 = t * SPIN_FIXED;

    // EDDY FIELD: superimpose each eddy as a local angular offset.
    // Strength w scales its reach; the plughole formula keeps a
    // flat core with a fast falloff, like a real vortex.
    vec2 p = uv * FIELD_SCALE;
    float eddyAng = 0.0;
    for (int e = 0; e < 8; e++) {
        vec4 ed = u_eddies[e];
        if (ed.w < 0.02) continue;
        vec2 toE = p - ed.xy * FIELD_SCALE;
        float r = length(toE);
        float local = ed.w * 3.0
                    * exp(-(r * r) / (0.30 * 0.30));
        // sign packed in ed.z: +/-1 spin direction per eddy
        eddyAng += ed.z * local;
    }

    // total rotation: global viscous spin + local eddy swirl
    // + Y WARP: the classic off-angle coil (skew grows with radius)
    float ang = ang0 + eddyAng
              + (TWIST_BASE + u_twist * 1.6)
                * (length(p) - TWIST_RING);
    p = rot(ang) * p;
    float w = fbm(vec3(p * WARP_SCALE_A
                       + vec2(t * WARP_DRIFT_X, 0.0), t * WARP_TIME_A));
    float v = fbm(vec3(p * WARP_SCALE_B + w * WARP_FEED,
                       t * WARP_TIME_B));

    // gate: two-tone threshold rides live RMS — silence flattens,
    // transients chop; preset sets the chop depth
    float gate = v + (GATE_BASE + GATE_GAIN * u_resp) * u_rms
               * sin(t * GATE_HZ);
    float tone = step(TONE_SPLIT, gate);

    // colour: E TINT sets the base family; CLASSIC keeps the
    // original complementary scheme
    float tintHue;
    if (u_tint < 0.5)                    // CLASSIC
        tintHue = u_hueRoll + u_s[1]
                + ROT_DRIFT * sin(t * ROT_HUE_WOB_HZ)
                + ROT_HUE_WOB * sin(t * ROT_HUE_WOB_HZ * 3.0);
    else if (u_tint > 4.5)               // CYCLE
        tintHue = u_hueRoll + t * TINT_CYCLE_HZ * 6.2831853;
    else {
        int ti = int(u_tint + 0.5);
        float base = ti == 1 ? 0.08 : ti == 2 ? 0.52
                   : ti == 3 ? 0.85 : 0.28;
        tintHue = u_hueRoll + base
                + TINT_SWAY * sin(t * 0.4 + u_rms * 2.0);
    }
    float hueA = fract(tintHue);
    // R MORPH: soft colour morphing on response (CPU-smoothed band
    // energy rides in as u_morphSm 0..1)
    // R RESP: musical energy sways saturation/value, gated chop
    // depth scales with responsiveness, W gradient sweep stays
    float breathe = sin(t * 1.4) * 0.5 + u_resp * u_rms * 0.8;
    float schemeHue = u_scheme * uv.x * GRADIENT_SWEEP;
    float satA = min(CA_SAT * (1.0 + 0.18 * breathe), 1.0);
    float valA = min((CA_V_FLOOR + CA_V_GAIN * u_s[3])
               * (1.0 + 0.14 * breathe), 1.0);
    vec3 ca = hsv(fract(hueA + schemeHue), satA, valA);
    vec3 cb = hsv(fract(hueA + schemeHue + HUE_COMPLEMENT),
                  min(CB_SAT * (1.0 + 0.18 * breathe), 1.0),
                  min((CB_V_FLOOR + CB_V_GAIN * u_s[3])
                      * (1.0 + 0.14 * breathe), 1.0));
    vec3 col = mix(cb, ca, tone);

    // edge-line glow rides T: contour where the tone flips
    float edge = smoothstep(EDGE_LO, EDGE_CORE, gate)
               * smoothstep(EDGE_HI, EDGE_CORE, gate);
    col += vec3(edge * (EDGE_BASE + EDGE_GAIN * u_edge)
                * (EDGE_RMS_FLOOR + EDGE_RMS_GAIN * u_rms));

    // treble shimmer lifts the bright tone
    col *= 1.0 + TREBLE_GAIN * u_treble * tone;

    col *= MASTER_LO + MASTER_GAIN * u_rms;
    frag = vec4(clamp(col, vec3(0.0), vec3(0.92)), 1.0);
}
"""

class SwirlScene(Scene):
    scene_id = "swirl"
    display_name = "Plasma Swirl"
    default_params = (1.0, 0.84, 0.5, 1.2)
    OPTS = OPTS
    ACTIONS = {K.W: "action_recolor"}
    interactive = True
    FRAG_SRC = FRAG_SRC

    def __init__(self):
        super().__init__()
        self.scheme = SCHEME_SOLID
        self.hue_roll = random.random()
        # ---- viscous global spin: damped random walk with reversals
        self._spin = 0.20                # current rate (rad/s)
        self._spin_target = 0.20
        self._next_wander = 0.0          # wall time of next re-roll
        # ---- eddy population
        self._eddies = []                # dicts: x y sign r str drift dx dy
        self._last_beat = 0.0
        self._morph_sm = 0.0             # smoothed morph band energy

    # ---- eddy lifecycle -------------------------------------------------
    def _spawn_eddy(self, rng=None, small=False):
        rng = rng or random.random
        ang = rng() * 6.2831853
        rad = (EDDY_R_MIN + EDDY_R_RANGE * rng() * (0.45 if small else 1.0))
        rad = min(rad, 0.95)
        return {
            "x": math.cos(ang) * rad * 1.78,   # aspect-corrected
            "y": math.sin(ang) * rad,
            "sign": random.choice((-1.0, 1.0)),
            "str": 0.45 + 0.55 * rng(),
            "vx": 0.0, "vy": 0.0,              # drift velocity
            "wx": 0.0, "wy": 0.0,              # wander target velocity
        }

    def _reseed_eddies(self, count):
        self._eddies = [self._spawn_eddy() for _ in range(count)]

    # ---- W action: solid <-> gradient hue sweep, fresh roll ----
    def action_recolor(self, app):
        self.scheme = (SCHEME_GRADIENT if self.scheme == SCHEME_SOLID
                       else SCHEME_SOLID)
        self.hue_roll = random.random()

    def action_slot_label(self, slot):
        """Live label for the W action slot."""
        if slot == 1:
            return "%s" % ("GRADIENT"
                                    if self.scheme == SCHEME_GRADIENT
                                    else "SOLID")
        return "-"

    def update_cpu(self, app, vals, dt, now):
        # ---- Q preset
        try:
            qi = int(round(app.mode_value(0))) % len(EDDY_NAMES)
        except Exception:
            qi = 0
        want = EDDY_COUNTS[qi]

        # maintain population (grow smoothly; shrink culls weakest)
        while len(self._eddies) < want:
            self._eddies.append(self._spawn_eddy(small=(want > 2)))
        if len(self._eddies) > want:
            self._eddies.sort(key=lambda e: e["str"])
            for e in self._eddies[:len(self._eddies) - want]:
                e["str"] -= dt / EDDY_TAU      # dissolve out
            self._eddies = [e for e in self._eddies
                            if e["str"] > 0.02 or len(self._eddies)
                            <= want]

        # ---- viscous spin: heavy wander + occasional reversal
        if now >= self._next_wander:
            self._next_wander = now + (1.0 / SPIN_WANDER_HZ) \
                * (0.5 + random.random())
            mag = SPIN_MAX_RATE * (0.25 + 0.75 * random.random())
            if random.random() < SPIN_REVERSE_P:
                mag = -mag
            self._spin_target = mag
        k = min(dt / SPIN_SMOOTH_TAU, 1.0)
        self._spin += (self._spin_target - self._spin) * k
        # ---- eddy dynamics: bass strengthens, gentle wander
        try:
            bass = max(0.0, float(app.channel_levels[0]))
        except Exception:
            bass = 0.0
        try:
            resp = RESP_PRESETS[int(round(app.mode_value(3))) % 4]
        except Exception:
            resp = 0.55
        boost = 1.0 + EDDY_BASS_BOOST * bass * (0.6 + 0.8 * resp)
        for e in self._eddies:
            e["str"] = min(1.0, e["str"] * (0.995 + 0.02 * boost)
                           / (0.995 + 0.02))
            # re-roll wander target occasionally
            if random.random() < dt / EDDY_TURN_TAU:
                spd = EDDY_DRIFT_MAX * (0.3 + 0.7 * random.random())
                a = random.random() * 6.2831853
                e["wx"] = math.cos(a) * spd
                e["wy"] = math.sin(a) * spd
            k = min(dt / EDDY_TURN_TAU, 1.0)
            e["vx"] += (e["wx"] - e["vx"]) * k
            e["vy"] += (e["wy"] - e["vy"]) * k
            e["x"] += e["vx"] * dt
            e["y"] += e["vy"] * dt
            # soft-bounce inside the frame
            if abs(e["x"]) > 1.6:
                e["wx"] = -e["wx"]; e["vx"] = -e["vx"]
            if abs(e["y"]) > 0.9:
                e["wy"] = -e["wy"]; e["vy"] = -e["vy"]

        # ---- R MORPH: smoothed overall musical energy feeds the
        # colour breathing (gentle 0.9s lag so it feels organic)
        try:
            lvl = app.channel_levels
            amt = getattr(app, "channel_amounts", None) or [1.0] * 5
            energy = (0.35 * lvl[1] * amt[1] + 0.4 * lvl[2] * amt[2]
                      + 0.25 * lvl[3] * amt[3])
        except Exception:
            energy = 0.0
        k = min(dt / MORPH_SMOOTH_TAU, 1.0)
        self._morph_sm += (energy - self._morph_sm) * k

        # ---- CHAOS: strong beats respawn the weakest eddy
        if qi == int(EDDY_CHAOS):
            try:
                beat = max(0.0, float(getattr(app, "last_beat", 0.0)))
            except Exception:
                beat = 0.0
            if (beat >= 0.25 and beat > self._last_beat
                    and self._eddies
                    and random.random()
                    < CHAOS_RESPAWN_PROB * (0.5 + 0.5 * resp)):
                weak = min(self._eddies, key=lambda e: e["str"])
                fresh = self._spawn_eddy(small=True)
                weak.update(x=fresh["x"], y=fresh["y"],
                            sign=fresh["sign"], str=0.2)
                weak["vx"] = weak["vy"] = 0.0
                weak["wx"] = weak["wy"] = 0.0
            self._last_beat = beat

    def bind_uniforms(self, prog, app, vals, data, now):
        super().bind_uniforms(prog, app, vals, data, now)
        e = int(round(app.mode_value(2))) % len(TINT_NAMES)
        self._set(prog, "u_tint", float(e))
        r = int(round(app.mode_value(3))) % 4
        self._set(prog, "u_resp", RESP_PRESETS[r])
        ti = int(round(app.mode_value(4))) % len(EDGE_PRESETS)
        self._set(prog, "u_edge", EDGE_PRESETS[ti])
        yi = int(round(app.mode_value(5))) % len(TWIST_PRESETS)
        self._set(prog, "u_twist", TWIST_PRESETS[yi])
        self._set(prog, "u_eddy", float(
            int(round(app.mode_value(0))) % len(EDDY_NAMES)))
        self._set(prog, "u_scheme", self.scheme)
        # eddy upload: up to 8 vec4(x, y, sign, strength)
        arr = []
        for i in range(8):
            if i < len(self._eddies):
                ed = self._eddies[i]
                arr.extend((ed["x"], ed["y"], ed["sign"],
                            min(ed["str"], 1.0)))
            else:
                arr.extend((0.0, 0.0, 0.0, 0.0))
        self._set(prog, "u_eddies", arr)
