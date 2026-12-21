# pyvis/constants.py
# Shared constants, part-type catalog, built-in visualizations, and the
# startup dedupe logic that purges stale built-in JSON files.
#
# BUILTIN REGISTRATION: to add a builtin scene, append ONE dict to
# BUILTINS. The JSON filename is DERIVED from the list position and the
# dict's "stem" key (falls back to snake_case of "name"). "stem" lets
# a builtin keep its historical filename when the display name doesn't
# map to it — never rename an existing stem, or persisted
# per-visualization settings shift. APPEND ONLY: do not reorder or
# insert, indexes are user-visible.

import os, sys, json, re
import json
import re

APP_NAME = "dazzle"
try:
    from ._version import APP_VERSION   # stamped from git tag at build time
except ImportError:
    APP_VERSION = "1.0.4-alpha"         # dev default: untagged source checkouts

# FROZEN PATH POLICY: in a PyInstaller build __file__ points inside the
# bundle, so ROOT_DIR is derived from sys.executable there.
#
# DATA_DIR: where ALL user-writable files live (settings.json,
# scene_settings.json, visualizations/, screenshots/,
# exported_settings/, user plugins). Per-platform:
#   Windows (frozen): beside the exe — portable idiom, per-user
#     install dir is writable, users know where their files are.
#   macOS (.app bundle): ~/Library/Application Support/dazzle — the
#     bundle is a sealed, codesigned unit; writing inside it breaks
#     the seal (Gatekeeper "damaged") and the contents are wiped on
#     every app update. This is the platform-standard per-user data
#     location.
#   Linux + source checkouts: ~/.local/share/dazzle (XDG_DATA_HOME
#     honored) — an AppImage's extraction dir is a tmpfs that vanishes
#     on reboot, and dev checkouts must not scatter runtime state into
#     the repo.
_home = os.path.expanduser("~")
if sys.platform == "darwin":
    DATA_DIR = os.path.join(_home, "Library", "Application Support",
                            "dazzle")
elif sys.platform == "win32" and getattr(sys, "frozen", False):
    DATA_DIR = os.path.dirname(os.path.abspath(sys.executable))
else:
    _xdg = os.environ.get("XDG_DATA_HOME")
    if not _xdg or not os.path.isabs(_xdg):
        _xdg = os.path.join(_home, ".local", "share")
    DATA_DIR = os.path.join(_xdg, "dazzle")

VIS_DIR = os.path.join(DATA_DIR, "visualizations")
USER_FONTS_DIR = os.path.join(DATA_DIR, "user_fonts")
SETTINGS_PATH = os.path.join(DATA_DIR, "settings.json")
SCENE_SETTINGS_PATH = os.path.join(DATA_DIR, "scene_settings.json")

# How long a plain digit must be held before the tap becomes a SAVE
# instead of a LOAD. Raised from 1.5s to 0.5s when load moved to
# key-release.
LONG_PRESS_SAVE_SECONDS = 0.5

# ---- audio ----
SAMPLE_RATE = 48000
BLOCK = 512
FFT_SIZE = 2048
N_BANDS = 32
N_GROUPS = 5
GROUP_SLICES = [(0, 6), (6, 12), (12, 19), (19, 25), (25, 32)]
GROUP_NAMES = ["SUB/BASS", "LOW-MID ", "MID     ", "HIGH-MID", "TREBLE  "]

# ---- editor defaults (persisted in settings.json) ----
DEFAULT_EDITOR_SPLIT = 0.62
DEFAULT_EDITOR_FONT_SIZE = 11

# ---- etch-a-sketch ----
ETCH_AUTO_INTERVAL = 1.0    # seconds between trickle-refill checks
ETCH_TARGET_MIN = 7         # keep the flock near the slot cap
ETCH_EMIT_TIME = 30.0
ETCH_FADE_TIME = 45.0       # minimum lifetime before retire (staggered +0-30s)
ETCH_FADE_OUT = 5.0         # fade window at the end of emission

# ---- visualization schema ----
MAX_PARTS = 16

PART_TYPES = ["core", "ring", "spiral", "streaks", "plasma", "sparks",
              "petals", "shell"]

PARAM_SPEC = {
    "core":    [("radius", 0.5, 15.0, 5.0), ("gain", 0.0, 5.0, 2.0)],
    "ring":    [("dist", 0.0, 0.8, 0.30), ("thickness", 0.005, 0.2, 0.05),
                ("gain", 0.0, 5.0, 2.5)],
    "spiral":  [("arms", 1.0, 12.0, 3.0), ("tightness", 0.5, 12.0, 6.0),
                ("gain", 0.0, 5.0, 1.5)],
    "streaks": [("count", 2.0, 24.0, 14.0), ("sharpness", 1.0, 12.0, 6.0),
                ("gain", 0.0, 5.0, 2.0)],
    "plasma":  [("scale", 0.5, 8.0, 2.5), ("speed", 0.2, 4.0, 1.0),
                ("gain", 0.0, 5.0, 1.0)],
    "sparks":  [("density", 0.90, 0.999, 0.985), ("gain", 0.0, 5.0, 2.5)],
    "petals":  [("count", 2.0, 12.0, 5.0), ("sharpness", 1.0, 10.0, 3.0),
                ("gain", 0.0, 5.0, 1.5)],
    "shell":   [("dist", 0.0, 0.9, 0.60), ("thickness", 0.005, 0.2, 0.05),
                ("gain", 0.0, 5.0, 2.0)],
}

NEW_TEMPLATE = {
    "name": "New Visualization",
    "scene": "tunnel",
    "params": {"speed": 1.0, "hue": 0.55, "complexity": 0.5, "glow": 1.0},
}

BUILTINS = [
    # ---- procedural scenes ----
    {"name": "Hyper Tunnel", "scene": "tunnel",
     "stem": "hyper_tunnel",
     "params": {"speed": 1.0, "hue": 0.55, "complexity": 0.5, "glow": 0.8}},
    {"name": "Comet Lines", "scene": "comets",
     "params": {"speed": 1.0, "hue": 0.60, "complexity": 0.5, "glow": 1.2}},
    {"name": "Laser Show", "scene": "laser_show",
     "params": {"speed": 1.0, "hue": 0.60, "complexity": 0.5, "glow": 1.2}},
    {"name": "Spectral Lamp", "scene": "spectral_lamp",
     "params": {"speed": 1.0, "hue": 0.60, "complexity": 0.5, "glow": 1.2}},
    {"name": "Pipe Dreams", "scene": "pipes",
     "stem": "pipe_dreams",
     "params": {"speed": 1.0, "hue": 0.60, "complexity": 0.5, "glow": 1.2}},
    {"name": "Fractal Flight", "scene": "fractal",
     "params": {"speed": 1.0, "hue": 0.10, "complexity": 0.5, "glow": 1.2}},
    {"name": "Starfield Vortex", "scene": "starfield",
     "params": {"speed": 1.0, "hue": 0.60, "complexity": 0.5, "glow": 1.2}},
    {"name": "Nebula Lightshow", "scene": "lightshow",
     "params": {"speed": 1.0, "hue": 0.05, "complexity": 0.5, "glow": 1.1}},
    {"name": "Flying Stars", "scene": "flyingstars",
     "stem": "flying_stars",
     "params": {"speed": 1.0, "hue": 0.00, "complexity": 0.5, "glow": 1.2}},
    {"name": "Aurora Drift", "scene": "aurora",
     "params": {"speed": 1.0, "hue": 0.35, "complexity": 0.5, "glow": 1.2}},
    {"name": "Laser Rave", "scene": "laserrave",
     "params": {"speed": 1.0, "hue": 0.80, "complexity": 0.5, "glow": 1.2}},
    {"name": "Plasma Swirl", "scene": "swirl",
     "params": {"speed": 1.0, "hue": 0.35, "complexity": 0.5, "glow": 1.0}},
    {"name": "Vortex Storm", "scene": "vortexstorm",
     "stem": "vortex_storm_2",        # historical filename for slot 12
     "params": {"speed": 1.0, "hue": 0.75, "complexity": 0.5, "glow": 1.2}},
    {"name": "Nebula Ribbons", "scene": "ribbons",
     "params": {"speed": 1.0, "hue": 0.05, "complexity": 0.5, "glow": 1.1}},
    {"name": "Nebula Bloom", "scene": "bloom",
     "params": {"speed": 1.0, "hue": 0.10, "complexity": 0.5, "glow": 1.1}},
    {"name": "Plasma Warp", "scene": "plasmawarp",
     "stem": "plasma_warp",
     "params": {"speed": 1.0, "hue": 0.35, "complexity": 0.5, "glow": 1.0}},
    {"name": "Plasma Tide", "scene": "plasmatide",
     "stem": "plasma_tide",
     "params": {"speed": 1.0, "hue": 0.55, "complexity": 0.5, "glow": 1.0}},
    {"name": "Synthwave Drive", "scene": "synthwave",
     "stem": "synthwave_drive",
     "params": {"speed": 1.0, "hue": 0.85, "complexity": 0.5, "glow": 1.2}},
    {"name": "Sound Wave", "scene": "soundwave",
     "stem": "sound_wave",
     "params": {"speed": 1.0, "hue": 0.55, "complexity": 0.5, "glow": 1.2}},
    # ---- classic parts visuals ----
    {"name": "Kaleidoscope", "scene": "kaleidoscope",
     "warp": {"zoom": 0.99, "spin": 0.015, "pull": 0.0, "hue_rot": 0.01,
              "kaleido": 10.0},
     "parts": [
         {"band": 0, "type": "core", "hue": 0.00,
          "params": {"radius": 6.0, "gain": 5.0}},
         {"band": 1, "type": "petals", "hue": 0.25,
          "params": {"count": 5.0, "sharpness": 3.0, "gain": 5.0}},
         {"band": 2, "type": "streaks", "hue": 0.55,
          "params": {"count": 12.0, "sharpness": 5.0, "gain": 5.0}},
         {"band": 3, "type": "shell", "hue": 0.75,
          "params": {"dist": 0.70, "thickness": 0.06, "gain": 5.0}},
         {"band": 4, "type": "sparks", "hue": 0.00,
          "params": {"density": 0.975, "gain": 5.0}}]},
    {"name": "Big Brother", "scene": "bigbrother",
     "stem": "big_brother",
     "params": {"speed": 1.0, "hue": 0.85, "complexity": 0.5, "glow": 0.8},
     "parts": [
         {"band": 0, "type": "core", "hue": 0.00,
          "params": {"radius": 10.0, "gain": 5.0}},
         {"band": 1, "type": "ring", "hue": 0.18,
          "params": {"dist": 0.14, "thickness": 0.07, "gain": 5.0}},
         {"band": 2, "type": "ring", "hue": 0.38,
          "params": {"dist": 0.28, "thickness": 0.07, "gain": 5.0}},
         {"band": 3, "type": "ring", "hue": 0.60,
          "params": {"dist": 0.42, "thickness": 0.07, "gain": 5.0}},
         {"band": 4, "type": "ring", "hue": 0.82,
          "params": {"dist": 0.56, "thickness": 0.07, "gain": 5.0}}]},
    # {"name": "Vortex Storm (Classic)", "scene": "vortexstorm",
    #  "stem": "vortex_storm",          # historical filename for slot 21
    #  "params": {"speed": 1.0, "hue": 0.75, "complexity": 0.5, "glow": 1.0},
    #  "warp": {"zoom": 0.97, "spin": 0.0, "pull": 0.004, "hue_rot": 0.0,
    #           "kaleido": 0.0},
    #  "parts": [
    #      {"band": 0, "type": "core", "hue": 0.00,
    #       "params": {"radius": 8.0, "gain": 5.0}},
    #      {"band": 1, "type": "streaks", "hue": 0.40,
    #       "params": {"count": 14.0, "sharpness": 4.0, "gain": 5.0}},
    #      {"band": 2, "type": "spiral", "hue": 0.60,
    #       "params": {"arms": 3.0, "tightness": 5.0, "gain": 5.0}},
    #      {"band": 3, "type": "shell", "hue": 0.80,
    #       "params": {"dist": 0.55, "thickness": 0.08, "gain": 5.0}},
    #      {"band": 4, "type": "sparks", "hue": 0.00,
    #       "params": {"density": 0.98, "gain": 5.0}}]},
    {"name": "Black Hole", "scene": "blackhole",
     "stem": "black_hole",
     "params": {"speed": 0.8, "hue": 0.62, "complexity": 0.5, "glow": 1.0}},
    {"name": "Matrix", "scene": "matrix",
     "params": {"speed": 1.0, "hue": 0.33, "complexity": 0.5, "glow": 1.1}},
    {"name": "Dazzle", "scene": "dazzle",
     "params": {"speed": 1.0, "hue": 0.60, "complexity": 0.5, "glow": 1.1}},
    {"name": "Parametric Beats", "scene": "parametric",
     "params": {"speed": 1.0, "hue": 0.55, "complexity": 0.5, "glow": 1.2}},
    {"name": "The Storm", "scene": "storm",
     "stem": "storm",
     "params": {"speed": 1.0, "hue": 0.58, "complexity": 0.5, "glow": 1.0}},
    {"name": "Hypertube", "scene": "hypertube",
     "params": {"speed": 1.0, "hue": 0.58, "complexity": 0.5, "glow": 1.0}},
    {"name": "Color Bars", "scene": "colorbars",
     "stem": "colorbars",
     "params": {"speed": 1.0, "hue": 0.62, "complexity": 0.5, "glow": 1.1}},
    {"name": "Dots", "scene": "dots",
     "params": {"speed": 1.0, "hue": 0.70, "complexity": 0.5, "glow": 1.1}},
    {"name": "Digital Fire", "scene": "digitalfire",
     "params": {"speed": 1.0, "hue": 0.07, "complexity": 0.5, "glow": 1.2}},
    # ---- mode_scenes (newer-generation scenes, dazzle/scenes/mode_scenes) ----
    # Appended (never inserted) so existing builtinNN filenames stay
    # stable — see builtin_filename().
    {"name": "Etch", "scene": "etch",
     "stem": "etch",
     "params": {"speed": 1.0, "hue": 0.10, "complexity": 0.5, "glow": 1.0}},
    {"name": "Glassworks", "scene": "glassworks",
     "stem": "glassworks",
     "params": {"speed": 1.0, "hue": 0.10, "complexity": 0.5, "glow": 1.0}},
    {"name": "Solitaire", "scene": "solitaire",
     "stem": "solitaire",
     "params": {"speed": 1.0, "hue": 0.10, "complexity": 0.5, "glow": 1.0}},
    {"name": "Binary Star", "scene": "binary_star",
     "stem": "binary_star",
     "params": {"speed": 1.0, "hue": 0.55, "complexity": 0.5, "glow": 1.0}},
    {"name": "Glitter", "scene": "glitter",
     "stem": "glitter",
     "params": {"speed": 1.0, "hue": 0.11, "complexity": 0.5, "glow": 1.0}},
    {"name": "Big Bismuth", "scene": "bismuth",
     "stem": "bismuth",
     "params": {"speed": 1.0, "hue": 0.11, "complexity": 0.5, "glow": 1.0}},    
    {"name": "Tetri-Fall", "scene": "tetrifall",
     "stem": "tetrifall",
     "params": {"speed": 1.0, "hue": 0.11, "complexity": 0.5, "glow": 1.0}},
    {"name": "Etch 2", "scene": "etch2",
     "stem": "etch2",
     "params": {"speed": 1.0, "hue": 0.11, "complexity": 0.5, "glow": 1.0}},
    {"name": "Wireframe City", "scene": "wireframe_city",
     "stem": "wireframe_city",
     "params": {"speed": 1.0, "hue": 0.11, "complexity": 0.5, "glow": 1.0}},
    {"name": "Disco Ball", "scene": "disco",
     "stem": "disco",
     "params": {"speed": 1.0, "hue": 0.11, "complexity": 0.5, "glow": 1.0}},
    {"name": "Pac-Maze", "scene": "pacmaze",
     "stem": "pacmaze",
     "params": {"speed": 1.0, "hue": 0.11, "complexity": 0.5, "glow": 1.0}},
    {"name": "Rainfall", "scene": "rainfall",
     "stem": "rainfall",
     "params": {"speed": 1.0, "hue": 0.11, "complexity": 0.5, "glow": 1.0}},
    {"name": "Orbits", "scene": "orbits",
     "stem": "orbits",
     "params": {"speed": 1.0, "hue": 0.09, "complexity": 0.5, "glow": 1.0}},
]


def _slug(name):
    """'Nebula Lightshow' -> 'nebula_lightshow'; keeps digits, drops
    anything not alnum/underscore-safe."""
    s = re.sub(r"[^0-9A-Za-z]+", "_", name.strip()).strip("_").lower()
    return s


def builtin_filename(i, vis):
    """Derived builtin JSON filename: builtinNN_<stem>.json.
    'stem' overrides the default (snake_case of 'name') for historical
    filenames. Index starts at 1: builtin01, builtin02, ..."""
    stem = vis.get("stem") or _slug(vis.get("name", "unnamed"))
    return "builtin%02d_%s.json" % (i + 1, stem)


BUILTIN_FILENAMES = [builtin_filename(i, v)
                     for i, v in enumerate(BUILTINS)]

ORPHAN_DIR = os.path.join(VIS_DIR, "_orphaned")


def _is_orphan(obj):
    """True if a non-builtin JSON references a scene id the app can't
    resolve anywhere (registry or legacy map) — i.e. it can only ever
    render as the fallback, never what it was made for."""
    if not isinstance(obj, dict):
        return True
    try:
        from .scenes import SCENE_REGISTRY
    except Exception:
        SCENE_REGISTRY = {}
    from .shaders import SCENES
    scene = obj.get("scene")
    if scene is None or not isinstance(scene, str):
        return False   # legacy parts JSON — legitimate
    return scene not in SCENE_REGISTRY and scene not in SCENES


def ensure_builtin_files(write_fn):
    """Refresh the builtin JSON set. Content-checked (dan, 2026-12-16):
    a builtin file is deleted and rewritten ONLY when it is missing or
    its content differs from the current BUILTINS entry — previously
    every file was removed and rewritten unconditionally on every
    start, so 'Removed 35...' printed every launch and meant nothing.
    Now the count reports GENUINE staleness (version skew, corruption).
    Also quarantines non-builtin JSONs referencing unknown scenes by
    MOVING them to VIS_DIR/_orphaned/ (nothing is deleted — rescue is
    possible if a scene is renamed back later)."""
    os.makedirs(VIS_DIR, exist_ok=True)
    removed = 0
    want = dict(zip(BUILTIN_FILENAMES, BUILTINS))
    for fn in os.listdir(VIS_DIR):
        if not (fn.lower().startswith("builtin") and fn.endswith(".json")):
            continue
        path = os.path.join(VIS_DIR, fn)
        cur = want.get(fn)
        if cur is None:
            # not part of the current builtin set at all: stale leftover
            try:
                os.remove(path)
                removed += 1
            except OSError:
                pass
            continue
        try:
            with open(path, encoding="utf-8") as f:
                same = json.load(f) == cur
        except (OSError, ValueError):
            same = False    # unreadable/corrupt: rewrite it
        if not same:
            removed += 1    # content skew: will be rewritten below
    for fn, vis in want.items():
        write_fn(os.path.join(VIS_DIR, fn), vis)
    quarantined = 0
    for fn in os.listdir(VIS_DIR):
        if not fn.lower().endswith(".json"):
            continue
        path = os.path.join(VIS_DIR, fn)
        try:
            with open(path, encoding="utf-8") as f:
                obj = json.load(f)
        except (OSError, ValueError):
            continue    # unreadable file — leave it; library logs on load
        if _is_orphan(obj):
            os.makedirs(ORPHAN_DIR, exist_ok=True)
            dest = os.path.join(ORPHAN_DIR, fn)
            if not os.path.exists(dest):
                try:
                    os.rename(path, dest)
                    quarantined += 1
                    print("Quarantined '%s' (unknown scene '%s') -> _orphaned/"
                          % (fn, obj.get("scene")), flush=True)
                except OSError as e:
                    print("Could not quarantine %s: %s" % (fn, e))
    if quarantined:
        print("Moved %d orphaned visualization(s) to %s."
              % (quarantined, ORPHAN_DIR), flush=True)
    return removed

# ---- keyboard band-option cycling ----
OPTIONS = ["AMOUNT", "SENSITIVITY", "FREEZE", "SPEED", "HUE"]

# ---- editor look: console theme ----
# Spline Sans Mono for all interface text (labels, captions, values,
# meters, and rows that must align in columns).
EDITOR_FONT_NAME = "Spline Sans Mono"
EDITOR_MONO_NAME = "Spline Sans Mono"

BG_BASE      = (24, 24, 28)       # dark base behind the tint
BG_TINT      = (185, 190, 200, 12)  # faint grey wash over the base
FRAME_COL    = (88, 76, 150)      # block-glyph frame / section rails
TEXT_COL     = (225, 225, 232)    # bright sans text
TEXT_MONO    = (200, 214, 230)    # mono text, slightly cool
TEXT_DIM     = (140, 140, 152)    # captions, section rails, empty rows
TEXT_DIMMER  = (95, 95, 106)      # "(empty)" slots
VAL_COL      = (255, 230, 140)    # live/edited values
FOCUS_COL    = (255, 230, 140)    # ██ focus blocks (yellow)
SELECT_COL   = (109, 74, 255)     # selected-part marker blocks (purple)
CONFIRM_COL  = (255, 120, 110)    # armed delete / destructive confirm
SAVED_TAG    = (170, 255, 170)    # "saved"/"overwrote" inline tags
METER_FULL   = (120, 255, 170)    # █ filled meter cells
METER_EMPTY  = (70, 74, 86)       # ░ empty meter cells
ROW_NORM     = (34, 34, 40)       # quiet row backing
ROW_EMPTY    = (28, 28, 33)       # emptier backing for empty rows
FIELD_W      = 14                 # fixed-name column width, in mono cells
METER_CELLS  = 20                 # block glyphs per meter
STEP_FINE    = 40.0               # LEFT/RIGHT divisor of range
STEP_COARSE  = 5.0                # SHIFT multiplier on fine step
LEGEND_COL   = (150, 170, 200, 230)

# ---- SETUP: auto-random choices ----
AUTO_MODES = ["off", "variations", "scenes"]

# ---- keyboard band-option cycling (legacy ids preserved) ----
ROW_SEL_LEGACY = (60, 50, 110)    # old editor purple, kept for code that
                                  # still imports ROW_SEL until migration
                                  # finishes (aliases below)

# Backwards-compat aliases for symbols other modules may still import
# from this block; remove after full editor migration.
ROW_SEL = ROW_SEL_LEGACY
BTN_COL = (70, 60, 130)
BTN_HOVER = (95, 82, 175)
SLIDER_TRACK = (55, 55, 70)
SLIDER_FILL = (109, 74, 255)
FOCUS_BAR = (109, 74, 255)
EDITOR_SPLIT = DEFAULT_EDITOR_SPLIT
WRITE_THROTTLE = 0.25
