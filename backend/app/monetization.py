"""Monetization tracking: progress toward each platform's program, earnings and tips.

Thresholds are the publicly stated requirements at the time of writing. Platforms change
them, so each program links to its official page and the UI says to double-check there.
"""
import time

from . import db, settings

DAY = 86400

PROGRAMS = {
    "youtube": [
        {
            "id": "ypp_fan", "name": "YouTube Partner Program: early access",
            "unlocks": "Channel memberships, Super Thanks/Chat/Stickers, YouTube Shopping",
            "url": "https://support.google.com/youtube/answer/72851",
            "requirements": [
                {"metric": "followers", "label": "Subscribers", "target": 500},
                {"metric": "uploads_90d", "label": "Public uploads (last 90 days)", "target": 3},
                {"any": [
                    {"metric": "watch_hours_365d", "label": "Long-video watch hours (12 months)", "target": 3000},
                    {"metric": "shorts_views_90d", "label": "Shorts views (90 days)", "target": 3_000_000},
                ]},
            ],
        },
        {
            "id": "ypp_full", "name": "YouTube Partner Program: ad revenue",
            "unlocks": "Ad revenue on Shorts and videos, YouTube Premium revenue",
            "url": "https://support.google.com/youtube/answer/72851",
            "requirements": [
                {"metric": "followers", "label": "Subscribers", "target": 1000},
                {"any": [
                    {"metric": "watch_hours_365d", "label": "Long-video watch hours (12 months)", "target": 4000},
                    {"metric": "shorts_views_90d", "label": "Shorts views (90 days)", "target": 10_000_000},
                ]},
            ],
        },
    ],
    "tiktok": [
        {
            "id": "creator_rewards", "name": "TikTok Creator Rewards Program",
            "unlocks": "Pay for qualified views on original videos longer than 1 minute",
            "url": "https://www.tiktok.com/creators/creator-portal/en-us/getting-paid-to-create/creator-rewards-program/",
            "requirements": [
                {"metric": "followers", "label": "Followers", "target": 10_000},
                {"metric": "views_30d", "label": "Video views (last 30 days)", "target": 100_000},
            ],
            "checks": ["You're 18 or older", "Videos are over 1 minute long", "Content is original, not reposted"],
        },
    ],
    "instagram": [
        {
            "id": "ig_gifts", "name": "Instagram Gifts on Reels",
            "unlocks": "Fans send gifts on your Reels that pay out",
            "url": "https://help.instagram.com/2809018022670418",
            "requirements": [{"metric": "followers", "label": "Followers", "target": 5_000}],
            "checks": ["Professional account", "You're 18 or older", "Check Professional dashboard → Monetization status"],
        },
        {
            "id": "ig_subs", "name": "Instagram Subscriptions",
            "unlocks": "Monthly paid subscriptions from fans",
            "url": "https://help.instagram.com/1045427256209209",
            "requirements": [{"metric": "followers", "label": "Followers", "target": 10_000}],
            "checks": ["Professional account", "You're 18 or older"],
        },
    ],
}

GUIDES = {
    "youtube": [
        "Post Shorts every day. Consistency matters more than any single viral clip.",
        "Add something of your own (commentary, captions, edits, context). YouTube rejects channels "
        "for “reused content” if clips are just re-uploads of other creators' videos.",
        "Stick to one niche per channel so YouTube knows who to show your Shorts to.",
        "Use a strong hook in the first 2 seconds and a title that makes people curious.",
        "Once you hit the thresholds, apply in YouTube Studio → Earn. You'll need an AdSense account, and review takes about a month.",
    ],
    "tiktok": [
        "Creator Rewards only pays for videos over 1 minute. Set the clip length to 45–90s for channels you post to TikTok.",
        "Videos must be original. Add your own captions, edits or commentary so they aren't flagged as unoriginal.",
        "Post 1 to 3 times a day. TikTok rewards frequent posting while you grow.",
        "Watch for your account's “For You” eligibility in TikTok Studio. Avoid music or clips that get muted.",
        "Once eligible, join from TikTok Studio → Creator Rewards.",
    ],
    "instagram": [
        "Use a Creator or Business account (needed for posting and monetization).",
        "Reels with original audio or trending sounds get the most reach.",
        "Check Professional dashboard → Monetization status to see exactly which tools you qualify for.",
        "Brand deals often pay more than platform programs. Fill in your profile on Instagram's creator marketplace.",
    ],
    "campaigns": [
        "Clipping campaigns (e.g. on Whop) pay per 1,000 views with no follower minimum. This is the fastest way to earn while your accounts grow.",
        "Each campaign has rules (which creator, caption tags, minimum views). Follow them exactly or your views won't count.",
        "Add the campaign's creator as a channel in ZofaxClipping and set its “$ per 1,000 views” so earnings show up here.",
    ],
}


def views_gained(account_id: int, days: int) -> int:
    """Views gained in the last `days` on clips this app posted to the account (from stats snapshots)."""
    since = time.time() - days * DAY
    total = 0
    for p in db.all("SELECT id FROM posts WHERE account_id=? AND status='posted'", (account_id,)):
        first = db.one("SELECT views FROM stats WHERE post_id=? AND at<=? ORDER BY at DESC LIMIT 1", (p["id"], since))
        last = db.one("SELECT views FROM stats WHERE post_id=? ORDER BY at DESC LIMIT 1", (p["id"],))
        if last:
            total += max((last["views"] or 0) - ((first or {}).get("views") or 0), 0)
    return total


def account_metrics(a: dict) -> dict:
    now = time.time()
    hist = db.all("SELECT at, followers FROM account_stats WHERE account_id=? AND at>? ORDER BY at", (a["id"], now - 30 * DAY))
    followers = a.get("followers") or 0
    gained = followers - hist[0]["followers"] if hist else 0
    span_days = max((now - hist[0]["at"]) / DAY, 1) if hist else 30
    durations = [r["duration"] for r in db.all(
        "SELECT c.duration FROM posts p JOIN clips c ON c.id=p.clip_id WHERE p.account_id=? AND p.status='posted' "
        "AND p.posted_at>?", (a["id"], now - 30 * DAY)) if r["duration"]]
    m = {
        "followers": followers,
        "followers_per_day": gained / span_days if hist else 0,
        "views_30d": views_gained(a["id"], 30),
        "views_90d": views_gained(a["id"], 90),
        "uploads_90d": db.scalar("SELECT COUNT(*) FROM posts WHERE account_id=? AND status='posted' AND posted_at>? "
                                 "AND COALESCE(privacy,'public') NOT IN ('private','SELF_ONLY','draft')", (a["id"], now - 90 * DAY)),
        "posts_7d": db.scalar("SELECT COUNT(*) FROM posts WHERE account_id=? AND status='posted' AND posted_at>?",
                              (a["id"], now - 7 * DAY)),
        "avg_clip_seconds": round(sum(durations) / len(durations)) if durations else None,
        "source": "estimated",
    }
    m["shorts_views_90d"] = m["views_90d"]
    m["watch_hours_365d"] = 0
    exact = (a.get("data") or {}).get("monetization")
    if exact:
        m.update({k: v for k, v in exact.items() if k in ("shorts_views_90d", "watch_hours_365d", "source", "at")})
    m["views_per_day"] = m["views_30d"] / 30
    return m


def _eta(current: float, target: float, per_day: float) -> int | None:
    if current >= target:
        return 0
    if per_day <= 0:
        return None
    return int((target - current) / per_day) + 1


def _req(r: dict, m: dict) -> dict:
    cur = m.get(r["metric"]) or 0
    rate = {"followers": m["followers_per_day"], "views_30d": m["views_per_day"],
            "shorts_views_90d": m["views_per_day"]}.get(r["metric"], 0)
    # Rolling-window metrics: the ETA assumes today's daily pace keeps up.
    return {"label": r["label"], "metric": r["metric"], "current": cur, "target": r["target"],
            "met": cur >= r["target"], "progress": min(cur / r["target"], 1.0), "eta_days": _eta(cur, r["target"], rate)}


def evaluate(program: dict, m: dict) -> dict:
    items = []
    for r in program["requirements"]:
        if "any" in r:
            opts = [_req(x, m) for x in r["any"]]
            best = max(opts, key=lambda o: o["progress"])
            items.append({"any": opts, "met": any(o["met"] for o in opts), "progress": best["progress"]})
        else:
            items.append(_req(r, m))
    progress = min(i["progress"] for i in items) if items else 0
    etas = [i.get("eta_days") for i in items if "eta_days" in i and not i["met"]]
    etas += [min((o["eta_days"] for o in i["any"] if o["eta_days"] is not None), default=None)
             for i in items if "any" in i and not i["met"]]
    eta = None if any(e is None for e in etas) else (max(etas) if etas else 0)
    return {k: program[k] for k in ("id", "name", "unlocks", "url")} | {
        "checks": program.get("checks", []), "requirements": items, "eligible": all(i["met"] for i in items),
        "progress": round(progress, 4), "eta_days": eta}


def tips(accounts: list[dict]) -> list[dict]:
    out = []
    if not accounts:
        out.append({"level": "info", "text": "Link a YouTube, TikTok or Instagram account to start tracking monetization.", "href": "#accounts"})
    for a in accounts:
        m = a["metrics"]
        if a["platform"] == "tiktok" and m["avg_clip_seconds"] and m["avg_clip_seconds"] < 60:
            out.append({"level": "warn", "text": f"Your TikTok clips on {a['name']} average {m['avg_clip_seconds']}s. Creator Rewards only pays for videos "
                        "over 1 minute, so set clip length to 45–90s for the channels you post there.", "href": "#sources"})
        if m["posts_7d"] < 5:
            out.append({"level": "info", "text": f"{a['name']} ({db.pname(a['platform'])}) got {m['posts_7d']} posts this week. "
                        "Aim for at least one a day; consistent posting is the biggest growth lever.", "href": "#queue"})
        if a["platform"] == "youtube" and m["source"] != "youtube_analytics":
            out.append({"level": "info", "text": f"Re-link {a['name']} on YouTube to get exact watch hours and Shorts views from YouTube Analytics.",
                        "href": "#accounts"})
        if a.get("private_posts"):
            out.append({"level": "warn", "text": f"{a['private_posts']} posts on {a['name']} went up private, so they earn nothing and barely count toward monetization. "
                        "Get your developer app approved (see the setup guide) or make them public manually.", "href": "#accounts"})
    risky = db.all("SELECT name FROM sources WHERE COALESCE(permission,'unknown')='unknown' AND enabled=1 "
                   "AND json_array_length(COALESCE(account_ids,'[]')) > 0")
    if risky:
        names = ", ".join(r["name"] for r in risky[:3]) + ("…" if len(risky) > 3 else "")
        out.append({"level": "warn", "text": f"You're posting clips of {names} without permission recorded. Copyright claims "
                    "can block monetization or get accounts banned. Use creators who allow clipping (like clipping "
                    "campaigns) and mark it on the channel.", "href": "#sources"})
    if not db.scalar("SELECT 1 FROM sources WHERE json_extract(options,'$.campaign_rate') > 0"):
        out.append({"level": "info", "text": "Clipping for a paid campaign? Edit the channel and enter its $ per 1,000 views to track campaign earnings.",
                    "href": "#sources"})
    return out


def campaign_earnings() -> list[dict]:
    rows = []
    now = time.time()
    for s in db.all("SELECT * FROM sources"):
        rate = float((s.get("options") or {}).get("campaign_rate") or 0)
        if rate <= 0:
            continue
        posts = db.all("SELECT p.id, p.views FROM posts p JOIN clips c ON c.id=p.clip_id WHERE c.source_id=? AND p.status='posted'",
                       (s["id"],))
        views = sum(p["views"] or 0 for p in posts)
        v30 = 0
        for p in posts:
            first = db.one("SELECT views FROM stats WHERE post_id=? AND at<=? ORDER BY at DESC LIMIT 1", (p["id"], now - 30 * DAY))
            v30 += max((p["views"] or 0) - ((first or {}).get("views") or 0), 0)
        rows.append({"source_id": s["id"], "name": s["name"], "rate": rate, "views": views, "views_30d": v30,
                     "earned": round(views / 1000 * rate, 2), "earned_30d": round(v30 / 1000 * rate, 2)})
    return rows


def report() -> dict:
    accounts = db.all("SELECT id, platform, name, handle, avatar, followers, status, data FROM accounts ORDER BY platform, name")
    for a in accounts:
        a["private_posts"] = db.scalar("SELECT COUNT(*) FROM posts WHERE account_id=? AND privacy IN ('private','SELF_ONLY')", (a["id"],))
        a["metrics"] = account_metrics(a)
        a["programs"] = [evaluate(p, a["metrics"]) for p in PROGRAMS.get(a["platform"], [])]
        rpm = float(settings.get(f"rpm_{a['platform']}") or 0)
        a["potential_monthly"] = round(a["metrics"]["views_30d"] / 1000 * rpm, 2)
        a.pop("data", None)
    now = time.time()
    month0 = time.mktime(time.localtime()[:2] + (1, 0, 0, 0, 0, 0, -1))
    entries = db.all("SELECT * FROM earnings ORDER BY at DESC, id DESC LIMIT 200")
    campaigns = campaign_earnings()
    return {
        "accounts": accounts,
        "programs": PROGRAMS,
        "guides": GUIDES,
        "tips": tips(accounts),
        "campaigns": campaigns,
        "earnings": entries,
        "totals": {
            "logged_all": round(db.scalar("SELECT COALESCE(SUM(amount),0) FROM earnings") or 0, 2),
            "logged_month": round(db.scalar("SELECT COALESCE(SUM(amount),0) FROM earnings WHERE at>=?", (month0,)) or 0, 2),
            "logged_30d": round(db.scalar("SELECT COALESCE(SUM(amount),0) FROM earnings WHERE at>=?", (now - 30 * DAY,)) or 0, 2),
            "campaign_30d": round(sum(c["earned_30d"] for c in campaigns), 2),
            "potential_monthly": round(sum(a["potential_monthly"] for a in accounts), 2),
            "eligible_programs": sum(1 for a in accounts for p in a["programs"] if p["eligible"]),
            "total_programs": sum(len(a["programs"]) for a in accounts),
        },
        "rpm": {k: settings.get(f"rpm_{k}") for k in ("youtube", "tiktok", "instagram")},
        "currency": settings.get("currency"),
        "note": "Requirements are the platforms' published thresholds and can change. Always confirm in YouTube Studio, "
                "TikTok Studio or Instagram's Professional dashboard.",
    }
