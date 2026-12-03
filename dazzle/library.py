# dazzle/library.py
# Loading/saving of visualization JSON files with hot-reload support.

import json
import os

from .constants import VIS_DIR, BUILTINS, BUILTIN_FILENAMES, N_GROUPS, MAX_PARTS
from .schema import sanitize_vis


class VisLibrary:
    def __init__(self):
        self.files = []  # [(path, mtime)]
        self.refresh()

    def refresh(self):
        os.makedirs(VIS_DIR, exist_ok=True)
        for fn, vis in zip(BUILTIN_FILENAMES, BUILTINS):
            p = os.path.join(VIS_DIR, fn)
            if not os.path.exists(p):
                with open(p, "w", encoding="utf-8") as f:
                    json.dump(vis, f, indent=2)
        from .schema import sanitize_vis   # local import: avoids cycles
        self.files = []
        for fn in sorted(os.listdir(VIS_DIR)):
            if not fn.lower().endswith(".json"):
                continue
            p = os.path.join(VIS_DIR, fn)
            try:
                with open(p, encoding="utf-8") as f:
                    sanitize_vis(json.load(f), fn)
            except (OSError, ValueError):
                continue    # unreadable/garbage JSON: not listable
            try:
                self.files.append((p, os.path.getmtime(p)))
            except OSError:
                pass
        
    def load(self, index):
        if not self.files or not (0 <= index < len(self.files)):
            return None
        path = self.files[index][0]
        try:
            with open(path, encoding="utf-8") as f:
                vis = sanitize_vis(json.load(f), path)
            self.touch(index)
            return vis
        except Exception as e:
            print("Failed to load %s: %s" % (path, e))
            return None

    def touch(self, index):
        try:
            self.files[index] = (self.files[index][0],
                                 os.path.getmtime(self.files[index][0]))
        except (OSError, IndexError):
            pass

    def check_reload(self):
        changed = []
        for i, (p, m) in enumerate(self.files):
            try:
                if os.path.getmtime(p) != m:
                    self.files[i] = (p, os.path.getmtime(p))
                    changed.append(i)
            except OSError:
                pass
        return changed

    def names(self):
        return [os.path.splitext(os.path.basename(p))[0] for p, _ in self.files]

    def write(self, path, vis):
        with open(path, "w", encoding="utf-8") as f:
            json.dump(vis, f, indent=2)
        self.refresh()

    def next_free_name(self, prefix="myvis_"):
        n = 1
        while os.path.exists(os.path.join(VIS_DIR, "%s%02d.json" % (prefix, n))):
            n += 1
        return os.path.join(VIS_DIR, "%s%02d.json" % (prefix, n))

    def index_of(self, path):
        for i, (p, _) in enumerate(self.files):
            if os.path.normcase(p) == os.path.normcase(path):
                return i
        return None
