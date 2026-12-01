"""Back-catalogue clipping, creator credit, smart schedule, TikTok 1-minute rule, manual auto-post."""
import time
from datetime import datetime

from tests.test_api import app_env, wait_done  # noqa: F401
from tests.test_automation import FakePlatform, env, link_account  # noqa: F401

DAY = 86400
NOW = time.time()
VIDEOS = [{"id": f"v{i}", "title": f"Episode {i}", "ts": NOW - i * 10 * DAY, "duration": 1800} for i in range(6)]


class FakeYDL:
    """Pretends to be yt-dlp for a channel with 6 videos, one per 10 days, plus one live stream."""
    now = NOW
    videos = VIDEOS

    def __init__(self, extra=None):
        self.flat = bool((extra or {}).get("extract_flat"))

    def __enter__(self):
        return self

    def __exit__(self, *a):
        pass

    def extract_info(self, url, download=False):
        if self.flat:
            if url.endswith("/streams"):
                return {"entries": [{"id": "live1", "title": "LIVE"}]}
            return {"entries": [{"id": v["id"], "title": v["title"]} for v in self.videos]}  # flat: no dates
        vid = url.split("v=")[-1]
        if vid == "live1":
            return {"title": "LIVE", "live_status": "is_live"}
        v = next(x for x in self.videos if x["id"] == vid)
        return {"title": v["title"], "timestamp": v["ts"], "duration": v["duration"], "channel": "Some Podcast",
                "webpage_url": url, "live_status": "not_live"}


def _source(env, monkeypatch, **extra):
    sources = env["sources"]
    monkeypatch.setattr(sources, "resolve", lambda url: {"platform": "youtube", "remote_id": "UC9", "name": "Some Podcast",
                                                         "avatar": None, "url": "https://www.youtube.com/channel/UC9"})
    monkeypatch.setattr(sources, "latest", lambda s: [{"remote_id": "v0", "url": "https://www.youtube.com/watch?v=v0",
                                                       "title": "Episode 0", "published": FakeYDL.now}])
    monkeypatch.setattr(sources, "_ydl", lambda extra=None: FakeYDL(extra))
    monkeypatch.setattr(sources, "BACKFILL_PAUSE", 0)
    return env["client"].post("/api/sources", json={"url": "@pod", "options": {"clips": 1, "min_seconds": 8, "max_seconds": 14},
                                                    **extra})


def test_backfill_by_days(env, monkeypatch):
    db = env["db"]
    r = _source(env, monkeypatch, backfill={"days": 35, "max_videos": 10}, permission="campaign")
    assert r.status_code == 200, r.text
    sid = r.json()["id"]
    for _ in range(300):
        s = db.one("SELECT backfill FROM sources WHERE id=?", (sid,))
        if isinstance(s["backfill"], dict) and s["backfill"].get("status") in ("done", "error"):
            break
        time.sleep(0.1)
    bf = db.one("SELECT backfill, permission FROM sources WHERE id=?", (sid,))
    assert bf["permission"] == "campaign"
    assert bf["backfill"]["status"] == "done", bf
    # v0 (today), v1 (10d), v2 (20d), v3 (30d) are inside 35 days; v4/v5 are older; live stream skipped
    queued = {v["remote_id"] for v in db.all("SELECT remote_id FROM videos WHERE source_id=? AND status IN ('processing','done')", (sid,))}
    assert queued == {"v0", "v1", "v2", "v3"}
    assert bf["backfill"]["queued"] == 4
    # max_videos caps it
    hist = env["client"].get("/api/history?q=past videos").json()
    assert hist["total"] >= 2


def test_backfill_max_and_stop(env, monkeypatch):
    c, db = env["client"], env["db"]
    sid = _source(env, monkeypatch).json()["id"]
    time.sleep(0.3)
    st = env["sources"].backfill(sid, time.time() - 365 * DAY, max_videos=2)
    assert st["queued"] == 2 and st["status"] == "done"
    assert c.post(f"/api/sources/{sid}/backfill", json={}).status_code in (400, 422)  # needs a time range
    r = c.delete(f"/api/sources/{sid}/backfill")
    assert r.status_code == 200


def test_credit_on_video_and_caption(env):
    c, db = env["client"], env["db"]
    job = c.post("/api/jobs", json={"url": "https://youtu.be/x", "clips": 1, "min_seconds": 8, "max_seconds": 14}).json()
    wait_done(c, job["id"])
    clip = c.get("/api/clips?status=pending").json()["items"][0]
    # The fake download has no uploader, so no credit; set one and check the caption builder + ASS overlay.
    from app import queue
    from app.captions import build_ass
    line = queue.credit_line("Some Podcast", "https://youtu.be/x")
    assert line == "🎥 Credit: Some Podcast\nhttps://youtu.be/x"
    cap = queue.build_caption("Title", "#shorts", line)
    assert cap.index("Credit") < cap.index("#shorts")
    ass = build_ass([], 0, 10, "DejaVu Sans", credit="Credit: Some Podcast")
    assert "Style: Credit" in ass and ",Credit,,0,0,0,,Credit: Some Podcast" in ass
    env["settings"].set_many({"credit_link": False})
    assert queue.credit_line("X", "https://y") == "🎥 Credit: X"
    env["settings"].set_many({"credit_in_caption": False})
    assert queue.credit_line("X", "https://y") == ""
    assert clip["id"]


def test_smart_schedule_default_and_learned(env):
    db, q, s = env["db"], env["queue"], env["settings"]
    s.set_many({"smart_schedule": True, "posting_gap_minutes": 60, "daily_cap_tiktok": 3})
    aid = db.insert("accounts", platform="tiktok", remote_id="t", name="T", created=time.time(), data={})
    acct = db.one("SELECT * FROM accounts WHERE id=?", (aid,))
    hours, src = q.best_hours(acct)
    assert src == "typical" and hours == q.DEFAULT_HOURS["tiktok"]
    t1 = q.next_slot(acct)
    assert datetime.fromtimestamp(t1).hour in hours and t1 > time.time()
    # fill 3 slots in a day -> the 4th goes to the next day (daily cap)
    slots = []
    for _ in range(4):
        t = q.next_slot(acct)
        slots.append(t)
        db.insert("posts", clip_id=1, account_id=aid, platform="tiktok", status="scheduled", scheduled_at=t)
    days = [datetime.fromtimestamp(t).date() for t in slots]
    assert len(set(days[:3])) <= 2 and days[3] > days[0]
    assert all(datetime.fromtimestamp(t).hour in hours for t in slots)
    # learned: lots of posts at 15:00 doing great
    base = datetime.now().replace(minute=0, second=0, microsecond=0)
    for i in range(14):
        hr, views = (15, 50_000) if i % 2 else (9, 100)
        ts = (base.replace(hour=hr)).timestamp() - (3 + i) * DAY
        db.insert("posts", clip_id=1, account_id=aid, platform="tiktok", status="posted", posted_at=ts, views=views)
    hours, src = q.best_hours(acct)
    assert src == "learned" and hours[0] <= 15 and 15 in hours
    r = env["client"].get("/api/schedule/hours").json()
    assert r["accounts"][0]["source"] == "learned"


def test_tiktok_min_60_on_auto_only(env):
    db, q = env["db"], env["queue"]
    aid = db.insert("accounts", platform="tiktok", remote_id="t", name="T", created=time.time(), data={})
    short = db.insert("clips", job_id="0" * 12, title="short", file="clip01.mp4", duration=35, created=time.time())
    assert q.approve(short, [aid]) == []                       # automatic: skipped (under 1 minute)
    assert len(q.approve(short, [aid], actor="you")) == 1      # you chose it yourself: allowed
    long_ = db.insert("clips", job_id="0" * 12, title="long", file="clip01.mp4", duration=75, created=time.time())
    assert len(q.approve(long_, [aid])) == 1


def test_manual_job_auto_post(env):
    c, db = env["client"], env["db"]
    env["settings"].set_many({"smart_schedule": False, "posting_start_hour": 0, "posting_end_hour": 24})
    acct = link_account(env)
    job = c.post("/api/jobs", json={"url": "https://youtu.be/x", "clips": 1, "min_seconds": 8, "max_seconds": 14,
                                    "account_ids": [acct["id"]], "auto_post": True}).json()
    wait_done(c, job["id"])
    assert c.get("/api/clips?status=pending").json()["total"] == 0
    assert len(c.get("/api/posts?status=upcoming").json()) == 1
