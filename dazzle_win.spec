# -*- mode: python ; coding: utf-8 -*-
# dazzle_win.spec - PyInstaller spec for the dazzle Windows exe.
# Used by .github/workflows/build-windows.yml. One-dir build (faster
# startup than onefile, avoids antivirus/Temp extraction quirks); the
# workflow zips the folder for the release page.

import os

from PyInstaller.utils.hooks import collect_submodules

block_cipher = None
ROOT = os.path.abspath(".")

# Scene modules are discovered at RUNTIME via pkgutil.iter_modules +
# importlib.import_module("." + name) in dazzle/scenes/__init__.py.
# PyInstaller's static graph cannot follow dynamic imports, so without
# this the bundle silently omits every scene module that nothing else
# references statically (observed: 15 scenes missing from the frozen
# registry, their JSONs quarantined as "unknown scene" on first run).
# collect_submodules walks the real package tree and also catches the
# mode_scenes subpackage.
hiddenimports = [
    # soundcard ships a PyInstaller hook but enumerate against the
    # packaged winsdk sometimes misses these:
    "winsdk.windows.media.capture",
    "soundcard.mediafoundation",
] + collect_submodules("dazzle.scenes")

datas = [
    # (source_dir, destination) - shipped data the app reads at runtime
    ("dazzle/assets", "dazzle/assets"),
    ("user_plugins", "user_plugins"),
    # NOTE: visualizations/ deliberately NOT shipped. VisLibrary.refresh()
    # seeds every BUILTINS entry into VIS_DIR at startup — the runtime is
    # the generator. Shipping the JSONs duplicated that output and let the
    # bundle's copies drift from the code table (stale-preset class of bug,
    # plus _orphaned/ churn). User JSONs live beside the exe (DATA_DIR on
    # Windows frozen); a fresh install self-populates on first launch.
]

a = Analysis(
    ["main.py"],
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
