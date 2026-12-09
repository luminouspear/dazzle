# dazzle/audio_linux.py
# Linux capture backend: system-audio loopback via PulseAudio /
# PipeWire, implemented by driving the standard command-line capture
# utilities in a subprocess and feeding their PCM output into dazzle's
# capture worker.
#
# WHY A SUBPROCESS: modern Linux audio stacks expose a "monitor"
# source for every output sink — a true OS-level loopback that needs
# no virtual driver and no special privileges. `parec` (PulseAudio,
# also present as a compatibility layer under PipeWire's
# pipewire-pulse) and `pw-record` (PipeWire) both read it from the
# command line. Shelling out keeps dazzle dependency-free (no PyAudio,
# no PulseAudio C bindings) and keeps a misbehaving audio stack from
# destabilizing the capture worker itself.
#
# PIPELINE CONTRACT (consumed by audio.py's _capture_worker):
#   capture_frames(device_substr) is a GENERATOR yielding mono
#   float32 blocks of exactly BLOCK frames at SAMPLE_RATE — the
#   identical shape soundcard's rec.record(numframes=BLOCK)
#   produces. Device-loss semantics are shared too: a RuntimeError
#   from the generator maps to the same invalidate/reconnect path a
#   WASAPI endpoint loss takes on Windows, so all existing recovery
#   behavior is reused unchanged.
#
# PLATFORM DETECTION: is_linux() is the single switch audio.py uses;
# it returns True only on the Linux platform itself (including WSL2),
# never on macOS or Windows, where soundcard remains the backend.
#
# DEFAULT-TARGET POLICY (fix for the "pw-record starts, stream ends
# every ~1 s, forever" failure): pw-record invoked WITHOUT --target
# records the default CAPTURE device (a microphone), not the sink
# monitor — and some PipeWire graphs (virtual sinks from Sunshine,
# etc.) expose NO monitor nodes by name at all, so even
# <sink>.monitor and @DEFAULT_MONITOR@ fail with "no target node
# available". Resolution order therefore is:
#   1. user's pinned substring -> monitor/sink node (pw-dump match);
#   2. default sink's OBJECT SERIAL via pw-dump — newer pw-record
#      builds resolve --target against the object serial, NOT the
#      legacy numeric node id; passing the node id fails with
#      "no target node available";
#   3. default sink's legacy numeric node id (older builds);
#   4. "<default-sink>.monitor" name;
#   5. @DEFAULT_MONITOR@ token;
#   6. bare invocation (last resort).
# The target is re-resolved on every reconnect, so sink changes and
# device swaps are picked up.
#
# CIRCUIT BREAKER: a capture child that dies within _FAST_DEATH_LIMIT
# seconds _FAST_DEATH_RUN times in a row is treated as a broken stack,
# not a transient device loss — capture_frames raises RuntimeError so
# audio.py's worker restart path takes over with its own (slower)
# backoff, instead of hammering the audio server once per second.
#
# STDERR POLICY: capture children's stderr is drained (never dumped
# straight to the console) and its last lines are echoed when a stream
# dies abnormally, so pw-record/parec failures are diagnosable from
# the app log instead of disappearing into DEVNULL.

import shutil
import subprocess
import sys
import threading
import time

import numpy as np

from .constants import SAMPLE_RATE, BLOCK

# ---- subprocess reader tuning ----
# parec/pw-record deliver raw 16-bit stereo frames; converted to mono
# and scaled to [-1, 1) this matches the float pipeline soundcard fed.
_RAW_BYTES_PER_FRAME = 4        # int16 x 2 channels

# If the child stops producing bytes for longer than this, treat it
# as a dead pipe and raise so the outer retry loop can reconnect.
_PIPE_STALL_SECONDS = 5.0

# ---- fast-death circuit breaker ----
_FAST_DEATH_LIMIT = 3.0   # child lived less than this = "fast death"
_FAST_DEATH_RUN = 5       # consecutive fast deaths before giving up

# Log at most this many lines of the child's stderr when a stream dies.
_STDERR_TAIL_LINES = 4


def is_linux():
    """True on the Linux platform (real Linux, not macOS/Windows).
    WSL2 reports Linux and PulseAudio/PipeWire interop is common
    there, so it is included."""
    return sys.platform.startswith("linux")


def _pick_tool():
    """Return the list of available system capture utilities in
    preference order. Preference order: pw-record (PipeWire native) is
    the modern default on current distros; parec works under the
    PulseAudio compat layer on both old and new stacks. The list form
    lets capture_frames rotate through ALL available tools on
    consecutive fast deaths, so one broken client (e.g. pw-record
    unable to attach on some PipeWire builds) never permanently
    disables capture while a sibling tool works."""
    tools = [tool for tool in ("pw-record", "parec")
             if shutil.which(tool)]
    return tools


def _pw_dump_nodes():
    """Enumerate PipeWire nodes via `pw-dump` with numeric ids.
    Returns a list of dicts {id, name, media_class}. Empty on failure.
    pw-dump (not pw-cli) is used because pw-cli's output strips ids
    from prop lines on some versions and its id lines parse badly."""
    try:
        out = subprocess.run(
            ["pw-dump"], capture_output=True, text=True, timeout=5.0)
        if out.returncode != 0 or not out.stdout.strip():
            return []
        import json
        objs = json.loads(out.stdout)
        nodes = []
        for obj in objs:
            if obj.get("type") != "PipeWire:Interface:Node":
                continue
            info = obj.get("info") or {}
            props = info.get("props") or {}
            media = props.get("media.class") or ""
            if not media.startswith("Audio/"):
                continue
            nodes.append({
                "id": obj.get("id"),
                "serial": props.get("object.serial"),
                "name": props.get("node.name") or "",
                "media_class": media,
            })
        return nodes
    except Exception:
        return []


def _pw_default_sink():
    """Default sink NAME, preferring pactl (cheap) over a pw-dump
    metadata pass. Empty string when unknown."""
    try:
        out = subprocess.run(
            ["pactl", "get-default-sink"], capture_output=True,
            text=True, timeout=2.0)
        name = out.stdout.strip()
        if name:
            return name
    except Exception:
        pass
    try:
        out = subprocess.run(
            ["pw-dump"], capture_output=True, text=True, timeout=5.0)
        import json
        objs = json.loads(out.stdout)
        for obj in objs:
            if obj.get("type") != "PipeWire:Interface:Metadata":
                continue
            for entry in obj.get("metadata") or []:
                if "default.audio.sink" in (entry.get("key") or ""):
                    val = entry.get("value")
                    if isinstance(val, dict):
                        return val.get("name") or ""
                    if isinstance(val, str):
                        return val
    except Exception:
        pass
    return ""


def _monitor_source_name():
    """Best-effort display name of the default output sink's monitor
    source, for the LOOPBACK RESOLVED log line and the parec -d
    fallback. Never fatal."""
    name = _pw_default_sink()
    return ("%s.monitor" % name) if name else "default sink monitor"


class _StderrDrain(threading.Thread):
    """Silently accumulates a child's stderr into a ring of lines so a
    dying capture process can be diagnosed from the app log without
    ever spamming the console during normal operation."""

    def __init__(self, pipe):
        super().__init__(daemon=True)
        self.pipe = pipe
        self.lines = []

    def run(self):
        try:
            for raw in iter(self.pipe.readline, b""):
                try:
                    text = raw.decode("utf-8", "replace").rstrip()
                except Exception:
                    text = ""
                if text:
                    self.lines.append(text)
                    if len(self.lines) > 64:
                        del self.lines[:len(self.lines) - 64]
        except Exception:
            pass

    def tail(self):
        return list(self.lines[-_STDERR_TAIL_LINES:])


def capture_frames(device_substr):
    """Yield mono float32 blocks (shape (BLOCK,), SAMPLE_RATE Hz) of
    system loopback audio, forever, reconnecting if the underlying
    stream dies. Generator — the capture worker iterates it in place
    of rec.record(numframes=BLOCK).

    `device_substr` (str, may be empty): the user's audio_device
    setting. Non-empty substrings are matched against the system's
    source/node listings (case-insensitive); empty means "the default
    sink's monitor".

    Raises RuntimeError on unrecoverable failure (tool missing, or the
    fast-death circuit breaker tripping) — audio.py treats that like
    device invalidation and retries with its normal backoff.
    """
    tool_list = _pick_tool()
    if not tool_list:
        raise RuntimeError(
            "no Linux loopback tool found: install pipewire-utils "
            "(pw-record) or pulseaudio-utils (parec)")

    fast_deaths = 0
    tool_idx = 0
    while True:
        tool = tool_list[tool_idx % len(tool_list)]
        proc = None
        drain = None
        started = time.monotonic()
        try:
            argv_full = _build_capture_argv(tool, device_substr)
            print("AUDIO-LINUX: starting %s"
                  % " ".join(argv_full), flush=True)
            proc = subprocess.Popen(
                argv_full,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                bufsize=0)
            drain = _StderrDrain(proc.stderr)
            drain.start()
            yield from _pump_blocks(proc)
            # _pump_blocks only returns when the pipe ends: treat as
            # a reconnectable failure, matching device invalidation.
            elapsed = time.monotonic() - started
            if elapsed < _FAST_DEATH_LIMIT:
                fast_deaths += 1
                # CHATTER POLICY: repeated fast deaths print only a
                # single line (attempt 1, with stderr). Intermediates
                # stay silent — retrying produces identical lines that
                # drown the console when a stack is broken. Rotation
                # and the breaker trip still announce themselves.
                if fast_deaths == 1:
                    print("AUDIO-LINUX: stream ended after %.1fs "
                          "(fast death %d/%d)%s"
                          % (elapsed, fast_deaths, _FAST_DEATH_RUN,
                             _stderr_note(drain)), flush=True)
                if fast_deaths >= _FAST_DEATH_RUN:
                    if len(tool_list) > 1:
                        # Rotate to the next capture tool: a working
                        # sibling (parec under pipewire-pulse) must
                        # never be blocked by a broken pw-record.
                        fast_deaths = 0
                        tool_idx += 1
                        print("AUDIO-LINUX: rotating to next capture "
                              "tool after %d fast deaths of %s"
                              % (_FAST_DEATH_RUN, tool), flush=True)
                        continue
                    raise RuntimeError(
                        "Linux capture tool %s dies immediately, "
                        "%d attempts in a row — audio stack appears "
                        "broken (last stderr: %s). Run dazzle's "
                        "diag-linux-audio tool for a full diagnosis."
                        % (tool, _FAST_DEATH_RUN,
                           drain.tail() or ["(none)"]))
            else:
                fast_deaths = 0
                print("AUDIO-LINUX: stream ended after %.1fs — "
                      "reconnecting in 1.0s%s"
                      % (elapsed, _stderr_note(drain)), flush=True)
            _stop(proc)
            proc = None
            time.sleep(1.0)
        except GeneratorExit:
            _stop(proc)
            raise
        except RuntimeError:
            _stop(proc)
            raise


def _stderr_note(drain):
    """Format the captured stderr tail (if any) for a log line."""
    if drain is None:
        return ""
    tail = drain.tail()
    return (" — stderr: %s" % " | ".join(tail)) if tail else ""


def _build_capture_argv(tool, device_substr):
    """Assemble the parec / pw-record invocation for the requested
    device. Empty device_substr = default sink monitor (resolved
    explicitly, never left to pw-record's own default, which records
    the microphone rather than the sink monitor)."""
    if tool == "pw-record":
        argv = ["pw-record", "--format", "s16", "--channels", "2",
                "--rate", str(SAMPLE_RATE)]
        target = _resolve_pw_target(device_substr)
        if target is not None:
            argv += ["--target", target]
        argv.append("-")
        return argv

    # parec: PulseAudio — capture from the monitor source of the
    # requested sink (or the default sink's monitor). -d <source>
    # picks the source; format/rate/channels match the pipeline
    # contract.
    source = _match_pa_source(device_substr) or _monitor_source_name()
    return ["parec", "-d", source,
            "--format=s16le", "--rate=%d" % SAMPLE_RATE,
            "--channels=2", "-"]


def _resolve_pw_target(device_substr):
    """Resolve the pw-record --target argument for this connect
    attempt. See DEFAULT-TARGET POLICY in the header. Every reconnect
    re-runs this, so sink changes are followed."""
    want = str(device_substr or "").lower()
    if want:
        matched = _match_pipe_target(device_substr)
        if matched is not None:
            return matched

    # Default sink resolved via pw-dump. Newer pw-record builds
    # resolve --target against the OBJECT SERIAL, not the legacy
    # numeric node id — passing the id fails with "no target node
    # available" on those builds. Serial first, node id as the
    # fallback for older builds. Recording a sink node taps its
    # monitor ports — works even with no monitor node names in
    # the graph.
    sink_name = _pw_default_sink()
    if sink_name:
        for node in _pw_dump_nodes():
            if node["name"] == sink_name and \
                    node["media_class"] == "Audio/Sink":
                if node.get("serial"):
                    return str(node["serial"])
                return str(node["id"])

    # Named monitor form.
    if sink_name:
        return sink_name + ".monitor"

    # Explicit token form: supported by current pw-record releases.
    try:
        out = subprocess.run(
            ["pw-record", "--help"], capture_output=True, text=True,
            timeout=2.0)
        if "@DEFAULT_MONITOR@" in (out.stdout or "") + (out.stderr or ""):
            return "@DEFAULT_MONITOR@"
    except Exception:
        pass
    return None


def _match_pipe_target(device_substr):
    """Resolve the user's device substring to a numeric node id via
    pw-dump. Matches monitor/sink nodes first; falls back to any node
    whose name contains the substring. Returns None when unmatched
    or when pw-dump is unavailable."""
    want = str(device_substr or "").lower()
    if not want:
        return None
    nodes = _pw_dump_nodes()
    for node in nodes:
        low = node["name"].lower()
        if want in low and (".monitor" in low
                            or node["media_class"] == "Audio/Sink"):
            return _node_target_str(node)
    for node in nodes:
        if want in node["name"].lower():
            return _node_target_str(node)
    return None


def _node_target_str(node):
    """Best --target string for a pw-dump node: object.serial when
    available (what modern pw-record resolves), else the numeric
    node id."""
    if node.get("serial"):
        return str(node["serial"])
    return str(node["id"])


def _match_pa_source(device_substr):
    """PulseAudio: resolve the user's device substring to a concrete
    monitor source name via `pactl list short sources` (tab-separated
    columns: index, name, driver, spec, ...). Returns None when
    unmatched or when pactl is unavailable — callers then fall back
    to the default sink's monitor."""
    want = str(device_substr or "").lower()
    if not want:
        return None
    try:
        out = subprocess.run(
            ["pactl", "list", "short", "sources"],
            capture_output=True, text=True, timeout=2.0)
        for line in out.stdout.splitlines():
            cols = line.split("\t")
            if len(cols) >= 2 and want in cols[1].lower():
                return cols[1]
    except Exception:
        pass
    return None


def _pump_blocks(proc):
    """Read raw int16 stereo frames from the child's stdout and yield
    normalized mono float32 blocks of exactly BLOCK frames. A child
    that stops producing bytes for _PIPE_STALL_SECONDS is treated as
    a dead pipe so the outer loop reconnects instead of hanging."""
    carry = b""
    frames_needed = BLOCK
    last_byte = time.monotonic()
    while True:
        try:
            chunk = proc.stdout.read(
                frames_needed * _RAW_BYTES_PER_FRAME - len(carry))
        except Exception:
            chunk = None
        if not chunk:
            if proc.poll() is not None:
                return        # child gone: caller reconnects
            if time.monotonic() - last_byte > _PIPE_STALL_SECONDS:
                return        # stalled pipe: caller reconnects
            time.sleep(0.02)
            continue
        last_byte = time.monotonic()
        carry += chunk
        while len(carry) >= _RAW_BYTES_PER_FRAME * frames_needed:
            need = _RAW_BYTES_PER_FRAME * frames_needed
            raw = carry[:need]
            carry = carry[need:]
            ints = np.frombuffer(raw, dtype="<i2")
            frames = ints.reshape(-1, 2).astype(np.float32) / 32768.0
            mono = np.sqrt((frames ** 2).mean(axis=1)).astype(np.float32)
            yield mono


def _stop(proc):
    """Shut the capture child down cleanly: SIGTERM first, brief
    wait, then kill, so we never leak parec/pw-record processes
    across device switches or app shutdown."""
    if proc is None:
        return
    try:
        proc.terminate()
        try:
            proc.wait(timeout=1.0)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=1.0)
    except Exception:
        pass