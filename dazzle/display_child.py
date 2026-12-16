# dazzle/display_child.py
#
# The display-role child process. Lifecycle (called from app.run() via
# the roles gate — see app.py::_display_mode_split):
#
#   1. read role env (roles.display_ordinal / channel_port)
#   2. connect to the supervisor, send hello
#   3. drive a normal render loop over the ASSIGNED monitor:
#        - borderless fullscreen on the monitor rect (Windows: exact
#          virtual-desktop rect from the supervisor's enumeration
#          relayed in the initial state packet; we size by pyglet
#          get_screens() matching by index instead of win32 again)
#        - consume {"t":"bands"} into self._raw_groups (replaces
#          AudioTap.tap.poll(); NO capture, NO devices, NO welcome)
#        - apply {"t":"transition"} at its wall-clock `at` instant
#        - forward user input as {"t":"cmd", ...} upstream
#        - heartbeat at HB_INTERVAL_S
#   4. on channel death: keep rendering last-known bands (a wallpaper
#      must never go black), retry connect with backoff
#
# Everything audio-config-related is skipped: no AudioTap, no
# maybe_clear_stale_device, no audio-source cycling.

import os
import time

from . import ipc
from . import roles

HB_INTERVAL_S = 1.0
SCENE_SWITCH_EPS = 0.05     # wall-clock tolerance for coordinated flips


class DisplayChild(object):
    def __init__(self, app):
        self.app = app
        self.display = roles.display_ordinal() or 0
        port = roles.channel_port() or 0
        self.client = ipc.Client(port=port)
        self._raw_groups = [0.0] * 5
        self._raw_rms = 0.0
        self._raw_beat = 0.0
        self._have_state = False
        self._last_band_rx = 0.0     # monotonic time of last bands frame
        self._band_stall_warned = False
        self._pending_transition = None   # (scene, params, at)
        self._last_hb_tx = 0.0
        self._main_ordinal = 0   # designated main (0 = unknown yet)
        self._disconn_since = None   # orphan-suicide timer (see hb_due)
        # PER-MONITOR AUTORANDOM (dan, 2026-12-16): True = this display
        # opted OUT of coordinated auto-hops (M menu A / child local A).
        self._auto_out = False
        # GRID SEED SYNC: master's seed stashed before a scene switch
        self._pending_seed = None

    # ------------- channel -------------

    def start(self):
        self.client.connect(timeout=2.0)
        if self.client.connected:
            self.client.send({"t": "hello", "display": self.display,
                              "pid": os.getpid()})
        else:
            print("[display %d] supervisor not reachable yet; will "
                  "retry" % self.display)

    def pump(self):
        """Call once per frame from App.render (before band sampling)."""
        while True:
            msg = self.client.poll(deadline=0.0)
            if msg is None:
                return
            self._apply(msg)
        # (poll() drains one message per call by design; loop above
        # only iterates twice max because poll returns after one select)

    def _apply(self, msg):
        if not isinstance(msg, dict):
            return
        t = msg.get("t")
        if t == "bands":
            self._last_band_rx = time.monotonic()
            self._band_stall_warned = False
            g = msg.get("groups")
            if isinstance(g, list) and len(g) == len(self._raw_groups):
                try:
                    self._raw_groups = [float(x) for x in g]
                except (TypeError, ValueError):
                    pass
            # meters ride along (dan 2026-12-15): u_rms/u_beat-driven
            # scenes need them; absent = zero (old supervisors OK).
            try:
                self._raw_rms = float(msg.get("rms") or 0.0)
                self._raw_beat = float(msg.get("beat") or 0.0)
            except (TypeError, ValueError):
                pass
        elif t == "state":
            scene = msg.get("scene")
            # FULL-FIDELITY SYNC (dan, 2026-12-16): apply the master's
            # config snapshot (QWERTY indices/overrides/filter/clock)
            # so a synced child renders IDENTICALLY to the master —
            # the old scene-name-only packet left children on scene
            # defaults (the '2+3 twin, master different' symptom).
            # Seed TOO: _switch_scene used load_index(reseed=True) so
            # every child rolled a fresh random seed — screens rendered
            # the same scene 'in different ways'. The master's seed is
            # stashed BEFORE the switch; _switch_scene respects it.
            cfg = msg.get("config")
            if isinstance(cfg, dict):
                try:
                    from .presets import apply_config
                    apply_config(self.app, cfg, respect_locks=False)
                except Exception as e:
                    print("[display %d] config apply failed: %s"
                          % (self.display, e), flush=True)
            seed = cfg.get("seed") if isinstance(cfg, dict) else None
            if isinstance(seed, int) and seed > 0:
                self._pending_seed = seed
            if scene:
                self._switch_scene(scene)
            if isinstance(seed, int) and seed > 0:
                self.app.seed = seed
            self._have_state = True
        elif t == "auto":
            # PER-MONITOR AUTORANDOM (dan, 2026-12-16): supervisor
            # confirms this display's participation state.
            on = bool(msg.get("on", True))
            self._auto_out = not on
            print("[display %d] autorandom %s"
                  % (self.display, "ON" if on else "OFF"), flush=True)
        elif t == "transition":
            sc = msg.get("scene")
            at = msg.get("at")
            try:
                at = float(at)
            except (TypeError, ValueError):
                at = time.time()
            if sc:
                self._pending_transition = (sc, msg.get("params"), at)
        elif t == "main":
            # MAIN DESIGNATION (dan, 2026-12-16): this child's ordinal
            # is the designated main — draw the full-screen edge border
            # (overlays read display_child.is_main_window).
            try:
                self._main_ordinal = int(msg.get("ordinal"))
            except (TypeError, ValueError):
                pass
        elif t == "quit":
            raise SystemExit(0)
        elif t == "opt_auto":
            # child-local A: the child asks the supervisor to toggle
            # ITS OWN participation (M-menu parity without the menu)
            self.toggle_auto_opt()

    def is_main_window(self):
        """True if THIS child sits on the designated main monitor."""
        return self._main_ordinal == self.display and self.display > 0

    def toggle_auto_opt(self):
        """Flip THIS display's autorandom participation and tell the
        supervisor. Opting OUT pins the display to its current scene
        locally (the supervisor also records it so coordinated hops
        skip this ordinal)."""
        self._auto_out = not self._auto_out
        try:
            self.client.send({"t": "cmd", "op": "set_display_auto",
                              "display": self.display,
                              "on": not self._auto_out})
        except Exception:
            pass
        if self._auto_out:
            self._pending_transition = None   # never fire a queued hop
        print("[display %d] autorandom %s (local toggle)"
              % (self.display, "OFF" if self._auto_out else "ON"),
              flush=True)

    def _switch_scene(self, scene_path):
        """Switch to a scene by library path. v1 mapping: basename
        match against the visualization library, mirroring the
        'last_visualization' restore logic in App.__init__."""
        import os as _os
        lib = getattr(self.app, "lib", None)
        if lib is None:
            return
        base = _os.path.basename(str(scene_path))
        for i, (path, _) in enumerate(lib.files):
            if _os.path.basename(path) == base:
                try:
                    # GRID SEED SYNC (dan, 2026-12-16): a stashed master
                    # seed (set just before the switch by the state
                    # handler) overrides the random reseed so synced
                    # screens render identically.
                    pend = getattr(self, "_pending_seed", None)
                    if isinstance(pend, int) and pend > 0:
                        self.app.load_index(i, reseed=False)
                        self.app.seed = pend
                        self._pending_seed = None
                    else:
                        self.app.load_index(i, reseed=True)
                    return
                except Exception:
                    return

    # ------------- coordination -------------

    def tick_transition(self):
        """Fire a pending coordinated transition when its wall-clock
        instant arrives. Call once per frame. A display opted out of
        autorandom never fires queued hops (its pin message also
        clears the queue, but belt-and-braces here)."""
        if self._auto_out:
            self._pending_transition = None
            return
        pend = self._pending_transition
        if pend is None:
            return
        scene, params, at = pend
        if time.time() >= at - SCENE_SWITCH_EPS:
            # seed sync: nothing stashed for diverge hops — the
            # diversified display SHOULD look different anyway, so a
            # fresh reseed is correct here. Clear and switch.
            self._pending_seed = None
            self._switch_scene(scene)
            self._pending_transition = None

    # ------------- input forwarding -------------

    def send_cmd(self, op, arg=None):
        msg = {"t": "cmd", "op": op}
        if arg is not None:
            msg["arg"] = arg
        self.client.send(msg)

    # ------------- audio shim -------------

    def band_raw_groups(self):
        """Replacement for tap.poll()["groups"] in the child: bands.
        Bands.update consumes exactly this shape (list of 5 floats).
        FULL METER SHAPE (fix, dan 2026-12-15): consumers downstream
        (autorandom reads data["rms"]) expect every key tap.poll()
        returns; a groups-only dict raised KeyError 'rms' per frame in
        the child render loop. Zeros are correct — the child has no
        meters; meter-derived UI is master-side."""
        return {"groups": self._raw_groups,
                "rms": self._raw_rms, "beat": self._raw_beat,
                "source": "display-child",
                "l_rms": 0.0, "r_rms": 0.0, "balance": 0.0,
                "corr": 0.0, "side": 0.0,
                "centroid": 0.0, "flux": 0.0,
                "gate_rms": 0.0, "agc_gain": 0.0, "floor_rms": 0.0}

    def hb_due(self):
        # BAND STALL DIAGNOSTIC (dan 2026-12-15): a child rendering with
        # dead band data (EQ frozen, no audio response) printed nothing
        # before; if no bands frame arrives for 5s, say so ONCE per
        # episode with the connection state — distinguishes "supervisor
        # never sends me" from "I am not connected" from "connected but
        # colliding ordinal".
        now = time.monotonic()
        if now - self._last_band_rx > 5.0 and not self._band_stall_warned:
            self._band_stall_warned = True
            print("[display %d] NO BANDS for %.0fs (connected=%s, "
                  "ordinal=%s, pid=%d) — supervisor not streaming to "
                  "me" % (self.display, now - self._last_band_rx,
                          self.client.connected, self.display,
                          os.getpid()), flush=True)
        # ORPHAN SUICIDE (dan, 2026-12-16): a child deliberately keeps
        # rendering through brief supervisor drops (a wallpaper must
        # never go black) — but a supervisor that is DEAD FOREVER (its
        # process force-exited, crashed, or was killed) must not leave
        # an immortal child: they accumulated into a screen-full of
        # zombie python processes (observed: 8+ orphans after watchdog
        # force-exits). If disconnected this long, the supervisor is
        # not coming back — exit and take the window down with us.
        # Disconnected 60s = far beyond any reconnect backoff cycle.
        if not self.client.connected:
            if self._disconn_since is None:
                self._disconn_since = now
            elif now - self._disconn_since > 60.0:
                print("[display %d] supervisor gone %.0fs — orphan "
                      "exit (pid %d)" % (self.display,
                                         now - self._disconn_since,
                                         os.getpid()), flush=True)
                raise SystemExit(0)
        else:
            self._disconn_since = None
        now = time.monotonic()
        if now - self._last_hb_tx >= HB_INTERVAL_S:
            self._last_hb_tx = now
            # FS REPORT RIDES THE HEARTBEAT (dan, 2026-12-16): children
            # never write settings.json; the heartbeat carries this
            # display's fullscreen state so the MASTER can maintain
            # the per-monitor 'grid_fullscreen' map that drives the
            # ready-frame auto-fullscreen at next launch/rebuild.
            try:
                from .windowing import is_fullscreen
                fs_now = bool(is_fullscreen(self.app))
            except Exception:
                fs_now = False
            if fs_now != getattr(self, "_fs_reported", None):
                self._fs_reported = fs_now
            self.client.send({"t": "hb", "fps":
                              round(getattr(self.app, "fps_smooth", 0.0),
                                    1),
                              "fs": fs_now})
