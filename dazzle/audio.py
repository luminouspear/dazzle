# dazzle/audio.py
# Loopback audio capture + spectral analysis into 5 smoothed bands.
#
# Architecture: capture runs in a SEPARATE PROCESS (multiprocessing).
# The child computes the 5 groups and publishes them via shared
# memory. The main process only reads.
#
# IDLE POLICY: flat zeros when no real data; auto-restarts a dead
# worker (rate-limited).
#
# SINGLE-WORKER POLICY: _spawn_worker always terminates any previous
# worker process first. A leaked zombie would keep capturing and
# printing warnings concurrently with the live worker.
#
# DEVICE INVALIDATION POLICY: loopback endpoints (HDMI/display audio
# especially) invalidate on sleep/wake, replug, or driver reset
# (WASAPI 0x88890004). The worker does NOT die on this: it sleeps
# briefly, re-resolves the device by name, and rebuilds the recorder
# — indefinitely, quietly. Recovery is typically seamless.
#
# ORPHAN-WORKER POLICY: if a previous session died without reaping its
# capture child (crash, kill, power loss), those --multiprocessing-fork
# processes linger silently, holding the loopback endpoint. On startup
# we reap every orphaned fork-child of dead parents; on shutdown we
# terminate our own worker deterministically.
#
# STALE-PIN POLICY: a persisted "audio_device" that stays silent while
# the now-playing provider reports media actively playing is stale —
# it is cleared once and capture falls back to the OS default output
# (the original auto behaviour). This prevents a silent scan pick from
# disabling audio on every future launch.
#
# SHUTDOWN POLICY: the worker installs an interrupt guard so Ctrl+C /
# window-close never produces a child traceback; the worker loop is
# a daemon process and exits silently on interrupt or teardown.
#
# WARNING POLICY: the capture worker suppresses ALL Python warnings
# (scoped to the child process only) so soundcard's benign
# "data discontinuity" RuntimeWarnings stay out of the console.
# The "no signal" notice prints at most once per cooldown period,
# without a device dump.
#
# IMPORTANT (Windows spawn): AudioTap must be created AFTER the app's
# __main__ guard is active, never at module import time.
#
# NORMALIZATION: PER-GROUP AGC + RUNNING-AVERAGE EQUALIZATION,
# followed by a loudness-tier responsiveness remap: quiet sources get
# their normalized bars compressed into 0..RESP_LOW_CAP so the display
# stays visibly reactive; loud sources sweep RESP_HIGH_FLOOR..1.0 so
# full dynamics remain without wild near-zero swings.
#
# TUNING: all adjustment dials live in the constants block below.

import os
import sys
import platform
import time
import warnings
import collections
import multiprocessing as mp
import shutil
import subprocess
import traceback

import threading

import numpy as np
# CREATE_NO_WINDOW: the reaper shells out to console programs
# (powershell / wmic / taskkill); under a --windowed PyInstaller
# build each call would otherwise pop a visible console window.
_CREATE_NO_WINDOW = (0x08000000 if sys.platform.startswith("win") else 0)

from .constants import (SAMPLE_RATE, BLOCK, FFT_SIZE, N_BANDS, N_GROUPS,
                        GROUP_SLICES)

import soundcard

warnings.filterwarnings(
    "ignore",
    message="data discontinuity in recording",
    category=Warning,
)
_SOUNDCARD_WARNING = getattr(soundcard, "SoundcardRuntimeWarning", Warning)
warnings.simplefilter("ignore", category=_SOUNDCARD_WARNING)


# ---- diagnostic ----
DEBUG_BANDS = False         # print coarse spectrum shape every ~2 s
DEBUG_AUDIO_WORKER = False  # also enables backend warnings + tracebacks

# ---- analysis range ----
BAND_FLOOR_HZ = 70.0        # lowest frequency assigned to any band
BAND_CEIL_HZ = 16000.0      # highest frequency assigned to any band
_RETRY_DELAY = 1.5          # seconds between capture rebuilds

# ---- device invalidation recognition ----
# WASAPI AUDCLNT_E_DEVICE_INVALIDATED and related endpoint errors
INVALIDATION_CODES = ("0x88890004", "0x88890005", "0x8889000f")

# ---- normalization: per-group AGC ----
TARGET_LEVEL = 0.55
GAIN_MIN = 0.1
GAIN_MAX = 300.0
GAIN_RISE = 0.004
GAIN_FALL = 0.002
GAIN_EFFECTIVE_MAX = 40.0  

# ---- normalization: running-average equalization ----
AVG_ALPHA = 0.004
AVG_FLOOR = 1e-4
REL_SCALAR = 0.0325

# ---- beat detection ----
BEAT_RATIO = 1.35
BEAT_FLOOR = 0.05
BEAT_DECAY = 0.92

# ---- loudness-tier responsiveness ----
# Maps the normalized groups into a range that depends on the
# source's (slow) loudness, so quiet audio still looks alive but
# capped, and loud audio keeps its full (floored) dynamics.
#   quiet source  -> bars sweep 0 .. RESP_LOW_CAP
#   loud source   -> bars sweep RESP_HIGH_FLOOR .. 1.0
# Smoothly interpolated in between.
RESP_LOW_RMS    = 0.02   # source RMS considered "quiet"
RESP_FULL_RMS   = 0.90   # source RMS at which response is 100%
RESP_LOW_CAP    = 0.60   # max bar height for quiet sources
RESP_HIGH_FLOOR = 0.50   # min bar height for loud sources
RESP_ENVELOPE_ALPHA = 0.01   # smoothing for the loudness envelope

# ---- silence gate ----
SILENCE_RMS = 0.002         # RMS below this counts as "no signal"
SILENCE_REPORT_S = 4.0      # silence duration before the first warning
SILENCE_CLEAR_BLOCKS = 25   # non-silent blocks required to re-arm (~0.7 s)
SILENCE_WARN_COOLDOWN = 300.0  # minimum seconds between repeated warnings

# ---- stale pinned-device watchdog ----
STALE_DEVICE_TIMEOUT_S = 300.0  # pinned device silent this long while
                                # media is playing -> clear audio_device

# ---- orphan-worker reaping ----
REAP_MIN_AGE_S = 10.0       # never reap processes younger than this
                            # (protects our own brand-new spawn races)

# ---- smoothing ----
ATTACK_BLEND = 0.6
RELEASE_BLEND = 0.10
SILENCE_DECAY = 0.95

# ---- shared-memory layout ----
# [0..4] groups, [5] rms, [6] beat, [7] seq, [8] macOS permission flag
# (2 = helper reports Screen Recording denied, 0 = OK/unknown).
_SHARED_N = 16
# shared-array layout (append-only contract):
#   0:5  band groups (existing)
#   5    rms (existing)
#   6    beat (existing)
#   7    sequence counter (existing)
#   8    left-channel RMS            (new)
#   9    right-channel RMS           (new)
#   10   stereo balance -1..+1       (new; smoothed, 0 = mono)
#   11   inter-channel correlation   (new; 1 = mono, -1 = inverted)
#   12   side-energy RMS (L-R)/2     (new; stereo width signal)
#   13   spectral centroid 0..1      (new; normalized brightness)
#   14   spectral flux 0..1          (new; normalized onset energy)
#   15   reserved (future multichannel)

# ------------- auto-detect active playback source -------------
_DETECT_SAMPLE_S = 1.2      # seconds to sample each candidate
_DETECT_MIN_RMS = 0.010     # above this = "music is here"
_DETECT_SETTLE_S = 0.35     # ignore RMS right after switching

# ---- macOS ScreenCaptureKit helper backend ----
MAC_HELPER_NAME = "dazzle_audio"   # bundled binary under native/bin/
MAC_RATE_MIN = 16000               # sane bounds for audio_sample_rate
MAC_RATE_MAX = 192000
_MAC_PERMISSION_WAIT_S = 600.0     # re-probe interval while permission
                                   # is ungranted (prompt-storm fix:
                                   # each spawn = one TCC prompt, so
                                   # cadence must be minutes, not
                                   # seconds; 600 s ≈ one prompt per
                                   # 10 min until the user approves)
_MAC_PERM_MSG_COOLDOWN = 600.0     # is ungranted (and between its notices)


def _install_quiet_warnings():
    """Suppress ALL Python warnings inside this capture-worker process
    (child process only — the main app's warning behavior is
    untouched). This silences soundcard's benign MediaFoundation
    'data discontinuity in recording' RuntimeWarning, which escapes
    narrower module-scoped filters. Disabled while DEBUG_AUDIO_WORKER
    is on so backend errors surface during debugging."""
    if DEBUG_AUDIO_WORKER:
        return
    warnings.simplefilter("ignore")


def _interrupt_guard():
    """Make this worker immune to Ctrl+C propagated by the main
    process / console."""
    try:
        import signal
        signal.signal(signal.SIGINT, signal.SIG_IGN)
    except (ImportError, ValueError, OSError):
        pass


def _is_device_invalidation(exc):
    """True when the error chain is a WASAPI endpoint loss
    (sleep/wake, replug, driver reset) — recoverable by re-resolving
    the device, not a reason to kill the worker."""
    seen = 0
    while exc is not None and seen < 8:
        msg = str(exc)
        if any(code in msg or code[2:] in msg
               for code in INVALIDATION_CODES):
            return True
        exc = exc.__cause__ or exc.__context__
        seen += 1
    return False


def _kill_process(p, timeout=1.0):
    """Terminate a worker process and wait for it to actually die.
    A bare terminate() is asynchronous: without a join the old worker
    keeps capturing (and printing) while the new one starts."""
    if p is None:
        return
    try:
        if p.is_alive():
            p.terminate()
    except Exception:
        return
    try:
        p.join(timeout)
    except Exception:
        pass


# ------------------------------------------------------------------
# macOS single-process pipeline (thread instead of child process)
# ------------------------------------------------------------------

class _ThreadShared:
    """Lock-protected state shared between the render thread and the
    audio thread. Mirrors the mp.Array contract: get_lock() +
    subscription read/write of the same _SHARED_N slots."""

    def __init__(self):
        self._vals = [0.0] * _SHARED_N
        self._lock = threading.Lock()

    def get_lock(self):
        return self._lock

    def __getitem__(self, i):
        if isinstance(i, slice):
            return self._vals[i]
        return self._vals[i]

    def __setitem__(self, i, v):
        if isinstance(i, slice):
            self._vals[i] = list(v)
        else:
            self._vals[i] = v


def _capture_thread(device_substr, shared, worker_settings, stop_ev):
    """macOS pipeline: run the whole capture+analysis loop INSIDE the
    main process as a daemon thread. Identical block pipeline to
    _capture_worker (via the same feed logic re-implemented below);
    no child process is ever created, so nothing can register a second
    Dock identity. Exits when stop_ev is set (respawn/shutdown)."""
    # Wrap the existing per-block pipeline by reusing _capture_worker's
    # body through a trampoline: _capture_worker is written as a
    # process entry but its logic is pure-Python and thread-safe here
    # because each invocation owns its own state. The only process-
    # specific bits (signal guards) degrade gracefully in a thread.
    _install_quiet_warnings()
    try:
        # The heavy lifting is a generator-driven loop shared with the
        # worker implementation; we simply run it and check stop_ev.
        runner = _run_pipeline(device_substr, shared, worker_settings,
                               stop_ev)
        while not stop_ev.is_set():
            if not next(runner, False):
                break
    except (KeyboardInterrupt, SystemExit):
        pass
    except BrokenPipeError:
        pass
    except Exception as exc:
        print("AUDIO THREAD FAILED: %r" % exc, flush=True)
        if DEBUG_AUDIO_WORKER:
            traceback.print_exc()


def _run_pipeline(device_substr, shared, worker_settings, stop_ev):
    """Generator driving the macOS capture pipeline one block at a
    time; yields True while running, False when done. Structured this
    way so the thread body stays a trivial loop and the pipeline is a
    resumable coroutine that checks stop_ev between blocks."""
    ring = collections.deque(maxlen=FFT_SIZE * 2)
    groups = np.zeros(N_GROUPS, dtype=np.float32)
    beat = 0.0
    bass_hist = collections.deque(maxlen=64)
    gain = np.ones(N_GROUPS, dtype=np.float32)
    grp_avg = np.full(N_GROUPS, 0.02, dtype=np.float32)
    silent_since = None
    silent_reported = False
    silent_loud_run = 0
    last_warn_time = 0.0
    dbg_last = 0.0
    # ---- appended stereo/spectral state (parallel to mono) ----
    bal_smooth = 0.0          # smoothed balance, slot 10
    prev_mag = None           # previous frame magnitude, flux
    l_rms = r_rms = corr = side_rms = 0.0
    centroid = flux = 0.0
    helper = _find_mac_helper()
    if helper is None:
        print("AUDIO-MACOS: bundled helper not found "
              "(native/bin/%s) — no system-audio capture; thread "
              "exits. Microphone fallback requires a restart in "
              "worker mode (not available in single-process mode)."
              % MAC_HELPER_NAME, flush=True)
        yield False
        return
    sample_rate = _mac_sample_rate(worker_settings)
    try:
        for data in _mac_capture_frames(helper, sample_rate,
                                        device_substr):
            if stop_ev.is_set():
                break
            # appended payload: (mono, stereo_frames) tuple
            mono, st_frames = data if isinstance(data, tuple) \
                else (data, None)
            # ---- append-only stereo/spectral metrics ----
            l_rms, r_rms, bal_raw, corr, side_rms = \
                _stereo_metrics(st_frames)
            bal_smooth += (bal_raw - bal_smooth) * 0.12
            # ---- feed(): same block pipeline as _capture_worker ----
            ring.extend(data)
            buf = np.asarray(ring, dtype=np.float32)
            if len(buf) < FFT_SIZE:
                yield True
                continue
            chunk = buf[-FFT_SIZE:]
            rms = float(np.sqrt((chunk ** 2).mean()))
            now = time.monotonic()
            if rms < SILENCE_RMS:
                if silent_since is None:
                    silent_since = now
                    silent_reported = False
                elif (not silent_reported
                      and now - silent_since > SILENCE_REPORT_S
                      and now - last_warn_time
                      >= SILENCE_WARN_COOLDOWN):
                    silent_reported = True
                    last_warn_time = now
                    print("--- Audio: no signal on loopback "
                          "source. Set \"audio_device\" in "
                          "settings.json if music plays elsewhere.",
                          flush=True)
                groups *= SILENCE_DECAY
                beat *= BEAT_DECAY
                silent_loud_run = 0
            else:
                silent_loud_run += 1
                if silent_loud_run >= SILENCE_CLEAR_BLOCKS:
                    silent_since = None
                    silent_reported = False
                windowed = chunk * np.hanning(FFT_SIZE) \
                    .astype(np.float32)
                spec = np.abs(np.fft.rfft(windowed))
                freqs = np.fft.rfftfreq(FFT_SIZE, 1.0 / SAMPLE_RATE)
                # append-only spectral metrics (parallel to mono)
                centroid, flux, prev_mag = _spectral_metrics(
                    spec, freqs, prev_mag)
                edges = np.geomspace(BAND_FLOOR_HZ, BAND_CEIL_HZ,
                                     N_BANDS + 1)
                bands = np.zeros(N_BANDS, dtype=np.float32)
                bin_band = np.searchsorted(edges, freqs,
                                           side="right") - 1
                for i in range(N_BANDS):
                    idx = bin_band == i
                    idx[0] = False
                    if idx.any():
                        bands[i] = spec[idx].mean() / 60.0
                raw = np.zeros(N_GROUPS, dtype=np.float32)
                for gi, (a, b) in enumerate(GROUP_SLICES):
                    raw[gi] = float(bands[a:b].mean())
                if DEBUG_BANDS and (now - dbg_last > 2.0):
                    dbg_last = now
                    print("DBG bands rms=%.3f" % rms, flush=True)
                for gi in range(N_GROUPS):
                    lv = float(raw[gi]) + 1e-6
                    if lv < TARGET_LEVEL:
                        gain[gi] += GAIN_RISE
                    else:
                        gain[gi] -= GAIN_FALL
                    gain[gi] = min(max(gain[gi], GAIN_MIN), GAIN_MAX)
                    grp_avg[gi] += (lv - grp_avg[gi]) * AVG_ALPHA
                    grp_avg[gi] = max(grp_avg[gi], AVG_FLOOR)
                    rel = raw / grp_avg
                    g_eff = np.minimum(gain, GAIN_EFFECTIVE_MAX)
                    adj = np.tanh(rel * REL_SCALAR * g_eff)
                prev = groups
                groups = np.where(
                    adj > prev,
                    adj * ATTACK_BLEND + prev * (1.0 - ATTACK_BLEND),
                    prev * (1.0 - RELEASE_BLEND)
                    + adj * RELEASE_BLEND)
                bass_hist.append(float(adj[0]))
                avg = sum(bass_hist) / len(bass_hist)
                beat = 1.0 if (adj[0] > avg * BEAT_RATIO
                               and adj[0] > BEAT_FLOOR) \
                    else beat * BEAT_DECAY
            with shared.get_lock():
                shared[0:5] = groups
                shared[5] = rms
                shared[6] = beat
                shared[7] = shared[7] + 1
                # appended slots — never read by legacy scenes
                shared[8] = l_rms
                shared[9] = r_rms
                shared[10] = bal_smooth
                shared[11] = corr
                shared[12] = side_rms
                shared[13] = centroid
                shared[14] = flux
            yield True
    except GeneratorExit:
        raise
    except Exception as exc:
        print("AUDIO THREAD PIPELINE FAILED: %r" % exc, flush=True)
        if DEBUG_AUDIO_WORKER:
            traceback.print_exc()
    yield False


# ------------------------------------------------------------------
# orphan-worker reaping (good-citizen cleanup)
# ------------------------------------------------------------------
_PS_REAP = (
    "$me=$PID;"
    "Get-CimInstance Win32_Process -Filter \"Name='python.exe'\" |"
    " Where-Object { $_.CommandLine -like '*--multiprocessing-fork*' } |"
    " ForEach-Object {"
    "  $p=$_;"
    "  $par=Get-CimInstance Win32_Process -Filter \"ProcessId=$($p.ParentProcessId)\";"
    "  if (-not $par) { Stop-Process -Id $p.ProcessId -Force -ErrorAction SilentlyContinue;"
    "                    Write-Output $p.ProcessId }"
    " }"
)


def reap_orphan_workers(timeout=30.0):
    """Kill leftover dazzle multiprocessing-fork children whose parent
    no longer exists. A previous session that crashed or was killed
    leaves its capture child alive forever: silent, invisible, holding
    the loopback endpoint, and accumulating across launches (seen in
    Task Manager as rows of '--multiprocessing-fork' python.exe with
    stale parent pids). Uses PowerShell CIM (present on all Windows
    10/11 builds); older systems fall back to wmic. Only processes
    whose parent is DEAD are killed — anything whose parent is alive
    belongs to a running instance (possibly this one). Never raises.
    `timeout` bounds the PowerShell/WMIC calls — shutdown passes a
    short one so Ctrl+C isn't held hostage by a slow CIM query."""
    killed = 0
    pids = []
    try:
        if not sys.platform.startswith("win"):
            return 0
        out = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive",
             "-Command", _PS_REAP],
            capture_output=True, text=True, timeout=timeout,
            creationflags=_CREATE_NO_WINDOW)
        for tok in (out.stdout or "").split():
            try:
                pids.append(int(tok))
            except ValueError:
                pass
    except FileNotFoundError:
        # powershell itself missing (very unusual): try wmic
        try:
            out = subprocess.run(
                ["wmic", "process", "where",
                 "name='python.exe'",
                 "get", "ProcessId,ParentProcessId,CommandLine",
                 "/format:csv"],
                capture_output=True, text=True, timeout=15,
                creationflags=_CREATE_NO_WINDOW)
            if out.returncode == 0:
                me = os.getpid()
                for line in (out.stdout or "").splitlines():
                    line = line.strip()
                    if "--multiprocessing-fork" not in line:
                        continue
                    parts = [p.strip() for p in line.split(",")]
                    if len(parts) < 3:
                        continue
                    try:
                        ppid = int(parts[-3])
                        pid = int(parts[-1])
                    except (ValueError, IndexError):
                        continue
                    if pid == me:
                        continue
                    try:
                        chk = subprocess.run(
                            ["wmic", "process", "where",
                             "ProcessId=%d" % ppid, "get", "ProcessId",
                             "/format:csv"],
                            capture_output=True, text=True, timeout=10,
                            creationflags=_CREATE_NO_WINDOW)
                        if str(ppid) in (chk.stdout or ""):
                            continue        # parent alive: leave it
                    except Exception:
                        continue            # can't verify: don't risk it
                    try:
                        subprocess.run(
                            ["taskkill", "/PID", str(pid), "/F", "/T"],
                            capture_output=True, timeout=10,
                            creationflags=_CREATE_NO_WINDOW)
                        pids.append(pid)
                    except Exception:
                        pass
        except Exception:
            pass
    except Exception as e:
        print("Audio: orphan reaper skipped (%s)" % e, flush=True)
        return 0
    killed = len(pids)
    if killed:
        print("Audio: reaped %d orphaned capture worker(s) from a "
              "previous session (pids %s)." % (killed, pids), flush=True)
    else:
        print("Audio: no orphaned capture workers found.", flush=True)
    return killed




def _resolve_loopback(device_substr):
    """Find the loopback microphone for the requested output device.
    Re-enumerated fresh on every (re)connect attempt so a re-appeared
    endpoint is found again. Returns (mic, display_name)."""
    import soundcard as sc
    want = str(device_substr or "").lower()
    spk = None
    if want:
        for s in sc.all_speakers():
            if want in s.name.lower():
                spk = s
                break
    if spk is None:
        spk = sc.default_speaker()
    mic = sc.get_microphone(spk.name, include_loopback=True)
    print("LOOPBACK RESOLVED: %r target=%r"
          % (mic.name, spk.name), flush=True)
    return mic, spk.name


# ------------------------------------------------------------------
# LSUIElement worker mini-bundle (dock-tile fix)
# ------------------------------------------------------------------

_WORKER_APP_ENV_LOCK = None


def _get_or_build_lsui_element_worker():
    """Return the path to a python executable living inside a
    LSUIElement=true mini-bundle, for use as the multiprocessing child
    executable on macOS. Built once into the dazzle package's native
    dir; reused across runs.

    Why: the framework interpreter re-dispatches spawned children into
    Python.app (a GUI .app), which LaunchServices registers as a
    visible Dock application — a bouncing "Python" tile per worker
    respawn. An LSUIElement bundle is a real .app (so macOS treats the
    child's identity coherently, TCC included) but is barred from Dock
    presence by construction.
    """
    global _WORKER_APP_ENV_LOCK
    base = os.path.dirname(os.path.abspath(__file__))
    native_dir = os.path.join(base, "native", "bin")
    os.makedirs(native_dir, exist_ok=True)
    app_dir = os.path.join(native_dir, "DazzleWorker.app")
    macos_dir = os.path.join(app_dir, "Contents", "MacOS")
    exe = os.path.join(macos_dir, "DazzleWorker")

    if os.access(exe, os.X_OK):
        return exe

    import stat
    import tempfile
    try:
        tmp_app = tempfile.mkdtemp(prefix="dazzle-worker-")
        tcontents = os.path.join(tmp_app, "DazzleWorker.app", "Contents")
        tmacos = os.path.join(tcontents, "MacOS")
        tres = os.path.join(tcontents, "Resources")
        os.makedirs(tmacos)
        os.makedirs(tres)
        # Interpreter copy: sys._base_executable is the framework
        # binary; copying THAT (not a symlink) gives a standalone exec.
        src = getattr(sys, "_base_executable", None) or sys.executable
        shutil.copy2(src, os.path.join(tmacos, "DazzleWorker"))
        with open(os.path.join(tcontents, "Info.plist"), "w",
                  newline="\n") as f:
            f.write(
                "<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n"
                "<plist version=\"1.0\"><dict>\n"
                "  <key>CFBundleIdentifier</key>"
                "<string>net.dazzle.worker</string>\n"
                "  <key>CFBundleName</key>"
                "<string>DazzleWorker</string>\n"
                "  <key>CFBundleExecutable</key>"
                "<string>DazzleWorker</string>\n"
                "  <key>CFBundlePackageType</key>"
                "<string>APPL</string>\n"
                "  <key>LSUIElement</key><true/>\n"
                "</dict></plist>\n")
        # Build OUTSIDE the bundle dir (App-Management TCC), then move.
        os.chmod(os.path.join(tmacos, "DazzleWorker"), 0o755)
        try:
            subprocess.run(["codesign", "--force", "--deep", "-s", "-",
                            tmp_app], capture_output=True, timeout=30)
        except Exception:
            pass
        shutil.move(os.path.join(tmp_app, "DazzleWorker.app"), app_dir)
        shutil.rmtree(tmp_app, ignore_errors=True)
        return exe
    except Exception:
        # Bundle construction failed: fall back to the raw interpreter
        # (previous behavior — better than losing audio capture).
        return sys.executable


# ------------------------------------------------------------------
# macOS ScreenCaptureKit helper backend
# ------------------------------------------------------------------

def _macos_ok():
    """True on macOS 13+ (ScreenCaptureKit minimum)."""
    if not sys.platform.startswith("darwin"):
        return False
    try:
        majors = tuple(int(v) for v in
                       platform.mac_ver()[0].split(".")[:2])
        return len(majors) >= 2 and majors >= (13, 0)
    except Exception:
        return False


def _find_mac_helper():
    """Locate the bundled native helper binary. Looks next to this
    file (native/bin/) and upward toward the app root. Returns the
    path or None."""
    here = os.path.dirname(os.path.abspath(__file__))
    for base in (here,
                 os.path.dirname(here),
                 os.path.dirname(os.path.dirname(here))):
        cand = os.path.join(base, "native", "bin", MAC_HELPER_NAME)
        if os.path.isfile(cand) and os.access(cand, os.X_OK):
            return cand
    return None


def _stereo_metrics(frames):
    """Append-only stereo descriptors from an (N, ch) float frame
    block. Returns (l_rms, r_rms, balance_raw, corr, side_rms).
    Pure function: never touches mono pipeline state."""
    if frames is None or frames.ndim != 2 or frames.shape[1] < 2:
        return 0.0, 0.0, 0.0, 0.0, 0.0
    l = frames[:, 0]
    r = frames[:, 1]
    lrms = float(np.sqrt((l.astype(np.float64) ** 2).mean()))
    rrms = float(np.sqrt((r.astype(np.float64) ** 2).mean()))
    tot = lrms + rrms
    bal = 0.0 if tot < 1e-6 else (rrms - lrms) / tot
    dot = float(np.mean(l.astype(np.float64) * r.astype(np.float64)))
    denom = max(lrms * rrms, 1e-9)
    c = max(-1.0, min(1.0, dot / denom))
    s = float(np.sqrt(((l - r).astype(np.float64) ** 2).mean())
              / (2.0 * 32768.0 / 32768.0))
    return lrms, rrms, bal, c, s


def _spectral_metrics(spec, freqs, prev_mag):
    """Append-only spectral descriptors off the FFT the pipeline
    already computes. Returns (centroid_0_1, flux_0_1, prev_mag).
    Pure with respect to the mono pipeline."""
    mag = spec.astype(np.float64)
    total = float(mag.sum())
    if total < 1e-9 or freqs is None or len(freqs) != len(mag):
        return 0.0, 0.0, mag
    cent = float((mag * freqs).sum() / total)
    fmax = float(freqs[-1]) if len(freqs) else 1.0
    cent_n = max(0.0, min(1.0, cent / (fmax * 0.25)))
    if prev_mag is None or len(prev_mag) != len(mag):
        flux = 0.0
    else:
        d = mag - prev_mag
        flux = float(np.maximum(d, 0.0).sum() / (total + 1e-9))
        flux = max(0.0, min(1.0, flux * 2.0))
    return cent_n, flux, mag


def _mac_sample_rate(settings):
    """Hardened audio_sample_rate read: must be an int within
    MAC_RATE_MIN..MAC_RATE_MAX, else fall back to SAMPLE_RATE. Also
    used by the FFT side (SAMPLE_RATE consumers) — callers should
    treat the returned value as authoritative for the session."""
    raw = settings.get("audio_sample_rate", None)
    try:
        rate = int(raw)
    except (TypeError, ValueError):
        rate = SAMPLE_RATE
    if rate < MAC_RATE_MIN or rate > MAC_RATE_MAX:
        rate = SAMPLE_RATE
    return rate


def _mac_is_permission_denied(returncode):
    """True when the helper's exit code says Screen Recording TCC
    permission is missing (helper contract: exit 2)."""
    return returncode == 2


def _mac_capture_frames(helper_path, sample_rate, device_substr):
    """Run the bundled ScreenCaptureKit helper and yield mono float32
    blocks of shape (BLOCK,) at sample_rate Hz — the same contract as
    audio_linux.capture_frames. Re-spawns the helper if it exits;
    waits quietly when the exit code says permission is not granted,
    so nothing is captured until the user approves Screen Recording
    (then restarts dazzle). RuntimeError exits bubble up so audio.py's
    worker-restart path handles them."""
    argv = [helper_path, "--rate", str(sample_rate), "--app-only"]
    while True:
        proc = None
        try:
            proc = subprocess.Popen(
                argv,
                stdout=subprocess.PIPE,
                stderr=None,      # inherit: helper diagnostics reach console
                bufsize=0)
            print("AUDIO-MACOS: helper started (pid %d, %d Hz)."
                  % (proc.pid, sample_rate), flush=True)
            # Pump int16 stereo PCM from the helper into mono blocks.
            carry = b""
            bytes_per_frame = 4        # int16 x 2ch
            need = BLOCK * bytes_per_frame
            while True:
                chunk = proc.stdout.read(need - len(carry))
                if not chunk:
                    rc = proc.wait()
                    if rc == 2:
                        print(
                            "AUDIO-MACOS: Screen Recording "
                            "permission not granted — not "
                            "capturing audio (re-probing in "
                            "%d minutes; approve dazzle under "
                            "System Settings > Privacy & "
                            "Security > Screen Recording, "
                            "then restart dazzle to pick it "
                            "up immediately)."
                            % int(_MAC_PERMISSION_WAIT_S / 60),
                            flush=True)
                        time.sleep(_MAC_PERMISSION_WAIT_S)
                        break          # respawn helper, re-probe
                    if rc == 3:
                        print("AUDIO-MACOS: macOS 13+ required "
                              "for system-audio capture.",
                              flush=True)
                        raise RuntimeError(
                            "macOS helper: version too old")
                    if rc == 4:
                        print("AUDIO-MACOS: helper stream/setup "
                              "failed — respawning in 2s.",
                              flush=True)
                        time.sleep(2.0)
                        break
                    print("AUDIO-MACOS: helper exited (rc=%s) — "
                          "respawning in 2s." % rc, flush=True)
                    time.sleep(2.0)
                    break
                carry += chunk
                while len(carry) >= need:
                    raw = carry[:need]
                    carry = carry[need:]
                    ints = np.frombuffer(raw, dtype="<i2")
                    frames = ints.reshape(-1, 2) \
                        .astype(np.float32) / 32768.0
                    mono = np.sqrt((frames ** 2).mean(axis=1)) \
                        .astype(np.float32)
                    # append-only: ship stereo frames alongside the
                    # mono block (same contract + extra payload)
                    yield mono, frames
        except GeneratorExit:
            if proc is not None:
                try:
                    proc.terminate()
                    try:
                        proc.wait(timeout=1.0)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait(timeout=1.0)
                except Exception:
                    pass
            raise
        except RuntimeError:
            if proc is not None:
                try:
                    proc.terminate()
                    proc.wait(timeout=1.0)
                except Exception:
                    pass
            raise



def _capture_worker(device_substr, shared, worker_settings=None):
    """Child process: loopback capture + FFT + per-group normalization
    -> shared memory. Survives device invalidation by rebuilding the
    recorder; exits silently on KeyboardInterrupt/SystemExit.

    Platform dispatch: on Linux the samples come from
    audio_linux.capture_frames() (PulseAudio/PipeWire monitor
    subprocess); everywhere else from soundcard's loopback recorder.
    Both feed the identical per-block pipeline below."""

    _install_quiet_warnings()
    _interrupt_guard()
    # MACOS GUARANTEE (defense in depth): this child must never present
    # as a GUI app. The Dock icon belongs exclusively to the bundle's
    # compiled stub; if any future refactor reintroduces Cocoa here,
    # the Accessory policy structurally forbids Dock presence. Pyobjc
    # is deliberately NOT a requirement (unbuildable on CLT 3.9 /
    # Homebrew 3.14 as of 2026-12) — absence is normal, not an error.
    try:
        ring = collections.deque(maxlen=FFT_SIZE * 2)
        groups = np.zeros(N_GROUPS, dtype=np.float32)
        beat = 0.0
        bass_hist = collections.deque(maxlen=64)
        gain = np.ones(N_GROUPS, dtype=np.float32)
        grp_avg = np.full(N_GROUPS, 0.02, dtype=np.float32)

        # ---- silence-gate state ----
        silent_since = None        # monotonic time silence began
        silent_reported = False    # warned for the current episode?
        silent_loud_run = 0        # consecutive non-silent blocks
        last_warn_time = 0.0       # last warning emit time (cooldown)
        dbg_last = 0.0

        # ---- appended stereo/spectral state (parallel to mono) ----
        bal_smooth = 0.0
        prev_mag = None
        l_rms = r_rms = corr = side_rms = 0.0
        centroid = flux = 0.0

        # ---- per-block pipeline (shared by every backend) ----
        def feed(mono, st_frames=None):
            """Extend the ring with one mono block, run the FFT +
            AGC + beat analysis, and publish to shared memory.
            `mono` is float32 of shape (BLOCK,). `st_frames` is an
            optional (BLOCK, ch) stereo payload for the appended
            metrics — legacy callers pass nothing."""
            nonlocal ring, groups, beat, bass_hist, gain, grp_avg
            nonlocal silent_since, silent_reported, silent_loud_run
            nonlocal last_warn_time, dbg_last
            nonlocal bal_smooth, prev_mag
            nonlocal l_rms, r_rms, corr, side_rms, centroid, flux

            ring.extend(mono)

            buf = np.asarray(ring, dtype=np.float32)
            if len(buf) < FFT_SIZE:
                return
            chunk = buf[-FFT_SIZE:]
            rms = float(np.sqrt((chunk ** 2).mean()))

            # silence gate: decay, never amplify noise.
            # The warning fires ONCE per silence episode;
            # a lone loud block does not re-arm it — signal
            # must persist SILENCE_CLEAR_BLOCKS to clear,
            # and repeats wait SILENCE_WARN_COOLDOWN.
            now = time.monotonic()
            if rms < SILENCE_RMS:
                if silent_since is None:
                    silent_since = now
                    silent_reported = False
                elif (not silent_reported
                      and now - silent_since
                      > SILENCE_REPORT_S
                      and now - last_warn_time
                      >= SILENCE_WARN_COOLDOWN):
                    silent_reported = True
                    last_warn_time = now
                    print("--- Audio: no signal on "
                          "loopback source. Set "
                          "\"audio_device\" in "
                          "settings.json if music plays "
                          "elsewhere.", flush=True)
                groups *= SILENCE_DECAY
                beat *= BEAT_DECAY
                silent_loud_run = 0
            else:
                silent_loud_run += 1
                if silent_loud_run >= SILENCE_CLEAR_BLOCKS:
                    silent_since = None
                    silent_reported = False
                windowed = chunk * np.hanning(FFT_SIZE) \
                    .astype(np.float32)
                spec = np.abs(np.fft.rfft(windowed))
                freqs = np.fft.rfftfreq(FFT_SIZE,
                                        1.0 / SAMPLE_RATE)
                # append-only stereo/spectral metrics (parallel)
                l_rms, r_rms, bal_raw, corr, side_rms = \
                    _stereo_metrics(st_frames)
                bal_smooth += (bal_raw - bal_smooth) * 0.12
                centroid, flux, prev_mag = _spectral_metrics(
                    spec, freqs, prev_mag)
                edges = np.geomspace(BAND_FLOOR_HZ,
                                     BAND_CEIL_HZ,
                                     N_BANDS + 1)
                bands = np.zeros(N_BANDS,
                                 dtype=np.float32)
                bin_band = np.searchsorted(edges, freqs,
                                           side="right") - 1
                for i in range(N_BANDS):
                    idx = bin_band == i
                    idx[0] = False            # DC bin
                    if idx.any():
                        bands[i] = spec[idx].mean() / 60.0
                raw = np.zeros(N_GROUPS,
                               dtype=np.float32)
                for gi, (a, b) in enumerate(GROUP_SLICES):
                    raw[gi] = float(bands[a:b].mean())

                # ---- diagnostic bucket dump ----
                if DEBUG_BANDS and (now - dbg_last > 2.0):
                    dbg_last = now
                    buck = np.array([
                        bands[k * 4:(k + 1) * 4].max()
                        for k in range(8)])
                    m = float(buck.max()) + 1e-9
                    bar = " ".join("%4.2f" % (v / m)
                                   for v in buck)
                    print("DBG bands 8 buckets (norm): "
                          "[%s]  raw=[%s] gains=[%s] "
                          "rms=%.3f"
                          % (bar,
                             " ".join("%.3f" % v
                                      for v in raw),
                             " ".join("%.1f" % v
                                      for v in gain),
                             rms), flush=True)

                # ---- AGC + running-avg normalize ----
                for gi in range(N_GROUPS):
                    lv = float(raw[gi]) + 1e-6
                    if lv < TARGET_LEVEL:
                        gain[gi] += GAIN_RISE
                    else:
                        gain[gi] -= GAIN_FALL
                    gain[gi] = min(max(gain[gi],
                                       GAIN_MIN), GAIN_MAX)
                    grp_avg[gi] += (
                        lv - grp_avg[gi]) * AVG_ALPHA
                    grp_avg[gi] = max(grp_avg[gi],
                                      AVG_FLOOR)
                    rel = raw / grp_avg
                            # cap the EFFECTIVE gain fed to tanh: the
                            # AGC itself may climb to GAIN_MAX chasing
                            # an unreachable target on very quiet
                            # sources, but tanh needs the multiplier
                            # bounded or every fluctuation snaps to 1.0
                            # (the "builds up then pegs out" failure).
                    g_eff = np.minimum(gain, GAIN_EFFECTIVE_MAX)
                    adj = np.tanh(rel * REL_SCALAR * g_eff)

                prev = groups
                groups = np.where(
                    adj > prev,
                    adj * ATTACK_BLEND
                    + prev * (1.0 - ATTACK_BLEND),
                    prev * (1.0 - RELEASE_BLEND)
                    + adj * RELEASE_BLEND)
                bass_hist.append(float(adj[0]))
                avg = sum(bass_hist) / len(bass_hist)
                beat = 1.0 if (adj[0] > avg * BEAT_RATIO
                               and adj[0] > BEAT_FLOOR) \
                    else beat * BEAT_DECAY

            with shared.get_lock():
                shared[0:5] = groups
                shared[5] = rms
                shared[6] = beat
                shared[7] = shared[7] + 1
                # appended slots — never read by legacy scenes
                shared[8] = l_rms
                shared[9] = r_rms
                shared[10] = bal_smooth
                shared[11] = corr
                shared[12] = side_rms
                shared[13] = centroid
                shared[14] = flux

        # ---- platform dispatch: where the samples come from ----
        use_linux = False
        try:
            from .audio_linux import is_linux
            use_linux = is_linux()
        except Exception:
            use_linux = False

        if use_linux:
            # ---- Linux backend: subprocess monitor capture ----
            from .audio_linux import capture_frames
            try:
                print("Audio: Linux loopback capture started "
                      "(worker process).", flush=True)
                for data in capture_frames(device_substr):
                    # generator already yields mono float32 blocks
                    feed(data)
            except KeyboardInterrupt:
                raise
            except SystemExit:
                raise
            except Exception as exc:
                print("AUDIO CAPTURE FAILED: %r" % exc, flush=True)
                if DEBUG_AUDIO_WORKER:
                    traceback.print_exc()
            return        # worker exits; main process restarts it

        if _macos_ok():
            # ---- macOS backend: ScreenCaptureKit helper ----
            helper = _find_mac_helper()
            if helper is None:
                print("AUDIO-MACOS: bundled helper not found "
                      "(native/bin/%s) — no system-audio capture. "
                      "Falling back to microphone input."
                      % MAC_HELPER_NAME, flush=True)
            else:
                sample_rate = _mac_sample_rate(worker_settings)
                try:
                    print("Audio: macOS ScreenCaptureKit capture "
                          "started (worker process).", flush=True)
                    for data in _mac_capture_frames(
                            helper, sample_rate, device_substr):
                        mono, st_frames = data \
                            if isinstance(data, tuple) else (data, None)
                        feed(mono, st_frames)
                except KeyboardInterrupt:
                    raise
                except SystemExit:
                    raise
                except Exception as exc:
                    print("AUDIO CAPTURE FAILED: %r" % exc,
                          flush=True)
                    if DEBUG_AUDIO_WORKER:
                        traceback.print_exc()
                return
        # ---- Windows backend: soundcard loopback ----
        # ---- outer device-retry loop: survives endpoint loss ----
        while True:
            try:
                mic, dev_name = _resolve_loopback(device_substr)
                print("Audio: loopback target '%s'" % dev_name,
                      flush=True)
                with mic.recorder(samplerate=SAMPLE_RATE) as rec:
                    print("Audio: loopback capture started (worker "
                          "process).", flush=True)
                    # reconnected: reset gate, keep cooldown running
                    silent_since = None
                    silent_reported = False
                    silent_loud_run = 0
                    while True:
                        data = rec.record(numframes=BLOCK)
                        st = data if (isinstance(data, np.ndarray)
                                      and data.ndim == 2
                                      and data.shape[1] >= 2) \
                            else None
                        mono = np.asarray(data, dtype=np.float32)
                        if mono.ndim == 2:
                            mono = np.sqrt(
                                (mono.astype(np.float64) ** 2)
                                .mean(axis=1)).astype(np.float32)
                        feed(mono, st)

            except KeyboardInterrupt:
                raise
            except SystemExit:
                raise
            except Exception as exc:
                if _is_device_invalidation(exc):
                    # endpoint vanished (sleep/wake/replug/reset):
                    # wait, then rebuild with a fresh device lookup
                    print("Audio: capture device invalidated — "
                          "reconnecting in %.1fs..." % _RETRY_DELAY,
                          flush=True)
                    if DEBUG_AUDIO_WORKER:
                        traceback.print_exc()
                    time.sleep(_RETRY_DELAY)
                    continue
                # unknown failure: report once per cycle and retry
                print("AUDIO CAPTURE FAILED: %r" % exc, flush=True)
                if DEBUG_AUDIO_WORKER:
                    traceback.print_exc()
                time.sleep(_RETRY_DELAY)
                continue

    except (KeyboardInterrupt, SystemExit):
        # daemon teardown: exit silently, no traceback
        pass
    except BrokenPipeError:
        # parent already gone: exit silently
        pass

# ------------------------------------------------------------------
# auto-detect active playback source
# ------------------------------------------------------------------
def detect_start(app):
    """SETUP 'auto-detect': begin scanning playback devices for one
    that is carrying signal. The scan runs incrementally from the
    render loop (detect_tick); first candidate to exceed
    _DETECT_MIN_RMS wins; if nothing carries signal the scan falls
    back to the OS default output WITHOUT persisting a silent pick."""
    if getattr(app, "_detect", None) is not None:
        app.preset_toast("DETECT: already running")
        return
    try:
        import soundcard as sc
        names = [s.name for s in sc.all_speakers()]
    except Exception:
        app.preset_toast("DETECT: enumeration failed")
        return
    if not names:
        app.preset_toast("DETECT: no output devices found")
        return
    # candidates: default (empty setting) first, then each endpoint
    app._detect = {"cands": [""] + names, "i": -1, "t0": None,
                   "best": None, "best_rms": -1.0, "settled": False}
    app.preset_toast("DETECT: scanning %d devices..." % (len(names) + 1))


def _detect_apply(app, d):
    cand = d["cands"][d["i"]]
    app.settings["audio_device"] = cand
    app.tap._spawn_worker()          # fresh worker re-resolves loopback
    d["t0"] = time.monotonic()
    d["settled"] = False
    label = cand if cand else "(default output)"
    app.preset_toast("DETECT: trying %s" % label[:28])


def detect_tick(app):
    """Called once per frame from render(). Advances the scan."""
    d = getattr(app, "_detect", None)
    if d is None:
        return
    now = time.monotonic()
    if d["i"] < 0:                    # kick off with candidate 0
        d["i"] = 0
        _detect_apply(app, d)
        return
    rms = app.tap.poll()["rms"]
    elapsed = now - d["t0"]
    if not d["settled"] and elapsed >= _DETECT_SETTLE_S:
        d["settled"] = True           # worker connected; start judging
    if d["settled"]:
        if rms > d["best_rms"]:
            d["best_rms"] = rms
            d["best"] = d["i"]
        if rms >= _DETECT_MIN_RMS:    # found live audio — stop early
            _detect_finish(app, d, d["i"])
            return
    if elapsed >= _DETECT_SAMPLE_S:
        d["i"] += 1
        if d["i"] >= len(d["cands"]):
            _detect_finish(app, d, d["best"] if d["best"] is not None
                           else 0)
            return
        _detect_apply(app, d)


def _detect_finish(app, d, idx):
    # Only PERSIST a device when the scan actually heard signal on it.
    # A scan that ends without finding music must not write a silent
    # endpoint (e.g. an idle HDMI monitor) into settings — a pinned
    # stale device defeats the automatic default-output fallback on
    # every future launch. Fall back to "" (= follow the OS default
    # output) instead.
    found = d["best"] is not None and d["best_rms"] >= _DETECT_MIN_RMS
    if found:
        idx = d["best"]
        app.settings["audio_device"] = d["cands"][idx]
        app.preset_toast("DETECTED: %s"
                         % (d["cands"][idx]
                            or "(default output)")[:32])
    else:
        idx = 0
        app.settings["audio_device"] = ""
        app.preset_toast("DETECT: no signal found — using default output")
    app.persist_state()
    app.tap._spawn_worker()
    app._detect = None


# ------------------------------------------------------------------
# macOS helper auto-build (hash-gated)
# ------------------------------------------------------------------

def ensure_mac_helper_built():
    """Recompile dazzle_audio ONLY when audio-macos.swift changed
    since the last build. The source's sha256 is stored beside the
    binary (.sha256); a mismatch (or missing binary/stamp) triggers
    one swiftc run. Never raises: any failure just prints and leaves
    capture to fall back to microphone. Keeps users current after
    pulling updates without paying a compile on every launch."""
    if not _macos_ok():
        return
    import hashlib
    here = os.path.dirname(os.path.abspath(__file__))
    src = os.path.join(here, "audio-macos.swift")
    helper = _find_mac_helper()
    out_dir = os.path.join(here, "native", "bin")
    stamp = os.path.join(out_dir, MAC_HELPER_NAME + ".sha256")
    if not os.path.isfile(src):
        return
    digest = hashlib.sha256(open(src, "rb").read()).hexdigest()
    if (helper is not None and os.path.isfile(stamp)
            and open(stamp).read().strip() == digest):
        return                     # binary matches the source: done
    if shutil.which("swiftc") is None:
        print("AUDIO-MACOS: helper needs a rebuild (source changed)"
              " but swiftc is not on PATH — run ./install.sh.",
              flush=True)
        return
    os.makedirs(out_dir, exist_ok=True)
    out_bin = os.path.join(out_dir, MAC_HELPER_NAME)
    # SIGNED-BUNDLE GUARD (2026-12-05): compiling inside a signed .app
    # breaks its code seal ("a sealed resource is missing or invalid"),
    # which makes `open` distrust the bundle (endless Dock bounce,
    # spurious TCC prompts). If the payload is inside a bundle's
    # Contents/Resources, refuse to compile and let the (pre-built at
    # build time) binary stand.
    parts = os.path.normpath(src).split(os.sep)
    if "Contents" in parts and "Resources" in parts:
        print("AUDIO-MACOS: helper stamp mismatch inside a signed "
              "bundle — NOT recompiling (would break the code seal). "
              "Rebuild the app bundle to update the helper.",
              flush=True)
        return
    print("AUDIO-MACOS: source changed — recompiling helper...",
          flush=True)
    try:
        res = subprocess.run(
            ["swiftc", "-O", "-o", out_bin, src],
            capture_output=True, text=True, timeout=120)
        if res.returncode != 0:
            print("AUDIO-MACOS: helper rebuild FAILED — see below. "
                  "Using microphone fallback until fixed.", flush=True)
            print(res.stderr[-2000:] if res.stderr else "",
                  flush=True)
            return
        with open(stamp, "w") as f:
            f.write(digest + "\n")
        print("AUDIO-MACOS: helper rebuilt OK.", flush=True)
    except Exception as exc:
        print("AUDIO-MACOS: helper rebuild error: %r" % exc,
              flush=True)


class AudioTap:
    """Main-process handle: spawns the capture worker, reads results.
    Recreates the worker automatically if it dies (rate-limited).
    Always terminates the previous worker before spawning a new one.
    Serves FLAT ZEROS whenever no real data is available."""

    STALL_SECONDS = 1.5
    RETRY_SECONDS = 5.0
    # When NO data has ever arrived from a freshly spawned worker, the
    # cause may be a legitimate wait (macOS: helper patiently probing
    # for Screen Recording approval, up to ~90 s). Restarting quickly
    # here would spawn a NEW helper on every cycle — each one firing a
    # fresh TCC prompt (observed as prompt/restart spam). So the very
    # first data gets a long grace; after data has flowed once, the
    # fast STALL_SECONDS watchdog takes over.
    FIRST_DATA_GRACE_S = 150.0
    # START_DELAY_S: macOS only. Delays the first worker spawn so the
    # Screen Recording permission prompt appears AFTER the window has
    # activated (in front of it), instead of behind the just-opening
    # window. Poll() serves flat zeros meanwhile, and the no-data
    # grace (FIRST_DATA_GRACE_S) far exceeds this delay, so the
    # stall watchdog won't fight the timer.
    START_DELAY_S = 2.0

    def __init__(self, settings=None, start_delay=None):
        self.settings = settings or {}
        self.device_substr = str(self.settings.get("audio_device", "") or "")
        self._seq = 0
        self._last_update = time.monotonic()
        self._last_rms = 0.0        # last delivered rms (watchdog input)
        self._stale_since = None    # stale-pin timer start
        self.failed = False
        self._stall_reported = False
        self._last_spawn = 0.0
        self._ever_got_data = False   # any data since last spawn?
        self.shared = None
        self.proc = None
        # MACOS: SINGLE-PROCESS GUARANTEE (2026-12-04, hardened): this
        # app must NEVER spawn a python child process on macOS. Every
        # historical "second dock icon" traced to multiprocessing
        # children: framework interpreters exec children through the
        # framework's GUI bundle (Python.app), which LaunchServices
        # registers as a visible, bouncing "Python" tile. Hiding the
        # child (LSUIElement mini-bundle) worked but the guarantee
        # depended on runtime bundle construction. Hardened design:
        # on darwin the capture pipeline runs as a THREAD inside this,
        # the only process. A thread cannot register with
        # LaunchServices, so a second tile is impossible BY PHYSICS,
        # not by configuration. _spawn_worker enforces this: on darwin
        # it raises rather than create a process. The Swift
        # dazzle_audio helper binary is unaffected (headless, no
        # bundle identity, never docked).
        self._thread_mode = sys.platform.startswith("darwin")
        self._thread = None
        self._thread_stop = threading.Event()
        # SMOKE-TEST SUPPRESSION (2026-12-04): DAZZLE_NO_AUDIO=1
        # disables the capture pipeline entirely — no helper spawn, no
        # SCK probe, therefore no TCC Screen Recording prompt. Used by
        # build_mac_bundle.py's smoke test, which must verify app
        # registration without touching audio permissions.
        if os.environ.get("DAZZLE_NO_AUDIO") == "1":
            print("Audio: DAZZLE_NO_AUDIO=1 — capture pipeline "
                  "disabled (no permission prompt will be raised).",
                  flush=True)
            self.shared = _ThreadShared()
            return
        # PROMPT-FOREGROUND DELAY: macOS only — default 2s so the
        # Screen Recording prompt appears in front of the activated
        # window rather than behind the just-opening one.
        if start_delay is None:
            start_delay = self.START_DELAY_S if self._thread_mode else 0.0
        self._start_delay = float(start_delay or 0.0)
        # keep the compiled helper in sync with its source (macOS):
        # recompiles only when audio-macos.swift's hash changed.
        ensure_mac_helper_built()
        if self._start_delay > 0:
            self._last_spawn = time.monotonic()   # stall-guard baseline
            t = threading.Timer(self._start_delay, self._spawn_worker)
            t.daemon = True
            t.start()
            print("Audio: capture pipeline starts in %.1fs "
                  "(lets the window appear before the permission "
                  "prompt)." % self._start_delay, flush=True)
        else:
            self._spawn_worker()        # good citizenship: reap orphans left by dead previous sessions
        # (skipped while a scan is running; harmless otherwise)
        reap_orphan_workers()
        # startup visibility: make it obvious WHEN system audio is not
        # going to work, instead of the user discovering flat visuals.
        if sys.platform.startswith("darwin") and _macos_ok():
            if _find_mac_helper() is None:
                print("=" * 62, flush=True)
                print("SYSTEM AUDIO: OFF — microphone fallback only.", flush=True)
                print("The macOS audio helper (dazzle_audio) was not found.", flush=True)
                print("Build it with:  ./install.sh   (or, for a rebuild,", flush=True)
                print("./refresh-mac-audio.sh). If a build failed, see", flush=True)
                print("dazzle/native/bin/build.log for the compiler errors.", flush=True)
                print("=" * 62, flush=True)
            else:
                print("SYSTEM AUDIO: helper found — macOS system-audio "
                      "capture available (needs Screen Recording "
                      "permission). NOTE: the permission is "
                      "attributed to the app that LAUNCHED dazzle "
                      "(Terminal/iTerm, etc.) — enable that app, "
                      "not 'dazzle', under System Settings > Privacy "
                      "& Security > Screen Recording.", flush=True)

    def _spawn_worker(self):
        """Replace the current capture pipeline. Kills the old one
        first so exactly one is ever alive. On macOS there is NO
        worker process (single-process guarantee — see __init__); the
        pipeline runs as a daemon thread sharing this process's
        memory."""
        if getattr(self, "_audio_suppressed", False):
            return
        if self._thread_mode:
            # ---- macOS: thread pipeline, zero child processes ----
            old = self._thread
            self._thread = None
            if old is not None and old.is_alive():
                self._thread_stop.set()
                old.join(timeout=2.0)
            self._thread_stop = threading.Event()
            self.shared = _ThreadShared()
            t = threading.Thread(
                target=_capture_thread,
                args=(self.device_substr, self.shared,
                      dict(self.settings), self._thread_stop),
                daemon=True,
                name="dazzle-audio")
            t.start()
            self._thread = t
            self._last_spawn = time.monotonic()
            self._seq = 0
            self._last_update = time.monotonic()
            self._stall_reported = False
            self.failed = False
            self._ever_got_data = False
            print("Audio: capture thread started (single process).",
                  flush=True)
            return
        old = self.proc
        self.proc = None
        _kill_process(old)
        try:
            self.shared = mp.Array("d", _SHARED_N)
            self.proc = mp.Process(
                target=_capture_worker,
                args=(self.device_substr, self.shared,
                      dict(self.settings)),
                daemon=True)
            self.proc.start()
            self._last_spawn = time.monotonic()
            self._seq = 0
            self._last_update = time.monotonic()
            self._stall_reported = False
            self.failed = False
            self._ever_got_data = False
            print("Audio: capture worker process started (pid %d)."
                  % self.proc.pid, flush=True)
        except Exception as e:
            print("AUDIO WORKER START FAILED: %r" % e, flush=True)
            self.shared = None
            self.proc = None
            self.failed = True

    def shutdown(self):
        """Cleanly stop the capture pipeline (thread on macOS,
        process elsewhere), then reap any orphaned fork-children from
        previous sessions (short timeout: best-effort at shutdown,
        don't stall Ctrl+C)."""
        if self._thread_mode:
            t = self._thread
            self._thread = None
            if t is not None and t.is_alive():
                self._thread_stop.set()
                t.join(timeout=2.0)
            self.shared = None
            reap_orphan_workers(timeout=3.0)
            return
        p = self.proc
        self.proc = None
        _kill_process(p)
        reap_orphan_workers(timeout=3.0)

    @staticmethod
    def _zero_data():
        return {"groups": np.zeros(N_GROUPS, dtype=np.float32),
                "rms": 0.0, "beat": 0.0,
                "l_rms": 0.0, "r_rms": 0.0, "balance": 0.0,
                "corr": 0.0, "side": 0.0,
                "centroid": 0.0, "flux": 0.0}

    def poll(self):
        if getattr(self, "_audio_suppressed", False):
            return self._zero_data()
        if self.shared is None:
            return self._zero_data()
        with self.shared.get_lock():
            vals = list(self.shared)
        seq = vals[7]
        if seq != self._seq:
            self._seq = seq
            self._last_update = time.monotonic()
            self._last_rms = vals[5]
            self._stall_reported = False
            self._ever_got_data = True
            # appended keys — additive, legacy consumers ignore them
            return {"groups": np.array(vals[0:5], dtype=np.float32),
                    "rms": vals[5], "beat": vals[6],
                    "l_rms": vals[8] if len(vals) > 8 else 0.0,
                    "r_rms": vals[9] if len(vals) > 9 else 0.0,
                    "balance": vals[10] if len(vals) > 10 else 0.0,
                    "corr": vals[11] if len(vals) > 11 else 0.0,
                    "side": vals[12] if len(vals) > 12 else 0.0,
                    "centroid": vals[13] if len(vals) > 13 else 0.0,
                    "flux": vals[14] if len(vals) > 14 else 0.0}
        if self._thread_mode:
            # macOS thread pipeline: "stalled" means the thread died
            # (exception/exit); respawn via _spawn_worker as usual.
            alive = self._thread is not None and self._thread.is_alive()
        else:
            alive = (self.proc is not None) and self.proc.is_alive()
        stalled = (not alive) or \
            (time.monotonic() - self._last_update >
             (self.FIRST_DATA_GRACE_S if not self._ever_got_data
              else self.STALL_SECONDS))
        if stalled and time.monotonic() - self._last_spawn \
                > self.RETRY_SECONDS:
            if not self._stall_reported:
                self._stall_reported = True
                self.failed = True
                if self._thread_mode:
                    print("Audio: capture thread stalled or exited — "
                          "serving flat zeros until it restarts.",
                          flush=True)
                elif self._ever_got_data:
                    print("Audio: capture worker stalled or exited — "
                          "serving flat zeros until it restarts.",
                          flush=True)
                else:
                    print("Audio: capture worker has produced no data "
                          "yet (waiting: macOS Screen Recording "
                          "approval, helper startup...) — flat zeros "
                          "while it works.", flush=True)
            print("Audio: restarting capture pipeline...", flush=True)
            self._spawn_worker()
        return self._zero_data()

    def maybe_clear_stale_device(self, media_playing):
        """Self-healing: if a PINNED audio_device ("audio_device" not
        "") has delivered no non-silent data for STALE_DEVICE_TIMEOUT_S
        while the now-playing provider reports media actively playing,
        the pin is stale — clear it and respawn the worker so capture
        follows the OS default output again. Never fires when no device
        is pinned or media isn't confirmed playing. Returns True when
        the setting was cleared (caller should persist)."""
        if not self.settings.get("audio_device"):
            self._stale_since = None
            return False
        if not media_playing:
            self._stale_since = None
            return False
        now = time.monotonic()
        if self._last_rms > SILENCE_RMS and \
                now - self._last_update < self.STALL_SECONDS:
            self._stale_since = None      # device is delivering — fine
            return False
        if self._stale_since is None:
            self._stale_since = now
            return False
        if now - self._stale_since < STALE_DEVICE_TIMEOUT_S:
            return False
        self._stale_since = None
        print("Audio: pinned device %r silent while media plays — "
              "clearing stale setting, following default output."
              % self.settings.get("audio_device"), flush=True)
        self.settings["audio_device"] = ""
        self.device_substr = ""
        self._spawn_worker()
        return True