"""History log coverage + filters, and the monetization report."""
import time

from tests.test_api import app_env  # noqa: F401
from tests.test_automation import env, link_account, make_clips  # noqa: F401


def test_everything_is_logged_and_filterable(env):
    c, db = env["client"], env["db"]
    acct = link_account(env)                                     # account
    c.put("/api/settings", json={"posting_gap_minutes": 30, "google_client_secret": "s3cret"})  # settings
    c.post("/api/automation", json={"enabled": False})           # automation
    c.post("/api/automation", json={"enabled": True})
    clips = make_clips(env, 2)                                   # job
    c.patch(f"/api/clips/{clips[0]['id']}", json={"title": "New title"})
    c.post(f"/api/clips/{clips[0]['id']}/approve", json={"account_ids": [acct["id"]]})
    if len(clips) > 1:
        c.post(f"/api/clips/{clips[1]['id']}/reject")
    post = c.get("/api/posts?status=upcoming").json()[0]
    c.post(f"/api/posts/{post['id']}/now")
    c.patch(f"/api/accounts/{acct['id']}", json={"mode": "draft"})
    c.post("/api/earnings", json={"amount": 12.5, "source": "Whop campaign", "note": "week 1"})

    h = c.get("/api/history?limit=200").json()
    msgs = " | ".join(r["message"] for r in h["items"])
    for needle in ("Started linking a YouTube account", "Linked YouTube account My Channel", "Changed settings: posting gap minutes: 90 → 30",
                   "google client secret (changed)", "Paused automation", "Turned automation on", "Started clipping a video",
                   "Edited the title of clip", "Approved clip", "Scheduled “New title” for My Channel", "Asked to post",
                   "Logged earnings: $12.50 from Whop campaign"):
        assert needle in msgs, needle
    assert "s3cret" not in msgs  # secrets never written to history
    assert {"account", "settings", "automation", "job", "clip", "post", "money"} <= set(h["counts"])

    you = c.get("/api/history?actor=you&limit=200").json()
    assert you["items"] and all(r["actor"] == "you" for r in you["items"])
    auto = c.get("/api/history?actor=system&limit=200").json()
    assert all(r["actor"] == "system" for r in auto["items"])
    only = c.get("/api/history?kind=settings,money").json()
    assert {r["kind"] for r in only["items"]} == {"settings", "money"}
    assert c.get("/api/history?q=Whop campaign").json()["total"] == 1
    assert c.get("/api/history?platform=youtube").json()["total"] >= 2
    assert c.get(f"/api/history?since={time.time() + 60}").json()["total"] == 0
    page1 = c.get("/api/history?limit=3").json()["items"]
    page2 = c.get(f"/api/history?limit=3&before={page1[-1]['id']}").json()["items"]
    assert page2 and page2[0]["id"] < page1[-1]["id"]
    csv = c.get("/api/history/export?kind=money")
    assert csv.status_code == 200 and "Whop campaign" in csv.text and csv.text.startswith("time,category")


def test_wrong_password_logged_once(env):
    c, s = env["client"], env["settings"]
    s.set_many({"access_token": "pw"})
    for _ in range(3):
        assert c.get("/api/overview", headers={"X-Access-Token": "bad"}).status_code == 401
    assert c.get("/api/auth", headers={"X-Access-Token": "pw"}).status_code == 200
    h = c.get("/api/history?kind=security", headers={"X-Access-Token": "pw"}).json()
    msgs = [r["message"] for r in h["items"]]
    assert sum("wrong password" in m for m in msgs) == 1
    assert any(m.startswith("Signed in") for m in msgs)


def test_monetization_report(env):
    c, db = env["client"], env["db"]
    now = time.time()
    yt = db.insert("accounts", platform="youtube", remote_id="y", name="YT", followers=600, created=now, data={})
    tt = db.insert("accounts", platform="tiktok", remote_id="t", name="TT", followers=12000, created=now, data={})
    db.insert("account_stats", account_id=tt, at=now - 20 * 86400, followers=10000)
    sid = db.insert("sources", platform="youtube", url="u", remote_id="UC1", name="Pod", created=now,
                    options={"campaign_rate": 2.0})
    for i in range(4):
        cid = db.insert("clips", job_id="0" * 12, source_id=sid, title=f"c{i}", file="clip01.mp4", duration=35, created=now)
        for aid, views in ((yt, 1_000_000), (tt, 40_000)):
            pid = db.insert("posts", clip_id=cid, account_id=aid, platform="x", status="posted", posted_at=now - 86400,
                            privacy="public", views=views)
            db.insert("stats", post_id=pid, at=now - 40 * 86400, views=0)
            db.insert("stats", post_id=pid, at=now, views=views)
    r = c.get("/api/monetization").json()
    accts = {a["name"]: a for a in r["accounts"]}
    fan = accts["YT"]["programs"][0]
    assert fan["id"] == "ypp_fan" and fan["eligible"] is True          # 600 subs, 4 uploads, 4M shorts views
    full = accts["YT"]["programs"][1]
    assert full["eligible"] is False and full["progress"] == 0.4      # limited by 4M of 10M Shorts views
    crp = accts["TT"]["programs"][0]
    assert crp["eligible"] is True                                       # 12k followers, 160k views
    assert accts["TT"]["metrics"]["followers_per_day"] > 0
    assert any("1 minute" in t["text"] for t in r["tips"])               # 35s clips on TikTok
    camp = r["campaigns"][0]
    assert camp["views"] == 4 * 1_040_000 and camp["earned"] == round(4 * 1_040_000 / 1000 * 2.0, 2)
    assert r["totals"]["eligible_programs"] == 2 and r["totals"]["potential_monthly"] > 0
    e = c.post("/api/earnings", json={"amount": 50, "source": "YouTube"}).json()
    assert c.get("/api/monetization").json()["totals"]["logged_all"] == 50
    assert c.delete(f"/api/earnings/{e['id']}").status_code == 200
    assert c.get("/api/monetization").json()["totals"]["logged_all"] == 0
