"""Delete everything ZofaxClipping made: its YouTube videos (online), and all clips, videos, topics and history
on this PC. YouTube channels, niches, posting times and settings stay; TikTok/Instagram accounts are unlinked.

TikTok's and Instagram's APIs have no way to delete a post, so their posts are listed in a report for the user to
delete by hand.
"""
import json
import shutil
import threading
import time

from . import config, db, jobs
from .platforms.base import PlatformError

REPORT = config.DATA_DIR / "wipe-report.json"
state = {"running": False, "step": "", "done": 0, "total": 0}
_lock = threading.Lock()


def _posted(platform: str | None = None) -> list[dict]:
    where = "AND p.platform=?" if platform else ""
    return db.all("SELECT p.id, p.platform, p.remote_id, p.url, p.account_id, a.name AS account_name, c.title "
                  "FROM posts p LEFT JOIN accounts a ON a.id=p.account_id LEFT JOIN clips c ON c.id=p.clip_id "
                  f"WHERE p.status IN ('posted','processing','posting') AND p.remote_id IS NOT NULL {where} ORDER BY p.posted_at",
                  (platform,) if platform else ())


def summary() -> dict:
    channels = []
    for a in db.all("SELECT * FROM accounts WHERE platform='youtube' ORDER BY id"):
        n = db.scalar("SELECT COUNT(*) FROM posts WHERE account_id=? AND status IN ('posted','processing','posting') "
                      "AND remote_id IS NOT NULL", (a["id"],)) or 0
        channels.append({"id": a["id"], "name": a["name"], "videos": n, "can_delete": bool((a.get("data") or {}).get("can_delete")),
                         "status": a["status"]})
    manual = [p for p in _posted() if p["platform"] != "youtube"]
    report = json.loads(REPORT.read_text()) if REPORT.is_file() else None
    return {"youtube": channels, "manual": manual, "report": report, "state": dict(state),
            "clips": db.scalar("SELECT COUNT(*) FROM clips") or 0, "jobs": len(jobs.list_jobs()),
            "topics": db.scalar("SELECT COUNT(*) FROM topics") or 0,
            "scheduled": db.scalar("SELECT COUNT(*) FROM posts WHERE status='scheduled'") or 0}


def start(delete_youtube: bool) -> None:
    if not _lock.acquire(blocking=False):
        raise ValueError("Already deleting.")
    if delete_youtube:
        blocked = [c["name"] for c in summary()["youtube"] if c["videos"] and not c["can_delete"]]
        if blocked:
            _lock.release()
            raise ValueError("Re-link these channels first so ZofaxClipping may delete their videos: " + ", ".join(blocked))
    state.update(running=True, step="Starting…", done=0, total=0)
    threading.Thread(target=_run, args=(delete_youtube,), daemon=True).start()


def _run(delete_youtube: bool) -> None:
    from . import autopilot, scheduler
    from .platforms import youtube
    report = {"at": time.time(), "youtube_deleted": [], "youtube_failed": [], "manual": []}
    try:
        # 1. Stop new work: every channel's autopilot off, nothing making or waiting to post.
        for aid in autopilot.channel_ids():
            if autopilot.cfg(aid)["enabled"]:
                autopilot.save_cfg(aid, {"enabled": False})
        db.execute("DELETE FROM posts WHERE status='scheduled'")
        # 2. YouTube videos, online.
        yt = _posted("youtube") if delete_youtube else []
        state.update(total=len(yt), step="Deleting YouTube videos…")
        accounts = {}
        for p in yt:
            try:
                acct = accounts.get(p["account_id"]) or scheduler.fresh(db.one("SELECT * FROM accounts WHERE id=?", (p["account_id"],)))
                accounts[p["account_id"]] = acct
                gone = youtube.delete_video(acct, p["remote_id"])
                report["youtube_deleted"].append({**p, "already_gone": not gone})
            except (PlatformError, TypeError) as e:
                report["youtube_failed"].append({**p, "error": str(e)})
            state["done"] += 1
        # 3. TikTok / Instagram can't be deleted by apps: keep their links for the user.
        report["manual"] = [p for p in _posted() if p["platform"] != "youtube"]
        # 4. Everything on this PC.
        state["step"] = "Deleting clips and videos on this PC…"
        for j in jobs.list_jobs():
            jobs.delete(j["id"])
        for d in config.JOBS_DIR.iterdir():
            shutil.rmtree(d, ignore_errors=True) if d.is_dir() else d.unlink(missing_ok=True)
        keep_failed = {p["id"] for p in report["youtube_failed"]}
        if keep_failed:  # still online: keep them so they can be retried
            db.execute(f"DELETE FROM posts WHERE id NOT IN ({','.join('?' * len(keep_failed))})", tuple(keep_failed))
        else:
            db.execute("DELETE FROM posts")
        for t in ("stats", "clips", "topics", "used_media"):
            db.execute(f"DELETE FROM {t}")
        # TikTok / Instagram aren't used any more (v2.9.0): unlink them, their links are in the report.
        db.execute("DELETE FROM accounts WHERE platform IN ('tiktok','instagram')")
        REPORT.write_text(json.dumps(report))
        db.log(f"Deleted everything: {len(report['youtube_deleted'])} YouTube videos, all clips, videos and topics on this PC"
               + (f"; {len(report['youtube_failed'])} YouTube videos couldn't be deleted" if report["youtube_failed"] else "")
               + (f"; {len(report['manual'])} TikTok/Instagram posts to delete by hand" if report["manual"] else "") + ".",
               level="warn" if report["youtube_failed"] else "info", kind="system", actor="you")
        state.update(step="Done")
    except Exception as e:  # noqa: BLE001
        state.update(step=f"Stopped: {e}")
        db.log(f"Deleting everything stopped: {e}", level="error", kind="system", actor="you")
    finally:
        state["running"] = False
        _lock.release()
