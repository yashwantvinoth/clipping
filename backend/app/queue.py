"""Approval queue and post scheduling."""
import time
from datetime import datetime, timedelta

from . import db, jobs, notify, settings

ACTIVE_POST = ("scheduled", "posting", "processing", "posted")


def build_caption(title: str, hashtags: str | None) -> str:
    tags = (hashtags if hashtags is not None else settings.get("default_hashtags")) or ""
    return f"{title}\n\n{tags}".strip()


def on_job_done(job_id: str) -> None:
    job = jobs.get(job_id)
    if not job:
        return
    opts = job.get("options") or {}
    source = db.one("SELECT * FROM sources WHERE id=?", (opts["source_id"],)) if opts.get("source_id") else None
    sopts = (source or {}).get("options") or {}
    account_ids = (source or {}).get("account_ids") or opts.get("account_ids") or []
    hashtags = sopts.get("hashtags")
    now = time.time()
    new_ids = []
    for c in job["clips"]:
        new_ids.append(db.insert(
            "clips", job_id=job_id, source_id=opts.get("source_id"), video_title=job.get("title"),
            video_url=job.get("url"), idx=c["index"], file=c["video"], thumb=c["thumb"], title=c["title"],
            caption=(f"{c['caption']}\n\n{hashtags}".strip() if hashtags else c["caption"]) if c.get("caption")
            else build_caption(c["title"], hashtags), transcript=c.get("text"), duration=c["duration"],
            score=c.get("score"), start=c["start"], status="pending", account_ids=account_ids, created=now))
    if opts.get("video_id"):
        db.update("videos", opts["video_id"], status="done", updated=now)
    who = f" from {source['name']}" if source else ""
    db.log(f"{len(new_ids)} new clips{who} are ready for review: “{job.get('title')}”.", kind="clip",
           ref=f"job:{job_id}", platform=(source or {}).get("platform"))
    if new_ids and not (source and source.get("auto_approve") and account_ids):
        notify.notify("clips_ready", f"{len(new_ids)} new clip{'s' if len(new_ids) != 1 else ''} to review",
                      f"From “{job.get('title') or 'a video'}”{who}.", "#queue")
    if source and source.get("auto_approve") and account_ids:
        for cid in new_ids:
            approve(cid, account_ids)


def on_job_failed(job_id: str, error: str) -> None:
    job = jobs.get(job_id) or {}
    opts = job.get("options") or {}
    if opts.get("video_id"):
        db.update("videos", opts["video_id"], status="error", note=error[:300], updated=time.time())
    db.log(f"Clipping failed for “{job.get('title') or job.get('url')}”: {error}", level="error", kind="job",
           ref=f"job:{job_id}")
    notify.notify("problems", "Clipping failed", f"“{job.get('title') or job.get('url')}”: {error[:150]}", "#clip")


def _local(ts: float) -> datetime:
    return datetime.fromtimestamp(ts)


def next_slot(account: dict, after: float | None = None) -> float:
    gap = max(int(settings.get("posting_gap_minutes")), 0) * 60
    start_h = int(settings.get("posting_start_hour")) % 24
    end_h = int(settings.get("posting_end_hour")) % 25 or 24
    cap = int(settings.get(f"daily_cap_{account['platform']}") or 0)
    last = db.scalar(
        f"SELECT MAX(COALESCE(posted_at, scheduled_at)) FROM posts WHERE account_id=? AND status IN "
        f"({','.join('?' * len(ACTIVE_POST))})", (account["id"], *ACTIVE_POST)) or 0
    t = max(after or time.time(), last + gap)
    for _ in range(400):
        dt = _local(t)
        if end_h > start_h:
            if dt.hour < start_h:
                t = dt.replace(hour=start_h, minute=0, second=0, microsecond=0).timestamp()
                continue
            if dt.hour >= end_h:
                t = (dt + timedelta(days=1)).replace(hour=start_h, minute=0, second=0, microsecond=0).timestamp()
                continue
        if cap:
            day0 = dt.replace(hour=0, minute=0, second=0, microsecond=0)
            n = db.scalar(
                f"SELECT COUNT(*) FROM posts WHERE account_id=? AND status IN ({','.join('?' * len(ACTIVE_POST))}) "
                f"AND COALESCE(posted_at, scheduled_at) >= ? AND COALESCE(posted_at, scheduled_at) < ?",
                (account["id"], *ACTIVE_POST, day0.timestamp(), (day0 + timedelta(days=1)).timestamp()))
            if n >= cap:
                t = (day0 + timedelta(days=1)).replace(hour=start_h if end_h > start_h else 0).timestamp()
                continue
        return t
    return t


def approve(clip_id: int, account_ids: list[int], title: str | None = None, caption: str | None = None,
            when: float | None = None, actor: str = "system") -> list[int]:
    clip = db.one("SELECT * FROM clips WHERE id=?", (clip_id,))
    if not clip:
        raise ValueError("Clip not found")
    fields = {"status": "approved", "decided": time.time(), "account_ids": account_ids}
    if title is not None:
        fields["title"] = title.strip()
    if caption is not None:
        fields["caption"] = caption.strip()
    db.update("clips", clip_id, **fields)
    post_ids = []
    for aid in account_ids:
        acct = db.one("SELECT * FROM accounts WHERE id=?", (aid,))
        if not acct:
            continue
        if db.scalar("SELECT 1 FROM posts WHERE clip_id=? AND account_id=? AND status!='failed'", (clip_id, aid)):
            continue
        at = when if when else next_slot(acct)
        post_ids.append(db.insert("posts", clip_id=clip_id, account_id=aid, platform=acct["platform"],
                                  status="scheduled", scheduled_at=at))
        when_txt = time.strftime("%a %d %b %H:%M", time.localtime(at))
        db.log(f"Scheduled “{fields.get('title') or clip['title']}” for {acct['name']} on {db.pname(acct['platform'])} at {when_txt}"
               f"{' (auto-approved)' if actor == 'system' else ''}.", kind="post", actor=actor, platform=acct["platform"],
               ref=f"clip:{clip_id}")
    return post_ids


def reject(clip_id: int, actor: str = "you") -> None:
    clip = db.one("SELECT title FROM clips WHERE id=?", (clip_id,)) or {}
    db.update("clips", clip_id, status="rejected", decided=time.time())
    db.log(f"Rejected clip “{clip.get('title')}”.", kind="clip", actor=actor, ref=f"clip:{clip_id}")
    db.execute("DELETE FROM posts WHERE clip_id=? AND status='scheduled'", (clip_id,))


def delete_job_clips(job_id: str) -> None:
    ids = [r["id"] for r in db.all("SELECT id FROM clips WHERE job_id=?", (job_id,))]
    for cid in ids:
        db.execute("DELETE FROM posts WHERE clip_id=? AND status='scheduled'", (cid,))
    db.execute("DELETE FROM clips WHERE job_id=? AND id NOT IN (SELECT clip_id FROM posts)", (job_id,))
