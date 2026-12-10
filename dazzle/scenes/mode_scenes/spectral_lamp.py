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

from ..base import (Scene, COMMON_GLSL, INTERACT_UNIFORMS, VERT_SRC,
                    standard_opts, MODE, COLOR, BACKGROUND,
                    RESPONSIVENESS, contextual)

# ---------------- population ----------------
COUNTS = [12, 24, 48, 96]                 # Y presets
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

# ---------------- lava-lamp tuning (the redesign) ----------------
# Q MOTION modes
LAVA_RISE = 0.14          # convection rise speed at the lamp core
LAVA_WOBBLE = 0.8         # per-blob wander frequency multiplier
SPIN_W = 0.35             # orbital spin angular speed (rad/s)
SPIN_RMIN = 0.15          # min orbital radius (screen radii)
SPIN_RMAX = 0.92          # max orbital radius
HYBRID_SPIN = 0.18        # hybrid-mode spin rate (slower than pure spin)
HYBRID_RISE = 0.09        # hybrid-mode convection strength

# E POPULATION profiles: (heroes, satellites, hero size, sat size)
POPULATIONS = [
    ("GIANTS",     1,  0,  1.6, 0.0),
    ("DUO",        2,  6,  1.5, 0.55),
    ("PLASMA",     4, 16,  1.3, 0.5),
    ("BUBBLY",     6, 34,  1.0, 0.45),
]
POP_NAMES = [p[0] for p in POPULATIONS]

# T TRAILS
TRAILS = [0.0, 0.35, 1.0]                 # trail duration multipliers
TRAIL_NAMES = ["NONE", "GOOEY", "WISPY"]
TRAIL_DUR_MIN = 0.05
TRAIL_DUR_MAX = 1.10

# audio-response (ported from laser_show, flash-safe values)
SM_BEAT_TAU = 2.2         # beat smoothing decay time constant (s)
SM_RMS_TAU_DEC = 1.8      # rms decay time constant (s)
SM_RMS_TAU_ATT = 0.25     # rms attack time constant (s)
AUDIO_SPD_GAIN = 0.5      # rms -> speed coupling magnitude
BEAT_BRIGHT_FLOOR = 0.92  # brightness floor between beats
BEAT_BRIGHT_PEAK = 0.12   # peak additive brightness on a beat
MORPH_RANGE = 1.5         # T MORPH top end: wobble amplitude multiplier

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

MODE_NAMES = ["CONVECTION", "SPIN", "HYBRID",
              "PULSE", "TUMBLE", "JET"]

# Q extra motion modes
PULSE_W = 0.9             # pulse breathing frequency (rad/s)
PULSE_SIZE = 0.35         # pulse size swing fraction
TUMBLE_R = 0.22           # tumble personal-circle radius (screen radii)
TUMBLE_W = 1.1            # tumble angular speed (rad/s)
JET_VUP = 0.55            # jet launch speed
JET_SPREAD = 0.30         # jet lateral spread
JET_GRAV = 0.28           # jet gravity pulling back down

# background (E) treatments
BG_NAMES = ["BLACK", "NEBULA", "HOTCORE", "GRADIENT"]
N_BG = len(BG_NAMES)
BG_AMOUNTS = [0.0, 1.0, 1.25, 0.7]   # nebula strength per treatment

OPTS = standard_opts(
    MODE("MOTION", MODE_NAMES,
         [float(i) for i in range(len(MODE_NAMES))]),
    extra4=contextual("MORPH", ["GENTLE", "ALIVE", "LIVID", "WILD"],
                      [1.2, 2.0, 3.0, 4.0]),
    extra5=contextual("COUNT", ["%d" % c for c in COUNTS],
                      [float(c) for c in COUNTS]),
    color=COLOR("COLOR", SCHEMES,
                [float(i) for i in range(N_SCHEME)]),
    background=BACKGROUND("BACKGROUND", BG_NAMES,
                          [float(i) for i in range(N_BG)]),
)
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
    interactive = True
    FRAG_SRC = FRAG_SRC
    OPTS = OPTS
    ACTIONS = ACTIONS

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
        self.sm_beat = 0.0        # smoothed audio (flash-safe)
        self.sm_rms = 0.0
        self._bind_t = -1.0
        # PULSE/SPIN wobble oscillator state + PULSE size + TUMBLE angle
        self.wob_x = np.zeros(N_MAX, dtype="f8")
        self.wob_v = np.zeros(N_MAX, dtype="f8")
        self.pulse = np.zeros(N_MAX, dtype="f8")
        self.tumble_a = np.random.uniform(0.0, 6.2831853, N_MAX)
        # hero lava-lamp rise state (per hero blob)
        self.hr_phase = np.random.uniform(0.0, 10.0, N_MAX)
        self.hr_speed = np.random.uniform(0.010, 0.016, N_MAX)
        # GL objects (lazy)
        self._spr_prog = None
        self._spr_vao = None
        self._corner_buf = None
        self._inst_buf = None
        self._glow_fbo = None
        self._glow_tex = None
        self._glow_size = None
        self._inst = np.zeros(((N_MAX + N_MAX * PUFFS), INST_FLOATS),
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
        mv = float(app.mode_value(0))
        mode = min(range(len(MODE_NAMES)),
                   key=lambda k: abs(float(k) - mv))
        # Y delivers the VALUE (12/24/48/96); snap to nearest preset
        yval = float(app.mode_value(5))
        count = min(COUNTS, key=lambda cc: abs(cc - yval))
        resp = RESPS[min(range(len(RESPS)),
                         key=lambda k: abs(RESPS[k]
                                           - float(app.mode_value(3))))]
        self._now = now
        hw, hh = app._extent()
        self.hw = hw
        pop_i = min(range(len(POPULATIONS)),
                    key=lambda k: abs(float(k) - float(app.mode_value(2))))
        n_hero = min(POPULATIONS[pop_i][1], count)

        # grow the flock when Y COUNT increases (spawn new blobs);
        # shrinking just reduces the active slice
        if count > self.count:
            self._spawn_block(self.count, count, hw, hh, mode)
        self.count = count
        n = count

        if mode != self.mode:
            self.mode = mode
            # CONTINUITY: keep blob positions across motion shifts.
            # Give each blob a velocity consistent with the new mode
            # so nothing teleports or stalls.
            if mode in (1, 2, 3, 4):            # orbit-based modes
                r = np.hypot(self.pos[:n, 0] / np.maximum(hw, 1e-4),
                             self.pos[:n, 1] / np.maximum(hh, 1e-4))
                self.radi[:n] = np.clip(r, SPIN_RMIN, SPIN_RMAX)
                self.theta[:n] = np.arctan2(
                    self.pos[:n, 1] / np.maximum(hh, 1e-4),
                    self.pos[:n, 0] / np.maximum(hw, 1e-4))
            elif mode == 5:                     # JET: launch from base
                ang = np.random.uniform(-JET_SPREAD, JET_SPREAD, n)
                sp = JET_VUP * np.random.uniform(0.7, 1.3, n)
                self.pos[:n, 0] = np.random.uniform(-0.1, 0.1, n) * hw
                self.pos[:n, 1] = np.random.uniform(-0.9, 0.4, n) * hh
                self.vel[:n, 0] = np.sin(ang) * sp
                self.vel[:n, 1] = np.cos(ang) * sp
                self._stamp_hist(n, now, self._reset_mask[:n] | True)

        if n == 0:
            return

        # audio-response smoothing — time-based, flash-safe
        # (ported from laser_show)
        target_rms = float(getattr(app, "last_rms", 0.0))
        k_dec = 1.0 - math.exp(-dt / SM_RMS_TAU_DEC)
        k_att = 1.0 - math.exp(-dt / SM_RMS_TAU_ATT)
        self.sm_rms += (target_rms - self.sm_rms) * (k_att
                        if target_rms > self.sm_rms else k_dec)
        audio_sp = 1.0 + resp * self.sm_rms * AUDIO_SPD_GAIN
        self.spd_mul = audio_sp
        sdt = dt * audio_sp

        px = self.pos[:n, 0]
        py = self.pos[:n, 1]
        vx = self.vel[:n, 0]
        vy = self.vel[:n, 1]

        if mode == 0:                           # CONVECTION (lava lamp)
            # blobs rise through the middle column, wobble as they
            # climb, cool and sink along the cooler outer edges —
            # the classic convection cell
            wob = LAVA_WOBBLE * self.phase[:n]
            sway = 0.35 * np.sin(now * wob + self.phase[:n] * 6.28)
            vx += (sway - vx * 0.4) * sdt
            # buoyancy: strongest near the centre axis
            cent = 1.0 - np.clip(np.abs(px) / hw, 0.0, 1.0)
            buoy = LAVA_RISE * (0.35 + 0.65 * cent)
            vy += (buoy - vy * 0.5) * sdt
            px += vx * sdt
            py += vy * sdt
            # recycle: near the top, cool and drift to the edge,
            # then respawn at the bottom (slow, gentle)
            top = py > hh * 0.92
            k = int(top.sum())
            if k:
                px[top] = np.random.uniform(-0.25, 0.25, k) * hw
                py[top] = -hh * 0.95
                vx[top] = np.random.uniform(-0.04, 0.04, k)
                vy[top] = LAVA_RISE * np.random.uniform(0.6, 1.0, k)
                self._reset_mask[:n] |= top

        elif mode == 1:                         # SPIN (orbital)
            # one-way motion: theta advances monotonically; a slow
            # breathing of radius comes from an INTEGRATED oscillator
            # (wob velocity), never a phase replay — no twitching
            self.theta[:n] += (SPIN_W
                               / (0.30 + self.radi[:n])) * sdt
            self.wob_v[:n] += (-self.wob_v[:n] * 0.8
                               - self.wob_x[:n] * 4.0) * sdt
            self.wob_x[:n] += self.wob_v[:n] * sdt
            r_t = np.clip(self.radi[:n] + self.wob_x[:n],
                          SPIN_RMIN, SPIN_RMAX)
            px[:] = np.cos(self.theta[:n]) * r_t * hw
            py[:] = np.sin(self.theta[:n]) * r_t * hh
            vx[:] = -np.sin(self.theta[:n]) * r_t * SPIN_W
            vy[:] = np.cos(self.theta[:n]) * r_t * SPIN_W

        elif mode == 3:                         # PULSE (breathe in place)
            # blobs stay put and breathe on the smoothed beat; size
            # handled in bind via self.pulse[:n]; positions drift only
            # from a slow ambient wander so the lamp stays alive
            self.wob_v[:n] += (-self.wob_v[:n] * 0.6
                               - self.wob_x[:n] * 2.5) * sdt
            self.wob_x[:n] += self.wob_v[:n] * sdt
            px[:] += self.wob_x[:n] * hw * 0.4
            py[:] += self.wob_x[:n] * hh * 0.4 * \
                np.cos(self.phase[:n] * 6.28)
            vx[:] = self.wob_v[:n] * hw
            vy[:] = self.wob_v[:n] * hh * np.cos(self.phase[:n] * 6.28)
            self.pulse[:n] = 0.5 + 0.5 * np.sin(
                now * PULSE_W + self.phase[:n] * 6.28)

        elif mode == 4:                         # TUMBLE (3D-feeling roll)
            # each blob rolls on a small personal circle while the
            # whole flock orbits slowly — parallax reads as 3D
            self.theta[:n] += (SPIN_W * 0.45
                               / (0.30 + self.radi[:n])) * sdt
            self.tumble_a[:n] += TUMBLE_W * sdt
            r_t = np.clip(self.radi[:n], SPIN_RMIN, SPIN_RMAX)
            bx = np.cos(self.theta[:n]) * r_t * hw
            by = np.sin(self.theta[:n]) * r_t * hh
            px[:] = bx + np.cos(self.tumble_a[:n]) * TUMBLE_R * hw
            py[:] = by + np.sin(self.tumble_a[:n]) * TUMBLE_R * hh
            vx[:] = (-np.sin(self.theta[:n]) * r_t * SPIN_W * 0.45
                     - np.sin(self.tumble_a[:n]) * TUMBLE_R * TUMBLE_W)
            vy[:] = (np.cos(self.theta[:n]) * r_t * SPIN_W * 0.45
                     + np.cos(self.tumble_a[:n]) * TUMBLE_R * TUMBLE_W)

        elif mode == 5:                         # JET (volcanic bursts)
            # blobs erupt from the bottom-centre on beats, arc, fall
            vy -= JET_GRAV * sdt
            px += vx * sdt
            py += vy * sdt
            out = py < -(hh + 0.05)
            k = int(out.sum())
            if k:
                ang = np.random.uniform(-JET_SPREAD, JET_SPREAD, k)
                sp = JET_VUP * np.random.uniform(0.7, 1.3, k)
                px[out] = np.random.uniform(-0.1, 0.1, k) * hw
                py[out] = -hh * 0.95
                vx[out] = np.sin(ang) * sp
                vy[out] = np.cos(ang) * sp
                self._reset_mask[:n] |= out

        else:                                   # HYBRID: spin + convection
            # rotate slowly like a turntable while blobs also rise
            # and sink — the two motions superimpose
            self.theta[:n] += (HYBRID_SPIN
                               / (0.30 + self.radi[:n])) * sdt
            r_t = np.clip(self.radi[:n], SPIN_RMIN, SPIN_RMAX)
            bx = np.cos(self.theta[:n]) * r_t * hw
            by = np.sin(self.theta[:n]) * r_t * hh
            # convection offset accumulates in the blob's local frame
            cent = 1.0 - np.clip(np.abs(bx) / hw, 0.0, 1.0)
            vy += (HYBRID_RISE * (0.35 + 0.65 * cent)
                   - vy * 0.5) * sdt
            vx += (-vx * 0.3) * sdt
            px[:] = bx + vx * sdt * 4.0
            py[:] = by + py * 0.0 + vy * sdt * 4.0
            # soft recycling so blobs stay in the lamp envelope
            out = (np.abs(px) > hw * 1.05) | (np.abs(py) > hh * 1.05)
            k = int(out.sum())
            if k:
                a = np.random.uniform(0.0, 6.2831853, k)
                r_ = np.random.uniform(SPIN_RMIN, SPIN_RMAX, k)
                self.radi[:n][out] = r_
                self.theta[:n][out] = a
                px[out] = np.cos(a) * r_ * hw
                py[out] = np.sin(a) * r_ * hh
                vx[out] = 0.0
                vy[out] = 0.0
                self._reset_mask[:n] |= out

        # HERO LAVA-LAMP OVERRIDE: hero blobs ignore the mode
        # integrator — they rise steadily, wobble gently, and recycle
        # at the bottom (classic lava lamp), in every motion mode.
        if n_hero > 0:
            self.hr_phase[:n_hero] += self.hr_speed[:n_hero] * sdt
            x = np.sin(self.hr_phase[:n_hero] * 2.1
                       + self.phase[:n_hero] * 6.28) * 0.18 * hw
            # y marches upward through one lamp-height per cycle,
            # wrapping smoothly to the bottom
            span = 2.0 * hh * 1.1
            y = (hh * 1.05) - ((self.hr_phase[:n_hero] * span)
                               % span)
            px[:n_hero] = x
            py[:n_hero] = y
            vx[:n_hero] = 0.0
            vy[:n_hero] = self.hr_speed[:n_hero] * span / (2.0 * hh)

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

    def action_color(self, app=None):
        """W: next color scheme; RANDOM rolls fresh hue + pick.
        (app arg: the input dispatcher passes the App instance.)"""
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
        glow = GLOWS[min(range(len(GLOWS)),
                         key=lambda k: abs(GLOWS[k]
                                           - float(app.mode_value(4))))]
        pop_i = min(range(len(POPULATIONS)),
                    key=lambda k: abs(float(k) - float(app.mode_value(2))))
        pop_name, heroes, sats, hero_sz, sat_sz = POPULATIONS[pop_i]
        scheme_idx = int(round(self.scheme)) % N_SCHEME
        morph = float(app.mode_value(4))       # T MORPH amplitude
        bg_i = min(range(N_BG),
                   key=lambda k: abs(float(k) - float(app.mode_value(2))))
        w, h = app.win.get_framebuffer_size()

        if self._spr_prog is None or self._glow_size is None:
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

        # ---- audio smoothing (time-based, flash-safe) ----
        dt_bind = (now - self._bind_t) if self._bind_t >= 0 else 0.016
        dt_bind = min(max(dt_bind, 0.001), 0.1)
        self._bind_t = now
        raw_beat = pow(float(data.get("beat", 0.0)), 1.3)
        if raw_beat > self.sm_beat:
            self.sm_beat = raw_beat
        self.sm_beat *= math.exp(-dt_bind / SM_BEAT_TAU)
        beat = self.sm_beat
        rms = float(data.get("rms", 0.0))
        band = np.asarray(app.channel_levels[:5], dtype="f8")

        hw = max(self.hw, 1e-4)
        inv_ar = float(h) / float(w)

        # ---- population: the first `heroes` blobs draw as heroes,
        # the next `sats` as satellites; Y COUNT extras join the
        # satellite swarm. Profiles in POPULATIONS define the split.
        total_budget = min(n, N_MAX)
        n_hero = min(heroes, total_budget)
        n_sat = 0 if heroes >= total_budget else \
            min(sats, total_budget - n_hero) if sats else 0
        # if count asked for more blobs than the profile defines,
        # extras join the satellite swarm
        n_extra = max(total_budget - n_hero - n_sat, 0)
        n_sat += n_extra

        rgb = self._colors(total_budget, scheme_idx, now, band)
        rgbm = rgb[:total_budget]

        # per-class size/alpha
        size = np.empty(total_budget, dtype="f8")
        alpha = np.empty(total_budget, dtype="f8")
        size[:n_hero] = HEAD_R * hero_sz
        alpha[:n_hero] = HEAD_ALPHA
        if n_sat:
            # profiles with sat_sz 0 (GIANTS) still get visible small
            # bubbles when Y COUNT adds blobs beyond the hero count
            sat_eff = sat_sz if sat_sz > 0.01 else 0.45
            size[n_hero:n_hero + n_sat] = TAIL_R * sat_eff
            alpha[n_hero:n_hero + n_sat] = TAIL_ALPHA * 3.2
        # HEROES NEVER FLICKER: constant size, constant brightness.
        # Audio morph/pulse affects SATELLITES only (from n_hero up).
        bright = 1.0
        if n_sat:
            morph_wave = np.sin(now * (2.6
                                + self.phase[:n_sat] * 1.3)
                                + self.phase[:n_sat] * 6.28)
            pulse_boost = np.where(self.pulse[:n_sat] > 0,
                                   self.pulse[:n_sat]
                                   * PULSE_SIZE * 0.5, 0.0)
            size_wave = (0.5 + 0.5 * morph_wave) * (0.30 * morph) \
                + pulse_boost
            size[n_hero:n_hero + n_sat] *= (1.0 + size_wave)
            alpha[n_hero:n_hero + n_sat] *= \
                (BEAT_BRIGHT_FLOOR + BEAT_BRIGHT_PEAK * beat)

        inst_count = total_budget
        inst = self._inst[:inst_count]
        hx = self.pos[:total_budget, 0] / hw
        hy = self.pos[:total_budget, 1] * 2.0
        inst[:, 0] = hx
        inst[:, 1] = hy
        inst[:, 2] = size * 2.0
        inst[:, 3] = np.minimum(rgbm[:, 0] * bright, 1.0)
        inst[:, 4] = np.minimum(rgbm[:, 1] * bright, 1.0)
        inst[:, 5] = np.minimum(rgbm[:, 2] * bright, 1.0)
        # hero alpha: absolutely constant (no beat response)
        inst[:n_hero, 6] = alpha[:n_hero]
        inst[n_hero:, 6] = alpha[n_hero:] * (0.85 + 0.15 * beat)

        # ---- trails (T): GOOEY/WISPY draw a short smear behind
        # each blob from the history ring; NONE skips entirely ----
        puff_rows = 0
        if total_budget > 0:
            eff = np.hypot(self.vel[:total_budget, 0],
                           self.vel[:total_budget, 1]) * self.spd_mul
            trail = 0.25 + 0.75 * morph    # smear length follows MORPH
            dur = np.clip(0.28 * trail * self.szvar[:total_budget]
                          / np.maximum(eff, 1e-3),
                          TRAIL_DUR_MIN * trail,
                          TRAIL_DUR_MAX * trail)
            spacing = np.full(total_budget, 1.0 / 60.0)
            hh_ = (self._hhead - 1) % HIST_MAX
            hp_ = (self._hhead - 2) % HIST_MAX
            d = self.hist_t[:total_budget, hh_] \
                - self.hist_t[:total_budget, hp_]
            spacing = np.where(d > 1e-4, d, spacing)
            js = np.arange(PUFFS, dtype="f8") / max(PUFFS - 1, 1)
            age = (dur[:, None] * js[None, :]) / spacing[:, None]
            i0 = np.clip(np.floor(age).astype(np.int64), 0, HIST_MAX - 1)
            i1 = np.clip(i0 + 1, 0, HIST_MAX - 1)
            f = age - i0
            r0 = (hh_ - i0) % HIST_MAX
            r1 = (hh_ - i1) % HIST_MAX
            x0 = np.take_along_axis(self.hist[:total_budget, :, 0], r0, axis=1)
            y0 = np.take_along_axis(self.hist[:total_budget, :, 1], r0, axis=1)
            x1 = np.take_along_axis(self.hist[:total_budget, :, 0], r1, axis=1)
            y1 = np.take_along_axis(self.hist[:total_budget, :, 1], r1, axis=1)
            sx = x0 + (x1 - x0) * f
            sy = y0 + (y1 - y0) * f

            taper = 0.25 + 0.75 * js[None, :] ** 0.8
            psz = (TAIL_R * taper * self.szvar[:total_budget, None])
            pal = alpha[:, None] * (0.35 + 0.65 * js[None, :]) * 0.55

            inst2 = self._inst[inst_count:inst_count
                               + total_budget * PUFFS]
            base = np.arange(total_budget) * PUFFS
            for j in range(PUFFS):
                rows = base + j
                col = PUFFS - 1 - j
                inst2[rows, 0] = sx[:, col] / hw
                inst2[rows, 1] = sy[:, col] * 2.0
                inst2[rows, 2] = psz[:, j] * 2.0
                inst2[rows, 3] = rgbm[:, 0]
                inst2[rows, 4] = rgbm[:, 1]
                inst2[rows, 5] = rgbm[:, 2]
                inst2[rows, 6] = pal[:, j]
            puff_rows = total_budget * PUFFS

        # ---- render into the glow buffer ----
        ctx = prog.ctx
        fbo = self._glow_fbo
        fbo.use()
        ctx.viewport = (0, 0, gw, gh)
        fbo.clear(0.0, 0.0, 0.0, 1.0)
        ctx.enable(moderngl.BLEND)
        ctx.blend_func = moderngl.ONE, moderngl.ONE
        self._inst_buf.write(self._inst[:inst_count + puff_rows])
        self._spr_prog["u_inv_ar"].value = inv_ar
        self._spr_vao.render(moderngl.TRIANGLE_STRIP,
                             instances=inst_count + puff_rows)
        ctx.disable(moderngl.BLEND)

        # ---- feed the composite ----
        self._glow_tex.use(GLOW_TEX_SLOT)
        self._set(prog, "u_glowTex", GLOW_TEX_SLOT)
        self._set(prog, "u_glow", glow)
        self._set(prog, "u_hueShift", self.hue)
        self._set(prog, "u_bgAmt", BG_AMOUNTS[bg_i])
