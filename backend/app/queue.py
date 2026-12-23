"""Approval queue and post scheduling."""
import time
from datetime import datetime, timedelta

from . import db, jobs, notify, settings

ACTIVE_POST = ("scheduled", "posting", "processing", "posted")


def credit_line(name: str | None, url: str | None) -> str:
    if not name or not settings.get("credit_in_caption"):
        return ""
    line = (settings.get("credit_template") or "🎥 Credit: {creator}").replace("{creator}", name)
    if url and settings.get("credit_link"):
        line += f"\n{url}"
    return line


def build_caption(title: str, hashtags: str | None, credit: str = "") -> str:
    tags = (hashtags if hashtags is not None else settings.get("default_hashtags")) or ""
    return "\n\n".join(p for p in (title, credit, tags) if p).strip()


def on_job_done(job_id: str) -> None:
    job = jobs.get(job_id)
    if not job:
        return
    opts = job.get("options") or {}
    if opts.get("kind") == "ap_gather":
        # Clips gathered for an autopilot topic: render the ranking video.
        from . import autopilot
        try:
            autopilot.on_gather_done(job)
        except Exception as e:  # noqa: BLE001
            autopilot.on_failed(job, str(e))
            db.log(f"Couldn't start the ranking video for “{job.get('title')}”: {e}", level="error", kind="job",
                   ref=f"job:{job_id}")
        return
    if opts.get("ranking_auto"):
        # Raw clips for an automatic ranking: turn them into the ranking video instead of sending them to Review.
        from . import ranking
        rj = ranking.start_auto(job)
        if opts.get("video_id"):
            db.update("videos", opts["video_id"], status="done", updated=time.time())
        if rj:
            db.log(f"Clipped “{job.get('title')}” and started its Top {len(rj['options']['spec']['segments'])} ranking video.",
                   kind="clip", ref=f"job:{rj['id']}")
        return
    source = db.one("SELECT * FROM sources WHERE id=?", (opts["source_id"],)) if opts.get("source_id") else None
    sopts = (source or {}).get("options") or {}
    account_ids = (source or {}).get("account_ids") or opts.get("account_ids") or []
    hashtags = sopts.get("hashtags") or opts.get("hashtags")
    credit = credit_line(job.get("credit_name"), job.get("credit_url"))
    if any(c.get("layout") == "ranking" for c in job.get("clips") or []):
        credit = ""  # rankings already list every clip's creator and link in their caption
    now = time.time()
    new_ids = []
    for c in job["clips"]:
        new_ids.append(db.insert(
            "clips", job_id=job_id, source_id=opts.get("source_id"), video_title=job.get("title"),
            video_url=job.get("url"), idx=c["index"], file=c["video"], thumb=c["thumb"], title=c["title"],
            caption=("\n\n".join(p for p in (c["caption"], credit, hashtags) if p)) if c.get("caption")
            else build_caption(c["title"], hashtags, credit), transcript=c.get("text"),
            credit_name=job.get("credit_name"), credit_url=job.get("credit_url"), duration=c["duration"],
            score=c.get("score"), start=c["start"], status="pending", account_ids=account_ids, created=now))
    if opts.get("video_id"):
        db.update("videos", opts["video_id"], status="done", updated=now)
    if opts.get("topic_id"):
        from . import autopilot
        autopilot.on_ranking_done(job, new_ids)
    if opts.get("replaces_clip"):
        db.update("clips", opts["replaces_clip"], status="rejected", decided=now)
        db.execute("DELETE FROM posts WHERE clip_id=? AND status='scheduled'", (opts["replaces_clip"],))
    who = f" from {source['name']}" if source else ""
    db.log(f"{len(new_ids)} new clips{who} are ready for review: “{job.get('title')}”.", kind="clip",
           ref=f"job:{job_id}", platform=(source or {}).get("platform"))
    auto = bool(account_ids) and ((source and source.get("auto_approve")) or (not source and opts.get("auto_post")))
    if new_ids and not auto:
        notify.notify("clips_ready", f"{len(new_ids)} new clip{'s' if len(new_ids) != 1 else ''} to review",
                      f"From “{job.get('title') or 'a video'}”{who}.", "#queue")
    if auto:
        # Best clips get the earliest (best) slots.
        ranked = sorted(new_ids, key=lambda i: -(db.scalar("SELECT COALESCE(score,0) FROM clips WHERE id=?", (i,)) or 0))
        for cid in ranked:
            approve(cid, account_ids)


def on_job_failed(job_id: str, error: str) -> None:
    job = jobs.get(job_id) or {}
    opts = job.get("options") or {}
    if opts.get("video_id"):
        db.update("videos", opts["video_id"], status="error", note=error[:300], updated=time.time())
    if opts.get("topic_id"):
        from . import autopilot
        autopilot.on_failed(job, error)
    db.log(f"Clipping failed for “{job.get('title') or job.get('url')}”: {error}", level="error", kind="job",
           ref=f"job:{job_id}")
    notify.notify("problems", "Clipping failed", f"“{job.get('title') or job.get('url')}”: {error[:150]}", "#home")


def _local(ts: float) -> datetime:
    return datetime.fromtimestamp(ts)


# Typical strong posting hours (local time) per platform, used until there are enough of your own stats.
DEFAULT_HOURS = {
    "tiktok": [7, 10, 13, 16, 19, 21],
    "youtube": [11, 14, 17, 19, 21],
    "instagram": [8, 11, 13, 17, 19, 21],
}
LEARN_AFTER_POSTS = 12


def best_hours(account: dict) -> tuple[list[int], str]:
    """Hours to post at for this account: learned from its own stats once there's enough data."""
    defaults = DEFAULT_HOURS.get(account["platform"], [9, 12, 15, 18, 21])
    rows = db.all("SELECT posted_at, views FROM posts WHERE account_id=? AND status='posted' AND posted_at<?",
                  (account["id"], time.time() - 2 * 86400))  # give views 2 days to settle
    if len(rows) < LEARN_AFTER_POSTS:
        return sorted(defaults), "typical"
    by_hour: dict[int, list[int]] = {}
    for r in rows:
        by_hour.setdefault(_local(r["posted_at"]).hour, []).append(r["views"] or 0)
    ranked = sorted((h for h, v in by_hour.items() if len(v) >= 2), key=lambda h: -sum(by_hour[h]) / len(by_hour[h]))
    want = max(int(settings.get(f"daily_cap_{account['platform']}") or 0), 4)
    hours = ranked[:want]
    for h in defaults:  # keep trying some new hours too, so the schedule keeps learning
        if len(hours) >= want + 1:
            break
        if h not in hours:
            hours.append(h)
    return sorted(hours), "learned"


def _smart_slot(account: dict, after: float, gap: int, cap: int) -> float | None:
    hours, _ = best_hours(account)
    jitter = (account["id"] * 7) % 20  # minutes past the hour, so accounts don't all post at :00
    start = _local(after).replace(hour=0, minute=0, second=0, microsecond=0)
    busy = [r["t"] for r in db.all(
        f"SELECT COALESCE(posted_at, scheduled_at) AS t FROM posts WHERE account_id=? AND status IN "
        f"({','.join('?' * len(ACTIVE_POST))}) AND COALESCE(posted_at, scheduled_at) > ?",
        (account["id"], *ACTIVE_POST, after - 86400 * 2))]
    for d in range(120):
        day = start + timedelta(days=d)
        day_end = (day + timedelta(days=1)).timestamp()
        if cap and sum(1 for t in busy if day.timestamp() <= t < day_end) >= cap:
            continue
        for hr in hours:
            cand = day.replace(hour=hr, minute=jitter).timestamp()
            if cand < after or any(abs(t - cand) < max(gap, 1) for t in busy):
                continue
            return cand
    return None


def _fixed_slot(account: dict, times: list[str], after: float) -> float:
    """The next of a channel's chosen posting times ("HH:MM", the PC's clock) that has no post yet."""
    busy = [r["t"] for r in db.all(
        f"SELECT COALESCE(posted_at, scheduled_at) AS t FROM posts WHERE account_id=? AND status IN "
        f"({','.join('?' * len(ACTIVE_POST))}) AND COALESCE(posted_at, scheduled_at) > ?",
        (account["id"], *ACTIVE_POST, after - 3600))]
    start = _local(after).replace(hour=0, minute=0, second=0, microsecond=0)
    for d in range(400):
        day = start + timedelta(days=d)
        for hm in times:
            h, m = (int(x) for x in hm.split(":"))
            cand = day.replace(hour=h, minute=m).timestamp()
            if cand >= after and not any(abs(t - cand) < 60 for t in busy):
                return cand
    return after


def next_slot(account: dict, after: float | None = None) -> float:
    if account.get("platform") == "youtube":
        from . import autopilot
        times = autopilot.cfg(account["id"])["post_times"]
        if times:  # the channel's own posting times win over the general schedule
            return _fixed_slot(account, times, max(after or time.time(), time.time() + 60))
    gap = max(int(settings.get("posting_gap_minutes")), 0) * 60
    if settings.get("smart_schedule"):
        cap = int(settings.get(f"daily_cap_{account['platform']}") or 0)
        t = _smart_slot(account, max(after or time.time(), time.time()), gap, cap)
        if t:
            return t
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
        if (actor == "system" and acct["platform"] == "tiktok" and settings.get("tiktok_min_60")
                and (clip.get("duration") or 0) < 60):
            db.log(f"Didn't auto-post “{clip['title']}” to {acct['name']} on TikTok: it's under 1 minute, and TikTok's "
                   f"Creator Rewards only pays for longer videos. (Change this in Settings → Posting schedule.)",
                   kind="post", platform="tiktok", ref=f"clip:{clip_id}")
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
