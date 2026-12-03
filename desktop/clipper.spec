# PyInstaller build for the Windows app. Run from the repo root on Windows:
#   pyinstaller desktop/clipper.spec --noconfirm
# Put ffmpeg.exe and ffprobe.exe in desktop/ffmpeg/ first (the build script does this).
import os
from pathlib import Path

import cv2
from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs, collect_submodules

ROOT = Path(SPECPATH).parent
datas = [
    (str(ROOT / "frontend"), "frontend"),
    (str(ROOT / "backend" / "app" / "fonts"), "app/fonts"),
    (str(Path(cv2.data.haarcascades)), "cv2/data"),
    # Lets quick updates tell whether a new version needs new libraries (then a full installer is needed).
    (str(ROOT / "backend" / "requirements.txt"), "requirements/backend"),
    (str(ROOT / "desktop" / "requirements.txt"), "requirements/desktop"),
]
datas += collect_data_files("faster_whisper")      # voice-activity model
datas += collect_data_files("webview")
binaries = collect_dynamic_libs("ctranslate2")
ffmpeg = ROOT / "desktop" / "ffmpeg"
if ffmpeg.is_dir():
    binaries += [(str(p), "ffmpeg") for p in ffmpeg.glob("*.exe")]

hiddenimports = (
    collect_submodules("app")
    + collect_submodules("uvicorn")
    + collect_submodules("yt_dlp")
    + collect_submodules("anthropic")
    + ["pystray._win32", "webview.platforms.edgechromium", "clr"]
)

a = Analysis(
    [str(ROOT / "desktop" / "clipper_desktop.py")],
    pathex=[str(ROOT / "backend")],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    excludes=["tkinter", "matplotlib", "pytest"],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz, a.scripts, [],
    exclude_binaries=True,
    name="ZofaxClipping",
    icon=str(ROOT / "desktop" / "icon.ico"),
    console=False,
    version=None,
)
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name="ZofaxClipping")
