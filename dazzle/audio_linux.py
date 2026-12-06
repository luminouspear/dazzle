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
# monitor — and on systems with no usable default source it exits
# immediately. We therefore resolve the default sink via
# `pactl get-default-sink` (or pw-cli/wpctl) and record its
# explicit .monitor node, falling back to the @DEFAULT_MONITOR@
# token, and only then to a bare invocation. Nothing is hardcoded:
# the sink name is re-resolved on every reconnect, so sink changes
# and device swaps are picked up.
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
    """Return (tool_name) for the first available system capture
    utility. Preference order: pw-record (PipeWire native) is the
    modern default on current distros; parec works under the
    PulseAudio compat layer on both old and new stacks."""
    for tool in ("pw-record", "parec"):
        if shutil.which(tool):
            return tool
    return None


def _default_sink_name():
    """Best-effort default output sink name. pactl first (works under
    both pipewire-pulse and plain PulseAudio), then wpctl (native
    WirePlumber, present on PipeWire systems even without the pulse
    layer). Never raises; empty string when unknown."""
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
            ["wpctl", "status"], capture_output=True,
            text=True, timeout=2.0)
        for line in out.stdout.splitlines():
            low = line.lower()
            if "sink" in low and "*" in line:
                name = line.split(".")[-1].strip()
                if name:
                    return name
    except Exception:
        pass
    return ""


def _monitor_source_name():
    """Display name of the default output sink's monitor source, for
    the LOOPBACK RESOLVED log line and the parec -d fallback."""
    name = _default_sink_name()
    return ("%s.monitor" % name) if name else "default sink monitor"


class _StderrDrain(threading.Thread):
    """Silently accumulates a child's stderr into a ring of lines so a
    dying capture process can be diagnosed from the app log without
    ever spamming the console during normal operation."""

    def __init__(self, pipe):
        super().__init__(daemon=True)
        self.pipe = pipe
        self.lines = []
        self.daemon = True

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
    tool = _pick_tool()
    if tool is None:
        raise RuntimeError(
            "no Linux loopback tool found: install pipewire-utils "
            "(pw-record) or pulseaudio-utils (parec)")

    fast_deaths = 0
    while True:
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
                print("AUDIO-LINUX: stream ended after %.1fs "
                      "(fast death %d/%d)%s"
                      % (elapsed, fast_deaths, _FAST_DEATH_RUN,
                         _stderr_note(drain)), flush=True)
                if fast_deaths >= _FAST_DEATH_RUN:
                    raise RuntimeError(
                        "Linux capture tool %s dies immediately, "
                        "%d attempts in a row — audio stack appears "
                        "broken (last stderr: %s). Run dazzle's "
                        "diag-linux-audio tool for a full diagnosis."
                        % (tool, fast_deaths,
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
        except Exception:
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
    attempt. Order:
      1. user's pinned substring matched against PipeWire monitor
         nodes (unchanged behavior);
      2. explicit "<default-sink>.monitor" — the reliable loopback;
      3. the @DEFAULT_MONITOR@ token (pw-record >= 0.3.52-ish);
      4. None = bare invocation (last resort).
    Every reconnect re-runs this, so sink changes are followed."""
    want = str(device_substr or "").lower()
    if want:
        matched = _match_pipe_target(device_substr)
        if matched is not None:
            return matched

    sink = _default_sink_name()
    if sink and sink not in ("auto_null",) and not sink.startswith("auto_null"):
        return sink + ".monitor"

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
    """Under PipeWire, resolve the user's device substring to a node
    id suitable for pw-record --target. Returns None when unmatched
    or when pw-cli is unavailable."""
    want = str(device_substr or "").lower()
    if not want:
        return None
    try:
        out = subprocess.run(
            ["pw-cli", "ls", "Node"], capture_output=True,
            text=True, timeout=2.0)
        for line in out.stdout.splitlines():
            low = line.lower()
            if want in low and "monitor" in low:
                nid = line.split()[0].split("=")[-1]
                if nid.isdigit():
                    return nid
    except Exception:
        pass
    return None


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
    that stops producing bytes for _PIPE_STALL_SECONDS is killed so
    the outer loop reconnects instead of hanging forever."""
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
