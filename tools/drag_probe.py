# tools/drag_probe.py — verify NSWindow-performDrag-based dragging on
# this Mac. Opens a window, calls pyglet begin_move_drag programmatically,
# synthesizes mouse movement with CoreGraphics CGEvents (via ctypes —
# no pyobjc/Quartz package needed), and reports whether the window
# origin changed. Needs a GUI session (run locally).
import time
import ctypes
import ctypes.util

import pyglet
from pyglet.window import mouse

_cg_path = ctypes.util.find_library("CoreGraphics")
cg = ctypes.cdll.LoadLibrary(_cg_path or
    "/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")

# CoreGraphics typedefs (minimal)
CGPoint = ctypes.Structure._fields_ and type("CGPoint", (ctypes.Structure,),
    [("x", ctypes.c_double), ("y", ctypes.c_double)])

cg.CGEventCreateMouseEvent.restype = ctypes.c_void_p
cg.CGEventCreateMouseEvent.argtypes = [ctypes.c_void_p, ctypes.c_uint32,
                                       CGPoint, ctypes.c_uint32]
cg.CGEventPost.argtypes = [ctypes.c_uint32, ctypes.c_void_p]
cg.CGEventSetType.argtypes = [ctypes.c_void_p, ctypes.c_uint32]

kCGEventLeftMouseDown = 1
kCGEventLeftMouseUp = 2
kCGEventLeftMouseDragged = 3
kCGHIDEventTap = 0
kCGMouseButtonLeft = 0


def post(kind, x, y):
    ev = cg.CGEventCreateMouseEvent(None, kind, CGPoint(x, y),
                                    kCGMouseButtonLeft)
    cg.CGEventPost(kCGHIDEventTap, ev)
    if ev:
        cg.CFRelease = getattr(cg, "CFRelease", None)
        if cg.CFRelease:
            cg.CFRelease.argtypes = [ctypes.c_void_p]
            cg.CFRelease(ev)


win = pyglet.window.Window(300, 200, "drag-probe", resizable=False)
start = None


def report(*args, **kwargs):
    global start
    now = time.monotonic()
    if start is None:
        start = now
        win.set_location(200, 200)
        return
    if now - start < 1.5:
        return
    pyglet.clock.unschedule(report)
    x0, y0 = win.get_location()
    # arm the native drag exactly like input.on_mouse_drag would
    win.begin_move_drag(mouse.LEFT, 250, 350, 0)
    time.sleep(0.05)
    # synthesize a 120px-right, 60px-down drag over ~0.3s
    for i in range(6):
        post(kCGEventLeftMouseDragged, 250 + 20 * i, 350 + 10 * i)
        time.sleep(0.05)
    post(kCGEventLeftMouseUp, 370, 410)
    time.sleep(0.4)
    x1, y1 = win.get_location()
    print("PROBE-RESULT: origin_before=%r origin_after=%r dx=%d dy=%d"
          % ((x0, y0), (x1, y1), x1 - x0, y1 - y0))
    print("VERDICT:", "MOVED (native drag works)"
          if (abs(x1 - x0) + abs(y1 - y0)) > 50
          else "DID-NOT-MOVE (begin_move_drag ineffective here)")
    pyglet.app.exit()


pyglet.clock.schedule(report)
pyglet.app.run()
