"""Ranking-channel autopilot: topics, gathering clips, rendering, review toggle, setup checklist."""
import shutil
import time
from datetime import datetime

from tests.test_api import app_env, wait_done  # noqa: F401


def setup_fakes(app_env, wide_video, monkeypatch):
    from app import autopilot
    searched = []

    def fake_search(query, limit=30):
        searched.append(query)
        return [{"id": f"youtube:v{i}", "url": f"https://www.youtube.com/shorts/v{i}", "title": f"Clip number {i} #shorts",
                 "views": 1000 * (10 - i), "duration": 40, "creator": f"Creator {i}"} for i in range(8)]

    def fake_download(url, out_dir, progress):
        if url.endswith("v3"):
            raise RuntimeError("Video unavailable")
        dst = out_dir / "source.mp4"
        shutil.copy(wide_video, dst)
        progress(1.0)
        return dst, {"title": "Title of " + url.rsplit("/", 1)[-1], "id": url.rsplit("/", 1)[-1],
                     "webpage_url": url, "channel": "Creator " + url[-1], "view_count": 1000 * (10 - int(url[-1]))}

    monkeypatch.setattr(autopilot, "search", fake_search)
    monkeypatch.setattr(autopilot, "search_tiktok", lambda q, limit=30: [])  # no network in tests: YouTube fills in
    monkeypatch.setattr(autopilot, "_download", fake_download)
    return autopilot, searched


def add_youtube_account(db, remote="UC123", name="My Ranking Channel"):
    return db.insert("accounts", platform="youtube", remote_id=remote, name=name, status="ok",
                     access_token="x", expires_at=time.time() + 3600, created=time.time())


def wait_topics_made(db, n, timeout=300):
    end = time.time() + timeout
    while time.time() < end and (db.scalar("SELECT COUNT(*) FROM topics WHERE status='made'") or 0) < n:
        time.sleep(0.5)
    time.sleep(0.5)


def test_channels_niche_and_ranking_for_review(app_env, wide_video, monkeypatch):
    c, db, jobs = app_env["client"], app_env["db"], app_env["jobs"]
    _, searched = setup_fakes(app_env, wide_video, monkeypatch)
    assert c.get("/api/autopilot").json()["channels"] == []
    a1 = add_youtube_account(db, "UC1", "Cats Ranked")
    a2 = add_youtube_account(db, "UC2", "Fails Ranked")  # e.g. a second channel on the same Google account
    lst = c.get("/api/autopilot").json()
    assert [ch["id"] for ch in lst["channels"]] == [a1, a2] and all(ch["niche"] is None for ch in lst["channels"])
    assert list(lst["niches"]) == ["ranking"]  # the only niche for now
    assert c.get("/api/overview").json()["channels_need_niche"] == 2
    # Can't switch on before a niche; only niches from the list.
    assert c.put(f"/api/autopilot/{a1}", json={"enabled": True}).status_code == 400
    assert c.put(f"/api/autopilot/{a1}", json={"niche": "cooking"}).status_code == 400
    assert c.put("/api/autopilot/99999", json={"niche": "ranking"}).status_code == 404
    o = c.put(f"/api/autopilot/{a1}", json={"niche": "ranking", "theme": "Cute cats", "clips": 4, "clip_seconds": 4}).json()
    assert o["config"]["niche"] == "ranking" and o["config"]["theme"] == "Cute cats" and o["post_to"] == [a1]
    c.put(f"/api/autopilot/{a2}", json={"niche": "ranking", "theme": "Sports fails"})
    assert c.get("/api/overview").json()["channels_need_niche"] == 0

    t = c.post(f"/api/autopilot/{a1}/topics", json={"title": "Ranking cutest cats in history",
                                                    "highlight": ["cutest cats"]}).json()
    assert t["title"] == "Ranking cutest\ncats in history" and t["account_id"] == a1
    assert c.post(f"/api/autopilot/{a1}/topics", json={"title": "Ranking cutest cats in history"}).status_code == 400
    # the same topic is fine on another channel
    assert c.post(f"/api/autopilot/{a2}/topics", json={"title": "Ranking cutest cats in history"}).status_code == 200
    assert len(c.get(f"/api/autopilot/{a2}").json()["queued"]) == 1

    r = c.post(f"/api/autopilot/topics/{t['id']}/make")
    assert r.status_code == 200, r.text
    gather = wait_done(c, r.json()["id"], timeout=240)
    assert gather["status"] == "done", gather.get("error")
    assert searched and len(gather["clips"]) == 4  # v3 failed to download and was skipped
    assert all(cl["duration"] > 0 and cl.get("credit") for cl in gather["clips"])
    assert c.get(gather["clips"][0]["video"]).status_code == 200 and c.get(gather["clips"][0]["thumb"]).status_code == 200

    wait_topics_made(db, 1)
    done = db.one("SELECT * FROM topics WHERE id=?", (t["id"],))
    assert done["status"] == "made", done.get("note")
    clip = db.one("SELECT * FROM clips WHERE id=?", (done["clip_id"],))
    assert clip["status"] == "pending" and clip["title"] == "Ranking cutest cats in history"
    assert clip["account_ids"] == [a1] and "#ranking" in clip["caption"]
    rj = jobs.get(clip["job_id"])
    spec = rj["options"]["spec"]
    assert [s["rank"] for s in spec["segments"]] == [4, 3, 2, 1]
    order = [s["idx"] for s in spec["segments"]]
    views = {cl["index"]: cl["score"] for cl in gather["clips"]}
    assert views[order[-1]] == max(views.values()) and views[order[0]] == sorted(views.values())[-2]
    assert spec["style"]["hook_highlight"] == ["cutest cats"] and spec["style"]["fit"] == "framed"
    assert not db.all("SELECT * FROM posts")  # review is on: nothing posted yet
    v1, v2 = c.get(f"/api/autopilot/{a1}").json(), c.get(f"/api/autopilot/{a2}").json()
    assert v1["to_review"] == 1 and v2["to_review"] == 0 and v1["channel"]["made_today"] == 1

    # Review → open it in the video editor, re-render: it replaces the old one.
    item = next(i for i in c.get("/api/clips?status=pending").json()["items"] if i["id"] == clip["id"])
    assert item["editable"] is True
    sp = c.get(f"/api/rankings/{rj['id']}/spec").json()
    segs = [{k: s[k] for k in ("job_id", "idx", "label", "rank", "start", "end")} for s in sp["spec"]["segments"]][:3]
    for i, s in enumerate(segs):
        s["rank"] = 3 - i
    r = c.post("/api/rankings", json={"segments": segs, "hook": "Ranking cutest\ncats ever", "style": sp["spec"]["style"],
                                      "replaces_clip": clip["id"]})
    assert r.status_code == 200, r.text
    assert wait_done(c, r.json()["id"], timeout=240)["status"] == "done"
    assert db.scalar("SELECT status FROM clips WHERE id=?", (clip["id"],)) == "rejected"
    new = db.one("SELECT * FROM clips WHERE job_id=?", (r.json()["id"],))
    assert new["status"] == "pending" and new["account_ids"] == [a1]
    assert db.scalar("SELECT clip_id FROM topics WHERE id=?", (t["id"],)) == new["id"]

    # Unlinking a channel drops its autopilot settings and queue.
    assert c.delete(f"/api/accounts/{a2}").status_code == 200
    assert not db.scalar("SELECT COUNT(*) FROM topics WHERE account_id=? AND status='queued'", (a2,))
    assert not db.scalar("SELECT 1 FROM ap_channels WHERE account_id=?", (a2,))


def test_tick_runs_each_channel_without_review(app_env, wide_video, monkeypatch):
    c, db = app_env["client"], app_env["db"]
    autopilot, _ = setup_fakes(app_env, wide_video, monkeypatch)
    a1 = add_youtube_account(db, "UC1", "Cats Ranked")
    a2 = add_youtube_account(db, "UC2", "Fails Ranked")
    a3 = add_youtube_account(db, "UC3", "Not set up")
    tt = db.insert("accounts", platform="tiktok", remote_id="tt1", name="My TikTok", status="ok", created=time.time())
    for aid, theme in ((a1, "Cute cats"), (a2, "Sports fails")):
        c.put(f"/api/autopilot/{aid}", json={"niche": "ranking", "theme": theme, "clips": 4, "clip_seconds": 3,
                                             "review": False, "post_times": ["18:30"]})
    c.put(f"/api/autopilot/{a2}", json={"also_post": [tt]})
    assert c.put(f"/api/autopilot/{a3}", json={"niche": "ranking", "theme": "x"}).status_code == 200
    assert c.put(f"/api/autopilot/{a3}", json={"enabled": True}).status_code == 400  # no posting times yet
    db.execute("DELETE FROM ap_channels WHERE account_id=?", (a3,))
    for aid in (a1, a2):
        assert c.put(f"/api/autopilot/{aid}", json={"enabled": True}).json()["channel"]["enabled"] is True
    autopilot.tick()
    wait_topics_made(db, 1)
    autopilot.tick()  # one video at a time per channel; the next channel's turn may come on a later tick
    wait_topics_made(db, 2)
    made = db.all("SELECT * FROM topics WHERE status='made' ORDER BY account_id")
    assert [m["account_id"] for m in made] == [a1, a2], db.all("SELECT account_id, status, note FROM topics")
    assert not db.scalar("SELECT COUNT(*) FROM topics WHERE account_id=?", (a3,))  # no niche: left alone
    for m, want in zip(made, ([a1], [a2])):  # no TikTok/Instagram cross-posting any more
        clip = db.one("SELECT * FROM clips WHERE id=?", (m["clip_id"],))
        assert clip["status"] == "approved" and sorted(clip["account_ids"]) == sorted(want)
        assert db.scalar("SELECT account_id FROM posts WHERE clip_id=? AND platform='youtube'", (clip["id"],)) == want[0]
        at = db.scalar("SELECT scheduled_at FROM posts WHERE clip_id=? AND platform='youtube'", (clip["id"],))
        assert datetime.fromtimestamp(at).strftime("%H:%M") == "18:30"  # the channel's own posting time
    autopilot.tick()  # daily limit reached on both
    assert not db.scalar("SELECT COUNT(*) FROM topics WHERE status='making'")
    assert "limit" in autopilot.state[a1]["message"] and "limit" in autopilot.state[a2]["message"]
    chans = {ch["id"]: ch for ch in c.get("/api/autopilot").json()["channels"]}
    assert chans[a1]["theme"] == "Cute cats" and chans[a3]["niche"] is None

    # Performance, per channel: verdicts from average view duration and swipe-away rate.
    post = db.one("SELECT * FROM posts WHERE account_id=?", (a1,))
    db.update("posts", post["id"], status="posted", posted_at=time.time(), views=1200, avd=21.0, avd_pct=123.0)
    perf = c.get(f"/api/performance?channel={a1}").json()
    assert len(perf["posts"]) == 1 and perf["posts"][0]["verdict"]["level"] == "good"
    assert perf["posts"][0]["channel_name"] == "Cats Ranked"
    assert c.get(f"/api/performance?channel={a2}").json()["posts"] == []
    c.post(f"/api/posts/{post['id']}/swipe", json={"pct": 45})
    assert c.get("/api/performance").json()["posts"][0]["verdict"]["level"] == "bad"


def test_posting_times_per_channel(app_env):
    c, db = app_env["client"], app_env["db"]
    from app import queue
    a1 = add_youtube_account(db, "UC1")
    assert c.put(f"/api/autopilot/{a1}", json={"post_times": ["25:00"]}).status_code == 400
    assert c.put(f"/api/autopilot/{a1}", json={"post_times": []}).status_code == 400
    o = c.put(f"/api/autopilot/{a1}", json={"post_times": ["21:15", "9:00", "13:30", "9:00"]}).json()
    assert o["config"]["post_times"] == ["09:00", "13:30", "21:15"] and o["config"]["per_day"] == 3
    acct = db.one("SELECT * FROM accounts WHERE id=?", (a1,))
    clip = db.insert("clips", job_id="j", idx=1, title="t", status="approved", created=time.time())
    slots = []
    for _ in range(4):
        t = queue.next_slot(acct)
        slots.append(t)
        db.insert("posts", clip_id=clip, account_id=a1, platform="youtube", status="scheduled", scheduled_at=t)
    hm = [datetime.fromtimestamp(t).strftime("%H:%M") for t in slots]
    assert all(x in ("09:00", "13:30", "21:15") for x in hm) and len(set(slots)) == 4 and slots == sorted(slots)
    assert slots[3] - slots[0] < 86400 + 60  # 3 a day: the 4th goes on the next day
    # Changing the times re-times what's waiting.
    c.put(f"/api/autopilot/{a1}", json={"post_times": ["06:45"]})
    got = sorted(datetime.fromtimestamp(r["scheduled_at"]).strftime("%H:%M") for r in db.all("SELECT * FROM posts"))
    assert got == ["06:45"] * 4


def test_setup_checklist_per_channel_and_brand_kit(app_env):
    c, db = app_env["client"], app_env["db"]
    a1 = add_youtube_account(db, "UC1")
    a2 = add_youtube_account(db, "UC2")
    s = c.get(f"/api/autopilot/{a1}/setup").json()
    assert not s["ready"] and s["left"] == len(s["required"])
    s = c.put(f"/api/autopilot/{a1}/setup", json={"channel": "new", "done": {"warmup1": True}}).json()
    assert s["done"]["warmup1"] and not s["done"].get("warmup2") and s["warmup2_after"]
    assert not c.get(f"/api/autopilot/{a2}/setup").json()["done"].get("warmup1")  # each channel warms up separately
    s = c.put(f"/api/autopilot/{a1}/setup", json={"channel": "aged"}).json()
    assert s["done"]["warmup2"]  # an aged channel skips the warm-up
    c.put(f"/api/autopilot/{a1}", json={"niche": "ranking", "theme": "Cute cats"})
    s = c.put(f"/api/autopilot/{a1}/setup", json={"done": {"eligibility": True, "brand": True, "description": True}}).json()
    assert s["ready"] and s["left"] == 0
    kit = c.get(f"/api/autopilot/{a1}/brand?email=me@example.com").json()
    assert kit["name"] == "Daily Dose of Cute Cats" and "me@example.com" in kit["description"]
    # Built-in topic ideas (no Claude key), for that channel only
    r = c.post(f"/api/autopilot/{a1}/topics/generate").json()
    assert r["added"] >= 5 and all(t["title"].startswith("Ranking") and "\n" in t["title"] for t in r["topics"])
    assert all(t["account_id"] == a1 for t in r["topics"])
    # A channel with no subject covers every subject: a mix, each topic tagged with its subject.
    r2 = c.post(f"/api/autopilot/{a2}/topics/generate").json()
    subs = [t["subject"] for t in r2["topics"]]
    assert r2["added"] >= 5 and all(subs) and len(set(subs)) >= 4
    assert all(t["subject"] == "Cute cats" for t in r["topics"])


def test_every_subject_channel_leans_to_best_subjects(app_env):
    c, db = app_env["client"], app_env["db"]
    from app import autopilot
    a1 = add_youtube_account(db, "UC1")
    c.put(f"/api/autopilot/{a1}", json={"niche": "ranking", "post_times": ["12:00"]})  # no subject: every subject
    assert c.get(f"/api/autopilot/{a1}/setup").json()["done"]["niche"]
    # Pretend some subjects were posted: Cute cats did far better than Street food.
    for subj, views in (("Cute cats", 900000), ("Cute cats", 700000), ("Street food", 2000)):
        clip = db.insert("clips", job_id="j", idx=1, title="t", status="approved", created=time.time())
        db.insert("topics", account_id=a1, subject=subj, title=f"Ranking {subj}", status="made", clip_id=clip,
                  pos=0, created=time.time(), updated=time.time(), started=time.time() - 90000)
        db.insert("posts", clip_id=clip, account_id=a1, platform="youtube", status="posted", views=views, posted_at=time.time())
    stats = autopilot.subject_stats(a1)
    assert stats[0]["subject"] == "Cute cats" and stats[0]["avg_views"] == 800000
    picks = autopilot.pick_subjects(a1, 100)
    assert picks.count("Cute cats") > 50  # mostly the best performer
    assert len(set(picks) - {"Cute cats", "Street food"}) >= 3  # and keeps trying new subjects
    assert c.get(f"/api/autopilot/{a1}").json()["subjects"][0]["subject"] == "Cute cats"



def test_v260_settings_move_to_first_channel(app_env):
    c, db, settings = app_env["client"], app_env["db"], app_env["settings"]
    settings.set_many({"ap_niche": "Cute cats", "ap_enabled": True, "ap_review": False, "ap_per_day": 3,
                       "ap_setup": '{"channel": "aged", "done": {"eligibility": 1}}'})
    db.insert("topics", title="Ranking cutest\ncats", status="queued", pos=0, created=time.time(), updated=time.time())
    assert c.get("/api/autopilot").json()["channels"] == []  # nothing to move onto yet
    a1 = add_youtube_account(db, "UC1")
    ch = c.get("/api/autopilot").json()["channels"][0]
    assert ch["niche"] == "ranking" and ch["theme"] == "Cute cats" and ch["enabled"] and not ch["review"]
    assert ch["per_day"] == 3
    assert c.get(f"/api/autopilot/{a1}/setup").json()["done"]["eligibility"]
    assert db.scalar("SELECT account_id FROM topics") == a1
    add_youtube_account(db, "UC2")
    assert c.get("/api/autopilot").json()["channels"][1]["niche"] is None  # only moved once


def test_two_line_hook_and_framed_render(app_env):
    from app import ranking
    st = ranking.normalize_style({"fit": "framed", "hook_highlight": ["instant regret"]})
    segs = [{"rank": 1, "t0": 0, "t1": 3, "label": "A", "start": 0, "end": 3, "words": [], "captioned": True}]
    ass = ranking.build_ass(st, segs, "Ranking funniest\ninstant regret moments", 3)
    assert "Ranking funniest\\N" in ass and "}instant{" in ass and "}regret{" in ass
    assert ",Gold," in ass  # #1 gets the gold badge
    assert ranking.fill_template("Top {n}\nbest", 5) == "Top 5\nbest"


def test_tiktok_search_first_then_youtube(app_env, monkeypatch):
    import yt_dlp

    from app import autopilot
    pages = {}

    class FakeYDL:
        def __init__(self, opts):
            self.opts = opts

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def extract_info(self, url, download=False):
            pages.setdefault(url, self.opts.get("playlistend"))
            if url.endswith("/tag/cats"):
                raise RuntimeError("blocked")  # one tag failing doesn't stop the others
            return {"entries": [
                {"id": "111", "url": "https://www.tiktok.com/@kitty/video/111", "title": "cat jumps", "view_count": 5_000_000,
                 "duration": 12, "uploader": "kitty"},
                {"id": "222", "title": "too long", "duration": 900, "uploader": "x"},
                {"id": "333", "url": "https://www.tiktok.com/@paws/video/333", "title": "cat sneeze", "view_count": 9_000_000,
                 "duration": 8, "uploader": "paws"}]}

    monkeypatch.setattr(yt_dlp, "YoutubeDL", FakeYDL)
    found = autopilot.search_tiktok("funniest cute cats #shorts")
    assert "https://www.tiktok.com/tag/cutecats" in pages and "https://www.tiktok.com/tag/cats" in pages
    assert [f["id"] for f in found] == ["tiktok:333", "tiktok:111"]  # most viewed first, too-long dropped, no dupes
    assert found[0]["creator"] == "@paws" and found[0]["url"].startswith("https://www.tiktok.com/@paws")

    yt = [{"id": "youtube:a", "url": "https://youtube.com/shorts/a", "title": "", "views": 1, "duration": 10, "creator": "A"}]
    monkeypatch.setattr(autopilot, "search", lambda q, limit=30: yt)
    mixed = autopilot.find_clips("cute cats", "tiktok", want=5)
    assert [m["id"] for m in mixed] == ["tiktok:333", "tiktok:111", "youtube:a"]  # TikTok first, YouTube tops up
    assert [m["id"] for m in autopilot.find_clips("cute cats", "youtube")] == ["youtube:a"]
    monkeypatch.setattr(autopilot, "search_tiktok", lambda q, limit=30: [])
    assert [m["id"] for m in autopilot.find_clips("cute cats", "tiktok")] == ["youtube:a"]  # TikTok blocked: still works

    # Per channel setting, TikTok by default.
    c, db = app_env["client"], app_env["db"]
    aid = db.insert("accounts", platform="youtube", remote_id="UC1", name="Cats", status="ok", created=time.time())
    assert c.get(f"/api/autopilot/{aid}").json()["config"]["clip_source"] == "tiktok"
    assert c.put(f"/api/autopilot/{aid}", json={"clip_source": "youtube"}).json()["config"]["clip_source"] == "youtube"
    assert c.put(f"/api/autopilot/{aid}", json={"clip_source": "vimeo"}).status_code == 422
