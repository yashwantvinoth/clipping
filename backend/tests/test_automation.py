"""Sources, approval queue, scheduling, posting and stats with fake platforms."""
import time
from datetime import datetime
from pathlib import Path

import pytest

from tests.test_api import app_env, wait_done  # noqa: F401  (fixture)


class FakePlatform:
    uploads: list = []

    def __init__(self, processing=False, fail=None):
        self.processing, self.fail = processing, fail

    def configured(self):
        return True

    def auth_url(self, state, redirect_uri):
        return f"https://example.com/auth?state={state}&redirect_uri={redirect_uri}"

    def exchange(self, code, redirect_uri):
        return {"access_token": "tok", "refresh_token": "ref", "expires_at": time.time() + 3600,
                "remote_id": "chan1", "name": "My Channel", "handle": "@me", "avatar": None, "followers": 100}

    def refresh(self, account):
        return {"access_token": "tok2", "expires_at": time.time() + 3600}

    def profile(self, account):
        return {"remote_id": "chan1", "name": "My Channel", "avatar": None, "followers": 120}

    def upload(self, account, video, title, caption):
        assert Path(video).is_file()
        if self.fail:
            raise self.fail
        FakePlatform.uploads.append((account["platform"], title, caption))
        if self.processing:
            return {"status": "processing", "publish_id": "pub1", "privacy": "public"}
        return {"status": "posted", "remote_id": "vid1", "url": "https://youtube.com/shorts/vid1", "privacy": "public"}

    def poll(self, account, post):
        return {"status": "posted", "remote_id": "vid2", "url": "https://example.com/v/2"}

    def stats(self, account, posts):
        return {p["id"]: {"views": 1000, "likes": 50, "comments": 5, "shares": 2} for p in posts}


@pytest.fixture()
def env(app_env, monkeypatch):
    from app import main, scheduler
    fake = FakePlatform()
    FakePlatform.uploads = []
    monkeypatch.setattr(main, "platform", lambda name: fake)
    monkeypatch.setattr(scheduler, "platform", lambda name: fake)
    app_env["fake"] = fake
    return app_env


def link_account(env, name="youtube"):
    c = env["client"]
    url = c.post(f"/api/oauth/{name}/start").json()["url"]
    state = url.split("state=")[1].split("&")[0]
    r = c.get(f"/api/oauth/{name}/callback", params={"state": state, "code": "abc"})
    assert r.status_code == 200 and "Account linked" in r.text
    accts = c.get("/api/accounts").json()
    return [a for a in accts if a["platform"] == name][0]


def test_oauth_bad_state(env):
    r = env["client"].get("/api/oauth/youtube/callback", params={"state": "forged", "code": "x"})
    assert r.status_code == 400


def make_clips(env, n=2):
    c = env["client"]
    job = c.post("/api/jobs", json={"url": "https://youtu.be/x", "clips": n, "min_seconds": 8,
                                    "max_seconds": 14}).json()
    j = wait_done(c, job["id"])
    assert j["status"] == "done", j["error"]
    return c.get("/api/clips?status=pending").json()["items"]


def test_approve_schedule_post_and_stats(env):
    c, s = env["client"], env["settings"]
    s.set_many({"posting_start_hour": 0, "posting_end_hour": 24, "posting_gap_minutes": 60, "smart_schedule": False})
    acct = link_account(env)
    clips = make_clips(env)
    assert len(clips) >= 1
    clip = clips[0]
    r = c.post(f"/api/clips/{clip['id']}/approve", json={"account_ids": [acct["id"]], "title": "Edited title"})
    assert r.status_code == 200, r.text
    up = c.get("/api/posts?status=upcoming").json()
    assert len(up) == 1 and up[0]["title"] == "Edited title"
    assert up[0]["scheduled_at"] <= time.time() + 5

    if len(clips) > 1:
        c.post(f"/api/clips/{clips[1]['id']}/approve", json={"account_ids": [acct["id"]]})
        up = c.get("/api/posts?status=upcoming").json()
        assert up[1]["scheduled_at"] - up[0]["scheduled_at"] >= 3599  # posting gap respected

    env["scheduler"].post_due()
    posted = c.get("/api/posts?status=posted").json()
    assert len(posted) == 1 and posted[0]["url"].endswith("vid1")
    assert FakePlatform.uploads[0][1] == "Edited title"

    env["scheduler"].collect_stats(force=True)
    st = c.get("/api/stats?days=7").json()
    assert st["platforms"]["youtube"]["views"] == 1000
    assert st["period_views"] == 1000
    assert st["top"][0]["views"] == 1000
    assert st["accounts"][0]["followers"] == 120
    o = c.get("/api/overview").json()
    assert o["total_views"] == 1000 and o["posted_week"] == 1


def test_processing_then_posted(env):
    env["fake"].processing = True
    acct = link_account(env, "instagram")
    clip = make_clips(env, 1)[0]
    env["client"].post(f"/api/clips/{clip['id']}/approve", json={"account_ids": [acct["id"]], "when": time.time()})
    env["scheduler"].post_due()
    assert env["db"].one("SELECT status FROM posts")["status"] == "processing"
    env["scheduler"].poll_processing()
    p = env["db"].one("SELECT * FROM posts")
    assert p["status"] == "posted" and p["remote_id"] == "vid2"


def test_failure_retries_then_fails(env):
    from app.platforms.base import PlatformError
    env["fake"].fail = PlatformError("quota exceeded", retry=True)
    acct = link_account(env)
    clip = make_clips(env, 1)[0]
    env["client"].post(f"/api/clips/{clip['id']}/approve", json={"account_ids": [acct["id"]], "when": time.time()})
    db = env["db"]
    for _ in range(3):
        db.execute("UPDATE posts SET scheduled_at=? WHERE status='scheduled'", (time.time() - 1,))
        env["scheduler"].post_due()
    p = db.one("SELECT * FROM posts")
    assert p["status"] == "failed" and p["attempts"] == 3 and "quota" in p["error"]
    assert env["client"].post(f"/api/posts/{p['id']}/retry").status_code == 200
    assert db.one("SELECT status FROM posts")["status"] == "scheduled"


def test_auth_error_marks_account(env):
    from app.platforms.base import PlatformError
    env["fake"].fail = PlatformError("token revoked", auth=True, retry=False)
    acct = link_account(env)
    clip = make_clips(env, 1)[0]
    env["client"].post(f"/api/clips/{clip['id']}/approve", json={"account_ids": [acct["id"]], "when": time.time()})
    env["scheduler"].post_due()
    assert env["db"].one("SELECT status FROM accounts")["status"] == "reauth"


def test_daily_cap_and_window(env):
    s, db, q = env["settings"], env["db"], env["queue"]
    s.set_many({"posting_start_hour": 9, "posting_end_hour": 21, "posting_gap_minutes": 0, "daily_cap_youtube": 2, "smart_schedule": False})
    aid = db.insert("accounts", platform="youtube", remote_id="r", name="A", created=time.time())
    acct = db.one("SELECT * FROM accounts WHERE id=?", (aid,))
    base = datetime.now().replace(hour=23, minute=0, second=0, microsecond=0).timestamp()
    t1 = q.next_slot(acct, after=base)
    assert datetime.fromtimestamp(t1).hour == 9  # pushed to the next morning
    for _ in range(2):
        db.insert("posts", clip_id=1, account_id=aid, platform="youtube", status="scheduled", scheduled_at=t1)
    t2 = q.next_slot(acct, after=base)
    assert (datetime.fromtimestamp(t2).date() - datetime.fromtimestamp(t1).date()).days == 1


def test_source_watch_flow(env, monkeypatch):
    sources, c, db = env["sources"], env["client"], env["db"]
    feed = [{"remote_id": "old1", "url": "https://www.youtube.com/watch?v=old1", "title": "Old", "published": 1}]
    monkeypatch.setattr(sources, "resolve", lambda url: {
        "platform": "youtube", "remote_id": "UC123", "name": "Some Podcast", "avatar": None,
        "url": "https://www.youtube.com/channel/UC123"})
    monkeypatch.setattr(sources, "latest", lambda s: list(feed))

    class FakeYDL:
        def __init__(self, *a, **k): pass
        def __enter__(self): return self
        def __exit__(self, *a): pass
        def extract_info(self, url, download=False):
            if "short1" in url:
                return {"duration": 40, "title": "A short"}
            if "live1" in url:
                return {"live_status": "is_live", "title": "Live now"}
            return {"duration": 1800, "title": "New episode", "live_status": "not_live"}

    monkeypatch.setattr(sources, "_ydl", lambda extra=None: FakeYDL())
    acct = link_account(env)
    r = c.post("/api/sources", json={"url": "@somepodcast", "account_ids": [acct["id"]], "auto_approve": True,
                                     "options": {"clips": 1, "min_seconds": 8, "max_seconds": 14}})
    assert r.status_code == 200, r.text
    sid = r.json()["id"]
    time.sleep(0.5)  # background first check
    assert c.post("/api/sources", json={"url": "@somepodcast"}).status_code == 400  # duplicate

    # First check only records the back catalogue.
    assert db.one("SELECT status FROM videos WHERE remote_id='old1'")["status"] == "seen"
    assert c.get(f"/api/sources/{sid}/videos").json() == []

    feed[:0] = [
        {"remote_id": "new1", "url": "https://www.youtube.com/watch?v=new1", "title": "New", "published": 3},
        {"remote_id": "short1", "url": "https://www.youtube.com/watch?v=short1", "title": "S", "published": 2},
        {"remote_id": "live1", "url": "https://www.youtube.com/watch?v=live1", "title": "L", "published": 2},
    ]
    src = db.one("SELECT * FROM sources WHERE id=?", (sid,))
    assert sources.check_source(src) == 1
    st = {v["remote_id"]: v["status"] for v in db.all("SELECT * FROM videos")}
    assert st == {"old1": "seen", "new1": "processing", "short1": "skipped", "live1": "waiting_live"}

    v = db.one("SELECT * FROM videos WHERE remote_id='new1'")
    wait_done(c, v["job_id"])
    assert db.one("SELECT status FROM videos WHERE remote_id='new1'")["status"] == "done"
    # auto-approve: the clip is approved and a post is scheduled to the linked account
    clips = c.get("/api/clips?status=approved").json()["items"]
    assert len(clips) == 1 and clips[0]["source_name"] == "Some Podcast"
    assert len(c.get("/api/posts?status=upcoming").json()) == 1
    srcs = c.get("/api/sources").json()
    assert srcs[0]["clips_total"] == 1 and srcs[0]["last_video"]["status"] == "done"


def test_deleted_posts(env, monkeypatch):
    c, db = env["client"], env["db"]
    acct = link_account(env)
    clip = make_clips(env, 1)[0]
    now = time.time()
    keep = db.insert("posts", clip_id=clip["id"], account_id=acct["id"], platform="youtube", status="posted",
                     posted_at=now, remote_id="v1", privacy="public")
    gone = db.insert("posts", clip_id=clip["id"], account_id=acct["id"], platform="youtube", status="posted",
                     posted_at=now, remote_id="v2", privacy="public")
    manual = db.insert("posts", clip_id=clip["id"], account_id=acct["id"], platform="youtube", status="posted",
                       posted_at=now, privacy="SELF_ONLY")
    # platform reports v2 as deleted
    monkeypatch.setattr(env["fake"], "stats", lambda a, ps: {keep: {"views": 5, "likes": 1, "comments": 0, "shares": 0},
                                                             gone: {"deleted": True}})
    env["scheduler"].collect_stats(force=True)
    assert db.scalar("SELECT status FROM posts WHERE id=?", (gone,)) == "deleted"
    assert db.scalar("SELECT views FROM posts WHERE id=?", (keep,)) == 5
    # manual
    assert c.post(f"/api/posts/{manual}/deleted").status_code == 200
    ids = [p["id"] for p in c.get("/api/posts?status=posted").json()]
    assert ids == [keep]
    h = c.get("/api/history?kind=post").json()["items"]
    assert any(m["message"].startswith("Noticed") for m in h) and any(m["message"].startswith("Marked") for m in h)
