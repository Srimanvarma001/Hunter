"""Hunter — FastAPI entrypoint: static dashboard serving + API routes.

Routes validate input and orchestrate; all SQL lives in db/queries.py.
"""

import threading
import time
import uuid
from datetime import datetime
from pathlib import Path

from fastapi import BackgroundTasks, Body, FastAPI, File, HTTPException, UploadFile
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

import db.init_db as init_db_module
import db.queries as queries
from config import DISCOVERY_DELAY_SECONDS, STATIC_DIR, UPLOADS_DIR
from db.connection import get_connection
from modules import cover_letter as cover_letter_module
from modules import cv_parser
from modules import discovery as discovery_module
from modules import matching as matching_module

app = FastAPI(title="Hunter")

# --- discovery state (Phase 5) ------------------------------------------------
# Single-user local tool — a module-level dict is sufficient (no Redis).
# Protected by a lock because background tasks run in a threadpool.
_discovery_lock = threading.Lock()
_discovery_state: dict = {
    "run_id": None,
    "state": "idle",  # idle | running | done | error
    "companies_done": 0,
    "companies_total": 0,
    "new_jobs": 0,
    "matched": 0,
    "errors": [],
}


def _run_discovery_task(run_id: str, company_id: int | None) -> None:
    """Background worker for discovery — updates _discovery_state incrementally."""
    try:
        companies = queries.list_companies()
        if company_id is not None:
            companies = [c for c in companies if c["id"] == company_id]
            if not companies:
                with _discovery_lock:
                    _discovery_state.update(
                        {
                            "run_id": run_id,
                            "state": "error",
                            "companies_done": 0,
                            "companies_total": 0,
                            "new_jobs": 0,
                            "matched": 0,
                            "errors": [{"company": str(company_id), "reason": f"no company with id {company_id}"}],
                        }
                    )
                return

        total = len(companies)
        with _discovery_lock:
            _discovery_state.update(
                {
                    "run_id": run_id,
                    "state": "running",
                    "companies_done": 0,
                    "companies_total": total,
                    "new_jobs": 0,
                    "matched": 0,
                    "errors": [],
                }
            )

        new_jobs_total = 0
        errors: list[dict] = []

        for idx, company in enumerate(companies):
            ats_type = (company.get("ats_type") or "").strip().lower()
            careers_url = company.get("careers_url") or ""
            company_name = company.get("name") or f"company #{company['id']}"

            if ats_type == "unsupported" or ats_type not in ("greenhouse", "lever"):
                errors.append({"company": company_name, "reason": "unsupported ATS — skipped"})
                with _discovery_lock:
                    _discovery_state["companies_done"] = idx + 1
                    _discovery_state["errors"] = list(errors)
                if idx < len(companies) - 1 and DISCOVERY_DELAY_SECONDS:
                    time.sleep(DISCOVERY_DELAY_SECONDS)
                continue

            try:
                if ats_type == "greenhouse":
                    fetched = discovery_module.fetch_greenhouse(careers_url)
                else:
                    fetched = discovery_module.fetch_lever(careers_url)

                inserted = queries.upsert_jobs(company, fetched)
                new_jobs_total += inserted

                # Update last_checked on success.
                now = datetime.now().isoformat(timespec="seconds")
                conn = get_connection()
                try:
                    conn.execute("UPDATE companies SET last_checked = ? WHERE id = ?", (now, company["id"]))
                    conn.commit()
                finally:
                    conn.close()

                with _discovery_lock:
                    _discovery_state["new_jobs"] = new_jobs_total
                    _discovery_state["errors"] = list(errors)

            except Exception as exc:  # noqa: BLE001 — per-company, never abort batch
                # Preserve network/validation details for the UI.
                msg = str(exc) if str(exc) else type(exc).__name__
                # requests adds extra context; keep it short.
                errors.append({"company": company_name, "reason": msg[:300]})
                with _discovery_lock:
                    _discovery_state["errors"] = list(errors)

            with _discovery_lock:
                _discovery_state["companies_done"] = idx + 1

            if idx < len(companies) - 1 and DISCOVERY_DELAY_SECONDS:
                time.sleep(DISCOVERY_DELAY_SECONDS)

        # Phase 6: score every newly discovered (still unscored) job.
        matched = 0
        try:
            result = matching_module.match_new_jobs()
            matched = int(result.get("matched", 0) or 0)
            with _discovery_lock:
                _discovery_state["matched"] = matched
        except Exception as exc:  # noqa: BLE001 — matching must not abort discovery batch
            errors.append({"company": "_matching", "reason": f"matching error: {exc}"[:300]})

        with _discovery_lock:
            _discovery_state.update(
                {
                    "state": "done",
                    "companies_done": total,
                    "companies_total": total,
                    "new_jobs": new_jobs_total,
                    "matched": matched,
                    "errors": list(errors),
                }
            )

    except Exception as exc:  # noqa: BLE001 — top-level guard
        with _discovery_lock:
            _discovery_state.update(
                {
                    "state": "error",
                    "errors": [{"company": "_system", "reason": str(exc)[:500]}],
                }
            )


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


# --- discovery (Phase 5) ---------------------------------------------------


@app.post("/api/discovery/run", status_code=202)
def trigger_discovery(
    background_tasks: BackgroundTasks,
    payload: dict = Body(default={}),
) -> dict:
    """Trigger discovery + dedupe for all companies (or one when company_id set).

    Runs as a background task; poll GET /api/discovery/status for progress.
    """
    raw_id = payload.get("company_id") if isinstance(payload, dict) else None
    if raw_id is None and isinstance(payload, dict):
        raw_id = payload.get("companyId") or payload.get("id")
    company_id = None
    if raw_id is not None:
        try:
            company_id = int(raw_id)
        except (TypeError, ValueError):
            raise HTTPException(400, "company_id must be an integer") from None
        if queries.get_company(company_id) is None:
            raise HTTPException(404, f"no company with id {company_id}")

    run_id = uuid.uuid4().hex[:8]
    # Seed the state synchronously so the poller sees "running" immediately.
    with _discovery_lock:
        _discovery_state.update(
            {
                "run_id": run_id,
                "state": "running",
                "companies_done": 0,
                "companies_total": 0,
                "new_jobs": 0,
                "matched": 0,
                "errors": [],
            }
        )
    background_tasks.add_task(_run_discovery_task, run_id, company_id)
    return {"started": True, "run_id": run_id}


@app.get("/api/discovery/status")
def discovery_status() -> dict:
    """Poll progress of the running (or last) discovery run."""
    with _discovery_lock:
        return dict(_discovery_state)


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


# --- cover letters (Phase 7) -------------------------------------------------


@app.post("/api/jobs/{job_id}/cover-letter")
def generate_cover_letter(job_id: int, payload: dict = Body(default={})) -> dict:
    """Generate (or regenerate) a tailored cover letter for a job.

    Uses cv_data + matched profile (or profile_id from body) to call Claude.
    Stores the result in jobs.cover_letter and returns it. Regeneration
    overwrites the existing letter (UI confirms before calling).
    """
    job = queries.get_job(job_id)
    if job is None:
        raise HTTPException(404, f"no job with id {job_id}")

    cv = queries.get_cv()
    if not cv:
        raise HTTPException(400, "no CV found — upload and parse a CV first")

    # Resolve profile: explicit payload.profile_id > job.profile_id > first profile > None
    profile = None
    requested_profile_id = None
    if isinstance(payload, dict):
        requested_profile_id = payload.get("profile_id") or payload.get("profileId")
    if requested_profile_id is not None:
        try:
            requested_profile_id = int(requested_profile_id)
        except (TypeError, ValueError):
            raise HTTPException(400, "profile_id must be an integer") from None
        profile = queries.get_profile(requested_profile_id)
        if profile is None:
            raise HTTPException(404, f"no profile with id {requested_profile_id}")
    elif job.get("profile_id"):
        profile = queries.get_profile(job["profile_id"])
    else:
        # Fall back to first profile if any
        all_profiles = queries.list_profiles()
        profile = all_profiles[0] if all_profiles else None

    try:
        letter = cover_letter_module.generate_cover_letter(cv, job, profile)
    except cover_letter_module.CoverLetterError as exc:
        raise HTTPException(500, str(exc)) from None

    # Persist to job row
    try:
        updated = queries.update_job(job_id, cover_letter=letter)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    if updated is None:
        raise HTTPException(404, f"no job with id {job_id}")

    return {"cover_letter": letter, "job": updated}


@app.get("/api/jobs/{job_id}/cover-letter")
def get_cover_letter(job_id: int) -> dict:
    """Fetch the stored cover letter for a job (if any)."""
    job = queries.get_job(job_id)
    if job is None:
        raise HTTPException(404, f"no job with id {job_id}")
    return {"cover_letter": job.get("cover_letter"), "job": job}


# Static assets (css/js) — keep after routes so "/" isn't shadowed.
app.mount("/static", StaticFiles(directory=Path(STATIC_DIR)), name="static")
