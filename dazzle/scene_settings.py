# dazzle/scene_settings.py
# Persistence for per-scene data, separate from application settings:
#
#   scene_settings.json (repo root, beside settings.json)
#   {
#     "defaults":         { "<vis_filename>.json": {entry} },
#     "scene_presets":    { "<vis_filename>.json": { "1": {entry} } },
#     "global_favorites": { "1": {entry} }
#   }
#
# entry = { "label": str, "indices": [int], "overrides": [num|None],
#           "filter": int, "scene": "<vis_filename>" (global only) }
#
# Defaults are seeded ADDITIVELY from the visualization JSON files
# themselves (each vis's own stored "modes" record); existing entries
# are never overwritten.

import os
import json

from .constants import SCENE_SETTINGS_PATH, VIS_DIR


def load_scene_settings():
    """Defensive load: a corrupt/missing file yields an empty skeleton,
    never an exception (same policy as load_settings)."""
    try:
        with open(SCENE_SETTINGS_PATH, encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            data.setdefault("defaults", {})
            data.setdefault("scene_presets", {})
            data.setdefault("global_favorites", {})
            return data
    except (OSError, ValueError):
        pass
    return {"defaults": {}, "scene_presets": {}, "global_favorites": {}}


def save_scene_settings(data):
    # SOLE-WRITER GUARD (dan, 2026-12-16): display children must never
    # write scene_settings.json (same rationale as persist_state's
    # guard — children were saving clock/per-monitor state on every
    # config apply, racing the master).
    try:
        from .roles import is_display
        if is_display():
            return
    except Exception:
        pass
    try:
        with open(SCENE_SETTINGS_PATH, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, sort_keys=True)
        print("[save-diag] scene_settings written: %s (presets: %d)"
              % (SCENE_SETTINGS_PATH,
                 len(data.get("scene_presets", {}))))
    except OSError as e:
        print("Could not save scene settings: %s" % e)


def seed_defaults(data, vis_library):
    """Additively add a defaults entry for every visualization file in
    the library that doesn't have one yet. The entry mirrors what the
    vis file itself stores ('modes' record if present, filter 0).
    Safe to call on every launch: never overwrites existing entries."""
    changed = False
    for path, _ in vis_library.files:
        key = os.path.basename(path)
        if key in data["defaults"]:
            continue
        try:
            with open(path, encoding="utf-8") as f:
                vis = json.load(f)
        except (OSError, ValueError):
            continue
        entry = {"label": "", "filter": 0, "indices": [], "overrides": []}
        rec = vis.get("modes")
        if isinstance(rec, dict):
            idx = rec.get("indices")
            ov = rec.get("overrides")
            if isinstance(idx, list):
                entry["indices"] = idx
            if isinstance(ov, list):
                entry["overrides"] = ov
        data["defaults"][key] = entry
        changed = True
    if changed:
        save_scene_settings(data)
