"""All SQL lives here — modules and routes never inline SQL.

Every function takes/returns plain dicts (sqlite3.Row converted), so callers
never touch raw tuples. No side effects beyond the DB.
"""

import json
import sqlite3
from datetime import datetime

from config import JOB_STATUSES
from db.connection import get_connection

# Whitelist of jobs columns the API may write (PATCH /api/jobs/{id}).
# date_applied is deliberately NOT here — it is derived from status (rule 3.5).
EDITABLE_JOB_FIELDS = frozenset(
    {
        "status",
        "applied",
        "company",
        "role",
        "pay",
        "notes",
        "cover_letter",
        "match_percent",
        "profile_used",
        "extra_1",
        "extra_2",
        "extra_3",
    }
)

# Sort keys the API may use in `?sort=field:dir` — never interpolate user
# input into ORDER BY directly.
SORTABLE_JOB_FIELDS = frozenset(
    {"match_percent", "date_found", "date_applied", "company", "role", "status", "applied"}
)

# Rule 3.5: these statuses mean "applied".
APPLIED_STATUSES = ("applied", "interview", "rejected")


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _to_dicts(rows: list[sqlite3.Row]) -> list[dict]:
    return [dict(row) for row in rows]


# --- jobs -------------------------------------------------------------------


def list_jobs(status=None, applied=None, sort="match_percent:desc"):
    """List jobs, optionally filtered, sorted by `field:dir` (NULLs last)."""
    field, _, direction = (sort or "match_percent:desc").partition(":")
    if field not in SORTABLE_JOB_FIELDS:
        field = "match_percent"
    direction = "ASC" if direction.strip().lower() == "asc" else "DESC"

    clauses, params = [], []
    if status is not None:
        clauses.append("status = ?")
        params.append(status)
    if applied is not None:
        clauses.append("applied = ?")
        params.append(applied)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""

    # `IS NULL` sorts 0 for values / 1 for NULL, so NULLs land last either way.
    sql = f"""
        SELECT * FROM jobs {where}
        ORDER BY {field} IS NULL, {field} {direction}, id ASC
    """
    conn = get_connection()
    try:
        return _to_dicts(conn.execute(sql, params).fetchall())
    finally:
        conn.close()


def get_job(job_id):
    """Fetch one job as a dict, or None if it doesn't exist."""
    conn = get_connection()
    try:
        row = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
        return dict(row) if row else None
    finally:
        conn.close()


def update_job(job_id, **fields):
    """Whitelisted, parameterized partial update. Returns the updated row.

    Raises ValueError on a non-editable field, a bad status, or a bad
    match_percent. Returns None if the job doesn't exist.

    Rule 3.5: setting `status` also syncs `applied`, and moving to `applied`
    stamps `date_applied` (unless the caller set it explicitly).
    """
    unknown = set(fields) - EDITABLE_JOB_FIELDS
    if unknown:
        raise ValueError(f"not editable: {', '.join(sorted(unknown))}")
    if "status" in fields and fields["status"] not in JOB_STATUSES:
        raise ValueError(f"status must be one of: {', '.join(JOB_STATUSES)}")
    if "match_percent" in fields and fields["match_percent"] is not None:
        try:
            fields["match_percent"] = int(fields["match_percent"])
        except (TypeError, ValueError):
            raise ValueError("match_percent must be a number") from None

    updates = dict(fields)
    if "status" in updates:
        updates.setdefault(
            "applied", "yes" if updates["status"] in APPLIED_STATUSES else "no"
        )
        if updates["status"] == "applied":
            updates.setdefault("date_applied", _now())

    if not updates:
        return get_job(job_id)

    set_sql = ", ".join(f"{column} = ?" for column in updates)
    params = list(updates.values()) + [job_id]

    conn = get_connection()
    try:
        cur = conn.execute(f"UPDATE jobs SET {set_sql} WHERE id = ?", params)
        conn.commit()
        if cur.rowcount == 0:
            return None
    finally:
        conn.close()
    return get_job(job_id)


# --- cv_data (Phase 2: CV upload & parsing) ---------------------------------
# JSON-array columns (skills / experience / education) are decoded to Python
# lists when read and re-encoded when written — callers only ever see lists.


def _json_decode(value):
    """Decode a JSON-as-TEXT column; empty/invalid → []."""
    if not value:
        return []
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return []


def get_cv():
    """Return the single cv_data row as a dict (lists decoded), or None if no
    CV has been uploaded yet."""
    conn = get_connection()
    try:
        row = conn.execute("SELECT * FROM cv_data ORDER BY id LIMIT 1").fetchone()
        if not row:
            return None
        cv = dict(row)
        cv["skills"] = _json_decode(cv.get("skills"))
        cv["experience"] = _json_decode(cv.get("experience"))
        cv["education"] = _json_decode(cv.get("education"))
        return cv
    finally:
        conn.close()


CV_FIELDS = (
    "full_name",
    "email",
    "phone",
    "linkedin_url",
    "skills",
    "experience",
    "education",
    "raw_file_path",
)


def upsert_cv(data):
    """Replace the single cv_data row (id=1) with `data`.

    `data` may omit fields; skills/experience/education are lists and are
    JSON-serialized here. Returns the stored row via get_cv().
    """
    row = {field: data.get(field) for field in CV_FIELDS}
    for column in ("skills", "experience", "education"):
        value = row.get(column)
        row[column] = json.dumps(value, ensure_ascii=False) if value is not None else "[]"

    columns = ", ".join(CV_FIELDS)
    placeholders = ", ".join("?" for _ in CV_FIELDS)
    values = [row[field] for field in CV_FIELDS]

    conn = get_connection()
    try:
        conn.execute(
            f"""
            INSERT INTO cv_data (id, {columns}, updated_at)
            VALUES (1, {placeholders}, ?)
            ON CONFLICT(id) DO UPDATE SET
                full_name    = excluded.full_name,
                email        = excluded.email,
                phone        = excluded.phone,
                linkedin_url = excluded.linkedin_url,
                skills       = excluded.skills,
                experience   = excluded.experience,
                education    = excluded.education,
                raw_file_path = excluded.raw_file_path,
                updated_at   = excluded.updated_at
            """,
            [*values, _now()],
        )
        conn.commit()
    finally:
        conn.close()
    return get_cv()


# --- profiles (Phase 3: Role Profiles) ---------------------------------------

def list_profiles():
    """List all profiles ordered by id ascending."""
    conn = get_connection()
    try:
        rows = conn.execute("SELECT * FROM profiles ORDER BY id ASC").fetchall()
        return _to_dicts(rows)
    finally:
        conn.close()


def get_profile(profile_id):
    """Fetch one profile by id, or None."""
    conn = get_connection()
    try:
        row = conn.execute("SELECT * FROM profiles WHERE id = ?", (profile_id,)).fetchone()
        return dict(row) if row else None
    finally:
        conn.close()


def create_profile(name, target_keywords="", cv_summary=""):
    """Insert a new profile. Raises ValueError if name is blank. Returns the row."""
    if not name or not str(name).strip():
        raise ValueError("profile name is required")
    conn = get_connection()
    try:
        cur = conn.execute(
            "INSERT INTO profiles (name, target_keywords, cv_summary, created_at) VALUES (?, ?, ?, ?)",
            (str(name).strip(), target_keywords or "", cv_summary or "", _now()),
        )
        conn.commit()
        profile_id = cur.lastrowid
    finally:
        conn.close()
    return get_profile(profile_id)


def update_profile(profile_id, **fields):
    """Update allowed profile fields. Returns updated row or None if not found.

    Allowed keys: name, target_keywords, cv_summary.
    Raises ValueError for unknown fields or blank name.
    """
    allowed = {"name", "target_keywords", "cv_summary"}
    unknown = set(fields) - allowed
    if unknown:
        raise ValueError(f"not editable: {', '.join(sorted(unknown))}")
    if "name" in fields and (not fields["name"] or not str(fields["name"]).strip()):
        raise ValueError("profile name is required")
    if not fields:
        return get_profile(profile_id)
    # Normalize
    updates = {}
    for key in ("name", "target_keywords", "cv_summary"):
        if key in fields:
            updates[key] = str(fields[key]).strip() if key == "name" else (fields[key] or "")
    set_sql = ", ".join(f"{col} = ?" for col in updates)
    params = list(updates.values()) + [profile_id]
    conn = get_connection()
    try:
        cur = conn.execute(f"UPDATE profiles SET {set_sql} WHERE id = ?", params)
        conn.commit()
        if cur.rowcount == 0:
            return None
    finally:
        conn.close()
    return get_profile(profile_id)


def delete_profile(profile_id):
    """Delete a profile. Orphans jobs that referenced it (profile_id -> NULL).

    Returns True if deleted, False if not found.
    """
    conn = get_connection()
    try:
        # Keep job history — NULL out FK, keep denormalized profile_used as-is.
        conn.execute("UPDATE jobs SET profile_id = NULL WHERE profile_id = ?", (profile_id,))
        cur = conn.execute("DELETE FROM profiles WHERE id = ?", (profile_id,))
        conn.commit()
        return cur.rowcount > 0
    finally:
        conn.close()


# --- companies (Phase 4: Company List & ATS Detection) ------------------------


def list_companies():
    """List all tracked companies ordered by id ascending."""
    conn = get_connection()
    try:
        rows = conn.execute("SELECT * FROM companies ORDER BY id ASC").fetchall()
        return _to_dicts(rows)
    finally:
        conn.close()


def get_company(company_id):
    """Fetch one company by id, or None."""
    conn = get_connection()
    try:
        row = conn.execute("SELECT * FROM companies WHERE id = ?", (company_id,)).fetchone()
        return dict(row) if row else None
    finally:
        conn.close()


def _company_name_exists(name, exclude_id=None):
    """Check for duplicate company name (case-insensitive, trimmed)."""
    conn = get_connection()
    try:
        if exclude_id is not None:
            row = conn.execute(
                "SELECT id FROM companies WHERE lower(name) = lower(?) AND id != ? LIMIT 1",
                (name, exclude_id),
            ).fetchone()
        else:
            row = conn.execute(
                "SELECT id FROM companies WHERE lower(name) = lower(?) LIMIT 1", (name,)
            ).fetchone()
        return row is not None
    finally:
        conn.close()


def create_company(name, careers_url, ats_type="unsupported"):
    """Insert a new company. Raises ValueError on blank fields or duplicate name.

    Returns the inserted row.
    """
    if not name or not str(name).strip():
        raise ValueError("company name is required")
    if not careers_url or not str(careers_url).strip():
        raise ValueError("careers URL is required")
    name = str(name).strip()
    careers_url = str(careers_url).strip()
    if ats_type not in ("greenhouse", "lever", "unsupported"):
        ats_type = "unsupported"
    if _company_name_exists(name):
        raise ValueError(f"company '{name}' already exists")
    conn = get_connection()
    try:
        cur = conn.execute(
            "INSERT INTO companies (name, careers_url, ats_type, created_at) VALUES (?, ?, ?, ?)",
            (name, careers_url, ats_type, _now()),
        )
        conn.commit()
        company_id = cur.lastrowid
    finally:
        conn.close()
    return get_company(company_id)


def update_company(company_id, **fields):
    """Update allowed company fields. Returns updated row or None if not found.

    Allowed keys: name, careers_url, ats_type, last_checked.
    Raises ValueError for unknown fields, blank name/url, or duplicate name.
    """
    allowed = {"name", "careers_url", "ats_type", "last_checked"}
    unknown = set(fields) - allowed
    if unknown:
        raise ValueError(f"not editable: {', '.join(sorted(unknown))}")
    if not fields:
        return get_company(company_id)
    updates = {}
    if "name" in fields:
        name = str(fields["name"]).strip() if fields["name"] is not None else ""
        if not name:
            raise ValueError("company name is required")
        if _company_name_exists(name, exclude_id=company_id):
            raise ValueError(f"company '{name}' already exists")
        updates["name"] = name
    if "careers_url" in fields:
        url = str(fields["careers_url"]).strip() if fields["careers_url"] is not None else ""
        if not url:
            raise ValueError("careers URL is required")
        updates["careers_url"] = url
    if "ats_type" in fields:
        at = str(fields["ats_type"]).strip().lower() if fields["ats_type"] else "unsupported"
        if at not in ("greenhouse", "lever", "unsupported"):
            raise ValueError("ats_type must be one of: greenhouse, lever, unsupported")
        updates["ats_type"] = at
    if "last_checked" in fields:
        updates["last_checked"] = fields["last_checked"]

    if not updates:
        return get_company(company_id)

    set_sql = ", ".join(f"{col} = ?" for col in updates)
    params = list(updates.values()) + [company_id]
    conn = get_connection()
    try:
        cur = conn.execute(f"UPDATE companies SET {set_sql} WHERE id = ?", params)
        conn.commit()
        if cur.rowcount == 0:
            return None
    finally:
        conn.close()
    return get_company(company_id)


def delete_company(company_id):
    """Delete a company. Orphans historical jobs (company_id -> NULL, keeps rows).

    Returns True if deleted, False if not found.
    """
    conn = get_connection()
    try:
        conn.execute("UPDATE jobs SET company_id = NULL WHERE company_id = ?", (company_id,))
        cur = conn.execute("DELETE FROM companies WHERE id = ?", (company_id,))
        conn.commit()
        return cur.rowcount > 0
    finally:
        conn.close()


# --- discovery (Phase 5: jobs upsert / dedupe) -------------------------------


def upsert_jobs(company, jobs):
    """Insert new jobs for `company`, deduplicating by url.

    `company` is a dict with at least id and name (from list_companies/get_company).
    `jobs` is a list of dicts {role, url, description, pay}.
    Returns the count of newly inserted rows.

    Dedupe key is `jobs.url` (Section 3.6). Unsupported/company-less jobs with a
    blank url are skipped — they cannot be deduplicated and carry no value for
    the tracker. Re-runs are idempotent: existing urls are not re-inserted.
    """
    if not jobs:
        return 0
    company_id = company.get("id")
    company_name = (company.get("name") or "").strip() or "Unknown"

    inserted = 0
    conn = get_connection()
    try:
        for job in jobs:
            role = (job.get("role") or "").strip()
            url = (job.get("url") or "").strip()
            description = job.get("description") or ""
            pay = job.get("pay") or "Not listed"

            # Minimal validation — role and url are required for a tracker row.
            # Keep the row even if role is blank (rare ATS edge), but skip
            # url-less rows because they cannot be deduplicated.
            if not url:
                continue
            if not role:
                role = "(Untitled role)"

            # Dedupe by url (unique per job).
            existing = conn.execute("SELECT id FROM jobs WHERE url = ? LIMIT 1", (url,)).fetchone()
            if existing is not None:
                continue

            conn.execute(
                """
                INSERT INTO jobs
                    (company_id, company, role, url, description, pay, status, applied, date_found)
                VALUES (?, ?, ?, ?, ?, ?, 'found', 'no', ?)
                """,
                (company_id, company_name, role, url, description, pay, _now()),
            )
            inserted += 1
        conn.commit()
    finally:
        conn.close()
    return inserted
