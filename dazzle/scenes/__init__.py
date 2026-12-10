# dazzle/scenes/__init__.py
# Scene registry — AUTO-DISCOVERED. Every module in this package is
# imported and scanned for Scene subclasses; nothing is hand-registered
# here. Adding a builtin scene = adding one module file to this
# folder. Scenes missing the required OPTS mode contract are loudly
# reported at startup (see base.Scene.validate).
#
# USER PLUGINS: any .py file in <project root>/user_plugins/ is also
# scanned, AFTER the builtins, and registered the same way. Each user
# scene that has no visualization JSON yet gets one auto-created
# (user_<scene_id>.json) so it appears in the list after the builtins.
# User modules MUST import absolutely:
#     from dazzle.scenes.base import ...
# (they live outside the package, so relative imports cannot work;
#  the loader prints a targeted hint if it sees one.)
#
# Ordering: the visualization list order for builtins comes from
# constants.BUILTINS (append-only). Registry insertion order from this
# scan is alphabetical and is only a fallback.
import os
import pkgutil
import importlib
import importlib.util
import json

from .base import Scene
from .legacy import LegacyScene

_PKG_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_ROOT_DIR = os.path.dirname(_PKG_DIR)
USER_PLUGINS_DIR = os.path.join(_ROOT_DIR, "user_plugins")
# NOTE: frozen builds override this below (plugins live next to exe)
import sys as _sys
if getattr(_sys, "frozen", False):
    USER_PLUGINS_DIR = os.path.join(
        os.path.dirname(os.path.abspath(_sys.executable)),
        "user_plugins")

# WRITABLE PLUGIN DIR (macOS .app bundles): the bundle is codesigned
# as a sealed unit — writing into it breaks the seal (Gatekeeper
# "damaged"/re-prompts), and App Management TCC often blocks the write
# outright. Bundled example plugins ship inside the app; user-added
# plugins go in the platform-standard per-user location. macOS only:
# Windows plugins sit beside the exe (freely writable, per-user
# install dir), Linux AppImages extract before editing. Anchored on
# DATA_DIR from constants.py so all user data shares one root.
_USER_APP_SUPPORT_DIR = None
if _sys.platform == "darwin":
    try:
        from .constants import DATA_DIR as _dd
        _USER_APP_SUPPORT_DIR = os.path.join(_dd, "user_plugins")
    except Exception:
        _base = os.environ.get("HOME") or os.path.expanduser("~")
        _USER_APP_SUPPORT_DIR = os.path.join(
            _base, "Library", "Application Support", "dazzle",
            "user_plugins")

SCENE_REGISTRY = {}
_PROBLEMS = []      # (scene_id, [problems]) collected during the scan


def _scan_module(mod, source_name):
    """Register every Scene subclass with a scene_id in `mod`."""
    for _attr in list(vars(mod).values()):
        if (isinstance(_attr, type)
                and issubclass(_attr, Scene)
                and getattr(_attr, "scene_id", None)
                and _attr is not Scene):
            _sid = _attr.scene_id
            if _sid in SCENE_REGISTRY:
                print("!! duplicate scene_id '%s' in %s (first "
                      "definition wins)" % (_sid, source_name), flush=True)
                continue
            _problems = _attr.validate()
            if _problems:
                _PROBLEMS.append((_sid, _problems))
            SCENE_REGISTRY[_sid] = _attr()


# ---- builtin scan (package modules) ----
# mode_scenes/ is a SUBPACKAGE of newer-generation scenes built on the
# terse helper style (see base.standard_opts); iter_modules skips
# subpackages, so its modules are scanned separately below. New
# scenes should go in mode_scenes/ — older top-level modules migrate
# there one at a time as they are converted to the helper style.
for _mod_info in pkgutil.iter_modules(__path__):
    if _mod_info.name in ("base", "legacy", "__init__"):
        continue
    try:
        _mod = importlib.import_module("." + _mod_info.name, __name__)
    except Exception as _e:
        print("!! scene module '%s' failed to import: %r"
              % (_mod_info.name, _e), flush=True)
        continue
    _scan_module(_mod, _mod_info.name)

# ---- mode_scenes subpackage scan (new-generation builtins) ----
_MODE_PKG = "mode_scenes"
# Resolve the subpackage through the IMPORT SYSTEM, never the
# filesystem: under PyInstaller this module lives as bytecode inside
# the PYZ archive and dirname(__file__) is an empty directory, so an
# os.path.isdir() check silently skipped the whole scan in frozen
# builds (mode scenes missing from the registry, EQ-placeholder
# fallback). find_spec().submodule_search_locations works frozen and
# unfrozen alike; it is None only if mode_scenes is genuinely absent.
try:
    import importlib.util as _ilu
    _mode_spec = _ilu.find_spec("." + _MODE_PKG, __name__)
    _mode_paths = (list(_mode_spec.submodule_search_locations)
                   if _mode_spec and _mode_spec.submodule_search_locations
                   else [])
except Exception:
    _mode_paths = []
if _mode_paths:
    for _mod_info in pkgutil.iter_modules(_mode_paths):
        if _mod_info.name in ("__init__",):
            continue
        try:
            _mod = importlib.import_module(
                "." + _MODE_PKG + "." + _mod_info.name, __name__)
        except Exception as _e:
            print("!! mode_scenes module '%s' failed to import: %r"
                  % (_mod_info.name, _e), flush=True)
            continue
        _scan_module(_mod, _MODE_PKG + "/" + _mod_info.name)

# scenes awaiting the per-program port (numeric-id legacy JSONs route
# through shaders.py via app.py's legacy fallback)
_LEGACY = {}

for _sid, (_nm, _dp) in _LEGACY.items():
    SCENE_REGISTRY[_sid] = LegacyScene(_sid, _nm)

# ---- user plugin scan (user_plugins/ dir, AFTER the builtins) ----
_USER_SCENES = []
if os.path.isdir(USER_PLUGINS_DIR):
    for _fn in sorted(os.listdir(USER_PLUGINS_DIR)):
        if not _fn.endswith(".py") or _fn.startswith("_"):
            continue
        # warn about module-name collisions with the builtin package
        if os.path.exists(os.path.join(os.path.dirname(__file__),
                                       _fn)):
            print("!! user plugin '%s' has the same filename as a "
                  "builtin scene module — rename one of them."
                  % _fn, flush=True)
        _path = os.path.join(USER_PLUGINS_DIR, _fn)
        _spec = importlib.util.spec_from_file_location(
            "user_plugin_" + _fn[:-3], _path)
        try:
            _mod = importlib.util.module_from_spec(_spec)
            _spec.loader.exec_module(_mod)
        except ImportError as _e:
            if "relative import" in str(_e):
                print("!! user plugin '%s': relative imports are not "
                      "supported. Change the import to "
                      "'from dazzle.scenes.base import ...' "
                      "(absolute)." % _fn, flush=True)
            else:
                print("!! user plugin '%s' failed to import: %r"
                      % (_fn, _e), flush=True)
            continue
        except Exception as _e:
            print("!! user plugin '%s' failed to import: %r"
                  % (_fn, _e), flush=True)
            continue
        _before = set(SCENE_REGISTRY)
        _scan_module(_mod, "user_plugins/" + _fn)
        _USER_SCENES += [s for s in SCENE_REGISTRY if s not in _before]

# ---- writable plugin scan (macOS: ~/Library/Application Support/) ----
# Scanned AFTER the bundled user_plugins/ dir; same rules, same
# registration. Created lazily — a missing dir just skips the scan.
if _USER_APP_SUPPORT_DIR:
    if not os.path.isdir(_USER_APP_SUPPORT_DIR):
        try:
            os.makedirs(_USER_APP_SUPPORT_DIR, exist_ok=True)
        except OSError:
            _USER_APP_SUPPORT_DIR = None
    if _USER_APP_SUPPORT_DIR:
        for _fn in sorted(os.listdir(_USER_APP_SUPPORT_DIR)):
            if not _fn.endswith(".py") or _fn.startswith("_"):
                continue
            _path = os.path.join(_USER_APP_SUPPORT_DIR, _fn)
            _spec = importlib.util.spec_from_file_location(
                "user_plugin_" + _fn[:-3], _path)
            try:
                _mod = importlib.util.module_from_spec(_spec)
                _spec.loader.exec_module(_mod)
            except ImportError as _e:
                if "relative import" in str(_e):
                    print("!! user plugin '%s': relative imports are not "
                          "supported. Change the import to "
                          "'from dazzle.scenes.base import ...' "
                          "(absolute)." % _fn, flush=True)
                else:
                    print("!! user plugin '%s' failed to import: %r"
                          % (_fn, _e), flush=True)
                continue
            except Exception as _e:
                print("!! user plugin '%s' failed to import: %r"
                      % (_fn, _e), flush=True)
                continue
            _before = set(SCENE_REGISTRY)
            _scan_module(_mod, "Application Support/user_plugins/" + _fn)
            _USER_SCENES += [s for s in SCENE_REGISTRY
                             if s not in _before]

# auto-create a visualization JSON for each user scene that lacks one,
# so it shows up in the list after the builtins
if _USER_SCENES:
    try:
        from ..constants import VIS_DIR
    except ImportError:
        VIS_DIR = None
    if VIS_DIR:
        os.makedirs(VIS_DIR, exist_ok=True)
        for _sid in _USER_SCENES:
            _fn = os.path.join(VIS_DIR, "user_%s.json" % _sid)
            if os.path.exists(_fn):
                continue
            _sc = SCENE_REGISTRY[_sid]
            _vis = {
                "name": _sc.display_name,
                "scene": _sid,
                "params": dict(zip(("speed", "hue", "complexity", "glow"),
                                   _sc.default_params)),
            }
            try:
                with open(_fn, "w", encoding="utf-8") as _f:
                    json.dump(_vis, _f, indent=2)
                print("Created %s for user scene '%s'."
                      % (_fn, _sid), flush=True)
            except OSError as _e:
                print("Could not write %s: %s" % (_fn, _e), flush=True)

# Loud contract violations — printed once, can't be missed. Scenes
# still register so the app runs, but the author sees exactly what to
# fix.
for _sid, _problems in _PROBLEMS:
    print("!! SCENE MODE CONTRACT WARNING: %s" % _sid, flush=True)
    for _p in _problems:
        print("     %s" % _p, flush=True)
if _PROBLEMS:
    print("     Fix by declaring OPTS via scenes.base.standard_opts().",
          flush=True)

__all__ = ["SCENE_REGISTRY", "get_scene", "Scene", "USER_PLUGINS_DIR"]


def get_scene(scene_id):
    return SCENE_REGISTRY.get(scene_id)
