"""HTTP API + serves the phone app."""
import re
from pathlib import Path

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, model_validator

from . import config, jobs

app = FastAPI(title="Clipper")
jobs.load_all()

URL_RE = re.compile(r"https?://\S+")


def check_token(x_access_token: str | None = Header(default=None), token: str | None = Query(default=None)):
    if config.ACCESS_TOKEN and (x_access_token or token) != config.ACCESS_TOKEN:
        raise HTTPException(401, "Wrong or missing password")


class JobRequest(BaseModel):
    url: str
    clips: int = Field(5, ge=1, le=15)
    min_seconds: float = Field(20, ge=5, le=170)
    max_seconds: float = Field(60, ge=10, le=180)
    captions: bool = True

    @model_validator(mode="after")
    def _check(self):
        m = URL_RE.search(self.url.strip())
        if not m:
            raise ValueError("That doesn't look like a link")
        self.url = m.group(0).rstrip(").,]")
        if self.max_seconds < self.min_seconds + 5:
            self.max_seconds = self.min_seconds + 5
        return self


def public(job: dict) -> dict:
    base = f"/files/{job['id']}/"
    out = {k: v for k, v in job.items() if k != "options"}
    out["options"] = job.get("options")
    out["clips"] = [{**c, "video": base + c["video"], "thumb": base + c["thumb"]} for c in job.get("clips", [])]
    return out


@app.get("/api/health")
def health():
    return {"ok": True, "auth": bool(config.ACCESS_TOKEN)}


@app.get("/api/auth", dependencies=[Depends(check_token)])
def auth():
    return {"ok": True}


@app.post("/api/jobs", dependencies=[Depends(check_token)])
def create_job(req: JobRequest):
    job = jobs.create(req.url, req.model_dump(exclude={"url"}))
    return public(job)


@app.get("/api/jobs", dependencies=[Depends(check_token)])
def list_jobs():
    return [public(j) for j in jobs.list_jobs()]


@app.get("/api/jobs/{job_id}", dependencies=[Depends(check_token)])
def get_job(job_id: str):
    job = jobs.get(job_id)
    if not job:
        raise HTTPException(404, "Not found")
    return public(job)


@app.delete("/api/jobs/{job_id}", dependencies=[Depends(check_token)])
def delete_job(job_id: str):
    if not jobs.delete(job_id):
        raise HTTPException(404, "Not found")
    return {"ok": True}


@app.get("/files/{job_id}/{name}", dependencies=[Depends(check_token)])
def get_file(job_id: str, name: str, download: int = 0):
    if not re.fullmatch(r"[a-f0-9]{12}", job_id) or not re.fullmatch(r"clip\d{2}\.(mp4|jpg)", name):
        raise HTTPException(404, "Not found")
    path = jobs.job_dir(job_id) / name
    if not path.is_file():
        raise HTTPException(404, "Not found")
    headers = {"Cache-Control": "private, max-age=86400"}
    filename = None
    if download:
        job = jobs.get(job_id) or {}
        stem = re.sub(r"[^\w\- ]+", "", (job.get("title") or "clip"))[:40].strip() or "clip"
        filename = f"{stem} - {name}"
    return FileResponse(path, headers=headers, filename=filename)


@app.exception_handler(ValueError)
async def value_error(_: Request, exc: ValueError):
    return JSONResponse({"detail": str(exc)}, status_code=400)


# The phone app (static files). Mounted last so /api and /files win.
app.mount("/", StaticFiles(directory=Path(config.FRONTEND_DIR), html=True), name="app")
