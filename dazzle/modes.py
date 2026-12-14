# dazzle/modes.py
# The QWERTY mode system: per-scene option slots (modes[i]) with
# optional fine-tune overrides (overrides[i]). Persistence lives in
# settings.json under "mode_config", keyed by visualization filename,
# mirrored into the vis JSON for user files. Functions receive the
# App instance; this module never imports app.py.

import os

from .windowing import save_settings


def opts(app):
    """The current scene's OPTS list (empty for legacy scenes)."""
    scene = app.current_scene_obj()
    o = getattr(scene, "OPTS", None) if scene is not None else None
    return o if o else []


def sync_modes_to_vis(app):
    """Resize mode bookkeeping to match the current scene's OPTS and
    restore persisted selections. Priority: settings.json (survives
    builtin regeneration), then the visualization JSON, then all
    first presets."""
    o = opts(app)
    stored = {}
    key = os.path.basename(app.current_path) if app.current_path else None
    if key:
        stored = mode_store(app).get(key, {}) or {}
    if not stored.get("indices"):
        stored = app.vis.get("modes", {}) or {}
    mode_idx = stored.get("indices", [])
    overrides = stored.get("overrides", [])
    locks = stored.get("locks", [])
    app.modes = []
    app.overrides = []
    app.mode_locks = []
    for i, opt in enumerate(o):
        n = len(opt["values"])
        idx = mode_idx[i] if isinstance(mode_idx, list) and \
            i < len(mode_idx) else 0
        try:
            idx = int(idx)
        except (TypeError, ValueError):
            idx = 0
        app.modes.append(max(0, min(n - 1, idx)))
        ov = overrides[i] if isinstance(overrides, list) and \
            i < len(overrides) else None
        app.overrides.append(ov if isinstance(ov, (int, float))
                             else None)
        lk = locks[i] if isinstance(locks, list) and \
            i < len(locks) else False
        app.mode_locks.append(bool(lk))
    app.sel_mode = 0


def mode_store(app):
    """The settings.json mode map, keyed by visualization filename."""
    if "mode_config" not in app.settings or \
            not isinstance(app.settings.get("mode_config"), dict):
        app.settings["mode_config"] = {}
    return app.settings["mode_config"]


def modes_write(app):
    """Persist the live QWERTY selection. settings.json is the source
    of truth (survives builtin purge); the vis JSON is mirrored for
    user files."""
    o = opts(app)
    if not o:
        return
    record = {
        "indices": list(app.modes),
        "overrides": [round(x, 4) if isinstance(x, (int, float))
                      else None for x in app.overrides],
        "locks": [bool(x) for x in getattr(app, "mode_locks", [])
                  or [False] * len(app.modes)],
    }
    key = os.path.basename(app.current_path) if app.current_path else None
    if key:
        mode_store(app)[key] = record
        save_settings(app.settings)
    if app.current_path:
        app.vis["modes"] = record
        app.write_current()


def mode_value(app, i):
    """Effective float value of option i (override wins over preset)."""
    o = opts(app)
    if i >= len(o):
        return 0.0
    opt = o[i]
    ov = app.overrides[i] if i < len(app.overrides) else None
    if isinstance(ov, (int, float)):
        return float(ov)
    mi = app.modes[i] if i < len(app.modes) else 0
    return float(opt["values"][mi])


def mode_uniforms(app):
    """8 floats for u_opt[8]: effective values of the first 8 slots."""
    o = opts(app)
    vals = [mode_value(app, i) for i in range(min(8, len(o)))]
    return tuple(vals + [0.0] * (8 - len(vals)))


def mode_label(app, i):
    """Display label of option i, e.g. 'INK: BOLD' or 'INK: 1.4*'."""
    o = opts(app)
    if i >= len(o):
        return ""
    opt = o[i]
    ov = app.overrides[i] if i < len(app.overrides) else None
    if isinstance(ov, (int, float)):
        return "%s: %.4g*" % (opt["name"], ov)
    mi = app.modes[i] if i < len(app.modes) else 0
    return "%s: %s" % (opt["name"], opt["labels"][mi])


def cycle_mode(app, slot, direction=1):
    """A mode key was pressed: cycle option slot (direction +1 or
    -1, SHIFT goes backwards) and persist."""
    o = opts(app)
    if slot >= len(o):
        return
    app.sel_mode = slot
    n = len(o[slot]["values"])
    mi = app.modes[slot] if slot < len(app.modes) else 0
    app.modes[slot] = (mi + direction) % n
    if slot < len(app.overrides):
        app.overrides[slot] = None
    modes_write(app)


def toggle_lock(app, slot):
    """CTRL+Q/W/E/R/T/Y: lock/unlock option `slot`. A locked slot is
    pinned at its current index/override: the randomizer and the
    auto-randomizer leave it untouched (both fill the UNLOCKED slots
    around it). Locks are per-scene, persisted in the scene's
    mode_config record, and never break auto-random."""
    o = opts(app)
    if slot >= len(o):
        return False
    while len(getattr(app, "mode_locks", [])) < len(o):
        app.mode_locks.append(False)
    app.mode_locks[slot] = not app.mode_locks[slot]
    app.sel_mode = slot
    modes_write(app)          # persists indices+overrides+locks
    state = "LOCKED" if app.mode_locks[slot] else "UNLOCKED"
    app.preset_toast("(%s) %s: %s"
                     % ("QWERTY"[slot] if slot < 6 else str(slot + 1),
                        o[slot].get("name", "?"), state))
    return True


def mode_adjust(app, sign):
    """UP/DOWN on the selected option: fine-tune if tunable.
    Returns True if the value changed (so the caller persists)."""
    o = opts(app)
    i = app.sel_mode
    if i >= len(o) or not o[i].get("tunable"):
        return False
    opt = o[i]
    lo = opt.get("lo", min(opt["values"]))
    hi = opt.get("hi", max(opt["values"]))
    base = mode_value(app, i)
    step = opt.get("step", (hi - lo) / 20.0)
    v = min(hi, max(lo, base + step * sign))
    if abs(v - base) < 1e-9:
        return False
    while len(app.overrides) < len(o):
        app.overrides.append(None)
    app.overrides[i] = v
    modes_write(app)
    return True


def randomize_config(app):
    """` : random scene configuration — random preset per option
    slot (tunable slots get a random override within range), and
    a random filter from the full list. LOCKED slots (CTRL+QWERTY)
    keep their current index/override; only unlocked slots roll."""
    import random as _random
    o = opts(app)
    locks = getattr(app, "mode_locks", []) or []
    old_modes = list(app.modes)
    old_overrides = list(app.overrides)
    app.modes = []
    app.overrides = []
    for i, opt in enumerate(o):
        if i < len(locks) and locks[i]:
            # locked: pin current state (mode index AND override)
            app.modes.append(old_modes[i] if i < len(old_modes) else 0)
            app.overrides.append(old_overrides[i]
                                 if i < len(old_overrides) else None)
            continue
        app.modes.append(_random.randrange(max(len(opt["values"]), 1)))
        if opt.get("tunable"):
            lo = opt.get("lo", min(opt["values"]))
            hi = opt.get("hi", max(opt["values"]))
            app.overrides.append(round(_random.uniform(lo, hi), 4))
        else:
            app.overrides.append(None)
    # filter roll respects the user's enabled set (NONE = index 0 is
    # always permitted: it can't be disabled — see SelectList.toggle)
    from .vismanage import _filter_list_sync
    _filter_list_sync(app)
    enabled_idx = app.filter_list.enabled_indices()
    if enabled_idx:
        app.filter_index = enabled_idx[_random.randrange(len(enabled_idx))]
    else:
        app.filter_index = 0
    app.settings["filter"] = app.filter_index
    modes_write(app)
    app.clear_canvas()
    n_locked = sum(1 for i in range(len(o)) if i < len(locks) and locks[i])
    app.preset_toast("RANDOM CONFIG (%s)%s"
                     % (app.filters.filter_name(app.filter_index),
                        "  [%d locked]" % n_locked if n_locked else ""))