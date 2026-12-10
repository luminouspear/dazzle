# dazzle/autorandom.py
# Music-reactive auto-randomizer. Modes: "off" | "variations" (re-roll
# configs in the current scene) | "scenes" (hop to new scenes).
# Triggers on: (a) a sustained loud surge (battery model), (b) silence
# lasting AUTO_IDLE_TRIGGER_S, or (c) the onset of signal after
# silence (new track). All share the cooldown clock so one episode
# can't triple-fire. Functions receive the App instance; this module
# never imports app.py.

import time
import random

# constants block — AUTO_COOLDOWN/AUTO_ONSET_MIN_GAP replaced by the
# persisted 'auto_interval' setting (default keeps today's 10 s)
AUTO_BASELINE_TC = 4.0
AUTO_DEBUG = False
AUTO_SURGE_FLOOR = 0.015
AUTO_SURGE_RATIO = 1.15
AUTO_SURGE_HOLD = 0.5
AUTO_SURGE_DRAIN = 0.5
AUTO_SILENCE_RMS = 0.004
AUTO_IDLE_TRIGGER_S = 4.0
AUTO_DEFAULT_INTERVAL = 10.0   # seconds between rolls unless set
AUTO_MAXAGE_FACTOR = 3.0   # reactive mode force-fires after this many
                           # intervals without any trigger (steady
                           # sources like broadcasts never surge)

def _interval(app):
    return float(app.settings.get("auto_interval",
                                  AUTO_DEFAULT_INTERVAL))


def auto_tick(app, data, now):
    """Per-frame tick. 'auto_reactive' ON: music triggers (surge /
    onset / idle) as before. OFF: pure timer — fires every
    'auto_interval' seconds regardless of audio."""
    rms = data["rms"]
    app._auto_slow += (rms - app._auto_slow) \
        * min(1.0, app.last_dt / AUTO_BASELINE_TC)

    if app.auto_mode == "off":
        app._auto_slow = rms
        app._auto_battery = 0.0
        app._was_silent = False
        app._silent_since = None
        return

    reactive = bool(app.settings.get("auto_reactive", True))
    gap = _interval(app)
    cooldown_ok = now - app._auto_last_fire >= gap
    silent = rms < AUTO_SILENCE_RMS

    # ---- pure timer mode: ignore music entirely ----
    if not reactive:
        app._was_silent = False
        app._silent_since = None
        app._auto_battery = 0.0
        if cooldown_ok:
            auto_fire(app, reason="TIMER", hop_pref=True)
        return

    # -- (c) onset: silence just ended --
    if app._was_silent and not silent:
        app._was_silent = False
        app._silent_since = None
        if cooldown_ok:
            auto_fire(app, reason="ONSET", hop_pref=True)
            return

    # -- (b) idle: still silent, timer elapsed --
    if silent:
        if not app._was_silent:
            app._was_silent = True
            app._silent_since = now
        elif app._silent_since is not None and \
                now - app._silent_since >= AUTO_IDLE_TRIGGER_S:
            app._silent_since = None
            if cooldown_ok:
                auto_fire(app, reason="IDLE", hop_pref=True)
        app._auto_slow *= 0.5
        return

    # -- (a) surge: loud-music battery model --
    app._was_silent = False
    app._silent_since = None
    surging = (rms > app._auto_slow * AUTO_SURGE_RATIO
               and rms > AUTO_SURGE_FLOOR)
    if surging:
        app._auto_battery += app.last_dt
    else:
        app._auto_battery = max(
            0.0, app._auto_battery - app.last_dt * AUTO_SURGE_DRAIN)
    if app._auto_battery >= AUTO_SURGE_HOLD and cooldown_ok:
        auto_fire(app, reason="SURGE", hop_pref=False)
        return

    # -- (d) max-age safety valve: reactive triggers assume the
    # source has dynamics; a steady-level source (sports broadcast,
    # ambient, talk radio) can starve all three for hours. Fire on
    # the plain interval anyway after a grace multiplier so the
    # display keeps evolving.
    if now - app._auto_last_fire >= gap * AUTO_MAXAGE_FACTOR:
        auto_fire(app, reason="MAXAGE", hop_pref=True)


def auto_fire(app, reason, hop_pref=False):
    """Single funnel for all auto triggers. Toasts are suppressed for
    everything fired here — an automatic change shouldn't spray UI
    text; the Auto meter on the HUD shows the auto-randomizer state."""
    app._auto_last_fire = time.perf_counter() - app.t0
    app._auto_battery = 0.0
    app._auto_toasting = True
    try:
        if app.auto_mode == "scenes" and \
                (hop_pref or random.choice([True, False])):
            randomize_any_scene(app, auto=True)
        elif app.auto_mode == "scenes":
            app.next_visualization()
        else:  # "variations"
            slots = app._saved_slots()
            if slots and random.choice([True, False]):
                slot = random.choice(slots)
                app._preset_cursor = slot
                # auto path: locked slots keep their live values
                app._apply_config(
                    app._preset_store()[app._preset_key()][str(slot)],
                    respect_locks=True)
            else:
                app.randomize_config()
    finally:
        app._auto_toasting = False


def auto_set(app, mode):
    """A / Shift+A: pressing the key for the CURRENT mode turns
    auto-random off; pressing the other key switches to it."""
    if app.auto_mode == mode:
        app.auto_mode = "off"
    else:
        app.auto_mode = mode
    app.settings["auto_random_mode"] = app.auto_mode
    app.settings["auto_random"] = app.auto_mode != "off"
    app.persist_state()
    label = {"off": "OFF",
             "variations": "ON (VARIATIONS)",
             "scenes": "ON (NEW SCENES)"}[app.auto_mode]
    app.preset_toast("AUTO-RANDOM %s" % label)


def break_auto_random(app, reason=""):
    """Any scene/config-modifying action kills auto-random."""
    if app.auto_mode == "off":
        return
    app.auto_mode = "off"
    app.settings["auto_random_mode"] = "off"
    app.settings["auto_random"] = False
    app.persist_state()
    app.preset_toast("AUTO-RANDOM OFF"
                     + ((" (%s)" % reason) if reason else ""))


def disarm_auto(app):
    """Alias kept for the preset loaders: loading a preset of any
    kind turns the auto-randomizer off."""
    break_auto_random(app, "preset loaded")


def randomize_any_scene(app, auto=False, clear_filter=False):
    """SHIFT+` : switch to a random scene and roll a fully random
    config + filter on it. CTRL+` : same, but the filter is forced
    back to NONE afterwards (as if S was pressed). Scenes with no
    vis file are skipped (a different one is already chosen next
    press)."""
    from .scenes import SCENE_REGISTRY
    sids = [s for s in SCENE_REGISTRY if s != app.vis.get("scene")]
    if not sids:
        app.randomize_config()
        return
    target = random.choice(sids)
    if not app._switch_to_scene(target):
        return
    app.randomize_config()
    if clear_filter:
        app.filter_index = 0
        app.settings["filter"] = 0
        app.persist_state()
    if not auto:
        app.preset_toast("%s -> %s / RANDOM%s"
                         % ("RANDOM SCENE", app.vis["name"],
                            ", NO FILTER" if clear_filter else ""))