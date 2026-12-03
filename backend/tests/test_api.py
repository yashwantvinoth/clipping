"""Runs the whole app with the network bits (YouTube download, Whisper, platform APIs) faked."""
import importlib
import shutil
import time

import pytest
from fastapi.testclient import TestClient

from tests.conftest import fake_words


@pytest.fixture()
def app_env(tmp_path, monkeypatch, wide_video):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("CLIPPER_NO_SCHEDULER", "1")
    from app import config
    importlib.reload(config)
    from app import db, jobs, main, pipeline, queue, scheduler, settings, sources
    for m in (jobs, pipeline):
        importlib.reload(m)

    def fake_download(url, out_dir, progress):
        dst = out_dir / "source.mp4"
        shutil.copy(wide_video, dst)
        progress(1.0)
        return dst, {"title": "Test video", "thumbnail": None}

    monkeypatch.setattr(pipeline, "download", fake_download)
    monkeypatch.setattr(pipeline, "transcribe", lambda wav, progress: (fake_words(12), "en"))
    importlib.reload(main)
    with TestClient(main.app) as c:
        yield {"client": c, "db": db, "jobs": jobs, "queue": queue, "scheduler": scheduler,
               "settings": settings, "sources": sources, "main": main}


@pytest.fixture()
def client(app_env):
    return app_env["client"]


def wait_done(client, job_id, timeout=120):
    end = time.time() + timeout
    while time.time() < end:
        j = client.get(f"/api/jobs/{job_id}").json()
        if j["status"] in ("done", "error"):
            time.sleep(0.3)  # let the queue hook finish
            return j
        time.sleep(0.5)
    raise AssertionError("timed out")


def test_full_flow(client):
    assert client.get("/").status_code == 200
    assert client.get("/manifest.webmanifest").status_code == 200
    r = client.post("/api/jobs", json={"url": "Check this https://youtu.be/abc123 !", "clips": 2,
                                       "min_seconds": 10, "max_seconds": 20})
    assert r.status_code == 200, r.text
    job = r.json()
    assert job["url"] == "https://youtu.be/abc123"
    j = wait_done(client, job["id"])
    assert j["status"] == "done", j["error"]
    assert 1 <= len(j["clips"]) <= 2
    c = j["clips"][0]
    v = client.get(c["video"], headers={"Range": "bytes=0-99"})
    assert v.status_code == 206 and len(v.content) == 100
    d = client.get(c["video"] + "?download=1")
    assert "attachment" in d.headers["content-disposition"]
    assert client.get(c["thumb"]).status_code == 200

    # Clips land in the review queue.
    q = client.get("/api/clips?status=pending").json()
    assert q["total"] == len(j["clips"])
    assert q["items"][0]["video"].startswith("/files/")
    assert "#shorts" in q["items"][0]["caption"]

    assert client.delete(f"/api/jobs/{job['id']}").status_code == 200
    assert client.get(f"/api/jobs/{job['id']}").status_code == 404
    assert client.get("/api/clips?status=pending").json()["total"] == 0


def test_bad_url(client):
    r = client.post("/api/jobs", json={"url": "not a link"})
    assert r.status_code in (400, 422)


def test_file_path_guard(client):
    assert client.get("/files/abc/../../etc/passwd").status_code == 404


def test_password(app_env):
    c, s = app_env["client"], app_env["settings"]
    s.set_many({"access_token": "hunter2"})
    assert c.get("/api/overview").status_code == 401
    assert c.get("/api/overview", headers={"X-Access-Token": "nope"}).status_code == 401
    assert c.get("/api/overview", headers={"X-Access-Token": "hunter2"}).status_code == 200
    assert c.get("/api/health").json()["auth"] is True
    # Secrets are never sent back.
    st = c.get("/api/settings?token=hunter2").json()
    assert st["access_token"] is True


def test_settings_roundtrip(client):
    r = client.put("/api/settings", json={"posting_gap_minutes": "45", "google_client_id": "abc",
                                          "google_client_secret": "shh", "public_url": "https://x.ts.net/"})
    st = r.json()
    assert st["posting_gap_minutes"] == 45 and st["google_client_id"] == "abc"
    assert st["google_client_secret"] is True and st["public_url"] == "https://x.ts.net"
    p = client.get("/api/platforms").json()
    assert p["youtube"]["configured"] and p["youtube"]["redirect_uri"] == "https://x.ts.net/api/oauth/youtube/callback"
    assert not p["tiktok"]["configured"]


def test_overview_and_stats_empty(client):
    o = client.get("/api/overview").json()
    assert o["pending_clips"] == 0 and o["automation_enabled"] is True
    s = client.get("/api/stats?days=7").json()
    assert len(s["daily"]) >= 7 and s["period_views"] == 0


def test_version_cache_and_shutdown_guard(app_env, monkeypatch):
    c = app_env["client"]
    from app.version import APP_NAME, VERSION
    h = c.get("/api/health").json()
    assert h["app"] == APP_NAME == "ZofaxClipping" and h["version"] == VERSION
    assert c.get("/").headers["cache-control"] == "no-cache"
    assert c.get("/js/app.js").headers["cache-control"] == "no-cache"
    assert "no-cache" not in c.get("/api/health").headers.get("cache-control", "")
    # Shutdown is refused without the per-PC key (and outside the desktop app).
    assert c.post("/api/shutdown").status_code == 403
    assert c.post("/api/shutdown", headers={"X-Instance-Key": "guess"}).status_code == 403


def test_desktop_version_matches_engine():
    import re
    from pathlib import Path

    from app.version import VERSION
    src = (Path(__file__).resolve().parents[2] / "desktop" / "clipper_desktop.py").read_text()
    assert re.search(r'^BUNDLED_VERSION = "([^"]+)"', src, re.M).group(1) == VERSION


def test_verification_files(client):
    r = client.post("/api/verify-files", json={"name": "tiktokAbC123xyz.txt",
                                               "content": "tiktok-developers-site-verification=AbC123xyz"})
    assert r.status_code == 200 and r.json()["url"].endswith("/tiktokAbC123xyz.txt")
    f = client.get("/tiktokAbC123xyz.txt")
    assert f.status_code == 200 and f.text == "tiktok-developers-site-verification=AbC123xyz"
    assert client.post("/api/verify-files", json={"name": "../evil.txt", "content": "x"}).status_code == 400
    assert client.post("/api/verify-files", json={"name": "index.html", "content": "x"}).status_code == 400
    assert client.get("/").status_code == 200  # normal pages still served
    assert client.get("/api/verify-files").json()[0]["name"] == "tiktokAbC123xyz.txt"


def test_upload_video_file(client, wide_video):
    data = wide_video.read_bytes()
    r = client.post("/api/jobs/upload?filename=My%20Gameplay.mp4&clips=1&min_seconds=8&max_seconds=14", content=data)
    assert r.status_code == 200, r.text
    job = r.json()
    assert job["title"] == "My Gameplay"
    j = wait_done(client, job["id"])
    assert j["status"] == "done", j["error"]
    assert len(j["clips"]) == 1
    assert client.post("/api/jobs/upload?filename=notes.txt", content=b"x" * 2000).status_code == 400
    assert client.post("/api/jobs/upload?filename=a.mp4", content=b"").status_code == 400
