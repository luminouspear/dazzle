# dazzle/screenshots.py
# Screenshot capture: Ctrl+S (Windows/Linux) / Cmd+S (macOS) saves the
# currently presented frame (captured AFTER overlays/HUD draw, so the
# image includes the HUD, clock, toast, etc. exactly as shown) as a
# PNG in <project root>/screenshots/, named:
#     dazzle_screenshot_YYYYMMDD_0001.png
# with the index incrementing through the day (0002, 0003, ...) based
# on the highest index already on disk for today's date.
#
# The screen back buffer is 8-bit RGBA, so no float conversion is
# needed here — read, flip vertically (GL origin is bottom-left), and
# write. Output is written with a minimal built-in PNG encoder — no
# external imaging dependency.

import os
import re
import struct
import zlib
import datetime

import numpy as np

# Data root: DATA_DIR is the platform user-data root from constants.py
# (exe folder on Windows frozen, ~/Library/Application Support/dazzle
# on macOS, ~/.local/share/dazzle on Linux). Screenshots must NOT go
# inside the .app bundle — it is a sealed codesigned unit, and writes
# break the seal / are wiped on update.
from .constants import DATA_DIR

DIR_NAME = "screenshots"
PREFIX = "dazzle_screenshot_"

def _shots_dir():
    """DATA_DIR/screenshots, created on demand — beside settings.json
    on every platform."""
    path = os.path.join(DATA_DIR, DIR_NAME)
    os.makedirs(path, exist_ok=True)
    return path

def _next_path(directory):
    """Next free dazzle_screenshot_YYYYMMDD_NNNN.png for today,
    resuming after the highest index already saved today."""
    today = datetime.date.today().strftime("%Y%m%d")
    pat = re.compile(r"^" + PREFIX + today + r"_(\d{4})\.png$")
    highest = 0
    try:
        for name in os.listdir(directory):
            m = pat.match(name)
            if m:
                highest = max(highest, int(m.group(1)))
    except OSError:
        pass
    return os.path.join(
        directory, "%s%s_%04d.png" % (PREFIX, today, highest + 1))

def write_png(path, width, height, rgba):
    """Minimal PNG writer: 8-bit RGBA (color type 6), no per-row
    filtering, single zlib-compressed IDAT."""
    stride = width * 4
    rows = np.zeros((height, stride + 1), dtype=np.uint8)
    rows[:, 1:] = np.frombuffer(rgba, dtype=np.uint8).reshape(height, stride)
    raw = rows.tobytes()

    def chunk(tag, data):
        return (struct.pack(">I", len(data)) + tag + data
                + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    png = (b"\x89PNG\r\n\x1a\n"
           + chunk(b"IHDR", ihdr)
           + chunk(b"IDAT", zlib.compress(raw, 6))
           + chunk(b"IEND", b""))
    with open(path, "wb") as f:
        f.write(png)

def take_screenshot(app):
    """Read the window's back buffer (the fully composited frame:
    scene + global filter + overlays), flip vertically, and save as
    the next daily PNG. Called from app.render() AFTER the overlay
    pass, inside the GL context thread."""
    directory = _shots_dir()
    path = _next_path(directory)
    # Trust the actual framebuffer, not cached window geometry: on
    # Windows (fractional display scaling) get_framebuffer_size() can
    # lag the real back-buffer dimensions. The real (w, h) is the pair
    # nearest the reported geometry whose product equals the number of
    # pixels actually read back.
    data = app.ctx.screen.read(components=4, alignment=1)  # RGBA
    n_px = len(data) // 4
    fbw, fbh = app.win.get_framebuffer_size()
    if n_px == fbw * fbh:
        w, h = fbw, fbh
    else:
        # Size mismatch: reported geometry disagrees with the actual
        # back buffer (Windows fractional scaling lag). Log loudly —
        # silent guessing produced wrongly-strided PNGs — then pick
        # the divisor pair closest to the reported aspect ratio.
        print("[shot] back-buffer %d px != reported %dx%d — guessing "
              "dimensions" % (n_px, fbw, fbh), flush=True)
        candidates = []
        if fbh and n_px % fbh == 0:
            candidates.append((n_px // fbh, fbh))
        if fbw and n_px % fbw == 0:
            candidates.append((fbw, n_px // fbw))
        if not candidates:
            # Last resort: scan divisor pairs for the closest aspect
            # match to the reported geometry.
            ratio = fbw / fbh
            best = None
            h_c = 1
            while h_c * h_c <= n_px:
                if n_px % h_c == 0:
                    w_c = n_px // h_c
                    err = abs(w_c / h_c - ratio)
                    if best is None or err < best[0]:
                        best = (err, w_c, h_c)
                h_c += 1
            if best:
                candidates.append((best[1], best[2]))
        if candidates:
            w, h = min(candidates,
                       key=lambda wh: abs(wh[0] / wh[1] - fbw / fbh))
        else:
            w, h = fbw, fbh  # will fail; preserves the old error path
    arr = np.frombuffer(data, dtype=np.uint8).reshape(h, w, 4)
    arr = np.ascontiguousarray(arr[::-1])   # flip vertically for PNG;
    # .copy() semantics REQUIRED: frombuffer wraps the GL readback
    # read-only, and the alpha forcing below writes into the array.
    # Force opaque alpha. The back buffer's alpha channel after scene +
    # filter rendering is arbitrary (often near-zero); viewers that
    # honour alpha then composite their own background into the image,
    # manufacturing ghosting/striping that was never on screen.
    arr[..., 3] = 255
    write_png(path, w, h, arr.tobytes())
    app.preset_toast("SCREENSHOT SAVED")
    print("Screenshot saved: %s" % path, flush=True)
