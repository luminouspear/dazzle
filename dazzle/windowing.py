# dazzle/windowing.py
# Window creation, geometry, monitors, feedback FBO factory, and
# settings persistence — everything about the OS surface and its
# remembered state. app.py orchestrates; this module implements.
#
# MULTI-MONITOR POLICY (v6, win32-native):
#   * On Windows ALL monitor geometry comes from win32
#     (EnumDisplayMonitors / MonitorFromWindow) in PHYSICAL pixels.
#     pyglet screen coordinates are DPI-virtualized and unreliable
#     under mixed-DPI — they are never used for placement decisions.
#   * The remembered monitor is resolved by saved win32 device name
#     (or geometry signature), the window is created HIDDEN on the
#     primary, and the jump to the remembered monitor is DEFERRED to
#     a scheduler tick after the event loop is live — a SetWindowPos
#     inside the draw dispatch deadlocks the message pump (white
#     frozen window), a scheduled one is safe.
#   * Fallback chain: saved monitor -> monitor containing the saved
#     position -> primary. A disconnected monitor falls back cleanly.
#   * Fullscreen is implemented MANUALLY (style flip to WS_POPUP +
#     MoveWindow over the monitor rect). pyglet's own set_fullscreen
#     resizes its GL buffer on ITS guessed screen and ignores
#     subsequent WM_SIZE reallocation while its _fullscreen flag is
#     set, clipping the drawable to a corner rectangle.
#   * Fullscreen toggles save/restore the windowed geometry; exit
#     re-clamps into the remembered monitor.
#   * Mirror windows are GL-free: plain win32 popups painted with
#     SetDIBitsToDevice from ONE tex.read() per frame (shared by all
#     mirrors, full master frame rate) — pyglet cannot share a GL
#     context across canvases.
#   * The current monitor is tracked by MonitorFromWindow; moves are
#     debounced and flushed by reconcile_window. The EXIT persist
#     trusts the tracked geometry because the pyglet window may
#     already be torn down by then.

import json
import os
import sys
import subprocess
import time

import argparse
import moderngl
import pyglet
import pyglet.gl

from .constants import SETTINGS_PATH

APP_TITLE = "dazzle"
ICON_PATH = os.path.join(os.path.dirname(__file__), "assets", "dazzle_icon.png")
SPLASH_PATH = os.path.join(os.path.dirname(__file__), "assets", "dazzle_logo_splash.png")

DEFAULT_WINDOW_SIZE = (1400, 860)
DEFAULT_WINDOW_POS = (100, 100)

# launch-safety margins: how much of the window must remain visible
TITLE_STRIP = 40          # pixels of title bar that must stay on screen
SCREEN_EDGE_PAD = 10      # keep the window edge this far inside a screen

# debounced persistence
PERSIST_DELAY = 0.30      # seconds after the last move/resize before
                          # the settings write fires

IS_WIN = sys.platform.startswith("win")

_MIRROR_CLASS_NAME = "dazzleMirrorWnd"
_MIRROR_CLASS_ATOM = None
_SW_SHOWNOACTIVATE = 8   # module level, near the other constants

_SPLASH_HWND = None
_SPLASH_STATE = None
_SPLASH_SHOWN_AT = 0.0
_SPLASH_MIN_SECS = 2.5    # minimum time on screen, even if the app
                          # is ready sooner (launch otherwise happens
_SPLASH_MAX_SECS = 6.0    # HARD self-dismiss cap (dan, 2026-12-16):
                          # the splash must never outlive its purpose
                          # even if the render loop stalls/dismissal
                          # never fires (watchdog, display role, etc.)
_SPLASH_H = 240            # splash logo height (px); width follows aspect
# (dan, 2026-12-16) splash decoding is now stdlib-only (_load_png_rgba
# below): exact RGBA, top-down rows, no per-machine guess flags needed.
# The old pyglet decode could hand back wrong byte order / broken
# alpha, which rendered as a BLACK background behind the logo.
if IS_WIN:
    import ctypes
    from ctypes import wintypes
    class BLENDFUNCTION(ctypes.Structure):
        _fields_ = [("BlendOp", wintypes.BYTE),
                    ("BlendFlags", wintypes.BYTE),
                    ("SourceConstantAlpha", wintypes.BYTE),
                    ("AlphaFormat", wintypes.BYTE)]

    class MONITORINFOEXW(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.DWORD),
            ("rcMonitor", wintypes.RECT),
            ("rcWork", wintypes.RECT),
            ("dwFlags", wintypes.DWORD),
            ("szDevice", wintypes.WCHAR * 32),
        ]

    GWL_STYLE = -16
    WS_POPUP = 0x80000000
    WS_VISIBLE = 0x10000000
    SWP_NOSIZE = 0x0001
    SWP_NOMOVE = 0x0002
    SWP_NOZORDER = 0x0004
    SWP_FRAMECHANGED = 0x0020
    SWP_NOACTIVATE = 0x0010
    SWP_SHOWWINDOW = 0x0040
    SWP_NOOWNERZORDER = 0x0200

    BI_RGB = 0
    DIB_RGB_COLORS = 0
    HWND_TOPMOST = -1

    WM_PAINT = 0x000F
    WM_DESTROY = 0x0002
    WM_CLOSE = 0x0010
else:
    MONITORINFOEXW = None


def _load_icon():
    """Load the app icon; returns None (never crashes) if missing."""
    try:
        if os.path.exists(ICON_PATH):
            return pyglet.image.load(ICON_PATH)
    except Exception as e:
        print("Could not load app icon: %s" % e)
    return None


# ------------------------------------------------------------------
# command-line overrides
# ------------------------------------------------------------------

def parse_args(argv=None):
    """Parse command-line overrides. Anything not given on the command
    line falls back to settings.json values, which fall back to the
    DEFAULT_* constants."""
    p = argparse.ArgumentParser(
        prog="dazzle",
        description="Music-reactive OpenGL visualization app.")
    p.add_argument("--size", metavar="WxH", default=None,
                   help="window size in pixels, e.g. --size 1920x1080")
    p.add_argument("--pos", metavar="X,Y", default=None,
                   help="initial window position, e.g. --pos 100,50")
    p.add_argument("--fullscreen", action="store_true", default=None,
                   help="start fullscreen")
    p.add_argument("--windowed", dest="fullscreen", action="store_false",
                   help="force windowed (overrides saved fullscreen)")
    p.add_argument("--monitor", metavar="NAME", default=None,
                   help="fullscreen on the monitor with this name")
    p.add_argument("--novsync", dest="vsync", action="store_false",
                   default=None, help="disable vsync")
    p.add_argument("--centered", action="store_true", default=None,
                   help="center the window on its monitor at launch")
    p.add_argument("--mirror", metavar="NAME", action="append",
                   default=None,
                   help="open a mirror window on the monitor with this "
                        "win32 device name, e.g. --mirror \\\\.\\DISPLAY2 "
                        "(repeatable)")
    return p.parse_args(argv)


def _apply_cli_overrides(data):
    """Stamp parsed command-line flags onto the settings dict (only
    where the user actually passed something)."""
    if "--multiprocessing-fork" in sys.argv:
        return data
    args = parse_args()
    if args.size:
        try:
            w, h = args.size.lower().split("x")
            sz = [max(320, int(w)), max(240, int(h))]
            data["window_size"] = sz
            # create_window prefers the windowed_* keys; stamp both so
            # a CLI --size always wins over the last session's size.
        except (ValueError, TypeError):
            print("Ignoring bad --size (want WxH): %r" % args.size)
    if args.pos:
        try:
            x, y = args.pos.split(",")
            wp = [int(x), int(y)]
            data["window_pos"] = wp

        except (ValueError, TypeError):
            print("Ignoring bad --pos (want X,Y): %r" % args.pos)
    if args.fullscreen is not None:
        data["fullscreen"] = bool(args.fullscreen)
    if args.monitor:
        data["monitor"] = args.monitor
    if args.vsync is not None:
        data["vsync"] = bool(args.vsync)
    if args.centered:
        data["window_centered"] = True
    if args.mirror:
        # action="append": already a list of device names; merge into
        # the persisted mirror list (idempotent)
        stored = data.get("mirrors") or []
        if not isinstance(stored, list):
            stored = []
        for m in args.mirror:
            if m and m not in stored:
                stored.append(m)
        data["mirrors"] = stored
    return data

# ---------------- refresh rate via DXGI ----------------
# GDI (EnumDisplaySettingsW) reports dmDisplayFrequency=0 on some
# driver stacks (observed: RTX 4080 + virtual display drivers), so we
# ask DXGI for the per-output refresh rate instead. Result is cached:
# display modes rarely change while the app runs.

_dxgi_cache = []          # [(device_name, hz), ...] populated once

def _dxgi_refresh_rates():
    """Probe all outputs once; returns list of (device_name, hz)."""
    import ctypes
    import ctypes.wintypes as wt

    class DXGI_RATION(ctypes.Structure):
        _fields_ = [("Numerator", ctypes.c_uint),
                    ("Denominator", ctypes.c_uint)]

    class DXGI_OUTPUT_DESC(ctypes.Structure):
        _pack_ = 8
        _fields_ = [
            ("DeviceName", ctypes.c_wchar * 32),
            ("DesktopCoordinates", wt.RECT),
            ("AttachedToDesktop", ctypes.c_int),
            ("Rotation", ctypes.c_int),
            ("DesktopImageInMonitorCoordinates", wt.RECT),
            ("RefreshRate", DXGI_RATION),
            ("Flags", ctypes.c_uint),
        ]

    try:
        dxgi = ctypes.CDLL("dxgi.dll")
        create = dxgi.CreateDXGIFactory
        create.restype = ctypes.HRESULT
        create.argtypes = [ctypes.POINTER(ctypes.c_byte * 16),
                           ctypes.POINTER(ctypes.c_void_p)]
        riid = (ctypes.c_byte * 16).from_buffer_copy(
            bytes.fromhex("ec66717bc7212b44aeb2c9ae321ae369"))
        factory = ctypes.c_void_p()
        hr = create(riid, ctypes.byref(factory))
        if hr != 0 or not factory.value:
            print("[fps/dbg] CreateDXGIFactory hr=0x%08x" % (hr & 0xffffffff),
                  flush=True)
            return []
    except Exception:
        return []

    def slot(obj, index, *argtypes):
        vtbl = ctypes.cast(obj, ctypes.POINTER(ctypes.c_void_p)).contents
        proto = ctypes.WINFUNCTYPE(ctypes.HRESULT, ctypes.c_void_p,
                                   *argtypes)
        return ctypes.cast(vtbl[index], proto)

    results = []
    i = 0
    while True:
        adapter = ctypes.c_void_p()
        if slot(factory, 7, ctypes.c_uint,
                ctypes.POINTER(ctypes.c_void_p))(
                factory, ctypes.c_uint(i), ctypes.byref(adapter)) != 0:
            break
        enum_outputs = slot(adapter, 7, ctypes.c_uint,
                            ctypes.POINTER(ctypes.c_void_p))
        release_adapter = slot(adapter, 2)
        j = 0
        while True:
            output = ctypes.c_void_p()
            if enum_outputs(adapter, ctypes.c_uint(j),
                            ctypes.byref(output)) != 0:
                break
            get_desc = slot(output, 7, ctypes.POINTER(DXGI_OUTPUT_DESC))
            release_output = slot(output, 2)
            desc = DXGI_OUTPUT_DESC()
            if get_desc(output, ctypes.byref(desc)) == 0:
                rr = desc.RefreshRate
                if rr.Denominator:
                    results.append((desc.DeviceName,
                                    rr.Numerator / rr.Denominator))
            release_output(output)
            j += 1
        release_adapter(adapter)
        i += 1
    slot(factory, 2)(factory)
    return results

def _get_refresh_rate_dxgi_legacy(app):
    """Refresh rate (float Hz) of the monitor `app` currently sits on,
    or None if unknown. Prefers the saved monitor name; falls back to
    the screen the window center is on; then to pyglet."""
    global _dxgi_cache
    if not _dxgi_cache:
        _dxgi_cache = _dxgi_refresh_rates() or [(None, None)]

    name = None
    try:
        name = current_monitor_name(app)
    except Exception:
        pass
    if name:
        for dev, hz in _dxgi_cache:
            if dev == name and hz:
                return hz
    # fallback: which DXGI output contains the window center?
    try:
        cx = app.win.left + app.win.width // 2
        cy = app.win.top + app.win.height // 2
        for dev, hz in _dxgi_cache:
            if hz and dev:      # need coords -> do a coord probe
                pass
    except Exception:
        pass
    # last resort: pyglet
    try:
        r = app.win.screen.get_rate()
        if r:
            return float(r)
    except Exception:
        pass
    return None 


# ------------------------------------------------------------------
# settings persistence
# ------------------------------------------------------------------

# Known settings keys and per-key coercers. Anything NOT listed here is
# stale data from an older build and is dropped at load time; anything
# listed is coerced to its expected type (invalid values fall back to
# their defaults). This keeps one bad or leftover key from hanging up
# or breaking the app.
_SETTINGS_TRUE_DEFAULTS = {
    "fullscreen": False,
    "vsync": True,
    "show_hud": True,
    "show_eq_in_hud": True,
    "fps_unlocked": False,
    "editor_bold": False,
    "auto_random": False,
    "window_centered": False,
    # first-launch flow flags (welcome.py / disclaimer.py): default
    # False (not yet shown/acked). MUST be whitelisted here — the
    # sanitizer DROPs unknown keys, which wiped them on every launch
    # and made the welcome modal reappear forever (bug: "welcome comes
    # up on every launch", fixed 2026-12-13).
    "welcome_shown": False,
    "disclaimer_ack": False,
}

_SETTINGS_STR_DEFAULTS = {
    "monitor": "",
    "audio_device": "",
    "audio_source": "auto",
    "gpu_device": "",
    "last_visualization": "",
    "auto_random_mode": "off",
    "perf_mode": "auto",
    "perf_quality": "high",
}

_SETTINGS_INT_DEFAULTS = {
    "fps_cap": 60,
    "menu_font_size": 18,
    "editor_columns": 88,
    "filter": 0,
}

_SETTINGS_FLOAT_DEFAULTS = {
    "editor_opacity": 78.0,
    "menu_width": 0.47,
    "decay": 1.0,
    "toast_secs": 2.0,
    "auto_interval": 8.0,
}

# Selectable-list disable sets (per content type): list of string ids
# the user turned OFF. Coerced to a list of clean strings; unknown ids
# are harmless and simply inert. Scenes = vis file basenames.
_DISABLED_SET_KEYS = (
    "disabled_scenes", "disabled_filters", "disabled_fonts")


def _coerce_disabled_set(val):
    if isinstance(val, (list, tuple)):
        return sorted({str(s) for s in val if s})
    if isinstance(val, str) and val:
        return [val]
    return []


def _coerce_bool(v, default):
    try:
        return bool(int(v))
    except (TypeError, ValueError):
        return default


def _coerce_int(v, default):
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return default


def _coerce_float(v, default):
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def _coerce_pair(v, default, lo):
    try:
        a, b = int(v[0]), int(v[1])
    except (TypeError, ValueError, IndexError):
        return list(default)
    return [max(lo[0], a), max(lo[1], b)]


def _sanitize_settings(data):
    """Drop unknown/stale keys, coerce known ones to valid types, and
    SEED any known-but-missing keys with their baseline defaults (so a
    fresh install starts from the curated defaults, e.g. fps cap on).
    Returns (clean_dict, dropped_names, changed). Never raises."""
    clean = {}
    dropped = []
    for key, val in data.items():
        if key == "mode_config":
            clean[key] = val if isinstance(val, dict) else {}
        elif key == "mirrors":
            clean[key] = ([m for m in val
                           if isinstance(m, str) and m]
                          if isinstance(val, list) else [])
        elif key == "channel_amounts":
            try:
                amts = [min(3.0, max(0.0, float(a))) for a in val][:5]
            except (TypeError, ValueError):
                amts = []
            while len(amts) < 5:
                amts.append(1.0)
            clean[key] = amts
        elif key in ("window_size", "windowed_size"):
            clean[key] = _coerce_pair(val, DEFAULT_WINDOW_SIZE,
                                      (320, 240))
        elif key in ("window_pos", "windowed_pos"):
            clean[key] = _coerce_pair(val, DEFAULT_WINDOW_POS,
                                      (-100000, -100000))
        elif key in _SETTINGS_TRUE_DEFAULTS:
            clean[key] = _coerce_bool(val,
                                      _SETTINGS_TRUE_DEFAULTS[key])
        elif key in _SETTINGS_STR_DEFAULTS:
            clean[key] = (val if isinstance(val, str)
                          else _SETTINGS_STR_DEFAULTS[key])
        elif key in _SETTINGS_INT_DEFAULTS:
            clean[key] = _coerce_int(val, _SETTINGS_INT_DEFAULTS[key])
        elif key in _SETTINGS_FLOAT_DEFAULTS:
            clean[key] = _coerce_float(val, _SETTINGS_FLOAT_DEFAULTS[key])
        elif key in _DISABLED_SET_KEYS:
            clean[key] = _coerce_disabled_set(val)
        elif key == "monitors":
            # monitor menu layout (schema v2): list of
            # {"enabled": bool, "main": bool} per ordinal. Legacy
            # list-of-bools tolerated (load_config migrates).
            if isinstance(val, list):
                out = []
                for e in val:
                    if isinstance(e, dict):
                        out.append({"enabled": bool(e.get("enabled", True)),
                                    "main": bool(e.get("main", False))})
                    else:
                        out.append(e)      # legacy bool entry; pass
                clean[key] = out
        elif key == "sync_scenes":
            clean[key] = bool(val)
        elif key == "per_monitor":
            # per-monitor divergence namespace (see dazzle/permon.py):
            # {"2": {"filter": 0, ...}} — each entry validated with the
            # SAME coercers the flat keys use; unknown inner keys are
            # dropped, bad ordinals skipped. Unknown ordinals are kept
            # (a disconnected monitor's prefs must survive reconnect).
            from .permon import PER_MON_KEYS
            if isinstance(val, dict):
                out = {}
                for o, ent in val.items():
                    if not isinstance(ent, dict):
                        continue
                    try:
                        oi = int(str(o))
                    except ValueError:
                        continue
                    rec = {}
                    for k, v in ent.items():
                        if k not in PER_MON_KEYS:
                            continue
                        if k in _DISABLED_SET_KEYS:
                            rec[k] = _coerce_disabled_set(v)
                        elif k == "show_hud":
                            rec[k] = bool(v)
                        elif k == "filter":
                            rec[k] = _coerce_int(v, 0)
                        elif k in ("last_visualization", "audio_source"):
                            rec[k] = v if isinstance(v, str) else ""
                        elif k == "audio_device":
                            rec[k] = v if isinstance(v, str) else ""
                        if oi >= 2:      # ordinal 1 lives in the flat keys
                            out[str(oi)] = rec
                clean[key] = out
        else:
            dropped.append(key)
    # seed known keys that are absent (fresh install / older file):
    for key, val in _SETTINGS_TRUE_DEFAULTS.items():
        clean.setdefault(key, val)
    for key, val in _SETTINGS_STR_DEFAULTS.items():
        clean.setdefault(key, val)
    for key, val in _SETTINGS_INT_DEFAULTS.items():
        clean.setdefault(key, val)
    for key, val in _SETTINGS_FLOAT_DEFAULTS.items():
        clean.setdefault(key, val)
    changed = (dropped or clean != data)
    return clean, dropped, changed


def load_settings():
    raw = None
    try:
        with open(SETTINGS_PATH, "r", encoding="utf-8") as f:
            raw = f.read()
        data = json.loads(raw)
        if not isinstance(data, dict):
            data = {}
    except (OSError, ValueError):
        data = {}
    # repair pass: drop stale keys, coerce bad values, keep a backup
    # of the raw file whenever a repair actually happened
    data, dropped, changed = _sanitize_settings(data)
    if changed:
        try:
            with open(SETTINGS_PATH + ".pre-repair.bak", "w",
                      encoding="utf-8") as f:
                f.write(raw if raw is not None else "")
        except OSError:
            pass
        if dropped:
            print("Settings: removed stale key(s): %s" %
                  ", ".join(dropped), flush=True)
        print("Settings: repaired invalid entries "
              "(original kept as settings.json.pre-repair.bak).",
              flush=True)
    try:
        data = _apply_cli_overrides(data)
    except SystemExit:
        raise
    return data


def save_settings(data):
    try:
        with open(SETTINGS_PATH, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
    except OSError as e:
        print("Could not save settings: %s" % e)


def write_json(path, obj):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, indent=2, sort_keys=True)


# ==================================================================
# win32 monitor enumeration (physical pixels — the source of truth)
# ==================================================================

def _user32():
    if not IS_WIN:
        return None
    try:
        return ctypes.windll.user32
    except Exception:
        return None


def _win32_monitors():
    """[(hmon, device_name, RECT), ...] — every monitor, PHYSICAL
    pixel coordinates. Empty list if win32 is unavailable."""
    if not IS_WIN:
        return []
    user32 = _user32()
    if user32 is None:
        return []
    out = []

    def _cb(hmon, hdc, lprect, lparam):
        mi = MONITORINFOEXW()
        mi.cbSize = ctypes.sizeof(MONITORINFOEXW)
        if user32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
            out.append((hmon, mi.szDevice, mi.rcMonitor))
        return True

    try:
        MONITORENUMPROC = ctypes.WINFUNCTYPE(
            ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p,
            ctypes.POINTER(wintypes.RECT), ctypes.c_void_p)
        user32.EnumDisplayMonitors(None, None, MONITORENUMPROC(_cb), None)
    except Exception:
        pass
    return out


def _rect_of(entry):
    return entry[2]


def _entry_contains(entry, px, py):
    rc = _rect_of(entry)
    return rc.left <= px < rc.right and rc.top <= py < rc.bottom


def _entry_primary(entry):
    rc = _rect_of(entry)
    return rc.left == 0 and rc.top == 0


def _entry_signature(entry):
    rc = _rect_of(entry)
    return "%dx%d@%d,%d" % (rc.right - rc.left, rc.bottom - rc.top,
                            rc.left, rc.top)


def _resolve_saved_monitor(saved_name, wpos, wsize):
    """Find the win32 monitor the window BELONGED to. Order:
    saved device name (or geometry signature) -> monitor containing
    the saved position's centre -> primary. Returns an entry or None."""
    monitors = _win32_monitors()
    if not monitors:
        return None
    if saved_name:
        for e in monitors:
            if e[1] == saved_name:
                return e
        for e in monitors:
            if _entry_signature(e) == saved_name:
                return e
    if wpos is not None:
        cx = wpos[0] + (wsize[0] // 2 if wsize else 0)
        cy = wpos[1] + (wsize[1] // 2 if wsize else 0)
        for e in monitors:
            if _entry_contains(e, cx, cy):
                return e
        for e in monitors:
            if _entry_contains(e, wpos[0], wpos[1]):
                return e
    for e in monitors:
        if _entry_primary(e):
            return e
    return monitors[0]


def _monitor_of_hwnd(hwnd):
    """Win32 entry of the monitor the window currently sits on."""
    if not IS_WIN or hwnd is None:
        return None
    user32 = _user32()
    try:
        hmon = user32.MonitorFromWindow(hwnd, 2)  # MONITOR_DEFAULTTONEAREST
    except Exception:
        return None
    if not hmon:
        return None
    mi = MONITORINFOEXW()
    mi.cbSize = ctypes.sizeof(MONITORINFOEXW)
    try:
        if user32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
            return (hmon, mi.szDevice, mi.rcMonitor)
    except Exception:
        pass
    return None


# ------------------------------------------------------------------
# display timing ground truth (win32/WGL — independent of pyglet)
# ------------------------------------------------------------------
def _win32_structs():
    """Minimal Win32 structs for display queries, defined lazily.
    ctypes.wintypes lacks DEVMODEW/DISPLAY_DEVICEW on some Python
    builds, so we never import from it (proven in vsync_probe.py)."""

    class _POINTL(ctypes.Structure):
        _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]

    class _DM_DISPLAY(ctypes.Structure):
        _fields_ = [("dmPosition", _POINTL),
                    ("dmDisplayOrientation", ctypes.c_ulong),
                    ("dmDisplayFixedOutput", ctypes.c_ulong)]

    class _DM_U(ctypes.Union):
        _fields_ = [("printer", ctypes.c_short * 8),
                    ("display", _DM_DISPLAY)]

    class _DEVMODEW(ctypes.Structure):
        _fields_ = [
            ("dmDeviceName", ctypes.c_wchar * 32),
            ("dmSpecVersion", ctypes.c_ushort),
            ("dmDriverVersion", ctypes.c_ushort),
            ("dmSize", ctypes.c_ushort),
            ("dmDriverExtra", ctypes.c_ushort),
            ("dmFields", ctypes.c_ulong),
            ("u", _DM_U),
            ("dmColor", ctypes.c_short),
            ("dmDuplicate", ctypes.c_short),
            ("dmYResolution", ctypes.c_short),
            ("dmTTOption", ctypes.c_short),
            ("dmCollate", ctypes.c_short),
            ("dmFormName", ctypes.c_wchar * 32),
            ("dmLogPixels", ctypes.c_ushort),
            ("dmBitsPerPel", ctypes.c_ulong),
            ("dmPelsWidth", ctypes.c_ulong),
            ("dmPelsHeight", ctypes.c_ulong),
            ("dmDisplayFlags", ctypes.c_ulong),
            ("dmDisplayFrequency", ctypes.c_ulong),
            ("dmICMMethod", ctypes.c_ulong),
            ("dmICMIntent", ctypes.c_ulong),
            ("dmMediaType", ctypes.c_ulong),
            ("dmDitherType", ctypes.c_ulong),
            ("dmReserved1", ctypes.c_ulong),
            ("dmReserved2", ctypes.c_ulong),
            ("dmPanningWidth", ctypes.c_ulong),
            ("dmPanningHeight", ctypes.c_ulong),
        ]

    class _DISPLAY_DEVICEW(ctypes.Structure):
        _fields_ = [("cb", ctypes.c_ulong),
                    ("DeviceName", ctypes.c_wchar * 32),
                    ("DeviceString", ctypes.c_wchar * 128),
                    ("StateFlags", ctypes.c_ulong),
                    ("DeviceID", ctypes.c_wchar * 128),
                    ("DeviceKey", ctypes.c_wchar * 128)]

    return _DEVMODEW, _DISPLAY_DEVICEW


def _window_device_name(win):
    """The \\.\DISPLAYn device name of the monitor the window is on,
    via MonitorFromWindow -> GetMonitorInfoW. Stable and DPI-proof;
    never stale like pyglet's screen objects. None on failure."""
    if not sys.platform.startswith("win"):
        return None
    try:
        import ctypes
        hwnd = getattr(win, "_hwnd", None)
        if not hwnd:
            return None
        user32 = ctypes.windll.user32
        hmon = user32.MonitorFromWindow(hwnd, 2)  # MONITOR_DEFAULTTONEAREST
        if not hmon:
            return None
        class RECT(ctypes.Structure):
            _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                        ("right", ctypes.c_long), ("bottom", ctypes.c_long)]

        class MONITORINFO(ctypes.Structure):
            _fields_ = [("cbSize", ctypes.c_ulong),
                        ("rcMonitor", RECT),
                        ("rcWork", RECT),
                        ("dwFlags", ctypes.c_ulong),
                        ("szDevice", ctypes.c_wchar * 32)]
        mi = MONITORINFO()
        mi.cbSize = ctypes.sizeof(mi)
        if not user32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
            return None
        name = mi.szDevice
        return name if name else None
    except Exception:
        return None


def get_refresh_rate(win):
    """True refresh rate (Hz) of the monitor the window is on, queried
    from the display driver via EnumDisplaySettingsW — bypassing
    pyglet's screen object entirely. Returns None when unknown
    (driver reported 0/1 'default', or the query failed)."""
    dev = _window_device_name(win)
    if not dev:
        return None
    try:
        import ctypes
        _DEVMODEW, _ = _win32_structs()
        dm = _DEVMODEW()
        dm.dmSize = ctypes.sizeof(dm)
        user32 = ctypes.windll.user32
        user32.EnumDisplaySettingsW.argtypes = [
            ctypes.c_wchar_p, ctypes.c_ulong, ctypes.POINTER(_DEVMODEW)]
        if not user32.EnumDisplaySettingsW(dev, -1, ctypes.byref(dm)):
            return None
        freq = int(dm.dmDisplayFrequency)
        return freq if 1 < freq <= 1000 else None
    except Exception:
        return None


# --- WGL swap-interval control (driver ground truth, not pyglet) ---
# Resolved once per process. wglGetProcAddress must have restype set
# to c_void_p or ctypes truncates the 64-bit function pointer.
_wgl_swap_interval = None       # setter (wglSwapIntervalEXT)
_wgl_get_swap_interval = None   # getter (wglGetSwapIntervalEXT)


def _wgl_load_swap_fns():
    """Resolve both WGL swap-interval functions. Returns False when
    the driver doesn't export them (don't retry after that)."""
    global _wgl_swap_interval, _wgl_get_swap_interval
    if _wgl_swap_interval is not None or _wgl_get_swap_interval is False:
        return _wgl_swap_interval is not None
    try:
        opengl32 = ctypes.windll.opengl32
        opengl32.wglGetProcAddress.restype = ctypes.c_void_p
        opengl32.wglGetProcAddress.argtypes = [ctypes.c_char_p]
        addr = opengl32.wglGetProcAddress(b"wglSwapIntervalEXT")
        if addr:
            _wgl_swap_interval = ctypes.WINFUNCTYPE(
                ctypes.c_bool, ctypes.c_int)(addr)
        addr = opengl32.wglGetProcAddress(b"wglGetSwapIntervalEXT")
        if addr:
            _wgl_get_swap_interval = ctypes.WINFUNCTYPE(
                ctypes.c_int)(addr)
    except Exception:
        pass
    if _wgl_swap_interval is None and _wgl_get_swap_interval is None:
        _wgl_get_swap_interval = False   # sentinel: don't retry
    return _wgl_swap_interval is not None


def set_swap_interval(interval):
    """Set the driver's swap interval DIRECTLY (1 = vsync on, 0 = off)
    on the CURRENT GL context. Bypasses pyglet's set_vsync entirely —
    on this machine pyglet's path has not proven trustworthy. The
    caller must have the window's context current (render thread).
    Returns True if the call succeeded."""
    if not _wgl_load_swap_fns():
        return False
    try:
        return bool(_wgl_swap_interval(int(interval)))
    except Exception:
        return False


def get_swap_interval(win=None):
    """The DRIVER's actual current swap interval for the current GL
    context (1 = vsync on, 0 = off). Returns None if the extension is
    unavailable or the call fails. `win` is accepted for call-site
    compatibility and ignored: the query is context-global, and the
    context must be current (render thread qualifies)."""
    if not _wgl_load_swap_fns():
        return None
    if _wgl_get_swap_interval is False:
        return None
    try:
        return int(_wgl_get_swap_interval())
    except Exception:
        return None

def _measure_frame_offset(hwnd):
    """Measure the client-vs-frame origin offset of the window and
    stash it for _clamp_into_rect."""
    global _PENDING_OFFSET
    if not IS_WIN or hwnd is None:
        _PENDING_OFFSET = (0, 0)
        return
    user32 = _user32()
    try:
        rect = wintypes.RECT()
        pt = wintypes.POINT(0, 0)
        user32.GetWindowRect(hwnd, ctypes.byref(rect))
        user32.ClientToScreen(hwnd, ctypes.byref(pt))
        _PENDING_OFFSET = (pt.x - rect.left, pt.y - rect.top)
    except Exception:
        _PENDING_OFFSET = (0, 0)


_PENDING_OFFSET = (0, 0)


def _clamp_into_rect(wsize, wpos, rc):
    """Clamp a desired client position so the window frame stays
    visible within rect rc (physical pixels). Uses the frame offset
    measured by _measure_frame_offset."""
    off_l, off_t = _PENDING_OFFSET
    fx = min(max(wpos[0] - off_l, rc.left + SCREEN_EDGE_PAD),
             rc.right - wsize[0] - SCREEN_EDGE_PAD)
    fy = min(max(wpos[1] - off_t, rc.top + TITLE_STRIP),
             rc.bottom - TITLE_STRIP - SCREEN_EDGE_PAD)
    return (int(fx + off_l), int(fy + off_t))

def _move_hwnd_to(hwnd, x, y):
    """Physical-pixel window move, compensating frame offsets so the
    client origin lands at (x, y). Returns True on success."""
    if not IS_WIN or hwnd is None:
        return False
    user32 = _user32()
    try:
        rect = wintypes.RECT()
        pt = wintypes.POINT(0, 0)
        user32.GetWindowRect(hwnd, ctypes.byref(rect))
        user32.ClientToScreen(hwnd, ctypes.byref(pt))
        off_l = pt.x - rect.left
        off_t = pt.y - rect.top
        user32.SetWindowPos(hwnd, 0, int(x - off_l), int(y - off_t),
                            0, 0, SWP_NOSIZE | SWP_NOZORDER)
        return True
    except Exception:
        return False


HWND_NOTOPMOST = -2   # (skip if already defined next to HWND_TOPMOST)

def _focus_hwnd(hwnd):
    """Force keyboard focus to the window WITHOUT AttachThreadInput —
    attaching input queues from the scheduler tick deadlocked the
    message pump (one frame, then frozen). Instead: a synthetic ALT
    tap, which satisfies the foreground-lock rule (a process receiving
    input is permitted to SetForegroundWindow), plus the TOPMOST
    bounce to force z-order. Never blocks on another thread; returns
    True if the OS reports we hold the foreground."""
    if not IS_WIN or hwnd is None:
        return False
    user32 = _user32()
    try:
        user32.SetForegroundWindow.argtypes = [ctypes.c_void_p]
        user32.GetForegroundWindow.restype = ctypes.c_void_p
        user32.SetWindowPos.argtypes = [
            ctypes.c_void_p, ctypes.c_void_p,
            ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
            ctypes.c_uint]
        # synthetic ALT: marks OUR thread as having received input,
        # which lifts the SetForegroundWindow restriction
        user32.keybd_event(0x12, 0, 0, 0)          # ALT down
        user32.PostMessageW(hwnd, 0x0100, 0x12, 0) # WM_KEYDOWN ALT
        user32.keybd_event(0x12, 0, 2, 0)          # ALT up (KEYEVENTF_KEYUP)
        user32.BringWindowToTop(hwnd)
        user32.SetWindowPos(hwnd, HWND_TOPMOST, 0, 0, 0, 0,
                            SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE)
        user32.SetWindowPos(hwnd, HWND_NOTOPMOST, 0, 0, 0, 0,
                            SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE)
        user32.SetForegroundWindow(hwnd)
        ok = user32.GetForegroundWindow() == hwnd
        return bool(ok)
    except Exception:
        return False
def _win_rect(hwnd):
    """Current physical window rect as (left, top, right, bottom), or
    None if win32 is unavailable or the query fails."""
    if not IS_WIN or hwnd is None:
        return None
    try:
        rect = wintypes.RECT()
        if _user32().GetWindowRect(hwnd, ctypes.byref(rect)):
            return (rect.left, rect.top, rect.right, rect.bottom)
    except Exception:
        pass
    return None


def _force_cover(hwnd, rc):
    """Size and position the window to exactly cover the win32 monitor
    rect rc (physical pixels). Uses MoveWindow: plain coordinates, no
    SWP-flag interactions, survives pyglet's own async re-layout."""
    if not IS_WIN or hwnd is None:
        return False
    try:
        w = rc.right - rc.left
        h = rc.bottom - rc.top
        ok = _user32().MoveWindow(hwnd, rc.left, rc.top, w, h, True)
        return bool(ok)
    except Exception:
        return False


def _window_style(hwnd):
    """Current GWL_STYLE, or None."""
    if not IS_WIN or hwnd is None:
        return None
    try:
        user32 = _user32()
        getter = getattr(user32, "GetWindowLongPtrW", None)
        if getter is not None:
            return getter(hwnd, GWL_STYLE)
        return user32.GetWindowLongW(hwnd, GWL_STYLE)
    except Exception:
        return None

def _set_style(hwnd, style):
    """Apply a new GWL_STYLE and force the frame to recalculate."""
    if not IS_WIN or hwnd is None:
        return False
    try:
        user32 = _user32()
        setter = getattr(user32, "SetWindowLongPtrW", None)
        if setter is None:
            setter = user32.SetWindowLongW
        setter(hwnd, GWL_STYLE, style)
        user32.SetWindowPos(hwnd, 0, 0, 0, 0, 0,
                            SWP_FRAMECHANGED | SWP_NOSIZE
                            | SWP_NOMOVE | SWP_NOZORDER)
        return True
    except Exception:
        return False



# ------------------------------------------------------------------
# pyglet screen helpers (non-win32 paths only)
# ------------------------------------------------------------------
def _screens():
    """All current screens; empty list if the display cannot be read."""
    try:
        return pyglet.canvas.get_display().get_screens()
    except Exception:
        return []


def _monitor_for_point_px(px, py):
    """Pyglet screen containing the point, else nearest by centre."""
    screens = _screens()
    if not screens:
        return None
    for s in screens:
        if s.x <= px < s.x + s.width and s.y <= py < s.y + s.height:
            return s

    def dist(s):
        cx, cy = s.x + s.width / 2.0, s.y + s.height / 2.0
        return (cx - px) ** 2 + (cy - py) ** 2
    return min(screens, key=dist)


def _safe_screen_name(scr):
    """Monitor name that never raises."""
    try:
        return getattr(scr, "name", None) or scr.get_caption()
    except Exception:
        return None


# ------------------------------------------------------------------
# window construction & geometry
# ------------------------------------------------------------------
def create_window(app):
    """Build the pyglet window from app's restored settings and push
    app's event handlers. Returns (window, restored_fullscreen,
    target_monitor).

    The window stays HIDDEN: the jump to the remembered monitor is
    parked in app._pending_move and performed from a scheduler tick by
    reconcile_window, which then reveals the window. run() must NOT
    call set_visible(True) itself."""
    from pyglet.window import key as _K  # noqa: F401


    wsize = app.settings.get("window_size", DEFAULT_WINDOW_SIZE)
    wpos = app.settings.get("window_pos", DEFAULT_WINDOW_POS)
    try:
        wsize = (max(320, int(wsize[0])), max(240, int(wsize[1])))
    except (TypeError, ValueError, IndexError):
        wsize = DEFAULT_WINDOW_SIZE
    try:
        wpos = (int(wpos[0]), int(wpos[1]))
    except (TypeError, ValueError, IndexError):
        wpos = DEFAULT_WINDOW_POS
    # GRID WINDOW SIZING (dan, 2026-12-16): every grid window — master
    # (ordinal 1) and each display child — is born the SIZE OF ITS
    # ASSIGNED MONITOR. Opening with the saved window_size (which can
    # be a 5120x2160 leftover from a fullscreen session on another
    # display) and squeezing it onto a 2560x1440 monitor leaves
    # pyglet's GL VIEW stale-sized — the observed 'view client
    # 5120x2160 on DISPLAY1 (2560x1440)' fullscreen glitch.
    try:
        _ord = None
        if os.environ.get("DAZZLE_GRID_MASTER") == "1":
            _ord = 1
        else:
            from .roles import display_ordinal as _disp_ord0
            _ord = _disp_ord0()
        if IS_WIN and _ord:
            _ents = _win32_monitors()
            if 1 <= _ord <= len(_ents):
                _r = _rect_of(_ents[_ord - 1])
                wsize = (int(_r.right - _r.left),
                         int(_r.bottom - _r.top))
                print("[diag] grid window sized to ordinal %d "
                      "monitor: %r" % (_ord, wsize), flush=True)
    except Exception as _e:
        print("[diag] grid window sizing failed: %s" % _e, flush=True)

    restored_fullscreen = bool(app.settings.get("fullscreen", False))
    target_monitor = app.settings.get("monitor", None)
    # GRID MASTER OWNS ORDINAL 1 (dan, 2026-12-15): in display-grid mode
    # the master window must sit on ordinal 1's monitor; the SAVED
    # monitor can be any display (observed: saved DISPLAY3 collided
    # with the child assigned to ordinal 2 == DISPLAY3 -> stacked
    # windows). Children already override placement via their ordinal.
    try:
        from .roles import is_display as _isdisp
        if not _isdisp() and os.environ.get("DAZZLE_GRID_MASTER") == "1":
            if IS_WIN:
                _ents = _win32_monitors()
                if _ents:
                    target_monitor = _ents[0][1]
                    print("[grid] master targets ordinal-1 monitor %r"
                          % (target_monitor,), flush=True)
    except Exception:
        pass

    config = pyglet.gl.Config(gl_version=(3, 3), double_buffer=True)
    win = pyglet.window.Window(wsize[0], wsize[1], APP_TITLE, config=config,
                               resizable=True,
                               vsync=bool(app.settings.get("vsync", True)),
                               visible=False)
    icon = _load_icon()
    if icon is not None:
        win.set_icon(icon)
    win.push_handlers(
        on_draw=app.on_window_draw,
        on_key_press=app.on_key,
        on_mouse_press=app.on_mouse_press,
        on_mouse_drag=app.on_mouse_drag,
        on_mouse_motion=app.on_mouse_motion,
        on_text=app.on_text,
        on_move=app.on_window_move,
        on_resize=app.on_window_resize,
        on_key_release=app.on_window_key_release,
        on_expose=app.on_window_draw,
        on_mouse_scroll=app.on_mouse_scroll,
        on_close=app.on_window_close,)

    hwnd = getattr(win, "_hwnd", None)



    entry = _resolve_saved_monitor(target_monitor, wpos, wsize)

    # Park the deferred move (ALWAYS applied — pyglet's freshly
    # created window sits somewhere in DPI-virtualized space that
    # cannot be trusted, so there is no "already on target" shortcut).
    app._pending_move = None
    if IS_WIN and hwnd is not None and entry is not None:
        rc = _rect_of(entry)
        if app.settings.get("window_centered"):
            fx = rc.left + ((rc.right - rc.left) - wsize[0]) // 2
            fy = rc.top + ((rc.bottom - rc.top) - wsize[1]) // 2
        else:
            _measure_frame_offset(hwnd)
            # Trust the saved position when it sits on the target
            # monitor: it was validated by the user dragging the
            # window there. Clamping unconditionally pushed a
            # deliberately-near-top window down (TITLE_STRIP=40 ->
            # observed y=31 -> 71). Clamp only stale/off-screen saves.
            cx = wpos[0] + wsize[0] // 2
            cy = wpos[1] + wsize[1] // 2
            # GRID ORDINAL TARGETING TRUMPS SAVED GEOMETRY (dan,
            # 2026-12-16): in display-grid mode the master MUST sit on
            # ordinal 1's monitor (its child-assignment contract). The
            # saved pos could belong to any monitor — trusting it let
            # a stale save at (2558, 185) land the master on DISPLAY3
            # (observed: master fullscreened on the WRONG monitor,
            # one display left without a window). When the target is
            # grid-ordinal-1, always resolve coordinates INTO that
            # monitor's rect: center a windowed master there.
            _grid_master = os.environ.get("DAZZLE_GRID_MASTER") == "1"
            if _grid_master:
                fx = rc.left + max(0, ((rc.right - rc.left)
                                       - wsize[0]) // 2)
                fy = rc.top + max(0, ((rc.bottom - rc.top)
                                      - wsize[1]) // 2)
            elif _entry_contains(entry, cx, cy):
                fx, fy = int(wpos[0]), int(wpos[1])
            else:
                fx, fy = _clamp_into_rect(wsize, wpos, rc)
            print("[diag] frame offset: %r, saved pos: %r -> (%d, %d)"
                  % (_PENDING_OFFSET, tuple(wpos), fx, fy))
        app._pending_move = (hwnd, int(fx), int(fy), entry[1])
        print("[diag] deferred move to %r at (%d, %d)"
              % (entry[1], fx, fy))

    # initialise live tracking (set by reconcile_window each frame)
    app.win_geom = {"pos": list(win.get_location()), "size": wsize,
                    "monitor": current_monitor_entry_name(hwnd),
                    "mirrors": sorted(active_mirror_names(app)),
                    "last_change": 0.0}
    app._persist_pending = False

    # DISPLAY CHILD PLACEMENT (dan, 2026-12-15): a child must own its
    # ASSIGNED ordinal, not the master's saved geometry — otherwise
    # every child restores the master's monitor and stacks on screen 1
    # (observed: all children black on the primary). Manual WS_POPUP
    # fullscreen over the enumerated rect, deferred so the window exists
    # first (same pattern as the master's _pending_move reveal flow).
    from .roles import display_ordinal as _disp_ord
    _ord = _disp_ord()
    if _ord and _ord >= 2:
        try:
            # ENUMERATION PARITY + SCHEDULING FIX (dan, 2026-12-15):
            # resolve the assigned ordinal through the SAME win32
            # enumeration the supervisor used; ALWAYS schedule the
            # fullscreen move when a rect was found. (The previous
            # nesting put the schedule under 'if rc is None' and read
            # an undefined 'scr' in its else — win32 children logged
            # "resolved via win32" then "placement failed: cannot
            # access local variable 'scr'" and never moved.)
            rc = None
            n_screens = 0
            if IS_WIN:
                entries = _win32_monitors()
                n_screens = len(entries)
                if 1 <= _ord <= n_screens:
                    r = _rect_of(entries[_ord - 1])
                    rc = (int(r.left), int(r.top),
                          int(r.right - r.left), int(r.bottom - r.top))
                    print("[display %d] resolved via win32: %r"
                          % (_ord, rc), flush=True)
            if rc is None:
                scr = _screens()
                n_screens = len(scr)
                if 1 <= _ord <= n_screens:
                    s = scr[_ord - 1]
                    rc = (int(s.x), int(s.y),
                          int(s.width), int(s.height))
                    print("[display %d] resolved via pyglet: %r"
                          % (_ord, rc), flush=True)
            if rc is not None:
                # READY-GATE PLACEMENT (dan, 2026-12-16): the child
                # window is positioned (NOT fullscreened) on its
                # assigned rect here; fullscreen happens later via the
                # shared ready-frame gate -> fullscreen_on_current, the
                # same path as the master. No per-child fullscreen code.
                app._child_fullscreen_rect = rc
                try:
                    import pyglet as _pg
                    _pg.clock.schedule_once(
                        lambda dt: _apply_child_placement(app, rc), 0.8)
                    print("[display %d] scheduled placement on %r"
                          % (_ord, rc), flush=True)
                except Exception as e:
                    print("[display %d] schedule failed: %s"
                          % (_ord, e), flush=True)
            else:
                print("[display %d] ordinal out of screen range "
                      "(%d screens); staying windowed"
                      % (_ord, n_screens), flush=True)
        except Exception as e:
            print("[display %d] placement failed: %s" % (_ord, e),
                  flush=True)

    if restored_fullscreen:
        try:
            import pyglet as _pg
            _pg.clock.schedule_once(
                lambda dt: _diag_geometry(app, "pre-fs"), 0.5)
        except Exception:
            pass
    return win, restored_fullscreen, target_monitor


def _set_client_location(win, x, y, attempts=3):
    """Place the window so its CLIENT origin lands at (x, y).
    Iterative placement/measure/compensate loop — converges regardless
    of frame-vs-client conventions. Silent no-op on failure."""
    want = (int(x), int(y))
    for _ in range(attempts):
        try:
            win.set_location(*want)
            got = win.get_location()
        except Exception:
            return
        ex = want[0] - got[0]
        ey = want[1] - got[1]
        if ex == 0 and ey == 0:
            return
        want = (want[0] + ex, want[1] + ey)


def current_monitor_entry_name(hwnd):
    """Device name of the monitor the window is on ('' if unknown)."""
    entry = _monitor_of_hwnd(hwnd)
    if entry:
        return entry[1]
    return ""


def move_master_to_monitor(app, ordinal):
    """Jump the interactive window to the 1-based ordinal's monitor
    (monitor-menu wiring, 2026-12-16). Works in windowed state; if the
    window is fullscreen it re-covers the NEW monitor's rect instead.
    Windows: MoveWindow over the win32 rect (DPI-scaled, the same
    primitive the fullscreen path uses, which is message-pump safe);
    elsewhere: pyglet set_location to the screen origin + resize.
    Returns True on success. Updates live tracking + debounced
    persist so the position survives a restart."""
    win = getattr(app, "win", None)
    if win is None:
        return False
    try:
        rect = None
        if IS_WIN:
            entries = _win32_monitors()
            if 1 <= ordinal <= len(entries):
                r = _rect_of(entries[ordinal - 1])
                rect = (r.left, r.top, r.right, r.bottom)
        if rect is None:
            scr = _screens() or []
            if 1 <= ordinal <= len(scr):
                s = scr[ordinal - 1]
                rect = (int(s.x), int(s.y),
                        int(s.x + s.width), int(s.y + s.height))
        if rect is None:
            print("[monmenu] ordinal %d out of range" % ordinal, flush=True)
            return False
        rl, rt, rr, rb = rect
        w, h = rr - rl, rb - rt
        hwnd = getattr(win, "_hwnd", None)
        if getattr(win, "_fullscreen", False) or win.fullscreen:
            # fullscreen: drop the manual-fullscreen flag (the saved
            # windowed geometry in _fs_restore is what we re-place),
            # then move the windowed frame over the new monitor.
            win._fullscreen = False
            try:
                win.fullscreen = False
            except Exception:
                pass
            restore = getattr(app, "_fs_restore", None)
            if restore and restore.get("size"):
                w, h = restore["size"]
        if IS_WIN and hwnd is not None:
            x, y, w, h = _dpi_scaled_rect((rl, rt, w, h))
            _user32().MoveWindow(hwnd, int(x), int(y), int(w), int(h), True)
            _sync_pyglet_size(win, max(320, w), max(240, h))
        else:
            _set_client_location(win, rl, rt)
            try:
                win.set_size(max(320, w), max(240, h))
            except Exception:
                pass
        # live tracking + debounced persist (same fields reconcile uses)
        try:
            app.win_geom["pos"] = list(win.get_location())
            app.win_geom["size"] = (w, h)
            app.win_geom["monitor"] = current_monitor_entry_name(hwnd) \
                if IS_WIN else (ordinal and "screen-%d" % ordinal)
            app._persist_pending = True
        except Exception:
            pass
        print("[monmenu] master moved to monitor %d rect %r"
              % (ordinal, rect), flush=True)
        return True
    except Exception as e:
        print("[monmenu] move_master_to_monitor failed: %s" % e, flush=True)
        return False


def current_monitor_name(app):
    """Live-tracked monitor name, refreshed on demand."""
    name = current_monitor_entry_name(getattr(app.win, "_hwnd", None))
    if name:
        app.win_geom["monitor"] = name
    return name


def win_centre(win):
    try:
        x, y = win.get_location()
        w, h = win.get_size()
        return (x + w // 2, y + h // 2)
    except Exception:
        return None

def _diag_geometry(app, tag):
    """One-shot geometry dump: pyglet cached sizes, GL framebuffer,
    outer-window client rect, and the child GL view rect relative to
    the parent. Used to diagnose the resume-fullscreen size mismatch."""
    win = app.win
    try:
        print("[geom:%s] pyglet size=%r fb=%r loc=%r self.size=%r"
              % (tag, win.get_size(), win.get_framebuffer_size(),
                 win.get_location(), getattr(app, "size", None)),
              flush=True)
    except Exception as e:
        print("[geom:%s] pyglet query failed: %s" % (tag, e), flush=True)
    if not IS_WIN:
        return
    hwnd = getattr(win, "_hwnd", None)
    user32 = _user32()
    if not hwnd or not user32:
        return

    class RECT(ctypes.Structure):
        _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                    ("right", ctypes.c_long), ("bottom", ctypes.c_long)]

    class POINT(ctypes.Structure):
        _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]

    def _rect_of_hwnd(h, tag2):
        rc = RECT()
        if not user32.GetClientRect(h, ctypes.byref(rc)):
            print("[geom:%s] %s GetClientRect failed" % (tag, tag2))
            return
        tl = POINT(0, 0)
        user32.ClientToScreen(h, ctypes.byref(tl))
        print("[geom:%s] %s client %dx%d at screen (%d, %d)"
              % (tag, tag2, rc.right - rc.left, rc.bottom - rc.top,
                 tl.x, tl.y), flush=True)

    _rect_of_hwnd(hwnd, "outer")
    view = getattr(win, "_view_hwnd", None)
    if view:
        _rect_of_hwnd(view, "view ")
        # where is the child relative to the parent's client origin?
        pt = POINT(0, 0)
        user32.ClientToScreen(view, ctypes.byref(pt))
        pto = POINT(0, 0)
        user32.ClientToScreen(hwnd, ctypes.byref(pto))
        print("[geom:%s] view offset in parent client: (%d, %d)"
              % (tag, pt.x - pto.x, pt.y - pto.y), flush=True)
    else:
        print("[geom:%s] no _view_hwnd attribute on this pyglet build"
              % tag, flush=True)
    entry = _monitor_of_hwnd(hwnd)
    if entry:
        rc = _rect_of(entry)
        print("[geom:%s] monitor %r rect (%d, %d)-(%d, %d)"
              % (tag, entry[1], rc.left, rc.top, rc.right, rc.bottom),
              flush=True)
    
                
def _sync_pyglet_size(win, w, h):
    """Force pyglet's cached size/state to agree with reality and let
    listeners (HUD math, FBO resizing) see the change."""
    try:
        win._width = w
        win._height = h
        win.dispatch_event("on_resize", w, h)
    except Exception:
        pass




def _menubar_hide(app, hidden):
    """Auto-hide the macOS menu bar while fullscreen. Called from
    fullscreen_on_current (entry and both exit paths) so the state
    can't desync with fullscreen itself. No-op off macOS."""
    if not sys.platform.startswith("darwin"):
        return
    try:
        from . import macos_menu
        macos_menu.set_menubar_hidden(hidden)
    except Exception:
        pass


def is_fullscreen(app):
    """Single source of truth for 'are we fullscreen right now'.
    Manual fullscreen (WS_POPUP style flip) sets the custom attribute
    win._fullscreen; the pyglet fallback path sets win.fullscreen.
    The ESC ladder, mouse gating and persistence must consult BOTH,
    or the manual path looks windowed to them."""
    win = getattr(app, "win", None)
    if win is None:
        return False
    return bool(getattr(win, "_fullscreen", False) or win.fullscreen)


def _dpi_scaled_rect(rc):
    """Convert a win32 PHYSICAL monitor rect into the coordinate space
    MoveWindow expects for THIS process (dan, 2026-12-15). On mixed-DPI
    rigs (5K primary + 1440p secondaries) a raw physical rect applied
    without conversion produced small/off-center fullscreen coverage
    (observed). With PMv2 awareness declared, physical == virtual, so
    the rect passes through unchanged; without it, we scale by the
    system DPI ratio. Cheap, safe in both worlds."""
    try:
        import ctypes
        try:
            import ctypes.wintypes as wt
        except Exception:
            wt = None
        hwnd = None
        GetDpiForWindow = None
        user32 = ctypes.windll.user32
        # primary-monitor DPI (96 = 100%)
        dpi = user32.GetDeviceCaps(user32.GetDC(0), 88) if hasattr(
            user32, "GetDeviceCaps") else 96
        if dpi and dpi != 96:
            f = dpi / 96.0
            x, y, w, h = rc
            # physical -> virtual inverse scale
            return (int(x / f), int(y / f),
                    int(w / f), int(h / f))
    except Exception:
        pass
    return tuple(rc)


def _apply_child_placement(app, rect):
    """Position a display-child window ON its assigned monitor rect
    (dan, 2026-12-16) — WINDOWED, never fullscreened. Deferred from
    create_window (window must exist and be mapped first). The window
    proves itself rendering in place; the ready-frame gate in render()
    then fullscreens it through the ONE canonical path
    (fullscreen_on_current) if that monitor was fullscreen at last
    close. Spawn and rebuild use this identical path."""
    win = getattr(app, "win", None)
    if win is None:
        return
    try:
        x, y, w, h = [int(v) for v in _dpi_scaled_rect(rect)]
        if IS_WIN:
            hwnd = getattr(win, "_hwnd", None)
            if hwnd is not None:
                # SIZE the client to the monitor rect (child windows are
                # born monitor-sized already; re-assert) and MOVE so the
                # client lands on the rect origin. Windowed style kept.
                try:
                    user32 = _user32()
                    user32.SetWindowPos(
                        hwnd, 0, int(x), int(y), int(w), int(h),
                        SWP_NOZORDER)
                except Exception:
                    pass
                _sync_pyglet_size(win, max(320, w), max(240, h))
                print("[display] placement applied at %r (windowed)"
                      % ((x, y, w, h),), flush=True)
                return
        # non-win32 fallback: snap the rect to the SCREEN it lies on
        # (logical pixels) and move + resize over it. (Monitor-menu
        # wiring, 2026-12-16: supervisor rects come from win32 in
        # PHYSICAL px on Windows but from pyglet in LOGICAL points on
        # mac/linux — and a raw set_location/set_size with physical
        # coords on a Retina display sized the child 2x too big. The
        # containing screen's own x/y/width/height are already in the
        # right coordinate space for set_location/set_size.)
        try:
            scr = _screens() or []
            rx, ry, rw, rh = x, y, w, h
            for s in scr:
                if s.x <= x < s.x + s.width and s.y <= y < s.y + s.height:
                    rx, ry, rw, rh = (int(s.x), int(s.y),
                                      int(s.width), int(s.height))
                    break
            win.set_location(rx, ry)
            win.set_size(rw, rh)
        except Exception as e:
            print("[display] snap-to-screen failed, direct move: %s" % e)
            win.set_location(x, y)
            win.set_size(w, h)
        print("[display] moved onto rect %r (windowed)" % (rect,),
              flush=True)
    except Exception as e:
        print("[display] placement failed: %s" % e, flush=True)



def fullscreen_on_current(app):
    """Toggle MANUAL fullscreen on the monitor the window is ACTUALLY
    on, per win32 MonitorFromWindow. Style flip to WS_POPUP +
    MoveWindow over the monitor rect — NOT pyglet's set_fullscreen,
    which freezes its GL buffer at the pre-toggle size (the
    clipped-corner symptom) and guesses the wrong monitor under
    mixed-DPI. Windowed geometry is saved on entry and restored
    (deferred, re-clamped) on exit.

    DISPLAY CHILD SAFETY (dan, 2026-12-16): a child positioned by
    _apply_child_placement starts with NO pyglet fullscreen state, so
    pyglet's set_fullscreen(False) crashed it ("cannot unpack
    non-iterable NoneType: _windowed_size", observed on both children
    when clicking a child window). For children we restore the exact
    saved style/geometry instead and skip pyglet's path entirely."""
    # ---- child-window branch: never touch pyglet's set_fullscreen
    st_child = getattr(app, "_child_fs_restore", None)
    win = getattr(app, "win", None)
    if st_child is not None and IS_WIN:
        hwnd = getattr(win, "_hwnd", None)
        if hwnd is not None:
            _set_style(hwnd, st_child["style"])
            x, y, w, h = st_child["rect"]
            _force_cover(hwnd, type("R", (), {
                "left": x, "top": y,
                "right": x + w, "bottom": y + h})())
            try:
                win._fullscreen = False
            except Exception:
                pass
            app._child_fs_restore = None
            _menubar_hide(app, False)
            print("[display] exited child fullscreen to %dx%d@%d,%d"
                  % (w, h, x, y), flush=True)
            grid_record_fullscreen(app)
            return
    win = app.win
    hwnd = getattr(win, "_hwnd", None)
    going_full = not getattr(win, "_fullscreen", False)

    if going_full:
        entry = _monitor_of_hwnd(hwnd) if IS_WIN else None
        if entry is not None:
            rc = _rect_of(entry)
            app._fs_restore = {
                "style": _window_style(hwnd),
                "pos": list(win.get_location()),
                "size": list(win.get_size()),
                "monitor": current_monitor_name(app),
            }
        else:
            app._fs_restore = None
            rc = None

        if rc is not None:
            w = rc.right - rc.left
            h = rc.bottom - rc.top
            _set_style(hwnd, WS_POPUP | WS_VISIBLE)
            _force_cover(hwnd, rc)
            try:
                win._fullscreen = True
            except Exception:
                pass
            # macOS: auto-hide the menu bar so visuals own the screen
            # (restored on exit below; no-op off macOS).
            _menubar_hide(app, True)
            # Neutralize pyglet's child-view re-centering (option C):
            # with win._fullscreen set, pyglet's _update_view_location()
            # centers the child GL view in `win.screen`, which on win32
            # is the PRIMARY monitor's geometry — so any WM_SIZE/style
            # churn during fullscreen re-centers the view wrongly.
            # Shadowing it per-instance keeps our MoveWindow sizing as
            # the single source of truth.
            try:
                win._update_view_location = lambda *a, **k: None
            except Exception:
                pass
            # Update pyglet's cached size and notify listeners WITHOUT
            # pyglet's platform resize path (which fought the manual
            # MoveWindow and caused the sub-window artifacts).
            _sync_pyglet_size(win, max(320, int(w)), max(240, int(h)))
            # set_size() can grow the OUTER window beyond the monitor
            # (observed client 2576x1479 on a 2560x1440 monitor) because
            # it races the WS_POPUP flip; re-assert the exact cover after
            # the pin so both windows agree with the monitor rect.
            _force_cover(hwnd, rc)
            _sync_pyglet_size(win, w, h)
            app.win_geom["monitor"] = entry[1]
            print("[diag] manual fullscreen on %r %dx%d "
                  "(win size %r, fb %r)"
                  % (entry[1], w, h, win.get_size(),
                     win.get_framebuffer_size()))
            pyglet.clock.schedule_once(
                lambda dt: _diag_geometry(app, "fs t+0.2s"), 0.2)
            pyglet.clock.schedule_once(
                lambda dt: _diag_geometry(app, "fs t+2s"), 2.0)
            # Refresh-rate driven pacing decision AFTER the monitor
            # transition: apply_fps_limit() re-reads the real refresh
            # rate of the monitor we just moved to and re-issues the
            # vsync/pacer split. Without this a stale pre-transition
            # decision sticks (observed: vsync ON at readback=1 on a
            # 180Hz panel, main thread wedged in flip()'s swap).
            try:
                app.apply_fps_limit()
            except Exception as e:
                print("[diag] post-fullscreen apply_fps_limit "
                      "failed: %r" % (e,), flush=True)
        else:
            # win32 unavailable: pyglet fallback
            win.set_fullscreen(True)
    else:
        st = getattr(app, "_fs_restore", None)
        if st is not None and IS_WIN and hwnd is not None:
            if st.get("style") is not None:
                _set_style(hwnd, st["style"])
            try:
                win._fullscreen = False
            except Exception:
                pass
            # deferred: outside the draw dispatch, same reason as the
            # startup move (synchronous style/resize churn deadlocks)
            def _unfullscreen(dt):
                # Remove the _update_view_location shadow installed on
                # fullscreen entry: leaving it in place froze the child
                # GL view at the fullscreen size, so windowed mode
                # showed only a cropped corner of the frame.
                try:
                    del win._update_view_location
                except AttributeError:
                    pass
                _restore_windowed(app, hwnd, st)
                w, h = st["size"]
                _sync_pyglet_size(win, max(320, int(w)), max(240, int(h)))
                # pacing decision is per-geometry: re-apply after the
                # windowed restore (window may be back on a monitor
                # with a different refresh rate).
                try:
                    app.apply_fps_limit()
                except Exception as e:
                    print("[diag] post-unfullscreen apply_fps_limit "
                          "failed: %r" % (e,), flush=True)
                print("[diag] exited manual fullscreen")
            pyglet.clock.schedule_once(_unfullscreen, 0.1)
        else:
            win.set_fullscreen(False)
        # Leaving fullscreen (either path): restore the menu bar.
        _menubar_hide(app, False)
        app.win_geom["monitor"] = current_monitor_name(app)

    # PER-MONITOR FS RECORD (dan, 2026-12-16): every transition records
    # this monitor's state in the grid_fullscreen map (children report
    # to the master over IPC instead of writing settings).
    grid_record_fullscreen(app)

def _restore_windowed(app, hwnd, st):
    """Deferred windowed-geometry restore after leaving manual
    fullscreen. Re-clamps the saved position into its remembered
    monitor in case the topology changed while fullscreen."""
    w, h = st["size"]
    pos = st["pos"]
    entry = _resolve_saved_monitor(st.get("monitor"), pos, (w, h))
    if entry is not None:
        _measure_frame_offset(hwnd)
        rc = _rect_of(entry)
        # Skip the clamp when we're restoring to the SAME monitor we
        # fullscreened from: the position was valid on it moments ago,
        # and _clamp_into_rect's TITLE_STRIP/edge margins would push a
        # deliberately-near-top window down (observed: y=31 -> 71).
        cur = current_monitor_entry_name(hwnd)
        if cur != entry[1]:
            pos = _clamp_into_rect((max(320, int(w)), max(240, int(h))),
                                   pos, rc)
    # FRAME-RATCHET FIX (dan, 2026-12-16): st["size"] was captured
    # while WS_POPUP, where client == outer == the monitor rect.
    # Re-applying it to the restored OVERLAPPEDWINDOW adds the frame
    # inset AGAIN — every fullscreen exit grew the client by one
    # frame (+16x+39 observed: 2560x1440 -> 2576x1479 -> 2592x1518 ->
    # ...) until the title bar/border sat off-screen ("Etch has no
    # window border") and the repeated fs-toggle churn tripped
    # frame-time stalls. Clamp the saved size to the monitor rect
    # minus the measured frame, and write the clamped value BACK into
    # st["size"] so the caller's _sync_pyglet_size(st["size"]) and
    # any persist see the sane size too (mutating st breaks the
    # ratchet permanently).
    try:
        off_l, off_t = _PENDING_OFFSET
        if entry is not None:
            _maxw = max(320, (rc.right - rc.left) - 2 * off_l)
            _maxh = max(240, (rc.bottom - rc.top) - 2 * off_t)
        else:
            _maxw = max(320, int(w))
            _maxh = max(240, int(h))
        w = min(max(320, int(w)), _maxw)
        h = min(max(240, int(h)), _maxh)
        st["size"] = [w, h]
    except Exception:
        pass
    try:
        app.win.set_size(max(320, int(w)), max(240, int(h)))
    except Exception:
        pass
    _move_hwnd_to(hwnd, pos[0], pos[1])


def pick_monitor(name):
    """Resolve a monitor by saved name (used for restoring)."""
    if not name:
        return None
    for e in _win32_monitors():
        if e[1] == name or _entry_signature(e) == name:
            return e
    for s in _screens():
        if _safe_screen_name(s) == name:
            return s
    return None


# ------------------------------------------------------------------
# live window tracking: debounce + reconcile
# ------------------------------------------------------------------
def note_window_changed(app):
    """Called from on_move / on_resize: mark geometry dirty and set
    the persist deadline."""
    app._persist_pending = True
    app.win_geom["last_change"] = time.monotonic()


def reconcile_window(app):
    """Per-frame reconciliation: 1) apply the deferred startup move
    once, from a scheduler tick (NOT inside the draw dispatch — a
    synchronous cross-monitor SetWindowPos there deadlocks the
    message pump), revealing the window and taking keyboard focus via
    _focus_hwnd (ALT-tap + SetForegroundWindow; NO AttachThreadInput,
    which deadlocked); 2) pump mirror repaints; 3) catch OS-initiated
    moves; 4) flush the debounced settings write."""
    mirror_pump(app)
    pm = getattr(app, "_pending_move", None)
    if pm is not None:
        app._pending_move = None
        hwnd, fx, fy, dev = pm
        print("[diag] scheduling deferred move to %r at (%d, %d)"
              % (dev, fx, fy))

        def _apply_move(dt):
            print("[diag] applying deferred move to %r" % (dev,))
            ok = _move_hwnd_to(hwnd, fx, fy)
            print("[diag] deferred move %s"
                  % ("ok" if ok else "FAILED"))
            app.win_geom["monitor"] = current_monitor_entry_name(hwnd)
            app.win_geom["pos"] = list(app.win.get_location())
            app._persist_pending = True
            # reveal, then focus (ALT-tap variant: cannot deadlock)
            app.win.set_visible(True)
            got = _focus_hwnd(hwnd)
            print("[diag] focus after reveal: %s"
                  % ("ok" if got else "REFUSED"))
            if not got:
                pyglet.clock.schedule_once(
                    lambda dt2: _focus_hwnd(hwnd), 0.3)
                pyglet.clock.schedule_once(
                    lambda dt2: _focus_hwnd(hwnd), 1.0)

        pyglet.clock.schedule_once(_apply_move, 0.25)
    elif not app.win.visible and not getattr(app, "_quit_requested",
                                             False):
        # NO deferred move (non-Windows, or monitor unresolved):
        # nothing else will reveal the window — run() no longer calls
        # set_visible(True) (that regressed to showing the unready
        # white window during warm-up). Reveal here at the first
        # reconciled, rendered frame instead.
        # CLOSE-POP FIX (2026-12-13): after the X button (or menu
        # quit), on_window_close hides the window and sets
        # _quit_requested, but the event loop still services a few
        # frames before shutdown. Without this guard each of those
        # frames re-revealed the window — observed as the window
        # instantly popping back open after close.
        app.win.set_visible(True)
        print("[diag] window revealed (no deferred move)")

    try:
        pos = tuple(app.win.get_location())
        size = tuple(app.win.get_size())
    except Exception:
        return
    g = app.win_geom
    changed = (pos != g.get("pos")) or (size != g.get("size"))
    if changed:
        g["pos"], g["size"] = pos, size
        g["last_change"] = time.monotonic()
        g["monitor"] = current_monitor_name(app)
        app._persist_pending = True

    if app._persist_pending and \
            time.monotonic() - g["last_change"] >= PERSIST_DELAY:
        app._persist_pending = False
        persist_state(app)


def extent(app):
    """Half-extents of the shader's centered coordinate system:
    uv = v_uv - 0.5 with x scaled by aspect => x in [-hw, hw],
    y in [-0.5, 0.5]."""
    w, h = app.win.get_framebuffer_size()
    return (0.5 * w / h, 0.5)


# ------------------------------------------------------------------
# feedback FBO factory
# ------------------------------------------------------------------
def make_fbo(ctx, w, h):
    """Float RGBA FBO: RGB stores color, A stores the pixel's birth
    time (seconds since app start) used by the etch scene for
    per-pixel lifetime fades. Float is required — byte textures would
    quantize the timestamp too coarsely and saturate after 255s."""
    tex = ctx.texture((w, h), 4, dtype="f4")
    tex.filter = (moderngl.LINEAR, moderngl.LINEAR)
    fbo = ctx.framebuffer(color_attachments=[tex])
    fbo.clear(0.0, 0.0, 0.0, 0.0)
    return fbo


# ------------------------------------------------------------------
# app-state persistence
# ------------------------------------------------------------------
def persist_state(app, final=False):
    """Snapshot window geometry, monitor, mirrors, HUD flag, last
    visualization and channel amounts into settings.json.

    DISPLAY CHILDREN NEVER WRITE (dan, 2026-12-16): the sole-writer
    guard used to live only on App.persist_state, but load_index and
    config-apply call THIS module function directly — so every child
    wrote settings.json on every scene switch, racing the master and
    poisoning it with the child's geometry (observed: a 5120x2160
    window_size saved by a child fullscreened on a 5K monitor; the
    master then restored that size and the GL view mismatched its
    2560x1440 monitor — the fullscreen glitch).

    Exit-safe: on final=True the pyglet window may already be
    destroyed (live reads return [0,0]/''), so the reconciler-tracked
    win_geom state is used instead. Mid-session persists still read
    live values (authoritative at that moment)."""
    if getattr(app, "display_child", None) is not None:
        return
    try:
        g = app.win_geom
        if final:
            pos = list(g.get("pos") or [])
            size = list(g.get("size") or [])
            monitor = g.get("monitor") or ""
            fullscreen = is_fullscreen(app) if app.win else False
        else:
            pos = list(app.win.get_location())
            size = list(app.win.get_size())
            monitor = current_monitor_name(app)
            fullscreen = is_fullscreen(app)

        if fullscreen:
            # Keep the LAST WINDOWED position instead of wiping it:
            # writing None here made the next launch fall back to the
            # DEFAULT_WINDOW_POS (observed: relaunch from fullscreen
            # opened at (100,100)). Live fullscreen coords are never a
            # valid windowed position, so we simply don't overwrite.
            pos = list(app.settings.get("window_pos")
                       or DEFAULT_WINDOW_POS)
        geom = {
            "window_size": size,
            "window_pos": pos,
            "fullscreen": fullscreen,
            "monitor": monitor,
            "mirrors": sorted(active_mirror_names(app)),
            "show_hud": bool(app.show_hud),
            "channel_amounts": list(app.channel_amounts),
        }
        fn = None
        if app.current_path:
            fn = os.path.basename(app.current_path)
        elif app.lib.files and app.vis_index < len(app.lib.files):
            fn = os.path.basename(app.lib.files[app.vis_index][0])
        if fn:
            geom["last_visualization"] = fn
        # QUIET BY DEFAULT (dan, 2026-12-16): this fired on every
        # debounced geometry persist and flooded the console; now only
        # with DAZZLE_VERBOSE=1 (or the final at-exit write, which can
        # matter during shutdown debugging).
        if final or os.environ.get("DAZZLE_VERBOSE"):
            print("[diag] persist%s: pos=%r size=%r fullscreen=%r monitor=%r"
                  % ("(final)" if final else "", pos, size, fullscreen,
                     monitor))
        app.settings.update(geom)
        save_settings(app.settings)
    except Exception as e:
        if final:
            print("Settings save failed on exit: %s" % e)

# ==================================================================
# GDI mirror subsystem
# A true second-window mirror without GL context sharing: pyglet's
# win32 backend cannot serve one context to two canvases, so the
# mirror window is created with plain win32 (RegisterClassW /
# CreateWindowExW), is never GL-bound, and is painted by copying the
# master's presented framebuffer with SetDIBitsToDevice. ONE tex.read()
# per frame serves all mirrors at the master's full frame rate; the
# RGBA->BGRA swap is a single bytearray stride pass.
# ==================================================================

def active_mirror_names(app):
    """Device names currently mirrored."""
    return list(getattr(app, "mirrors", {}).keys())


if IS_WIN:
    _kernel32 = ctypes.windll.kernel32
    _gdi32 = ctypes.windll.gdi32
    _user32_global = ctypes.windll.user32

    # exact prototypes: without argtypes ctypes guesses argument
    # widths, which produced the OverflowError in the wndproc and
    # misread the ATOM return of RegisterClassW
    _user32_global.CreateWindowExW.argtypes = [
        wintypes.DWORD, wintypes.ATOM, wintypes.LPCWSTR, wintypes.DWORD,
        ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
        ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]
    _user32_global.CreateWindowExW.restype = ctypes.c_void_p
    _user32_global.RegisterClassW.argtypes = [ctypes.c_void_p]
    _user32_global.RegisterClassW.restype = ctypes.c_ushort  # ATOM: 16-bit
    _user32_global.DefWindowProcW.argtypes = [
        ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_ssize_t]
    _user32_global.DefWindowProcW.restype = ctypes.c_ssize_t
    ctypes.windll.kernel32.GetModuleHandleW.restype = ctypes.c_void_p

    class BITMAPINFOHEADER(ctypes.Structure):
        _fields_ = [
            ("biSize", wintypes.DWORD),
            ("biWidth", wintypes.LONG),
            ("biHeight", wintypes.LONG),
            ("biPlanes", wintypes.WORD),
            ("biBitCount", wintypes.WORD),
            ("biCompression", wintypes.DWORD),
            ("biSizeImage", wintypes.DWORD),
            ("biXPelsPerMeter", wintypes.LONG),
            ("biYPelsPerMeter", wintypes.LONG),
            ("biClrUsed", wintypes.DWORD),
            ("biClrImportant", wintypes.DWORD),
        ]

    class BITMAPINFO(ctypes.Structure):
        class _BMIH_UNION(ctypes.Union):
            _fields_ = [("bmiHeader", BITMAPINFOHEADER),
                        ("bmiColors", wintypes.DWORD * 3)]
        _anonymous_ = ("u",)
        _fields_ = [("u", _BMIH_UNION)]

    # LRESULT is pointer-width SIGNED; wparam pointer-width UNSIGNED
    WNDPROC = ctypes.WINFUNCTYPE(
        ctypes.c_ssize_t, ctypes.c_void_p, ctypes.c_uint,
        ctypes.c_size_t, ctypes.c_ssize_t)

    class WNDCLASSW(ctypes.Structure):
        _fields_ = [
            ("style", ctypes.c_uint),
            ("lpfnWndProc", WNDPROC),
            ("cbClsExtra", ctypes.c_int),
            ("cbWndExtra", ctypes.c_int),
            ("hInstance", ctypes.c_void_p),
            ("hIcon", ctypes.c_void_p),
            ("hCursor", ctypes.c_void_p),
            ("hbrBackground", ctypes.c_void_p),
            ("lpszMenuName", wintypes.LPCWSTR),
            ("lpszClassName", wintypes.LPCWSTR),
        ]


def _register_mirror_class():
    """Register the mirror window class once per process. The wndproc
    defers to DefWindowProcW with exact pointer-width types."""
    global _MIRROR_CLASS_ATOM
    if not IS_WIN or _MIRROR_CLASS_ATOM is not None:
        return _MIRROR_CLASS_ATOM
    user32 = _user32()
    kernel32 = ctypes.windll.kernel32

    @WNDPROC
    def _proc(hwnd, msg, wparam, lparam):
        try:
            return user32.DefWindowProcW(hwnd, msg, wparam, lparam)
        except Exception:
            return 0

    wc = WNDCLASSW()
    wc.style = 0
    wc.lpfnWndProc = _proc
    wc.hInstance = kernel32.GetModuleHandleW(None)
    wc.hbrBackground = None
    wc.lpszClassName = _MIRROR_CLASS_NAME
    res = user32.RegisterClassW(ctypes.byref(wc))
    _MIRROR_CLASS_ATOM = res if res else None
    if _MIRROR_CLASS_ATOM is None:
        print("[diag] mirror: RegisterClassW failed (err=%d)"
              % kernel32.GetLastError())
    _register_mirror_class._keepalive = _proc
    return _MIRROR_CLASS_ATOM


def _create_popup_window(title, x, y, w, h):
    """Borderless topmost no-activate popup window at physical pixel
    coords. Returns hwnd or None. WS_EX_TOOLWINDOW keeps it out of
    Alt-Tab and off the taskbar; WS_EX_NOACTIVATE means it can never
    steal keyboard focus from the master."""
    if not IS_WIN:
        return None
    user32 = _user32()
    kernel32 = ctypes.windll.kernel32
    atom = _register_mirror_class()
    if not atom:
        return None
    WS_POPUP_UI = 0x80000000
    WS_EX_TOOLWINDOW = 0x00000080
    WS_EX_TOPMOST = 0x00000008
    WS_EX_NOACTIVATE = 0x08000000
    hwnd = user32.CreateWindowExW(
        WS_EX_TOOLWINDOW | WS_EX_TOPMOST | WS_EX_NOACTIVATE,
        atom, title, WS_POPUP_UI,
        int(x), int(y), int(w), int(h),
        None, None, kernel32.GetModuleHandleW(None), None)
    if not hwnd:
        print("[diag] mirror: CreateWindowExW failed (err=%d)"
              % kernel32.GetLastError())
        return None
    user32.SetWindowPos(hwnd, HWND_TOPMOST, 0, 0, 0, 0,
                        SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE
                        | SWP_SHOWWINDOW)
    return hwnd


def _gdi_blit(hwnd, data, img_w, img_h):
    """Paint BGRA byte data (rows bottom-up, like GL) over the whole
    window with SetDIBitsToDevice. No stretching: the mirror covers
    the monitor exactly; aspect mismatch is clipped by GDI."""
    if not IS_WIN or hwnd is None:
        return False
    user32 = _user32()
    hdc = user32.GetDC(hwnd)
    if not hdc:
        return False
    try:
        bmi = BITMAPINFO()
        bmi.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
        bmi.bmiHeader.biWidth = int(img_w)
        bmi.bmiHeader.biHeight = int(img_h)   # positive = bottom-up
        bmi.bmiHeader.biPlanes = 1
        bmi.bmiHeader.biBitCount = 32
        bmi.bmiHeader.biCompression = BI_RGB
        bmi.bmiHeader.biSizeImage = int(img_w) * int(img_h) * 4
        buf = (ctypes.c_char * len(data)).from_buffer_copy(data)
        ok = user32.SetDIBitsToDevice(
            hdc, 0, 0, int(img_w), int(img_h), 0, 0,
            0, int(img_h), buf, ctypes.byref(bmi), DIB_RGB_COLORS)
        return bool(ok)
    except Exception:
        return False
    finally:
        user32.ReleaseDC(hwnd, hdc)


def create_mirror_window(app, device_name):
    """GL-free mirror of the master's presented frame on the named
    monitor. Returns a handle dict or None."""
    entry = None
    for e in _win32_monitors():
        if e[1] == device_name:
            entry = e
            break
    if entry is None:
        print("[diag] mirror: monitor %r not found" % device_name)
        return None

    rc = _rect_of(entry)
    w = rc.right - rc.left
    h = rc.bottom - rc.top
    hwnd = _create_popup_window(APP_TITLE, rc.left, rc.top, w, h)
    if hwnd is None:
        return None

    print("[diag] GDI mirror created for %r (%dx%d)" % (device_name, w, h))
    return {
        "hwnd": hwnd,
        "device": device_name,
        "w": w,
        "h": h,
    }


def mirror_close(app, device_name):
    """Close one mirror window by device name."""
    mirrors = getattr(app, "mirrors", {})
    handle = mirrors.pop(device_name, None)
    if handle is not None and IS_WIN:
        _user32().DestroyWindow(handle["hwnd"])
        print("[diag] mirror closed: %r" % device_name)


def mirror_pump(app):
    """Call once per frame from reconcile_window: repaint every mirror
    from the master's last presented texture. ONE tex.read() per frame
    is shared by all mirrors and runs at the master's FULL frame rate —
    the readback is the only GL sync; the GDI paint is a plain RAM
    blit. tex.read() executes in the master's still-current GL context
    at the END of App.render."""
    mirrors = getattr(app, "mirrors", {})
    if not mirrors:
        return
    tex = getattr(app, "last_present_tex", None)
    if tex is None:
        return
    try:
        raw = tex.read()               # RGBA bytes, bottom-up rows
    except Exception as e:
        print("[diag] mirror readback failed: %s" % e)
        return
    # RGBA -> BGRA for GDI in one strided pass over a writable buffer.
    # RHS slice reads are copies, so the swap cannot alias.
    bgra = bytearray(raw)
    bgra[0::4], bgra[2::4] = bgra[2::4], bgra[0::4]
    del raw
    for dev, handle in mirrors.items():
        try:
            _gdi_blit(handle["hwnd"], bgra, tex.width, tex.height)
        except Exception as e:
            print("[diag] mirror paint failed (%r): %s" % (dev, e))


def toggle_mirror(app, device_name=None):
    """Toggle a mirror on the given monitor. Default target: the first
    monitor that isn't the main window's. Idempotent per monitor."""
    if not hasattr(app, "mirrors"):
        app.mirrors = {}

    if device_name is None:
        main_dev = current_monitor_name(app)
        for e in _win32_monitors():
            if e[1] != main_dev:
                device_name = e[1]
                break
        if device_name is None:
            return   # single monitor: nothing to mirror onto

    if device_name in app.mirrors:
        mirror_close(app, device_name)
        app.preset_toast("MIRROR OFF")
    else:
        handle = create_mirror_window(app, device_name)
        if handle is not None:
            app.mirrors[device_name] = handle
            app.preset_toast("MIRROR: %s"
                             % device_name.rsplit("\\", 1)[-1])
        persist_state(app)


# ==================================================================
# Launch splash: a small always-on-bottom window showing the dazzle
# logo in the bottom-left corner of the PRIMARY screen while the GL
# app warms up. Pure win32+GDI, no GL context, painted once from the
# bundled icon PNG at native size. Closed by splash_dismiss().
# ==================================================================

                          # too fast to see the splash at all)

def _load_png_rgba(path):
    """Decode a PNG to (bytes, w, h) of STRAIGHT RGBA, top-down rows,
    using only the stdlib (zlib + manual unfilter). Immune to the
    pyglet decoder's byte-order/alpha quirks that caused the Windows
    splash to render with a black background."""
    import struct
    import zlib as _z
    with open(path, "rb") as f:
        raw = f.read()
    assert raw[:8] == b"\x89PNG\r\n\x1a\n"
    pos, idat, w, h, depth, ctype = 8, [], 0, 0, 8, 6
    while pos < len(raw):
        ln = struct.unpack(">I", raw[pos:pos + 4])[0]
        typ = raw[pos + 4:pos + 8]
        body = raw[pos + 8:pos + 8 + ln]
        if typ == b"IHDR":
            w, h, depth, ctype = struct.unpack(">IIBB",
                                               body[:10])
        elif typ == b"IDAT":
            idat.append(body)
        elif typ == b"IEND":
            break
        pos += 12 + ln
    assert depth == 8 and ctype == 6, \
        "splash PNG must be 8-bit RGBA (is depth=%d ctype=%d)" \
        % (depth, ctype)
    stride = w * 4
    data = _z.decompress(b"".join(idat))
    # undo per-row PNG filters
    out = bytearray(stride * h)
    prev = bytearray(stride)
    p = 0
    for y in range(h):
        ft = data[p]; p += 1
        row = bytearray(data[p:p + stride]); p += stride
        if ft == 1:      # Sub
            for i in range(4, stride):
                row[i] = (row[i] + row[i - 4]) & 0xFF
        elif ft == 2:    # Up
            for i in range(stride):
                row[i] = (row[i] + prev[i]) & 0xFF
        elif ft == 3:    # Average
            for i in range(stride):
                a = row[i - 4] if i >= 4 else 0
                row[i] = (row[i] + ((a + prev[i]) >> 1)) & 0xFF
        elif ft == 4:    # Paeth
            for i in range(stride):
                a = row[i - 4] if i >= 4 else 0
                b = prev[i]
                c = prev[i - 4] if i >= 4 else 0
                pa = abs(b - c); pb = abs(a - c); pc = abs(a + b - 2 * c)
                pr = a if (pa <= pb and pa <= pc) else \
                     (b if pb <= pc else c)
                row[i] = (row[i] + pr) & 0xFF
        out[y * stride:(y + 1) * stride] = row
        prev = row
    return bytes(out), w, h


def grid_ready_fullscreen(app):
    """READY-FRAME FULLSCREEN (dan, 2026-12-16): called once per window
    after ~5 successfully presented frames. Fullscreens THIS window via
    the ONE canonical path (fullscreen_on_current) — but only when the
    monitor it sits on was fullscreen at last close. Windows never
    launch into fullscreen anymore; they prove themselves windowed
    first. The per-monitor fullscreen state lives in settings under
    'grid_fullscreen': {ordinal: true/false}, maintained by the master
    (children report via IPC; they can't persist)."""
    try:
        from .roles import display_ordinal
        ord_ = display_ordinal() or 0
        if not ord_ and os.environ.get("DAZZLE_GRID_MASTER") == "1":
            ord_ = 1
        if not ord_:
            # non-grid window: legacy behavior — the saved flat flag
            if app.settings.get("fullscreen", False):
                fullscreen_on_current(app)
            return
        # RESPAWN FS OVERRIDE (dan, 2026-12-16): a WATCHDOG-respawned
        # child carries its true pre-death fullscreen state via env
        # (DAZZLE_RESPAWN_FS_<ordinal>, set by Supervisor._respawn from
        # the last heartbeat report). It takes priority over the
        # persisted grid_fullscreen map, which can go stale between a
        # window state change and the next persist (observed: a
        # windowed display stall-respawned into fullscreen from a
        # stale map). Fresh launches / deliberate rebuilds never set
        # the var, so they keep the map-driven behavior.
        env_fs = os.environ.get("DAZZLE_RESPAWN_FS_%d" % ord_)
        if env_fs is not None:
            want = env_fs == "1"
            print("[grid] ready-fullscreen ordinal %d -> %s "
                  "(respawn override)" % (ord_, "fullscreen"
                                         if want else "windowed"),
                  flush=True)
        else:
            want = _grid_fullscreen_map(app).get(ord_, False)
            print("[grid] ready-fullscreen ordinal %d -> %s"
                  % (ord_, "fullscreen" if want else "windowed"),
                  flush=True)
        if want:
            fullscreen_on_current(app)
    except Exception as e:
        print("[grid] ready-fullscreen failed: %s" % e, flush=True)


def _grid_fullscreen_map(app):
    m = app.settings.get("grid_fullscreen")
    return m if isinstance(m, dict) else {}


def grid_record_fullscreen(app):
    """Record THIS window's current fullscreen state into the
    per-monitor map. Master: writes the map into settings.json (children
    call this locally and report over IPC instead). Fires on every
    fullscreen transition — see fullscreen_on_current / child 'fs'
    report handler."""
    try:
        from .roles import display_ordinal, is_display
        ord_ = display_ordinal() or 0
        if not ord_ and os.environ.get("DAZZLE_GRID_MASTER") == "1":
            ord_ = 1
        if not ord_:
            # non-grid: keep the legacy flat flag meaningful
            app.settings["fullscreen"] = is_fullscreen(app)
            return
        m = _grid_fullscreen_map(app)
        m[str(ord_) if not isinstance(ord_, int) else ord_] = \
            bool(is_fullscreen(app))
        app.settings["grid_fullscreen"] = m
        if not is_display():
            persist_state(app)
    except Exception as e:
        print("[grid] record fullscreen failed: %s" % e, flush=True)


def force_kill_display_children():
    """LAST-RESORT display-child sweep (dan, 2026-12-16): kill any
    leftover dazzle display-child PROCESSES by command line, for
    exit paths that never reach the ordered supervisor stop (forced
    exit after a wedged render loop, unhandled crash). Windows: CIM
    query for python processes running main.py as a display child.
    Never raises; best-effort by design."""
    if not IS_WIN:
        return
    try:
        ps_cmd = (
            "Get-CimInstance Win32_Process "
            "-Filter \"Name='python.exe'\" |"
            " Where-Object { $_.CommandLine -like '*main.py*' "
            "-and $_.CommandLine -notlike "
            "'*--multiprocessing-fork*' } |"
            " ForEach-Object {"
            "  $p=$_;"
            "  $par=Get-CimInstance Win32_Process "
            "-Filter \"ProcessId=$($p.ParentProcessId)\";"
            "  if (-not $par) { Stop-Process -Id $p.ProcessId -Force "
            "-ErrorAction SilentlyContinue; "
            "Write-Output $p.ProcessId }"
            " }"
        )
        subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive",
             "-Command", ps_cmd],
            capture_output=True, text=True, timeout=5.0,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except Exception:
        pass


def splash_show():
    """Show the white dazzle logo as a PER-PIXEL TRANSPARENT splash in
    the primary's bottom-left. Layered window + UpdateLayeredWindow:
    alpha from the PNG is honored exactly (transparent stays see-
    through), no background panel is painted, and GDI's alpha-ignoring
    blit path is avoided entirely."""
    global _SPLASH_HWND, _SPLASH_STATE, _SPLASH_SHOWN_AT
    if not IS_WIN:
        return
    if _SPLASH_HWND is not None:
        return    # already up (main.py may show it before app import)
    try:
        atom = _register_mirror_class()
        if not atom:
            return
        entry = None
        for e in _win32_monitors():
            if _entry_primary(e):
                entry = e
                break
        if entry is None:
            return
        rc = _rect_of(entry)

        # SINGLE-INSTANCE GUARD (dan, 2026-12-16): worker processes
        # re-execute main.py and each raised their OWN splash at the
        # same coords (two "[diag] splash shown" lines in the log) —
        # the survivor then belonged to a worker with no render loop,
        # so only the 6s self-timer ever dismissed it. A named mutex
        # makes every later process skip silently.
        _k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        _k32.CreateMutexW(None, False, "dazzle_splash_mutex")
        if ctypes.get_last_error() == 183:   # ERROR_ALREADY_EXISTS
            print("[diag] splash skipped (another process owns it)")
            return
        logo_rgba, iw, ih = _load_png_rgba(SPLASH_PATH)
        arr = bytearray(logo_rgba)
        # NOTE (dan, 2026-12-16): the old pyglet-based decode needed
        # per-machine _SPLASH_SWAP_RB / _SPLASH_FLIP_Y guess flags and
        # produced an OPAQUE (black) background when the backend
        # returned wrong byte order / alpha. The stdlib decoder above
        # returns exact RGBA, top-down rows, so neither flag applies.
        # UpdateLayeredWindow wants PREMULTIPLIED alpha
        premul = bytearray(len(arr))
        for i in range(iw * ih):
            j = i * 4
            a = arr[j + 3]
            premul[j]     = (arr[j] * a) // 255
            premul[j + 1] = (arr[j + 1] * a) // 255
            premul[j + 2] = (arr[j + 2] * a) // 255
            premul[j + 3] = a
        logo = (bytes(premul), iw, ih)

        # scale: height _SPLASH_H, width from aspect
        disp_h = _SPLASH_H
        disp_w = int(round(iw * disp_h / ih))
        x = rc.left + 20
        y = rc.bottom - disp_h - 60          # above taskbar
        hwnd = _create_popup_window("dazzle", x, y, disp_w, disp_h)
        if not hwnd:
            return
        # re-style as layered (creation doesn't set the ex-style)
        GWL_EXSTYLE = -20
        WS_EX_LAYERED = 0x00080000
        user32 = _user32()
        ex = user32.GetWindowLongPtrW(hwnd, GWL_EXSTYLE)
        user32.SetWindowLongPtrW(hwnd, GWL_EXSTYLE,
                                 ex | WS_EX_LAYERED)
        _SPLASH_HWND = hwnd
        _SPLASH_STATE = {"x": x, "y": y,
                         "w": disp_w, "h": disp_h, "logo": logo,
                         "iw": iw, "ih": ih}


        _SPLASH_SHOWN_AT = time.monotonic()
        user32.ShowWindow(hwnd, _SW_SHOWNOACTIVATE)
        _splash_paint()
        # EARLY-FRAME REPAINTS (dan, 2026-12-16): main.py now calls
        # splash_show() BEFORE dazzle.app is imported, so pyglet's
        # clock may not even exist yet and the ULW surface can be
        # clobbered by window-class erasure until the first paints
        # below land. Schedule several early repaints (previously 3
        # spread over 0.25s only) plus a timed self-dismiss fallback
        # so a render-loop stall can NEVER wedge the logo on screen:
        # the splash dismisses itself _SPLASH_MAX_SECS after show,
        # regardless of app state.
        import pyglet as _pg
        for _d in (0.0, 0.05, 0.25, 0.6, 1.2):
            _pg.clock.schedule_once(lambda dt: _splash_paint(), _d)
        def _self_dismiss(dt):
            global _SPLASH_HWND, _SPLASH_STATE
            if _SPLASH_HWND is not None:
                try:
                    _user32().DestroyWindow(_SPLASH_HWND)
                except Exception:
                    pass
                _SPLASH_HWND = None
                _SPLASH_STATE = None
                print("[diag] splash dismissed (self-timer)")
        _pg.clock.schedule_once(_self_dismiss, _SPLASH_MAX_SECS)
        print("[diag] splash shown at (%d, %d) %dx%d (logo %dx%d)"
              % (x, y, disp_w, disp_h, iw, ih))
    except Exception as e:
        print("[diag] splash_show failed: %s" % e)




def splash_dismiss():
    """Close the splash, never before _SPLASH_MIN_SECS has elapsed.
    Called on the master's first drawn frame; safe to call anytime."""
    global _SPLASH_HWND, _SPLASH_STATE, _SPLASH_SHOWN_AT
    if _SPLASH_HWND is None or not IS_WIN:
        _SPLASH_HWND = None
        _SPLASH_STATE = None
        return
    elapsed = time.monotonic() - _SPLASH_SHOWN_AT
    if elapsed < _SPLASH_MIN_SECS:
        delay = _SPLASH_MIN_SECS - elapsed

        def _late_close(dt):
            global _SPLASH_HWND, _SPLASH_STATE
            if _SPLASH_HWND is not None:
                try:
                    _user32().DestroyWindow(_SPLASH_HWND)
                except Exception:
                    pass
                print("[diag] splash dismissed (min-time)")
            _SPLASH_HWND = None
            _SPLASH_STATE = None

        pyglet.clock.schedule_once(_late_close, delay)
        return
    try:
        _user32().DestroyWindow(_SPLASH_HWND)
    except Exception:
        pass
    print("[diag] splash dismissed")
    _SPLASH_HWND = None
    _SPLASH_STATE = None




def _splash_paint():
    """Push the premultiplied logo into the layered window's surface.
    UpdateLayeredWindow honors per-pixel alpha; no WM_PAINT needed."""
    global _SPLASH_STATE
    if not IS_WIN or _SPLASH_HWND is None or _SPLASH_STATE is None:
        return
    user32 = _user32()
    gdi32 = ctypes.windll.gdi32
    if not hasattr(gdi32, "_layered_protos"):
        gdi32.CreateCompatibleDC.argtypes = [ctypes.c_void_p]
        gdi32.CreateCompatibleDC.restype = ctypes.c_void_p
        gdi32.DeleteDC.argtypes = [ctypes.c_void_p]
        gdi32.DeleteDC.restype = ctypes.c_int
        gdi32.CreateDIBSection.argtypes = [
            ctypes.c_void_p, ctypes.c_void_p, wintypes.UINT,
            ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p,
            wintypes.DWORD]
        gdi32.CreateDIBSection.restype = ctypes.c_void_p
        gdi32.SelectObject.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        gdi32.SelectObject.restype = ctypes.c_void_p
        gdi32.DeleteObject.argtypes = [ctypes.c_void_p]
        gdi32.DeleteObject.restype = ctypes.c_int
        user32.UpdateLayeredWindow.argtypes = [
            ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
            ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
            wintypes.COLORREF, ctypes.c_void_p, wintypes.DWORD]
        user32.UpdateLayeredWindow.restype = ctypes.c_int
        gdi32._layered_protos = True
    hwnd = _SPLASH_HWND
    st = _SPLASH_STATE
    try:
        idata, dw, dh = st["logo"]
        bmi = BITMAPINFO()
        bmi.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
        bmi.bmiHeader.biWidth = dw
        bmi.bmiHeader.biHeight = -dh       # NEGATIVE = top-down rows
        bmi.bmiHeader.biPlanes = 1
        bmi.bmiHeader.biBitCount = 32
        bmi.bmiHeader.biCompression = bi_RGB = BI_RGB
        bmi.bmiHeader.biSizeImage = dw * dh * 4

        pvbits = ctypes.c_void_p()
        hdc_screen = user32.GetDC(None)
        memdc = gdi32.CreateCompatibleDC(hdc_screen)
        hbm = gdi32.CreateDIBSection(hdc_screen, ctypes.byref(bmi),
                                     DIB_RGB_COLORS,
                                     ctypes.byref(pvbits), None, 0)
        gdi32.SelectObject(memdc, hbm)
        if pvbits.value:
            ctypes.memmove(pvbits, idata, len(idata))
        size = wintypes.SIZE(dw, dh)
        src_pt = wintypes.POINT(0, 0)
        dst_pt = wintypes.POINT(st.get("x", 0), st.get("y", 0))
        blend = BLENDFUNCTION()
        blend.BlendOp = 0            # AC_SRC_OVER
        blend.SourceConstantAlpha = 255
        blend.AlphaFormat = 1        # AC_SRC_ALPHA
        ok = user32.UpdateLayeredWindow(
            hwnd, hdc_screen, ctypes.byref(dst_pt), ctypes.byref(size),
            memdc, ctypes.byref(src_pt), 0, ctypes.byref(blend),
            2)                       # ULW_ALPHA
        gdi32.DeleteObject(hbm)
        gdi32.DeleteDC(memdc)
        user32.ReleaseDC(None, hdc_screen)
        if not ok:
            print("[diag] splash ULW failed err=%d"
                  % ctypes.windll.kernel32.GetLastError())
    except Exception as e:
        print("[diag] splash paint failed: %s" % e)