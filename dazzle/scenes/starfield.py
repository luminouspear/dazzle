# dazzle/scenes/starfield.py
# 4: STARFIELD VORTEX — v3. Lush defaults, sparse-but-brilliant stars,
# GALAXY arm mode, expressive starlight — and now Q WARP carries
# DIRECTION: the four outbound modes stream matter OUT of a bright
# core (ejecting vortex), the four inbound modes reverse flow and
# invert the look into a BLACK HOLE: dark event-horizon core, blazing
# accretion rim, stars spiraling inward to their doom.
#
# CONTROLS (QWERTY, colorbars vocabulary):
#   Q WARP      — outbound: DRIFT / CRUISE / WARP / RABBIT
#                 inbound:  SIP / FEED / GULP / EVENT HORIZON
#                 (inbound = reversed flow + black-hole inversion;
#                 beats surge the flow whichever way it runs)
#   W RECOLOR   — action: SOLID <-> GRADIENT hue scheme, fresh roll
#   E SPIN      — STATIONARY / ROTATE / SWIRL / CYCLONE / GALAXY
#                 (spiral-arm galaxy field; spin follows flow sign)
#   R STREAK    — DOTS / SHORT / LONG / COMET — length scaled by the
#                 live flow (inbound streaks stretch INTO the hole)
#   T NEBULA    — VOID / HAZE / GLOW / INFERNO — backdrop with a real
#                 floor; inbound modes get gravitational lensing tint
#   Y STARLIGHT — SWIFT / BEAM / AURA / SUPERNOVA — beam tails, aura
#                 halos, treble-fired glitter bursts
import random

from pyglet.window import key as K

from .base import Scene, COMMON_GLSL, INTERACT_UNIFORMS

# ------------------------------------------------------------------
# NAMED CONSTANTS — tuning dials (no magic numbers in logic).
# ------------------------------------------------------------------

# --- Q WARP: signed flow. Positive = outbound (ejecting), negative
# = inbound (accretion). Magnitude = speed. ---
WARP_OUT = [0.35, 0.8, 1.4, 2.2]      # DRIFT/CRUISE/WARP/RABBIT
WARP_IN  = [-0.4, -0.9, -1.6, -2.6]   # SIP/FEED/GULP/EVENT HORIZON
WARP_BEAT = 0.45                      # beat surge on the flow
WARP_BASS_NEBULA = 0.8                # bass feed into the core glow

# --- black-hole inversion (active when warp < 0) ---
BH_CORE_R     = 0.08                  # event-horizon disk radius
BH_CORE_SOFT  = 22.0                  # horizon edge softness
BH_RIM_R      = 0.13                  # accretion rim radius
BH_RIM_SHARP  = 16.0                  # rim tightness
BH_RIM_GAIN   = 2.8                   # rim brightness
BH_FEED_BASS  = 1.1                   # bass feeds the rim
BH_LENS       = 0.30                  # gravitational lensing tint

# --- E SPIN ---
SPIN_PRESETS = [0.0, 0.5, 1.0, 1.7]   # STATIONARY/ROTATE/SWIRL/
                                      # CYCLONE
SPIN_GALAXY = 4.0                     # GALAXY slot value marker
SPIN_BASE = 0.25                      # angular speed floor

# --- R STREAK ---
STREAK_BASE = 0.4                     # streak floor
STREAK_PRESETS = [0.0, 0.5, 1.1, 1.9] # DOTS/SHORT/LONG/COMET
STREAK_Z_GAIN = 2.5                   # near-layer z scaling
STREAK_WARP_F = 0.35                  # flow coupling
STREAK_FLOOR = 0.5                    # floor of the (0.5 + preset) term

# --- T NEBULA: backdrop gains with honest floors ---
NEBULA_PRESETS = [0.25, 0.7, 1.2, 1.8]  # VOID/HAZE/GLOW/INFERNO
NEBULA_A_FLOOR = 0.35
NEBULA_A_GAIN = 1.4
NEBULA_B_FLOOR = 0.22
NEBULA_B_GAIN = 1.0
NEBULA_RMS_FLOOR = 0.55
NEBULA_RMS_GAIN = 0.7
NEBULA_SCALE_A = 2.5
NEBULA_SCALE_B = 5.0
NEBULA_TIME_A = 0.15
NEBULA_TIME_B = 0.1
NEBULA_HUE_VAR = 0.5
NEBULA_HUE_OFF_B = 0.5

# --- Y STARLIGHT: per-style knobs ---
STAR_BEAM_TAIL = 2.6
STAR_AURA_HALO = 1.4
AURA_GAIN = 0.9
SUPERNOVA_GLITTER = 2.4
STAR_TREBLE_FLOOR = 0.75
STAR_TREBLE_GAIN = 1.4
STAR_GAIN = 1.2

# --- field geometry ---
TWIST_FOCAL = 2.5
TWIST_R_CLIP = 0.2
ARM_TIGHTNESS = 3.2
ARM_COUNT = 2.0
ARM_SHARP = 5.0
ARM_FLOW = 1.4
ARM_STAR_BRI = 1.5
CORE_GLOW_RAD = 4.0
CORE_GLOW_BASE = 0.30
CORE_GLOW_BEAT = 0.5
HUE_DRIFT = 0.01
LAYER_MIN_SCALE = 30.0
LAYER_MAX_SCALE = 4.0
LAYER_SCALE_DIV = 0.5
STAR_PIXEL_RADIUS = 0.09
STAR_OFFSET = 0.25
STAR_SELECT = 0.62
STAR_MIN_BRI = 0.55
STAR_TINT_A = (0.7, 0.8, 1.0)
STAR_TINT_MIX = 0.6
STAR_SAT = 0.9

# --- W recolor ---
SCHEME_SOLID = 0.0
SCHEME_GRADIENT = 1.0
GRADIENT_RADIAL = 0.35

OPTS = [
    {"name": "WARP",
     "labels": ["DRIFT", "CRUISE", "WARP", "RABBIT",
                "SIP", "FEED", "GULP", "EVENT HORIZON"],
     "values": [0.0, 1.0, 2.0, 3.0,
                4.0, 5.0, 6.0, 7.0]},                   # slot 0 (Q)
    {"name": "RECOLOR", "labels": ["-"], "values": [0.0]},  # W action
    {"name": "SPIN",
     "labels": ["STATIONARY", "ROTATE", "SWIRL", "CYCLONE",
                "GALAXY"],
     "values": [0.0, 1.0, 2.0, 3.0, SPIN_GALAXY]},          # slot 2 (E)
    {"name": "STREAK",
     "labels": ["DOTS", "SHORT", "LONG", "COMET"],
     "values": [0.0, 1.0, 2.0, 3.0]},                       # slot 3 (R)
    {"name": "NEBULA",
     "labels": ["VOID", "HAZE", "GLOW", "INFERNO"],
     "values": [0.0, 1.0, 2.0, 3.0]},                       # slot 4 (T)
    {"name": "STARLIGHT",
     "labels": ["SWIFT", "BEAM", "AURA", "SUPERNOVA"],
     "values": [0.0, 1.0, 2.0, 3.0]},                       # slot 5 (Y)
]

# ACTIONS keys must be pyglet key SYMBOLS (ints), not name strings.
ACTIONS = {K.W: "action_recolor"}

# GLSL constants injected from the Python constants above — single
# source of truth, no magic numbers duplicated in the shader.
_GLSL_DEFS = """
#define WARP_BEAT       %.3f
#define WARP_BASS_NEB   %.3f
#define BH_CORE_R       %.3f
#define BH_CORE_SOFT    %.2f
#define BH_RIM_R        %.3f
#define BH_RIM_SHARP    %.2f
#define BH_RIM_GAIN     %.3f
#define BH_FEED_BASS    %.3f
#define BH_LENS         %.3f
#define SPIN_BASE       %.3f
#define SPIN_GALAXY     %.1f
#define STREAK_BASE     %.3f
#define STREAK_Z_GAIN   %.3f
#define STREAK_WARP_F   %.3f
#define STREAK_FLOOR    %.3f
#define NEB_A_FLOOR     %.3f
#define NEB_A_GAIN      %.3f
#define NEB_B_FLOOR     %.3f
#define NEB_B_GAIN      %.3f
#define NEB_RMS_FLOOR   %.3f
#define NEB_RMS_GAIN    %.3f
#define NEB_SCALE_A     %.3f
#define NEB_SCALE_B     %.3f
#define NEB_TIME_A      %.3f
#define NEB_TIME_B      %.3f
#define NEB_HUE_VAR     %.3f
#define NEB_HUE_OFF_B   %.3f
#define STAR_BEAM_TAIL  %.3f
#define STAR_AURA_HALO  %.3f
#define AURA_GAIN       %.3f
#define SUPERNOVA_GLT   %.3f
#define STAR_TREB_FLOOR %.3f
#define STAR_TREB_GAIN  %.3f
#define STAR_GAIN       %.3f
#define TWIST_FOCAL     %.3f
#define TWIST_R_CLIP    %.3f
#define ARM_TIGHT       %.3f
#define ARM_COUNT       %.1f
#define ARM_SHARP       %.3f
#define ARM_FLOW        %.3f
#define ARM_STAR_BRI    %.3f
#define CORE_RAD        %.3f
#define CORE_BASE       %.3f
#define CORE_BEAT       %.3f
#define HUE_DRIFT       %.4f
#define LAYER_SCALE_MIN %.3f
#define LAYER_SCALE_MAX %.3f
#define LAYER_SCALE_DIV %.3f
#define STAR_DOT_RAD    %.3f
#define STAR_OFFSET     %.3f
#define STAR_SELECT     %.3f
#define STAR_MIN_BRI    %.3f
#define STAR_TINT_R     %.3f
#define STAR_TINT_G     %.3f
#define STAR_TINT_B     %.3f
#define STAR_TINT_MIX   %.3f
#define STAR_SAT        %.3f
#define GRADIENT_RADIAL %.3f
""" % (WARP_BEAT, WARP_BASS_NEBULA,
       BH_CORE_R, BH_CORE_SOFT, BH_RIM_R, BH_RIM_SHARP, BH_RIM_GAIN,
       BH_FEED_BASS, BH_LENS,
       SPIN_BASE, SPIN_GALAXY,
       STREAK_BASE, STREAK_Z_GAIN, STREAK_WARP_F, STREAK_FLOOR,
       NEBULA_A_FLOOR, NEBULA_A_GAIN, NEBULA_B_FLOOR, NEBULA_B_GAIN,
       NEBULA_RMS_FLOOR, NEBULA_RMS_GAIN, NEBULA_SCALE_A,
       NEBULA_SCALE_B, NEBULA_TIME_A, NEBULA_TIME_B, NEBULA_HUE_VAR,
       NEBULA_HUE_OFF_B, STAR_BEAM_TAIL, STAR_AURA_HALO, AURA_GAIN,
       SUPERNOVA_GLITTER, STAR_TREBLE_FLOOR, STAR_TREBLE_GAIN,
       STAR_GAIN, TWIST_FOCAL, TWIST_R_CLIP, ARM_TIGHTNESS,
       ARM_COUNT, ARM_SHARP, ARM_FLOW, ARM_STAR_BRI, CORE_GLOW_RAD,
       CORE_GLOW_BASE, CORE_GLOW_BEAT, HUE_DRIFT,
       LAYER_MIN_SCALE, LAYER_MAX_SCALE, LAYER_SCALE_DIV,
       STAR_PIXEL_RADIUS, STAR_OFFSET, STAR_SELECT, STAR_MIN_BRI,
       STAR_TINT_A[0], STAR_TINT_A[1], STAR_TINT_A[2],
       STAR_TINT_MIX, STAR_SAT, GRADIENT_RADIAL)

FRAG_SRC = """
#version 330
""" + INTERACT_UNIFORMS + """
uniform float u_warp;      // Q: SIGNED flow preset (neg = inbound)
uniform float u_spin;      // E: spin preset (4.0 = GALAXY)
uniform float u_streak;    // R: streak preset
uniform float u_nebula;    // T: nebula preset
uniform float u_star;      // Y: starlight style 0..3
uniform float u_scheme;    // W: 0 solid / 1 gradient
uniform float u_hueRoll;   // W: hue base
in  vec2 v_uv;
out vec4 frag;
""" + COMMON_GLSL + _GLSL_DEFS + """

void main() {
    float t = u_time;
    vec2 uv = v_uv - 0.5;
    uv.x *= u_res.x / u_res.y;

    float c0 = u_ch[0] * u_amt[0];
    float c1 = u_ch[1] * u_amt[1];
    float c2 = u_ch[2] * u_amt[2];
    float c3 = u_ch[3] * u_amt[3];
    float c4 = u_ch[4] * u_amt[4];

    // vortex flow: signed preset, always alive; bass and beat surge
    // it. Negative = inbound (black hole). Music ADDS, never gates.
    float flowLive = (c0 * 0.6 + u_beat * WARP_BEAT)
                   * sign(u_warp);
    float warp = u_warp + flowLive;
    float inward = step(warp, 0.0);       // 1.0 when accreting
    float spinAmt;
    float gal = 0.0;
    if (u_spin > SPIN_GALAXY - 0.5) {
        spinAmt = SPIN_BASE + 0.6 * c1;
        gal = 1.0;
    } else {
        spinAmt = SPIN_BASE + 0.5 * u_spin + 0.3 * c1;
    }
    spinAmt *= sign(warp);                // spin follows flow sign
    float hueA = u_hueRoll + u_s[1] + t * HUE_DRIFT;

    float r = length(uv);
    float a = atan(uv.y, uv.x);

    // twist + spin: classic vortex shear; inbound modes spin the
    // opposite way so the whole field visibly runs backwards
    float ang = a + TWIST_FOCAL / (r + TWIST_R_CLIP)
              - (t * spinAmt);
    float armPhase = 0.0;
    if (gal > 0.5) {
        armPhase = ARM_TIGHT * log(max(r, 0.05))
                 - ARM_COUNT * a
                 + t * spinAmt * ARM_FLOW;
        ang += sin(armPhase) * 0.35 * exp(-r * 1.2);
    }
    vec2 suv = vec2(cos(ang), sin(ang)) * r;

    vec3 col = vec3(0.0);
    for (int l = 0; l < 5; l++) {
        float fl = float(l) + 1.0;
        float cl = u_ch[l] * u_amt[l];
        float z = fract(t * warp * 0.1 * fl + hash11(fl));
        float scale = mix(LAYER_SCALE_MIN, LAYER_SCALE_MAX, z)
                    / (LAYER_SCALE_DIV + fl);
        vec2 g = suv * scale;
        vec2 cell = floor(g);
        vec2 f = fract(g) - 0.5;
        float h = hash21(cell + fl * 17.0);
        vec2 offs = STAR_OFFSET * (vec2(hash21(cell + 3.1),
                                        hash21(cell + 7.7)) - 0.5);
        float dotR = STAR_DOT_RAD;
        vec2 fo = f - offs;
        if (gal > 0.5) {
            fo.y /= 2.2;
            dotR *= 1.25;
        }
        float star = smoothstep(dotR, 0.0, length(fo))
                   * step(STAR_SELECT, h);
        float streak = star * (STREAK_BASE + STREAK_Z_GAIN * z
                               * abs(warp) * STREAK_WARP_F
                               * (STREAK_FLOOR + u_streak));
        float sbri = mix(STAR_MIN_BRI, 1.0,
                         hash21(cell + 11.3 + fl));
        vec3 scol = mix(vec3(STAR_TINT_R, STAR_TINT_G, STAR_TINT_B),
                        hsv(fract(hueA + h
                                  + u_scheme * r * GRADIENT_RADIAL),
                            STAR_SAT, 1.0), STAR_TINT_MIX);
        float lBoost = (STAR_TREB_FLOOR + STAR_GAIN * cl) * sbri;
        if (fl > 4.5) {
            lBoost = (STAR_TREB_FLOOR + STAR_TREB_GAIN * c4
                      * (0.5 + u_star * 0.25)) * sbri;
        }
        // inbound: stars redden and dim as they near the horizon —
        // gravitational redshift
        float redshift = mix(1.0, r / max(BH_RIM_R, 0.02),
                             inward * step(r, BH_RIM_R * 2.2));
        scol *= clamp(redshift, 0.25, 1.0);
        scol.r /= max(redshift, 0.25) * 0.5 + 0.5;
        col += scol * streak * lBoost;

        // ---- starlight styles (Y) ----
        if (star > 0.01) {
            if (u_star > 0.5 && u_star < 1.5) {
                vec2 tb = f - offs;
                tb.x = abs(tb.x) * (1.0 + STAR_BEAM_TAIL);
                float beam = smoothstep(dotR * 2.0, 0.0,
                                        length(tb));
                col += scol * beam * 0.35 * (0.4 + c4);
            } else if (u_star > 1.5 && u_star < 2.5) {
                float halo = exp(-length(f - offs)
                                 / (dotR * STAR_AURA_HALO));
                col += scol * halo * AURA_GAIN
                     * (0.3 + 0.7 * u_rms);
            } else if (u_star > 2.5) {
                float sa = atan(f.y - offs.y, f.x - offs.x);
                float spikes = pow(abs(sin(sa * 6.0)), 24.0);
                float burst = exp(-length(f - offs) * 9.0)
                            * spikes * SUPERNOVA_GLT
                            * smoothstep(0.35, 1.0,
                                         c4 + u_beat * 0.5);
                col += scol * star * burst;
            }
        }
    }

    // ---- nebula: floored presets, rms modulates ----
    float n = fbm(vec3(suv * NEB_SCALE_A, t * NEB_TIME_A));
    float n2 = fbm(vec3(suv * NEB_SCALE_B + 10.0, t * NEB_TIME_B));
    float nebA = n * n * (NEB_A_FLOOR + NEB_A_GAIN * u_nebula)
               * (NEB_RMS_FLOOR + NEB_RMS_GAIN * u_rms);
    float nebB = n2 * (NEB_B_FLOOR + NEB_B_GAIN * u_nebula);
    col += hsv(fract(hueA + n * NEB_HUE_VAR), 1.0, nebA);
    col += hsv(fract(hueA + NEB_HUE_OFF_B + n2 * NEB_HUE_VAR),
               0.95, nebB);
    if (gal > 0.5) {
        float arm = exp(-abs(sin(armPhase)) * ARM_SHARP);
        col += hsv(fract(hueA + 0.1), 0.8,
                   arm * n * 0.25 * (0.5 + c3));
    }

    // ---- center: ejecting core vs event horizon ----
    float coreOut = exp(-r * CORE_RAD)
                  * (CORE_BASE + WARP_BASS_NEB * u_warp + 0.6 * c0)
                  * (CORE_BASE + CORE_BEAT * u_beat);
    col += hsv(fract(hueA), 0.6, coreOut * (1.0 - inward));

    if (inward > 0.5) {
        // BLACK HOLE: pitch-black horizon disk with a blazing
        // accretion rim; bass feeds the rim, beat flares it
        float horizon = smoothstep(BH_CORE_R, BH_CORE_R * 1.6, r);
        col *= horizon;                    // swallow the disk
        float rim = exp(-abs(r - BH_RIM_R) * BH_RIM_SHARP);
        float rimHot = rim * BH_RIM_GAIN
                     * (0.45 + BH_FEED_BASS * c0
                        + 0.7 * u_beat)
                     * (0.5 + 0.5 * abs(warp) * 0.5);
        col += hsv(fract(hueA + 0.08), 0.75, rimHot);
        // gravitational lensing: nebula light bent around the hole
        col += hsv(fract(hueA + 0.5), 0.9,
                   rim * n * BH_LENS * (0.6 + u_rms));
    }

    // global soft shoulder: nothing clips to white
    col = col / (1.0 + 0.38 * max(max(col.r, col.g), col.b));
    frag = vec4(clamp(col, vec3(0.0), vec3(0.92)), 1.0);
}
"""


class StarfieldScene(Scene):
    scene_id = "starfield"
    display_name = "Starfield Vortex"
    default_params = (1.0, 0.60, 0.5, 1.2)
    OPTS = OPTS
    ACTIONS = ACTIONS
    interactive = True
    FRAG_SRC = FRAG_SRC

    def __init__(self):
        super().__init__()
        self.scheme = SCHEME_SOLID
        self.hue_roll = random.random()

    # ---- action: standard solid <-> gradient recolor + fresh roll ----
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
        q = int(round(app.mode_value(0))) % 8
        if q < 4:
            warp = WARP_OUT[q]
        else:
            warp = WARP_IN[q - 4]
        self._set(prog, "u_warp", warp)     # SIGNED flow
        e = int(round(app.mode_value(2))) % 5      # 4 == GALAXY
        self._set(prog, "u_spin", float(e))
        r = int(round(app.mode_value(3))) % len(STREAK_PRESETS)
        self._set(prog, "u_streak", STREAK_PRESETS[r])
        ti = int(round(app.mode_value(4))) % len(NEBULA_PRESETS)
        self._set(prog, "u_nebula", NEBULA_PRESETS[ti])
        y = int(round(app.mode_value(5))) % 4      # style index 0..3
        self._set(prog, "u_star", float(y))
        self._set(prog, "u_scheme", self.scheme)
        self._set(prog, "u_hueRoll", self.hue_roll)
