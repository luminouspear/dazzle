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

# ---- meter-as-master-clock model (the HUD fire meter IS the trigger
# state, so what the user sees is exactly when the change will fire):
#   - the charge starts at METER_START after every change
#   - it DRAINS continuously at METER_DRAIN_S/s toward 0
#   - silence: pure drain, 0 reached ~METER_WINDOW_S after it began
#     -> IDLE change, perfectly predictable countdown
#   - music: beats PUMP the charge up (beat envelope x beat gain),
#     the constant drain deflates it between hits — pump/deflate
#     cycle reaching 1.0 in ~METER_WINDOW_S for driving rhythm
#     -> SURGE change
#   - pure timer mode (auto_reactive OFF): unchanged behavior
METER_START = 0.20
METER_WINDOW_S = 8.0               # full drain / pump-to-full horizon
METER_DRAIN_S = (1.0 - METER_START) / METER_WINDOW_S   # per second
METER_PUMP_GAIN = 1.6              # beat-envelope -> charge/sec
METER_PUMP_FLOOR = 0.08            # faint continuous lift so quiet
                                    # (not silent) music still climbs
# SOFT CAP: while the change-cooldown is running the bar may not fill
# past this level — it pulses with the beat below the cap instead of
# latching full, so "full bar" always means the change is IMMINENT.
# Just over METER_PUMP_FLOOR above the plateau zone so one strong
# beat lands the final gap once the cooldown clears.
METER_SOFT_CAP = 0.92
# SOFT FLOOR: symmetric to the cap — while the cooldown runs the bar
# may not drain below this level in silence (empty bar must mean
# "IDLE change imminent"), it dips below and bleeds back instead.
METER_SOFT_FLOOR = 0.08
# BLEED: excess above the cap is not hard-clamped — it drains back
# down gradually (proportional to the excess, plus a small constant),
# so the bar repeatedly peeks past the cap on strong beats and sags
# back, breathing around the plateau instead of sticking to it.
METER_BLEED_RATE = 1.2        # excess decays at 120%/s (fraction/sec)
METER_BLEED_MIN = 0.015       # constant bleed floor (per second)
# HIGH-INTENSITY DRAIN: extra deflation during loud passages so the
# pump/deflate cycle reads clearly at the top of the bar (scaled by
# rms above the silence floor).
METER_HISCORE_DRAIN = 0.55
AUTO_IDLE_TRIGGER_S = 8.0
AUTO_SILENCE_RMS = 0.004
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
        app._auto_meter = METER_START
        app._was_silent = False
        app._silent_since = None
        return

    reactive = bool(app.settings.get("auto_reactive", True))
    gap = _interval(app)
    cooldown_ok = now - app._auto_last_fire >= gap

    # ---- pure timer mode: ignore music entirely ----
    if not reactive:
        app._was_silent = False
        app._silent_since = None
        app._auto_meter = METER_START
        # countdown to the TIMER fire (fires exactly at cooldown end)
        app._auto_eta = max(0.0, (app._auto_last_fire + gap) - now)
        if cooldown_ok:
            auto_fire(app, reason="TIMER", hop_pref=True)
        return

    # ---- meter-as-master-clock (reactive): the HUD bar IS the
    # trigger state. Charge starts at METER_START after each change,
    # drains continuously; beats pump it up. Silence drains to 0 ->
    # IDLE change (predictable countdown); driving rhythm pumps to
    # 1.0 -> SURGE change. ----
    meter = getattr(app, "_auto_meter", METER_START)
    dt = max(app.last_dt, 0.0)
    silent = rms < AUTO_SILENCE_RMS

    if silent:
        app._was_silent = True
        if app._silent_since is None:
            app._silent_since = now
        app._auto_slow *= 0.5
        # SILENCE: the bar IS the cooldown countdown. No drain math,
        # no bleed twitch — the bar simply tracks the remaining time
        # and reaches 0 EXACTLY when the cooldown clears, which is
        # the moment the IDLE change fires. Smooth by construction.
        rem = max(0.0, (app._auto_last_fire + gap) - now)
        meter = min(meter, rem / max(gap, 0.05))
        app._auto_net_rate = -METER_DRAIN_S
        app._auto_eta = rem
        if rem <= 0.0:
            app._silent_since = None
            auto_fire(app, reason="IDLE", hop_pref=True)
            return
    else:
        # TRANSITION INVARIANT: every change fires on bar-FULL (SURGE),
        # bar-EMPTY (IDLE) or timer-done (TIMER/MAXAGE) — never on a
        # raw signal event. Track onset therefore does NOT fire; it
        # PUMPS the bar (a loud return from silence is a strong
        # signal, so the jolt is generous) and the change happens
        # when the bar reaches full like every other transition.
        if app._was_silent:
            meter += 0.35          # onset pump jolt
        app._was_silent = False
        app._silent_since = None
        # pump/deflate: beat envelope lifts the charge, constant
        # drain deflates it between hits
        beat = data.get("beat", 0.0)
        pump = METER_PUMP_FLOOR + beat * METER_PUMP_GAIN
        meter += (pump - METER_DRAIN_S) * dt
        # ramp with the rms (slow-lift so loud-but-unbeaten passages
        # still climb, though slower than a beat-driven track)
        if rms > app._auto_slow * AUTO_SURGE_RATIO:
            meter += dt * 0.06
        # STRONGER PULLDOWN at high intensity: the drain scales with
        # how hot the signal is — driving/loud music deflates the bar
        # much harder between beats, so the pump/deflate cycle reads
        # clearly and the bar isn't pinned near the cap.
        meter -= dt * METER_HISCORE_DRAIN * max(
            0.0, rms - AUTO_SILENCE_RMS)
        # SOFT CAP with breathing bleed while the cooldown runs: the
        # bar may not fill past the plateau — full bar must mean
        # "change is imminent". Strong beats can push a little ABOVE
        # the cap (a visible peek toward the last square), but that
        # excess slowly BLEEDS back down, so instead of sticking at
        # 90% the bar rises, sags, rises again — a tide-like breathing
        # around the plateau. Once the cooldown HAS elapsed, beats
        # can push through to 1.0 and fire within a beat or two.
        if not cooldown_ok and meter > METER_SOFT_CAP:
            excess = meter - METER_SOFT_CAP
            meter -= min(excess, excess * dt * METER_BLEED_RATE
                         + dt * METER_BLEED_MIN)
        if meter >= 1.0 and cooldown_ok:
            auto_fire(app, reason="SURGE", hop_pref=False)
            return
        # ETA for the HUD countdown: with beats pumping, the honest
        # prediction is the cooldown gate — the bar crosses full the
        # moment beats CAN push it there. Peak-over-cap bleed means
        # the visible plateau is where it waits.
        app._auto_net_rate = None   # music: pump rate unknowable
        app._auto_eta = max(0.0, (app._auto_last_fire + gap) - now)

    # clamp + persist for the HUD meter
    app._auto_meter = min(max(meter, 0.0), 1.0)

    # ---- (d) max-age safety valve: unchanged (steady sources that
    # neither silence nor beat-pump the meter still evolve) ----
    if now - app._auto_last_fire >= gap * AUTO_MAXAGE_FACTOR:
        auto_fire(app, reason="MAXAGE", hop_pref=True)


def auto_fire(app, reason, hop_pref=False):
    """Single funnel for all auto triggers. Toasts are suppressed for
    everything fired here — an automatic change shouldn't spray UI
    text; the Auto meter on the HUD shows the auto-randomizer state."""
    app._auto_last_fire = time.perf_counter() - app.t0
    app._auto_battery = 0.0
    app._auto_meter = METER_START      # meter restarts at 20% on change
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
        # GRID DIVERGENCE HOOK (dan, 2026-12-16): sync ON -> children
        # receive the master's scene + config (state broadcast below
        # already carries both). sync OFF -> each opted-in display
        # gets its OWN random scene so all screens differ on every
        # auto change (user answer 1a: 'all different').
        sup = getattr(app, "supervisor", None)
        if sup is not None and not getattr(sup, "_sync_scenes", True):
            try:
                sup.diverge_hop(
                    lambda taken: _pick_diverge_scene(app, taken))
            except Exception as e:
                print("[grid] diverge hop failed: %s" % e, flush=True)


def _pick_diverge_scene(app, taken):
    """Random scene basename for a diverging display, avoiding scenes
    already handed to other displays this hop (and the master's)."""
    from .scenes import SCENE_REGISTRY
    import json as _json
    import os as _os
    enabled = set()
    for path, _ in app.lib.files:
        try:
            with open(path, encoding="utf-8") as f:
                sid = _json.load(f).get("scene")
        except (OSError, ValueError):
            continue
        if isinstance(sid, str):
            enabled.add(sid)
    cur = app.vis.get("scene") if isinstance(
        app.vis.get("scene"), str) else None
    pool = [s for s in SCENE_REGISTRY
            if s in enabled and s not in taken and s != cur]
    return random.choice(pool) if pool else None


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
    import json as _json
    from .vismanage import _scene_list_sync
    _scene_list_sync(app)          # reflect current files/disabled set
    # one pass over the library: scene_id -> any enabled vis file uses it
    enabled_scenes = set()
    for i, (path, _) in enumerate(app.lib.files):
        if not app.scene_list.enabled(i):
            continue
        try:
            with open(path, encoding="utf-8") as f:
                sid = _json.load(f).get("scene")
        except (OSError, ValueError):
            continue
        if isinstance(sid, str):
            enabled_scenes.add(sid)
    candidates = [s for s in SCENE_REGISTRY
                  if s != app.vis.get("scene") and s in enabled_scenes]
    if not candidates:
        app.randomize_config()
        return
    target = random.choice(candidates)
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