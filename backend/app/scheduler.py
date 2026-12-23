"""Background automation: watch sources, post on schedule, keep tokens fresh, collect stats."""
import threading
import time
import traceback

from . import db, jobs, notify, settings, sources, storage, updater
from .platforms import get as platform
from .platforms.base import PlatformError

TICK = 30
STATS_EVERY = 3 * 3600
PROFILE_EVERY = 6 * 3600
MAX_ATTEMPTS = 3

_last = {"stats": 0.0, "profiles": 0.0, "cleanup": 0.0, "updater": 0.0, "app_update": 0.0}
_stop = threading.Event()
_thread: threading.Thread | None = None
_lock = threading.Lock()  # one automation pass at a time
status = {"running": False, "last_tick": None, "last_error": None}


def fresh(account: dict) -> dict:
    """Return the account with a valid access token, refreshing it if needed."""
    exp = account.get("expires_at") or 0
    margin = 7 * 86400 if account["platform"] == "instagram" else 300
    if exp and exp - time.time() < margin:
        try:
            upd = platform(account["platform"]).refresh(account)
        except PlatformError as e:
            if exp < time.time():
                db.update("accounts", account["id"], status="reauth", error=str(e))
                db.log(f"{account['name']} ({db.pname(account['platform'])}) needs re-linking: {e}", level="error",
                       kind="account", platform=account["platform"], ref=f"account:{account['id']}")
                notify.notify("problems", "Account needs re-linking",
                              f"{account['name']} on {db.pname(account['platform'])}. Posts to it will fail until you re-link.",
                              "#accounts")
                raise PlatformError(f"{account['name']}: access expired. Re-link this account.", auth=True,
                                    retry=False) from e
            return account
        db.update("accounts", account["id"], status="ok", error=None, **upd)
        db.log(f"Renewed access for {account['name']} ({db.pname(account['platform'])}).", kind="account",
               platform=account["platform"], ref=f"account:{account['id']}")
        account = {**account, **upd}
    return account


def _fail(post: dict, account: dict, e: Exception) -> None:
    attempts = (post.get("attempts") or 0) + 1
    retry = isinstance(e, PlatformError) and e.retry and attempts < MAX_ATTEMPTS
    if isinstance(e, PlatformError) and e.auth:
        db.update("accounts", account["id"], status="reauth", error=str(e))
        retry = False
    if not isinstance(e, PlatformError):
        retry = attempts < MAX_ATTEMPTS
    if retry:
        db.update("posts", post["id"], status="scheduled", attempts=attempts, error=str(e)[:500],
                  scheduled_at=time.time() + 900 * attempts)
        db.log(f"Posting to {account['name']} ({account['platform']}) hit a problem, will retry: {e}",
               level="warn", kind="post", ref=f"post:{post['id']}", platform=account["platform"])
    else:
        db.update("posts", post["id"], status="failed", attempts=attempts, error=str(e)[:500])
        db.log(f"Couldn't post to {account['name']} ({account['platform']}): {e}", level="error", kind="post",
               ref=f"post:{post['id']}", platform=account["platform"])
        notify.notify("problems", "Post failed", f"{account['name']} ({db.pname(account['platform'])}): {str(e)[:150]}",
                      "#queue?tab=failed")


EARLY_MIN = 20 * 60  # an early upload needs at least this long before its time; closer than that, post normally
EARLY_MAX = 6 * 86400


def _early(account_id: int) -> bool:
    from . import autopilot
    try:
        return bool(autopilot.cfg(account_id).get("early_upload"))
    except Exception:  # noqa: BLE001  (not a YouTube channel)
        return False


def post_due() -> None:
    now = time.time()
    due = db.all("SELECT * FROM posts WHERE status='scheduled' AND scheduled_at<=? ORDER BY scheduled_at LIMIT 5", (now,))
    # Early upload: send YouTube videos ahead of time, set to go public at their time, so the PC can be off then.
    ahead = db.all("SELECT * FROM posts WHERE status='scheduled' AND platform='youtube' AND scheduled_at>? AND scheduled_at<? "
                   "ORDER BY scheduled_at LIMIT 20", (now + EARLY_MIN, now + EARLY_MAX))
    due += [p for p in ahead if _early(p["account_id"])][:3]
    for post in due:
        early = post["scheduled_at"] > now + EARLY_MIN / 2
        account = db.one("SELECT * FROM accounts WHERE id=?", (post["account_id"],))
        clip = db.one("SELECT * FROM clips WHERE id=?", (post["clip_id"],))
        if not account or not clip:
            db.update("posts", post["id"], status="failed", error="Account or clip was removed")
            continue
        path = jobs.job_dir(clip["job_id"]) / clip["file"]
        if not path.is_file():
            db.update("posts", post["id"], status="failed", error="Clip file is missing (was it deleted?)")
            continue
        db.update("posts", post["id"], status="posting")
        db.log(f"Uploading “{clip['title']}” to {account['name']} on {db.pname(account['platform'])}…", kind="post",
               ref=f"post:{post['id']}", platform=account["platform"])
        try:
            account = fresh(account)
            plat = platform(account["platform"])
            if early:
                res = plat.upload(account, path, clip["title"] or "", clip["caption"] or "", publish_at=post["scheduled_at"])
            else:
                res = plat.upload(account, path, clip["title"] or "", clip["caption"] or "")
        except Exception as e:  # noqa: BLE001
            traceback.print_exc()
            _fail(post, account, e)
            continue
        res.setdefault("status", "posted")
        if res["status"] == "posted":
            res["posted_at"] = post["scheduled_at"] if early and res.get("privacy") == "scheduled" else time.time()
        db.update("posts", post["id"], error=None, **{k: v for k, v in res.items()
                                                      if k in ("status", "remote_id", "publish_id", "url",
                                                               "privacy", "posted_at")})
        if res["status"] == "posted":
            _log_posted(post["id"])


def _log_posted(post_id: int) -> None:
    p = db.one("SELECT p.*, a.name AS account_name, c.title FROM posts p JOIN accounts a ON a.id=p.account_id "
               "JOIN clips c ON c.id=p.clip_id WHERE p.id=?", (post_id,))
    note = ""
    if p["privacy"] in ("private", "SELF_ONLY"):
        note = " (posted as private: the platform hasn't approved your developer app yet)"
    elif p["privacy"] == "draft":
        note = " (sent to your TikTok drafts: open TikTok to post it)"
    if p["privacy"] == "scheduled":
        at = time.strftime("%a %H:%M", time.localtime(p["scheduled_at"]))
        db.log(f"Uploaded “{p['title']}” early to {p['account_name']}: YouTube makes it public at {at}, even if this PC "
               "is off then.", kind="post", ref=f"post:{post_id}", platform=p["platform"],
               detail={"url": p["url"], "privacy": p["privacy"]})
        return
    db.log(f"Posted “{p['title']}” to {p['account_name']} on {db.pname(p['platform'])}{note}.", kind="post",
           ref=f"post:{post_id}", platform=p["platform"], detail={"url": p["url"], "privacy": p["privacy"]})
    notify.notify("posted", f"Posted to {db.pname(p['platform'])}", f"“{p['title']}” on {p['account_name']}{note}.",
                  "#queue?tab=posted")


def poll_processing() -> None:
    for post in db.all("SELECT * FROM posts WHERE status='processing'"):
        account = db.one("SELECT * FROM accounts WHERE id=?", (post["account_id"],))
        if not account:
            db.update("posts", post["id"], status="failed", error="Account was removed")
            continue
        try:
            account = fresh(account)
            res = platform(account["platform"]).poll(account, post)
        except PlatformError as e:
            if e.retry and time.time() - (post["scheduled_at"] or 0) < 6 * 3600:
                continue
            db.update("posts", post["id"], status="failed", error=str(e)[:500])
            db.log(f"Posting to {account['name']} failed: {e}", level="error", kind="post", ref=f"post:{post['id']}")
            continue
        except Exception:  # noqa: BLE001
            traceback.print_exc()
            continue
        if res.get("status") == "posted":
            res["posted_at"] = time.time()
            db.update("posts", post["id"], **res)
            _log_posted(post["id"])
        elif time.time() - (post["scheduled_at"] or 0) > 24 * 3600:
            db.update("posts", post["id"], status="failed", error="The platform never finished processing the video")


def check_sources(force: bool = False) -> None:
    poll = max(int(settings.get("poll_minutes")), 2) * 60
    now = time.time()
    for s in db.all("SELECT * FROM sources WHERE enabled=1"):
        if not force and s["last_checked"] and now - s["last_checked"] < poll:
            continue
        try:
            sources.check_source(s)
            db.update("sources", s["id"], last_checked=time.time(), last_error=None)
        except Exception as e:  # noqa: BLE001
            traceback.print_exc()
            if s.get("last_error") != str(e)[:300]:
                db.log(f"Couldn't check {s['name']} for new videos: {e}", level="warn", kind="source",
                       platform=s["platform"], ref=f"source:{s['id']}")
            db.update("sources", s["id"], last_checked=time.time(), last_error=str(e)[:300])


def mark_deleted(post_id: int, actor: str = "you") -> None:
    """The post no longer exists on the platform: drop it from the Posted list and stats."""
    p = db.one("SELECT p.*, a.name AS account_name, c.title FROM posts p JOIN accounts a ON a.id=p.account_id "
               "JOIN clips c ON c.id=p.clip_id WHERE p.id=?", (post_id,))
    if not p or p["status"] == "deleted":
        return
    db.update("posts", post_id, status="deleted")
    how = "Marked" if actor == "you" else "Noticed"
    db.log(f"{how} “{p['title']}” as deleted from {p['account_name']} on {db.pname(p['platform'])}"
           f"{'' if actor == 'you' else ' (it no longer exists there)'}; it's removed from your lists and stats.",
           kind="post", actor=actor, platform=p["platform"], ref=f"post:{post_id}")


def refresh_tokens() -> None:
    for a in db.all("SELECT * FROM accounts WHERE status!='reauth'"):
        try:
            fresh(a)
        except Exception:  # noqa: BLE001
            pass


def collect_stats(force: bool = False) -> None:
    now = time.time()
    if force or now - _last["stats"] > STATS_EVERY:
        _last["stats"] = now
        posts = db.all("SELECT * FROM posts WHERE status='posted' AND remote_id IS NOT NULL AND posted_at>?",
                       (now - 90 * 86400,))
        by_acct: dict[int, list] = {}
        for p in posts:
            by_acct.setdefault(p["account_id"], []).append(p)
        for aid, ps in by_acct.items():
            a = db.one("SELECT * FROM accounts WHERE id=?", (aid,))
            if not a or a["status"] == "reauth":
                continue
            try:
                a = fresh(a)
                res = platform(a["platform"]).stats(a, ps)
            except Exception as e:  # noqa: BLE001
                db.log(f"Couldn't read stats for {a['name']}: {e}", level="warn", kind="stats", platform=a["platform"])
                continue
            for pid, s in list(res.items()):
                if s.get("deleted"):
                    mark_deleted(pid, actor="system")
                    res.pop(pid)
                    continue
                privacy = s.pop("privacy", None)
                db.update("posts", pid, stats_at=now, **s, **({"privacy": privacy} if privacy else {}))
                db.insert("stats", post_id=pid, at=now, **s)
            ret = getattr(platform(a["platform"]), "retention", None)
            if ret:
                try:
                    for pid, r in ret(a, [p for p in ps if p["id"] in res]).items():
                        db.update("posts", pid, **r)
                except Exception as e:  # noqa: BLE001  (analytics can lag or be unavailable)
                    print(f"retention stats unavailable for {a['name']}: {e}", flush=True)
            if res:
                db.log(f"Updated stats for {len(res)} posts on {a['name']} ({db.pname(a['platform'])}).", kind="stats",
                       platform=a["platform"], ref=f"account:{a['id']}")
    if force or now - _last["profiles"] > PROFILE_EVERY:
        _last["profiles"] = now
        for a in db.all("SELECT * FROM accounts WHERE status!='reauth'"):
            try:
                a = fresh(a)
                prof = platform(a["platform"]).profile(a)
            except Exception:  # noqa: BLE001
                continue
            data = a.get("data") or {}
            mon = getattr(platform(a["platform"]), "monetization", None)
            if mon:
                try:
                    data["monetization"] = mon(a)
                except Exception as e:  # noqa: BLE001  (e.g. account linked before analytics access was added)
                    data.pop("monetization", None)
                    print(f"monetization stats unavailable for {a['name']}: {e}", flush=True)
            try:
                data = notify.check_milestones({**a, "followers": prof.get("followers"), "data": data})
            except Exception:  # noqa: BLE001
                traceback.print_exc()
            db.update("accounts", a["id"], name=prof.get("name") or a["name"], avatar=prof.get("avatar") or a["avatar"],
                      followers=prof.get("followers"), data=data)
            if prof.get("followers") is not None:
                db.insert("account_stats", account_id=a["id"], at=now, followers=prof["followers"])


def housekeeping() -> None:
    now = time.time()
    if now - _last["cleanup"] > 6 * 3600:
        _last["cleanup"] = now
        days = int(settings.get("keep_days") or 0)
        if days > 0:
            storage.cleanup(days)
    if now - _last["app_update"] > 30 * 60:
        _last["app_update"] = now
        try:
            from . import appupdate
            appupdate.auto_tick()
        except Exception as e:  # noqa: BLE001
            print(f"app update check failed: {e}", flush=True)
    if settings.get("auto_update_downloader") and now - _last["updater"] > 24 * 3600:
        _last["updater"] = now
        try:
            updater.check(update=True)
        except Exception as e:  # noqa: BLE001
            print(f"downloader update check failed: {e}", flush=True)


def run_autopilot() -> None:
    from . import autopilot
    autopilot.tick()


def tick(force_sources: bool = False) -> None:
    with _lock:
        status["last_tick"] = time.time()
        steps = [refresh_tokens, poll_processing, collect_stats, housekeeping]
        if settings.get("automation_enabled"):
            steps = [run_autopilot, post_due] + steps
            if settings.get("channel_clipping"):  # the old "clip a channel's uploads" mode
                steps.insert(0, lambda: check_sources(force_sources))
        for step in steps:
            try:
                step()
            except Exception as e:  # noqa: BLE001
                traceback.print_exc()
                status["last_error"] = str(e)


def _loop() -> None:
    status["running"] = True
    time.sleep(3)
    while not _stop.is_set():
        tick()
        _stop.wait(TICK)
    status["running"] = False


def start() -> None:
    global _thread
    if _thread and _thread.is_alive():
        return
    _stop.clear()
    _thread = threading.Thread(target=_loop, name="scheduler", daemon=True)
    _thread.start()


def stop() -> None:
    _stop.set()
