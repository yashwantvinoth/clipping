"""Small ffmpeg/ffprobe helpers."""
import json
import subprocess
import sys
from pathlib import Path

import numpy as np


# On Windows, don't open a console window for ffmpeg (closing that window would kill it mid-clip).
NO_WINDOW = {"creationflags": 0x08000000} if sys.platform == "win32" else {}


class Interrupted(RuntimeError):
    """ffmpeg was stopped from outside (app closing/updating, PC shutting down): worth trying again."""


def run(cmd: list[str], cwd: Path | None = None) -> None:
    proc = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, errors="replace", **NO_WINDOW)
    if proc.returncode != 0:
        err = proc.stderr.strip()
        if "received signal" in err or proc.returncode < 0:
            raise Interrupted(f"{cmd[0]} was interrupted (the app or PC was closing). It will try again.")
        # Show the actual error lines, not ffmpeg's encoding statistics.
        lines = [ln for ln in err.splitlines() if ln.strip() and not ln.startswith(("[libx264", "[aac"))]
        tail = "\n".join(lines[-8:])
        raise RuntimeError(f"{cmd[0]} failed:\n{tail}")


def probe_video(path: Path) -> dict:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-print_format", "json", "-show_streams", "-show_format", str(path)],
        capture_output=True, text=True, check=True, errors="replace", **NO_WINDOW,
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


def run_progress(cmd: list[str], total_seconds: float, on_progress, cwd: Path | None = None) -> None:
    """Run ffmpeg reporting progress (0..1). If on_progress raises (pause/cancel), ffmpeg is stopped and it re-raises."""
    import threading
    cmd = [cmd[0], "-progress", "pipe:1", "-nostats", *cmd[1:]]
    proc = subprocess.Popen(cmd, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, errors="replace",
                            **NO_WINDOW)
    err_lines: list[str] = []
    t = threading.Thread(target=lambda: err_lines.extend(proc.stderr), daemon=True)  # drain stderr
    t.start()
    try:
        for line in proc.stdout:
            if line.startswith("out_time_us=") or line.startswith("out_time_ms="):
                try:
                    secs = int(line.split("=", 1)[1]) / 1e6
                except ValueError:
                    continue
                if total_seconds > 0:
                    on_progress(min(max(secs / total_seconds, 0.0), 1.0))
    except BaseException:
        proc.kill()
        proc.wait()
        raise
    proc.wait()
    t.join(timeout=5)
    if proc.returncode != 0:
        err = "".join(err_lines).strip()
        if "received signal" in err or proc.returncode < 0:
            raise Interrupted(f"{cmd[0]} was interrupted (the app or PC was closing). It will try again.")
        lines = [ln for ln in err.splitlines() if ln.strip() and not ln.startswith(("[libx264", "[aac"))]
        raise RuntimeError(f"{cmd[0]} failed:\n" + "\n".join(lines[-8:]))
