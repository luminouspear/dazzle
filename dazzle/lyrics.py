# dazzle/lyrics.py
# Lyric resolution via LRCLIB (https://lrclib.net) — free, no API key.
# Prefers synced lyrics; falls back to plain lyrics spread over the duration.
# Fetches asynchronously (worker thread) with a per-track cache.

import json
import threading
import time
import urllib.parse
import urllib.request


class LyricLine:
    __slots__ = ("t", "text")

    def __init__(self, t, text):
        self.t = t
        self.text = text


def parse_lrc(content):
    """Parse .lrc text into sorted LyricLine list; None if no timestamps."""
    lines = []
    ok = False
    for raw in content.splitlines():
        if not raw or raw[0] != "[":
            continue
        close = raw.find("]")
        if close < 0:
            continue
        stamp = raw[1:close]
        parts = stamp.split(":")
        if len(parts) != 2:
            continue
        try:
            mm, ss = float(parts[0]), float(parts[1])
        except ValueError:
            continue
        text = raw[close + 1:].strip()
        lines.append(LyricLine(mm * 60.0 + ss, text))
        ok = True
    lines.sort(key=lambda l: l.t)
    return lines if ok else None


API = "https://lrclib.net/api/get?"


class LyricsResolver:
    def __init__(self):
        self.lock = threading.Lock()
        self.cache = {}        # (artist.lower(), title.lower()) -> result dict
        self.pending = set()   # keys currently being fetched
        self.result = None     # active result: {"synced": [LyricLine]|None,
        self.result_key = None #                     "plain": [str], "title","artist"}

    # ---------- public ----------
    def request(self, artist, title, duration):
        """Ensure resolution is running for this track; update active result."""
        if not artist and not title:
            self.result = None
            self.result_key = None
            return
        key = (artist.lower(), title.lower())
        with self.lock:
            self.result_key = key
            if key in self.cache:
                self.result = self.cache[key]
            elif key not in self.pending:
                self.pending.add(key)
                threading.Thread(target=self._fetch, daemon=True,
                                 args=(artist, title, duration,
                                       key)).start()

    def current(self):
        with self.lock:
            return self.result

    # ---------- internals ----------
    def _fetch(self, artist, title, duration, key):
        result = None
        try:
            params = {
                "track_name": title,
                "artist_name": artist,
            }
            if duration:
                params["duration"] = str(int(duration))
            url = API + urllib.parse.urlencode(params)
            req = urllib.request.Request(url, headers={"User-Agent":
                                                       "psy-visualizer/0.5"})
            with urllib.request.urlopen(req, timeout=8) as resp:
                data = json.loads(resp.read().decode("utf-8"))

            synced = None
            plain = None
            if data.get("syncedLyrics"):
                synced = parse_lrc(data["syncedLyrics"])
            if data.get("plainLyrics"):
                plain = [ln.strip() for ln in
                         data["plainLyrics"].splitlines() if ln.strip()]

            if synced or plain:
                result = {"synced": synced, "plain": plain,
                          "title": title, "artist": artist}
        except Exception as e:
            print("lyrics fetch failed (%s): %s" % (key, e))
        finally:
            with self.lock:
                self.cache[key] = result
                self.pending.discard(key)
                if self.result_key == key:
                    self.result = result

    # ---------- helpers for the app ----------
    @staticmethod
    def line_at(synced, pos, offset):
        """Index of the lyric line active at position pos (+offset seconds)."""
        if not synced:
            return None
        t = pos + offset
        lo, hi = 0, len(synced) - 1
        idx = None
        for i, ln in enumerate(synced):
            if ln.t <= t:
                idx = i
            else:
                break
        return idx

    @staticmethod
    def plain_spread(plain, duration):
        """Evenly distribute plain lines across duration -> pseudo-synced."""
        if not plain or not duration or duration <= 0:
            return None
        intro = min(8.0, duration * 0.05)
        span = duration - intro - min(8.0, duration * 0.05)
        step = span / len(plain)
        return [LyricLine(intro + i * step, txt) for i, txt in enumerate(plain)]
