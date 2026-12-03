# user_plugins/glassworks.py
# GLASSWORKS - a living stained-glass rose window.
#
# CONTROLS (each change is STARK by design):
#   Q CUT     - ROSE / CATHEDRAL / MEDALLION / FRACTURE: the cell
#               layout family (density, shape language, palette base).
#   W RECAST  - action: re-lead the window (re-seed cells + re-roll
#               palette) with a white flash pop.
#   E FOLDS   - symmetry wedges: 4 / 6 / 8 / 12 / AUTO (morphs drift
#               the fold count when AUTO).
#   R LIGHT   - audio response strength: STILL / BREATH / SWAY / SURGE
#               (gain on band -> brightness / edge glow).
#   T MORPH   - how the window rebuilds: NEVER / SLOW / RESTLESS /
#               ON BEAT (re-lead events).
#   Y DEPTH   - recursive interior echo: OFF / WHISPER / ECHO / VAULT
#               (previous frame sampled inside the glass).
#
# IMPLEMENTATION NOTES:
#   Cells are constructed CPU-side (Voronoi via half-plane clipping of
#   seed scatter) and uploaded as numpy arrays - the mystify u_seg
#   incident taught us Scene._set's tuple fallbacks can silently fail
#   on array uniforms; failures here log loudly every frame.
#   Recursion samples u_prev inside the glass with a hue-preserving
#   cap (kaleidoscope FB_CAP lesson).
import math
import random

import numpy as np
from pyglet.window import key as K

from dazzle.scenes.base import Scene, COMMON_GLSL

TRACE_MODES = False         # temporary: prints mode/action changes

# ------------------------------------------------------------------
# NAMED CONSTANTS - all tuning dials (no magic numbers in logic).
# ------------------------------------------------------------------

MAXCELLS = 32               # hard cap on cells uploaded per frame
MAXVERTS = 1024             # hard cap on total cell-edge vertices
WORLD_R = 2.0               # bounding square half-size for Voronoi clip
AUTO_FOLD_IDX = 4           # E-slot index of the AUTO sentinel

# --- Q CUT: cell layout family ---
# (name, target cell count, jitter, ring weighting)
CUT_PRESETS = [
    # name         cells  jitter  rings
    ("ROSE",       28.0,  0.22,   0.80),
    ("CATHEDRAL",  14.0,  0.15,   0.55),
    ("MEDALLION",  22.0,  0.18,   0.95),
    ("FRACTURE",   24.0,  0.40,   0.30),
]

# --- E FOLDS ---
FOLD_PRESETS = [4, 6, 8, 12]        # AUTO is a separate sentinel index

# --- R LIGHT: (brightness gain, edge-glow gain) ---
LIGHT_PRESETS = [
    (0.55, 0.30),                   # STILL
    (1.00, 0.55),                   # BREATH
    (1.60, 0.90),                   # SWAY
    (2.40, 1.40),                   # SURGE
]

# --- T MORPH ---
MORPH_INTERVALS = [0.0, 14.0, 6.0, 0.0]     # NEVER/SLOW/RESTLESS/BEAT
MORPH_BEAT = 3                              # index of ON BEAT mode
MORPH_DRIFT_CHOICES = (-2, -1, 1, 2)        # AUTO fold drift per morph

# --- Y DEPTH: (recursion strength, trail decay) ---
DEPTH_PRESETS = [
    (0.00, 0.75),                   # OFF
    (0.25, 0.88),                   # WHISPER
    (0.45, 0.94),                   # ECHO
    (0.70, 0.97),                   # VAULT
]

# --- coloring / shaping ---
HUE_NEIGHBORHOOD = 0.18     # jeweled: analogous-pair hue spread
GEM_HUE_GAP = 0.42          # gem accent sits this far from the base
GEM_ODDS = 0.22             # chance a cell is a gem-accent cell
LEADING_DARK = 0.08         # leading (grout) brightness
BASE_BRI = 0.40             # cell fill at zero audio
POP_SCALE = 0.55            # band pop on cell brightness
EDGE_POP = 0.8              # edge-glow from owning band's level
SPIN_RATE = 0.04            # ambient rotation (rad/sec)
BREATH_SCALE = 0.06         # bass radial breathing
WHITEFLASH = 0.35           # W-press / morph flash pop
WHITEFLASH_DECAY = 0.85     # per-frame (matches old W pop behavior)

# --- tonemapping / feedback safety (lessons from kaleidoscope.py) ---
FB_CAP = 0.80
HAZE_FLOOR = 0.02
SAT_MIX = 1.05
TONE_SHOULDER = 0.65
FLASH_SCALE = 0.8

OPTS = [
    {"name": "CUT",
     "labels": [p[0] for p in CUT_PRESETS],
     "values": [float(i) for i in range(len(CUT_PRESETS))]},   # Q
    {"name": "-", "labels": ["-"], "values": [0.0]},           # W action
    {"name": "FOLDS",
     "labels": ["4", "6", "8", "12", "AUTO"],
     "values": [0.0, 1.0, 2.0, 3.0, 4.0]},                     # E
    {"name": "LIGHT",
     "labels": ["STILL", "BREATH", "SWAY", "SURGE"],
     "values": [0.0, 1.0, 2.0, 3.0]},                          # R
    {"name": "MORPH",
     "labels": ["NEVER", "SLOW", "RESTLESS", "ON BEAT"],
     "values": [0.0, 1.0, 2.0, 3.0]},                          # T
    {"name": "DEPTH",
     "labels": ["OFF", "WHISPER", "ECHO", "VAULT"],
     "values": [0.0, 1.0, 2.0, 3.0]},                          # Y
]

ACTIONS = {K.W: "action_recast"}


def _clip_poly(poly, mx, my, nx, ny):
    """Clip polygon `poly` to the half-plane dot(p - m, n) >= 0."""
    out = []
    n = len(poly)
    for i in range(n):
        cur = poly[i]
        nxt = poly[(i + 1) % n]
        dc = (cur[0] - mx) * nx + (cur[1] - my) * ny
        dn = (nxt[0] - mx) * nx + (nxt[1] - my) * ny
        if dc >= 0.0:
            out.append(cur)
        if (dc >= 0.0) != (dn >= 0.0):
            t = dc / (dc - dn)
            out.append((cur[0] + (nxt[0] - cur[0]) * t,
                        cur[1] + (nxt[1] - cur[1]) * t))
    return out


_GLSL_DEFS = """
#define MAXCELLS     %d
#define MAXVERTS     %d
#define LEADING_DARK %.2f
#define BASE_BRI     %.2f
#define POP_SCALE    %.2f
#define EDGE_POP     %.2f
#define FB_CAP       %.2f
#define HAZE_FLOOR   %.3f
#define SAT_MIX      %.2f
#define TONE_SHOULDER %.2f
#define FLASH_SCALE  %.2f
#define BREATH_SCALE %.3f
#define SPIN_RATE    %.3f
#define SWELL        %.2f
#define BACKLIGHT    %.2f
#define HUE_BAND_STEP %.3f
#define HUE_DRIFT    %.4f
""" % (MAXCELLS, MAXVERTS, LEADING_DARK, BASE_BRI, POP_SCALE, EDGE_POP,
       FB_CAP, HAZE_FLOOR, SAT_MIX, TONE_SHOULDER, FLASH_SCALE,
       BREATH_SCALE, SPIN_RATE, SWELL, BACKLIGHT, HUE_BAND_STEP,
       HUE_DRIFT)

FRAG_SRC = """
#version 330
""" + _GLSL_DEFS + """
uniform sampler2D u_prev;
uniform vec2  u_res;
uniform float u_time;
uniform float u_rms;
uniform float u_beat;
uniform float u_spin;         // slow ambient rotation (rad/sec)
uniform float u_folds;        // wedge count (>= 4)
uniform float u_lightgain;    // R: brightness gain
uniform float u_edgegain;     // R: edge-glow gain
uniform float u_depthgain;    // Y: recursion strength
uniform float u_decay;        // Y: trail decay
uniform float u_beatflash;    // 1.0 when T == ON BEAT
uniform float u_whiteflash;   // W/morph white pop (decays on CPU)
uniform float u_seed;         // re-rolled on morph/recast
uniform float u_ch[5];
uniform float u_amt[5];
uniform int   u_ncell;
uniform int   u_cband[MAXCELLS];     // owning band per cell
uniform float u_ctint[MAXCELLS];     // hue offset per cell
uniform float u_carea[MAXCELLS];     // coarse reject radius per cell
uniform vec2  u_ccent[MAXCELLS];     // centroid in folded space
uniform int   u_cvert[MAXCELLS + 1]; // edge-index range per cell
uniform vec4  u_cedge[MAXVERTS];     // per edge: ax ay bx by ce cf
                                     //   ce = owning band, cf = (unused)
in  vec2 v_uv;
out vec4 frag;
""" + COMMON_GLSL + """
// distance from point p to segment ab (2D)
float segDist(vec2 p, vec2 a, vec2 b) {
    vec2 pa = p - a, ba = b - a;
    float h = clamp(dot(pa, ba) / max(dot(ba, ba), 1e-6), 0.0, 1.0);
    return length(p - a - ba * h);
}

void main() {
    vec2 uv = v_uv;
    vec2 lc = uv - 0.5;
    lc.x *= u_res.x / u_res.y;      // aspect-corrected space
    float lr = length(lc);
    float la = atan(lc.y, lc.x);

    // ---- fold into the base wedge ----
    float folds = max(u_folds, 4.0);
    float seg = 6.2831853 / folds;
    la = mod(la + u_spin * u_time + u_seed * 0.7, seg);
    // polar -> "folded" cartesian working space
    vec2 fc = vec2(cos(la), sin(la)) * lr;
    // bass radial breathing
    fc *= 1.0 + BREATH_SCALE * u_ch[0] * u_amt[0] * u_lightgain;
    lr = length(fc);

    // ---- cell lookup ----
    float bestEdge = 1e9;
    int bestCell = -1;
    for (int c = 0; c < u_ncell; c++) {
        vec2 ctr = u_ccent[c];
        float rad = u_carea[c];
        if (distance(fc, ctr) > rad * 1.6) continue;   // cheap reject
        int a = u_cvert[c];
        int b = u_cvert[c + 1];
        for (int e = a; e < b; e++) {
            vec4 E = u_cedge[e];
            int eb = u_cband[c];
            float lv = clamp(u_ch[eb] * u_amt[eb] * u_lightgain, 0.0, 2.0);
            float d0 = segDist(fc, E.xy, E.zw);
            float d = d0 - SWELL * (1.0 - exp(-lv));   // loud cells swell
            if (d < bestEdge) {
                bestEdge = d;
                bestCell = c;
                bestLvl = lv;
            }
        }
    }
    if (bestCell < 0) {
        // outside the window: dark leading field
        frag = vec4(LEADING_DARK, LEADING_DARK * 1.05, LEADING_DARK * 1.2,
                    1.0);
        return;
    }

    // band level with soft saturation (kaleidoscope lesson)
    int iband = u_cband[bestCell];
    float tint = u_ctint[bestCell];
    float raw = clamp(u_ch[iband] * u_amt[iband] * u_lightgain, 0.0, 2.0);
    float lvl = 2.0 * (1.0 - exp(-raw));

    // ---- paint this fragment ----
    // band-driven hue: bass warm -> treble cool, seed slides the wheel
    float hue = fract(HUE_BAND_STEP * float(iband) + u_seed * 0.618
                      + HUE_DRIFT * u_time + tint);
    vec3 fill = hsv(hue, 0.85, BASE_BRI + lvl * POP_SCALE);

    // ---- leading (grout): proximity to nearest edge (thinner now) ----
    float lead = 1.0 - smoothstep(0.003, 0.010, bestEdge);
    vec3 col = mix(fill, vec3(LEADING_DARK), lead);

    // bright inner rim: sunlight catching the beveled glass edge
    float rim = smoothstep(0.006, 0.022, bestEdge)
              * (1.0 - smoothstep(0.022, 0.070, bestEdge));
    col += vec3(1.0, 0.95, 0.8) * rim * 0.18 * (0.4 + lvl * u_edgegain);

    // warm backlight glowing through from behind the window
    float back = BACKLIGHT * (1.0 + 0.8 * u_rms) * (1.0 - lr * 0.6);
    col += vec3(1.0, 0.72, 0.38) * back * (1.0 - lead) * 0.35;

    // ---- edge glow where the band is loud ----
    col += hsv(hue, 0.6, EDGE_POP * lvl * u_edgegain)
         * (1.0 - lead) * (1.0 - smoothstep(0.0, 0.05, bestEdge));

    // ---- recursive interior echo: the previous frame sampled inside
    // the glass, scaled so bright moments nest without muddying ----
    vec2 ruv = lc * (1.0 - u_depthgain * 0.35) + 0.5;
    vec3 prev = texture(u_prev, clamp(ruv, vec2(0.002),
                                      vec2(0.998))).rgb;
    col = col * (1.0 - u_depthgain * 0.5) + prev * u_depthgain * 0.5;
    col = max(col, prev * u_decay * (1.0 - lead));

    // ---- beat flash (T == ON BEAT) + white pop (W / morph) ----
    if (u_beatflash > 0.5) {
        col += col * u_beat * FLASH_SCALE * (1.0 - col);
    }
    col += vec3(u_whiteflash);

    // ---- tonemap/feedback hygiene (kaleidoscope lessons) ----
    float m = max(max(col.r, col.g), col.b);
    if (m > FB_CAP) col *= FB_CAP / m;
    float pm = max(max(col.r, col.g), col.b);
    col = max(col - HAZE_FLOOR * (1.0 - pm), vec3(0.0));
    float lum = dot(col, vec3(0.299, 0.587, 0.114));
    col = clamp(mix(vec3(lum), col, SAT_MIX), 0.0, 0.92);
    col = col / (1.0 + m * TONE_SHOULDER);

    frag = vec4(clamp(col, vec3(0.0), vec3(0.92)), 1.0);
}
"""


class GlassworksScene(Scene):
    scene_id = "glassworks"
    display_name = "Glassworks"
    default_params = (1.0, 0.55, 0.5, 1.0)
    needs_feedback = True
    OPTS = OPTS
    ACTIONS = ACTIONS
    interactive = True
    FRAG_SRC = FRAG_SRC

    def __init__(self):
        super().__init__()
        self.seed = random.random()
        self.fold_idx = 1                      # 6 folds default
        self.auto_folds = False
        self.morph_timer = 0.0
        self.white_flash = 0.0
        self._beat_latch = 0
        self._last_beat = 0.0
        self.cut_idx = 0
        self._last_modes = None
        self._build_cells()

    # ---- CPU-side cell construction -------------------------------
    def _build_cells(self):
        """(Re)generate the cell layout: seed scatter, Voronoi via
        half-plane clipping, clipped cells packed as edge arrays.
        Cells live in the FULL window (radius up to ~0.75); the
        shader folds coordinates before lookup."""
        ci = self.cut_idx % len(CUT_PRESETS)
        name, ncell_t, jitter, rings = CUT_PRESETS[ci]
        rng = random.Random(self.seed)

        # scatter seeds: ring-biased for ROSE/MEDALLION, radial ramp
        # for CATHEDRAL, uniform disc for FRACTURE
        ncell = int(ncell_t)
        cells = []
        for i in range(ncell):
            if rings > 0.7:
                shell = 0 if i % 2 == 0 else 1
                rr = (0.16 + 0.16 * shell) \
                    * (1.0 + jitter * rng.uniform(-0.3, 0.3))
                aa = (i * 2.399) % (2.0 * math.pi)
            elif rings > 0.45:
                rr = 0.10 + 0.30 * (i / max(1, ncell - 1))
                aa = (i * 2.399 + 0.6) % (2.0 * math.pi)
            else:
                rr = 0.38 * math.sqrt(rng.random())
                aa = rng.uniform(0.0, 2.0 * math.pi)
            cells.append((rr * math.cos(aa), rr * math.sin(aa)))

        # Voronoi: clip a bounding square per seed against the
        # perpendicular bisector of every pair. ncell<=24 so the
        # O(n^3) rebuild is negligible (runs only on morph/recast).
        square = [(-WORLD_R, -WORLD_R), (WORLD_R, -WORLD_R),
                  (WORLD_R, WORLD_R), (-WORLD_R, WORLD_R)]
        polys = []
        for i in range(ncell):
            cx, cy = cells[i]
            poly = list(square)
            for j in range(ncell):
                if i == j:
                    continue
                ox, oy = cells[j]
                nx, ny = cx - ox, cy - oy        # normal toward cell i
                mx, my = (cx + ox) * 0.5, (cy + oy) * 0.5
                poly = _clip_poly(poly, mx, my, nx, ny)
                if len(poly) < 3:
                    break
            polys.append(poly)

        # pack cells + edges
        cband = []
        ctint = []
        carea = []
        ccent = []
        cvert = [0]
        edges = []
        for i, poly in enumerate(polys):
            cx, cy = cells[i]
            if len(poly) < 3:
                # degenerate cell: small fallback disc so the window
                # never shows holes
                ccent.append((cx, cy))
                carea.append(0.10)
                sides = 8
                for k in range(sides):
                    a0 = 2.0 * math.pi * k / sides
                    a1 = 2.0 * math.pi * (k + 1) / sides
                    edges.append((cx + 0.10 * math.cos(a0),
                                  cy + 0.10 * math.sin(a0),
                                  cx + 0.10 * math.cos(a1),
                                  cy + 0.10 * math.sin(a1)))
                cvert.append(len(edges))
                cband.append(int(rng.randrange(5)))
                ctint.append(rng.uniform(-HUE_NEIGHBORHOOD,
                                         HUE_NEIGHBORHOOD))
                continue
            is_gem = rng.random() < GEM_ODDS
            hoff = rng.uniform(-HUE_NEIGHBORHOOD, HUE_NEIGHBORHOOD)
            if is_gem:
                hoff += GEM_HUE_GAP * (1.0 if rng.random() < 0.5 else -1.0)
            ccent.append((cx, cy))
            carea.append(max(abs(cx), abs(cy))
                         + max(abs(p[0] - cx) + abs(p[1] - cy)
                               for p in poly))
            for k in range(len(poly)):
                ax, ay = poly[k]
                bx, by = poly[(k + 1) % len(poly)]
                edges.append((ax, ay, bx, by))
            cvert.append(len(edges))
            cband.append(int(rng.randrange(5)))
            ctint.append(hoff)

        # upload-cap guards
        ncell_up = min(len(ccent), MAXCELLS)
        nedge = min(len(edges), MAXVERTS)
        if len(edges) > MAXVERTS:
            print("[glassworks] edge cap hit: %d edges > %d"
                  % (len(edges), MAXVERTS), flush=True)
        if len(ccent) > MAXCELLS:
            print("[glassworks] cell cap hit: %d cells > %d"
                  % (len(ccent), MAXCELLS), flush=True)

        self.cells = {
            "ncell": ncell_up,
            "cband": cband[:ncell_up],
            "ctint": ctint[:ncell_up],
            "carea": carea[:ncell_up],
            "ccent": ccent[:ncell_up],
            "cvert": cvert[:ncell_up + 1],
            "edges": edges[:nedge],
        }

    # ---- W action -------------------------------------------------
    def action_recast(self, app):
        self.seed = random.random()
        self.white_flash = WHITEFLASH
        self._build_cells()
        self._trace("W recast (re-seed)")

    def _trace(self, msg):
        if TRACE_MODES:
            print("TRACE glassworks: %s" % msg, flush=True)

    def update_cpu(self, app, vals, dt, now):
        self.dt_real = min(dt, 0.05)

        # --- morph scheduler ---
        ti = int(round(app.mode_value(4))) % 4
        if ti == MORPH_BEAT:
            if self._last_beat > 0.5 and self._beat_latch != 1:
                self._do_morph(app)
                self._beat_latch = 1
            elif self._last_beat <= 0.5:
                self._beat_latch = 0
        elif ti > 0:
            self.morph_timer += dt
            if self.morph_timer > MORPH_INTERVALS[ti]:
                self.morph_timer = 0.0
                self._do_morph(app)

        # --- white flash decay ---
        self.white_flash *= WHITEFLASH_DECAY

    def _do_morph(self, app):
        # re-seed cells; in AUTO folds drift within the legal range
        ei = int(round(app.mode_value(2))) % (len(FOLD_PRESETS) + 1)
        if ei == AUTO_FOLD_IDX:
            self.auto_folds = True
            idx = self.fold_idx + random.choice(MORPH_DRIFT_CHOICES)
            self.fold_idx = max(0, min(len(FOLD_PRESETS) - 1, idx))
        self.seed = random.random()
        self.white_flash = WHITEFLASH
        self._build_cells()
        self._trace("morph (seed=%.3f folds=%s)"
                    % (self.seed,
                       FOLD_PRESETS[self.fold_idx]
                       if self.auto_folds else "auto"))

    def bind_uniforms(self, prog, app, vals, data, now):
        super().bind_uniforms(prog, app, vals, data, now)
        app.ping.color_attachments[0].use(0)
        self._set(prog, "u_prev", 0)

        # track beat for update_cpu (which lacks the data dict) and
        # detect Q CUT changes -> rebuild cell layout
        self._last_beat = data.get("beat", 0.0)
        cut = int(round(app.mode_value(0))) % len(CUT_PRESETS)
        if cut != self.cut_idx:
            self.cut_idx = cut
            self._build_cells()
            self._trace("Q cut -> %s" % CUT_PRESETS[cut][0])

        # E FOLDS (5 options incl. AUTO)
        ei = int(round(app.mode_value(2))) % (len(FOLD_PRESETS) + 1)
        if ei == AUTO_FOLD_IDX:
            self.auto_folds = True
            folds = float(FOLD_PRESETS[self.fold_idx])
        else:
            self.auto_folds = False
            self.fold_idx = ei
            folds = float(FOLD_PRESETS[ei])

        # R LIGHT
        ri = int(round(app.mode_value(3))) % len(LIGHT_PRESETS)
        lg, eg = LIGHT_PRESETS[ri]

        # T MORPH
        ti = int(round(app.mode_value(4))) % 4

        # Y DEPTH
        yi = int(round(app.mode_value(5))) % len(DEPTH_PRESETS)
        dg, dec = DEPTH_PRESETS[yi]

        self._set(prog, "u_spin", SPIN_RATE)
        self._set(prog, "u_folds", folds)
        self._set(prog, "u_lightgain", lg)
        self._set(prog, "u_edgegain", eg)
        self._set(prog, "u_depthgain", dg)
        self._set(prog, "u_decay", dec)
        self._set(prog, "u_beatflash", 1.0 if ti == MORPH_BEAT else 0.0)
        self._set(prog, "u_whiteflash", self.white_flash)
        self._set(prog, "u_rms", data["rms"])
        self._set(prog, "u_beat", data["beat"])
        self._set(prog, "u_ch", tuple(data["groups"]))
        self._set(prog, "u_amt", tuple(app.channel_amounts))
        self._set(prog, "u_seed", self.seed)

        # ---- cell arrays (numpy discipline: shaped arrays, loud fail)
        c = self.cells
        ncell = c["ncell"]
        cband_arr = np.zeros(MAXCELLS, dtype="i4")
        ctint_arr = np.zeros(MAXCELLS, dtype="f4")
        carea_arr = np.zeros(MAXCELLS, dtype="f4")
        ccent_arr = np.zeros((MAXCELLS, 2), dtype="f4")
        cvert_arr = np.zeros(MAXCELLS + 1, dtype="i4")
        cedge_arr = np.zeros((MAXVERTS, 4), dtype="f4")
        for i in range(ncell):
            cband_arr[i] = c["cband"][i]
            ctint_arr[i] = c["ctint"][i]
            carea_arr[i] = c["carea"][i]
            ccent_arr[i, 0] = c["ccent"][i][0]
            ccent_arr[i, 1] = c["ccent"][i][1]
            cvert_arr[i] = min(c["cvert"][i], MAXVERTS)
        cvert_arr[ncell] = min(c["cvert"][ncell], MAXVERTS)
        for e, (ax, ay, bx, by) in enumerate(c["edges"]):
            cedge_arr[e, 0] = ax
            cedge_arr[e, 1] = ay
            cedge_arr[e, 2] = bx
            cedge_arr[e, 3] = by

        self._set(prog, "u_ncell", ncell)
        try:
            prog["u_cband"].value = cband_arr
            prog["u_ctint"].value = ctint_arr
            prog["u_carea"].value = carea_arr
            prog["u_ccent"].value = ccent_arr
            prog["u_cvert"].value = cvert_arr
            prog["u_cedge"].value = cedge_arr
        except Exception as exc:
            print("[glassworks] cell uniform upload failed: %r"
                  % (exc,), flush=True)
 = carea_arr
            prog["u_ccent"].value = ccent_arr
            prog["u_cvert"].value = cvert_arr
            prog["u_cedge"].value = cedge_arr
        except Exception as exc:
            print("[glassworks] cell uniform upload failed: %r"
                  % (exc,), flush=True)
