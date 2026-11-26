"""The full clipping pipeline: link -> download -> transcribe -> pick moments -> render."""
from . import config, jobs
from .captions import build_ass
from .download import download
from .media import extract_audio, loudness_curve, probe_video
from .moments import find_moments
from .reframe import plan_layout, track_faces
from .render import render_clip
from .transcribe import transcribe

# Share of the progress bar each stage takes.
STAGES = {"download": (0.0, 0.15), "transcribe": (0.15, 0.55), "find": (0.55, 0.6), "render": (0.6, 1.0)}


class Cancelled(Exception):
    pass


def run_pipeline(job_id: str, url: str, options: dict) -> None:
    d = jobs.job_dir(job_id)
    d.mkdir(parents=True, exist_ok=True)

    def step(stage: str, label: str, frac: float = 0.0, persist: bool = False) -> None:
        if jobs.is_cancelled(job_id):
            raise Cancelled()
        a, b = STAGES[stage]
        jobs.update(job_id, persist=persist, status=stage, stage=label, progress=round(a + (b - a) * frac, 3))

    # 1. Download
    step("download", "Downloading video…", persist=True)
    src, info = download(url, d, lambda f: step("download", "Downloading video…", f))
    meta = probe_video(src)
    jobs.update(job_id, title=info.get("title"), thumbnail=info.get("thumbnail"),
                duration=meta["duration"], uploader=info.get("uploader"))

    # 2. Transcribe
    step("transcribe", "Listening to the video…", persist=True)
    wav = d / "audio.wav"
    loud = None
    words = []
    if meta["has_audio"]:
        extract_audio(src, wav)
        loud = loudness_curve(wav)
        words, _lang = transcribe(wav, lambda f: step("transcribe", "Transcribing speech…", f))
        wav.unlink(missing_ok=True)

    # 3. Pick moments
    step("find", "Finding the best moments…", persist=True)
    opts = options
    moments = find_moments(
        words, count=opts["clips"], min_len=opts["min_seconds"], max_len=opts["max_seconds"],
        loud=loud, video_duration=meta["duration"],
    )
    if meta["duration"]:
        moments = [m for m in moments if m.start < meta["duration"] - 3]
    if not moments:
        raise RuntimeError("Couldn't find any usable moments in this video.")

    # 4. Render
    clips = []
    n = len(moments)
    for i, m in enumerate(moments):
        label = f"Making clip {i + 1} of {n}…"
        step("render", label, i / n, persist=True)
        start = max(m.start - 0.15, 0)
        end = min(m.end + 0.35, meta["duration"] or m.end + 0.35)
        samples = track_faces(src, start, end)
        layout = plan_layout(samples, meta["width"], meta["height"])
        step("render", label, (i + 0.3) / n)
        ass = build_ass(words, start, end, config.CAPTION_FONT) if (opts["captions"] and words) else None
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
            "video": f"{name}.mp4",
            "thumb": f"{name}.jpg",
        })
        jobs.update(job_id, clips=clips)

    if not opts.get("keep_source"):
        src.unlink(missing_ok=True)
    jobs.update(job_id, status="done", stage="Done", progress=1.0, clips=clips)
