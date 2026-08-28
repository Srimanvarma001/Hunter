"""Hunter — FastAPI entrypoint: static dashboard serving + API routes.

Routes validate input and orchestrate; all SQL lives in db/queries.py.
"""

from datetime import datetime
from pathlib import Path

from fastapi import Body, FastAPI, File, HTTPException, UploadFile
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

import db.init_db as init_db_module
import db.queries as queries
from config import STATIC_DIR, UPLOADS_DIR
from db.connection import get_connection
from modules import cv_parser
from modules import discovery as discovery_module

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


# --- CV (Phase 2: upload & parsing) -----------------------------------------


@app.get("/api/cv")
def get_cv() -> dict:
    """Get parsed CV data (or {"cv": null} if none uploaded yet)."""
    return {"cv": queries.get_cv()}


@app.post("/api/cv/upload")
async def upload_cv(file: UploadFile = File(...)) -> dict:
    """Save the upload to uploads/, extract text, parse via Claude, upsert."""
    filename = Path(file.filename or "").name
    suffix = Path(filename).suffix.lower()
    if suffix not in (".pdf", ".docx"):
        raise HTTPException(400, "unsupported file type — upload a .pdf or .docx")

    UPLOADS_DIR.mkdir(parents=True, exist_ok=True)
    stamped = f"cv_{datetime.now().strftime('%Y-%m-%d_%H%M%S')}{suffix}"
    dest = UPLOADS_DIR / stamped
    dest.write_bytes(await file.read())

    try:
        text = cv_parser.extract_text(dest)
    except cv_parser.CVParseError as exc:
        raise HTTPException(400, str(exc)) from None

    try:
        cv = cv_parser.parse_with_claude(text)
    except cv_parser.CVParseError as exc:
        raise HTTPException(500, str(exc)) from None

    cv["raw_file_path"] = str(dest)
    return {"cv": queries.upsert_cv(cv)}


@app.put("/api/cv")
def save_cv(payload: dict = Body(...)) -> dict:
    """Save manual corrections to the parsed CV (preserves raw_file_path)."""
    existing = queries.get_cv() or {}
    data = dict(payload)
    data.setdefault("raw_file_path", existing.get("raw_file_path"))
    return {"cv": queries.upsert_cv(data)}


# --- profiles (Phase 3: Role Profiles) ---------------------------------------

@app.get("/api/profiles")
def list_profiles() -> list[dict]:
    """List all role profiles."""
    return queries.list_profiles()


@app.post("/api/profiles")
def create_profile(payload: dict = Body(...)) -> dict:
    """Create a role profile. Required: name. Optional: target_keywords, cv_summary."""
    name = payload.get("name")
    target_keywords = payload.get("target_keywords", "")
    cv_summary = payload.get("cv_summary", "")
    try:
        return queries.create_profile(name, target_keywords, cv_summary)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None


@app.put("/api/profiles/{profile_id}")
def update_profile(profile_id: int, payload: dict = Body(...)) -> dict:
    """Edit a role profile."""
    if not payload:
        raise HTTPException(400, "empty patch — send at least one field")
    try:
        profile = queries.update_profile(profile_id, **payload)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    if profile is None:
        raise HTTPException(404, f"no profile with id {profile_id}")
    return profile


@app.delete("/api/profiles/{profile_id}")
def delete_profile(profile_id: int) -> dict:
    """Delete a role profile. Orphans jobs.profile_id."""
    deleted = queries.delete_profile(profile_id)
    if not deleted:
        raise HTTPException(404, f"no profile with id {profile_id}")
    return {"ok": True}


# --- companies (Phase 4: Company List & ATS Detection) ------------------------


@app.get("/api/companies")
def list_companies() -> list[dict]:
    """List all tracked companies."""
    return queries.list_companies()


@app.post("/api/companies")
def create_company(payload: dict = Body(...)) -> dict:
    """Add a company (name + careers URL). ATS type is auto-detected."""
    name = payload.get("name")
    careers_url = payload.get("careers_url") or payload.get("careersUrl") or payload.get("url")
    if not name or not str(name).strip():
        raise HTTPException(400, "company name is required")
    if not careers_url or not str(careers_url).strip():
        raise HTTPException(400, "careers URL is required")
    ats_type = discovery_module.detect_ats_type(str(careers_url).strip())
    try:
        return queries.create_company(name, careers_url, ats_type)
    except ValueError as exc:
        msg = str(exc)
        if "already exists" in msg:
            raise HTTPException(409, msg) from None
        raise HTTPException(400, msg) from None


@app.put("/api/companies/{company_id}")
def update_company(company_id: int, payload: dict = Body(...)) -> dict:
    """Edit a company (rename / fix URL, re-detect ATS)."""
    if not payload:
        raise HTTPException(400, "empty patch — send at least one field")
    # Whitelist and re-detect ats_type when careers_url changes.
    allowed = {"name", "careers_url", "careersUrl", "url"}
    unknown = set(payload) - allowed
    # Also allow ats_type if caller explicitly sends it (tests), but normally we compute.
    if unknown and not unknown.issubset({"ats_type"}):
        # Filter to known keys for error reporting
        bad = unknown - {"ats_type"}
        if bad:
            raise HTTPException(400, f"not editable: {', '.join(sorted(bad))}")
    updates: dict = {}
    if "name" in payload:
        updates["name"] = payload["name"]
    # Accept careers_url alias variants
    url_val = None
    for key in ("careers_url", "careersUrl", "url"):
        if key in payload:
            url_val = payload[key]
            break
    if url_val is not None:
        updates["careers_url"] = url_val
        updates["ats_type"] = discovery_module.detect_ats_type(str(url_val).strip())
    if "ats_type" in payload and "careers_url" not in updates and "careersUrl" not in payload and "url" not in payload:
        # Allow explicit ats_type override (rare, but keep queries logic consistent)
        updates["ats_type"] = payload["ats_type"]
    try:
        company = queries.update_company(company_id, **updates)
    except ValueError as exc:
        msg = str(exc)
        if "already exists" in msg:
            raise HTTPException(409, msg) from None
        raise HTTPException(400, msg) from None
    if company is None:
        raise HTTPException(404, f"no company with id {company_id}")
    return company


@app.delete("/api/companies/{company_id}")
def delete_company(company_id: int) -> dict:
    """Remove a company (jobs orphaned, kept)."""
    deleted = queries.delete_company(company_id)
    if not deleted:
        raise HTTPException(404, f"no company with id {company_id}")
    return {"ok": True}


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
