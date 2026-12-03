# dazzle/schema.py
# Validation and clamping of visualization dicts + shader packing.
# Supports both kinds:
#   {"scene": "tunnel"|..., "params": {...}}   (procedural scenes)
#   {"warp": {...}, "parts": [...]}            (legacy 2D parts)
#
# The scene id is stored as the STRING used by the scene registry
# (dazzle/scenes/__init__). Validity is checked against the registry
# first, falling back to the legacy SCENES map for old ids. The
# sanitized dict keeps the string so registry lookup works everywhere.

from .constants import PART_TYPES, PARAM_SPEC, N_GROUPS, MAX_PARTS
from .shaders import SCENES, SCENE_DEFAULT_PARAMS

SCENE_PARAM_SPEC = {
    "speed":      (0.1, 4.0),
    "hue":        (0.0, 1.0),
    "complexity": (0.0, 1.0),
    "glow":       (0.1, 3.0),
}


def _known_scenes():
    """Union of registry scene ids and legacy map names."""
    try:
        from .scenes import SCENE_REGISTRY
        ids = set(SCENE_REGISTRY.keys())
    except Exception:            # avoid import cycles during startup
        ids = set()
    ids.update(k for k in SCENES.keys() if k)
    return ids


def sanitize_vis(obj, fname="<mem>"):
    def num(d, k, default, lo, hi):
        try:
            return max(lo, min(hi, float(d.get(k, default))))
        except (TypeError, ValueError):
            return default

    out = {"name": str(obj.get("name", fname))}

    scene = obj.get("scene", None)
    if scene is not None and scene in _known_scenes():
        # integer map only for default-parameter lookup (legacy ids);
        # registry scenes missing from the map use the generic default
        sid_int = SCENES.get(scene, None)
        pspec = SCENE_DEFAULT_PARAMS.get(sid_int,
                                         (1.0, 0.5, 0.5, 1.0))
        out["scene"] = scene                # keep the registry string!
        out["params"] = {}
        src = obj.get("params", {}) if isinstance(obj.get("params"),
                                                  dict) else {}
        for key, default in zip(("speed", "hue", "complexity", "glow"),
                                pspec):
            lo, hi = SCENE_PARAM_SPEC[key]
            out["params"][key] = num(src, key, default, lo, hi)
        out["warp"] = {"zoom": 1.0, "spin": 0.0, "pull": 0.0,
                       "hue_rot": 0.0, "kaleido": 0.0}
        out["parts"] = []
        return out

    out["scene"] = 0
    out["params"] = {"speed": 1.0, "hue": 0.0, "complexity": 0.5,
                     "glow": 1.0}
    w = obj.get("warp", {})
    out["warp"] = {"zoom": num(w, "zoom", 0.97, 0.5, 1.0),
                   "spin": num(w, "spin", 0.0, -5.0, 5.0),
                   "pull": num(w, "pull", 0.0, -0.05, 0.05),
                   "hue_rot": num(w, "hue_rot", 0.0, -1.0, 1.0),
                   "kaleido": num(w, "kaleido", 0.0, 0.0, 24.0)}
    parts = obj.get("parts", [])
    if not isinstance(parts, list):
        parts = []
    cleaned = []
    for p in parts[:MAX_PARTS]:
        if not isinstance(p, dict):
            continue
        band_i = int(max(0, min(N_GROUPS - 1, float(p.get("band", 0)))))
        ptype = p.get("type", "core")
        if ptype not in PART_TYPES:
            ptype = "core"
        pr = p.get("params", {}) if isinstance(p.get("params"),
                                               dict) else {}
        clean = {}
        for key, lo, hi, default in PARAM_SPEC[ptype]:
            clean[key] = num(pr, key, default, lo, hi)
        cleaned.append({"band": band_i, "type": ptype,
                        "hue": num(p, "hue", 0.0, -1.0, 1.0),
                        "params": clean})
    out["parts"] = cleaned
    return out


def pack_parts_for_shader(parts, spec, max_parts):
    """Map each part's typed params to the shader's vec4 packing."""
    pp = []
    for p in parts[:max_parts]:
        keys = [k for k, _, _, _ in spec[p["type"]]]
        pr = p["params"]
        x = float(pr.get(keys[0], 1.0))
        y = float(pr.get(keys[1], 1.0)) if len(keys) > 1 else 1.0
        z = 0.0
        w = float(pr.get("gain", 1.0))
        pp.append((x, y, z, w))
    while len(pp) < max_parts:
        pp.append((0.0, 0.0, 0.0, 0.0))
    return pp