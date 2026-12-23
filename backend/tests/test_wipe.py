"""Delete everything: YouTube videos online, all clips/videos/topics locally; TikTok/Instagram listed for the user."""
import time

from tests.test_api import app_env  # noqa: F401


def test_wipe_everything(app_env, monkeypatch):
    c, db, jobs = app_env["client"], app_env["db"], app_env["jobs"]
    from app import config, wipe
    from app.platforms import youtube
    deleted = []
    monkeypatch.setattr(youtube, "delete_video", lambda acct, vid: deleted.append(vid) or vid != "gone1")
    yt = db.insert("accounts", platform="youtube", remote_id="UC1", name="Cats", status="ok", access_token="x",
                   expires_at=time.time() + 3600, created=time.time(), data={"can_delete": False})
    tt = db.insert("accounts", platform="tiktok", remote_id="t1", name="TT", status="ok", access_token="x",
                   expires_at=time.time() + 3600, created=time.time())
    c.put(f"/api/autopilot/{yt}", json={"niche": "ranking", "post_times": ["12:00"], "enabled": True})
    clip = db.insert("clips", job_id="j", idx=1, title="Ranking cats", status="approved", created=time.time())
    db.insert("topics", account_id=yt, title="Ranking cats", status="made", clip_id=clip, pos=0, created=time.time(), updated=time.time())
    for rid, acct, plat in (("vid1", yt, "youtube"), ("gone1", yt, "youtube"), ("tt9", tt, "tiktok")):
        db.insert("posts", clip_id=clip, account_id=acct, platform=plat, status="posted", remote_id=rid,
                  url=f"https://example.com/{rid}", posted_at=time.time())
    db.insert("posts", clip_id=clip, account_id=yt, platform="youtube", status="scheduled", scheduled_at=time.time() + 999)
    job = jobs.create("topic:x", {"kind": "ap_gather"})

    s = c.get("/api/wipe").json()
    assert s["youtube"][0]["videos"] == 2 and not s["youtube"][0]["can_delete"]
    assert [m["remote_id"] for m in s["manual"]] == ["tt9"]
    assert c.post("/api/wipe", json={"confirm": "nope"}).status_code == 400
    r = c.post("/api/wipe", json={"confirm": "DELETE"})
    assert r.status_code == 400 and "Re-link" in r.json()["detail"]  # needs the "manage videos" permission first

    db.update("accounts", yt, data={"can_delete": True})
    assert c.post("/api/wipe", json={"confirm": "delete"}).status_code == 200
    end = time.time() + 30
    while wipe.state["running"] and time.time() < end:
        time.sleep(0.2)
    assert sorted(deleted) == ["gone1", "vid1"]
    for t in ("posts", "clips", "topics"):
        assert not db.scalar(f"SELECT COUNT(*) FROM {t}"), t
    assert not jobs.list_jobs() and not any(config.JOBS_DIR.iterdir())
    assert [a["platform"] for a in db.all("SELECT * FROM accounts")] == ["youtube"]  # YouTube stays, TikTok unlinked
    s = c.get("/api/wipe").json()
    assert s["youtube"][0]["videos"] == 0 and s["clips"] == 0
    rep = s["report"]
    assert len(rep["youtube_deleted"]) == 2 and [m["url"] for m in rep["manual"]] == ["https://example.com/tt9"]
    ch = c.get(f"/api/autopilot/{yt}").json()["config"]
    assert ch["enabled"] is False and ch["post_times"] == ["12:00"]  # paused, settings kept
