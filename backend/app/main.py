"""HTTP API + serves the app (used by the Windows window and the iPhone home-screen app)."""
import html
import os
import re
import secrets
import sys
import threading
import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Body, Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, model_validator

from . import config, db, jobs, queue, scheduler, settings, sources, stats
from .platforms import PLATFORMS
from .platforms import get as platform
from .platforms.base import PlatformError

VERSION = "2.0.0"
URL_RE = re.compile(r"https?://\S+")


@asynccontextmanager
async def lifespan(_app):
    db.init()
    jobs.load_all()
    if not os.environ.get("CLIPPER_NO_SCHEDULER"):
        scheduler.start()
    yield
    scheduler.stop()


app = FastAPI(title="ZofaxClipping", version=VERSION, lifespan=lifespan)


def check_token(x_access_token: str | None = Header(default=None), token: str | None = Query(default=None)):
    need = settings.get("access_token")
    if need and not secrets.compare_digest((x_access_token or token or "").encode(), need.encode()):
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
    return {"ok": True, "auth": bool(settings.get("access_token")), "version": VERSION,
            "desktop": bool(os.environ.get("CLIPPER_DESKTOP")),
            "setup_done": bool(db.scalar("SELECT value FROM settings WHERE key='setup_done'"))}


@app.get("/api/auth", dependencies=auth)
def check_auth():
    return {"ok": True}


@app.get("/api/overview", dependencies=auth)
def overview():
    o = stats.overview()
    o["automation_enabled"] = settings.get("automation_enabled")
    o["scheduler"] = scheduler.status
    o["activity"] = db.all("SELECT * FROM activity ORDER BY id DESC LIMIT 8")
    o["upcoming"] = _posts("p.status IN ('scheduled','posting','processing')", (), "p.scheduled_at ASC", 5)
    o["working"] = [public_job(j) for j in jobs.list_jobs() if j["status"] not in ("done", "error")]
    return o


# ---------------------------------------------------------------- manual clipping jobs

class JobRequest(BaseModel):
    url: str
    clips: int = Field(5, ge=1, le=15)
    min_seconds: float = Field(20, ge=5, le=170)
    max_seconds: float = Field(60, ge=10, le=180)
    captions: bool = True
    account_ids: list[int] = []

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
    out["clips"] = [{**c, "video": base + c["video"], "thumb": base + c["thumb"]} for c in job.get("clips", [])]
    src = (job.get("options") or {}).get("source_id")
    if src:
        out["source_name"] = db.scalar("SELECT name FROM sources WHERE id=?", (src,))
    return out


@app.post("/api/jobs", dependencies=auth)
def create_job(req: JobRequest):
    return public_job(jobs.create(req.url, req.model_dump(exclude={"url"})))


@app.get("/api/jobs", dependencies=auth)
def list_jobs(limit: int = 30):
    return [public_job(j) for j in jobs.list_jobs(limit)]


@app.get("/api/jobs/{job_id}", dependencies=auth)
def get_job(job_id: str):
    job = jobs.get(job_id)
    if not job:
        raise HTTPException(404, "Not found")
    return public_job(job)


@app.delete("/api/jobs/{job_id}", dependencies=auth)
def delete_job(job_id: str):
    queue.delete_job_clips(job_id)
    if not jobs.delete(job_id):
        raise HTTPException(404, "Not found")
    return {"ok": True}


# ---------------------------------------------------------------- review queue

def _clip_out(c: dict) -> dict:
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
    return _clip_out(db.one("SELECT * FROM clips WHERE id=?", (clip_id,)))


@app.post("/api/clips/{clip_id}/approve", dependencies=auth)
def approve_clip(clip_id: int, body: Approve):
    if not body.account_ids:
        raise ValueError("Pick at least one account to post to")
    ids = queue.approve(clip_id, body.account_ids, body.title, body.caption, body.when)
    return {"ok": True, "posts": ids, "clip": _clip_out(db.one("SELECT * FROM clips WHERE id=?", (clip_id,)))}


@app.post("/api/clips/{clip_id}/reject", dependencies=auth)
def reject_clip(clip_id: int):
    queue.reject(clip_id)
    return {"ok": True}


@app.post("/api/clips/{clip_id}/restore", dependencies=auth)
def restore_clip(clip_id: int):
    db.update("clips", clip_id, status="pending", decided=None)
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


@app.post("/api/posts/{post_id}/retry", dependencies=auth)
def retry_post(post_id: int):
    db.update("posts", post_id, status="scheduled", scheduled_at=time.time(), error=None, attempts=0)
    return {"ok": True}


@app.post("/api/posts/{post_id}/now", dependencies=auth)
def post_now(post_id: int):
    db.update("posts", post_id, scheduled_at=time.time())
    threading.Thread(target=scheduler.tick, daemon=True).start()
    return {"ok": True}


@app.post("/api/posts/{post_id}/reschedule", dependencies=auth)
def reschedule(post_id: int, when: float = Body(..., embed=True)):
    db.update("posts", post_id, scheduled_at=when)
    return {"ok": True}


@app.delete("/api/posts/{post_id}", dependencies=auth)
def cancel_post(post_id: int):
    p = db.one("SELECT * FROM posts WHERE id=?", (post_id,))
    if not p:
        raise HTTPException(404, "Not found")
    if p["status"] not in ("scheduled", "failed"):
        raise ValueError("Only scheduled or failed posts can be removed")
    db.execute("DELETE FROM posts WHERE id=?", (post_id,))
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


class SourceIn(BaseModel):
    url: str
    options: SourceOptions = SourceOptions()
    account_ids: list[int] = []
    auto_approve: bool = False


class SourcePatch(BaseModel):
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
                    auto_approve=int(body.auto_approve), created=time.time())
    db.log(f"Now watching {info['name']} ({info['platform'].title()}).", kind="source", ref=f"source:{sid}")
    s = db.one("SELECT * FROM sources WHERE id=?", (sid,))
    threading.Thread(target=_check_one, args=(sid,), daemon=True).start()
    return _source_out(s)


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
    fields = {}
    if body.options is not None:
        fields["options"] = body.options.model_dump()
    if body.account_ids is not None:
        fields["account_ids"] = body.account_ids
    if body.auto_approve is not None:
        fields["auto_approve"] = int(body.auto_approve)
    if body.enabled is not None:
        fields["enabled"] = int(body.enabled)
    db.update("sources", sid, **fields)
    return _source_out(db.one("SELECT * FROM sources WHERE id=?", (sid,)))


@app.delete("/api/sources/{sid}", dependencies=auth)
def delete_source(sid: int):
    db.execute("DELETE FROM videos WHERE source_id=?", (sid,))
    db.execute("DELETE FROM sources WHERE id=?", (sid,))
    return {"ok": True}


@app.post("/api/sources/{sid}/check", dependencies=auth)
def check_source_now(sid: int):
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
        raise ValueError(f"Add your {name.title()} developer app keys in Settings first.")
    now = time.time()
    for k, (_, ts) in list(_states.items()):
        if now - ts > 900:
            _states.pop(k, None)
    state = secrets.token_urlsafe(24)
    _states[state] = (name, now)
    return {"url": mod.auth_url(state, redirect_uri(name))}


def _page(title: str, msg: str, ok: bool) -> HTMLResponse:
    color = "#2fbf71" if ok else "#ff6b6b"
    return HTMLResponse(f"""<!doctype html><meta name=viewport content="width=device-width,initial-scale=1">
<title>{html.escape(title)}</title>
<body style="font-family:system-ui;background:#000;color:#f3f3f7;display:grid;place-items:center;min-height:90vh;margin:0;padding:16px">
<div style="max-width:420px;text-align:center"><div style="font-size:48px;color:{color}">{'✓' if ok else '!'}</div>
<h2>{html.escape(title)}</h2><p style="color:#9a9aab">{html.escape(msg)}</p>
<p><a href="/#accounts" style="color:#ff8a1f">Back to ZofaxClipping</a></p></div>
<script>setTimeout(()=>{{try{{window.close()}}catch(e){{}}}},{1500 if ok else 60000})</script>""",
                        status_code=200 if ok else 400)


@app.get("/api/oauth/{name}/callback")
def oauth_callback(name: str, state: str = "", code: str = "", error: str = "", error_description: str = ""):
    saved = _states.pop(state, None)
    if not saved or saved[0] != name:
        return _page("Link expired", "Start linking the account again from ZofaxClipping.", False)
    if error or not code:
        return _page("Not linked", error_description or error or "Sign-in was cancelled.", False)
    try:
        acct = platform(name).exchange(code, redirect_uri(name))
    except PlatformError as e:
        return _page("Couldn't link account", str(e), False)
    data = acct.pop("data", {})
    existing = db.one("SELECT * FROM accounts WHERE platform=? AND remote_id=?", (name, acct["remote_id"]))
    if existing:
        db.update("accounts", existing["id"], status="ok", error=None, **acct)
    else:
        db.insert("accounts", platform=name, data=data, status="ok", created=time.time(), **acct)
    db.log(f"Linked {name.title()} account {acct.get('name')}.", kind="account")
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
    db.update("accounts", aid, data=data)
    return {"ok": True}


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
    return {"ok": True}


@app.delete("/api/accounts/{aid}", dependencies=auth)
def delete_account(aid: int):
    db.execute("DELETE FROM posts WHERE account_id=? AND status='scheduled'", (aid,))
    db.execute("DELETE FROM accounts WHERE id=?", (aid,))
    return {"ok": True}


# ---------------------------------------------------------------- stats, activity, settings

@app.get("/api/stats", dependencies=auth)
def get_stats(days: int = Query(30, ge=7, le=365)):
    return stats.report(days)


@app.post("/api/stats/refresh", dependencies=auth)
def refresh_stats():
    threading.Thread(target=scheduler.collect_stats, kwargs={"force": True}, daemon=True).start()
    return {"ok": True}


@app.get("/api/activity", dependencies=auth)
def activity(limit: int = 50, before: int | None = None, level: str | None = None):
    where, args = [], []
    if before:
        where.append("id<?")
        args.append(before)
    if level:
        where.append("level=?")
        args.append(level)
    w = ("WHERE " + " AND ".join(where)) if where else ""
    return db.all(f"SELECT * FROM activity {w} ORDER BY id DESC LIMIT ?", args + [limit])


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
        winstartup.set_enabled(bool(values.pop("start_with_windows")))
    for k in settings.SECRET_KEYS:
        if values.get(k) in (True, None, "********"):
            values.pop(k, None)  # unchanged
    settings.set_many(values)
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
    db.log("Automation resumed." if enabled else "Automation paused.", kind="general")
    return {"enabled": enabled}


@app.post("/api/automation/run", dependencies=auth)
def run_now():
    threading.Thread(target=scheduler.tick, kwargs={"force_sources": True}, daemon=True).start()
    return {"ok": True}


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
