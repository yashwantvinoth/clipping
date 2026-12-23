"""Autopilot for YouTube Shorts channels. Each connected YouTube channel runs on its own, in one niche.

Niches (see NICHES) are content systems. Only one exists so far:

* ranking: pick a topic ("Ranking funniest instant regret moments"), find 4-6 viral short clips about it, put them
  in a countdown with a two-line title that has its key words in colour, and post one or more a day. Then watch two
  numbers: average view duration (aim for 100%+ of the video's length) and swipe-away rate (aim for 20% or less).

Flow for one topic of one channel:
  1. a "gather" job (options.kind == "ap_gather") searches YouTube Shorts (or uses links you gave it), downloads
     the most-viewed clips, and picks the loudest few seconds of each;
  2. when it's done, a ranking job renders the video (ranking.run_job);
  3. the video goes to Review ("check videos before posting" on) or straight onto that channel's posting schedule.

Each channel's settings live in the ap_channels table (account_id -> config JSON), not in accounts.data, so the
background profile refresh can never overwrite them.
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

# Content systems a channel can run. Add new niches here (and their video maker) later.
NICHES = {
    "ranking": {
        "name": "Ranking videos",
        "about": "Count down 4 to 6 viral clips about one topic, under a two-line title with its key words in colour "
                 "(“Ranking funniest instant regret moments”). One of the most viral formats on Shorts.",
        "example": "Ranking cutest cats in history",
        "theme_label": "What does this channel rank?",
    },
}
DEFAULT_NICHE = "ranking"

# Subjects a ranking channel can be about (suggestions; any text works).
THEMES = ["Instant regret moments", "Satisfying videos", "Cute cats", "Funny dogs", "Sports fails", "Insane saves",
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

DEFAULT_CFG = {
    "niche": None,          # key of NICHES, chosen when the channel is connected
    "theme": "",            # what the channel ranks, e.g. "Cute cats"; empty = every subject (best performers first)
    "enabled": False,
    "review": True,         # check each video in Review before it's posted
    "per_day": 2,
    "post_times": [],       # exact posting times, "HH:MM" on the PC's clock; per_day = how many there are
    "clips": 5,
    "clip_seconds": 7.0,
    "early_upload": False,  # upload ahead of time, set to go public at the posting time (PC can be off then)
    "clip_source": "tiktok",  # where to look for clips: "tiktok" (then YouTube Shorts if short) or "youtube"
    "also_post": [],        # other accounts (TikTok / Instagram) that get the same videos
    "hashtags": "#shorts #ranking #viral",
    "setup": {},
}
SETUP_KEYS = {"niche", "channel", "warmup1", "warmup2", "eligibility", "intermediate", "brand", "description", "start"}
REQUIRED = ["niche", "channel", "warmup1", "warmup2", "eligibility", "brand", "description"]


class NotAChannel(ValueError):
    pass


# ---------------------------------------------------------------- channels & their settings

def _account(aid: int) -> dict:
    a = db.one("SELECT * FROM accounts WHERE id=?", (aid,))
    if not a or a["platform"] != "youtube":
        raise NotAChannel("That YouTube channel isn't connected.")
    return a


def cfg(aid: int) -> dict:
    raw = db.scalar("SELECT config FROM ap_channels WHERE account_id=?", (aid,))
    try:
        stored = json.loads(raw) if raw else {}
    except ValueError:
        stored = {}
    c = {**DEFAULT_CFG, **{k: v for k, v in stored.items() if k in DEFAULT_CFG}}
    c["clips"] = min(max(int(c["clips"] or 5), MIN_CLIPS), MAX_CLIPS)
    c["per_day"] = min(max(int(c["per_day"] or 1), 1), 10)
    c["clip_seconds"] = float(c["clip_seconds"] or 7)
    c["post_times"] = clean_times(c["post_times"]) if c["post_times"] else []
    if c["post_times"]:
        c["per_day"] = len(c["post_times"])
    c["setup"] = {"done": {}, "channel": None, "brand_name": "", "email": "", **(c["setup"] or {})}
    if c["niche"] not in NICHES:
        c["niche"] = None
    if c["clip_source"] not in ("tiktok", "youtube"):
        c["clip_source"] = "tiktok"
    return c


def clean_times(times) -> list[str]:
    """Validate and sort posting times like "9:00" / "17:30" into ["09:00", "17:30"]."""
    out = set()
    for t in times or []:
        m = re.fullmatch(r"\s*(\d{1,2}):(\d{2})\s*", str(t))
        if not m or int(m[1]) > 23 or int(m[2]) > 59:
            raise ValueError(f"“{t}” isn't a time. Use hours and minutes, like 17:30.")
        out.add(f"{int(m[1]):02d}:{m[2]}")
    if len(out) > 10:
        raise ValueError("Up to 10 posts a day.")
    return sorted(out)


def save_cfg(aid: int, changes: dict) -> dict:
    _account(aid)
    c = cfg(aid)
    if "post_times" in changes:
        changes = {**changes, "post_times": clean_times(changes["post_times"])}
        if not changes["post_times"]:
            raise ValueError("Choose at least one posting time.")
        changes["per_day"] = len(changes["post_times"])
    for k, v in changes.items():
        if k in DEFAULT_CFG and k != "setup":
            c[k] = v
    if "niche" in changes and changes["niche"] not in NICHES:
        raise ValueError("Pick a niche from the list.")
    if "setup" in changes:
        c["setup"] = changes["setup"]
    db.execute("INSERT INTO ap_channels(account_id, config, created) VALUES(?,?,?) "
               "ON CONFLICT(account_id) DO UPDATE SET config=excluded.config", (aid, json.dumps(c), time.time()))
    return cfg(aid)


def channel_ids() -> list[int]:
    return [a["id"] for a in db.all("SELECT id FROM accounts WHERE platform='youtube' ORDER BY id")]


def post_to(aid: int) -> list[int]:
    """Where a channel's videos go: the channel itself (TikTok / Instagram cross-posting was removed in v2.9.0)."""
    return [aid]


def migrate_legacy() -> None:
    """v2.6.0 had one global autopilot in settings: move it onto the first YouTube channel (once)."""
    if settings.get("ap_migrated"):
        return
    ids = channel_ids()
    if not ids:
        return  # wait until a channel is connected
    aid = ids[0]
    old_theme = settings.get("ap_niche") or ""
    try:
        old_setup = json.loads(settings.get("ap_setup") or "{}")
    except ValueError:
        old_setup = {}
    if (old_theme or old_setup or settings.get("ap_enabled")) and not db.scalar(
            "SELECT 1 FROM ap_channels WHERE account_id=?", (aid,)):
        also = [int(x) for x in (settings.get("ap_account_ids") or []) if str(x).isdigit() and int(x) != aid]
        save_cfg(aid, {"niche": DEFAULT_NICHE, "theme": old_theme, "enabled": bool(settings.get("ap_enabled")),
                       "review": bool(settings.get("ap_review")), "per_day": settings.get("ap_per_day"),
                       "clips": settings.get("ap_clips"), "clip_seconds": settings.get("ap_clip_seconds"),
                       "hashtags": settings.get("ap_hashtags"), "also_post": also,
                       "setup": {k: v for k, v in old_setup.items() if k in ("done", "channel", "brand_name", "email")}})
    db.execute("UPDATE topics SET account_id=? WHERE account_id IS NULL", (aid,))
    settings.set_many({"ap_migrated": True})


# ---------------------------------------------------------------- setup checklist (per channel)

def save_setup(aid: int, changes: dict) -> dict:
    st = cfg(aid)["setup"]
    if "channel" in changes and changes["channel"] in ("aged", "new", None):
        st["channel"] = changes["channel"]
    done = dict(st.get("done") or {})
    for k, v in (changes.get("done") or {}).items():
        if k not in SETUP_KEYS:
            continue
        if v:
            done.setdefault(k, time.time())
        else:
            done.pop(k, None)
    st["done"] = done
    for k in ("brand_name", "email"):
        if k in changes:
            st[k] = str(changes[k] or "")[:120]
    save_cfg(aid, {"setup": st})
    return setup_view(aid)


def setup_view(aid: int) -> dict:
    c = cfg(aid)
    st = c["setup"]
    done = dict(st["done"])
    if c["niche"]:
        done.setdefault("niche", True)
    if c["enabled"]:
        done["start"] = done.get("start") or True
    if st["channel"] == "aged":  # an old channel doesn't need warming up
        done["warmup1"] = done.get("warmup1") or True
        done["warmup2"] = done.get("warmup2") or True
    now = time.time()
    w1 = st["done"].get("warmup1")
    # Day 2 of the warm-up is the next day: allow it from 12 hours after day 1.
    warmup2_after = (w1 + 12 * 3600) if isinstance(w1, (int, float)) and st["channel"] == "new" else None
    if st["channel"]:
        done["channel"] = True
    else:
        done.pop("channel", None)
    return {"channel": st["channel"], "done": done, "brand_name": st.get("brand_name", ""), "email": st.get("email", ""),
            "warmup2_after": warmup2_after if warmup2_after and warmup2_after > now else None,
            "required": REQUIRED, "ready": all(done.get(k) for k in REQUIRED),
            "left": sum(1 for k in REQUIRED if not done.get(k))}


def brand_kit(theme: str, name: str = "", email: str = "") -> dict:
    n = (theme or "viral clips").strip()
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


def list_topics(aid: int, status: str | None = None, limit: int = 50) -> list[dict]:
    if status == "queued":
        rows = db.all("SELECT * FROM topics WHERE account_id=? AND status='queued' ORDER BY pos, id LIMIT ?", (aid, limit))
    elif status:
        rows = db.all("SELECT * FROM topics WHERE account_id=? AND status=? ORDER BY id DESC LIMIT ?", (aid, status, limit))
    else:
        rows = db.all("SELECT * FROM topics WHERE account_id=? ORDER BY id DESC LIMIT ?", (aid, limit))
    return [topic_out(t) for t in rows]


def add_topic(aid: int, title: str, highlight: list[str] | None = None, query: str | None = None,
              links: list[str] | None = None, origin: str = "you", subject: str | None = None) -> dict:
    _account(aid)
    t, hl = format_title(title, highlight)
    key = _title_key(t)
    for row in db.all("SELECT id, title FROM topics WHERE account_id=? AND status IN ('queued','making')", (aid,)):
        if _title_key(row["title"]) == key:
            raise ValueError("That topic is already in this channel's queue.")
    q = (query or "").strip() or re.sub(r"^(ranking|top \d+|rating)\s+", "", t.replace("\n", " "), flags=re.IGNORECASE)
    clean_links = [u.strip() for u in (links or []) if re.match(r"^https?://\S+$", u.strip())][:MAX_CLIPS + 4]
    if origin == "you":  # your own topics go to the front of the line
        pos = (db.scalar("SELECT MIN(pos) FROM topics WHERE account_id=? AND status='queued'", (aid,)) or 0) - 1
    else:
        pos = (db.scalar("SELECT MAX(pos) FROM topics WHERE account_id=?", (aid,)) or 0) + 1
    subject = (subject or cfg(aid)["theme"] or "").strip()[:60] or None
    tid = db.insert("topics", account_id=aid, subject=subject, title=t, highlight=hl, query=q[:120], links=clean_links, status="queued",
                    origin=origin, pos=pos, created=time.time(), updated=time.time())
    return topic_out(db.one("SELECT * FROM topics WHERE id=?", (tid,)))


def get_topic(tid: int) -> dict:
    t = db.one("SELECT * FROM topics WHERE id=?", (tid,))
    if not t:
        raise ValueError("Topic not found")
    return t


def edit_topic(tid: int, title: str | None = None, highlight: list[str] | None = None,
               links: list[str] | None = None, query: str | None = None) -> dict:
    t = get_topic(tid)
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


def _performance_examples(aid: int) -> tuple[list[str], list[str]]:
    rows = db.all("SELECT t.title, MAX(p.views) AS views FROM topics t JOIN posts p ON p.clip_id=t.clip_id "
                  "WHERE p.status='posted' AND t.account_id=? GROUP BY t.id ORDER BY views DESC", (aid,))
    good = [r["title"].replace("\n", " ") for r in rows[:5] if (r["views"] or 0) > 0]
    bad = [r["title"].replace("\n", " ") for r in rows[-5:] if len(rows) > 6]
    return good, bad


TOPIC_SCHEMA = {
    "type": "object",
    "properties": {"topics": {"type": "array", "items": {
        "type": "object",
        "properties": {"title": {"type": "string"}, "highlight": {"type": "array", "items": {"type": "string"}},
                       "search": {"type": "string"}, "subject": {"type": "string"}},
        "required": ["title", "highlight", "search", "subject"], "additionalProperties": False}}},
    "required": ["topics"], "additionalProperties": False,
}


def subject_stats(aid: int) -> list[dict]:
    """How each subject has done on this channel: posted videos and average views."""
    rows = db.all("SELECT t.subject, COUNT(DISTINCT t.id) AS videos, AVG(p.views) AS avg_views FROM topics t "
                  "JOIN posts p ON p.clip_id=t.clip_id WHERE t.account_id=? AND p.status='posted' AND t.subject IS NOT NULL "
                  "GROUP BY t.subject ORDER BY avg_views DESC", (aid,))
    return [{"subject": r["subject"], "videos": r["videos"], "avg_views": round(r["avg_views"] or 0)} for r in rows]


def pick_subjects(aid: int, count: int) -> list[str]:
    """Subjects for the next topics of an every-subject channel: mostly the best performers, some new ones to try."""
    stats = subject_stats(aid)
    best = [s["subject"] for s in stats[: max(3, len(stats) // 2)] if s["avg_views"] > 0]
    tried = {s["subject"].lower() for s in stats}
    fresh = [t for t in THEMES if t.lower() not in tried] or THEMES[:]
    random.shuffle(fresh)
    out: list[str] = []
    for i in range(count):
        exploit = best and (i % 10) < 7  # about 70% best performers, 30% exploring
        if exploit:
            # weight by average views, so the very best come up most
            weights = [max(s["avg_views"], 1) for s in stats if s["subject"] in best]
            out.append(random.choices(best, weights=weights)[0])
        else:
            out.append(fresh[i % len(fresh)])
    return out


def _ai_topics(aid: int, theme: str, count: int, avoid: list[str]) -> list[dict]:
    import anthropic

    from . import ai
    good, bad = _performance_examples(aid)
    if theme:
        about = f"The channel is about: {theme}. Use “{theme}” as every topic's subject."
    else:
        stats = subject_stats(aid)
        about = ("The channel covers every subject: give each topic a different subject (a short name like “Cute cats”). "
                 + ("How subjects have done so far (average views): "
                    + "; ".join(f"{s['subject']} {s['avg_views']:,}" for s in stats[:12])
                    + ". Make about two thirds of the topics in the best-performing subjects and the rest in new subjects to try."
                    if stats else "Nothing has been posted yet: spread the topics over the most viral kinds of short clips."))
    prompt = (
        f"My YouTube Shorts channel posts ranking videos: 4-6 viral short clips about one topic, counted down, "
        f"under a title like “Ranking funniest instant regret moments”. {about}\n\n"
        f"Write {count} new ranking video topics that would go viral. Each needs:\n"
        f"- title: starts with “Ranking”, under 50 characters, specific and curiosity-driven, no emojis\n"
        f"- highlight: the 1-3 key words of the title to colour (copied exactly from the title)\n"
        f"- search: a short search query that finds matching viral clips on YouTube Shorts or TikTok\n"
        f"- subject: the topic's subject in 1-3 words\n"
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
    return [{"title": t["title"], "highlight": t["highlight"], "query": t["search"], "subject": theme or t["subject"]}
            for t in json.loads(text)["topics"]]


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
                    "query": f"{adj.replace('most ', '')} {base.lower()} #shorts", "subject": n})
        if len(out) >= count:
            break
    return out


def generate_topics(aid: int, count: int = 8) -> list[dict]:
    c = cfg(aid)
    avoid = [r["title"].replace("\n", " ") for r in db.all(
        "SELECT title FROM topics WHERE account_id=? ORDER BY id DESC LIMIT 200", (aid,))]
    made, origin = [], "auto"
    from . import ai
    if ai.enabled():
        try:
            made, origin = _ai_topics(aid, c["theme"], count, avoid), "ai"
        except Exception as e:  # noqa: BLE001
            db.log(f"Claude couldn't write ranking topics this time ({e}); used the built-in ideas.", level="warn",
                   kind="automation")
    if not made:
        keys = {_title_key(a) for a in avoid}
        if c["theme"]:
            made = _template_topics(c["theme"], count, keys)
        else:  # every subject: one built-in idea per picked subject
            for subj in pick_subjects(aid, count):
                made += _template_topics(subj, 1, keys | {_title_key(m["title"]) for m in made})
    out = []
    for t in made:
        try:
            out.append(add_topic(aid, t["title"], t.get("highlight"), t.get("query"), origin=origin, subject=t.get("subject")))
        except ValueError:
            continue
    if out:
        name = db.scalar("SELECT name FROM accounts WHERE id=?", (aid,))
        db.log(f"Added {len(out)} new ranking topics for {name}{' (written by Claude)' if origin == 'ai' else ''}.",
               kind="automation", platform="youtube", ref=f"account:{aid}")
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
    t = get_topic(tid)
    if t["status"] == "making":
        raise ValueError("This one is already being made.")
    aid = t["account_id"]
    c = cfg(aid)
    opts = {"kind": "ap_gather", "topic_id": tid, "account_id": aid, "title": t["title"],
            "highlight": t.get("highlight") or [], "query": t.get("query") or t["title"], "links": t.get("links") or [],
            "count": c["clips"], "clip_seconds": c["clip_seconds"], "source": c["clip_source"], "plain": True}
    job = jobs.create(f"topic:{t['title'].replace(chr(10), ' ')}", opts)
    name = db.scalar("SELECT name FROM accounts WHERE id=?", (aid,))
    jobs.update(job["id"], title=t["title"].replace("\n", " "), channel_name=name)
    db.update("topics", tid, status="making", job_id=job["id"], ranking_job_id=None, note=None, started=time.time(),
              updated=time.time())
    db.log(f"Started making “{t['title'].replace(chr(10), ' ')}” for {name}.", kind="automation", actor=actor,
           platform="youtube", ref=f"job:{job['id']}")
    return jobs.get(job["id"])


STOP_WORDS = {"ranking", "top", "the", "of", "in", "most", "ever", "moments", "videos", "video", "clips", "clip", "history",
              "a", "an", "and", "on", "to", "for", "with", "shorts", "best", "funniest", "craziest", "wildest", "insane",
              "cutest", "luckiest", "smartest", "biggest", "viral", "compilation"}


def tiktok_tags(query: str) -> list[str]:
    """Hashtags to look up on TikTok for a topic: "funniest cute cat fails" → cutecatfails, catfails, cutecat, fails…"""
    words = [w for w in re.findall(r"[a-z0-9]+", re.sub(r"#\w+", "", (query or "").lower())) if w not in STOP_WORDS]
    if not words:
        return []
    tags = ["".join(words[-3:]), "".join(words[-2:]), "".join(words), words[-1]]
    if len(words) >= 2:
        tags.append(words[0] + words[-1])
    return [t for t in dict.fromkeys(tags) if 3 <= len(t) <= 40][:4]


def _ydl_opts() -> dict:
    from . import config
    opts = {"quiet": True, "no_warnings": True, "extract_flat": "in_playlist", "skip_download": True}
    if config.YTDLP_COOKIES:
        opts["cookiefile"] = config.YTDLP_COOKIES
    return opts


def search_tiktok(query: str, limit: int = SEARCH_RESULTS) -> list[dict]:
    """Popular TikToks for a topic, from TikTok's hashtag pages (TikTok's own ranking of what's popular)."""
    import yt_dlp
    out, seen = [], set()
    per_tag = max(limit // 2, 10)
    for tag in tiktok_tags(query):
        try:
            with yt_dlp.YoutubeDL({**_ydl_opts(), "playlistend": per_tag}) as ydl:
                res = ydl.extract_info(f"https://www.tiktok.com/tag/{tag}", download=False) or {}
        except Exception:  # noqa: BLE001, S112  (TikTok blocks some requests; the other tags or YouTube fill in)
            continue
        for pos, e in enumerate(res.get("entries") or []):
            vid = e and (e.get("id") or "")
            if not vid or vid in seen:
                continue
            d = e.get("duration") or 0
            if d and not (3 <= d <= MAX_SOURCE_SECONDS):
                continue
            seen.add(vid)
            handle = e.get("uploader") or e.get("channel")
            url = e.get("url") or e.get("webpage_url") or (f"https://www.tiktok.com/@{handle}/video/{vid}" if handle else None)
            if not url:
                continue
            out.append({"id": f"tiktok:{vid}", "url": url, "title": e.get("title") or e.get("description") or "",
                        "views": e.get("view_count") or 0, "duration": d, "rank": pos,
                        "creator": f"@{handle}" if handle and not handle.startswith("@") else handle})
        if len(out) >= limit:
            break
    # Most viewed first when TikTok says; otherwise keep TikTok's own order (it puts popular ones first).
    return sorted(out, key=lambda x: (-(x["views"] or 0), x["rank"]))[:limit]


def find_clips(query: str, source: str = "tiktok", want: int = 15) -> list[dict]:
    """Candidates for a topic: TikTok first (recommended), topped up with YouTube Shorts when there aren't enough."""
    found = []
    if source == "tiktok":
        found = search_tiktok(query)
        if not found:
            db.log(f"TikTok didn't return clips for “{query}” (it sometimes blocks requests); searched YouTube Shorts instead.",
                   level="warn", kind="automation")
    if len(found) < want:
        ids = {c["id"] for c in found}
        found += [c for c in search(query) if c["id"] not in ids]
    return found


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
            q = options.get("query") or options.get("title") or ""
            found = [c for c in find_clips(q, options.get("source") or "youtube", want * 3) if c["id"] not in used]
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
                      "creator": (info.get("channel") or info.get("uploader") or cand.get("creator")
                                  or (f"@{info['uploader_id']}" if info.get("uploader_id") else None)),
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
    if not topic:
        return None  # topic deleted meanwhile
    aid = topic["account_id"]
    play = play_order(job.get("clips") or [])
    n = len(play)
    segments = [{"job_id": job["id"], "idx": c["index"], "label": c["title"], "rank": n - i,
                 "start": c.get("start") or 0, "end": c.get("end") or c["duration"]} for i, c in enumerate(play)]
    style = ranking.saved_style()
    style["hook_highlight"] = list(opts.get("highlight") or [])
    title = opts.get("title") or job.get("title") or f"Top {n}"
    spec = {"segments": segments, "style": style, "hook": title, "title": title.replace("\n", " ")}
    c = cfg(aid)
    accts = post_to(aid)
    rj = ranking.create(spec, account_ids=accts, auto_post=not c["review"],
                        extra={"topic_id": tid, "account_id": aid, "autopilot": True, "hashtags": c["hashtags"] or None})
    jobs.update(rj["id"], channel_name=db.scalar("SELECT name FROM accounts WHERE id=?", (aid,)))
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


def on_channel_removed(aid: int) -> None:
    """The channel was unlinked: stop its work and forget its settings and queue."""
    for t in db.all("SELECT id FROM topics WHERE account_id=? AND status IN ('queued','making')", (aid,)):
        delete_topic(t["id"])
    db.execute("DELETE FROM ap_channels WHERE account_id=?", (aid,))


# ---------------------------------------------------------------- the loop

state: dict[int, dict] = {}  # account id -> {"message", "at"}


def _say(aid: int, msg: str) -> None:
    state[aid] = {"message": msg, "at": time.time()}


_tick_lock = threading.Lock()


def tick() -> None:
    if not _tick_lock.acquire(blocking=False):
        return
    try:
        migrate_legacy()
        for t in db.all("SELECT * FROM topics WHERE status='making'"):  # a job deleted from the app frees its topic
            if not any(jobs.get(j) for j in (t.get("job_id"), t.get("ranking_job_id")) if j):
                db.update("topics", t["id"], status="failed", note="Stopped before it finished.", updated=time.time())
        for aid in channel_ids():
            try:
                _tick_channel(aid)
            except Exception as e:  # noqa: BLE001  (one channel's problem doesn't stop the others)
                _say(aid, f"Problem: {e}")
                db.log(f"Autopilot problem on {db.scalar('SELECT name FROM accounts WHERE id=?', (aid,))}: {e}",
                       level="warn", kind="automation", platform="youtube", ref=f"account:{aid}")
    finally:
        _tick_lock.release()


def _tick_channel(aid: int) -> None:
    c = cfg(aid)
    if not c["enabled"]:
        return _say(aid, "Autopilot is off.")
    if not c["niche"]:
        return _say(aid, "Choose this channel's niche to start.")
    if db.scalar("SELECT status FROM accounts WHERE id=?", (aid,)) == "reauth":
        return _say(aid, "This channel needs re-linking (Accounts).")
    if jobs.all_paused():
        return _say(aid, "Paused: all video making is paused.")
    if db.scalar("SELECT COUNT(*) FROM topics WHERE account_id=? AND status='making'", (aid,)):
        return _say(aid, "Making a video…")
    day = time.time() - 86400
    started = db.scalar("SELECT COUNT(*) FROM topics WHERE account_id=? AND started>? AND status IN ('making','made')",
                        (aid, day)) or 0
    if started >= c["per_day"]:
        return _say(aid, f"Made {started} today (limit {c['per_day']}/day). The next one starts later.")
    if c["review"]:
        waiting = db.scalar("SELECT COUNT(*) FROM clips c JOIN topics t ON t.clip_id=c.id "
                            "WHERE c.status='pending' AND t.account_id=?", (aid,)) or 0
        if waiting >= 3:
            return _say(aid, f"{waiting} videos are waiting for you to check them in Review.")
    backlog = db.scalar("SELECT COUNT(*) FROM posts WHERE status='scheduled' AND account_id=?", (aid,)) or 0
    if backlog >= max(c["per_day"] * 3, 3):
        return _say(aid, f"{backlog} videos are already scheduled. Making more once some are posted.")
    if (db.scalar("SELECT COUNT(*) FROM topics WHERE account_id=? AND status='queued'", (aid,)) or 0) < 2:
        generate_topics(aid, 8)
    queued = db.all("SELECT * FROM topics WHERE account_id=? AND status='queued' ORDER BY pos, id LIMIT 20", (aid,))
    t = queued[0] if queued else None
    if t and not c["theme"] and t["origin"] != "you":  # every subject: don't make the same subject twice in a row
        last = db.scalar("SELECT subject FROM topics WHERE account_id=? AND started IS NOT NULL ORDER BY started DESC LIMIT 1",
                         (aid,))
        t = next((q for q in queued if q["origin"] == "you" or not last or (q["subject"] or "").lower() != last.lower()), t)
    if not t:
        return _say(aid, "No topics left. Add some, or tap Suggest topics.")
    start_topic(t["id"])
    _say(aid, "Making a video…")


# ---------------------------------------------------------------- performance & overview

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


def performance(aid: int | None = None, limit: int = 60) -> dict:
    where, args = ("AND t.account_id=?", [aid]) if aid else ("", [])
    rows = db.all(
        "SELECT p.id, p.platform, p.url, p.views, p.likes, p.posted_at, p.avd, p.avd_pct, p.swipe_pct, c.title, "
        "c.duration, c.thumb, c.job_id, t.id AS topic_id, t.account_id, t.subject, a.name AS channel_name, a.avatar AS channel_avatar "
        "FROM posts p JOIN clips c ON c.id=p.clip_id JOIN topics t ON t.clip_id=c.id "
        f"LEFT JOIN accounts a ON a.id=t.account_id WHERE p.status='posted' {where} "
        "ORDER BY p.posted_at DESC LIMIT ?", [*args, limit])
    out = []
    for r in rows:
        r["verdict"] = verdict(r["avd_pct"], r["swipe_pct"])
        r["thumb_url"] = f"/files/{r['job_id']}/{r['thumb']}" if r.get("thumb") else None
        out.append(r)
    with_avd = [r["avd_pct"] for r in out if r["avd_pct"] is not None]
    with_swipe = [r["swipe_pct"] for r in out if r["swipe_pct"] is not None]
    return {"posts": out, "tips": TIPS, "subjects": subject_stats(aid) if aid else [],
            "summary": {"posted": len(out), "views": sum(r["views"] or 0 for r in out),
                        "avg_avd_pct": round(sum(with_avd) / len(with_avd), 1) if with_avd else None,
                        "avg_swipe": round(sum(with_swipe) / len(with_swipe), 1) if with_swipe else None}}


def _made_today(aid: int) -> int:
    return db.scalar("SELECT COUNT(*) FROM topics WHERE account_id=? AND started>? AND status IN ('making','made')",
                     (aid, time.time() - 86400)) or 0


def _to_review(aid: int) -> int:
    return db.scalar("SELECT COUNT(*) FROM clips c JOIN topics t ON t.clip_id=c.id WHERE c.status='pending' "
                     "AND t.account_id=?", (aid,)) or 0


def channel_summary(a: dict) -> dict:
    c = cfg(a["id"])
    s = setup_view(a["id"])
    return {"id": a["id"], "name": a["name"], "handle": a.get("handle"), "avatar": a.get("avatar"),
            "followers": a.get("followers"), "account_status": a.get("status"),
            "niche": c["niche"], "niche_name": NICHES[c["niche"]]["name"] if c["niche"] else None, "theme": c["theme"],
            "post_times": c["post_times"],
            "enabled": c["enabled"], "review": c["review"], "per_day": c["per_day"],
            "status": state.get(a["id"], {}).get("message") or ("Autopilot is off." if not c["enabled"] else "Starting…"),
            "made_today": _made_today(a["id"]), "to_review": _to_review(a["id"]),
            "making": bool(db.scalar("SELECT 1 FROM topics WHERE account_id=? AND status='making'", (a["id"],))),
            "queued": db.scalar("SELECT COUNT(*) FROM topics WHERE account_id=? AND status='queued'", (a["id"],)) or 0,
            "setup_left": s["left"], "setup_ready": s["ready"]}


def channels() -> list[dict]:
    migrate_legacy()
    return [channel_summary(a) for a in db.all("SELECT * FROM accounts WHERE platform='youtube' ORDER BY id")]


def overview(aid: int) -> dict:
    a = _account(aid)
    c = cfg(aid)
    making_jobs = []
    for t in db.all("SELECT * FROM topics WHERE account_id=? AND status='making' ORDER BY started", (aid,)):
        for jid in (t.get("ranking_job_id"), t.get("job_id")):
            j = jobs.get(jid) if jid else None
            if j:
                making_jobs.append(j)
                break
    return {
        "channel": channel_summary(a), "config": c, "setup": setup_view(aid),
        "queued": list_topics(aid, "queued", 30),
        "recent": [topic_out(t) for t in db.all(
            "SELECT * FROM topics WHERE account_id=? AND status IN ('made','failed','making') ORDER BY updated DESC LIMIT 12",
            (aid,))],
        "making": making_jobs, "to_review": _to_review(aid), "made_today": _made_today(aid),
        "post_to": post_to(aid), "subjects": subject_stats(aid),
    }
