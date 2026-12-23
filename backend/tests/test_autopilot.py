"""Ranking-channel autopilot: topics, gathering clips, rendering, review toggle, setup checklist."""
import shutil
import time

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
    monkeypatch.setattr(autopilot, "_download", fake_download)
    return autopilot, searched


def add_youtube_account(db):
    return db.insert("accounts", platform="youtube", remote_id="UC123", name="My Ranking Channel", status="ok",
                     access_token="x", expires_at=time.time() + 3600, created=time.time())


def wait_topic(c, tid, timeout=240):
    end = time.time() + timeout
    while time.time() < end:
        o = c.get("/api/autopilot").json()
        t = next((t for t in o["recent"] + o["queued"] if t["id"] == tid), None)
        if t and t["status"] in ("made", "failed"):
            time.sleep(0.4)
            return t
        time.sleep(0.5)
    raise AssertionError("timed out")


def test_autopilot_makes_ranking_for_review(app_env, wide_video, monkeypatch):
    c, db, jobs = app_env["client"], app_env["db"], app_env["jobs"]
    _, searched = setup_fakes(app_env, wide_video, monkeypatch)
    # Can't switch on before there's a channel and a niche.
    assert c.put("/api/autopilot", json={"enabled": True}).status_code == 400
    aid = add_youtube_account(db)
    assert c.put("/api/autopilot", json={"enabled": True}).status_code == 400  # no niche yet
    o = c.put("/api/autopilot", json={"niche": "Cute cats", "clips": 4, "clip_seconds": 4, "review": True}).json()
    assert o["config"]["niche"] == "Cute cats" and o["config"]["review"] is True and o["accounts"] == [aid]

    t = c.post("/api/autopilot/topics", json={"title": "Ranking cutest cats in history",
                                              "highlight": ["cutest cats"]}).json()
    assert t["title"] == "Ranking cutest\ncats in history" and t["highlight"] == ["cutest cats"]
    assert c.post("/api/autopilot/topics", json={"title": "Ranking cutest cats in history"}).status_code == 400

    r = c.post(f"/api/autopilot/topics/{t['id']}/make")
    assert r.status_code == 200, r.text
    gather = wait_done(c, r.json()["id"], timeout=240)
    assert gather["status"] == "done", gather.get("error")
    assert searched and len(gather["clips"]) == 4  # v3 failed to download and was skipped
    assert all(cl["duration"] > 0 and cl.get("credit") for cl in gather["clips"])
    assert c.get(gather["clips"][0]["video"]).status_code == 200 and c.get(gather["clips"][0]["thumb"]).status_code == 200

    done = wait_topic(c, t["id"])
    assert done["status"] == "made", done.get("note")
    clip = db.one("SELECT * FROM clips WHERE id=?", (done["clip_id"],))
    assert clip["status"] == "pending" and clip["title"] == "Ranking cutest cats in history"
    assert "#ranking" in clip["caption"]
    rj = jobs.get(clip["job_id"])
    spec = rj["options"]["spec"]
    # Countdown: opens with the 2nd most viewed clip, ends on the most viewed as #1.
    ranks = [s["rank"] for s in spec["segments"]]
    assert ranks == [4, 3, 2, 1]
    order = [s["idx"] for s in spec["segments"]]
    views = {cl["index"]: cl["score"] for cl in gather["clips"]}
    assert views[order[-1]] == max(views.values()) and views[order[0]] == sorted(views.values())[-2]
    assert spec["style"]["hook_highlight"] == ["cutest cats"] and spec["style"]["fit"] == "framed"
    assert (jobs.job_dir(rj["id"]) / "clip01.mp4").is_file()
    assert not db.all("SELECT * FROM posts")  # review is on: nothing posted yet
    assert c.get("/api/autopilot").json()["to_review"] == 1

    # Review card can open it in the studio...
    item = next(i for i in c.get("/api/clips?status=pending").json()["items"] if i["id"] == clip["id"])
    assert item["editable"] is True
    sp = c.get(f"/api/rankings/{rj['id']}/spec").json()
    assert sp["clip_id"] == clip["id"] and len(sp["spec"]["segments"]) == 4
    # ...and a re-render replaces the old video in Review.
    segs = [{k: s[k] for k in ("job_id", "idx", "label", "rank", "start", "end")} for s in sp["spec"]["segments"]][:3]
    for i, s in enumerate(segs):
        s["rank"] = 3 - i
    r = c.post("/api/rankings", json={"segments": segs, "hook": "Ranking cutest\ncats ever", "style": sp["spec"]["style"],
                                      "replaces_clip": clip["id"]})
    assert r.status_code == 200, r.text
    assert wait_done(c, r.json()["id"], timeout=240)["status"] == "done"
    assert db.scalar("SELECT status FROM clips WHERE id=?", (clip["id"],)) == "rejected"
    new = db.one("SELECT * FROM clips WHERE job_id=?", (r.json()["id"],))
    assert new["status"] == "pending" and new["title"] == "Ranking cutest cats ever"
    assert db.scalar("SELECT clip_id FROM topics WHERE id=?", (t["id"],)) == new["id"]


def test_autopilot_tick_posts_without_review(app_env, wide_video, monkeypatch):
    c, db = app_env["client"], app_env["db"]
    autopilot, _ = setup_fakes(app_env, wide_video, monkeypatch)
    aid = add_youtube_account(db)
    c.put("/api/autopilot", json={"niche": "Sports fails", "clips": 4, "clip_seconds": 3, "review": False, "per_day": 1})
    o = c.put("/api/autopilot", json={"enabled": True}).json()
    assert o["config"]["enabled"] is True
    autopilot.tick()  # (also started in the background when switched on; only one topic runs at a time)
    end = time.time() + 240
    while time.time() < end and not db.scalar("SELECT COUNT(*) FROM topics WHERE status='made'"):
        time.sleep(0.5)
    time.sleep(0.5)
    made = db.all("SELECT * FROM topics WHERE status='made'")
    assert len(made) == 1, db.all("SELECT status, note FROM topics")
    assert db.scalar("SELECT COUNT(*) FROM topics WHERE status='queued'") >= 1  # topics were written for the niche
    clip = db.one("SELECT * FROM clips WHERE id=?", (made[0]["clip_id"],))
    assert clip["status"] == "approved"
    post = db.one("SELECT * FROM posts WHERE clip_id=?", (clip["id"],))
    assert post and post["account_id"] == aid and post["status"] == "scheduled"
    # Daily limit reached: the next tick doesn't start another one.
    autopilot.tick()
    assert not db.scalar("SELECT COUNT(*) FROM topics WHERE status='making'")
    assert "limit" in autopilot.state["message"]

    # Performance: verdicts from average view duration and swipe-away rate.
    db.update("posts", post["id"], status="posted", posted_at=time.time(), views=1200, avd=21.0, avd_pct=123.0)
    perf = c.get("/api/autopilot/performance").json()
    assert perf["posts"][0]["verdict"]["level"] == "good" and perf["summary"]["avg_avd_pct"] == 123.0
    c.post(f"/api/posts/{post['id']}/swipe", json={"pct": 45})
    assert c.get("/api/autopilot/performance").json()["posts"][0]["verdict"]["level"] == "bad"


def test_setup_checklist_and_brand_kit(app_env):
    c, db = app_env["client"], app_env["db"]
    s = c.get("/api/autopilot/setup").json()
    assert not s["ready"] and s["left"] == len(s["required"])
    s = c.put("/api/autopilot/setup", json={"channel": "new", "done": {"warmup1": True}}).json()
    assert s["done"]["warmup1"] and not s["done"].get("warmup2") and s["warmup2_after"]
    s = c.put("/api/autopilot/setup", json={"channel": "aged"}).json()
    assert s["done"]["warmup2"]  # an aged channel skips the warm-up
    c.put("/api/autopilot", json={"niche": "Cute cats"})
    add_youtube_account(db)
    s = c.put("/api/autopilot/setup", json={"done": {"eligibility": True, "brand": True, "description": True}}).json()
    assert s["ready"] and s["left"] == 0
    kit = c.get("/api/autopilot/brand?email=me@example.com").json()
    assert kit["name"] == "Daily Dose of Cute Cats" and "me@example.com" in kit["description"]
    assert "Copyright" in kit["description"]
    # Built-in topic ideas (no Claude key)
    r = c.post("/api/autopilot/topics/generate").json()
    assert r["added"] >= 5 and all(t["title"].startswith("Ranking") and "\n" in t["title"] for t in r["topics"])


def test_two_line_hook_and_framed_render(app_env):
    from app import ranking
    st = ranking.normalize_style({"fit": "framed", "hook_highlight": ["instant regret"]})
    segs = [{"rank": 1, "t0": 0, "t1": 3, "label": "A", "start": 0, "end": 3, "words": [], "captioned": True}]
    ass = ranking.build_ass(st, segs, "Ranking funniest\ninstant regret moments", 3)
    assert "Ranking funniest\\N" in ass and "}instant{" in ass and "}regret{" in ass
    assert ",Gold," in ass  # #1 gets the gold badge
    assert ranking.fill_template("Top {n}\nbest", 5) == "Top 5\nbest"
