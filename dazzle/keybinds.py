# dazzle/keybinds.py
# Remappable key bindings: registry, persistence, capture.
#
# The 1..0 keys are NOT remappable (they are the 10 preset/favorite
# slots — the Setup tab explains this). Everything else routes its
# play-mode dispatch through binding_for(), so rebinding here takes
# effect without code changes elsewhere.

import sys

# Chord modifier for the POPUP OPENERS (scene/filter/font lists):
# COMMAND on macOS (Cmd+D / Cmd+B / Cmd+C), CTRL elsewhere. Stored as
# a name so settings.json stays readable.
_OPEN_CHORD_MOD = "COMMAND" if sys.platform == "darwin" else "CTRL"

_DEFAULTS = [
    # (action_id, label, symbol_name, mods)  mods: "", "SHIFT", "CTRL",
    # "ALT" — stored as names so settings.json stays readable.
    ("filter_next",   "cycle filter forward",   "F",   ""),
    ("filter_prev",   "cycle filter back",      "D",   ""),
    ("filter_clear",  "clear filter",           "S",   ""),
    ("vis_next",      "next visualization",     "N",   ""),
    ("vis_prev",      "previous visualization", "B",   ""),
    ("list_open",     "visualization list",     "B",   _OPEN_CHORD_MOD),
    ("filters_popup", "filter list",            "D",   _OPEN_CHORD_MOD),
    ("fonts_popup",   "clock font list",        "C",   _OPEN_CHORD_MOD),
    ("toggle_hud",    "show/hide overlay",      "H",   ""),
    ("lyrics",        "lyrics overlay",         "K",   ""),
    ("toggle_clock",  "toggle clock overlay",   "C",   ""),
    ("cycle_clock_pos", "move clock to next position", "C", "SHIFT"),

    ("clear_canvas",  "clear canvas",           "SPACE", ""),
    ("fullscreen",    "fullscreen (current monitor)", "F11", ""),
    ("fullscreen_cmd", "fullscreen (current monitor)", "F", "COMMAND"),
    ("random_config", "random config",          "GRAVE", ""),
    ("random_scene",  "random NEW scene",       "GRAVE", "SHIFT"),
    ("random_scene_nf", "random NEW scene (no filter)", "GRAVE", "CTRL"),
    ("preset_prev",   "previous saved config",  "MINUS", ""),
    ("preset_next",   "next saved config",      "EQUAL", ""),
    ("fav_prev",      "previous global favorite", "MINUS", "ALT"),
    ("fav_next",      "next global favorite",   "EQUAL", "ALT"),
    ("auto_vars",     "auto-random variations", "A",    ""),
    ("auto_scenes",   "auto-random scenes",     "A",    "SHIFT"),
    ("monitor_grid",  "monitor grid (multi-monitor)", "M", ""),
    ("decay_down",    "trail decay down",       "BRACKETLEFT", ""),
    ("decay_up",      "trail decay up",         "BRACKETRIGHT", ""),
    ("sync_down",     "lyric sync offset -0.5s", "COMMA", ""),
    ("sync_up",       "lyric sync offset +0.5s", "PERIOD", ""),
    ("cycle_audio_source", "cycle audio source", "BACKSLASH", "SHIFT"),
]

import pyglet.window.key as _K
import json

_SYM_BY_NAME = {
    "A": 65, "B": 66, "C": 67, "D": 68, "F": 70, "G": 71, "H": 72,
    "K": 75, "L": 76, "V": 86,
    "N": 78, "S": 83, "F11": 290, "M": 77,
    "SPACE": 32, "MINUS": 45, "EQUAL": 61, "GRAVE": 96,
    "BRACKETLEFT": 91, "BRACKETRIGHT": 93, "COMMA": 44, "PERIOD": 46,
    "BACKSLASH": 92,
}
_NAME_BY_SYM = {v: k for k, v in _SYM_BY_NAME.items()}

_MODS_BY_NAME = {"": 0, "SHIFT": 1, "CTRL": 2, "ALT": 4, "COMMAND": 64}

def _canon_sym(sym):
    """Lowercase letter codes (delivered by some pyglet builds /
    layouts) map to their uppercase registry symbol."""
    return sym - 32 if 97 <= sym <= 122 else sym

def mod_flags(name):
    return _MODS_BY_NAME.get(name, 0)


def key_name(sym, mods):
    base = _NAME_BY_SYM.get(sym)
    if base is not None:
        # A real (bindable) key: report it regardless of modifiers —
        # the caller captures the modifier set separately. This is
        # what makes Cmd+F capturable as ("F", "COMMAND").
        return base
    # Not a bindable symbol: report a lone modifier name (the capture
    # path rejects those as bindings).
    for nm, fl in (("CTRL", 2), ("ALT", 4), ("SHIFT", 1),
                   ("COMMAND", 64)):
        if mods & fl:
            return nm
    return None


def bindings(app):
    """List of [action_id, symbol_name, mods_name], defaults overlaid
    with the user's saved overrides from settings.json."""
    saved = app.settings.get("keybinds", {}) or {}
    out = []
    for aid, _label, sym, mods in _DEFAULTS:
        d = saved.get(aid) or {}
        out.append([aid, d.get("sym", sym), d.get("mods", mods)])
    return out


def lookup(app, sym, mods):
    """Reverse lookup: symbol+mods -> action_id or None.
    Modifiers are masked to SHIFT/CTRL/ALT/COMMAND — NumLock/CapsLock/
    scroll-lock state bits from the OS must never block a bare key.
    COMMAND is significant on macOS (Cmd+F fullscreen vs bare F filter)."""
    sym = _canon_sym(sym)
    
    mods = mods & (_K.MOD_SHIFT | _K.MOD_CTRL | _K.MOD_ALT
                   | _K.MOD_COMMAND)
    for aid, sym_name, mods_name in bindings(app):
        if sym_name not in _SYM_BY_NAME:
            continue
        if _SYM_BY_NAME[sym_name] == sym \
                and mod_flags(mods_name) == mods:
            return aid
    return None

def set_binding(app, aid, sym, mods_name):
    saved = app.settings.setdefault("keybinds", {})
    saved[aid] = {"sym": sym, "mods": mods_name}
    app.persist_state()


def reset_defaults(app):
    app.settings.pop("keybinds", None)
    app.persist_state()


def capture_from_symbol(sym, mods):
    """Turn a captured pyglet key event into ('NAME', 'MODS') or None
    if the key cannot be bound."""
    import pyglet.window.key as K
    name = key_name(_canon_sym(sym),
                    mods & ~(K.MOD_NUMLOCK | K.MOD_CAPSLOCK
                             | K.MOD_SCROLLLOCK))
    if name is None:
        return None
    if name in ("CTRL", "ALT", "SHIFT", "COMMAND"):
        return None            # bare modifier: not a bindable key
    mods_name = ""
    for nm, fl in (("SHIFT", K.MOD_SHIFT), ("CTRL", K.MOD_CTRL),
                   ("ALT", K.MOD_ALT), ("COMMAND", K.MOD_COMMAND)):
        if mods & fl:
            mods_name = (mods_name + "+" + nm) if mods_name else nm
    # store single mod only (registry uses one); prefer highest
    if "+" in mods_name:
        mods_name = mods_name.split("+")[0]
    return name, mods_name