# dazzle/io_config.py
# Config export / import for the Load/Save tab.
#
# EXPORT: writes the app's full editable snapshot (everything the
# preset system saves, plus the scene selection) to
#   exported_settings/dazzle_config_<scene>_yyyymmdd_export_NNNNN.json
# at the project root (the directory containing main.py / the dazzle
# package). The 5-digit suffix is incremental across all exports.
#
# IMPORT: a system file dialog picks a JSON file; it is accepted only
# if it carries the dazzle export header and a 'config' object, then
# applied to the live app and written into the chosen slot via the
# normal preset-save path — afterwards the slot behaves exactly like
# any hand-saved one (reload / overwrite / rename / delete / export).

import json
import os
import re
import datetime

# Freeze-aware root: in a PyInstaller build ROOT_DIR is the exe's
# folder (beside settings.json), matching the FROZEN PATH POLICY in
# constants.py. Deriving from __file__ instead would put exports in
# _internal/ inside the bundle, which is wiped on upgrade.
from .constants import ROOT_DIR

HEADER_KEY = "dazzle_config_export"
HEADER_VERSION = 1

# Exports are created beside the project root (same parent area as
# the screenshots folder). Change this by editing ROOT_DIR in
# constants.py — the derivation is centralized there.
EXPORT_DIR = os.path.join(ROOT_DIR, "exported_settings")

_NAME_RE = re.compile(r"dazzle_config_.+_export_(\d{5})\.json$")
_SLUG_RE = re.compile(r"[^A-Za-z0-9_-]+")


def _scene_slug(app):
    raw = app.vis.get("name") or ""
    if not raw:
        path = getattr(app, "current_path", None)
        if path:
            raw = os.path.splitext(os.path.basename(path))[0]
    if not raw:
        sid = app.vis.get("scene")
        raw = "scene%s" % sid
    slug = _SLUG_RE.sub("_", str(raw)).strip("_")
    return slug or "untitled"


def _next_index():
    top = 0
    try:
        for name in os.listdir(EXPORT_DIR):
            m = _NAME_RE.match(name)
            if m:
                top = max(top, int(m.group(1)))
    except OSError:
        pass
    return top + 1


def export_current(app):
    """Snapshot the live configuration and write it out. Returns the
    path written, or None."""
    os.makedirs(EXPORT_DIR, exist_ok=True)
    stamp = datetime.date.today().strftime("%Y%m%d")
    snap = app._snapshot_config(with_scene=True)
    payload = {
        HEADER_KEY: HEADER_VERSION,
        "exported": stamp,
        "scene": _scene_slug(app),
        "config": snap,
    }
    fname = "dazzle_config_%s_%s_export_%05d.json" % (
        _scene_slug(app), stamp, _next_index())
    path = os.path.join(EXPORT_DIR, fname)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2, sort_keys=True)
    app.preset_toast("EXPORTED TO %s" % EXPORT_DIR)
    return path


def export_slot(app, bank, slot):
    """Load a stored slot into the live app, then export it."""
    if not app._favorite_get(bank, slot):
        app.preset_toast("SLOT EMPTY")
        return
    app.favorite_apply(bank, slot)
    export_current(app)


def _pick_file():
    """System open-dialog; falls back to a console prompt."""
    try:
        import tkinter as tk
        from tkinter import filedialog
    except Exception:
        try:
            return input("Path to config JSON: ").strip().strip('"')
        except EOFError:
            return None
    root = tk.Tk()
    root.withdraw()
    root.attributes("-topmost", True)
    try:
        path = filedialog.askopenfilename(
            title="dazzle: import config",
            filetypes=[("dazzle config export", "*.json"),
                       ("All files", "*.*")])
    finally:
        root.destroy()
    return path or None


def _valid_payload(path):
    """Return the config dict iff the file is a genuine dazzle export."""
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except Exception:
        return None
    if not isinstance(data, dict):
        return None
    if data.get(HEADER_KEY) != HEADER_VERSION:
        return None
    cfg = data.get("config")
    if not isinstance(cfg, dict):
        return None
    return cfg


def import_into_slot(app, bank, slot):
    """Prompt for a config file and install it into an empty slot.
    Non-dazzle / malformed files are rejected with a toast; nothing
    is written to the slot in that case."""
    path = _pick_file()
    if not path:
        app.preset_toast("IMPORT CANCELLED")
        return
    cfg = _valid_payload(path)
    if cfg is None:
        app.preset_toast("INVALID FILE: not a dazzle config export")
        return
    app._apply_config(cfg)
    if bank == "global":
        app.preset_save_global(slot)
    else:
        app.preset_save(slot)
    app.preset_toast("IMPORTED -> %s SLOT %02d" % (
        "GLOBAL" if bank == "global" else "LOCAL", slot + 1))
