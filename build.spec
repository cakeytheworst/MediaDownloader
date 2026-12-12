# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller specification for MediaDownloader standalone Windows executable."""

from pathlib import Path
from PyInstaller.utils.hooks import collect_submodules

project_root = Path(SPECPATH)
src_dir = project_root / "src"
assets_dir = project_root / "assets"
bin_dir = project_root / "bin"

datas = [
    (str(assets_dir / "theme.qss"), "assets"),
    (str(assets_dir / "app_icon.ico"), "assets"),
    (str(assets_dir / "app_icon.png"), "assets"),
    (str(assets_dir / "logo_light.png"), "assets"),
    (str(assets_dir / "logo_dark.png"), "assets"),
    (str(assets_dir / "chevron_down.png"), "assets"),
    (str(assets_dir / "fonts"), "assets/fonts"),
]

binaries = []
for exe_name in ("ffmpeg.exe", "ffprobe.exe", "yt-dlp.exe"):
    candidate = bin_dir / exe_name
    if candidate.is_file():
        binaries.append((str(candidate), "bin"))

hiddenimports = [
    "yt_dlp",
    "mutagen",
    "Cryptodome",
    "curl_cffi",
    "websockets",
    "certifi",
] + collect_submodules("downloader")

a = Analysis(
    [str(src_dir / "downloader" / "main.py")],
    pathex=[str(src_dir)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["PyQt5", "tkinter", "customtkinter", "matplotlib", "scipy", "pandas"],
    noarchive=False,
    optimize=0,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="MediaDownloader",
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
    icon=str(assets_dir / "app_icon.ico"),
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="MediaDownloader",
)
