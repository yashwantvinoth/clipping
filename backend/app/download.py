"""Download a video from YouTube (or any site yt-dlp supports)."""
from pathlib import Path
from typing import Callable

import yt_dlp

from . import config, settings


class DownloadError(Exception):
    pass


def probe(url: str) -> dict:
    opts = {"quiet": True, "no_warnings": True, "noplaylist": True, "skip_download": True}
    if config.YTDLP_COOKIES:
        opts["cookiefile"] = config.YTDLP_COOKIES
    with yt_dlp.YoutubeDL(opts) as ydl:
        return ydl.extract_info(url, download=False)


def download(url: str, out_dir: Path, progress: Callable[[float], None]) -> tuple[Path, dict]:
    h = config.DOWNLOAD_MAX_HEIGHT

    stopped: list[BaseException] = []  # a pause/cancel raised by the progress callback

    def hook(d):
        if d.get("status") == "downloading":
            total = d.get("total_bytes") or d.get("total_bytes_estimate")
            if total:
                try:
                    progress(min(d.get("downloaded_bytes", 0) / total, 1.0))
                except BaseException as e:
                    stopped.append(e)
                    raise

    opts = {
        "format": (
            f"bv*[height<={h}][ext=mp4]+ba[ext=m4a]/"
            f"b[height<={h}][ext=mp4]/bv*[height<={h}]+ba/b[height<={h}]/b"
        ),
        "merge_output_format": "mp4",
        "outtmpl": str(out_dir / "source.%(ext)s"),
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
        "progress_hooks": [hook],
    }
    if config.YTDLP_COOKIES:
        opts["cookiefile"] = config.YTDLP_COOKIES

    try:
        info = probe(url)
    except Exception as e:  # noqa: BLE001
        raise DownloadError(f"Couldn't open that link: {e}") from e

    if info.get("_type") == "playlist":
        raise DownloadError("That's a playlist. Paste a link to a single video.")
    duration = info.get("duration") or 0
    if info.get("is_live"):
        raise DownloadError("Live streams can't be clipped until they finish.")
    max_min = float(settings.get("max_video_minutes"))
    if duration and duration > max_min * 60:
        raise DownloadError(
            f"Video is {duration / 60:.0f} min long; the limit is {max_min:.0f} min."
        )

    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=True)
    except Exception as e:  # noqa: BLE001
        if stopped:
            raise stopped[0] from None
        raise DownloadError(f"Download failed: {e}") from e

    files = sorted(p for p in out_dir.glob("source.*") if p.suffix not in (".part", ".ytdl"))
    if not files:
        raise DownloadError("Download finished but no video file was found.")
    return files[0], info
