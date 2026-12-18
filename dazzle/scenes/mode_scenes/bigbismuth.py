# bismuth.py — BISMUTH MONOLITH
#
# A giant hopper-crystal viewed face-on: nested stairstep squares
# sinking toward the crystal's heart. Iridescence from a thin-film
# interference ramp (hue varies with the stairstep depth + viewing
# angle wobble). Band 0 (bass) pumps NEW growth rings emerging at the
# outer edge — the crystal visibly "grows" with the music; high bands
# shimmer the oxide film. Beats pulse the ambient lab glow.
#
# CONTROLS:
#   Q GROWTH  — MONOLITH (one pit + sub-pit) / CLUSTER (three fused
#               crystals) / SATELLITES (main + six bass-pumping minors)
#   W COLOR   — NATURAL OXIDE / CANDY / GALVANIC / SAPPHIRE / RANDOM
#   E BG      — VOID / LAB BENCH / STARFALL
#   R RESPONSE— CHILL / NORMAL / HOT / WILD (juice: growth, shimmer,
#               spin of alternating layers, warp depth, bg motion)
#   T SCALE   — DWARF / HAND / BOULDER / MONOLITH (crystal screen size)
#   Y TRANSFORM — PLAIN / SCROLL / SPIN / TILES / WARP / MIRROR
#               (coordinate-space motion of the crystal plane)
#
from ..base import (Scene, COMMON_GLSL, INTERACT_UNIFORMS,
                    standard_opts, MODE, COLOR, BACKGROUND, RESPONSIVENESS,
                    contextual)

# ---- geometry -------------------------------------------------------------
STAIRS = 11.0              # number of nested hopper terraces
STEP_SINK = 0.052          # how deep each successive terrace sinks
EDGE_NOTCH = 0.55          # hopper corner notch depth (0 = plain square)
WobbleRate = 0.11          # slow crystal tilt wobble speed
# (intentionally capitalized as written: not part of the tuning surface)

# ---- audio response ---------------------------------------------------------
GROWTH_BASS = 0.85          # band 0 -> new outer ring emergence strength
GROWTH_DECAY_S = 1.9        # growth ring fade time constant
SPAWN_INTERVAL = 7.0        # seconds between new child crystals
SPAWN_MAX = 6               # children alive at once (oldest fades out)
FILL_RATE = 0.8             # terrace layers painted in per second
FILL_KICK = 1.6             # extra fill speed while bass is hot
SHIMMER_TREBLE = 0.7        # treble -> oxide film shimmer
IDLE_LUSTER = 0.05          # baseline shimmer in silence (never static)

# ---- look --------------------------------------------------------------------
FILM_STRENGTH = [0.6, 0.9, 1.25, 1.7]   # Y presets
SCALE_RADIUS = [0.22, 0.32, 0.42, 0.52] # T presets (crystal radius)
SHOULDER_GAIN = 0.40        # global soft shoulder (contract §5)
OUT_CEIL = 0.90
MASTER_GAIN = 0.95

FRAG_SRC = """
#version 330
""" + INTERACT_UNIFORMS + """
in vec2 v_uv;
out vec4 frag;
""" + COMMON_GLSL + """

const float TAU = 6.283185307179586;
const float SHLD = """ + str(SHOULDER_GAIN) + """;
const float CEIL = """ + str(OUT_CEIL) + """;
const float STAIRS = """ + str(STAIRS) + """;
const float SINK = """ + str(STEP_SINK) + """;
const float NOTCH = """ + str(EDGE_NOTCH) + """;
const float WOB = """ + str(WobbleRate) + """;
const float GDEC = """ + str(GROWTH_DECAY_S) + """;
const float SHIM = """ + str(SHIMMER_TREBLE) + """;
const float ILUS = """ + str(IDLE_LUSTER) + """;
const float GBASS = """ + str(GROWTH_BASS) + """;

// growth ring energies (CPU-fed): [ring0..ring4] recency of band hits
uniform float u_grow[5];
uniform float u_grow_env[5];      // smoothed envelopes -> pulse not flash
uniform float u_beat_env;         // smoothed beat envelope
uniform float u_fill;             // growth front: layers painted in so far
uniform float u_kids[24];         // children: [x, y, scale, age] * 6

// 5-band pick — ternary chain (contract §3)
float band5(float i) {
    return i < 1.0 ? u_ch[0] : i < 2.0 ? u_ch[1]
         : i < 3.0 ? u_ch[2] : i < 4.0 ? u_ch[3] : u_ch[4];
}

// ---- hopper pit machinery ------------------------------------------------
// A hopper crystal is an inverted step pyramid: from the rim, nested
// terraces sink toward a tiny central pit. We evaluate one pit as:
//   r     = radius at this pixel (max-norm), shrunk by corner notches
//   depth = (pitRadius - r)  -> terrace index when quantised by SINK
// Corner "zipper": near the diagonals the pit bites deeper, and the
// bite itself is serrated, giving the stair-stepped corner teeth.
// Edge "comb": fine periodic teeth along each terrace edge.

float hopperRadius(vec2 p, float rad, float seed) {
    float axy = max(abs(p.x), abs(p.y));
    // diagonal corner notch: deeper bite along the two diagonals
    float diag = min(abs(p.x), abs(p.y)) / max(axy, 1e-4);  // 1 on diag
    float serr = sin(atan(p.y, p.x) * 24.0 + seed) * 0.5 + 0.5;
    float notched = axy - diag * diag * 0.06 * (0.6 + 0.4 * serr);
    return notched;
}

// Evaluate one hopper pit at point p (pit centred at c, rim radius rad).
// Returns: terr  = terrace index (0 = rim .. STAIRS = heart)
//          ed     = fraction across the current terrace (1 = at edge)
//          wall   = 1 on the terrace wall band, 0 on the floor
//          inside = 1 inside the rim
//          hueOff = per-terrace hue phase for colour cycling
void hopper(vec2 p, vec2 c, float rad, float seed,
            out float terr, out float ed, out float wall,
            out float inside, out float hueOff) {
    vec2 q = p - c;
    float r = hopperRadius(q, rad, seed);
    float depth = rad - r;                    // how far sunk
    inside = step(0.0, depth);
    float tf = depth / SINK;                  // continuous terrace coord
    // alternating shelves counter-rotate slowly: even layers turn one
    // way, odd layers the other — the pit shears against itself
    float par = mod(floor(tf), 2.0) * 2.0 - 1.0;
    float spin = par * u_time * (0.07 + 0.12 * u_opt[3]);
    vec2 qs = rot(spin) * q;
    float depth2 = rad - hopperRadius(qs, rad, seed);
    float tf2 = depth2 / SINK;
    float par2 = mod(floor(tf2), 2.0) * 2.0 - 1.0;
    if (abs(par2 - par) < 0.5) {
        tf = tf2;                             // refined estimate
    }
    terr = clamp(floor(tf), 0.0, STAIRS);
    ed = fract(tf);
    // wall band = outer part of each terrace as it drops to the next
    wall = smoothstep(0.82, 0.95, ed) * inside;
    hueOff = terr * 0.6180339887;             // golden-angle ring cycling
}

// thin-film iridescence ramp: depth d (0..1) + angle a -> oxide hue.
// Real bismuth hue cycles pink->gold->green->blue as film thickness varies.
vec3 film(float d, float x, float strength, float seed) {
    float hoff = u_s[1] * 0.5;                 // hue param -> global ramp offset
    if (u_opt[1] < 0.5) {          // NATURAL OXIDE: pink-gold-green-blue
        float h = fract(hoff + 0.92 + d * 0.55 + x * 0.06);
        return hsv(h, 0.55 + 0.25 * x, 1.0);
    } else if (u_opt[1] < 1.5) {   // CANDY: saturated pink/teal/lime
        float h = fract(hoff + 0.85 + d * 0.9);
        return hsv(h, 0.8, 1.0);
    } else if (u_opt[1] < 2.5) {   // GALVANIC: steel-copper-brass
        float h = fract(hoff + 0.05 + d * 0.28);
        return hsv(h, 0.45, 1.0);
    } else if (u_opt[1] < 3.5) {   // SAPPHIRE: blue-cyan-violet
        float h = fract(hoff + 0.55 + d * 0.30);
        return hsv(h, 0.7, 1.0);
    }
    return hsv(fract(seed + hoff + d * 0.8 + u_time * 0.05), 0.7, 1.0); // RANDOM
}

void main() {
    float t = u_time * clamp(u_s[0], 0.1, 3.0);   // speed param scales clock, 1.0 = neutral
    vec2 uv = v_uv - 0.5;
    uv.x *= u_res.x / u_res.y;
    float gain = u_opt[3];
    float radius = u_opt[4];                    // T SCALE preset
    radius *= 1.0 + 0.035 * u_grow_env[0];      // crystal breathes with bass
    float y = u_opt[5];                         // Y TRANSFORM mode

    // slow tilt wobble: shifts apparent terrace lighting
    float wob = sin(t * WOB * TAU) * 0.06
              + cos(t * WOB * 1.7 * TAU) * 0.03;

    // ---- Y TRANSFORM: move the crystal plane itself ----
    if (y > 0.5 && y < 1.5) {
        // SCROLL: the monolith drifts across the screen, re-entering
        // from the far side (mirrored wrap keeps it always in view)
        vec2 dir = vec2(1.0, 0.35);
        vec2 span = vec2(radius * 2.0 + 0.4, radius * 2.0 + 0.4);
        vec2 off = dir * t * (0.05 + 0.10 * gain);
        off = mod(off + span * 0.5, span) - span * 0.5;
        uv -= off;
    } else if (y > 1.5 && y < 2.5) {
        // SPIN: slow rotation of the whole crystal about its heart
        float ang = t * (0.08 + 0.12 * gain);
        uv = rot(ang) * uv;
    } else if (y > 2.5 && y < 3.5) {
        // TILES: mirrored 2x2 repetition — a wall of crystals that
        // breathe together. Tiles flip alternately so seams vanish.
        vec2 cell = fract(uv * 2.0 + 0.5);
        vec2 fid  = floor(uv * 2.0 + 0.5);
        cell = mix(cell, 1.0 - cell,
                   vec2(mod(fid.x, 2.0), mod(fid.y, 2.0)));
        uv = (cell - 0.5) * 1.35;
    } else if (y > 3.5 && y < 4.5) {
        // WARP: fbm-domain distortion, kicked harder by the beat and
        // by R responsiveness
        float wk = 0.05 + 0.10 * gain + 0.12 * pow(u_beat, 2.0);
        vec2 q1 = vec2(fbm(vec3(uv * 3.0, t * 0.20)),
                       fbm(vec3(uv * 3.0 + 7.3, t * 0.17)));
        uv += (q1 - 0.5) * wk * 2.0;
    } else if (y > 4.5) {
        // MIRROR: kaleidoscope fold — quarter-plane symmetry
        uv = abs(uv);
    }

    // ---- Q GROWTH: pit layout modes ----
    float q = u_opt[0];

    // evaluate up to three pits, take the deepest
    float terr, ed, wall, inside, hueOff;
    terr = -1.0; ed = 0.0; wall = 0.0; inside = 0.0; hueOff = 0.0;

    if (q < 0.5) {
        // MONOLITH: one large pit + a small secondary pit carved
        // into its floor, offset from centre (like real specimens)
        hopper(uv, vec2(0.0), radius, u_seed * 10.0,
               terr, ed, wall, inside, hueOff);
        float t2, e2, w2, i2, h2;
        vec2 subC = vec2(0.28, -0.22) * radius;
        hopper(uv, subC, radius * 0.30, u_seed * 10.0 + 31.0,
               t2, e2, w2, i2, h2);
        if (i2 > 0.5) {
            terr = t2; ed = e2; wall = w2;
            inside = i2; hueOff = h2 + 0.41;
        }
    } else if (q < 1.5) {
        // CLUSTER: three overlapping pits of different sizes/phases
        vec3 sz = vec3(radius, radius * 0.62, radius * 0.45);
        vec2 c1 = vec2(0.06, 0.05) * radius;
        vec2 c2 = vec2(-0.45, 0.25) * radius;
        vec2 c3 = vec2(0.38, -0.40) * radius;
        float t2, e2, w2, i2, h2;
        hopper(uv, c1, sz.x, u_seed * 10.0, terr, ed, wall, inside, hueOff);
        hopper(uv, c2, sz.y, u_seed * 10.0 + 11.0, t2, e2, w2, i2, h2);
        if (i2 > 0.5 && (terr < 0.0 || t2 > terr)) {
            terr = t2; ed = e2; wall = w2; inside = i2; hueOff = h2 + 0.31;
        }
        hopper(uv, c3, sz.z, u_seed * 10.0 + 23.0, t2, e2, w2, i2, h2);
        if (i2 > 0.5 && (terr < 0.0 || t2 > terr)) {
            terr = t2; ed = e2; wall = w2; inside = i2; hueOff = h2 + 0.67;
        }
    } else {
        // SATELLITES: main crystal + accreted children. Each child is a
        // scaled-down copy of the main pit (same colour rules — its own
        // golden-angle ring phases), spawned over time by the CPU and
        // fading in with age. Oldest dissolve when the budget is hit.
        hopper(uv, vec2(0.0), radius, u_seed * 10.0,
               terr, ed, wall, inside, hueOff);
        for (int k = 0; k < 6; k++) {
            float kx = u_kids[k * 4 + 0];
            float ky = u_kids[k * 4 + 1];
            float ks = u_kids[k * 4 + 2];
            float ka = u_kids[k * 4 + 3];
            if (ks <= 0.001) continue;
            float fadeIn = smoothstep(0.0, 2.5, ka) * (1.0 - smoothstep(40.0, 50.0, ka));
            if (fadeIn <= 0.001) continue;
            // children drift in a lazy orbit around the monolith
            vec2 kp = rot(u_time * 0.05 + float(k) * 0.8)
                    * vec2(kx, ky);
            float t2, e2, w2, i2, h2;
            hopper(uv, kp * radius, radius * ks,
                   float(k) * 3.7 + u_seed, t2, e2, w2, i2, h2);
            if (i2 > 0.5) {
                float adopt = fadeIn;       // child pixels adopt child pit
                if (adopt > 0.5) {
                    terr = t2; ed = e2; wall = w2;
                    inside = i2; hueOff = h2 + float(k) * 0.27;
                }
            }
        }
    }

    float stairs = terr;                       // terrace index
    float dnorm = (terr < 0.0) ? 0.0 : terr / STAIRS;   // 0 rim .. 1 heart

    // growth rings: bass pulses refresh outer terraces
    float grow = 0.0;
    for (int i = 0; i < 5; i++) {
        grow += u_grow[i] * exp(-dnorm * 3.0)
              * (0.2 + 0.8 * band5(float(i)));
    }
    grow *= GBASS * gain;

    // ---- shading: walls vs floors, ring cycling, glints ----
    // walls catch the light and shift hue slightly; floors are glossier
    float face = mix(0.34, 0.95, wall)                 // wall bright
               + (1.0 - wall) * (0.45 + 0.25 * wob)    // floor sheen
               + 0.5 * (1.0 - dnorm);                  // rim brighter
    face = mix(face, face * (0.55 + 0.75 * gain), 0.5); // R adds contrast

    // growth front: terraces paint in from the rim toward the heart
    float tfCont = stairs + ed;
    float grown = smoothstep(u_fill + 0.5, u_fill - 0.3, tfCont);
    // beat pulse travels inward across the terraces like a pressure wave
    float wave = sin(tfCont * 2.2 - u_time * 4.5) * u_beat_env;
    face += wave * 0.45;
    // ---- gem sparkle system ----
    // 1. wall pin-pricks: fine glitter retargeting ~9x/s (treble-fed)
    float spkWall = step(0.972, hash21(floor(uv * 80.0)
                    + floor(u_time * 9.0))) * u_ch[3] * wall * 2.2;
    // 2. floor glitters: coarser sparkle across the glossy terraces,
    //    twinkle phase per cell so points blink independently
    float fcell = hash21(floor(uv * 34.0));
    float twinkle = pow(sin((u_time * 2.0 + fcell * 17.0) * 3.14159) * 0.5 + 0.5, 6.0);
    float spkFloor = step(0.955, fcell) * twinkle * u_ch[4] * (1.0 - wall) * 1.8;
    // 3. star flares on the strongest glints: rare 4-point stars that
    //    bloom on beats and rotate slowly
    float scell = hash21(floor(uv * 14.0) + 3.7);
    float sburst = smoothstep(0.90, 1.0, scell)
                 * pow(sin((u_time * 1.3 + scell * 9.0)) * 0.5 + 0.5, 4.0)
                 * (0.4 + 1.4 * u_beat_env);
    vec2 sc = fract(uv * 14.0) - 0.5;
    float sa = u_time * 0.4 + scell * 6.28;
    vec2 sr = rot(sa) * sc;
    float star = exp(-abs(sr.x) * 30.0) + exp(-abs(sr.y) * 30.0);
    float spkStar = sburst * exp(-length(sc) * 7.0) * star * 1.4;
    float spk = spkWall + spkFloor + spkStar;

    // per-ring colour cycling: walls get extra hue offset vs their floor
    float ringPhase = hueOff + wall * 0.09;

    // film iridescence with beat-shimmer
    float treb = (u_ch[3] + u_ch[4]) * 0.5;
    float shim = ILUS * 2.2 + SHIM * (treb * gain
               + (0.15 + 0.45 * gain) * mix(u_beat, u_beat_env, 0.75));
    vec3 fc = film(fract(ringPhase), dnorm, shim, u_seed);

    vec3 col = vec3(0.0);
    if (inside > 0.5) {
        // wall/floor junction glint: thin bright line where the
        // terrace wall meets the floor below (photo 2's hard edges)
        float glint = smoothstep(0.90, 1.0, ed) * (0.8 + 2.2 * shim);
        // dense striations along walls (photo 1's parallel grooves):
        // fine stripes across the wall band, scrolling slowly
        float stri = sin(ed * 90.0 + hueOff * 40.0 + t * 0.6) * 0.5 + 0.5;
        // envelope-smoothed growth glow
        float growPulse = 0.0;
        for (int gi = 0; gi < 5; gi++)
            growPulse += u_grow_env[gi] * exp(-dnorm * 3.0)
                       * (0.2 + 0.8 * band5(float(gi)));
        vec3 full = fc * face * shim
                  + vec3(1.0, 0.98, 0.92) * glint
                  + fc * stri * wall * 0.30 * (0.5 + gain)
                  + mix(vec3(1.0), fc, 0.35) * spk
                  + fc * growPulse * GBASS * gain * 0.7;
        // layers ahead of the growth front show as dim ghost rings,
        // then paint in with colour as the front sweeps past
        vec3 ghost = fc * 0.10;
        col += mix(ghost, full, grown);
    } else {
        // silhouette: faint iridescent halo just outside the main rim
        float rr = hopperRadius(uv, radius, u_seed * 10.0);
        col += fc * 0.05 * exp((radius - rr) * 24.0);
    }

    // ---- background (E): drifting, breathing, beat-reactive ----
    float bp = pow(mix(u_beat, u_beat_env, 0.8), 1.5);
    if (u_opt[2] < 0.5) {
        // VOID: near-black with a faint tide of fbm breathing inward —
        // reads as instrument-glow in a darkened lab, not a flat fill
        float tide = fbm(vec3(uv * 2.2, t * 0.06));
        col += vec3(0.004, 0.005, 0.010) * (1.0 + bp)
             + vec3(0.010, 0.012, 0.022) * tide * (0.4 + 0.6 * gain);
    } else if (u_opt[2] < 1.5) {
        // LAB BENCH: bench light under the crystal now sweeps slowly
        // side to side and flickers subtly with rms; beat throws a
        // stronger pool of light
        float sweep = sin(t * 0.13) * 0.35;
        float bench = exp(-length(uv - vec2(sweep, -0.5)) * 3.0);
        float flick = 0.9 + 0.1 * noise(vec3(uv * 30.0, t * 2.0));
        col += film(0.3, 0.2, shim, u_seed) * bench * flick
             * (0.08 + 0.25 * gain + bp * 0.7);
    } else {
        // STARFALL: two parallax star layers drifting at different
        // speeds; the near layer streaks slightly on beats
        vec2 g1 = uv * 42.0 + vec2(t * 0.35, t * 0.12);
        vec2 g2 = uv * 24.0 + vec2(t * 0.12, t * 0.05);
        float st1 = step(0.9965, hash21(floor(g1)))
                  * (0.10 + 0.30 * bp + 0.20 * u_rms);
        float st2 = step(0.9940, hash21(floor(g2)))
                  * (0.06 + 0.22 * bp * (0.5 + gain));
        float beatStreak = exp(-abs(uv.y) * 10.0) * bp * 0.15;
        col += vec3(0.5, 0.55, 0.7) * (st1 + st2 + beatStreak * u_rms);
    }

    col *= MASTER_GAIN_PLACEHOLDER * clamp(u_s[3], 0.3, 2.0);   // glow param, 1.0 = neutral
    col = col / (1.0 + SHLD * max(max(col.r, col.g), col.b));
    frag = vec4(clamp(col, vec3(0.0), vec3(CEIL)), 1.0);
}
""".replace("MASTER_GAIN_PLACEHOLDER", str(MASTER_GAIN))

Q_LABELS = ["MONOLITH", "CLUSTER", "SATELLITES"]
Q_VALUES = [0.0, 1.0, 2.0]
W_LABELS = ["NATURAL OXIDE", "CANDY", "GALVANIC", "SAPPHIRE", "RANDOM"]
W_VALUES = [0.0, 1.0, 2.0, 3.0, 4.0]
E_LABELS = ["VOID", "LAB BENCH", "STARFALL"]
E_VALUES = [0.0, 1.0, 2.0]
SCALE_LABELS = ["DWARF", "HAND", "BOULDER", "MONOLITH"]
SCALE_VALUES = SCALE_RADIUS
# ---- Y TRANSFORM sentinels ----
Y_PLAIN  = 0.0
Y_SCROLL = 1.0
Y_SPIN   = 2.0
Y_TILES  = 3.0
Y_WARP   = 4.0
Y_MIRROR = 5.0

Y_LABELS = ["PLAIN", "SCROLL", "SPIN", "TILES", "WARP", "MIRROR"]
Y_VALUES = [Y_PLAIN, Y_SCROLL, Y_SPIN, Y_TILES, Y_WARP, Y_MIRROR]


class BismuthScene(Scene):
    scene_id = "bismuth"
    display_name = "Big Bismuth"
    FRAG_SRC = FRAG_SRC
    default_params = (1.0, 0.60, 0.5, 1.1)

    OPTS = standard_opts(
        MODE("GROWTH", Q_LABELS, Q_VALUES),
        color=COLOR("COLOR", W_LABELS, W_VALUES),
        background=BACKGROUND("BG", E_LABELS, E_VALUES),
        extra4=contextual("SCALE", SCALE_LABELS, SCALE_VALUES,
                          tunable=True, lo=0.16, hi=0.58, step=0.01),
        extra5=contextual("TRANSFORM", Y_LABELS, Y_VALUES),
    )

    def __init__(self):
        super().__init__()
        self._grow = [0.0] * 5     # per-band growth-ring energy
        self._spawn_t = 0.0        # last spawn time
        self._children = []        # [(x, y, scale, born_time), ...] oldest first
        self._beat_env = 0.0       # smoothed beat envelope (pulse, not flash)
        self._grow_env = [0.0] * 5 # smoothed grow for gentle pulsing
        self._fill = 2.0           # growth front: how many layers painted in

    def update_cpu(self, app, vals, dt, now):
        # attack instant, exponential decay: bass hits refresh outer
        # terraces, which then fade back
        for i in range(5):
            v = float(vals[i]) if vals and i < len(vals) else 0.0
            if v > self._grow[i]:
                self._grow[i] = v
            else:
                self._grow[i] *= max(0.0, 1.0 - dt / GROWTH_DECAY_S)
            # smoothed envelope: rises fast, releases slowly -> pulse
            tgt = min(1.0, self._grow[i] * 1.4)
            self._grow_env[i] += (tgt - self._grow_env[i]) * \
                min(1.0, dt * (6.0 if tgt > self._grow_env[i] else 2.2))

        # smoothed beat envelope: fast attack, slow release
        beat = float(getattr(app, "last_beat", 0.0))
        tgt_b = min(1.0, beat * 1.3)
        self._beat_env += (tgt_b - self._beat_env) * \
            min(1.0, dt * (9.0 if tgt_b > self._beat_env else 2.0))

        # growth front: layers paint in steadily, bass surges speed it up
        self._fill = min(STAIRS + 1.0, self._fill + dt * FILL_RATE
                         + self._grow_env[0] * FILL_KICK * dt)

        # ---- crystal accretion: spawn a child periodically ----
        if now - self._spawn_t > SPAWN_INTERVAL:
            self._spawn_t = now
            import math, random
            ang = random.uniform(0, 2 * math.pi)
            dist = random.uniform(0.55, 0.95)
            scl = random.uniform(0.16, 0.30)
            self._children.append(
                (math.cos(ang) * dist, math.sin(ang) * dist,
                 scl, now))
            if len(self._children) > SPAWN_MAX:
                self._children.pop(0)   # oldest dissolves
            # a fresh crystal resets the growth front: the pit fills
            # with colour layers all over again
            self._fill = 1.5

    def bind_uniforms(self, prog, app, vals, data, now):
        super().bind_uniforms(prog, app, vals, data, now)
        self._set(prog, "u_grow", tuple(self._grow))
        self._set(prog, "u_grow_env", tuple(self._grow_env))
        self._set(prog, "u_beat_env", self._beat_env)
        self._set(prog, "u_fill", self._fill)
        # children array: [x, y, scale, age] * SPAWN_MAX, zero-padded.
        # Age drives fade-in; scale relative to main crystal radius.
        flats = []
        for (cx, cy, scl, born) in self._children[-SPAWN_MAX:]:
            flats += [cx, cy, scl, now - born]
        while len(flats) < 4 * SPAWN_MAX:
            flats.append(0.0)
        self._set(prog, "u_kids", tuple(flats))