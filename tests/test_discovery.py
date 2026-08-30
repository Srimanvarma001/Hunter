"""Discovery tests — ATS detection, extraction, fetcher mapping, dedupe.

No live network: requests.get is mocked. See architecture.md Section 8.
"""

import json

import pytest

from modules import discovery
from modules.discovery import (
    detect_ats_type,
    extract_board_token,
    extract_lever_slug,
    fetch_greenhouse,
    fetch_lever,
)


# --- ATS type detection -----------------------------------------------------

def test_detect_greenhouse():
    assert detect_ats_type("https://boards.greenhouse.io/acme") == "greenhouse"


def test_detect_greenhouse_eu():
    assert detect_ats_type("https://boards.eu.greenhouse.io/myboard") == "greenhouse"


def test_detect_lever():
    assert detect_ats_type("https://jobs.lever.co/acme") == "lever"


def test_detect_unsupported():
    assert detect_ats_type("https://careers.acme.com") == "unsupported"
    assert detect_ats_type("https://www.linkedin.com/jobs") == "unsupported"


def test_detect_edge_inputs():
    assert detect_ats_type("") == "unsupported"
    assert detect_ats_type(None) == "unsupported"
    assert detect_ats_type(12345) == "unsupported"


# --- token / slug extraction ------------------------------------------------

def test_extract_board_token():
    assert extract_board_token("https://boards.greenhouse.io/acme-careers") == "acme-careers"
    assert extract_board_token("https://boards.eu.greenhouse.io/myboard") == "myboard"


def test_extract_board_token_none():
    assert extract_board_token("https://careers.acme.com") is None
    assert extract_board_token(None) is None


def test_extract_lever_slug():
    assert extract_lever_slug("https://jobs.lever.co/acme") == "acme"


def test_extract_lever_slug_none():
    assert extract_lever_slug("https://careers.acme.com") is None


# --- Greenhouse fetch mapping (mocked HTTP) ---------------------------------

def test_fetch_greenhouse_maps_jobs(monkeypatch):
    payload = {
        "jobs": [
            {
                "title": "Backend Engineer",
                "absolute_url": "https://boards.greenhouse.io/acme/jobs/111",
                "content": "<p>Build <b>APIs</b> with Python.</p>",
            },
            {
                "title": "Data Scientist",
                "absolute_url": "https://boards.greenhouse.io/acme/jobs/222",
                "content": "SQL and Tableau.",
            },
        ],
        "meta": {"total": 2, "page": 1},
    }

    class FakeResp:
        def raise_for_status(self):
            return None

        def json(self):
            return payload

    monkeypatch.setattr(discovery.requests, "get", lambda url, **kw: FakeResp())

    jobs = fetch_greenhouse("https://boards.greenhouse.io/acme")
    assert len(jobs) == 2
    first = jobs[0]
    assert first["role"] == "Backend Engineer"
    assert first["url"] == "https://boards.greenhouse.io/acme/jobs/111"
    assert "APIs" in first["description"]
    assert "Python" in first["description"]
    assert "<" not in first["description"]  # HTML stripped
    assert first["pay"] == "Not listed"


def test_fetch_greenhouse_bad_url():
    with pytest.raises(ValueError):
        fetch_greenhouse("https://careers.acme.com")


def test_fetch_greenhouse_http_error(monkeypatch):
    import requests

    class FakeResp:
        def raise_for_status(self):
            raise requests.exceptions.HTTPError("404 Not Found")

    monkeypatch.setattr(discovery.requests, "get", lambda url, **kw: FakeResp())
    with pytest.raises(requests.exceptions.HTTPError):
        fetch_greenhouse("https://boards.greenhouse.io/acme")


# --- Lever fetch mapping (mocked HTTP) --------------------------------------

def test_fetch_lever_maps_jobs(monkeypatch):
    payload = [
        {
            "text": "Frontend Engineer",
            "hostedUrl": "https://jobs.lever.co/acme/frontend",
            "descriptionPlain": "JavaScript React skills required.",
            "salaryRange": {"text": "$100k - $150k"},
        },
        {
            "text": "PM",
            "hostedUrl": "https://jobs.lever.co/acme/pm",
            "descriptionPlain": "No salary listed here.",
        },
    ]

    class FakeResp:
        def raise_for_status(self):
            return None

        def json(self):
            return payload

    monkeypatch.setattr(discovery.requests, "get", lambda url, **kw: FakeResp())

    jobs = fetch_lever("https://jobs.lever.co/acme")
    assert len(jobs) == 2
    assert jobs[0]["role"] == "Frontend Engineer"
    assert jobs[0]["url"] == "https://jobs.lever.co/acme/frontend"
    assert jobs[0]["description"] == "JavaScript React skills required."
    assert jobs[0]["pay"] == "$100k - $150k"
    assert jobs[1]["pay"] == "Not listed"


def test_fetch_lever_error_shape(monkeypatch):
    class FakeResp:
        def raise_for_status(self):
            return None

        def json(self):
            return {"code": "not_found", "message": "company not found"}

    monkeypatch.setattr(discovery.requests, "get", lambda url, **kw: FakeResp())
    with pytest.raises(ValueError, match="company not found"):
        fetch_lever("https://jobs.lever.co/nope")


# --- dedupe / upsert --------------------------------------------------------

def test_upsert_jobs_dedupes_by_url(db, make_company):
    from db.queries import upsert_jobs

    company = make_company()
    jobs = [
        {"role": "A", "url": "https://boards.greenhouse.io/acme/jobs/1", "description": "d", "pay": "Not listed"},
        {"role": "B", "url": "https://boards.greenhouse.io/acme/jobs/2", "description": "d", "pay": "Not listed"},
        {"role": "C", "url": "https://boards.greenhouse.io/acme/jobs/3", "description": "d", "pay": "Not listed"},
    ]

    assert upsert_jobs(company, jobs) == 3
    # Second run — all URLs already present → nothing inserted.
    assert upsert_jobs(company, jobs) == 0

    from db.queries import list_jobs

    rows = list_jobs()
    assert len(rows) == 3
    # Rows are denormalized with company name, default status 'found'.
    assert all(r["company"] == "Acme" for r in rows)
    assert all(r["status"] == "found" for r in rows)
    assert all(r["applied"] == "no" for r in rows)


def test_upsert_jobs_skips_url_less(db, make_company):
    from db.queries import upsert_jobs

    company = make_company()
    jobs = [
        {"role": "No URL", "url": "", "description": "d", "pay": "Not listed"},
        {"role": "Real", "url": "https://x/jobs/1", "description": "d", "pay": "Not listed"},
    ]
    assert upsert_jobs(company, jobs) == 1


def test_upsert_jobs_empty(db, make_company):
    from db.queries import upsert_jobs

    assert upsert_jobs(make_company(), []) == 0


# --- run_discovery error isolation ------------------------------------------

def test_run_discovery_continues_on_company_error(monkeypatch, db, make_company):
    import db.queries as queries
    from db.connection import get_connection

    make_company("GoodCo", "https://boards.greenhouse.io/good", "greenhouse")
    make_company("BadCo", "https://boards.greenhouse.io/bad", "greenhouse")

    def fake_fetch_greenhouse(url):
        if "bad" in url:
            raise RuntimeError("feed exploded")
        return [{"role": "R", "url": "https://boards.greenhouse.io/good/jobs/9", "description": "d", "pay": "Not listed"}]

    monkeypatch.setattr(discovery, "fetch_greenhouse", fake_fetch_greenhouse)
    monkeypatch.setattr(discovery, "DISCOVERY_DELAY_SECONDS", 0)
    # Skip the matching pass (run_discovery imports it locally).
    import modules.matching as matching_mod

    monkeypatch.setattr(matching_mod, "match_new_jobs", lambda: {"matched": 0})

    result = discovery.run_discovery()

    assert result["new_jobs"] == 1
    assert len(result["errors"]) == 1
    assert result["errors"][0]["company"] == "BadCo"

    rows = queries.list_jobs()
    assert len(rows) == 1  # good company's job only


def test_run_discovery_skips_unsupported(db, make_company):
    from db.queries import list_jobs

    make_company("UnsupCo", "https://careers.acme.com", "unsupported")
    result = discovery.run_discovery()
    assert result["new_jobs"] == 0
    assert len(result["errors"]) == 1
    assert "unsupported" in result["errors"][0]["reason"].lower()
    assert list_jobs() == []
