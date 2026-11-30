"""Disk usage and automatic cleanup of old clip videos (thumbnails and history are kept)."""
import json
import shutil
import time
from pathlib import Path

from . import config, db, jobs


def _size(path: Path) -> int:
    total = 0
    for p in path.rglob("*"):
        try:
            if p.is_file():
                total += p.stat().st_size
        except OSError:
            pass
    return total


def usage() -> dict:
    disk = shutil.disk_usage(config.DATA_DIR)
    models = Path(config.DATA_DIR) / "models"
    return {
        "clips_bytes": _size(config.JOBS_DIR),
        "models_bytes": _size(models) if models.exists() else 0,
        "data_dir": str(config.DATA_DIR),
        "disk_free": disk.free,
        "disk_total": disk.total,
        "jobs": sum(1 for _ in config.JOBS_DIR.glob("*/job.json")),
    }


def _busy(job_id: str) -> bool:
    """True if any clip from this job still needs its video file."""
    return bool(db.scalar(
        "SELECT 1 FROM clips c LEFT JOIN posts p ON p.clip_id=c.id WHERE c.job_id=? AND "
        "(c.status='pending' OR p.status IN ('scheduled','posting','processing')) LIMIT 1", (job_id,)))


def cleanup(days: int, actor: str = "system") -> dict:
    """Delete clip videos older than `days` that are no longer needed (posted, rejected or never used)."""
    cutoff = time.time() - days * 86400
    freed, cleaned = 0, 0
    for jf in config.JOBS_DIR.glob("*/job.json"):
        try:
            job = json.loads(jf.read_text())
        except ValueError:
            continue
        if job.get("status") not in ("done", "error") or job.get("cleaned") or job.get("created", 0) > cutoff:
            continue
        if _busy(job["id"]):
            continue
        d = jf.parent
        for p in list(d.glob("*.mp4")) + list(d.glob("source.*")) + list(d.glob("*.wav")):
            try:
                freed += p.stat().st_size
                p.unlink()
            except OSError:
                pass
        jobs.update(job["id"], cleaned=True) if jobs.get(job["id"]) else None
        cleaned += 1
    if cleaned:
        db.log(f"Cleaned up videos from {cleaned} old clipping job{'s' if cleaned != 1 else ''} and freed "
               f"{freed / 1e9:.2f} GB (thumbnails and stats are kept).", kind="general", actor=actor)
    return {"cleaned": cleaned, "freed_bytes": freed}
