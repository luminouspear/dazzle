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
        self._have_state = False
        self._pending_transition = None   # (scene, params, at)
        self._last_hb_tx = 0.0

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
            g = msg.get("groups")
            if isinstance(g, list) and len(g) == len(self._raw_groups):
                try:
                    self._raw_groups = [float(x) for x in g]
                except (TypeError, ValueError):
                    pass
        elif t == "state":
            scene = msg.get("scene")
            if scene:
                self._switch_scene(scene)
            self._have_state = True
        elif t == "transition":
            sc = msg.get("scene")
            at = msg.get("at")
            try:
                at = float(at)
            except (TypeError, ValueError):
                at = time.time()
            if sc:
                self._pending_transition = (sc, msg.get("params"), at)
        elif t == "quit":
            raise SystemExit(0)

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
                    self.app.load_index(i, reseed=True)
                    return
                except Exception:
                    return

    # ------------- coordination -------------

    def tick_transition(self):
        """Fire a pending coordinated transition when its wall-clock
        instant arrives. Call once per frame."""
        pend = self._pending_transition
        if pend is None:
            return
        scene, params, at = pend
        if time.time() >= at - SCENE_SWITCH_EPS:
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
        Bands.update consumes exactly this shape (list of 5 floats)."""
        return self._raw_groups

    def hb_due(self):
        now = time.monotonic()
        if now - self._last_hb_tx >= HB_INTERVAL_S:
            self._last_hb_tx = now
            self.client.send({"t": "hb", "fps":
                              round(getattr(self.app, "fps_smooth", 0.0),
                                    1)})
