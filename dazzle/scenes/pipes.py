# -*- coding: utf-8 -*-
# dazzle/scenes/pipes.py
# 2: PIPE DREAMS - classic 3D Pipes screensaver. CPU "walkers" crawl
# through the lattice in long axis-aligned runs, turning +/-90 degrees
# at cell crossings; every finished run stays as a tube. The shader
# intersects rays against up to MAX_SEGS capsules ANALYTICALLY (exact
# ray-capsule, iq-style) - no raymarching, crisp silhouettes, cheap.
# Camera flies through the lattice (GARDEN mode parks it and lets the
# pipes build into a big cube all around); a wide near-camera fade
# dissolves pipes long before they can reach or swallow the camera.
# W recolors via palette families (vivid/pastel/jewel/neon/chrome/
# inkwash).
#
# SILENCE RESILIENCE / AUDIO-STRUCTURE DECOUPLING: the camera, walkers
# and glow carry fixed minimum levels — structural speeds are constant
# regardless of audio, and the glow keeps a floor (GLOW_FLOOR). Music
# adds brightness/beat/radius-pulse on top; it never changes layout
# turnover or motion pace, so the scene looks the same scale whether
# audio is playing or silent.
#
# CONTROLS:
#   Q PIPES     - SPARSE / AIRY / PACKED / MAZE / GARDEN
#                 (first four = flying densities; GARDEN = camera
#                 parks, pipes build into a cube around it)
#   W RECOLOR   - action: roll a new palette family
#   E GROWTH    - DRAW / CRAWL / SURGE / FULL
#   R DEPTH     - CLEAR / HAZE / MISTY / FATHOM (fog density)
#   T RESPONSE  - DIM / NORMAL / ELECTRIC / OVERDRIVE
#   Y FEEL      - LOCKED / STEADY / FLOATING / ROLLING / WAYPOINT
import math
import random

import numpy as np
import pyglet
from pyglet.window import key as K

from .base import Scene, COMMON_GLSL, INTERACT_UNIFORMS

# ------------------------------------------------------------------
# NAMED CONSTANTS (world units = lattice cells)
# ------------------------------------------------------------------

MAX_SEGS = 256           # capsule pool uploaded to the shader
TUBE_BASE = 0.14         # base pipe radius
TUBE_VAR = 0.30          # per-walker radius variation
WALK_SPEED = 2.6         # walker speed, cells/sec (fixed; audio no
                         # longer scales structural speed)
TURN_CHANCE = 0.10       # lower = longer straight runs before a turn
WALKER_COUNTS = [32, 48, 64, 72, 64]  # per PIPES mode (5th = GARDEN)
WALKER_LIFE = (10.0, 22.0)       # shorter life = faster turnover
SPAWN_AHEAD = (8.0, 22.0)        # spawn distance ahead of camera
SPAWN_SPREAD = 6.0               # disc radius base at min distance
SPREAD_GROWTH = 0.85             # disc radius growth per cell of d
CULL_DIST = 44.0         # segments farther than this are culled
MIN_SEG_LEN = 0.03       # segments shorter than this skip the GPU
SEG_FLOOR = 120          # governor: spawn extra walkers below this
GOV_MAX_EXTRA = 24       # governor: max extra concurrent walkers

# GARDEN mode: camera parks; walkers build into a cube around it
GARDEN_HALF = 9.0        # cube half-size in cells (cube is 18 wide)
GARDEN_WATCH = 5.5       # camera sits this far from the cube centre
                         # (inside the cube: pipes surround the view)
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
WALK_BASS = 0.6
GLOW_FLOOR = 0.10        # minimum visible glow level per band (silence)

CAM_SPEED = 0.85         # camera forward speed, cells/sec (fixed)

CAM_FOV = 1.35

# near-camera fade
FADE_START = 5.0
FADE_END = 2.2

FOG_BASE = 0.055
GLOW_SCALAR = 1.6
FRESNEL_POWER = 3.0
DIFFUSE_KEY = 0.8
DIFFUSE_FILL = 0.25
BEAT_FLASH = 0.6
FLASH_NEAR = 0.18
BG_R, BG_G, BG_B = 0.012, 0.018, 0.035

PIPES_NAMES = ["SPARSE", "AIRY", "PACKED", "MAZE", "GARDEN"]

GROWTH_NAMES = ["DRAW", "CRAWL", "SURGE", "FULL"]

DEPTH_FOGS = [0.4, 1.0, 1.7, 2.6]
DEPTH_NAMES = ["CLEAR", "HAZE", "MISTY", "FATHOM"]

RESP_PRESETS = [0.4, 1.0, 2.0, 3.4]
RESP_NAMES = ["DIM", "NORMAL", "ELECTRIC", "OVERDRIVE"]

FEEL_SWAYS = [0.0, 0.4, 1.0, 1.8]
FEEL_NAMES = ["LOCKED", "STEADY", "FLOATING", "ROLLING", "WAYPOINT",
              "LEFT", "CENTER", "RIGHT"]
# composition bias (FEEL slots 5/6/7): offset the spawn-cloud centre
# along the camera's RIGHT vector so the pipe cluster sits left,
# centred or right ON SCREEN — deliberate composition, not accident.
BIAS_SIGNS = {5: -1.0, 6: 0.0, 7: +1.0}
BIAS_OFFSET_CELLS = 7.0   # lateral world offset of the spawn cloud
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
MONO_ACCENT_HUE = 0.0
MONO_TINT = 0.06

NBANDS = 5

_GLSL_DEFS = """
#define MAX_SEGS      %d
#define CAM_FOV       %.4f
#define FOG_BASE      %.4f
#define GLOW_SCALAR   %.4f
#define FRESNEL_POWER %.2f
#define DIFFUSE_KEY   %.4f
#define DIFFUSE_FILL  %.4f
#define BEAT_FLASH    %.4f
#define FLASH_NEAR    %.4f
#define BG_R          %.4f
#define BG_G          %.4f
#define BG_B          %.4f
#define FADE_START    %.4f
#define FADE_END      %.4f
#define MONO_TINT     %.4f
#define NBANDS        %d
#define GLOW_FLOOR    %.4f
""" % (MAX_SEGS, CAM_FOV, FOG_BASE, GLOW_SCALAR, FRESNEL_POWER,
       DIFFUSE_KEY, DIFFUSE_FILL, BEAT_FLASH, FLASH_NEAR,
       BG_R, BG_G, BG_B, FADE_START, FADE_END, MONO_TINT, NBANDS,
       GLOW_FLOOR)

OPTS = [
    {"name": "PIPES", "labels": PIPES_NAMES,
     "values": [0.0, 1.0, 2.0, 3.0, 4.0]},
    {"name": "RECOLOR", "labels": ["-"], "values": [0.0]},
    {"name": "GROWTH", "labels": GROWTH_NAMES,
     "values": [0.0, 1.0, 2.0, 3.0]},
    {"name": "DEPTH", "labels": DEPTH_NAMES,
     "values": [0.0, 1.0, 2.0, 3.0]},
    {"name": "RESPONSE", "labels": RESP_NAMES,
     "values": [0.0, 1.0, 2.0, 3.0]},
    {"name": "FEEL", "labels": FEEL_NAMES,
     "values": [0.0, 1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0]},
]

ACTIONS = {K.W: "action_recolor"}

FRAG_SRC = """
#version 330
""" + INTERACT_UNIFORMS + """
uniform vec3  u_camPos;
uniform vec3  u_fwd;
uniform float u_build;   // growth mode: 0 DRAW 1 CRAWL 2 SURGE 3 FULL
uniform float u_fog;
uniform float u_resp;
uniform float u_rollamt;
uniform vec4  u_pal;
uniform float u_sat;
uniform float u_invert;
uniform vec4  u_sa[""" + str(MAX_SEGS) + """]; // xyz = end A, w = radius
uniform vec4  u_sb[""" + str(MAX_SEGS) + """]; // xyz = end B, w = band
uniform int   u_sn;
in  vec2 v_uv;
out vec4 frag;
""" + COMMON_GLSL + _GLSL_DEFS + """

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

// exact ray-capsule hit distance or -1.0
float iCapsule(vec3 ro, vec3 rd, vec3 pa, vec3 pb, float ra) {
    vec3 ba = pb - pa;
    vec3 oa = ro - pa;
    float baba = dot(ba, ba);
    float bard = dot(ba, rd);
    float baoa = dot(ba, oa);
    float rdoa = dot(rd, oa);
    float oaoa = dot(oa, oa);
    float a = baba - bard * bard;
    float b = baba * rdoa - baoa * bard;
    float c = baba * oaoa - baoa * baoa - ra * ra * baba;
    float h = b * b - a * c;
    if (h >= 0.0) {
        float t = (-b - sqrt(h)) / max(a, 1e-8);
        float y = baoa + t * bard;
        if (y > 0.0 && y < baba) return t;
        vec3 oc = (y <= 0.0) ? oa : ro - pb;
        b = dot(rd, oc);
        c = dot(oc, oc) - ra * ra;
        h = b * b - c;
        if (h > 0.0) return -b - sqrt(h);
    }
    return -1.0;
}

vec3 capsuleNormal(vec3 ro, vec3 rd, float t, vec3 pa, vec3 pb) {
    vec3 p = ro + rd * t;
    vec3 ba = pb - pa;
    float baba = dot(ba, ba);
    float y = clamp(dot(p - pa, ba) / max(baba, 1e-8), 0.0, 1.0);
    vec3 axisP = pa + ba * y;
    return normalize(p - axisP);
}

void main() {
    float t = u_time;

    vec3 ro = u_camPos;
    vec3 ww = normalize(u_fwd);
    vec3 uu = normalize(cross(ww, vec3(0.0, 1.0, 0.0)));
    vec3 vv = cross(uu, ww);
    float roll = u_rollamt * 0.25 * sin(t * 0.07);
    float cr = cos(roll);
    float sr = sin(roll);
    vec2 sc = vec2(v_uv.x * u_res.x / u_res.y * 2.0 - 1.0,
                   v_uv.y * 2.0 - 1.0);
    vec2 rc = vec2(sc.x * cr - sc.y * sr,
                   sc.x * sr + sc.y * cr);
    vec3 rd = normalize(rc.x * uu + rc.y * vv + CAM_FOV * ww);

    float bestT = 1e9;
    float bestBand = 0.0;
    int bestI = -1;
    for (int i = 0; i < MAX_SEGS; i++) {
        if (i >= u_sn) break;
        float tc = iCapsule(ro, rd, u_sa[i].xyz, u_sb[i].xyz,
                            u_sa[i].w);
        // NEAREST HIT ALWAYS: hits closer than FADE_END used to be
        // rejected outright, which let a close pipe (e.g. one swollen
        // around the camera) blank the ENTIRE screen to background —
        // every ray rejected, bestI = -1, black. Now the nearest hit
        // is always taken; the near-camera fade below handles
        // closeness gracefully instead.
        if (tc > 0.0 && tc < bestT) {
            bestT = tc;
            bestI = i;
            bestBand = u_sb[i].w;
        }
    }

    vec3 col = vec3(BG_R, BG_G, BG_B);
    float hitDist = MAX_SEGS * 2.0;

    if (bestI >= 0) {
        hitDist = bestT;
        float band = bestBand;
        vec3 bcol = bandColor(band / float(NBANDS - 1));
        // glow level: the band's audio level but never below
        // GLOW_FLOOR — in silence the pipes still glow gently and
        // the fresnel sheen keeps them readable.
        float lv = max(u_ch[int(band)] * u_amt[int(band)],
                       GLOW_FLOOR);

        vec3 nrm = capsuleNormal(ro, rd, bestT,
                                 u_sa[bestI].xyz, u_sb[bestI].xyz);
        vec3 ldir = normalize(vec3(0.5, 0.8, -0.4));
        float dif = max(dot(nrm, ldir), 0.0);
        float fre = pow(1.0 - max(dot(nrm, -rd), 0.0),
                        FRESNEL_POWER);
        col = bcol * (DIFFUSE_FILL + DIFFUSE_KEY * dif);
        col += bcol * lv * u_resp * GLOW_SCALAR;
        col += bcol * fre * (0.25 + lv * 0.8) * u_resp;
        col += bcol * pow(u_beat, 1.5) * BEAT_FLASH
             * exp(-bestT * FLASH_NEAR);

        float lum = dot(col, vec3(0.299, 0.587, 0.114));
        col = mix(col, vec3(1.0 - lum) * bcol, u_invert);

        float nf = smoothstep(FADE_END, FADE_START, bestT);
        col = mix(vec3(BG_R, BG_G, BG_B), col, nf);
    }

    float fog = 1.0 - exp(-hitDist * FOG_BASE * u_fog);
    col = mix(col, vec3(BG_R, BG_G, BG_B), fog);

    col *= 1.0 - 0.25 * dot(sc, sc) * 0.25;
    col = col / (1.0 + 0.35 * max(max(col.r, col.g), col.b));
    frag = vec4(clamp(col, vec3(0.0), vec3(0.90)), 1.0);
}
"""


def _axis_unit(i):
    """Unit vector for axis index 0/1/2."""
    v = [0.0, 0.0, 0.0]
    v[i] = 1.0
    return v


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
        self._primed = False
        # preallocated GPU capsule pools — no per-frame allocations
        self._sa = np.zeros((MAX_SEGS, 4), dtype="f4")
        self._sb = np.zeros((MAX_SEGS, 4), dtype="f4")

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

    def action_slot_label(self, slot):
        if slot == 1:
            return "RECOLOR: %s" % self.family_name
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
        """GARDEN mode: new walker at a random lattice cell anywhere
        inside the build cube around the parked camera."""
        h = GARDEN_HALF
        pos = [float(round(self.park_pos[i]
                           + random.uniform(-h, h)))
               for i in range(3)]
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
                    }
                    self.segs.append(new_seg)
                    w["seg"] = new_seg
                    w["axis"] = new_axis
                    # keep the random +/- direction on turns
                    w["axis_dir"] = _rand_axis_dir(new_axis)
                    seg = new_seg
        if do_full and not w["dead"]:
            seg["b_end"] = list(seg["b_cur"])

    # ---------- frame ----------
    def bind_uniforms(self, prog, app, vals, data, now):
        super().bind_uniforms(prog, app, vals, data, now)

        q = int(round(app.mode_value(0))) % 5
        e = int(round(app.mode_value(2))) % 4
        r = int(round(app.mode_value(3))) % 4
        tresp = int(round(app.mode_value(4))) % 4
        y = int(round(app.mode_value(5))) % len(FEEL_NAMES)

        if self._last_now is None:
            self._last_now = now
        dt = min(now - self._last_now, 0.1)
        self._last_now = now
        bass = data["groups"][0]
        beat = data["beat"]
        resp = RESP_PRESETS[tresp]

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
            # STRUCTURAL SPEED DECOUPLED FROM AUDIO: camera pace used
            # to scale with bass (up to 1.5x), which drained the pipe
            # pool faster into the cull radius whenever music played
            # and made the scene visibly shrink when audio kicked in.
            # Audio now only drives glow/beat/pulse, never speed.
            speed = CAM_SPEED
            self.cam_pos = [p + f * speed * dt
                            for p, f in zip(self.cam_pos, fwd)]

        # ---- growth / lifecycle bookkeeping -------------------------
        breathe = 1.0 + SWELL_AMPL * 0.5 * math.sin(now * SWELL_OMEGA)
        pulse_base = (1.0 + RADIUS_BEAT * pow(beat, 1.5) * resp)
        for seg in self.segs:
            band = seg["band"]
            lv = vals[band] * app.channel_amounts[band]
            # radius pulse is CAPPED: on a loud beat with OVERDRIVE the
            # pulse used to reach ~2.6x, inflating pipes until the
            # camera sat inside them — every ray then hit a capsule
            # within the near-camera reject radius and the screen went
            # fully black. Cap keeps pulse modest; music still swells.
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
        # Segments retire (retract/cull) faster than walkers replace
        # them in some flight regimes, so the scene slowly dimmed out
        # over minutes. When the live segment count drops below the
        # floor, spawn extra walkers (they lay pipe and replenish the
        # pool) until it recovers. Flight modes only — GARDEN's cube
        # is a closed economy.
        if len(self.segs) < SEG_FLOOR:
            # floor scales with the mode's walker count so SPARSE
            # isn't force-fed: 2.5 segments per nominal walker.
            # GARDEN included: faster walkers used to outrun the
            # containment cull whenever music played.
            seg_floor = max(SEG_FLOOR, int(2.5 * target_n))
            deficit = seg_floor - len(self.segs)
            target_n += min(GOV_MAX_EXTRA, deficit * 2)
        spawn = (self._spawn_garden_walker if self.garden
                 else self._spawn_flight_walker)
        while len(self.walkers) < target_n:
            spawn()

        # ---- walkers move and lay pipe -------------------------------
        do_full = (e == 3)
        for w in self.walkers:
            w["life"] -= dt
            if w["life"] <= 0.0:
                w["dead"] = True
                if w["seg"]["state"] == "grow":
                    w["seg"]["state"] = "hold"
                continue
            # STRUCTURAL SPEED DECOUPLED FROM AUDIO: walker pace used
            # to scale with bass (up to 1.6x); same drain mechanism as
            # the camera — audio changes layout turnover, not just
            # liveliness. Fixed pace; glow/beat still react to music.
            move = WALK_SPEED * dt
            self._advance_walker(w, move, do_full)
        # respawn retired walkers AFTER the loop (no mutation mid-iter)
        for w in self.walkers:
            if w["dead"]:
                spawn()
        if any(w["dead"] for w in self.walkers):
            self.walkers = [w for w in self.walkers if not w["dead"]]
        while len(self.walkers) > target_n:
            w = self.walkers.pop()
            if w["seg"]["state"] == "grow":
                w["seg"]["state"] = "hold"

        # ---- lifecycle for non-growing segments ----------------------
        live = []
        for seg in self.segs:
            st = seg["state"]
            if st == "grow":
                live.append(seg)
                continue
            if st == "hold":
                if hold_limit is not None:
                    seg["age"] += dt
                    if seg["age"] > hold_limit:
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

        # ---- GARDEN containment --------------------------------------
        # in GARDEN the camera is static, so segments never fly past
        # it; instead we cull anything that wanders out of the cube
        if self.garden:
            h = GARDEN_HALF + 2.0
            pp = self.park_pos
            self.segs = [s for s in self.segs
                         if all(abs(s["b_cur"][i] - pp[i]) <= h
                                for i in range(3))]
        else:
            cs = self.cam_pos
            kept = []
            for seg in self.segs:
                mx = (seg["a"][0] + seg["b_cur"][0]) * 0.5 - cs[0]
                my = (seg["a"][1] + seg["b_cur"][1]) * 0.5 - cs[1]
                mz = (seg["a"][2] + seg["b_cur"][2]) * 0.5 - cs[2]
                if (mx * mx + my * my + mz * mz
                        <= CULL_DIST * CULL_DIST):
                    kept.append(seg)
            self.segs = kept

        # hard pool cap: retire the FARTHEST non-growing segments first
        if len(self.segs) > MAX_SEGS:
            ref = self.park_pos if self.garden else self.cam_pos
            over = len(self.segs) - MAX_SEGS
            ranked = []
            for seg in self.segs:
                if seg["state"] == "grow":
                    continue
                mx = (seg["a"][0] + seg["b_cur"][0]) * 0.5 - ref[0]
                my = (seg["a"][1] + seg["b_cur"][1]) * 0.5 - ref[1]
                mz = (seg["a"][2] + seg["b_cur"][2]) * 0.5 - ref[2]
                ranked.append((mx * mx + my * my + mz * mz, seg))
            ranked.sort(key=lambda p: -p[0])
            for _, seg in ranked[:over]:
                seg["state"] = "retract"

        # ---- build GPU arrays (preallocated buffers) -----------------
        sa = self._sa
        sb = self._sb
        n = 0
        for seg in self.segs:
            if n >= MAX_SEGS:
                break
            a = seg["a"]
            b = seg["b_cur"]
            dx = b[0] - a[0]
            dy = b[1] - a[1]
            dz = b[2] - a[2]
            if dx * dx + dy * dy + dz * dz < MIN_SEG_LEN * MIN_SEG_LEN:
                continue            # degenerate stub: skip, no NaNs
            sa[n, 0] = a[0]
            sa[n, 1] = a[1]
            sa[n, 2] = a[2]
            sa[n, 3] = seg.get("r_draw", seg["r0"])
            sb[n, 0] = b[0]
            sb[n, 1] = b[1]
            sb[n, 2] = b[2]
            sb[n, 3] = float(seg["band"])
            n += 1

        # ---- uniforms -----------------------------------------------
        self._set(prog, "u_fog", DEPTH_FOGS[r])
        self._set(prog, "u_resp", resp)
        self._set(prog, "u_rollamt", 1.0 if y >= 2 else 0.0)
        self._set(prog, "u_pal", tuple(self.palette))
        self._set(prog, "u_sat", self.sat)
        self._set(prog, "u_invert", self.invert)
        self._set(prog, "u_build", float(e))
        self._set(prog, "u_camPos", tuple(self.cam_pos))
        self._set(prog, "u_fwd", tuple(fwd))
        try:
            prog["u_sa"].value = sa
            prog["u_sb"].value = sb
            prog["u_sn"].value = n
        except Exception:
            self._set(prog, "u_sa",
                      tuple(tuple(row) for row in sa))
            self._set(prog, "u_sb",
                      tuple(tuple(row) for row in sb))
            self._set(prog, "u_sn", n)
