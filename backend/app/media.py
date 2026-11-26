"""Small ffmpeg/ffprobe helpers."""
import json
import subprocess
from pathlib import Path

import numpy as np


def run(cmd: list[str], cwd: Path | None = None) -> None:
    proc = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True)
    if proc.returncode != 0:
        tail = "\n".join(proc.stderr.strip().splitlines()[-15:])
        raise RuntimeError(f"{cmd[0]} failed:\n{tail}")


def probe_video(path: Path) -> dict:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-print_format", "json", "-show_streams", "-show_format", str(path)],
        capture_output=True, text=True, check=True,
    ).stdout
    data = json.loads(out)
    v = next((s for s in data["streams"] if s["codec_type"] == "video"), None)
    if v is None:
        raise RuntimeError("No video stream in file")
    w, h = int(v["width"]), int(v["height"])
    rot = 0
    for sd in v.get("side_data_list", []) or []:
        if "rotation" in sd:
            rot = int(sd["rotation"])
    if abs(rot) in (90, 270):
        w, h = h, w
    return {
        "width": w,
        "height": h,
        "duration": float(data["format"].get("duration", 0) or 0),
        "has_audio": any(s["codec_type"] == "audio" for s in data["streams"]),
    }


def extract_audio(src: Path, wav: Path) -> None:
    run(["ffmpeg", "-y", "-i", str(src), "-vn", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", str(wav)])


def loudness_curve(wav: Path, hop: float = 0.5) -> np.ndarray:
    """RMS loudness (dB) for each `hop`-second slice of a 16 kHz mono wav."""
    raw = np.fromfile(wav, dtype=np.int16, offset=44).astype(np.float32) / 32768.0
    n = int(16000 * hop)
    if raw.size < n:
        return np.zeros(1, dtype=np.float32)
    frames = raw[: raw.size // n * n].reshape(-1, n)
    rms = np.sqrt((frames ** 2).mean(axis=1) + 1e-10)
    return 20 * np.log10(rms)
