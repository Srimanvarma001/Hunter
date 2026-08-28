"""Hunter — FastAPI entrypoint: static dashboard serving + API routes.

Routes validate input and orchestrate; all SQL lives in db/queries.py.
"""

from pathlib import Path

from fastapi import Body, FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

import db.init_db as init_db_module
import db.queries as queries
from config import STATIC_DIR
from db.connection import get_connection

app = FastAPI(title="Hunter")


@app.on_event("startup")
def startup() -> None:
    """Create tables if missing (idempotent)."""
    init_db_module.init_db()


@app.get("/")
def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/api/health")
def health() -> dict:
    try:
        conn = get_connection()
        try:
            tables = {
                row["name"]
                for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table'"
                )
            }
        finally:
            conn.close()
        ok = {"profiles", "cv_data", "companies", "jobs"}.issubset(tables)
        return {"ok": ok, "db": "ok" if ok else "missing tables"}
    except Exception:
        return {"ok": False, "db": "error"}


# --- jobs (Phase 1: editable tracker) ----------------------------------------


@app.get("/api/jobs")
def list_jobs(
    status: str | None = None, applied: str | None = None, sort: str = "match_percent:desc"
) -> list[dict]:
    return queries.list_jobs(status=status, applied=applied, sort=sort)


@app.patch("/api/jobs/{job_id}")
def patch_job(job_id: int, payload: dict = Body(...)) -> dict:
    """Inline-edit any whitelisted cell of a job row."""
    if not payload:
        raise HTTPException(400, "empty patch — send at least one field")
    try:
        job = queries.update_job(job_id, **payload)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    if job is None:
        raise HTTPException(404, f"no job with id {job_id}")
    return job


# Static assets (css/js) — keep after routes so "/" isn't shadowed.
app.mount("/static", StaticFiles(directory=Path(STATIC_DIR)), name="static")
