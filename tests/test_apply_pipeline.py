"""Apply pipeline tests — classification, URL routing, selectors, preconditions.

Playwright is NOT launched: sync_playwright is mocked with a fake browser/page
for the complex-form hand-off branch. See architecture.md Section 8.
"""

import pytest

import config
from modules import apply_pipeline
from modules.apply_pipeline import (
    ApplyError,
    _apply_url_for_job,
    classify_form,
)


# --- classification (allowlist) ---------------------------------------------

def test_classify_simple_greenhouse_embed():
    job = {"url": "https://boards.greenhouse.io/embed/job_app?for=acme&token=1"}
    assert classify_form(job) == "simple"


def test_classify_simple_greenhouse_posting_page():
    # Greenhouse posting pages are automatable via the embed form → simple.
    job = {"url": "https://boards.greenhouse.io/acme/jobs/123"}
    assert classify_form(job) == "simple"


def test_classify_simple_lever():
    assert classify_form({"url": "https://jobs.lever.co/acme/frontend"}) == "simple"


def test_classify_complex_unknown():
    assert classify_form({"url": "https://careers.acme.com/jobs/123"}) == "complex"


def test_classify_complex_workday():
    assert classify_form({"url": "https://acme.wd1.myworkdayjobs.com/acme"}) == "complex"


def test_classify_missing_url():
    assert classify_form({"url": ""}) == "complex"
    assert classify_form({}) == "complex"
    assert classify_form(None) == "complex"


# --- Greenhouse embed URL routing -------------------------------------------

def test_apply_url_routes_greenhouse_posting_to_embed():
    url = _apply_url_for_job({}, "https://boards.greenhouse.io/acme/jobs/123456")
    assert url == "https://boards.greenhouse.io/embed/job_app?for=acme&token=123456"


def test_apply_url_routes_eu_greenhouse():
    url = _apply_url_for_job({}, "https://boards.eu.greenhouse.io/myboard/jobs/42")
    assert url == "https://boards.greenhouse.io/embed/job_app?for=myboard&token=42"


def test_apply_url_keeps_embed_unchanged():
    u = "https://boards.greenhouse.io/embed/job_app?for=acme&token=1"
    assert _apply_url_for_job({}, u) == u


def test_apply_url_leaves_non_greenhouse_alone():
    u = "https://jobs.lever.co/acme/frontend"
    assert _apply_url_for_job({}, u) == u


def test_apply_url_unknown_ats_unchanged():
    u = "https://careers.acme.com/jobs/123"
    assert _apply_url_for_job({}, u) == u


# --- selector maps (config.py is the source of truth) -----------------------

def test_greenhouse_selectors_complete():
    for key in ("name", "email", "phone", "resume", "cover_letter", "submit"):
        assert config.GREENHOUSE_SELECTORS.get(key), f"missing {key}"


def test_lever_selectors_complete():
    for key in ("name", "email", "phone", "resume", "cover_letter", "submit"):
        assert config.LEVER_SELECTORS.get(key), f"missing {key}"


def test_simple_form_patterns_non_empty():
    assert len(config.SIMPLE_FORM_PATTERNS) > 0


# --- precondition validation (no browser launched) --------------------------

def test_apply_requires_job(db):
    with pytest.raises(ApplyError, match="no job with id"):
        apply_pipeline.apply_to_job(999, mode="auto")


def test_apply_rejects_already_applied(db, make_job):
    job = make_job(status="applied")
    with pytest.raises(ApplyError, match="already applied"):
        apply_pipeline.apply_to_job(job["id"], mode="auto")


def test_apply_requires_cv(db, make_job):
    job = make_job()
    with pytest.raises(ApplyError, match="no CV found"):
        apply_pipeline.apply_to_job(job["id"], mode="auto")


def test_apply_requires_resume_file(db, make_job):
    from db.queries import upsert_cv

    job = make_job()
    upsert_cv({"full_name": "Jane Doe", "email": "j@x.com", "phone": "", "raw_file_path": ""})
    with pytest.raises(ApplyError, match="no resume file"):
        apply_pipeline.apply_to_job(job["id"], mode="auto")


def test_apply_rejects_bad_mode(db, make_job):
    from db.queries import upsert_cv

    job = make_job()
    upsert_cv({"full_name": "Jane", "email": "j@x.com", "raw_file_path": "/nonexistent.pdf"})
    with pytest.raises(ApplyError, match="mode must be"):
        apply_pipeline.apply_to_job(job["id"], mode="fly")


# --- complex-form hand-off (mocked Playwright) ------------------------------

class FakeLocator:
    def __init__(self, page, count=0, visible=True):
        self._page = page
        self._count = count
        self._visible = visible

    def count(self):
        return self._count

    @property
    def first(self):
        return self

    def is_visible(self):
        return self._visible

    def click(self, **kw):
        self._page.clicked = True

    def fill(self, value, **kw):
        self._page.filled.append(value)

    def set_input_files(self, *paths, **kw):
        self._page.uploaded = True

    def wait_for(self, **kw):
        return None


class FakePage:
    def __init__(self):
        self.url = "https://jobs.lever.co/acme/frontend"
        self.filled = []
        self.uploaded = False
        self.clicked = False
        self.screenshotted = False
        self._counts = {}

    def set_locator_counts(self, counts):
        self._counts = counts

    def locator(self, selector):
        return FakeLocator(self, count=self._counts.get(selector, 0))

    def get_by_text(self, text, **kw):
        return FakeLocator(self, count=0)

    def goto(self, url, **kw):
        self.url = url

    def wait_for_timeout(self, ms):
        return None

    def wait_for_load_state(self, *args, **kw):
        return None

    def screenshot(self, **kw):
        self.screenshotted = True

    def content(self):
        return ""


class FakeBrowser:
    def __init__(self):
        self.closed = False

    def new_context(self):
        return self

    def new_page(self):
        self.page = FakePage()
        return self.page

    def close(self):
        self.closed = True


class FakeContext:
    def new_page(self):
        self.page = FakePage()
        return self.page


class FakePlaywright:
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    @property
    def chromium(self):
        return self

    def launch(self, headless=True):
        self.browser = FakeBrowser()
        return self.browser


def _stub_playwright(monkeypatch):
    import playwright.sync_api

    fake = FakePlaywright()
    monkeypatch.setattr(playwright.sync_api, "sync_playwright", lambda: fake)
    return fake


def test_complex_form_handoff_sets_ready_for_review(db, make_job, monkeypatch):
    from db.connection import get_connection

    job = make_job(
        url="https://careers.acme.com/jobs/123",
        status="shortlisted",
    )
    from db.queries import upsert_cv

    resume = db.parent / "resume.pdf"
    resume.write_bytes(b"%PDF fake")
    upsert_cv({"full_name": "Jane Doe", "email": "j@x.com",
               "raw_file_path": str(resume)})

    fake = _stub_playwright(monkeypatch)

    result = apply_pipeline.apply_to_job(job["id"], mode="auto")

    assert result["state"] == "handed_off"
    assert result["status_after"] == "ready_for_review"
    assert result["classification"] == "complex"
    assert fake.browser.closed is True

    # DB reflects ready_for_review + applied='no'.
    conn = get_connection()
    try:
        row = conn.execute("SELECT status, applied FROM jobs WHERE id = ?", (job["id"],)).fetchone()
    finally:
        conn.close()
    assert row["status"] == "ready_for_review"
    assert row["applied"] == "no"


def test_preview_mode_does_not_change_status(db, make_job, monkeypatch):
    job = make_job(url="https://careers.acme.com/jobs/123", status="shortlisted")
    from db.queries import upsert_cv

    resume = db.parent / "resume.pdf"
    resume.write_bytes(b"%PDF fake")
    upsert_cv({"full_name": "Jane Doe", "email": "j@x.com",
               "raw_file_path": str(resume)})

    fake = _stub_playwright(monkeypatch)
    result = apply_pipeline.apply_to_job(job["id"], mode="preview")

    assert result["state"] == "preview_done"
    assert result["status_after"] == "shortlisted"  # unchanged

    from db.queries import get_job

    assert get_job(job["id"])["status"] == "shortlisted"
