"""All SQL lives here — modules and routes never inline SQL.

Every function takes/returns plain dicts (sqlite3.Row converted), so callers
never touch raw tuples. No side effects beyond the DB.
"""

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
