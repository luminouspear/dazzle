# ==================================================================
# LASER SHOW  (comets-engine rebuild, 2026-12-07)
#
# Design (agreed with the user):
#   * soft, glowy comets: big music-responsive heads, tapered trails
#   * faint ambient nebula background behind the glow
#   * six Q movement modes: DRIFT, ORBIT (mini-wells),
#     VORTEX, BOUNCE, FAN
#   * W color schemes incl. RANDOM rollers; E tail length;
#     R = music drives movement speed; T glow; Y count (32..256)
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
COUNTS = [32, 64, 128, 256]               # Y presets
N_MAX = COUNTS[-1]
PUFFS = 12                                # sprite puffs per comet trail
HIST_MAX = 128                            # history samples per comet
INST_FLOATS = 10                          # x,y,len,halfw,angle,bend,
                                          # r,g,b,a

# ---------------- look ----------------
# Missile-Command-with-comet-energy tuning: crisp energetic heads,
# tight tapering streaks behind them (NOT diffuse blobs — earlier
# draft's halo widths were far too large relative to head spacing).
HEAD_R = 0.032            # head sprite core radius (ndc-y) at size 1
TAIL_R = 0.016            # streak half-width at size 1
HERO_FRAC = 0.08          # fraction of flock flagged as giant comets
HERO_SIZE = 2.4           # hero size multiplier
HERO_SLOW = 0.65          # hero speed multiplier (majestic, not faster)
HEAD_ALPHA = 1.0
TAIL_ALPHA = 0.30         # tail-end alpha (tapers up to the head)
GLOW_DIV = 4              # glow buffer = framebuffer / GLOW_DIV (lean)
GLOW_TEX_SLOT = 3         # stay clear of app-reserved units

TAILS = [0.30, 0.55, 0.9, 1.4]            # E: tail length multipliers
TAIL_NAMES = ["STUB", "SHORT", "LONG", "EPIC"]
TAIL_DUR_MIN = 0.08                       # sampled arc duration clamp, s
TAIL_DUR_MAX = 1.10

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

# FOUNTAIN & METEORS removed — mode list is DRIFT/ORBIT/VORTEX/BOUNCE/FAN

# VORTEX
VORT_W = 1.4                              # base angular speed (rad/s)
VORT_RMAXF = 0.92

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

MODE_NAMES = ["DRIFT", "ORBIT",
              "VORTEX", "BOUNCE", "FAN"]

FAN_W = 0.55                              # FAN sweep angular speed (rad/s)
FAN_RAD_MIN = 0.45                        # min beam radius (screen radii)
FAN_RAD_MAX = 1.05                        # max beam radius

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
in float in_len;         // streak half-length (ndc-y)
in float in_halfw;       // half width (ndc-y)
in float in_angle;       // streak direction, radians
in float in_bend;        // spine curvature (tail-side deflection)
in vec3  in_color;
in float in_alpha;
uniform float u_inv_ar;  // framebuffer height / width
out vec2  v_uv2;         // (along, across), -1..1 (along: tail -1 ..
                         // head +1, so +1 = head end)
out float v_bend;
out float v_lw;          // length/width ratio (world units)
out vec3  v_color;
out float v_alpha;
void main() {
    float ca = cos(in_angle), sa = sin(in_angle);
    // local frame: u along the streak, v across (both ndc-y units)
    float lu = in_corner.x * in_len;
    float lv = in_corner.y * in_halfw;
    // SPINE BENDING (vertex stage): displace the ribbon sideways
    // along a parabola anchored at both ends, peaking at in_bend
    // widths at the midpoint — the quad itself follows the path.
    float a = in_corner.x * 0.5 + 0.5;          // 0 tail .. 1 head
    float dispW = in_bend * 4.0 * a * (1.0 - a);// widths at midpoint
    float disp = dispW * in_halfw;              // ndc-y
    vec2 off = vec2(ca * lu - sa * (lv + disp),
                    sa * lu + ca * (lv + disp));
    gl_Position = vec4(in_center + vec2(off.x * u_inv_ar, off.y),
                       0.0, 1.0);
    v_uv2 = in_corner;
    v_bend = dispW;                             // for fragment alignment
    v_lw = in_len / max(in_halfw, 1e-4);
    v_color = in_color;
    v_alpha = in_alpha;
}
"""

_SPRITE_FRAG = """
#version 330
in vec2  v_uv2;          // x: along (tail -1 .. head +1), y: across
in float v_bend;
in float v_lw;           // length/width ratio in world units
in vec3  v_color;
in float v_alpha;
out vec4 frag;
void main() {
    // BEAM PROFILE (laser-lines redesign): one constant-width line
    // per quad — hot core with a tight halo, no hot head, no blob.
    // u = along (-1 tail .. +1 head), v = across (both in quad units)
    float u = v_uv2.x;
    float v = v_uv2.y;
    float v_spine = v - v_bend;
    // fade the last few percent of the tail tip so lines dissolve
    // instead of being chopped off
    float tip = smoothstep(-1.0, -0.86, u);
    // constant-width cross-section: bright Gaussian core + soft halo
    float core  = exp(-v_spine * v_spine * 22.0);
    float halo  = exp(-v_spine * v_spine * 3.5) * 0.18;
    float along = 0.9 + 0.1 * u;             // faint sheen toward head
    float i = v_alpha * (core + halo) * along * tip;
    frag = vec4(v_color * i, 1.0);               // premult, additive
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

    // ---- ambient nebula: two drifting fbm layers, rich and steady
    // (deliberately NOT audio-modulated — constant atmosphere)
    float t = u_time;
    float n1 = fbm(vec3(uv * 2.3 + vec2(t * 0.011, -t * 0.007),
                        u_seed));
    float n2 = fbm(vec3(uv * 4.1 - vec2(t * 0.017, t * 0.009),
                        u_seed + 37.0));
    float neb = n1 * 0.7 + n2 * 0.5;
    vec3 bgA = vec3(0.20, 0.12, 0.42);          // deep violet
    vec3 bgB = vec3(0.05, 0.18, 0.38);          // deep blue
    vec3 bg = mix(bgA, bgB, clamp(neb, 0.0, 1.0));
    bg *= (0.16 + 0.10 * neb) * u_bgAmt
        * smoothstep(1.6, 0.2, length(p));      // soft vignette

    // ---- glow buffer upscale: single bilinear fetch. The sprite
    // shader already carries wide elliptical falloffs, so no tap
    // pattern is needed here (cross-shaped taps made X-shaped halos).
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

class LaserShowScene(Scene):
    scene_id = "laser_show"
    display_name = "Laser Show"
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
        self.hero = np.zeros(N_MAX, dtype=bool)
        self.phase = np.zeros(N_MAX, dtype="f8")
        self.well = np.zeros(N_MAX, dtype=np.int64)   # ORBIT assignment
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
        self.fan = False          # FAN mode: tails point radially inward
        self.sm_beat = 0.0        # smoothed audio (attack fast, decay slow)
        self.sm_rms = 0.0
        self._bind_t = -1.0       # last bind_uniforms time (for dt)
        # GL objects (lazy)
        self._spr_prog = None
        self._spr_vao = None
        self._corner_buf = None
        self._inst_buf = None
        self._glow_fbo = None
        self._glow_tex = None
        self._glow_size = None
        self._inst = np.zeros((N_MAX, INST_FLOATS),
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
             (self._inst_buf, "2f 1f 1f 1f 1f 3f 1f/i",
              "in_center", "in_len", "in_halfw",
              "in_angle", "in_bend", "in_color", "in_alpha")])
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
        # hero comets: a few giants per spawn block
        self.hero[lo:hi] = np.random.uniform(size=n) < HERO_FRAC
        self.phase[lo:hi] = np.random.uniform(0.0, 6.2831853, n)
        idx = np.arange(lo, hi)
        self.well[idx] = idx % OW_N
        self.theta[idx] = np.random.uniform(0.0, 6.2831853, n)
        self.radi[idx] = np.random.uniform(0.15, 0.85, n)
        now = self._now
        self.hist_t[lo:hi, :] = now
        self.hist[lo:hi, :, 0] = self.pos[lo:hi, 0:1]
        self.hist[lo:hi, :, 1] = self.pos[lo:hi, 1:2]
        self._reset_mask[lo:hi] = False

    def _seed_fan(self, n, hw, hh, now):
        """FAN: rays spread on rings sweeping around the centre."""
        rings = np.linspace(FAN_RAD_MIN, FAN_RAD_MAX,
                            max(n // 8, 1))
        k = np.arange(n)
        self.radi[:n] = rings[k % len(rings)]
        self.phase[:n] = (k % 32) / 32.0      # banded ray angles
        th = now * FAN_W + self.phase[:n] * 6.2831853
        rad = self.radi[:n]
        self.pos[:n, 0] = np.cos(th) * rad * hw
        self.pos[:n, 1] = np.sin(th) * rad * hh
        tangential = 1.0
        self.vel[:n, 0] = -np.sin(th) * FAN_W * rad * tangential
        self.vel[:n, 1] = np.cos(th) * FAN_W * rad * tangential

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
        # Y delivers the VALUE (16/32/64/96), not an index — snap to
        # the nearest preset instead of using it as a subscript
        # (previous code did COUNTS[value % 4], so anything >= 4
        # wrapped back to a tiny flock).
        yval = float(app.mode_value(5))
        count = min(COUNTS, key=lambda cc: abs(cc - yval))
        resp = RESPS[min(range(len(RESPS)),
                         key=lambda k: abs(RESPS[k]
                                           - float(app.mode_value(3))))]
        self._now = now
        hw, hh = app._extent()
        self.hw = hw

        if count > self.count:
            self._spawn_block(self.count, count, hw, hh, mode)
        self.count = count
        n = count

        if mode != self.mode:
            self.mode = mode
            # CONTINUITY POLICY: never teleport the flock on a mode
            # shift. Convert each agent's current position/velocity
            # into the new mode's parameterisation instead, so the
            # same lines stay on screen across shifts.
            if mode == 2:                       # VORTEX
                cur = np.arctan2(self.pos[:n, 1] / (hh * 1.6),
                                 self.pos[:n, 0] / np.maximum(hw, 1e-4))
                cur = np.mod(cur, 6.2831853)
                rad = np.hypot(self.pos[:n, 0] / np.maximum(hw, 1e-4),
                               self.pos[:n, 1] / (hh * 1.6))
                self.theta[:n] = cur
                self.radi[:n] = np.clip(rad, 0.05, VORT_RMAXF)
            elif mode == 4:                     # FAN
                cur = np.arctan2(self.pos[:n, 1],
                                 self.pos[:n, 0] / np.maximum(hw, 1e-4))
                cur = np.mod(cur, 6.2831853)
                self.phase[:n] = (cur - now * FAN_W) / 6.2831853
                rad = np.hypot(self.pos[:n, 0] / np.maximum(hw, 1e-4),
                               self.pos[:n, 1] / np.maximum(hh, 1e-4))
                self.radi[:n] = np.clip(rad, FAN_RAD_MIN, FAN_RAD_MAX)
            elif mode == 1:                     # ORBIT
                # keep positions; assign wells by proximity so lines
                # near a well keep orbiting it
                wells = self._wells(now, hw, hh)
                d2 = ((self.pos[:n, 0][:, None]
                       - wells[:, 0][None, :]) ** 2
                      + (self.pos[:n, 1][:, None]
                         - wells[:, 1][None, :]) ** 2)
                self.well[:n] = np.argmin(d2, axis=1)
        if n == 0:
            return

        # music drives movement speed (R) — smoothed so lines don't
        # twitch frame-to-frame: attacks fast, decays slowly.
        # Time-based exponential (works identically at any fps):
        # decay time constant ~0.55s, attack ~0.045s.
        target_rms = float(getattr(app, "last_rms", 0.0))
        k_dec = 1.0 - math.exp(-dt / 1.8)
        k_att = 1.0 - math.exp(-dt / 0.25)
        self.sm_rms += (target_rms - self.sm_rms) * (k_att
                        if target_rms > self.sm_rms else k_dec)
        audio_sp = 1.0 + resp * self.sm_rms * 0.5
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

        elif mode == 1:                         # ORBIT (mini-wells)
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

        elif mode == 2:                         # VORTEX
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

        elif mode == 3:                         # BOUNCE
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

        else:                                   # FAN
            th = now * FAN_W + self.phase[:n] * 6.2831853
            rad = self.radi[:n]
            px[:] = np.cos(th) * rad * hw
            py[:] = np.sin(th) * rad * hh
            vx[:] = -np.sin(th) * FAN_W * rad
            vy[:] = np.cos(th) * FAN_W * rad
            self.fan = True
        if mode != 4:
            self.fan = False

        # commit state
        self.pos[:n, 0] = px
        self.pos[:n, 1] = py
        self.vel[:n, 0] = vx
        self.vel[:n, 1] = vy
        # NOTE: no more _stamp_hist on wraps/bounces/escapees —
        # wiping the history ring made tails vanish and regrow
        # abruptly ("twitchy"). Old positions age out of the ring
        # naturally, so tails shorten smoothly and regrow.

        # push new positions into the history ring
        h = self._hhead
        self.hist[:n, h, 0] = px
        self.hist[:n, h, 1] = py
        self.hist_t[:n, h] = now
        self._hhead = (h + 1) % HIST_MAX

    def _wells(self, now, hw, hh):
        """Five wandering mini-wells. Each well circles the screen
        centre on its own tilted orbit (carrier), then adds a slower
        secondary lissajous wander so wells roam rather than just
        spin in place."""
        i = np.arange(OW_N)
        base = i * (6.2831853 / OW_N)
        ang = base + now * OW_WHEEL
        wx = np.cos(ang) * hw * 0.55
        wy = np.sin(ang * 1.3 + base) * hh * 0.55
        # slow secondary wander (different rates per well) — the
        # wells visibly migrate around the frame over time
        wobble_speed = 0.11 + 0.05 * i
        wx += np.sin(now * wobble_speed + base * 2.0) * hw * 0.30
        wy += np.cos(now * (wobble_speed * 0.83) + base) * hh * 0.30
        return np.stack([wx, wy], axis=1)

    # ---------------- colors ----------------
    def _colors(self, n, scheme_idx, now, band_vals):
        """Per-comet RGB array (n,3) for the active W scheme.
        PERF: SOLID/GRADIENT hues drift very slowly (HUE_DRIFT), so
        the HSV->RGB conversion is cached and refreshed at most every
        0.25s or when the scheme changes — 4 conversions/sec instead
        of 60+. PALETTE/BAND schemes skip the cache only because
        their inputs are the same as the cached key anyway."""
        if scheme_idx == 6:
            scheme_idx = int(self.rand_pick)
        # cache key: scheme + quantised shared hue + count
        key = (scheme_idx, n, round((self.hue + now * HUE_DRIFT) * 8.0)
               if scheme_idx <= 2 else 0)
        if getattr(self, "_col_cache_key", None) == key:
            return self._col_cache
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
        self._col_cache_key = key
        self._col_cache = rgb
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
        streak = TAILS[min(range(len(TAILS)),
                           key=lambda k: abs(TAILS[k]
                                             - float(app.mode_value(2))))]
        glow = GLOWS[min(range(len(GLOWS)),
                         key=lambda k: abs(GLOWS[k]
                                           - float(app.mode_value(4))))]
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

        # ---- build instance data (2 streak segments + head per
        # comet; the mid joint comes from the history ring so curved
        # paths draw as smooth arcs, Missile-Command + comet) ----
        dt_bind = (now - self._bind_t) if self._bind_t >= 0 else 0.016
        dt_bind = min(max(dt_bind, 0.001), 0.1)
        self._bind_t = now
        raw_beat = pow(float(data.get("beat", 0.0)), 1.3)
        # smooth the beat signal: pop in fast, fade out slowly —
        # kills the harsh on/off flicker of line brightness.
        # Time-based: attack instant, decay tau ~0.75s at any fps.
        if raw_beat > self.sm_beat:
            self.sm_beat = raw_beat
        self.sm_beat *= math.exp(-dt_bind / 2.2)
        beat = self.sm_beat
        rms = float(data.get("rms", 0.0))
        band = np.asarray(app.channel_levels[:5], dtype="f8")
        rgb = self._colors(n, scheme_idx, now, band)
        hw = max(self.hw, 1e-4)
        inv_ar = float(h) / float(w)

        hero_sz = np.where(self.hero[:n], HERO_SIZE, 1.0)

        if not self.fan:
            # effective speed per comet -> sampled arc duration
            eff = np.hypot(self.vel[:n, 0], self.vel[:n, 1]) * self.spd_mul
            dur = np.clip(0.28 * streak * self.szvar[:n] * hero_sz
                          / np.maximum(eff, 1e-3),
                          TAIL_DUR_MIN * streak, TAIL_DUR_MAX * streak)

            # sample TWO points back along the history ring: half-arc
            # and full-arc. Joint = midpoint pair; 3-point polyline.
            spacing = np.full(n, 1.0 / 60.0)
            hh_ = (self._hhead - 1) % HIST_MAX
            hp_ = (self._hhead - 2) % HIST_MAX
            d = self.hist_t[:n, hh_] - self.hist_t[:n, hp_]
            spacing = np.where(d > 1e-4, d, spacing)

            def _sample(frac):
                age = (dur * frac) / spacing
                i0 = np.clip(np.floor(age).astype(np.int64),
                             0, HIST_MAX - 1)
                i1 = np.clip(i0 + 1, 0, HIST_MAX - 1)
                f = age - i0
                r0 = (hh_ - i0) % HIST_MAX
                r1 = (hh_ - i1) % HIST_MAX
                x0 = np.take_along_axis(self.hist[:n, :, 0],
                                        r0[:, None], 1)[:, 0]
                y0 = np.take_along_axis(self.hist[:n, :, 1],
                                        r0[:, None], 1)[:, 0]
                x1 = np.take_along_axis(self.hist[:n, :, 0],
                                        r1[:, None], 1)[:, 0]
                y1 = np.take_along_axis(self.hist[:n, :, 1],
                                        r1[:, None], 1)[:, 0]
                return x0 + (x1 - x0) * f, y0 + (y1 - y0) * f

            mxw, myw = _sample(0.68)     # joint: 68% toward the tail
            twx, twy = _sample(1.0)      # tail end
        else:
            # FAN: the trail is the straight ray toward the centre
            # (radial), not the tangential arc the history ring
            # would give. Tail = head pulled 72% toward origin.
            # (PERF: skip the whole history-sampling block.)
            pull = 0.72 * self.szvar[:n] * streak
            twx = self.pos[:n, 0] * (1.0 - pull)
            twy = self.pos[:n, 1] * (1.0 - pull)
            mxw = twx * 0.5
            myw = twy * 0.5

        # ndc transforms (x spans +-hw scene units, y +-0.5)
        hx = self.pos[:n, 0] / hw
        hy = self.pos[:n, 1] * 2.0
        mx = mxw / hw
        my = myw * 2.0
        sx_ = twx / hw
        sy_ = twy * 2.0

        ar = w / float(h)
        halfw = np.maximum(TAIL_R * self.szvar[:n] * hero_sz, 0.005)

        # one comet-body instance per comet: a single teardrop quad
        # oriented along head->tail, with spine curvature from the
        # history midpoint. Elliptical head + continuous tail = no
        # seam by construction.
        dx = hx - sx_                 # ndc delta, head - tail
        dy = hy - sy_
        seg = np.hypot(dx * ar, dy) * 0.5        # half-length, ndc-y
        # NOTE: the vertex shader rotates in y-unit space (x scaled
        # by aspect), so the angle MUST use aspect-corrected x:
        # atan2(dy, dx*ar). Raw ndc dx misaligns every diagonal
        # streak on non-square windows.
        angle = np.arctan2(dy, dx * ar)          # +quad end = HEAD side
        # midpoint deviation from the straight chord = curvature.
        # Passed to the shader in WIDTH units: the spine is deflected
        # by a parabola anchored at the head (1.0) and tail tip (0.0)
        # and passing through the true history midpoint, so the tail
        # FOLLOWS THE PATH instead of pivoting like a rigid rod.
        chord_mx = (hx + sx_) * 0.5
        chord_my = (hy + sy_) * 0.5
        devx = (mx - chord_mx) * ar
        devy = my - chord_my
        dev = devx * (-(dy)) + devy * (dx * ar)  # cross-product arm
        # bend param: midpoint deflection as a FRACTION OF STREAK
        # HALF-LENGTH (scales with the tail, so long sweeping curves
        # read properly). Anchored: deflection is 0 at head and tail
        # tip, dev at the midpoint — exactly where the true path
        # midpoint sits. (Shader term is in corner units where 1.0 =
        # half-width, so bend = 2*dev/seg converts correctly.)
        bend = np.clip(2.0 * dev / np.maximum(seg, 1e-4), -2.5, 2.5)

        head_a = HEAD_ALPHA * (0.55 + 0.10 * beat + 0.08 * rms)
        # beat brightness: reduced peak boost and a floor so the
        # beam's core brightness never collapses between beats
        floor = 0.92
        hf = 0.6 * beat * 0.12
        rgbm = rgb[:n]
        hr = np.minimum(rgbm[:, 0] * (floor + hf) + 0.05 * beat, 1.0)
        hg = np.minimum(rgbm[:, 1] * (floor + hf) + 0.05 * beat, 1.0)
        hb = np.minimum(rgbm[:, 2] * (floor + hf) + 0.05 * beat, 1.0)

        inst = self._inst[:n]
        inst[:, 0] = (hx + sx_) * 0.5            # quad centre: the
        inst[:, 1] = (hy + sy_) * 0.5            # head↔tail MIDPOINT,
                                                 # so the quad spans
                                                 # exactly head→tail
        inst[:, 2] = np.maximum(seg, 1e-3)       # half-length
        inst[:, 3] = halfw
        inst[:, 4] = angle
        inst[:, 5] = bend
        inst[:, 6] = hr
        inst[:, 7] = hg
        inst[:, 8] = hb
        inst[:, 9] = head_a

        # ---- render into the glow buffer ----
        ctx = prog.ctx
        fbo = self._glow_fbo
        fbo.use()
        ctx.viewport = (0, 0, gw, gh)
        fbo.clear(0.0, 0.0, 0.0, 1.0)
        ctx.enable(moderngl.BLEND)
        ctx.blend_func = moderngl.ONE, moderngl.ONE
        self._inst_buf.write(self._inst[:n])
        self._spr_prog["u_inv_ar"].value = inv_ar
        self._spr_vao.render(moderngl.TRIANGLE_STRIP,
                             instances=n)
        ctx.disable(moderngl.BLEND)

        # ---- feed the composite ----
        self._glow_tex.use(GLOW_TEX_SLOT)
        self._set(prog, "u_glowTex", GLOW_TEX_SLOT)
        self._set(prog, "u_glow", glow)
        self._set(prog, "u_hueShift", self.hue)
        self._set(prog, "u_bgAmt", 1.0)

