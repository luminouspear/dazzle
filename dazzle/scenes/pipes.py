# -*- coding: utf-8 -*-
# dazzle/scenes/pipes.py
# 2: PIPE DREAMS  [BUILD 2026-12-08 16:45 — rasterized, joint spheres,
# gradient/bandmap recolor, R=RESPONSE, T=SHAPE (7 modes: 4 straight
# profiles + GENTLE/BENDY/WAVY bezier bends), centered projection,
# symmetric vignette] - classic 3D Pipes screensaver. RASTERIZED GEOMETRY
# edition (2026-12-08): every capsule is drawn as an instanced
# 12-sided cylinder with hemispherical caps — ONE instanced draw call
# for the whole scene, with hardware depth-testing replacing the
# previous per-pixel 480-segment raycast loop (that loop made this
# scene ~11.4 ms/frame, ~2x the pack; this path should land in it).
#
# CPU "walkers" crawl through the lattice in long axis-aligned runs,
# turning +/-90 degrees at cell crossings; every finished run stays as
# a tube. Camera flies through the lattice (GARDEN mode parks it and
# lets the pipes build into a big cube all around); a wide near-camera
# fade dissolves pipes long before they can reach or swallow the
# camera. W recolors via palette families (vivid/pastel/jewel/neon/
# chrome/inkwash).
#
# SILENCE RESILIENCE / AUDIO-STRUCTURE DECOUPLING: the camera, walkers
# and glow carry fixed minimum levels — structural speeds are constant
# regardless of audio, and the glow keeps a floor (GLOW_FLOOR). Music
# adds brightness/beat/radius-pulse on top; it never changes layout
# turnover or motion pace.
#
# RENDER ARCHITECTURE (mirrors laser_show's private-FBO integration):
#   The app renders each scene with ONE fullscreen pass into ping/pong
#   FBOs that have no depth attachment. We therefore draw the instanced
#   pipes into a PRIVATE depth-enabled FBO (geometry pass: lit pipe
#   surfaces, alpha = camera distance/100), then the composite shader
#   — the program the app actually binds — samples that texture and
#   applies the near-camera fade, distance fog, vignette and tone
#   knee. bind_uniforms() performs the instanced draw; the app calls
#   bind_uniforms immediately before dst.use() + its fullscreen blit,
#   so our FBO rebinding cannot disturb the app's pass.
#
# The previous analytic-raycast implementation is preserved verbatim
# at temp/pipes_raycaster_2026-12-08.py.

import math
import random
import traceback

import numpy as np
import moderngl
import pyglet
from pyglet.window import key as K

from .base import Scene, COMMON_GLSL, INTERACT_UNIFORMS

# ------------------------------------------------------------------
# NAMED CONSTANTS (world units = lattice cells)
# ------------------------------------------------------------------

POP_CAP = 600            # live segment population cap (enforced pre-
                         # spawn; segments are MORE than one capsule)
MAX_SEGS = 1600          # capsule pool uploaded as instance data
TUBE_BASE = 0.14         # base pipe radius
TUBE_VAR = 0.30          # per-walker radius variation
WALK_SPEED = 2.6         # walker speed, cells/sec (fixed)
TURN_CHANCE = 0.10       # lower = longer straight runs before a turn
WALKER_COUNTS = [72, 104, 140, 168, 120]  # per PIPES mode (5th = GARDEN)
WALKER_LIFE = (10.0, 22.0)       # shorter life = faster turnover
SPAWN_AHEAD = (8.0, 26.0)        # spawn distance ahead of camera
SPAWN_SPREAD = 6.0               # disc radius base at min distance
SPREAD_GROWTH = 0.85             # disc radius growth per cell of d
CULL_DIST = 68.0         # segments farther than this are culled
MIN_SEG_LEN = 0.03       # segments shorter than this skip the GPU
SEG_FLOOR = 320          # governor: spawn extra walkers below this
GOV_MAX_EXTRA = 64       # governor: max extra concurrent walkers
RETIRE_PRESSURE = 0.92   # fraction of POP_CAP that triggers recycling
RETIRE_DIST = 24.0       # beyond this, fog has fully erased a pipe

# GARDEN mode: camera parks; walkers build into a cube around it
GARDEN_HALF = 9.0        # cube half-size in cells (cube is 18 wide)
GARDEN_WALKERS = 40      # concurrent builders in GARDEN
GARDEN_DIST = 10.0       # parking distance from the old flight path

# lifecycle (CRAWL/SURGE)
HOLD_S = 7.0             # seconds a finished pipe stays before retiring
RETRACT_RATE = 3.0       # cells/sec the tail shrinks back at

# music reaction
SWELL_AMPL = 0.10
SWELL_OMEGA = 0.9
RADIUS_MUSIC = 0.40
RADIUS_BEAT = 0.32
RADIUS_PULSE_MAX = 1.35  # hard cap on music/beat radius pulse (x)
GLOW_FLOOR = 0.10        # minimum visible glow level per band (silence)

CAM_SPEED = 0.85         # camera forward speed, cells/sec (fixed)
CAM_FOV = 1.35           # focal convention shared with the raycaster

# near-camera fade + fog (composite pass). Fog is FIXED at the CLEAR
# level globally (the old R DEPTH option was removed — 2026-12-08).
FADE_START = 5.0
FADE_END = 2.2
FOG_FIXED = 0.4          # fog density, fixed at the old CLEAR level

GLOW_SCALAR = 1.6
FRESNEL_POWER = 3.0
DIFFUSE_KEY = 0.8
DIFFUSE_FILL = 0.25
BEAT_FLASH = 0.6
FLASH_NEAR = 0.18
BG_R, BG_G, BG_B = 0.012, 0.018, 0.035

# depth projection range for the private FBO
Z_NEAR = 0.25
Z_FAR = 200.0

# rasterized mesh tuning
CYL_SIDES = 12           # round-profile ring resolution per pipe
CAP_BANDS = 3            # rings per hemispherical cap
TEX_SLOT = 3             # keep clear of app-reserved texture units

PIPES_NAMES = ["SPARSE", "AIRY", "PACKED", "MAZE", "GARDEN"]
GROWTH_NAMES = ["DRAW", "CRAWL", "SURGE", "FULL"]
RESP_PRESETS = [0.4, 1.0, 2.0, 3.4]
RESP_NAMES = ["DIM", "NORMAL", "ELECTRIC", "OVERDRIVE"]

# T SHAPE: pipe cross-section profiles. All cheap — the profile only
# changes the unit ring vertices, not the draw path. Round uses
# CYL_SIDES; sided profiles (4/6/8) give square/hex/octagonal pipes
# with flat facets (derivative normals shade them for free).
SHAPES = [
    {"name": "ROUND",   "sides": 12, "bend": 0.0},
    {"name": "OCTAGON", "sides": 8,  "bend": 0.0},
    {"name": "HEX",     "sides": 6,  "bend": 0.0},
    {"name": "SQUARE",  "sides": 4,  "bend": 0.0},
    {"name": "GENTLE",  "sides": 12, "bend": 0.60},
    {"name": "BENDY",   "sides": 12, "bend": 1.40},
    {"name": "WAVY",    "sides": 12, "bend": 1.00, "wave": True},
]
SHAPE_NAMES = [s["name"] for s in SHAPES]

FEEL_SWAYS = [0.0, 0.4, 1.0, 1.8]
FEEL_NAMES = ["LOCKED", "STEADY", "FLOATING", "ROLLING", "WAYPOINT",
              "LEFT", "CENTER", "RIGHT"]
# composition bias (FEEL slots 5/6/7): offset the spawn-cloud centre
# along the camera's RIGHT vector so the pipe cluster sits left,
# centred or right ON SCREEN — deliberate composition, not accident.
BIAS_SIGNS = {5: -1.0, 6: 0.0, 7: +1.0}
BIAS_OFFSET_CELLS = 7.0
WAYPOINT_INTERVAL = 3.5
WAYPOINT_TURN = 1.3
WAYPOINT_YAW = 1.2
WAYPOINT_PITCH = 0.6

# ------------------------------------------------------------------
# PALETTE FAMILIES (W action)
# ------------------------------------------------------------------
PALETTE_FAMILIES = [
    {"name": "VIVID",   "weight": 3, "sat": (0.75, 0.95),
     "spread": (0.60, 1.00), "val": (0.95, 1.00)},
    {"name": "PASTEL",  "weight": 2, "sat": (0.30, 0.50),
     "spread": (0.45, 0.80), "val": (0.90, 1.00)},
    {"name": "JEWEL",   "weight": 2, "sat": (0.80, 0.95),
     "spread": (0.30, 0.55), "val": (0.75, 0.90)},
    {"name": "NEON",    "weight": 2, "sat": (0.95, 1.00),
     "spread": (0.25, 0.45), "val": (1.00, 1.00)},
    {"name": "CHROME",  "weight": 1, "mono": True},
    {"name": "INKWASH", "weight": 1, "mono": True, "invert": True},
]
MONO_TINT = 0.06

NBANDS = 5

OPTS = [
    {"name": "PIPES", "labels": PIPES_NAMES,
     "values": [0.0, 1.0, 2.0, 3.0, 4.0]},
    {"name": "RECOLOR", "labels": ["-"], "values": [0.0]},
    {"name": "GROWTH", "labels": GROWTH_NAMES,
     "values": [0.0, 1.0, 2.0, 3.0]},
    {"name": "RESPONSE", "labels": RESP_NAMES,
     "values": [0.0, 1.0, 2.0, 3.0]},
    {"name": "SHAPE", "labels": SHAPE_NAMES,
     "values": [float(i) for i in range(len(SHAPES))]},
    {"name": "FEEL", "labels": FEEL_NAMES,
     "values": [0.0, 1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0]},
]

ACTIONS = {K.W: "action_recolor"}

# ==================================================================
# GEOMETRY PASS (private FBO): instanced capsules, lit surfaces
# ==================================================================

# Vertex shader. IMPORTANT: the screen mapping replicates the
# raycaster's ray construction exactly, so pipes occupy the same
# screen positions the raycaster produced:
#   sc = vec2(v_uv.x * aspect * 2 - 1, v_uv.y * 2 - 1)
#   rd = normalize(sc.x * right + sc.y * up + CAM_FOV * fwd)
# => for a point with camera-space (xc, yc, zc):
#   ndc_x = CAM_FOV * xc / zc
#   ndc_y = CAM_FOV * yc / zc
# Depth: z_clip = ndc_z * zc with w = zc, where
#   ndc_z = (f+n)/(f-n) - 2*f*n/((f-n)*zc)
# so the interpolated depth = ndc_z lands in [-1,1] over [n,f].
_VERT_SRC = """
#version 330
in vec3  in_unit;        // unit-ring xy + axial param z (see mesh)
in vec3  in_a;           // capsule endpoint A (world)
in vec3  in_b;           // capsule endpoint B (world)
in float in_r;           // tube radius (music-pulsed, CPU-side)
in float in_band;        // band index at end A, 0..NBANDS-1
in float in_bandB;       // band index at end B (gradient support)
in vec3  in_m;           // bezier control point (== midpoint if straight)
uniform vec3  u_camPos;
uniform vec3  u_camRight;
uniform vec3  u_camUp;
uniform vec3  u_camFwd;
uniform float u_fovc;    // CAM_FOV
uniform float u_aspect;  // framebuffer w/h
uniform float u_znear;
uniform float u_zfar;
out vec3  v_world;
out float v_band;
out float v_bandB;
out float v_ax;          // axial position: -1 end A .. +1 end B
out float v_dist;
void main() {
    // STEP 1 (bendy pipes): geometry goes through the quadratic-
    // bezier formulation. Control point is derived as the chord
    // midpoint, which makes curve(t) == straight lerp(a,b,t) —
    // IDENTICAL geometry to the previous straight path, just
    // organized through the curve code that step 2 will bend.
    // Layout unchanged (9 floats); step 2 widens the stride when
    // real control points arrive.
    vec3 P0 = in_a;
    vec3 P2 = in_b;
    vec3 P1 = in_m;                        // real control point (step 2)

    vec3 chord = P2 - P0;
    float len = length(chord);
    // degenerate (joint sphere / zero-length chord): bezier and its
    // derivative collapse to a point; pin the tangent so the frame
    // does not degenerate to a zero-area triangle soup.
    vec3 tanv = (len < 1e-5) ? vec3(0.0, 1.0, 0.0) : chord / len;

    // orthonormal frame around the tangent
    vec3 t0 = (abs(tanv.y) < 0.99) ? vec3(0.0, 1.0, 0.0)
                                   : vec3(1.0, 0.0, 0.0);
    vec3 u = normalize(cross(tanv, t0));
    vec3 v = cross(tanv, u);

    // Capsule layout (same as before): shaft = cylinder between the
    // cap planes; caps = hemispheres bulging along the tangent.
    float cyl_half = max(len - 2.0 * in_r, 0.0) * 0.5;
    float tt = in_unit.z;
    vec3 radial = u * in_unit.x + v * in_unit.y;
    vec3 mid = P1;                          // bezier midpoint == chord mid
    vec3 local;
    if (abs(tt) <= 1.0) {
        local = radial * in_r + tanv * (tt * cyl_half);
    } else {
        float sgn = sign(tt);
        float phi = (abs(tt) - 1.0) * 1.5707963;   // 0..pi/2
        local = radial * (in_r * cos(phi))
              + tanv * (sgn * (cyl_half + in_r * sin(phi)));
    }
    vec3 world = mid + local;
    v_world = world;
    v_band = in_band;
    v_bandB = in_bandB;
    // normalized axial coordinate across the WHOLE capsule:
    // -1 at end A, +1 at end B (clamped; caps sit at the extremes)
    float half_len = max(len * 0.5, 1e-5);
    v_ax = clamp(dot(world - mid, tanv) / half_len, -1.0, 1.0);
    v_dist = distance(world, u_camPos);

    // project with the raycaster's exact screen mapping:
    //   sc.x = v_uv.x*aspect*2 - 1 = xc*CAM_FOV/zc
    //   sc.y = v_uv.y*2 - 1        = yc*CAM_FOV/zc
    // Inverting: ndc.x = sc.x/aspect = xc*CAM_FOV/(zc*aspect),
    // ndc.y = sc.y. With clip = ndc*w and w = zc:
    //   clip.x = xc*CAM_FOV/aspect
    //   clip.y = yc*CAM_FOV
    // (An earlier variant, (xc*F + zc)/aspect - zc, injected a
    // constant zc*(1/aspect - 1) NDC shift — a whole-scene offset
    // that pulled everything LEFT on wide windows.)
    vec3 rel = world - u_camPos;
    vec3 cc = vec3(dot(rel, u_camRight), dot(rel, u_camUp),
                   dot(rel, u_camFwd));
    float zc = max(cc.z, 1e-4);
    float fa = u_zfar + u_znear;
    float fb = u_zfar - u_znear;
    float ndc_z = fa / fb - 2.0 * u_zfar * u_znear / (fb * zc);
    gl_Position = vec4(cc.x * u_fovc / u_aspect,
                       cc.y * u_fovc,
                       ndc_z * zc,
                       zc);
}
"""

# Geometry fragment shader: lights the pipe surface, packs the camera
# distance into alpha (dist/100) for the composite pass.
_GEOM_FRAG = """
#version 330
uniform vec3  u_camPos;
uniform vec4  u_pal;
uniform float u_sat;
uniform float u_invert;
uniform float u_resp;
uniform float u_beat;
uniform float u_lv[5];
in  vec3  v_world;
in  float v_band;
in  float v_bandB;
in  float v_ax;
in  float v_dist;
out vec4 frag;
""" + COMMON_GLSL + """
#define FRESNEL_POWER %.2f
#define DIFFUSE_KEY   %.4f
#define DIFFUSE_FILL  %.4f
#define BEAT_FLASH    %.4f
#define FLASH_NEAR    %.4f
#define NBANDS        %d
#define GLOW_FLOOR    %.4f
#define GLOW_SCALAR   %.4f
#define MONO_TINT     %.4f
""" % (FRESNEL_POWER, DIFFUSE_KEY, DIFFUSE_FILL, BEAT_FLASH,
       FLASH_NEAR, NBANDS, GLOW_FLOOR, GLOW_SCALAR, MONO_TINT) + """

vec3 bandColor(float bn) {
    float hue = u_pal.x;
    float spread = u_pal.y;
    float val = u_pal.z;
    float mono = u_pal.w;
    vec3 cCol = hsv(hue + spread * bn / float(NBANDS - 1),
                    u_sat, val);
    float g = 1.0 - 0.72 * bn / float(NBANDS - 1);
    vec3 cMono = vec3(g * val) + MONO_TINT
               * hsv(MONO_TINT * 6.0 + hue, 1.0, 1.0);
    return mix(cCol, cMono, mono);
}

void main() {
    // screen-space derivative normal (flat-shaded facets melt away
    // at this ring count; cheapest correct normal available)
    vec3 nrm = normalize(cross(dFdx(v_world), dFdy(v_world)));
    // color along the pipe: band A at the start blending to band B
    // at the end (gradient rolls make bandB differ; solid rolls
    // pass bandB == band so this mix is a no-op)
    float gm = v_ax * 0.5 + 0.5;
    vec3 bcol = mix(bandColor(v_band), bandColor(v_bandB), gm);
    int bi = int(clamp(v_band, 0.0, float(NBANDS - 1)));
    float lv = max(u_lv[bi], GLOW_FLOOR);

    vec3 ldir = normalize(vec3(0.5, 0.8, -0.4));
    float dif = max(dot(nrm, ldir), 0.0);
    vec3 vd = normalize(u_camPos - v_world);
    float fre = pow(1.0 - max(dot(nrm, vd), 0.0), FRESNEL_POWER);
    vec3 col = bcol * (DIFFUSE_FILL + DIFFUSE_KEY * dif);
    col += bcol * lv * u_resp * GLOW_SCALAR;
    col += bcol * fre * (0.25 + lv * 0.8) * u_resp;
    col += bcol * pow(u_beat, 1.5) * BEAT_FLASH
         * exp(-v_dist * FLASH_NEAR);

    float lum = dot(col, vec3(0.299, 0.587, 0.114));
    col = mix(col, vec3(1.0 - lum) * bcol, u_invert);

    // alpha packs distance (dist/100) for the composite pass;
    // 0 alpha = never-written background pixel
    frag = vec4(col, clamp(v_dist * 0.01, 0.0, 0.999));
}
"""

# ==================================================================
# COMPOSITE PASS (the program the app binds): samples the geometry
# pass, applies the near-camera fade + distance fog from the packed
# distance, then the global look (vignette + tone knee). Same visual
# contract as the raycaster's FRAG_SRC.
# ==================================================================

FRAG_SRC = """
#version 330
""" + INTERACT_UNIFORMS + """
uniform sampler2D u_pipesTex;
uniform float u_fog;
in  vec2 v_uv;
out vec4 frag;
""" + COMMON_GLSL + """
#define FADE_START    %.4f
#define FADE_END      %.4f
#define FOG_BASE      %.4f
#define BG_R          %.4f
#define BG_G          %.4f
#define BG_B          %.4f
""" % (FADE_START, FADE_END, FOG_FIXED, BG_R, BG_G, BG_B) + """

void main() {
    vec4 raw = texture(u_pipesTex, v_uv);
    vec3 col = raw.rgb;
    float dist = raw.a * 100.0;

    if (raw.a > 0.001) {
        float nf = smoothstep(FADE_END, FADE_START, dist);
        col = mix(vec3(BG_R, BG_G, BG_B), col, nf);
        float fog = 1.0 - exp(-dist * FOG_BASE * u_fog);
        col = mix(col, vec3(BG_R, BG_G, BG_B), fog);
    } else {
        col = vec3(BG_R, BG_G, BG_B);
    }

    // Vignette on SYMMETRIC ndc coords, NOT sc: sc.x spans
    // [-1, 2*aspect-1] (it is a ray-direction coordinate), so a
    // sc-based vignette darkens the right side brutally on wide
    // windows — at aspect 3.26 it crossed zero at ~77% width and
    // blacked out everything beyond (observed 2026-12-08).
    vec2 nd = v_uv * 2.0 - 1.0;
    col *= 1.0 - 0.25 * dot(nd, nd) * 0.25;
    col = col / (1.0 + 0.35 * max(max(col.r, col.g), col.b));
    frag = vec4(clamp(col, vec3(0.0), vec3(0.90)), 1.0);
}
"""


def _axis_unit(i):
    """Unit vector for axis index 0/1/2."""
    v = [0.0, 0.0, 0.0]
    v[i] = 1.0
    return v


def _rand_perp(axis):
    """Random unit PERPENDICULAR of the given lattice axis (0/1/2):
    the bend direction for the bezier control point."""
    others = [i for i in range(3) if i != axis]
    d = [0.0, 0.0, 0.0]
    d[random.choice(others)] = 1.0 if random.random() < 0.5 else -1.0
    return d


def _rand_axis_dir(axis):
    """Random +/- unit vector along axis."""
    d = [0.0, 0.0, 0.0]
    d[axis] = 1.0 if random.random() < 0.5 else -1.0
    return d


class PipesScene(Scene):
    scene_id = "pipes"
    display_name = "Pipe Dreams"
    default_params = (1.0, 0.60, 0.5, 1.2)
    OPTS = OPTS
    ACTIONS = ACTIONS
    interactive = True
    FRAG_SRC = FRAG_SRC

    def __init__(self):
        super().__init__()
        self.palette = (random.random(), 0.8, 1.0, 0.0)
        self.sat = 0.9
        self.invert = 0.0
        self.family_name = "VIVID"
        self.gradient = False    # W rolls this: color shift along pipe
        self._last_now = None

        self.segs = []
        self.walkers = []
        self._last_feel = None
        self._last_q = None        # Q-mode tracking for GARDEN entry
        # camera state: forward-steered, waypoint-capable
        self.cam_pos = [0.0, 0.0, 0.0]
        self.yaw = 0.0
        self.pitch = 0.0
        self.wp_yaw = 0.0
        self.wp_pitch = 0.0
        self.wp_timer = 0.0
        # GARDEN state
        self.garden = False
        self.park_pos = [0.0, 0.0, 0.0]
        # GARDEN spawn-occupancy cache (rebuilt when dirty)
        self._occ = {}
        self._occ_dirty = True
        # interleaved per-instance pool (12 floats):
        # a(3) b(3) ctrl(3) radius(1) band(1) bandB(1)
        # ctrl = quadratic-bezier control point; == midpoint when
        # straight (bend amount 0)
        self._inst = np.zeros((MAX_SEGS, 12), dtype="f4")
        # GL objects (lazy)
        self._geo_prog = None
        self._mesh_sides = None
        self._vao = None
        self._unit_buf = None
        self._idx_buf = None
        self._n_idx = 0
        self._inst_buf = None
        self._fbo = None
        self._fbo_tex = None
        self._fbo_depth = None
        self._fbo_size = None
        self._last_uploaded = 0    # bench diagnostics (pool usage)

    # ---------- W action ----------
    def action_recolor(self, app):
        """Roll a fresh palette: weighted family pick (B&W lands
        occasionally, not constantly), plus a new base hue and spread."""
        total = sum(f.get("weight", 1) for f in PALETTE_FAMILIES)
        pick = random.uniform(0.0, total)
        acc = 0.0
        fam = PALETTE_FAMILIES[0]
        for f in PALETTE_FAMILIES:
            acc += f.get("weight", 1)
            if pick <= acc:
                fam = f
                break
        self.family_name = fam["name"]
        if fam.get("mono"):
            self.palette = (random.random(), 0.0, 1.0, 1.0)
            self.sat = 0.0
            self.invert = 1.0 if fam.get("invert") else 0.0
        else:
            lo, hi = fam["sat"]
            slo, shi = fam["spread"]
            vlo, vhi = fam["val"]
            self.palette = (
                random.random(),
                random.uniform(slo, shi),
                random.uniform(vlo, vhi),
                0.0)
            self.sat = random.uniform(lo, hi)
            self.invert = 0.0
        # COLOR STYLE roll: ~55% of palettes are GRADIENT (each pipe
        # blends band n at its start to band n+1 at its end — a slow
        # rainbow flow along every pipe); the rest keep the classic
        # band-mapped solid coloring.
        self.gradient = random.random() < 0.55

    def action_slot_label(self, slot):
        if slot == 1:
            style = "GRADIENT" if self.gradient else "BANDMAP"
            return "%s / %s" % (self.family_name, style)
        return "-"

    # ---------- camera helpers ----------
    def _fwd_from_angles(self):
        cy, sy = math.cos(self.yaw), math.sin(self.yaw)
        cp, sp = math.cos(self.pitch), math.sin(self.pitch)
        return [sy * cp, sp, cy * cp]

    # ---------- walkers ----------
    def _spawn_flight_walker(self):
        """Flight modes: new walker in a disc perpendicular to the
        view direction ahead of the camera."""
        fwd = self._fwd_from_angles()
        up = [0.0, 1.0, 0.0] if abs(fwd[1]) < 0.95 else [1.0, 0.0, 0.0]
        rx = fwd[1] * up[2] - fwd[2] * up[1]
        ry = fwd[2] * up[0] - fwd[0] * up[2]
        rz = fwd[0] * up[1] - fwd[1] * up[0]
        rl = math.sqrt(rx * rx + ry * ry + rz * rz) or 1.0
        rx, ry, rz = rx / rl, ry / rl, rz / rl
        ux = fwd[1] * rz - fwd[2] * ry
        uy = fwd[2] * rx - fwd[0] * rz
        uz = fwd[0] * ry - fwd[1] * rx

        d = random.uniform(*SPAWN_AHEAD)
        spread = SPAWN_SPREAD + d * SPREAD_GROWTH
        ang = random.uniform(0.0, 6.2831853)
        rad = spread * math.sqrt(random.random())
        ca, sa = math.cos(ang), math.sin(ang)

        # composition bias: shift the spawn cloud along the camera's
        # RIGHT vector (rx,ry,rz) so the on-screen cluster sits
        # LEFT/CENTER/RIGHT by choice (FEEL 5/6/7), not by accident.
        bias = BIAS_SIGNS.get(self._last_feel, 0.0) * BIAS_OFFSET_CELLS
        pos = []
        for i in range(3):
            off = ((rx * ca + ux * sa) if i == 0 else
                   (ry * ca + uy * sa) if i == 1 else
                   (rz * ca + uz * sa))
            p = (self.cam_pos[i] + fwd[i] * d + off * rad
                 + [rx, ry, rz][i] * bias)
            pos.append(float(round(p)))
        self._make_walker(pos)

    def _spawn_garden_walker(self):
        """GARDEN mode: new walker at a random lattice cell inside the
        build cube, AVOIDING cells already hosting an attached growing
        segment (nub-stacking prevention): up to 8 random tries, then
        accept whatever we got (better a duplicate than no walker)."""
        h = GARDEN_HALF
        pp = self.park_pos
        occ = self._occ
        pos = None
        for _ in range(8):
            cand = [round(pp[i] + random.uniform(-h, h))
                    for i in range(3)]
            key = (cand[0] - round(pp[0]), cand[1] - round(pp[1]),
                   cand[2] - round(pp[2]))
            if key not in occ:
                pos = cand
                break
        if pos is None:
            pos = [round(pp[i] + random.uniform(-h, h))
                   for i in range(3)]
        pos = [float(p) for p in pos]
        self._make_walker(pos)

    def _make_walker(self, pos):
        """Common walker creation at a lattice point: random axis,
        random +/- direction, own radius and band, fresh segment."""
        axis = random.randrange(3)
        seg = {
            "a": list(pos), "b_end": list(pos), "b_cur": list(pos),
            "band": random.randrange(NBANDS),
            "r0": TUBE_BASE * (1.0 - TUBE_VAR
                               + 2.0 * TUBE_VAR * random.random()),
            "state": "grow",
            "age": 0.0,
            "att": True,    # attached to a live walker (nub protection)
            "bdir": _rand_perp(axis),   # bend direction (perp of axis)
            "bph": random.uniform(0.0, 6.2831853),
        }
        self.segs.append(seg)
        self.walkers.append({
            "pos": list(pos), "axis": axis,
            "axis_dir": _rand_axis_dir(axis), "seg": seg,
            "life": random.uniform(*WALKER_LIFE),
            "dead": False,
        })

    def _advance_walker(self, w, move, do_full):
        """Move a walker `move` cells along its axis, turning +/-90
        degrees with TURN_CHANCE at each lattice-plane crossing. A
        turn finalizes the current segment and starts a perpendicular
        one from the elbow. `do_full` snaps finished heads instantly."""
        seg = w["seg"]
        guard = 0
        while move > 1e-6 and guard < 8 and not w["dead"]:
            guard += 1
            pos = w["pos"]
            adir = w["axis_dir"]
            axis = w["axis"]
            # distance to the next lattice plane along this axis
            if adir[axis] > 0.0:
                dplane = math.ceil(pos[axis] - 1e-6) - pos[axis]
            else:
                dplane = pos[axis] - math.floor(pos[axis] + 1e-6)
            if dplane <= 1e-6:
                dplane = 1.0
            step_len = min(move, dplane)
            for i in range(3):
                pos[i] += adir[i] * step_len
            seg["b_cur"] = list(pos)
            move -= step_len
            if step_len >= dplane - 1e-6:
                # crossing: lay the head down, maybe turn
                if do_full:
                    seg["b_end"] = list(pos)
                if random.random() < TURN_CHANCE:
                    seg["b_end"] = list(pos)
                    seg["state"] = "hold"
                    old_axis = axis
                    new_axis = random.choice(
                        [a for a in range(3) if a != old_axis])
                    new_seg = {
                        "a": list(pos), "b_end": list(pos),
                        "b_cur": list(pos),
                        "band": seg["band"],
                        "r0": seg["r0"], "state": "grow",
                        "age": 0.0,
                        "att": True,    # child keeps growing
                        "bdir": _rand_perp(new_axis),
                        "bph": random.uniform(0.0, 6.2831853),
                    }
                    self.segs.append(new_seg)
                    w["seg"] = new_seg
                    w["axis"] = new_axis
                    # keep the random +/- direction on turns
                    w["axis_dir"] = _rand_axis_dir(new_axis)
                    seg = new_seg
        if do_full and not w["dead"]:
            seg["b_end"] = list(seg["b_cur"])

    # ---------------- GL: unit capsule mesh ----------------
    def _build_unit_mesh(self, sides=CYL_SIDES):
        """Ring vertices (unit-circle xy, axial param z) + triangle
        indices for ONE capsule. The vertex shader interprets the
        axial param: |z| <= 1 cylinder wall, (1,2] / [-2,-1) cap
        domes. Rings: 5 along the shaft, CAP_BANDS per cap + poles.
        A sided profile (4/6/8) renders as square/hex/octagonal pipe;
        the derivative-based normals in the geometry shader give flat
        facet shading for free."""
        verts = []
        idx = []
        S = sides

        def ring(z):
            base = len(verts)
            for s in range(S):
                a = 2.0 * math.pi * s / S
                verts.append((math.cos(a), math.sin(a), z))
            return base

        def strip(b0, b1):
            for s in range(S):
                s2 = (s + 1) % S
                idx.extend([b0 + s, b0 + s2, b1 + s,
                            b0 + s2, b1 + s2, b1 + s])

        # shaft rings (axial param -1..1)
        prev = None
        for z in (-1.0, -0.5, 0.0, 0.5, 1.0):
            b = ring(z)
            if prev is not None:
                strip(prev, b)
            prev = b

        # caps: march the axial param from +/-1 toward +/-2, fan the
        # last ring into a pole vertex at +/-2
        for sign in (1.0, -1.0):
            prev = ring(sign * 1.0)
            for k in range(1, CAP_BANDS + 1):
                b = ring(sign * (1.0 + k / float(CAP_BANDS)))
                strip(prev, b)
                prev = b
            pole = len(verts)
            verts.append((0.0, 0.0, sign * 2.0))
            for s in range(S):
                s2 = (s + 1) % S
                idx.extend([prev + s, prev + s2, pole])

        return (np.asarray(verts, dtype="f4").reshape(-1, 3),
                np.asarray(idx, dtype="u4"))

    # ---------------- GL lazy init ----------------
    def _gl_init(self, ctx, w, h, sides=CYL_SIDES):
        try:
            self._gl_init_impl(ctx, w, h, sides)
        except Exception:
            # partial init is worse than none: reset every attribute
            # this method touches so the next frame retries wholesale,
            # and print the REAL exception (the render loop's catcher
            # would otherwise leave a half-built scene looping).
            traceback.print_exc()
            self._geo_prog = None
            self._vao = None
            self._unit_buf = None
            self._idx_buf = None
            self._inst_buf = None
            self._mesh_sides = None

    def _gl_init_impl(self, ctx, w, h, sides=CYL_SIDES):
        self._geo_prog = ctx.program(
            vertex_shader=_VERT_SRC, fragment_shader=_GEOM_FRAG)
        verts, idxs = self._build_unit_mesh(sides)
        self._unit_buf = ctx.buffer(verts.tobytes())
        self._idx_buf = ctx.buffer(idxs.tobytes())
        self._n_idx = len(idxs)
        self._inst_buf = ctx.buffer(self._inst.tobytes(), dynamic=True)
        # One /i divisor: the interleaved instance buffer is fully
        # per-instance (all attributes step once per capsule); the
        # unit-mesh buffer is per-vertex.
        self._vao = ctx.vertex_array(
            self._geo_prog,
            [(self._unit_buf, "3f", "in_unit"),
             (self._inst_buf, "3f 3f 3f 1f 1f 1f/i",
              "in_a", "in_b", "in_m", "in_r", "in_band", "in_bandB")],
            index_buffer=self._idx_buf)
        self._mesh_sides = sides
        self._resize_fbo(ctx, w, h)

    def _set_shape(self, ctx, shape_i):
        """Rebuild the unit mesh for the selected profile. Cheap:
        a few hundred vertices; happens only on a T change. Buffers
        are RECREATED, not written in place: GL buffers cannot grow,
        and initializing with a small profile (e.g. SQUARE, 648 B)
        then switching to ROUND (1896 B) would overflow the write."""
        sh = SHAPES[shape_i]
        self._bend_amt = sh.get("bend", 0.0)
        self._wave = sh.get("wave", False)
        sides = sh["sides"]
        if self._mesh_sides == sides:
            return
        verts, idxs = self._build_unit_mesh(sides)
        if self._vao is not None:
            self._vao.release()
        if self._unit_buf is not None:
            self._unit_buf.release()
        if self._idx_buf is not None:
            self._idx_buf.release()
        self._vao = None
        self._unit_buf = ctx.buffer(verts.tobytes())
        self._idx_buf = ctx.buffer(idxs.tobytes())
        self._n_idx = len(idxs)
        self._vao = ctx.vertex_array(
            self._geo_prog,
            [(self._unit_buf, "3f", "in_unit"),
             (self._inst_buf, "3f 3f 3f 1f 1f 1f/i",
              "in_a", "in_b", "in_m", "in_r", "in_band", "in_bandB")],
            index_buffer=self._idx_buf)
        self._mesh_sides = sides

    def _resize_fbo(self, ctx, w, h):
        if self._fbo is not None:
            self._fbo.release()
            self._fbo_tex.release()
            self._fbo_depth.release()
        self._fbo_tex = ctx.texture((w, h), 4)
        self._fbo_tex.filter = (moderngl.LINEAR, moderngl.LINEAR)
        self._fbo_depth = ctx.depth_texture((w, h))
        self._fbo = ctx.framebuffer(
            color_attachments=[self._fbo_tex],
            depth_attachment=self._fbo_depth)
        self._fbo_size = (w, h)

    # ---------------- GPU pool build ----------------
    def _fill_instances(self, ref, fwd):
        """Pack live segments into the interleaved instance pool with
        the same culls the raycaster used (behind-plane, degenerate
        stub, cull radius). Pool cap applies in list order — the
        lifecycle cap above already retires the farthest segments
        when over-subscribed, so the order is near-fair. Returns the
        instance count."""
        segs = self.segs
        inst = self._inst
        fx, fy, fz = fwd
        fade_m = FADE_START + 2.0
        c2 = CULL_DIST * CULL_DIST
        kept = 0
        for s in segs:
            if kept >= MAX_SEGS:
                break
            a = s["a"]
            b = s["b_cur"]
            ax = a[0] - ref[0]
            ay = a[1] - ref[1]
            az = a[2] - ref[2]
            bx = b[0] - ref[0]
            by = b[1] - ref[1]
            bz = b[2] - ref[2]
            da = ax * fx + ay * fy + az * fz
            db = bx * fx + by * fy + bz * fz
            r = s.get("r_draw", s["r0"])
            lim = r + fade_m
            if da < -lim and db < -lim:
                continue               # wholly behind the camera plane
            dx = bx - ax
            dy = by - ay
            dz = bz - az
            if dx * dx + dy * dy + dz * dz < MIN_SEG_LEN * MIN_SEG_LEN:
                continue               # degenerate stub
            mx = 0.5 * (ax + bx)
            my = 0.5 * (ay + by)
            mz = 0.5 * (az + bz)
            if mx * mx + my * my + mz * mz > c2:
                continue               # beyond the cull radius
            row = inst[kept]
            ax, ay, az = a
            bx, by, bz = b
            row[0] = ax; row[1] = ay; row[2] = az
            row[3] = bx; row[4] = by; row[5] = bz
            # bezier control point: chord midpoint pushed along the
            # segment's bend direction. Amplitude scales with length
            # (long pipes bow more) and eases in as the pipe grows.
            seg_len = math.sqrt((bx - ax) ** 2 + (by - ay) ** 2
                                + (bz - az) ** 2)
            amp = self._bend_amt * seg_len * 0.25
            if self._wave:
                # WAVY: bend amplitude breathes slowly per pipe
                amp *= 0.25 + 0.75 * (0.5 + 0.5 * math.sin(
                    self._now_t * 0.6 + s.get("bph", 0.0)))
            bd = s.get("bdir", (0.0, 0.0, 0.0))
            row[6] = 0.5 * (ax + bx) + bd[0] * amp
            row[7] = 0.5 * (ay + by) + bd[1] * amp
            row[8] = 0.5 * (az + bz) + bd[2] * amp
            row[9] = r
            row[10] = s["band"]
            row[11] = ((s["band"] + 1) % NBANDS
                       if self.gradient else s["band"])
            kept += 1
        if kept >= MAX_SEGS:
            return kept
        # ---- joint spheres ----
        # At each elbow the two cap domes intersect with a visible
        # notch; a sphere of the joined pipes' radius fills the
        # corner (the same trick the 2003 original used). A
        # degenerate capsule (a == b) is a perfect sphere in the
        # vertex shader, so a joint is just one extra instance.
        # Detect: round every segment endpoint to the lattice grid;
        # any point touched by >= 2 distinct segments is a joint.
        ends = {}
        for s in segs:
            a = s["a"]
            b = s["b_cur"]
            ka = (round(a[0]), round(a[1]), round(a[2]))
            kb = (round(b[0]), round(b[1]), round(b[2]))
            r = s.get("r_draw", s["r0"])
            e = ends.setdefault(ka, [0, 0.0, s["band"]])
            e[0] += 1
            e[1] += r
            e = ends.setdefault(kb, [0, 0.0, s["band"]])
            e[0] += 1
            e[1] += r
        for key, (cnt, rsum, band) in ends.items():
            if cnt < 2 or kept >= MAX_SEGS:
                continue    # free pipe end, not a joint
            row = inst[kept]
            jx = float(key[0]); jy = float(key[1]); jz = float(key[2])
            row[0] = jx; row[1] = jy; row[2] = jz
            row[3] = jx; row[4] = jy; row[5] = jz   # a==b -> sphere
            row[6] = jx; row[7] = jy; row[8] = jz   # ctrl = center
            row[9] = rsum / cnt                     # mean radius
            row[10] = band
            row[11] = ((band + 1) % NBANDS
                       if self.gradient else band)
            kept += 1
        return kept

    # ---------------- per-frame ----------------
    def bind_uniforms(self, prog, app, vals, data, now):
        super().bind_uniforms(prog, app, vals, data, now)

        q = int(round(app.mode_value(0))) % 5
        e = int(round(app.mode_value(2))) % 4
        # R (slot 3) = RESPONSE, T (slot 4) = SHAPE (the R DEPTH
        # option was removed 2026-12-08; fog is fixed at the CLEAR
        # level globally)
        resp_i = int(round(app.mode_value(3))) % len(RESP_PRESETS)
        shape_i = int(round(app.mode_value(4))) % len(SHAPES)
        y = int(round(app.mode_value(5))) % len(FEEL_NAMES)

        if self._last_now is None:
            self._last_now = now
        dt = min(now - self._last_now, 0.1)
        self._last_now = now
        bass = data["groups"][0]
        beat = data["beat"]
        resp = RESP_PRESETS[resp_i]

        # ---- GARDEN entry / exit ------------------------------------
        garden = (q == 4)
        if garden and not self.garden:
            # park the camera GARDEN_DIST ahead of where it was,
            # keep the current heading so the transition is smooth
            fwd0 = self._fwd_from_angles()
            self.park_pos = [self.cam_pos[i] + fwd0[i] * GARDEN_DIST
                             for i in range(3)]
            self.cam_pos = list(self.park_pos)
            self.garden = True
        elif not garden and self.garden:
            # leave the park: resume flight from here
            self.garden = False
        self._last_q = q

        # ---- camera steering ----------------------------------------
        if self.garden:
            # parked: camera holds position. Y FEEL still applies as a
            # gentle look-around sway around the fixed viewpoint.
            sw = FEEL_SWAYS[min(y, 3)] if y != 4 else 0.6
            self.yaw = 0.35 * sw * math.sin(now * 0.23)
            self.pitch = 0.35 * sw * math.cos(now * 0.17)
            # waypoint look targets also work while parked
            if y == 4:
                self.wp_timer -= dt
                if self.wp_timer <= 0.0:
                    self.wp_yaw = random.uniform(-WAYPOINT_YAW,
                                                 WAYPOINT_YAW)
                    self.wp_pitch = random.uniform(-WAYPOINT_PITCH,
                                                   WAYPOINT_PITCH)
                    self.wp_timer = WAYPOINT_INTERVAL \
                        * random.uniform(0.7, 1.3)
                dyaw = self.wp_yaw - self.yaw
                dpit = self.wp_pitch - self.pitch
                step = WAYPOINT_TURN * dt
                self.yaw += max(-step, min(step, dyaw))
                self.pitch += max(-step, min(step, dpit))
        elif y == 4:
            if self._last_feel != 4:
                self.wp_timer = 0.0
            self.wp_timer -= dt
            if self.wp_timer <= 0.0:
                self.wp_yaw = random.uniform(-WAYPOINT_YAW,
                                             WAYPOINT_YAW)
                self.wp_pitch = random.uniform(-WAYPOINT_PITCH,
                                               WAYPOINT_PITCH)
                self.wp_timer = WAYPOINT_INTERVAL \
                    * random.uniform(0.7, 1.3)
            dyaw = self.wp_yaw - self.yaw
            dpit = self.wp_pitch - self.pitch
            step = WAYPOINT_TURN * dt
            self.yaw += max(-step, min(step, dyaw))
            self.pitch += max(-step, min(step, dpit))
        else:
            # plain sway only — composition bias is now an explicit
            # FEEL option (LEFT/CENTER/RIGHT), so no compensating drift
            sw = FEEL_SWAYS[min(y, 3)]
            self.yaw = 0.35 * sw * math.sin(now * 0.23)
            self.pitch = 0.35 * sw * math.cos(now * 0.17)
        self._last_feel = y

        fwd = self._fwd_from_angles()
        if not self.garden:
            # STRUCTURAL SPEED DECOUPLED FROM AUDIO: camera pace never
            # scales with bass; audio drives glow/beat/pulse only.
            speed = CAM_SPEED
            self.cam_pos = [p + f * speed * dt
                            for p, f in zip(self.cam_pos, fwd)]

        # ---- radius pulse (capped) -----------------------------------
        breathe = 1.0 + SWELL_AMPL * 0.5 * math.sin(now * SWELL_OMEGA)
        pulse_base = (1.0 + RADIUS_BEAT * pow(beat, 1.5) * resp)
        for seg in self.segs:
            band = seg["band"]
            lv = vals[band] * app.channel_amounts[band]
            # radius pulse is CAPPED: on a loud beat with OVERDRIVE the
            # pulse used to reach ~2.6x, inflating pipes until the
            # camera sat inside them. Cap keeps pulse modest.
            pulse = min(pulse_base * (1.0 + RADIUS_MUSIC * lv * resp),
                        RADIUS_PULSE_MAX)
            seg["r_draw"] = seg["r0"] * breathe * pulse

        if e == 1:
            hold_limit = HOLD_S
        elif e == 2:
            hold_limit = HOLD_S * (0.5 + 1.6 * bass)
        else:
            hold_limit = None

        # ---- walker population matches the mode ---------------------
        target_n = (GARDEN_WALKERS if self.garden
                    else WALKER_COUNTS[q])
        # ---- POPULATION GOVERNOR ----
        # Segments retire faster than walkers replace them in some
        # flight regimes; when the live count drops below the floor,
        # spawn extra walkers until it recovers. Flight modes only —
        # GARDEN's cube is a closed economy.
        if len(self.segs) >= POP_CAP:
            target_n = 0            # at ceiling: mint NO new walkers ...
        elif len(self.segs) < SEG_FLOOR and not self.garden:
            seg_floor = max(SEG_FLOOR, int(3.2 * target_n))
            deficit = seg_floor - len(self.segs)
            target_n += min(GOV_MAX_EXTRA, deficit * 2)
            if len(self.segs) + target_n > POP_CAP:
                target_n = max(0, POP_CAP - len(self.segs))
        spawn = (self._spawn_garden_walker if self.garden
                 else self._spawn_flight_walker)
        # occupancy grid for GARDEN spawn retries (built lazily)
        if self.garden and self._occ_dirty:
            h = GARDEN_HALF
            pp = self.park_pos
            occ = {}
            for s in self.segs:
                if s["state"] != "grow" or not s.get("att"):
                    continue
                a = s["a"]
                key = (round(a[0] - pp[0]), round(a[1] - pp[1]),
                       round(a[2] - pp[2]))
                if abs(key[0]) <= h and abs(key[1]) <= h \
                        and abs(key[2]) <= h:
                    occ[key] = True
            self._occ = occ
            self._occ_dirty = False
        # SPAWN THROTTLE, NOT WALKER MASSACRE: a population at the
        # ceiling must not pop LIVE walkers (that wiped every growing
        # pipe the moment POP_CAP was hit — the "~30 s in, everything
        # stops, then a field of nubs" bug). Existing walkers are
        # sacred; we simply mint no NEW ones until the recyclers
        # (below) free budget behind the camera.
        spare = 0
        if len(self.walkers) > target_n and len(self.segs) >= POP_CAP:
            spare = len(self.walkers) - target_n
        while len(self.walkers) < target_n - spare:
            spawn()

        # ---- walkers move and lay pipe -------------------------------
        do_full = (e == 3)
        for w in self.walkers:
            w["life"] -= dt
            if w["life"] <= 0.0:
                w["dead"] = True
                if w["seg"]["state"] == "grow":
                    w["seg"]["state"] = "hold"
                    w["seg"]["att"] = False
                continue
            move = WALK_SPEED * dt
            self._advance_walker(w, move, do_full)
        # respawn retired walkers AFTER the loop (no mutation mid-iter)
        for w in self.walkers:
            if w["dead"]:
                spawn()
        if any(w["dead"] for w in self.walkers):
            self.walkers = [w for w in self.walkers if not w["dead"]]
        # NEVER pop LIVE walkers when the population is at/over cap or
        # over-recruited: trimming used to finalize every growing
        # segment into a 2-second nub that the nub-prune then deleted,
        # leaving a screen of tiny stubs (screenshot 0013). Live
        # walkers finish their runs; budget comes from the recycler.
        over_recruit = len(self.walkers) > target_n and \
            len(self.segs) >= POP_CAP
        if not over_recruit:
            while len(self.walkers) > target_n:
                w = self.walkers.pop()
                if w["seg"]["state"] == "grow":
                    w["seg"]["state"] = "hold"
                    w["seg"]["att"] = False

        # ---- lifecycle for non-growing segments ----------------------
        live = []
        for seg in self.segs:
            st = seg["state"]
            if st == "grow":
                live.append(seg)
                continue
            if st == "hold":
                # age always ticks for held segments (nub-prune needs
                # it even in DRAW mode where hold_limit is None)
                seg["age"] += dt
                # NUB PRUNE: a held segment that never grew beyond a
                # nub (shorter than 3x the GPU-skip threshold) within
                # its first 2 s is an invisible dot — drop it.
                if seg.get("att") is False and seg["age"] > 2.0:
                    ax = seg["a"]
                    bx = seg["b_cur"]
                    if ((bx[0] - ax[0]) ** 2 + (bx[1] - ax[1]) ** 2
                            + (bx[2] - ax[2]) ** 2
                            < (MIN_SEG_LEN * 3.0) ** 2):
                        continue            # drop the nub
                if hold_limit is not None and seg["age"] > hold_limit:
                    seg["state"] = "retract"
                live.append(seg)
                continue
            a = seg["a"]
            bc = seg["b_cur"]
            vec = [bc[i] - a[i] for i in range(3)]
            length = math.sqrt(sum(v * v for v in vec))
            shrink = RETRACT_RATE * dt
            if length <= max(shrink, MIN_SEG_LEN):
                continue                    # fully retracted: drop
            k = (length - shrink) / length
            seg["b_cur"] = [a[i] + vec[i] * k for i in range(3)]
            live.append(seg)
        self.segs = live
        self._occ_dirty = True   # occupancy cache stale after churn

        # ---- containment / distance cull ------------------------------
        if self.garden:
            h = GARDEN_HALF + 2.0
            pp = self.park_pos
            self.segs = [s for s in self.segs
                         if all(abs(s["b_cur"][i] - pp[i]) <= h
                                for i in range(3))]
        else:
            cs = self.cam_pos
            c2 = CULL_DIST * CULL_DIST
            kept = []
            for seg in self.segs:
                mx = (seg["a"][0] + seg["b_cur"][0]) * 0.5 - cs[0]
                my = (seg["a"][1] + seg["b_cur"][1]) * 0.5 - cs[1]
                mz = (seg["a"][2] + seg["b_cur"][2]) * 0.5 - cs[2]
                if mx * mx + my * my + mz * mz <= c2:
                    kept.append(seg)
            self.segs = kept

        # PRESSURE RECYCLER: when population nears the cap, budgets
        # for new on-screen growth must come from pipes the viewer
        # can no longer see. Under RETIRE_PRESSURE we flip the
        # farthest HELD segments (past RETIRE_DIST, where fog has
        # already blended them fully into the background) to
        # retracting; DRAW mode included — persistence is preserved
        # only where the eye can reach.
        ref = self.park_pos if self.garden else self.cam_pos
        if len(self.segs) >= POP_CAP * RETIRE_PRESSURE:
            need = len(self.segs) - int(POP_CAP * RETIRE_PRESSURE) + 8
            far = []
            r2 = RETIRE_DIST * RETIRE_DIST
            for seg in self.segs:
                if seg["state"] != "hold":
                    continue
                mx = (seg["a"][0] + seg["b_cur"][0]) * 0.5 - ref[0]
                my = (seg["a"][1] + seg["b_cur"][1]) * 0.5 - ref[1]
                mz = (seg["a"][2] + seg["b_cur"][2]) * 0.5 - ref[2]
                d2 = mx * mx + my * my + mz * mz
                if d2 >= r2:
                    far.append((d2, seg))
            far.sort(key=lambda x: -x[0])
            for _, seg in far[:need]:
                seg["state"] = "retract"

        # hard POPULATION cap: when retraction lags behind spawning
        # (dense configs), the soft "retire + retract" approach lets
        # held/retracting segments pile up past the cap. Enforce a
        # HARD cut: instantly drop the farthest segments beyond POP_CAP.
        # Anything farther than CULL_DIST is invisible (fog/fade), so
        # popping is imperceptible.
        if len(self.segs) > POP_CAP:
            ref = self.park_pos if self.garden else self.cam_pos
            ranked = []
            for seg in self.segs:
                mx = (seg["a"][0] + seg["b_cur"][0]) * 0.5 - ref[0]
                my = (seg["a"][1] + seg["b_cur"][1]) * 0.5 - ref[1]
                mz = (seg["a"][2] + seg["b_cur"][2]) * 0.5 - ref[2]
                ranked.append((mx * mx + my * my + mz * mz, seg))
            ranked.sort(key=lambda x: -x[0])
            drop = [seg for _, seg in ranked[:len(self.segs) - POP_CAP]]
            dropset = {id(s) for s in drop}
            self.segs = [s for s in self.segs if id(s) not in dropset]
            for seg in drop:
                seg.pop("_walker", None)

        # ================= RASTERIZED RENDER ==========================
        ctx = prog.ctx
        w, h = app.win.get_framebuffer_size()
        self._bend_amt = SHAPES[shape_i].get("bend", 0.0)
        if (self._geo_prog is None or self._vao is None
                or self._mesh_sides is None):
            # gate on the FULL object set: a partially-failed init
            # (exception mid-_gl_init) must retry wholesale, not skip
            # to _set_shape which would release a VAO that is None.
            self._gl_init(ctx, w, h,
                          sides=SHAPES[shape_i]["sides"])
        else:
            if self._fbo_size != (w, h):
                self._resize_fbo(ctx, w, h)
            self._set_shape(ctx, shape_i)

        ref = self.park_pos if self.garden else self.cam_pos
        self._now_t = now
        n = self._fill_instances(ref, fwd)
        self._last_uploaded = n   # bench diagnostics: pool usage

        # camera basis — must match the raycaster's frame exactly:
        # right = normalize(cross(fwd, worldUp)), up = cross(right, fwd)
        cfwd = fwd
        up0 = [0.0, 1.0, 0.0] if abs(cfwd[1]) < 0.95 else [1.0, 0.0, 0.0]
        rx = cfwd[1] * up0[2] - cfwd[2] * up0[1]
        ry = cfwd[2] * up0[0] - cfwd[0] * up0[2]
        rz = cfwd[0] * up0[1] - cfwd[1] * up0[0]
        rl = math.sqrt(rx * rx + ry * ry + rz * rz) or 1.0
        right = [rx / rl, ry / rl, rz / rl]
        ux = right[1] * cfwd[2] - right[2] * cfwd[1]
        uy = right[2] * cfwd[0] - right[0] * cfwd[2]
        uz = right[0] * cfwd[1] - right[1] * cfwd[0]

        gp = self._geo_prog
        gp["u_camPos"].value = tuple(self.cam_pos)
        gp["u_camRight"].value = tuple(right)
        gp["u_camUp"].value = (ux, uy, uz)
        gp["u_camFwd"].value = tuple(cfwd)
        gp["u_fovc"].value = CAM_FOV
        gp["u_aspect"].value = float(w) / float(h)
        gp["u_znear"].value = Z_NEAR
        gp["u_zfar"].value = Z_FAR
        gp["u_pal"].value = tuple(self.palette)
        gp["u_sat"].value = self.sat
        gp["u_invert"].value = self.invert
        gp["u_resp"].value = resp
        gp["u_beat"].value = beat
        gp["u_lv"].value = tuple(float(vals[i])
                                 * float(app.channel_amounts[i])
                                 for i in range(NBANDS))

        if n:
            self._inst_buf.write(self._inst[:n].tobytes())

        # ---- geometry pass into the private depth-enabled FBO ----
        self._fbo.viewport = (0, 0, w, h)
        self._fbo.use()
        self._fbo.clear(0.0, 0.0, 0.0, 0.0, depth=1.0)
        # BLEND must be OFF: alpha carries the packed distance, and a
        # stray blend mode from another scene would smear it over the
        # cleared background (alpha ~0.05-0.2 = nearly invisible).
        ctx.disable(moderngl.BLEND)
        ctx.enable(moderngl.DEPTH_TEST)
        if n:
            self._vao.render(moderngl.TRIANGLES, instances=n)
        ctx.disable(moderngl.DEPTH_TEST)

        # ---- hand the geometry texture to the app's composite pass --
        # (the app binds dst and draws the fullscreen quad right after
        # bind_uniforms returns; FRAG_SRC samples u_pipesTex there)
        self._fbo_tex.use(TEX_SLOT)
        self._set(prog, "u_pipesTex", TEX_SLOT)
        self._set(prog, "u_fog", FOG_FIXED)
