# dazzle/nowplaying.py
# Platform-agnostic "now playing" shim.
#
# One interface, per-OS backends, chosen automatically at import:
#   Windows  -> GSMTC (GlobalSystemMediaTransportControls) via winsdk/winrt
#   Linux    -> MPRIS over D-Bus (works with Spotify, Firefox, Chromium,
#               mpv, VLC, Rhythmbox, ... — anything exporting MPRIS)
#   macOS    -> private MediaRemote framework via PyObjC
#               (may be restricted on newer macOS; falls back gracefully)
#
# Public API (identical regardless of backend):
#   provider.available()  -> bool
#   provider.current_track() -> {"artist","title","album","duration"} | None
#   provider.current_position() -> float seconds (smoothly interpolated)
#   provider.playing() -> bool
#   provider.error -> str | None
#
# The app must call provider.start() once; polling happens on a thread.

import sys
import threading
import time


class PositionTracker:
    """Shared smooth-position logic: last sample + elapsed * rate."""

    def __init__(self):
        self.lock = threading.Lock()
        self.position = 0.0
        self.stamp = time.monotonic()
        self.playing = False
        self.duration = None

    def set(self, pos, playing, duration=None):
        with self.lock:
            now = time.monotonic()
            if self.playing:
                self.position += (now - self.stamp)
            self.position = pos
            self.stamp = now
            self.playing = playing
            if duration is not None:
                self.duration = duration

    def get(self):
        with self.lock:
            if not self.playing:
                return self.position
            now = time.monotonic()
            pos = self.position + (now - self.stamp)
            if self.duration:
                pos = min(pos, self.duration)
            return pos


# ============================================================================
# Windows — GSMTC
# ============================================================================

class WindowsProvider:
    NAME = "windows-gsmtc"

    def __init__(self):
        self.tracker = PositionTracker()
        self.track = None
        self.error = None
        self._gsmtc = None
        try:
            try:
                from winsdk.windows.media.control import (
                    GlobalSystemMediaTransportControlsSessionManager as GSMTC)
            except ImportError:
                from winrt.windows.media.control import (
                    GlobalSystemMediaTransportControlsSessionManager as GSMTC)
            self._gsmtc = GSMTC
        except ImportError:
            self.error = "no winsdk/winrt package installed"

    def available(self):
        return self._gsmtc is not None

    def start(self):
        if self.available():
            threading.Thread(target=self._thread_main, daemon=True).start()

    def _thread_main(self):
        import asyncio
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        loop.run_until_complete(self._async_main())

    async def _async_main(self):
        mgr = await self._gsmtc.request_async()
        while True:
            try:
                sessions = mgr.get_sessions()
                if sessions:
                    await self._update(self._pick(sessions))
                time.sleep(1.0)
            except Exception as e:
                self.error = repr(e)
                time.sleep(2.0)

    @staticmethod
    def _pick(sessions):
        for s in sessions:
            try:
                if s.get_playback_info().playback_status == 4:  # PLAYING
                    return s
            except Exception:
                pass
        return sessions[0]

    async def _update(self, sess):
        if sess is None:
            self.tracker.set(self.tracker.get(), False)
            return
        try:
            info = await sess.try_get_media_properties_async()
            tl = sess.get_timeline_properties()
            pb = sess.get_playback_info()
            playing = (pb.playback_status == 4)
            duration = (tl.end_time.total_seconds() if tl.end_time else None)
            pos = (tl.position.total_seconds() if tl.position else 0.0)
            self.track = {"artist": (info.artist or "").strip(),
                          "title": (info.title or "").strip(),
                          "album": (info.album_title or "").strip(),
                          "duration": duration}
            self.tracker.set(pos, playing, duration)
        except Exception as e:
            self.error = repr(e)

    def current_track(self):
        return dict(self.track) if self.track else None

    def current_position(self):
        return self.tracker.get()

    def playing(self):
        return self.tracker.playing


# ============================================================================
# Linux — MPRIS over D-Bus
# ============================================================================

class LinuxProvider:
    NAME = "linux-mpris"

    def __init__(self):
        self.tracker = PositionTracker()
        self.track = None
        self.error = None
        self._bus = None
        try:
            import dbus  # dbus-python; on most distros: python3-dbus or pip dbus-python
            self._dbus = dbus
        except ImportError:
            self._dbus = None
            self.error = "dbus-python not installed (pip install dbus-python)"

    def available(self):
        return self._dbus is not None

    def start(self):
        if self.available():
            threading.Thread(target=self._thread_main, daemon=True).start()

    def _thread_main(self):
        while True:
            try:
                self._poll_once()
            except Exception as e:
                self.error = repr(e)
            time.sleep(1.0)

    def _poll_once(self):
        bus = self._dbus.SessionBus()
        names = [n for n in bus.list_names()
                 if n.startswith("org.mpris.MediaPlayer2.")]
        if not names:
            self.tracker.set(self.tracker.get(), False)
            return
        # prefer a playing instance
        chosen = None
        status = "Paused"
        for name in names:
            try:
                player = bus.get_object(name, "/org/mpris/MediaPlayer2")
                props = self._dbus.Interface(
                    player, "org.freedesktop.DBus.Properties")
                st = props.Get("org.mpris.MediaPlayer2.Player",
                               "PlaybackStatus")
                if st == "Playing":
                    chosen, status = player, st
                    break
                if chosen is None:
                    chosen, status = player, st
            except Exception:
                continue
        if chosen is None:
            return
        props = self._dbus.Interface(chosen,
                                     "org.freedesktop.DBus.Properties")
        meta = props.Get("org.mpris.MediaPlayer2.Player", "Metadata")
        pos_us = props.Get("org.mpris.MediaPlayer2.Player", "Position")

        def m(key):
            v = meta.get("xesam:" + key)
            return str(v).strip() if v else ""

        length = meta.get("mpris:length")
        duration = float(length) / 1e6 if length else None
        # try Rate too (players may expose it)
        try:
            rate = float(props.Get("org.mpris.MediaPlayer2.Player", "Rate"))
        except Exception:
            rate = 1.0
        self.track = {"artist": ", ".join(
                          (lambda v: [str(x) for x in v]
                           if isinstance(v, list) else [str(v)])(
                              meta.get("xesam:artist", []))),
                      "title": m("title"),
                      "album": m("album"),
                      "duration": duration}
        self.tracker.set(pos_us / 1e6,
                         status == "Playing", duration)
        # apply rate to tracker manually (PositionTracker assumes 1x):
        if rate != 1.0:
            self.tracker.rate = rate

    def current_track(self):
        return dict(self.track) if self.track else None

    def current_position(self):
        return self.tracker.get()

    def playing(self):
        return self.tracker.playing


# ============================================================================
# macOS — private MediaRemote framework via PyObjC
# ============================================================================

class MacProvider:
    NAME = "macos-mediaremote"

    def __init__(self):
        self.tracker = PositionTracker()
        self.track = None
        self.error = None
        self._mr = None
        try:
            import objc
            from Foundation import NSBundle
            b = NSBundle.bundleWithIdentifier_("com.apple.MediaRemote")
            if b is None:
                b = NSBundle.bundleWithPath_(
                    "/System/Library/PrivateFrameworks/MediaRemote.framework")
            if b is None:
                raise ImportError("MediaRemote framework not found")
            functions = [("MRMediaRemoteGetNowPlayingInfo", b"v@^@"),
                         ("MRMediaRemoteGetNowPlayingApplicationIsPlaying",
                          b"v@o^C")]
            self._funcs = objc.loadBundleFunctions(
                b, functions.__iter__(), dict(functions))
            self._mr = self._funcs
        except Exception as e:
            self.error = ("MediaRemote unavailable (%s) — consider "
                          "AppleScript fallback for Music/Spotify" % e)

    def available(self):
        return self._mr is not None

    def start(self):
        if self.available():
            threading.Thread(target=self._thread_main, daemon=True).start()

    def _thread_main(self):
        from Foundation import NSTimer, NSRunLoop
        get_info = self._funcs["MRMediaRemoteGetNowPlayingInfo"]
        get_playing = \
            self._funcs["MRMediaRemoteGetNowPlayingApplicationIsPlaying"]

        def tick(_timer=None):
            info = {}

            def cb(info_ptr):
                # CFDictionary bridged via PyObjC
                info.update(dict(info_ptr) if info_ptr else {})

            try:
                get_info(None, cb)
                playing = [0]

                def pcb(flag_ptr):
                    playing[0] = flag_ptr[0] if flag_ptr else 0

                get_playing(None, pcb)
                self._apply(info, bool(playing[0]))
            except Exception as e:
                self.error = repr(e)

        # block with a polling loop instead of runloop juggling
        while True:
            tick()
            time.sleep(1.0)

    def _apply(self, info, playing):
        def s(key):
            v = info.get(key)
            return str(v).strip() if v else ""
        duration = info.get("kMRMediaRemoteNowPlayingInfoDuration")
        elapsed = info.get("kMRMediaRemoteNowPlayingInfoElapsedTime")
        self.track = {"artist": s("kMRMediaRemoteNowPlayingInfoArtist"),
                      "title": s("kMRMediaRemoteNowPlayingInfoTitle"),
                      "album": s("kMRMediaRemoteNowPlayingInfoAlbum"),
                      "duration": float(duration) if duration else None}
        self.tracker.set(float(elapsed) if elapsed else 0.0,
                         playing,
                         float(duration) if duration else None)

    def current_track(self):
        return dict(self.track) if self.track else None

    def current_position(self):
        return self.tracker.get()

    def playing(self):
        return self.tracker.playing


# ============================================================================
# Auto-selection
# ============================================================================

def create_provider():
    if sys.platform.startswith("win"):
        return WindowsProvider()
    elif sys.platform.startswith("linux"):
        return LinuxProvider()
    elif sys.platform == "darwin":
        return MacProvider()
    return WindowsProvider()  # will report unavailable


np_provider = create_provider()


# Convenience for the app (mirrors previous single-backend usage):
def start():
    np_provider.start()


def current_track():
    return np_provider.current_track()


def current_position():
    return np_provider.current_position()


def playing():
    return np_provider.playing()
