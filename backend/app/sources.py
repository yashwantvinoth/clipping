"""Watch YouTube channels and Twitch streamers for new uploads / finished streams."""
import re
import time
import xml.etree.ElementTree as ET
from datetime import datetime

import httpx
import yt_dlp

from . import config, db, settings

YT_RE = re.compile(r"(youtube\.com|youtu\.be)", re.I)
TWITCH_RE = re.compile(r"twitch\.tv/([A-Za-z0-9_]+)", re.I)


class SourceError(Exception):
    pass


def _ydl(extra: dict | None = None) -> yt_dlp.YoutubeDL:
    opts = {"quiet": True, "no_warnings": True, "skip_download": True, **(extra or {})}
    if config.YTDLP_COOKIES:
        opts["cookiefile"] = config.YTDLP_COOKIES
    return yt_dlp.YoutubeDL(opts)


def _avatar(info: dict) -> str | None:
    thumbs = info.get("thumbnails") or []
    for t in thumbs:
        if t.get("id") in ("avatar_uncropped", "avatar"):
            return t.get("url")
    squares = [t for t in thumbs if t.get("width") and t.get("width") == t.get("height")]
    return (squares[-1] if squares else (thumbs[-1] if thumbs else {})).get("url")


def resolve(text: str) -> dict:
    """Turn a pasted channel link / @handle / streamer name into a source."""
    text = text.strip()
    m = TWITCH_RE.search(text)
    if m:
        name = m.group(1).lower()
        return {"platform": "twitch", "remote_id": name, "name": m.group(1), "avatar": None,
                "url": f"https://www.twitch.tv/{name}"}
    if text.startswith("@") or (not text.startswith("http") and " " not in text and not YT_RE.search(text)):
        text = f"https://www.youtube.com/{text if text.startswith('@') else '@' + text}"
    if not YT_RE.search(text):
        raise SourceError("Paste a YouTube channel link, an @handle, or a twitch.tv link.")
    url = text
    if re.search(r"/(watch|shorts/|live/)|youtu\.be/", url):
        try:
            with _ydl() as y:
                info = y.extract_info(url, download=False)
        except Exception as e:  # noqa: BLE001
            raise SourceError(f"Couldn't open that link: {e}") from e
        url = info.get("channel_url") or f"https://www.youtube.com/channel/{info.get('channel_id')}"
    base = re.sub(r"/(videos|streams|shorts|featured|live)/?$", "", url.split("?")[0].rstrip("/"))
    try:
        with _ydl({"extract_flat": True, "playlistend": 1}) as y:
            info = y.extract_info(base + "/videos", download=False)
    except Exception as e:  # noqa: BLE001
        raise SourceError(f"Couldn't find that channel: {e}") from e
    cid = info.get("channel_id") or info.get("id")
    if not cid or not str(cid).startswith("UC"):
        raise SourceError("That doesn't look like a YouTube channel.")
    return {"platform": "youtube", "remote_id": cid, "name": info.get("channel") or info.get("uploader") or info.get("title"),
            "avatar": _avatar(info), "url": f"https://www.youtube.com/channel/{cid}"}


def latest(source: dict) -> list[dict]:
    """Newest uploads, newest first: [{remote_id, url, title, published}]."""
    if source["platform"] == "youtube":
        r = httpx.get("https://www.youtube.com/feeds/videos.xml", params={"channel_id": source["remote_id"]},
                      timeout=30, follow_redirects=True)
        r.raise_for_status()
        ns = {"a": "http://www.w3.org/2005/Atom", "yt": "http://www.youtube.com/xml/schemas/2015"}
        out = []
        for e in ET.fromstring(r.content).findall("a:entry", ns):
            vid = e.findtext("yt:videoId", namespaces=ns)
            pub = e.findtext("a:published", namespaces=ns)
            out.append({"remote_id": vid, "url": f"https://www.youtube.com/watch?v={vid}",
                        "title": e.findtext("a:title", namespaces=ns),
                        "published": datetime.fromisoformat(pub.replace("Z", "+00:00")).timestamp() if pub else None})
        return out
    with _ydl({"extract_flat": True, "playlistend": 10}) as y:
        info = y.extract_info(f"https://www.twitch.tv/{source['remote_id']}/videos?filter=archives&sort=time",
                              download=False)
    return [{"remote_id": str(e.get("id")), "url": e.get("url") or f"https://www.twitch.tv/videos/{e.get('id')}",
             "title": e.get("title"), "published": e.get("timestamp")} for e in info.get("entries") or []]


def twitch_is_live(name: str) -> bool:
    try:
        with _ydl() as y:
            return bool(y.extract_info(f"https://www.twitch.tv/{name}", download=False).get("is_live"))
    except Exception:  # noqa: BLE001  (offline channels raise)
        return False


def check_source(source: dict) -> int:
    """Look for new videos and queue clipping jobs. Returns how many were queued."""
    now = time.time()
    items = latest(source)
    first_check = not db.scalar("SELECT 1 FROM videos WHERE source_id=? LIMIT 1", (source["id"],))
    opts = source.get("options") or {}
    for i, it in enumerate(items):
        if not it["remote_id"] or db.scalar("SELECT 1 FROM videos WHERE source_id=? AND remote_id=?",
                                            (source["id"], it["remote_id"])):
            continue
        # On the first check, don't clip the back catalogue (except the newest one, if asked).
        status = "new" if not first_check or (i == 0 and opts.get("clip_latest")) else "seen"
        db.insert("videos", source_id=source["id"], remote_id=it["remote_id"], url=it["url"], title=it["title"],
                  published=it["published"], status=status, created=now, updated=now)

    live = source["platform"] == "twitch" and twitch_is_live(source["remote_id"])
    newest = items[0]["remote_id"] if items else None
    queued = 0
    for v in db.all("SELECT * FROM videos WHERE source_id=? AND status IN ('new','waiting_live') ORDER BY id",
                    (source["id"],)):
        if v["status"] == "waiting_live" and now - v["created"] > 3 * 86400:
            db.update("videos", v["id"], status="skipped", note="Still live after 3 days", updated=now)
            continue
        if live and v["remote_id"] == newest:
            db.update("videos", v["id"], status="waiting_live", note="Stream still live", updated=now)
            continue
        try:
            with _ydl() as y:
                info = y.extract_info(v["url"], download=False)
        except Exception as e:  # noqa: BLE001
            msg = str(e)
            if "live event will begin" in msg or "Premieres in" in msg:
                db.update("videos", v["id"], status="waiting_live", note="Upcoming", updated=now)
            else:
                db.update("videos", v["id"], status="error", note=msg[:300], updated=now)
            continue
        ls = info.get("live_status")
        if ls in ("is_live", "is_upcoming", "post_live") or info.get("is_live"):
            if v["status"] != "waiting_live":
                db.log(f"{source['name']} is live: “{info.get('title') or v['title']}”. It will be clipped when the stream ends.",
                       kind="source", platform=source["platform"], ref=f"source:{source['id']}")
            db.update("videos", v["id"], status="waiting_live", note="Live or still processing", updated=now)
            continue
        reason = skip_reason(info, opts)
        if reason:
            db.update("videos", v["id"], status="skipped", note=reason, updated=now)
            db.log(f"Skipped “{info.get('title') or v['title']}” from {source['name']}: {reason.lower()}.", kind="source",
                   platform=source["platform"], ref=f"source:{source['id']}")
            continue
        queue_video(source, v, info)
        from . import notify
        notify.notify("new_video", f"New video from {source['name']}", f"“{info.get('title') or v['title']}”. Clipping it now.",
                      "#home")
        db.log(f"New video from {source['name']}: “{info.get('title') or v['title']}”. Clipping it now.",
               kind="source", ref=f"source:{source['id']}", platform=source["platform"], detail={"url": v["url"]})
        queued += 1
    return queued


def skip_reason(info: dict, opts: dict) -> str | None:
    dur = info.get("duration") or 0
    if dur and dur < float(opts.get("min_video_minutes") or settings.get("min_video_minutes")) * 60:
        return "Too short (probably a Short)"
    if dur and dur > float(settings.get("max_video_minutes")) * 60:
        return f"Too long ({dur / 3600:.1f} h)"
    return None


def queue_video(source: dict, v: dict, info: dict, backfill: bool = False) -> dict:
    """Create the clipping job for one video of a channel."""
    from . import jobs

    opts = source.get("options") or {}
    if opts.get("output") == "ranking":  # make one Top-N ranking video per upload instead of separate clips
        from . import ranking
        n = int(opts.get("ranking_count") or 5)
        job_opts = ranking.ingredient_options(n + 2, float(opts.get("min_seconds", 20)), float(opts.get("max_seconds", 60)),
                                              {"count": n, "hook": opts.get("ranking_hook") or None,
                                               "account_ids": source.get("account_ids") or [], "auto_post": False})
        job_opts.update(source_id=source["id"], video_id=v["id"], backfill=backfill)
    else:
        job_opts = {
            "clips": int(opts.get("clips", 3)), "min_seconds": float(opts.get("min_seconds", 20)),
            "max_seconds": float(opts.get("max_seconds", 60)), "captions": bool(opts.get("captions", True)),
            "source_id": source["id"], "video_id": v["id"], "backfill": backfill,
            "caption_style": opts.get("caption_style") or None, "title_card": opts.get("title_card"),
        }
    job = jobs.create(v["url"], job_opts)
    db.update("videos", v["id"], status="processing", job_id=job["id"], title=info.get("title") or v["title"],
              published=_timestamp(info) or v.get("published"), updated=time.time())
    return job


def _timestamp(info: dict) -> float | None:
    if info.get("timestamp"):
        return float(info["timestamp"])
    d = info.get("upload_date") or info.get("release_date")
    if d and len(str(d)) == 8:
        return datetime.strptime(str(d), "%Y%m%d").timestamp()
    return None


# ------------------------------------------------------------------ back catalogue ("clip past videos")

def list_uploads(source: dict, limit: int, include_streams: bool = True) -> list[list[dict]]:
    """Uploads newest-first, as separate lists per tab (YouTube videos / past live streams, or Twitch VODs)."""
    tabs = []
    if source["platform"] == "youtube":
        names = ["videos", "streams"] if include_streams else ["videos"]
        for tab in names:
            try:
                with _ydl({"extract_flat": True, "playlistend": limit}) as y:
                    info = y.extract_info(f"https://www.youtube.com/channel/{source['remote_id']}/{tab}", download=False)
            except Exception as e:  # noqa: BLE001  (e.g. the channel has no live tab)
                print(f"couldn't list {tab} for {source['name']}: {e}", flush=True)
                continue
            tabs.append([{"remote_id": e.get("id"), "url": f"https://www.youtube.com/watch?v={e.get('id')}",
                          "title": e.get("title"), "published": e.get("timestamp"), "duration": e.get("duration")}
                         for e in info.get("entries") or [] if e.get("id")])
    else:
        with _ydl({"extract_flat": True, "playlistend": limit}) as y:
            info = y.extract_info(f"https://www.twitch.tv/{source['remote_id']}/videos?filter=archives&sort=time",
                                  download=False)
        tabs.append([{"remote_id": str(e.get("id")), "url": e.get("url") or f"https://www.twitch.tv/videos/{e.get('id')}",
                      "title": e.get("title"), "published": e.get("timestamp"), "duration": e.get("duration")}
                     for e in info.get("entries") or [] if e.get("id")])
    return tabs


def _save_backfill(source_id: int, state: dict) -> None:
    db.update("sources", source_id, backfill=state)


BACKFILL_PAUSE = 0.6  # seconds between video lookups, to be gentle with YouTube / Twitch


def backfill(source_id: int, since: float, max_videos: int = 25, include_streams: bool = True,
             actor: str = "you") -> dict:
    """Clip a channel's videos/streams published since `since` (newest first, at most `max_videos`)."""
    source = db.one("SELECT * FROM sources WHERE id=?", (source_id,))
    if not source:
        raise SourceError("Channel not found")
    opts = source.get("options") or {}
    state = {"status": "running", "since": since, "max": max_videos, "include_streams": include_streams,
             "checked": 0, "queued": 0, "skipped": 0, "started": time.time(), "message": "Finding videos…"}
    _save_backfill(source_id, state)
    when = time.strftime("%d %b %Y", time.localtime(since))
    db.log(f"Started clipping {source['name']}'s past videos since {when} (up to {max_videos}).", kind="source",
           actor=actor, platform=source["platform"], ref=f"source:{source_id}")
    try:
        tabs = list_uploads(source, limit=max(max_videos * 3, 30), include_streams=include_streams)
        done = False
        for entries in tabs:
            if done:
                break
            for e in entries:
                if state["queued"] >= max_videos:
                    done = True
                    break
                current = db.one("SELECT backfill FROM sources WHERE id=?", (source_id,))
                if not current:
                    raise SourceError("The channel was removed")
                if isinstance(current["backfill"], dict) and current["backfill"].get("status") == "cancel":
                    state.update(status="cancelled", message="Stopped.")
                    done = True
                    break
                row = db.one("SELECT * FROM videos WHERE source_id=? AND remote_id=?", (source_id, e["remote_id"]))
                if row and row["status"] != "seen":
                    continue  # already clipped, queued, skipped or waiting
                if e.get("published") and e["published"] < since:
                    break  # the rest of this tab is older
                state["checked"] += 1
                state["message"] = f"Checking “{(e.get('title') or '')[:60]}”…"
                _save_backfill(source_id, state)
                time.sleep(BACKFILL_PAUSE)
                try:
                    with _ydl() as y:
                        info = y.extract_info(e["url"], download=False)
                except Exception as ex:  # noqa: BLE001
                    state["skipped"] += 1
                    print(f"backfill: couldn't open {e['url']}: {ex}", flush=True)
                    continue
                ts = _timestamp(info)
                if ts and ts < since:
                    break  # newest-first: everything after this is older
                if info.get("live_status") in ("is_live", "is_upcoming", "post_live") or info.get("is_live"):
                    state["skipped"] += 1
                    continue
                if skip_reason(info, opts):
                    state["skipped"] += 1
                    continue
                now = time.time()
                if not row:
                    vid = db.insert("videos", source_id=source_id, remote_id=e["remote_id"], url=e["url"],
                                    title=info.get("title") or e.get("title"), published=ts, status="new",
                                    note="Past video", created=now, updated=now)
                    row = db.one("SELECT * FROM videos WHERE id=?", (vid,))
                queue_video(source, row, info, backfill=True)
                state["queued"] += 1
                _save_backfill(source_id, state)
        if state["status"] == "cancelled":
            state["finished"] = time.time()
            _save_backfill(source_id, state)
            db.log(f"Stopped clipping {source['name']}'s past videos ({state['queued']} queued).", kind="source",
                   platform=source["platform"], ref=f"source:{source_id}")
            return state
        state.update(status="done", finished=time.time(),
                     message=f"Queued {state['queued']} past video{'s' if state['queued'] != 1 else ''} for clipping.")
        db.log(f"Found {state['queued']} past video{'s' if state['queued'] != 1 else ''} from {source['name']} since {when}; "
               f"they're being clipped one at a time (newest first).", kind="source", platform=source["platform"],
               ref=f"source:{source_id}")
    except Exception as ex:  # noqa: BLE001
        state.update(status="error", finished=time.time(), message=str(ex)[:300])
        db.log(f"Couldn't finish clipping {source['name']}'s past videos: {ex}", level="error", kind="source",
               platform=source["platform"], ref=f"source:{source_id}")
    _save_backfill(source_id, state)
    return state
