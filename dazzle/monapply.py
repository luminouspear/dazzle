# dazzle/monapply.py
#
# Master-side bridge that APPLIES a confirmed monitor-menu config.
# The monitor menu (monitor_menu.py) confirms a layout; this module
# makes it real. Two situations, auto-detected:
#
#   * master IS the supervisor (--display-grid mode): applies the
#     layout live via Supervisor.apply_monitors (diff: spawn newly
#     enabled ordinals, stop disabled ones). The supervisor keeps
#     settings.json as the sole persistent record (it loaded its own
#     copy; monitor_menu already saved via persist_state BEFORE the
#     supervisor re-reads on apply).
#   * supervisor lives elsewhere (multi-window dev setups): sends
#     {"t":"apply_monitors", "monitors":[...], "sync":bool} over the
#     IPC channel for the remote supervisor to apply.
#   * normal single-process launch (no role): settings.json is the
#     whole story — the config takes effect at the NEXT multiprocess
#     launch. Announce that in the console line.

from . import roles


def apply_confirmed(app, monitors, sync_scenes):
    """Called by MonitorMenu._apply after persist: bring the runtime
    in line with the confirmed config. Best-effort; failures print,
    never raise — the menu closes regardless."""
    try:
        # 1) the common case: promote this master to grid supervisor
        #    on demand — --display-grid launch OR a live confirm from
        #    the M menu on a normal launch (menu is the front door).
        sup = getattr(app, "supervisor", None)
        if sup is None:
            from .app import promote_grid_master
            sup = promote_grid_master(app)
        if sup is not None:
            # REBUILD, NOT DIFF (dan, 2026-12-16): confirm means a
            # FRESH SESSION — stop every running display child, wipe
            # session state, respawn per the confirmed config. The old
            # call (sup.apply_monitors) was the launch-time DIFF path:
            # it only spawns ordinals missing from its proc table and
            # never stops existing windows, so a confirm on a running
            # grid ADDED three more windows instead of restarting.
            sup.rebuild_session(monitors)
            print("[monapply] applied live via supervisor (rebuild)")
            return True
        # 2) a display child or remote-supervisor topology: send the
        #    config upstream over the channel for whoever owns
        #    spawning to apply. (display children NEVER reach here —
        #    input.py b/n-style events route to them, but a child's
        #    monitor_menu is disabled in v1.)
        port = roles.channel_port()
        if port:
            from .ipc import Client
            c = Client(port=port)
            c.connect(timeout=1.0)
            if c.connected:
                c.send({"t": "cmd", "op": "apply_monitors",
                        "monitors": monitors,
                        "sync": bool(sync_scenes)})
                print("[monapply] sent config upstream for live apply")
                return True
        # 3) plain single-process launch: nothing to apply live.
        print("[monapply] config saved; applies on next display-grid "
              "launch")
        return False
    except Exception as e:
        print("[monapply] live apply failed: %s" % e)
        return False
