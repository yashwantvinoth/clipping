"""Quick app updates: check GitHub, download only the app code, and the launcher's overlay handling."""
import io
import json
import os
import subprocess
import sys
import zipfile
from pathlib import Path

import httpx
import pytest

from tests.test_api import app_env  # noqa: F401

ROOT = Path(__file__).resolve().parents[2]
SHA = "abc123def4567890abc123def4567890abc12345"


def make_zip(version: str, evil: bool = False) -> bytes:
    buf = io.BytesIO()
    root = f"clipping-{SHA}"
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr(f"{root}/backend/app/__init__.py", "")
        z.writestr(f"{root}/backend/app/main.py", "app = None\n")
        z.writestr(f"{root}/backend/app/version.py", f'APP_NAME = "ZofaxClipping"\nVERSION = "{version}"\n')
        z.writestr(f"{root}/backend/tests/test_x.py", "x")
        z.writestr(f"{root}/frontend/index.html", "<html></html>")
        z.writestr(f"{root}/README.md", "readme")
        if evil:
            z.writestr(f"{root}/frontend/../../../escape.txt", "nope")
    return buf.getvalue()


@pytest.fixture()
def upd(app_env, monkeypatch, tmp_path):  # noqa: F811
    from app import appupdate
    monkeypatch.setattr(appupdate, "CODE_DIR", tmp_path / "code")
    remote = {"version": "9.9.9", "backend_req": "fastapi>=0.115\n", "desktop_req": "pywebview\n", "evil": False}

    def handler(req: httpx.Request):
        u = str(req.url)
        if u.endswith(f"/commits/{appupdate.BRANCH}"):
            return httpx.Response(200, json={"sha": SHA, "commit": {"message": "Add things\n\nbody", "committer": {"date": "2026-12-03"}}})
        if u.endswith("/backend/app/version.py"):
            return httpx.Response(200, text=f'VERSION = "{remote["version"]}"\n')
        if u.endswith("/backend/requirements.txt"):
            return httpx.Response(200, text=remote["backend_req"])
        if u.endswith("/desktop/requirements.txt"):
            return httpx.Response(200, text=remote["desktop_req"])
        if "codeload.github.com" in u:
            return httpx.Response(200, content=make_zip(remote["version"], remote["evil"]))
        raise AssertionError(u)

    real = httpx.Client
    monkeypatch.setattr(httpx, "Client", lambda **kw: real(transport=httpx.MockTransport(handler),
                                                          **{k: v for k, v in kw.items() if k != "transport"}))
    bundle = tmp_path / "bundle"
    for name, text in (("backend", "# deps\nfastapi>=0.115\n"), ("desktop", "pywebview\n")):
        (bundle / "requirements" / name).mkdir(parents=True)
        (bundle / "requirements" / name / "requirements.txt").write_text(text)
    monkeypatch.setenv("CLIPPER_BUNDLE_DIR", str(bundle))
    return appupdate, remote


def test_check_and_download(upd, tmp_path):
    appupdate, remote = upd
    info = appupdate.check()
    assert info["available"] and info["version"] == "9.9.9" and not info["needs_installer"]
    assert info["message"] == "Add things"
    d = appupdate.download(info)
    assert (d / "backend" / "app" / "main.py").is_file() and (d / "frontend" / "index.html").is_file()
    assert not (d / "backend" / "tests").exists() and not (d / "README.md").exists()
    assert (appupdate.CODE_DIR / "current.txt").read_text() == SHA[:12]


def test_needs_installer_when_libraries_change(upd):
    appupdate, remote = upd
    remote["backend_req"] = "fastapi>=0.115\nsomething-new>=1\n"
    assert appupdate.check()["needs_installer"] is True


def test_no_update_when_same_version(upd):
    appupdate, remote = upd
    from app.version import VERSION
    remote["version"] = VERSION
    assert appupdate.check()["available"] is False


def test_rejects_path_escape_and_wrong_version(upd, tmp_path):
    appupdate, remote = upd
    remote["evil"] = True
    info = appupdate.check()
    appupdate.download(info)
    assert not (tmp_path / "escape.txt").exists() and not (appupdate.CODE_DIR.parent / "escape.txt").exists()
    with pytest.raises(RuntimeError):
        appupdate.download({**info, "version": "1.0.0"})


def test_update_refused_outside_installed_app(upd, monkeypatch):
    appupdate, _ = upd
    monkeypatch.delenv("CLIPPER_FROZEN", raising=False)
    with pytest.raises(RuntimeError):
        appupdate.update()


def test_api_endpoints(app_env, upd):  # noqa: F811
    c = app_env["client"]
    st = c.get("/api/app-update").json()
    assert st["can_self_update"] is False and st["version"]
    r = c.post("/api/app-update/check").json()
    assert r["latest"]["version"] == "9.9.9"
    assert c.post("/api/app-update/apply").status_code == 400  # not the installed Windows app


LAUNCHER_PROBE = r"""
import json, sys
sys.argv = ["x"]
sys.path.insert(0, {desktop!r})
import clipper_desktop as d
out = {{"version": d.VERSION, "overlay": str(d.OVERLAY) if d.OVERLAY else None, "path0": sys.path[0]}}
if {drop}:
    d._drop_overlay("test")
    out.update(after=d.VERSION, current_exists=(d.CODE_DIR / "current.txt").exists())
print(json.dumps(out))
"""


def _run_launcher(tmp_path, drop=False):
    env = {**os.environ, "DATA_DIR": str(tmp_path / "data")}
    code = LAUNCHER_PROBE.format(desktop=str(ROOT / "desktop"), drop=drop)
    r = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout.strip().splitlines()[-1])


def _make_overlay(tmp_path, version):
    d = tmp_path / "data" / "code" / "abc"
    (d / "backend" / "app").mkdir(parents=True)
    (d / "frontend").mkdir(parents=True)
    (d / "backend" / "app" / "main.py").write_text("")
    (d / "backend" / "app" / "version.py").write_text(f'VERSION = "{version}"\n')
    (d / "frontend" / "index.html").write_text("")
    (tmp_path / "data" / "code" / "current.txt").write_text("abc")
    return d


def test_launcher_uses_newer_overlay(tmp_path):
    from app.version import VERSION
    newer = ".".join(str(int(x) + (1 if i == 0 else 0)) for i, x in enumerate(VERSION.split(".")))
    d = _make_overlay(tmp_path, newer)
    out = _run_launcher(tmp_path)
    assert out["version"] == newer and out["overlay"] == str(d) and out["path0"] == str(d / "backend")
    out = _run_launcher(tmp_path, drop=True)
    assert out["after"] == VERSION and out["current_exists"] is False


def test_launcher_ignores_older_overlay(tmp_path):
    from app.version import VERSION
    _make_overlay(tmp_path, "0.0.1")
    out = _run_launcher(tmp_path)
    assert out["overlay"] is None and out["version"] == VERSION
