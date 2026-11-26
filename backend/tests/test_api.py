"""Runs the whole app with the network bits (YouTube download, Whisper) faked."""
import importlib
import shutil
import time

import pytest
from fastapi.testclient import TestClient

from tests.conftest import fake_words


@pytest.fixture()
def client(tmp_path, monkeypatch, wide_video):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    from app import config
    importlib.reload(config)
    from app import jobs, pipeline
    importlib.reload(jobs)
    importlib.reload(pipeline)

    def fake_download(url, out_dir, progress):
        dst = out_dir / "source.mp4"
        shutil.copy(wide_video, dst)
        progress(1.0)
        return dst, {"title": "Test video", "thumbnail": None}

    monkeypatch.setattr(pipeline, "download", fake_download)
    monkeypatch.setattr(pipeline, "transcribe", lambda wav, progress: (fake_words(12), "en"))
    from app import main
    importlib.reload(main)
    return TestClient(main.app)


def wait_done(client, job_id, timeout=120):
    end = time.time() + timeout
    while time.time() < end:
        j = client.get(f"/api/jobs/{job_id}").json()
        if j["status"] in ("done", "error"):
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
    assert client.delete(f"/api/jobs/{job['id']}").status_code == 200
    assert client.get(f"/api/jobs/{job['id']}").status_code == 404


def test_bad_url(client):
    r = client.post("/api/jobs", json={"url": "not a link"})
    assert r.status_code in (400, 422)


def test_file_path_guard(client):
    assert client.get("/files/abc/../../etc/passwd").status_code == 404
