# dazzle/fonts.py
# Registers bundled TTFs with pyglet BEFORE any Label is constructed.
# Called once from App.__init__ (first line — before editor/overlays).
#
# Also hosts the shared font-import diagnostics used by BOTH the editor
# font batch (here) and the clock font scan (clock.scan_fonts). Every
# registration attempt is logged as a record:
#     { source, file, stage, detail }
# where stage is one of:
#     "missing"   — the file simply wasn't found on disk (broken bundle,
#                   asset not picked up by packaging)
#     "register"  — pyglet.font.add_file() raised (unreadable/corrupt
#                   container, permissions)
#     "verify"    — the file registered fine but loading the family via
#                   FreeType failed, or the family name inside the file
#                   differs from what the caller expected
# At the end of each batch, print_font_report() prints a formatted
# summary to stdout so the user can see WHY fonts fell back.

import os
import pyglet

FONTS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                         "assets", "fonts")

_FONT_FILES = [
    "Roboto-Regular.ttf",          # sans still used for captions/title
    "Roboto-Bold.ttf",
    "SometypeMono-Regular.ttf",    # console rows, meters, values
    "SometypeMono-Medium.ttf",
    "SometypeMono-SemiBold.ttf",
    "SometypeMono-Bold.ttf",
]

_FONT_NAMES = ("Roboto", "Sometype Mono")

_loaded = False

# ------------- shared diagnostics (editor + clock fonts) -------------
_ISSUES = []       # list of dicts, shared across both font batches
_STATS = {}        # batch_tag -> {"attempted": n, "ok": n}

def _record(batch, source, path, stage, detail):
    _ISSUES.append({
        "batch": batch,          # "editor fonts" | "clock fonts"
        "source": source,        # "system" (bundled) | "user"
        "file": os.path.basename(path),
        "stage": stage,
        "detail": detail,
    })

def register_font_file(batch, source, path, expected_family=None):
    """Register one TTF/OTF with pyglet and diagnose the outcome.

    Returns the family name that should be used, or None on failure.
    If expected_family is given, a real pyglet.font.load() check is
    performed under that name (FreeType actually opening the face).
    """
    label = os.path.basename(path)
    if not os.path.isfile(path):
        _record(batch, source, path, "missing",
                "file not found on disk")
        return None
    try:
        size = os.path.getsize(path)
    except OSError as e:
        _record(batch, source, path, "register",
                "cannot stat file: %s" % e)
        return None
    if size == 0:
        _record(batch, source, path, "register",
                "file is 0 bytes (truncated download or bad copy?)")
        return None
    try:
        pyglet.font.add_file(path)
    except Exception as e:
        _record(batch, source, path, "register",
                "pyglet.font.add_file failed: %s" % e)
        return None
    if expected_family is not None:
        err = verify_family(expected_family)
        if err is not None:
            _record(batch, source, path, "verify", err)
            return None
    return expected_family

def verify_family(family, size=11):
    """Try to actually load a registered family. Returns None when the
    family resolves, otherwise a human-readable reason string."""
    try:
        pyglet.font.load(family, size=size)
        return None
    except Exception as e:
        msg = str(e)
        if "unknown font family" in msg.lower():
            return ("registered, but freetype doesn't know family "
                    "'%s' (internal name-table name may differ from "
                    "the filename)" % family)
        return "family '%s' failed to load: %s" % (family, msg)

def print_font_report(batch, attempted=None, ok=None):
    """Print a compact summary for one font batch. Counts may be passed
    in (clock scan does this); if omitted, uses load_editor_fonts's
    stored stats."""
    if attempted is None:
        stats = _STATS.get(batch, {"attempted": 0, "ok": 0})
        attempted, ok = stats["attempted"], stats["ok"]
    failed = attempted - ok
    issues = [i for i in _ISSUES if i["batch"] == batch]
    print("── font report [%s]: %d attempted, %d ok, %d failed ──"
          % (batch, attempted, ok, failed), flush=True)
    if not issues:
        return
    for i in issues:
        print("   FAIL [%s/%s] %s — %s: %s"
              % (i["source"], i["batch"], i["file"],
                 i["stage"], i["detail"]), flush=True)
    hints = []
    stages = {i["stage"] for i in issues}
    if "missing" in stages:
        hints.append("missing files → check that assets/fonts was "
                     "bundled correctly (packaging spec)")
    if "register" in stages:
        hints.append("registration failures → file unreadable, "
                     "corrupt, or 0-byte; try re-copying the font")
    if "verify" in stages:
        hints.append("verification failures → file registered but "
                     "FreeType rejected it, or the internal family "
                     "name doesn't match; the label falls back to the "
                     "system default")
    for h in hints:
        print("   HINT: %s" % h, flush=True)

# ------------- editor font batch -------------
def load_editor_fonts():
    global _loaded
    if _loaded:
        return
    _loaded = True
    BATCH = "editor fonts"
    attempted = 0
    ok = 0
    for fn in _FONT_FILES:
        path = os.path.join(FONTS_DIR, fn)
        attempted += 1
        # editor fonts ship under the file's own naming; the family is
        # known ahead of time, so we verify under it
        fam = fn.split("-")[0].replace("SometypeMono", "Sometype Mono")
        got = register_font_file(BATCH, "system", path,
                                 expected_family=fam)
        if got is not None:
            ok += 1
    # NOTE: family-level verification is intentionally not repeated here
    # — every file above is already verified under its known family name
    # via register_font_file(), so a separate pass over _FONT_NAMES would
    # only produce duplicate FAIL records.
    _STATS[BATCH] = {"attempted": attempted, "ok": ok}
    print_font_report(BATCH)
