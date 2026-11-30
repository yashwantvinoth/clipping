"""Cut, reframe, caption and encode a single clip with ffmpeg."""
import shutil
from pathlib import Path

from .media import run
from .reframe import OUT_H, OUT_W, Layout, crop_x_expr

FONTS_DIR = Path(__file__).resolve().parent / "fonts"


def video_filter(layout: Layout, src_w: int, src_h: int, captions: bool) -> str:
    if layout.mode == "crop":
        x = crop_x_expr(layout.keyframes)
        chain = f"[0:v]crop=w={layout.crop_w}:h={layout.crop_h}:x='{x}':y=0,scale={OUT_W}:{OUT_H},setsar=1"
    elif layout.mode == "fit":
        chain = (
            f"[0:v]split[a][b];"
            f"[a]scale={OUT_W}:{OUT_H}:force_original_aspect_ratio=increase,crop={OUT_W}:{OUT_H},"
            f"boxblur=24:2,eq=brightness=-0.08[bg];"
            f"[b]scale={OUT_W}:-2[fg];"
            f"[bg][fg]overlay=(W-w)/2:(H-h)/2,setsar=1"
        )
    else:  # scale: already vertical, pad to exactly 9:16
        chain = (
            f"[0:v]scale={OUT_W}:{OUT_H}:force_original_aspect_ratio=decrease,"
            f"pad={OUT_W}:{OUT_H}:(ow-iw)/2:(oh-ih)/2:color=black,setsar=1"
        )
    if captions:
        chain += ",ass=captions.ass:fontsdir=fonts"
    return chain + "[v]"


def render_clip(src: Path, out_dir: Path, name: str, start: float, end: float, layout: Layout,
                src_w: int, src_h: int, captions_ass: str | None, has_audio: bool) -> tuple[Path, Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    if captions_ass:
        (out_dir / "captions.ass").write_text(captions_ass, encoding="utf-8")
        fonts = out_dir / "fonts"
        if not fonts.exists():
            shutil.copytree(FONTS_DIR, fonts)
    out = out_dir / f"{name}.mp4"
    thumb = out_dir / f"{name}.jpg"
    cmd = [
        "ffmpeg", "-y", "-ss", f"{start:.3f}", "-t", f"{end - start:.3f}", "-i", str(src.resolve()),
        "-filter_complex", video_filter(layout, src_w, src_h, bool(captions_ass)),
        "-map", "[v]",
    ]
    if has_audio:
        cmd += ["-map", "0:a:0", "-c:a", "aac", "-b:a", "160k", "-ar", "44100"]
    cmd += [
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p",
        "-r", "30", "-movflags", "+faststart", out.name,
    ]
    run(cmd, cwd=out_dir)
    run(["ffmpeg", "-y", "-ss", "0.5", "-i", out.name, "-frames:v", "1", "-vf", "scale=360:-2", "-q:v", "4",
         thumb.name], cwd=out_dir)
    if captions_ass:
        (out_dir / "captions.ass").unlink(missing_ok=True)
        shutil.rmtree(out_dir / "fonts", ignore_errors=True)
    return out, thumb
