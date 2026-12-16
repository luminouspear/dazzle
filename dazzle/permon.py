# dazzle/permon.py
#
# Per-monitor settings namespace (schema v2, dan 2026-12-15).
#
# Model: the FLAT settings keys (last_visualization, disabled_scenes,
# disabled_filters, disabled_fonts, filter, show_hud, audio_source,
# audio_device, ...) remain the single-monitor truth AND are monitor
# 1's record conceptually. `per_monitor` maps ORDINAL STRINGS ("2",
# "3", ...) onto divergent copies of exactly those keys:
#
#   "per_monitor": { "2": { "filter": 0, "show_hud": false, ... } }
#
# Resolution rule (uniform, no special cases):
#   READ:  per_monitor[str(ord)][key] if present, else the flat key.
#   WRITE: ordinal 1 / master process -> flat key (as today);
#          ordinal >= 2 (display child) -> materialize per_monitor
#          entry on first write, then diverge.
#
# Migration is therefore a non-event: fresh installs and single-
# monitor users never grow a per_monitor dict; divergence begins the
# moment a child writes. Sanitized wholesale by windowing.py.
#
# Scoped keys (the ones the multi-monitor spec calls per-monitor):
PER_MON_KEYS = (
    "last_visualization", "disabled_scenes", "disabled_filters",
    "disabled_fonts", "filter", "show_hud",
    "audio_source", "audio_device",
    # GRID AUTORANDOM OPT-OUT (dan, 2026-12-16): per-monitor switch.
    # None inherits the master's auto_random_mode; True/False pin
    # participaton ON/OFF regardless of the master's mode.
    "auto_random_mode",
)


def focus_ordinal(app):
    """Which monitor ordinal does THIS process's user input act on?
    Display child -> its assigned ordinal; master -> the monitor the
    master window is on (ordinal 1 in every single-monitor setup)."""
    dc = getattr(app, "display_child", None)
    if dc is not None:
        return dc.display or 1
    try:
        from .monitor_menu import current_monitor_ordinal
        return current_monitor_ordinal(app)
    except Exception:
        return 1


def pm_dict(app, create=False):
    """The per_monitor mapping from settings (or a new empty one).
    Returns None if absent and create is False."""
    pm = app.settings.get("per_monitor")
    if not isinstance(pm, dict):
        if create:
            pm = {}
            app.settings["per_monitor"] = pm
        else:
            return None
    return pm


def get_for_monitor(app, ordinal, key, default=None):
    """Scoped read: per_monitor entry wins, flat key inherits."""
    if key not in PER_MON_KEYS:
        # non-scoped keys are global by design; plain lookup
        return app.settings.get(key, default)
    pm = pm_dict(app)
    if pm is not None:
        ent = pm.get(str(int(ordinal)))
        if isinstance(ent, dict) and key in ent:
            return ent[key]
    return app.settings.get(key, default)


def set_for_monitor(app, ordinal, key, value):
    """Scoped write: master (ordinal 1 context) keeps the flat key;
    a child materializes then writes its per_monitor entry."""
    if key not in PER_MON_KEYS:
        app.settings[key] = value
        return
    if not isinstance(ordinal, int) or ordinal <= 1:
        app.settings[key] = value
        return
    pm = pm_dict(app, create=True)
    ent = pm.get(str(ordinal))
    if not isinstance(ent, dict):
        ent = {}
        pm[str(ordinal)] = ent
    ent[key] = value
