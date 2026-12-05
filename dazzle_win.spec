# -*- mode: python ; coding: utf-8 -*-
# dazzle_win.spec - PyInstaller spec for the dazzle Windows exe.
# Used by .github/workflows/build-windows.yml. One-dir build (faster
# startup than onefile, avoids antivirus/Temp extraction quirks); the
# workflow zips the folder for the release page.

import os

block_cipher = None
ROOT = os.path.abspath(".")

datas = [
    # (source_dir, destination) - shipped data the app reads at runtime
    ("dazzle/assets", "dazzle/assets"),
    ("visualizations", "visualizations"),
    ("user_plugins", "user_plugins"),
]

hiddenimports = [
    # soundcard ships a PyInstaller hook but enumerate against the
    # packaged winsdk sometimes misses these:
    "winsdk.windows.media.capture",
    "soundcard.mediafoundation",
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
