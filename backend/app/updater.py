"""Keeps the video downloader (yt-dlp) up to date without reinstalling the app.

YouTube changes often and older downloader versions stop working. The newest yt-dlp release is
downloaded as a zip into the data folder and put first on the import path, so it takes priority
over the copy bundled with the app.
"""
import importlib
import shutil
import sys
import time
import zipfile
from pathlib import Path

from . import config

ZIP = Path(config.DATA_DIR) / "ytdlp" / "yt-dlp.zip"
API = "https://api.github.com/repos/yt-dlp/yt-dlp/releases/latest"


def _valid(path: Path) -> bool:
    try:
        with zipfile.ZipFile(path) as z:
            return "yt_dlp/__init__.py" in z.namelist() and "yt_dlp/version.py" in z.namelist()
    except (OSError, zipfile.BadZipFile):
        return False


def activate() -> None:
    """Call before yt_dlp is first imported."""
    if ZIP.exists() and _valid(ZIP) and str(ZIP) not in sys.path:
        sys.path.insert(0, str(ZIP))


def current_version() -> str:
    try:
        from yt_dlp import version
        return version.__version__
    except Exception:  # noqa: BLE001
        return "unknown"


def _ver(s: str) -> tuple:
    return tuple(int(x) for x in s.split(".") if x.isdigit())


def _reload() -> None:
    """Swap the running downloader for the newly downloaded one (no restart needed)."""
    for name in [m for m in sys.modules if m == "yt_dlp" or m.startswith("yt_dlp.")]:
        del sys.modules[name]
    importlib.invalidate_caches()
    activate()
    new = importlib.import_module("yt_dlp")
    from . import download, sources
    download.yt_dlp = new
    sources.yt_dlp = new


def check(update: bool = True, actor: str = "system") -> dict:
    import httpx

    from . import db

    current = current_version()
    r = httpx.get(API, timeout=30, headers={"Accept": "application/vnd.github+json", "User-Agent": "ZofaxClipping"},
                  follow_redirects=True)
    r.raise_for_status()
    rel = r.json()
    latest = rel.get("tag_name", "")
    out = {"current": current, "latest": latest, "updated": False, "checked_at": time.time()}
    if not latest or (current != "unknown" and _ver(latest) <= _ver(current)) or not update:
        return out
    asset = next((a for a in rel.get("assets", []) if a.get("name") == "yt-dlp"), None)
    if not asset:
        return out
    ZIP.parent.mkdir(parents=True, exist_ok=True)
    tmp = ZIP.with_suffix(".download")
    with httpx.stream("GET", asset["browser_download_url"], timeout=120, follow_redirects=True) as resp:
        resp.raise_for_status()
        with open(tmp, "wb") as f:
            for chunk in resp.iter_bytes():
                f.write(chunk)
    if not _valid(tmp):
        tmp.unlink(missing_ok=True)
        raise RuntimeError("The downloaded update didn't look right, so it wasn't installed.")
    shutil.move(str(tmp), ZIP)
    try:
        from . import jobs
        busy = any(j["status"] not in ("done", "error") for j in jobs.list_jobs())
        if not busy:
            _reload()
    except Exception:  # noqa: BLE001  (falls back to using it on next start)
        pass
    out.update(updated=True, current=current_version())
    db.log(f"Updated the video downloader from {current} to {latest}.", kind="general", actor=actor)
    return out
