# dazzle/fonts.py
# Registers bundled TTFs with pyglet BEFORE any Label is constructed.
# Called once from App.__init__ (first line — before editor/overlays).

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


def load_editor_fonts():
    global _loaded
    if _loaded:
        return
    _loaded = True
    for fn in _FONT_FILES:
        path = os.path.join(FONTS_DIR, fn)
        if not os.path.exists(path):
            print("font file missing: %s (falling back)" % path,
                  flush=True)
            continue
        try:
            pyglet.font.add_file(path)
        except Exception as e:
            print("could not register font %s: %s" % (fn, e), flush=True)
    for name in _FONT_NAMES:
        for weight in ("normal", "bold"):
            try:
                pyglet.font.load(name, size=11, weight=weight)
            except Exception as e:
                print("font '%s' (%s) unavailable: %s — fallback"
                      % (name, weight, e), flush=True)