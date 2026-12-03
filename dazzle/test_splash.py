"""Standalone splash test: shows the splash for 3 s, then closes it.
Run:  .venv\\Scripts\\python.exe test_splash.py
"""
import time

import pyglet

from dazzle.windowing import (splash_show, splash_dismiss,
                              _SPLASH_MIN_SECS)

# neutralize the minimum-display floor so the test closes on cue
import dazzle.windowing as w
w._SPLASH_MIN_SECS = 0.0

print("showing splash...")
splash_show()

# dismiss after 3 seconds, from a clock tick (like the real app does)
def _close(dt):
    print("dismissing splash")
    splash_dismiss()
    pyglet.app.exit()

pyglet.clock.schedule_once(_close, 3.0)
pyglet.app.run()
print("done")