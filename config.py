"""Central configuration for Hunter.

Every constant, threshold, path, and (later) ATS selector lives here.
This module must stay dependency-free (no imports of other project modules)
so tests can import it in isolation.
"""

import os
from pathlib import Path

from dotenv import load_dotenv

# Paths ---------------------------------------------------------------------
BASE_DIR = Path(__file__).parent
DB_PATH = BASE_DIR / "hunter.db"
UPLOADS_DIR = BASE_DIR / "uploads"
STATIC_DIR = BASE_DIR / "static"

# Env -----------------------------------------------------------------------
# Secrets live in .env (gitignored). Loading here means any module that needs
# the key just does `from config import DEEPSEEK_API_KEY`.
# DeepSeek is Anthropic-API compatible via DEEPSEEK_BASE_URL
# (https://api.deepseek.com/anthropic). Model: deepseek-flash
# (legacy alias deepseek-v4-flash still accepted, served by V4.1-Flash).
load_dotenv(BASE_DIR / ".env")
DEEPSEEK_API_KEY = os.getenv("DEEPSEEK_API_KEY", "") or os.getenv("ANTHROPIC_API_KEY", "")
DEEPSEEK_BASE_URL = os.getenv("DEEPSEEK_BASE_URL", "https://api.deepseek.com/anthropic")
DEEPSEEK_MODEL = os.getenv("DEEPSEEK_MODEL", "deepseek-flash")
# Backwards-compat aliases (old code imported these names)
ANTHROPIC_API_KEY = DEEPSEEK_API_KEY
LLM_API_KEY = DEEPSEEK_API_KEY
LLM_BASE_URL = DEEPSEEK_BASE_URL

# Server --------------------------------------------------------------------
HOST = "127.0.0.1"  # local-only by design — never expose this app to a network
PORT = 8000

# Matching / discovery ------------------------------------------------------
MATCH_THRESHOLD = 60          # jobs >= this get a Claude explanation
DISCOVERY_DELAY_SECONDS = 1.0  # polite pause between company fetches

# Claude models (a constant, so tiers can be swapped without code changes) --
# All point at DeepSeek Flash (Anthropic-compatible endpoint).
MODEL_PARSER = "deepseek-flash"  # cheap: CV structurifying
MODEL_REASONING = "deepseek-flash"  # cheap: one-line match reason
MODEL_COVER_LETTER = "deepseek-flash"  # quality: letters

# Job status lifecycle (Section 3.5 of architecture.md) ----------------------
JOB_STATUSES = (
    "found",
    "saved",
    "shortlisted",
    "ready_for_review",
    "applied",
    "interview",
    "rejected",
)

# Apply pipeline — ATS selectors & simple-form allowlist (Phase 8) -----------
# Selectors live here (not in code) so they can be tuned when ATS pages change.

# Greenhouse embed form (simpler than careers-page flow)
GREENHOUSE_APPLY_URL = "https://boards.greenhouse.io/embed/job_app?for={board}&token={job_id}"
GREENHOUSE_SELECTORS = {
    "name": 'input[name="job_application[name]"]',
    "email": 'input[name="job_application[email]"]',
    "phone": 'input[name="job_application[phone]"]',
    "resume": 'input[name="job_application[resume]"]',
    "cover_letter": 'textarea[name="job_application[cover_letter]"]',
    "linkedin": 'input[name="job_application[answers_attributes][0][text_value]"]',  # often LinkedIn
    "submit": 'button[type="submit"], input[type="submit"], button:has-text("Submit Application")',
}

LEVER_SELECTORS = {
    "name": 'input[name="name"]',
    "email": 'input[name="email"]',
    "phone": 'input[name="phone"]',
    "linkedin": 'input[name="urls[LinkedIn]"]',
    "cover_letter": 'textarea[name="comments"]',
    "resume": 'input[type="file"][name="resume"]',
    "submit": 'button[type="submit"], button:has-text("Submit")',
}

# Simple = allowlist, not heuristics. Only URLs matching one of these
# substrings are treated as auto-submittable. Everything else → complex.
SIMPLE_FORM_PATTERNS = [
    "boards.greenhouse.io/embed",
    "jobs.lever.co",
    "boards-api.greenhouse.io",
    "lever.co",
]

# Applied-status guard: these statuses block re-apply (already submitted)
APPLIED_STATUSES_BLOCK_REAPPLY = ("applied", "interview", "rejected")
