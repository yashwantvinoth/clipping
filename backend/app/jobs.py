"""Job store + background worker. Jobs are saved to disk so they survive restarts."""
import json
import shutil
import threading
import time
import traceback
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from . import config

_lock = threading.Lock()
_jobs: dict[str, dict] = {}
_executor = ThreadPoolExecutor(max_workers=1)  # clipping is CPU heavy; one at a time


def job_dir(job_id: str) -> Path:
    return config.JOBS_DIR / job_id


def _save(job: dict) -> None:
    d = job_dir(job["id"])
    d.mkdir(parents=True, exist_ok=True)
    tmp = d / "job.json.tmp"
    tmp.write_text(json.dumps(job, indent=2))
    tmp.replace(d / "job.json")


def load_all() -> None:
    _jobs.clear()
    for f in config.JOBS_DIR.glob("*/job.json"):
        try:
            job = json.loads(f.read_text())
        except Exception:  # noqa: BLE001
            continue
        if job.get("status") not in ("done", "error"):
            job.update(status="error", error="The server restarted while this was running. Try again.")
            _save(job)
        _jobs[job["id"]] = job


def create(url: str, options: dict) -> dict:
    job = {
        "id": uuid.uuid4().hex[:12],
        "url": url,
        "options": options,
        "status": "queued",
        "stage": "Waiting in line…",
        "progress": 0.0,
        "title": None,
        "thumbnail": None,
        "clips": [],
        "error": None,
        "created": time.time(),
    }
    with _lock:
        _jobs[job["id"]] = job
        _save(job)
    _executor.submit(_run, job["id"])
    return job


def get(job_id: str) -> dict | None:
    with _lock:
        j = _jobs.get(job_id)
        return json.loads(json.dumps(j)) if j else None


def list_jobs(limit: int | None = None) -> list[dict]:
    with _lock:
        out = sorted((json.loads(json.dumps(j)) for j in _jobs.values()), key=lambda j: -j["created"])
    return out[:limit] if limit else out


def update(job_id: str, persist: bool = True, **fields) -> None:
    with _lock:
        job = _jobs.get(job_id)
        if not job:
            return
        job.update(fields)
        if persist:
            _save(job)


def delete(job_id: str) -> bool:
    with _lock:
        job = _jobs.pop(job_id, None)
    if job is None:
        return False
    shutil.rmtree(job_dir(job_id), ignore_errors=True)
    return True


def is_cancelled(job_id: str) -> bool:
    with _lock:
        return job_id not in _jobs


def _run(job_id: str) -> None:
    from .pipeline import Cancelled, run_pipeline

    job = get(job_id)
    if job is None:
        return
    from . import queue

    try:
        run_pipeline(job_id, job["url"], job["options"])
        queue.on_job_done(job_id)
    except Cancelled:
        shutil.rmtree(job_dir(job_id), ignore_errors=True)
    except Exception as e:  # noqa: BLE001
        traceback.print_exc()
        msg = str(e).strip() or e.__class__.__name__
        update(job_id, status="error", error=msg[:600], stage="Failed")
        try:
            queue.on_job_failed(job_id, msg)
        except Exception:  # noqa: BLE001
            traceback.print_exc()
