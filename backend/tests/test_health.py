import time

from tests.test_api import app_env  # noqa: F401


def test_checkup_reports_problems_plainly(app_env, monkeypatch):  # noqa: F811
    from app import autopilot, scheduler, settings
    from app.platforms import youtube
    c, db = app_env["client"], app_env["db"]
    monkeypatch.setattr(autopilot, "search_tiktok", lambda q, limit=30: [])  # TikTok blocked
    monkeypatch.setattr(autopilot, "search", lambda q, limit=30: [{"id": "youtube:a"}])
    monkeypatch.setattr(scheduler, "fresh", lambda a: a)
    monkeypatch.setattr(youtube, "profile", lambda a: {"name": a["name"]})

    r = c.get("/api/checkup").json()
    keys = {x["key"]: x for x in r["checks"]}
    assert r["level"] == "error" and keys["nochan"]["fix"] == "#home"
    assert keys["engine"]["level"] == "error"  # no scheduler in tests
    assert keys["search_tiktok"]["level"] == "warn" and "YouTube Shorts instead" in keys["search_tiktok"]["detail"]
    assert keys["search_youtube"]["level"] == "ok"

    aid = db.insert("accounts", platform="youtube", remote_id="UC1", name="IRO", status="ok", created=time.time())
    c.put(f"/api/autopilot/{aid}", json={"niche": "ranking", "post_times": ["18:00"]})
    c.put(f"/api/autopilot/{aid}", json={"enabled": True})
    db.insert("posts", clip_id=0, account_id=aid, platform="youtube", status="failed", scheduled_at=time.time(),
              error="The request cannot be completed because you have exceeded your quota.")
    settings.set_many({"automation_enabled": False})
    r = c.get("/api/checkup?search=false").json()
    keys = {x["key"]: x for x in r["checks"]}
    assert keys["master"]["level"] == "error"
    assert keys[f"ch{aid}auth"]["level"] == "ok"
    assert keys[f"ch{aid}on"]["level"] == "ok" and "18:00" in keys[f"ch{aid}on"]["detail"]
    assert keys[f"ch{aid}post"]["level"] == "error" and "quota" in keys[f"ch{aid}post"]["detail"]
    assert "search_tiktok" not in keys
    assert [x["level"] for x in r["checks"]] == sorted((x["level"] for x in r["checks"]),
                                                      key=["error", "warn", "info", "ok"].index)

    monkeypatch.setattr(youtube, "profile", lambda a: (_ for _ in ()).throw(RuntimeError("Token revoked.")))
    keys = {x["key"]: x for x in c.get("/api/checkup?search=false").json()["checks"]}
    assert keys[f"ch{aid}auth"]["level"] == "error" and keys[f"ch{aid}auth"]["fix"] == "#accounts"


def test_unlinking_forgets_platform_stats(app_env):  # noqa: F811
    c, db = app_env["client"], app_env["db"]
    aid = db.insert("accounts", platform="youtube", remote_id="UC9", name="X", status="ok", created=time.time())
    pid = db.insert("posts", clip_id=0, account_id=aid, platform="youtube", status="posted", views=500, likes=9)
    db.insert("stats", post_id=pid, at=time.time(), views=500)
    db.insert("account_stats", account_id=aid, at=time.time(), followers=40)
    assert c.delete(f"/api/accounts/{aid}").status_code == 200
    assert db.scalar("SELECT COUNT(*) FROM stats") == 0 and db.scalar("SELECT COUNT(*) FROM account_stats") == 0
    assert db.one("SELECT views, likes FROM posts WHERE id=?", (pid,)) == {"views": 0, "likes": 0}


def test_early_upload(app_env, monkeypatch):  # noqa: F811
    from app import jobs, scheduler
    from app.platforms import youtube
    c, db = app_env["client"], app_env["db"]
    aid = db.insert("accounts", platform="youtube", remote_id="UC5", name="IRO", status="ok", created=time.time())
    d = jobs.job_dir("e" * 12)
    d.mkdir(parents=True, exist_ok=True)
    (d / "clip01.mp4").write_bytes(b"x")
    clip = db.insert("clips", job_id="e" * 12, idx=1, file="clip01.mp4", title="Top 5 cats", caption="c",
                     status="approved", created=time.time())
    soon, later = time.time() + 600, time.time() + 5 * 3600
    p_soon = db.insert("posts", clip_id=clip, account_id=aid, platform="youtube", status="scheduled", scheduled_at=soon)
    p_later = db.insert("posts", clip_id=clip, account_id=aid, platform="youtube", status="scheduled", scheduled_at=later)
    calls = []

    def fake_upload(account, video, title, caption, publish_at=None):
        calls.append(publish_at)
        return {"status": "posted", "remote_id": f"v{len(calls)}", "url": "u",
                "privacy": "scheduled" if publish_at else "public"}

    monkeypatch.setattr(scheduler, "fresh", lambda a: a)
    monkeypatch.setattr(youtube, "upload", fake_upload)
    scheduler.post_due()
    assert calls == []  # off by default: nothing goes up before its time

    assert c.put(f"/api/autopilot/{aid}", json={"early_upload": True}).json()["config"]["early_upload"] is True
    scheduler.post_due()
    assert calls == [later]  # 5 h ahead goes up now, set to publish then; 10 min ahead waits for its time
    p = db.one("SELECT * FROM posts WHERE id=?", (p_later,))
    assert p["status"] == "posted" and p["privacy"] == "scheduled" and p["posted_at"] == later
    assert db.one("SELECT status FROM posts WHERE id=?", (p_soon,))["status"] == "scheduled"
    assert "makes it public" in db.one("SELECT message FROM activity ORDER BY id DESC LIMIT 1")["message"]

    db.update("posts", p_soon, scheduled_at=time.time() - 1)
    scheduler.post_due()
    assert calls == [later, None]  # a due post uploads normally, public right away

    # YouTube later reports it as private-with-publishAt → still "scheduled", not a warning
    assert youtube._privacy({"privacyStatus": "private", "publishAt": "x"}) == "scheduled"
    assert youtube._privacy({"privacyStatus": "public"}) == "public"
