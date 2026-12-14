# dazzle/filters.py
# GLOBAL POST-FILTERS — full-frame image filters applied to ANY scene's
# output after it renders, before presentation.
#
#   index 0 = PASSTHROUGH (default — no filter, zero extra cost)
#   F cycles forward, D cycles backward (input.py), persisted in
#   settings.json under "filter".
#
# The filter pass runs OUTSIDE the scene feedback loop: it samples the
# freshly rendered frame and writes to the OTHER buffer, so scenes with
# persistent trails (etch, kaleidoscope, comets) always read their own
# clean pre-filter output. Filters can therefore never contaminate
# feedback history or corrupt the trails.
#
# Adding a filter: append (NAME, FRAG) to FILTERS. Every FRAG gets the
# shared header (u_tex, u_res, u_time, v_uv) and must write `frag`.
#
# PERF CONTRACT for every filter added here:
#   * single-pass fragment shader, animation driven ONLY by u_time —
#     no per-frame Python work, no dynamic loops, constant sample count
#     (declare it in a comment next to the function).
#   * constants baked into the source at import time via Python %
#     formatting; never uploaded as uniforms.

# vertex shader shared with the scene framework
from .scenes.base import VERT_SRC  # noqa: F401  (re-exported for app.py)

# ---- shared filter shader header ----
_HEADER = """
uniform sampler2D u_tex;
uniform vec2  u_res;
uniform float u_time;
in  vec2 v_uv;
out vec4 frag;

float flum(vec3 c) { return dot(c, vec3(0.299, 0.587, 0.114)); }
float fhash(float n) { return fract(sin(n) * 43758.5453); }
"""

# ---- named constants (no magic numbers rule) ----
# CRT
CRT_BOW = 0.10          # barrel curvature (higher = rounder screen)
CRT_ABERR = 0.0012      # chromatic aberration spread at the edges
CRT_SCAN_MIX = 0.16     # scanline darkening depth (0 = off)
CRT_SCAN_PERIOD = 3.0   # pixels per scanline pair
CRT_VIGNETTE = 0.35     # corner darkening strength
CRT_GREEN_TINT = 0.05   # phosphor tint toward green
# VHS
VHS_JITTER = 0.004      # max horizontal line displacement
VHS_ROLL_HZ = 7.0       # how often a jitter burst fires (per second)
VHS_BLEED = 0.0025      # chroma bleed sample offset
VHS_NOISE = 0.05        # static speckle strength
VHS_TRACK_WOBBLE = 0.0015  # slow constant wobble of every line
# CRT MONO / CRT ARCADE variants
CRT_MONO_TINT = (0.0, 0.22, 0.0)   # strong phosphor green push
CRT_MONO_SCAN_MIX = 0.30   # heavier scanlines
CRT_MONO_VIGNETTE = 0.55   # deep corner falloff
CRT_ARC_MASK_P = 3.0       # slot-mask period in pixels (aperture grille)
CRT_ARC_TINT = (0.10, 0.0, 0.10)  # slight magenta push to mimic triad
CRT_ARC_SCAN_MIX = 0.22
# VHS DMG / VHS LINE variants
VHS_DMG_NOISE = 0.14       # much heavier static
VHS_DMG_TEAR_HZ = 2.5      # how often a tracking tear fires
VHS_DMG_TEAR_AMP = 0.09    # max sideways shove of a torn row block
VHS_LINE_NOISE = 0.03      # base static under the band
VHS_LINE_BAR_HZ = 0.13     # band rolls up the frame this many times/sec
VHS_LINE_BAR_H = 0.05      # band height as a fraction of the frame
VHS_LINE_BAR_NOISE = 0.35  # speckle inside the band
# THRESHOLD
THRESH_POINT = 0.5      # luminance cut: above = white, below = black
# POSTERIZE
POST_LEVELS = 5.0       # color steps per channel (higher = subtler)
# WARM FILM
WARM_TINT = (0.06, 0.0, -0.04)   # channel bias (r+, b-)
WARM_LIFT = 0.045       # black lift (faded-film look)
WARM_SAT = 0.88         # saturation scale (1.0 = untouched)
# PHOSPHOR (monochrome terminal family)
PHOS_BOW = 0.035         # glass curvature (subtler than CRT)
PHOS_LINE_PERIOD = 2.5   # pixels per raster line pair
PHOS_LINE_DEPTH = 0.45   # raster darkening between lit lines
PHOS_MOIRE_SPEED = 9.0   # flicker crawl speed (lines per second)
PHOS_MOIRE_DEPTH = 0.06  # moire flicker amplitude
PHOS_GLOW_BOOST = 1.35   # gain applied to luma before tinting
PHOS_GLOW_BIAS = 0.10    # black lift — the tube never goes fully dark
PHOS_HUE_KEEP = 0.22     # fraction of original color surviving tint
PHOS_VIGNETTE = 0.22     # corner falloff of the tube face
# PIXELATE family
PIX_CELLS = 120.0        # grid cells across the widest axis (PIXELATE)
PIX_DEEP_CELLS = 48.0    # chunkier grid (PIXEL DEEP)
PIX_CRT_CELLS = 90.0     # grid for PIXEL CRT (pixelation + LED grid)
PIX_GRID_MIX = 0.16      # LED-grid border darkening depth
PIX_JITTER_CELLS = 64.0  # grid cells for PIXEL JUMP
PIX_JUMP_HZ = 3.0        # how often the grid re-rolls (per second)
PIX_JUMP_AMT = 0.9       # cell-offset magnitude in cells
# DUOTONE family
DUO_SHADOW = (0.04, 0.02, 0.14)   # color for luminance 0
DUO_LIGHT = (1.0, 0.85, 0.55)     # color for luminance 1
DUO_CONTRAST = 1.15               # luma gain before the ramp
# HALFTONE
HALF_DOT_PITCH = 7.0    # pixels between halftone dot centres
HALF_ANGLE = 0.4363     # screen angle in radians (~25 degrees)
HALF_INK = (0.05, 0.04, 0.08)  # ink colour of the printed dots
HALF_PAPER = (0.97, 0.95, 0.90)  # paper colour behind the dots
HALF_MIX = 0.70    # 1.0 = full print, 0.0 = original colour shows through
# GLOW
GLOW_RADIUS = 4.0       # radial blur ring distance, in pixels
GLOW_THRESH = 0.55      # luma above which a sample contributes bloom
GLOW_GAIN = 0.9         # how strongly bloom is added back
# CHROMATIC WAVE
CW_SPLIT = 0.0022       # max RGB separation distance
CW_WAVE_HZ = 0.7        # breathing speed of the split (cycles/sec)
# TRITONE family (hard-band palette ladder: threshold with more colours)
TRI_CONTRAST = 1.1      # luma gain before banding (matches DUO_CONTRAST)
# SOLARIZE
SOLAR_POINT = 0.5       # luminance above which channels are flipped
# THERMAL
THRM_GAIN = 1.15        # luma gain into the heat ramp
# NEON EDGE
EDGE_SAMPLE = 1.0       # sobel tap spacing in pixels
EDGE_GAIN = 1.6         # edge brightness boost
EDGE_FADE = 0.045       # how fast the outline colour fades toward black
# CROSSHATCH
HATCH_PITCH = 8.0       # pixels between hatch lines
HATCH_INK = (0.04, 0.03, 0.06)    # line colour
HATCH_PAPER = (0.96, 0.94, 0.88)  # background colour
HATCH_MIX = 0.70    # 1.0 = full print, 0.0 = original colour shows through
HATCH_SOFT = 0.20   # line edge softness (smoothstep half-width)


def _crt_family_frag(tint, scan_mix, vignette, slot_mask=False,
                     mask_period=None):
    """Shared CRT generator. tint = additive green-ish push multiplier,
    scan_mix = scanline depth, vignette = corner falloff.
    slot_mask=True adds a procedural RGB aperture grille."""
    if slot_mask:
        mask_block = """
    // procedural RGB aperture grille (no extra samples)
    float px = floor(gl_FragCoord.x / %(MASKP).2f);
    float phase = fract(gl_FragCoord.x / %(MASKP).2f);
    vec3 mask = vec3(1.0);
    mask.r *= 1.0 - %(MASKD).3f * step(1.0/3.0, phase) * step(phase, 2.0/3.0);
    mask.g *= 1.0 - %(MASKD).3f * step(2.0/3.0, phase);
    mask.b *= 1.0 - %(MASKD).3f * step(phase, 1.0/3.0);
    col *= mask;
""" % {"MASKP": mask_period, "MASKD": 0.45}
    else:
        mask_block = ""
    return """#version 330
""" + _HEADER + """
void main() {
    // barrel distortion
    vec2 c = v_uv - 0.5;
    float r2 = dot(c, c);
    vec2 uv = 0.5 + c * (1.0 + %(CRT_BOW).4f * r2);
    if (uv.x < 0.0 || uv.x > 1.0 || uv.y < 0.0 || uv.y > 1.0) {
        frag = vec4(0.0, 0.0, 0.0, 1.0);   // bezel
        return;
    }
    // chromatic aberration, strongest at the edges
    float ab = %(CRT_ABERR).5f * (0.4 + 2.0 * r2);
    vec3 col;
    col.r = texture(u_tex, uv + vec2(ab, 0.0)).r;
    col.g = texture(u_tex, uv).g;
    col.b = texture(u_tex, uv - vec2(ab, 0.0)).b;
    // scanlines
    float scan = 0.5 + 0.5 * sin(uv.y * u_res.y * 6.2831853
                                 / %(CRT_SCAN_PERIOD).2f);
    col *= 1.0 - %(SCANMIX).4f * (1.0 - scan);
    // phosphor tint + vignette
    col += %(TR).4f * col.r + %(TG).4f * col.g + %(TB).4f * col.b;
    col *= 1.0 - %(VIGN).4f * r2 * 2.2;
%(MASK)s
    frag = vec4(clamp(col, 0.0, 1.0), 1.0);
}
""" % {"CRT_BOW": CRT_BOW, "CRT_ABERR": CRT_ABERR,
       "CRT_SCAN_PERIOD": CRT_SCAN_PERIOD, "SCANMIX": scan_mix,
       "TR": tint[0], "TG": tint[1], "TB": tint[2], "VIGN": vignette,
       "MASK": mask_block}


def _crt_frag():
    """Original CRT look, unchanged behaviour."""
    return _crt_family_frag((0.0, CRT_GREEN_TINT, 0.0), CRT_SCAN_MIX,
                            CRT_VIGNETTE)


def _crt_mono_frag():
    return _crt_family_frag(CRT_MONO_TINT, CRT_MONO_SCAN_MIX,
                            CRT_MONO_VIGNETTE)


def _crt_arcade_frag():
    return _crt_family_frag(CRT_ARC_TINT, CRT_ARC_SCAN_MIX, CRT_VIGNETTE,
                            slot_mask=True, mask_period=CRT_ARC_MASK_P)


def _vhs_family_frag(noise, extra="", tear_params=None):
    """Shared VHS generator. extra = GLSL injected inside main() before
    the final scanline stage; tear_params = (hz, amp) adds tracking tears."""
    tear_block = ""
    tear_consts = {}
    if tear_params is not None:
        hz, amp = tear_params
        tear_consts = {"TEAR_HZ": hz, "TEAR_AMP": amp}
        tear_block = """
    // tracking tear: a band of lines shoves sideways and gains noise
    float tear_t = step(0.90, fhash(floor(u_time * %(TEAR_HZ).2f)));
    float tear_y = fhash(floor(u_time * %(TEAR_HZ).2f) * 3.71);
    float in_tear = smoothstep(0.03, 0.0, abs(v_uv.y - tear_y)) * tear_t;
    float tear_jit = (fhash(line * 5.13 + u_time * 11.0) - 0.5)
                   * %(TEAR_AMP).4f * in_tear;
""" % tear_consts
    else:
        tear_block = "    float tear_jit = 0.0;\n"
    return ("""#version 330
""" + _HEADER + """
void main() {
    float line = floor(v_uv.y * u_res.y);
    // jitter bursts: whole lines shove sideways briefly
    float burst = step(0.93, fhash(floor(u_time * %(VHS_ROLL_HZ).2f)));
    float jitter = (fhash(line * 1.37 + floor(u_time * 24.0)) - 0.5)
                 * %(VHS_JITTER).5f * burst
                 + (fhash(line * 7.91) - 0.5) * %(VHS_TRACK_WOBBLE).5f;
%(TEAR)s
    vec2 uv = v_uv + vec2(jitter + tear_jit, 0.0);
    // chroma bleed: color channels sampled with a lag
    vec3 col;
    col.r = texture(u_tex, uv + vec2(%(VHS_BLEED).5f, 0.0)).r;
    col.g = texture(u_tex, uv).g;
    col.b = texture(u_tex, uv - vec2(%(VHS_BLEED).5f, 0.0)).b;
    // tape noise
    float n = fhash(line * 13.7 + v_uv.x * 91.0
                    + floor(u_time * 60.0) * 7.3);
    col += (n - 0.5) * %(NOISE).4f;
%(EXTRA)s
    // faint scanlines + slightly lifted blacks
    float scan = 0.5 + 0.5 * sin(v_uv.y * u_res.y * 3.14159);
    col = col * (0.92 + 0.08 * scan) + 0.02;
    frag = vec4(clamp(col, 0.0, 1.0), 1.0);
}
""" % dict(VHS_ROLL_HZ=VHS_ROLL_HZ, VHS_JITTER=VHS_JITTER,
           VHS_TRACK_WOBBLE=VHS_TRACK_WOBBLE, VHS_BLEED=VHS_BLEED,
           NOISE=noise, TEAR=tear_block, EXTRA=extra, **tear_consts))


def _vhs_frag():
    """Original VHS look, unchanged behaviour."""
    return _vhs_family_frag(VHS_NOISE)


def _vhs_dmg_frag():
    """Chewed-up tape: heavier noise plus periodic tracking tears."""
    return _vhs_family_frag(VHS_DMG_NOISE,
                            tear_params=(VHS_DMG_TEAR_HZ, VHS_DMG_TEAR_AMP))


def _vhs_line_frag():
    """Bright head-switch noise band slowly rolling up the frame."""
    bar = """
    // rolling head-switch noise band
    float band_pos = fract(u_time * %(BARHZ).4f);
    float band = smoothstep(%(BARH).4f, 0.0, abs(v_uv.y - band_pos));
    float bn = fhash(line * 31.7 + v_uv.x * 57.0
                     + floor(u_time * 60.0) * 9.1);
    col += bn * %(BARNOISE).4f * band;
"""
    return _vhs_family_frag(VHS_LINE_NOISE, extra=bar % {
        "BARHZ": VHS_LINE_BAR_HZ, "BARH": VHS_LINE_BAR_H,
        "BARNOISE": VHS_LINE_BAR_NOISE})


def _grayscale_frag():
    return """#version 330
""" + _HEADER + """
void main() {
    vec3 col = texture(u_tex, v_uv).rgb;
    float l = flum(col);
    frag = vec4(vec3(l), 1.0);
}
"""


def _threshold_frag():
    return """#version 330
""" + _HEADER + """
void main() {
    vec3 col = texture(u_tex, v_uv).rgb;
    float l = flum(col);
    frag = vec4(vec3(step(%(THRESH_POINT).4f, l)), 1.0);
}
""" % {"THRESH_POINT": THRESH_POINT}


def _posterize_frag():
    return """#version 330
""" + _HEADER + """
void main() {
    vec3 col = texture(u_tex, v_uv).rgb;
    col = floor(col * %(POST_LEVELS).1f + 0.5) / %(POST_LEVELS).1f;
    frag = vec4(clamp(col, 0.0, 1.0), 1.0);
}
""" % {"POST_LEVELS": POST_LEVELS}


def _sepia_frag():
    return """#version 330
""" + _HEADER + """
void main() {
    vec3 col = texture(u_tex, v_uv).rgb;
    float l = flum(col);
    vec3 sepia = vec3(l) * vec3(1.14, 0.98, 0.74)
               + vec3(0.06, 0.03, 0.0);
    frag = vec4(clamp(sepia, 0.0, 1.0), 1.0);
}
"""


def _invert_frag():
    return """#version 330
""" + _HEADER + """
void main() {
    vec3 col = texture(u_tex, v_uv).rgb;
    frag = vec4(vec3(1.0) - col, 1.0);
}
"""


def _warm_frag():
    return """#version 330
""" + _HEADER + """
void main() {
    vec3 col = texture(u_tex, v_uv).rgb;
    // saturation scale
    float l = flum(col);
    col = mix(vec3(l), col, %(WARM_SAT).4f);
    // warm channel bias + faded black lift
    col += vec3(%(WARM_R).4f, %(WARM_G).4f, %(WARM_B).4f);
    col = col * (1.0 - %(WARM_LIFT).4f) + %(WARM_LIFT).4f;
    frag = vec4(clamp(col, 0.0, 1.0), 1.0);
}
""" % {"WARM_SAT": WARM_SAT, "WARM_R": WARM_TINT[0],
       "WARM_G": WARM_TINT[1], "WARM_B": WARM_TINT[2],
       "WARM_LIFT": WARM_LIFT}


# ---- PHOSPHOR family --------------------------------------------------
# Monochrome tube look: gentle glass curvature, sharp glowing raster
# lines with a baked-in moire flicker crawling at PHOS_MOIRE_SPEED,
# boosted gain + black lift so bright areas bloom like excited
# phosphor, and the whole image pressed into a single phosphor color
# (a small fraction of the original hue survives, PHOS_HUE_KEEP).
# Texture samples per pixel: 1.

def _phosphor_frag(name, rgb):
    """Build one PHOSPHOR variant. rgb = (r, g, b) phosphor emission
    color; components must be <= 1.0."""
    r, g, b = rgb
    return """#version 330
""" + _HEADER + """
// PHOSPHOR-%(PNAME)s — monochrome terminal tube. 1 texture sample.
void main() {
    // gentle glass curvature
    vec2 c = v_uv - 0.5;
    float r2 = dot(c, c);
    vec2 uv = 0.5 + c * (1.0 + %(PHOS_BOW).4f * r2);
    if (uv.x < 0.0 || uv.x > 1.0 || uv.y < 0.0 || uv.y > 1.0) {
        frag = vec4(0.0, 0.0, 0.0, 1.0);   // bezel
        return;
    }
    vec3 col = texture(u_tex, uv).rgb;

    // glowing raster: sharp lit line per PHOS_LINE_PERIOD pixels, with
    // a moire flicker crawling along the raster over time
    float phase = uv.y * u_res.y / %(PHOS_LINE_PERIOD).2f;
    float raster = 0.5 + 0.5 * sin(phase * 6.2831853);
    float moire = sin(phase * 2.0
                      - u_time * %(PHOS_MOIRE_SPEED).2f * 6.2831853);
    float line_mul = 1.0 - %(PHOS_LINE_DEPTH).4f * (1.0 - raster)
                   + %(PHOS_MOIRE_DEPTH).4f * moire * (1.0 - raster);

    // gain + black lift: bright content blooms, black is tube glow
    float l = flum(col) * %(PHOS_GLOW_BOOST).4f + %(PHOS_GLOW_BIAS).4f;
    l *= line_mul;

    // collapse into the single phosphor color; a small fraction of the
    // original color keeps content readable, vignette darkens corners
    vec3 phos = vec3(%(PR).4f, %(PG).4f, %(PB).4f);
    vec3 tinted = phos * l;
    vec3 out_col = mix(tinted, tinted * col, %(PHOS_HUE_KEEP).4f);
    out_col *= 1.0 - %(PHOS_VIGNETTE).4f * r2 * 2.2;
    frag = vec4(clamp(out_col, 0.0, 1.0), 1.0);
}
""" % {"PNAME": name, "PHOS_BOW": PHOS_BOW,
       "PHOS_LINE_PERIOD": PHOS_LINE_PERIOD,
       "PHOS_LINE_DEPTH": PHOS_LINE_DEPTH,
       "PHOS_MOIRE_SPEED": PHOS_MOIRE_SPEED,
       "PHOS_MOIRE_DEPTH": PHOS_MOIRE_DEPTH,
       "PHOS_GLOW_BOOST": PHOS_GLOW_BOOST,
       "PHOS_GLOW_BIAS": PHOS_GLOW_BIAS,
       "PHOS_HUE_KEEP": PHOS_HUE_KEEP,
       "PHOS_VIGNETTE": PHOS_VIGNETTE,
       "PR": r, "PG": g, "PB": b}


# ---- PIXELATE family ---------------------------------------------------
# Square-cell pixelation. uv is floored to a grid so the whole cell
# shares one sample — texture-cache friendly. Grid is expressed in
# CELLS ACROSS THE WIDEST AXIS so cells stay square at any aspect
# ratio. Texture samples per pixel: 1 for every filter in this family.

def _pixel_grid_uv(uv_expr, cells):
    """Shared GLSL snippet: quantize uv to a square grid of `cells`
    cells across the widest screen axis; yields vec2 cell_uv."""
    return """    vec2 aspect = u_res / max(u_res.x, u_res.y);
    vec2 grid = vec2(%(cells).2f) * aspect;
    vec2 cell_uv = (floor(%(uv)s * grid) + 0.5) / grid;
""" % {"cells": cells, "uv": uv_expr}


def _pixelate_frag():
    """Classic pixelation, 120 cells. 1 texture sample."""
    return """#version 330
""" + _HEADER + """
// PIXELATE — square-cell pixelation. 1 texture sample.
void main() {
%(GRID)s    vec3 col = texture(u_tex, cell_uv).rgb;
    frag = vec4(col, 1.0);
}
""" % {"GRID": _pixel_grid_uv("v_uv", PIX_CELLS)}


def _pixel_deep_frag():
    """Chunky low-res look (48-cell grid), slight posterize to
    reinforce the low-bitrate feel. 1 texture sample."""
    return """#version 330
""" + _HEADER + """
// PIXEL DEEP — chunky 48-cell pixelation. 1 texture sample.
void main() {
%(GRID)s    vec3 col = texture(u_tex, cell_uv).rgb;
    col = floor(col * 8.0 + 0.5) / 8.0;
    frag = vec4(clamp(col, 0.0, 1.0), 1.0);
}
""" % {"GRID": _pixel_grid_uv("v_uv", PIX_DEEP_CELLS)}


def _pixel_crt_frag():
    """Pixelation + LED-grid overlay: cell centres lit, borders
    darkened — fake big-pixel LED screen. 1 texture sample."""
    return """#version 330
""" + _HEADER + """
// PIXEL CRT — pixelation with LED-grid overlay. 1 texture sample.
void main() {
%(GRID)s    vec3 col = texture(u_tex, cell_uv).rgb;
    // distance from the cell centre, 0 at centre, 1 at cell edge
    vec2 from_center = fract(v_uv * grid) - 0.5;
    float d = max(abs(from_center.x), abs(from_center.y)) * 2.0;
    col *= 1.0 - %(GRID_MIX).4f * smoothstep(0.55, 1.0, d);
    frag = vec4(clamp(col, 0.0, 1.0), 1.0);
}
""" % {"GRID": _pixel_grid_uv("v_uv", PIX_CRT_CELLS),
       "GRID_MIX": PIX_GRID_MIX}


def _pixel_jump_frag():
    """Pixelation whose grid re-rolls at PIX_JUMP_HZ and jitters each
    cell's sample point by whole cells — broken-LED-wall energy,
    driven only by u_time. 1 texture sample."""
    return """#version 330
""" + _HEADER + """
// PIXEL JUMP — jittering pixel grid, re-rolls at PIX_JUMP_HZ.
// 1 texture sample.
void main() {
    float tick = floor(u_time * %(JUMP_HZ).2f);
    vec2 aspect = u_res / max(u_res.x, u_res.y);
    vec2 grid = vec2(%(CELLS).2f) * aspect;
    vec2 cell = floor(v_uv * grid);
    // per-tick pseudo-random whole-cell offset
    float ox = fhash(cell.x * 3.71 + cell.y * 7.13 + tick * 11.7) - 0.5;
    float oy = fhash(cell.x * 9.37 + cell.y * 2.19 + tick * 5.31) - 0.5;
    cell += floor(vec2(ox, oy) * %(JUMP_AMT).2f);
    vec2 cell_uv = (cell + 0.5) / grid;
    vec3 col = texture(u_tex, cell_uv).rgb;
    frag = vec4(col, 1.0);
}
""" % {"JUMP_HZ": PIX_JUMP_HZ, "CELLS": PIX_JITTER_CELLS,
       "JUMP_AMT": PIX_JUMP_AMT}


# ---- DUOTONE family ----------------------------------------------------
# Luminance is remapped onto a two-colour ramp: shadow colour at black,
# light colour at white. Single sample, single mix — effectively free.

def _duotone_frag(name, shadow, light):
    """Build one DUOTONE variant from shadow/light colours."""
    sr, sg, sb = shadow
    lr, lg, lb = light
    return """#version 330
""" + _HEADER + """
// DUOTONE-%(DNAME)s — two-colour luminance ramp. 1 texture sample.
void main() {
    vec3 col = texture(u_tex, v_uv).rgb;
    float l = clamp(flum(col) * %(CONTRAST).4f, 0.0, 1.0);
    vec3 duo = mix(vec3(%(SR).4f, %(SG).4f, %(SB).4f),
                   vec3(%(LR).4f, %(LG).4f, %(LB).4f), l);
    frag = vec4(duo, 1.0);
}
""" % {"DNAME": name, "CONTRAST": DUO_CONTRAST,
       "SR": sr, "SG": sg, "SB": sb, "LR": lr, "LG": lg, "LB": lb}


# ---- HALFTONE ----------------------------------------------------------
# Rotated dot screen, like a print halftone: uv is rotated by
# HALF_ANGLE, dots sit on a HALF_DOT_PITCH grid, dot radius follows
# luminance. Ink/paper colours replace the image. 1 texture sample.

def _halftone_frag():
    return """#version 330
""" + _HEADER + """
// HALFTONE — rotated print-dot screen. 1 texture sample.
void main() {
    // rotate uv onto the halftone screen
    float ca = cos(%(ANG).4f), sa = sin(%(ANG).4f);
    vec2 ruv = mat2(ca, -sa, sa, ca) * v_uv;
    vec3 col = texture(u_tex, v_uv).rgb;
    float l = clamp(flum(col), 0.0, 1.0);
    // cell-local position, aspect-corrected so dots stay round
    vec2 pitch = vec2(%(PITCH).2f) * (u_res / max(u_res.x, u_res.y));
    vec2 local = fract(ruv * u_res / pitch) - 0.5;
    float d = length(local);
    // dot radius from luminance: dark = big dot
    float radius = sqrt(1.0 - l) * 0.5;
    float dot_mask = 1.0 - smoothstep(radius - 0.18, radius + 0.18, d);
    vec3 printed = mix(vec3(%(PPR).4f, %(PPG).4f, %(PPB).4f),
                       vec3(%(IR).4f, %(IG).4f, %(IB).4f), dot_mask);
    // blend over the original frame so colour shows through
    frag = vec4(mix(col, printed, %(MIX).4f), 1.0);
}
""" % {"ANG": HALF_ANGLE, "PITCH": HALF_DOT_PITCH,
       "IR": HALF_INK[0], "IG": HALF_INK[1], "IB": HALF_INK[2],
       "PPR": HALF_PAPER[0], "PPG": HALF_PAPER[1], "PPB": HALF_PAPER[2],
       "MIX": HALF_MIX}


# ---- GLOW --------------------------------------------------------------
# Cheap bloom: a 4-tap ring at GLOW_RADIUS approximates a blur of the
# bright pass; bloom is added back over the base colour. Texture
# samples per pixel: 5 (centre + 4 ring taps) — constant, no loops.

def _glow_frag():
    return """#version 330
""" + _HEADER + """
// GLOW — 4-tap ring bloom. 5 texture samples, no loops.
void main() {
    vec2 texel = %(RAD).2f / u_res;
    // 45-degree ring: 4 diagonal taps approximate a round blur
    vec3 bloom = vec3(0.0);
    bloom += texture(u_tex, v_uv + vec2( 1.0,  1.0) * texel).rgb;
    bloom += texture(u_tex, v_uv + vec2(-1.0,  1.0) * texel).rgb;
    bloom += texture(u_tex, v_uv + vec2( 1.0, -1.0) * texel).rgb;
    bloom += texture(u_tex, v_uv + vec2(-1.0, -1.0) * texel).rgb;
    bloom *= 0.25;
    // bright pass on the blurred ring
    float bl = flum(bloom);
    bloom *= smoothstep(%(THRESH).4f, 1.0, bl);
    vec3 col = texture(u_tex, v_uv).rgb;
    frag = vec4(clamp(col + bloom * %(GAIN).4f, 0.0, 1.0), 1.0);
}
""" % {"RAD": GLOW_RADIUS, "THRESH": GLOW_THRESH, "GAIN": GLOW_GAIN}


# ---- CHROMATIC WAVE ----------------------------------------------------
# RGB channels separate and converge in a slow breathing wave; the
# split direction rotates so fringes sweep around the frame. 3 samples.

def _chroma_wave_frag():
    return """#version 330
""" + _HEADER + """
// CHROMATIC WAVE — breathing RGB separation. 3 texture samples.
void main() {
    float t = u_time * %(HZ).4f * 6.2831853;
    // split distance breathes 0..1; direction slowly rotates
    float amt = (0.5 + 0.5 * sin(t)) * %(SPLIT).5f;
    vec2 dir = vec2(cos(t * 0.31), sin(t * 0.31));
    vec3 col;
    col.r = texture(u_tex, v_uv + dir * amt).r;
    col.g = texture(u_tex, v_uv).g;
    col.b = texture(u_tex, v_uv - dir * amt).b;
    frag = vec4(col, 1.0);
}
""" % {"HZ": CW_WAVE_HZ, "SPLIT": CW_SPLIT}


# ---- TRITONE family ------------------------------------------------------
# Threshold with more rungs: luminance is divided into 4 hard bands and
# each band snaps to one chosen palette colour (bottom..top). Unlike
# POSTERIZE the palette is designed, not derived from the image.
# Single sample, no loops.

def _tritone_frag(name, c0, c1, c2, c3):
    """Build one TRITONE variant: 4 hard luma bands mapping to
    c0 (darkest) .. c3 (brightest)."""
    lut = {}
    for i, col in enumerate((c0, c1, c2, c3)):
        lut["R%dr" % i] = "%.4f" % col[0]
        lut["G%dg" % i] = "%.4f" % col[1]
        lut["B%db" % i] = "%.4f" % col[2]
    return """#version 330
""" + _HEADER + """
// TRITONE-%(NAME)s — 4-band palette ladder. 1 texture sample.
void main() {
    vec3 col = texture(u_tex, v_uv).rgb;
    float l = clamp(flum(col) * %(CONTRAST).4f, 0.0, 0.999);
    float band = floor(l * 4.0);            // 0..3 hard bands
    vec3 out_col = vec3(0.0);
    if (band < 0.5)      out_col = vec3(%(R0r)s, %(G0g)s, %(B0b)s);
    else if (band < 1.5) out_col = vec3(%(R1r)s, %(G1g)s, %(B1b)s);
    else if (band < 2.5) out_col = vec3(%(R2r)s, %(G2g)s, %(B2b)s);
    else                 out_col = vec3(%(R3r)s, %(G3g)s, %(B3b)s);
    frag = vec4(out_col, 1.0);
}
""" % dict(lut, NAME=name, CONTRAST=TRI_CONTRAST)


# ---- SOLARIZE ----------------------------------------------------------
# Classic darkroom Sabattier effect: channels whose luminance sits above
# SOLAR_POINT flip to their inverse — bright areas turn ghostly. A
# visualizer keeps its shape but highlights blow out to silvery.
# 1 texture sample.

def _solarize_frag():
    return """#version 330
""" + _HEADER + """
// SOLARIZE — inverted highlights (Sabattier effect). 1 texture sample.
void main() {
    vec3 col = texture(u_tex, v_uv).rgb;
    vec3 flipped = vec3(1.0) - col;
    // 1 where luminance is at or below the flip point
    float below = 1.0 - step(%(POINT).4f, flum(col));
    frag = vec4(mix(flipped, col, below), 1.0);
}
""" % {"POINT": SOLAR_POINT}


# ---- THERMAL -----------------------------------------------------------
# Fake infrared camera: luminance mapped onto a cold->hot heat ramp
# (deep blue -> violet -> orange -> yellow-white). Very striking on
# visualizers. 1 texture sample.

def _thermal_frag():
    return """#version 330
""" + _HEADER + """
// THERMAL — infrared heat-map ramp. 1 texture sample.
vec3 heat_ramp(float t) {
    t = clamp(t, 0.0, 1.0);
    vec3 c0 = vec3(0.00, 0.02, 0.20);   // deep cold blue
    vec3 c1 = vec3(0.35, 0.05, 0.65);   // violet
    vec3 c2 = vec3(1.00, 0.30, 0.05);   // orange
    vec3 c3 = vec3(1.00, 0.95, 0.60);   // yellow-white
    if (t < 0.33)      return mix(c0, c1, t / 0.33);
    else if (t < 0.66) return mix(c1, c2, (t - 0.33) / 0.33);
    else               return mix(c2, c3, (t - 0.66) / 0.34);
}
void main() {
    vec3 col = texture(u_tex, v_uv).rgb;
    float l = clamp(flum(col) * %(GAIN).4f, 0.0, 1.0);
    frag = vec4(heat_ramp(l), 1.0);
}
""" % {"GAIN": THRM_GAIN}


# ---- NEON EDGE ---------------------------------------------------------
# Iconic neon-outline look: a 3x3 sobel operator on luminance, edges
# glow in a neon colour over black. Texture samples per pixel: 9
# (constant taps, emitted by Python, no dynamic loops).

def _neon_edge_frag(edge_rgb):
    """Build one NEON EDGE variant. edge_rgb = (r, g, b) neon colour."""

    def sobel_lines(kernel_dx):
        """kernel_dx=True emits the x-gradient taps, else y-gradient."""
        lines = []
        for dy in (-1, 0, 1):
            for dx in (-1, 0, 1):
                if kernel_dx:
                    w = dx * (2 if dy == 0 else 1)
                else:
                    w = dy * (2 if dx == 0 else 1)
                if w == 0:
                    continue
                lines.append(
                    "    g%s += %.1f * lum(uv + vec2(%.1f, %.1f) * px);"
                    % ("x" if kernel_dx else "y", w,
                       dx * EDGE_SAMPLE, dy * EDGE_SAMPLE))
        return lines

    taps = "\n".join(sobel_lines(True) + sobel_lines(False))
    r, g, b = edge_rgb
    return """#version 330
""" + _HEADER + """
// NEON EDGE — sobel outline. 9 texture samples, constant taps.
float lum(vec2 uv) {
    return flum(texture(u_tex, uv).rgb);
}
void main() {
    vec2 uv = v_uv;
    vec2 px = vec2(%(SP).1f) / u_res;
    float gx = 0.0;
    float gy = 0.0;
%(TAPS)s
    float edge = clamp(length(vec2(gx, gy)) * %(GAIN).4f, 0.0, 1.0);
    // neon colour; a small floor keeps faint edges visible
    vec3 neon = vec3(%(NR).4f, %(NG).4f, %(NB).4f)
              * (edge + %(FADE).4f);
    frag = vec4(neon, 1.0);
}
""" % {"SP": EDGE_SAMPLE, "TAPS": taps, "GAIN": EDGE_GAIN,
       "NR": r, "NG": g, "NB": b, "FADE": EDGE_FADE}


# ---- CROSSHATCH --------------------------------------------------------
# Engraving/print crosshatch, sibling of HALFTONE: luminance decides how
# many rotated screens of parallel hatch lines are drawn — darkest areas
# get all 4 crossing screens, brightest get none. 1 texture sample.

def _crosshatch_frag():
    def line_test(coord_expr):
        # pitch pre-baked as a GLSL literal; coord stays scalar so the
        # result feeds scalar max() cleanly
        band = ("smoothstep(%.4f, %.4f, abs(fract(%s * u_res.x / %.2f) - 0.5))"
                % (0.10 - (0.04 + HATCH_SOFT), 0.10 + (0.04 + HATCH_SOFT),
                   coord_expr, HATCH_PITCH))
        return "(1.0 - %s)" % band

    l1 = line_test("ruv.x")
    l2 = line_test("ruv.y")
    l3 = line_test("(ruv.x + ruv.y) * 0.7071068")
    l4 = line_test("(ruv.x - ruv.y) * 0.7071068")
    return """#version 330
""" + _HEADER + """
// CROSSHATCH — engraving line shading. 1 texture sample.
void main() {
    vec3 col = texture(u_tex, v_uv).rgb;
    float l = clamp(flum(col), 0.0, 1.0);
    float ca = cos(%(ANG).4f), sa = sin(%(ANG).4f);
    vec2 ruv = mat2(ca, -sa, sa, ca) * v_uv;
    vec2 pitch = vec2(%(PITCH).2f) * (u_res / max(u_res.x, u_res.y));
    // each darkness level adds one screen of lines; darkest sees all 4
    float ink = 0.0;
    if (l < 0.90) ink = max(ink, %(L1)s);
    if (l < 0.70) ink = max(ink, %(L2)s);
    if (l < 0.50) ink = max(ink, %(L3)s);
    if (l < 0.30) ink = max(ink, %(L4)s);
    vec3 printed = mix(vec3(%(PPR).4f, %(PPG).4f, %(PPB).4f),
                       vec3(%(IR).4f, %(IG).4f, %(IB).4f), ink);
    // blend over the original frame so colour shows through
    frag = vec4(mix(col, printed, %(MIX).4f), 1.0);
}
""" % {"ANG": HALF_ANGLE, "PITCH": HATCH_PITCH,
       "L1": l1, "L2": l2, "L3": l3, "L4": l4,
       "IR": HATCH_INK[0], "IG": HATCH_INK[1], "IB": HATCH_INK[2],
       "PPR": HATCH_PAPER[0], "PPG": HATCH_PAPER[1], "PPB": HATCH_PAPER[2],
       "MIX": HATCH_MIX}


# ---- GLITCH family -----------------------------------------------------
# Corruption-style effects that dice and displace the frame itself, as
# distinct from the VHS family (which degrades in place). All animation
# derives from u_time via integer ticks so looks re-roll at a fixed
# cadence; no per-frame Python work. Texture samples per pixel: 1 for
# every filter in this family.

GLIT_SLICE_HZ = 1.1      # DATAMOSH slice layout re-roll cadence (per sec)
GLIT_SLICES = 9.0        # DATAMOSH horizontal band count (thinner slices)
GLIT_SHIFT = 0.018       # DATAMOSH max slice displacement (uv fraction)
GLIT_STEAL = 0.10        # DATAMOSH max vertical steal distance
BIT_TICK_HZ = 3.0        # BIT GLITCH on/off tick cadence (per sec)
BIT_BANDS = 22.0         # BIT GLITCH candidate horizontal bands (thinner)
BIT_LEVELS = 14.0        # BIT GLITCH quantization steps per channel (subtle)
BIT_SHIFT = 0.010        # BIT GLITCH max band displacement
BIT_NOISE = 0.06         # BIT GLITCH speckle strength in bad bands
# TEAR STORM — intentionally light: rare, shallow tears
STORM_TEAR_HZ = 1.5      # tear decision ticks per second
STORM_TEAR_AMP = 0.025   # max sideways shove of a torn row block
STORM_JITTER = 0.0015    # baseline per-line wobble
STORM_NOISE = 0.03       # faint static dust

def _datamosh_frag():
    """Horizontal slices shove sideways; some steal content from
    elsewhere in the frame. Pure displacement, no overlay corruption.
    1 sample."""
    return """#version 330
""" + _HEADER + """
// DATAMOSH — sliced displacement + stolen blocks. 1 texture sample.
void main() {
    float t = floor(u_time * %(SLICE_HZ).2f);
    // most ticks are quiet; corruption breathes in occasionally
    float mosh_on = step(0.70, fhash(t * 3.71));
    // slice this row belongs to
    float si = floor(v_uv.y * %(SLICES).1f);
    // per-slice sideways shove, re-rolled each tick
    float sx = (fhash(si * 7.31 + t * 13.7) - 0.5)
             * %(SHIFT).4f * mosh_on;
    // a smaller subset of slices steals content from elsewhere
    float steal = step(0.88, fhash(si * 3.13 + t * 5.19)) * mosh_on;
    float sy = (fhash(si * 9.17 + t * 2.33) - 0.5) * %(STEAL).4f;
    vec2 uv = v_uv + vec2(sx, sy * steal);
    vec3 col = texture(u_tex, uv).rgb;
    frag = vec4(clamp(col, 0.0, 1.0), 1.0);
}
""" % {"SLICE_HZ": GLIT_SLICE_HZ, "SLICES": GLIT_SLICES,
       "SHIFT": GLIT_SHIFT, "STEAL": GLIT_STEAL}


def _bit_glitch_frag():
    """Bit-crushed frame; on glitch ticks random bands get channel
    swaps, displacement and dither speckle. 1 texture sample."""
    return """#version 330
""" + _HEADER + """
// BIT GLITCH — bit-crush + band corruption ticks. 1 texture sample.
void main() {
    float t = floor(u_time * %(TICK_HZ).2f);
    // most ticks are quiet; corruption breathes in occasionally
    float crash = step(0.82, fhash(t * 4.7));
    // bit crush, always on — gentle low-bitrate texture
    vec3 col = texture(u_tex, v_uv).rgb;
    col = floor(col * %(LEVELS).1f + 0.5) / %(LEVELS).1f;
    // candidate band and whether this band is corrupted this tick
    float band = floor(v_uv.y * %(BANDS).1f);
    float band_bad = step(0.78, fhash(band * 7.77 + t * 11.3)) * crash;
    // sideways shove inside bad bands
    float sx = (fhash(band * 5.19 + t * 3.41) - 0.5) * %(SHIFT).4f
             * band_bad;
    col = texture(u_tex, v_uv + vec2(sx, 0.0)).rgb;
    col = floor(col * %(LEVELS).1f + 0.5) / %(LEVELS).1f;
    // channel swap: direction re-rolled per band per tick
    float sw = fhash(band * 2.31 + t * 6.13);
    // slight channel shear instead of a full swap: each channel gets a
    // slightly different sample offset inside bad bands
    vec3 sheared;
    sheared.r = texture(u_tex, v_uv + vec2(sx - 0.004, 0.0)).r;
    sheared.g = texture(u_tex, v_uv + vec2(sx, 0.0)).g;
    sheared.b = texture(u_tex, v_uv + vec2(sx + 0.004, 0.0)).b;
    sheared = floor(sheared * %(LEVELS).1f + 0.5) / %(LEVELS).1f;
    col = mix(col, sheared, band_bad);
    // faint dither speckle in bad bands
    float n = fhash(band * 13.7 + v_uv.x * 91.0 + t * 17.3);
    col += (n - 0.5) * %(NOISE).4f * band_bad;
    frag = vec4(clamp(col, 0.0, 1.0), 1.0);
}
""" % {"TICK_HZ": BIT_TICK_HZ, "LEVELS": BIT_LEVELS,
       "BANDS": BIT_BANDS, "SHIFT": BIT_SHIFT, "NOISE": BIT_NOISE}


def _tear_storm_frag():
    """Light-touch tear effect: two shallow tracking tears on a slow
    cadence plus a whisper of line jitter and static dust.
    1 texture sample."""
    return """#version 330
""" + _HEADER + """
// TEAR STORM — light tracking tears. 1 texture sample.
void main() {
    float line = floor(v_uv.y * u_res.y);
    // baseline wobble, very quiet
    float jit = (fhash(line * 7.91) - 0.5) * %(JITTER).5f;
    // tear 1: slower cadence, wide band
    float t1 = step(0.88, fhash(floor(u_time * %(HZ).2f)));
    float y1 = fhash(floor(u_time * %(HZ).2f) * 3.71);
    float in1 = smoothstep(0.04, 0.0, abs(v_uv.y - y1)) * t1;
    // tear 2: offset cadence so the two rarely fire together
    float t2 = step(0.90, fhash(floor(u_time * %(HZ).2f) + 17.0));
    float y2 = fhash((floor(u_time * %(HZ).2f) + 17.0) * 7.13);
    float in2 = smoothstep(0.03, 0.0, abs(v_uv.y - y2)) * t2;
    float shove = (fhash(line * 5.13 + u_time * 11.0) - 0.5)
                * %(AMP).4f * (in1 + in2);
    vec2 uv = v_uv + vec2(jit + shove, 0.0);
    vec3 col = texture(u_tex, uv).rgb;
    // faint static dust everywhere, slightly heavier inside tears
    float n = fhash(line * 13.7 + v_uv.x * 91.0
                    + floor(u_time * 60.0) * 7.3);
    col += (n - 0.5) * %(NOISE).4f * (1.0 + 2.0 * (in1 + in2));
    frag = vec4(clamp(col, 0.0, 1.0), 1.0);
}
""" % {"HZ": STORM_TEAR_HZ, "AMP": STORM_TEAR_AMP,
       "JITTER": STORM_JITTER, "NOISE": STORM_NOISE}


# ---- BLUR family -------------------------------------------------------
# Multi-tap smoothing. Most expensive filters in the file alongside
# GLOW/NEON EDGE but still constant-tap, no loops.

BLUR_RADIUS = 1.5        # BLUR tap spacing in pixels
SOFT_RADIUS = 3.0        # SOFT FOCUS ring spacing in pixels
SOFT_MIX = 0.55          # how much of the blur shows through

def _blur_frag():
    """3x3 gaussian approximation. 9 texture samples, constant taps."""
    return """#version 330
""" + _HEADER + """
// BLUR — 3x3 gaussian. 9 texture samples, no loops.
void main() {
    vec2 texel = %(RAD).2f / u_res;
    vec3 acc = vec3(0.0);
    acc += texture(u_tex, v_uv + vec2(-1.0, -1.0) * texel).rgb * 1.0;
    acc += texture(u_tex, v_uv + vec2( 0.0, -1.0) * texel).rgb * 2.0;
    acc += texture(u_tex, v_uv + vec2( 1.0, -1.0) * texel).rgb * 1.0;
    acc += texture(u_tex, v_uv + vec2(-1.0,  0.0) * texel).rgb * 2.0;
    acc += texture(u_tex, v_uv).rgb * 4.0;
    acc += texture(u_tex, v_uv + vec2( 1.0,  0.0) * texel).rgb * 2.0;
    acc += texture(u_tex, v_uv + vec2(-1.0,  1.0) * texel).rgb * 1.0;
    acc += texture(u_tex, v_uv + vec2( 0.0,  1.0) * texel).rgb * 2.0;
    acc += texture(u_tex, v_uv + vec2( 1.0,  1.0) * texel).rgb * 1.0;
    frag = vec4(acc / 16.0, 1.0);
}
""" % {"RAD": BLUR_RADIUS}


def _soft_focus_frag():
    """Dreamy lens: wide-radius blur mixed over the untouched centre.
    9 texture samples, constant taps."""
    return """#version 330
""" + _HEADER + """
// SOFT FOCUS — dreamy lens diffusion. 9 texture samples, no loops.
void main() {
    vec2 texel = %(RAD).2f / u_res;
    vec3 acc = vec3(0.0);
    acc += texture(u_tex, v_uv + vec2(-1.0, -1.0) * texel).rgb * 1.0;
    acc += texture(u_tex, v_uv + vec2( 0.0, -1.0) * texel).rgb * 2.0;
    acc += texture(u_tex, v_uv + vec2( 1.0, -1.0) * texel).rgb * 1.0;
    acc += texture(u_tex, v_uv + vec2(-1.0,  0.0) * texel).rgb * 2.0;
    acc += texture(u_tex, v_uv).rgb * 4.0;
    acc += texture(u_tex, v_uv + vec2( 1.0,  0.0) * texel).rgb * 2.0;
    acc += texture(u_tex, v_uv + vec2(-1.0,  1.0) * texel).rgb * 1.0;
    acc += texture(u_tex, v_uv + vec2( 0.0,  1.0) * texel).rgb * 2.0;
    acc += texture(u_tex, v_uv + vec2( 1.0,  1.0) * texel).rgb * 1.0;
    vec3 blurred = acc / 16.0;
    vec3 col = texture(u_tex, v_uv).rgb;
    frag = vec4(mix(col, blurred, %(MIX).4f), 1.0);
}
""" % {"RAD": SOFT_RADIUS, "MIX": SOFT_MIX}


# (name, fragment source). Index 0 MUST be the passthrough sentinel —
# the app skips the filter pass entirely for it.
FILTERS = [
    ("NONE",         None),
    ("CRT",          _crt_frag()),
    ("CRT MONO",     _crt_mono_frag()),
    ("CRT ARCADE",   _crt_arcade_frag()),
    ("VHS",          _vhs_frag()),
    ("VHS DMG",      _vhs_dmg_frag()),
    ("VHS LINE",     _vhs_line_frag()),
    # glitch family (displacement corruption, distinct from VHS damage)
    ("DATAMOSH",     _datamosh_frag()),
    ("BIT GLITCH",   _bit_glitch_frag()),
    ("TEAR STORM",   _tear_storm_frag()),
    ("GRAYSCALE",    _grayscale_frag()),
    ("SEPIA",        _sepia_frag()),
    ("THRESHOLD",    _threshold_frag()),
    ("POSTERIZE",    _posterize_frag()),
    ("WARM FILM",    _warm_frag()),
    ("INVERT",       _invert_frag()),
    # phosphor monochrome terminal family
    ("PHOS GREEN",   _phosphor_frag("GREEN", (0.15, 1.0, 0.30))),
    ("PHOS AMBER",   _phosphor_frag("AMBER", (1.0, 0.62, 0.12))),
    ("PHOS RED",     _phosphor_frag("RED", (1.0, 0.16, 0.10))),
    ("PHOS BLUE",    _phosphor_frag("BLUE", (0.25, 0.70, 1.0))),
    ("PHOS WHITE",   _phosphor_frag("WHITE", (0.92, 0.98, 1.0))),
    # pixelate family
    ("PIXELATE",     _pixelate_frag()),
    ("PIXEL DEEP",   _pixel_deep_frag()),
    ("PIXEL CRT",    _pixel_crt_frag()),
    ("PIXEL JUMP",   _pixel_jump_frag()),
    # duotone family (add variants by extending this generator call)
    ("DUO MINT",     _duotone_frag("MINT", (0.02, 0.09, 0.07),
                                   (0.55, 1.0, 0.80))),
    ("DUO INFERNO",  _duotone_frag("INFERNO", (0.05, 0.01, 0.02),
                                   (1.0, 0.45, 0.10))),
    ("DUO CYBER",    _duotone_frag("CYBER", (0.03, 0.01, 0.10),
                                   (0.35, 0.95, 1.0))),
    # tritone family: threshold with a designed 4-colour palette
    ("TRI VICE",     _tritone_frag("VICE", (0.05, 0.02, 0.15),
                                   (0.45, 0.10, 0.65),
                                   (1.00, 0.30, 0.55),
                                   (1.00, 0.90, 0.45))),
    ("TRI ACID",     _tritone_frag("ACID", (0.02, 0.06, 0.04),
                                   (0.00, 0.55, 0.25),
                                   (0.60, 1.00, 0.10),
                                   (0.95, 1.00, 0.55))),
    ("TRI THERMAL",  _tritone_frag("THERMAL", (0.00, 0.02, 0.20),
                                   (0.35, 0.05, 0.65),
                                   (1.00, 0.30, 0.05),
                                   (1.00, 0.95, 0.60))),
    ("TRI ICE",      _tritone_frag("ICE", (0.01, 0.03, 0.08),
                                   (0.05, 0.25, 0.45),
                                   (0.30, 0.75, 1.00),
                                   (0.90, 0.98, 1.00))),
    ("TRI GOLD",     _tritone_frag("GOLD", (0.08, 0.04, 0.01),
                                   (0.55, 0.30, 0.05),
                                   (1.00, 0.65, 0.10),
                                   (1.00, 0.92, 0.60))),
    ("TRI POISON",   _tritone_frag("POISON", (0.02, 0.05, 0.02),
                                   (0.00, 0.35, 0.20),
                                   (0.40, 0.90, 0.15),
                                   (0.90, 1.00, 0.80))),
    ("TRI EMBER",    _tritone_frag("EMBER", (0.06, 0.01, 0.01),
                                   (0.55, 0.05, 0.05),
                                   (1.00, 0.40, 0.05),
                                   (1.00, 0.85, 0.30))),
    ("SOLARIZE",     _solarize_frag()),
    ("THERMAL",      _thermal_frag()),
    ("NEON EDGE",    _neon_edge_frag((0.20, 1.0, 0.85))),
    ("NEON EDGE PINK", _neon_edge_frag((1.0, 0.25, 0.65))),
    ("HALFTONE",     _halftone_frag()),
    ("CROSSHATCH",   _crosshatch_frag()),
    ("GLOW",         _glow_frag()),
    # blur family
    ("BLUR",         _blur_frag()),
    ("SOFT FOCUS",   _soft_focus_frag()),
    ("CHROMA WAVE",   _chroma_wave_frag()),
]


def filter_name(index):
    """Safe display name for a filter index."""
    if 0 <= index < len(FILTERS):
        return FILTERS[index][0]
    return "NONE"
