# dazzle/shaders.py
# GLSL sources: universal effect shader supporting:
#   u_scene == 0 : legacy "parts" 2D feedback system (true kaleidoscope)
#   u_scene 1-18 : procedural scenes
#     1 Hyper Tunnel   2 Pipe Dreams   3 Fractal Flight   4 Starfield Vortex
#     5 Nebula Lightshow   6 Flying Stars   7 Aurora Drift   8 Laser Rave
#     9 Plasma Swirl  10 Etch-a-Sketch  11 Vortex Storm  12 Nebula Ribbons
#     13 Nebula Bloom  14 Plasma Warp  15 Plasma Tide  16 Comet Lines
#     17 Synthwave Drive  18 Sound Wave
# GLOBAL SAFETY: brightness caps everywhere — no scene may reach white.
# Epilepsy safety: volume never drives jerk scintillation; per-scene
# pulses are capped so max screen luminance stays well below white.

MAX_PARTS = 16
ETCH_SLOTS = 8          # max simultaneous etch pens (arrays below)
LINE_SLOTS = 64         # max comet-line agents
VERT_SRC = """
#version 330
in vec2 in_pos;
out vec2 v_uv;
void main() {
    v_uv = in_pos * 0.5 + 0.5;
    gl_Position = vec4(in_pos, 0.0, 1.0);
}
"""

FRAG_SRC = """
#version 330
#define MAXP __MAXP__
#define ESLOTS __ESLOTS__
#define LSLOTS __LSLOTS__
uniform sampler2D u_prev;
uniform vec2  u_res;
uniform float u_time;
uniform float u_dt;
uniform float u_beat;
uniform float u_rms;
uniform float u_decay;
uniform float u_beat_flash;
uniform float u_dim;
uniform float u_zoom;
uniform float u_spin;
uniform float u_pull;
uniform float u_hue_rot;
uniform float u_kaleido;
uniform float u_seed;
uniform float u_bv[5];
uniform float u_bh[5];
uniform float u_ba[5];
uniform int   u_scene;
uniform float u_s[4];
uniform float u_etch_id[ESLOTS];   // stable identity of each pen (ink hue)
uniform float u_etch_age[ESLOTS];  // seconds since each pen started
uniform float u_etch_end[ESLOTS];  // each pen's full lifetime
uniform float u_etch_b[ESLOTS];    // band driving each pen
uniform vec2  u_etch_p0[ESLOTS];   // pen position last frame (CPU sim)
uniform vec2  u_etch_p1[ESLOTS];   // pen position this frame (CPU sim)
uniform int   u_etch_n;
uniform vec2  u_comet_p0[LSLOTS];  // comet segment start (CPU sim)
uniform vec2  u_comet_p1[LSLOTS];  // comet segment end (CPU sim)
uniform int   u_comet_n;
uniform int   u_np;
uniform int   u_pt[MAXP];
uniform int   u_pb[MAXP];
uniform float u_ph[MAXP];
uniform vec4  u_pp[MAXP];
in  vec2 v_uv;
out vec4 frag;

#define ETCH_LIFE 45.0

mat2 rot(float a) {
    float c = cos(a), s = sin(a);
    return mat2(c, -s, s, c);
}

vec3 hsv(float h, float s, float v) {
    vec3 k = mod(vec3(5.0, 3.0, 1.0) + h * 6.0, 6.0);
    return v - v * s * clamp(min(k, 4.0 - k), 0.0, 1.0);
}

float hash11(float n) { return fract(sin(n) * 43758.5453); }
float hash21(vec2 p) {
    return fract(sin(dot(p, vec2(127.1, 311.7))) * 43758.5453);
}

float noise(vec3 x) {
    vec3 i = floor(x), f = fract(x);
    f = f * f * (3.0 - 2.0 * f);
    float n = i.x + i.y * 57.0 + i.z * 113.0;
    return mix(mix(mix(hash11(n), hash11(n + 1.0), f.x),
                   mix(hash11(n + 57.0), hash11(n + 58.0), f.x), f.y),
               mix(mix(hash11(n + 113.0), hash11(n + 114.0), f.x),
                   mix(hash11(n + 170.0), hash11(n + 171.0), f.x), f.y),
               f.z);
}

float fbm(vec3 p) {
    float v = 0.0, a = 0.5;
    for (int i = 0; i < 3; i++) {
        v += a * noise(p);
        p *= 2.03;
        a *= 0.5;
    }
    return v;
}

// ------------------------------------------------------------------
// 1: HYPER TUNNEL — analytic square-tunnel intersection. Speed capped
// at ~70% of the old max (fix #8); brightness kept as-is.
// ------------------------------------------------------------------
vec3 sceneTunnel(vec2 uv, float t) {
    float speed = u_s[0] * (1.4 + 4.2 * u_bv[0]);
    float hueA = u_s[1] + t * 0.012 + 0.10 * sin(t * 0.11);
    float gs = 2.0 + u_s[2] * 3.0;
    float glow = u_s[3];

    vec3 ro = vec3(0.4 * sin(t * 0.7), 0.35 * cos(t * 0.9), t * speed);
    vec3 rd = normalize(vec3(uv, 1.4));
    rd.xy *= rot(sin(t * 0.5) * 0.4 + u_bv[2] * 0.8);

    float R = 1.15 + 0.25 * sin(ro.z * 0.25 + t * 0.8)
                  + 0.15 * u_bv[0] * sin(ro.z * 0.9);

    float best = 1e9;
    float wallAxis = 0.0;
    float cand;
    cand = (R - ro.x) / rd.x;  if (cand > 0.001 && cand < best) { best = cand; wallAxis = 0.0; }
    cand = (-R - ro.x) / rd.x; if (cand > 0.001 && cand < best) { best = cand; wallAxis = 0.0; }
    cand = (R - ro.y) / rd.y;  if (cand > 0.001 && cand < best) { best = cand; wallAxis = 1.0; }
    cand = (-R - ro.y) / rd.y; if (cand > 0.001 && cand < best) { best = cand; wallAxis = 1.0; }
    best = min(best, 39.0);

    vec3 hp = ro + rd * best;
    float wz = hp.z;
    float wo = (wallAxis < 0.5) ? hp.y : hp.x;

    float depthFade = exp(-best * 0.09);
    vec3 col = hsv(fract(hueA + 0.55), 0.65, 0.05 * depthFade);

    vec2 gw = vec2(wo, wz) * gs;
    vec2 cw = floor(gw);
    float cellH = hash21(cw + u_seed);
    vec2 gf = abs(fract(gw) - 0.5) * 2.0;
    float line = max(smoothstep(0.88, 0.98, gf.x),
                     smoothstep(0.88, 0.98, gf.y));
    float flick = 0.75 + 0.25 * hash11(cw.x * 7.7 + cw.y * 13.1
                                       + floor(t * 8.0));
    col += hsv(fract(hueA + 0.45 + cellH * 0.25), 0.85,
               line * depthFade
               * (0.30 + 1.8 * u_bv[2] + 0.9 * u_bv[3] * flick)
               * glow);

    float wash = fbm(vec3(vec2(wo, wz) * 1.5, t * 0.2));
    col += hsv(fract(hueA + 0.7), 0.7,
               wash * wash * depthFade * (0.06 + 0.5 * u_bv[1]) * glow);

    float dcorner = max(R - abs(wo), 0.0);
    float stripe = 0.5 + 0.5 * sin(wz * 6.0 - t * 18.0 + u_bv[1] * 4.0);
    float pipe = exp(-dcorner * 22.0) * (0.55 + 0.9 * stripe)
               * (0.5 + 1.6 * u_bv[1]);
    col += hsv(fract(hueA + 0.08 + 0.2 * sin(t * 0.05)), 0.9,
               pipe * depthFade * glow * 1.4);
    col += vec3(pipe * depthFade * 0.25);

    for (int l = 0; l < 3; l++) {
        float fl = float(l) + 1.0;
        vec2 sp = uv * u_res.y / (fl * 90.0);
        sp.x -= t * (4.0 + 6.0 * u_bv[4]) / fl;
        sp.y += sin(t * 0.2 + fl) * 1.5;
        vec2 cell = floor(sp);
        vec2 f = fract(sp) - 0.5;
        vec2 spos = (vec2(hash21(cell + fl * 31.0),
                          hash21(cell + fl * 57.0)) - 0.5) * 0.8;
        float d = length(f - spos);
        float hsel = hash21(cell + fl * 91.0);
        float star = smoothstep(0.05 / fl, 0.0, d) * step(0.75, hsel);
        float streakX = smoothstep(0.05 / fl, 0.0,
                                   length(vec2(f.x - spos.x - 0.06,
                                               f.y - spos.y)));
        float st = max(star, streakX * star * 2.0);
        col += mix(vec3(0.75, 0.82, 1.0),
                   hsv(fract(hueA + hsel), 0.85, 1.0), 0.5)
             * st * (0.35 + 2.2 * u_bv[4]);
    }

    col += hsv(fract(hueA + 0.1), 0.75,
               exp(-best * 0.28) * (0.15 + 0.5 * u_bv[0]));
    col += hsv(fract(hueA + 0.1), 0.75,
               exp(-length(uv) * 4.0) * (0.15 + 0.9 * u_bv[0] + 0.5 * u_beat));
    return col;
}

// ------------------------------------------------------------------
// 2: PIPE DREAMS — edges now chosen by max/min of four hashes, so
// segments connect RANDOM edge pairs (horizontal AND vertical AND
// mixed-angle corners — fix #10). Scroll speed heavily capped; all
// brightness terms capped below white.
// ------------------------------------------------------------------
vec3 scenePipes(vec2 uv, float t) {
    float speed = u_s[0] * (0.12 + 0.18 * u_bv[0] + 0.08 * u_beat);
    float hueA = u_s[1] + t * 0.01;
    float cellN = mix(6.0, 10.0, u_s[2]);
    float glow = u_s[3] * 1.2;

    vec2 p = uv * cellN;
    p.y += t * speed;
    p.x += sin(t * 0.6) * 0.15;

    float best = 1e9;
    float bestHue = 0.0;
    float bestT = 0.0;
    float bestPhase = 0.0;

    for (int oy = -1; oy <= 1; oy++) {
        for (int ox = -1; ox <= 1; ox++) {
            vec2 cid = floor(p) + vec2(float(ox), float(oy));
            vec2 lc = fract(p) - vec2(float(ox), float(oy));

            // rank the four edge hashes; connect the highest-scoring
            // edge to the lowest — gives uniformly random pairs, so
            // horizontal runs are exactly as likely as vertical.
            float hs[4];
            hs[0] = hash21(cid * 1.19 + u_seed);
            hs[1] = hash21(cid * 1.31 + u_seed + 1.0);
            hs[2] = hash21(cid * 1.47 + u_seed + 2.0);
            hs[3] = hash21(cid * 1.63 + u_seed + 3.0);
            int iA = 0; int iB = 1;
            for (int e = 0; e < 4; e++) {
                if (hs[e] > hs[iA]) iA = e;
                if (hs[e] < hs[iB]) iB = e;
            }
            vec2 mids[4];
            mids[0] = vec2(0.5, 0.0); mids[1] = vec2(1.0, 0.5);
            mids[2] = vec2(0.5, 1.0); mids[3] = vec2(0.0, 0.5);
            vec2 a = mids[iA];
            vec2 b = mids[iB];

            vec2 lp = lc;
            vec2 ab = b - a;
            float tt = clamp(dot(lp - a, ab) / max(dot(ab, ab), 1e-5), 0.0, 1.0);
            float dist = length(lp - (a + ab * tt));
            float hh = hash21(cid * 3.3 + u_seed + 9.7);
            if (dist < best) {
                best = dist;
                bestHue = fract(hueA + hh);
                bestT = tt;
                bestPhase = hh;
            }
        }
    }

    float r = 0.075 + 0.015 * u_bv[1];
    float rim = smoothstep(r, r * 0.72, best)
              * smoothstep(r * 0.35, r * 0.62, best);
    float body = smoothstep(r * 0.55, 0.0, best);
    float halo = exp(-best * 9.0) * 0.30;

    float beadPos = fract(t * (0.25 + 0.3 * u_bv[2]) + bestPhase * 6.28);
    float bead = exp(-abs(bestT - beadPos) * 30.0);

    vec3 col = hsv(bestHue, 0.85, (rim * (0.45 + 0.65 * u_bv[2])) * glow);
    col += hsv(fract(bestHue + 0.5), 0.6,
               body * (0.15 + 0.35 * u_bv[0]) * glow);
    col += hsv(bestHue, 0.5, halo * (0.15 + 0.45 * u_bv[0]));
    col += vec3(bead * rim * (0.5 + 0.6 * u_bv[4]) * glow);
    col *= 0.9 + 0.2 * exp(-length(uv) * 1.5);
    return col;
}

// ------------------------------------------------------------------
// 3: FRACTAL FLIGHT — audio sensitivity reduced (fix #11): smaller
// jitter, softer band coupling on veins/halo/backdrop.
// ------------------------------------------------------------------
vec3 sceneFractal(vec2 uv, float t) {
    float hueA = u_s[1];
    float detail = 2.0 + u_s[2] * 6.0;
    float glow = u_s[3];

    vec2 home = vec2(-0.72, 0.18);
    float cyc = t * 0.11;
    float ease = 0.5 - 0.5 * cos(cyc * 6.2831853);
    vec2 excursion = vec2(
        0.30 * sin(cyc * 12.566 + u_seed * 0.01),
        0.22 * cos(cyc * 9.42 + 1.7)) * ease;
    vec2 jitter = vec2(sin(t * 0.31 + u_bv[2] * 0.8),
                       cos(t * 0.23 + u_bv[1] * 0.6)) * 0.02;
    vec2 cc = home + excursion + jitter;

    float cycleT = mod(t, 36.0);
    float z;
    if (cycleT < 14.0) {
        z = mix(1.35, 0.30, cycleT / 14.0);
    } else if (cycleT < 30.0) {
        float ph = (cycleT - 14.0) / 16.0;
        z = 0.30 + 0.08 * (0.5 - 0.5 * cos(ph * 6.2831853));
    } else {
        float ph = (cycleT - 30.0) / 6.0;
        z = mix(0.38, 1.35, ph * ph);
    }
    z *= 1.0 - 0.03 * u_bv[0];
    vec2 c = uv * z;
    c *= rot(t * 0.07);

    vec2 zz = c;
    float m = 0.0;
    float md = 1e9;
    for (int i = 0; i < 80; i++) {
        zz = vec2(zz.x * zz.x - zz.y * zz.y,
                  2.0 * zz.x * zz.y) * detail * 0.5 + cc;
        float dm = dot(zz, zz);
        md = min(md, dm);
        if (dm > 64.0) break;
        m += 1.0;
    }
    float orbit = sqrt(md);
    float smoothI = m - log2(log2(max(dot(zz, zz), 1.0))) + 4.0;

    float veins = smoothstep(0.0, 0.35, orbit) * orbit * 3.0;
    vec3 col = hsv(fract(hueA + smoothI * 0.03 + t * 0.01), 0.9,
                   (veins + 0.35 * u_bv[0]) * glow + smoothI / 80.0 * 0.7);
    col += hsv(fract(hueA + 0.45 + u_bh[3] * 0.3), 0.7,
               exp(-abs(orbit - 0.08) * 14.0) * (0.5 + 2.0 * u_bv[1]));
    col += hsv(fract(hueA + 0.7), 0.85,
               fbm(vec3(uv * 3.0, t * 0.1)) * (0.10 + u_bv[3] * 0.45));
    return col;
}

// ------------------------------------------------------------------
// 4: STARFIELD VORTEX — max warp speed capped ~50% (fix #12), gentler
// streaks, softer nebula gates; slow hue drift for more variation.
// ------------------------------------------------------------------
vec3 sceneStarfield(vec2 uv, float t) {
    float warp = u_s[0] * (0.5 + 1.2 * u_bv[0] + 0.4 * u_beat);
    float hueA = u_s[1] + t * 0.01;
    float glow = u_s[3] * 1.3;

    float r = length(uv);
    float a = atan(uv.y, uv.x) + 2.5 / (r + 0.2) - (t * 0.35 + 0.6 * u_bv[2]);
    vec2 suv = vec2(cos(a), sin(a)) * r;

    vec3 col = vec3(0.0);
    for (int l = 0; l < 5; l++) {
        float fl = float(l) + 1.0;
        float z = fract(t * warp * 0.1 * fl + hash11(fl));
        float scale = mix(30.0, 4.0, z) / (0.5 + fl);
        vec2 g = suv * scale;
        vec2 cell = floor(g);
        vec2 f = fract(g) - 0.5;
        float h = hash21(cell + fl * 17.0);
        float star = smoothstep(0.08, 0.0, length(f - 0.25 * (vec2(
                        hash21(cell + 3.1), hash21(cell + 7.7)) - 0.5)))
                   * step(0.72, h);
        float streak = star * (0.5 + 2.0 * z * warp * 0.4);
        vec3 scol = mix(vec3(0.7, 0.8, 1.0),
                        hsv(fract(hueA + h), 0.9, 1.0), 0.6);
        col += scol * streak * (0.7 + 2.0 * u_bv[4]);
    }

    float bassGate = u_bv[0] * u_bv[0];
    float n = fbm(vec3(suv * 2.5, t * 0.15));
    float n2 = fbm(vec3(suv * 5.0 + 10.0, t * 0.1));
    col += hsv(fract(hueA + n * 0.5), 1.0,
               n * n * (0.15 + 2.0 * bassGate) * glow);
    col += hsv(fract(hueA + 0.5 + n2 * 0.5), 0.95,
               n2 * (0.1 + 1.5 * bassGate) * glow);
    col += hsv(fract(hueA), 0.6,
               exp(-r * 5.0) * (0.15 + 1.6 * u_bv[0]) * (0.5 + u_beat));
    return col;
}

// ------------------------------------------------------------------
// 5: NEBULA LIGHTSHOW — beams keep their constant base rotation and
// audio swing, but beam brightness capped; expanding beat ring capped
// well down (fixes #3 and #13).
// ------------------------------------------------------------------
vec3 sceneLightshow(vec2 uv, float t) {
    float speed = u_s[0];
    float hueA = u_s[1];
    float glow = u_s[3] * 1.3;

    vec2 p = uv * (2.0 - 0.9 * u_bv[0]);
    p *= rot(t * 0.05);
    float w1 = fbm(vec3(p * 1.5, t * 0.3 * speed));
    float w2 = fbm(vec3(p * 3.0 + w1 * 2.0, t * 0.2 * speed));
    float v = fbm(vec3(p * 2.0 + w2 * 2.5, t * 0.4 * speed));

    float bgHue = fract(hueA + v * 0.4 + u_bh[1] * 0.6 + u_bh[3] * 0.4);
    vec3 col = hsv(bgHue, 0.95,
                   pow(v, 1.6) * (0.6 + 2.2 * u_bv[1]) * glow);

    for (int o = 0; o < 5; o++) {
        float fo = float(o);
        float ang = t * (0.2 + 0.13 * fo) + fo * 1.26;
        vec2 op = vec2(cos(ang), sin(ang)) * (0.18 + 0.16 * fo)
                  * (1.0 + 0.3 * u_bv[o]);
        float orb = exp(-length(uv - op) * (10.0 - 4.0 * u_bv[o]));
        col += hsv(u_bh[o], 0.85, orb * (0.3 + 1.8 * u_bv[o]) * glow);
    }

    float r = length(uv);
    float a = atan(uv.y, uv.x);
    float beams = 3.0 + u_s[2] * 9.0 + floor(u_bv[2] * 6.0);
    float sweep = t * (0.5 + 1.0 * u_bv[3]) + w1 * 3.0;
    float beam = pow(abs(sin(a * beams + sweep)), 8.0);
    col += hsv(fract(bgHue + 0.3), 0.9,
               beam * exp(-r * 1.6) * (0.35 + 1.8 * u_bv[2]));

    float conf = pow(hash21(floor(uv * u_res / 9.0) + floor(t * 24.0)), 14.0);
    col += hsv(fract(hueA + hash21(floor(uv * 20.0))), 0.5,
               conf * u_bv[4] * (1.2 + 2.5 * u_beat));

    float ringPh = fract(t * 0.5);
    float ring = exp(-abs(r - ringPh * 1.2) * 14.0)
               * u_beat * (1.0 + 1.0 * u_bv[0]) * 0.7;
    col += hsv(fract(hueA + 0.5), 0.7, ring);

    col *= 0.6 + 0.7 * u_rms;
    return col;
}

// ------------------------------------------------------------------
// 6: FLYING STARS — stars and halos respond BRIGHTER to their band
// (fix #14) while the nebula stays gentle.
// ------------------------------------------------------------------
vec3 sceneFlyingStars(vec2 uv, float t) {
    float speed = u_s[0];
    float hueA = u_s[1];
    float density = 0.30 + u_s[2] * 0.5;
    float glow = u_s[3];

    vec3 col = vec3(0.0);

    for (int l = 0; l < 5; l++) {
        float b = u_bv[l];
        float flare = b * b;
        float fl = float(l);
        float z = fract(t * speed * (0.14 + 0.05 * fl) + hash11(fl * 3.7));
        float scale = mix(22.0, 5.0, z) * (1.0 + 0.25 * fl);
        vec2 g = uv * scale + vec2(hash11(fl + 9.0) * 100.0);
        vec2 cell = floor(g);
        vec2 f = fract(g) - 0.5;

        float h = hash21(cell + fl * 61.0);
        if (h > 1.0 - density * (0.45 + 0.08 * fl)) {
            vec2 offs = (vec2(hash21(cell + 1.3), hash21(cell + 2.7)) - 0.5)
                        * 0.85;
            float dist = length(f - offs);
            float size = 0.035 + 0.14 * flare + 0.015 * fl;
            float life = smoothstep(0.0, 0.18, z)
                       * (1.0 - smoothstep(0.82, 1.0, z));
            float star = smoothstep(size, 0.0, dist) * life;
            float halo = exp(-dist * (26.0 - 18.0 * flare))
                       * (0.15 + 4.0 * flare) * life;
            float twinkle = 0.6 + 0.4 * sin(t * 6.0 + h * 40.0)
                          + u_beat * step(0.9, h) * 1.5;
            float hueTone = fract(hueA + 0.05 + fl * 0.09 + hash21(cell) * 0.06);
            vec3 scol = hsv(hueTone, 0.85 - 0.12 * fl, 1.0);
            float visMask = 1.0;
            if (l >= 3) visMask = smoothstep(0.04, 0.30, b);
            col += vec3(star * (0.7 + 6.0 * flare) * twinkle) * visMask * glow;
            col += scol * (halo + star * star * (0.8 + 4.5 * flare))
                 * visMask * glow;
        }
    }

    float n = fbm(vec3(uv * 2.2, t * 0.1));
    float bassGate = u_bv[0] * u_bv[0];
    col += hsv(fract(hueA + 0.6), 0.85,
               n * n * (0.10 + 1.4 * bassGate) * glow);
    col += hsv(fract(hueA), 0.5,
               u_beat * u_bv[0] * 0.6 * exp(-length(uv) * 2.0));
    return col;
}

// ------------------------------------------------------------------
// 7: AURORA DRIFT — the backdrop is now a MOVING, rotating two-layer
// fbm field (no static wash), kept dark per the requirement; curtains
// capped slightly so the whole frame stays moody (also fix #15).
// ------------------------------------------------------------------
vec3 sceneAurora(vec2 uv, float t) {
    float speed = u_s[0];
    float hueA = u_s[1] + t * 0.008;
    float glow = u_s[3] * 1.2;

    vec3 col = vec3(0.0);

    // moving, slowly rotating dark backdrop (two drifting fbm layers)
    vec2 bp = uv * 1.8 + vec2(t * 0.10 * speed, t * 0.05 * speed);
    bp *= rot(t * 0.03);
    float bn = fbm(vec3(bp, t * 0.12));
    float bn2 = fbm(vec3(bp * 2.3 + 4.0, t * 0.08));
    col += hsv(fract(hueA + 0.55 + bn * 0.35 + t * 0.02), 0.75,
               bn * bn * (0.04 + 0.16 * u_rms) * glow);
    col += hsv(fract(hueA + 0.20 + bn2 * 0.5 - t * 0.015), 0.7,
               bn2 * (0.03 + 0.12 * u_bv[1]) * glow);

    for (int c = 0; c < 5; c++) {
        float fc = float(c);
        float band = u_bv[c];
        float hueC = fract(hueA + 0.09 * fc + 0.12 * sin(t * 0.07 + fc * 1.7)
                           + u_bh[c] * 0.35);
        float yBase = -0.55 + 0.22 * fc
                    + 0.10 * sin(t * (0.3 + 0.15 * fc) + fc * 1.8)
                    + 0.24 * band;
        float wave = uv.y - yBase
                   - 0.12 * sin(uv.x * (4.0 + fc * 1.5) + t * (0.8 + speed))
                   - 0.08 * fbm(vec3(uv.x * 2.0, fc, t * 0.3));
        float body = exp(-abs(wave) * (14.0 - 7.0 * band));
        float rays = 0.5 + 0.5 * sin(uv.x * (30.0 + 20.0 * u_bv[4])
                                     + t * 2.0 + fc * 5.0);
        rays = pow(rays, 2.0 + 6.0 * u_bv[4]);
        col += hsv(hueC, 0.8,
                   body * (0.22 + 2.4 * band) * (0.4 + rays) * glow);
    }
    float star = pow(hash21(floor(uv * u_res / 4.0) + 7.0), 40.0)
               * (0.5 + 1.5 * u_bv[4]);
    col += vec3(star * 0.8);
    return col;
}

// ------------------------------------------------------------------
// 8: LASER RAVE — strobe softened (epilepsy safety), otherwise intact.
// ------------------------------------------------------------------
vec3 sceneLaserRave(vec2 uv, float t) {
    float speed = u_s[0];
    float glow = u_s[3] * 1.5;

    float sx = (hash11(u_seed) - 0.5) * 0.5
             + 0.45 * sin(t * 0.23 + u_seed * 0.01)
             + 0.20 * sin(t * 0.61 + 2.0);
    float sy = -0.25 - 0.3 * hash11(u_seed + 4.2)
             + 0.22 * sin(t * 0.17 + 1.3);

    float seg = floor(t / 18.0);
    float h0 = hash11(seg + u_seed * 0.001);
    float h1 = hash11(seg + 1.0 + u_seed * 0.001);
    float blend = smoothstep(16.0, 18.0, mod(t, 18.0));
    float hueA = u_s[1] + mix(h0, h1, blend) * 0.85 + h0;

    float hRot = hash11(u_seed + 9.1);
    vec2 src = vec2(sx, sy);
    float r = length(uv - src);
    vec2 dir = uv - src;
    float da = atan(dir.y, dir.x);

    vec3 col = hsv(fract(hueA + 0.65 + hRot * 0.2), 0.85,
                   (0.12 + 1.0 * u_bv[0] + 0.4 * u_beat)
                   * exp(-abs(uv.y - sy) * 3.5) * glow);

    float nl = 4.0 + u_s[2] * 8.0;
    float sweep = sin(da * nl + t * (1.0 + 2.0 * u_bv[3]) * speed);
    float sweep2 = sin(da * nl - t * (1.3 + 1.4 * u_bv[2]) * speed + 2.0);
    float laser = pow(max(sweep, 0.0), 20.0) + pow(max(sweep2, 0.0), 20.0);
    col += hsv(fract(hueA + 0.1 + hRot + da * 0.05), 0.9,
               laser * (0.5 + 2.5 * u_bv[2]) * exp(-r * 1.1) * glow);

    float strobe = u_beat * step(0.6, hash11(floor(t * 8.0)));
    col += vec3(strobe * 0.20 * (0.4 + u_bv[0]));

    float sp = pow(hash21(floor(uv * u_res / 7.0) + floor(t * 30.0)), 16.0);
    col += hsv(fract(hueA + hRot + hash21(floor(uv * 15.0))), 0.5,
               sp * u_bv[4] * 3.0);

    float ring = exp(-abs(r - fract(t * 0.7) * 1.8) * 12.0)
               * u_bv[1] * 1.4;
    col += hsv(fract(hueA + 0.3 + hRot), 0.8, ring);
    return col;
}

// ------------------------------------------------------------------
// 9: PLASMA SWIRL (kept as-is)
// ------------------------------------------------------------------
vec3 sceneSwirl(vec2 uv, float t) {
    float speed = u_s[0];
    float twist = 1.0 + u_s[2] * 6.0;
    float glow = u_s[3];

    float hueA = fract(u_s[1] + hash11(u_seed) * 0.97
                       + 0.10 * sin(t * 0.05) + t * 0.006);

    vec2 p = uv * 1.6;
    float ang = twist * (length(p) - 0.4 * u_bv[0]) - t * (0.4 + speed);
    p = rot(ang) * p;
    float w = fbm(vec3(p * 1.2 + vec2(t * 0.1 * speed, 0.0), t * 0.15));
    float v = fbm(vec3(p * 2.0 + w * 1.8, t * 0.2 * speed));

    float gate = v + 0.25 * u_bv[1] * sin(t * 2.0);
    float tone = step(0.5, gate);
    vec3 ca = hsv(hueA, 0.75, 0.55 + 0.45 * glow);
    vec3 cb = hsv(fract(hueA + 0.5), 0.65, 0.18 + 0.25 * glow);
    vec3 col = mix(cb, ca, tone);

    float edge = smoothstep(0.48, 0.5, gate) * smoothstep(0.52, 0.5, gate);
    col += vec3(edge * (0.2 + 0.8 * u_bv[2]));
    col *= 1.0 + 0.3 * u_bv[4] * tone;
    col *= 0.85 + 0.35 * u_rms;
    return col;
}

// ------------------------------------------------------------------
// 10: ETCH-A-SKETCH — pens trace continuous segment paths (p0->p1)
// for their FULL staggered lifetime (u_etch_end from the app), then
// history eases toward the 12% ember floor. Fix #1: brightness hard-
// capped — punch, ball and halo gains reduced so the canvas never
// flashes toward white.
// ------------------------------------------------------------------
vec3 sceneEtch(vec2 uv, float t, out float birthOut) {
    birthOut = 0.0;
    vec3 col = vec3(0.0);
    for (int i = 0; i < ESLOTS; i++) {
        if (i >= u_etch_n) break;
        float age = u_etch_age[i];
        float id = u_etch_id[i];
        float bi = clamp(u_etch_b[i], 0.0, 4.0);
        float b = u_bv[int(bi)];

        vec2 p0 = u_etch_p0[i];
        vec2 p1 = u_etch_p1[i];
        vec2 pa = uv - p0;
        vec2 ba = p1 - p0;
        float hcap = clamp(dot(pa, ba) / max(dot(ba, ba), 1e-8), 0.0, 1.0);
        float dist = length(pa - ba * hcap);

        float lineR = 0.006 + 0.003 * b;
        float core = smoothstep(lineR, lineR * 0.3, dist);
        float aura = exp(-dist * 70.0) * 0.35;

        float h1 = hash11(id * 41.7);
        float h2 = hash11(id * 17.3 + 5.1);
        float mx = 0.5 + 0.5 * sin(t * (0.5 + 0.5 * hash11(id * 3.1)) + id);
        vec3 ink = hsv(fract(mix(h1, h2, mx)), 0.95, 1.0);

        // full staggered lifetime, eased out over the final 5s
        float emitEnd = max(u_etch_end[i], 6.0);
        float emit = smoothstep(0.0, 0.4, age)
                   * (1.0 - smoothstep(emitEnd - 5.0, emitEnd, age));

        // capped punch: gentle response, never blows to white
        float punch = 0.85 + 0.45 * u_rms + 0.45 * b + 0.25 * u_beat * u_bv[0];
        col += ink * (core + aura) * emit * punch;

        // glowing ball at the pen head (capped)
        float bd = length(uv - p1);
        float ballCore = smoothstep(0.010 + 0.006 * b, 0.0, bd);
        float ballHalo = exp(-bd * 40.0) * 0.55;
        col += ink * ballCore * emit * (0.85 + 0.7 * b + 0.25 * u_beat);
        col += ink * ballHalo * emit * (0.35 + 0.45 * b);
        col += vec3(ballCore * emit * 0.12);

        if (emit > 0.0 && (core > 0.02 || aura > 0.02 || ballCore > 0.05)) {
            birthOut = t;
        }
    }
    return col;
}

// ------------------------------------------------------------------
// 11: VORTEX STORM (also scene "Vortex Storm 2") — flow speed capped
// ~55% of the old max and beat kick softened (fix #2 / #7); overall
// energy ceiling brought in line with the other scenes.
// ------------------------------------------------------------------
vec3 sceneVortex(vec2 uv, float t) {
    float hueA = u_s[1];
    float glow = u_s[3] * 1.2;
    float arms = 2.0 + floor(u_s[2] * 4.0) * 2.0;

    float r = length(uv) + 1e-4;
    float a = atan(uv.y, uv.x);

    float flowSpeed = 0.6 + 1.2 * u_bv[0] + 0.5 * u_beat;
    float phase = a * arms + 6.0 * log(r) - t * flowSpeed * 1.6;
    float arm = 0.5 + 0.5 * sin(phase);
    float armGlow = pow(arm, 3.0);

    float centerFade = smoothstep(0.10, 0.30, r);
    armGlow *= centerFade;

    float energy = 0.35 + 0.55 * u_bv[1] + 0.30 * u_rms;

    float radial = armGlow * (0.50 + 1.1 * energy)
                 * (0.35 + 0.65 * exp(-r * 1.1));

    vec3 col = hsv(fract(hueA + r * 0.35 + t * 0.04
                         + armGlow * 0.12),
                   0.9, radial * glow);

    float phase2 = a * (arms + 2.0) + 5.0 * log(r) + t * flowSpeed * 0.7;
    col += hsv(fract(hueA + 0.45), 0.85,
               pow(max(sin(phase2), 0.0), 4.0) * 0.14 * energy * glow
               * centerFade);

    float ring = exp(-abs(r - (0.55 + 0.25 * u_bv[3])) * 10.0)
               * (0.3 + 1.2 * u_bv[3]);
    col += hsv(fract(hueA + 0.5), 0.85, ring * glow);

    for (int i = 0; i < 3; i++) {
        float fi = float(i);
        float ph = hash11(fi * 7.3);
        float sr = fract(t * (0.10 + 0.06 * fi) * (0.7 + 0.5 * u_bv[0])
                         + ph);
        float sa = sr * 9.0 + ph * 6.2831853 + t * 0.3;
        vec2 sp = vec2(cos(sa), sin(sa)) * (0.25 + sr * 0.85);
        float d = exp(-length(uv - sp) * 26.0) * (1.0 - sr)
                * (0.3 + 1.3 * u_bv[4]);
        col += hsv(fract(hueA + 0.1 + fi * 0.2), 0.9, d * glow);
    }

    float rp = fract(t * 0.5);
    col += hsv(fract(hueA + 0.5), 0.7,
               exp(-abs(r - (0.15 + rp * 1.2)) * 12.0) * u_beat * 1.0
               * centerFade);

    col += hsv(fract(hueA), 0.7,
               exp(-abs(r - 0.14) * 16.0) * (0.10 + 0.5 * u_bv[0]
                                             + 0.3 * u_beat));
    return col;
}

// ------------------------------------------------------------------
// 12: NEBULA RIBBONS — ring and sparkle capped (flash safety).
// ------------------------------------------------------------------
vec3 sceneRibbons(vec2 uv, float t) {
    float speed = u_s[0];
    float hueA = u_s[1] + t * 0.01;
    float glow = u_s[3] * 1.3;

    vec3 col = vec3(0.0);

    for (int i = 0; i < 5; i++) {
        float fi = float(i);
        float band = u_bv[i];
        float yc = 0.42 * sin(uv.x * (1.3 + 0.35 * fi)
                              + t * (0.3 + 0.11 * fi) * speed + fi * 2.1)
                 * (0.55 + 0.45 * u_bv[(i + 1) % 5])
                 + 0.5 - 0.25 * fi;
        float d = uv.y - yc - 0.06 * fbm(vec3(uv.x * 3.0, fi, t * 0.35));
        float body = exp(-abs(d) * (9.0 - 3.5 * band));
        float sheen = 0.5 + 0.5 * sin(uv.x * 12.0 + t * 1.5 + fi);
        float hue = fract(hueA + 0.12 * fi + 0.10 * sin(t * 0.13 + fi * 2.3)
                          + u_bh[i] * 0.3);
        col += hsv(hue, 0.85,
                   body * (0.18 + 2.0 * band) * (0.55 + sheen) * glow);
    }

    float r = length(uv);
    float conf = pow(hash21(floor(uv * u_res / 9.0) + floor(t * 24.0)), 14.0);
    col += hsv(fract(hueA + hash21(floor(uv * 20.0))), 0.5,
               conf * u_bv[4] * (1.2 + 2.5 * u_beat));
    float ringPh = fract(t * 0.5);
    col += hsv(fract(hueA + 0.5), 0.7,
               exp(-abs(r - ringPh * 1.2) * 14.0)
               * u_beat * (1.0 + 1.0 * u_bv[0]) * 0.8);
    col += hsv(fract(hueA + 0.15), 0.6,
               exp(-r * 4.5) * (0.12 + 0.6 * u_bv[0]));
    col *= 0.6 + 0.7 * u_rms;
    return col;
}

// ------------------------------------------------------------------
// 13: NEBULA BLOOM — beat ring and core capped (flash safety).
// ------------------------------------------------------------------
vec3 sceneBloom(vec2 uv, float t) {
    float hueA = u_s[1] + t * 0.012;
    float glow = u_s[3] * 1.3;

    float r = length(uv);
    float a = atan(uv.y, uv.x);

    vec2 p = uv * 1.7;
    p *= rot(t * 0.06);
    float w1 = fbm(vec3(p * 1.6, t * 0.25));
    float v = fbm(vec3(p * 2.4 + w1 * 2.0, t * 0.3));
    vec3 col = hsv(fract(hueA + v * 0.45), 0.95,
                   pow(v, 1.7) * (0.25 + 1.6 * u_bv[1]) * glow);

    for (int o = 0; o < 5; o++) {
        float fo = float(o);
        float band = u_bv[o];
        float petN = 4.0 + floor(fo) * 2.0;
        float pet = sin(a * petN + t * (0.15 + 0.08 * fo) + fo * 1.9);
        float rr = 0.18 + 0.16 * fo + 0.13 * band + 0.05 * sin(t * 0.5 + fo);
        float g = exp(-abs(r - rr) * (16.0 - 5.0 * band))
                * pow(max(pet, 0.0), 2.0 + 4.0 * band);
        col += hsv(fract(hueA + 0.09 * fo + 0.08 * sin(t * 0.1 + fo)),
                   0.88, g * (0.25 + 2.0 * band) * glow);
    }

    col += hsv(fract(hueA), 0.6,
               exp(-r * 6.0) * (0.2 + 1.0 * u_bv[0] + 0.5 * u_beat));
    float rp = fract(t * 0.5);
    col += hsv(fract(hueA + 0.5), 0.7,
               exp(-abs(r - rp * 1.2) * 13.0) * u_beat * 0.9);
    col *= 0.6 + 0.7 * u_rms;
    return col;
}

// ------------------------------------------------------------------
// 14: PLASMA WARP (kept, minor cap on edge flash)
// ------------------------------------------------------------------
vec3 scenePlasmaWarp(vec2 uv, float t) {
    float speed = u_s[0];
    float glow = u_s[3];

    float hueA = fract(u_s[1] + hash11(u_seed) * 0.97 + t * 0.015);

    vec2 p = uv * 1.5;
    p += vec2(sin(uv.y * 3.0 + t * 0.7) * (0.15 + 0.35 * u_bv[0]),
              cos(uv.x * 3.5 - t * 0.6) * (0.10 + 0.30 * u_bv[4]));
    float w = fbm(vec3(p * 1.3, t * 0.18 * speed));
    float v = fbm(vec3(p * 2.2 + w * 2.2, t * 0.22 * speed));

    float gate = v + 0.22 * u_bv[2] * sin(t * 2.2);
    float tone = step(0.5, gate);
    vec3 ca = hsv(fract(hueA + 0.10 * sin(t * 0.09)), 0.8, 0.6 + 0.4 * glow);
    vec3 cb = hsv(fract(hueA + 0.5 + 0.10 * cos(t * 0.07)), 0.7,
                  0.16 + 0.24 * glow);
    vec3 col = mix(cb, ca, tone);

    float edge = smoothstep(0.48, 0.5, gate) * smoothstep(0.52, 0.5, gate);
    col += vec3(edge * (0.2 + 0.9 * u_bv[2]));
    col *= 1.0 + 0.3 * u_bv[4] * tone;
    col *= 0.85 + 0.35 * u_rms;
    return col;
}

// ------------------------------------------------------------------
// 15: PLASMA TIDE — stripe scroll NO LONGER tied to volume (fix #4).
// Volume instead lights the DARK stripe regions with a slowly
// randomized glow color (re-rolls every ~7s).
// ------------------------------------------------------------------
vec3 scenePlasmaTide(vec2 uv, float t) {
    float speed = u_s[0];
    float nStripes = clamp(3.0 + floor(u_s[2] * 5.0), 3.0, 8.0);
    int n = int(nStripes);
    float glow = u_s[3];

    float hueA = fract(u_s[1] + hash11(u_seed) * 0.97 + t * 0.012);

    float roll = t * 0.08 * speed;          // constant, music-free
    float ypix = 1.0 - (uv.y * 0.5 + 0.5) - roll;

    float total = 0.0;
    for (int i = 0; i < 8; i++) {
        if (i >= n) break;
        float fi = float(i);
        float round = floor(ypix);
        float wi = 0.35 + 0.9 * hash11(fi * 3.71 + floor(round * 0.25)
                                        + u_seed);
        total += wi;
    }

    // walk cumulative boundaries; wobbly edges from fbm along x
    float acc = 0.0;
    float fi = 0.0;
    float yTop = 0.0;
    float yBot = 0.0;
    float fracYP = fract(ypix);
    for (int i = 0; i < 8; i++) {
        if (i >= n) break;
        float fj = float(i);
        float round = floor(ypix);
        float wi = 0.35 + 0.9 * hash11(fj * 3.71 + floor(round * 0.25)
                                        + u_seed);
        float edge = (acc + wi) / total;
        edge += 0.045 * (fbm(vec3(uv.x * 2.2, fj * 7.7,
                                  t * 0.15)) - 0.5);
        if (fracYP < edge) { fi = fj; yTop = edge; break; }
        acc += wi;
        yBot = edge;
    }
    if (fi < 0.5 && fracYP >= 1.0) { fi = nStripes - 1.0; }
    float ly = clamp((fracYP - yBot) / max(yTop - yBot, 0.001), 0.0, 1.0);

    // ---- plasma fill for this stripe ----
    float band = u_bv[int(mod(fi, 5.0))];

    float w1 = fbm(vec3(uv.x * 2.5 + fi * 9.1, uv.y * 2.0, t * 0.2 * speed));
    float v = fbm(vec3(uv.x * 3.0 + w1 * 2.0 + fi * 4.7,
                       uv.y * 1.5, t * 0.25 * speed));

    float gate = v + 0.15 * band * sin(t * 1.5 + fi);
    float tone = step(0.5, gate);
    float hueP = fract(hueA + hash11(fi * 3.3 + u_seed) * 0.5
                       + 0.08 * sin(t * 0.06 + fi));
    vec3 ca = hsv(hueP, 0.8, 0.55 + 0.45 * glow);
    vec3 cb = hsv(fract(hueP + 0.5), 0.7, 0.18 + 0.25 * glow);
    vec3 sc = mix(cb, ca, tone);

    float edge = smoothstep(0.47, 0.5, gate) * smoothstep(0.53, 0.5, gate);
    sc += vec3(edge * (0.2 + 0.8 * band));

    sc *= smoothstep(0.0, 0.12, ly) * smoothstep(1.0, 0.88, ly);

    sc *= 0.9 + 0.3 * exp(-length(uv) * 1.6);
    sc *= 0.85 + 0.35 * u_rms;

    // volume glow on the DARK (cb) regions: a randomized glow hue that
    // re-rolls every ~7s, eased in with rms — smooth, never flashy
    float glowSeg = floor(t / 7.0);
    float gh0 = hash11(glowSeg * 3.7 + u_seed);
    float gh1 = hash11((glowSeg + 1.0) * 3.7 + u_seed);
    float gb = smoothstep(5.0, 7.0, mod(t, 7.0));
    float glowHue = fract(mix(gh0, gh1, gb));
    vec3 glowCol = hsv(glowHue, 0.85, 1.0);
    float dark = 1.0 - tone;
    sc += glowCol * dark * u_rms * 0.35;
    return sc;
}

// ------------------------------------------------------------------
// 16: COMET LINES — brighter persistent TAIL: each comet now feeds a
// segment trail into the same style of trail buffer trick as etch:
// drawn per-frame additive with a long fading afterimage via the
// pipe-dream style max-blend on the buffer (kept simple: wider aura +
// longer segment stamps). More comets via LINE_SLOTS=64 (fix #9).
// ------------------------------------------------------------------
vec3 sceneComets(vec2 uv, float t) {
    float glow = u_s[3] * 1.2;
    float hueA = u_s[1];
    vec3 col = vec3(0.0);

    for (int i = 0; i < LSLOTS; i++) {
        if (i >= u_comet_n) break;
        vec2 p0 = u_comet_p0[i];
        vec2 p1 = u_comet_p1[i];

        vec2 pa = uv - p0;
        vec2 ba = p1 - p0;
        float hcap = clamp(dot(pa, ba) / max(dot(ba, ba), 1e-8), 0.0, 1.0);
        float dist = length(pa - ba * hcap);
        float prog = hcap;

        float band = u_bv[int(mod(float(i), 5.0))];
        float lineR = 0.004 + 0.003 * band;
        float core = smoothstep(lineR, lineR * 0.3, dist);
        float aura = exp(-dist * 90.0) * 0.40;

        float taper = 0.25 + 0.75 * prog;
        float hue = fract(hueA + hash11(float(i) * 7.91) * 0.9
                          + t * 0.01);
        vec3 tint = hsv(hue, 0.85, 1.0);

        col += tint * core * taper * (0.5 + 1.4 * band) * glow;
        col += tint * aura * taper * (0.3 + 1.0 * band) * glow;
        col += vec3(core * prog * prog * (0.5 + 0.9 * band) * glow);
    }
    return col;
}

// ------------------------------------------------------------------
// 17: SYNTHWAVE DRIVE — endless neon grid highway seen from the
// driver's seat: perspective road with dashed lane lines, glowing
// horizon sun with scan bands, distant grid-plane hills, roadside
// light pylons streaming past. Speed rides the bass; sun and sky
// shift with the mids. Everything capped below white.
// ------------------------------------------------------------------
vec3 sceneSynthwave(vec2 uv, float t) {
    float speed = u_s[0] * (2.0 + 2.0 * u_bv[0]);       // capped
    float glow = u_s[3] * 1.2;

    // camera sway (gentle, driven by mids)
    float sway = 0.10 * sin(t * 0.5) + 0.05 * u_bv[2] * sin(t * 1.3);
    vec2 p = uv;
    p.x -= sway * (0.3 + 0.7 * (1.0 - p.y));

    float horizon = 0.12;

    // ---------- SKY ----------
    vec3 sky = vec3(0.0);
    float sunR = 0.34;
    vec2 sunC = vec2(sway * 0.4, horizon + 0.20);
    vec2 sd = p - sunC;
    sd.x *= u_res.x / u_res.y;
    float sr = length(sd);

    // sun disc with horizontal scan bands eating into it
    float disc = smoothstep(sunR, sunR - 0.015, sr);
    float bandCut = smoothstep(-0.30, 0.05, p.y
                  + 0.10 * sin(p.x * 3.0 + t * 0.2));
    float scan = mix(1.0, step(0.25, fract((p.y - horizon) * 22.0
                                           - t * 0.15)), bandCut);
    float sunHue = fract(u_s[1] + 0.05 + 0.10 * sin(t * 0.05));
    vec3 sunCol = hsv(fract(sunHue + 0.08), 0.9, 1.0);
    sky += sunCol * disc * scan * (0.55 + 0.25 * u_bv[1]) * glow;

    // sun glow halo (soft, capped)
    sky += hsv(sunHue, 0.8, exp(-sr * 5.5) * 0.35 * glow);

    // sky gradient: deep purple at top to magenta at horizon
    float sg = clamp((p.y - horizon) / 1.0, 0.0, 1.0);
    sky += mix(hsv(fract(sunHue + 0.85), 0.8, 0.22),
               hsv(fract(sunHue + 0.55), 0.85, 0.06), sg);

    // twinkling stars up top
    float starF = pow(hash21(floor(p * u_res.y / 3.0) + 11.0), 30.0)
                * smoothstep(horizon + 0.25, 0.6, p.y);
    sky += vec3(starF * (0.35 + 0.65 * u_bv[4]) * 0.5);

    // ---------- ROAD ----------
    vec3 road = vec3(0.0);
    if (p.y < horizon) {
        // perspective: z grows as y drops below the horizon
        float dz = max(horizon - p.y, 1e-4);
        float z = 0.22 / dz;
        float zx = z * (p.x - sway * 0.3);

        float roadHue = fract(u_s[1] + 0.55 + t * 0.01);

        // neon ground grid scrolling toward the viewer
        float gz = fract(z * 0.5 - t * speed * 0.12);
        float gx = fract(zx * 0.5);
        float lineZ = smoothstep(0.06, 0.0, min(gz, 1.0 - gz));
        float lineX = smoothstep(0.05, 0.0, min(gx, 1.0 - gx));
        float grid = max(lineZ, lineX);
        float fade = exp(-z * 0.16);
        road += hsv(fract(roadHue + 0.5), 0.9,
                    grid * fade * (0.45 + 0.45 * u_bv[1]) * glow);

        // lane dashes down the center
        float laneX = abs(zx) * 0.5;
        float dash = smoothstep(0.05, 0.02, laneX)
                   * step(0.3, fract(z * 0.8 - t * speed * 0.3));
        road += hsv(fract(roadHue + 0.12), 0.75,
                    dash * fade * (0.6 + 0.5 * u_bv[2]) * glow);

        // road edge rails
        float rail = smoothstep(0.05, 0.02, abs(abs(zx) - 1.1));
        road += hsv(fract(roadHue + 0.85), 0.85,
                    rail * fade * (0.45 + 0.45 * u_bv[0]) * glow);

        // roadside light pylons streaming past (hashed columns in z)
        float pz = floor(z * 1.2 - t * speed * 0.6);
        float px2 = hash11(pz * 1.31) * 2.0 - 1.0;
        float pylonZ = fract(z * 1.2 - t * speed * 0.6);
        float pylonX = abs(zx - px2 * 2.2);
        float pylon = smoothstep(0.10, 0.03, pylonX)
                    * smoothstep(0.12, 0.04, pylonZ)
                    * step(hash11(pz * 7.7), 0.6);
        road += hsv(fract(roadHue + hash11(pz)), 0.85,
                    pylon * fade * (0.5 + 0.6 * u_bv[3]) * glow);
    }

    // horizon glow line
    float hLine = exp(-abs(p.y - horizon) * 90.0);
    vec3 hCol = hsv(fract(u_s[1] + 0.62), 0.9,
                    hLine * (0.5 + 0.3 * u_bv[0]) * glow);

    vec3 col = sky + road + hCol;
    return col;
}

// ------------------------------------------------------------------
// 18: SOUND WAVE — a luminous oscilloscope ribbon flowing across the
// middle: layered sine harmonics whose amplitudes ride the five
// bands, with a soft mirrored reflection below, ambient particles,
// and a bass-driven glow horizon. Smooth and capped.
// ------------------------------------------------------------------
vec3 sceneSoundwave(vec2 uv, float t) {
    float glow = u_s[3] * 1.2;
    float hueA = u_s[1] + t * 0.02;

    vec3 col = vec3(0.0);

    // faint dark backdrop with drifting haze
    float n = fbm(vec3(uv * 2.0 + vec2(t * 0.05, 0.0), t * 0.1));
    col += hsv(fract(hueA + 0.6), 0.7, n * 0.10 * glow);

    // ---- layered waveform: 3 harmonics riding different bands ----
    for (int w = 0; w < 3; w++) {
        float fw = float(w);
        float band = u_bv[w];              // sub/bass, low-mid, mid
        float amp = 0.06 + 0.16 * band;
        float freq = 4.0 + 3.0 * fw + 2.0 * u_s[2];
        float phase = t * (0.6 + 0.35 * fw + 0.5 * u_bv[3]) + fw * 2.1;

        float y = 0.0
                + amp * sin(uv.x * freq + phase)
                + amp * 0.55 * sin(uv.x * (freq * 1.7 + fw) - phase * 1.3)
                + amp * 0.30 * sin(uv.x * (freq * 2.6) + phase * 0.7 + fw);
        y *= 0.85 + 0.15 * sin(t * 0.7 + fw);

        float d = abs(uv.y - y - 0.02);
        float thick = 0.010 + 0.012 * band;
        float line = smoothstep(thick, thick * 0.25, d);
        float aura = exp(-d * 30.0) * 0.45;

        float hue = fract(hueA + 0.22 * fw + 0.05 * sin(t * 0.3 + fw));
        vec3 waveCol = hsv(hue, 0.9, 1.0);
        float inten = (0.5 + 1.1 * band) * glow;
        col += waveCol * line * inten;
        col += waveCol * aura * inten * 0.5;
        col += vec3(line * inten * 0.10);
    }

    // mirrored reflection below the center axis
    float refl = exp(-abs(uv.y + 0.30) * 8.0)
               * (0.12 + 0.5 * u_bv[1]);
    col += hsv(fract(hueA + 0.3), 0.8, refl * 0.35 * glow);

    // treble sparkles drifting above
    float sp = pow(hash21(floor(uv * u_res / 6.0) + floor(t * 12.0)), 18.0);
    col += hsv(fract(hueA + hash21(floor(uv * 12.0))), 0.6,
               sp * u_bv[4] * 1.6 * glow);

    // bass glow pulsing gently from the bottom edge
    float bg = exp(-abs(uv.y + 0.45) * 6.0) * u_bv[0];
    col += hsv(fract(hueA + 0.75), 0.85, bg * 0.5 * glow);
    return col;
}

// ------------------------------------------------------------------
// legacy parts path (u_scene == 0) — true kaleidoscope, vivid.
// Brightness floor/ceiling tuned so it never flashes to white:
// paint gain reduced 3.6 -> 2.4 and decay capped (fix #5).
// ------------------------------------------------------------------
vec3 partsColor(float t) {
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
        lr *= u_zoom;
        float clusterPos = (la / seg) * 2.0;
        float drift = sin(t * 0.21 + u_seed * 0.01) * 0.5
                    + u_bv[3] * 0.3;
        petalMask = pow(0.5 + 0.5 * sin(clusterPos * 6.2831853
                                       + drift * 6.2831853
                                       + lr * 9.0),
                        2.0);
        petalMask *= 0.35 + 0.65 * (0.5 + 0.5 * sin(lr * 14.0
                                                    - t * 0.4));
    } else {
        la += ambientSpin + u_spin * t + u_bv[2] * 0.4 * sin(t * 1.7);
        lr *= (1.0 - u_pull * (0.5 + u_bv[0]));
        lr *= u_zoom;
    }

    vec2 wc = vec2(cos(la), sin(la)) * lr;
    wc.x /= u_res.x / u_res.y;
    vec2 prev_uv = wc + 0.5;
    vec3 prev = texture(u_prev, clamp(prev_uv, vec2(0.002), vec2(0.998))).rgb;
    if (u_hue_rot != 0.0) {
        float p = fract(u_hue_rot * t * 0.1);
        prev = vec3(prev.b * (1.0 - p) + prev.r * p,
                    prev.r * (1.0 - p) + prev.g * p,
                    prev.g * (1.0 - p) + prev.b * p);
    }
    prev = prev * prev;

    vec3 paint = vec3(0.0);
    for (int i = 0; i < MAXP; i++) {
        if (i >= u_np) break;
        float b = u_bv[u_pb[i]];
        float amt = u_ba[u_pb[i]];
        if (b <= 0.0001 || amt <= 0.001) continue;
        float hue = fract(u_bh[u_pb[i]] + u_ph[i] + 0.1 * u_bv[u_pb[i]]);
        vec4 P = u_pp[i];
        float ds = hash11(float(i) * 12.9 + u_seed);
        vec3 add = vec3(0.0);
        float lr2 = lr;
        float pm = (u_kaleido >= 2.0) ? petalMask : 1.0;

        if (u_pt[i] == 0) {
            add = hsv(hue, 1.0, exp(-lr2 * P.x) * P.y * b * 0.8);
        } else if (u_pt[i] == 1) {
            float g = exp(-abs(lr2 - P.x * (0.6 + 0.4 * b)) / max(P.y, 0.004));
            add = hsv(hue, 1.0, g * P.w * b * 0.9);
        } else if (u_pt[i] == 2) {
            float wind = sin(t * (0.15 + 0.25 * ds) + ds * 6.28) * 0.6;
            float s = sin(la * P.x + lr2 * P.y - t * (1.0 + b) + wind);
            add = hsv(hue, 1.0, pow(max(s, 0.0), 2.0)
                      * exp(-lr2 * 2.5) * P.w * b * 1.0 * pm);
        } else if (u_pt[i] == 3) {
            float s = pow(max(sin(la * P.x), 0.0), P.y) * exp(-lr2 * 2.0)
                    * P.w * b;
            add = hsv(hue, 1.0, s * 0.9 * pm);
        } else if (u_pt[i] == 4) {
            vec2 pp = uv * P.x;
            pp += vec2(sin(t * (0.10 + 0.2 * ds) + ds * 6.28),
                       cos(t * (0.13 + 0.17 * ds) + ds * 4.0)) * 0.6;
            float v = sin(pp.x + t * P.y) + sin(pp.y * 1.3 - t * P.y * 1.2)
                    + sin((pp.x + pp.y) * 0.7 + t * P.y * 0.8 + b * 4.0);
            float vshape = 0.5 + 0.5 * v;
            vshape = vshape * vshape;
            add = hsv(hue, 1.0, vshape * P.w * b * 0.6 * pm);
        } else if (u_pt[i] == 5) {
            float dd = hash21(floor(uv * u_res / 8.0) + floor(t * 20.0));
            add = hsv(hue, 1.0, step(P.x, dd) * (1.0 - P.x) * P.y * b * 0.9);
        } else if (u_pt[i] == 6) {
            float s = pow(abs(sin(la * P.x * 0.5)), 1.0 / max(P.y, 0.1));
            float g = s * exp(-abs(lr2 - (0.18 + 0.25 * b)) * 6.0);
            add = hsv(hue, 1.0, g * P.w * b * 0.9 * pm);
        } else {
            float g = exp(-abs(lr2 - P.x) / max(P.y, 0.004));
            add = hsv(hue, 1.0, g * P.w * b * 0.9 * pm);
        }
        paint += add * amt;
    }
    paint += vec3(exp(-length(uv - 0.5) * 6.0) * u_rms * 0.15);

    // capped contrast lift: lower ceiling kills the white flash-out
    paint *= 2.4;
    vec3 col = min(prev * u_decay + paint, vec3(0.85));

    float lum = dot(col, vec3(0.299, 0.587, 0.114));
    col = clamp(mix(vec3(lum), col, 1.3), 0.0, 0.92);
    return col;
}

// Long-hold ease-out survival with a 12% ember floor: paths never
// fully vanish, so the canvas never goes dark.
float etchSurvival(float age) {
    float x = clamp(age / ETCH_LIFE, 0.0, 1.0);
    return max(1.0 - x * x * x, 0.12);
}

void main() {
    float t = u_time;
    vec2 uv = v_uv - 0.5;
    uv.x *= u_res.x / u_res.y;

    vec4 outCol;
    if (u_scene == 1)      outCol = vec4(sceneTunnel(uv, t), 1.0);
    else if (u_scene == 2) outCol = vec4(scenePipes(uv, t), 1.0);
    else if (u_scene == 3) outCol = vec4(sceneFractal(v_uv - 0.5, t), 1.0);
    else if (u_scene == 4) outCol = vec4(sceneStarfield(v_uv - 0.5, t), 1.0);
    else if (u_scene == 5) outCol = vec4(sceneLightshow(v_uv - 0.5, t), 1.0);
    else if (u_scene == 6) outCol = vec4(sceneFlyingStars(v_uv - 0.5, t), 1.0);
    else if (u_scene == 7) outCol = vec4(sceneAurora(v_uv - 0.5, t), 1.0);
    else if (u_scene == 8) outCol = vec4(sceneLaserRave(v_uv - 0.5, t), 1.0);
    else if (u_scene == 9) outCol = vec4(sceneSwirl(v_uv - 0.5, t), 1.0);
    else if (u_scene == 11) outCol = vec4(sceneVortex(uv, t), 1.0);
    else if (u_scene == 12) outCol = vec4(sceneRibbons(v_uv - 0.5, t), 1.0);
    else if (u_scene == 13) outCol = vec4(sceneBloom(v_uv - 0.5, t), 1.0);
    else if (u_scene == 14) outCol = vec4(scenePlasmaWarp(v_uv - 0.5, t), 1.0);
    else if (u_scene == 15) outCol = vec4(scenePlasmaTide(v_uv - 0.5, t), 1.0);
    else if (u_scene == 16) outCol = vec4(sceneComets(uv, t), 1.0);
    else if (u_scene == 17) outCol = vec4(sceneSynthwave(uv, t), 1.0);
    else if (u_scene == 18) outCol = vec4(sceneSoundwave(v_uv - 0.5, t), 1.0);
    else if (u_scene == 10) {
        // per-pixel fade: alpha channel of the (float) feedback buffer
        // stores the time each pixel was last stamped with ink.
        vec4 prevP = texture(u_prev, v_uv);
        prevP = max(prevP, vec4(0.0));       // guard: no negatives/NaN
        float birth = prevP.a;
        float inkBirth;
        vec3 etch = sceneEtch(uv, t, inkBirth);
        if (inkBirth > 0.0) birth = inkBirth;

        float ageNow = t - birth;
        float agePrev = max(t - u_dt - birth, 0.0);
        float sNow = etchSurvival(ageNow);
        float sPrev = max(etchSurvival(agePrev), 0.001);
        float mul = clamp(sNow / sPrev, 0.0, 1.0);

        vec3 kept = clamp(prevP.rgb * mul, vec3(0.0), vec3(1.0));

        outCol = vec4(clamp(kept + etch, vec3(0.0), vec3(0.85)), birth);
    }
    else {
        outCol = vec4(partsColor(t), 1.0);
    }

    vec3 col = outCol.rgb;

    if (u_scene == 2) {
        vec3 prevP2 = texture(u_prev, v_uv).rgb * 0.93;
        col = max(col, prevP2);
    }

    col *= 1.0 + u_beat_flash * u_beat;
    col = col / (1.0 + col * 0.35);
    col *= (1.0 - 0.65 * u_dim);
    col += vec3(0.02 * u_dim);

    // DISPLAY-ONLY etch pulse: capped so trails glow, never blind.
    if (u_scene == 10) {
        col *= 0.85 + 0.25 * u_rms + 0.2 * u_bv[0] + 0.1 * u_beat;
    }

    frag = vec4(clamp(col, vec3(0.0), vec3(1.0)), outCol.a);
}

""".replace("__MAXP__", str(MAX_PARTS)).replace("__ESLOTS__", str(ETCH_SLOTS)).replace("__LSLOTS__", str(LINE_SLOTS))

BLIT_FRAG_SRC = """
#version 330
#define LSLOTS __LSLOTS__
uniform sampler2D u_tex;
in vec2 v_uv;
out vec4 frag;
void main() { frag = texture(u_tex, v_uv); }
""".replace("__LSLOTS__", str(LINE_SLOTS))

SCENES = {None: 0, "parts": 0, "tunnel": 1, "pipes": 2, "fractal": 3,
          "starfield": 4, "lightshow": 5, "flyingstars": 6, "aurora": 7,
          "laserrave": 8, "swirl": 9, "etch": 10, "vortexstorm": 11,
          "ribbons": 12, "bloom": 13, "plasmawarp": 14, "plasmatide": 15,
          "comets": 16, "synthwave": 17, "soundwave": 18}

# per-scene defaults: (speed, hueA, complexity, glow)
SCENE_DEFAULT_PARAMS = {
    1: (1.0, 0.55, 0.4, 0.9),
    2: (1.0, 0.60, 0.5, 1.2),
    3: (1.0, 0.10, 0.5, 1.2),
    4: (1.0, 0.60, 0.5, 1.2),
    5: (1.0, 0.05, 0.5, 1.1),
    6: (1.0, 0.00, 0.5, 1.2),
    7: (1.0, 0.35, 0.5, 1.2),
    8: (1.0, 0.80, 0.5, 1.2),
    9: (1.0, 0.84, 0.5, 1.2),
    10: (1.0, 0.30, 0.5, 1.2),
    11: (1.0, 0.75, 0.5, 1.2),
    12: (1.0, 0.05, 0.5, 1.1),
    13: (1.0, 0.10, 0.5, 1.1),
    14: (1.0, 0.35, 0.5, 1.0),
    15: (1.0, 0.55, 0.5, 1.0),
    16: (1.0, 0.60, 0.5, 1.2),
    17: (1.0, 0.85, 0.5, 1.2),
    18: (1.0, 0.55, 0.5, 1.2),
    0: (1.0, 0.0, 0.5, 1.0),
}