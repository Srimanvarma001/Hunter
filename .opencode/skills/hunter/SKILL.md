---
name: hunter
description: Use when working on the Hunter (job search & auto-apply) project. Covers SQLite schema conventions, form classification rules, and project structure from architecture.md. Trigger on any Hunter related task.
---

# Hunter Project Conventions

Use this skill when working on the Hunter codebase to avoid re-deriving architectural decisions.

## Project Structure

```
hunter/
├── .env                        # CLAUDE_API_KEY=... (gitignored)
├── .gitignore
├── requirements.txt
├── hunter.db                 # SQLite file, created on first run
├── main.py                     # FastAPI app entrypoint
├── config.py                   # constants, thresholds, paths
├── db/
│   ├── schema.sql               # table definitions
│   ├── connection.py             # SQLite connection helper
│   └── queries.py                # all SQL statements, centralized
├── modules/
│   ├── cv_parser.py               # PDF/docx -> structured CV via Claude
│   ├── discovery.py                # ATS detection + Greenhouse/Lever fetchers
│   ├── matching.py                 # keyword scoring + Claude reasoning pass
│   ├── cover_letter.py             # Claude cover letter generation
│   └── apply_pipeline.py           # Playwright form-fill / submit logic
├── static/
│   ├── index.html                  # dashboard shell
│   ├── dashboard.js                 # table rendering, inline edit, buttons
│   └── styles.css
├── uploads/
│   └── cv_original.pdf              # your uploaded CV, kept for reference
└── tests/
    ├── test_discovery.py
    ├── test_matching.py
    └── test_apply_pipeline.py
```

## SQLite Schema Conventions (Section 3)

### Tables

- **profiles** — Role profiles you're targeting. Fields: `id`, `name`, `target_keywords` (comma-separated), `cv_summary`, `created_at`.
- **cv_data** — Single-row structured CV. Fields: `id`, `full_name`, `email`, `phone`, `linkedin_url`, `skills` (JSON array as text), `experience` (JSON array as text: `[{title, company, dates, bullets}]`), `education` (JSON array as text), `raw_file_path`, `updated_at`.
- **companies** — Tracked company list. Fields: `id`, `name`, `careers_url`, `ats_type` (`'greenhouse'` | `'lever'` | `'unsupported'`), `last_checked`, `created_at`.
- **jobs** — Main tracker table (dashboard displays this). Fields: `id`, `company_id` (FK), `company` (denormalized), `role`, `url`, `description`, `match_percent` (0-100, NULL until scored), `profile_id` (FK), `profile_used` (denormalized), `match_reasoning`, `pay`, `applied` (`'yes'` | `'no'`), `status` (`found` | `saved` | `shortlisted` | `ready_for_review` | `applied` | `interview` | `rejected`), `cover_letter`, `date_found`, `date_applied`, `notes`, `extra_1`, `extra_2`, `extra_3`.

### Key Conventions

- JSON arrays stored as TEXT columns (skills, experience, education).
- `company` / `profile_used` are denormalized in `jobs` for easy display/edit even though FKs exist.
- `applied` is a text `'yes'`/`'no'` (not boolean), **derived from `status`**: set to `'yes'` when status becomes `applied`, `interview`, or `rejected`. Any code that sets `status` must set `applied` in the same UPDATE.
- `status` is an enum string: `found → saved → shortlisted → ready_for_review → applied → interview → rejected` (7 values). `ready_for_review` = complex form auto-filled, awaiting manual submit (Phase 9).
- `match_percent` is NULL until scored; scoring runs once per job (idempotent re-runs don't re-score).
- Dedupe key for jobs is `url`.
- Indexes on `jobs(status)`, `jobs(company_id)`, `jobs(url)`.

## Form Classification Rule (Phase 8)

When classifying an application form in `apply_pipeline.py`:

- **Simple form** — single page, no login required, no free-text essay fields, no CAPTCHA. Start with a manual allowlist of known-simple ATS patterns (many Greenhouse/Lever forms qualify) rather than trying to auto-detect every case.
- **Complex form** — anything else (login, multi-step, essay questions, CAPTCHA, custom JS flows).

Simple forms get auto-submitted. Complex forms get auto-filled but stop before submit, leaving Playwright open for manual review.

## MCP Servers

This project has the following MCP servers configured in `opencode.json`:

| Server | Package | Purpose |
|--------|---------|---------|
| `playwright` | `@playwright/mcp` | Phase 8-9 apply pipeline development/testing |
| `sqlite` | `@anthropic/mcp-server-sqlite` | Inspecting `hunter.db` during development |
| `fetch` | `mcp-server-fetch` (via uvx) | Checking Greenhouse/Lever API response shapes |
| `context7` | `@upstash/context7-mcp` | Current FastAPI/Playwright docs |

## Key Files to Reference

- `architecture.md` — Full build plan. Sections: 2 project structure, 3 data model, 4 API endpoints, 5 phase-by-phase checklist, 6 core workflows, 7 security, 8 testing strategy, 9 tooling, 10 future scope, 11 glossary.
- `db/schema.sql` — Canonical table definitions (mirrors architecture.md Section 3).
- `config.py` — All constants, thresholds, paths, and ATS selector maps.
- `modules/apply_pipeline.py` — Playwright form-fill logic (Phase 8-9).

## Rule

If architecture.md changes the schema, status enum, or form-classification rule, update this file in the same commit — the doc and skill are one logical unit.
