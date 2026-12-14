# -*- mode: python ; coding: utf-8 -*-
# dazzle_win.spec - PyInstaller spec for the dazzle Windows exe.
# Used by .github/workflows/build-windows.yml. One-dir build (faster
# startup than onefile, avoids antivirus/Temp extraction quirks); the
# workflow zips the folder for the release page.

import os

block_cipher = None
ROOT = os.path.abspath(os.path.join(SPECPATH, ".."))

# Scene modules are discovered at RUNTIME via pkgutil.iter_modules +
# importlib.import_module("." + name) in dazzle/scenes/__init__.py.
# PyInstaller's static graph cannot follow dynamic imports, so every
# scene module must be listed explicitly here or the bundle silently
# omits it (observed: 15 scenes missing from the frozen registry, their
# JSONs quarantined as "unknown scene" on first run; collect_submodules
# also returned empty at spec-parse time because it imports the package
# — executing the registry scan — in a context where that fails quietly).
# os.listdir is used instead: no imports, no side effects, and every
# module appears as its own "Analyzing hidden import" build-log line so
# presence is provable. New scene files are picked up automatically.
_scene_pkgs = [
    ("dazzle.scenes", os.path.join(ROOT, "dazzle", "scenes")),
    ("dazzle.scenes.mode_scenes",
     os.path.join(ROOT, "dazzle", "scenes", "mode_scenes")),
]
explicit_scene_imports = []
for _pkg, _dir in _scene_pkgs:
    for _fn in sorted(os.listdir(_dir)):
        if _fn.endswith(".py") and not _fn.startswith("_"):
            explicit_scene_imports.append(_pkg + "." + _fn[:-3])

hiddenimports = [
    # soundcard ships a PyInstaller hook but enumerate against the
    # packaged winsdk sometimes misses these:
    "winsdk.windows.media.capture",
    "soundcard.mediafoundation",
] + explicit_scene_imports

datas = [
    # (source_dir, destination) - shipped data the app reads at runtime
    # Sources are anchored to the repo ROOT (the spec lives in dev/,
    # and PyInstaller resolves relative datas against the spec dir).
    (os.path.join(ROOT, "dazzle", "assets"), "dazzle/assets"),
    (os.path.join(ROOT, "user_plugins"), "user_plugins"),
    # NOTE: visualizations/ deliberately NOT shipped. VisLibrary.refresh()
    # seeds every BUILTINS entry into VIS_DIR at startup — the runtime is
    # the generator. Shipping the JSONs duplicated that output and let the
    # bundle's copies drift from the code table (stale-preset class of bug,
    # plus _orphaned/ churn). User JSONs live beside the exe (DATA_DIR on
    # Windows frozen); a fresh install self-populates on first launch.
]

a = Analysis(
    [os.path.join(ROOT, "main.py")],
    pathex=[ROOT],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    runtime_hooks=[],
    excludes=["tkinter", "matplotlib", "PIL.ImageTk"],
    cipher=block_cipher,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="dazzle",
    console=False,          # no terminal window; stdout logs are lost
    disable_windowed_traceback=False,
    icon=os.path.join(ROOT, "dazzle", "assets", "dazzle.ico"),
)

coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    name="dazzle-win",
    upx=False,   # UPX-packed exes trip SmartScreen/AV false positives
)
