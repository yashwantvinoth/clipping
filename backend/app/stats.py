"""Numbers for the dashboard."""
import time
from datetime import datetime

from . import db


def _day(ts: float) -> str:
    return datetime.fromtimestamp(ts).strftime("%Y-%m-%d")


def overview() -> dict:
    now = time.time()
    week = now - 7 * 86400
    return {
        "pending_clips": db.scalar("SELECT COUNT(*) FROM clips WHERE status='pending'"),
        "scheduled_posts": db.scalar("SELECT COUNT(*) FROM posts WHERE status IN ('scheduled','posting','processing')"),
        "failed_posts": db.scalar("SELECT COUNT(*) FROM posts WHERE status='failed' AND scheduled_at>?", (week,)),
        "posted_week": db.scalar("SELECT COUNT(*) FROM posts WHERE status='posted' AND posted_at>?", (week,)),
        "sources": db.scalar("SELECT COUNT(*) FROM sources WHERE enabled=1"),
        "accounts": db.scalar("SELECT COUNT(*) FROM accounts"),
        "accounts_need_attention": db.scalar("SELECT COUNT(*) FROM accounts WHERE status='reauth'"),
        "total_views": db.scalar("SELECT COALESCE(SUM(views),0) FROM posts WHERE status='posted'"),
        "total_likes": db.scalar("SELECT COALESCE(SUM(likes),0) FROM posts WHERE status='posted'"),
        "followers": db.scalar("SELECT COALESCE(SUM(followers),0) FROM accounts"),
    }


def report(days: int = 30) -> dict:
    now = time.time()
    since = now - days * 86400
    posts = db.all(
        "SELECT p.*, c.title, c.thumb, c.job_id, c.source_id, a.name AS account_name, a.avatar AS account_avatar "
        "FROM posts p JOIN clips c ON c.id=p.clip_id JOIN accounts a ON a.id=p.account_id "
        "WHERE p.status='posted'")

    # Totals by platform (all time) and for posts in the period.
    platforms: dict[str, dict] = {}
    for p in posts:
        t = platforms.setdefault(p["platform"], {"posts": 0, "views": 0, "likes": 0, "comments": 0, "shares": 0})
        t["posts"] += 1
        for k in ("views", "likes", "comments", "shares"):
            t[k] += p[k] or 0

    # Daily views gained, from stats snapshots (cumulative per post -> daily deltas).
    day_keys = [_day(since + i * 86400) for i in range(days + 1)]
    day_keys = sorted(set(day_keys) | {_day(now)})[-(days + 1):]
    snaps = db.all("SELECT post_id, at, views FROM stats ORDER BY at")
    platform_of = {p["id"]: p["platform"] for p in posts}
    latest_by_day: dict[int, dict[str, int]] = {}
    for s in snaps:
        latest_by_day.setdefault(s["post_id"], {})[_day(s["at"])] = s["views"] or 0
    series = {k: {"date": k, "views": 0, "youtube": 0, "tiktok": 0, "instagram": 0} for k in day_keys}
    for pid, by_day in latest_by_day.items():
        plat = platform_of.get(pid)
        if not plat:
            continue
        prev = 0
        for d in sorted(by_day):
            gain = max(by_day[d] - prev, 0)
            prev = by_day[d]
            if d in series:
                series[d]["views"] += gain
                series[d][plat] += gain

    top = sorted(posts, key=lambda p: p["views"] or 0, reverse=True)[:10]
    for p in top:
        p["thumb_url"] = f"/files/{p['job_id']}/{p['thumb']}" if p.get("thumb") else None

    by_source: dict = {}
    names = {s["id"]: s["name"] for s in db.all("SELECT id, name FROM sources")}
    for p in posts:
        key = p["source_id"] or 0
        b = by_source.setdefault(key, {"source_id": key, "name": names.get(key, "Manual clips"), "posts": 0,
                                       "views": 0, "likes": 0})
        b["posts"] += 1
        b["views"] += p["views"] or 0
        b["likes"] += p["likes"] or 0
    for b in by_source.values():
        b["avg_views"] = round(b["views"] / b["posts"]) if b["posts"] else 0

    accounts = db.all("SELECT id, platform, name, handle, avatar, followers FROM accounts ORDER BY platform, name")
    for a in accounts:
        hist = db.all("SELECT at, followers FROM account_stats WHERE account_id=? AND at>? ORDER BY at",
                      (a["id"], since))
        a["followers_history"] = [{"date": _day(h["at"]), "followers": h["followers"]} for h in hist]
        first = hist[0]["followers"] if hist else a["followers"]
        a["followers_gained"] = (a["followers"] or 0) - (first or 0)
        a["posts"] = sum(1 for p in posts if p["account_id"] == a["id"])
        a["views"] = sum(p["views"] or 0 for p in posts if p["account_id"] == a["id"])

    # Best time to post: average views by the hour (local time) clips were posted.
    by_hour = {h: [] for h in range(24)}
    for p in posts:
        if p["posted_at"]:
            by_hour[datetime.fromtimestamp(p["posted_at"]).hour].append(p["views"] or 0)
    hours = [{"hour": h, "posts": len(v), "avg_views": round(sum(v) / len(v)) if v else 0} for h, v in by_hour.items()]
    overall = (sum(p["views"] or 0 for p in posts) / len(posts)) if posts else 0
    best = sorted([x for x in hours if x["posts"] >= 2], key=lambda x: -x["avg_views"])[:3]
    for b in best:
        b["vs_avg"] = round(b["avg_views"] / overall, 1) if overall else None

    period_views = sum(d["views"] for d in series.values())
    return {
        "days": days,
        "period_views": period_views,
        "posts_in_period": sum(1 for p in posts if (p["posted_at"] or 0) >= since),
        "platforms": platforms,
        "daily": list(series.values()),
        "top": [{k: p.get(k) for k in ("id", "title", "platform", "account_name", "views", "likes", "comments",
                                         "shares", "url", "posted_at", "thumb_url")} for p in top],
        "sources": sorted(by_source.values(), key=lambda b: -b["views"]),
        "accounts": accounts,
        "hours": hours,
        "best_hours": best,
    }


