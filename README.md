# Hunter — Local-First Job Search & Auto-Apply

Hunter is a **local-first** job-search tracker that runs entirely on your laptop. It stores your CV, watches Greenhouse/Lever boards for companies *you* choose, scores new postings against your role profiles, generates tailored cover letters, and auto-fills application forms — auto-submitting only when safe.

> Local-only: binds `127.0.0.1:8000`, stores everything in `hunter.db`, never exposes your data to a network.

---

## Prerequisites

- Python 3.11+ (tested on 3.12)
- A Claude API key (Anthropic) for CV parsing / matching / cover letters
- Chromium for the apply pipeline (via Playwright)

---

## Quick Start

```bash
# 1. Clone
git clone https://github.com/Srimanvarma001/Hunter.git
cd Hunter

# 2. Virtual env (Windows shown; macOS/Linux: python3 -m venv .venv && source .venv/bin/activate)
python -m venv .venv
.\.venv\Scripts\activate

# 3. Install deps
pip install -r requirements.txt

# 4. Chromium for apply automation
playwright install chromium

# 5. Env — never commit this file
copy .env.example .env   # or create .env manually
# Edit .env and set:
# ANTHROPIC_API_KEY=sk-ant-...

# 6. Run
uvicorn main:app --reload --host 127.0.0.1 --port 8000

# 7. Open
# http://127.0.0.1:8000
```

On first run `hunter.db` is created and `uploads/` is used for your original CV file. Both are gitignored.

---

## Tour of the Dashboard

| Button | What it does | API |
|--------|--------------|-----|
| **Upload CV** | Pick a text-extractable PDF/DOCX → `extract_text` + `parse_with_claude` → editable form (name, email, skills, experience, education). Scanned/image PDFs are rejected with a clear message (no OCR in v1). | `POST /api/cv/upload`, `GET /api/cv`, `PUT /api/cv` |
| **Profiles** | Create role profiles (e.g. “Backend Engineer”) — name + comma-separated `target_keywords` + tailored `cv_summary`. Used for matching and cover letters. | `POST/GET/PUT/DELETE /api/profiles` |
| **Companies** | Track companies you care about. Paste a Greenhouse (`boards.greenhouse.io/<board>` or `boards.eu.greenhouse.io/<board>`) or Lever (`jobs.lever.co/<slug>`) URL. ATS is auto-detected and shown as a badge; `unsupported` shows a hint. | `POST/GET/PUT/DELETE /api/companies` |
| **Refresh Jobs** | Fetches public JSON feeds for every tracked company, dedupes by `url`, inserts `status='found'` rows, then scores unscored jobs. Runs as a background task; poll banner shows `N new jobs · M matched · E errors`. One dead/unsupported company never aborts the batch. | `POST /api/discovery/run` → poll `GET /api/discovery/status` |

### Job Tracker (spreadsheet)

Columns: Company, Role, Match %, Pay, Applied, Status, Date Found, Notes, Extra 1-3. Every cell is inline-editable (click → type → Enter/blur commits, Esc cancels) and persists via `PATCH /api/jobs/{id}`. Debounced to avoid per-keystroke storms.

- **Match %** is keyword-scored 0–100 against your best profile. Jobs ≥ `MATCH_THRESHOLD` (60) get a one-line Claude reasoning (shown on hover/click, `match_reasoning`). NULL until scored; re-runs don’t re-score.
- **Status** enum: `found → saved → shortlisted → ready_for_review → applied → interview → rejected`. `ready_for_review` = complex form auto-filled, awaiting your click.
- **Applied** is derived text `yes/no` from status (stored, so `WHERE applied='no'` is trivial).
- **Sorting**: default `match_percent:desc` (NULLs last).

Row actions:

- **Cover Letter** — opens modal: `Generate` (calls `POST /api/jobs/{id}/cover-letter`, 3–4 paragraphs, model `claude-sonnet` via `modules/cover_letter.py`, truncates description to 2000 chars) → editable textarea → `Save` (PATCH) or `Regenerate` (with `confirm()`). Letter is stored on `jobs.cover_letter`.
- **Apply** — see below. `Ctrl/Cmd+click` triggers `preview` mode (fill, screenshot, no submit) for selector testing.

---

## Apply Pipeline — Simple vs Complex (important)

**Rule:** Hunter only auto-submits forms it classifies as **simple** via an allowlist. Everything else is auto-filled then handed to you.

- **Simple** = URL contains an allowlisted substring (`boards.greenhouse.io/embed`, `jobs.lever.co`, … in `config.SIMPLE_FORM_PATTERNS`) **and** the form has no required custom questions, no login, no CAPTCHA, single page. Phase 8 selectors live in `config.GREENHOUSE_SELECTORS` / `LEVER_SELECTORS`.
  - `Apply` → headless Chromium fills name/email/phone/linkedin/resume (`raw_file_path`)/cover letter → clicks submit → waits for success (URL or `.application--success`) → `status='applied'`, `applied='yes'`, `date_applied` stamped. You verify via confirmation email, not just the browser.
  - If any required selector is missing, the pipeline reclassifies **complex on the fly** and hands off (never guess-submit).
- **Complex** = everything else (login-gated, multi-step, essay, CAPTCHA, custom required fields). Phase 9:
  - `Apply` → **non-headless** browser, navigates, if login wall (`input[type=password]`) appears it waits up to ~60s for you to log in, then fills base fields, uploads resume, fills cover letter, **stops before submit**, sets `status='ready_for_review'`, `applied='no'`, leaves window open for ~15s for you to review. You submit manually, then click **Mark as applied** (appears on that row) to flip to `applied`.
  - Preview mode for complex: fills, screenshots to `uploads/preview_job_{id}.png`, no status change.

Polling: `POST /api/jobs/{id}/apply` (202) → `GET /api/jobs/{id}/apply-status` (`filling` | `submitting` | `done` | `handed_off` | `preview_done` | `error`).

**Selectors drift** when ATS pages change — tune them in `config.py` without touching pipeline code. Playwright MCP (`opencode.json`) is configured for live DOM iteration.

---

## Input Validation (Phase 10)

All writes validate and return UI-safe JSON errors:

- Blank company/profile names → `400`
- `careers_url` must look like `https://…` → `400`
- Duplicate company name (case-insensitive) → `409`
- Bad CV file type (not PDF/DOCX) → `400`; scanned PDF (<100 chars) → `400` with “no OCR in v1”
- Empty PATCH → `400`; unknown status → `400`; not-editable field → `400`
- Missing CV / resume file on apply → `400`
- Re-apply on `applied/interview/rejected` → `400`

Frontend surfaces these via the status line (`setStatus(..., true)`) and console for discovery batch errors.

---

## Logging

- File + console via `hunter.log` (gitignored). Created on startup (`main.py` + `modules/apply_pipeline.py`).
- Format: `%(asctime)s [%(levelname)s] %(name)s: %(message)s` at INFO.
- Captures: discovery per-company errors, Claude failures, Playwright steps, apply `done`/`handed_off`/`error`.
- Grep-able, deletable: `cat hunter.log`, or delete it and it’s recreated.

---

## Project Layout (Section 2 of `architecture.md`)

```
hunter/
├── main.py                     # FastAPI app, routes, background tasks
├── config.py                   # constants, thresholds, ATS selectors
├── db/
│   ├── schema.sql               # 4 tables + indexes (canonical)
│   ├── connection.py            # row_factory + PRAGMA foreign_keys = ON + WAL
│   └── queries.py                # all SQL, plain dicts
├── modules/
│   ├── cv_parser.py               # extract_text + parse_with_claude
│   ├── discovery.py                # ATS detection + Greenhouse/Lever fetchers + run_discovery
│   ├── matching.py                 # keyword_score + explain_match + match_new_jobs
│   ├── cover_letter.py             # generate_cover_letter (Claude Sonnet)
│   └── apply_pipeline.py           # classify_form + apply_to_job (Playwright)
├── static/
│   ├── index.html, dashboard.js, styles.css
├── uploads/                       # gitignored
├── hunter.db                      # gitignored (WAL/SHM too)
├── hunter.log                     # gitignored
├── requirements.txt
├── opencode.json                  # MCP: playwright, sqlite, fetch, context7
└── .opencode/skills/hunter/SKILL.md
```

Conventions: modules never inline SQL (use `queries.py`); queries never call Claude/browser; `config.py` is dependency-free.

---

## Data Model Highlights (Section 3)

- `profiles`: `name`, `target_keywords` (comma-separated), `cv_summary`
- `cv_data`: single row, `skills`/`experience`/`education` as JSON-as-TEXT
- `companies`: `name`, `careers_url`, `ats_type` (`greenhouse`/`lever`/`unsupported`), `last_checked`
- `jobs`: main tracker, denormalized `company`/`profile_used`, dedupe on `url`, indexes on `status/company_id/url`, `applied` derived from `status`, `match_percent` NULL until scored.

---

## Testing the Happy Path (end-to-end)

1. `POST /api/cv/upload` with a real PDF → edit a skill → `PUT /api/cv`.
2. Create two profiles.
3. Add e.g. `https://boards.greenhouse.io/stripe` and `https://jobs.lever.co/figma` → verify badges.
4. `Refresh Jobs` → banner `N new jobs · M matched`; hover Match % for reasoning.
5. `Generate Cover Letter` on a top match → edit → Save → refresh persists.
6. `Apply` in **preview** first (`Ctrl+click`): check `uploads/preview_job_{id}.png` and that no `applied` row changed.
7. `Apply` in `auto` on a known-simple form → row → `applied`, browser confirms, email arrives. For a complex/login form → `ready_for_review` → `Mark as applied` after manual submit.

---

## Troubleshooting

- `ANTHROPIC_API_KEY` missing → CV parse / matching reasoning / cover letter return 500 with clear message; discovery still works (score 0–100 without reasoning).
- Feed 404/timeout → that company’s `reason` appears in banner/`/api/discovery/status` `errors`; others still inserted.
- Apply “resume file not found” → re-upload CV (file lives in `uploads/`).
- Selector not found → auto reclassified complex → `ready_for_review` (never auto-submit partial).
- Port in use → `lsof -i :8000` or change `PORT` in `config.py`.

---

## Security

- Local-only, `127.0.0.1` bind, no auth (do not port-forward).
- `.env` is gitignored before first commit.
- Only outbound calls: Greenhouse/Lever public feeds, Claude API, and the form submission you trigger.

---

## Future Scope (deferred)

Aggregators, bulk apply, cron, OCR, salary estimation, notifications, Workday/iCIMS, hosted version — see `architecture.md` §10.

---

## License

Private local tool — no license asserted.
