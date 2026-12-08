# ==================================================================
# SPECTRAL LAMP  (comets-engine rebuild, 2026-12-07)
#
# Design (agreed with the user):
#   * soft, glowy comets: big music-responsive heads, tapered trails
#   * faint ambient nebula background behind the glow
#   * seven Q movement modes: DRIFT, METEORS, ORBIT (mini-wells),
#     FOUNTAIN, VORTEX, BOUNCE, LISSAJOUS
#   * W color schemes incl. RANDOM rollers; E tail length;
#     R = music drives movement speed; T glow; Y count (16..96)
#   * PERFORMANCE MODEL (the old scene's fatal flaw was a fragment
#     shader evaluating every tail segment per pixel): comets are
#     now drawn as instanced soft sprites into a low-resolution
#     additive glow buffer; the fullscreen pass only composites
#     background + upscaled glow. GPU cost scales with comet count
#     and glow-buffer size, never with resolution x segments.
#
# Implementation notes for maintainers:
#   * The app renders each scene with ONE fullscreen triangle-strip
#     pass into its ping/pong FBO (see app.render). Our main program
#     is therefore the composite shader (VERT_SRC from scenes.base +
#     FRAG_SRC here). The sprite pass into the private glow FBO runs
#     at the top of bind_uniforms(); the app calls bind_uniforms
#     immediately before dst.use() + its own fullscreen draw, so
#     rebinding our FBO there cannot disturb the app's pass.
#   * Trails come from a per-agent position-history ring (hist),
#     sampled into PUFF puffs per comet with size/alpha taper. Every
#     movement mode just pushes positions into that ring, so trail
#     rendering is mode-independent.
#   * ORBIT uses five slowly-circling mini-wells with softened
#     inverse-square gravity + damping + hard speed ceiling + an
#     escape respawn. Each layer is individually un-blowup-able;
#     together they make the flock mathematically unable to empty
#     the screen (the failure that killed the previous implementation).
# ==================================================================

import math
import random

import numpy as np
import moderngl
import pyglet
from pyglet.window import key as K

from .base import Scene, COMMON_GLSL, INTERACT_UNIFORMS, VERT_SRC

# ---------------- population ----------------
COUNTS = [16, 32, 64, 96]                 # Y presets
N_MAX = COUNTS[-1]
PUFFS = 12                                # sprite puffs per comet trail
HIST_MAX = 128                            # history samples per comet
INST_FLOATS = 8                           # x, y, size, r, g, b, a, pad

# ---------------- look ----------------
HEAD_R = 0.055            # head sprite radius (ndc-y units) at size 1
TAIL_R = 0.028            # tail-end puff radius
HEAD_ALPHA = 1.0
TAIL_ALPHA = 0.16         # tail-end alpha (tapers up to the head)
GLOW_DIV = 3              # glow buffer = framebuffer / GLOW_DIV (lean)
GLOW_TEX_SLOT = 3         # stay clear of app-reserved units

TAILS = [0.45, 0.8, 1.25, 1.9]            # E: tail length multipliers
TAIL_NAMES = ["STUB", "SHORT", "LONG", "EPIC"]
TAIL_DUR_MIN = 0.10                       # sampled arc duration clamp, s
TAIL_DUR_MAX = 1.60

GLOWS = [0.7, 1.0, 1.5, 2.2]              # T: glow intensity
GLOW_NAMES = ["SOFT", "NORMAL", "BRIGHT", "ULTRA"]

RESPS = [0.0, 0.6, 1.0, 1.8]              # R: music -> speed coupling
RESP_NAMES = ["OFF", "SUBTLE", "NORMAL", "STRONG"]
BASE_SPEED = 0.16                         # DRIFT base flight speed

# ---------------- movement tuning ----------------
EDGE = 0.08                               # wrap/respawn margin
BOUNCE_M = 0.02                           # BOUNCE reflection inset
DT_CLAMP = 0.10

# ORBIT mini-wells
OW_N = 5                                  # number of wells
OW_G = 0.55                               # well gravity strength
OW_SOFT2 = 0.012                          # softening radius^2
OW_DAMP = 0.06                            # per-second velocity damping
OW_VMAX = 1.9                             # hard speed ceiling
OW_RMIN = 0.06                            # min orbit radius around well
OW_WHEEL = 0.05                           # well carrier angular speed

# FOUNTAIN
FOUNT_G = 0.9                             # downward gravity
FOUNT_UP = 1.15                           # launch speed
FOUNT_SPREAD = 0.35                       # lateral launch spread

# VORTEX
VORT_W = 1.4                              # base angular speed (rad/s)
VORT_RMAXF = 0.92

# LISSAJOUS
LISS_FREQS_A = [1.0, 1.0, 2.0, 2.0, 3.0]
LISS_FREQS_B = [2.0, 3.0, 3.0, 1.0, 2.0]

# color
HUE_DRIFT = 0.010                         # shared hue drift (cycles/s)
HUE_SAT = 0.85

SCHEMES = ["SOLID", "GRADIENT", "BAND MAP",
           "EMBER", "AURORA", "CANDY", "RANDOM"]
N_SCHEME = len(SCHEMES)
PALETTE_FIRST = 3                         # indexes >= this are palettes

PALETTES = {
    "EMBER":  (0.00, 0.08, 0.55, 0.72, 0.93, 1.00),
    "AURORA": (0.38, 0.45, 0.52, 0.62, 0.72, 0.85),
    "CANDY":  (0.83, 0.47, 0.33, 0.52, 0.38, 0.66),
}

MODE_NAMES = ["DRIFT", "METEORS", "ORBIT",
              "FOUNTAIN", "VORTEX", "BOUNCE", "LISSAJOUS"]

OPTS = [
    {"name": "MODE", "labels": MODE_NAMES,
     "values": [float(i) for i in range(len(MODE_NAMES))]},
    {"name": "COLOR", "labels": SCHEMES,
     "values": [float(i) for i in range(N_SCHEME)]},
    {"name": "TAIL", "labels": TAIL_NAMES,
     "values": TAILS},
    {"name": "RESPONSE", "labels": RESP_NAMES,
     "values": RESPS},
    {"name": "GLOW", "labels": GLOW_NAMES,
     "values": GLOWS},
    {"name": "COUNT", "labels": ["%d" % c for c in COUNTS],
     "values": [float(c) for c in COUNTS]},
]
ACTIONS = {K.W: "action_color"}

# ================= GLSL =================

_SPRITE_VERT = """
#version 330
in vec2  in_corner;      // per-vertex quad corner (-1..1)
in vec2  in_center;      // per-instance ndc centre
in float in_size;        // per-instance radius (ndc-y units)
in vec3  in_color;
in float in_alpha;
uniform float u_inv_ar;  // framebuffer height / width
out vec2  v_corner;
out vec3  v_color;
out float v_alpha;
void main() {
    vec2 off = vec2(in_size * u_inv_ar, in_size) * in_corner;
    gl_Position = vec4(in_center + off, 0.0, 1.0);
    v_corner = in_corner;
    v_color = in_color;
    v_alpha = in_alpha;
}
"""

_SPRITE_FRAG = """
#version 330
in vec2  v_corner;
in vec3  v_color;
in float v_alpha;
out vec4 frag;
void main() {
    float t = dot(v_corner, v_corner);          // 0 centre .. 1 edge
    float halo = exp(-t * 3.5) * 0.55;          // wide soft halo
    float core = exp(-t * 12.0);                // bright heart
    float i = (halo + core) * v_alpha;
    frag = vec4(v_color * i, 1.0);              // premult, additive
}
"""

FRAG_SRC = """
#version 330
""" + INTERACT_UNIFORMS + """
uniform sampler2D u_glowTex;
uniform float u_glow;        // T glow intensity (composite gain)
uniform float u_hueShift;    // W hue roll
uniform float u_bgAmt;       // ambient nebula level
in  vec2 v_uv;
out vec4 frag;
""" + COMMON_GLSL + """
void main() {
    vec2 uv = v_uv;
    vec2 p = uv - 0.5;
    p.x *= u_res.x / u_res.y;

    // ---- faint ambient nebula: two drifting fbm layers, gently
    // breathing with rms so silence goes nearly black
    float t = u_time;
    float n1 = fbm(vec3(uv * 2.3 + vec2(t * 0.011, -t * 0.007),
                        u_seed));
    float n2 = fbm(vec3(uv * 4.1 - vec2(t * 0.017, t * 0.009),
                        u_seed + 37.0));
    float neb = n1 * 0.7 + n2 * 0.5;
    vec3 bgA = vec3(0.16, 0.10, 0.34);          // deep violet
    vec3 bgB = vec3(0.04, 0.14, 0.30);          // deep blue
    vec3 bg = mix(bgA, bgB, clamp(neb, 0.0, 1.0));
    bg *= (0.055 + 0.05 * u_rms) * u_bgAmt
        * smoothstep(1.4, 0.3, length(p));      // soft vignette

    // ---- glow buffer upscale: one bilinear fetch is enough; the
    // buffer is already soft by construction
    vec3 glow = texture(u_glowTex, uv).rgb * u_glow;

    vec3 col = bg + glow;

    // gentle knee so ULTRA glow saturates instead of clipping hard
    col = col / (1.0 + 0.22 * max(max(col.r, col.g), col.b));
    frag = vec4(min(col, vec3(0.98)), 1.0);
}
"""


# ================= helpers =================

def _hsv2rgb(h, s, v):
    """Vectorized hsv->rgb, all args same-shape arrays."""
    h = np.mod(h, 1.0) * 6.0
    i = np.floor(h).astype(np.int64)
    f = h - i
    p = v * (1.0 - s)
    q = v * (1.0 - s * f)
    t = v * (1.0 - s * (1.0 - f))
    i = i % 6
    r = np.choose(i, [v, q, p, p, t, v])
    g = np.choose(i, [t, v, v, q, p, p])
    b = np.choose(i, [p, p, t, v, v, q])
    return np.stack([r, g, b], axis=-1)


# ================= scene =================

class SpectralLampScene(Scene):
    scene_id = "spectral_lamp"
    display_name = "Spectral Lamp"
    default_params = (1.0, 0.60, 0.5, 1.2)
    OPTS = OPTS
    ACTIONS = ACTIONS
    interactive = True
    FRAG_SRC = FRAG_SRC

    def __init__(self):
        super().__init__()
        self.mode = -1
        self.count = 0
        # agents
        self.pos = np.zeros((N_MAX, 2), dtype="f8")
        self.vel = np.zeros((N_MAX, 2), dtype="f8")
        self.szvar = np.ones(N_MAX, dtype="f8")
        self.phase = np.zeros(N_MAX, dtype="f8")
        self.well = np.zeros(N_MAX, dtype=np.int64)   # ORBIT assignment
        self.liss_a = np.zeros(N_MAX, dtype="f8")
        self.liss_b = np.zeros(N_MAX, dtype="f8")
        self.theta = np.zeros(N_MAX, dtype="f8")      # VORTEX angle
        self.radi = np.zeros(N_MAX, dtype="f8")       # VORTEX radius
        # history ring (shared by all modes for trail sampling)
        self.hist = np.zeros((N_MAX, HIST_MAX, 2), dtype="f8")
        self.hist_t = np.zeros((N_MAX, HIST_MAX), dtype="f8")
        self._hhead = 0
        self._reset_mask = np.zeros(N_MAX, dtype=bool)
        # misc state
        self.spd_mul = 1.0
        self.hw = 0.9
        self.hue = 0.0
        self.scheme = 1.0         # GRADIENT default
        self.rand_pick = 2.0      # last RANDOM roll (BAND MAP)
        self._now = 0.0
        self._dbg_t = -1.0
        # GL objects (lazy)
        self._spr_prog = None
        self._spr_vao = None
        self._corner_buf = None
        self._inst_buf = None
        self._glow_fbo = None
        self._glow_tex = None
        self._glow_size = None
        self._inst = np.zeros((N_MAX * (PUFFS + 1), INST_FLOATS),
                              dtype="f4")
        # per-comet hue offsets (stable across frames)
        self._hue_off = np.random.uniform(0.0, 1.0, N_MAX)
        self._band_idx = np.arange(N_MAX) % 5

    # ---------------- GL setup ----------------
    def _gl_init(self, ctx, w, h):
        self._spr_prog = ctx.program(
            vertex_shader=_SPRITE_VERT, fragment_shader=_SPRITE_FRAG)
        corners = np.array([[-1, -1], [1, -1], [-1, 1], [1, 1]],
                           dtype="f4")
        self._corner_buf = ctx.buffer(corners.tobytes())
        self._inst_buf = ctx.buffer(reserve=self._inst.nbytes,
                                    dynamic=True)
        self._spr_vao = ctx.vertex_array(
            self._spr_prog,
            [(self._corner_buf, "2f", "in_corner"),
             # NOTE: moderngl (Metal/GL 4.1 backend) allows at most one
             # /i per buffer entry and the divisor applies to the whole
             # buffer — which is what we want: every attribute here is
             # per-instance. /i goes on the LAST attribute only.
             (self._inst_buf, "2f 1f 3f 1f/i",
              "in_center", "in_size", "in_color", "in_alpha")])
        gw, gh = max(w // GLOW_DIV, 8), max(h // GLOW_DIV, 8)
        self._glow_tex = ctx.texture((gw, gh), 4, dtype="f2")
        self._glow_tex.filter = (moderngl.LINEAR, moderngl.LINEAR)
        self._glow_tex.repeat_x = False
        self._glow_tex.repeat_y = False
        self._glow_fbo = ctx.framebuffer(color_attachments=[self._glow_tex])
        self._glow_size = (gw, gh)

    def program(self, ctx):
        if getattr(self, "_prog", None) is None:
            self._prog = ctx.program(vertex_shader=self.VERT_SRC
                                     if hasattr(self, "VERT_SRC")
                                     else __import__(
                                         "dazzle.scenes.base",
                                         fromlist=["VERT_SRC"]
                                     ).VERT_SRC,
                                     fragment_shader=self.FRAG_SRC)
        return self._prog

    # ---------------- spawning ----------------
    def _spawn_block(self, lo, hi, hw, hh, mode):
        n = hi - lo
        self.pos[lo:hi, 0] = np.random.uniform(-hw, hw, n)
        self.pos[lo:hi, 1] = np.random.uniform(-hh, hh, n)
        ang = np.random.uniform(0.0, 6.2831853, n)
        sp = BASE_SPEED * np.random.uniform(0.6, 1.5, n)
        self.vel[lo:hi, 0] = np.cos(ang) * sp
        self.vel[lo:hi, 1] = np.sin(ang) * sp
        self.szvar[lo:hi] = np.random.uniform(0.7, 1.4, n)
        self.phase[lo:hi] = np.random.uniform(0.0, 6.2831853, n)
        idx = np.arange(lo, hi)
        self.well[idx] = idx % OW_N
        self.liss_a[idx] = np.random.choice(LISS_FREQS_A, n)
        self.liss_b[idx] = np.random.choice(LISS_FREQS_B, n)
        self.theta[idx] = np.random.uniform(0.0, 6.2831853, n)
        self.radi[idx] = np.random.uniform(0.15, 0.85, n)
        now = self._now
        self.hist_t[lo:hi, :] = now
        self.hist[lo:hi, :, 0] = self.pos[lo:hi, 0:1]
        self.hist[lo:hi, :, 1] = self.pos[lo:hi, 1:2]
        self._reset_mask[lo:hi] = False

    def _seed_fountain(self, n, hw, hh):
        """FOUNTAIN starts with a live plume already arcing."""
        self.pos[:n, 0] = np.random.uniform(-0.1, 0.1, n)
        self.pos[:n, 1] = -hh * 0.85
        ang = np.random.uniform(-FOUNT_SPREAD, FOUNT_SPREAD, n)
        sp = FOUNT_UP * np.random.uniform(0.8, 1.25, n)
        self.vel[:n, 0] = np.sin(ang) * sp
        self.vel[:n, 1] = np.cos(ang) * sp

    def _seed_orbit(self, n, wells, hh):
        """Place each comet on a small circle around its own well."""
        k = self.well[:n]
        wx = wells[k, 0]
        wy = wells[k, 1]
        r = np.random.uniform(OW_RMIN, OW_RMIN * 3.2, n)
        a = np.random.uniform(0.0, 6.2831853, n)
        self.pos[:n, 0] = wx + np.cos(a) * r
        self.pos[:n, 1] = wy + np.sin(a) * r * 0.8
        v = np.sqrt(OW_G / np.maximum(r, 1e-4))
        self.vel[:n, 0] = -np.sin(a) * v
        self.vel[:n, 1] = np.cos(a) * v

    def _stamp_hist(self, n, now, mask):
        """Reset trail history for masked comets (teleports)."""
        if not mask.any():
            return
        m = mask
        self.hist_t[:n][m] = now
        self.hist[:n, :, 0][m] = self.pos[:n, 0:1][m]
        self.hist[:n, :, 1][m] = self.pos[:n, 1:2][m]
        self._reset_mask[:n][m] = False

    # ---------------- CPU simulation ----------------
    def update_cpu(self, app, vals, dt, now):
        dt = min(dt, DT_CLAMP)
        mode = int(round(app.mode_value(0))) % len(MODE_NAMES)
        count = COUNTS[int(round(app.mode_value(5))) % len(COUNTS)]
        resp = RESPS[int(round(app.mode_value(3))) % len(RESPS)]
        self._now = now
        hw, hh = app._extent()
        self.hw = hw

        if count > self.count:
            self._spawn_block(self.count, count, hw, hh, mode)
        self.count = count
        n = count

        if mode != self.mode:
            self.mode = mode
            if mode == 3:                       # FOUNTAIN
                self._seed_fountain(n, hw, hh)
                self._stamp_hist(n, now, self._reset_mask[:n] | True)
            elif mode == 2:                     # ORBIT
                wells = self._wells(now, hw, hh)
                self._seed_orbit(n, wells, hh)
                self._stamp_hist(n, now, self._reset_mask[:n] | True)
        if n == 0:
            return

        # music drives movement speed (R)
        audio_sp = 1.0 + resp * float(getattr(app, "last_rms", 0.0)) * 1.6
        self.spd_mul = audio_sp
        sdt = dt * audio_sp
        edge = EDGE

        px = self.pos[:n, 0]
        py = self.pos[:n, 1]
        vx = self.vel[:n, 0]
        vy = self.vel[:n, 1]

        if mode == 0:                           # DRIFT
            px += vx * sdt
            py += vy * sdt
            over_x = px > hw + edge
            under_x = px < -(hw + edge)
            over_y = py > hh + edge
            under_y = py < -(hh + edge)
            px[over_x] -= 2.0 * (hw + edge)
            px[under_x] += 2.0 * (hw + edge)
            py[over_y] -= 2.0 * (hh + edge)
            py[under_y] += 2.0 * (hh + edge)
            self._reset_mask[:n] |= (over_x | under_x
                                     | over_y | under_y)

        elif mode == 1:                         # METEORS
            vx += 0.0 * sdt                     # constant sweep
            vy -= 0.22 * sdt                    # gentle gravity
            px += vx * sdt
            py += vy * sdt
            out = py < -(hh + edge)
            k = int(out.sum())
            if k:
                px[out] = np.random.uniform(-hw, hw, k)
                py[out] = hh + edge
                sp = BASE_SPEED * np.random.uniform(1.2, 2.0, k)
                ang = np.random.uniform(-0.35, 0.35, k)
                vx[out] = np.sin(ang) * sp
                vy[out] = -np.cos(ang) * sp
                self._reset_mask[:n] |= out

        elif mode == 2:                         # ORBIT (mini-wells)
            wells = self._wells(now, hw, hh)
            wxy = wells[self.well[:n]]
            dx = wxy[:, 0] - px
            dy = wxy[:, 1] - py
            r2 = dx * dx + dy * dy + OW_SOFT2
            inv = OW_G / (r2 * np.sqrt(r2))
            vx += dx * inv * sdt
            vy += dy * inv * sdt
            damp = math.exp(-OW_DAMP * sdt)
            vx *= damp
            vy *= damp
            sp2 = vx * vx + vy * vy
            fast = sp2 > OW_VMAX * OW_VMAX
            if fast.any():
                scl = OW_VMAX / np.sqrt(sp2[fast])
                vx[fast] *= scl
                vy[fast] *= scl
            px += vx * sdt
            py += vy * sdt
            far = (np.abs(px - wxy[:, 0]) > 1.6 * hw) \
                | (np.abs(py - wxy[:, 1]) > 1.6 * hh)
            k = int(far.sum())
            if k:                               # re-seed escapees
                r_ = np.random.uniform(OW_RMIN, OW_RMIN * 3.2, k)
                a_ = np.random.uniform(0.0, 6.2831853, k)
                px[far] = wxy[far, 0] + np.cos(a_) * r_
                py[far] = wxy[far, 1] + np.sin(a_) * r_ * 0.8
                v_ = np.sqrt(OW_G / r_)
                vx[far] = -np.sin(a_) * v_
                vy[far] = np.cos(a_) * v_
                self._reset_mask[:n] |= far

        elif mode == 3:                         # FOUNTAIN
            vy -= FOUNT_G * sdt
            px += vx * sdt
            py += vy * sdt
            out = (py < -(hh + edge)) | (np.abs(px) > hw + edge) \
                | (py > hh + edge * 6.0)
            k = int(out.sum())
            if k:
                ang = np.random.uniform(-FOUNT_SPREAD,
                                        FOUNT_SPREAD, k)
                sp = FOUNT_UP * np.random.uniform(0.8, 1.25, k)
                px[out] = np.random.uniform(-0.1, 0.1, k)
                py[out] = -hh * 0.85
                vx[out] = np.sin(ang) * sp
                vy[out] = np.cos(ang) * sp
                self._reset_mask[:n] |= out

        elif mode == 4:                         # VORTEX
            self.theta[:n] += (VORT_W /
                               (0.18 + self.radi[:n])) * sdt
            wob = np.sin(now * 0.4 + self.phase[:n]) * 0.04
            r_t = np.clip(self.radi[:n] * (0.9 + 0.1 *
                          np.sin(now * 0.23 + self.phase[:n])) + wob,
                          0.05, VORT_RMAXF)
            px[:] = np.cos(self.theta[:n]) * r_t * hw
            py[:] = np.sin(self.theta[:n]) * r_t * hh * 1.6
            # velocity estimate for tail duration only (not integrated)
            vx[:] = -np.sin(self.theta[:n]) * r_t
            vy[:] = np.cos(self.theta[:n]) * r_t

        elif mode == 5:                         # BOUNCE
            px += vx * sdt
            py += vy * sdt
            limx = hw - BOUNCE_M
            limy = hh - BOUNCE_M
            hitx = (px > limx) | (px < -limx)
            hity = (py > limy) | (py < -limy)
            px[px > limx] = limx
            px[px < -limx] = -limx
            py[py > limy] = limy
            py[py < -limy] = -limy
            vx[hitx] *= -1.0
            vy[hity] *= -1.0
            self._reset_mask[:n] |= (hitx | hity)

        else:                                   # LISSAJOUS
            th = now * 0.55 + self.phase[:n]
            px[:] = np.sin(th * self.liss_a[:n]) * hw * 0.85
            py[:] = np.sin(th * self.liss_b[:n]) * hh * 1.55

        # commit state
        self.pos[:n, 0] = px
        self.pos[:n, 1] = py
        self.vel[:n, 0] = vx
        self.vel[:n, 1] = vy
        self._stamp_hist(n, now, self._reset_mask[:n])

        # push new positions into the history ring
        h = self._hhead
        self.hist[:n, h, 0] = px
        self.hist[:n, h, 1] = py
        self.hist_t[:n, h] = now
        self._hhead = (h + 1) % HIST_MAX

    def _wells(self, now, hw, hh):
        """Five slowly-circling mini-wells inside the frame."""
        i = np.arange(OW_N)
        base = i * (6.2831853 / OW_N)
        ang = base + now * OW_WHEEL
        wx = np.cos(ang) * hw * 0.55
        wy = np.sin(ang * 1.3 + base) * hh * 0.55
        return np.stack([wx, wy], axis=1)

    # ---------------- colors ----------------
    def _colors(self, n, scheme_idx, now, band_vals):
        """Per-comet RGB array (n,3) for the active W scheme."""
        hue = np.empty(n, dtype="f8")
        if scheme_idx == 6:
            scheme_idx = int(self.rand_pick)
        if scheme_idx == 0:                     # SOLID: shared drift
            hue[:] = (self.hue + now * HUE_DRIFT) % 1.0
        elif scheme_idx == 1:                   # GRADIENT: per comet
            hue[:] = (self.hue + self._hue_off[:n]) % 1.0
        elif scheme_idx == 2:                   # BAND MAP
            band_hue = np.array([0.02, 0.12, 0.45,
                                 0.58, 0.72])   # bass warm->hi cool
            hue[:] = (self.hue * 0.15
                      + band_hue[self._band_idx[:n]]) % 1.0
        else:
            pal = list(PALETTES.values())[scheme_idx - PALETTE_FIRST]
            stops = np.array(pal)
            f = self._hue_off[:n]
            j = np.clip((f * (len(stops) - 1)).astype(np.int64),
                        0, len(stops) - 2)
            frac = f * (len(stops) - 1) - j
            hue[:] = stops[j] + (stops[j + 1] - stops[j]) * frac
        sat = np.full(n, HUE_SAT)
        if scheme_idx >= PALETTE_FIRST and scheme_idx != 6:
            sat[:] = 0.9
        rgb = _hsv2rgb(hue, sat, np.ones(n))
        return rgb

    def action_color(self):
        """W: next color scheme; RANDOM rolls fresh hue + pick."""
        idx = int(round(self.scheme))
        idx = (idx + 1) % N_SCHEME
        if SCHEMES[idx] == "RANDOM":
            self.rand_pick = float(random.randrange(0, N_SCHEME - 1))
            self.hue = random.random()
        elif idx >= PALETTE_FIRST:
            self.hue = random.random() * 0.2
        else:
            self.hue = random.choice([0.0, random.random()])
        self.scheme = float(idx)

    # ---------------- sprite pass + bind ----------------
    def bind_uniforms(self, prog, app, vals, data, now):
        super().bind_uniforms(prog, app, vals, data, now)

        n = self.count
        streak = TAILS[int(round(app.mode_value(2))) % len(TAILS)]
        glow = GLOWS[int(round(app.mode_value(4))) % len(GLOWS)]
        scheme_idx = int(round(app.mode_value(1))) % N_SCHEME
        w, h = app.win.get_framebuffer_size()

        if self._spr_prog is None or self._glow_size is None:
            # _glow_size is the LAST thing _gl_init sets; checking it
            # too means a partially-failed init (exception mid-_gl_init)
            # is retried wholesale next frame instead of leaving
            # _glow_size None while _spr_prog looks initialized.
            self._gl_init(prog.ctx, w, h)
        gw, gh = self._glow_size
        if abs(gw - w // GLOW_DIV) > 2 or abs(gh - h // GLOW_DIV) > 2:
            # framebuffer resized: rebuild glow buffer
            self._glow_fbo.release()
            self._glow_tex.release()
            gw, gh = max(w // GLOW_DIV, 8), max(h // GLOW_DIV, 8)
            self._glow_tex = prog.ctx.texture((gw, gh), 4, dtype="f2")
            self._glow_tex.filter = (moderngl.LINEAR, moderngl.LINEAR)
            self._glow_tex.repeat_x = False
            self._glow_tex.repeat_y = False
            self._glow_fbo = prog.ctx.framebuffer(
                color_attachments=[self._glow_tex])
            self._glow_size = (gw, gh)

        # ---- build instance data (heads + tail puffs) ----
        beat = pow(float(data.get("beat", 0.0)), 1.3)
        rms = float(data.get("rms", 0.0))
        band = np.array([float(v) for v in app.channel_levels[:5]])
        rgb = self._colors(n, scheme_idx, now, band)
        hw = max(self.hw, 1e-4)
        inv_ar = float(h) / float(w)

        # effective speed per comet -> sampled arc duration
        eff = np.hypot(self.vel[:n, 0], self.vel[:n, 1]) * self.spd_mul
        dur = np.clip(0.28 * streak * self.szvar[:n]
                      / np.maximum(eff, 1e-3),
                      TAIL_DUR_MIN * streak, TAIL_DUR_MAX * streak)

        # sample PUFFS points back along the history ring
        spacing = np.full(n, 1.0 / 60.0)
        hh_ = (self._hhead - 1) % HIST_MAX
        hp_ = (self._hhead - 2) % HIST_MAX
        d = self.hist_t[:n, hh_] - self.hist_t[:n, hp_]
        spacing = np.where(d > 1e-4, d, spacing)
        js = np.arange(PUFFS, dtype="f8") / max(PUFFS - 1, 1)
        age = (dur[:, None] * js[None, :]) / spacing[:, None]
        i0 = np.clip(np.floor(age).astype(np.int64), 0, HIST_MAX - 1)
        i1 = np.clip(i0 + 1, 0, HIST_MAX - 1)
        f = age - i0
        r0 = (hh_ - i0) % HIST_MAX
        r1 = (hh_ - i1) % HIST_MAX
        x0 = np.take_along_axis(self.hist[:n, :, 0], r0, axis=1)
        y0 = np.take_along_axis(self.hist[:n, :, 1], r0, axis=1)
        x1 = np.take_along_axis(self.hist[:n, :, 0], r1, axis=1)
        y1 = np.take_along_axis(self.hist[:n, :, 1], r1, axis=1)
        sx = x0 + (x1 - x0) * f
        sy = y0 + (y1 - y0) * f

        # puff sizes/alphas taper tail -> head
        #   js=0 tail end .. 1 head
        taper = 0.25 + 0.75 * js[None, :] ** 0.8
        sz = (TAIL_R * taper * self.szvar[:n, None])
        al = TAIL_ALPHA * (0.35 + 0.65 * js[None, :]) \
            * np.minimum(eff, 2.0)[:, None] ** 0.5

        # head sprite: bigger, brighter, kicks on the beat
        head_r = HEAD_R * self.szvar[:n] * (1.0 + 0.55 * beat)
        head_a = HEAD_ALPHA * (0.55 + 0.45 * beat + 0.3 * rms)

        inst = self._inst
        inst[...] = 0.0
        # tail puffs (PUFFS per comet), oldest first (draw order irrelevant
        # with additive blending)
        base = np.arange(n) * (PUFFS + 1)
        for j in range(PUFFS):
            rows = base + j
            ndx = sx[:, PUFFS - 1 - j] / hw
            ndy = sy[:, PUFFS - 1 - j] * 2.0
            inst[rows, 0] = ndx
            inst[rows, 1] = ndy
            inst[rows, 2] = sz[:, j] * 2.0
            inst[rows, 3] = rgb[:, 0]
            inst[rows, 4] = rgb[:, 1]
            inst[rows, 5] = rgb[:, 2]
            inst[rows, 6] = al[:, j]
        # heads
        rows = base + PUFFS
        inst[rows, 0] = self.pos[:n, 0] / hw
        inst[rows, 1] = self.pos[:n, 1] * 2.0
        inst[rows, 2] = head_r * 2.0
        inst[rows, 3] = np.minimum(rgb[:, 0] * 1.25, 1.0)
        inst[rows, 4] = np.minimum(rgb[:, 1] * 1.25, 1.0)
        inst[rows, 5] = np.minimum(rgb[:, 2] * 1.25, 1.0)
        inst[rows, 6] = head_a

        # ---- render into the glow buffer ----
        ctx = prog.ctx
        fbo = self._glow_fbo
        fbo.use()
        ctx.viewport = (0, 0, gw, gh)
        fbo.clear(0.0, 0.0, 0.0, 1.0)
        ctx.enable(moderngl.BLEND)
        ctx.blend_func = moderngl.ONE, moderngl.ONE
        self._inst_buf.write(inst.tobytes())
        self._spr_prog["u_inv_ar"].value = inv_ar
        self._spr_vao.render(moderngl.TRIANGLE_STRIP,
                             instances=n * (PUFFS + 1))
        ctx.disable(moderngl.BLEND)

        # ---- feed the composite ----
        self._glow_tex.use(GLOW_TEX_SLOT)
        self._set(prog, "u_glowTex", GLOW_TEX_SLOT)
        self._set(prog, "u_glow", glow)
        self._set(prog, "u_hueShift", self.hue)
        self._set(prog, "u_bgAmt", 1.0)

        # TEMP: 1 Hz health heartbeat (remove after bake-in)
        if now - self._dbg_t > 1.0:
            self._dbg_t = now
            print("[dbg comets] n=%d posmax=%.3f dur=%.2f->%.2f"
                  % (n, float(np.abs(self.pos[:n]).max()),
                     float(dur.min()), float(dur.max())), flush=True)
