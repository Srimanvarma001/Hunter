"""Shared pytest fixtures — isolated temp SQLite DB per test.

Tests never touch the real hunter.db. config.DB_PATH is monkeypatched to a
per-test temp file, and db/connection reads it at call time, so every module
(queries, matching, apply_pipeline, discovery, main) transparently uses the
temp DB without reloading.
"""

import sys
from pathlib import Path

import pytest

import config

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))


@pytest.fixture()
def db(tmp_path, monkeypatch):
    """Point the app at a fresh temp DB and create the schema."""
    db_path = tmp_path / "test.db"
    monkeypatch.setattr(config, "DB_PATH", db_path)
    import db.init_db as init_db

    init_db.init_db()
    return db_path


@pytest.fixture()
def make_profile(db):
    """Factory helper: create a profile row, return its dict."""

    def _make(name="Backend Engineer", keywords="python, sql, fastapi", summary="Tailored summary"):
        from db.queries import create_profile

        return create_profile(name, keywords, summary)

    return _make


@pytest.fixture()
def make_company(db):
    """Factory helper: create a company row, return its dict."""

    def _make(name="Acme", url="https://boards.greenhouse.io/acme", ats="greenhouse"):
        from db.queries import create_company

        return create_company(name, url, ats)

    return _make


@pytest.fixture()
def make_job(db):
    """Factory helper: insert a job row directly, return its dict."""

    def _make(company_id=None, company="Acme", role="Backend Engineer",
              url="https://boards.greenhouse.io/acme/jobs/123",
              description="Python FastAPI SQL Docker", pay="Not listed", status="found"):
        from db.connection import get_connection

        conn = get_connection()
        try:
            cur = conn.execute(
                """
                INSERT INTO jobs (company_id, company, role, url, description, pay, status)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (company_id, company, role, url, description, pay, status),
            )
            conn.commit()
            job_id = cur.lastrowid
        finally:
            conn.close()
        from db.queries import get_job

        return get_job(job_id)

    return _make
