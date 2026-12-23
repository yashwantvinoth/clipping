"""“Check everything”: tests what the Autopilot needs on this PC and says plainly what's wrong and how to fix it.

Each check is {"key", "level": ok|warn|error|info, "title", "detail", "fix": "#route" or None}.
"""
import shutil
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor

from . import config, db, jobs, scheduler, settings


def _c(key, level, title, detail="", fix=None):
    return {"key": key, "level": level, "title": title, "detail": detail, "fix": fix}


def _tool(name: str) -> tuple[bool, str]:
    path = shutil.which(name)
    if not path:
        return False, ""
    try:
        out = subprocess.run([path, "-version"], capture_output=True, text=True, timeout=10, check=False).stdout.splitlines()
        return True, (out[0] if out else path)[:80]
    except Exception:  # noqa: BLE001
        return True, path


def check_tools() -> list[dict]:
    out = []
    ok, ver = _tool("ffmpeg")
    out.append(_c("ffmpeg", "ok" if ok else "error", "Video tools (ffmpeg)" if ok else "Video tools (ffmpeg) missing",
                  ver if ok else "Videos can't be made. Reinstall ZofaxClipping, it includes ffmpeg."))
    try:
        from . import updater
        out.append(_c("ytdlp", "ok", "Downloader (yt-dlp)", f"Version {updater.current_version()}"))
    except Exception as e:  # noqa: BLE001
        out.append(_c("ytdlp", "error", "Downloader (yt-dlp) problem", str(e), "#settings"))
    disk = shutil.disk_usage(config.DATA_DIR)
    gb = disk.free / 1e9
    out.append(_c("disk", "ok" if gb >= 5 else "warn" if gb >= 1 else "error", f"Free disk space: {gb:.0f} GB",
                  "" if gb >= 5 else "Low on space: videos may fail to render. Free some space or clean up old clips in Settings.",
                  None if gb >= 5 else "#settings"))
    return out


def check_engine() -> list[dict]:
    out = []
    st = scheduler.status
    last = st.get("last_tick") or 0
    if not st.get("running"):
        out.append(_c("engine", "error", "The background engine isn't running",
                      "Nothing runs by itself. Quit ZofaxClipping from the tray icon and open it again."))
    elif time.time() - last > 5 * 60:
        out.append(_c("engine", "warn", "The background engine looks stuck",
                      f"Last ran {int((time.time() - last) / 60)} minutes ago. Restart ZofaxClipping."))
    else:
        out.append(_c("engine", "ok", "Background engine running", f"Checks every {scheduler.TICK} seconds."))
    if st.get("last_error"):
        out.append(_c("engine_err", "warn", "Last background error", str(st["last_error"])[:300]))
    if not settings.get("automation_enabled"):
        out.append(_c("master", "error", "The Posting master switch is off",
                      "While it's off, the Autopilot doesn't make videos and nothing is posted.", "#settings"))
    else:
        out.append(_c("master", "ok", "Posting master switch on"))
    if jobs.all_paused():
        out.append(_c("paused", "error", "All video making is paused", "Resume it on the Autopilot page (▶ Resume).", "#home"))
    return out


def check_channel(a: dict) -> list[dict]:
    from . import autopilot
    from .platforms import youtube
    name, aid = a["name"], a["id"]
    k = f"ch{aid}"
    fix = f"#home?channel={aid}"
    c = autopilot.cfg(aid)
    out = []
    # Can we still use the channel? (renews the access if needed, then reads the channel: 1 unit of API quota)
    try:
        acct = scheduler.fresh(a)
        youtube.profile(acct)
        out.append(_c(k + "auth", "ok", f"{name}: connected"))
    except Exception as e:  # noqa: BLE001
        out.append(_c(k + "auth", "error", f"{name}: can't reach the channel", f"{e} Re-link it in Accounts.", "#accounts"))
    if not c["niche"]:
        out.append(_c(k + "niche", "error", f"{name}: no niche chosen", "Choose one so the Autopilot knows what to make.", fix))
    if not c["post_times"]:
        out.append(_c(k + "times", "error" if c["enabled"] else "warn", f"{name}: no posting times",
                      "Set how many times a day and at what times in the channel's plan.", fix))
    if not c["enabled"]:
        out.append(_c(k + "on", "info", f"{name}: Autopilot is off", "Switch it on when the channel is set up.", fix))
    else:
        msg = autopilot.state.get(aid, {}).get("message") or "Starting…"
        times = ", ".join(c["post_times"])
        out.append(_c(k + "on", "ok", f"{name}: Autopilot on",
                      f"{c['theme'] or 'Every subject'} · posts at {times} · clips from "
                      f"{'TikTok' if c['clip_source'] == 'tiktok' else 'YouTube Shorts'}. Now: {msg}"))
        if c["review"]:
            waiting = autopilot._to_review(aid)
            if waiting:
                out.append(_c(k + "rev", "warn" if waiting >= 3 else "info",
                              f"{name}: {waiting} video{'s' if waiting > 1 else ''} waiting for you in Review",
                              "“Check videos before posting” is on, so nothing posts until you approve them."
                              + (" The Autopilot waits until you've checked these." if waiting >= 3 else ""), "#queue"))
    left = autopilot.setup_view(aid)["left"]
    if left:
        out.append(_c(k + "setup", "info", f"{name}: {left} setup step{'s' if left > 1 else ''} left",
                      "Warm-up, branding and description help new channels get views.", f"#setup?channel={aid}"))
    # What happened lately
    day = time.time() - 86400
    failed = db.all("SELECT title, note FROM topics WHERE account_id=? AND status='failed' AND updated>? ORDER BY updated DESC",
                    (aid, day))
    if failed:
        out.append(_c(k + "fail", "warn", f"{name}: {len(failed)} video{'s' if len(failed) > 1 else ''} failed today",
                      f"Latest: “{failed[0]['title'].replace(chr(10), ' ')}”: {(failed[0]['note'] or '')[:200]}", fix))
    bad_posts = db.all("SELECT error FROM posts WHERE account_id=? AND status='failed' AND COALESCE(scheduled_at,0)>?",
                       (aid, day - 86400))
    if bad_posts:
        out.append(_c(k + "post", "error", f"{name}: {len(bad_posts)} upload{'s' if len(bad_posts) > 1 else ''} failed",
                      (bad_posts[-1]["error"] or "")[:250], "#queue?tab=scheduled"))
    private = db.scalar("SELECT COUNT(*) FROM posts WHERE account_id=? AND status='posted' AND privacy='private'", (aid,)) or 0
    if private:
        out.append(_c(k + "priv", "warn", f"{name}: {private} video{'s' if private > 1 else ''} went up private",
                      "Google keeps uploads private until your Google Cloud app passes its free audit. Switch them to "
                      "public in YouTube Studio meanwhile.", None))
    early = db.all("SELECT scheduled_at FROM posts WHERE account_id=? AND status='posted' AND privacy='scheduled' "
                   "AND scheduled_at>? ORDER BY scheduled_at", (aid, time.time()))
    if early:
        out.append(_c(k + "early", "ok", f"{name}: {len(early)} video{'s' if len(early) > 1 else ''} uploaded early",
                      "YouTube makes " + ("it" if len(early) == 1 else "them") + " public at "
                      + ", ".join(time.strftime("%a %H:%M", time.localtime(e["scheduled_at"])) for e in early[:5])
                      + ", even if this PC is off."))
    nxt = db.one("SELECT scheduled_at FROM posts WHERE account_id=? AND status='scheduled' ORDER BY scheduled_at LIMIT 1", (aid,))
    if nxt:
        out.append(_c(k + "next", "info", f"{name}: next upload {time.strftime('%a %H:%M', time.localtime(nxt['scheduled_at']))}"))
    return out


def check_search() -> list[dict]:
    """Can this PC find clips? Tries a TikTok hashtag page and a YouTube search (a few seconds each)."""
    from . import autopilot
    out = []
    with ThreadPoolExecutor(2) as ex:
        tt = ex.submit(lambda: autopilot.search_tiktok("funny cats", limit=10))
        yt = ex.submit(lambda: autopilot.search("funny cats", limit=10))
        for key, fut, label in (("tiktok", tt, "TikTok"), ("youtube", yt, "YouTube Shorts")):
            try:
                n = len(fut.result(timeout=60))
                out.append(_c(f"search_{key}", "ok" if n else "warn", f"Finding clips on {label}: {n} found" if n
                              else f"Finding clips on {label}: nothing found",
                              "" if n else ("TikTok is blocking requests from this PC right now. The Autopilot uses YouTube "
                                            "Shorts instead until it works again." if key == "tiktok"
                                            else "Check the internet connection, then update the downloader in Settings.")))
            except Exception as e:  # noqa: BLE001
                out.append(_c(f"search_{key}", "warn", f"Finding clips on {label} failed", str(e)[:250]))
    return out


def run(search: bool = True) -> dict:
    checks = check_engine() + check_tools()
    chans = db.all("SELECT * FROM accounts WHERE platform='youtube' ORDER BY id")
    if not chans:
        checks.append(_c("nochan", "error", "No YouTube channel connected", "Connect one on the Autopilot page.", "#home"))
    for a in chans:
        try:
            checks += check_channel(a)
        except Exception as e:  # noqa: BLE001
            checks.append(_c(f"ch{a['id']}", "error", f"{a['name']}: check failed", str(e)[:250]))
    if search:
        checks += check_search()
    if not settings.get("public_url"):
        checks.append(_c("phone", "info", "Phone access not set up", "Optional: lets you use the iPhone app from anywhere.",
                         "#settings"))
    order = {"error": 0, "warn": 1, "info": 2, "ok": 3}
    checks.sort(key=lambda c: order[c["level"]])
    worst = checks[0]["level"] if checks else "ok"
    return {"at": time.time(), "level": worst, "checks": checks,
            "summary": {lv: sum(1 for c in checks if c["level"] == lv) for lv in order}}
