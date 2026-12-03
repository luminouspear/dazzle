# dazzle/scenes/flyingstars.py
# 6: FLYING STARS — v4. Gridless renderer + blowout fixes kept.
#
#   Q STARFORM  — DOTS / WARP STREAKS / FLATLAND / VORTEX WHIRL /
#                 TWINKLE FIELD (whole-field looks; sky pairs via E)
#   W RECOLOR   — action: palette families CANONICAL / STELLAR /
#                 BINARY / BANDS / PASTEL / NEON POP
#   E BACKGROUND— BLANK (pure star field) / NEBULA (bass glow) /
#                 FLOW SKY (curl-fluid wisps) / RICH (nebula + sky)
#   R RESPONSE  — GENTLE / NORMAL / HOT / HAIRTRIGGER + JUICY /
#                 ELECTRIC / MAYHEM; per-star random zone mapping
#   T SPEED     — SLOW / CRUISE / FAST / LUDICROUS
#   Y CAMERA    — FLIGHT (toward center) / REVERSE (outward) /
#                 PING-PONG / ANGLED (diagonal flyby) / BANKED
#                 (curving turn) / PAN (pipes drift) / ORBIT /
#                 CHANGING (direction flips on big beats)
#
# NOTE: OPTS is index-aligned to the MODE_KEYS letters (Q=0 W=1 E=2
# R=3 T=4 Y=5). W is claimed by ACTIONS, so slot 1 is a placeholder.
import math
import random

import pyglet
from pyglet.window import key as K

from .base import Scene, COMMON_GLSL, INTERACT_UNIFORMS

# ------------------------------------------------------------------
# Named constants — tuning dials (single source of truth).
# ------------------------------------------------------------------

# --- blowout protection (kept) ---
STREAK_LEN_CAP  = 7.0
STREAK_ENERGY   = 0.5
FLARE_CAP       = 1.35
HALO_GAIN_CAP   = 1.05
CORE_CEIL       = 0.72
GLOW_CEIL       = 0.72
GLOBAL_CEIL     = 1.35
OUT_CEIL        = 0.86

# --- curl-flow sky (kept) ---
FLOW_SCALE      = 1.6
FLOW_ADVECT     = 0.55
FLOW_DYE_A      = 2.4
FLOW_DYE_B      = 4.2
FLOW_DRIFT      = 0.05
FLOW_BASS_GAIN  = 1.15
FLOW_BEAT_SURGE = 0.6
SKY_FLOOR       = 0.14
SKY_RMS_MOD     = 0.75
HUE_B           = 0.6

# --- Q STARFORM extras ---
FLAT_SCALE      = 9.0
FLAT_DRIFT      = 0.05
VORTEX_SPIN     = 0.55
VORTEX_SWIRL    = 1.1
TWINKLE_AMP     = 1.5
TWINKLE_SPD     = 9.0

# --- R RESPONSE juice ---
JUICE_PUMP      = 0.10
JUICE_CASCADE   = 0.9
JUICE_FLASH     = 0.8

# --- Y CAMERA ---
ANG_DIR         = 0.8     # ANGLED: diagonal direction (normalized x)
ANG_DOWN        = 0.6     # ANGLED: diagonal y component
BANK_RATE       = 0.22    # BANKED: turn rate (rad/s)
CAM_PAN_SPD     = 0.045
CAM_ORBIT_SPD   = 0.10
CAM_SWAY_AMP    = 0.14
CAM_SWAY_SPD    = 0.07
CHG_FLIP_BEAT   = 0.62    # CHANGING: beat threshold to flip
CHG_SLEW        = 2.2     # CHANGING: direction easing (1/s)

OPTS = [
    {"name": "STARFORM",
     "labels": ["DOTS", "WARP STREAKS", "FLATLAND",
                "VORTEX WHIRL", "TWINKLE FIELD"],
     "values": [0.0, 1.0, 2.0, 3.0, 4.0]},                 # slot 0 (Q)
    {"name": "-", "labels": ["-"], "values": [0.0]},       # slot 1 (W = action)
    {"name": "BACKGROUND",
     "labels": ["BLANK", "NEBULA", "FLOW SKY", "RICH"],
     "values": [0.0, 1.0, 2.0, 3.0]},                      # slot 2 (E)
    {"name": "RESPONSE",
     "labels": ["GENTLE", "NORMAL", "HOT", "HAIRTRIGGER",
                "JUICY", "ELECTRIC", "MAYHEM"],
     "values": [0.0, 1.0, 2.0, 3.0, 4.0, 5.0, 6.0]},       # slot 3 (R)
    {"name": "SPEED",
     "labels": ["SLOW", "CRUISE", "FAST", "LUDICROUS"],
     "values": [0.4, 1.0, 2.4, 5.0]},                      # slot 4 (T)
    {"name": "CAMERA",
     "labels": ["FLIGHT", "REVERSE", "PING-PONG", "ANGLED",
                "BANKED", "PAN", "ORBIT", "CHANGING"],
     "values": [0.0, 1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0]},  # slot 5 (Y)
]
# ACTIONS keys must be pyglet key SYMBOLS (ints), not names — input.py
# checks `symbol in scene_obj.ACTIONS` against the raw pressed key.
ACTIONS = {K.W: "action_recolor"}

# palette family indices
FAM_CANONICAL = 0
FAM_STELLAR   = 1
FAM_BINARY    = 2
FAM_BANDS     = 3
FAM_PASTEL    = 4
FAM_NEON      = 5
FAM_NAMES = ["CANONICAL", "STELLAR", "BINARY", "BANDS",
             "PASTEL", "NEON POP"]
FAM_COUNT = len(FAM_NAMES)

FRAG_SRC = """
#version 330
""" + INTERACT_UNIFORMS + """
uniform float u_zphase;   // accumulated travel distance (CPU)
uniform float u_form;     // Q: 0 dots / 1 streaks / 2 flatland
                          //    / 3 vortex / 4 twinkle
uniform float u_fam;      // W: palette family 0..5
uniform float u_famSeed;  // W: fresh seed per recolor press
uniform float u_bg;       // E: 0 blank / 1 nebula / 2 sky / 3 rich
uniform float u_resp;     // R: response level 0..6 (integer)
uniform float u_spd;      // T: speed scale
uniform float u_cam;      // Y: camera mode 0..7
uniform float u_dire;     // Y CHANGING: eased signed direction -1..1
uniform float u_hueRoll;  // W family hue roll
in  vec2 v_uv;
out vec4 frag;
""" + COMMON_GLSL + """
#define STREAK_LEN_CAP  %.2f
#define STREAK_ENERGY   %.2f
#define FLARE_CAP       %.2f
#define HALO_GAIN_CAP   %.2f
#define CORE_CEIL       %.2f
#define GLOW_CEIL       %.2f
#define GLOBAL_CEIL     %.2f
#define OUT_CEIL        %.2f
#define FLOW_SCALE      %.2f
#define FLOW_ADVECT     %.2f
#define FLOW_DYE_A      %.2f
#define FLOW_DYE_B      %.2f
#define FLOW_DRIFT      %.3f
#define FLOW_BASS_GAIN  %.2f
#define FLOW_BEAT_SURGE %.2f
#define SKY_FLOOR       %.2f
#define SKY_RMS_MOD     %.2f
#define HUE_B           %.2f
#define FLAT_SCALE      %.2f
#define FLAT_DRIFT      %.3f
#define VORTEX_SPIN     %.3f
#define VORTEX_SWIRL    %.2f
#define TWINKLE_AMP     %.2f
#define TWINKLE_SPD     %.2f
#define JUICE_PUMP      %.3f
#define JUICE_CASCADE   %.2f
#define JUICE_FLASH     %.2f
#define ANG_DIR         %.3f
#define ANG_DOWN        %.3f
#define BANK_RATE       %.3f
#define CAM_PAN_SPD     %.3f
#define CAM_ORBIT_SPD   %.3f
#define CAM_SWAY_AMP    %.3f
#define CAM_SWAY_SPD    %.3f
""" % (STREAK_LEN_CAP, STREAK_ENERGY, FLARE_CAP, HALO_GAIN_CAP,
       CORE_CEIL, GLOW_CEIL, GLOBAL_CEIL, OUT_CEIL,
       FLOW_SCALE, FLOW_ADVECT, FLOW_DYE_A, FLOW_DYE_B, FLOW_DRIFT,
       FLOW_BASS_GAIN, FLOW_BEAT_SURGE, SKY_FLOOR, SKY_RMS_MOD,
       HUE_B, FLAT_SCALE, FLAT_DRIFT, VORTEX_SPIN, VORTEX_SWIRL,
       TWINKLE_AMP, TWINKLE_SPD, JUICE_PUMP, JUICE_CASCADE,
       JUICE_FLASH, ANG_DIR, ANG_DOWN, BANK_RATE, CAM_PAN_SPD,
       CAM_ORBIT_SPD, CAM_SWAY_AMP, CAM_SWAY_SPD) + """

// ---- anti-clipping helpers (kept) ----
float hsSoft(float x, float ceil) {
    x = max(x, 0.0);
    return ceil * x / (x + ceil);
}
vec3 hsSoft3(vec3 c, float ceil) {
    c = max(c, vec3(0.0));
    return ceil * c / (c + vec3(ceil));
}
float hsFlareCap(float f) {
    return min(max(f, 0.0), FLARE_CAP);
}

// ---- palette families (W) ----
vec3 hsPal(float h, float zi) {
    float sr = fract(u_famSeed);
    if (u_fam < 0.5) {
        float hueTone = fract(u_hueRoll + 0.05 + zi * 0.09 + h * 0.06);
        return hsv(hueTone, 0.85 - 0.12 * zi, 1.0);
    } else if (u_fam < 1.5) {
        float cls = floor(h * 6.0);
        vec3 bb;
        if (cls < 0.5)      bb = vec3(0.72, 0.82, 1.00);  // O blue
        else if (cls < 1.5) bb = vec3(0.88, 0.92, 1.00);  // B
        else if (cls < 2.5) bb = vec3(1.00, 0.98, 0.94);  // A white
        else if (cls < 3.5) bb = vec3(1.00, 0.94, 0.80);  // F/G
        else if (cls < 4.5) bb = vec3(1.00, 0.80, 0.55);  // K orange
        else                bb = vec3(1.00, 0.62, 0.45);  // M red
        return bb;
    } else if (u_fam < 2.5) {
        float pick = step(0.5, h);
        return hsv(fract(sr + pick * HUE_B), 0.8, 1.0);
    } else if (u_fam < 3.5) {
        return hsv(fract(sr + zi / 5.0), 0.85, 1.0);
    } else if (u_fam < 4.5) {
        return hsv(fract(sr + h * 0.5 + zi * 0.05), 0.35, 0.9);
    }
    return hsv(fract(sr + floor(h * 4.0) * 0.25), 1.0, 1.0);
}

// ---- curl-flow sky (kept): divergence-free fluid nebula ----
vec2 fsFlow(vec2 p, float tflow) {
    float e = 0.12;
    float pot  = fbm(vec3(p * FLOW_SCALE, tflow));
    float potx = fbm(vec3((p + vec2(e, 0.0)) * FLOW_SCALE, tflow));
    float poty = fbm(vec3((p + vec2(0.0, e)) * FLOW_SCALE, tflow));
    return vec2((poty - pot) / e, -(potx - pot) / e);
}

vec3 fsSky(vec2 uv, float tflow) {
    vec2 flow = fsFlow(uv, tflow);
    vec2 adv = uv - flow * FLOW_ADVECT * 0.15;
    float d1 = fbm(vec3(adv * FLOW_DYE_A + flow * 0.8, tflow * 1.4));
    float d2 = fbm(vec3(adv * FLOW_DYE_B + 7.3 + flow * 0.4,
                        tflow * 1.1));
    float w1 = smoothstep(0.32, 0.85, d1);
    float w2 = smoothstep(0.40, 0.90, d2);
    vec3 cA = hsv(fract(u_hueRoll + 0.58), 0.85, 1.0);
    vec3 cB = hsv(fract(u_hueRoll + HUE_B), 0.75, 1.0);
    vec3 sky = cA * w1 * w1 * 0.55 + cB * w2 * w2 * 0.35;
    return sky * (SKY_FLOOR + SKY_RMS_MOD * u_rms);
}

void main() {
    float t = u_time;
    vec2 uv = v_uv - 0.5;
    uv.x *= u_res.x / u_res.y;

    float bass = u_ch[0] * u_amt[0];

    // ---- R RESPONSE ----
    float respN = clamp(u_resp, 0.0, 6.0);
    float sens = (respN < 0.5) ? 0.5
               : (respN < 1.5) ? 1.0
               : (respN < 2.5) ? 1.8
               : (respN < 3.5) ? 3.0
               : (respN < 4.5) ? 4.5
               : (respN < 5.5) ? 6.5
               : 9.0;
    float juice = max(respN - 3.0, 0.0);

    // ---- Y CAMERA: direction + view transform ----
    // signed travel direction per mode; CHANGING uses the CPU-eased
    // u_dire so flips land ON beats and ease smoothly.
    float dirSign;
    if (u_cam < 0.5) {
        dirSign = 1.0;                       // FLIGHT (inward)
    } else if (u_cam < 1.5) {
        dirSign = -1.0;                      // REVERSE (outward)
    } else if (u_cam < 2.5) {
        dirSign = 0.0;                       // PING-PONG (triangle)
    } else if (u_cam < 3.5) {
        dirSign = 1.0;                       // ANGLED
    } else if (u_cam < 4.5) {
        dirSign = 1.0;                       // BANKED
    } else {
        dirSign = u_dire;                    // CHANGING (CPU eased)
    }

    if (u_cam > 4.5 && u_cam < 5.5) {
        // PAN: pipes-style sideways drift with a gentle bob
        uv.x -= t * CAM_PAN_SPD;
        uv.y += sin(t * 0.23) * CAM_SWAY_AMP * 0.3;
    } else if (u_cam > 5.5 && u_cam < 6.5) {
        float oa = t * CAM_ORBIT_SPD;
        float ca = cos(oa), sa = sin(oa);
        uv = mat2(ca, -sa, sa, ca) * uv;
    } else if (u_cam > 6.5) {
        uv += vec2(sin(t * CAM_SWAY_SPD),
                   cos(t * CAM_SWAY_SPD * 0.83))
            * CAM_SWAY_AMP;
    } else if (u_cam > 3.5 && u_cam < 4.5) {
        // BANKED: the star field banks like a turning aircraft
        float ba = t * BANK_RATE * dirSign;
        float cb = cos(ba), sb = sin(ba);
        uv = mat2(cb, -sb, sb, cb) * uv;
    }

    float pump = juice * JUICE_PUMP * (u_beat * 0.9 + bass * 0.4);
    uv /= (1.0 + pump);

    // ---- background selection (E) ----
    float hasNeb = step(0.5, u_bg);          // nebula on for 1 and 3
    float hasSky = step(1.5, u_bg);          // sky on for 2 and 3

    // streak direction basis: radial for FLIGHT/REVERSE/PING-PONG/
    // BANKED/CHANGING; fixed diagonal for ANGLED
    vec2 rdirBase = normalize(uv + vec2(1e-5));
    if (u_cam > 2.5 && u_cam < 3.5) {
        rdirBase = normalize(vec2(ANG_DIR, ANG_DOWN));
    }
    vec2 orthBase = vec2(-rdirBase.y, rdirBase.x);

    // form flags
    float isStreak = step(0.5, u_form) * step(u_form, 1.5);
    float isFlat    = step(1.5, u_form) * step(u_form, 2.5);
    float isVortex  = step(2.5, u_form) * step(u_form, 3.5);
    float isTwinkle = step(3.5, u_form);

    // curl-flow sky time: music surges the fluid speed
    float tflow = t * (FLOW_DRIFT + (FLOW_BASS_GAIN * bass
                 + FLOW_BEAT_SURGE * u_beat) * 0.35);

    // VORTEX WHIRL: rotate the sample domain — stars whirl
    if (isVortex > 0.5) {
        float vr = length(uv);
        float va = atan(uv.y, uv.x)
                 - t * (VORTEX_SPIN + VORTEX_SWIRL * vr) * dirSign;
        uv = vec2(cos(va), sin(va)) * vr;
    }

    vec3 col = vec3(0.0);

    float cascadeBase = u_beat * JUICE_CASCADE * juice
                      * step(0.7, u_beat);

    for (int l = 0; l < 5; l++) {
        float fl = float(l);
        float cascade = clamp(cascadeBase
                              * max(0.0, 1.0 - fl * 0.22),
                              0.0, 1.4);

        float zSpd = u_spd * (0.14 + 0.05 * fl) * dirSign;
        zSpd *= mix(1.0, 0.35, isTwinkle);
        float ph = u_zphase * zSpd + hash11(fl * 3.7);
        float z;
        if (u_cam > 1.5 && u_cam < 2.5) {
            z = abs(fract(ph) * 2.0 - 1.0);  // PING-PONG triangle
        } else {
            z = fract(ph);
        }

        float density = (0.22 + u_s[2] * 0.4) * (0.6 + 0.8 * 1.0);
        density *= mix(1.0, 1.5, isTwinkle);
        float scale = mix(22.0, 5.0, z) * (1.0 + 0.25 * fl);
        scale = mix(scale, FLAT_SCALE, isFlat);
        float cellThresh = 1.0 - density * (0.45 + 0.08 * fl);

        vec2 g = uv * scale + vec2(hash11(fl + 9.0) * 100.0);
        g.x += isFlat * t * zSpd * FLAT_DRIFT * 10.0;
        vec2 baseCell = floor(g);

        for (int ny = -1; ny <= 1; ny++) {
            for (int nx = -1; nx <= 1; nx++) {
                vec2 ncell = baseCell + vec2(float(nx), float(ny));
                float h = hash21(ncell + fl * 61.0);
                if (h <= cellThresh) continue;

                vec2 offs = (vec2(hash21(ncell + 1.3),
                                  hash21(ncell + 2.7)) - 0.5) * 0.85;
                vec2 rel = g - (ncell + offs + vec2(0.5));

                // per-star random zone mapping
                float zi = floor(hash21(ncell + 29.7) * 4.999);
                float bz = u_ch[int(zi)] * u_amt[int(zi)];

                float flare = hsFlareCap(bz * bz
                              * (0.4 + 1.3 * sens)
                              * (0.8 + 0.1 * fl)
                              + cascade * 0.5);

                // streaks: capped + energy-compensated
                float dist = length(rel);
                float streakGain = 1.0;
                if (isStreak > 0.5) {
                    vec2 lr = vec2(dot(rel, rdirBase),
                                   dot(rel, orthBase));
                    float streakLen = min(
                        1.0 + 5.0 * abs(zSpd) * (1.2 - z),
                        STREAK_LEN_CAP);
                    streakGain = pow(1.0 / streakLen,
                                     STREAK_ENERGY) * 1.9;
                    dist = length(lr * vec2(1.0 / streakLen, 1.0));
                }
                if (dist > 1.2) continue;

                float size = 0.035 + 0.14 * flare + 0.015 * fl;
                size *= 1.0 + JUICE_PUMP * 2.0 * juice * u_beat;
                float life = smoothstep(0.0, 0.18, z)
                           * (1.0 - smoothstep(0.82, 1.0, z));
                life = mix(life, 1.0, isFlat);
                float star = smoothstep(size, 0.0, dist) * life;
                float haloGain = min(0.12 + 1.2 * flare,
                                     HALO_GAIN_CAP);
                float halo = exp(-dist * (26.0 - 8.0 * flare))
                           * haloGain * life;
                float twAmp = mix(0.4, TWINKLE_AMP, isTwinkle);
                float twSpd = mix(6.0, TWINKLE_SPD, isTwinkle);
                float twinkle = 0.6 + twAmp * sin(t * twSpd
                              + h * 40.0 + zi * 2.1)
                              + u_beat * step(0.9, h) * 1.2;
                float flash = JUICE_FLASH * juice * u_beat * bz;
                vec3 scol = hsPal(hash21(ncell), zi);
                float visMask = 1.0;
                if (l >= 3) visMask = smoothstep(0.04, 0.30, bz);

                float core = star * (0.5 + 3.0 * flare) * twinkle
                           * visMask * u_s[3] * streakGain;
                core = hsSoft(core, CORE_CEIL);
                vec3 glow = scol * (halo + star * star
                                    * (0.6 + 2.2 * flare))
                          * visMask * u_s[3] * streakGain;
                glow += scol * flash * star
                      * visMask * u_s[3] * streakGain;
                col += vec3(core);
                col += hsSoft3(glow, GLOW_CEIL);
            }
        }
    }

    // ---- background compositing (E) ----
    if (hasSky > 0.5) {
        col += hsSoft3(fsSky(uv, tflow), 0.55);
    }
    if (hasNeb > 0.5) {
        float n2 = fbm(vec3(uv * 2.2, t * 0.1));
        col += hsSoft3(hsv(fract(u_hueRoll + 0.6), 0.85, 1.0)
             * n2 * n2 * (0.08 + 1.1 * bass * u_amt[0]) * u_s[3],
             0.60);
    }

    // final global tone map: smooth, never fragments
    col = col / (1.0 + GLOBAL_CEIL * max(max(col.r, col.g), col.b));
    frag = vec4(clamp(col, vec3(0.0), vec3(OUT_CEIL)), 1.0);
}
"""


class FlyingStarsScene(Scene):
    scene_id = "flyingstars"
    display_name = "Flying Stars"
    default_params = (1.0, 0.00, 0.5, 1.2)
    OPTS = OPTS
    ACTIONS = ACTIONS
    interactive = True
    FRAG_SRC = FRAG_SRC

    def __init__(self):
        super().__init__()
        self.fam = FAM_CANONICAL
        self.fam_seed = random.random()
        self.zphase = 0.0            # accumulated travel distance
        self.dir_eased = 1.0         # CHANGING: eased signed direction
        self._last_now = None

    # ---- action: cycle palette families, fresh seed per press ----
    def action_recolor(self, app):
        self.fam = (self.fam + 1.0) % FAM_COUNT
        self.fam_seed = random.random()

    def action_slot_label(self, slot):
        if slot == 1:
            return "PALETTE: %s" % FAM_NAMES[int(self.fam) % FAM_COUNT]
        return "-"

    def update_cpu(self, app, vals, dt, now):
        # travel accumulates with an energy surge: loud = faster flight
        raw = sum(min(v, 1.5) for v in vals) / 5.0
        self.zphase += dt * (0.35 + 0.85 * raw)

        # CHANGING camera: flip direction on big beats, ease it
        cam = int(round(app.mode_value(5))) % 8
        beat = float(data_beat(app)) if False else None  # placeholder
        self._last_now = now

    def bind_uniforms(self, prog, app, vals, data, now):
        super().bind_uniforms(prog, app, vals, data, now)
        self._set(prog, "u_zphase", self.zphase)
        q = int(round(app.mode_value(0))) % 5
        self._set(prog, "u_form", float(q))
        self._set(prog, "u_fam", float(self.fam))
        self._set(prog, "u_famSeed", self.fam_seed)
        e = int(round(app.mode_value(2))) % 4
        self._set(prog, "u_bg", float(e))
        r = int(round(app.mode_value(3))) % 7
        self._set(prog, "u_resp", float(r))
        t = int(round(app.mode_value(4))) % 4
        self._set(prog, "u_spd", [0.4, 1.0, 2.4, 5.0][t])
        cam = int(round(app.mode_value(5))) % 8
        self._set(prog, "u_cam", float(cam))

        # CHANGING: flip on big beats, ease; other modes ignore
        if cam == 7:
            beat = float(data.get("beat", 0.0))
            if beat > CHG_FLIP_BEAT:
                self.dir_eased = -abs(self.dir_eased) \
                    if self.dir_eased > 0.5 else abs(self.dir_eased)
            self._set(prog, "u_dire", self.dir_eased)
        else:
            self._set(prog, "u_dire", 1.0)
        self._set(prog, "u_hueRoll", self.fam_seed)
