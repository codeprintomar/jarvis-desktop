# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller recipe for Jarvis (one folder, so it starts fast at boot)."""
from PyInstaller.utils.hooks import collect_all, collect_submodules

datas = [("assets/icon.ico", "assets"), ("assets/hero.png", "assets"),
         ("assets/fonts", "assets/fonts")]
binaries = []
hiddenimports = ["PyQt5.QtMultimedia", "PyQt5.QtMultimediaWidgets", "PyQt5.QtNetwork"]

for package in ("edge_tts", "sounddevice", "pynput", "pyttsx3", "comtypes",
                "speech_recognition", "aiohttp", "certifi"):
    try:
        pkg_datas, pkg_binaries, pkg_hidden = collect_all(package)
        datas += pkg_datas
        binaries += pkg_binaries
        hiddenimports += pkg_hidden
    except Exception as exc:                      # optional dependency missing
        print(f"collect_all({package}) skipped: {exc}")

hiddenimports += collect_submodules("PyQt5.QtMultimedia")

a = Analysis(
    ["main.py"],
    pathex=[],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["tkinter", "matplotlib", "pandas", "scipy", "PySide6", "PyQt6"],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="Jarvis",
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
    icon="assets/icon.ico",
    version="version_info.txt",
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="Jarvis",
)
