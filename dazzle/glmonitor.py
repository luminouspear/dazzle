# dazzle/glmonitor.py
# Soak-test instrumentation: tracks GL object populations, process
# memory, and GC pressure over time. Purpose: prove or disprove the
# overnight-degradation theory (stalls clustered in pyglet buffer
# create/delete + suspected GL resource leak) before refactoring the
# teardown path.
#
# Design notes:
#   - Counts are taken from Python's gc by walking live moderngl
#     objects (Program/Texture/Framebuffer/Buffer/VertexArray). This is
#     driver-independent and reflects what the app THINKS it owns; a
#     divergence between these counts and driver behaviour is itself
#     diagnostic (objects alive in Python but orphaned on the GPU).
#   - moderngl orphans objects aggressively (old programs, vertex
#     arrays, FBOs after scene switches); ctx.gc() purges them. We log
#     ctx.gc() result availability without calling it: the COUNT of
#     orphans is the evidence we want, purging comes in the fix pass.
#   - Sampling is deliberately cheap: one gc.get_objects() walk per
#     interval, never per frame.

import gc
import os
import sys
import time


def _rss_bytes():
    """Best-effort resident set size in bytes; 0 if unavailable."""
    try:
        import psutil
        return psutil.Process().memory_info().rss
    except Exception:
        pass
    try:
        import resource
        if sys.platform == "darwin":
            return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * 1024
    except Exception:
        pass
    if sys.platform == "win32":
        try:
            import ctypes
            from ctypes import wintypes

            class PMC(ctypes.Structure):
                _fields_ = [("cb", wintypes.DWORD),
                            ("PageFaultCount", wintypes.DWORD),
                            ("PeakWorkingSetSize", ctypes.c_size_t),
                            ("WorkingSetSize", ctypes.c_size_t),
                            ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                            ("QuotaPagedPoolUsage", ctypes.c_size_t),
                            ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                            ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                            ("PagefileUsage", ctypes.c_size_t),
                            ("PeakPagefileUsage", ctypes.c_size_t)]

            pmc = PMC()
            pmc.cb = ctypes.sizeof(PMC)
            psapi = ctypes.WinDLL("psapi")
            handle = ctypes.WinDLL("kernel32").GetCurrentProcess()
            if psapi.GetProcessMemoryInfo(handle, ctypes.byref(pmc), pmc.cb):
                return pmc.WorkingSetSize
        except Exception:
            pass
    return 0


def _count_moderngl_objects():
    """Walk gc for live moderngl GL objects, grouped by type."""
    counts = {}
    try:
        import moderngl
    except ImportError:
        return counts
    wanted = (moderngl.Program, moderngl.Texture,
              moderngl.Framebuffer, moderngl.Buffer,
              moderngl.VertexArray)
    for obj in gc.get_objects():
        if isinstance(obj, wanted):
            key = type(obj).__name__
            counts[key] = counts.get(key, 0) + 1
    return counts


def sample(label="", ctx=None):
    """Take one sample; returns a dict and prints a one-line log."""
    counts = _count_moderngl_objects()
    rss = _rss_bytes()
    gen_counts = gc.get_count()
    # pyglet-side objects: the overnight stalls were in pyglet buffer
    # create/delete (HUD/labels live here), so their populations are
    # tracked alongside moderngl's. None = pyglet classes not found.
    pg_counts = None
    try:
        from pyglet.graphics.vertexbuffer import VertexBuffer
        from pyglet.graphics.vertexdomain import VertexList
        pg_wanted = (VertexBuffer, VertexList)
        pg_counts = {}
        for obj in gc.get_objects():
            if isinstance(obj, pg_wanted):
                key = type(obj).__name__
                pg_counts[key] = pg_counts.get(key, 0) + 1
    except Exception:
        pass
    rec = {
        "t": round(time.time(), 1),
        "label": label,
        "gl": counts,
        "gl_total": sum(counts.values()),
        "pg": pg_counts,
        "pg_total": sum(pg_counts.values()) if pg_counts else 0,
        "rss_mb": round(rss / (1024 * 1024), 1) if rss else 0,
        "gc_gens": list(gen_counts),
    }
    # orphan purge is available in moderngl >= 2.4; report existence only
    rec["can_gc_ctx"] = ctx is not None and hasattr(ctx, "gc")

    parts = ["[glmon]"]
    if label:
        parts.append(label)
    parts.append("GLobjects=%d" % rec["gl_total"])
    for k in sorted(counts):
        parts.append("%s=%d" % (k, counts[k]))
    if pg_counts:
        parts.append("PGobjects=%d" % rec["pg_total"])
        for k in sorted(pg_counts):
            parts.append("%s=%d" % (k, pg_counts[k]))
    parts.append("RSS=%.1fMB" % rec["rss_mb"])
    parts.append("gc=%s" % rec["gc_gens"])
    print(" ".join(parts), flush=True)
    return rec


def format_delta(before, after):
    """Human-readable diff between two samples, for log readability."""
    lines = []
    keys = set(before["gl"]) | set(after["gl"])
    for k in sorted(keys):
        b = before["gl"].get(k, 0)
        a = after["gl"].get(k, 0)
        if a != b:
            lines.append("%s: %d -> %d (%+d)" % (k, b, a, a - b))
    rb, ra = before["rss_mb"], after["rss_mb"]
    if ra != rb:
        lines.append("RSS: %.1f -> %.1f MB (%+.1f)" % (rb, ra, ra - rb))
    return "; ".join(lines) if lines else "no change"
