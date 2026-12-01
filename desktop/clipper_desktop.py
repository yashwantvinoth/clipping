"""ZofaxClipping for Windows: runs the engine in the background, shows the dashboard in a native
window, and lives in the system tray so automation keeps running when the window is closed.

    ZofaxClipping.exe              open normally
    ZofaxClipping.exe --minimized  start in the tray (used by "Start with Windows")
    ZofaxClipping.exe --headless   engine only, no window or tray (for servers / testing)
"""
import ctypes
import json
import os
import socket
import sys
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path

APP = "ZofaxClipping"
VERSION = "2.3.2"  # keep in sync with backend/app/version.py (a test checks this)
OLD_NAMES = ["Clipper"]  # earlier names of this app (their exe names and data folders)
PORT = int(os.environ.get("CLIPPER_PORT", "8000"))
HOST = os.environ.get("CLIPPER_HOST", "127.0.0.1")
FROZEN = getattr(sys, "frozen", False)
BASE = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[1]))


def app_data_root() -> Path:
    return Path(os.environ.get("LOCALAPPDATA") or str(Path.home() / ".local" / "share"))


def data_dir() -> Path:
    if os.environ.get("DATA_DIR"):
        return Path(os.environ["DATA_DIR"])
    return app_data_root() / APP


DATA = data_dir()
DATA.mkdir(parents=True, exist_ok=True)

# A windowed .exe has no console: send output to a log file so nothing crashes on print().
if sys.stdout is None or FROZEN:
    log = open(DATA / "clipper.log", "a", buffering=1, encoding="utf-8")  # noqa: SIM115
    sys.stdout = sys.stderr = log

os.environ.setdefault("DATA_DIR", str(DATA))
os.environ.setdefault("HF_HOME", str(DATA / "models"))
os.environ["CLIPPER_DESKTOP"] = "1"
os.environ.setdefault("FRONTEND_DIR", str(BASE / "frontend"))
ffmpeg_dir = BASE / "ffmpeg"
if ffmpeg_dir.is_dir():
    os.environ["PATH"] = str(ffmpeg_dir) + os.pathsep + os.environ.get("PATH", "")
if not FROZEN:
    sys.path.insert(0, str(BASE / "backend"))

URL = f"http://127.0.0.1:{PORT}"


def port_in_use() -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.5)
        return s.connect_ex(("127.0.0.1", PORT)) == 0


def health() -> dict | None:
    try:
        with urllib.request.urlopen(URL + "/api/health", timeout=2) as r:
            data = json.load(r)
            return data if data.get("ok") is True else None
    except Exception:  # noqa: BLE001
        return None


def healthy() -> bool:
    return health() is not None


def is_current(info: dict | None) -> bool:
    return bool(info) and info.get("app") == APP and info.get("version") == VERSION


def stop_old_instance(info: dict | None) -> bool:
    """Close an older copy of the app (e.g. the original "Clipper") that is holding our port."""
    print(f"Closing an older running copy ({(info or {}).get('app', 'unknown')} {(info or {}).get('version', '')})", flush=True)
    key_file = DATA / "instance.key"
    if info and info.get("app") == APP and key_file.exists():
        try:
            req = urllib.request.Request(URL + "/api/shutdown", method="POST",
                                         headers={"X-Instance-Key": key_file.read_text().strip()})
            urllib.request.urlopen(req, timeout=3).read()
        except Exception:  # noqa: BLE001
            pass
    if sys.platform == "win32":
        import subprocess
        flags = 0x08000000  # CREATE_NO_WINDOW
        for name in OLD_NAMES:
            subprocess.run(["taskkill", "/F", "/IM", f"{name}.exe"], capture_output=True, creationflags=flags)
        subprocess.run(["taskkill", "/F", "/FI", f"PID ne {os.getpid()}", "/IM", f"{APP}.exe"],
                       capture_output=True, creationflags=flags)
    for _ in range(60):
        if not port_in_use():
            return True
        time.sleep(0.25)
    return False


def migrate_old_data() -> None:
    """Bring accounts, settings and clips across from an earlier version's data folder."""
    if os.environ.get("CLIPPER_NO_MIGRATE") or (DATA / "clipper.db").exists():
        return
    import shutil
    for name in OLD_NAMES:
        old = app_data_root() / name
        if not (old / "clipper.db").exists() or old.resolve() == DATA.resolve():
            continue
        print(f"Moving your data from {old} to {DATA}", flush=True)
        for item in old.iterdir():
            if item.name in ("clipper.log", "webview", "instance.key"):
                continue
            dest = DATA / item.name
            try:
                if item.is_dir():
                    shutil.copytree(item, dest, dirs_exist_ok=True)
                else:
                    shutil.copy2(item, dest)
            except OSError as e:
                print(f"couldn't copy {item}: {e}", flush=True)
        (old / "MOVED-TO-ZofaxClipping.txt").write_text(f"This data was copied to {DATA}. You can delete this folder.\n")
        return


def start_server():
    import uvicorn

    from app.main import app

    config = uvicorn.Config(app, host=HOST, port=PORT, log_level="warning", log_config=None)
    server = uvicorn.Server(config)
    t = threading.Thread(target=server.run, name="server", daemon=True)
    t.start()
    for _ in range(200):
        if healthy():
            break
        time.sleep(0.1)
    return server


# ---- keep the PC awake while automation is on (Windows only) ----
ES_CONTINUOUS, ES_SYSTEM_REQUIRED = 0x80000000, 0x00000001


def automation_on() -> bool:
    try:
        from app import settings

        return bool(settings.get("automation_enabled"))
    except Exception:  # noqa: BLE001
        return True


def keep_awake_loop(stop: threading.Event):
    if sys.platform != "win32":
        return
    kernel = ctypes.windll.kernel32
    while not stop.is_set():
        flags = ES_CONTINUOUS | (ES_SYSTEM_REQUIRED if automation_on() else 0)
        kernel.SetThreadExecutionState(flags)
        stop.wait(60)
    kernel.SetThreadExecutionState(ES_CONTINUOUS)


class Api:
    """Exposed to the dashboard as window.pywebview.api."""

    def open_url(self, url: str):
        if isinstance(url, str) and url.startswith(("https://", "http://")):
            webbrowser.open(url)


def webview_storage() -> Path:
    """The window's browser data. Wiped whenever the app version changes, so an update can never keep
    showing pages cached from the previous version."""
    import shutil
    store = DATA / "webview"
    marker = DATA / "webview.version"
    try:
        if marker.read_text().strip() != VERSION:
            raise FileNotFoundError
    except OSError:
        shutil.rmtree(store, ignore_errors=True)
        store.mkdir(parents=True, exist_ok=True)
        marker.write_text(VERSION)
    return store


def run_desktop(minimized: bool):
    import pystray
    import webview
    from PIL import Image

    state = {"quitting": False}
    window = webview.create_window(APP, URL, js_api=Api(), width=1280, height=860, min_size=(420, 600),
                                   hidden=minimized, background_color="#020306", text_select=True)

    def on_closing():
        if state["quitting"]:
            return True
        window.hide()
        if not state.get("told"):
            state["told"] = True
            try:
                tray.notify("ZofaxClipping is still running in the tray. Right-click the icon to quit.", APP)
            except Exception:  # noqa: BLE001
                pass
        return False  # keep running in the tray

    window.events.closing += on_closing

    def show(_icon=None, _item=None):
        window.show()
        window.restore()

    def toggle_automation(_icon, _item):
        from app import settings
        settings.set_many({"automation_enabled": not automation_on()})

    def open_browser(_icon, _item):
        webbrowser.open(URL)

    def quit_app(_icon, _item):
        state["quitting"] = True
        tray.stop()
        window.destroy()

    icon_path = BASE / "frontend" / "icons" / "icon-192.png"
    tray = pystray.Icon(APP, Image.open(icon_path), APP, menu=pystray.Menu(
        pystray.MenuItem("Open ZofaxClipping", show, default=True),
        pystray.MenuItem("Open in browser", open_browser),
        pystray.MenuItem("Automation on", toggle_automation, checked=lambda _i: automation_on()),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("Quit ZofaxClipping", quit_app),
    ))
    tray.run_detached()
    try:  # Windows pop-up notifications for new clips, posts, problems and milestones
        from app import notify
        notify.desktop_hooks.append(lambda title, body: tray.notify(body, title))
    except Exception:  # noqa: BLE001
        pass
    webview.start(private_mode=False, storage_path=str(webview_storage()))
    try:
        tray.stop()
    except Exception:  # noqa: BLE001
        pass


def main():
    args = set(sys.argv[1:])
    if port_in_use():
        info = health()
        if is_current(info):
            # This version is already running: just bring up the dashboard.
            if "--minimized" not in args:
                webbrowser.open(URL)
            return
        if info is not None:
            stop_old_instance(info)  # an older ZofaxClipping / Clipper: replace it with this version
    if port_in_use():
        msg = f"Port {PORT} is being used by another program. Set CLIPPER_PORT to use a different port."
        print(msg)
        if sys.platform == "win32" and FROZEN:
            ctypes.windll.user32.MessageBoxW(0, msg, APP, 0x10)
        return

    migrate_old_data()
    server = start_server()
    stop = threading.Event()
    threading.Thread(target=keep_awake_loop, args=(stop,), daemon=True).start()
    print(f"ZofaxClipping running at {URL} (data: {DATA})", flush=True)
    try:
        if "--headless" in args:
            while True:
                time.sleep(3600)
        else:
            run_desktop("--minimized" in args)
    except KeyboardInterrupt:
        pass
    finally:
        stop.set()
        server.should_exit = True
        time.sleep(0.5)


if __name__ == "__main__":
    main()
