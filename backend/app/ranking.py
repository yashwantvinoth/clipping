"""Top-N ranking videos ("countdown" compilations) built from clips.

A ranking is rendered as its own job (options.kind == "ranking"), so it gets live progress, pause/resume, retry,
and lands in Review like any clip. Automatic rankings: a normal clipping job with options.ranking_auto makes
plain clips (no text burned in), then start_auto() turns its best clips into a ranking job.
"""
import json
import re
import shutil
import time

from . import db, jobs, settings
from .captions import STYLES as CAPTION_STYLES
from .captions import _ts, cap_style_line, caption_events
from .media import probe_video, run, run_progress
from .models import Word
from .reframe import OUT_H, OUT_W
from .render import FONTS_DIR

FONTS = {"Archivo Black": "ArchivoBlack-Regular.ttf", "Anton": "Anton-Regular.ttf", "Bebas Neue": "BebasNeue-Regular.ttf",
         "DejaVu Sans": "DejaVuSans-Bold.ttf"}
MAX_SEGMENTS = 15
MAX_SECONDS = 600

# Sizes are pixels on the 1080x1920 output; positions are % of the height (top of the text / its centre).
DEFAULT_STYLE = {
    "fit": "framed", "bg": "#000000", "frame_top": 19, "frame_h": 62,
    "hook_on": True, "hook": "Top {n} best moments", "hook_highlight": ["{n}"],
    "font": "Archivo Black", "hook_size": 84, "hook_y": 9, "hook_hold": 0, "outline": 8,
    "text_color": "#FFFFFF", "hl_color": "#FFD21F",
    "badge_on": True, "badge_color": "#FF8A1F", "gold_first": True, "credit_on": True,
    "label_on": True, "label_size": 92, "label_y": 62,
    "list_on": True, "list_size": 50, "list_y": 27,
    "captions_on": True, "caption_style": "yellow", "caption_size": 78, "caption_y": 80,
}
_LIMITS = {"frame_top": (0, 45), "frame_h": (35, 100), "hook_size": (30, 160), "hook_y": (2, 90), "hook_hold": (0, 60), "outline": (0, 20), "label_size": (30, 180),
           "label_y": (5, 95), "list_size": (24, 110), "list_y": (5, 90), "caption_size": (36, 130), "caption_y": (40, 95)}
HEX = re.compile(r"^#[0-9a-fA-F]{6}$")
GOLD = "#FFC21A"  # #1's badge (gold_first)


class RankingError(ValueError):
    pass


def normalize_style(style: dict | None) -> dict:
    out = dict(DEFAULT_STYLE)
    for k, v in (style or {}).items():
        if k not in DEFAULT_STYLE or v is None:
            continue
        d = DEFAULT_STYLE[k]
        try:
            if isinstance(d, bool):
                v = bool(v)
            elif isinstance(d, (int, float)):
                lo, hi = _LIMITS.get(k, (-1e9, 1e9))
                v = min(max(float(v), lo), hi)
                v = round(v) if isinstance(d, int) else v
            elif isinstance(d, list):
                v = [str(x)[:40] for x in v][:12] if isinstance(v, list) else d
            else:
                v = str(v)[:200]
        except (TypeError, ValueError):
            continue
        out[k] = v
    if out["fit"] not in ("fill", "fit", "framed"):
        out["fit"] = "fill"
    if out["font"] not in FONTS:
        out["font"] = DEFAULT_STYLE["font"]
    if out["caption_style"] not in CAPTION_STYLES:
        out["caption_style"] = "yellow"
    for k in ("bg", "text_color", "hl_color", "badge_color"):
        if not HEX.match(out[k]):
            out[k] = DEFAULT_STYLE[k]
    return out


def saved_style() -> dict:
    try:
        return normalize_style(json.loads(settings.get("ranking_style") or "{}"))
    except (ValueError, TypeError):
        return dict(DEFAULT_STYLE)


def save_style(style: dict) -> dict:
    st = normalize_style(style)
    settings.set_many({"ranking_style": json.dumps(st)})
    return st


def fill_template(text: str, n: int, title: str | None = None) -> str:
    """Fill {n} / {title}. A line break in a hook is kept (two-line titles read faster)."""
    t = (text or "").replace("\r", "").replace("{n}", str(n)).replace("{title}", (title or "").strip()[:60])
    return "\n".join(ln.strip() for ln in t.split("\n") if ln.strip())[:200]


def one_line(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


# ---------------------------------------------------------------- library of clips to rank

def _clip_entry(job: dict, c: dict) -> dict:
    base = f"/files/{job['id']}/"
    return {"job_id": job["id"], "idx": c["index"], "title": c.get("title"), "duration": c.get("duration"),
            "score": c.get("score"), "video": base + c["video"], "thumb": base + c["thumb"],
            "words": c.get("words") or [], "captioned": c.get("captioned", "words" not in c),
            "credit": c.get("credit"), "best_start": c.get("start") if c.get("layout") == "source" else None,
            "best_end": c.get("end") if c.get("layout") == "source" else None}


def clip_entry(job_id: str, idx: int) -> dict | None:
    job = jobs.get(job_id)
    c = next((c for c in (job or {}).get("clips", []) if c["index"] == idx), None)
    if not c or not (jobs.job_dir(job_id) / c["video"]).is_file():
        return None
    return {**_clip_entry(job, c), "credit": c.get("credit") or job.get("credit_name")}


def library(limit: int = 40) -> list[dict]:
    """Recent finished videos whose clips can go into a ranking."""
    out = []
    for job in jobs.list_jobs():
        opts = job.get("options") or {}
        if job["status"] != "done" or opts.get("kind") == "ranking" or job.get("cleaned") or not job.get("clips"):
            continue
        clips = [_clip_entry(job, c) for c in job["clips"] if (jobs.job_dir(job["id"]) / c["video"]).is_file()]
        if not clips:
            continue
        src = opts.get("source_id")
        out.append({"job_id": job["id"], "title": job.get("title") or job.get("url"), "created": job["created"],
                    "source_name": db.scalar("SELECT name FROM sources WHERE id=?", (src,)) if src else None,
                    "credit_name": job.get("credit_name"), "plain": bool(opts.get("plain")), "clips": clips})
        if len(out) >= limit:
            break
    return out


# ---------------------------------------------------------------- render

def _ass_color(hex_: str, alpha: int = 0) -> str:
    h = hex_.lstrip("#")
    return f"&H{alpha:02X}{h[4:6]}{h[2:4]}{h[0:2]}&".upper()


def _esc(t: str) -> str:
    return re.sub(r"\s+", " ", (t or "").replace("\\", "").replace("{", "(").replace("}", ")")).strip()


def source_name(url: str | None) -> str:
    """“TikTok”, “YouTube”… from a clip's link."""
    host = re.sub(r"^www\.|^m\.|^vm\.|^vt\.", "", (re.match(r"https?://([^/]+)", url or "") or [None, ""])[1].lower())
    names = {"youtube.com": "YouTube", "youtu.be": "YouTube", "tiktok.com": "TikTok", "instagram.com": "Instagram",
             "twitter.com": "X", "x.com": "X", "reddit.com": "Reddit", "facebook.com": "Facebook", "fb.watch": "Facebook",
             "twitch.tv": "Twitch", "clips.twitch.tv": "Twitch", "streamable.com": "Streamable"}
    return names.get(host) or (host.split(".")[-2].capitalize() if host.count(".") >= 1 else "")


def credits_block(segs: list[dict]) -> str:
    """Every clip with who made it and where it's from, for the video description."""
    lines = []
    for s in sorted(segs, key=lambda x: x["rank"]):
        who = s.get("credit") or "unknown creator"
        where = source_name(s.get("credit_url"))
        lines.append(f"#{s['rank']} {s.get('label') or 'Clip'}: {who}" + (f" on {where}" if where else ""))
        if s.get("credit_url"):
            lines.append(s["credit_url"])
    return ("🎥 Clips & credits (all rights to the original creators):\n" + "\n".join(lines)) if lines else ""


def _short(t: str, n: int) -> str:
    t = _esc(t)
    return t if len(t) <= n else t[: n - 1].rstrip() + "…"


def build_ass(style: dict, segs: list[dict], hook: str, total: float) -> str:
    st = style
    font = st["font"]
    text, hl = _ass_color(st["text_color"]), _ass_color(st["hl_color"])
    black = "&H00000000&"
    ow = st["outline"]
    cap_margin = int(OUT_H * (100 - st["caption_y"]) / 100)
    head = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {OUT_W}
PlayResY: {OUT_H}
WrapStyle: 0
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Hook,{font},{st["hook_size"]},{text},{text},{black},&H80000000&,0,0,0,0,100,100,0,0,1,{ow},2,8,70,70,0,1
Style: Label,{font},{st["label_size"]},{text},{text},{black},&H80000000&,0,0,0,0,100,100,0,0,1,{ow},2,5,60,60,0,1
Style: List,{font},{st["list_size"]},{text},{text},{black},&H80000000&,0,0,0,0,100,100,0,0,1,{max(ow - 2, 3)},1,7,0,0,0,1
Style: Badge,{font},64,&H00050505&,&H00050505&,{_ass_color(st["badge_color"])},&H00000000&,0,0,0,0,100,100,0,0,3,16,0,9,0,0,0,1
Style: Gold,{font},64,&H00050505&,&H00050505&,{_ass_color(GOLD)},&H00000000&,0,0,0,0,100,100,0,0,3,16,0,9,0,0,0,1
{cap_style_line(font, st["caption_size"], cap_margin, st["caption_style"])}
Style: Credit,DejaVu Sans,30,&H00FFFFFF&,&H00FFFFFF&,&H90000000&,&H90000000&,-1,0,0,0,100,100,0,0,3,10,0,8,60,60,60,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    ev = []
    if st["hook_on"] and hook:
        marks = {m for w in st["hook_highlight"] for m in (re.sub(r"\W", "", x).lower() for x in str(w).split()) if m}
        lines = []
        for line in hook.split("\n"):
            words = []
            for w in _esc(line).split(" "):
                words.append(f"{{\\c{hl}}}{w}{{\\c{text}}}" if re.sub(r"\W", "", w).lower() in marks and w else w)
            lines.append(" ".join(words))
        end = min(st["hook_hold"], total) if st["hook_hold"] else total
        y = int(OUT_H * st["hook_y"] / 100)
        joined = "\\N".join(lines)
        ev.append(f"Dialogue: 3,{_ts(0)},{_ts(end)},Hook,,0,0,0,,{{\\an8\\pos({OUT_W // 2},{y})\\fad(200,250)}}{joined}")
    n_ranks = max((s["rank"] for s in segs), default=0)
    lh = int(st["list_size"] * 1.32)
    y0 = int(OUT_H * st["list_y"] / 100)
    pop = "\\fscx70\\fscy70\\t(0,160,\\fscx108\\fscy108)\\t(160,260,\\fscx100\\fscy100)"
    for s in segs:
        t0, t1, r = s["t0"], s["t1"], s["rank"]
        if st["badge_on"]:
            bs = "Gold" if r == 1 and st["gold_first"] else "Badge"
            ev.append(f"Dialogue: 4,{_ts(t0)},{_ts(t1)},{bs},,0,0,0,,{{\\an9\\pos({OUT_W - 44},60){pop}}} #{r} ")
        if st["label_on"] and s.get("label"):
            y = int(OUT_H * st["label_y"] / 100)
            ev.append(f"Dialogue: 2,{_ts(t0)},{_ts(t1)},Label,,0,0,0,,{{\\an5\\pos({OUT_W // 2},{y}){pop}}}{_esc(s['label'])}")
        if st["captions_on"] and not s["captioned"] and s["words"]:
            words = [Word(max(a - s["start"], 0), min(b, s["end"]) - s["start"], t) for a, b, t in s["words"]
                     if b > s["start"] and a < s["end"]]
            ev += caption_events(words, st["caption_style"], offset=t0)
        if s.get("credit") and st.get("credit_on", True):
            # At the top edge of the clip: the bottom of a Short is covered by YouTube's title and buttons.
            cy = int(OUT_H * st["frame_top"] / 100) + 14 if st["fit"] == "framed" else int(OUT_H * 0.22)
            where = source_name(s.get("credit_url"))
            credit_text = _short(f"Credit: {s['credit']}" + (f" · {where}" if where else ""), 46)
            ev.append(f"Dialogue: 3,{_ts(t0)},{_ts(t1)},Credit,,0,0,0,,{{\\an8\\pos({OUT_W // 2},{cy})}}{_esc(credit_text)}")
    if st["list_on"] and n_ranks:
        by_rank = {s["rank"]: s for s in segs}
        for r in range(1, n_ranks + 1):
            pos = f"\\an7\\pos(56,{y0 + (r - 1) * lh})"
            s = by_rank.get(r)
            num = f"{{\\c{hl}}}{r}.{{\\c{text}}}"
            if not s:
                ev.append(f"Dialogue: 1,{_ts(0)},{_ts(total)},List,,0,0,0,,{{{pos}}}{num}")
                continue
            label = _short(s.get("label") or "", 22)
            ev.append(f"Dialogue: 1,{_ts(0)},{_ts(s['t0'])},List,,0,0,0,,{{{pos}}}{num}")
            ev.append(f"Dialogue: 1,{_ts(s['t0'])},{_ts(s['t1'])},List,,0,0,0,,{{{pos}\\fad(150,0)}}{num} {{\\c{hl}}}{label}")
            if s["t1"] < total:
                ev.append(f"Dialogue: 1,{_ts(s['t1'])},{_ts(total)},List,,0,0,0,,{{{pos}}}{num} {label}")
    return head + "\n".join(ev) + "\n"


def resolve_segments(raw: list[dict]) -> list[dict]:
    if not raw:
        raise RankingError("Add at least one clip to the ranking.")
    if len(raw) > MAX_SEGMENTS:
        raise RankingError(f"A ranking can have at most {MAX_SEGMENTS} clips.")
    n = len(raw)
    segs = []
    for i, r in enumerate(raw):
        job = jobs.get(str(r.get("job_id") or ""))
        clip = next((c for c in (job or {}).get("clips", []) if c["index"] == int(r.get("idx") or 0)), None)
        if not job or not clip:
            raise RankingError("One of the clips no longer exists. Remove it and try again.")
        path = jobs.job_dir(job["id"]) / clip["video"]
        if not path.is_file():
            raise RankingError(f"The video for “{clip.get('title')}” was cleaned up. Remove it from the ranking.")
        dur = float(clip.get("duration") or 0) or probe_video(path)["duration"]
        start = min(max(float(r.get("start") or 0), 0), max(dur - 1, 0))
        end = float(r.get("end") or dur)
        end = min(max(end, start + 1), dur)
        rank = int(r.get("rank") or (n - i))
        segs.append({"path": path, "start": start, "end": end, "rank": max(1, min(rank, 99)),
                     "label": str(r.get("label") if r.get("label") is not None else clip.get("title") or "")[:120],
                     "words": clip.get("words") or [], "captioned": bool(clip.get("captioned", "words" not in clip)),
                     "credit": clip.get("credit") or job.get("credit_name"),
                     "credit_url": clip.get("credit_url") or job.get("credit_url")})
    t = 0.0
    for s in segs:
        s["t0"], s["t1"] = t, t + (s["end"] - s["start"])
        t = s["t1"]
    if t > MAX_SECONDS:
        raise RankingError(f"The ranking is {t / 60:.0f} min long; the limit is {MAX_SECONDS // 60} min. Trim or remove clips.")
    return segs


def _hex_ffmpeg(hex_: str) -> str:
    return "0x" + hex_.lstrip("#")


def ffmpeg_cmd(segs: list[dict], style: dict) -> list[str]:
    cmd = ["ffmpeg", "-y"]
    filt, chain, idx = [], [], 0
    for i, s in enumerate(segs):
        dur = s["end"] - s["start"]
        cmd += ["-ss", f"{s['start']:.3f}", "-t", f"{dur:.3f}", "-i", str(s["path"].resolve())]
        vi = idx
        idx += 1
        if s["has_audio"]:
            ai = vi
        else:
            cmd += ["-f", "lavfi", "-t", f"{dur:.3f}", "-i", "anullsrc=r=44100:cl=stereo"]
            ai = idx
            idx += 1
        if style["fit"] == "fill":
            fit = f"scale={OUT_W}:{OUT_H}:force_original_aspect_ratio=increase,crop={OUT_W}:{OUT_H}"
        elif style["fit"] == "framed":  # the clip sits under the title, with space above and below
            fh = int(OUT_H * style["frame_h"] / 100) // 2 * 2
            top = int(OUT_H * style["frame_top"] / 100)
            fit = (f"scale={OUT_W}:{fh}:force_original_aspect_ratio=decrease,scale=trunc(iw/2)*2:trunc(ih/2)*2,"
                   f"pad={OUT_W}:{OUT_H}:(ow-iw)/2:'min({top},oh-ih)':color={_hex_ffmpeg(style['bg'])}")
        else:
            fit = (f"scale={OUT_W}:{OUT_H}:force_original_aspect_ratio=decrease,"
                   f"pad={OUT_W}:{OUT_H}:(ow-iw)/2:(oh-ih)/2:color={_hex_ffmpeg(style['bg'])}")
        filt.append(f"[{vi}:v]{fit},setsar=1,fps=30,format=yuv420p,setpts=PTS-STARTPTS[v{i}]")
        filt.append(f"[{ai}:a]aresample=44100,aformat=sample_fmts=fltp:channel_layouts=stereo,asetpts=PTS-STARTPTS[a{i}]")
        chain.append(f"[v{i}][a{i}]")
    filt.append(f"{''.join(chain)}concat=n={len(segs)}:v=1:a=1[cv][ca]")
    filt.append("[cv]ass=ranking.ass:fontsdir=fonts[v]")
    cmd += ["-filter_complex", ";".join(filt), "-map", "[v]", "-map", "[ca]",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p", "-r", "30",
            "-c:a", "aac", "-b:a", "160k", "-ar", "44100", "-movflags", "+faststart", "clip01.mp4"]
    return cmd


def run_job(job_id: str, options: dict) -> None:
    spec = options.get("spec") or {}
    style = normalize_style(spec.get("style"))
    d = jobs.job_dir(job_id)
    d.mkdir(parents=True, exist_ok=True)
    times = dict((jobs.get(job_id) or {}).get("stage_times") or {})

    def stage(name: str, label: str, progress: float, persist: bool = True) -> None:
        jobs.checkpoint(job_id)
        if name not in times:
            times[name] = time.time()
            persist = True
        jobs.update(job_id, persist=persist, status=name, stage=label, progress=round(progress, 3), stage_times=dict(times))

    stage("find", "Preparing clips…", 0.03)
    segs = resolve_segments(spec.get("segments") or [])
    for s in segs:
        s["has_audio"] = probe_video(s["path"])["has_audio"]
    n = max(s["rank"] for s in segs)
    hook = fill_template(spec.get("hook") if spec.get("hook") is not None else style["hook"], n, spec.get("title"))
    style["hook_highlight"] = [fill_template(w, n) for w in style["hook_highlight"]]
    total = segs[-1]["t1"]
    (d / "ranking.ass").write_text(build_ass(style, segs, hook, total), encoding="utf-8")
    fonts = d / "fonts"
    if fonts.exists():
        shutil.rmtree(fonts)
    shutil.copytree(FONTS_DIR, fonts)
    stage("render", f"Rendering a {len(segs)}-clip ranking…", 0.08)
    run_progress(ffmpeg_cmd(segs, style), total,
                 lambda f: stage("render", f"Rendering a {len(segs)}-clip ranking…", 0.08 + 0.88 * f, persist=False), cwd=d)
    run(["ffmpeg", "-y", "-ss", f"{min(1.5, total / 2):.2f}", "-i", "clip01.mp4", "-frames:v", "1", "-vf", "scale=360:-2",
         "-q:v", "4", "clip01.jpg"], cwd=d)
    (d / "ranking.ass").unlink(missing_ok=True)
    shutil.rmtree(fonts, ignore_errors=True)
    order = sorted(segs, key=lambda s: s["rank"])
    listing = "\n".join(f"#{s['rank']} {s['label']}" for s in order if s.get("label"))
    credits = credits_block(segs)
    creators = list(dict.fromkeys(s["credit"] for s in segs if s.get("credit")))
    title = one_line(hook) or f"Top {n}"
    clip = {"index": 1, "title": title, "text": listing, "start": 0, "end": round(total, 2), "duration": round(total, 1),
            "score": None, "layout": "ranking", "caption": f"{title}\n\n{credits or listing}".strip(),
            "video": "clip01.mp4", "thumb": "clip01.jpg", "words": [], "captioned": True}
    jobs.update(job_id, status="done", stage="Done", progress=1.0, clips=[clip], title=title,
                credit_name=", ".join(creators) or None,
                credit_url=segs[0]["credit_url"] if len(creators) == 1 else None, duration=total)


# ---------------------------------------------------------------- create

def create(spec: dict, account_ids: list[int] | None = None, auto_post: bool = False, source_id: int | None = None,
           extra: dict | None = None) -> dict:
    segs = resolve_segments(spec.get("segments") or [])  # validate now so mistakes show up straight away
    n = max(s["rank"] for s in segs)
    style = normalize_style(spec.get("style"))
    hook = fill_template(spec.get("hook") if spec.get("hook") is not None else style["hook"], n, spec.get("title"))
    job = jobs.create(f"ranking:{one_line(hook) or 'Top ' + str(n)}", {
        **(extra or {}), "kind": "ranking", "spec": {**spec, "style": style}, "account_ids": account_ids or [],
        "auto_post": bool(auto_post and account_ids), "source_id": source_id,
        "clips": len(segs), "captions": style["captions_on"]})
    jobs.update(job["id"], title=one_line(hook) or f"Top {n}")
    return jobs.get(job["id"])


def start_auto(job: dict) -> dict | None:
    """Turn the clips of a finished ingredient job into a ranking video (best clip = #1, shown last)."""
    ra = (job.get("options") or {}).get("ranking_auto") or {}
    clips = [c for c in job.get("clips", []) if (jobs.job_dir(job["id"]) / c["video"]).is_file()]
    if not clips:
        return None
    count = max(2, min(int(ra.get("count") or len(clips)), MAX_SEGMENTS))
    best = sorted(clips, key=lambda c: -(c.get("score") or 0))[:count]
    play = list(reversed(best))  # countdown: #N first, #1 (best) last
    n = len(play)
    segments = [{"job_id": job["id"], "idx": c["index"], "label": c.get("title") or "", "rank": n - i}
                for i, c in enumerate(play)]
    style = saved_style()
    spec = {"segments": segments, "style": style, "title": job.get("title"),
            "hook": ra.get("hook") or style["hook"]}
    opts = job.get("options") or {}
    return create(spec, account_ids=ra.get("account_ids") or opts.get("account_ids") or [],
                  auto_post=bool(ra.get("auto_post")), source_id=opts.get("source_id"))


def ingredient_options(count: int, min_seconds: float, max_seconds: float, ranking_auto: dict) -> dict:
    """Options for a clipping job that makes the raw clips of an automatic ranking."""
    return {"clips": max(2, min(count, MAX_SEGMENTS)), "min_seconds": min_seconds, "max_seconds": max_seconds,
            "captions": False, "plain": True, "account_ids": [], "auto_post": False, "ranking_auto": ranking_auto}

