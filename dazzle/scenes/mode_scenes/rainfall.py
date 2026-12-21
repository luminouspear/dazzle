# dazzle/scenes/mode_scenes/rainfall.py
#
# BEAT RAIN — top-down lake in the rain. Each detected beat slams one or
# more raindrops into the water. Every drop emits a travelling wave
# train; all drops SUM into a single height field and the water is
# shaded from its gradient, so overlapping wavefronts interfere
# (reinforce/cancel) like real water. Mids/treble sprinkle ambient
# drops between beats. Silence = calm lake with a drifting swell.
#
# CONTROLS:
#   (Q) MODE      [ WAVE TRAIN | DRIFT PAN | COLOR BLOOM ]
#                 WAVE TRAIN — classic beat ripples (each drop may take
#                   on a crown or crater personality)
#                 DRIFT PAN — the camera glides steadily across the
#                   lake; drops land in world space so you drift past
#                   older ripples (slightly denser rain)
#                 COLOR BLOOM — every drop is tinted from the W palette
#                   and the colour bleeds outward from the impact
#   (W) COLOR     [ NIGHT BLUE | NEON CITY | MOONLIGHT | CRIMSON | RANDOM ]
#   (E) WATER     [ MIDNIGHT | MOONLIT | DUSK | ABYSS ] — water tone/light
#   (R) RESPONSE  [ CHILL | NORMAL | HOT | WILD ] — drop amplitude only
#                   (Q owns density)
#   (T) LIGHT     [ NORTH | EAST | SOUTH | WEST ] — specular sun azimuth
#                   (tunable)
#   (Y) SHIMMER   [ MIRROR | SOFT | BUSY | RIPPLED ] — water texture
#                   density (tunable)
#
from ..base import (Scene, COMMON_GLSL, INTERACT_UNIFORMS,
                    standard_opts, MODE, COLOR, BACKGROUND, RESPONSIVENESS,
                    contextual)
import random

# ---- Ripple pool --------------------------------------------------------
MAX_DROPS = 24              # CPU pool size (u_drop[24]); more = denser
DROP_LIFE = 2.6             # seconds a wave train lives
RING_SPEED = 0.42           # wavefront expansion, screen units/sec
RING_DECAY = 1.25           # exponential fade with age (1/sec)

# ---- Wave-train physics (the interfering look) --------------------------
WAVE_K = 55.0               # spatial frequency of crests (rad/unit);
                            # higher = tighter ripple spacing
TRAIN_TRAIL = 0.38          # length of the trailing wake behind the front
SPREAD_DIV = 6.0            # geometric spreading: divide by (1 + r*DIV)
REFRACT_STR = 0.55          # how strongly gradients warp the shimmer
SPEC_POW = 70.0             # specular tightness (higher = tinier glints)
SPEC_GAIN = 0.55            # specular brightness
CREST_GAIN = 0.45           # crest brightening (height -> light)

# ---- Per-drop personalities (folded debug profiles) ---------------------
PERS_CROWN_FRAC = 0.22      # fraction of drops with crown lobes
PERS_CRATER_FRAC = 0.22     # fraction of drops with a crater dip
                            # (rest = plain trains; hashes of drop pos)

# ---- Spawning -----------------------------------------------------------
BEAT_MIN = 0.25             # beat envelope must exceed this (rising edge)
BEAT_DROPS = 4              # max drops spawned per beat gust
AMBIENT_MIN_GAP = 0.30      # fastest ambient sprinkle (seconds)
AMBIENT_BASE_GAP = 1.60     # ambient sprinkle gap in silence
AMBIENT_AMP = 0.30          # ambient drop strength

# ---- Q modes ------------------------------------------------------------
# per-mode density multipliers (Q owns density)
MODE_DENSITY = [1.0, 1.4, 1.0]   # WAVE TRAIN, DRIFT PAN, COLOR BLOOM
PAN_SPEED = 0.055           # DRIFT PAN: camera drift, screen units/sec
PAN_DIR = (0.8, 0.45)       # DRIFT PAN: drift direction (normalised below)

# ---- COLOR BLOOM --------------------------------------------------------
BLOOM_SPREAD = 6.5          # colour falloff from impact centre (1/units)
BLOOM_ADVECT = 0.45         # how far the colour puddle rides the front
BLOOM_GAIN = 0.85           # colour puddle brightness

# ---- Water look ---------------------------------------------------------
SWELL_FREQ = 9.0            # drifting cross-swell frequency (rad/unit)
SWELL_GAIN = 0.028          # cross-swell height contribution
SWELL_SPD = 0.55            # cross-swell phase speed
SHIMMER_SCALE = 2.5         # fbm shimmer density base
BEAT_WATER_PULSE = 0.15     # water beat-pulse cap (flash-safe)

# ---- Look ---------------------------------------------------------------
HUE_SPIN_HZ = 0.05          # RANDOM palette rotation speed
SHOULDER_GAIN = 0.38        # global soft shoulder (contract §5)
OUT_CEIL = 0.90             # nothing clips to pure white (contract §4)
MASTER_GAIN = 0.95

FRAG_SRC = """
#version 330
""" + INTERACT_UNIFORMS + """
out vec4 frag;
in vec2 v_uv;
""" + COMMON_GLSL + """

const float TAU = 6.283185307179586;
const int   NDROP = """ + str(MAX_DROPS) + """;
const float D_LIFE = """ + str(DROP_LIFE) + """;
const float R_SPD = """ + str(RING_SPEED) + """;
const float R_DECAY = """ + str(RING_DECAY) + """;
const float WAVK = """ + str(WAVE_K) + """;
const float TRAIL = """ + str(TRAIN_TRAIL) + """;
const float SPRD = """ + str(SPREAD_DIV) + """;
const float REFR_S = """ + str(REFRACT_STR) + """;
const float SPEC_P = """ + str(SPEC_POW) + """;
const float SPEC_G = """ + str(SPEC_GAIN) + """;
const float CREST_G = """ + str(CREST_GAIN) + """;
const float CR_FR = """ + str(PERS_CROWN_FRAC) + """;
const float CT_FR = """ + str(PERS_CRATER_FRAC) + """;
const float BL_SPR = """ + str(BLOOM_SPREAD) + """;
const float BL_ADV = """ + str(BLOOM_ADVECT) + """;
const float BL_G = """ + str(BLOOM_GAIN) + """;
const float SWL_F = """ + str(SWELL_FREQ) + """;
const float SWL_G = """ + str(SWELL_GAIN) + """;
const float SWL_S = """ + str(SWELL_SPD) + """;
const float SHIM = """ + str(SHIMMER_SCALE) + """;
const float BP_CAP = """ + str(BEAT_WATER_PULSE) + """;
const float HUE_SPIN = """ + str(HUE_SPIN_HZ) + """;
const float SHLD = """ + str(SHOULDER_GAIN) + """;
const float CEIL = """ + str(OUT_CEIL) + """;

uniform vec4 u_drop[""" + str(MAX_DROPS) + """];  // world (x, y, age, amp)
uniform vec2  u_cam;                              // camera world offset

// palette family by index pi; x 0..1 mixes inside family
vec3 pal(float pi, float x, float seed) {
    if (pi < 0.5)      return mix(vec3(0.02,0.05,0.14), vec3(0.45,0.62,0.95), x); // NIGHT BLUE
    else if (pi < 1.5) return mix(vec3(0.05,0.02,0.10), vec3(0.95,0.35,0.85), x)  // NEON CITY
                             + vec3(0.1,0.5,0.9)*x*(1.0-x)*2.0;
    else if (pi < 2.5) return mix(vec3(0.03,0.05,0.09), vec3(0.85,0.92,1.0), x);  // MOONLIGHT
    else if (pi < 3.5) return mix(vec3(0.10,0.01,0.03), vec3(0.95,0.25,0.30), x); // CRIMSON
    return hsv(fract(seed + x*0.6 + u_time*HUE_SPIN), 0.65, 1.0);                 // RANDOM
}

// one drop's contribution to the water HEIGHT at rel = wp - centre
// (wp = world position). Every drop is a travelling wave train; a
// hash-based personality folds the crown/crater debug profiles in.
float drop_h(vec2 rel, float age, float amp, float pers,
             float spdM) {
    float r = length(rel);
    float front = age * spdM;
    float decay = exp(-age * R_DECAY);
    float spread = 1.0 / (1.0 + r * SPRD);      // geometric spreading

    float x = front - r;                        // distance behind front
    if (x < -0.05 || x > TRAIL) return 0.0;
    float env = smoothstep(-0.05, 0.06, x)      // rise at the front
              * smoothstep(TRAIL, 0.10, x);     // taper behind
    float h = amp * decay * spread * env * sin(x * WAVK);

    // folded personalities (hash of drop world position)
    if (pers < CR_FR) {                         // CROWN: radial spike lobes
        float ang = atan(rel.y, rel.x);
        h *= 0.6 + 0.8 * pow(max(cos(ang * 9.0), 0.0), 3.0);
    } else if (pers < CR_FR + CT_FR) {          // CRATER: depression + rim
        h += -0.55 * amp * decay
           * smoothstep(front * 1.3, front * 0.15, r);
    }
    return h;
}

// total water height at world point wp: drops + drifting cross-swell
float height(vec2 wp, float t, float spdM) {
    float h = 0.0;
    for (int i = 0; i < NDROP; i++) {
        vec4 d = u_drop[i];
        if (d.w > 0.001 && d.z < D_LIFE) {
            float pers = hash21(d.xy * 91.7 + u_seed);
            h += drop_h(wp - d.xy, d.z, d.w, pers, spdM);
        }
    }
    // drifting cross-swell: gives the calm lake fluid motion
    h += SWL_G * sin(wp.x * SWL_F + t * SWL_S * 0.7)
                * cos(wp.y * SWL_F * 0.8 - t * SWL_S);
    return h;
}

void main() {
    float t = u_time * clamp(u_s[0], 0.1, 3.0);
    vec2 uv = v_uv;
    uv.x *= u_res.x / u_res.y;                 // aspect-corrected
    vec2 p = uv - vec2(u_res.x / u_res.y, 1.0) * 0.5;   // view-centred
    vec2 wp = p + u_cam;                       // world position

    float cplx = clamp(u_s[2], 0.4, 2.0);
    float spdM = R_SPD * (0.6 + 0.4 * clamp(u_s[0], 0.1, 3.0));
    float mode = u_opt[0];

    // ---- height field and its gradient (in world space) -------------
    float h0 = height(wp, t, spdM);
    const float eps = 0.004;                   // ~2px gradient probe
    float hx = height(wp + vec2(eps, 0.0), t, spdM);
    float hy = height(wp + vec2(0.0, eps), t, spdM);
    vec2 grad = vec2(hx - h0, hy - h0) / eps;
    vec3 nrm = normalize(vec3(-grad, 1.0));

    // ---- water shading ----------------------------------------------
    int tone = int(u_opt[2] + 0.5);
    vec3 deep = vec3(0.004, 0.007, 0.014) + pal(u_opt[1], 0.06, u_seed) * 0.30;
    if (tone == 3) deep *= 0.45;                           // ABYSS

    // shimmer refracted through the local gradient = fluid feel;
    // Y SHIMMER scales texture density
    float shimD = (0.6 + u_opt[5] * 1.6) * (0.7 + cplx);
    vec2 ruv = wp * SHIM * shimD + grad * REFR_S * 4.0
             + vec2(t * 0.10, -t * 0.07);
    float shim = fbm(vec3(ruv, t * 0.10));
    vec3 col = deep * (0.55 + 0.9 * shim);

    if (tone == 2) {                                       // DUSK warmth
        col += pal(u_opt[1], 0.55, u_seed) * 0.10
             * exp(-length(p - vec2(0.0, 0.55)) * 1.6);
    }
    if (tone == 1) {                                       // MOONLIT streak
        col += pal(u_opt[1], 0.7, u_seed) * 0.09
             * exp(-abs(p.x - 0.05) * 3.0) * exp(-abs(p.y) * 1.2)
             * (0.7 + 0.3 * sin(t * 1.3 + p.y * 8.0));
    }

    // wave illumination: crest brightening + specular glint
    col += pal(u_opt[1], 0.78, u_seed) * clamp(h0, -0.3, 1.0) * CREST_G;

    // T LIGHT: specular sun azimuth (tunable via arrows)
    float az = u_opt[4] * TAU;
    vec3 L = normalize(vec3(cos(az) * 0.55, sin(az) * 0.55, 0.65));
    vec3 V = vec3(0.0, 0.0, 1.0);
    float spec = pow(max(dot(nrm, normalize(L + V)), 0.0), SPEC_P);
    col += vec3(0.9, 0.95, 1.0) * spec * SPEC_G;

    // COLOR BLOOM mode (Q=2): per-drop palette puddles
    if (mode > 1.5) {
        vec3 bl = vec3(0.0);
        for (int i = 0; i < NDROP; i++) {
            vec4 d = u_drop[i];
            if (d.w > 0.001 && d.z < D_LIFE) {
                vec2 rel = wp - d.xy;
                float r = length(rel);
                float front = d.z * spdM;
                float puddle = 0.10 + front * BL_ADV;
                float w = exp(-max(r - puddle, 0.0) * BL_SPR)
                        * exp(-d.z * R_DECAY) * d.w;
                bl += pal(u_opt[1], hash21(d.xy * 57.3), u_seed) * w;
            }
        }
        col += bl * BL_G;
    }

    // water breathes gently with the main beat
    col *= 1.0 + pow(u_beat, 1.5) * BP_CAP;

    // hue param: luma-axis rotation, 0.0 = authored palette
    float hrot = clamp(u_s[1], 0.0, 1.0) * TAU * 0.25;
    float lum = dot(col, vec3(0.299, 0.587, 0.114));
    col = vec3(
        lum + (col.r - lum) * cos(hrot) - (col.g - lum) * sin(hrot),
        lum + (col.r - lum) * sin(hrot) + (col.g - lum) * cos(hrot),
        col.b);

    col *= MASTER_GAIN_PLACEHOLDER * clamp(u_s[3], 0.3, 2.0);
    col = col / (1.0 + SHLD * max(max(col.r, col.g), col.b));
    frag = vec4(clamp(col, vec3(0.0), vec3(CEIL)), 1.0);
}
""".replace("MASTER_GAIN_PLACEHOLDER", str(MASTER_GAIN))

Q_LABELS = ["WAVE TRAIN", "DRIFT PAN", "COLOR BLOOM"]
Q_VALUES = [0.0, 1.0, 2.0]
W_LABELS = ["NIGHT BLUE", "NEON CITY", "MOONLIGHT", "CRIMSON", "RANDOM"]
W_VALUES = [0.0, 1.0, 2.0, 3.0, 4.0]
E_LABELS = ["MIDNIGHT", "MOONLIT", "DUSK", "ABYSS"]
E_VALUES = [0.0, 1.0, 2.0, 3.0]
LT_LABELS = ["NORTH", "EAST", "SOUTH", "WEST"]
LT_VALUES = [0.0, 0.25, 0.5, 0.75]
SH_LABELS = ["MIRROR", "SOFT", "BUSY", "RIPPLED"]
SH_VALUES = [0.0, 0.33, 0.66, 1.0]


class RainfallScene(Scene):
    scene_id = "rainfall"
    display_name = "Beat Rain"
    FRAG_SRC = FRAG_SRC
    default_params = (1.0, 0.6, 0.5, 1.0)

    OPTS = standard_opts(
        MODE("MODE", Q_LABELS, Q_VALUES),
        color=COLOR("COLOR", W_LABELS, W_VALUES),
        background=BACKGROUND("WATER", E_LABELS, E_VALUES),
        extra4=contextual("LIGHT", LT_LABELS, LT_VALUES,
                          tunable=True, lo=0.0, hi=1.0, step=0.02),
        extra5=contextual("SHIMMER", SH_LABELS, SH_VALUES,
                          tunable=True, lo=0.0, hi=1.2, step=0.02),
    )

    def __init__(self):
        super().__init__()
        self._drops = []          # world rows of [x, y, age, amp]
        self._last_beat_e = 0.0   # beat rising-edge detector
        self._ambient_t = 0.0     # countdown to next ambient sprinkle
        self._cam = [0.0, 0.0]    # camera world offset (DRIFT PAN)
        self._last_mode = -1

    # ---- spawning -------------------------------------------------------
    def _aspect(self, app):
        try:
            w, h = app.win.get_framebuffer_size()
            return max(0.2, float(w) / float(h))
        except Exception:
            return 1.6

    def _spawn(self, app, amp):
        aspect = self._aspect(app)
        # view-space spawn point translated to world space by the camera
        self._drops.append([random.uniform(-0.5 * aspect, 0.5 * aspect)
                            + self._cam[0],
                            random.uniform(-0.5, 0.5) + self._cam[1],
                            0.0, max(0.05, amp)])
        if len(self._drops) > MAX_DROPS:
            self._drops.pop(0)     # oldest ripple dies first

    def update_cpu(self, app, vals, dt, now):
        beat = float(getattr(app, "last_beat", 0.0))
        mode = 0
        resp = 1.0
        try:
            mode = int(round(app.mode_value(0))) % len(Q_VALUES)
            resp = max(0.3, app.mode_value(3))
        except Exception:
            pass
        try:
            ch = app.channel_levels
        except Exception:
            ch = [0.0] * 5

        # camera drift: constant linear pan in DRIFT PAN mode only
        if mode != self._last_mode:
            self._last_mode = mode
        if mode == 1:
            d = PAN_DIR
            norm = (d[0] * d[0] + d[1] * d[1]) ** 0.5 or 1.0
            self._cam[0] += PAN_SPEED * d[0] / norm * dt
            self._cam[1] += PAN_SPEED * d[1] / norm * dt

        # advance ages, cull dead
        for dr in self._drops:
            dr[2] += dt
        self._drops = [dr for dr in self._drops if dr[2] < DROP_LIFE]

        density = MODE_DENSITY[mode] if mode < len(MODE_DENSITY) else 1.0

        # ---- beat gusts (rising edge, like binary_star); Q owns density,
        # R owns amplitude ------------------------------------------------
        if beat >= BEAT_MIN and beat > self._last_beat_e:
            n = max(1, min(BEAT_DROPS, int(beat * density * 2.0)))
            for _ in range(n):
                amp = (0.55 + 0.45 * beat) * min(1.8, max(0.35, 0.7 * resp))
                self._spawn(app, amp)
        self._last_beat_e = beat

        # ---- ambient sprinkle: mids/treble set the gap ------------------
        energy = 0.6 * ch[2] + 0.4 * ch[3] if len(ch) >= 4 else 0.0
        gap = AMBIENT_BASE_GAP / (1.0 + energy * 6.0 * density)
        gap = max(AMBIENT_MIN_GAP, gap)
        self._ambient_t -= dt
        if self._ambient_t <= 0.0:
            self._ambient_t = gap * random.uniform(0.6, 1.4)
            self._spawn(app, AMBIENT_AMP * min(1.8, max(0.35, 0.7 * resp)))

    def bind_uniforms(self, prog, app, vals, data, now):
        super().bind_uniforms(prog, app, vals, data, now)
        rows = []
        for dr in self._drops:
            rows.append((dr[0], dr[1], dr[2], dr[3]))
        while len(rows) < MAX_DROPS:
            rows.append((0.0, 0.0, 99.0, 0.0))   # amp 0 = inactive
        self._set(prog, "u_drop", rows[:MAX_DROPS])
        self._set(prog, "u_cam", (float(self._cam[0]), float(self._cam[1])))
