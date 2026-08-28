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
# the key just does `from config import ANTHROPIC_API_KEY`.
load_dotenv(BASE_DIR / ".env")
ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY", "")

# Server --------------------------------------------------------------------
HOST = "127.0.0.1"  # local-only by design — never expose this app to a network
PORT = 8000

# Matching / discovery ------------------------------------------------------
MATCH_THRESHOLD = 60          # jobs >= this get a Claude explanation
DISCOVERY_DELAY_SECONDS = 1.0  # polite pause between company fetches

# Claude models (a constant, so tiers can be swapped without code changes) --
MODEL_PARSER = "claude-haiku-4-5-20251001"  # cheap: CV structurifying
MODEL_REASONING = "claude-haiku-4-5-20251001"  # cheap: one-line match reason
MODEL_COVER_LETTER = "claude-sonnet-5"  # quality: letters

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
