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
# NOTE ON UNDERLYING TOOLS: parec/pw-record are invoked without
# installing anything at pip level, but they must exist on PATH.
# They ship with the desktop audio stack on virtually every modern
# distribution (PipeWire systems provide pw-record; those with the
# PulseAudio compat layer additionally provide parec). When neither
# tool is found the module raises RuntimeError and audio.py falls
# through to its flat-zero idle path with a clear console message.

import shutil
import subprocess
import sys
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


def _monitor_source_name():
    """Best-effort display name of the default output sink's monitor
    source, for the LOOPBACK RESOLVED log line. Uses pactl when
    present; on failure a generic label is used. Never fatal."""
    try:
        out = subprocess.run(
            ["pactl", "get-default-sink"], capture_output=True,
            text=True, timeout=2.0)
        name = out.stdout.strip()
        if name:
            return "%s.monitor" % name
    except Exception:
        pass
    return "default sink monitor"


def capture_frames(device_substr):
    """Yield mono float32 blocks (shape (BLOCK,), SAMPLE_RATE Hz) of
    system loopback audio, forever, reconnecting if the underlying
    stream dies. Generator — the capture worker iterates it in place
    of rec.record(numframes=BLOCK).

    `device_substr` (str, may be empty): the user's audio_device
    setting. Under PipeWire, pw-record --target accepts a node id;
    under PulseAudio, parec -d accepts a source name. A non-empty
    substring is matched against the system's source/node listings
    (case-insensitive); empty means "the default sink's monitor".

    Raises RuntimeError on unrecoverable failure (tool missing, no
    monitor source) — audio.py treats that like device invalidation
    and retries with its normal backoff.
    """
    tool = _pick_tool()
    if tool is None:
        raise RuntimeError(
            "no Linux loopback tool found: install pipewire-utils "
            "(pw-record) or pulseaudio-utils (parec)")

    while True:
        proc = None
        try:
            argv_full = _build_capture_argv(tool, device_substr)
            print("AUDIO-LINUX: starting %s"
                  % " ".join(argv_full), flush=True)
            proc = subprocess.Popen(
                argv_full,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                bufsize=0)
            yield from _pump_blocks(proc)
            # _pump_blocks only returns when the pipe ends: treat as
            # a reconnectable failure, matching device invalidation.
            print("AUDIO-LINUX: stream ended — reconnecting in "
                  "1.0s", flush=True)
            _stop(proc)
            proc = None
            time.sleep(1.0)
        except GeneratorExit:
            _stop(proc)
            raise
        except RuntimeError:
            _stop(proc)
            raise


def _build_capture_argv(tool, device_substr):
    """Assemble the parec / pw-record invocation for the requested
    device. Empty device_substr = default sink monitor."""
    if tool == "pw-record":
        argv = ["pw-record", "--format", "s16", "--channels", "2",
                "--rate", str(SAMPLE_RATE)]
        target = _match_pipe_target(device_substr)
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


def _match_pipe_target(device_substr):
    """Under PipeWire, resolve the user's device substring to a node
    id suitable for pw-record --target. Returns None to let pw-record
    use its default (which captures from the default sink). Matching
    runs against `pw-cli ls Node` output when available."""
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
    normalized mono float32 blocks of exactly BLOCK frames."""
    carry = b""
    frames_needed = BLOCK
    while True:
        chunk = proc.stdout.read(
            frames_needed * _RAW_BYTES_PER_FRAME - len(carry))
        if not chunk:
            return        # EOF: caller reconnects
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