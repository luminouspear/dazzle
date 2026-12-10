# dazzle mode scene: GLITTER
# The screen is a very fine pixel grid (2x2 px cells). Every cell is
# permanently assigned to one of the 5 color bands; the band's energy
# decides whether its cells light up. A wall of tiny sequins that
# twinkles with the music.
#
# Q DENSITY   — how many cells are lit: ALL / THICK / HALF / SPARSE
#               / DUST (100 / 75 / 50 / 25 / 10%)
# W COLOR     — SOLID solids-with-variations, CONTRAST pairs, RANDOM
#               per-cell hue, plus mono WHITE
# E PATTERN   — FLASH (cells flash on their band's beat) / STORM
#               (noise flicker, density from music) / RADIAL (pulses
#               expanding from center) / WAVE (diagonal traveling
#               waves) / FABRIC (flag-like fabric waving) / STRIPES
#               (straight bands sweeping up/down)
# R RESPONSE  — CHILL/NORMAL/HOT/WILD: brightness and reaction speed
# T SIZE      — PIXEL (2px) / CHUNK (4px) / BLOB (6px) / SEQUIN
#               (rotated square) / ROUND (soft dot) / CROSS
# Y MOTION    — STATIC / SCROLL (re-rolls direction) / STAGGER
#               (per-band offset waves) / SHIMMER (twinkle in place)
import numpy as np

from ..base import Scene, COMMON_GLSL, INTERACT_UNIFORMS

DECAYS = [0.9960, 0.9985, 0.99955, 0.99985, 1.0]

# ---- anti-static discipline (user-directed) ----
# ~40% of the field is black AT ANY MOMENT, but WHICH cells are
# black SWEEPS through the scene in a slow coherent wave — like
# the lighting source keeps changing position. Gives the eye
# negative space and a moving sense of illumination.
BLACK_POP = 0.40         # fraction dark at any instant
BLACK_SWEEP_SCALE = 2.3  # sweep band frequency across the frame
BLACK_SWEEP_HZ = 0.045   # sweep drift rate (very slow, cinematic)
BLACK_JITTER = 3.0       # per-cell phase jitter (ragged band edge)
# power-law brightness: lit cells span near-black to full blaze
# (exponent >1 concentrates most cells dim, few at full fire —
# strong dynamic range between colors)
VAL_POWER = 2.6
DIM_FLOOR = 0.04         # brightest-dimming floor for the dimmest lit
TRAIL_NAMES = ["SHORT", "MID", "LONG", "VERYLONG", "FOREVER"]

# W color families: (name, kind, hue_a, hue_b, sat, val)
#   kind 0 = solid + brightness variations, 1 = contrasty pair,
#   2 = random per-cell, 3 = mono white
COLORS = [
    ("SOLID GOLD",  0, 0.11, 0.11, 0.85, 1.00),
    ("SOLID ROSE",  0, 0.93, 0.93, 0.75, 1.00),
    ("SOLID MINT",  0, 0.40, 0.40, 0.70, 0.95),
    ("CONTRAST",    1, 0.02, 0.55, 0.95, 1.00),
    ("DUOTONE",     1, 0.75, 0.45, 0.90, 1.00),
    ("RANDOM",      2, 0.00, 0.00, 0.85, 1.00),
    ("WHITE",       3, 0.00, 0.00, 0.00, 1.00),
]

OPTS = [
    {"name": "DENSITY",                    # Q
     "labels": ["ALL", "THICK", "HALF", "SPARSE", "DUST"],
     "values": [1.00, 0.75, 0.50, 0.25, 0.10]},
    {"name": "COLOR",                      # W
     "labels": [c[0] for c in COLORS],
     "values": [float(i) for i in range(len(COLORS))]},
    {"name": "PATTERN",                    # E
     "labels": ["FLASH", "STORM", "RADIAL", "WAVE", "FABRIC",
                "STRIPES"],
     "values": [0.0, 1.0, 2.0, 3.0, 4.0, 5.0]},
    {"name": "RESPONSE",                   # R
     "labels": ["CHILL", "NORMAL", "HOT", "WILD"],
     "values": [0.5, 1.0, 1.6, 2.4]},
    {"name": "SIZE",                       # T
     "labels": ["PIXEL", "CHUNK", "BLOB", "SEQUIN", "ROUND", "CROSS"],
     "values": [0.0, 1.0, 2.0, 3.0, 4.0, 5.0]},
    {"name": "MOTION",                     # Y
     "labels": ["STATIC", "SCROLL", "STAGGER", "SHIMMER"],
     "values": [0.0, 1.0, 2.0, 3.0]},
]

ACTIONS = {}

_GLSL_DEFS = """
#define N_COLORS %d
#define BLACK_POP    %.3f
#define BLACK_SWEEP_SCALE %.2f
#define BLACK_SWEEP_HZ  %.4f
#define BLACK_JITTER  %.2f
#define VAL_POWER    %.2f
#define DIM_FLOOR    %.3f
""" % (len(COLORS), BLACK_POP, BLACK_SWEEP_SCALE, BLACK_SWEEP_HZ,
       BLACK_JITTER, VAL_POWER, DIM_FLOOR)

FRAG_SRC = """
#version 330
""" + _GLSL_DEFS + INTERACT_UNIFORMS + """
uniform float u_aspect;
uniform vec4  u_ca;        // color anchor A (h,s,v,kind)
uniform vec4  u_cb;        // color anchor B
uniform float u_dens;      // Q 0..1
uniform vec2  u_lr;        // left/right channel RMS (twin-radial origin)
uniform float u_pat;       // E 0..5
uniform float u_resp;      // R
uniform float u_shape;     // T 0..5
uniform float u_motion;    // Y 0..3
uniform float u_scx;       // scroll direction, CPU re-rolled
uniform float u_scy;
uniform sampler2D u_prev;
uniform float u_decay;
in  vec2 v_uv;
out vec4 frag;
""" + COMMON_GLSL + """

// per-cell stable randoms
vec4 cellRand(vec2 id) {
    return vec4(hash21(id + 0.7),
                hash21(id + 17.3),
                hash21(id + 43.1),
                hash21(id + 91.7));
}

// cell shape mask, centered uv `f` in -0.5..0.5, rot angle in radians
float shapeMask(vec2 f, float shape, float rot) {
    float c = cos(rot), s = sin(rot);
    vec2 q = abs(vec2(c * f.x - s * f.y, s * f.x + c * f.y));
    if (shape < 2.5)  return 1.0;                       // PIXEL/CHUNK/BLOB
    if (shape < 3.5) {                                  // SEQUIN: big round
        return 1.0 - smoothstep(0.40, 0.48, length(f)); // disc — BIGGER
    }                                                   // than BLOB/ROUND
    if (shape < 4.5) {                                  // ROUND: small dot
        return 1.0 - smoothstep(0.30, 0.42, length(f));
    }
    // CROSS
    return (min(q.x, q.y) < 0.10) ? 1.0 : 0.0;
}

void main() {
    vec2 p = v_uv;
    // cell size in uv: 2 px tall equivalent
    vec2 res = vec2(u_res.x, u_res.y);
    float cellPx = 2.0;
    // sizes: PIXEL 2px; CHUNK/BLOB 6px (full-cell squares); SEQUIN
    // is the BIGGEST flake — 4x cell (8px) with a circular disc
    // (~7px diameter), decisively larger than BLOB. ROUND/CROSS
    // stay at 4px.
    float big;
    if (u_shape > 2.5 && u_shape < 3.5) {
        big = 4.0;                       // SEQUIN: 8px cell, round
    } else if (u_shape > 2.5) {
        big = 2.0;                       // ROUND/CROSS: 4px
    } else {
        big = 1.0 + 2.0 * step(0.5, u_shape) * step(u_shape, 2.5);
    }
    cellPx *= big;
    vec2 cells = floor(res / cellPx);
    vec2 cid = floor(p * cells);
    vec2 cf = fract(p * cells) - 0.5;          // -0.5..0.5 in-cell

    vec4 cr = cellRand(cid);
    // band assignment: 5 bands by hash, stable per cell
    float band = floor(cr.x * 4.999);
    float lvl = u_ch[int(band)];

    float dens = u_dens;
    float t = u_time;
    float resp = u_resp;

    // master density gate: a cell is only a candidate when its
    // stable random passes the Q setting — applies to every pattern
    float cand = step(cr.w, dens);

    // ANTI-STATIC, SWEEPING: ~BLACK_POP of the field is dark at
    // any instant, but the dark REGION drifts through the scene —
    // a coherent wave front with ragged per-cell edges, like the
    // key light keeps relocating. Reads as lighting, not static.
    float swAng = t * 0.11 + 1.3;              // slow direction drift
    vec2  swDir = vec2(cos(swAng), sin(swAng));
    float swPh  = dot(p, swDir) * BLACK_SWEEP_SCALE
                + cr.x * BLACK_JITTER - t * BLACK_SWEEP_HZ * 6.2831;
    float dead = step(fract(swPh), BLACK_POP);
    cand *= dead;

    // ---------------- pattern: on/off gate ----------------
    float on = 0.0;
    float pat = u_pat;
    if (pat < 0.5) {
        // FLASH: cell lights when its band's beat gate passes its hash
        float gate = lvl * (0.6 + 0.9 * cr.y);
        on = step(cr.z, gate);
    } else if (pat < 1.5) {
        // STORM: lightning flicker; musical density
        float n = hash21(cid + floor(t * (8.0 + 14.0 * lvl)));
        on = step(1.0 - dens, n * (0.25 + lvl * 1.3));
    } else if (pat < 2.5) {
        // RADIAL: expanding pulses from center, one ring speed/band
        if (u_resp > 2.5) {
            // HAIRTRIGGER variant: twin origins — left origin driven
            // by the LEFT channel RMS, right origin by the RIGHT
            // channel RMS. Each side has its own ring train (distinct
            // speed + band offset) so the trains cross-fade where the
            // two wavefields overlap.
            vec2 ac = vec2(0.22 * u_aspect, 0.5);   // left origin (uv)
            vec2 bc = vec2(0.78 * u_aspect, 0.5);   // right origin (uv)
            float rl = length((p - ac) * vec2(u_aspect, 1.0));
            float rr = length((p - bc) * vec2(u_aspect, 1.0));
            float ll = clamp(u_lr.x * u_resp * 0.9, 0.0, 1.0);
            float lr_ = clamp(u_lr.y * u_resp * 0.9, 0.0, 1.0);
            float phl = rl * (2.5 + band * 1.1) - t * (0.8 + ll * 2.0);
            float phr = rr * (3.1 + band * 0.9) - t * (0.8 + lr_ * 2.0);
            float ringl = exp(-abs(fract(phl) - 0.5) * 9.0);
            float ringr = exp(-abs(fract(phr) - 0.5) * 9.0);
            float mixw = clamp(p.x + 0.35 * (ll - lr_), 0.0, 1.0);
            float ring = mix(ringl, ringr, mixw);
            ring = max(ring, ringl * ringr * 0.9);  // overlap boost
            on = ring * step(cr.y, 0.35 + max(ll, lr_));
        } else {
            // CLASSIC: single center origin (unchanged)
            float r = length((p - 0.5) * vec2(u_aspect, 1.0));
            float ph = r * (2.5 + band * 1.1) - t * (0.8 + lvl * 2.0);
            float ring = exp(-abs(fract(ph) - 0.5) * 9.0);
            on = ring * step(cr.y, 0.35 + lvl);
        }
    } else if (pat < 3.5) {
        // WAVE: diagonal traveling waves of brightness
        float w = sin((p.x + p.y) * (6.0 + band) - t * (1.2 + lvl * 2.5));
        on = smoothstep(0.0, 1.0, w * 0.5 + 0.5);
    } else if (pat < 4.5) {
        // FABRIC: flag-like waving — two crossing sine sheets
        float fx = sin(p.x * 9.0 + t * 1.7 + sin(p.y * 5.0 + t * 0.9) * 1.4);
        float fy = sin(p.y * 8.0 - t * 1.3 + sin(p.x * 4.0 - t * 1.1) * 1.2);
        on = smoothstep(-0.2, 0.9, fx * fy * 0.5 + 0.5 + lvl * 0.55);
    } else {
        // STRIPES: straight bands sweeping up and down
        float stripe = fract(p.y * 3.0 - t * (0.25 + lvl * 0.5));
        on = smoothstep(0.35, 0.5, stripe);
    }
    on *= cand;

    // ---------------- motion (Y) ----------------
    float mo = u_motion;
    if (mo > 0.5 && mo < 1.5) {
        // SCROLL: offset the cell id by the re-rolled direction
        vec2 off = vec2(u_scx, u_scy) * t * 0.06;
        vec2 cid2 = floor((p + off) * cells);
        vec4 cr2 = cellRand(cid2);
        cr = cr2;
        band = floor(cr2.x * 4.999);
        lvl = u_ch[int(band)];
    } else if (mo > 1.5 && mo < 2.5) {
        // STAGGER: per-band phase-offset twinkle wave
        on *= 0.5 + 0.5 * sin(t * (2.0 + band)
                              + band * 1.256 + cr.w * 6.28);
    } else if (mo > 2.5) {
        // SHIMMER: twinkle in place via per-cell oscillator
        on *= 0.35 + 0.65 * pow(0.5 + 0.5
             * sin(t * (3.0 + 6.0 * cr.y) + cr.w * 6.28), 2.0);
    }

    // ---------------- color ----------------
    float kind = u_ca.w;
    float h;
    if (kind < 0.5) {
        h = u_ca.x;                              // solid + variation
    } else if (kind < 1.5) {
        h = mix(u_ca.x, u_cb.x, step(0.5, cr.y));// contrasty pair
    } else if (kind < 2.5) {
        h = cr.x;                                // random per cell
    } else {
        h = 0.0;                                 // white
    }
    float sat = (kind < 2.5) ? u_ca.z : 0.0;
    float val;
    if (kind < 0.5) {
        // solid: power-law brightness var — most cells sit dim,
        // a few blaze. Strong dynamic range, no mid-grey soup.
        val = DIM_FLOOR + (1.0 - DIM_FLOOR)
              * pow(cr.w, VAL_POWER);
    } else if (kind < 2.5) {
        val = DIM_FLOOR + (1.0 - DIM_FLOOR)
              * pow(cr.w, VAL_POWER);
    } else {
        val = DIM_FLOOR + (1.0 - DIM_FLOOR)
              * pow(cr.w, VAL_POWER * 0.8);       // white: slightly softer
    }
    val *= on * (0.4 + 0.6 * lvl) * resp;

    vec3 col = hsv(h, sat, val);

    // shape mask (sequin rotation per cell)
    float m = shapeMask(cf, u_shape, cr.z * 6.2831853);
    col *= m;

    // ---------------- glitter pass ----------------
    // rare cells flare to white-hot with a specular core; the flare
    // time is per-cell so sparkles appear scattered, never in sync
    float flarePh = t * (0.35 + 0.9 * cr.y) + cr.x * 100.0;
    float flare = pow(max(0.0, sin(flarePh)), 24.0);
    vec3 sparkCol = mix(col, vec3(1.0), flare * 0.9);
    // specular hot-core shrink inside the flaring cell
    float core = 1.0 - smoothstep(0.05, 0.30, length(cf));
    sparkCol += vec3(core * flare);
    // pinhole between cells: micro-gap makes single pixels read
    // as separate flakes rather than a solid sheet
    float gap = smoothstep(0.5, 0.42, max(abs(cf.x), abs(cf.y)));
    col = sparkCol * m * gap;

    vec3 acc = max(texture(u_prev, v_uv), vec4(0.0)).rgb * u_decay;
    col += acc;
    col = col / (1.0 + 0.45 * max(max(col.r, col.g), col.b));
    frag = vec4(min(col, vec3(1.0)), 1.0);
}
"""


class GlitterScene(Scene):
    scene_id = "glitter"
    display_name = "Glitter"
    default_params = (1.0, 0.55, 0.5, 1.0)
    needs_feedback = True
    OPTS = OPTS
    ACTIONS = ACTIONS
    interactive = True
    FRAG_SRC = FRAG_SRC

    def __init__(self):
        super().__init__()
        self.scroll_dir = (1.0, 0.0)
        self._scroll_timer = 0.0

    def _roll_scroll_dir(self):
        import random
        a = random.uniform(0, 6.2831853)
        self.scroll_dir = (float(np.cos(a)), float(np.sin(a)))

    def action_slot_label(self, slot):
        return "-"

    def update_cpu(self, app, vals, dt, now):
        # SCROLL: re-roll direction every few seconds (like Dots)
        if 0.5 < app.mode_value(5) < 1.5:
            self._scroll_timer += dt
            if self._scroll_timer >= 4.0:
                self._scroll_timer = 0.0
                self._roll_scroll_dir()

    def bind_uniforms(self, prog, app, vals, data, now):
        super().bind_uniforms(prog, app, vals, data, now)
        app.ping.color_attachments[0].use(0)
        self._set(prog, "u_prev", 0)

        self._set(prog, "u_decay", DECAYS[1])
        w, h = app.win.get_framebuffer_size()
        self._set(prog, "u_aspect", w / max(h, 1))

        ci = int(round(app.mode_value(1))) % len(COLORS)
        name, kind, ha, hb, sat, val = COLORS[ci]
        self._set(prog, "u_ca", (ha, val, sat, float(kind)))
        self._set(prog, "u_cb", (hb, val, sat, float(kind)))
        self._set(prog, "u_dens", float(app.mode_value(0)))
        self._set(prog, "u_pat",
                  float(int(round(app.mode_value(2))) % 6))
        self._set(prog, "u_resp", float(app.mode_value(3)))
        self._set(prog, "u_shape",
                  float(int(round(app.mode_value(4))) % 6))
        self._set(prog, "u_motion",
                  float(int(round(app.mode_value(5))) % 4))
        # stereo channels for RADIAL twin-origin mode (left/right RMS)
        self._set(prog, "u_lr",
                  (float(getattr(app, "stereo_l", 0.0) or 0.0),
                   float(getattr(app, "stereo_r", 0.0) or 0.0)))
        self._set(prog, "u_scx", self.scroll_dir[0])
        self._set(prog, "u_scy", self.scroll_dir[1])
        try:
            self._set(prog, "u_ch", tuple(float(v) for v
                                          in app.channel_levels))
        except Exception:
            pass
