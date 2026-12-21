# dazzle/scenes/mode_scenes/wireframe_city.py
#
# NEON GRID METROPOLIS — an endless retro-future wireframe city flown
# through at street level. Tower heights are driven by the five frequency
# groups (band 0 = bass drives the tallest towers); towers ease up from
# the street and settle slowly. Camera glides steadily over the city.
#
# Implementation: per-pixel 2-D DDA march over the city grid; each
# occupied block is tested as a ray/AABB intersection, so towers have
# real vertical walls, roofs and edge wireframes — pure fragment shader,
# no instancing, cheap and portable.
#
# CONTROLS:
#   (Q) DISTRICT [ EVEN | CLUSTERS | ROUND | VARIED | FIXED ]
#                 — city layout: evenly spread boxes, superblock
#                 clusters with mega structures, cylindrical towers,
#                 a mix of boxes/round/spired (12% spired with softly
#                 breathing lights), or FIXED — a latched skyline
#                 capped at 75% height that glows while up
#   (W) COLOR   [ VAPOR | SODIUM | MONO | AURORA | RANDOM ]
#   (E) BG      [ GRADIENT SKY | FOG HORIZON | VOID | STARS |
#                 STARS + MOON ] — STARS: twinkling starfield; STARS +
#                 MOON adds a crescent moon that breathes with the mid
#                 band and kicks on beats (like synthwave's sun)
#   (R) RESPONSE [ CALM | NORMAL | HOT | WILD ] — height + glow gain
#   (T) DENSITY [ AIRY | LIGHT | CITY | DENSE | PACKED | WALL ]
#                 — block size (smaller cell = denser city)
#   (Y) CAMERA  [ HIGH GLIDE | FORWARD | BACKWARD | BANK LEFT |
#                 BANK RIGHT | AUTO TOUR | HIGH GLIDE REV ]
#                 — HIGH GLIDE: elevated steady overview (default)
#                 — FORWARD / BACKWARD: straight flight, facing ahead
#                 or behind; BANK LEFT/RIGHT: constant banked approach;
#                 AUTO TOUR: flies forward, occasionally banks a 90°
#                 turn and carries on down the new avenue;
#                 HIGH GLIDE REV: the elevated glide, reversed (backward)
#
from ..base import (Scene, COMMON_GLSL, INTERACT_UNIFORMS,
                    standard_opts, MODE, opt, BACKGROUND, RESPONSIVENESS,
                    contextual)

# ---- Geometry -----------------------------------------------------------
CELL_SIZE = 0.24            # city block size in world units (dense city)
ROAD_FRACTION = 0.20        # fraction of each cell that is empty street
GRID_SPEED = 0.30           # forward flight speed (world units/sec)
SKY_HORIZON = 0.12          # screen-space horizon height (uv.y offset)
WIRE_SHARP = 110.0          # edge line crispness (higher = thinner)
MARCH_STEPS = 48            # DDA budget (denser city needs more steps)
MARCH_MAX = 14.0            # max march distance (world units)

# ---- Building heights ----------------------------------------------------
HEIGHT_SCALE = 0.55         # world-units of tower height per unit band
HEIGHT_ATTACK = 3.0         # attack lerp rate per second (rise)
HEIGHT_DECAY = 0.55         # per-second decay of persistent band levels
BASS_HEIGHT_BIAS = 1.6      # extra height bias for band-0 towers
FRONT_ROW_GAIN = 1.35       # near-camera towers react more (legibility)
MAX_TOWER = 0.52            # hard world-units cap so roofs stay in view

# ---- Camera ----------------------------------------------------------------
FLIGHT_GAIN = 1.1           # constant-speed multiplier on GRID_SPEED
BANK_ANGLE = 0.70           # BANK LEFT/RIGHT yaw (radians, ~40°)
BANK_ROLL = 0.12            # matching camera roll for the banked modes
TOUR_SEG_LEN = 9.0          # seconds per straight leg in AUTO TOUR
TOUR_TURN_S = 2.5           # seconds spent easing through a tour turn
TOUR_YAW = 1.5707963        # AUTO TOUR turn magnitude (90 degrees)

# ---- Look -------------------------------------------------------------------
HUE_SPIN_HZ = 0.05          # RANDOM palette rotation speed
SHOULDER_GAIN = 0.40        # global soft shoulder (contract §5)
OUT_CEIL = 0.90             # nothing clips to pure white (contract §4)
MASTER_GAIN = 0.95

# Y-mode transition: seconds to cross-fade the camera from the previous
# mode to the new one (smoothstep-eased in bind_uniforms)
CAM_EASE = 0.9

# FIXED tower mode: seconds of sustained silence before the latched
# skyline resets (the latch itself never decays during playback)
FIXED_SILENCE = 6.0
# FIXED wave: one full 5-band cycle per FIXED_WAVE seconds (each band's
# front-to-horizon sweep lasts FIXED_WAVE / 5)
FIXED_WAVE = 15.0

FRAG_SRC = """
#version 330
""" + INTERACT_UNIFORMS + """
in  vec2 v_uv;
out vec4 frag;
""" + COMMON_GLSL + """

const float TAU = 6.283185307179586;
const float SHLD = """ + str(SHOULDER_GAIN) + """;
const float CEIL = """ + str(OUT_CEIL) + """;
const float CELL = """ + str(CELL_SIZE) + """;
const float ROAD = """ + str(ROAD_FRACTION) + """;
const float SPEED = """ + str(GRID_SPEED) + """;
const float FGAIN = """ + str(FLIGHT_GAIN) + """;
const float HORIZON = """ + str(SKY_HORIZON) + """;
const float WSHARP = """ + str(WIRE_SHARP) + """;
const float HSCALE = """ + str(HEIGHT_SCALE) + """;
const float MAXTOWER = """ + str(MAX_TOWER) + """;
const float BASSBIAS = """ + str(BASS_HEIGHT_BIAS) + """;
const float FRONGAIN = """ + str(FRONT_ROW_GAIN) + """;
const float BANKA = """ + str(BANK_ANGLE) + """;
const float BANKR = """ + str(BANK_ROLL) + """;
const float TOURSEG = """ + str(TOUR_SEG_LEN) + """;
const float TOURTURN = """ + str(TOUR_TURN_S) + """;
const float TURYAW = """ + str(TOUR_YAW) + """;
const float HUE_SPIN = """ + str(HUE_SPIN_HZ) + """;
const int   MSTEPS = """ + str(MARCH_STEPS) + """;
const float MMAX = """ + str(MARCH_MAX) + """;

// persistent per-group tower heights fed from the CPU each frame
uniform float u_ht[5];
// Y-mode transition state (CPU-eased): u_camt eases 0->1 after a Y
// change, blending every camera term from u_cam_prev to u_opt[5]
uniform float u_camt;
uniform float u_cam_prev;
// FIXED-mode latched band heights (CPU run-max, reset on long silence)
uniform float u_fixed[5];
// FIXED wave phase (0..1, wraps once per FIXED_WAVE seconds)
uniform float u_wave;

float band_level(float band_i) {
    return (band_i < 1.0) ? u_ht[0] : (band_i < 2.0) ? u_ht[1]
         : (band_i < 3.0) ? u_ht[2] : (band_i < 4.0) ? u_ht[3] : u_ht[4];
}

vec3 pal(float pi, float x, float seed) {
    if (pi < 0.5)      return mix(vec3(0.90,0.25,0.65), vec3(0.15,0.85,1.0), x); // VAPOR
    else if (pi < 1.5) return mix(vec3(0.55,0.28,0.05), vec3(1.0,0.80,0.35), x); // SODIUM
    else if (pi < 2.5) return mix(vec3(0.05,0.35,0.10), vec3(0.35,0.95,0.45), x); // MONO
    else if (pi < 3.5) return mix(vec3(0.15,0.35,0.90), vec3(0.35,0.95,0.65), x); // AURORA
    return hsv(fract(seed + x*0.6 + u_time*HUE_SPIN), 0.7, 1.0);                 // RANDOM
}

// AUTO TOUR: yaw target of tour leg s — -90, 0 or +90 degrees turning
float tour_yaw_target(float s) {
    float r = hash11(s * 7.13 + 41.7);
    return (r < 0.4) ? -TURYAW : (r < 0.8 ? TURYAW : 0.0);
}

// camera heading yaw and accumulated displacement direction for each
// Y mode: 0 HIGH GLIDE, 1 FORWARD, 2 BACKWARD, 3 LEFT, 4 RIGHT, 5 TOUR,
// 6 HIGH GLIDE REV (elevated glide, reversed — opposite direction)
float cam_yaw(float mode, float t) {
    if (mode < 1.5) return 0.0;             // HIGH GLIDE / FORWARD
    if (mode < 2.5) return 0.0;             // BACKWARD: reverse path (below)
    // BANK labels are named for the camera's motion on screen, which is
    // opposite to the yaw direction: positive yaw drifts the view right,
    // so LEFT ('bank left') takes the negative yaw.
    if (mode < 3.5) return -BANKA;          // BANK LEFT
    if (mode < 4.5) return  BANKA;          // BANK RIGHT
    if (mode < 5.5) {
        // AUTO TOUR: eased yaw of the current leg
        float s = floor(t / TOURSEG);
        float prev = tour_yaw_target(s - 1.0);
        float cur  = tour_yaw_target(s);
        float frac = fract(t / TOURSEG);
        return mix(prev, cur, smoothstep(0.0, TOURTURN / TOURSEG, frac));
    }
    // HIGH GLIDE REV: yaw 0 but integrate the path in reverse so the
    // city streams the OTHER way (HIGH GLIDE streams +z forward)
    return 0.0;
}

// per-mode path at a given clock: direction vector * spd * time
vec2 cam_path_one(float mode, float t) {
    float spd = SPEED * FGAIN;
    if (mode < 4.5 || mode > 5.5) {
        float yaw = cam_yaw(mode, t);
        vec2 dir = vec2(-sin(yaw), cos(yaw)) * spd * t;
        if (mode > 1.5 && mode < 2.5) dir = -dir;   // BACKWARD: reverse
        if (mode > 5.5) dir = -dir;        // HIGH GLIDE REV: opposite
        return dir;
    }
    vec2 acc = vec2(0.0);
    for (int k = 0; k < 12; k++) {
        float s = floor(t / TOURSEG) - float(k);
        if (s < 0.0) break;
        float a0 = max(s * TOURSEG, 0.0);
        float a1 = min((s + 1.0) * TOURSEG, t);
        float yaw = tour_yaw_target(s);
        acc += vec2(-sin(yaw), cos(yaw)) * spd * (a1 - a0);
    }
    return acc;
}

// blended path across a Y change: for blend s in 0..1 the effective
// path slides from the previous mode's path to the new one's. The
// transition time (u_cam_t0 .. u_cam_t1) is measured in u_time so the
// slide is a clean cross-fade of the two camera trajectories.
vec2 cam_path(float mode, float t) {
    float s = u_camt;                        // 0 = previous, 1 = current
    if (s >= 0.999) return cam_path_one(mode, t);
    vec2 pa = cam_path_one(u_cam_prev, t);
    vec2 pb = cam_path_one(mode, t);
    return mix(pa, pb, s);
}

// ray vs axis-aligned box sitting on the street (y = 0) with height th,
// centred at world xz = c, half-extents h. Entry distance or -1.
float box_hit(vec3 ro, vec3 rd, vec2 c, vec2 h, float th) {
    vec3 bmin = vec3(c.x - h.x, 0.0,  c.y - h.y);
    vec3 bmax = vec3(c.x + h.x, th, c.y + h.y);
    vec3 inv = 1.0 / rd;
    vec3 ta = (bmin - ro) * inv;
    vec3 tb = (bmax - ro) * inv;
    vec3 tsm = min(ta, tb);
    vec3 tbg = max(ta, tb);
    float tN = max(max(tsm.x, tsm.y), tsm.z);
    float tF = min(min(tbg.x, tbg.y), tbg.z);
    if (tN > tF || tF < 0.0) return -1.0;
    return max(tN, 0.001);
}

// ray vs vertical cylinder on the street (y = 0) with height th,
// centred at world xz = c, radius rad. Entry distance or -1.
float cyl_hit(vec3 ro, vec3 rd, vec2 c, float rad, float th) {
    vec2 o = ro.xz - c;
    vec2 d = rd.xz;
    float A = dot(d, d);
    float B = dot(o, d);
    float C = dot(o, o) - rad * rad;
    float disc = B * B - A * C;
    if (disc < 0.0 || A < 1e-8) return -1.0;
    float sq = sqrt(disc);
    float t0 = (-B - sq) / A;                // xz entry
    float t1 = (-B + sq) / A;                // xz exit
    if (t1 < 0.0) return -1.0;               // entirely behind camera
    // finite-height clip: the ray is inside the tower only while its
    // y is within [0, th]. y(t) is linear, so test the xz interval's
    // endpoints; if neither endpoint's y is in range but the ray
    // crosses y = th between them, it hits the ROOF disc instead.
    float y0 = ro.y + rd.y * t0;
    float y1 = ro.y + rd.y * t1;
    if (max(y0, y1) < 0.0) return -1.0;      // passes under the base
    if (min(y0, y1) > th) return -1.0;       // passes over the roof
    float t = max(t0, 0.0);
    float y = ro.y + rd.y * t;
    if (y > th) {
        // side entry is above the roof: descend to the roof disc
        if (rd.y >= -1e-6) return -1.0;
        float ttop = (th - ro.y) / rd.y;
        if (ttop < t || ttop > t1) return -1.0;
        t = ttop;
    }
    if (t < 0.001) return -1.0;
    return t;
}

void main() {
    float t = u_time;
    vec2 uv = v_uv - 0.5;
    float aspect = u_res.x / u_res.y;
    uv.x *= aspect;
    float gain = u_opt[3];
    float dens = u_opt[4];                    // density multiplier
    float cam_mode = u_opt[5];
    float cam_blend = u_camt;                 // 0 prev .. 1 current
    float style = u_opt[0];                   // DISTRICT layout
    float palette = u_opt[1];

    // effective cell size: higher density = smaller blocks
    float cell = CELL / max(dens, 0.25);

    // camera: heading yaw, matching roll (banked modes lean in), height.
    // Across a Y change (u_camt 0..1) every camera term cross-fades from
    // the previous mode's value to the current one's — no snap.
    float yaw = mix(cam_yaw(u_cam_prev, t), cam_yaw(cam_mode, t), cam_blend);
    float roll0 = 0.0, roll1 = 0.0;
    if (u_cam_prev > 2.5 && u_cam_prev < 3.5) roll0 =  BANKR;
    if (u_cam_prev > 3.5 && u_cam_prev < 4.5) roll0 = -BANKR;
    if (u_cam_prev > 4.5 && u_cam_prev < 5.5) roll0 = yaw * 0.10;
    if (cam_mode > 2.5 && cam_mode < 3.5) roll1 =  BANKR;
    if (cam_mode > 3.5 && cam_mode < 4.5) roll1 = -BANKR;
    if (cam_mode > 4.5 && cam_mode < 5.5) roll1 = yaw * 0.10;
    float roll = mix(roll0, roll1, cam_blend);

    float H = 0.45;
    float h0 = 0.45;
    if (u_cam_prev < 0.5 || u_cam_prev > 5.5) h0 = 0.62;
    else if (u_cam_prev < 2.5) h0 = 0.32;
    else if (u_cam_prev > 4.5) h0 = 0.55;
    float h1 = 0.45;
    if (cam_mode < 0.5 || cam_mode > 5.5) h1 = 0.62;   // HIGH GLIDE + REV
    else if (cam_mode < 2.5) h1 = 0.32;     // FORWARD / BACKWARD
    else if (cam_mode > 4.5) h1 = 0.55;     // AUTO TOUR
    float camh = mix(h0, h1, cam_blend);

    // travelled path: displacement of the camera; world-fixed camera is
    // simulated by shifting the city by the negated displacement
    vec2 D = cam_path(cam_mode, t);

    // camera above the street (street at y=0), looking slightly down.
    // NOTE: rays must point DOWN (rd.y < 0) toward the bottom of the
    // screen to hit the street; horizon sits just above centre.
    vec3 ro = vec3(0.0, camh, 0.0);
    vec3 rd = normalize(vec3(uv.x, uv.y + HORIZON, -1.0));
    rd.y -= 0.15;
    rd = normalize(rd);
    // roll applied in screen space
    float cr = cos(roll), sr = sin(roll);
    rd.xz = mat2(cr, -sr, sr, cr) * rd.xz;
    // heading yaw applied to the flight/ray basis
    float cy = cos(yaw), sy = sin(yaw);
    vec3 rdc = vec3(cy * rd.x + sy * rd.z, rd.y,
                    -sy * rd.x + cy * rd.z);

    vec3 col = vec3(0.0);

    // ---- 2-D DDA march over the city grid, testing each tower box ----
    vec2 dirv = vec2(rdc.x, rdc.z);
    float bt = -1.0;                          // nearest tower hit distance
    vec2 bcid = vec2(0.0);
    float bth = 0.0;
    float bround = 0.0;                       // 1 = cylinder hit
    float bspire = 0.0;                       // 1 = spired tower (VARIED)
    float bmega = 0.0;                        // 1 = mega block (CLUSTERS)
    float tt = 0.02;
    for (int i = 0; i < MSTEPS; i++) {
        if (tt > MMAX) break;
        vec3 p = ro + rdc * tt;
        vec2 cc = vec2(p.x, p.z) - D;         // city coords (path offset)
        // NOTE: the world is displaced by -D so the visible city moves
        // opposite the camera path — i.e. it streams PAST the camera
        // in its direction of travel.
        vec2 cid = floor(cc / cell);
        // ---- Q DISTRICT layout ----
        // 0 EVEN: regular blocks, evenly spread, open streets
        // 1 CLUSTERS: 4x4 superblocks: mega structures or sparse small
        // 2 ROUND: cylindrical towers (true circle footprints)
        // 3 VARIED: even split box / round / spired (12% spired), the
        //   spires carry softly breathing W-tinted lights
        // 4 FIXED: same as EVEN but height is LATCHED (CPU u_fixed)
        //   and capped at 75% so the skyline never blocks the vista
        float occ = hash21(cid);
        float build = step(ROAD, occ);
        vec2 bc = (cid + 0.5) * cell;
        vec2 hw = vec2(0.5 - ROAD * 0.5) * cell;
        float round_t = 0.0;                 // 1 = cylinder footprint
        float spire_t = 0.0;                 // 1 = spired tower (VARIED)
        float fixed_m = 0.0;                 // 1 = FIXED latch active
        if (style < 0.5) {
            // EVEN (as before)
        } else if (style < 1.5) {
            // CLUSTERS
            float smul = 4.0;
            vec2 sid = floor(cc / (cell * smul));
            float smega = hash21(sid * 0.37 + 9.1);
            if (smega > 0.6) {
                build = step(0.3, hash21(sid));
                bc = (sid + 0.5) * cell * smul;
                hw = vec2(0.46) * cell * smul;
            } else {
                build = step(0.35, occ);
                hw = vec2(0.38) * cell;
            }
        } else if (style < 2.5) {
            // ROUND: every built block is a cylinder
            round_t = 1.0;
            hw = vec2(0.40) * cell;
        } else if (style < 3.5) {
            // VARIED: even 3-way split; spired arm is 12% of towers
            float typ = hash21(cid + 11.3);
            float arm = floor(typ * 3.0);
            float spire_sub = hash21(cid + 27.9);
            if (arm < 0.5) {
                hw = vec2(0.44) * cell;      // box
            } else if (arm < 1.5) {
                round_t = 1.0;               // round
                hw = vec2(0.38) * cell;
            } else {
                hw = vec2(0.40) * cell;      // spired (12% of all)
                spire_t = 1.0;
            }
            // spire lights burn within the 12%: make spired towers
            // slightly commoner by hash boost so ~12% land as spired
        } else {
            // FIXED: latched height, 75% cap (see CPU u_fixed)
            fixed_m = 1.0;
        }
        if (build > 0.5) {
            vec2 cw = bc + D;   // world-space centre (world = city + D)
            // Near-field cull: a SQUARE corridor (not a disc) around the
            // camera's lane, aligned with the grid, so the open avenue
            // runs straight ahead and the cut never reads as a circle.
            // Chebyshev distance in cell units: |dx| or |dz| beyond the
            // lane half-width keeps the tower; inside -> culled.
            vec2 dc = abs(cw - ro.xz) / cell;
            if (max(dc.x, dc.y) > 1.6) {
            float h = hash21(cid + 3.17);
            float band_i = floor(hash21(cid * 1.7) * 5.0);
            float band = band_level(band_i);
            // latched height for FIXED mode: the CPU run-max for this
            // tower's band (same index chain as the band lookup)
            float fixed_h = (band_i < 1.0) ? u_fixed[0] : (band_i < 2.0) ? u_fixed[1]
                          : (band_i < 3.0) ? u_fixed[2] : (band_i < 4.0) ? u_fixed[3] : u_fixed[4];
            // FIXED wave — band-sequenced, direction-aware sweep.
            // One wave cycle = 5 band slices; during slice k the wave
            // front sweeps the whole depth and ONLY band-k towers near
            // the front get a temporary boost (band 0 at the leading
            // edge, finishing at the horizon, then band 1, ...).
            // Sweep direction follows the camera mode so band 0 always
            // starts at the leading edge of the apparent motion:
            //   forward-ish modes: near -> horizon along the view axis
            //   BACKWARD:          horizon -> near
            //   BANK LEFT/RIGHT:   across the frame, leading side first
            // A sin(pi*progress) envelope fades the boost to zero at
            // every cycle boundary, so the wrap can never snap (no
            // camera-bob illusion).
            float wave_boost = 0.0;
            if (fixed_m > 0.5) {
                float prog = fract(u_wave);
                float band_f = floor(prog * 5.0);       // active band 0..4
                float local = fract(prog * 5.0);        // 0..1 in slice
                // view-space axes: fwd = direction distance grows along
                vec2 fwd2 = normalize(dirv);
                vec2 side2 = vec2(-fwd2.y, fwd2.x);
                float depth = dot(cw - ro.xz, fwd2);    // 0 near, + far
                float sside = dot(cw - ro.xz, side2);   // -left/+right
                float R = 14.0;                          // sweep range
                float s;                                 // sweep coord
                float front;
                if (cam_mode > 2.5 && cam_mode < 3.5) {
                    s = sside;  front = mix(-R, R, local);   // bank L
                } else if (cam_mode > 3.5 && cam_mode < 4.5) {
                    s = sside;  front = mix(R, -R, local);   // bank R
                } else if (cam_mode > 1.5 && cam_mode < 2.5) {
                    s = depth;  front = mix(R, 0.0, local);  // backward
                } else {
                    s = depth;  front = mix(0.0, R, local);  // forward
                }
                float band_on = (abs(band_i - band_f) < 0.5) ? 1.0 : 0.0;
                float env = sin(3.14159265 * prog);          // 0 at wrap
                wave_boost = exp(-abs(s - front) * 0.55) * band_on
                           * env * 0.30;
            }
            float hb = band * HSCALE * (0.4 + h * 0.9) * FRONGAIN
                     / (1.0 + tt * 0.35);
            if (band_i < 1.0) hb *= BASSBIAS;
            hb = min(hb, MAXTOWER);               // roofs always in view
            // mega structures climb toward the cap; small towers squat
            if (style > 0.5 && style < 1.5 && length(hw) > cell * 1.2) hb *= 1.8;
            if (style < 1.5) hb = min(hb, MAXTOWER);
            // FIXED: tiered constant heights. A tower's height is a
            // FIXED level per band (band 0 tallest) with per-tower
            // variety — it does NOT keep growing with the music, so
            // the skyline never scales up as a whole (that uniform
            // growth read as a camera zoom). The latch only decides
            // IF the tower is up: it rises once when its band first
            // fires, then stays. The wave provides the motion.
            float th = max(hb, 0.02);
            if (fixed_m > 0.5) {
                float tier = 1.0 - band_i * 0.13;    // band 0 tallest
                float varf = 0.55 + 0.45 * h;        // per-tower spread
                float up = smoothstep(0.04, 0.18, fixed_h);
                th = MAXTOWER * 0.75 * tier * varf * up;
                th = max(th, 0.02) * (1.0 + wave_boost);
                th = min(th, MAXTOWER * 0.9);
            }
            float bh;
            if (round_t > 0.5) {
                bh = cyl_hit(ro, rdc, cw, hw.x, th);
            } else {
                bh = box_hit(ro, rdc, cw, hw, th);
            }
            // ignore hits closer than the exclusion rim: the ray passes
            // through the near-field and picks up real distant towers
            if (bh > 0.6 && (bt < 0.0 || bh < bt)) {
                bt = bh; bcid = cid; bth = th;
                bround = round_t; bspire = spire_t;
                bmega = (style > 0.5 && style < 1.5 && length(hw) > cell * 1.2) ? 1.0 : 0.0;
            }
            }
        }
        // advance to the next gridline crossing (robust DDA step).
        // Push components away from zero so divisions stay finite, and
        // always cross the gridline (+eps) so no cell is skipped or
        // re-tested — re-testing burns the step budget and leaves holes.
        vec2 d2 = dirv;
        d2.x = (abs(d2.x) < 1e-4) ? 1e-4 : d2.x;
        d2.y = (abs(d2.y) < 1e-4) ? 1e-4 : d2.y;
        vec2 nxt = (floor(cc / cell) + step(vec2(0.0), d2)) * cell;
        vec2 dtv = (nxt - cc) / d2;
        float dtp = min(dtv.x, dtv.y);
        tt += max(dtp, 0.0) + 1e-4;
    }

    // ground-plane hit distance (rays pointing below the horizon)
    float tg = -1.0;
    if (rdc.y < -1e-4) tg = -ro.y / rdc.y;

    if (bt > 0.0 && (tg < 0.0 || bt < tg)) {
        // ---- nearest tower hit: draw its entry-face treatment ----
        vec3 hp = ro + rdc * bt;
        float fog = exp(-bt * 0.55);
        vec2 bc = (bcid + 0.5) * cell;
        vec2 bw = vec2(0.5 - ROAD * 0.5) * cell;
        float dy = hp.y;                                // height above street
        // hit-face local offset in world space (world = city + D)
        float dz = hp.z - (bc.y + D.y);
        float dx = hp.x - (bc.x + D.x);

        float band_i = floor(hash21(bcid * 1.7) * 5.0);
        vec3 pc = pal(palette, band_i * 0.2 + 0.1, u_seed);

        float line;
        float fill;
        float wallw;
        float is_roof = 0.0;
        if (bround > 0.5) {
            // ---- ROUND tower hit: radial rim edge + ring bands ----
            float rr = length(vec2(dx, dz));
            float rad = bw.x;                          // cylinder radius
            float rim = rad - rr;                      // 0 at silhouette
            float dedge = rim;
            is_roof = (bth - dy < 0.012) ? 1.0 : 0.0;
            line = 1.0 - clamp(dedge * WSHARP * 0.6 / max(bt, 0.5), 0.0, 1.0);
            float fband = dy / max(bth, 1e-4);
            float bands = 1.0 - min(abs(fract(fband * bth / 0.12) - 0.5)
                                    * 2.0, 1.0);
            fill = (1.0 - clamp(rim * 3.0 / cell, 0.0, 1.0)) * 0.30;
            wallw = line * mix(0.55 + bands * 0.45, 1.0, is_roof);
        } else {
            float slack_y = bth - dy;
            float slack_x = bw.x - abs(dx);
            float slack_z = bw.y - abs(dz);
            float dedge;
            float fband;
            if (slack_y <= slack_x && slack_y <= slack_z) {
                dedge = min(slack_x, slack_z);
                fband = 1.0;
                is_roof = 1.0;
            } else if (slack_x < slack_z) {
                dedge = min(min(slack_x, dy), slack_y);
                fband = dy / max(bth, 1e-4);
            } else {
                dedge = min(min(slack_z, dy), slack_y);
                fband = dy / max(bth, 1e-4);
            }
            line = 1.0 - clamp(dedge * WSHARP / max(bt, 0.5), 0.0, 1.0);
            // horizontal floor bands climbing the walls
            float bands = 1.0 - min(abs(fract(fband * bth / 0.12) - 0.5)
                                    * 2.0, 1.0);
            // fixed look: crisp edges, soft-lit faces
            float inface = 1.0 - clamp(min(slack_x, slack_z) * 8.0 / cell,
                                       0.0, 1.0);
            fill = inface * 0.30;
            wallw = line * mix(0.55 + bands * 0.45, 1.0, is_roof);
        }
        // glow scales with the R response gain
        float at = (wallw + fill) * fog
                 * (0.35 + 1.4 * bth / HSCALE * gain);
        col += pc * at / (1.0 + at * 1.2);

        // ---- VARIED: spired towers carry a softly breathing light ----
        if (bspire > 0.5) {
            // spire flavour by hash: 0 needle, 1 crown rings, 2 flare
            float sk = hash21(bcid + 27.9) * 3.0;
            float svert = clamp((dy - bth) / 0.10, 0.0, 1.0);
            float on_spire = step(bth - 0.005, dy);
            float sr2 = length(vec2(dx, dz));
            float srad = 0.035 * (1.0 - 0.75 * svert);   // tapering needle
            if (sk > 1.5) srad *= 1.0 + 0.7 * (1.0 - svert);  // flare
            if (sk > 0.5 && sk < 1.5) {
                // crown: three stacked rings
                srad = 0.022;
                float ring = abs(fract((dy - bth) / 0.03) - 0.5);
                on_spire *= step(ring, 0.30);
            }
            float is_spire = on_spire * (1.0 - smoothstep(srad * 0.6,
                                                          srad, sr2));
            // light at the spire tip: soft slow breathing (not beat-locked)
            float breath = 0.55 + 0.45 * sin(t * 1.6 + hash21(bcid) * TAU);
            col += pc * is_spire * breath * fog * 0.9;
            col += vec3(1.0) * is_spire * breath * breath * fog * 0.25;
        }

        // ---- FIXED mode: towers glow while they are up ----
        if (style > 3.5) {
            float breath = 0.75 + 0.25 * sin(t * 1.3 + hash21(bcid) * TAU);
            col += pc * (line * 0.5 + fill * 0.8) * breath * fog * 0.9;
        }

        // rooftop beacon on bass towers
        if (band_i < 1.0 && bth > 0.22 && is_roof > 0.5) {
            float blink = pow(0.5 + 0.5 * sin(t * 4.0
                                              + hash21(bcid) * TAU), 4.0);
            col += vec3(1.0, 0.25, 0.2) * blink * fog * 0.5;
        }
    } else if (tg > 0.0 && tg < MMAX) {
        // ---- street level: grid wires between the blocks ----
        vec3 gp = ro + rdc * tg;
        float fog = exp(-tg * 0.55);
        vec2 cellv = vec2(gp.x, gp.z) - D;
        cellv /= cell;
        vec2 gexp = abs(fract(cellv) - 0.5);
        float street = 1.0 - min(min(gexp.x, gexp.y) * 26.0, 1.0);
        vec3 sc = pal(palette, 0.85, u_seed);
        col += sc * street * fog * (0.10 + 0.25 * u_ch[0]);
    }

    // ---- background (E), pulsing with the main beat ----
    float bp = pow(u_beat, 1.5);
    float bgm = u_opt[2];
    if (bgm < 0.5) {                                            // GRADIENT SKY
        float sky = smoothstep(0.0, 0.7, uv.y + HORIZON + 0.2);
        col += mix(vec3(0.02, 0.01, 0.05),
                   pal(palette, 0.15, u_seed) * 0.14,
                   sky) * (0.7 + bp);
    } else if (bgm < 1.5) {                                     // FOG HORIZON
        float horiz = exp(-abs(uv.y + HORIZON) * 7.0);
        col += pal(palette, 0.5, u_seed) * horiz * (0.10 + bp * 0.8
                                                    + u_rms * 0.2);
    } else if (bgm < 2.5) {                                     // VOID
        col += vec3(0.006, 0.006, 0.010) * (1.0 + bp);
    } else {
        // ---- night sky: stars everywhere above the horizon ----
        float skyzone = smoothstep(-HORIZON - 0.02, -HORIZON + 0.10,
                                   uv.y);
        col += vec3(0.010, 0.012, 0.022) * skyzone * (1.0 + bp * 0.4);

        // star grid: one hashed star per cell, jittered, twinkling
        vec2 sgv = vec2(26.0, 26.0);
        vec2 sg = vec2(uv.x, uv.y) * sgv;
        vec2 gid = floor(sg);
        vec2 gf = fract(sg) - 0.5;
        float h1 = hash21(gid + 3.1);
        vec2 sofs = vec2(hash21(gid + 7.7), hash21(gid + 9.3)) - 0.5;
        float dStar = length(gf - sofs * 0.6);
        float tw = 0.55 + 0.45 * sin(t * 1.7 + h1 * 6.2831);
        float mid = u_ht[2];
        float high = u_ht[4];
        float resp = gain;
        float flare = 0.35 + resp * (mid * 0.5 + high * 0.7);
        float br = pow(h1, 8.0) * 0.9 * clamp(tw * flare, 0.0, 1.3);
        float star = 1.0 - smoothstep(0.028, 0.075, dStar);
        col += vec3(0.9, 0.92, 1.0) * star * br * skyzone;

        // ---- STARS + MOON (bgm 4): responsive crescent moon ----
        if (bgm > 3.5) {
            vec2 moonC = vec2(0.42, 0.34);          // upper-right sky
            vec2 md = vec2(uv.x, uv.y) - moonC;
            float mr = length(md);
            // mid-band breathing + beat kick, like synthwave's sun
            float midPulse = 1.0 + 0.22 * resp * mid;
            float rad = 0.085 * (1.0 + 0.06 * bp
                                 + 0.05 * (midPulse - 1.0));
            float aa = 0.004;
            float disc = 1.0 - smoothstep(rad - aa, rad + aa, mr);
            // bite: offset circle subtracted to carve the crescent
            vec2 biteC = moonC + vec2(0.035, 0.020) * (rad / 0.085);
            float bite = 1.0 - smoothstep(rad * 0.92 - aa,
                                          rad * 0.92 + aa,
                                          length(vec2(uv.x, uv.y) - biteC));
            float moon = disc * bite;
            // earthshine: faint full-disc behind the crescent
            float shine = (1.0 - smoothstep(rad - aa, rad + aa, mr))
                        * 0.06;
            // halo breathes with the mid band
            col += vec3(0.92, 0.94, 1.0)
                 * (moon * (0.85 + 0.5 * resp * mid)
                    + shine + exp(-mr * 16.0) * 0.10
                      * (0.5 + resp * mid)) * skyzone;
        }
    }

    col *= """ + str(MASTER_GAIN) + """;
    col = col / (1.0 + SHLD * max(max(col.r, col.g), col.b));
    frag = vec4(clamp(col, vec3(0.0), vec3(CEIL)), 1.0);
}
"""

Q_LABELS = ["EVEN", "CLUSTERS", "ROUND", "VARIED", "FIXED"]
Q_VALUES = [0.0, 1.0, 2.0, 3.0, 4.0]
W_LABELS = ["VAPOR", "SODIUM", "MONO", "AURORA", "RANDOM"]
W_VALUES = [0.0, 1.0, 2.0, 3.0, 4.0]
E_LABELS = ["GRADIENT SKY", "FOG HORIZON", "VOID", "STARS",
            "STARS + MOON"]
E_VALUES = [0.0, 1.0, 2.0, 3.0, 4.0]
DENSITY_LABELS = ["AIRY", "LIGHT", "CITY", "DENSE", "PACKED", "WALL"]
DENSITY_VALUES = [0.5, 0.75, 1.0, 1.5, 2.2, 3.0]
CAMERA_LABELS = ["HIGH GLIDE", "FORWARD", "BACKWARD",
                 "BANK LEFT", "BANK RIGHT", "AUTO TOUR",
                 "HIGH GLIDE REV"]
CAMERA_VALUES = [0.0, 1.0, 2.0, 3.0, 4.0, 5.0, 6.0]


class WireframeCityScene(Scene):
    scene_id = "wireframe_city"
    display_name = "Wireframe City"
    FRAG_SRC = FRAG_SRC
    default_params = (1.0, 0.6, 0.5, 1.0)

    OPTS = standard_opts(
        MODE("DISTRICT", Q_LABELS, Q_VALUES),
        color=opt("COLOR", W_LABELS, W_VALUES),
        background=BACKGROUND("BG", E_LABELS, E_VALUES),
        responsiveness=RESPONSIVENESS(),
        extra4=contextual("DENSITY", DENSITY_LABELS, DENSITY_VALUES,
                          tunable=True, lo=0.3, hi=4.0, step=0.05),
        extra5=contextual("CAMERA", CAMERA_LABELS, CAMERA_VALUES),
    )

    def __init__(self):
        super().__init__()
        self._ht = [0.0] * 5        # persistent smoothed tower heights
        # FIXED mode: latched run-max of each band's height — towers
        # reach their peak and stay there (the camera eventually
        # carries them out of view). Resets after FIXED_SILENCE seconds
        # of silence so the next track starts a fresh skyline.
        self._fixed = [0.0] * 5
        self._wave_phase = 0.0
        self._silent_t = 0.0
        # Y-mode transition state: eased 0->1 blend after a Y change,
        # plus the mode value being transitioned away from.
        self._cam_prev = 0.0
        self._cam_t = 1.0            # 1.0 = transition finished
        self._cam_last = None

    def update_cpu(self, app, vals, dt, now):
        # ---- Y-mode transition easing: when the Y slot changes, ease
        # 0->1 over CAM_EASE seconds; the shader cross-fades all camera
        # terms from the previous mode to the new one.
        cam_now = None
        try:
            cam_now = float(app.mode_uniforms()[5])
        except Exception:
            cam_now = self._cam_last
        if cam_now is not None:
            if self._cam_last is None:
                self._cam_last = cam_now
            elif cam_now != self._cam_last:
                self._cam_prev = self._cam_last
                self._cam_last = cam_now
                self._cam_t = 0.0
        if self._cam_t < 1.0:
            self._cam_t = min(1.0, self._cam_t + dt / CAM_EASE)
        # asymmetric envelope: gentle eased rise, slow exponential decay.
        # Height is compressed (gamma ~2.2 + range squeeze) so quiet
        # passages yield modest towers and only sustained loud energy
        # drives a bar toward its maximum.
        for i in range(5):
            v = float(vals[i]) if vals and i < len(vals) else 0.0
            target = max(0.0, v) ** 2.8 * 0.62
            if target > self._ht[i]:
                k = 1.0 - HEIGHT_ATTACK * dt
                self._ht[i] += (target - self._ht[i]) * k
            else:
                self._ht[i] *= max(0.0, 1.0 - HEIGHT_DECAY * dt)

        # ---- FIXED latch: run-max per band, reset on long silence ----
        loudest = 0.0
        for i in range(5):
            v = float(vals[i]) if vals and i < len(vals) else 0.0
            loudest = max(loudest, v)
            if self._ht[i] > self._fixed[i]:
                self._fixed[i] = self._ht[i]
        if loudest < 0.05:
            self._silent_t += dt
            if self._silent_t > FIXED_SILENCE:
                self._fixed = [0.0] * 5
                self._silent_t = 0.0
        else:
            self._silent_t = 0.0
        # wave clock for the front-to-back sweep (shader-side spatial
        # boost, see u_wave): wraps once per FIXED_WAVE seconds
        self._wave_phase = (self._wave_phase + dt / FIXED_WAVE) % 1.0

    def bind_uniforms(self, prog, app, vals, data, now):
        super().bind_uniforms(prog, app, vals, data, now)
        self._set(prog, "u_ht", tuple(self._ht))
        self._set(prog, "u_fixed", tuple(self._fixed))
        self._set(prog, "u_wave", float(self._wave_phase))
        # ease the Y change: smoothstep for a soft in/out ramp
        x = max(0.0, min(1.0, self._cam_t))
        smooth = x * x * (3.0 - 2.0 * x)
        self._set(prog, "u_camt", float(smooth))
        self._set(prog, "u_cam_prev", float(self._cam_prev))
