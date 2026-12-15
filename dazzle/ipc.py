# dazzle/ipc.py
#
# Supervisor<->display child channel. Milestone 1 transport: localhost
# TCP with length-prefixed JSON messages. Deliberately boring:
# cross-platform, debuggable, and fast enough — band data at 50 Hz is
# a few hundred bytes/frame, and commands are rare.
#
# Protocol:
#   every frame (both directions) = 4-byte little-endian length prefix
#   followed by exactly that many bytes of UTF-8 JSON.
#
# Messages SUPERVISOR -> CHILD:
#   {"t": "bands", "seq": n, "groups": [5 floats], "dt": secs}
#       latest audio band values (raw groups, pre-bands.update). The
#       child applies its own bands.Bands state locally — amount/sens/
#       freeze/speed/hue live per-child so each screen can have its own
#       mix without a round trip.
#   {"t": "state", "scene": path_or_None, "params": {...}}
#       authoritative scene assignment + transition payload. params is
#       opaque scene-parameter JSON the child applies on receipt.
#   {"t": "transition", "scene": ..., "params": {...}, "at": unix_ts,
#        "reason": "..."}
#       a coordinated autorandom change: child schedules the switch for
#       `at` (wall clock) so all displays flip on the same instant.
#   {"t": "quit"}
#
# Messages CHILD -> SUPERVISOR:
#   {"t": "hello", "display": n, "pid": p}
#   {"t": "hb", "fps": f}                    periodic heartbeat
#   {"t": "cmd", "op": "...", "arg": ...}    forwarded user input:
#       ops seen in v1: "cycle_scene", "prev_scene", "random",
#       "toggle_lock", "mode_adjust", "quit". The supervisor applies
#       the op to the app state IT owns and rebroadcasts state.
#
# Failure model:
#   - Child: socket dead => show "connection lost" state and attempt
#     reconnect with backoff; if supervisor never returns, keep
#     rendering last state (wallpaper must not go black).
#   - Supervisor: heartbeat timeout => kill and respawn child.

import json
import socket
import struct

HEADER = struct.Struct("<I")
MAX_MSG = 4 * 1024 * 1024


def send_msg(sock, obj):
    """Length-prefix + send one JSON message. Raises on socket death."""
    data = json.dumps(obj, separators=(",", ":")).encode("utf-8")
    if len(data) > MAX_MSG:
        raise ValueError("ipc message too large: %d" % len(data))
    sock.sendall(HEADER.pack(len(data)) + data)


def recv_msg(sock):
    """Blocking read of one JSON message, or None on clean close."""
    hdr = _recv_exact(sock, HEADER.size)
    if hdr is None:
        return None
    (n,) = HEADER.unpack(hdr)
    if n > MAX_MSG:
        raise ValueError("ipc length prefix too large: %d" % n)
    body = _recv_exact(sock, n)
    if body is None:
        return None
    return json.loads(body.decode("utf-8"))


def _recv_exact(sock, n):
    buf = bytearray()
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            return None
        buf.extend(chunk)
    return bytes(buf)


class Client(object):
    """Child-side connection with reconnect/backoff. Non-blocking
    enough for the render loop: poll() does at most one select."""

    def __init__(self, host="127.0.0.1", port=0):
        self.host = host
        self.port = port
        self.sock = None
        self.backoff = 0.5
        self._next_try = 0.0

    def connect(self, timeout=2.0):
        try:
            s = socket.create_connection((self.host, self.port),
                                         timeout=timeout)
            s.setblocking(False)
            self.sock = s
            self.backoff = 0.5
            return True
        except OSError:
            return False

    @property
    def connected(self):
        return self.sock is not None

    def poll(self, deadline=0.0):
        """Returns next message or None. Never raises on a dead peer;
        drops the socket instead (caller sees connected == False)."""
        if self.sock is None:
            import time
            if time.monotonic() >= self._next_try:
                if not self.connect(timeout=1.0):
                    import time
                    self._next_try = time.monotonic() + self.backoff
                    self.backoff = min(self.backoff * 2, 8.0)
            return None
        try:
            import select
            r, _, _ = select.select([self.sock], [], [], deadline)
            if not r:
                return None
            return recv_msg(self.sock)
        except (OSError, ValueError):
            self._drop()
            return None

    def send(self, obj):
        if self.sock is None:
            return False
        try:
            send_msg(self.sock, obj)
            return True
        except OSError:
            self._drop()
            return False

    def _drop(self):
        if self.sock is not None:
            try:
                self.sock.close()
            except OSError:
                pass
        self.sock = None
