# dazzle/presets.py
# Scene presets (per vis file) and global favorites. Storage lives in
# scene_settings.json (managed by dazzle.scene_settings):
#   scene_presets:    { "<vis_filename>": { "1": entry } }
#   global_favorites: { "1": entry }   entry carries its scene.
# entry = { "label", "indices", "overrides", "filter" [, "scene"]
#           [, "clock"] }
# The optional "clock" dict carries the clock overlay's per-scene
# configuration so presets and favorites restore the clock's look too.
# Empty slot on load -> the vis file's DEFAULTS entry from
# scene_settings.json (seeded from the vis JSON's own "modes").
# Functions receive the App instance; this module never imports app.py.

import os
import json
import random

from .windowing import save_settings
from . import clock as clock_mod


def preset_store(app):
    return app.scene_settings["scene_presets"]


def preset_key(app):
    return os.path.basename(app.current_path) if app.current_path else None


def saved_slots(app):
    """Sorted list of saved slot numbers for the current scene."""
    key = preset_key(app)
    if not key:
        return []
    out = []
    for k in preset_store(app).get(key, {}):
        try:
            s = int(k)
        except (TypeError, ValueError):
            continue
        if 1 <= s <= 10:
            out.append(s)
    return sorted(out)


def auto_label(app):
    """Comma-separated, capitalized list of current settings,
    e.g. 'Apocalyptic, Heavy, Off, Vivid, Thunder'."""
    parts = []
    for i, opt in enumerate(app._opts()):
        ov = app.overrides[i] if i < len(app.overrides) else None
        if isinstance(ov, (int, float)):
            txt = "%.4g*" % ov
        else:
            mi = app.modes[i] if i < len(app.modes) else 0
            labels = opt.get("labels") or [str(v) for v in
                                           opt.get("values", [])]
            txt = labels[mi] if mi < len(labels) else "?"
        parts.append(txt.strip().capitalize())
    return ", ".join(parts) if parts else "Default"


def snapshot_config(app, with_scene=False):
    """Current QWERTY config + active filter (+ scene for globals),
    as a JSON-safe dict with an auto-generated label."""
    snap = {
        "label": auto_label(app),
        "indices": list(app.modes),
        "overrides": [round(o, 4) if isinstance(o, (int, float))
                      else None for o in app.overrides],
        "filter": int(app.filter_index),
        # GRID SYNC (dan, 2026-12-16): the random seed rides along so
        # synced children render IDENTICALLY (reseed=True on the child
        # gave each screen its own seed — 'two matching in different
        # ways' symptom).
        "seed": int(getattr(app, "seed", 0)),
    }
    if with_scene:
        sid = app.vis.get("scene")
        snap["scene"] = sid if isinstance(sid, str) else None
    snap["clock"] = clock_mod.cfg_copy(app)
    return snap


def apply_config(app, snap, respect_locks=False):
    """Apply a config snapshot (dict), or scene defaults if None.
    Falls back to per-item defaults for malformed entries.

    respect_locks: when True (auto-randomizer path only), slots the
    user locked with CTRL+QWERTY keep their LIVE index/override
    instead of the snapshot's — the snapshot fills everything else.
    Manual preset loads (digit keys, favorites) always apply fully,
    locks included, so saving/loading stays deterministic."""
    o = app._opts()
    locks = getattr(app, "mode_locks", []) or []
    live_modes = list(app.modes)
    live_ov = list(app.overrides)
    if snap is None or not isinstance(snap, dict):
        app.modes = [0] * len(o)
        app.overrides = [None] * len(o)
        app.filter_index = 0
    else:
        idx_in = snap.get("indices", [])
        ov_in = snap.get("overrides", [])
        app.modes = []
        app.overrides = []
        for i, opt in enumerate(o):
            if respect_locks and i < len(locks) and locks[i]:
                app.modes.append(live_modes[i] if i < len(live_modes) else 0)
                app.overrides.append(live_ov[i] if i < len(live_ov) else None)
                continue
            n = max(len(opt["values"]), 1)
            v = idx_in[i] if isinstance(idx_in, list) and \
                i < len(idx_in) else 0
            try:
                v = int(v)
            except (TypeError, ValueError):
                v = 0
            app.modes.append(max(0, min(n - 1, v)))
            x = ov_in[i] if isinstance(ov_in, list) and \
                i < len(ov_in) else None
            if isinstance(x, (int, float)):
                lo = opt.get("lo", min(opt["values"]))
                hi = opt.get("hi", max(opt["values"]))
                app.overrides.append(min(hi, max(lo, float(x))))
            else:
                app.overrides.append(None)
        f = snap.get("filter", 0)
        try:
            f = int(f)
        except (TypeError, ValueError):
            f = 0
        app.filter_index = f if \
            0 <= f < len(app.filters.FILTERS) else 0
        if isinstance(snap.get("clock"), dict):
            clock_mod.apply_cfg(app, snap["clock"])
    app.settings["filter"] = app.filter_index
    app._modes_write()
    app.clear_canvas()


def save_ss(app):
    from . import scene_settings as ss_mod
    ss_mod.save_scene_settings(app.scene_settings)


# ---- scene presets (per vis file) ----
def preset_save(app, slot):
    key = preset_key(app)
    if not key:
        return
    preset_store(app).setdefault(key, {})[str(slot)] = \
        snapshot_config(app)
    save_ss(app)
    app.preset_toast("PRESET SAVED [%d]" % slot)
    if app.editor_open:
        app.editor.build()


def preset_delete(app, slot):
    """CTRL+SHIFT+digit: clear a saved scene preset slot. Returns
    True if a saved preset was removed (False if the slot was empty)."""
    key = preset_key(app)
    if not key:
        return False
    store = preset_store(app).get(key, {})
    if str(slot) not in store:
        save_ss(app)
        app.preset_toast("SLOT [%d] EMPTY" % slot)
        return False
    store.pop(str(slot), None)
    save_ss(app)
    app.preset_toast("PRESET %d DELETED" % slot)
    if app.editor_open:
        app.editor.build()
    return True


def preset_load(app, slot):
    key = preset_key(app)
    if not key:
        return
    snap = preset_store(app).get(key, {}).get(str(slot))
    if snap is None:
        # empty slot -> the vis file's own default entry
        snap = app.scene_settings["defaults"].get(key)
    apply_config(app, snap)
    app._disarm_auto()
    app.preset_toast(("PRESET %d" % slot) if snap
                     else "PRESET %d (default)" % slot)


def preset_step(app, direction=1):
    key = preset_key(app)
    slots = saved_slots(app)
    if not slots or not key:
        app.preset_toast("NO SAVED PRESETS")
        return
    cur = getattr(app, "_preset_cursor", None)
    if cur not in slots:
        cur = slots[0] if direction >= 0 else slots[-1]
    else:
        cur = slots[(slots.index(cur) + direction) % len(slots)]
    app._preset_cursor = cur
    apply_config(app, preset_store(app)[key][str(cur)])
    app.preset_toast("PRESET %d" % cur)


def preset_random(app):
    """` : random config — saved preset or a fresh random roll,
    roughly 50/50 when saved presets exist."""
    slots = saved_slots(app)
    if slots and random.choice([True, False]):
        slot = random.choice(slots)
        app._preset_cursor = slot
        apply_config(app, preset_store(app)[preset_key(app)][str(slot)])
        app.preset_toast("PRESET %d (random)" % slot)
    else:
        app.randomize_config()
        app.preset_toast("RANDOM CONFIG")


# ---- global favorites ----
def preset_save_global(app, slot):
    app.scene_settings["global_favorites"][str(slot)] = \
        snapshot_config(app, with_scene=True)
    save_ss(app)
    app.preset_toast("GLOBAL FAVORITE SAVED [%d]" % slot)
    if app.editor_open:
        app.editor.build()


def preset_load_global(app, slot):
    fav = app.scene_settings["global_favorites"].get(str(slot))
    if not fav or not fav.get("scene"):
        app.preset_toast("GLOBAL %d (EMPTY)" % slot)
        return
    if not switch_to_scene(app, fav["scene"]):
        app.preset_toast("GLOBAL %d: SCENE UNAVAILABLE" % slot)
        return
    app._disarm_auto()
    apply_config(app, fav)
    app.preset_toast("GLOBAL %d: %s"
                     % (slot, fav.get("label") or "(unnamed)"))


def favorite_step(app, direction=1):
    """ALT - / + : walk the global favorites bank."""
    favs = app.scene_settings["global_favorites"]
    slots = sorted(int(k) for k in favs if str(k).isdigit())
    if not slots:
        app.preset_toast("NO GLOBAL FAVORITES")
        return
    cur = getattr(app, "_fav_cursor", None)
    if cur not in slots:
        cur = slots[0] if direction >= 0 else slots[-1]
    else:
        cur = slots[(slots.index(cur) + direction) % len(slots)]
    app._fav_cursor = cur
    preset_load_global(app, cur)


def switch_to_scene(app, scene_id):
    """Load a vis file that uses scene_id. NEVER modifies the
    current vis file — if no file uses the scene, abort with a
    toast. Returns True if the scene became active."""
    if not isinstance(scene_id, str):
        return False
    if app.vis.get("scene") == scene_id:
        return True
    for i, (path, _) in enumerate(app.lib.files):
        try:
            with open(path, encoding="utf-8") as f:
                vis = json.load(f)
        except (OSError, ValueError):
            continue
        if vis.get("scene") == scene_id:
            app.load_index(i, reseed=False)
            return True
    app.preset_toast("NO VIS FILE FOR SCENE '%s'" % scene_id)
    return False


# ---- editor favorites hooks (bank: "scene"|"global") ----
def favorite_get(app, bank, slot):
    if bank == "global":
        return app.scene_settings["global_favorites"].get(str(slot))
    return preset_store(app).get(preset_key(app), {}).get(str(slot))


def favorite_apply(app, bank, slot):
    if bank == "global":
        preset_load_global(app, slot)
    else:
        preset_load(app, slot)


def favorite_rename(app, bank, slot, text):
    entry = favorite_get(app, bank, slot)
    if entry is None:
        return
    name = "".join(ch for ch in text.strip()
                   if ch.isalnum() or ch in "-_, ")
    entry["label"] = name
    save_ss(app)
    if app.editor_open:
        app.editor.build()
    app.preset_toast("RENAMED: %s" % (name or "(unnamed)"))


def favorite_delete(app, bank, slot):
    if bank == "global":
        app.scene_settings["global_favorites"].pop(str(slot), None)
    else:
        key = preset_key(app)
        if key:
            preset_store(app).get(key, {}).pop(str(slot), None)
    save_ss(app)
    app.preset_toast("DELETED [%d]" % slot)
