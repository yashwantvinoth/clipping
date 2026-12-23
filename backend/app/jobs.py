"""Job store + background worker. Jobs are saved to disk so they survive restarts.

Pausing: a job can be paused on its own, or all clipping can be paused at once. A paused job stops at the next
checkpoint (between download chunks, transcription segments and clips), frees the worker for other videos, and
continues later from where it stopped (the downloaded video, transcript, chosen moments and finished clips are kept).
"""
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
MAX_RETRIES = 3  # automatic retries when ffmpeg is interrupted from outside
MAX_RESUMES = 4  # after this many restarts mid-job, give up (stops a crashing video from looping forever)
ACTIVE = ("queued", "download", "transcribe", "find", "render")


class Paused(Exception):
    pass


def job_dir(job_id: str) -> Path:
    return config.JOBS_DIR / job_id


def _save(job: dict) -> None:
    d = job_dir(job["id"])
    d.mkdir(parents=True, exist_ok=True)
    tmp = d / "job.json.tmp"
    tmp.write_text(json.dumps(job, indent=2))
    tmp.replace(d / "job.json")


# ---------------------------------------------------------------- pause state

def all_paused() -> bool:
    from . import settings
    try:
        return bool(settings.get("clipping_paused"))
    except Exception:  # noqa: BLE001
        return False


def set_all_paused(paused: bool) -> None:
    from . import settings
    settings.set_many({"clipping_paused": bool(paused)})
    if not paused:
        for j in sorted(list_jobs(), key=lambda j: j["created"]):
            if j["status"] == "paused" and not j.get("paused"):
                _resubmit(j["id"])


def pause(job_id: str) -> bool:
    with _lock:
        job = _jobs.get(job_id)
        if not job or job["status"] in ("done", "error"):
            return False
        job["paused"] = True
        if job["status"] == "queued":  # not started yet: nothing to wait for
            job.update(status="paused", stage="Paused")
        _save(job)
    return True


def resume(job_id: str) -> bool:
    with _lock:
        job = _jobs.get(job_id)
        if not job or job["status"] in ("done", "error"):
            return False
        job["paused"] = False
        _save(job)
        waiting = job["status"] == "paused"
    if waiting and not all_paused():
        _resubmit(job_id)
    return True


def retry(job_id: str) -> bool:
    """Run a failed job again, keeping whatever it finished before it failed."""
    with _lock:
        job = _jobs.get(job_id)
        if not job or job["status"] != "error":
            return False
        job.update(error=None, retries=0, resumes=0, paused=False)
        _save(job)
    if all_paused():
        update(job_id, status="paused", stage="Paused")
    else:
        _resubmit(job_id)
    return True


def _resubmit(job_id: str) -> None:
    update(job_id, status="queued", stage="Waiting in line…")
    _executor.submit(_run, job_id)


def checkpoint(job_id: str) -> None:
    """Called often by the pipeline: stops the job if it was deleted or paused."""
    from .pipeline import Cancelled
    with _lock:
        job = _jobs.get(job_id)
        if job is None:
            raise Cancelled()
        wants_pause = job.get("paused")
    if wants_pause or all_paused():
        raise Paused()


# ---------------------------------------------------------------- store

def load_all() -> None:
    _jobs.clear()
    resume_ids = []
    for f in config.JOBS_DIR.glob("*/job.json"):
        try:
            job = json.loads(f.read_text())
        except Exception:  # noqa: BLE001
            continue
        if job.get("status") in ACTIVE:
            job["resumes"] = job.get("resumes", 0) + 1
            if job["resumes"] > MAX_RESUMES:
                job.update(status="error", error="This video stopped the app several times while clipping. Try again.")
            else:  # pick up where it left off
                job.update(status="queued", stage="Continuing after a restart…")
                resume_ids.append(job["id"])
            _save(job)
        _jobs[job["id"]] = job
    for jid in sorted(resume_ids, key=lambda i: _jobs[i]["created"]):
        _executor.submit(_run, jid)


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
        "paused": False,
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


def queue_position(job_id: str) -> int | None:
    """1 = next in line (for queued jobs)."""
    with _lock:
        waiting = sorted((j for j in _jobs.values() if j["status"] == "queued"), key=lambda j: j["created"])
    for i, j in enumerate(waiting):
        if j["id"] == job_id:
            return i + 1
    return None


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
    from .media import Interrupted
    from .pipeline import Cancelled, run_pipeline

    job = get(job_id)
    if job is None or job["status"] != "queued":
        return  # deleted, or already handled (e.g. resumed twice)
    from . import queue

    try:
        checkpoint(job_id)  # paused while it waited in line
        now = time.time()
        update(job_id, started=job.get("started") or now, run_started=now, run_progress=job.get("progress", 0.0))
        kind = (job.get("options") or {}).get("kind")
        if kind == "ranking":
            from .ranking import run_job
            run_job(job_id, job["options"])
        elif kind == "ap_gather":
            from .autopilot import run_gather
            run_gather(job_id, job["options"])
        else:
            run_pipeline(job_id, job["url"], job["options"])
        queue.on_job_done(job_id)
    except Paused:
        update(job_id, status="paused", stage="Paused", run_started=None)
    except Interrupted as e:
        # Stopped from outside (app updating/closing, PC shutting down). Keep the work done so far and try again;
        # if the app is closing, the job is picked up again when it starts (see load_all).
        n = (job.get("retries") or 0) + 1
        if n > MAX_RETRIES:
            update(job_id, status="error", error=str(e), stage="Failed")
            queue.on_job_failed(job_id, str(e))
            return
        update(job_id, retries=n, status="queued", stage="Interrupted. Trying again…", run_started=None)
        threading.Timer(5, lambda: _executor.submit(_run, job_id)).start()
    except Cancelled:
        shutil.rmtree(job_dir(job_id), ignore_errors=True)
    except Exception as e:  # noqa: BLE001
        if is_cancelled(job_id):
            shutil.rmtree(job_dir(job_id), ignore_errors=True)
            return
        traceback.print_exc()
        msg = str(e).strip() or e.__class__.__name__
        update(job_id, status="error", error=msg[:600], stage="Failed")
        try:
            queue.on_job_failed(job_id, msg)
        except Exception:  # noqa: BLE001
            traceback.print_exc()
