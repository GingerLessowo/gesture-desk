# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for gesture-desk (Windows onedir bundle).

Build with:
  .venv\\Scripts\\pyinstaller.exe --noconfirm gesture-desk.spec
"""

from PyInstaller.utils.hooks import collect_all

mp_datas, mp_binaries, mp_hiddenimports = collect_all("mediapipe")
sd_datas, sd_binaries, sd_hiddenimports = collect_all("sounddevice")

datas = [
    ("config.json", "."),
    *mp_datas,
    *sd_datas,
]

binaries = [
    *mp_binaries,
    *sd_binaries,
]

hiddenimports = [
    "gesture_mvp",
    "status_dot",
    "window_actions",
    "window_picker",
    "pystray._win32",
    "PIL._tkinter_finder",
    *mp_hiddenimports,
    *sd_hiddenimports,
]

a = Analysis(
    ["tray_app.py"],
    pathex=[],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="gesture-desk",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon="assets/app.ico",
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="gesture-desk",
)
