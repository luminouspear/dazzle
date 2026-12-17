# dazzle/supervisor.py
#
# The multiprocess display-mode manager (Milestone 1, Windows first).
#
# Responsibilities (deliberately exhaustive — anything global lives
# HERE, nowhere else):
#   * enumerate monitors (windowing._win32_monitors on Windows; graceful
#     single-monitor fallback elsewhere for dev smoke tests)
#   * spawn one display child per EXTRA monitor (monitor 1 keeps the
#     interactive master for v1; children cover 2..N)
#   * own the AudioTap: ONE capture session, one analysis pipeline 
#   * stream band data to every child at ~50 Hz
#   * fan out coordinated autorandom transitions: the supervisor runs
#     the auto_tick clock against a shadow app-like state object and
#     broadcasts {"t":"transition"} with a shared wall-clock `at` so
#     every display flips on the same instant
#   * sole writer of settings.json (children never persist)
#   * heartbeat children; kill+respawn on stall; tear down cleanly
#
# It deliberately does NOT reuse app.App: the interactive master is a
# normal dazzle process (unchanged), and the supervisor is a small
# headless broker. Master and supervisor talk over the same channel so
# master-driven actions (scene cycling, menu changes, autorandom arming)
# reach the broker as commands.

import json
import os
import socket
import subprocess
import sys
import threading
import time

from . import ipc
from . import roles

HB_INTERVAL_S = 1.0          # child -> supervisor
HB_TIMEOUT_S = 6.0           # no heartbeat for this long => respawn
BAND_RATE_HZ = 50
TRANSITION_LEAD_S = 0.25     # broadcast transitions this far ahead
POLL_S = 0.02


class _MonitorInfo(object):
    __slots__ = ("index", "name", "rect")

    def __init__(self, index, name, rect):
        self.index = index          # 1-based
        self.name = name
        self.rect = rect            # (left, top, right, bottom) virtual


def enumerate_monitors():
    """Cross-platform monitor enumeration. Windows: Win32 enums via
    windowing's helpers. Elsewhere: pyglet screens (same order/index
    contract monitor_menu.enumerate_monitors_ui uses, so ordinals
    agree between the menu, the supervisor and the children). Only if
    NO real enumeration works does it fall back to a single fake
    monitor so the broker still runs for protocol smoke tests."""
    out = []
    try:
        from .windowing import _win32_monitors, _rect_of
        for i, e in enumerate(_win32_monitors(), start=1):
            r = _rect_of(e)
            out.append(_MonitorInfo(i, e[1],
                                    (r.left, r.top, r.right, r.bottom)))
    except Exception:
        pass
    if out:
        return out
    # pyglet path (mac/linux dev) — logical-pixel geometry. Kept as
    # (left, top, right, bottom) to match the win32 rect shape; on a
    # Retina display s.width/height are LOGICAL points, which is what
    # the non-win32 child-placement path expects.
    try:
        from .windowing import _screens
        scr = _screens() or []
    except Exception:
        scr = []
    for i, s in enumerate(scr, start=1):
        out.append(_MonitorInfo(i, getattr(s, "name", None)
                                or ("screen-%d" % i),
                                (int(s.x), int(s.y),
                                 int(s.x + s.width),
                                 int(s.y + s.height))))
    if out:
        return out
    # Fallback: pretend there is one 1920x1080 monitor at origin.
    return [_MonitorInfo(1, "primary", (0, 0, 1920, 1080))]


class _DisplayClient(object):
    """One connected child."""

    def __init__(self, conn, addr, display_ordinal):
        self.conn = conn
        self.addr = addr
        self.display = display_ordinal
        self.last_hb = time.monotonic()
        self.spawned_at = time.monotonic()
        self.fs = False            # latest heartbeat fullscreen report

    def send(self, obj):
        try:
            ipc.send_msg(self.conn, obj)
            return True
        except OSError:
            return False


class Supervisor(object):
    def __init__(self):
        self.monitors = enumerate_monitors()
        self.clients = {}               # display_ordinal -> _DisplayClient
        self._listen_sock = None
        self._port = 0
        self._stop = threading.Event()
        self._thread = None
        self._band_thread = None
        self._spawn_procs = {}          # display_ordinal -> Popen
        self._retired = set()           # ordinals closed by the user
        self._last_bands_tx = 0.0
        # saved settings snapshot (settings.json loaded fresh here —
        # the supervisor is the sole writer and reads its own copy)
        try:
            from .windowing import load_settings
            self._settings = load_settings()
        except Exception:
            self._settings = {}
        # Shadow state the broker owns for autorandom decisions. v1:
        # group levels averaged from the newest band frame.
        self._raw_groups = [0.0] * 5
        self._raw_rms = 0.0
        self._raw_beat = 0.0
        self._raw_lock = threading.Lock()
        self._pending_transition = None  # (scene, params, at_unix, reason)
        self.auto_enabled = False
        self.next_auto_check = 0.0
        # SCENE-SYNC + PER-DISPLAY DIVERSION (monitor-menu wiring,
        # 2026-12-16): sync_scenes=True (menu default) pushes the
        # master's scene to every child; a per-display override lets
        # one monitor play its own scene (menu 'C'/'X'). While a
        # display is overridden it is excluded from broadcast_state.
        self._sync_scenes = bool(self._settings.get("sync_scenes", True))
        self._display_scene = {}        # display_ordinal -> basename or None
        self._alive_seen = set()        # ordinals seen connected this run
        self._auto_out = set()          # ordinals opted out of autorandom
        self._auto_pins = set()         # pins created by opt-out (vs C-key)
        # RESPAWN FS HINT (dan, 2026-12-16): ordinal -> last-reported
        # fullscreen flag, stashed at the stall site before the client
        # record is dropped; consumed by _respawn to build the
        # DAZZLE_RESPAWN_FS_<ordinal> env override.
        self._respawn_fs_hint = {}
        self._master_config = None      # last master config snapshot
        # FS REPORT QUEUE (dan, 2026-12-16): (ordinal, fs_bool) tuples
        # drained by the master's render loop to maintain the
        # per-monitor grid_fullscreen persistence map.
        self._fs_updates = []
        self._main_ord = 1              # designated main (menu SHIFT)

    # ---------------- lifecycle ----------------

    def start(self):
        self._listen_sock = socket.socket(socket.AF_INET,
                                          socket.SOCK_STREAM)
        self._listen_sock.setsockopt(socket.SOL_SOCKET,
                                     socket.SO_REUSEADDR, 1)
        self._listen_sock.bind(("127.0.0.1", 0))
        self._listen_sock.listen(8)
        self._listen_sock.settimeout(0.2)
        self._port = self._listen_sock.getsockname()[1]
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()
        self._spawn_children()
        self._band_thread = threading.Thread(target=self._band_loop,
                                             daemon=True)
        self._band_thread.start()

    def stop(self):
        self._stop.set()
        for c in list(self.clients.values()):
            c.send({"t": "quit"})
        time.sleep(0.2)
        for p in self._spawn_procs.values():
            try:
                p.terminate()
            except Exception:
                pass
        try:
            self._listen_sock.close()
        except OSError:
            pass

    def _child_logs(self, display_ordinal):
        """Log files for a display child (dan, 2026-12-15). Children
        were spawned with DEVNULL stdout/stderr, so a child dying at
        import/GLError time was invisible (observed: children 2/3
        spawned, never connected, no clue why). Logs live next to
        settings.json and are OVERWRITTEN per spawn; open in append
        within the run so heartbeats/errors interleave cleanly."""
        import tempfile
        try:
            from .windowing import SETTINGS_PATH
            d = os.path.dirname(SETTINGS_PATH) or "."
        except Exception:
            d = tempfile.gettempdir()
        os.makedirs(d, exist_ok=True)
        tag = "dazzle-display%d" % display_ordinal
        out = open(os.path.join(d, tag + ".log"), "w", buffering=1,
                   encoding="utf-8", errors="replace")
        err = open(os.path.join(d, tag + ".err.log"), "w", buffering=1,
                   encoding="utf-8", errors="replace")
        return out, err

    # ---------------- children ----------------

    def _config_enabled(self, m):
        """True if monitor ordinal m should have a display child per
        settings['monitors'] (schema v2 dict form; legacy bool list and
        missing both mean 'all on'). Main always hosts the master."""
        mons = self._settings.get("monitors")
        if isinstance(mons, dict) and "enabled" in mons:   # tolerate misuse
            return bool(mons["enabled"])
        if isinstance(mons, list) and 1 <= m <= len(mons):
            e = mons[m - 1]
            if isinstance(e, dict):
                return bool(e.get("enabled", True))
            return bool(e)
        return True    # no saved config: every monitor participates

    def _spawn_children(self):
        """(Initial) conform children to the saved config."""
        if os.environ.get("DAZZLE_GRID_ALL") == "1":
            # --all-monitors: ignore the saved config this session —
            # every enumerated monitor gets a child (master covers 1).
            self.apply_monitors(None)
        else:
            self.apply_monitors(self._settings.get("monitors"))
    def rebuild_session(self, mons):
        """CLEAN REBUILD of the display session (dan, 2026-12-16 —
        'confirm = fresh session'): stop EVERY display child, wipe all
        per-session bookkeeping (spawn table, retire marks, per-display
        scene overrides, aliveness), re-enumerate monitors, then spawn
        a fresh child for every enabled ordinal. Replaces the old
        diff/spawn/stop logic for CONFIRMS; on a fresh --display-grid
        launch there is nothing running so it degenerates to plain
        spawn-all (one code path for both). Main-ordinal rules live in
        apply_monitors below (monitor 1 aside — see that docstring).
        DAZZLE_GRID_NO_SPAWN disables spawning (smoke test)."""
        # 1) STOP EVERYTHING — graceful quit over the channel first
        #    (child exits its render loop cleanly), then hard-terminate
        #    any straggler process after a short grace period.
        for d, c in list(self.clients.items()):
            try:
                c.send({"t": "quit"})
            except Exception:
                pass
        time.sleep(0.3)
        for d, p in list(self._spawn_procs.items()):
            if p.poll() is None:
                try:
                    p.terminate()
                except Exception:
                    pass
            print("[supervisor] rebuild: stopped display child %d" % d,
                  flush=True)
        self._spawn_procs.clear()
        for d in list(self.clients):
            self._drop_client(d)
        # 2) WIPE session state — retirement marks and scene overrides
        #    were per-instance; a rebuilt session starts clean. Confirm
        #    is the source of truth: a manually-closed child DOES come
        #    back if its monitor is enabled in the confirmed config.
        self._retired.clear()
        self._display_scene.clear()
        self._auto_out.clear()
        self._auto_pins.clear()
        self._alive_seen.clear()
        # 3) fresh children for everything enabled
        self.apply_monitors(mons)

    def apply_monitors(self, mons):
        """Conform children to the requested config. CALLED FROM TWO
        PATHS (dan, 2026-12-16): rebuild_session (confirm/fresh start —
        state already wiped, spawns fresh) and _spawn_children at
        launch. Ordinal rules: the MAIN ordinal hosts the interactive
        master and never gets a spawned child; OTHER enabled monitors
        get one each. Main can therefore be any ordinal — if the user
        designates 3 as main while the master sits on 1, monitor 3
        gets a spawned (non-interactive) window at confirm and the
        master window simply stays where it is (user decision,
        2026-12-16: 'new main gets a spawned window, master stays
        put'). DAZZLE_GRID_NO_SPAWN disables spawning (smoke test)."""
        if os.environ.get("DAZZLE_GRID_NO_SPAWN") == "1":
            print("[supervisor] --display-grid=only: not spawning "
                  "children")
            return
        # MAIN ORDINAL (confirmed-layout era): read it from the config
        # being applied — the menu always writes exactly one main:true
        # entry. Falls back to the old convention (ordinal 1) for
        # legacy/absent configs. The main ordinal never gets a child;
        # every OTHER enabled ordinal does.
        main_ord = 1
        if isinstance(mons, list):
            for i, e in enumerate(mons):
                if isinstance(e, dict) and e.get("main"):
                    main_ord = i + 1
                    break
        # relay the designation so children on the main can draw the
        # full-screen edge border (user, 2026-12-16: 'if that
        # monitor's already got a dazzle window, the window should get
        # the overlay border'). Sent at hello AND via broadcast below.
        self._main_ord = main_ord
        self._broadcast_main()
        # RE-ENUMERATE + UN-RETIRE (monitor-menu wiring, 2026-12-16):
        # a live confirm can arrive after a monitor was hot-plugged or
        # after the user closed a child — re-scan displays so a newly
        # plugged monitor is spawnable, and clear the retired mark for
        # any ordinal the menu says should be running (a re-enabled
        # monitor must be respawnable; the 'bye' retirement only means
        # 'stop managing THIS instance', not 'forever').
        try:
            self.monitors = enumerate_monitors()
        except Exception as e:
            print("[supervisor] re-enumerate failed: %s" % e)
        for m in self.monitors:
            if self._config_enabled_for(m, mons):
                self._retired.discard(m.index)
        base_env = dict(os.environ)
        base_env.update(roles.child_env(0, self._port))
        base_env.pop(roles.DISPLAY_ENV, None)  # set per child below
        # ENV HYGIENE (fixes spawn cascade, dan 2026-12-15): children
        # inherited DAZZLE_GRID_MASTER/DAZZLE_GRID_ALL from the master's
        # environment, so each child re-booted as ITS OWN grid master —
        # recursive spawn storm, nobody ever acted as a display child.
        base_env.pop("DAZZLE_GRID_MASTER", None)
        base_env.pop("DAZZLE_GRID_ALL", None)
        for m in self.monitors:
            want = self._config_enabled_for(m, mons) and \
                (m.index not in self._retired)
            has = m.index in self._spawn_procs and \
                self._spawn_procs[m.index].poll() is None
            if m.index == main_ord:
                continue    # the main ordinal hosts the interactive master
            if want and not has:
                env = dict(base_env)
                env[roles.DISPLAY_ENV] = str(m.index)
                argv = roles.child_argv(sys.executable,
                                        os.path.dirname(os.path.dirname(
                                            os.path.abspath(__file__))))
                try:
                    lo, le = self._child_logs(m.index)
                    p = subprocess.Popen(argv, env=env,
                                         stdout=lo,
                                         stderr=le,
                                         stdin=subprocess.DEVNULL,
                                         close_fds=False)
                    self._spawn_procs[m.index] = p
                    print("[supervisor] spawned display child %d pid=%d"
                          % (m.index, p.pid))
                except Exception as e:
                    print("[supervisor] spawn failed for display %d: %s"
                          % (m.index, e))
            elif not want and has:
                p = self._spawn_procs.pop(m.index, None)
                if p is not None:
                    try:
                        p.terminate()
                    except Exception:
                        pass
                # client (if connected) will drop via its own 'bye' or
                # heartbeat timeout; drop proactively for snappiness
                self._drop_client(m.index)
                print("[supervisor] stopped display child %d (disabled)"
                      % m.index)

    def _config_enabled_for(self, m, mons):
        """Config test with the caller-provided monitors value."""
        if mons is None:
            return True
        if isinstance(mons, list) and 1 <= m.index <= len(mons):
            e = mons[m.index - 1]
            if isinstance(e, dict):
                return bool(e.get("enabled", True))
            return bool(e)
        return True

    def _feed_bands(self, groups, rms=0.0, beat=0.0):
        """Called by the master's tap integration (see app.py hook) —
        single writer, tiny critical section. rms/beat ride along so
        display children can drive u_rms/u_beat-driven scenes too
        (dan 2026-12-15: children previously got groups only, so
        rms-driven scenes looked frozen on one window)."""
        with self._raw_lock:
            self._raw_groups[:] = groups
            self._raw_rms = float(rms)
            self._raw_beat = float(beat)

    def feed_bands(self, groups, rms=0.0, beat=0.0):
        self._feed_bands(groups, rms, beat)

    # ---------------- server loop ----------------

    def _serve(self):
        while not self._stop.is_set():
            # accept new connections (children reconnect after respawn)
            try:
                conn, addr = self._listen_sock.accept()
            except socket.timeout:
                conn = None
            except OSError:
                conn = None
            if conn is not None:
                conn.setblocking(True)
                hello = self._read_hello(conn)
                if hello is not None:
                    d = hello.get("display")
                    if isinstance(d, int) and d >= 1:
                        # DUPLICATE-ORDINAL GUARD (dan, 2026-12-15): a
                        # child that lost its ordinal (env scrub bug)
                        # announced display 0/0 and silently overwrote
                        # the first — one fed, one starved. Reject
                        # non-positive ordinals loudly; a second hello
                        # for an OCCUPIED ordinal drops the old socket
                        # explicitly (respawn case) instead of leaking.
                        if d in self._retired:
                            print("[supervisor] refusing hello from "
                                  "retired display %d" % d, flush=True)
                            try:
                                c.send({"t": "quit"})
                                c.close()
                            except Exception:
                                pass
                            conn = None
                        elif d in self.clients:
                            print("[supervisor] display %d RE-HELLO — "
                                  "replacing old connection" % d)
                            self._drop_client(d)
                        self.clients[d] = _DisplayClient(conn, addr, d)
                        self._alive_seen.add(d)
                        print("[supervisor] display %d connected (pid %s)"
                              % (d, hello.get("pid")))
                        # bring the newcomer up to date immediately
                        c = self.clients[d]
                        c.send(self._state_msg_for(d))
                        c.send({"t": "main", "ordinal": self._main_ord})
                        if self._pending_transition:
                            sc, par, at, rs = self._pending_transition
                            c.send({"t": "transition", "scene": sc,
                                    "params": par, "at": at,
                                    "reason": rs})
                else:
                    try:
                        conn.close()
                    except OSError:
                        pass

            # handle inbound commands + heartbeats (non-blocking-ish)
            for d, c in list(self.clients.items()):
                msg = self._try_recv(c)
                if msg is None:
                    continue
                t = msg.get("t")
                if t == "hb":
                    c.last_hb = time.monotonic()
                    # FS REPORT (dan, 2026-12-16): child fullscreen
                    # state rides the heartbeat; stored for the master
                    # to fold into the per-monitor grid_fullscreen map
                    # (children can't write settings themselves).
                    if "fs" in msg:
                        c.fs = bool(msg.get("fs"))
                        self._fs_updates.append((d, c.fs))
                elif t == "cmd":
                    self._handle_command(d, msg)
                elif t == "bye":
                    # DELIBERATE CLOSE (dan, 2026-12-15): retire the
                    # ordinal — no respawn on the subsequent heartbeat
                    # silence (closed windows must stay closed).
                    print("[supervisor] display %d retired (closed by "
                          "user)" % d, flush=True)
                    self._retired.add(d)
                    self._drop_client(d)
                    # kill the process if it's still running — a
                    # lingering child would otherwise reconnect and
                    # re-register (then stall again and respawn-loop)
                    p = self._spawn_procs.pop(d, None)
                    if p is not None and p.poll() is None:
                        try:
                            p.terminate()
                        except Exception:
                            pass

            # watchdog: respawn stalled children
            now = time.monotonic()
            for d, c in list(self.clients.items()):
                if now - c.last_hb > HB_TIMEOUT_S:
                    if d in self._retired:
                        # user closed this window; do not resurrect
                        self._drop_client(d)
                        continue
                    print("[supervisor] display %d stalled; dropping"
                          % d)
                    # STASH FS HINT (dan, 2026-12-16): snapshot the
                    # last-reported fullscreen state BEFORE
                    # _drop_client erases the client record — _respawn
                    # consumes this via _respawn_fs_hint (the live
                    # client is gone by then).
                    self._respawn_fs_hint[d] = bool(getattr(c, "fs", False))
                    self._drop_client(d)
                    self._respawn(d)

            time.sleep(POLL_S)

    def _read_hello(self, conn):
        try:
            conn.settimeout(3.0)
            msg = ipc.recv_msg(conn)
            if isinstance(msg, dict) and msg.get("t") == "hello":
                return msg
        except (OSError, ValueError):
            pass
        return None

    def _try_recv(self, c):
        """One message if immediately available, else None. Blocking
        recv would serialize the whole serve loop; rely on hb cadence."""
        try:
            c.conn.setblocking(False)
            return ipc.recv_msg(c.conn)
        except (BlockingIOError, OSError):
            return None
        except ValueError:
            self._drop_client(c.display)
            return None
        finally:
            try:
                c.conn.setblocking(True)
            except OSError:
                pass

    def _drop_client(self, d):
        c = self.clients.pop(d, None)
        if c is not None:
            try:
                c.conn.close()
            except OSError:
                pass

    def _respawn(self, d):
        if os.environ.get("DAZZLE_GRID_NO_SPAWN") == "1":
            return
        if d in self._retired:
            # user closed this window; never resurrect (fix, dan
            # 2026-12-15: the retire set existed but _respawn ignored
            # it, so any stale-stall path re-spawned closed windows)
            print("[supervisor] not respawning retired display %d"
                  % d, flush=True)
            return
        p = self._spawn_procs.get(d)
        if p is not None and p.poll() is None:
            try:
                p.terminate()
            except Exception:
                pass
        env = dict(os.environ)
        env.update(roles.child_env(d, self._port))
        # ENV HYGIENE (same fix as _spawn_children): respawn must not
        # leak master-mode flags into a display child.
        env.pop("DAZZLE_GRID_MASTER", None)
        env.pop("DAZZLE_GRID_ALL", None)
        # RESPAWN FS OVERRIDE (dan, 2026-12-16): snapshot the child's
        # last REPORTED fullscreen state (heartbeats keep c.fs fresh)
        # and pass it to the replacement via env. Without this the
        # respawned child consults the persisted grid_fullscreen map,
        # which can be stale (observed: a WINDOWED child stalled during
        # a hot-reload storm, the watchdog respawned it, and the gate
        # fullscreened it from a stale map — "secondary window suddenly
        # went fullscreen").
        _prior = self.clients.get(d)
        if _prior is not None:
            env["DAZZLE_RESPAWN_FS_%d" % d] = "1" if _prior.fs else "0"
            print("[supervisor] respawn %d carries fs=%s"
                  % (d, bool(_prior.fs)), flush=True)
        else:
            # WATCHDOG PATH (dan, 2026-12-16): _drop_client already ran
            # before _respawn on the stall path, so clients.get(d) is
            # None there — the stall site stashes the pre-death fs
            # flag in _respawn_fs_hint for us to consume.
            hint = self._respawn_fs_hint.pop(d, None)
            if hint is not None:
                env["DAZZLE_RESPAWN_FS_%d" % d] = "1" if hint else "0"
                print("[supervisor] respawn %d carries fs=%s (hint)"
                      % (d, bool(hint)), flush=True)
        argv = roles.child_argv(sys.executable,
                                os.path.dirname(os.path.dirname(
                                    os.path.abspath(__file__))))
        try:
            lo, le = self._child_logs(d)
            p = subprocess.Popen(argv, env=env,
                                 stdout=lo,
                                 stderr=le,
                                 stdin=subprocess.DEVNULL,
                                 close_fds=False)
            self._spawn_procs[d] = p
            print("[supervisor] respawned display %d pid=%d"
                  % (d, p.pid))
        except Exception as e:
            print("[supervisor] respawn failed for %d: %s" % (d, e))

    # ---------------- outbound ----------------

    def _band_loop(self):
        interval = 1.0 / BAND_RATE_HZ
        seq = 0
        while not self._stop.is_set():
            start = time.monotonic()
            with self._raw_lock:
                # JSON-plain floats (fix, dan 2026-12-15): the tap's
                # groups arrive as numpy float32 — json.dumps raised
                # TypeError: Object of type float32 is not JSON
                # serializable, killing the band thread per frame.
                groups = [float(g) for g in self._raw_groups]
                rms = self._raw_rms
                beat = self._raw_beat
            for c in list(self.clients.values()):
                c.send({"t": "bands", "seq": seq, "groups": groups,
                        "rms": rms, "beat": beat})
            seq += 1
            delay = interval - (time.monotonic() - start)
            if delay > 0:
                time.sleep(delay)
            else:
                time.sleep(0.001)

    def _state_msg(self):
        return {"t": "state", "scene": self._current_scene(),
                "params": self._current_params(),
                "config": self._current_config()}

    def _state_msg_for(self, display):
        """State packet for ONE display: its override scene if it has
        one, else the synced scene (monitor-menu wiring, 2026-12-16).
        Carries the master's FULL config snapshot so a synced child can
        render identically (the old scene-name-only packet left every
        child on scene defaults — the '2+3 twin, 1 different' bug)."""
        ov = self._display_scene.get(display)
        return {"t": "state", "scene": ov or self._current_scene(),
                "params": self._current_params(),
                "config": self._current_config()}

    def _current_scene(self):
        return getattr(self, "_scene_override", None)

    def _current_params(self):
        return {}

    def _current_config(self):
        """Latest master config snapshot (None until the master feeds
        one — children fall back to scene defaults as before)."""
        return getattr(self, "_master_config", None)

    def set_sync_scenes(self, sync):
        """Menu 'S' toggle relayed from monapply (live apply)."""
        self._sync_scenes = bool(sync)
        print("[supervisor] sync_scenes=%s" % self._sync_scenes, flush=True)

    def set_main_ordinal(self, ordinal):
        """Designate the main ordinal live (menu SHIFT before confirm —
        the visual edge border follows the designation immediately, no
        window is moved; user decision 2026-12-16)."""
        try:
            self._main_ord = int(ordinal)
        except (TypeError, ValueError):
            return False
        self._broadcast_main()
        print("[supervisor] main ordinal -> %d" % self._main_ord,
              flush=True)
        return True

    def _broadcast_main(self):
        """Tell every connected child which ordinal is main (children
        on the main draw the full-screen edge border)."""
        for c in list(self.clients.values()):
            try:
                c.send({"t": "main", "ordinal": self._main_ord})
            except Exception:
                pass

    def set_display_scene(self, display, scene_basename):
        """Per-display scene override. scene_basename None clears the
        override (that display rejoins scene sync). Ignores unknown
        ordinals and the master's own ordinal (1)."""
        if not isinstance(display, int) or display < 2:
            return False
        if scene_basename:
            self._display_scene[display] = str(scene_basename)
        else:
            self._display_scene.pop(display, None)
        c = self.clients.get(display)
        if c is not None:
            c.send(self._state_msg_for(display))
        print("[supervisor] display %d scene -> %s"
              % (display, scene_basename or "(sync)"), flush=True)
        return True

    def display_status(self):
        """Snapshot for the monitor menu thumbnails: per ordinal,
        whether a live child is connected and what scene it plays.
        [(ordinal, connected, scene_or_None), ...]."""
        out = []
        for m in self.monitors:
            c = self.clients.get(m.index)
            alive = (c is not None
                     and (time.monotonic() - c.last_hb) < 6.0)
            out.append((m.index, alive, self._display_scene.get(m.index)))
        return out

    def _handle_command(self, d, msg):
        """Route child commands. v1: commands from ANY display are
        applied globally (master still owns the interactive session);
        specific per-display scene picking arrives with the per-display
        settings schema."""
        op = msg.get("op")
        print("[supervisor] cmd from display %d: %r" % (d, op))
        # Master side receives these via its own channel client; the
        # broker exposes them for the master to consume (see app hook).
        self._last_cmd = msg
        # LIVE APPLY from a confirmed monitor menu (monapply.py): the
        # payload carries the just-persisted monitors list; re-read
        # settings.json (the master/sole-writer path saved it before
        # sending) and conform children to it.
        if msg.get("t") == "apply_monitors":
            try:
                from .windowing import load_settings
                self._settings = load_settings()
            except Exception:
                pass
            mons = msg.get("monitors", self._settings.get("monitors"))
            if "sync" in msg:
                self.set_sync_scenes(bool(msg.get("sync")))
            self.apply_monitors(mons)
            print("[supervisor] applied monitors from remote confirm")
        # MENU OPS (monitor-menu wiring, 2026-12-16): 'set_sync'
        # relays the S toggle; 'set_display_scene' assigns/clears one
        # monitor's scene (arg None = clear override); 'set_main'
        # designates the main ordinal live (edge border follows).
        elif msg.get("t") == "cmd":
            op = msg.get("op")
            if op == "set_sync":
                self.set_sync_scenes(bool(msg.get("sync")))
            elif op == "set_display_scene":
                self.set_display_scene(
                    msg.get("display"),
                    msg.get("scene"))
            elif op == "set_main":
                self.set_main_ordinal(msg.get("ordinal"))
            elif op == "set_display_auto":
                # PER-MONITOR AUTORANDOM (dan, 2026-12-16): opt a
                # display out of / back into coordinated auto-hops
                self.set_display_auto(
                    msg.get("display"),
                    bool(msg.get("on", True)))
            elif op == "master_config":
                # full-fidelity sync: master posts its snapshot after
                # every config change; state packets carry it onward
                self.feed_config(msg.get("config"))

    def drain_command(self):
        """Master polls this: the newest forwarded command or None."""
        return getattr(self, "_last_cmd", None)

    def set_transition(self, scene, params, reason):
        at = time.time() + TRANSITION_LEAD_S
        self._pending_transition = (scene, params, at, reason)
        for c in list(self.clients.values()):
            c.send({"t": "transition", "scene": scene, "params": params,
                    "at": at, "reason": reason})

    def diverge_hop(self, pick_scene):
        """SYNC-OFF DIVERGENCE (dan, 2026-12-16): called by the master
        when the autorandomizer fires while sync_scenes is OFF. Every
        participating display (no override, not opted out) gets its
        OWN random scene, staggered a hair in time so the flips don't
        look like a machine-gun volley. pick_scene(exclude) -> scene
        basename, supplied by the master from the scene registry."""
        at = time.time() + TRANSITION_LEAD_S
        picked = set()
        for d, c in list(self.clients.items()):
            if d in self._auto_out or d in self._display_scene:
                continue          # opted out or manually pinned: skip
            sc = None
            try:
                sc = pick_scene(picked)
            except Exception:
                sc = None
            if not sc:
                continue
            picked.add(sc)
            # the assignment rides the same override machinery as the
            # M menu C key, but marked ours so the NEXT opt-back-in
            # clears it (set_display_auto manages _auto_pins).
            self._display_scene[d] = sc
            self._auto_pins.add(d)
            c.send({"t": "transition", "scene": sc, "params": None,
                    "at": at, "reason": "AUTO-DIVERGE"})
        print("[supervisor] diverge hop -> %s" % sorted(picked),
              flush=True)

    def broadcast_state(self, scene, params):
        self._scene_override = scene
        self._params_override = params
        for c in list(self.clients.values()):
            # SYNC-AWARE (monitor-menu wiring, 2026-12-16): a display
            # with its own scene override is skipped while sync is on;
            # with sync OFF every display keeps whatever it has unless
            # it has no override (then it follows anyway — sync off
            # means 'diverge allowed', not 'freeze everyone').
            # AUTO-PIN EXCLUSION (dan, 2026-12-16): displays diverged
            # by the auto-hook are pinned regardless of sync state —
            # the master's next config broadcast must not undo their
            # assigned scene.
            if c.display in self._display_scene and \
                    (self._sync_scenes or c.display in self._auto_pins):
                continue
            c.send({"t": "state", "scene": scene, "params": params,
                    "config": self._current_config()})

    def feed_config(self, snapshot):
        """Master's latest config snapshot (scene + indices + overrides
        + filter + clock) for full-fidelity sync broadcasting. Stored
        and merged into every subsequent state packet."""
        try:
            self._master_config = snapshot if isinstance(snapshot,
                                                        dict) else None
        except Exception:
            pass

    def set_display_auto(self, display, on):
        """Per-display autorandom participation (M menu X / child
        opt-outs). False pins that display to its CURRENT scene and
        skips it in coordinated auto-hops; True rejoins the grid
        (state re-sent on next broadcast)."""
        d = display if isinstance(display, int) else None
        if d is None or d < 2:
            return False
        if on:
            self._auto_out.discard(d)
            # if the pin came from an opt-OUT, remove the temporary
            # scene override so the display rejoins sync cleanly (a
            # manual C-key override is kept — X clears it)
            if d in self._auto_pins:
                self._auto_pins.discard(d)
                self._display_scene.pop(d, None)
        else:
            # pin: freeze the display at its override (or current
            # synced) scene — an explicit per-display override achieves
            # this with the existing state machinery
            cur = self._display_scene.get(d) or self._current_scene()
            if cur:
                self._display_scene[d] = cur
            self._auto_out.add(d)
            self._auto_pins.add(d)
        c = self.clients.get(d)
        if c is not None:
            c.send({"t": "auto", "on": bool(on)})
        print("[supervisor] display %d autorandom %s"
              % (d, "ON" if on else "OFF (pinned)"), flush=True)
        return True

    def display_auto_out(self):
        return set(self._auto_out)


def run_supervisor_test():
    """Manual smoke harness:  python -m dazzle.supervisor
    Spawns children for extra monitors (if any), prints channel
    traffic. On macOS: runs the fallback single-monitor path so you can
    verify protocol plumbing without a second display."""
    sup = Supervisor()
    sup.start()
    print("[smoke] listening on port %d, monitors:" % sup._port)
    for m in sup.monitors:
        print("[smoke]   #%d %s %s" % (m.index, m.name, m.rect))
    try:
        t_end = time.monotonic() + 30
        while time.monotonic() < t_end:
            for d, c in list(sup.clients.items()):
                msg = sup._try_recv(c)
                if msg:
                    print("[smoke] from %d: %s" % (d, msg))
            time.sleep(0.25)
    finally:
        sup.stop()
        print("[smoke] done")


if __name__ == "__main__":
    run_supervisor_test()
