"""Top-N ranking videos: studio renders, automatic rankings and channel ranking mode."""
import subprocess

from tests.test_api import app_env, wait_done  # noqa: F401


def clip_job(c, **extra):
    r = c.post("/api/jobs", json={"url": "https://youtu.be/abc123", "clips": 3, "min_seconds": 8, "max_seconds": 14, **extra})
    assert r.status_code == 200, r.text
    j = wait_done(c, r.json()["id"])
    assert j["status"] == "done", j.get("error")
    return j


def duration(path):
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
                         capture_output=True, text=True, check=True).stdout
    return float(out)


def test_studio_ranking_renders_and_goes_to_review(app_env):
    c, jobs = app_env["client"], app_env["jobs"]
    src = clip_job(c, plain=True)
    lib = c.get("/api/rankings/library").json()
    vid = next(v for v in lib["videos"] if v["job_id"] == src["id"])
    assert vid["plain"] and vid["clips"][0]["words"] and vid["clips"][0]["captioned"] is False
    assert "Anton" in lib["fonts"]
    segs = [{"job_id": src["id"], "idx": cl["idx"], "label": f"Moment {i}", "start": 0.5, "end": 4.5}
            for i, cl in enumerate(vid["clips"])]
    r = c.post("/api/rankings", json={"segments": segs, "hook": "Top {n} wildest moments",
                                      "style": {"font": "Anton", "fit": "fit", "bg": "#101820", "hook_highlight": ["{n}"]}})
    assert r.status_code == 200, r.text
    rj = wait_done(c, r.json()["id"], timeout=180)
    assert rj["status"] == "done", rj.get("error")
    assert rj["title"] == f"Top {len(segs)} wildest moments"
    out = jobs.job_dir(rj["id"]) / "clip01.mp4"
    assert abs(duration(out) - 4.0 * len(segs)) < 0.6
    assert (jobs.job_dir(rj["id"]) / "clip01.jpg").is_file()
    assert not (jobs.job_dir(rj["id"]) / "fonts").exists()
    queue = c.get("/api/clips?status=pending").json()["items"]
    assert any(q["job_id"] == rj["id"] and q["title"] == rj["title"] for q in queue)
    # the ranking itself isn't offered as an ingredient
    assert all(v["job_id"] != rj["id"] for v in c.get("/api/rankings/library").json()["videos"])


def test_ranking_validation_and_style(app_env):
    c = app_env["client"]
    assert c.post("/api/rankings", json={"segments": [{"job_id": "0123456789ab", "idx": 1}]}).status_code == 400
    st = c.put("/api/rankings/style", json={"style": {"font": "Nope", "hook_size": 9999, "bg": "red", "label_on": False}}).json()["style"]
    assert st["font"] == "Archivo Black" and st["hook_size"] == 160 and st["bg"] == "#000000" and st["label_on"] is False
    assert c.get("/api/rankings/style").json()["style"]["label_on"] is False


def test_automatic_ranking_from_link(app_env):
    c, jobs = app_env["client"], app_env["jobs"]
    r = c.post("/api/rankings/auto", json={"url": "Look https://youtu.be/abc123", "count": 3, "min_seconds": 8,
                                           "max_seconds": 14, "hook": "Top {n} moments"})
    assert r.status_code == 200, r.text
    ing = wait_done(c, r.json()["id"])
    assert ing["status"] == "done"
    # the raw clips don't go to Review; the ranking job does
    import time
    for _ in range(300):
        rk = [j for j in jobs.list_jobs() if (j.get("options") or {}).get("kind") == "ranking"]
        if rk and rk[0]["status"] in ("done", "error"):
            break
        time.sleep(0.5)
    assert rk and rk[0]["status"] == "done", rk and rk[0].get("error")
    items = c.get("/api/clips?status=pending").json()["items"]
    assert [i["job_id"] for i in items] == [rk[0]["id"]]
    segs = rk[0]["options"]["spec"]["segments"]
    assert [s["rank"] for s in segs] == list(range(len(segs), 0, -1))  # countdown order


def test_build_ass_layers():
    from pathlib import Path

    from app import ranking
    st = ranking.normalize_style({"hook_highlight": ["5"]})
    segs = [{"path": Path("x"), "start": 0, "end": 3, "rank": 2, "label": "First {x}", "words": [[0.1, 0.5, "hello"]],
             "captioned": False, "credit": None, "t0": 0, "t1": 3},
            {"path": Path("y"), "start": 1, "end": 4, "rank": 1, "label": "Second", "words": [], "captioned": True,
             "credit": None, "t0": 3, "t1": 6}]
    ass = ranking.build_ass(st, segs, "Top 5 picks", 6)
    assert "Hook,,0,0,0,," in ass and "{\\c&H001FD2FF&}5{" in ass  # highlighted word in BGR
    assert ass.count("Badge,,") == 1 and ass.count("Gold,,") == 1 and " #2 " in ass and "First (x)" in ass  # #1 is gold
    assert "HELLO" in ass  # captions for the clip without burned-in text
    assert ass.count("List,,") >= 4


def test_every_clip_is_credited():
    from pathlib import Path

    from app import ranking
    segs = [{"path": Path("x"), "start": 0, "end": 3, "rank": 2, "label": "Cat vs water", "words": [], "captioned": True,
             "credit": "@catlover", "credit_url": "https://www.tiktok.com/@catlover/video/1", "t0": 0, "t1": 3},
            {"path": Path("y"), "start": 0, "end": 3, "rank": 1, "label": "Pizza thief", "words": [], "captioned": True,
             "credit": "Funny Pets", "credit_url": "https://youtube.com/shorts/abc", "t0": 3, "t1": 6}]
    ass = ranking.build_ass(ranking.normalize_style({}), segs, "Ranking cats", 6)
    # On screen, at the top of the clip (not under YouTube's buttons), for every clip, even with burned-in text.
    assert "Credit: @catlover · TikTok" in ass and "Credit: Funny Pets · YouTube" in ass
    assert ass.count("Credit,,") == 2 and "\\an8\\pos(540,378)" in ass
    assert "Credit," not in ranking.build_ass(ranking.normalize_style({"credit_on": False}), segs, "x", 6).split("[Events]")[1]
    block = ranking.credits_block(segs)
    assert block.index("#1 Pizza thief: Funny Pets on YouTube\nhttps://youtube.com/shorts/abc") < block.index("#2 Cat vs water")
    assert "https://www.tiktok.com/@catlover/video/1" in block
    assert ranking.source_name("https://vm.tiktok.com/x") == "TikTok" and ranking.source_name("https://www.instagram.com/reel/1") == "Instagram"
