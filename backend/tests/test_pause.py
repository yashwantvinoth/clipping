"""Pausing and resuming clipping (single jobs, all jobs, and continuing after a restart)."""
import time

from tests.conftest import fake_words
from tests.test_api import app_env, wait_done  # noqa: F401


def wait_status(client, job_id, status, timeout=60):
    end = time.time() + timeout
    while time.time() < end:
        j = client.get(f"/api/jobs/{job_id}").json()
        if j["status"] == status:
            return j
        time.sleep(0.2)
    raise AssertionError(f"never reached {status}: {j}")


def new_job(c):
    r = c.post("/api/jobs", json={"url": "https://youtu.be/abc123", "clips": 2, "min_seconds": 10, "max_seconds": 20})
    assert r.status_code == 200, r.text
    return r.json()["id"]


def test_pause_all_then_resume(app_env):
    c = app_env["client"]
    assert c.post("/api/clipping/pause", json={"paused": True}).json() == {"paused": True}
    jid = new_job(c)
    wait_status(c, jid, "paused")
    o = c.get("/api/overview").json()
    assert o["clipping_paused"] is True and o["working"][0]["id"] == jid
    c.post("/api/clipping/pause", json={"paused": False})
    j = wait_done(c, jid)
    assert j["status"] == "done" and len(j["clips"]) >= 1 and j.get("stage_times", {}).get("render")


def test_pause_mid_job_continues_where_it_stopped(app_env, monkeypatch):
    c, jobs = app_env["client"], app_env["jobs"]
    from app import pipeline
    calls = {"download": 0, "transcribe": 0}
    real_download = pipeline.download

    def counting_download(url, out_dir, progress):
        calls["download"] += 1
        return real_download(url, out_dir, progress)

    def pausing_transcribe(wav, progress):
        calls["transcribe"] += 1
        if calls["transcribe"] == 1:
            jobs.pause(wav.parent.name)  # the user taps Pause while it's transcribing
        progress(0.5)
        return fake_words(12), "en"

    monkeypatch.setattr(pipeline, "download", counting_download)
    monkeypatch.setattr(pipeline, "transcribe", pausing_transcribe)
    jid = new_job(c)
    j = wait_status(c, jid, "paused")
    assert j["paused"] is True and calls["download"] == 1
    assert (jobs.job_dir(jid) / "progress.json").is_file()  # the downloaded video is remembered
    assert c.post(f"/api/jobs/{jid}/resume").status_code == 200
    j = wait_done(c, jid)
    assert j["status"] == "done" and len(j["clips"]) >= 1
    assert calls["download"] == 1 and calls["transcribe"] == 2  # didn't download again
    assert not (jobs.job_dir(jid) / "progress.json").exists()


def test_pause_queued_job_and_restart_resume(app_env):
    c, jobs = app_env["client"], app_env["jobs"]
    c.post("/api/clipping/pause", json={"paused": True})
    jid = new_job(c)
    wait_status(c, jid, "paused")
    assert c.post(f"/api/jobs/{jid}/pause").status_code == 200
    c.post("/api/clipping/pause", json={"paused": False})
    time.sleep(1)
    assert c.get(f"/api/jobs/{jid}").json()["status"] == "paused"  # still paused on its own
    # a job that was mid-way when the app closed continues after a restart
    jobs.update(jid, status="transcribe", paused=False)
    jobs.load_all()
    assert wait_done(c, jid)["status"] == "done"
    assert c.post("/api/jobs/nope/pause").status_code == 404
