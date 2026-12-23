"""HTTP API + serves the app (used by the Windows window and the iPhone home-screen app)."""
import html
import json
import os
import re
import secrets
import sys
import threading
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal

from fastapi import Body, Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, model_validator

from . import ai, config, db, jobs, monetization, notify, queue, scheduler, settings, sources, stats, storage, updater
from .captions import STYLES as CAPTION_STYLES
from .platforms import PLATFORMS
from .platforms import get as platform
from .platforms.base import PlatformError

from .version import APP_NAME, VERSION  # noqa: E402
URL_RE = re.compile(r"https?://\S+")


@asynccontextmanager
async def lifespan(_app):
    db.init()
    jobs.load_all()
    if os.environ.get("CLIPPER_JUST_UPDATED"):
        db.log(f"ZofaxClipping updated to {VERSION}.", kind="general")
    if os.environ.get("CLIPPER_DESKTOP"):
        # Lets a newer copy of the Windows app ask this one to close (see /api/shutdown).
        (config.DATA_DIR / "instance.key").write_text(secrets.token_urlsafe(32))
    if not os.environ.get("CLIPPER_NO_SCHEDULER"):
        scheduler.start()
    yield
    scheduler.stop()


app = FastAPI(title=APP_NAME, version=VERSION, lifespan=lifespan)


VERIFY_RE = re.compile(r"^(tiktok[A-Za-z0-9_-]{4,80}\.txt|google[a-z0-9]{8,40}\.html)$")


def verify_dir() -> Path:
    return config.DATA_DIR / "verify"


@app.middleware("http")
async def site_verification_files(request: Request, call_next):
    """Serve site-verification files (TikTok "URL properties", Google) at the top of your public address."""
    name = request.url.path.lstrip("/")
    if request.method == "GET" and VERIFY_RE.match(name):
        f = verify_dir() / name
        if f.is_file():
            return FileResponse(f, media_type="text/plain" if name.endswith(".txt") else "text/html")
    return await call_next(request)


@app.middleware("http")
async def no_stale_pages(request: Request, call_next):
    """Make browsers (and the Windows app's window) check for a newer copy of the app's pages every
    time, so an update shows up straight away instead of an old cached version."""
    response = await call_next(request)
    path = request.url.path
    if request.method == "GET" and not path.startswith(("/files/", "/api/")):
        response.headers["Cache-Control"] = "no-cache"
    return response


_failed_logins: dict[str, float] = {}


def check_token(request: Request, x_access_token: str | None = Header(default=None), token: str | None = Query(default=None)):
    need = settings.get("access_token")
    given = x_access_token or token or ""
    if need and not secrets.compare_digest(given.encode(), need.encode()):
        if given:  # a wrong password (not just a device that hasn't signed in yet); log at most once a minute per address
            ip = request.client.host if request.client else "?"
            if time.time() - _failed_logins.get(ip, 0) > 60:
                _failed_logins[ip] = time.time()
                db.log(f"Someone tried a wrong password (from {ip}).", level="warn", kind="security",
                       actor="you", detail={"ip": ip, "agent": request.headers.get("user-agent", "")[:200]})
        raise HTTPException(401, "Wrong or missing password")


auth = [Depends(check_token)]


@app.exception_handler(ValueError)
async def value_error(_: Request, exc: ValueError):
    return JSONResponse({"detail": str(exc)}, status_code=400)


@app.exception_handler(PlatformError)
async def platform_error(_: Request, exc: PlatformError):
    return JSONResponse({"detail": str(exc)}, status_code=502)


def file_url(job_id: str | None, name: str | None) -> str | None:
    return f"/files/{job_id}/{name}" if job_id and name else None


# ---------------------------------------------------------------- basics

@app.get("/api/health")
def health():
    return {"ok": True, "app": APP_NAME, "auth": bool(settings.get("access_token")), "version": VERSION,
            "desktop": bool(os.environ.get("CLIPPER_DESKTOP")),
            "setup_done": bool(db.scalar("SELECT value FROM settings WHERE key='setup_done'"))}


@app.get("/api/checkup", dependencies=auth)
def checkup(search: bool = True):
    """“Check everything”: is the Autopilot able to run, find clips and post? Says what to fix."""
    from . import health as checks
    return checks.run(search=search)


def _device(request: Request) -> str:
    ua = request.headers.get("user-agent", "")
    for name in ("iPhone", "iPad", "Android", "Windows", "Macintosh", "Linux"):
        if name in ua:
            return {"Macintosh": "Mac"}.get(name, name)
    return "a device"


@app.post("/api/shutdown")
def shutdown(request: Request, x_instance_key: str | None = Header(default=None)):
    """Used only by a newer copy of the Windows app, which reads the key from this PC's data folder."""
    key_file = config.DATA_DIR / "instance.key"
    if not os.environ.get("CLIPPER_DESKTOP") or not key_file.exists() or not x_instance_key or \
            not secrets.compare_digest(x_instance_key.encode(), key_file.read_text().strip().encode()):
        raise HTTPException(403, "Not allowed")
    db.log("Closed so a newer version of ZofaxClipping could start.", kind="general")
    threading.Timer(0.5, lambda: os._exit(0)).start()
    return {"ok": True}


@app.get("/api/auth", dependencies=auth)
def check_auth(request: Request):
    db.log(f"Signed in on {_device(request)}.", kind="security", actor="you",
           detail={"ip": request.client.host if request.client else None, "agent": request.headers.get("user-agent", "")[:200]})
    return {"ok": True}


@app.get("/api/overview", dependencies=auth)
def overview():
    o = stats.overview()
    o["automation_enabled"] = settings.get("automation_enabled")
    o["scheduler"] = scheduler.status
    o["activity"] = db.all("SELECT * FROM activity ORDER BY id DESC LIMIT 8")
    o["upcoming"] = _posts("p.status IN ('scheduled','posting','processing')", (), "p.scheduled_at ASC", 5)
    o["working"] = sorted((public_job(j) for j in jobs.list_jobs() if j["status"] not in ("done", "error")),
                          key=lambda j: (j["status"] in ("queued", "paused"), j["created"]))
    o["clipping_paused"] = jobs.all_paused()
    o["failed"] = [public_job(j) for j in jobs.list_jobs() if j["status"] == "error"
                   and j["created"] > time.time() - 3 * 86400][:5]
    o["unread_notifications"] = db.scalar("SELECT COUNT(*) FROM notifications WHERE read=0")
    from . import autopilot
    chans = autopilot.channels()
    o["autopilot_on"] = any(c["enabled"] for c in chans)
    o["setup_left"] = sum(c["setup_left"] for c in chans if c["niche"])
    o["channels_need_niche"] = sum(1 for c in chans if not c["niche"])
    return o


# ---------------------------------------------------------------- manual clipping jobs

class JobRequest(BaseModel):
    url: str
    clips: int = Field(5, ge=1, le=15)
    min_seconds: float = Field(20, ge=5, le=170)
    max_seconds: float = Field(60, ge=10, le=180)
    captions: bool = True
    account_ids: list[int] = []
    auto_post: bool = False
    plain: bool = False  # raw clips for a ranking video: no captions, title or credit burned in

    @model_validator(mode="after")
    def _check(self):
        m = URL_RE.search(self.url.strip())
        if not m:
            raise ValueError("That doesn't look like a link")
        self.url = m.group(0).rstrip(").,]")
        if self.max_seconds < self.min_seconds + 5:
            self.max_seconds = self.min_seconds + 5
        return self


def public_job(job: dict) -> dict:
    base = f"/files/{job['id']}/"
    out = dict(job)
    out["clips"] = [{**{k: v for k, v in c.items() if k != "words"}, "video": base + c["video"], "thumb": base + c["thumb"]}
                    for c in job.get("clips", [])]
    out["options"] = {k: v for k, v in (job.get("options") or {}).items() if k != "spec"}
    if (job.get("options") or {}).get("kind") == "ranking":
        out["options"]["segments"] = len(((job.get("options") or {}).get("spec") or {}).get("segments") or [])
    src = (job.get("options") or {}).get("source_id")
    if src:
        out["source_name"] = db.scalar("SELECT name FROM sources WHERE id=?", (src,))
    now = time.time()
    out["now"] = now
    if job["status"] == "queued":
        out["queue_position"] = jobs.queue_position(job["id"])
    # Time left: based on how fast progress has moved since this run started (pauses don't count).
    rs, p0, p = job.get("run_started"), job.get("run_progress") or 0.0, job.get("progress") or 0.0
    if rs and job["status"] in ("download", "transcribe", "find", "render") and p - p0 > 0.02 and now - rs > 5:
        out["eta_seconds"] = round((now - rs) / (p - p0) * (1 - p))
    return out


@app.post("/api/jobs", dependencies=auth)
def create_job(req: JobRequest):
    job = jobs.create(req.url, req.model_dump(exclude={"url"}))
    db.log(f"Started clipping a video: {req.url} ({req.clips} clips, {req.min_seconds:.0f}–{req.max_seconds:.0f}s).",
           kind="job", actor="you", ref=f"job:{job['id']}", detail={"url": req.url})
    return public_job(job)


VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v", ".flv", ".wmv"}


@app.post("/api/jobs/upload", dependencies=auth)
async def upload_job(request: Request, filename: str, clips: int = Query(5, ge=1, le=15),
                     min_seconds: float = Query(20, ge=5, le=170), max_seconds: float = Query(60, ge=10, le=180),
                     captions: bool = True, auto_post: bool = False, account_ids: str = "", plain: bool = False):
    """Clip a video file sent from this PC or phone (the request body is the raw file)."""
    name = Path(filename.replace("\\", "/")).name
    ext = Path(name).suffix.lower()
    if ext not in VIDEO_EXTS:
        raise ValueError(f"That doesn't look like a video file ({', '.join(sorted(VIDEO_EXTS))}).")
    up_dir = config.DATA_DIR / "uploads"
    up_dir.mkdir(parents=True, exist_ok=True)
    dest = up_dir / f"{secrets.token_hex(8)}{ext}"
    size = 0
    with open(dest, "wb") as f:
        async for chunk in request.stream():
            f.write(chunk)
            size += len(chunk)
    if size < 1000:
        dest.unlink(missing_ok=True)
        raise ValueError("The uploaded file was empty.")
    ids = [int(x) for x in account_ids.split(",") if x.strip().isdigit()]
    title = Path(name).stem
    job = jobs.create(f"upload:{name}", {
        "clips": clips, "min_seconds": min_seconds, "max_seconds": max(max_seconds, min_seconds + 5),
        "captions": captions, "account_ids": ids, "auto_post": bool(auto_post and ids),
        "local_file": str(dest), "title": title, "plain": plain})
    jobs.update(job["id"], title=title)
    db.log(f"Uploaded “{name}” ({size / 1e6:.0f} MB) and started clipping it ({clips} clips, "
           f"{min_seconds:.0f}–{max_seconds:.0f}s).", kind="job", actor="you", ref=f"job:{job['id']}")
    return public_job(jobs.get(job["id"]))


@app.get("/api/jobs", dependencies=auth)
def list_jobs(limit: int = 30):
    return [public_job(j) for j in jobs.list_jobs(limit)]


@app.get("/api/jobs/{job_id}", dependencies=auth)
def get_job(job_id: str):
    job = jobs.get(job_id)
    if not job:
        raise HTTPException(404, "Not found")
    return public_job(job)


@app.post("/api/jobs/{job_id}/pause", dependencies=auth)
def pause_job(job_id: str):
    job = jobs.get(job_id)
    if not job or not jobs.pause(job_id):
        raise HTTPException(404, "That video isn't being clipped")
    db.log(f"Paused clipping “{job.get('title') or job.get('url')}”.", kind="job", actor="you", ref=f"job:{job_id}")
    return public_job(jobs.get(job_id))


@app.post("/api/jobs/{job_id}/resume", dependencies=auth)
def resume_job(job_id: str):
    job = jobs.get(job_id)
    if not job or not jobs.resume(job_id):
        raise HTTPException(404, "That video isn't being clipped")
    db.log(f"Resumed clipping “{job.get('title') or job.get('url')}”.", kind="job", actor="you", ref=f"job:{job_id}")
    return public_job(jobs.get(job_id))


# ---------------------------------------------------------------- ranking studio

class RankSegment(BaseModel):
    job_id: str = Field(..., pattern=r"^[a-f0-9]{12}$")
    idx: int = Field(..., ge=1, le=99)
    label: str | None = Field(None, max_length=120)
    start: float | None = Field(None, ge=0)
    end: float | None = Field(None, ge=0)
    rank: int | None = Field(None, ge=1, le=99)


class RankingIn(BaseModel):
    segments: list[RankSegment] = Field(..., min_length=1, max_length=15)
    hook: str | None = Field(None, max_length=160)
    style: dict = {}
    account_ids: list[int] = []
    auto_post: bool = False
    replaces_clip: int | None = None  # re-rendering a video from Review ("Edit in studio")


class AutoRankingIn(BaseModel):
    url: str
    count: int = Field(5, ge=2, le=15)
    hook: str | None = Field(None, max_length=160)
    min_seconds: float = Field(15, ge=5, le=170)
    max_seconds: float = Field(40, ge=10, le=180)
    account_ids: list[int] = []
    auto_post: bool = False


@app.get("/api/rankings/library", dependencies=auth)
def ranking_library():
    from . import ranking
    return {"videos": ranking.library(), "fonts": list(ranking.FONTS), "caption_styles": {k: v["label"] for k, v in CAPTION_STYLES.items()}}


@app.get("/api/rankings/style", dependencies=auth)
def ranking_style():
    from . import ranking
    return {"style": ranking.saved_style(), "defaults": ranking.DEFAULT_STYLE}


@app.put("/api/rankings/style", dependencies=auth)
def save_ranking_style(style: dict = Body(..., embed=True)):
    from . import ranking
    st = ranking.save_style(style)
    db.log("Saved the default look for ranking videos.", kind="settings", actor="you")
    return {"style": st}


@app.post("/api/rankings", dependencies=auth)
def create_ranking(body: RankingIn):
    from . import ranking
    extra, accts, auto = {}, body.account_ids, body.auto_post
    if body.replaces_clip:
        old = db.one("SELECT * FROM clips WHERE id=?", (body.replaces_clip,))
        if not old:
            raise HTTPException(404, "The video you were editing is gone")
        old_job = jobs.get(old["job_id"]) or {}
        oo = old_job.get("options") or {}
        extra = {"replaces_clip": old["id"], "topic_id": oo.get("topic_id"), "hashtags": oo.get("hashtags"),
                 "autopilot": oo.get("autopilot")}
        accts, auto = old.get("account_ids") or oo.get("account_ids") or [], False  # edited videos go back to Review
    try:
        job = ranking.create({"segments": [s.model_dump() for s in body.segments], "hook": body.hook, "style": body.style},
                             account_ids=accts, auto_post=auto, extra=extra)
    except ranking.RankingError as e:
        raise ValueError(str(e)) from e
    db.log(f"Started rendering the ranking video “{job.get('title')}” ({len(body.segments)} clips).", kind="job",
           actor="you", ref=f"job:{job['id']}")
    return public_job(job)


@app.get("/api/rankings/{job_id}/spec", dependencies=auth)
def ranking_spec(job_id: str):
    """What a rendered ranking was made from, so it can be opened and changed in the studio."""
    job = jobs.get(job_id)
    spec = ((job or {}).get("options") or {}).get("spec")
    if not job or not spec:
        raise HTTPException(404, "This video can't be opened in the studio")
    from . import ranking
    clip_id = db.scalar("SELECT id FROM clips WHERE job_id=? ORDER BY id DESC LIMIT 1", (job_id,))
    clips = [ranking.clip_entry(sg["job_id"], int(sg["idx"])) for sg in spec.get("segments") or []]
    return {"spec": spec, "clip_id": clip_id, "title": job.get("title"), "clips": clips,
            "clip_status": db.scalar("SELECT status FROM clips WHERE id=?", (clip_id,)) if clip_id else None}


@app.post("/api/rankings/auto", dependencies=auth)
def auto_ranking(body: AutoRankingIn):
    from . import ranking
    m = URL_RE.search(body.url.strip())
    if not m:
        raise ValueError("Paste a video link (it should start with https://).")
    url = m.group(0)
    opts = ranking.ingredient_options(body.count + 2, body.min_seconds, max(body.max_seconds, body.min_seconds + 5), {
        "count": body.count, "hook": body.hook, "account_ids": body.account_ids,
        "auto_post": bool(body.auto_post and body.account_ids)})
    job = jobs.create(url, opts)
    db.log(f"Started an automatic Top {body.count} ranking from {url}.", kind="job", actor="you", ref=f"job:{job['id']}")
    return public_job(job)


@app.post("/api/jobs/{job_id}/retry", dependencies=auth)
def retry_job(job_id: str):
    job = jobs.get(job_id)
    if not job or not jobs.retry(job_id):
        raise HTTPException(404, "Only failed videos can be retried")
    vid = (job.get("options") or {}).get("video_id")
    if vid:
        db.update("videos", vid, status="processing", note=None, updated=time.time())
    tid = (job.get("options") or {}).get("topic_id")
    if tid:
        db.update("topics", tid, status="making", note=None, updated=time.time())
    db.log(f"Retrying “{job.get('title') or job.get('url')}”.", kind="job", actor="you", ref=f"job:{job_id}")
    return public_job(jobs.get(job_id))


@app.post("/api/clipping/pause", dependencies=auth)
def pause_all_clipping(paused: bool = Body(..., embed=True)):
    jobs.set_all_paused(paused)
    db.log("Paused all clipping. Videos continue from where they stopped when you resume." if paused else
           "Resumed clipping.", kind="job", actor="you")
    return {"paused": paused}


@app.delete("/api/jobs/{job_id}", dependencies=auth)
def delete_job(job_id: str):
    job = jobs.get(job_id) or {}
    queue.delete_job_clips(job_id)
    if not jobs.delete(job_id):
        raise HTTPException(404, "Not found")
    db.log(f"Deleted the clips from “{job.get('title') or job.get('url')}”.", kind="job", actor="you", ref=f"job:{job_id}")
    return {"ok": True}


# ---------------------------------------------------------------- ranking-channel autopilot

class AutopilotIn(BaseModel):
    niche: str | None = None
    theme: str | None = Field(None, max_length=80)
    enabled: bool | None = None
    review: bool | None = None
    per_day: int | None = Field(None, ge=1, le=10)
    post_times: list[str] | None = Field(None, max_length=10)
    clips: int | None = Field(None, ge=4, le=6)
    clip_source: Literal["tiktok", "youtube"] | None = None
    early_upload: bool | None = None
    clip_seconds: float | None = Field(None, ge=3, le=20)
    also_post: list[int] | None = None
    hashtags: str | None = Field(None, max_length=300)


class TopicIn(BaseModel):
    title: str = Field(..., min_length=3, max_length=90)
    highlight: list[str] | None = None
    links: list[str] | None = None
    query: str | None = Field(None, max_length=120)


class TopicPatch(BaseModel):
    title: str | None = Field(None, min_length=3, max_length=90)
    highlight: list[str] | None = None
    links: list[str] | None = None
    query: str | None = Field(None, max_length=120)


def _ap():
    from . import autopilot
    return autopilot


def _channel_or_404(aid: int) -> None:
    try:
        _ap()._account(aid)
    except _ap().NotAChannel as e:
        raise HTTPException(404, str(e)) from e


def _channel_view(aid: int) -> dict:
    _channel_or_404(aid)
    o = _ap().overview(aid)
    o["making"] = [public_job(j) for j in o["making"]]
    o["failed"] = [public_job(j) for j in jobs.list_jobs() if j["status"] == "error"
                   and (j.get("options") or {}).get("topic_id")
                   and db.scalar("SELECT account_id FROM topics WHERE id=?", (j["options"]["topic_id"],)) == aid
                   and j["created"] > time.time() - 3 * 86400][:5]
    o["clipping_paused"] = jobs.all_paused()
    o["upcoming"] = _posts("p.status IN ('scheduled','posting','processing') AND p.account_id=?", (aid,), "p.scheduled_at ASC", 5)
    return o


@app.get("/api/autopilot", dependencies=auth)
def autopilot_channels():
    """Every connected YouTube channel with its niche and autopilot state."""
    ap = _ap()
    return {"channels": ap.channels(), "niches": ap.NICHES, "themes": ap.THEMES,
            "clipping_paused": jobs.all_paused(), "youtube_ready": platform("youtube").configured()}


@app.get("/api/autopilot/{aid}", dependencies=auth)
def autopilot_get(aid: int):
    return _channel_view(aid)


@app.put("/api/autopilot/{aid}", dependencies=auth)
def autopilot_put(aid: int, body: AutopilotIn):
    _channel_or_404(aid)
    ap = _ap()
    vals = body.model_dump(exclude_none=True)
    before = ap.cfg(aid)
    if vals.get("enabled") and not (vals.get("niche") or before["niche"]):
        raise ValueError("Choose this channel's niche first.")
    if vals.get("enabled") and not (vals.get("post_times") or before["post_times"]):
        raise ValueError("Choose how many times a day this channel posts, and at what times.")
    if "theme" in vals:
        vals["theme"] = vals["theme"].strip()
    after = ap.save_cfg(aid, vals)
    name = db.scalar("SELECT name FROM accounts WHERE id=?", (aid,))
    ref = f"account:{aid}"
    if before["niche"] != after["niche"]:
        db.log(f"Set {name}'s niche to {ap.NICHES[after['niche']]['name']}.", kind="automation", actor="you", ref=ref)
    if before["theme"] != after["theme"] and after["theme"]:
        db.log(f"{name} now ranks “{after['theme']}”.", kind="automation", actor="you", ref=ref)
    if before["enabled"] != after["enabled"]:
        db.log(f"Turned the autopilot {'on' if after['enabled'] else 'off'} for {name}.", kind="automation", actor="you", ref=ref)
        if after["enabled"]:
            threading.Thread(target=ap.tick, daemon=True).start()
    if before["post_times"] != after["post_times"]:
        db.log(f"{name} now posts {len(after['post_times'])}× a day at {', '.join(after['post_times'])}.",
               kind="automation", actor="you", ref=ref)
        # Re-time videos already waiting to go up on this channel.
        from . import queue
        acct = db.one("SELECT * FROM accounts WHERE id=?", (aid,))
        waiting = db.all("SELECT id FROM posts WHERE account_id=? AND status='scheduled' ORDER BY scheduled_at", (aid,))
        db.execute("UPDATE posts SET scheduled_at=? WHERE account_id=? AND status='scheduled'", (4e9, aid))
        for p in waiting:
            db.update("posts", p["id"], scheduled_at=queue.next_slot(acct))
    if before["review"] != after["review"]:
        db.log(f"{name}: videos are now {'checked in Review before posting' if after['review'] else 'posted automatically'}.",
               kind="automation", actor="you", ref=ref)
    return _channel_view(aid)


@app.get("/api/autopilot/{aid}/setup", dependencies=auth)
def autopilot_setup(aid: int):
    _channel_or_404(aid)
    return _ap().setup_view(aid)


@app.put("/api/autopilot/{aid}/setup", dependencies=auth)
def autopilot_setup_put(aid: int, body: dict = Body(...)):
    _channel_or_404(aid)
    return _ap().save_setup(aid, body)


@app.get("/api/autopilot/{aid}/brand", dependencies=auth)
def autopilot_brand(aid: int, name: str = "", email: str = ""):
    _channel_or_404(aid)
    return _ap().brand_kit(_ap().cfg(aid)["theme"], name[:80], email[:120])


@app.post("/api/autopilot/{aid}/topics", dependencies=auth)
def add_topic(aid: int, body: TopicIn):
    _channel_or_404(aid)
    t = _ap().add_topic(aid, body.title, body.highlight, body.query, body.links, origin="you")
    db.log(f"Added the topic “{t['title_line']}”.", kind="automation", actor="you", ref=f"account:{aid}")
    return t


@app.post("/api/autopilot/{aid}/topics/generate", dependencies=auth)
def generate_topics(aid: int):
    _channel_or_404(aid)
    made = _ap().generate_topics(aid, 8)
    if not made:
        raise ValueError("Couldn't come up with new topics. Add your own topic instead.")
    return {"added": len(made), "topics": made}


@app.patch("/api/autopilot/topics/{tid}", dependencies=auth)
def edit_topic(tid: int, body: TopicPatch):
    return _ap().edit_topic(tid, **body.model_dump(exclude_none=True))


@app.delete("/api/autopilot/topics/{tid}", dependencies=auth)
def delete_topic(tid: int):
    _ap().delete_topic(tid)
    return {"ok": True}


@app.post("/api/autopilot/topics/{tid}/make", dependencies=auth)
def make_topic(tid: int):
    ap = _ap()
    t = ap.get_topic(tid)
    if not ap.cfg(t["account_id"])["niche"]:
        raise ValueError("Choose this channel's niche first.")
    return public_job(ap.start_topic(tid, actor="you"))


@app.get("/api/performance", dependencies=auth)
def autopilot_performance(channel: int | None = None):
    return _ap().performance(channel)


@app.post("/api/posts/{post_id}/swipe", dependencies=auth)
def set_swipe(post_id: int, pct: float | None = Body(None, embed=True)):
    if not db.one("SELECT id FROM posts WHERE id=?", (post_id,)):
        raise HTTPException(404, "Not found")
    db.update("posts", post_id, swipe_pct=None if pct is None else min(max(float(pct), 0), 100))
    return {"ok": True}


# ---------------------------------------------------------------- review queue

def _clip_out(c: dict) -> dict:
    j = jobs.get(c["job_id"]) if c.get("job_id") else None
    c["editable"] = bool(j and (j.get("options") or {}).get("kind") == "ranking" and (j.get("options") or {}).get("spec"))
    c["video"] = file_url(c["job_id"], c["file"])
    c["thumb_url"] = file_url(c["job_id"], c["thumb"])
    c["posts"] = db.all("SELECT p.id, p.status, p.platform, p.account_id, p.scheduled_at, p.posted_at, p.url, "
                        "p.views, p.error, a.name AS account_name FROM posts p JOIN accounts a ON a.id=p.account_id "
                        "WHERE p.clip_id=? ORDER BY p.id", (c["id"],))
    return c


@app.get("/api/clips", dependencies=auth)
def list_clips(status: str = "pending", limit: int = 50, offset: int = 0):
    where, args = ("", []) if status == "all" else ("WHERE c.status=?", [status])
    rows = db.all(f"SELECT c.*, s.name AS source_name, s.avatar AS source_avatar FROM clips c "
                  f"LEFT JOIN sources s ON s.id=c.source_id {where} ORDER BY c.id DESC LIMIT ? OFFSET ?",
                  args + [limit, offset])
    total = db.scalar(f"SELECT COUNT(*) FROM clips c {where}", args)
    return {"total": total, "items": [_clip_out(r) for r in rows]}


class ClipEdit(BaseModel):
    title: str | None = None
    caption: str | None = None


class Approve(ClipEdit):
    account_ids: list[int]
    when: float | None = None  # unix time; None = next free slot


@app.patch("/api/clips/{clip_id}", dependencies=auth)
def edit_clip(clip_id: int, body: ClipEdit):
    fields = {k: v.strip() for k, v in body.model_dump().items() if v is not None}
    db.update("clips", clip_id, **fields)
    db.log(f"Edited the {' and '.join(fields)} of clip “{fields.get('title') or db.scalar('SELECT title FROM clips WHERE id=?', (clip_id,))}”.",
           kind="clip", actor="you", ref=f"clip:{clip_id}")
    return _clip_out(db.one("SELECT * FROM clips WHERE id=?", (clip_id,)))


@app.post("/api/clips/{clip_id}/approve", dependencies=auth)
def approve_clip(clip_id: int, body: Approve):
    if not body.account_ids:
        raise ValueError("Pick at least one account to post to")
    ids = queue.approve(clip_id, body.account_ids, body.title, body.caption, body.when, actor="you")
    db.log(f"Approved clip “{body.title or db.scalar('SELECT title FROM clips WHERE id=?', (clip_id,))}”"
           f"{' to post now' if body.when else ''}.", kind="clip", actor="you", ref=f"clip:{clip_id}")
    return {"ok": True, "posts": ids, "clip": _clip_out(db.one("SELECT * FROM clips WHERE id=?", (clip_id,)))}


@app.post("/api/clips/{clip_id}/reject", dependencies=auth)
def reject_clip(clip_id: int):
    queue.reject(clip_id)
    return {"ok": True}


@app.post("/api/clips/{clip_id}/restore", dependencies=auth)
def restore_clip(clip_id: int):
    db.update("clips", clip_id, status="pending", decided=None)
    db.log(f"Moved clip “{db.scalar('SELECT title FROM clips WHERE id=?', (clip_id,))}” back to review.", kind="clip",
           actor="you", ref=f"clip:{clip_id}")
    return {"ok": True}


# ---------------------------------------------------------------- posts / schedule

def _posts(where: str, args: tuple, order: str, limit: int) -> list[dict]:
    rows = db.all(
        f"SELECT p.*, c.title, c.thumb, c.job_id, c.duration, a.name AS account_name, a.avatar AS account_avatar "
        f"FROM posts p JOIN clips c ON c.id=p.clip_id JOIN accounts a ON a.id=p.account_id "
        f"WHERE {where} ORDER BY {order} LIMIT ?", (*args, limit))
    for r in rows:
        r["thumb_url"] = file_url(r["job_id"], r["thumb"])
    return rows


@app.get("/api/posts", dependencies=auth)
def list_posts(status: str = "upcoming", limit: int = 100):
    if status == "upcoming":
        return _posts("p.status IN ('scheduled','posting','processing')", (), "p.scheduled_at ASC", limit)
    if status == "failed":
        return _posts("p.status='failed'", (), "p.id DESC", limit)
    return _posts("p.status='posted'", (), "p.posted_at DESC", limit)


def _post_desc(post_id: int) -> tuple[str, str | None]:
    p = db.one("SELECT c.title, a.name, p.platform FROM posts p JOIN clips c ON c.id=p.clip_id "
               "JOIN accounts a ON a.id=p.account_id WHERE p.id=?", (post_id,))
    return (f"“{p['title']}” on {p['name']} ({db.pname(p['platform'])})", p["platform"]) if p else ("a post", None)


@app.post("/api/posts/{post_id}/retry", dependencies=auth)
def retry_post(post_id: int):
    db.update("posts", post_id, status="scheduled", scheduled_at=time.time(), error=None, attempts=0)
    d, plat = _post_desc(post_id)
    db.log(f"Retrying {d}.", kind="post", actor="you", platform=plat, ref=f"post:{post_id}")
    return {"ok": True}


@app.post("/api/posts/{post_id}/deleted", dependencies=auth)
def post_deleted(post_id: int):
    if not db.one("SELECT id FROM posts WHERE id=? AND status='posted'", (post_id,)):
        raise HTTPException(404, "Not found")
    scheduler.mark_deleted(post_id, actor="you")
    return {"ok": True}


@app.post("/api/posts/{post_id}/now", dependencies=auth)
def post_now(post_id: int):
    db.update("posts", post_id, scheduled_at=time.time())
    d, plat = _post_desc(post_id)
    db.log(f"Asked to post {d} right now.", kind="post", actor="you", platform=plat, ref=f"post:{post_id}")
    threading.Thread(target=scheduler.tick, daemon=True).start()
    return {"ok": True}


@app.post("/api/posts/{post_id}/reschedule", dependencies=auth)
def reschedule(post_id: int, when: float = Body(..., embed=True)):
    db.update("posts", post_id, scheduled_at=when)
    d, plat = _post_desc(post_id)
    db.log(f"Rescheduled {d} to {time.strftime('%a %d %b %H:%M', time.localtime(when))}.", kind="post", actor="you",
           platform=plat, ref=f"post:{post_id}")
    return {"ok": True}


@app.delete("/api/posts/{post_id}", dependencies=auth)
def cancel_post(post_id: int):
    p = db.one("SELECT * FROM posts WHERE id=?", (post_id,))
    if not p:
        raise HTTPException(404, "Not found")
    if p["status"] not in ("scheduled", "failed"):
        raise ValueError("Only scheduled or failed posts can be removed")
    d, plat = _post_desc(post_id)
    db.execute("DELETE FROM posts WHERE id=?", (post_id,))
    db.log(f"Removed {d} from the {'schedule' if p['status'] == 'scheduled' else 'failed list'}.", kind="post",
           actor="you", platform=plat, ref=f"post:{post_id}")
    if not db.scalar("SELECT 1 FROM posts WHERE clip_id=?", (p["clip_id"],)):
        db.update("clips", p["clip_id"], status="pending")
    return {"ok": True}


# ---------------------------------------------------------------- sources (channels / streamers)

class SourceOptions(BaseModel):
    clips: int = Field(3, ge=1, le=15)
    min_seconds: float = Field(20, ge=5, le=170)
    max_seconds: float = Field(60, ge=10, le=180)
    captions: bool = True
    hashtags: str | None = None
    min_video_minutes: float | None = None
    clip_latest: bool = False
    campaign_rate: float | None = Field(None, ge=0, le=1000)  # $ per 1,000 views, for paid clipping campaigns
    output: str = Field("clips", pattern="^(clips|ranking)$")  # "ranking": one Top-N ranking video per upload
    ranking_count: int = Field(5, ge=2, le=15)
    ranking_hook: str | None = Field(None, max_length=120)
    caption_style: str | None = None   # None = use the default from Settings
    title_card: bool | None = None     # None = use the default from Settings


PERMISSIONS = {"unknown", "campaign", "permission", "own"}


class Backfill(BaseModel):
    days: int | None = Field(None, ge=1, le=3650)
    since: float | None = None  # unix time; alternative to days
    max_videos: int = Field(25, ge=1, le=300)
    include_streams: bool = True

    def since_ts(self) -> float:
        if self.since:
            return self.since
        if self.days:
            return time.time() - self.days * 86400
        raise ValueError("Choose how far back to go")


class SourceIn(BaseModel):
    url: str
    options: SourceOptions = SourceOptions()
    account_ids: list[int] = []
    auto_approve: bool = False
    permission: str = "unknown"
    backfill: Backfill | None = None


class SourcePatch(BaseModel):
    permission: str | None = None
    options: SourceOptions | None = None
    account_ids: list[int] | None = None
    auto_approve: bool | None = None
    enabled: bool | None = None


def _source_out(s: dict) -> dict:
    s["videos_total"] = db.scalar("SELECT COUNT(*) FROM videos WHERE source_id=? AND status!='seen'", (s["id"],))
    s["clips_total"] = db.scalar("SELECT COUNT(*) FROM clips WHERE source_id=?", (s["id"],))
    s["views_total"] = db.scalar("SELECT COALESCE(SUM(p.views),0) FROM posts p JOIN clips c ON c.id=p.clip_id "
                                 "WHERE c.source_id=?", (s["id"],))
    s["last_video"] = db.one("SELECT title, status, note, updated FROM videos WHERE source_id=? AND status!='seen' "
                             "ORDER BY COALESCE(published,0) DESC, id DESC LIMIT 1", (s["id"],))
    return s


@app.get("/api/sources", dependencies=auth)
def list_sources():
    return [_source_out(s) for s in db.all("SELECT * FROM sources ORDER BY created DESC")]


@app.post("/api/sources", dependencies=auth)
def add_source(body: SourceIn):
    try:
        info = sources.resolve(body.url)
    except sources.SourceError as e:
        raise ValueError(str(e)) from e
    if db.scalar("SELECT 1 FROM sources WHERE platform=? AND remote_id=?", (info["platform"], info["remote_id"])):
        raise ValueError(f"{info['name']} is already being watched")
    sid = db.insert("sources", **info, options=body.options.model_dump(), account_ids=body.account_ids,
                    auto_approve=int(body.auto_approve), created=time.time(),
                    permission=body.permission if body.permission in PERMISSIONS else "unknown")
    names = [a["name"] for a in db.all(f"SELECT name FROM accounts WHERE id IN ({','.join('?' * len(body.account_ids))})",
                                           body.account_ids)] if body.account_ids else []
    db.log(f"Added {info['name']} ({db.pname(info['platform'])}) as a channel. "
           f"{body.options.clips} clips per video, {body.options.min_seconds:.0f}–{body.options.max_seconds:.0f}s, "
           f"posting to {', '.join(names) or 'nothing yet'}, {'auto-post' if body.auto_approve else 'review first'}.",
           kind="source", actor="you", platform=info["platform"], ref=f"source:{sid}", detail=body.model_dump())
    s = db.one("SELECT * FROM sources WHERE id=?", (sid,))
    if body.backfill:
        since = body.backfill.since_ts()
        bf = body.backfill

        def first_check_then_backfill():
            _check_one(sid)
            sources.backfill(sid, since, bf.max_videos, bf.include_streams)
        threading.Thread(target=first_check_then_backfill, daemon=True).start()
    else:
        threading.Thread(target=_check_one, args=(sid,), daemon=True).start()
    return _source_out(s)


@app.post("/api/sources/{sid}/backfill", dependencies=auth)
def start_backfill(sid: int, body: Backfill):
    s = db.one("SELECT * FROM sources WHERE id=?", (sid,))
    if not s:
        raise HTTPException(404, "Not found")
    if isinstance(s.get("backfill"), dict) and s["backfill"].get("status") == "running":
        raise ValueError("Already finding past videos for this channel")
    since = body.since_ts()
    threading.Thread(target=sources.backfill, args=(sid, since, body.max_videos, body.include_streams), daemon=True).start()
    return {"ok": True}


@app.delete("/api/sources/{sid}/backfill", dependencies=auth)
def stop_backfill(sid: int):
    s = db.one("SELECT * FROM sources WHERE id=?", (sid,))
    if not s:
        raise HTTPException(404, "Not found")
    state = s.get("backfill") if isinstance(s.get("backfill"), dict) else {}
    if state.get("status") == "running":
        db.update("sources", sid, backfill={**state, "status": "cancel"})
    # Also drop past videos that haven't started clipping yet.
    n = 0
    for v in db.all("SELECT * FROM videos WHERE source_id=? AND status='processing' AND note='Past video'", (sid,)):
        job = jobs.get(v["job_id"]) if v["job_id"] else None
        if job and job["status"] == "queued":
            jobs.delete(v["job_id"])
            db.update("videos", v["id"], status="seen", job_id=None, updated=time.time())
            n += 1
    db.log(f"Stopped clipping {s['name']}'s past videos{f' and removed {n} from the queue' if n else ''}.", kind="source",
           actor="you", platform=s["platform"], ref=f"source:{sid}")
    return {"ok": True, "removed": n}


def _check_one(sid: int) -> None:
    s = db.one("SELECT * FROM sources WHERE id=?", (sid,))
    if not s:
        return
    try:
        sources.check_source(s)
        db.update("sources", sid, last_checked=time.time(), last_error=None)
    except Exception as e:  # noqa: BLE001
        db.update("sources", sid, last_checked=time.time(), last_error=str(e)[:300])


@app.patch("/api/sources/{sid}", dependencies=auth)
def edit_source(sid: int, body: SourcePatch):
    before = db.one("SELECT * FROM sources WHERE id=?", (sid,))
    if not before:
        raise HTTPException(404, "Not found")
    fields = {}
    if body.options is not None:
        fields["options"] = body.options.model_dump()
    if body.account_ids is not None:
        fields["account_ids"] = body.account_ids
    if body.auto_approve is not None:
        fields["auto_approve"] = int(body.auto_approve)
    if body.enabled is not None:
        fields["enabled"] = int(body.enabled)
    if body.permission in PERMISSIONS:
        fields["permission"] = body.permission
    db.update("sources", sid, **fields)
    changes = []
    if body.enabled is not None and bool(before["enabled"]) != body.enabled:
        changes.append("resumed watching" if body.enabled else "paused watching")
    if body.permission in PERMISSIONS and (before.get("permission") or "unknown") != body.permission:
        changes.append(f"permission set to “{body.permission}”")
    if body.auto_approve is not None and bool(before["auto_approve"]) != body.auto_approve:
        changes.append("turned auto-post " + ("on" if body.auto_approve else "off"))
    if body.account_ids is not None and sorted(before["account_ids"] or []) != sorted(body.account_ids):
        changes.append("changed which accounts it posts to")
    if body.options is not None and (before["options"] or {}) != fields["options"]:
        diff = [k.replace("_", " ") for k, v in fields["options"].items() if (before["options"] or {}).get(k) != v]
        if diff:
            changes.append("changed " + ", ".join(diff))
    if changes:
        db.log(f"{before['name']}: {'; '.join(changes)}.", kind="source", actor="you", platform=before["platform"],
               ref=f"source:{sid}")
    return _source_out(db.one("SELECT * FROM sources WHERE id=?", (sid,)))


@app.delete("/api/sources/{sid}", dependencies=auth)
def delete_source(sid: int):
    s = db.one("SELECT name, platform FROM sources WHERE id=?", (sid,)) or {}
    db.log(f"Stopped watching {s.get('name')} ({db.pname((s.get('platform') or ''))}).", kind="source", actor="you",
           platform=s.get("platform"), ref=f"source:{sid}")
    db.execute("DELETE FROM videos WHERE source_id=?", (sid,))
    db.execute("DELETE FROM sources WHERE id=?", (sid,))
    return {"ok": True}


@app.post("/api/sources/{sid}/check", dependencies=auth)
def check_source_now(sid: int):
    db.log(f"Checked {db.scalar('SELECT name FROM sources WHERE id=?', (sid,))} for new videos.", kind="source",
           actor="you", ref=f"source:{sid}")
    threading.Thread(target=_check_one, args=(sid,), daemon=True).start()
    return {"ok": True}


@app.get("/api/sources/{sid}/videos", dependencies=auth)
def source_videos(sid: int):
    return db.all("SELECT * FROM videos WHERE source_id=? AND status!='seen' ORDER BY id DESC LIMIT 50", (sid,))


# ---------------------------------------------------------------- accounts & sign-in

_states: dict[str, tuple[str, float]] = {}

HELP = {
    "youtube": "Google Cloud Console → APIs & Services: enable “YouTube Data API v3”, then create an OAuth "
               "client ID of type “Web application”.",
    "tiktok": "developers.tiktok.com → Manage apps: add Login Kit and Content Posting API.",
    "instagram": "developers.facebook.com → create an app → add “Instagram” → API setup with Instagram login.",
}


def redirect_uri(name: str) -> str:
    return f"{settings.base_url()}/api/oauth/{name}/callback"


@app.get("/api/platforms", dependencies=auth)
def platforms_info():
    base = settings.get("public_url")
    return {name: {"configured": mod.configured(), "redirect_uri": redirect_uri(name),
                   "needs_https": name != "youtube" and not base.startswith("https://"), "help": HELP[name]}
            for name, mod in PLATFORMS.items()}


@app.get("/api/accounts", dependencies=auth)
def list_accounts():
    rows = db.all("SELECT id, platform, remote_id, name, handle, avatar, followers, status, error, data, created "
                  "FROM accounts ORDER BY platform, name")
    for r in rows:
        r["posts"] = db.scalar("SELECT COUNT(*) FROM posts WHERE account_id=? AND status='posted'", (r["id"],))
        r["views"] = db.scalar("SELECT COALESCE(SUM(views),0) FROM posts WHERE account_id=?", (r["id"],))
        r["private_posts"] = db.scalar("SELECT COUNT(*) FROM posts WHERE account_id=? AND privacy IN "
                                       "('private','SELF_ONLY')", (r["id"],))
    return rows


@app.post("/api/oauth/{name}/start", dependencies=auth)
def oauth_start(name: str):
    mod = platform(name)
    if not mod.configured():
        raise ValueError(f"Add your {db.pname(name)} developer app keys in Settings first.")
    now = time.time()
    for k, (_, ts, *_rest) in list(_states.items()):
        if now - ts > 900:
            _states.pop(k, None)
    state = secrets.token_urlsafe(24)
    verifier = mod.new_verifier() if getattr(mod, "PKCE", False) else None
    _states[state] = (name, now, verifier)
    db.log(f"Started linking a {db.pname(name)} account.", kind="account", actor="you", platform=name)
    if verifier:
        return {"url": mod.auth_url(state, redirect_uri(name), code_verifier=verifier)}
    return {"url": mod.auth_url(state, redirect_uri(name))}


def _page(title: str, msg: str, ok: bool, back: str = "/#accounts") -> HTMLResponse:
    color = "#2fbf71" if ok else "#ff6b6b"
    return HTMLResponse(f"""<!doctype html><meta name=viewport content="width=device-width,initial-scale=1">
<title>{html.escape(title)}</title>
<body style="font-family:system-ui;background:#000;color:#f3f3f7;display:grid;place-items:center;min-height:90vh;margin:0;padding:16px">
<div style="max-width:420px;text-align:center"><div style="font-size:48px;color:{color}">{'✓' if ok else '!'}</div>
<h2>{html.escape(title)}</h2><p style="color:#9a9aab">{html.escape(msg)}</p>
<p><a href="{html.escape(back)}" style="color:#ff8a1f">Back to ZofaxClipping</a></p></div>
<script>
// Replace this page in the history so a refresh can't re-send the sign-in (which showed "Link expired").
if ({'true' if ok else 'false'}) setTimeout(()=>{{try{{window.close()}}catch(e){{}} location.replace({json.dumps(back)})}}, 1500);
</script>""",
                        status_code=200 if ok else 400)


@app.get("/api/oauth/{name}/callback")
def oauth_callback(name: str, state: str = "", code: str = "", error: str = "", error_description: str = ""):
    saved = _states.pop(state, None)
    if not saved or saved[0] != name:
        return _page("Link expired", "Start linking the account again from ZofaxClipping.", False)
    if error or not code:
        db.log(f"{db.pname(name)} sign-in was cancelled or refused: {error_description or error or 'no reason given'}.",
               level="warn", kind="account", actor="you", platform=name)
        return _page("Not linked", error_description or error or "Sign-in was cancelled.", False)
    try:
        verifier = saved[2] if len(saved) > 2 else None
        acct = (platform(name).exchange(code, redirect_uri(name), code_verifier=verifier) if verifier
                else platform(name).exchange(code, redirect_uri(name)))
    except PlatformError as e:
        db.log(f"Couldn't link the {db.pname(name)} account: {e}", level="error", kind="account", actor="you", platform=name)
        return _page("Couldn't link account", str(e), False)
    data = acct.pop("data", {})
    existing = db.one("SELECT * FROM accounts WHERE platform=? AND remote_id=?", (name, acct["remote_id"]))
    if existing:
        db.update("accounts", existing["id"], status="ok", error=None, data={**(existing.get("data") or {}), **data}, **acct)
        aid = existing["id"]
    else:
        aid = db.insert("accounts", platform=name, data=data, status="ok", created=time.time(), **acct)
    db.log(f"{'Re-linked' if existing else 'Linked'} {db.pname(name)} account {acct.get('name')}"
           f"{' (' + format(acct['followers'], ',') + ' followers)' if acct.get('followers') is not None else ''}.",
           kind="account", actor="you", platform=name)
    if name == "youtube":  # next: choose the channel's niche
        return _page("Account linked", f"{acct.get('name')} is connected. Next, choose its niche in ZofaxClipping.", True,
                     back=f"/#home?channel={aid}")
    return _page("Account linked", f"{acct.get('name')} is connected. You can close this page.", True)


class AccountPatch(BaseModel):
    mode: str | None = None  # TikTok: direct | draft


@app.patch("/api/accounts/{aid}", dependencies=auth)
def edit_account(aid: int, body: AccountPatch):
    a = db.one("SELECT * FROM accounts WHERE id=?", (aid,))
    if not a:
        raise HTTPException(404, "Not found")
    data = a.get("data") or {}
    if body.mode in ("direct", "draft"):
        data["mode"] = body.mode
        db.log(f"{a['name']} (TikTok) will now {'send clips to your drafts' if body.mode == 'draft' else 'post clips directly'}.",
               kind="account", actor="you", platform=a["platform"], ref=f"account:{aid}")
    db.update("accounts", aid, data=data)
    return {"ok": True}


class TokenIn(BaseModel):
    token: str = Field(..., min_length=20, max_length=2000)
    ig_user_id: str | None = Field(None, max_length=40)


@app.post("/api/accounts/instagram/token", dependencies=auth)
def link_instagram_token(body: TokenIn):
    """Link Instagram with an access token generated in Meta's developer dashboard ("Generate token")."""
    from .platforms import instagram
    try:
        acct = instagram.link_with_token(body.token, body.ig_user_id)
    except PlatformError as e:
        raise ValueError(f"Instagram didn't accept that token: {e}") from e
    existing = db.one("SELECT * FROM accounts WHERE platform='instagram' AND remote_id=?", (acct["remote_id"],))
    if existing:
        db.update("accounts", existing["id"], status="ok", error=None, **acct)
    else:
        db.insert("accounts", platform="instagram", status="ok", created=time.time(), **acct)
    db.log(f"{'Re-linked' if existing else 'Linked'} Instagram account {acct.get('handle') or acct.get('name')} with an access token.",
           kind="account", actor="you", platform="instagram")
    return {"ok": True, "name": acct.get("handle") or acct.get("name")}


@app.post("/api/accounts/{aid}/refresh", dependencies=auth)
def refresh_account(aid: int):
    a = db.one("SELECT * FROM accounts WHERE id=?", (aid,))
    if not a:
        raise HTTPException(404, "Not found")
    a = scheduler.fresh(a)
    prof = platform(a["platform"]).profile(a)
    db.update("accounts", aid, name=prof.get("name"), avatar=prof.get("avatar"), followers=prof.get("followers"),
              status="ok", error=None)
    if prof.get("followers") is not None:
        db.insert("account_stats", account_id=aid, at=time.time(), followers=prof["followers"])
    db.log(f"Refreshed {prof.get('name') or a['name']} ({db.pname(a['platform'])}).", kind="account", actor="you",
           platform=a["platform"], ref=f"account:{aid}")
    return {"ok": True}


@app.delete("/api/accounts/{aid}", dependencies=auth)
def delete_account(aid: int):
    a = db.one("SELECT name, platform FROM accounts WHERE id=?", (aid,)) or {}
    n = db.scalar("SELECT COUNT(*) FROM posts WHERE account_id=? AND status='scheduled'", (aid,))
    db.log(f"Unlinked {a.get('name')} ({db.pname((a.get('platform') or ''))})"
           f"{f' and cancelled {n} scheduled posts' if n else ''}.", kind="account", actor="you",
           platform=a.get("platform"), ref=f"account:{aid}")
    db.execute("DELETE FROM posts WHERE account_id=? AND status='scheduled'", (aid,))
    if a.get("platform") == "youtube":
        _ap().on_channel_removed(aid)
    # Forget the statistics read from the platform for this account (YouTube's API policies require it).
    db.execute("DELETE FROM stats WHERE post_id IN (SELECT id FROM posts WHERE account_id=?)", (aid,))
    db.execute("DELETE FROM account_stats WHERE account_id=?", (aid,))
    db.execute("UPDATE posts SET views=0, likes=0, comments=0, shares=0, avd=NULL, avd_pct=NULL, swipe_pct=NULL, "
               "stats_at=NULL WHERE account_id=?", (aid,))
    db.execute("DELETE FROM accounts WHERE id=?", (aid,))
    return {"ok": True}


# ---------------------------------------------------------------- delete everything

class WipeIn(BaseModel):
    confirm: str
    delete_youtube: bool = True


@app.get("/api/wipe", dependencies=auth)
def wipe_summary():
    from . import wipe
    return wipe.summary()


@app.post("/api/wipe", dependencies=auth)
def wipe_start(body: WipeIn):
    from . import wipe
    if body.confirm.strip().upper() != "DELETE":
        raise ValueError("Type DELETE to confirm.")
    db.log("Started deleting everything" + (" (including the YouTube videos)" if body.delete_youtube else "") + ".",
           level="warn", kind="system", actor="you")
    wipe.start(body.delete_youtube)
    return wipe.summary()


# ---------------------------------------------------------------- stats, activity, settings

@app.get("/api/stats", dependencies=auth)
def get_stats(days: int = Query(30, ge=7, le=365)):
    return stats.report(days)


@app.post("/api/stats/refresh", dependencies=auth)
def refresh_stats():
    db.log("Asked for the latest stats from all platforms.", kind="stats", actor="you")
    threading.Thread(target=scheduler.collect_stats, kwargs={"force": True}, daemon=True).start()
    return {"ok": True}


def _history_where(q: str | None, kind: str | None, level: str | None, actor: str | None, platform: str | None,
                   since: float | None, until: float | None) -> tuple[str, list]:
    where, args = [], []
    if q:
        for word in q.split()[:6]:
            where.append("(message LIKE ? OR COALESCE(detail,'') LIKE ?)")
            args += [f"%{word}%", f"%{word}%"]
    for col, val in (("kind", kind), ("level", level), ("platform", platform)):
        if val:
            vals = [v for v in val.split(",") if v]
            where.append(f"{col} IN ({','.join('?' * len(vals))})")
            args += vals
    if actor == "you":
        where.append("actor='you'")
    elif actor == "system":
        where.append("COALESCE(actor,'system')='system'")
    if since:
        where.append("at>=?")
        args.append(since)
    if until:
        where.append("at<?")
        args.append(until)
    return ("WHERE " + " AND ".join(where)) if where else "", args


@app.get("/api/history", dependencies=auth)
def history(q: str | None = None, kind: str | None = None, level: str | None = None, actor: str | None = None,
            platform: str | None = None, since: float | None = None, until: float | None = None,
            before: int | None = None, limit: int = Query(50, ge=1, le=500)):
    w, args = _history_where(q, kind, level, actor, platform, since, until)
    total = db.scalar(f"SELECT COUNT(*) FROM activity {w}", args)
    page_w = w + (" AND " if w else "WHERE ") + "id<?" if before else w
    rows = db.all(f"SELECT * FROM activity {page_w} ORDER BY id DESC LIMIT ?", args + ([before] if before else []) + [limit])
    for r in rows:
        r["actor"] = r.get("actor") or "system"
        if r.get("kind") == "clips":
            r["kind"] = "clip"
    counts = {r["kind"]: r["n"] for r in db.all(f"SELECT kind, COUNT(*) AS n FROM activity {w} GROUP BY kind", args)}
    return {"total": total, "items": rows, "counts": counts}


@app.get("/api/history/export", dependencies=auth)
def history_export(q: str | None = None, kind: str | None = None, level: str | None = None, actor: str | None = None,
                   platform: str | None = None, since: float | None = None, until: float | None = None):
    import csv
    import io

    from fastapi.responses import Response

    w, args = _history_where(q, kind, level, actor, platform, since, until)
    buf = io.StringIO()
    out = csv.writer(buf)
    out.writerow(["time", "category", "level", "who", "platform", "what"])
    for r in db.all(f"SELECT * FROM activity {w} ORDER BY id DESC LIMIT 50000", args):
        out.writerow([time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(r["at"])), r["kind"], r["level"],
                      "You" if r.get("actor") == "you" else "Automatic", r.get("platform") or "", r["message"]])
    return Response(buf.getvalue(), media_type="text/csv",
                    headers={"Content-Disposition": 'attachment; filename="zofaxclipping-history.csv"'})


@app.get("/api/activity", dependencies=auth)
def activity(limit: int = 50, before: int | None = None, level: str | None = None):
    return history(level=level, before=before, limit=limit)["items"]


# ---------------------------------------------------------------- monetization

@app.get("/api/monetization", dependencies=auth)
def get_monetization():
    return monetization.report()


@app.post("/api/monetization/refresh", dependencies=auth)
def refresh_monetization():
    db.log("Refreshed monetization numbers.", kind="money", actor="you")
    threading.Thread(target=scheduler.collect_stats, kwargs={"force": True}, daemon=True).start()
    return {"ok": True}


class EarningIn(BaseModel):
    amount: float = Field(..., ge=-1_000_000, le=1_000_000)
    source: str = Field("other", max_length=60)
    note: str = Field("", max_length=300)
    at: float | None = None


@app.post("/api/earnings", dependencies=auth)
def add_earning(body: EarningIn):
    eid = db.insert("earnings", at=body.at or time.time(), source=body.source.strip() or "other", amount=round(body.amount, 2),
                    note=body.note.strip(), created=time.time())
    cur = settings.get("currency")
    db.log(f"Logged earnings: {cur}{body.amount:,.2f} from {body.source}{(' (' + body.note + ')') if body.note else ''}.",
           kind="money", actor="you", ref=f"earning:{eid}")
    return {"ok": True, "id": eid}


@app.delete("/api/earnings/{eid}", dependencies=auth)
def delete_earning(eid: int):
    e = db.one("SELECT * FROM earnings WHERE id=?", (eid,))
    if not e:
        raise HTTPException(404, "Not found")
    db.execute("DELETE FROM earnings WHERE id=?", (eid,))
    db.log(f"Removed an earnings entry: {settings.get('currency')}{e['amount']:,.2f} from {e['source']}.", kind="money",
           actor="you", ref=f"earning:{eid}")
    return {"ok": True}


@app.get("/api/settings", dependencies=auth)
def get_settings():
    out = settings.public()
    out["desktop"] = bool(os.environ.get("CLIPPER_DESKTOP"))
    if out["desktop"] and sys.platform == "win32":
        from . import winstartup
        out["start_with_windows"] = winstartup.enabled()
    return out


@app.put("/api/settings", dependencies=auth)
def put_settings(values: dict = Body(...)):
    if "start_with_windows" in values and os.environ.get("CLIPPER_DESKTOP") and sys.platform == "win32":
        from . import winstartup
        winstartup.set_enabled(bool(values["start_with_windows"]))
    if "start_with_windows" in values:
        swv = bool(values.pop("start_with_windows"))
        db.log(f"Turned {'on' if swv else 'off'} start with Windows.", kind="settings", actor="you")
    for k in settings.SECRET_KEYS:
        if values.get(k) in (True, None, "********"):
            values.pop(k, None)  # unchanged
    before = {k: settings.get(k) for k in values if k in settings.DEFAULTS}
    settings.set_many(values)
    changed = [k for k in before if settings.get(k) != before[k]]
    if changed:
        parts = []
        for k in changed:
            label = k.replace("_", " ")
            parts.append(f"{label} (changed)" if k in settings.SECRET_KEYS else f"{label}: {before[k]} → {settings.get(k)}")
        db.log("Changed settings: " + "; ".join(parts) + ".", kind="settings", actor="you",
               detail={"keys": changed})
    if values.get("setup_done"):
        db.execute("INSERT OR REPLACE INTO settings(key,value) VALUES('setup_done','true')")
    return get_settings()


@app.post("/api/setup-done", dependencies=auth)
def setup_done():
    db.execute("INSERT OR REPLACE INTO settings(key,value) VALUES('setup_done','true')")
    return {"ok": True}


@app.post("/api/automation", dependencies=auth)
def automation(enabled: bool = Body(..., embed=True)):
    settings.set_many({"automation_enabled": enabled})
    db.log("Turned automation on: watching channels and posting." if enabled else
           "Paused automation: no channel checks or posting until it's turned back on.", kind="automation", actor="you")
    return {"enabled": enabled}


@app.post("/api/automation/run", dependencies=auth)
def run_now():
    db.log("Ran automation now (check channels and post anything due).", kind="automation", actor="you")
    threading.Thread(target=scheduler.tick, kwargs={"force_sources": True}, daemon=True).start()
    return {"ok": True}


# ---------------------------------------------------------------- notifications

@app.get("/api/notifications", dependencies=auth)
def list_notifications(limit: int = Query(40, ge=1, le=200)):
    return {"unread": db.scalar("SELECT COUNT(*) FROM notifications WHERE read=0"),
            "items": db.all("SELECT * FROM notifications ORDER BY id DESC LIMIT ?", (limit,)),
            "kinds": notify.KINDS, "off": settings.get("notify_off") or [],
            "devices": db.scalar("SELECT COUNT(*) FROM push_subs")}


@app.post("/api/notifications/read", dependencies=auth)
def read_notifications():
    db.execute("UPDATE notifications SET read=1 WHERE read=0")
    return {"ok": True}


@app.get("/api/push/key", dependencies=auth)
def push_key():
    return {"key": notify.vapid_keys()[1]}


class PushSub(BaseModel):
    endpoint: str
    keys: dict


@app.post("/api/push/subscribe", dependencies=auth)
def push_subscribe(sub: PushSub, request: Request):
    if not sub.endpoint.startswith("https://") or not {"p256dh", "auth"} <= set(sub.keys):
        raise ValueError("That doesn't look like a push subscription")
    db.execute("INSERT INTO push_subs(endpoint,data,agent,created) VALUES(?,?,?,?) ON CONFLICT(endpoint) DO UPDATE SET "
               "data=excluded.data", (sub.endpoint, json.dumps(sub.model_dump()), request.headers.get("user-agent", "")[:200], time.time()))
    db.log(f"Turned on notifications on {_device(request)}.", kind="settings", actor="you")
    return {"ok": True}


@app.post("/api/push/unsubscribe", dependencies=auth)
def push_unsubscribe(sub: PushSub, request: Request):
    db.execute("DELETE FROM push_subs WHERE endpoint=?", (sub.endpoint,))
    db.log(f"Turned off notifications on {_device(request)}.", kind="settings", actor="you")
    return {"ok": True}


@app.post("/api/push/test", dependencies=auth)
def push_test():
    sent = notify.push_all({"title": "ZofaxClipping", "body": "Notifications are working.", "url": "/#home", "tag": "test"})
    for hook in list(notify.desktop_hooks):
        try:
            hook("ZofaxClipping", "Notifications are working.")
        except Exception:  # noqa: BLE001
            pass
    return {"sent": sent}


# ---------------------------------------------------------------- tools: storage, downloader, AI, captions

@app.get("/api/storage", dependencies=auth)
def storage_usage():
    return storage.usage()


@app.post("/api/storage/cleanup", dependencies=auth)
def storage_cleanup(days: int = Body(..., embed=True)):
    return storage.cleanup(max(days, 0), actor="you")


@app.get("/api/downloader", dependencies=auth)
def downloader_info():
    return {"current": updater.current_version(), "custom": updater.ZIP.exists()}


@app.post("/api/downloader/update", dependencies=auth)
def downloader_update():
    try:
        return updater.check(update=True, actor="you")
    except Exception as e:  # noqa: BLE001
        raise ValueError(f"Couldn't check for updates: {e}") from e


@app.post("/api/ai/test", dependencies=auth)
def ai_test():
    from .models import Word
    words, t = [], 0.0
    for sentence in ["Here is the secret nobody tells you about growing on social media.",
                     "You have to post every single day, even when nobody is watching.",
                     "Most people quit after two weeks, and that is exactly why they fail.",
                     "The ones who keep going for ninety days are the ones who win."] * 3:
        for w in sentence.split():
            words.append(Word(t, t + 0.3, w))
            t += 0.35
        t += 0.5
    try:
        ms = ai.pick_moments(words, 1, 8, 20, "Test video")
    except ai.AIError as e:
        raise ValueError(str(e)) from e
    return {"ok": True, "title": ms[0].title, "caption": ms[0].caption}


class VerifyFile(BaseModel):
    name: str
    content: str = Field(..., max_length=2000)


@app.get("/api/verify-files", dependencies=auth)
def list_verify_files():
    d = verify_dir()
    return [{"name": f.name, "url": f"{settings.base_url()}/{f.name}"} for f in sorted(d.glob("*")) if f.is_file()] if d.exists() else []


@app.post("/api/verify-files", dependencies=auth)
def add_verify_file(body: VerifyFile):
    name = body.name.strip().split("/")[-1].split("\\")[-1]
    if not VERIFY_RE.match(name):
        raise ValueError("That doesn't look like a TikTok (tiktok….txt) or Google (google….html) verification file")
    verify_dir().mkdir(parents=True, exist_ok=True)
    (verify_dir() / name).write_text(body.content)
    db.log(f"Added the site verification file {name}.", kind="settings", actor="you")
    return {"ok": True, "url": f"{settings.base_url()}/{name}"}


@app.get("/api/app-update", dependencies=auth)
def app_update_status():
    from . import appupdate
    return appupdate.status()


@app.post("/api/app-update/check", dependencies=auth)
def app_update_check():
    from . import appupdate
    try:
        return {**appupdate.status(), "latest": appupdate.check()}
    except RuntimeError as e:
        raise ValueError(str(e)) from e


@app.post("/api/app-update/apply", dependencies=auth)
def app_update_apply():
    from . import appupdate
    try:
        return appupdate.update(actor="you")
    except RuntimeError as e:
        raise ValueError(str(e)) from e


@app.get("/api/schedule/hours", dependencies=auth)
def schedule_hours():
    out = []
    for a in db.all("SELECT id, platform, name FROM accounts ORDER BY platform, name"):
        hours, source = queue.best_hours(a)
        out.append({"account_id": a["id"], "name": a["name"], "platform": a["platform"], "hours": hours, "source": source})
    return {"smart": settings.get("smart_schedule"), "accounts": out}


@app.get("/api/caption-styles", dependencies=auth)
def caption_styles():
    return {k: v["label"] for k, v in CAPTION_STYLES.items()}


# ---------------------------------------------------------------- files

@app.get("/files/{job_id}/{name}", dependencies=auth)
def get_file(job_id: str, name: str, download: int = 0):
    if not re.fullmatch(r"[a-f0-9]{12}", job_id) or not re.fullmatch(r"clip\d{2}\.(mp4|jpg)", name):
        raise HTTPException(404, "Not found")
    path = jobs.job_dir(job_id) / name
    if not path.is_file():
        raise HTTPException(404, "Not found")
    filename = None
    if download:
        job = jobs.get(job_id) or {}
        stem = re.sub(r"[^\w\- ]+", "", (job.get("title") or "clip"))[:40].strip() or "clip"
        filename = f"{stem} - {name}"
    return FileResponse(path, headers={"Cache-Control": "private, max-age=86400"}, filename=filename)


# The app itself (static files). Mounted last so /api and /files win.
app.mount("/", StaticFiles(directory=Path(config.FRONTEND_DIR), html=True), name="app")
