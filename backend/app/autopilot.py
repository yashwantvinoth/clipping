"""Autopilot for a "ranking" Shorts channel.

The method: pick a ranking topic ("Ranking funniest instant regret moments"), find 4-6 viral short clips about it,
put them in a countdown with a two-line title that has its key words in colour, and post one or more a day.
Then watch two numbers: average view duration (aim for 100%+ of the video's length) and swipe-away rate
(aim for 20% or less).

Flow for one topic:
  1. a "gather" job (options.kind == "ap_gather") searches YouTube Shorts (or uses links you gave it), downloads
     the most-viewed clips, and picks the loudest few seconds of each;
  2. when it's done, a ranking job renders the video (ranking.run_job);
  3. the video goes to Review ("check videos before posting" on) or straight onto the posting schedule.
"""
import json
import random
import re
import shutil
import threading
import time
from pathlib import Path

from . import db, jobs, settings
from .media import extract_audio, loudness_curve, probe_video, run

MIN_CLIPS, MAX_CLIPS = 4, 6
SEARCH_RESULTS = 30
MAX_SOURCE_SECONDS = 180

NICHES = ["Instant regret moments", "Satisfying videos", "Cute cats", "Funny dogs", "Sports fails", "Insane saves",
          "Gaming clutches", "Unexpected moments", "Luckiest people", "Kids being funny", "Wildlife encounters",
          "Street food", "Pranks gone wrong", "Talent shows"]

ADJECTIVES = ["funniest", "craziest", "most satisfying", "most unexpected", "wildest", "most insane", "cutest",
              "luckiest", "most painful", "smartest", "most legendary", "most chaotic", "best", "most viral",
              "most shocking", "most wholesome"]

TIPS = {
    "avd": "Average view duration: aim for 100% or more of the video's length (people watch it all and rewatch). "
           "If it's low, people aren't into the clips: research better, more-viewed clips for the topic.",
    "swipe": "Swipe-away rate (YouTube Studio → the Short → Analytics → “Viewed vs swiped away”): aim for 20% or less. "
             "If it's high, use a stronger topic, a clearer two-line title, and open with a clip that got millions of views.",
}


# ---------------------------------------------------------------- settings / setup state

def cfg() -> dict:
    ids = [int(x) for x in (settings.get("ap_account_ids") or []) if str(x).isdigit()]
    return {
        "enabled": bool(settings.get("ap_enabled")),
        "review": bool(settings.get("ap_review")),
        "niche": settings.get("ap_niche") or "",
        "per_day": int(settings.get("ap_per_day") or 1),
        "clips": min(max(int(settings.get("ap_clips") or 5), MIN_CLIPS), MAX_CLIPS),
        "clip_seconds": float(settings.get("ap_clip_seconds") or 7),
        "account_ids": ids,
        "hashtags": settings.get("ap_hashtags") or "",
    }


def account_ids() -> list[int]:
    """Accounts the autopilot posts to: the ones picked, or every linked YouTube channel."""
    ids = cfg()["account_ids"]
    have = {a["id"] for a in db.all("SELECT id FROM accounts")}
    ids = [i for i in ids if i in have]
    return ids or [a["id"] for a in db.all("SELECT id FROM accounts WHERE platform='youtube' ORDER BY id")]


def setup_state() -> dict:
    try:
        st = json.loads(settings.get("ap_setup") or "{}")
    except ValueError:
        st = {}
    st.setdefault("done", {})
    st.setdefault("channel", None)  # "aged" | "new"
    return st


SETUP_KEYS = {"niche", "channel", "warmup1", "warmup2", "eligibility", "intermediate", "brand", "description",
              "connect", "start"}


def save_setup(changes: dict) -> dict:
    st = setup_state()
    if changes.get("channel") in ("aged", "new", None):
        st["channel"] = changes.get("channel", st["channel"])
    for k, v in (changes.get("done") or {}).items():
        if k not in SETUP_KEYS:
            continue
        if v:
            st["done"].setdefault(k, time.time())
        else:
            st["done"].pop(k, None)
    for k in ("brand_name", "email"):
        if k in changes:
            st[k] = str(changes[k] or "")[:120]
    settings.set_many({"ap_setup": json.dumps(st)})
    return setup_view()


def setup_view() -> dict:
    st = setup_state()
    done = dict(st["done"])
    if cfg()["niche"]:
        done.setdefault("niche", True)
    if db.scalar("SELECT 1 FROM accounts WHERE platform='youtube'"):
        done["connect"] = done.get("connect") or True
    if cfg()["enabled"]:
        done["start"] = done.get("start") or True
    if st["channel"] == "aged":  # an old channel doesn't need warming up
        done["warmup1"] = done.get("warmup1") or True
        done["warmup2"] = done.get("warmup2") or True
    now = time.time()
    w1 = st["done"].get("warmup1")
    # Day 2 of the warm-up is the next day: allow it from 12 hours after day 1.
    warmup2_after = (w1 + 12 * 3600) if isinstance(w1, (int, float)) and st["channel"] == "new" else None
    required = ["niche", "channel", "warmup1", "warmup2", "eligibility", "brand", "description", "connect"]
    if not st["channel"]:
        done.pop("channel", None)
    else:
        done["channel"] = True
    ready = all(done.get(k) for k in required)
    return {"channel": st["channel"], "done": done, "brand_name": st.get("brand_name", ""), "email": st.get("email", ""),
            "warmup2_after": warmup2_after if warmup2_after and warmup2_after > now else None,
            "required": required, "ready": ready,
            "left": sum(1 for k in required if not done.get(k))}


def brand_kit(niche: str, name: str = "", email: str = "") -> dict:
    n = (niche or "viral clips").strip()
    title = " ".join(w if w.isupper() else w.capitalize() for w in n.split())
    names = [f"Daily Dose of {title}", f"{title} Ranked", f"Ranking {title}", f"Top {title} Clips",
             f"The {title} Countdown", f"{title} Charts"]
    name = name or names[0]
    desc = (f"Welcome to {name}! The best {n.lower()} from around the internet, ranked.\n\n"
            + (f"Business & questions: {email}\n\n" if email else "")
            + "Copyright disclaimer: we don't own the clips shown in these videos. Every clip is credited to its "
              "creator in the description. They're used for commentary and ranking under fair use. If you own a clip "
              "and want it credited differently or taken down, "
            + (f"email {email} and it will be handled straight away." if email
               else "contact us and it will be handled straight away."))
    pfp = (f"Make a simple, bold YouTube profile picture for a channel called “{name}” that ranks {n.lower()}. "
           "One clear icon in the middle, bright colours on a dark background, no small text, square 800x800.")
    banner = (f"Optional. In Canva (free), make a 2560x1440 banner that says what you do in a few words, "
              f"e.g. “The best {n.lower()}, ranked”, with your profile picture on it. 5 minutes, don't overthink it.")
    return {"names": names, "name": name, "description": desc, "pfp_prompt": pfp, "banner_tip": banner}


# ---------------------------------------------------------------- topics

def _title_key(t: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (t or "").lower()).strip()


def format_title(title: str, highlight: list[str] | None = None) -> tuple[str, list[str]]:
    """Two lines and a highlighted key phrase, the format ranking channels use (easier to read in a second)."""
    t = re.sub(r"\s+", " ", (title or "").replace("\n", " ")).strip()[:90]
    if not t:
        raise ValueError("Give the topic a title, like “Ranking funniest instant regret moments”.")
    words = t.split(" ")
    if len(words) >= 3:
        # Break after "Ranking <first word>" style openings, or in the middle.
        if words[0].lower() in ("ranking", "top", "rating") and len(words) >= 4:
            cut = 3 if words[1].lower() in ("most", "the", "top") and len(words) >= 5 else 2  # "Ranking most insane"
        else:
            cut = max(1, len(words) // 2)
        t = " ".join(words[:cut]) + "\n" + " ".join(words[cut:])
    hl = [h.strip() for h in (highlight or []) if h and h.strip()]
    if not hl:
        rest = [w for w in words if w.lower() not in ("ranking", "top", "the", "of", "in", "most", "ever", "moments",
                                                       "videos", "clips", "history", "a", "an", "and", "on", "to")]
        hl = rest[:2]
    return t, hl[:6]


def topic_out(t: dict) -> dict:
    return {**t, "title_line": t["title"].replace("\n", " ")}


def list_topics(status: str | None = None, limit: int = 50) -> list[dict]:
    if status:
        rows = db.all("SELECT * FROM topics WHERE status=? ORDER BY id DESC LIMIT ?" if status != "queued"
                      else "SELECT * FROM topics WHERE status=? ORDER BY pos, id LIMIT ?", (status, limit))
    else:
        rows = db.all("SELECT * FROM topics ORDER BY id DESC LIMIT ?", (limit,))
    return [topic_out(t) for t in rows]


def add_topic(title: str, highlight: list[str] | None = None, query: str | None = None,
              links: list[str] | None = None, origin: str = "you") -> dict:
    t, hl = format_title(title, highlight)
    key = _title_key(t)
    for row in db.all("SELECT id, title FROM topics WHERE status IN ('queued','making')"):
        if _title_key(row["title"]) == key:
            raise ValueError("That topic is already in the queue.")
    q = (query or "").strip() or re.sub(r"^(ranking|top \d+|rating)\s+", "", t.replace("\n", " "), flags=re.IGNORECASE)
    clean_links = [u.strip() for u in (links or []) if re.match(r"^https?://\S+$", u.strip())][:MAX_CLIPS + 4]
    pos = (db.scalar("SELECT MAX(pos) FROM topics") or 0) + (1 if origin != "you" else 0)
    if origin == "you":  # your own topics go to the front of the line
        pos = (db.scalar("SELECT MIN(pos) FROM topics WHERE status='queued'") or 0) - 1
    tid = db.insert("topics", title=t, highlight=hl, query=q[:120], links=clean_links, status="queued", origin=origin,
                    pos=pos, created=time.time(), updated=time.time())
    return topic_out(db.one("SELECT * FROM topics WHERE id=?", (tid,)))


def edit_topic(tid: int, title: str | None = None, highlight: list[str] | None = None,
               links: list[str] | None = None, query: str | None = None) -> dict:
    t = db.one("SELECT * FROM topics WHERE id=?", (tid,))
    if not t:
        raise ValueError("Topic not found")
    if t["status"] != "queued":
        raise ValueError("Only topics that haven't been made yet can be edited.")
    fields = {"updated": time.time()}
    if title is not None or highlight is not None:
        fields["title"], fields["highlight"] = format_title(title if title is not None else t["title"],
                                                            highlight if highlight is not None else t["highlight"])
    if links is not None:
        fields["links"] = [u.strip() for u in links if re.match(r"^https?://\S+$", u.strip())][:MAX_CLIPS + 4]
    if query is not None:
        fields["query"] = query.strip()[:120]
    db.update("topics", tid, **fields)
    return topic_out(db.one("SELECT * FROM topics WHERE id=?", (tid,)))


def _performance_examples() -> tuple[list[str], list[str]]:
    rows = db.all("SELECT t.title, MAX(p.views) AS views, MAX(p.avd_pct) AS avd FROM topics t JOIN posts p "
                  "ON p.clip_id=t.clip_id WHERE p.status='posted' GROUP BY t.id ORDER BY views DESC")
    good = [r["title"].replace("\n", " ") for r in rows[:5] if (r["views"] or 0) > 0]
    bad = [r["title"].replace("\n", " ") for r in rows[-5:] if len(rows) > 6]
    return good, bad


TOPIC_SCHEMA = {
    "type": "object",
    "properties": {"topics": {"type": "array", "items": {
        "type": "object",
        "properties": {"title": {"type": "string"}, "highlight": {"type": "array", "items": {"type": "string"}},
                       "search": {"type": "string"}},
        "required": ["title", "highlight", "search"], "additionalProperties": False}}},
    "required": ["topics"], "additionalProperties": False,
}


def _ai_topics(niche: str, count: int, avoid: list[str]) -> list[dict]:
    import anthropic

    from . import ai
    good, bad = _performance_examples()
    prompt = (
        f"My YouTube Shorts channel posts ranking videos: 4-6 viral short clips about one topic, counted down, "
        f"under a title like “Ranking funniest instant regret moments”. Niche: {niche or 'viral clips (any)'}.\n\n"
        f"Write {count} new ranking video topics that would go viral. Each needs:\n"
        f"- title: starts with “Ranking”, under 50 characters, specific and curiosity-driven, no emojis\n"
        f"- highlight: the 1-3 key words of the title to colour (copied exactly from the title)\n"
        f"- search: a short search query that finds matching viral clips on YouTube Shorts or TikTok\n"
        + (f"\nThese did well on my channel (more like these): {'; '.join(good)}" if good else "")
        + (f"\nThese did badly (avoid this kind): {'; '.join(bad)}" if bad else "")
        + (f"\nDon't repeat these: {'; '.join(avoid[:60])}" if avoid else ""))
    client = anthropic.Anthropic(api_key=settings.get("anthropic_api_key"), timeout=120, max_retries=2)
    model = settings.get("ai_model") or "claude-opus-5-5"
    kwargs = {"betas": ["server-side-fallback-2026-07-01"], "fallbacks": "default"} if model in ai.FALLBACK_MODELS else {}
    resp = client.beta.messages.create(
        model=model, max_tokens=4000, messages=[{"role": "user", "content": prompt}],
        output_config={"effort": "low", "format": {"type": "json_schema", "schema": TOPIC_SCHEMA}}, **kwargs)
    text = next((b.text for b in resp.content if b.type == "text"), "")
    return [{"title": t["title"], "highlight": t["highlight"], "query": t["search"]} for t in json.loads(text)["topics"]]


def _template_topics(niche: str, count: int, avoid: set[str]) -> list[dict]:
    n = (niche or "viral").strip()
    base = re.sub(r"\s+(moments|videos|clips)$", "", n, flags=re.IGNORECASE)
    out = []
    adjs = ADJECTIVES[:]
    random.shuffle(adjs)
    for adj in adjs:
        title = f"Ranking {adj} {base.lower()} moments"
        if _title_key(title) in avoid:
            continue
        out.append({"title": title, "highlight": [adj.replace("most ", ""), base.split()[-1]],
                    "query": f"{adj.replace('most ', '')} {base.lower()} #shorts"})
        if len(out) >= count:
            break
    return out


def generate_topics(count: int = 8) -> list[dict]:
    niche = cfg()["niche"]
    avoid = [r["title"].replace("\n", " ") for r in db.all("SELECT title FROM topics ORDER BY id DESC LIMIT 200")]
    made, origin = [], "auto"
    from . import ai
    if ai.enabled():
        try:
            made, origin = _ai_topics(niche, count, avoid), "ai"
        except Exception as e:  # noqa: BLE001
            db.log(f"Claude couldn't write ranking topics this time ({e}); used the built-in ideas.", level="warn",
                   kind="automation")
    if not made:
        made = _template_topics(niche, count, {_title_key(a) for a in avoid})
    out = []
    for t in made:
        try:
            out.append(add_topic(t["title"], t.get("highlight"), t.get("query"), origin=origin))
        except ValueError:
            continue
    if out:
        db.log(f"Added {len(out)} new ranking topics to the queue{' (written by Claude)' if origin == 'ai' else ''}.",
               kind="automation")
    return out


def delete_topic(tid: int) -> None:
    t = db.one("SELECT * FROM topics WHERE id=?", (tid,))
    if t and t["status"] == "making":
        for jid in (t.get("job_id"), t.get("ranking_job_id")):
            if jid:
                jobs.delete(jid)
    db.execute("DELETE FROM topics WHERE id=?", (tid,))


# ---------------------------------------------------------------- making a video

def start_topic(tid: int, actor: str = "system") -> dict:
    t = db.one("SELECT * FROM topics WHERE id=?", (tid,))
    if not t:
        raise ValueError("Topic not found")
    if t["status"] == "making":
        raise ValueError("This one is already being made.")
    c = cfg()
    opts = {"kind": "ap_gather", "topic_id": tid, "title": t["title"], "highlight": t.get("highlight") or [],
            "query": t.get("query") or t["title"], "links": t.get("links") or [], "count": c["clips"],
            "clip_seconds": c["clip_seconds"], "plain": True}
    job = jobs.create(f"topic:{t['title'].replace(chr(10), ' ')}", opts)
    jobs.update(job["id"], title=t["title"].replace("\n", " "))
    db.update("topics", tid, status="making", job_id=job["id"], ranking_job_id=None, note=None, started=time.time(),
              updated=time.time())
    db.log(f"Started making “{t['title'].replace(chr(10), ' ')}”.", kind="automation", actor=actor, ref=f"job:{job['id']}")
    return jobs.get(job["id"])


def search(query: str, limit: int = SEARCH_RESULTS) -> list[dict]:
    """Most-viewed short videos for a query (YouTube search via yt-dlp; no API key needed)."""
    import yt_dlp

    from . import config
    opts = {"quiet": True, "no_warnings": True, "extract_flat": "in_playlist", "skip_download": True}
    if config.YTDLP_COOKIES:
        opts["cookiefile"] = config.YTDLP_COOKIES
    q = query if "#shorts" in query.lower() else f"{query} #shorts"
    with yt_dlp.YoutubeDL(opts) as ydl:
        res = ydl.extract_info(f"ytsearch{limit}:{q}", download=False) or {}
    out = []
    for e in res.get("entries") or []:
        if not e or not e.get("id"):
            continue
        d = e.get("duration") or 0
        if d and not (3 <= d <= MAX_SOURCE_SECONDS):
            continue
        out.append({"id": f"youtube:{e['id']}", "url": e.get("url") or f"https://www.youtube.com/shorts/{e['id']}",
                    "title": e.get("title") or "", "views": e.get("view_count") or 0, "duration": d,
                    "creator": e.get("channel") or e.get("uploader")})
    return sorted(out, key=lambda x: -(x["views"] or 0))


def best_window(path: Path, length: float, work: Path) -> tuple[float, float]:
    """The loudest `length` seconds of a clip (the reaction / payoff), or all of it if it's short."""
    meta = probe_video(path)
    dur = meta["duration"]
    if dur <= length * 1.25 or not meta["has_audio"]:
        return 0.0, round(dur if dur <= length * 1.25 else length, 2)
    wav = work / "win.wav"
    try:
        extract_audio(path, wav)
        loud = loudness_curve(wav, hop=0.5)
    finally:
        wav.unlink(missing_ok=True)
    n = max(1, int(length / 0.5))
    if len(loud) <= n:
        return 0.0, round(min(dur, length), 2)
    sums = [float(loud[i:i + n].mean()) for i in range(len(loud) - n + 1)]
    i = max(range(len(sums)), key=lambda k: sums[k])
    start = max(0.0, min(i * 0.5 - 0.5, dur - length))  # half a second of lead-in
    return round(start, 2), round(min(start + length, dur), 2)


def _clean_label(title: str) -> str:
    t = re.sub(r"#\w+", "", title or "")
    t = re.sub(r"[^\w\s'’!?&-]", " ", t)
    t = re.sub(r"\s+", " ", t).strip()
    words = t.split(" ")
    return " ".join(words[:4]).strip() or "Clip"


LABEL_SCHEMA = {"type": "object", "properties": {"labels": {"type": "array", "items": {"type": "string"}}},
                "required": ["labels"], "additionalProperties": False}


def make_labels(topic: str, titles: list[str]) -> list[str]:
    """Short on-screen names for each clip (“Cat vs water”). Claude writes them if it's set up."""
    fallback = [_clean_label(t) for t in titles]
    from . import ai
    if not ai.enabled() or not titles:
        return fallback
    try:
        import anthropic
        client = anthropic.Anthropic(api_key=settings.get("anthropic_api_key"), timeout=60, max_retries=1)
        model = settings.get("ai_model") or "claude-opus-5-5"
        kwargs = {"betas": ["server-side-fallback-2026-07-01"], "fallbacks": "default"} if model in ai.FALLBACK_MODELS else {}
        listing = "\n".join(f"{i + 1}. {t}" for i, t in enumerate(titles))
        resp = client.beta.messages.create(
            model=model, max_tokens=1000, messages=[{"role": "user", "content":
                f"Ranking video: “{topic}”. For each clip below (its original title), write a 2-4 word on-screen label "
                f"that says what happens, like “Cat vs water”. No emojis or hashtags. Same order, {len(titles)} labels."
                f"\n\n{listing}"}],
            output_config={"effort": "low", "format": {"type": "json_schema", "schema": LABEL_SCHEMA}}, **kwargs)
        labels = json.loads(next((b.text for b in resp.content if b.type == "text"), "{}")).get("labels") or []
        return [(str(labels[i]).strip()[:40] if i < len(labels) and str(labels[i]).strip() else fallback[i])
                for i in range(len(titles))]
    except Exception:  # noqa: BLE001
        return fallback


def to_mp4(src: Path, dst: Path) -> None:
    try:
        run(["ffmpeg", "-y", "-i", str(src), "-c", "copy", "-movflags", "+faststart", str(dst)])
    except RuntimeError:
        run(["ffmpeg", "-y", "-i", str(src), "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-c:a", "aac",
             "-movflags", "+faststart", str(dst)])


def _download(url: str, out: Path, progress) -> tuple[Path, dict]:
    from . import download
    return download.download(url, out, progress)


def run_gather(job_id: str, options: dict) -> None:
    d = jobs.job_dir(job_id)
    d.mkdir(parents=True, exist_ok=True)
    times = dict((jobs.get(job_id) or {}).get("stage_times") or {})

    def stage(name: str, label: str, progress: float, persist: bool = True) -> None:
        jobs.checkpoint(job_id)
        if name not in times:
            times[name] = time.time()
            persist = True
        jobs.update(job_id, persist=persist, status=name, stage=label, progress=round(progress, 3), stage_times=dict(times))

    want = min(max(int(options.get("count") or 5), MIN_CLIPS), MAX_CLIPS)
    length = min(max(float(options.get("clip_seconds") or 7), 3), 30)
    cache_f = d / "gather.json"
    cache = json.loads(cache_f.read_text()) if cache_f.is_file() else {}

    stage("find", "Finding viral clips for this topic…", 0.03)
    if "candidates" not in cache:
        links = options.get("links") or []
        cands = [{"id": f"link:{u}", "url": u, "title": "", "views": 0, "duration": 0, "creator": None} for u in links]
        if len(cands) < want:
            used = {r["remote_id"] for r in db.all("SELECT remote_id FROM used_media")}
            found = [c for c in search(options.get("query") or options.get("title") or "") if c["id"] not in used]
            cands += found[: want * 3]
        cache["candidates"] = cands
        cache["clips"] = []
        cache_f.write_text(json.dumps(cache))
    cands = cache["candidates"]
    if not cands:
        raise RuntimeError("Couldn't find any clips for this topic. Try a different topic or add clip links to it.")

    clips = cache["clips"]
    tried = {c["remote_id"] for c in clips} | set(cache.get("failed") or [])
    for cand in cands:
        if len(clips) >= want:
            break
        if cand["id"] in tried:
            continue
        i = len(clips) + 1
        label = f"Downloading clip {i} of {want}…"
        stage("download", label, 0.08 + 0.8 * (i - 1) / want)
        tmp = d / f"dl{i:02d}"
        shutil.rmtree(tmp, ignore_errors=True)
        tmp.mkdir()
        try:
            src, info = _download(cand["url"], tmp, lambda f, i=i, label=label: stage(
                "download", label, 0.08 + 0.8 * (i - 1 + f) / want, persist=False))
            name = f"clip{i:02d}.mp4"  # served as /files/<job>/clipNN.mp4
            if src.suffix.lower() == ".mp4":
                shutil.move(str(src), d / name)
            else:
                to_mp4(src, d / name)
            start, end = best_window(d / name, length, d)
            run(["ffmpeg", "-y", "-ss", f"{(start + end) / 2:.2f}", "-i", name, "-frames:v", "1", "-vf", "scale=360:-2",
                 "-q:v", "4", f"clip{i:02d}.jpg"], cwd=d)
        except jobs.Paused:
            raise
        except Exception as e:
            if e.__class__.__name__ == "Cancelled":
                raise
            cache.setdefault("failed", []).append(cand["id"])
            cache_f.write_text(json.dumps(cache))
            continue
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        remote = cand["id"] if not cand["id"].startswith("link:") else f"{info.get('extractor_key', 'web').lower()}:{info.get('id') or cand['url']}"
        clips.append({"remote_id": remote, "url": info.get("webpage_url") or cand["url"],
                      "title": info.get("title") or cand["title"] or f"Clip {i}",
                      "views": info.get("view_count") or cand["views"] or 0,
                      "creator": info.get("channel") or info.get("uploader") or cand.get("creator"),
                      "video": name, "thumb": f"clip{i:02d}.jpg", "start": start, "end": end,
                      "duration": round(probe_video(d / name)["duration"], 2), "mine": cand["id"].startswith("link:")})
        cache_f.write_text(json.dumps(cache))
    if len(clips) < 2:
        raise RuntimeError(f"Only found {len(clips)} usable clip{'s' if len(clips) != 1 else ''} for this topic. "
                           "Try another topic, or add clip links to it.")

    stage("find", "Naming the clips…", 0.92)
    if "labels" not in cache:
        cache["labels"] = make_labels(options.get("title", "").replace("\n", " "), [c["title"] for c in clips])
        cache_f.write_text(json.dumps(cache))
    for c, lab in zip(clips, cache["labels"]):
        c["label"] = lab
    for c in clips:
        if not c.get("mine"):
            db.execute("INSERT OR IGNORE INTO used_media(remote_id, topic_id, at) VALUES(?,?,?)",
                       (c["remote_id"], options.get("topic_id"), time.time()))
    out = [{"index": i + 1, "title": c["label"], "text": c["title"], "video": c["video"], "thumb": c["thumb"],
            "duration": c["duration"], "score": float(c["views"] or 0), "start": c["start"], "end": c["end"],
            "credit": c["creator"], "credit_url": c["url"], "words": [], "captioned": False, "layout": "source"}
           for i, c in enumerate(clips)]
    jobs.update(job_id, status="done", stage="Done", progress=1.0, clips=out,
                credit_name=", ".join(dict.fromkeys(c["creator"] for c in clips if c["creator"])) or None)


def play_order(clips: list[dict]) -> list[dict]:
    """Countdown order: open with a very strong clip (2nd most viewed) and end on the best one as #1."""
    by_views = sorted(clips, key=lambda c: -(c.get("score") or 0))
    if len(by_views) < 3:
        return list(reversed(by_views))
    best, second, rest = by_views[0], by_views[1], by_views[2:]
    return [second, *reversed(rest), best]


def on_gather_done(job: dict) -> dict | None:
    from . import ranking
    opts = job.get("options") or {}
    tid = opts.get("topic_id")
    topic = db.one("SELECT * FROM topics WHERE id=?", (tid,)) if tid else None
    if tid and not topic:
        return None  # topic deleted meanwhile
    play = play_order(job.get("clips") or [])
    n = len(play)
    segments = [{"job_id": job["id"], "idx": c["index"], "label": c["title"], "rank": n - i,
                 "start": c.get("start") or 0, "end": c.get("end") or c["duration"]} for i, c in enumerate(play)]
    style = ranking.saved_style()
    style["hook_highlight"] = list(opts.get("highlight") or [])
    title = opts.get("title") or job.get("title") or f"Top {n}"
    spec = {"segments": segments, "style": style, "hook": title, "title": title.replace("\n", " ")}
    c = cfg()
    accts = account_ids()
    rj = ranking.create(spec, account_ids=accts, auto_post=bool(accts) and not c["review"],
                        extra={"topic_id": tid, "autopilot": True, "hashtags": c["hashtags"] or None})
    if tid:
        db.update("topics", tid, ranking_job_id=rj["id"], updated=time.time())
    return rj


def on_ranking_done(job: dict, clip_ids: list[int]) -> None:
    tid = (job.get("options") or {}).get("topic_id")
    if not tid:
        return
    db.update("topics", tid, status="made", clip_id=clip_ids[0] if clip_ids else None, made=time.time(),
              updated=time.time())


def on_failed(job: dict, error: str) -> None:
    tid = (job.get("options") or {}).get("topic_id")
    if tid:
        db.update("topics", tid, status="failed", note=error[:300], updated=time.time())


# ---------------------------------------------------------------- the loop

state = {"message": "", "at": 0.0}


def _say(msg: str) -> None:
    state.update(message=msg, at=time.time())


_tick_lock = threading.Lock()


def tick() -> None:
    if not _tick_lock.acquire(blocking=False):
        return
    try:
        _tick()
    finally:
        _tick_lock.release()


def _tick() -> None:
    c = cfg()
    if not c["enabled"]:
        return _say("Autopilot is off.")
    if jobs.all_paused():
        return _say("Paused: all clipping is paused.")
    if not account_ids():
        return _say("Waiting for a connected YouTube channel (Accounts).")
    making = db.all("SELECT * FROM topics WHERE status='making'")
    for t in making:  # a job that vanished (deleted from the app) frees its topic
        if not any(jobs.get(j) for j in (t.get("job_id"), t.get("ranking_job_id")) if j):
            db.update("topics", t["id"], status="failed", note="Stopped before it finished.", updated=time.time())
    if db.scalar("SELECT COUNT(*) FROM topics WHERE status='making'"):
        return _say("Making a video…")
    day = time.time() - 86400
    started = db.scalar("SELECT COUNT(*) FROM topics WHERE started>? AND status IN ('making','made')", (day,)) or 0
    if started >= c["per_day"]:
        nxt = db.scalar("SELECT MIN(started) FROM topics WHERE started>? AND status IN ('making','made')", (day,))
        state["next_at"] = (nxt or time.time()) + 86400
        return _say(f"Made {started} today (your limit is {c['per_day']}/day). The next one starts later.")
    if c["review"]:
        waiting = db.scalar("SELECT COUNT(*) FROM clips c JOIN topics t ON t.clip_id=c.id WHERE c.status='pending'") or 0
        if waiting >= 3:
            return _say(f"{waiting} videos are waiting for you to check them in Review.")
    accts = account_ids()
    backlog = db.scalar(f"SELECT COUNT(*) FROM posts WHERE status='scheduled' AND account_id IN ({','.join('?' * len(accts))})",
                        accts) or 0
    if backlog >= max(c["per_day"] * 3, 3):
        return _say(f"{backlog} videos are already scheduled. Making more once some are posted.")
    if (db.scalar("SELECT COUNT(*) FROM topics WHERE status='queued'") or 0) < 2:
        generate_topics(8)
    t = db.one("SELECT * FROM topics WHERE status='queued' ORDER BY pos, id LIMIT 1")
    if not t:
        return _say("No topics left. Add some, or set your niche so new ones can be written.")
    start_topic(t["id"])
    _say("Making a video…")


# ---------------------------------------------------------------- performance

def verdict(avd_pct: float | None, swipe: float | None) -> dict:
    out = {"level": "wait", "text": "Waiting for YouTube's numbers (they take about 2 days)."}
    if avd_pct is not None:
        if avd_pct >= 100:
            out = {"level": "good", "text": "Great: people watch it all and rewatch. YouTube pushes these."}
        elif avd_pct >= 80:
            out = {"level": "ok", "text": "Close. Open with a stronger clip and keep each clip short."}
        else:
            out = {"level": "bad", "text": "People leave early: the clips weren't strong enough. Pick better, more-viewed clips."}
    if swipe is not None and swipe > 20:
        out = {"level": "bad" if swipe > 35 else "ok",
               "text": f"{swipe:.0f}% swiped away (aim for 20% or less): use a clearer topic and title, and open with "
                       "a clip that got millions of views."}
    return out


def performance(limit: int = 60) -> dict:
    rows = db.all(
        "SELECT p.id, p.platform, p.url, p.views, p.likes, p.posted_at, p.avd, p.avd_pct, p.swipe_pct, c.title, "
        "c.duration, c.thumb, c.job_id, t.id AS topic_id FROM posts p JOIN clips c ON c.id=p.clip_id "
        "JOIN topics t ON t.clip_id=c.id WHERE p.status='posted' ORDER BY p.posted_at DESC LIMIT ?", (limit,))
    out = []
    for r in rows:
        r["verdict"] = verdict(r["avd_pct"], r["swipe_pct"])
        r["thumb_url"] = f"/files/{r['job_id']}/{r['thumb']}" if r.get("thumb") else None
        out.append(r)
    with_avd = [r["avd_pct"] for r in out if r["avd_pct"] is not None]
    with_swipe = [r["swipe_pct"] for r in out if r["swipe_pct"] is not None]
    return {"posts": out, "tips": TIPS,
            "summary": {"posted": len(out), "views": sum(r["views"] or 0 for r in out),
                        "avg_avd_pct": round(sum(with_avd) / len(with_avd), 1) if with_avd else None,
                        "avg_swipe": round(sum(with_swipe) / len(with_swipe), 1) if with_swipe else None}}


def overview() -> dict:
    c = cfg()
    making_jobs = []
    for t in db.all("SELECT * FROM topics WHERE status='making' ORDER BY started"):
        for jid in (t.get("ranking_job_id"), t.get("job_id")):
            j = jobs.get(jid) if jid else None
            if j:
                making_jobs.append(j)
                break
    return {
        "config": c, "status": dict(state), "setup": setup_view(),
        "queued": list_topics("queued", 30),
        "recent": [topic_out(t) for t in db.all(
            "SELECT * FROM topics WHERE status IN ('made','failed','making') ORDER BY updated DESC LIMIT 12")],
        "making": making_jobs,
        "to_review": db.scalar("SELECT COUNT(*) FROM clips c JOIN topics t ON t.clip_id=c.id WHERE c.status='pending'") or 0,
        "made_today": db.scalar("SELECT COUNT(*) FROM topics WHERE started>? AND status IN ('making','made')",
                                (time.time() - 86400,)) or 0,
        "accounts": account_ids(), "niches": NICHES,
    }
