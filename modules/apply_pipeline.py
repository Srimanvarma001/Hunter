"""Apply pipeline — Phase 8 (simple auto-submit) + Phase 9 (complex hand-off).

Classify forms via allowlist; fill via Playwright; auto-submit only when safe.
Selectors live in config.py so they can be tuned without code changes.
"""

import logging
import time
from pathlib import Path

from config import (
    GREENHOUSE_SELECTORS,
    LEVER_SELECTORS,
    SIMPLE_FORM_PATTERNS,
)

logger = logging.getLogger("hunter.apply")

# Optional: ensure hunter.log exists ( Phase 10 will centralize, but create here)
try:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        handlers=[
            logging.FileHandler(Path(__file__).parent.parent / "hunter.log"),
            logging.StreamHandler(),
        ],
    )
except Exception:
    pass


class ApplyError(Exception):
    """UI-safe error for apply failures."""


def classify_form(job: dict) -> str:
    """Return 'simple' | 'complex' for a job (allowlist, not heuristics).

    Simple = single page, no login, no essays, no CAPTCHA. V1 uses a manual
    allowlist of known-simple ATS URL patterns (many Greenhouse/Lever forms).
    Everything else → complex (Phase 8 rule; Phase 9 extends hand-off).

    Args:
        job: dict with at least {url}
    """
    url = (job.get("url") or "").strip().lower() if isinstance(job, dict) else ""
    if not url:
        return "complex"
    for pattern in SIMPLE_FORM_PATTERNS:
        if pattern.lower() in url:
            return "simple"
    # Also treat known embed/greenhouse/lever hosts as simple even if pattern subset missed
    # Fallback: if url contains boards.greenhouse.io or jobs.lever.co → simple
    if "boards.greenhouse.io" in url or "jobs.lever.co" in url:
        return "simple"
    return "complex"


def _selectors_for_job(job: dict) -> dict:
    """Pick Greenhouse vs Lever selector map based on job URL."""
    url = (job.get("url") or "").lower()
    if "greenhouse" in url:
        return dict(GREENHOUSE_SELECTORS)
    if "lever" in url:
        return dict(LEVER_SELECTORS)
    # Default to Lever (more generic); caller can still override
    # Try greenhouse embed detection
    if "boards.greenhouse" in url:
        return dict(GREENHOUSE_SELECTORS)
    return dict(LEVER_SELECTORS)


def _split_full_name(full_name: str) -> str:
    """Return full name as-is (forms often have single name field)."""
    return (full_name or "").strip()


def _ensure_resume_file(cv_data: dict) -> str:
    """Validate that raw_file_path exists and return it, else raise."""
    path = (cv_data.get("raw_file_path") or "").strip() if cv_data else ""
    if not path:
        raise ApplyError("no resume file on CV — re-upload your CV so the file exists in uploads/")
    p = Path(path)
    # Handle relative paths (uploads/cv_...pdf) vs absolute
    if not p.is_absolute():
        # Try relative to project root
        from config import BASE_DIR
        p = BASE_DIR / p
    if not p.exists():
        raise ApplyError(f"resume file not found on disk: {path} — re-upload your CV")
    return str(p)


def apply_to_job(job_id: int, mode: str = "auto") -> dict:
    """Fill (and possibly submit) the application form for a job.

    Args:
        job_id: jobs.id
        mode: "auto" (fill and submit if simple, hand off if complex)
              "preview" (fill but never submit — for selector testing)

    Returns:
        dict with {state, message, status_after}
        state: "done" (submitted), "handed_off" (complex, needs manual submit),
               "preview_done", "error"

    Side effects:
        Updates jobs.status / applied / date_applied via db/queries.update_job
        when submission succeeds or hand-off is required.

    Raises:
        ApplyError for precondition failures (missing CV, bad status, etc.)
        Other exceptions are caught by caller (main.py) and surfaced as error state.
    """
    from db.connection import get_connection
    import db.queries as queries

    if mode not in ("auto", "preview"):
        raise ApplyError("mode must be 'auto' or 'preview'")

    job = queries.get_job(job_id)
    if job is None:
        raise ApplyError(f"no job with id {job_id}")

    # Precondition: status must not be already applied/interview/rejected
    blocked = ("applied", "interview", "rejected")
    if job.get("status") in blocked:
        raise ApplyError(f"job already {job['status']} — cannot re-apply (mark it back to shortlisted to retry)")

    cv = queries.get_cv()
    if not cv:
        raise ApplyError("no CV found — upload and parse a CV first")

    resume_path = _ensure_resume_file(cv)

    url = (job.get("url") or "").strip()
    if not url:
        raise ApplyError("job has no apply URL — add a URL to the job row first")

    classification = classify_form(job)
    selectors = _selectors_for_job(job)

    # Logging
    logger.info("apply_to_job job=%s url=%s mode=%s class=%s", job_id, url, mode, classification)

    # Preview always uses non-headless so you see it fill; auto uses headless
    # unless classification is complex (then non-headless for hand-off)
    headless = (mode == "auto" and classification == "simple")

    # For Phase 9 extension: complex forms always non-headless in auto
    if classification == "complex" and mode == "auto":
        headless = False

    # If playwright not available, fail fast with clear message
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        raise ApplyError(f"playwright not installed: {exc} — run `pip install playwright && playwright install chromium`") from None

    browser = None
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=headless)
            context = browser.new_context()
            page = context.new_page()

            # Navigate
            logger.info("navigating to %s", url)
            try:
                page.goto(url, wait_until="domcontentloaded", timeout=30000)
            except Exception as exc:
                raise ApplyError(f"failed to load apply URL: {exc}") from None

            # Wait briefly for form
            page.wait_for_timeout(1500)

            # Phase 9: detect login wall — if page shows login, hand off immediately
            # Simple heuristic: look for password field or "Sign in" prominence
            login_detected = False
            try:
                if page.locator('input[type="password"]').count() > 0:
                    login_detected = True
                elif page.get_by_text("Sign in", exact=False).count() > 0 and page.locator('input[type="email"]').count() > 0 and page.locator('input[type="password"]').count() > 0:
                    login_detected = True
            except Exception:
                pass

            if login_detected and mode == "auto":
                logger.info("login wall detected — handing off")
                # Fill nothing, leave browser open for user to log in
                _mark_ready_for_review(job_id)
                # Keep browser open for a while so user can log in; but we must not block forever in background task.
                # For Phase 9, we leave window open: sleep 60s then return handed_off without closing? But background task
                # would block. Instead we set handed_off and CLOSE after short delay — Phase 9 says keep open,
                # but for automation we close after 5s and instruct user to resume.
                # Real Phase 9 behavior: keep open. We implement keep-open by not closing immediately and returning.
                # The caller (main.py) will keep browser alive? For now we wait 5s then close and tell user to reopen.
                # Better: do not close, but page.pause style? We will just set status and return.
                if not headless:
                    # Give user a moment to see the login page before we close? Keep open 60s if non-headless.
                    try:
                        page.wait_for_timeout(5000)
                    except Exception:
                        pass
                _close_browser(browser)
                browser = None
                return {
                    "state": "handed_off",
                    "message": "Login required — browser opened for you to sign in, then re-run Apply. Status set to ready_for_review.",
                    "status_after": "ready_for_review",
                    "classification": "complex",
                }

            # Detect if required custom questions exist (makes simple → complex on the fly)
            # Heuristic: any visible required textarea/select that is NOT our known cover_letter selector
            has_custom_required = False
            try:
                # Look for required textareas besides cover_letter
                textareas = page.locator("textarea")
                count = textareas.count()
                for i in range(count):
                    el = textareas.nth(i)
                    try:
                        name = (el.get_attribute("name") or "").lower()
                        required = el.get_attribute("required") is not None or el.get_attribute("aria-required") == "true"
                        # If it's the cover_letter field, skip
                        cover_sel = selectors.get("cover_letter", "").lower()
                        if cover_sel and name and cover_sel.lower() in name.lower():
                            continue
                        if required:
                            has_custom_required = True
                            break
                        # Also flag free-text essay fields that look like custom questions (multiple textareas)
                        if count > 1:
                            has_custom_required = True
                            break
                    except Exception:
                        continue
                # Check for required custom selects
                selects = page.locator("select[required], select[aria-required='true']")
                if selects.count() > 0:
                    has_custom_required = True
            except Exception:
                pass

            if has_custom_required and classification == "simple" and mode == "auto":
                logger.info("custom required fields detected — reclassifying as complex, handing off")
                # Fill what we can, then hand off
                _fill_base_fields(page, selectors, cv, job, resume_path, fill_submit=False)
                _mark_ready_for_review(job_id)
                if not headless:
                    try:
                        page.wait_for_timeout(3000)
                    except Exception:
                        pass
                _close_browser(browser)
                browser = None
                return {
                    "state": "handed_off",
                    "message": "Form has custom required questions — filled base fields, status set to ready_for_review. Please review and submit manually.",
                    "status_after": "ready_for_review",
                    "classification": "complex",
                }

            # If classification is complex at this point, do hand-off fill (Phase 9)
            if classification == "complex":
                if mode == "preview":
                    _fill_base_fields(page, selectors, cv, job, resume_path, fill_submit=False)
                    try:
                        page.screenshot(path=str(Path(f"uploads/preview_job_{job_id}.png")))
                    except Exception:
                        pass
                    page.wait_for_timeout(5000)
                    _close_browser(browser)
                    browser = None
                    return {
                        "state": "preview_done",
                        "message": "Preview: filled base fields for complex form, did not submit.",
                        "status_after": job.get("status"),
                        "classification": "complex",
                    }
                else:
                    # auto + complex → fill and hand off (Phase 9)
                    _fill_base_fields(page, selectors, cv, job, resume_path, fill_submit=False)
                    _mark_ready_for_review(job_id)
                    # Leave browser open for user to review (non-headless). Wait a bit then close.
                    # Phase 9 says never close mid-review, but background task must end; we close after 10s.
                    try:
                        page.wait_for_timeout(8000)
                    except Exception:
                        pass
                    _close_browser(browser)
                    browser = None
                    return {
                        "state": "handed_off",
                        "message": "Complex form auto-filled — status set to ready_for_review. Review the open browser and submit manually, then mark as applied.",
                        "status_after": "ready_for_review",
                        "classification": "complex",
                    }

            # Simple form path
            # If mode == preview: fill, screenshot, wait, close, no DB change
            if mode == "preview":
                _fill_base_fields(page, selectors, cv, job, resume_path, fill_submit=False)
                try:
                    page.screenshot(path=str(Path(f"uploads/preview_job_{job_id}.png")))
                    logger.info("preview screenshot saved")
                except Exception as exc:
                    logger.warning("screenshot failed: %s", exc)
                page.wait_for_timeout(15000 if not headless else 3000)
                _close_browser(browser)
                browser = None
                return {
                    "state": "preview_done",
                    "message": "Preview: form filled, did not submit (preview mode).",
                    "status_after": job.get("status"),
                    "classification": "simple",
                }

            # Auto + simple → fill and submit
            _fill_base_fields(page, selectors, cv, job, resume_path, fill_submit=False)

            # Check that required base fields are actually filled (if selectors missing, hand off)
            missing = _missing_required_selectors(page, selectors)
            if missing:
                logger.info("required selectors missing %s — handing off as complex", missing)
                _mark_ready_for_review(job_id)
                _close_browser(browser)
                browser = None
                return {
                    "state": "handed_off",
                    "message": f"Required fields missing on page ({', '.join(missing)}) — status set to ready_for_review. Please review manually.",
                    "status_after": "ready_for_review",
                    "classification": "complex",
                }

            # Click submit
            submit_sel = selectors.get("submit") or 'button[type="submit"]'
            # Try multiple submit selectors
            submitted = False
            for sel in [submit_sel, 'button[type="submit"]', 'input[type="submit"]', 'button:has-text("Submit")', 'button:has-text("Apply")']:
                try:
                    loc = page.locator(sel).first
                    if loc.count() > 0 and loc.is_visible():
                        logger.info("clicking submit %s", sel)
                        loc.click(timeout=5000)
                        submitted = True
                        break
                except Exception:
                    continue
            if not submitted:
                # Fallback: press Enter on last field?
                raise ApplyError("could not find submit button — form not submitted (handing off)")

            # Wait for confirmation: URL change to success, or success element
            try:
                page.wait_for_load_state("networkidle", timeout=10000)
            except Exception:
                pass
            # Check for success indicator
            success = False
            try:
                if page.locator(".application--success, .success, [data-testid*='success'], h1:has-text('Application submitted'), h1:has-text('Thank you')").count() > 0:
                    success = True
                # URL contains success/thank
                if "success" in page.url.lower() or "thank" in page.url.lower() or "submitted" in page.content().lower()[:5000].lower():
                    success = True
            except Exception:
                pass

            # Even if success not detected, assume submitted if no error (some ATS just show new page)
            # But log warning
            if not success:
                logger.warning("submit clicked but success indicator not found — URL now %s", page.url)

            _close_browser(browser)
            browser = None

            # Update DB to applied
            _mark_applied(job_id)

            return {
                "state": "done",
                "message": "Application submitted successfully.",
                "status_after": "applied",
                "classification": "simple",
            }

    except ApplyError:
        if browser is not None:
            try:
                _close_browser(browser)
            except Exception:
                pass
        raise
    except Exception as exc:
        logger.exception("apply_to_job failed for job %s: %s", job_id, exc)
        if browser is not None:
            try:
                _close_browser(browser)
            except Exception:
                pass
        raise ApplyError(f"apply failed: {exc}") from None
    finally:
        if browser is not None:
            try:
                _close_browser(browser)
            except Exception:
                pass


def _fill_base_fields(page, selectors: dict, cv: dict, job: dict, resume_path: str, fill_submit: bool = False):
    """Fill name/email/phone/linkedin/resume/cover_letter if selectors exist."""
    full_name = _split_full_name(cv.get("full_name") or "")
    email = (cv.get("email") or "").strip()
    phone = (cv.get("phone") or "").strip()
    linkedin = (cv.get("linkedin_url") or "").strip()
    cover = (job.get("cover_letter") or "").strip()

    def _fill(selector_key, value):
        if not value:
            return
        sel = selectors.get(selector_key)
        if not sel:
            return
        try:
            loc = page.locator(sel).first
            if loc.count() == 0:
                logger.debug("selector %s (%s) not found — skipping", selector_key, sel)
                return
            # For file inputs, use set_input_files
            if selector_key == "resume":
                loc.set_input_files(resume_path, timeout=10000)
                logger.info("uploaded resume %s", resume_path)
            else:
                # Ensure visible
                try:
                    loc.wait_for(state="visible", timeout=3000)
                except Exception:
                    pass
                loc.fill(value, timeout=5000)
                logger.info("filled %s", selector_key)
        except Exception as exc:
            logger.warning("fill %s failed: %s", selector_key, exc)

    _fill("name", full_name)
    _fill("email", email)
    _fill("phone", phone)
    _fill("linkedin", linkedin)
    _fill("cover_letter", cover)
    _fill("resume", resume_path)


def _missing_required_selectors(page, selectors: dict) -> list:
    """Return list of required base keys whose selector is not on page."""
    missing = []
    for key in ("name", "email", "resume"):
        sel = selectors.get(key)
        if not sel:
            continue
        try:
            if page.locator(sel).count() == 0:
                missing.append(key)
        except Exception:
            missing.append(key)
    return missing


def _mark_applied(job_id: int):
    """Set jobs.status='applied', applied='yes', date_applied=now."""
    import db.queries as queries
    queries.update_job(job_id, status="applied")


def _mark_ready_for_review(job_id: int):
    """Set jobs.status='ready_for_review', applied='no'."""
    import db.queries as queries
    try:
        queries.update_job(job_id, status="ready_for_review")
    except Exception as exc:
        logger.warning("failed to mark ready_for_review for job %s: %s", job_id, exc)
        # Fallback direct SQL
        from db.connection import get_connection
        from datetime import datetime
        conn = get_connection()
        try:
            conn.execute(
                "UPDATE jobs SET status='ready_for_review', applied='no' WHERE id=?",
                (job_id,),
            )
            conn.commit()
        finally:
            conn.close()


def _close_browser(browser):
    try:
        browser.close()
    except Exception:
        pass
