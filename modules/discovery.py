"""Discovery — ATS detection + feed fetchers + run_discovery.

Phase 4: detect_ats_type + extract helpers (no network calls).
Phase 5: fetch_greenhouse / fetch_lever / run_discovery / auto_find_ats.
"""

import re
import time

import requests
from bs4 import BeautifulSoup

from config import DISCOVERY_DELAY_SECONDS

# Compiled patterns — keep them module-level for reuse and testability.

# Greenhouse: boards.greenhouse.io/<board> or boards.eu.greenhouse.io/<board>
_GREENHOUSE_RE = re.compile(r"boards(?:\.eu)?\.greenhouse\.io/([^/?#\s\"'<>]+)", re.IGNORECASE)

# Lever: jobs.lever.co/<company>
_LEVER_RE = re.compile(r"jobs\.lever\.co/([^/?#\s\"'<>]+)", re.IGNORECASE)

# For ats_type classification we test the host portion; the extract regexes
# are reused here so classification and extraction stay consistent.
_GREENHOUSE_HOST_RE = re.compile(r"boards(?:\.eu)?\.greenhouse\.io", re.IGNORECASE)
_LEVER_HOST_RE = re.compile(r"jobs\.lever\.co", re.IGNORECASE)

# Timeouts for feed fetching (seconds)
_FETCH_TIMEOUT = 15


def detect_ats_type(url: str) -> str:
    """Return 'greenhouse' | 'lever' | 'unsupported' for a careers URL.

    Rules (Section 3.4 of architecture.md):
      - boards.greenhouse.io/<board> or boards.eu.greenhouse.io/<board> -> greenhouse
      - jobs.lever.co/<company> -> lever
      - anything else -> unsupported
    """
    if not url or not isinstance(url, str):
        return "unsupported"
    if _GREENHOUSE_HOST_RE.search(url):
        return "greenhouse"
    if _LEVER_HOST_RE.search(url):
        return "lever"
    return "unsupported"


def extract_board_token(url: str) -> str | None:
    """Extract the Greenhouse board token from a URL, or None if not present.

    e.g. https://boards.greenhouse.io/acme-careers -> "acme-careers"
         https://boards.eu.greenhouse.io/myboard -> "myboard"
    """
    if not url or not isinstance(url, str):
        return None
    m = _GREENHOUSE_RE.search(url)
    if not m:
        return None
    token = m.group(1).strip()
    return token or None


def extract_lever_slug(url: str) -> str | None:
    """Extract the Lever company slug, or None if not present.

    e.g. https://jobs.lever.co/acme -> "acme"
    """
    if not url or not isinstance(url, str):
        return None
    m = _LEVER_RE.search(url)
    if not m:
        return None
    slug = m.group(1).strip()
    return slug or None


# --- HTML helper -----------------------------------------------------------


def _strip_html(html: str) -> str:
    """Convert HTML snippet to plain text (BeautifulSoup get_text)."""
    if not html:
        return ""
    soup = BeautifulSoup(html, "html.parser")
    return soup.get_text(separator="\n").strip()


# --- Fetchers --------------------------------------------------------------


def fetch_greenhouse(careers_url: str) -> list[dict]:
    """Fetch jobs from the Greenhouse boards API.

    GET https://boards-api.greenhouse.io/v1/boards/{token}/jobs?content=true
    Paginates on meta.total / meta.page with per_page=100.
    Returns list of dicts: {role, url, description, pay}.
    """
    token = extract_board_token(careers_url)
    if not token:
        raise ValueError(f"cannot extract Greenhouse board token from URL: {careers_url!r}")

    jobs: list[dict] = []
    page = 1
    per_page = 100

    while True:
        api_url = (
            f"https://boards-api.greenhouse.io/v1/boards/{token}/jobs"
            f"?content=true&page={page}&per_page={per_page}"
        )
        resp = requests.get(api_url, timeout=_FETCH_TIMEOUT, headers={"Accept": "application/json"})
        resp.raise_for_status()
        data = resp.json()

        # Greenhouse returns {"jobs": [...], "meta": {"total":..., "page":..., "per_page":...}}
        if isinstance(data, dict):
            raw_jobs = data.get("jobs") or []
            meta = data.get("meta") or {}
        elif isinstance(data, list):
            # Defensive: if API ever returns bare list, treat as single page.
            raw_jobs = data
            meta = {}
        else:
            raw_jobs = []
            meta = {}

        for j in raw_jobs:
            role = (j.get("title") or j.get("text") or "").strip()
            url_field = (j.get("absolute_url") or j.get("absoluteUrl") or j.get("url") or "").strip()
            content = j.get("content") or ""
            description = _strip_html(content) if content else (j.get("description") or "")
            # Greenhouse content includes salary only inside HTML — keep pay as Not listed for v1.
            jobs.append(
                {
                    "role": role,
                    "url": url_field,
                    "description": description.strip() if isinstance(description, str) else "",
                    "pay": "Not listed",
                }
            )

        total = meta.get("total")
        if total is not None:
            try:
                total = int(total)
            except (TypeError, ValueError):
                total = None

        if total is not None:
            if len(jobs) >= total or len(raw_jobs) == 0:
                break
        else:
            if len(raw_jobs) < per_page:
                break

        page += 1
        if page > 50:  # safety cap — no board should need 50 pages
            break

    return jobs


def fetch_lever(careers_url: str) -> list[dict]:
    """Fetch jobs from the Lever postings API.

    GET https://api.lever.co/v0/postings/{slug}?mode=json
    Returns list of dicts: {role, url, description, pay}.
    """
    slug = extract_lever_slug(careers_url)
    if not slug:
        raise ValueError(f"cannot extract Lever slug from URL: {careers_url!r}")

    api_url = f"https://api.lever.co/v0/postings/{slug}?mode=json"
    resp = requests.get(api_url, timeout=_FETCH_TIMEOUT, headers={"Accept": "application/json"})
    resp.raise_for_status()
    data = resp.json()

    if not isinstance(data, list):
        # Lever error shape is {"code":"...","message":"..."} — surface it.
        if isinstance(data, dict) and data.get("message"):
            raise ValueError(str(data["message"]))
        raise ValueError(f"unexpected Lever response shape: {type(data).__name__}")

    result: list[dict] = []
    for j in data:
        role = (j.get("text") or j.get("title") or "").strip()
        url_field = (j.get("hostedUrl") or j.get("applyUrl") or j.get("hosted_url") or j.get("url") or "").strip()
        desc_plain = j.get("descriptionPlain") or j.get("description") or ""
        # descriptionPlain is already plain text; fall back to stripping if HTML detected.
        if desc_plain and "<" in desc_plain and ">" in desc_plain:
            desc_plain = _strip_html(desc_plain)
        salary = j.get("salaryRange")
        pay = "Not listed"
        if salary:
            if isinstance(salary, dict):
                pay = salary.get("text") or salary.get("interval") or str(salary)
            else:
                pay = str(salary).strip() or "Not listed"
        result.append(
            {
                "role": role,
                "url": url_field,
                "description": desc_plain.strip() if isinstance(desc_plain, str) else "",
                "pay": pay,
            }
        )
    return result


# --- Stretch: auto_find_ats ------------------------------------------------


def auto_find_ats(url: str) -> dict | None:
    """Try to resolve a bare careers homepage to a Greenhouse/Lever board URL.

    Fetches `url` HTML and regex-searches for boards.greenhouse.io/... or
    jobs.lever.co/... links. If found, returns {"resolved_url": ..., "ats_type": ...}.
    Otherwise returns None. This is the Phase 5 stretch step (Section 5.5).
    """
    if not url or not isinstance(url, str):
        return None
    # If it already looks like an ATS URL, just return it.
    ats = detect_ats_type(url)
    if ats != "unsupported":
        return {"resolved_url": url.strip(), "ats_type": ats}
    try:
        resp = requests.get(url.strip(), timeout=10, headers={"User-Agent": "Hunter/1.0"})
        resp.raise_for_status()
        html = resp.text or ""
    except Exception:
        return None

    m = _GREENHOUSE_RE.search(html)
    if m:
        # Reconstruct a canonical board URL from token
        # Detect eu subdomain from original match
        eu = ".eu." in m.group(0).lower()
        host = "boards.eu.greenhouse.io" if eu else "boards.greenhouse.io"
        token = m.group(1).strip().rstrip("/\"'<>")
        resolved = f"https://{host}/{token}"
        return {"resolved_url": resolved, "ats_type": "greenhouse"}

    m = _LEVER_RE.search(html)
    if m:
        slug = m.group(1).strip().rstrip("/\"'<>")
        resolved = f"https://jobs.lever.co/{slug}"
        return {"resolved_url": resolved, "ats_type": "lever"}

    return None


# --- run_discovery ---------------------------------------------------------


def run_discovery(company_id: int | None = None) -> dict:
    """Run discovery for all companies (or one when company_id is set).

    For each company: branch on ats_type → fetch → dedupe insert → update
    last_checked. Sleeps DISCOVERY_DELAY_SECONDS between companies.
    Per-company exceptions are collected into errors; the batch never aborts.

    Returns summary: {"new_jobs": int, "errors": [{"company": str, "reason": str}, ...]}
    Import is local to avoid circular import at module load time when queries
    also imports discovery for detect_ats_type in some contexts.
    """
    # Lazy imports to avoid any circular dependency at import time.
    import db.queries as queries

    companies = queries.list_companies()
    if company_id is not None:
        companies = [c for c in companies if c["id"] == company_id]
        if not companies:
            raise ValueError(f"no company with id {company_id}")

    new_jobs_total = 0
    errors: list[dict] = []

    for idx, company in enumerate(companies):
        ats_type = (company.get("ats_type") or "").strip().lower()
        careers_url = company.get("careers_url") or ""
        company_name = company.get("name") or f"company #{company['id']}"

        if ats_type == "unsupported" or ats_type not in ("greenhouse", "lever"):
            errors.append({"company": company_name, "reason": "unsupported ATS — skipped"})
            # Still update last_checked? spec says last_checked updates after a run
            # only on success; keep unsupported as not checked to avoid false freshness.
            continue

        try:
            if ats_type == "greenhouse":
                fetched = fetch_greenhouse(careers_url)
            else:
                fetched = fetch_lever(careers_url)

            inserted = queries.upsert_jobs(company, fetched)
            new_jobs_total += inserted

            # Update last_checked on success, even if 0 new (we did check).
            from db.connection import get_connection
            from datetime import datetime

            now = datetime.now().isoformat(timespec="seconds")
            conn = get_connection()
            try:
                conn.execute("UPDATE companies SET last_checked = ? WHERE id = ?", (now, company["id"]))
                conn.commit()
            finally:
                conn.close()

        except requests.exceptions.RequestException as exc:
            errors.append({"company": company_name, "reason": f"network error: {exc}"})
        except ValueError as exc:
            errors.append({"company": company_name, "reason": str(exc)})
        except Exception as exc:  # noqa: BLE001 — never abort the batch
            errors.append({"company": company_name, "reason": f"unexpected error: {exc}"})

        # Polite pause between companies, not after the last one.
        if idx < len(companies) - 1 and DISCOVERY_DELAY_SECONDS:
            time.sleep(DISCOVERY_DELAY_SECONDS)

    # Phase 6: score every newly discovered (still unscored) job.
    matched = 0
    try:
        from modules.matching import match_new_jobs as _match_new_jobs

        result = _match_new_jobs()
        matched = int(result.get("matched", 0) or 0)
    except Exception as exc:  # noqa: BLE001 — matching must not abort discovery batch
        errors.append({"company": "_matching", "reason": f"matching error: {exc}"[:300]})

    return {"new_jobs": new_jobs_total, "matched": matched, "errors": errors}
