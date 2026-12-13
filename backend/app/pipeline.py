"""The full clipping pipeline: link -> download -> transcribe -> pick moments -> render."""
import json
import time

import numpy as np
from dataclasses import asdict
from pathlib import Path

from . import ai, config, db, jobs, settings
from .captions import build_ass
from .download import download
from .media import extract_audio, loudness_curve, probe_video
from .moments import find_moments
from .reframe import plan_layout, track_faces
from .render import render_clip
from .models import Moment, Word
from .transcribe import transcribe

# Share of the progress bar each stage takes.
STAGES = {"download": (0.0, 0.15), "transcribe": (0.15, 0.55), "find": (0.55, 0.6), "render": (0.6, 1.0)}


class Cancelled(Exception):
    pass


def run_pipeline(job_id: str, url: str, options: dict) -> None:
    d = jobs.job_dir(job_id)
    d.mkdir(parents=True, exist_ok=True)

    cur = jobs.get(job_id) or {}
    stage_times = dict(cur.get("stage_times") or {})

    def step(stage: str, label: str, frac: float = 0.0, persist: bool = False) -> None:
        jobs.checkpoint(job_id)  # stops here if the job was deleted or paused
        a, b = STAGES[stage]
        extra = {}
        if stage not in stage_times:
            stage_times[stage] = time.time()
            extra = {"stage_times": dict(stage_times)}
            persist = True
        jobs.update(job_id, persist=persist, status=stage, stage=label, progress=round(a + (b - a) * frac, 3), **extra)

    # Work saved by an earlier, paused run of this job (so it continues instead of starting over).
    cache_file = d / "progress.json"
    cache = json.loads(cache_file.read_text()) if cache_file.is_file() else {}

    def save_cache(**kw) -> None:
        cache.update(kw)
        tmp = d / "progress.json.tmp"
        tmp.write_text(json.dumps(cache))
        tmp.replace(cache_file)

    # 1. Download (or use a video file uploaded from this PC)
    if options.get("local_file"):
        src = Path(options["local_file"])
        if not src.is_file():
            raise RuntimeError("The uploaded video file is missing. Please upload it again.")
        info = {"title": options.get("title") or src.stem}
    elif cache.get("src") and (d / cache["src"]).is_file():
        src, info = d / cache["src"], cache.get("info") or {}
    else:
        step("download", "Downloading video…", persist=True)
        src, info = download(url, d, lambda f: step("download", "Downloading video…", f))
        keep = ("title", "thumbnail", "uploader", "channel", "creator", "webpage_url")
        save_cache(src=src.name, info={k: info.get(k) for k in keep if info.get(k) is not None})
    meta = probe_video(src)
    jobs.update(job_id, title=info.get("title"), thumbnail=info.get("thumbnail"),
                duration=meta["duration"], uploader=info.get("uploader"))

    # 2. Transcribe
    step("transcribe", "Listening to the video…", persist=True)
    wav = d / "audio.wav"
    loud = None
    words = []
    if "words" in cache:
        words = [Word(**w) for w in cache["words"]]
        loud = np.array(cache["loud"], dtype=np.float32) if cache.get("loud") is not None else None
    elif meta["has_audio"]:
        extract_audio(src, wav)
        loud = loudness_curve(wav)
        words, _lang = transcribe(wav, lambda f: step("transcribe", "Transcribing speech…", f))
        wav.unlink(missing_ok=True)
        save_cache(words=[asdict(w) for w in words], loud=[round(float(x), 2) for x in loud])
    else:
        save_cache(words=[], loud=None)

    # Who to credit: the channel being watched, or the video's uploader.
    credit_name = None
    if opts_src := options.get("source_id"):
        credit_name = db.scalar("SELECT name FROM sources WHERE id=?", (opts_src,))
    credit_name = credit_name or info.get("channel") or info.get("uploader") or info.get("creator")
    credit_url = info.get("webpage_url") or url
    jobs.update(job_id, credit_name=credit_name, credit_url=credit_url)

    # 3. Pick moments
    step("find", "Finding the best moments…", persist=True)
    opts = options
    moments = [Moment(**m) for m in cache["moments"]] if "moments" in cache else None
    if moments is None and words and ai.enabled():
        step("find", "Claude is picking the best moments…", 0.3, persist=True)
        try:
            moments = ai.pick_moments(words, opts["clips"], opts["min_seconds"], opts["max_seconds"], info.get("title"))
            jobs.update(job_id, picked_by="ai")
        except ai.AIError as e:
            db.log(f"Smart clips (AI) didn't work for “{info.get('title')}”, so the built-in picker was used: {e}",
                   level="warn", kind="job", ref=f"job:{job_id}")
    if moments is None:
        moments = find_moments(
            words, count=opts["clips"], min_len=opts["min_seconds"], max_len=opts["max_seconds"],
            loud=loud, video_duration=meta["duration"],
        )
    save_cache(moments=[asdict(m) for m in moments])
    if meta["duration"]:
        moments = [m for m in moments if m.start < meta["duration"] - 3]
    if not moments:
        raise RuntimeError("Couldn't find any usable moments in this video.")

    # 4. Render
    clips = [c for c in (cur.get("clips") or []) if (d / c["video"]).is_file()]  # made before a pause
    done = {c["index"] for c in clips}
    n = len(moments)
    jobs.update(job_id, clips_total=n)
    for i, m in enumerate(moments):
        if i + 1 in done:
            continue
        label = f"Making clip {i + 1} of {n}…"
        step("render", label, i / n, persist=True)
        start = max(m.start - 0.15, 0)
        end = min(m.end + 0.35, meta["duration"] or m.end + 0.35)
        samples = track_faces(src, start, end)
        layout = plan_layout(samples, meta["width"], meta["height"])
        step("render", label, (i + 0.3) / n)
        style = opts.get("caption_style") or settings.get("caption_style")
        title_card = opts.get("title_card")
        if title_card is None:
            title_card = settings.get("title_card")
        credit = f"Credit: {credit_name}" if (credit_name and settings.get("credit_overlay")) else None
        ass = None
        if opts.get("plain"):  # raw ingredient for a ranking video: no text burned in
            pass
        elif opts["captions"] and words:
            ass = build_ass(words, start, end, config.CAPTION_FONT, style=style, title=m.title if title_card else None,
                            credit=credit)
        elif title_card or credit:
            ass = build_ass([], start, end, config.CAPTION_FONT, style=style, title=m.title if title_card else None,
                            credit=credit)
        name = f"clip{i + 1:02d}"
        render_clip(src, d, name, start, end, layout, meta["width"], meta["height"], ass, meta["has_audio"])
        clips.append({
            "index": i + 1,
            "title": m.title,
            "text": m.text,
            "start": round(start, 2),
            "end": round(end, 2),
            "duration": round(end - start, 1),
            "score": round(m.score, 2),
            "layout": layout.mode,
            "caption": m.caption,
            "video": f"{name}.mp4",
            "thumb": f"{name}.jpg",
            # word timings relative to the clip, so a ranking video can caption it later
            "words": [[round(max(w.start - start, 0), 2), round(min(w.end, end) - start, 2), w.text]
                      for w in words if w.end > start and w.start < end],
            "captioned": bool(ass),  # text already burned into the video
        })
        clips.sort(key=lambda c: c["index"])
        jobs.update(job_id, clips=clips)

    if not opts.get("keep_source"):
        src.unlink(missing_ok=True)
    cache_file.unlink(missing_ok=True)
    jobs.update(job_id, status="done", stage="Done", progress=1.0, clips=clips)
