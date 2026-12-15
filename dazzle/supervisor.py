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
    windowing's helpers. Elsewhere (dev on mac/linux): single fake
    monitor so the broker still runs for protocol smoke tests."""
    try:
        from .windowing import _win32_monitors, _rect_of
        out = []
        for i, e in enumerate(_win32_monitors(), start=1):
            r = _rect_of(e)
            out.append(_MonitorInfo(i, e[1],
                                    (r.left, r.top, r.right, r.bottom)))
        if out:
            return out
    except Exception:
        pass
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
        self._raw_lock = threading.Lock()
        self._pending_transition = None  # (scene, params, at_unix, reason)
        self.auto_enabled = False
        self.next_auto_check = 0.0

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
        self.apply_monitors(self._settings.get("monitors"))

    def apply_monitors(self, mons):
        """LIVE CONFIG APPLY (confirmed from the monitor menu, dan
        2026-12-15). Diff the requested set against running children:
        spawn newly-enabled ordinals, terminate (main exempted and
        extra monitor 1 aside — monitor 1 hosts the interactive
        master) disabled ordinals. DAZZLE_GRID_NO_SPAWN disables
        spawning (smoke test). Idempotent; callable repeatedly."""
        if os.environ.get("DAZZLE_GRID_NO_SPAWN") == "1":
            print("[supervisor] --display-grid=only: not spawning "
                  "children")
            return
        base_env = dict(os.environ)
        base_env.update(roles.child_env(0, self._port))
        base_env.pop(roles.DISPLAY_ENV, None)  # set per child below
        for m in self.monitors:
            want = self._config_enabled_for(m, mons)
            has = m.index in self._spawn_procs and \
                self._spawn_procs[m.index].poll() is None
            if m.index == 1:
                continue    # monitor 1 hosts the interactive master
            if want and not has:
                env = dict(base_env)
                env[roles.DISPLAY_ENV] = str(m.index)
                argv = roles.child_argv(sys.executable,
                                        os.path.dirname(os.path.dirname(
                                            os.path.abspath(__file__))))
                try:
                    p = subprocess.Popen(argv, env=env,
                                         stdout=subprocess.DEVNULL,
                                         stderr=subprocess.DEVNULL,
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

    def _feed_bands(self, groups):
        """Called by the master's tap integration (see app.py hook) —
        single writer, tiny critical section."""
        with self._raw_lock:
            self._raw_groups[:] = groups

    def feed_bands(self, groups):
        self._feed_bands(groups)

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
                    if isinstance(d, int):
                        self.clients[d] = _DisplayClient(conn, addr, d)
                        print("[supervisor] display %d connected (pid %s)"
                              % (d, hello.get("pid")))
                        # bring the newcomer up to date immediately
                        c = self.clients[d]
                        c.send(self._state_msg())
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
                elif t == "cmd":
                    self._handle_command(d, msg)
                elif t == "bye":
                    self._drop_client(d)

            # watchdog: respawn stalled children
            now = time.monotonic()
            for d, c in list(self.clients.items()):
                if now - c.last_hb > HB_TIMEOUT_S:
                    print("[supervisor] display %d stalled; dropping"
                          % d)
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
        p = self._spawn_procs.get(d)
        if p is not None and p.poll() is None:
            try:
                p.terminate()
            except Exception:
                pass
        env = dict(os.environ)
        env.update(roles.child_env(d, self._port))
        argv = roles.child_argv(sys.executable,
                                os.path.dirname(os.path.dirname(
                                    os.path.abspath(__file__))))
        try:
            p = subprocess.Popen(argv, env=env,
                                 stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL,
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
                groups = list(self._raw_groups)
            for c in list(self.clients.values()):
                c.send({"t": "bands", "seq": seq, "groups": groups})
            seq += 1
            delay = interval - (time.monotonic() - start)
            if delay > 0:
                time.sleep(delay)
            else:
                time.sleep(0.001)

    def _state_msg(self):
        return {"t": "state", "scene": self._current_scene(),
                "params": self._current_params()}

    def _current_scene(self):
        return getattr(self, "_scene_override", None)

    def _current_params(self):
        return {}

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
            self.apply_monitors(mons)
            print("[supervisor] applied monitors from remote confirm")

    def drain_command(self):
        """Master polls this: the newest forwarded command or None."""
        return getattr(self, "_last_cmd", None)

    def set_transition(self, scene, params, reason):
        at = time.time() + TRANSITION_LEAD_S
        self._pending_transition = (scene, params, at, reason)
        for c in list(self.clients.values()):
            c.send({"t": "transition", "scene": scene, "params": params,
                    "at": at, "reason": reason})

    def broadcast_state(self, scene, params):
        self._scene_override = scene
        self._params_override = params
        for c in list(self.clients.values()):
            c.send({"t": "state", "scene": scene, "params": params})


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
