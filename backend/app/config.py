"""Settings, read from environment variables."""
import os
from pathlib import Path

DATA_DIR = Path(os.environ.get("DATA_DIR", Path(__file__).resolve().parents[2] / "data"))
JOBS_DIR = DATA_DIR / "jobs"
FRONTEND_DIR = Path(os.environ.get("FRONTEND_DIR", Path(__file__).resolve().parents[2] / "frontend"))

# Whisper model: tiny / base / small / medium / large-v3. Bigger = more accurate, slower.
WHISPER_MODEL = os.environ.get("WHISPER_MODEL", "base")
WHISPER_DEVICE = os.environ.get("WHISPER_DEVICE", "auto")  # auto / cpu / cuda
WHISPER_COMPUTE = os.environ.get("WHISPER_COMPUTE", "default")

MAX_VIDEO_MINUTES = float(os.environ.get("MAX_VIDEO_MINUTES", "360"))
DOWNLOAD_MAX_HEIGHT = int(os.environ.get("DOWNLOAD_MAX_HEIGHT", "1080"))

# Optional: if set, the app asks for this password before it can be used.
ACCESS_TOKEN = os.environ.get("ACCESS_TOKEN", "").strip()

# Optional: path to a cookies.txt file for yt-dlp (helps if YouTube blocks downloads).
YTDLP_COOKIES = os.environ.get("YTDLP_COOKIES", "").strip()

CAPTION_FONT = os.environ.get("CAPTION_FONT", "DejaVu Sans")  # bundled in app/fonts

JOBS_DIR.mkdir(parents=True, exist_ok=True)
