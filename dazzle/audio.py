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
import math
import multiprocessing as mp
import shutil
import subprocess
import json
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

# ---- tempo estimation ----
# Median inter-beat-interval tracker over the beat detector's onsets.
# Publishes shared[TEMPO_SLOT] = BPM (0 until enough history), with
# hysteresis so syncopated gaps don't jerk the estimate: a new interval
# is accepted only if it is 0.45..2.2x the running median. Doubled /
# halved gaps are folded back into range (a missed beat must not
# halve the tempo), and long silence zeroes the estimate.
TEMPO_MIN_INTERVAL = 0.22    # s  -> 273 BPM ceiling
TEMPO_MAX_INTERVAL = 1.05    # s  -> 57 BPM floor
TEMPO_HISTORY = 12           # intervals in the rolling window
TEMPO_SILENCE_S = 3.0        # no beats this long -> BPM resets to 0
TEMPO_MIN_HITS = 4           # intervals needed before publishing


class _TempoTracker:
    def __init__(self):
        self.last_t = None
        self.intervals = []
        self.bpm_val = 0.0

    def on_beat(self):
        now = time.perf_counter()
        if self.last_t is not None:
            dt = now - self.last_t
            # fold octave errors back into range
            while dt > TEMPO_MAX_INTERVAL:
                dt *= 0.5
            if dt < TEMPO_MIN_INTERVAL:
                dt = self.intervals[-1] if self.intervals else None
            if (dt is not None
                    and TEMPO_MIN_INTERVAL <= dt <= TEMPO_MAX_INTERVAL):
                self.intervals.append(dt)
                if len(self.intervals) > TEMPO_HISTORY:
                    self.intervals.pop(0)
        self.last_t = now

    def decay_check(self):
        if (self.last_t is not None
                and time.perf_counter() - self.last_t > TEMPO_SILENCE_S):
            self.intervals = []
            self.bpm_val = 0.0
            self.last_t = None

    def bpm(self):
        if len(self.intervals) >= TEMPO_MIN_HITS:
            ivs = sorted(self.intervals)
            n = len(ivs)
            med = ivs[n // 2] if n % 2 else (ivs[n // 2 - 1]
                                             + ivs[n // 2]) / 2.0
            self.bpm_val = 60.0 / med
        return self.bpm_val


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
ATTACK_BLEND = 0.65
RELEASE_BLEND = 0.06
SILENCE_DECAY = 0.95

# ---- shared-memory layout ----
# [0..4] groups, [5] rms, [6] beat, [7] seq, [8] macOS permission flag
# (2 = helper reports Screen Recording denied, 0 = OK/unknown).
_SHARED_N = 20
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
#   15   capture source (SOURCE_SLOT) / reserved (future multichannel)
#   16   effective gate RMS this block (meter; post-bias)
#   17   median effective AGC gain (meter)
#   18   learned ambient noise-floor RMS (meter; pre-bias)
#   19   tempo / BPM estimate (TEMPO_SLOT; 0 = unknown)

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

# ---- capture source selection ----
# audio_source setting: "auto" (system output first, microphone as a
# fallback), "output" (system output only), "input" (microphone only,
# never silently switched). Stored in settings as the bare mode; the
# menu displays "auto (output)" for "auto".
SOURCE_MODES = ("auto", "output", "input")
MIC_RETRY_DELAY = 2.0          # seconds between mic reconnect attempts
MIC_FAST_FAIL_LIMIT = 3.0      # death faster than this = "fast fail"
MIC_FAST_FAIL_RUN = 3          # consecutive fast fails -> RuntimeError
SOURCE_SLOT = 15               # shared slot: 0 = output, 1 = input

# ---- shared-slot layout v2 (append-only; slots 16-19) ----
#   16   effective gate RMS this block (post-bias; 0.0 = not learned)
#   17   median effective AGC gain (min(gain, g_max))
#   18   learned ambient noise-floor RMS (pre-bias; 0.0 = not learned)
#   19   tempo / BPM estimate (beats per minute, 0 = unknown)
TEMPO_SLOT = 19
METER_GATE_SLOT = 16
METER_GAIN_SLOT = 17
METER_FLOOR_SLOT = 18

# ---- user tuning file (audio_tuning.json) ----
# Written by the ; debug overlay (Ctrl+Up/Down, 0.5 dB steps). The
# worker reads it once at spawn: mic_floor_bias_db shifts the learned
# silence gate so a noisy or an overly-hot-tuned room can be nudged
# without code edits.
# DEFAULT BIAS (2026-12-14): -14.0 dB — chosen from the author's
# live tuning in a human-quiet room (bars visibly hot in silence at
# bias 0). A fresh install (no audio_tuning.json) starts here.
TUNING_FILE = "audio_tuning.json"
TUNING_KEYS = ("mic_floor_bias_db",)
TUNING_DEFAULT_BIAS_DB = -14.0


def load_audio_tuning():
    """Read the user tuning file; returns (bias_db, path or None if
    absent/corrupt). Never raises. Missing file -> TUNING_DEFAULT_BIAS_DB.
    SIDE EFFECT (ship defaults, 2026-12-18): any eq_* keys in the file
    are applied to this module's constants — Dan's tuned defaults ride
    along wherever the worker spawns."""
    from .constants import DATA_DIR
    path = os.path.join(DATA_DIR, TUNING_FILE)
    if not os.path.isfile(path):
        return TUNING_DEFAULT_BIAS_DB, path
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        bias = float(data.get("mic_floor_bias_db",
                              TUNING_DEFAULT_BIAS_DB))
        bias = min(max(bias, -20.0), 20.0)
        # ---- ship-default override hooks (eq_menu persistence) ----
        global EQ_DB_MIN, EQ_DB_MAX, EQ_MOVE_SPAN, EQ_MOVE_MAX
        global EQ_BAR_BASE, EQ_BAR_SPAN, RESP_ENVELOPE_ALPHA
        global RESP_ENV_FALL_ALPHA, ATTACK_BLEND, RELEASE_BLEND
        try:
            EQ_DB_MIN = float(data.get("eq_db_min", EQ_DB_MIN))
            EQ_DB_MAX = float(data.get("eq_db_max", EQ_DB_MAX))
            EQ_MOVE_SPAN = float(data.get("eq_move_span",
                                          EQ_MOVE_SPAN))
            EQ_MOVE_MAX = float(data.get("eq_move_max", EQ_MOVE_MAX))
            EQ_BAR_BASE = float(data.get("eq_bar_base", EQ_BAR_BASE))
            EQ_BAR_SPAN = float(data.get("eq_bar_span", EQ_BAR_SPAN))
            RESP_ENVELOPE_ALPHA = float(data.get(
                "eq_env_rise", RESP_ENVELOPE_ALPHA))
            RESP_ENV_FALL_ALPHA = float(data.get(
                "eq_env_fall", RESP_ENV_FALL_ALPHA))
            ATTACK_BLEND = float(data.get("eq_attack", ATTACK_BLEND))
            RELEASE_BLEND = float(data.get("eq_release",
                                           RELEASE_BLEND))
        except Exception:
            pass
        return bias, path
    except Exception:
        return TUNING_DEFAULT_BIAS_DB, path


def save_audio_tuning(bias_db):
    """Persist the bias. Returns the path written, or None on failure."""
    from .constants import DATA_DIR
    path = os.path.join(DATA_DIR, TUNING_FILE)
    try:
        payload = {"mic_floor_bias_db": round(float(bias_db), 2)}
        with open(path, "w", encoding="utf-8") as f:
            json.dump(payload, f, indent=2)
        return path
    except Exception as exc:
        print("Audio: tuning save failed: %r" % exc, flush=True)
        return None


def _normalize_source(raw):
    """Validate the audio_source setting. Accepts the bare mode or the
    menu label "auto (output)". Anything unknown falls back to "auto".
    Never raises."""
    s = str(raw or "").strip().lower()
    if s == "auto (output)":
        s = "auto"
    return s if s in SOURCE_MODES else "auto"


# ---- play-mode Shift+\\ audio-source cycling -----------------------
# Toast wording uses capital case (not ALL CAPS). Labels mirror the
# Setup menu: "auto" reads "Auto (output)".
_AUDIO_SOURCE_LABELS = {"auto": "Auto (output)", "output": "Output",
                        "input": "Input (mic)"}
_AUDIO_CONNECT_TIMEOUT_S = 12.0     # no data this long after spawn


def cycle_audio_source(app):
    """Shift+\\ play-mode action: auto -> output -> input -> auto,
    identical to the Setup menu's 'audio source' control. Persists,
    respawns the capture worker, and shows the Connecting toast; the
    Connected toast fires from audio_source_tick() when real data
    arrives (or a timeout toast if it never does)."""
    mode = _normalize_source(app.settings.get("audio_source"))
    nxt = {"auto": "output", "output": "input",
           "input": "auto"}[mode]
    app.settings["audio_source"] = nxt
    app.persist_state()
    if getattr(app, "tap", None) is not None:
        try:
            app.tap._spawn_worker()
        except Exception:
            pass
    app._audio_connecting = {
        "mode": nxt,
        "t0": time.monotonic(),
        "confirmed": False,
    }
    app.preset_toast("Audio: %s — connecting..."
                     % _AUDIO_SOURCE_LABELS[nxt], force=True)


def audio_source_tick(app):
    """Called once per frame from render(). Watches the pending
    source switch: fires the Connected toast on the worker's first
    real data, or a timeout toast if nothing connects in time."""
    d = getattr(app, "_audio_connecting", None)
    if d is None or d.get("confirmed"):
        return
    tap = getattr(app, "tap", None)
    got_data = bool(getattr(tap, "_ever_got_data", False))
    if got_data:
        d["confirmed"] = True
        app._audio_connecting = None
        app.preset_toast("Audio: %s — connected"
                         % _AUDIO_SOURCE_LABELS[d["mode"]])
        return
    if time.monotonic() - d["t0"] >= _AUDIO_CONNECT_TIMEOUT_S:
        app._audio_connecting = None
        app.preset_toast(
            "Audio: %s — no signal (check permissions or device)"
            % _AUDIO_SOURCE_LABELS[d["mode"]])


# ---- microphone capture (soundcard, all platforms) ----

def _mac_mic_probe(helper_path=None):
    """Ensure the app's Microphone TCC grant exists — MUST be called
    from the APP'S OWN PROCESS, not a spawned helper. helper_path is
    accepted for call-site compatibility but unused: the request runs
    entirely in-process via pyobjc.

    ROOT CAUSE (2026-12-14, the whole Finder-launch saga): Microphone
    TCC permission is granted to the REQUESTING process itself, and
    TCC looks up the requesting process's Info.plist usage keys via
    ITS bundle identity. A bare spawned executable (our Swift helper,
    plain soundcard in a terminal) either inherits the LAUNCHING
    app's grant (terminal: works) or — when launched via Finder/open,
    where the requester is a bundle child with no Info.plist of its
    own — gets INSTANTLY, SILENTLY denied: no prompt, no Settings
    entry, pure zeros. Screen Recording differs (attributed to the
    responsible process = the app), which is why output audio and its
    prompt always worked in every launch mode.

    FIX: request from THIS Python process (dazzle-bin — the process
    macOS recognizes as the app, with the plist key we ship). Done via
    pyobjc AVFoundation on first mic use; pyobjc ships in the bundle's
    site-packages. The run loop must pump while the modal prompt is
    up, so this runs its own NSRunLoop pump with a generous timeout
    (first-run prompt waits for a human to click).

    Best-effort: any failure prints and skips — capture proceeds and
    surfaces whatever the OS then decides. Never raises."""
    if not sys.platform.startswith("darwin"):
        return
    try:
        from .constants import DATA_DIR as _dd
        stamp = os.path.join(_dd, ".mic_probe_done")
        if os.path.exists(stamp):
            return
        os.makedirs(_dd, exist_ok=True)
        try:
            import AVFoundation
            from Foundation import NSRunLoop, NSDate
            granted_box = [False]
            done = [False]

            def cb(g):
                granted_box[0] = bool(g)
                done[0] = True

            AVFoundation.AVCaptureDevice.requestAccessForMediaType_completionHandler_(
                AVFoundation.AVMediaTypeAudio, cb)
            # pump the run loop while TCC's modal prompt is showing;
            # long timeout = user reading the dialog
            deadline = time.monotonic() + 300
            while not done[0] and time.monotonic() < deadline:
                NSRunLoop.currentRunLoop().runMode_beforeDate_(
                    "kCFRunLoopDefaultMode",
                    NSDate.dateWithTimeIntervalSinceNow_(0.2))
            print("AUDIO-MACOS: mic-probe granted=%s" % granted_box[0],
                  flush=True)
        except ImportError:
            print("AUDIO-MACOS: pyobjc AVFoundation unavailable — "
                  "skipping in-process mic probe", flush=True)
        with open(stamp, "w") as f:
            f.write("ok\n")
    except Exception as exc:
        print("AUDIO-MACOS: mic-probe skipped (%r)" % exc, flush=True)


def _resolve_mic():
    """Pick the default microphone (auto-pick policy: no pinning).
    Raises RuntimeError when no input device exists."""
    import soundcard as sc
    mics = [m for m in sc.all_microphones(include_loopback=False)]
    if not mics:
        raise RuntimeError("no microphone devices found")
    try:
        dflt = sc.default_microphone()
    except Exception:
        dflt = None
    if dflt is not None:
        for m in mics:
            if m.name == dflt.name:
                print("MIC RESOLVED: %r (system default)" % m.name,
                      flush=True)
                return m
    print("MIC RESOLVED: %r (first available)" % mics[0].name,
          flush=True)
    return mics[0]


def _mic_is_permission_error(exc):
    """Best-effort classification of a mic-open/capture failure as an
    OS permission denial. macOS soundcard surfaces TCC denial as an
    OSError/IOError from CoreAudio (-67809 'connect failed' is the
    typical kAudioUnitErr_CannotDoInCurrentContext flavor); the text
    match keeps this honest without hardcoding a single exception
    type. Windows usually doesn't have this failure mode; Linux depends
    on the audio server. Never raises."""
    if exc is None:
        return False
    msg = str(exc).lower()
    keys = ("permission", "denied", "not allowed", "unauthorized",
            "-67809", "cannotdo", "privacy")
    return any(k in msg for k in keys)


def _mic_capture_frames():
    """Microphone capture backend (soundcard; Windows/macOS/Linux).
    Yields mono float32 blocks of exactly BLOCK frames at SAMPLE_RATE
    — the shared capture contract. Auto-picks the system default mic;
    reconnects on failure; after MIC_FAST_FAIL_RUN consecutive fast
    failures (device busy, none present, permission denied) raises
    RuntimeError so the auto-mode source ladder can try the next
    stage. Permission-classified denials raise _PermissionDenied (a
    RuntimeError subclass) so callers can show the right guidance."""
    # macOS: capture through the Swift helper (AVFoundation). The
    # soundcard/AURemoteIO path is silently TCC-denied for Finder-/
    # open-launched bundles (no prompt surfaces from a Python worker
    # thread; pure zeros) while the helper's request path prompts
    # correctly in every launch mode — so mic capture rides the same
    # proven IPC as output capture. Falls back to soundcard only if
    # the helper is missing (source checkouts without a compiled
    # helper).
    if sys.platform.startswith("darwin"):
        helper = _find_mac_helper()
        if helper is not None:
            _mac_mic_probe(helper)
            rate = SAMPLE_RATE
            yield from _mac_mic_capture_frames(helper, rate)
            return
    fast = 0
    perm = None            # last permission-classified error
    zero_blocks = 0        # consecutive perfectly-digital-silent blocks
    zero_warned = False    # one-shot TCC silent-denial hint
    ZERO_WARN_AFTER = 300  # blocks (~3.2 s at BLOCK=512/48k) of pure zeros
    while True:
        started = time.monotonic()
        try:
            mic = _resolve_mic()
            with mic.recorder(samplerate=SAMPLE_RATE) as rec:
                print("Audio: microphone capture started.", flush=True)
                zero_blocks = 0
                while True:
                    data = rec.record(numframes=BLOCK)
                    mono = np.asarray(data, dtype=np.float32)
                    if mono.ndim == 2:
                        mono = np.sqrt(
                            (mono.astype(np.float64) ** 2)
                            .mean(axis=1)).astype(np.float32)
                    # TCC SILENT-DENIAL HINT: a real mic never returns
                    # mathematically perfect zeros (noise floor, hum,
                    # quantization dither all show up). Long runs of
                    # exact 0.0 mean the OS is feeding silence — the
                    # macOS signature of an ungranted/unapproved
                    # Microphone permission. Warn once per stream.
                    if not zero_warned:
                        if float(np.abs(mono).max()) == 0.0:
                            zero_blocks += 1
                            if zero_blocks >= ZERO_WARN_AFTER:
                                zero_warned = True
                                print("--- Audio: microphone returns "
                                      "pure digital silence — this "
                                      "usually means Microphone "
                                      "permission has not been "
                                      "granted. Approve the "
                                      "LAUNCHING app (Terminal/iTerm,"
                                      " etc.) under System Settings > "
                                      "Privacy & Security > "
                                      "Microphone, then restart "
                                      "dazzle. (Run "
                                      "tools/diagnostics/diag-mic.py "
                                      "to test.)", flush=True)
                        else:
                            zero_blocks = 0
                    yield mono
        except (KeyboardInterrupt, SystemExit, GeneratorExit):
            raise
        except Exception as exc:
            if _mic_is_permission_error(exc):
                perm = exc
            elapsed = time.monotonic() - started
            if elapsed < MIC_FAST_FAIL_LIMIT:
                fast += 1
                print("AUDIO MIC: capture failed after %.1fs "
                      "(%d/%d): %r" % (elapsed, fast,
                                       MIC_FAST_FAIL_RUN, exc),
                      flush=True)
                if fast >= MIC_FAST_FAIL_RUN:
                    if perm is not None:
                        raise _PermissionDenied(
                            "microphone permission denied: %r" % perm)
                    raise RuntimeError(
                        "microphone capture unavailable: %r" % exc)
            else:
                fast = 0
                perm = None
                print("AUDIO MIC: stream ended after %.1fs — "
                      "reconnecting in %.1fs"
                      % (elapsed, MIC_RETRY_DELAY), flush=True)
            time.sleep(MIC_RETRY_DELAY)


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
    resumable coroutine that checks stop_ev between blocks.

    SOURCE LADDER: honours the audio_source setting. "auto" tries the
    SCK system-output helper first, then falls back to the microphone;
    "output" is output-only; "input" is mic-only (failure is reported
    and honored, never silently switched). The active source is
    published in shared slot SOURCE_SLOT for the menu status row."""
    ring = collections.deque(maxlen=FFT_SIZE * 2)
    groups = np.zeros(N_GROUPS, dtype=np.float32)
    beat = 0.0
    tempo_state = _TempoTracker()
    bass_hist = collections.deque(maxlen=64)
    gain = np.ones(N_GROUPS, dtype=np.float32)
    grp_avg = np.full(N_GROUPS, 0.02, dtype=np.float32)
    silent_since = None
    silent_reported = False
    silent_loud_run = 0
    gated_run = 0             # consecutive gated blocks (hold counter)
    last_warn_time = 0.0
    dbg_last = 0.0
    # ---- appended stereo/spectral state (parallel to mono) ----
    bal_smooth = 0.0          # smoothed balance, slot 10
    prev_mag = None           # previous frame magnitude, flux
    l_rms = r_rms = corr = side_rms = 0.0
    centroid = flux = 0.0
    source_is_mic = False     # published in slot SOURCE_SLOT
    adaptive = _AdaptiveNorm()  # adaptive responsiveness supervisor
    floor = _NoiseFloor()       # mic ambient-floor learner (mic mode)
    rel_own = np.ones(N_GROUPS, dtype=np.float64)
    # per-band own-history normalizer (option B): EMA of each band's
    # rel; replaces the single cross-band rel_med tracker
    peg_pull = PEG_PULL_MIN     # all-bands-peaked pull divisor
    loud_env = 0.0              # fast loudness envelope (silence detect)
    prog_env = 0.0              # program-loudness envelope (tier input)
    move_env = 0.0              # sustained positive deviation (boost)
    # user tuning (audio_tuning.json): dB bias on the learned mic gate
    bias_db, _tune_path = load_audio_tuning()
    bias_mult = 10.0 ** (bias_db / 20.0)
    helper = _find_mac_helper()
    sample_rate = _mac_sample_rate(worker_settings)
    # user tuning (audio_tuning.json): dB bias on the learned mic gate
    bias_db, _tune_path = load_audio_tuning()
    bias_mult = 10.0 ** (bias_db / 20.0)

    def _feed(mono, st_frames=None):
        """Same per-block analysis pipeline as the worker's feed():
        ring buffer -> FFT -> AGC -> groups/beat -> shared memory.
        Nonlocal state is owned by this _run_pipeline invocation."""
        nonlocal bal_smooth, prev_mag
        nonlocal l_rms, r_rms, corr, side_rms, centroid, flux
        nonlocal ring, groups, beat, bass_hist, gain, grp_avg
        nonlocal silent_since, silent_reported, silent_loud_run
        nonlocal last_warn_time, dbg_last, source_is_mic
        nonlocal adaptive, floor, gated_run, rel_own, peg_pull
        nonlocal loud_env, prog_env, move_env
        ring.extend(mono)
        buf = np.asarray(ring, dtype=np.float32)
        if len(buf) < FFT_SIZE:
            return
        chunk = buf[-FFT_SIZE:]
        rms = float(np.sqrt((chunk ** 2).mean()))
        now = time.monotonic()
        # adaptive gate: mic mode learns the room's ambient floor and
        # gates relative to it; loopback keeps the fixed constant
        # (feedback detection: any prior loud block re-arms the
        # floor learner's bypass so speech never lifts the floor)
        gate = floor.step(rms) if source_is_mic else SILENCE_RMS
        if source_is_mic:
            # user bias: shift the learned gate up (quieter visuals in
            # ambient noise) or down (hot rooms look less reactive)
            gate *= bias_mult
        with shared.get_lock():
            shared[METER_GATE_SLOT] = gate
            shared[METER_FLOOR_SLOT] = (float(floor.floor)
                                        if floor.floor is not None else 0.0)
            shared[METER_GAIN_SLOT] = float(np.median(np.minimum(
                gain, MIC_GAIN_EFFECTIVE_MAX if source_is_mic
                else GAIN_EFFECTIVE_MAX)))
        if rms < gate:
            if silent_since is None:
                silent_since = now
                silent_reported = False
            elif (not silent_reported
                  and now - silent_since > SILENCE_REPORT_S
                  and now - last_warn_time >= SILENCE_WARN_COOLDOWN):
                silent_reported = True
                last_warn_time = now
                if source_is_mic:
                    print("--- Audio: no signal on microphone (mic "
                          "silence is normal — mute or speak to "
                          "test).", flush=True)
                else:
                    print("--- Audio: no signal on loopback "
                          "source. Set \"audio_device\" in "
                          "settings.json if music plays elsewhere.",
                          flush=True)
            gated_run += 1
            if gated_run >= MIC_SILENCE_HOLD:
                # sustained quiet: apply the full silence treatment
                groups *= SILENCE_DECAY
                beat *= BEAT_DECAY
            # brief dips (< MIC_SILENCE_HOLD blocks): hold the bars,
            # letting hysteresis carry the sound across the gap
            silent_loud_run = 0
        else:
            gated_run = 0
            silent_loud_run += 1
            if silent_loud_run >= SILENCE_CLEAR_BLOCKS:
                silent_since = None
                silent_reported = False
            windowed = chunk * np.hanning(FFT_SIZE) \
                .astype(np.float32)
            spec = np.abs(np.fft.rfft(windowed))
            freqs = np.fft.rfftfreq(FFT_SIZE, 1.0 / SAMPLE_RATE)
            if source_is_mic:
                # mic spectral cleanup: kill fan rumble + mains
                # harmonics before the band split (see constants)
                spec = spec.copy()
                spec[freqs < MIC_HP_HZ] = 0.0
                for nh in MIC_NOTCH_HZ:
                    spec[np.abs(freqs - nh)
                         <= MIC_NOTCH_WIDTH_HZ] = 0.0
            l_rms, r_rms, bal_raw, corr, side_rms = \
                _stereo_metrics(st_frames)
            bal_smooth += (bal_raw - bal_smooth) * 0.12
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
            # mic mode: louder AGC ceiling — room sources are much
            # quieter than a mastered stream
            g_eff = np.minimum(
                gain,
                MIC_GAIN_EFFECTIVE_MAX if source_is_mic
                else GAIN_EFFECTIVE_MAX)
            # adaptive supervisor: (scale, avg_alpha) per environment
            a_scale, a_alpha = adaptive.step(
                raw, float(np.median(g_eff)))
            for gi in range(N_GROUPS):
                lv = float(raw[gi]) + 1e-6
                grp_avg[gi] += (lv - grp_avg[gi]) * a_alpha
                grp_avg[gi] = max(grp_avg[gi], AVG_FLOOR)
            rel = raw / grp_avg
            # PER-BAND OWN-HISTORY NORMALIZATION (option B, 2026-12-11):
            # each band is divided by ITS OWN recent typical rel level,
            # so the bars show relative-to-itself variation. Previously
            # the divisor was a single cross-band median — loud mastered
            # music pushed every band past tanh's knee simultaneously
            # (all bars pegged at 1.0, variation destroyed; the
            # screenshot-reported failure). Now a band that is
            # consistently loud shows its own dynamics against its own
            # baseline instead of saturating. Intensity is discarded,
            # dynamics kept — matching the loudness-tier design goal.
            # REL_PEG_MEDIAN_ALPHA intentionally reused as the tracker
            # alpha: same tracking horizon as grp_avg, so rel_own
            # hovers at the band's recent typical rel and
            # rel/rel_own oscillates around ~1 for typical content.
            # RE-CENTERED DRIVE: after own-history division the ratio
            # is ~1.0, so the tanh argument is remapped — ratio 1.0
            # sits at REL_OWN_BIAS, and relative musical variation is
            # amplified by REL_OWN_SLOPE before the soft clip. This
            # restores a working knee: swells push toward 1.0, lulls
            # fall toward the floor, per band, regardless of absolute
            # loudness. (First-cut bug, caught in simulation: keeping
            # the old REL_SCALAR drive left tanh on its flat mid-
            # section AND deadlocked peg_pull — post-pull bars never
            # re-registered as pegged, so the pull never relaxed.)
            rel_own += (rel - rel_own) * REL_PEG_MEDIAN_ALPHA
            ratio = rel / np.maximum(rel_own, AVG_FLOOR * 10.0)
            adj = np.tanh((ratio - 1.0) * REL_OWN_SLOPE
                          + REL_OWN_BIAS)
            adj = np.clip(adj, 0.0, 1.0)
            # ALL-BANDS-PEGGED pull-down: biased against the wall
            # state. Ramp while every band is pegged; relax fast when
            # any band shows variation.
            if bool(np.all(adj >= PEG_PEG_THRESHOLD)):
                peg_pull = min(peg_pull + PEG_PULL_RISE, PEG_PULL_MAX)
            else:
                peg_pull += (PEG_PULL_MIN - peg_pull) * PEG_PULL_FALL
                if peg_pull < 1.01:
                    peg_pull = PEG_PULL_MIN
            if peg_pull > 1.0:
                adj = adj / peg_pull * (peg_pull ** 0.5)
            # LOUDNESS TIER — DUAL ENVELOPE (dan, option 2):
            # prog_env tracks the SONG's loudness (very slow, ~12 s
            # symmetric) and drives the tier, so a quiet VERSE keeps a
            # proportional-but-alive envelope instead of nulling.
            # loud_env stays fast/asymmetric only to detect TRUE
            # silence: when the instantaneous level collapses toward
            # the dB window floor, tier falls at the fast rate.
            env_a = RESP_ENVELOPE_ALPHA if rms >= loud_env \
                else RESP_ENV_FALL_ALPHA
            loud_env += (rms - loud_env) * env_a
            prog_env += (rms - prog_env) * RESP_ENV_PROG_ALPHA
            db_prog = 20.0 * math.log10(max(prog_env, 1e-7))
            tier = min(max((db_prog - EQ_DB_MIN)
                           / (EQ_DB_MAX - EQ_DB_MIN), 0.0), 1.0)
            # TRUE-SILENCE SLAM: if the fast envelope's dB sits at/near
            # the window floor, the tier decays to match it quickly
            # (music off => bars die in ~0.4 s, no 12 s coast).
            db_fast = 20.0 * math.log10(max(loud_env, 1e-7))
            t_fast = min(max((db_fast - EQ_DB_MIN)
                             / (EQ_DB_MAX - EQ_DB_MIN), 0.0), 1.0)
            if t_fast < tier:
                tier += (t_fast - tier) * EQ_SILENCE_SLAM
            # ONE-SIDED DEVIATION: audio ABOVE the fast envelope earns
            # boost; the fall does not (the rms-vs-envelope gap after
            # leaving a loud room is not "something happening").
            db_dev = 20.0 * math.log10(
                max(rms, 1e-7) / max(loud_env, 1e-7))
            # VARIATION BOOST, SUSTAINED: the boost is a slow EMA of
            # the one-sided deviation (audio above the envelope), so
            # continuous music builds it over ~1 s while a single
            # transient (door thunk, key click) barely moves it. The
            # instantaneous version slammed full bars off one spike.
            pos_dev = max(db_dev, 0.0)
            move_env += (pos_dev - move_env) * EQ_MOVE_EMA
            move_boost = min(move_env / max(EQ_MOVE_SPAN, 1e-9),
                             EQ_MOVE_MAX)
            tier = min(tier + move_boost, 1.0)
            # ABSOLUTE LEVEL SHAPES THE BARS (dan): baseline expresses
            # absolute loudness, dynamics span grows with it —
            # bar = tier * (EQ_BAR_BASE + EQ_BAR_SPAN * dyn). Quiet
            # tiers squeeze the whole swing low; loud tiers open the
            # full range with a high baseline (not pegged).
            adj = tier * (EQ_BAR_BASE + EQ_BAR_SPAN * adj)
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
            if beat >= 1.0:
                tempo_state.on_beat()
            else:
                tempo_state.decay_check()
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
            shared[SOURCE_SLOT] = 1.0 if source_is_mic else 0.0
            shared[TEMPO_SLOT] = tempo_state.bpm()

    def _run_mac_output_stage(allow_perm_fallback):
        """Consume the SCK helper's frames, feeding the pipeline.
        Yields True while running; returns when the helper stream
        ends, stop_ev is set, or Screen Recording is denied in auto
        mode (_PermissionDenied propagates so the ladder can fall
        back to the mic)."""
        for data in _mac_capture_frames(
                helper, sample_rate, device_substr,
                _fallback_on_permission=allow_perm_fallback):
            if stop_ev.is_set():
                return
            mono, st_frames = data if isinstance(data, tuple) \
                else (data, None)
            _feed(mono, st_frames)
            yield True

    def _run_mic_stage():
        """Consume microphone frames, feeding the pipeline. Runs
        until stop_ev is set or _mic_capture_frames raises
        RuntimeError (fast-fail breaker tripped)."""
        nonlocal stopped_on_perm
        try:
            for mono in _mic_capture_frames():
                if stop_ev.is_set():
                    return
                _feed(mono, None)
                yield True
        except _PermissionDenied:
            stopped_on_perm = True
            return
        except RuntimeError:
            return

    # ---- source ladder: output (SCK helper) -> mic (auto) ----
    mode = _normalize_source(worker_settings.get("audio_source"))
    stages = []
    if mode in ("auto", "output"):
        stages.append("output")
    if mode in ("auto", "input"):
        stages.append("mic")

    try:
        while not stop_ev.is_set() and stages:
            stage = stages.pop(0)
            if stage == "output":
                if helper is None:
                    if mode == "auto":
                        print("AUDIO-MACOS: helper not found — "
                              "falling back to microphone.",
                              flush=True)
                        continue
                    print("AUDIO-MACOS: bundled helper not found "
                          "(native/bin/%s) — no system-audio capture; "
                          "thread exits."
                          % MAC_HELPER_NAME, flush=True)
                    yield False
                    return
                source_is_mic = False
                fell_back = False
                stage_iter = _run_mac_output_stage(
                    allow_perm_fallback=(mode == "auto"))
                while True:
                    try:
                        alive = next(stage_iter)
                    except StopIteration:
                        break
                    except _PermissionDenied:
                        if mode == "auto":
                            print("AUDIO-MACOS: Screen Recording "
                                  "denied — falling back to "
                                  "microphone.", flush=True)
                            fell_back = True
                            break
                        raise
                    if not alive:
                        fell_back = True
                        break
                    yield True
                if fell_back and not stop_ev.is_set():
                    # helper stream ended; try the next stage if any
                    continue
                if stop_ev.is_set():
                    return
                return
            else:                                   # mic stage
                source_is_mic = True
                # warm-start AGC: room sources are quiet; starting at
                # unity wastes the first ~20 s climbing
                gain[:] = MIC_GAIN_START
                mic_failed = False
                stopped_on_perm = False
                for alive in _run_mic_stage():
                    if not alive:
                        mic_failed = True
                        break
                    yield True
                if mic_failed:
                    if mode == "input":
                        # manual mic mode with no working mic: report
                        # and serve zeros (honor the setting; never
                        # silently flip to output)
                        print("AUDIO: input mode requested but the "
                              "microphone is unavailable — serving "
                              "silence. Switch Source to 'auto "
                              "(output)' in Settings to restore "
                              "audio.", flush=True)
                    else:
                        print("AUDIO: microphone also unavailable — "
                              "serving flat zeros (no capture source "
                              "works).", flush=True)
                elif stopped_on_perm:
                    print("AUDIO: Microphone permission denied — "
                          "approve the LAUNCHING app (Terminal/"
                          "iTerm, etc.) under System Settings > "
                          "Privacy & Security > Microphone, then "
                          "restart dazzle.", flush=True)
                yield False
                return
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
    "Get-CimInstance Win32_Process -Filter \"Name='python.exe'\" |"
    " Where-Object { $_.CommandLine -like '*--multiprocessing-fork*' } |"
    " ForEach-Object {"
    "  $p=$_;"
    "  $par=Get-CimInstance Win32_Process -Filter \"ProcessId=$($p.ParentProcessId)\";"
    "  $bad = $false;"
    "  if (-not $par) { $bad = $true };"
    "  elseif ($par.CommandLine -notmatch 'dazzle|main\\.py|multiprocessing')"
    "           { $bad = $true };"
    "  if ($bad) { Stop-Process -Id $p.ProcessId -Force"
    "                      -ErrorAction SilentlyContinue;"
    "              Write-Output $p.ProcessId }"
    " }"
)

# Same sweep, extended: ALSO kill fork-children whose parent is a
# GIVEN pid (used at shutdown — the caller is exiting, so its own
# still-alive children are orphans-in-waiting; the plain sweep's
# parent-alive rule would skip them and leak the worker).
_PS_REAP_OWN = (
    "Get-CimInstance Win32_Process -Filter \"Name='python.exe'\" |"
    " Where-Object { $_.CommandLine -like '*--multiprocessing-fork*' } |"
    " ForEach-Object {"
    "  $p=$_;"
    "  $par=Get-CimInstance Win32_Process -Filter \"ProcessId=$($p.ParentProcessId)\";"
    "  $bad = $false;"
    "  if (-not $par) { $bad = $true };"
    "  elseif ($par.ProcessId -eq %d) { $bad = $true };"
    "  elseif ($par.CommandLine -notmatch 'dazzle|main\\.py|multiprocessing')"
    "           { $bad = $true };"
    "  if ($bad) { Stop-Process -Id $p.ProcessId -Force"
    "                      -ErrorAction SilentlyContinue;"
    "              Write-Output $p.ProcessId }"
    " }"
)


def reap_orphan_workers(timeout=30.0, own_pid=None):
    r"""Kill leftover dazzle multiprocessing-fork children whose parent
    no longer exists. A previous session that crashed or was killed
    leaves its capture child alive forever: silent, invisible, holding
    the loopback endpoint, and accumulating across launches (seen in
    Task Manager as rows of '--multiprocessing-fork' python.exe with
    stale parent pids). Uses PowerShell CIM (present on all Windows
    10/11 builds); older systems fall back to wmic. Only processes
    whose parent is DEAD are killed — anything whose parent is alive
    belongs to a running instance (possibly this one). Never raises.
    `timeout` bounds the PowerShell/WMIC calls — shutdown passes a
    short one so Ctrl+C isn't held hostage by a slow CIM query.
    `own_pid`: during OUR shutdown, children whose parent is this
    very process are orphans-in-waiting (the process is exiting);
    kill them too. Without this, a worker that survived _kill_process
    is skipped by the parent-alive rule and outlives the session —
    the observed 'lingering process after Ctrl+C' bug."""
    killed = 0
    pids = []
    try:
        if not sys.platform.startswith("win"):
            return 0
        ps_cmd = _PS_REAP
        if own_pid:
            # also reap our OWN fork-children: we are about to exit,
            # so anything still pointing at us is an orphan-in-waiting
            ps_cmd = _PS_REAP_OWN % own_pid
        out = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive",
             "-Command", ps_cmd],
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
    """True on macOS 13+ (ScreenCaptureKit's audio API minimum —
    capturesAudio/.audio output/sampleRate/channelCount are all 13.0+;
    verified by compiling the helper against a 12.3 target)."""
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


# ---- adaptive responsiveness supervisor (2026-12-07) ----
# GOAL: the pipeline should "learn and settle into good behavior" —
# a wide response band in intense/dynamic environments, and no staleness
# in quiet/regular ones.
#
# MECHANISM: track recent per-band variation (stddev of each group's
# raw level over a ~1 s window) and derive a single responsiveness
# scale fed into the tanh drive:
#   high variation  -> scale DOWN (fast)  = wide headroom, peaks breathe
#   low variation   -> scale UP (slowly)  = fluctuations amplified
# ASYMMETRIC (user-selected): relaxing is quick (dense music must not
# peg out), re-amplifying is slow (a pause between songs must not cause
# a jolt). Staleness: when variation stays low, the running-average
# baseline re-centers faster (temporary AVG_ALPHA boost) so remaining
# fluctuation spans more of the bar range instead of freezing at
# rel ≈ 1.0.
ADAPT_WINDOW = 93          # blocks in the variation window (~1 s)
ADAPT_OPEN_ALPHA = 0.20    # fast relax when variation is high
ADAPT_TIGHTEN_ALPHA = 0.006  # slow re-amplify when variation is low
ADAPT_SCALE_MIN = 0.45     # widest headroom multiplier on REL_SCALAR
ADAPT_SCALE_MAX = 2.2      # strongest amplification when very regular
ADAPT_RECENTRE_FACTOR = 6  # AVG_ALPHA multiplier while stale-regular
ADAPT_STALE_STD = 0.004    # raw-level stddev below this = "stale"


class _AdaptiveNorm:
    """Per-pipeline adaptive normalization state (one instance per
    feed() pipeline). Tracks raw-group variation and produces the
    responsiveness multiplier + effective AVG_ALPHA each block."""

    def __init__(self):
        self.hist = collections.deque(maxlen=ADAPT_WINDOW)
        self.scale = 1.0

    def step(self, raw, gain_eff_median):
        """Feed one raw-group vector; returns (scale, avg_alpha).
        gain_eff_median scales the variation measure so the thresholds
        behave consistently across AGC regimes."""
        arr = np.asarray(raw, dtype=np.float64)
        std = float(arr.std()) / max(float(gain_eff_median), 0.5)
        self.hist.append(std)
        var = float(np.median(self.hist)) if self.hist else std
        if var > ADAPT_STALE_STD:
            # dynamic environment: relax quickly toward wide headroom
            target = max(ADAPT_SCALE_MIN,
                         min(1.0, ADAPT_STALE_STD / max(var, 1e-9)))
            self.scale += (target - self.scale) * ADAPT_OPEN_ALPHA
            avg_alpha = AVG_ALPHA
        else:
            # steady environment: re-amplify slowly, re-center baseline
            target = min(ADAPT_SCALE_MAX,
                         max(1.0, 1.0 + (ADAPT_STALE_STD - var) * 40.0))
            self.scale += (target - self.scale) * ADAPT_TIGHTEN_ALPHA
            boost = 1.0 + (ADAPT_RECENTRE_FACTOR - 1.0) * (
                1.0 - var / ADAPT_STALE_STD)
            avg_alpha = AVG_ALPHA * max(1.0, boost)
        return self.scale, min(avg_alpha, AVG_ALPHA * ADAPT_RECENTRE_FACTOR)


# ---- microphone noise-floor learner (2026-12-07) ----
# A human-silent room is NOT digital silence: HVAC/PC/distant traffic
# keep a real mic's RMS above the loopback-tuned SILENCE_RMS gate, so
# the AGC + adaptive supervisor faithfully amplify room noise into
# dancing bars. Fix: LEARN the mic's ambient floor over a slow rolling
# window and gate relative to it. The floor estimate tracks quiet
# blocks and ignores loud ones (asymmetricEMA: fast acceptance of
# quieter readings, very slow drift upward), so a floor learned in a
# quiet room survives someone walking in. Loopback mode never uses
# this (paused streams are truly digital zero).
MIC_FLOOR_WINDOW = 187          # blocks (~2 s) rolling floor window
MIC_FLOOR_OVER = 4.0            # rms > floor*this = "real signal"
MIC_FLOOR_MIN_RATIO = 2.0       # open-gate ratio: floor*this = "signal"
MIC_FLOOR_HOLD_RATIO = 1.4      # hysteresis: while in-signal, the gate
                                # DROPS to floor*this so sounds don't
                                # flicker out mid-syllable
MIC_GAIN_EFFECTIVE_MAX = 80.0   # mic mode AGC ceiling (loopback: 40) —
                                # room sources are much quieter than a
                                # mastered stream, so AGC pushes harder
MIC_GAIN_START = 10.0           # initial per-group gain in mic mode so
                                # the first seconds aren't near-silent
                                # while AGC climbs from unity
MIC_SILENCE_HOLD = 10           # consecutive gated blocks before the
                                # full silence treatment kicks in (~0.1 s)
                                # so one dipped block can't yank bars

# ---- anti-peg (loud-source dynamics preservation) ----
# tanh pegs at 1.0 once rel * REL_SCALAR * g_eff > ~2.5. On a loud
# dynamic source, rel runs 5-20, so EVERY band rides the flat top and
# dynamics vanish ("all bars at 100%"). Fix: normalize the tanh drive
# by the RECENT typical rel level (per-pipeline EMA of the cross-band
# median). High rel => divisor rises => only the VARIATION above the
# recent norm drives the bars — intensity discarded, dynamics kept.
# The exponent softens the effect (1.0 = full normalization).
REL_PEG_MEDIAN_ALPHA = 0.02     # EMA speed of the rel level tracker
REL_PEG_EXP = 0.5               # (retired: was divisor exponent)

# ---- per-band own-history normalization (option B, 2026-12-11) ----
# Each band is divided by its OWN recent typical rel level, then the
# ratio is re-centered: ratio 1.0 (typical) maps to REL_OWN_BIAS on
# the bar, and relative variation is amplified by REL_OWN_SLOPE
# before the tanh soft clip. Loud mastered music can no longer peg
# all bars — intensity is discarded, dynamics kept.
REL_OWN_SLOPE = 2.6             # bar swing per unit of relative change
                                # (raised from 2.2 after listen test:
                                # "a liiitle more dynamism")
REL_OWN_BIAS = 0.62             # bar height for "at its own average"

# ---- all-bands-peaked pull-down ----
# If ALL 5 groups are pegged at once (the solid peaked-out wall
# state), the drive is pulled down ACTIVELY until variation returns:
# each all-pegged block raises peg_pull (PEG_PULL_RISE, capped at
# PEG_PULL_MAX); the moment any band shows variation it relaxes fast
# (PEG_PULL_FALL). All-pegged is treated as a bug state.
PEG_PEG_THRESHOLD = 0.96        # adj above this = pegged
PEG_PULL_RISE = 0.05            # divisor growth per all-pegged block
PEG_PULL_MAX = 2.5              # deepest pull — kept shallow: deep
                                # pulls crushed steady-loud listening
                                # to near-zero between peaks
PEG_PULL_FALL = 0.35            # relax speed once variation shows
PEG_PULL_MIN = 1.0              # neutral

# ---- loudness-tier response mapping (wired 2026-12-07) ----
# User spec: at steady listening volume the baseline should stay HIGH
# and peaks show variation across the UPPER ~70% of the bar range —
# not the full 0..1 swing. The source's slow loudness envelope picks
# the tier: quiet sources use the full range (silence still means
# silence), loud sources are mapped into RESP_TIER_BASE..1.0 so the
# meter idles high and dynamics paint on top of it.
RESP_TIER_BASE = 0.30           # loud-source bar floor (upper 70% band)
RESP_TIER_SPAN = 0.70           # variation span above that floor
# ---- FIXED ABSOLUTE DB WINDOW (2026-12-18, dan) ----
# The loudness tier is the RAW input dBFS mapped linearly from
# EQ_DB_MIN (t=0, silence) to EQ_DB_MAX (t=1, full bars). No floor
# learning, no relative tricks: the same acoustic level always reads
# the same, silence sits at the bottom, loud music drives the tier.
EQ_DB_MIN = -28.5               # dBFS mapping to t=0 (silence)
EQ_DB_MAX = -4.0                # dBFS mapping to t=1 (full bars)
# CALIBRATED TO MEASURED ROOM (2026-12-18, dan): quiet room reads
# input -19.0 dBFS (steady fan, crest ~5.6 dB), medium-loud heavy
# metal reads -23.3 avg with -8.8 peaks (crest 14.5 dB). The window
# puts the room's steady level just above t=0; the variation boost
# (below) supplies the separation the absolute level cannot.
# VARIATION BOOST (2026-12-18, dan): a steady source (fan, hum) can
# read as loud as music on average but has ~no temporal variation,
# while real audio swings. move_env tracks short-term rms deviation
# (in dB); the tier gets boosted by that deviation scaled by
# EQ_MOVE_SPAN, so steady noise never lifts the bars but dynamic
# music does. Detected live: silent room -19 dB avg/peak -13 (5.6 dB
# crest), heavy metal -23 dB avg/peak -8.8 (14.5 dB crest).
EQ_MOVE_SPAN = 4.1              # dB of deviation that adds a full tier
EQ_MOVE_MAX = 0.8               # cap on the boost itself
RESP_ENV_FALL_ALPHA = 0.20      # envelope FALL speed (~0.4 s to shed
                                # 20 dB); rise stays at ALPHA (1 s) —
                                # loudness stops abruptly, arrives slow
RESP_ENV_PROG_ALPHA = 0.01      # program-loudness envelope (~12 s
                                # symmetric): drives the TIER, so a
                                # quiet verse keeps proportional but
                                # alive bars; only true silence (the
                                # fast envelope hitting the floor)
                                # slams the tier down
EQ_SILENCE_SLAM = 0.12          # per-block tier decay when the fast
                                # envelope's tier is below the program
                                # tier (~0.3 s to shed a full tier)
EQ_MOVE_EMA = 0.04              # boost accumulation speed (~0.7 s to
                                # build; a 1-block spike adds only
                                # ~4% of its instantaneous value)
# ---- MIC SPECTRAL CLEANUP (2026-12-19, dan) ----
# A laptop mic in a quiet room hears fan rumble and mains hum — energy
# the AGC then amplifies into fake "music" bars and false boosts.
# Applied to the mic spectrum BEFORE the band split; loopback (digital
# source, real bass content) is skipped entirely.
MIC_HP_HZ = 90.0                # zero bins below this (fan rumble,
                                # handling thumps; spares the 60 Hz
                                # notch work; voice fundamentals at
                                # ~85 Hz+ mostly survive)
MIC_NOTCH_HZ = (60.0, 120.0, 180.0, 240.0)   # mains fundamental +
                                # harmonics (120/180/240 land in the
                                # LOW/LOW-MID groups)
MIC_NOTCH_WIDTH_HZ = 4.0        # +- half-width zeroed per notch
# BAR SHAPE (dan): bar = tier * (EQ_BAR_BASE + EQ_BAR_SPAN * dyn).
# Baseline carries absolute loudness; the dynamics span grows with
# the tier so loud content occupies a WIDER expressive range while
# quiet content stays compressed near the bottom (not zero-glued).
EQ_BAR_BASE = 0.48              # baseline at full tier
EQ_BAR_SPAN = 0.72              # dynamics width at full tier


class _NoiseFloor:
    """Rolling ambient-floor estimator for microphone input."""

    def __init__(self):
        self.hist = collections.deque(maxlen=MIC_FLOOR_WINDOW)
        self.floor = None        # None until enough quiet samples
        self.hold = 0            # consecutive in-signal blocks

    def _percentile(self, q):
        if len(self.hist) < 20:
            return None
        a = np.asarray(self.hist, dtype=np.float64)
        return float(np.percentile(a, q))

    def step(self, rms):
        """Feed one block's RMS. Returns the effective silence gate
        for this block. Learning is self-regulating: only blocks
        BELOW the current signal threshold enter the history, so
        speech/music never drags the floor estimate up."""
        sig = (self.floor * MIC_FLOOR_OVER) if self.floor is not None \
            else None
        if sig is None or rms < sig:
            self.hist.append(rms)
        est = self._percentile(20)     # 20th pct: representative floor
        if est is not None:
            if self.floor is None:
                self.floor = est
            elif est < self.floor:
                # environment got quieter: follow quickly
                self.floor += (est - self.floor) * 0.30
            else:
                # louder ambient (fan spun up): drift up very slowly
                self.floor += (est - self.floor) * 0.005
        if self.floor is None:
            return SILENCE_RMS         # not learned yet: legacy gate
        # HYSTERESIS: opening the gate needs floor*MIC_FLOOR_MIN_RATIO,
        # but once open it STAYS open until the signal falls below
        # floor*MIC_FLOOR_HOLD_RATIO — mid-syllable dips must not
        # trigger the silence treatment (the "barely registers" bug).
        open_gate = max(self.floor * MIC_FLOOR_MIN_RATIO,
                        SILENCE_RMS * 0.5)
        hold_gate = max(self.floor * MIC_FLOOR_HOLD_RATIO,
                        SILENCE_RMS * 0.5)
        if rms >= open_gate:
            self.hold = min(self.hold + 1, 10 ** 6)
        elif rms < hold_gate:
            self.hold = 0
        # else: between thresholds — keep current state
        return hold_gate if self.hold > 0 else open_gate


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


class _PermissionDenied(RuntimeError):
    """Raised by a capture stage when the OS denies the required
    permission (macOS Screen Recording / Microphone). The source
    ladder treats this as a definite 'this stage is unavailable'
    rather than a transient device failure."""


def _mac_mic_capture_frames(helper_path, sample_rate):
    """Run the bundled helper in --mic mode (AVFoundation capture) and
    yield mono float32 blocks of shape (BLOCK,) — the same contract as
    the soundcard mic path and _mac_capture_frames' mono payload.
    Exit-code semantics (shared helper contract): 0 = deliberate quit
    (SIGTERM/SIGINT), 2 = Microphone permission not granted, 4 = setup
    failure (respawn). Permission denials raise _PermissionDenied so
    the source ladder / input mode can present the right guidance."""
    argv = [helper_path, "--mic", "--rate", str(sample_rate)]
    while True:
        proc = None
        try:
            proc = subprocess.Popen(
                argv,
                stdout=subprocess.PIPE,
                stderr=None,      # inherit: helper diagnostics reach console
                bufsize=0)
            print("AUDIO-MACOS: mic helper started (pid %d, %d Hz)."
                  % (proc.pid, sample_rate), flush=True)
            carry = b""
            bytes_per_frame = 2        # int16 x 1ch (helper outputs mono)
            need = BLOCK * bytes_per_frame
            while True:
                chunk = proc.stdout.read(need - len(carry))
                if not chunk:
                    rc = proc.wait()
                    if rc == 2:
                        print("AUDIO-MACOS: Microphone permission not "
                              "granted — approve dazzle under System "
                              "Settings > Privacy & Security > "
                              "Microphone, then restart dazzle.",
                              flush=True)
                        raise _PermissionDenied("Microphone not granted")
                    if rc == 3:
                        raise RuntimeError("macOS helper: version too old")
                    print("AUDIO-MACOS: mic helper exited (rc=%s) — "
                          "respawning in 2s." % rc, flush=True)
                    time.sleep(2.0)
                    break
                carry += chunk
                while len(carry) >= need:
                    raw = carry[:need]
                    carry = carry[need:]
                    mono = np.frombuffer(raw, dtype="<i2") \
                        .astype(np.float32) / 32768.0
                    yield mono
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
        except _PermissionDenied:
            if proc is not None:
                try:
                    proc.terminate()
                except Exception:
                    pass
            raise
        except Exception:
            if proc is not None:
                try:
                    proc.terminate()
                except Exception:
                    pass
            time.sleep(MIC_RETRY_DELAY)


def _mac_capture_frames(helper_path, sample_rate, device_substr,
                        _fallback_on_permission=False):
    """Run the bundled ScreenCaptureKit helper and yield mono float32
    blocks of shape (BLOCK,) at sample_rate Hz — the same contract as
    audio_linux.capture_frames. Re-spawns the helper if it exits;
    waits quietly when the exit code says permission is not granted,
    so nothing is captured until the user approves Screen Recording
    (then restarts dazzle) — UNLESS _fallback_on_permission is set
    (auto-mode ladder): in that case a denial raises _PermissionDenied
    immediately so the mic stage can take over. RuntimeError exits
    bubble up so audio.py's worker-restart path handles them."""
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
                        # AUTO mode: don't sit in the 10-minute
                        # re-probe loop — surface permission denial
                        # so the caller's ladder can fall back to
                        # the microphone now. Output/input-only
                        # modes keep the old patient wait.
                        if _fallback_on_permission:
                            raise _PermissionDenied(
                                "Screen Recording not granted")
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
    gated_run = 0              # consecutive gated blocks (hold)
    last_warn_time = 0.0       # last warning emit time (cooldown)
    dbg_last = 0.0

    # ---- appended stereo/spectral state (parallel to mono) ----
    bal_smooth = 0.0
    prev_mag = None
    l_rms = r_rms = corr = side_rms = 0.0
    centroid = flux = 0.0
    adaptive = _AdaptiveNorm()  # adaptive responsiveness supervisor
    floor = _NoiseFloor()       # mic ambient-floor learner (mic mode)
    rel_own = np.ones(N_GROUPS, dtype=np.float64)
    # per-band own-history normalizer (option B): EMA of each band's
    # rel; replaces the single cross-band rel_med tracker
    peg_pull = PEG_PULL_MIN     # all-bands-peaked pull divisor
    loud_env = 0.0              # fast loudness envelope (silence detect)
    prog_env = 0.0              # program-loudness envelope (tier input)
    move_env = 0.0              # sustained positive deviation (boost)

    def _stage_linux(device_substr, feed):
        """Linux backend: subprocess monitor capture. Returns False on
        unrecoverable failure so the auto ladder can try the mic."""
        from .audio_linux import capture_frames
        try:
            print("Audio: Linux loopback capture started "
                  "(worker process).", flush=True)
            for data in capture_frames(device_substr):
                # generator already yields mono float32 blocks
                feed(data)
        except (KeyboardInterrupt, SystemExit, GeneratorExit):
            raise
        except Exception as exc:
            print("AUDIO CAPTURE FAILED: %r" % exc, flush=True)
            if DEBUG_AUDIO_WORKER:
                traceback.print_exc()
        return False

    def _stage_mac_output(helper, worker_settings, device_substr, feed,
                          allow_perm_fallback=False):
        """macOS backend: ScreenCaptureKit helper via subprocess.
        With allow_perm_fallback (auto mode), Screen Recording denial
        raises _PermissionDenied so the ladder can try the mic."""
        sample_rate = _mac_sample_rate(worker_settings)
        try:
            print("Audio: macOS ScreenCaptureKit capture "
                  "started (worker process).", flush=True)
            for data in _mac_capture_frames(
                    helper, sample_rate, device_substr,
                    _fallback_on_permission=allow_perm_fallback):
                mono, st_frames = data \
                    if isinstance(data, tuple) else (data, None)
                feed(mono, st_frames)
        except (KeyboardInterrupt, SystemExit, GeneratorExit):
            raise
        except Exception as exc:
            print("AUDIO CAPTURE FAILED: %r" % exc, flush=True)
            if DEBUG_AUDIO_WORKER:
                traceback.print_exc()
        return False

    def _stage_windows_loopback(device_substr, feed):
        """Windows backend: soundcard loopback with the existing
        device-retry loop (survives endpoint loss indefinitely)."""
        with shared.get_lock():
            shared[SOURCE_SLOT] = 0.0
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

            except (KeyboardInterrupt, SystemExit, GeneratorExit):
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

    try:
        # ---- per-block pipeline (shared by every backend) ----
        def feed(mono, st_frames=None):
            """Extend the ring with one mono block, run the FFT +
            AGC + beat analysis, and publish to shared memory.
            `mono` is float32 of shape (BLOCK,). `st_frames` is an
            optional (BLOCK, ch) stereo payload for the appended
            metrics — legacy callers pass nothing."""
            nonlocal ring, groups, beat, bass_hist, gain, grp_avg
            nonlocal silent_since, silent_reported, silent_loud_run
            nonlocal gated_run
            nonlocal last_warn_time, dbg_last
            nonlocal bal_smooth, prev_mag
            nonlocal l_rms, r_rms, corr, side_rms, centroid, flux
            nonlocal adaptive, floor, rel_own, peg_pull
            nonlocal loud_env, prog_env, move_env

            ring.extend(mono)

            buf = np.asarray(ring, dtype=np.float32)
            if len(buf) < FFT_SIZE:
                return
            chunk = buf[-FFT_SIZE:]
            rms = float(np.sqrt((chunk ** 2).mean()))

            # adaptive gate (mic mode learns the room's ambient floor;
            # loopback keeps the fixed SILENCE_RMS constant)
            gate = floor.step(rms) if worker_on_mic else SILENCE_RMS
            if worker_on_mic:
                # user bias (audio_tuning.json): shift the learned gate
                gate *= bias_mult
            with shared.get_lock():
                shared[METER_GATE_SLOT] = gate
                shared[METER_FLOOR_SLOT] = (float(floor.floor)
                                            if floor.floor is not None
                                            else 0.0)
                shared[METER_GAIN_SLOT] = float(np.median(np.minimum(
                    gain, MIC_GAIN_EFFECTIVE_MAX if worker_on_mic
                    else GAIN_EFFECTIVE_MAX)))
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
                    if worker_on_mic:
                        print("--- Audio: no signal on "
                              "microphone (mic silence is normal "
                              "— mute or speak to test).",
                              flush=True)
                    else:
                        print("--- Audio: no signal on "
                              "loopback source. Set "
                              "\"audio_device\" in "
                              "settings.json if music plays "
                              "elsewhere.", flush=True)
                gated_run += 1
                if gated_run >= MIC_SILENCE_HOLD:
                    # sustained quiet: full silence treatment
                    groups *= SILENCE_DECAY
                    beat *= BEAT_DECAY
                # brief dips: hold the bars (hysteresis carries sound)
                silent_loud_run = 0
            else:
                gated_run = 0
                silent_loud_run += 1
                if silent_loud_run >= SILENCE_CLEAR_BLOCKS:
                    silent_since = None
                    silent_reported = False
                windowed = chunk * np.hanning(FFT_SIZE) \
                    .astype(np.float32)
                spec = np.abs(np.fft.rfft(windowed))
                freqs = np.fft.rfftfreq(FFT_SIZE,
                                        1.0 / SAMPLE_RATE)
                if worker_on_mic:
                    # mic spectral cleanup (see thread-mode note)
                    spec = spec.copy()
                    spec[freqs < MIC_HP_HZ] = 0.0
                    for nh in MIC_NOTCH_HZ:
                        spec[np.abs(freqs - nh)
                             <= MIC_NOTCH_WIDTH_HZ] = 0.0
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
                    g_eff_arr = np.minimum(
                        gain,
                        MIC_GAIN_EFFECTIVE_MAX if worker_on_mic
                        else GAIN_EFFECTIVE_MAX)
                    # cap the EFFECTIVE gain fed to tanh: the
                    # AGC itself may climb to GAIN_MAX chasing
                    # an unreachable target on very quiet
                    # sources, but tanh needs the multiplier
                    # bounded or every fluctuation snaps to 1.0
                    # (the "builds up then pegs out" failure).
                    # adaptive supervisor: (scale, avg_alpha) per
                    # environment — wide headroom when dynamic,
                    # slow re-amplification + baseline re-centering
                    # when stale-regular.
                    a_scale, a_alpha = adaptive.step(
                        raw, float(np.median(g_eff_arr)))
                    for gj in range(N_GROUPS):
                        lvj = float(raw[gj]) + 1e-6
                        grp_avg[gj] += (lvj - grp_avg[gj]) \
                            * a_alpha
                        grp_avg[gj] = max(grp_avg[gj],
                                          AVG_FLOOR)
                    rel = raw / grp_avg
                    # PER-BAND OWN-HISTORY NORMALIZATION (option B, see
                    # thread-mode note in _feed): re-centered per-band
                    # drive — ratio 1.0 at REL_OWN_BIAS, variation
                    # scaled by REL_OWN_SLOPE (see thread-mode note
                    # for the first-cut bug this supersedes).
                    rel_own += (rel - rel_own) * REL_PEG_MEDIAN_ALPHA
                    ratio = rel / np.maximum(rel_own,
                                             AVG_FLOOR * 10.0)
                    adj = np.tanh((ratio - 1.0) * REL_OWN_SLOPE
                                  + REL_OWN_BIAS)
                    adj = np.clip(adj, 0.0, 1.0)
                    # ALL-BANDS-PEGGED pull-down (see thread-mode note)
                    if bool(np.all(adj >= PEG_PEG_THRESHOLD)):
                        peg_pull = min(peg_pull + PEG_PULL_RISE,
                                       PEG_PULL_MAX)
                    else:
                        peg_pull += (PEG_PULL_MIN - peg_pull) \
                            * PEG_PULL_FALL
                        if peg_pull < 1.01:
                            peg_pull = PEG_PULL_MIN
                    if peg_pull > 1.0:
                        adj = adj / peg_pull \
                            * (peg_pull ** 0.5)
                    # LOUDNESS TIER — DUAL ENVELOPE (see thread-mode
                    # note): prog_env drives the tier (song loudness),
                    # loud_env stays fast for the true-silence slam.
                    env_a = RESP_ENVELOPE_ALPHA if rms >= loud_env \
                        else RESP_ENV_FALL_ALPHA
                    loud_env += (rms - loud_env) * env_a
                    prog_env += (rms - prog_env) \
                        * RESP_ENV_PROG_ALPHA
                    db_prog = 20.0 * math.log10(max(prog_env, 1e-7))
                    tier = min(max((db_prog - EQ_DB_MIN)
                                   / (EQ_DB_MAX - EQ_DB_MIN),
                                   0.0), 1.0)
                    db_fast = 20.0 * math.log10(max(loud_env, 1e-7))
                    t_fast = min(max((db_fast - EQ_DB_MIN)
                                     / (EQ_DB_MAX - EQ_DB_MIN),
                                     0.0), 1.0)
                    if t_fast < tier:
                        tier += (t_fast - tier) * EQ_SILENCE_SLAM
                    db_dev = 20.0 * math.log10(
                        max(rms, 1e-7) / max(loud_env, 1e-7))
                    # VARIATION BOOST, SUSTAINED (see thread-mode note)
                    pos_dev = max(db_dev, 0.0)
                    move_env += (pos_dev - move_env) * EQ_MOVE_EMA
                    move_boost = min(move_env
                                     / max(EQ_MOVE_SPAN, 1e-9),
                                     EQ_MOVE_MAX)
                    tier = min(tier + move_boost, 1.0)
                    # ABSOLUTE LEVEL SHAPES THE BARS (dan, see
                    # thread-mode note): baseline + proportional span
                    adj = tier * (EQ_BAR_BASE + EQ_BAR_SPAN * adj)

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
        # active capture source for warning wording (flipped when
        # the ladder lands on the mic stage)
        worker_on_mic = False

        use_linux = False
        try:
            from .audio_linux import is_linux
            use_linux = is_linux()
        except Exception:
            use_linux = False

        mode = _normalize_source(worker_settings.get("audio_source"))

        # source ladder for this worker: "auto" tries output first,
        # then mic; "output"/"input" are single-stage
        stages = []
        if mode in ("auto", "output"):
            stages.append("output")
        if mode in ("auto", "input"):
            stages.append("mic")

        while stages:
            stage = stages.pop(0)
            ran = False
            if stage == "output":
                if use_linux:
                    ran = _stage_linux(device_substr, feed)
                elif _macos_ok():
                    helper = _find_mac_helper()
                    if helper is None:
                        print("AUDIO-MACOS: bundled helper not found "
                              "(native/bin/%s) — no system-audio "
                              "capture." % MAC_HELPER_NAME, flush=True)
                        if mode == "auto":
                            continue          # try the mic stage
                        break                 # output-only: give up
                    try:
                        ran = _stage_mac_output(
                            helper, worker_settings, device_substr,
                            feed, allow_perm_fallback=(mode == "auto"))
                    except _PermissionDenied:
                        if mode == "auto":
                            print("AUDIO-MACOS: Screen Recording "
                                  "denied — falling back to "
                                  "microphone.", flush=True)
                            continue
                        raise
                else:
                    ran = _stage_windows_loopback(device_substr, feed)
            else:                               # mic stage
                worker_on_mic = True
                # warm-start AGC (see thread-mode mic stage note)
                gain[:] = MIC_GAIN_START
                with shared.get_lock():
                    shared[SOURCE_SLOT] = 1.0
                try:
                    for mono in _mic_capture_frames():
                        feed(mono)
                except _PermissionDenied:
                    print("AUDIO: Microphone permission denied — "
                          "approve the LAUNCHING app (Terminal/"
                          "iTerm, etc.) under System Settings > "
                          "Privacy & Security > Microphone, then "
                          "restart dazzle.", flush=True)
                    if mode == "input":
                        print("AUDIO: input mode requested but the "
                              "microphone is unavailable — serving "
                              "silence.", flush=True)
                    else:
                        print("AUDIO: microphone also unavailable — "
                              "serving flat zeros (no capture source "
                              "works).", flush=True)
                    break
                except RuntimeError as exc:
                    print("AUDIO MIC: %s" % exc, flush=True)
                    if mode == "input":
                        # honor the manual choice; never flip
                        print("AUDIO: input mode requested but the "
                              "microphone is unavailable — serving "
                              "silence. Switch Source to 'auto "
                              "(output)' in Settings to restore "
                              "audio.", flush=True)
                    else:
                        print("AUDIO: microphone also unavailable — "
                              "serving flat zeros (no capture source "
                              "works).", flush=True)
                    break
                # _mic_capture_frames only exits via RuntimeError or
                # GeneratorExit; reaching here means teardown
                break
            if mode == "auto" and not ran:
                continue          # output stage failed: try the mic
            if not stages:
                break
        return        # worker exits; main process restarts it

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
    # DEFERRED_S: welcome-gate parking delay. The first-launch welcome
    # modal constructs AudioTap with start_delay=DEFERRED_S; the
    # capture pipeline (helper spawn, TCC prompt, mic access) waits
    # until welcome.start_now() releases it. Also the sentinel the
    # __init__ branches on to recognize a parked tap.
    DEFERRED_S = 86400.0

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
        self._timer = None          # pending start-delay timer handle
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
        if self._start_delay >= AudioTap.DEFERRED_S:
            # WELCOME GATE (2026-12): the first-launch welcome modal
            # parks capture entirely — no helper spawn, no TCC prompt,
            # no mic access — until the user acks the screen. The
            # timer is parked at DEFERRED_S; start_now() releases it.
            self._last_spawn = time.monotonic()   # stall-guard baseline
            self._timer = threading.Timer(AudioTap.DEFERRED_S,
                                          self._spawn_worker)
            self._timer.daemon = True
            self._timer.start()
            print("Audio: capture deferred — waiting for the "
                  "first-launch welcome acknowledgment.", flush=True)
        elif self._start_delay > 0:
            self._last_spawn = time.monotonic()   # stall-guard baseline
            self._timer = threading.Timer(self._start_delay,
                                          self._spawn_worker)
            self._timer.daemon = True
            self._timer.start()
            print("Audio: capture pipeline starts in %.1fs "
                  "(lets the window appear before the permission "
                  "prompt)." % self._start_delay, flush=True)
        else:
            self._timer = None
            self._spawn_worker()        # good citizenship: reap orphans left by dead previous sessions
        # (skipped while a scan is running; harmless otherwise)
        reap_orphan_workers()
        # startup visibility: make it obvious WHEN system audio is not
        # going to work, instead of the user discovering flat visuals.
        # Source-aware: in input mode the mic is the headline; in
        # auto mode a missing helper is informational (the mic ladder
        # covers it) rather than a defect.
        src_mode = _normalize_source(self.settings.get("audio_source"))
        if sys.platform.startswith("darwin") and _macos_ok():
            # PROACTIVE PERMISSION REQUEST: ask for Microphone access
            # at STARTUP, regardless of the current source mode, so
            # the one-time TCC prompt happens where the user expects
            # it (first launch, right after the welcome) instead of
            # silently never appearing until they try input mode.
            # Screen Recording has no equivalent ask-at-launch API
            # (ScreenCaptureKit prompts on first capture only), but
            # Microphone does — use it.
            #
            # Threading: requestAccess + run-loop pumping MUST be on
            # the MAIN thread for TCC's dialog to draw app-modally
            # (a background thread gets instant-false on some macOS
            # versions). This therefore runs INLINE, before capture
            # starts, but ONLY on first install (the stamp file gates
            # it): every subsequent launch skips instantly. The
            # block-at-worst-case-5-minutes only ever happens on the
            # first launch, while the user sits at the welcome flow.
            try:
                from .constants import DATA_DIR as _dd
                if not os.path.exists(
                        os.path.join(_dd, ".mic_probe_done")):
                    _mac_mic_probe(None)
            except Exception:
                pass
            if src_mode == "input":
                print("AUDIO SOURCE: input — microphone capture "
                      "only (approves via the launching app under "
                      "System Settings > Privacy & Security > "
                      "Microphone).", flush=True)
            elif _find_mac_helper() is None:
                print("=" * 62, flush=True)
                if src_mode == "output":
                    print("SYSTEM AUDIO: OFF — no capture source.",
                          flush=True)
                else:
                    print("SYSTEM AUDIO: helper missing — auto mode "
                          "will use the microphone instead.",
                          flush=True)
                print("The macOS audio helper (dazzle_audio) was not found.",
                      flush=True)
                print("Build it with:  ./install.sh   (or, for a rebuild,",
                      flush=True)
                print("./dev/refresh-mac-audio.sh). If a build failed, see",
                      flush=True)
                print("dazzle/native/bin/build.log for the compiler errors.",
                      flush=True)
                print("=" * 62, flush=True)
            else:
                print("SYSTEM AUDIO: helper found — macOS system-audio "
                      "capture available (needs Screen Recording "
                      "permission). NOTE: the permission is "
                      "attributed to the app that LAUNCHED dazzle "
                      "(Terminal/iTerm, etc.) — enable that app, "
                      "not 'dazzle', under System Settings > Privacy "
                      "& Security > Screen Recording.", flush=True)

    def start_now(self):
        """Release the welcome gate: cancel the parked DEFERRED_S
        timer and spawn the capture pipeline immediately. Safe to call
        regardless of state (no timer, already spawned)."""
        t = self._timer
        self._timer = None
        if t is not None:
            try:
                t.cancel()
            except Exception:
                pass
        if getattr(self, "_audio_suppressed", False):
            return                      # DAZZLE_NO_AUDIO smoke tests
        # Spawn only if nothing is live yet (poll() watchdog would
        # otherwise have re-spawned anyway, but be explicit here).
        if self._thread_mode:
            if self._thread is None or not self._thread.is_alive():
                self._spawn_worker()
        else:
            if self.proc is None or self.proc.poll() is not None:
                self._spawn_worker()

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
            # CoreAudio teardown race mitigation: the HAL realtime
            # thread may still be inside soundcard's converter
            # callback against a half-disposed _Resampler ("no
            # attribute 'todo'" spam). Detach our references so the
            # interpreter never tries to finalize the recorder during
            # shutdown; the hard exit in app.run() ends the process
            # before anything can wedge.
            self.shared = None
            reap_orphan_workers(timeout=3.0)
            return
        p = self.proc
        self.proc = None
        _kill_process(p)
        # own_pid: we ARE shutting down — any fork-child still pointing
        # at us is an orphan-in-waiting. _kill_process handles the
        # healthy case; this backstop catches a worker that ignored
        # terminate() (device mid-reconnect, kernel call) so it can
        # never outlive the session. Belt and braces vs the plain
        # reaper, whose parent-alive rule would skip it.
        reap_orphan_workers(timeout=3.0, own_pid=os.getpid())

    @staticmethod
    def _zero_data():
        return {"groups": np.zeros(N_GROUPS, dtype=np.float32),
                "rms": 0.0, "beat": 0.0, "source": "output",
                "l_rms": 0.0, "r_rms": 0.0, "balance": 0.0,
                "corr": 0.0, "side": 0.0,
                "centroid": 0.0, "flux": 0.0,
                "gate_rms": 0.0, "agc_gain": 0.0, "floor_rms": 0.0}

    def poll(self):
        if getattr(self, "_audio_suppressed", False):
            return self._zero_data()
        if self.shared is None:
            return self._zero_data()
        with self.shared.get_lock():
            vals = list(self.shared)
        seq = vals[7]
        if len(vals) > SOURCE_SLOT:
            # slot SOURCE_SLOT: 0 = system output, 1 = microphone
            source_is_mic = vals[SOURCE_SLOT] >= 0.5
        else:
            source_is_mic = False
        source = "mic" if source_is_mic else "output"
        # meter slots (16-18): gate / AGC gain / learned noise floor.
        # Raw RMS is already slot 5; overlays convert to dBFS.
        gate_rms = vals[METER_GATE_SLOT] if len(vals) > METER_GATE_SLOT \
            else 0.0
        agc_gain = vals[METER_GAIN_SLOT] if len(vals) > METER_GAIN_SLOT \
            else 0.0
        floor_rms = vals[METER_FLOOR_SLOT] \
            if len(vals) > METER_FLOOR_SLOT else 0.0
        if seq != self._seq:
            self._seq = seq
            self._last_update = time.monotonic()
            self._last_rms = vals[5]
            self._stall_reported = False
            self._ever_got_data = True
            # appended keys — additive, legacy consumers ignore them
            return {"groups": np.array(vals[0:5], dtype=np.float32),
                    "rms": vals[5], "beat": vals[6],
                    "source": source,
                    "l_rms": vals[8] if len(vals) > 8 else 0.0,
                    "r_rms": vals[9] if len(vals) > 9 else 0.0,
                    "balance": vals[10] if len(vals) > 10 else 0.0,
                    "corr": vals[11] if len(vals) > 11 else 0.0,
                    "side": vals[12] if len(vals) > 12 else 0.0,
                    "centroid": vals[13] if len(vals) > 13 else 0.0,
                    "flux": vals[14] if len(vals) > 14 else 0.0,
                    "bpm": vals[TEMPO_SLOT] if len(vals) > TEMPO_SLOT
                           else 0.0,
                    "gate_rms": gate_rms,
                    "agc_gain": agc_gain,
                    "floor_rms": floor_rms}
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
        # SOURCE-AWARE: in input (microphone) mode the media-playing
        # heuristic says nothing about mic health — intentional silence
        # (no one speaking) must never clear anything.
        if _normalize_source(
                self.settings.get("audio_source")) == "input":
            self._stale_since = None
            return False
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