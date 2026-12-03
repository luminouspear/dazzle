# dazzle/scenes/ribbons.py
# 12: NEBULA RIBBONS — silk curtains of light flowing across the
# frame, each bound to one of the five frequency bands; nebula dust
# and a soft expanding ring. Mode contract. Anti-blowout per scenes.md
# §6: per-curtain soft saturation + global shoulder, so heavy stacks
# glow richly instead of washing to white.
#
# CONTROLS:
#   Q FLOW      — curtain drift speed: DRIFT / CRUISE / SWIFT / RUSH
#   W RECOLOR   — action: solid <-> gradient hue scheme, fresh roll
#   E BODY      — curtain thickness/core tightness:
#                 SILK / FULL / PLUSH / HEAVY
#   R RESP      — brightness/audio-reactivity level (shape is never
#                 touched): STILL / TICKING / GROOVING / PUMPING /
#                 OVERDRIVE
#   T RING      — expanding beat-ring intensity (beat-driven):
#                 OFF / FAINT / PULSE / RIPPLE
#   Y DUST      — nebula dust density/brightness:
#                 BARREN / DUSTY / SPARKLY / STORM
import random

from pyglet.window import key as K

from .base import Scene, COMMON_GLSL, INTERACT_UNIFORMS

# ------------------------------------------------------------------
# NAMED CONSTANTS — tuning dials (no magic numbers in logic).
# ------------------------------------------------------------------

# --- Q FLOW: drift speed multipliers ---
FLOW_PRESETS = [0.5, 1.0, 1.7, 2.6]   # DRIFT/CRUISE/SWIFT/RUSH
FLOW_BASE = 0.6                  # original speed floor
FLOW_GAIN = 1.0                  # original channel-0 gain
FLOW_CURVE_MIN = 1.3             # wave shape: min x frequency
FLOW_CURVE_STEP = 0.35           # wave shape: frequency step per ribbon
FLOW_SPEED_MIN = 0.3             # wave speed floor
FLOW_SPEED_STEP = 0.11           # wave speed step per ribbon
FLOW_PHASE_STEP = 2.1            # wave phase step per ribbon
FLOW_YC_SCALE = 0.42             # wave amplitude scale (original)
FLOW_ENVELOPE_LO = 0.55          # band envelope floor (original)
FLOW_ENVELOPE_HI = 0.45          # band envelope gain (original)
FLOW_Y_SPREAD = 0.25             # vertical spacing per ribbon (original)
FLOW_Y_CENTER = 0.5              # curtain field vertical center
FLOW_WARP = 0.06                 # fbm warp strength (original)
FLOW_WARP_SCALE = 3.0            # fbm spatial scale (original)
FLOW_WARP_DRIFT = 0.35           # fbm drift speed (original)

# --- E BODY: thickness controls ---
BODY_PRESETS = [0.0, 1.0, 2.0, 3.0]   # SILK/FULL/PLUSH/HEAVY
BODY_TIGHT = 11.0                # base falloff (original)
BODY_TIGHT_PER = 3.0             # falloff relief per body preset
BODY_TIGHT_FLOOR = 2.5           # falloff never drops below this —
                                 # HEAVY stays a ribbon, not a flood
BODY_BAND_TIGHT = 1.5            # falloff relief per band level (orig)
BODY_HUE_STEP = 0.12             # hue step per ribbon (original)
BODY_HUE_WOBBLE = 0.10           # hue wobble amplitude (original)
BODY_HUE_WOBBLE_HZ = 0.13        # hue wobble rate (original)
BODY_SAT = 0.85                  # curtain saturation (original)
BODY_V_GAIN = 2.2                # band brightness gain (raised for
                                 # punchier ribbons; §6 caps hold)
BODY_V_FLOOR = 0.75              # band brightness floor (raised so
                                 # quiet bands still show curtain body)

# --- R RESP: brightness/audio-reactivity (intensity only; the
# curtain geometry is deliberately NOT touched by this dial) ---
RESP_PRESETS = [0.0, 0.3, 0.6, 0.9, 1.2]
                                 # STILL/TICKING/GROOVING/PUMPING/
                                 # OVERDRIVE
RESP_BAND_KICK = 3.0             # extra band->brightness gain at
                                 # resp 1: the main juice lever
RESP_BEAT_KICK = 1.0             # full-curtain flash on each beat
RESP_FLASH_KICK = 1.5            # extra band->brightness while the
                                 # beat envelope is hot (attack feel)
BAND_CURVE = 0.65                # band energy exponent: <1 = ribbons
                                 # light up early (responsive feel),
                                 # 1 = linear, >1 = lazy till loud

# --- sheen (baked-in highlight shimmer; no longer a user dial) ---
SHEEN_WAVE_FREQ = 12.0           # sheen spatial frequency (original)
SHEEN_WAVE_HZ = 1.5              # sheen wave rate (original)
SHEEN_FLOOR = 0.55               # sheen floor (original)
SHEEN_CEIL = 0.45                # sheen swing (original)
SHEEN_EXP = 1.8                  # highlight exponent (original)

# --- T RING: beat-ring gain ---
RING_PRESETS = [0.0, 0.45, 0.9, 1.6]   # OFF/FAINT/PULSE/RIPPLE
RING_BASE = 0.15                 # ring brightness floor (original)
RING_GAIN = 0.55                 # ring gain per preset unit (original)
RING_HZ = 0.5                    # ring expansion rate (original)
RING_RADIUS = 1.2                # ring max radius (original)
RING_SHARP = 14.0                # ring falloff sharpness (original)
RING_HUE_OFFSET = 0.5            # ring hue offset (original)
RING_SAT = 0.7                   # ring saturation (original)

# --- Y DUST: nebula-dust gain ---
DUST_PRESETS = [0.0, 1.0, 2.2, 3.5]   # BARREN/DUSTY/SPARKLY/STORM
DUST_GAIN_MAX = 1.3              # dust brightness multiplier ceiling
                                 # at STORM (pre-soft-saturation)
DUST_LAYERS = 3                  # independent mote fields; each layer
                                 # runs its own cell grid + full
                                 # randomization so nothing repeats
DUST_SCALE_MIN = 18.0            # layer grid scales span this range
DUST_SCALE_STEP = 14.0           # per-layer scale increment
DUST_SIZE_MIN = 0.25             # per-mote size range (squared curve:
DUST_SIZE_RANGE = 0.85           # many tiny, a few fat blobs)
DUST_SPEED_MIN = 0.35            # per-mote wind speed range...
DUST_SPEED_RANGE = 1.9           # ...so streams lap each other
DUST_TWINK_HZ = 1.2              # twinkle rate ceiling
DUST_BRIGHT_LO = 0.55            # per-mote brightness range floor
DUST_BRIGHT_RANGE = 0.45
DUST_RISE = 0.10                 # slow buoyant rise added to wind
DUST_STREAK = 1.6                # horizontal stretch of motes along
                                 # the wind (loose comet-tail feel)
DUST_SWIRL = 0.22                # audio-driven swirl: how far the
                                 # whole field bends with the beat
DUST_HUE_SCALE = 7.0             # coarse hue patches (coarser reads as
                                 # nebula gas, not noise)
DUST_HUE_WANDER = 0.20           # per-mote hue offset range
DUST_SAT = 0.55                  # dust saturation (original)
DUST_RMS_FLOOR = 0.3             # rms response floor (original)
DUST_RMS_GAIN = 1.0              # rms response gain (original)

# --- ambience / global (originals) ---
CORE_GLOW_HUE = 0.15             # center glow hue offset (original)
CORE_GLOW_SAT = 0.6              # center glow saturation (original)
CORE_GLOW_RAD = 4.5              # center glow falloff (original)
CORE_GLOW_BASE = 0.10            # center glow floor (original)
CORE_GLOW_GAIN = 0.75            # center glow gain (original)
MASTER_LO = 0.65                 # master dim floor (original)
MASTER_GAIN = 0.55               # master rms gain (original)
HUE_DRIFT = 0.01                 # slow global hue drift (original)

# --- anti-blowout (scenes.md §6) ---
CURTAIN_CEILING = 3.2            # per-curtain value cap before the
                                 # soft-sat: high so beat flashes and
                                 # band flares keep climbing; the
                                 # shoulder still stops white
DUST_CEILING = 1.8               # dust value cap (same soft-sat)
SHOULDER_GAIN = 0.38             # global soft-shoulder strength;
                                 # higher = stronger roll-off near white

# --- W recolor ---
SCHEME_SOLID = 0.0
SCHEME_GRADIENT = 1.0
GRADIENT_SWEEP = 0.30            # gradient hue sweep across x

OPTS = [
    {"name": "FLOW",
     "labels": ["DRIFT", "CRUISE", "SWIFT", "RUSH"],
     "values": [0.0, 1.0, 2.0, 3.0]},                       # slot 0 (Q)
    {"name": "RECOLOR", "labels": ["-"], "values": [0.0]},  # W action
    {"name": "BODY",
     "labels": ["SILK", "FULL", "PLUSH", "HEAVY"],
     "values": [0.0, 1.0, 2.0, 3.0]},                       # slot 2 (E)
    {"name": "RESP",
     "labels": ["STILL", "TICKING", "GROOVING", "PUMPING",
                "OVERDRIVE"],
     "values": [0.0, 1.0, 2.0, 3.0, 4.0]},                  # slot 3 (R)
    {"name": "RING",
     "labels": ["OFF", "FAINT", "PULSE", "RIPPLE"],
     "values": [0.0, 1.0, 2.0, 3.0]},                       # slot 4 (T)
    {"name": "DUST",
     "labels": ["BARREN", "DUSTY", "SPARKLY", "STORM"],
     "values": [0.0, 1.0, 2.0, 3.0]},                       # slot 5 (Y)
]

# ACTIONS keys must be pyglet key SYMBOLS (ints), not name strings.
ACTIONS = {K.W: "action_recolor"}

_GLSL_DEFS = """
#define FLOW_PRESET      %.3f
#define FLOW_BASE        %.3f
#define FLOW_GAIN        %.3f
#define FLOW_CURVE_MIN   %.3f
#define FLOW_CURVE_STEP  %.3f
#define FLOW_SPEED_MIN   %.3f
#define FLOW_SPEED_STEP  %.3f
#define FLOW_PHASE_STEP  %.3f
#define FLOW_YC_SCALE    %.3f
#define FLOW_ENVELOPE_LO %.3f
#define FLOW_ENVELOPE_HI %.3f
#define FLOW_Y_SPREAD    %.3f
#define FLOW_Y_CENTER    %.3f
#define FLOW_WARP        %.3f
#define FLOW_WARP_SCALE  %.3f
#define FLOW_WARP_DRIFT  %.3f
#define BODY_PRESET      %.3f
#define BODY_TIGHT       %.3f
#define BODY_TIGHT_PER   %.3f
#define BODY_TIGHT_FLOOR %.3f
#define BODY_BAND_TIGHT  %.3f
#define BODY_HUE_STEP    %.3f
#define BODY_HUE_WOBBLE  %.3f
#define BODY_HUE_WOB_HZ  %.3f
#define BODY_SAT         %.3f
#define BODY_V_GAIN      %.3f
#define BODY_V_FLOOR     %.3f
#define RESP_BAND_KICK   %.3f
#define RESP_BEAT_KICK   %.3f
#define RESP_FLASH_KICK  %.3f
#define BAND_CURVE       %.3f
#define SHEEN_WAVE_FREQ  %.3f
#define SHEEN_WAVE_HZ    %.3f
#define SHEEN_FLOOR      %.3f
#define SHEEN_CEIL       %.3f
#define SHEEN_EXP        %.3f
#define RING_PRESET      %.3f
#define RING_BASE        %.3f
#define RING_GAIN        %.3f
#define RING_HZ          %.3f
#define RING_RADIUS      %.3f
#define RING_SHARP       %.3f
#define RING_HUE_OFF     %.3f
#define RING_SAT         %.3f
#define DUST_GAIN_MAX    %.3f
#define DUST_LAYERS      %.0f
#define DUST_SCALE_MIN   %.3f
#define DUST_SCALE_STEP  %.3f
#define DUST_SIZE_MIN    %.3f
#define DUST_SIZE_RANGE  %.3f
#define DUST_SPEED_MIN   %.3f
#define DUST_SPEED_RANGE %.3f
#define DUST_TWINK_HZ    %.3f
#define DUST_BRIGHT_LO   %.3f
#define DUST_BRIGHT_RNG  %.3f
#define DUST_RISE        %.3f
#define DUST_STREAK      %.3f
#define DUST_SWIRL       %.3f
#define DUST_HUE_SCALE   %.3f
#define DUST_HUE_WANDER  %.3f
#define DUST_SAT         %.3f
#define DUST_RMS_FLOOR   %.3f
#define DUST_RMS_GAIN    %.3f
#define CORE_GLOW_HUE    %.3f
#define CORE_GLOW_SAT    %.3f
#define CORE_GLOW_RAD    %.3f
#define CORE_GLOW_BASE   %.3f
#define CORE_GLOW_GAIN   %.3f
#define MASTER_LO        %.3f
#define MASTER_GAIN      %.3f
#define HUE_DRIFT        %.3f
#define CURTAIN_CEILING  %.3f
#define DUST_CEILING     %.3f
#define SHOULDER_GAIN    %.3f
#define GRADIENT_SWEEP   %.3f
""" % (FLOW_PRESETS[0], FLOW_BASE, FLOW_GAIN, FLOW_CURVE_MIN,
       FLOW_CURVE_STEP, FLOW_SPEED_MIN, FLOW_SPEED_STEP,
       FLOW_PHASE_STEP, FLOW_YC_SCALE, FLOW_ENVELOPE_LO,
       FLOW_ENVELOPE_HI, FLOW_Y_SPREAD, FLOW_Y_CENTER, FLOW_WARP,
       FLOW_WARP_SCALE, FLOW_WARP_DRIFT, BODY_PRESETS[0], BODY_TIGHT,
       BODY_TIGHT_PER, BODY_TIGHT_FLOOR, BODY_BAND_TIGHT, BODY_HUE_STEP,
       BODY_HUE_WOBBLE, BODY_HUE_WOBBLE_HZ, BODY_SAT, BODY_V_GAIN,
       BODY_V_FLOOR, RESP_BAND_KICK, RESP_BEAT_KICK, RESP_FLASH_KICK,
       BAND_CURVE, SHEEN_WAVE_FREQ, SHEEN_WAVE_HZ, SHEEN_FLOOR,
       SHEEN_CEIL, SHEEN_EXP, RING_PRESETS[0],
       RING_BASE, RING_GAIN, RING_HZ, RING_RADIUS, RING_SHARP,
       RING_HUE_OFFSET, RING_SAT, DUST_GAIN_MAX, DUST_LAYERS,
       DUST_SCALE_MIN, DUST_SCALE_STEP, DUST_SIZE_MIN, DUST_SIZE_RANGE,
       DUST_SPEED_MIN, DUST_SPEED_RANGE, DUST_TWINK_HZ, DUST_BRIGHT_LO,
       DUST_BRIGHT_RANGE, DUST_RISE, DUST_STREAK, DUST_SWIRL,
       DUST_HUE_SCALE, DUST_HUE_WANDER, DUST_SAT, DUST_RMS_FLOOR,
       DUST_RMS_GAIN, CORE_GLOW_HUE, CORE_GLOW_SAT, CORE_GLOW_RAD,
       CORE_GLOW_BASE, CORE_GLOW_GAIN, MASTER_LO, MASTER_GAIN,
       HUE_DRIFT, CURTAIN_CEILING, DUST_CEILING, SHOULDER_GAIN,
       GRADIENT_SWEEP)

FRAG_SRC = """
#version 330
""" + INTERACT_UNIFORMS + """
uniform float u_flow;      // Q: drift speed preset
uniform float u_body;      // E: thickness preset
uniform float u_resp;      // R: responsiveness level (0..1.2)
uniform float u_ring;      // T: beat-ring gain
uniform float u_dust;      // Y: sparkle gain
uniform float u_scheme;    // W: 0 solid / 1 gradient hue scheme
uniform float u_hueRoll;   // W: random hue base per recolor press
in  vec2 v_uv;
out vec4 frag;
""" + COMMON_GLSL + _GLSL_DEFS + """

// every mote rolls its own dice: size, speed, brightness, twinkle.
// tm arrives as a parameter: helpers live above main(), so they
// cannot read main()'s locals.
float moteCell(vec2 g, float layer, float tm,
               out float rndHue, out float bright) {
    vec2 cell = floor(g);
    // independent hashes per cell — the old version reused one
    vec2 offs = vec2(hash21(cell + layer * 17.31 + u_seed),
                     hash21(cell * 1.79 + layer * 43.7 + u_seed));
    float sizeR = hash21(cell * 2.33 + layer * 71.3 + u_seed);
    float spdR  = hash21(cell * 3.71 + layer * 97.1 + u_seed);
    float brtR  = hash21(cell * 5.19 + layer * 131.7 + u_seed);
    rndHue  = hash21(cell * 7.93 + layer * 211.3 + u_seed);
    bright  = DUST_BRIGHT_LO + DUST_BRIGHT_RNG * brtR;
    float size  = DUST_SIZE_MIN
                + DUST_SIZE_RANGE * sizeR * sizeR;   // many small,
                                                     // a few fat blobs
    float speedM = DUST_SPEED_MIN + DUST_SPEED_RANGE * spdR;
    // irregular seat inside the cell + slow individual bobbing
    float bob = sin(tm * (0.3 + 0.5 * offs.y) * speedM
                    + offs.x * 6.28) * size * 0.4;
    vec2 ctr = cell + 0.15 + 0.7 * offs
             + vec2(0.0, bob);
    vec2 dd = g - ctr;
    // comet-tail: motes smear along their own direction of travel
    dd.x /= DUST_STREAK * (0.5 + spdR);
    return exp(-dot(dd, dd) / (size * size));
}

// dust field: three non-uniform layers bent by an audio swirl.
// p, tm and fieldSpeed are parameters for the same reason as above.
// Uses the shared rot(a) helper from COMMON_GLSL.
float dustField(vec2 p, float tm, float fieldSpeed,
                out float hueOff, out float bright) {
    float motes = 0.0;
    hueOff = 0.0;
    bright = 0.0;
    // swirl bends the whole sampling domain with the beat + rms, so
    // STORM visibly churns with the music instead of scrolling flat
    float bend = (u_rms * DUST_RMS_GAIN + DUST_RMS_FLOOR) * DUST_SWIRL;
    float ang = bend * sin(tm * 0.4 + p.y * 1.7
                           + fbm(vec3(p * 2.0, tm * 0.25)) * 4.0);
    mat2 swirl = rot(ang);
    for (int L = 0; L < int(DUST_LAYERS); L++) {
        float fl = float(L);
        float scale = DUST_SCALE_MIN + DUST_SCALE_STEP * fl;
        float windX = tm * (0.05 + 0.07 * fl) * fieldSpeed;
        vec2 g = swirl * ((p + vec2(windX, -tm * DUST_RISE)) * scale);
        float h = 0.0;
        float b = 0.0;
        float m = moteCell(g, fl, tm, h, b);
        // near/far parallax: farther layers are dimmer and slower
        float depth = mix(1.0, 0.45, fl / max(DUST_LAYERS - 1.0, 1.0));
        float twinkle = 0.35 + 0.65 * (0.5 + 0.5
                    * sin(tm * DUST_TWINK_HZ * (0.5 + fl * 0.6)
                          + h * 6.28));
        float add = m * b * twinkle * depth;
        if (add > motes) {          // strongest layer owns hue/bright
            motes = add;
            hueOff = (h - 0.5) * 2.0 * DUST_HUE_WANDER;
            bright = b;
        } else {
            motes += add * 0.3;
        }
    }
    return motes;
}

void main() {
    float t = u_time;
    vec2 uv = v_uv - 0.5;
    uv.x *= u_res.x / u_res.y;

    float speed = u_s[0] * (FLOW_BASE + FLOW_GAIN * u_flow);
    float resp = u_resp;
    float hueA = u_hueRoll + u_s[1] + t * HUE_DRIFT;
    float glow = u_s[3] * 1.3;

    vec3 col = vec3(0.0);

    // five curtains, each bound to its own frequency band (invariant)
    for (int i = 0; i < 5; i++) {
        float fi = float(i);
        float band = u_ch[i] * u_amt[i];
        // geometry is deliberately untouched by RESP: the curtain
        // keeps its shape; only brightness reacts below
        float yc = FLOW_YC_SCALE
                 * sin(uv.x * (FLOW_CURVE_MIN + FLOW_CURVE_STEP * fi)
                       + t * (FLOW_SPEED_MIN + FLOW_SPEED_STEP * fi)
                         * speed
                       + fi * FLOW_PHASE_STEP)
                 * (FLOW_ENVELOPE_LO + FLOW_ENVELOPE_HI * band)
                 + FLOW_Y_CENTER - FLOW_Y_SPREAD * fi;
        float d = uv.y - yc
                - FLOW_WARP * fbm(vec3(uv.x * FLOW_WARP_SCALE, fi,
                                       t * FLOW_WARP_DRIFT));
        float tight = max(BODY_TIGHT - BODY_TIGHT_PER * u_body
                          - BODY_BAND_TIGHT * band, BODY_TIGHT_FLOOR);
        float body = exp(-abs(d) * tight);
        // sheen: baked-in travelling highlights, no longer a dial
        float sheenWave = 0.5 + 0.5
            * sin(uv.x * SHEEN_WAVE_FREQ + t * SHEEN_WAVE_HZ + fi);
        float sheenVal = SHEEN_FLOOR
              + SHEEN_CEIL * pow(sheenWave, SHEEN_EXP);
        // W scheme: gradient sweeps hue across x; solid is uniform
        float hue = fract(hueA + BODY_HUE_STEP * fi
                        + BODY_HUE_WOBBLE * sin(t * BODY_HUE_WOB_HZ
                                                + fi * 2.3)
                        + u_scheme * uv.x * GRADIENT_SWEEP);
        // intensity chain (RESP acts here and ONLY here):
        //   1. band energy passes through BAND_CURVE, a sub-1
        //      exponent so even medium bands light up brightly
        //   2. RESP_BAND_KICK scales band->brightness with the dial
        //   3. RESP_BEAT_KICK flashes every curtain on each beat
        //   4. RESP_FLASH_KICK adds attack: band gain boosted while
        //      the beat envelope is hot, so hits pop, sustain settles
        float bandE = pow(band, BAND_CURVE)
                    * (1.0 + resp * RESP_BAND_KICK
                            + u_beat * resp * RESP_FLASH_KICK);
        float vRaw = body
                   * (BODY_V_FLOOR + BODY_V_GAIN * bandE)
                   * sheenVal * glow
                   * (1.0 + resp * RESP_BEAT_KICK * u_beat);
        // per-curtain soft saturation (§6): value tops out at
        // CURTAIN_CEILING and rolls off smoothly, so beat flashes
        // bloom richly instead of clipping to white
        float vSat = CURTAIN_CEILING * vRaw
                   / (CURTAIN_CEILING + vRaw);
        vec3 term = hsv(hue, BODY_SAT, vSat);
        col += term / (1.0 + max(max(term.r, term.g), term.b));
    }

    float r = length(uv);

    // nebula dust: randomized motes churning with the audio (STORM)
    float huePatch = hash21(floor((uv + vec2(t * 0.02 * speed, 0.0))
                                  * DUST_HUE_SCALE) + u_seed);
    float hueOff = 0.0;
    float bright = 0.0;
    float motes = dustField(uv, t, speed, hueOff, bright);
    float dRaw = motes * DUST_GAIN_MAX * u_dust
               * (DUST_RMS_FLOOR + DUST_RMS_GAIN * u_rms);
    float dSat = DUST_CEILING * dRaw / (DUST_CEILING + dRaw);
    col += hsv(fract(hueA + huePatch * 0.1 + hueOff),
               DUST_SAT,
               dSat);

    // soft expanding ring rides T (beat-driven, capped below flash)
    float ringPh = fract(t * RING_HZ);
    col += hsv(fract(hueA + RING_HUE_OFF), RING_SAT,
               exp(-abs(r - ringPh * RING_RADIUS) * RING_SHARP)
               * (RING_BASE + RING_GAIN * u_ring) * u_beat);

    col += hsv(fract(hueA + CORE_GLOW_HUE), CORE_GLOW_SAT,
               exp(-r * CORE_GLOW_RAD)
               * (CORE_GLOW_BASE + CORE_GLOW_GAIN * u_body));

    col *= MASTER_LO + MASTER_GAIN * u_rms;

    // global soft shoulder (§6): nothing can reach white
    col = col / (1.0 + SHOULDER_GAIN
                 * max(max(col.r, col.g), col.b));

    frag = vec4(clamp(col, vec3(0.0), vec3(0.92)), 1.0);
}
"""

class RibbonsScene(Scene):
    scene_id = "ribbons"
    display_name = "Nebula Ribbons"
    default_params = (1.0, 0.05, 0.5, 1.1)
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
        e = int(round(app.mode_value(2))) % len(BODY_PRESETS)
        self._set(prog, "u_body", BODY_PRESETS[e])
        r = int(round(app.mode_value(3))) % len(RESP_PRESETS)
        self._set(prog, "u_resp", RESP_PRESETS[r])
        ti = int(round(app.mode_value(4))) % len(RING_PRESETS)
        self._set(prog, "u_ring", RING_PRESETS[ti])
        y = int(round(app.mode_value(5))) % len(DUST_PRESETS)
        self._set(prog, "u_dust", DUST_PRESETS[y])
        self._set(prog, "u_scheme", self.scheme)
        self._set(prog, "u_hueRoll", self.hue_roll)