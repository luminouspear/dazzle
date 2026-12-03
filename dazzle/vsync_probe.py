# vsync_probe.py
# Standalone diagnostic: (1) true monitor refresh rates from Win32,
# (2) whether the GL driver honors and reports swap-interval changes.
# Run:  python -m dazzle.vsync_probe
# No dependency on dazzle's app state; safe to run any time.
#
# NOTE: all Win32 structures are defined explicitly here —
# ctypes.wintypes does not carry DEVMODEW / DISPLAY_DEVICEW on every
# Python build, so we never import from it.

import ctypes
import sys

# ------------------------------------------------------------------
# Win32 structures (explicit, matching wingdi.h layouts)
# ------------------------------------------------------------------

DWORD = ctypes.c_ulong

class POINTL(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]

# display-mode variant of the DEVMODEW union (this is the branch the
# OS actually fills for display modes)
class _DevmodeDisplay(ctypes.Structure):
    _fields_ = [
        ("dmPosition", POINTL),
        ("dmDisplayOrientation", DWORD),
        ("dmDisplayFixedOutput", DWORD),
    ]

# printer-mode union inside DEVMODEW: 8 SHORTs total on 32/64-bit
# Windows (dmOrientation..dmPrintQuality), OR a POINTL position plus
# display orientation fields. Declaring the full 8-SHORT width keeps
# every later field aligned.
class _DevmodeU(ctypes.Union):
    _fields_ = [
        ("printer", ctypes.c_short * 8),
        ("display", _DevmodeDisplay),
    ]

class DEVMODEW(ctypes.Structure):
    _fields_ = [
        ("dmDeviceName", ctypes.c_wchar * 32),
        ("dmSpecVersion", ctypes.c_ushort),
        ("dmDriverVersion", ctypes.c_ushort),
        ("dmSize", ctypes.c_ushort),
        ("dmDriverExtra", ctypes.c_ushort),
        ("dmFields", DWORD),
        ("u", _DevmodeU),
        ("dmColor", ctypes.c_short),
        ("dmDuplicate", ctypes.c_short),
        ("dmYResolution", ctypes.c_short),
        ("dmTTOption", ctypes.c_short),
        ("dmCollate", ctypes.c_short),
        ("dmFormName", ctypes.c_wchar * 32),
        ("dmLogPixels", ctypes.c_ushort),
        ("dmBitsPerPel", DWORD),
        ("dmPelsWidth", DWORD),
        ("dmPelsHeight", DWORD),
        ("dmDisplayFlags", DWORD),
        ("dmDisplayFrequency", DWORD),
        ("dmICMMethod", DWORD),
        ("dmICMIntent", DWORD),
        ("dmMediaType", DWORD),
        ("dmDitherType", DWORD),
        ("dmReserved1", DWORD),
        ("dmReserved2", DWORD),
        ("dmPanningWidth", DWORD),
        ("dmPanningHeight", DWORD),
    ]

class DISPLAY_DEVICEW(ctypes.Structure):
    _fields_ = [
        ("cb", DWORD),
        ("DeviceName", ctypes.c_wchar * 32),
        ("DeviceString", ctypes.c_wchar * 128),
        ("StateFlags", DWORD),
        ("DeviceID", ctypes.c_wchar * 128),
        ("DeviceKey", ctypes.c_wchar * 128),
    ]

user32 = ctypes.windll.user32

# explicit prototypes (also lets us pass None as LPCWSTR safely)
user32.EnumDisplayDevicesW.argtypes = [
    ctypes.c_wchar_p, DWORD, ctypes.POINTER(DISPLAY_DEVICEW), DWORD]
user32.EnumDisplaySettingsW.argtypes = [
    ctypes.c_wchar_p, DWORD, ctypes.POINTER(DEVMODEW)]

ENUM_CURRENT_SETTINGS = -1   # iModeNum: current display mode
ENUM_REGISTRY_SETTINGS = -2

# ------------------------------------------------------------------
# Part 1: monitor refresh rates, straight from the display driver
# ------------------------------------------------------------------

def _adapter_names():
    """All \\\\.\\DISPLAYn device names for active desktop adapters,
    via EnumDisplayDevicesW. Stable names, never 'stale' like
    pyglet's screen objects."""
    names = []
    i = 0
    while True:
        dd = DISPLAY_DEVICEW()
        dd.cb = ctypes.sizeof(dd)
        if not user32.EnumDisplayDevicesW(None, i, ctypes.byref(dd), 0):
            break
        if dd.StateFlags & 0x00000001:  # DISPLAY_DEVICE_ATTACHED_TO_DESKTOP
            names.append(dd.DeviceName)
        i += 1
    return names

def monitor_report():
    """Per-adapter current-mode info: device name, resolution, bpp,
    refresh rate (None when the driver reports 0/1 = 'default')."""
    out = []
    for dev in _adapter_names():
        dm = DEVMODEW()
        dm.dmSize = ctypes.sizeof(dm)
        if not user32.EnumDisplaySettingsW(
                dev, ENUM_CURRENT_SETTINGS, ctypes.byref(dm)):
            out.append({"device": dev, "error": "EnumDisplaySettings failed"})
            continue
        freq = int(dm.dmDisplayFrequency)
        plausible = freq > 1 and freq <= 1000
        out.append({
            "device": dev,
            "description": None,
            "resolution": "%dx%d" % (dm.dmPelsWidth, dm.dmPelsHeight),
            "bpp": int(dm.dmBitsPerPel),
            "hz": freq if plausible else None,
            "raw_hz": freq,
        })
        # attach the human-readable monitor/adapter description
        i = 0
        while True:
            dd = DISPLAY_DEVICEW()
            dd.cb = ctypes.sizeof(dd)
            if not user32.EnumDisplayDevicesW(dev, i, ctypes.byref(dd), 0):
                break
            if dd.StateFlags & 0x00000001:
                out[-1]["description"] = dd.DeviceString
            i += 1
    return out

# ------------------------------------------------------------------
# Part 2: does the GL driver actually honor swap-interval changes?
# ------------------------------------------------------------------

def vsync_report():
    """On a standalone GL context: read the driver's swap interval,
    set it to 1 / 0 / 1, read back each time."""
    import moderngl
    from pyglet import gl  # noqa: F401  (ensures WGL is initialized)

    ctx = moderngl.create_standalone_context()
    print("GL renderer: %s" % ctx.info.get("GL_RENDERER", "?"))

    opengl32 = ctypes.windll.opengl32
    print("hdc=%s hglrc=%s" % (opengl32.wglGetCurrentDC(),
                               opengl32.wglGetCurrentContext()))

    # CRITICAL: wglGetProcAddress returns a 64-bit pointer. Without a
    # restype, ctypes truncates it to 32-bit c_int and calling through
    # the truncated address faults (the access violation we hit).
    opengl32.wglGetProcAddress.restype = ctypes.c_void_p
    opengl32.wglGetProcAddress.argtypes = [ctypes.c_char_p]

    wglGetSwapIntervalEXT = None
    wglSwapIntervalEXT = None
    addr = opengl32.wglGetProcAddress(b"wglGetSwapIntervalEXT")
    if addr:
        wglGetSwapIntervalEXT = ctypes.WINFUNCTYPE(ctypes.c_int)(addr)
    addr = opengl32.wglGetProcAddress(b"wglSwapIntervalEXT")
    if addr:
        wglSwapIntervalEXT = ctypes.WINFUNCTYPE(
            ctypes.c_bool, ctypes.c_int)(addr)

    if wglGetSwapIntervalEXT is None or wglSwapIntervalEXT is None:
        print("[!] wglSwapIntervalEXT / wglGetSwapIntervalEXT unavailable "
              "on this driver/context")
        return

    print("initial swap interval: %d" % wglGetSwapIntervalEXT())
    for want in (1, 0, 1):
        ok = wglSwapIntervalEXT(want)
        got = wglGetSwapIntervalEXT()
        verdict = "OK" if got == want else "CLAMPED/IGNORED"
        print("set interval %d -> ok=%s, readback=%d  [%s]"
              % (want, ok, got, verdict))
    wglSwapIntervalEXT(1)   # restore sane default
    ctx.release()

def main():
    if not sys.platform.startswith("win"):
        print("This probe is Windows-specific.")
        return
    print("=== Monitor refresh rates (Win32 ground truth) ===")
    for m in monitor_report():
        print(m)
    print()
    print("=== Swap interval behavior on a fresh GL context ===")
    try:
        vsync_report()
    except Exception as e:
        print("[!] vsync probe failed: %r" % e)

if __name__ == "__main__":
    main()
