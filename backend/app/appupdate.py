"""Quick updates: download the newest app code from GitHub and restart, without a new installer.

The Windows installer contains Python and the heavy libraries (video, speech recognition), which
rarely change. The app's own code (this folder and the dashboard) is small, so it can be downloaded
from the public GitHub repository into the data folder; the launcher runs it instead of the installed
copy on the next start. If a new version needs different libraries, a full installer is needed and
the app says so instead of updating.
"""
import io
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import zipfile
from pathlib import Path

from . import config, db
from .version import VERSION

REPO = os.environ.get("CLIPPER_UPDATE_REPO", "yashwantvinoth/clipping")
BRANCH = os.environ.get("CLIPPER_UPDATE_BRANCH", "claude/clipping-l2lxds")
CODE_DIR = Path(config.DATA_DIR) / "code"
INSTALLER_URL = f"https://github.com/{REPO}/actions"
HEADERS = {"User-Agent": "ZofaxClipping-updater", "Accept": "application/vnd.github+json"}

state: dict = {"checked_at": None, "latest": None, "error": None, "updating": False}


def _ver(s: str) -> tuple:
    return tuple(int(x) for x in str(s).split(".") if x.isdigit())


def _norm_req(text: str) -> list[str]:
    return sorted(line.strip().lower() for line in text.splitlines() if line.strip() and not line.strip().startswith("#"))


def bundled_requirements() -> dict[str, str] | None:
    base = os.environ.get("CLIPPER_BUNDLE_DIR")
    if not base:
        return None
    out = {}
    for name in ("backend", "desktop"):
        f = Path(base) / "requirements" / name / "requirements.txt"
        if not f.is_file():
            return None
        out[name] = f.read_text()
    return out


def can_self_update() -> bool:
    """Only the installed Windows app swaps its own code; elsewhere (Docker, source) update the normal way."""
    return bool(os.environ.get("CLIPPER_FROZEN")) and bool(os.environ.get("CLIPPER_DESKTOP"))


def status() -> dict:
    return {
        "version": VERSION,
        "quick_update_code": bool(os.environ.get("CLIPPER_CODE_DIR")),
        "can_self_update": can_self_update(),
        "installer_url": INSTALLER_URL,
        **{k: state[k] for k in ("checked_at", "latest", "error", "updating")},
    }


def check() -> dict:
    """Ask GitHub for the newest version on the update branch."""
    import httpx

    try:
        with httpx.Client(timeout=30, headers=HEADERS, follow_redirects=True) as c:
            r = c.get(f"https://api.github.com/repos/{REPO}/commits/{BRANCH}")
            r.raise_for_status()
            commit = r.json()
            sha = commit["sha"]
            raw = f"https://raw.githubusercontent.com/{REPO}/{sha}"
            v = c.get(f"{raw}/backend/app/version.py")
            v.raise_for_status()
            m = re.search(r'VERSION = "([^"]+)"', v.text)
            latest = m.group(1) if m else None
            needs_installer = False
            bundled = bundled_requirements()
            if bundled:
                for name, path in (("backend", "backend/requirements.txt"), ("desktop", "desktop/requirements.txt")):
                    rq = c.get(f"{raw}/{path}")
                    rq.raise_for_status()
                    if _norm_req(rq.text) != _norm_req(bundled[name]):
                        needs_installer = True
    except Exception as e:  # noqa: BLE001
        state.update(error=f"Couldn't check for updates: {e}", checked_at=time.time())
        raise RuntimeError(state["error"]) from e
    info = {
        "version": latest, "sha": sha, "message": (commit.get("commit") or {}).get("message", "").split("\n")[0],
        "date": ((commit.get("commit") or {}).get("committer") or {}).get("date"),
        "available": bool(latest) and _ver(latest) > _ver(VERSION),
        "needs_installer": needs_installer,
    }
    state.update(latest=info, error=None, checked_at=time.time())
    return info


def download(info: dict) -> Path:
    """Download and unpack the app code for `info['sha']` into the data folder; returns its folder."""
    import httpx

    sha = info["sha"]
    dest = CODE_DIR / sha[:12]
    tmp = CODE_DIR / f".{sha[:12]}.tmp"
    shutil.rmtree(tmp, ignore_errors=True)
    with httpx.Client(timeout=120, headers=HEADERS, follow_redirects=True) as c:
        r = c.get(f"https://codeload.github.com/{REPO}/zip/{sha}")
        r.raise_for_status()
    with zipfile.ZipFile(io.BytesIO(r.content)) as z:
        names = z.namelist()
        root = names[0].split("/")[0]
        wanted = (f"{root}/backend/app/", f"{root}/frontend/")
        for n in names:
            if not n.startswith(wanted) or n.endswith("/") or "/tests/" in n:
                continue
            rel = n[len(root) + 1:]
            target = (tmp / rel).resolve()
            if not str(target).startswith(str(tmp.resolve())):
                continue  # never write outside the folder
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(z.read(n))
    if not (tmp / "backend" / "app" / "main.py").is_file() or not (tmp / "frontend" / "index.html").is_file():
        shutil.rmtree(tmp, ignore_errors=True)
        raise RuntimeError("The downloaded update was incomplete, so it wasn't installed.")
    m = re.search(r'VERSION = "([^"]+)"', (tmp / "backend" / "app" / "version.py").read_text())
    if not m or m.group(1) != info["version"]:
        shutil.rmtree(tmp, ignore_errors=True)
        raise RuntimeError("The downloaded update had an unexpected version, so it wasn't installed.")
    shutil.rmtree(dest, ignore_errors=True)
    tmp.rename(dest)
    (CODE_DIR / "current.txt").write_text(dest.name)
    # Keep only this version and the one before it.
    keep = {dest.name, Path(os.environ.get("CLIPPER_CODE_DIR", "")).name}
    for d in CODE_DIR.iterdir():
        if d.is_dir() and d.name not in keep and not d.name.startswith("."):
            shutil.rmtree(d, ignore_errors=True)
    return dest


def restart() -> None:
    """Start a fresh copy of the Windows app (it replaces this one), then exit."""
    flags = 0x00000008 | 0x00000200 if sys.platform == "win32" else 0  # DETACHED_PROCESS | NEW_PROCESS_GROUP
    subprocess.Popen([sys.executable, "--after-update"], close_fds=True, creationflags=flags)
    threading.Timer(1.0, lambda: os._exit(0)).start()


def busy() -> bool:
    from . import jobs
    if any(j["status"] not in ("done", "error") for j in jobs.list_jobs()):
        return True
    return bool(db.scalar("SELECT 1 FROM posts WHERE status IN ('posting') LIMIT 1"))


def update(actor: str = "you", force_restart: bool = True) -> dict:
    if not can_self_update():
        raise RuntimeError("Quick updates work in the installed Windows app. Here, update with git pull / docker compose build.")
    if state["updating"]:
        raise RuntimeError("Already updating")
    info = check()
    if not info["available"]:
        return {"updated": False, "message": f"You're on the newest version ({VERSION})."}
    if info["needs_installer"]:
        return {"updated": False, "needs_installer": True, "installer_url": INSTALLER_URL,
                "message": f"Version {info['version']} needs new parts, so it has to be installed with the full installer."}
    state["updating"] = True
    try:
        download(info)
    finally:
        state["updating"] = False
    db.log(f"Updating ZofaxClipping from {VERSION} to {info['version']}: {info['message']}", kind="general", actor=actor)
    if force_restart:
        restart()
    return {"updated": True, "version": info["version"], "message": f"Updating to {info['version']}… the app restarts in a moment."}


def auto_tick() -> None:
    """Called by the scheduler: install quick updates automatically when idle."""
    from . import notify, settings
    if not can_self_update() or not settings.get("auto_update_app"):
        return
    info = check()
    if not info["available"]:
        return
    if info["needs_installer"]:
        if db.scalar("SELECT value FROM settings WHERE key='installer_notified'") != f'"{info["version"]}"':
            db.execute("INSERT OR REPLACE INTO settings(key,value) VALUES('installer_notified',?)", (f'"{info["version"]}"',))
            db.log(f"ZofaxClipping {info['version']} is available but needs the full installer: {INSTALLER_URL}", kind="general")
            notify.notify("problems", "Full update available",
                          f"Version {info['version']} needs the full installer. Download it from GitHub Actions.", "#settings")
        return
    if busy():
        return  # try again next time, when nothing is being clipped or uploaded
    update(actor="system")
