# dazzle/vismanage.py
# Visualization lifecycle: loading, next/prev/new, per-part and warp
# setters, throttled writes, save-as, and hot reload. Functions
# receive the App instance; this module never imports app.py.

import os
import sys
import time
import random

from .constants import WRITE_THROTTLE, NEW_TEMPLATE, VIS_DIR
from .windowing import persist_state


def load_index(app, index, reseed=True):
    vis = app.lib.load(index)
    if vis is not None:
        app.vis = vis
        app.vis_index = index
        app.current_path = app.lib.files[index][0]
        app.sel_part = 0
        app._sync_modes_to_vis()
        app._preset_cursor = None
        if reseed:
            pinned = vis.get("seed")
            if isinstance(pinned, (int, float)):
                app.seed = int(pinned)
            else:
                app.seed = random.randint(1, 1000000)
        app.clear_canvas()
        if app.editor_open:
            app.editor.build()
        if hasattr(app, "perf_reset"):
            app.perf_reset()   # blank perf stats: screenshots show only this scene
        if os.environ.get("DAZZLE_VERBOSE"):
            print("Loaded [%d] %s" % (index, vis["name"]))
        persist_state(app)
        # ---- GL/resource snapshot at every scene switch ----
        # Differences between consecutive samples quantify exactly what
        # a swap leaks (old scene's programs/FBOs/vertex arrays not
        # released). One gc walk per switch, quiescent point, cheap.
        # QUIET BY DEFAULT (dan, 2026-12-16): fired at EVERY scene
        # switch and flooded the console; now only with
        # DAZZLE_VERBOSE=1. The 5-minute cadence sampler in app.render
        # keeps soak coverage without per-switch spam.
        # NOTE: the gc.collect() BELOW stays unconditional — it is
        # functional (settles GL teardown at a quiescent point; skipping
        # it wedged the driver during rapid scene exploration).
        if os.environ.get("DAZZLE_VERBOSE"):
            try:
                from .glmonitor import sample as _glmon_sample, \
                    format_delta as _glmon_delta
                ctx = getattr(app, "ctx", None)
                s = _glmon_sample("switch->[%d] %s" % (index, vis["name"]),
                                  ctx=ctx)
                prev = getattr(app, "_glmon_prev", None)
                if prev is not None:
                    d = _glmon_delta(prev, s)
                    if d != "no change":
                        print("[glmon] since last: " + d, flush=True)
                app._glmon_prev = s
            except Exception:
                pass
        # Scene switches generate a wave of garbage from the old
        # scene's GPU resources. Letting GC fire later — possibly
        # mid-repaint while new labels/buffers are being built — is
        # what wedged the driver during rapid scene exploration
        # (finalizer __del__ -> glDeleteBuffers blocking forever).
        # Collecting here settles all pending teardowns at a quiescent
        # point, outside any construction.
        import gc as _gc
        _gc.collect()
    # note: scenes with persistent CPU state (etch pens, comet
    # agents) detect the clear via the blanked FBO / empty levels
    # and self-populate in their next update_cpu call.


def _scene_list_sync(app):
    """Refresh scene_list items from the current library scan (cheap:
    list comprehension over already-known file paths). Ids are file
    basenames WITH extension (stable rename-surviving keys), names
    without."""
    pairs = [(os.path.basename(p), os.path.splitext(os.path.basename(p))[0])
             for p, _ in app.lib.files]
    app.scene_list.sync(pairs)


def _filter_list_sync(app):
    """Refresh filter_list items from the FILTERS registry. Id = the
    filter's registry NAME (unique by construction); display name is
    the same. Index i maps 1:1 to FILTERS[i] and app.filter_index, so
    no translation is needed anywhere."""
    app.filter_list.sync([(name, name)
                          for name, _frag in app.filters.FILTERS])


def _font_list_sync(app):
    """Refresh font_list items from the clock font registry. Id = the
    pyglet FAMILY NAME (what get_cfg()['font'] stores), display name
    is the same. NOTE: the fallback mono font (used when cfg['font']
    is "" or unknown) is not part of scan_fonts() — it's appended at
    the END as the always-available base, mirroring filter NONE."""
    from . import clock as clock_mod
    pairs = [(fam, fam) for fam in clock_mod.font_names()]
    pairs.append((clock_mod.fallback_name(),
                  "%s (default)" % clock_mod.fallback_name()))
    app.font_list.sync(pairs)
    # the fallback mono font can never be disabled (it's what cfg["font"]
    # "" or unknown resolves to): lock it and prune any stale entry
    fb = clock_mod.fallback_name()
    app.font_list.locked_ids = {fb}
    if fb in app.font_list.disabled:
        app.font_list.disabled.discard(fb)
        app.font_list._persist()


def next_visualization(app):
    if not app.lib.names():
        return
    _scene_list_sync(app)
    tgt = app.scene_list.next_enabled(app.vis_index, +1)
    if tgt is None:
        # everything disabled except (maybe) current: stay put
        return
    load_index(app, tgt)


def prev_visualization(app):
    if not app.lib.names():
        return
    _scene_list_sync(app)
    tgt = app.scene_list.next_enabled(app.vis_index, -1)
    if tgt is None:
        return
    load_index(app, tgt)


def new_visualization(app):
    path = app.lib.next_free_name()
    app.lib.write(path, NEW_TEMPLATE)
    idx = app.lib.index_of(path)
    if idx is not None:
        load_index(app, idx)
    import subprocess
    try:
        if sys.platform.startswith("win"):
            os.startfile(path)  # noqa
        elif sys.platform == "darwin":
            subprocess.Popen(["open", path])
        else:
            subprocess.Popen(["xdg-open", path])
    except OSError as e:
        print("Could not open editor (%s)." % e)


def set_warp(app, key, v):
    app.vis["warp"][key] = round(v, 4)
    app.write_current()


def set_param(app, key, v):
    if app.sel_part < len(app.vis["parts"]):
        app.vis["parts"][app.sel_part]["params"][key] = round(v, 4)
        app.write_current()


def set_hue(app, v):
    if app.sel_part < len(app.vis["parts"]):
        app.vis["parts"][app.sel_part]["hue"] = round(v, 3)
        app.write_current()


def set_scene_param(app, key, v):
    if "params" in app.vis:
        app.vis["params"][key] = round(v, 4)
        app.write_current()


def write_current(app, force=False):
    now = time.time()
    if not force and now - app.last_write < WRITE_THROTTLE:
        return
    app.last_write = now
    try:
        if app.current_path:
            app.lib.write(app.current_path, app.vis)
            app.lib.touch(app.vis_index)
    except OSError as e:
        print("Write failed: %s" % e)
    # Editing sessions (dragging QWERTY/Y sliders etc.) hot-reload the
    # shader every write — each reload abandons GPU resources (old
    # programs, vertex lists, labels rebuilt via touch()) that pyglet
    # leaves to GC finalizers. A finalizer firing mid-repaint inside a
    # wedged driver froze the app (watchdog stack: __del__ ->
    # delete_buffer). Once per throttle window, settle all pending
    # teardowns here, at a quiescent point outside any construction.
    import gc as _gc
    _gc.collect()


def start_save_as(app):
    app.saving_as = True
    app.save_buf = ""


def commit_save_as(app):
    name = "".join(ch for ch in app.save_buf.strip()
                   if ch.isalnum() or ch in "-_ ")
    app.saving_as = False
    if not name:
        return
    app.vis["name"] = name
    path = os.path.join(VIS_DIR, name.replace(" ", "_") + ".json")
    app.lib.write(path, app.vis)
    idx = app.lib.index_of(path)
    if idx is not None:
        app.vis_index = idx
        app.current_path = path
        app.lib.touch(idx)
    if app.editor_open:
        app.editor.build()
    print("Saved as %s" % path)
    persist_state(app)


def poll_hot_reload(app):
    for i in app.lib.check_reload():
        if i == app.vis_index and not app.editor_open:
            # HEARTBEAT KEEPALIVE (dan, 2026-12-16): lib.load() can
            # stall the pump loop for several seconds (shader compile,
            # texture upload) — longer than one heartbeat interval and
            # sometimes longer than the watchdog timeout when reloads
            # arrive in a burst. Zero the child's heartbeat timer so
            # the NEXT tick after the load completes sends a heartbeat
            # immediately, keeping the supervisor's stall detector fed
            # (observed: a hot-reload storm starved heartbeats, the
            # watchdog killed a healthy child and it respawned with
            # the wrong fullscreen state).
            dc = getattr(app, "display_child", None)
            if dc is not None:
                dc._last_hb_tx = 0.0
            vis = app.lib.load(i)
            if vis is not None:
                app.vis = vis
                print("Hot-reloaded %s" % vis["name"])
        elif i == app.vis_index and app.editor_open:
            app.lib.touch(i)