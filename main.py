"""Hunter — FastAPI entrypoint: static dashboard serving + API routes."""

from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

import db.init_db as init_db_module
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


# Static assets (css/js) — keep after routes so "/" isn't shadowed.
app.mount("/static", StaticFiles(directory=Path(STATIC_DIR)), name="static")
