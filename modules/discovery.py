"""Discovery — ATS detection + (Phase 5) feed fetchers.

Phase 4: detect_ats_type + extract helpers (no network calls yet).
Phase 5: fetch_greenhouse / fetch_lever / run_discovery will live here.
"""

import re

# Compiled patterns — keep them module-level for reuse and testability.

# Greenhouse: boards.greenhouse.io/<board> or boards.eu.greenhouse.io/<board>
_GREENHOUSE_RE = re.compile(r"boards(?:\.eu)?\.greenhouse\.io/([^/?#\s]+)", re.IGNORECASE)

# Lever: jobs.lever.co/<company>
_LEVER_RE = re.compile(r"jobs\.lever\.co/([^/?#\s]+)", re.IGNORECASE)

# For ats_type classification we test the host portion; the extract regexes
# are reused here so classification and extraction stay consistent.
_GREENHOUSE_HOST_RE = re.compile(r"boards(?:\.eu)?\.greenhouse\.io", re.IGNORECASE)
_LEVER_HOST_RE = re.compile(r"jobs\.lever\.co", re.IGNORECASE)


def detect_ats_type(url: str) -> str:
    """Return 'greenhouse' | 'lever' | 'unsupported' for a careers URL.

    Rules (Section 3.4 of architecture.md):
      - boards.greenhouse.io/<board> or boards.eu.greenhouse.io/<board> -> greenhouse
      - jobs.lever.co/<company> -> lever
      - anything else -> unsupported
    """
    if not url or not isinstance(url, str):
        return "unsupported"
    # Order matters only for overlap (there is none), but check greenhouse before lever.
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
