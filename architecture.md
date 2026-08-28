# JobPilot — Detailed Architecture & Build Plan (v1)

## 1. Overview

JobPilot is a local-first tool that stores your CV and multiple role profiles, discovers new job postings from a list of companies you track, scores each posting's fit against your profiles, tracks everything in an editable spreadsheet-style dashboard, and auto-fills (or auto-submits, where reliably possible) applications on your command.

**Design principles locked in from the spec interview:**
- Runs entirely on your laptop — no hosting, no external accounts, no cloud sync in v1.
- Manual-trigger discovery, not background/scheduled (v1).
- Per-row apply, not bulk (v1).
- Company-anchored discovery via Greenhouse/Lever public feeds, not open aggregator search (v1).
- The tracker is a real spreadsheet substitute: every cell editable by hand, not just read-only output.

---

## 2. Project Structure

```
jobpilot/
├── .env                        # CLAUDE_API_KEY=... (gitignored)
├── .gitignore
├── requirements.txt
├── jobpilot.db                 # SQLite file, created on first run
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

---

## 3. Data Model — Full SQL Schema

```sql
-- profiles: role profiles you're targeting
CREATE TABLE profiles (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,                  -- e.g. "Backend Engineer"
    target_keywords TEXT,                -- comma-separated skills/title terms
    cv_summary TEXT,                     -- tailored summary for this profile
    created_at TEXT DEFAULT CURRENT_TIMESTAMP
);

-- cv_data: your structured CV (single row, editable)
CREATE TABLE cv_data (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    full_name TEXT,
    email TEXT,
    phone TEXT,
    linkedin_url TEXT,
    skills TEXT,                         -- JSON array as text
    experience TEXT,                     -- JSON array as text: [{title, company, dates, bullets}]
    education TEXT,                      -- JSON array as text
    raw_file_path TEXT,                  -- path to original uploaded PDF/docx
    updated_at TEXT DEFAULT CURRENT_TIMESTAMP
);

-- companies: your tracked company list
CREATE TABLE companies (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    careers_url TEXT NOT NULL,
    ats_type TEXT,                       -- 'greenhouse' | 'lever' | 'unsupported'
    last_checked TEXT,                   -- timestamp of last discovery run
    created_at TEXT DEFAULT CURRENT_TIMESTAMP
);

-- jobs: the main tracker table (what the dashboard displays)
CREATE TABLE jobs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    company_id INTEGER REFERENCES companies(id),
    company TEXT NOT NULL,               -- denormalized for easy display/edit
    role TEXT NOT NULL,
    url TEXT,
    description TEXT,
    match_percent INTEGER,               -- 0-100, from matching engine
    profile_id INTEGER REFERENCES profiles(id),
    profile_used TEXT,                   -- denormalized profile name
    match_reasoning TEXT,                -- Claude's one-line "why this fits"
    pay TEXT,                            -- free text, "Not listed" if absent
    applied TEXT DEFAULT 'no',           -- 'yes' | 'no'
    status TEXT DEFAULT 'found',         -- found | shortlisted | applied | interview | rejected
    cover_letter TEXT,                   -- generated, editable before use
    date_found TEXT DEFAULT CURRENT_TIMESTAMP,
    date_applied TEXT,
    notes TEXT,
    extra_1 TEXT,                        -- reserved open columns
    extra_2 TEXT,
    extra_3 TEXT
);

CREATE INDEX idx_jobs_status ON jobs(status);
CREATE INDEX idx_jobs_company ON jobs(company_id);
```

---

## 4. API Endpoints (FastAPI)

| Method | Path | Purpose |
|---|---|---|
| `POST` | `/api/cv/upload` | Upload CV file, trigger parsing |
| `GET` | `/api/cv` | Get parsed CV data |
| `PUT` | `/api/cv` | Save manual corrections to parsed CV |
| `GET` | `/api/profiles` | List role profiles |
| `POST` | `/api/profiles` | Create a role profile |
| `PUT` | `/api/profiles/{id}` | Edit a role profile |
| `DELETE` | `/api/profiles/{id}` | Delete a role profile |
| `GET` | `/api/companies` | List tracked companies |
| `POST` | `/api/companies` | Add a company (name + careers URL) |
| `DELETE` | `/api/companies/{id}` | Remove a company |
| `POST` | `/api/discovery/run` | Trigger manual "Refresh Jobs" — runs discovery + matching for all companies |
| `GET` | `/api/jobs` | List all tracked jobs (supports `?status=`, `?sort=` query params) |
| `PATCH` | `/api/jobs/{id}` | Inline edit any cell (status, notes, pay, etc.) |
| `POST` | `/api/jobs/{id}/cover-letter` | Generate/regenerate cover letter for a job |
| `POST` | `/api/jobs/{id}/apply` | Trigger the apply pipeline for one job |
| `GET` | `/api/jobs/{id}/apply-status` | Poll status of an in-progress apply run |

---

## 5. Feature-by-Feature Build Plan

### Phase 0 — Project Setup
- [ ] Initialize repo, virtualenv, `requirements.txt` (fastapi, uvicorn, playwright, python-dotenv, anthropic, pdfplumber, python-docx, beautifulsoup4, requests)
- [ ] Create `.env` with `CLAUDE_API_KEY`, add `.gitignore` (`.env`, `jobpilot.db`, `uploads/`, `__pycache__/`)
- [ ] Run `db/schema.sql` against a fresh `jobpilot.db`, verify tables exist
- [ ] Stand up bare FastAPI app (`main.py`) serving `static/index.html` at `/`, confirm `localhost:8000` loads a blank page

### Phase 1 — Dashboard Shell (Editable Tracker, No Data Yet)
- [ ] Build `GET /api/jobs` returning an empty list
- [ ] Build `dashboard.js`: fetch `/api/jobs`, render as an HTML table with columns: Company, Role, Match %, Pay, Applied, Status, Date Found, Notes
- [ ] Make every cell inline-editable (click to edit text fields, dropdown for Status, toggle for Applied)
- [ ] Wire cell edits to `PATCH /api/jobs/{id}`, confirm change persists in SQLite and survives a page refresh
- [ ] Add a manually-inserted test row directly via SQL to confirm the full read/edit/persist loop works before any scraping exists

### Phase 2 — CV Upload & Parsing
- [ ] Build `POST /api/cv/upload`: accept PDF/docx, save to `uploads/`
- [ ] `cv_parser.py`: extract raw text (pdfplumber for PDF, python-docx for docx)
- [ ] Send extracted text to Claude with a structured-output prompt (JSON only: name, email, phone, skills, experience, education)
- [ ] Parse Claude's JSON response, insert/update `cv_data` row
- [ ] Build a CV review form in the dashboard (separate `/cv` page or modal) showing parsed fields, editable, saving via `PUT /api/cv`
- [ ] Test with your real CV — confirm skills/experience come through cleanly, fix prompt if parsing misses sections

### Phase 3 — Role Profiles
- [ ] Build `/api/profiles` CRUD endpoints
- [ ] Build a simple profile management screen: list existing profiles, "Add Profile" form (name, target keywords, tailored summary)
- [ ] Create your first 1-2 real profiles (e.g. "Backend Engineer", "Data Analyst") to use in later phases

### Phase 4 — Company List
- [ ] Build `/api/companies` CRUD endpoints
- [ ] Build a company management screen: add company (name + careers URL), list existing, delete
- [ ] Write `detect_ats_type(url)` in `discovery.py`: regex-match `boards.greenhouse.io` and `jobs.lever.co` patterns, else `unsupported`
- [ ] On company add, auto-run detection and store `ats_type`; show it in the list so you see "unsupported" flags immediately
- [ ] Add 3-5 real companies you're targeting, confirm ATS types detect correctly

### Phase 5 — Discovery Engine
- [ ] `discovery.py`: `fetch_greenhouse_jobs(board_url)` — hits the public Greenhouse JSON API (`boards-api.greenhouse.io/v1/boards/{board}/jobs`), returns list of {role, url, description}
- [ ] `discovery.py`: `fetch_lever_jobs(board_url)` — hits Lever's public API (`api.lever.co/v0/postings/{company}`), same return shape
- [ ] `discovery.py`: `run_discovery()` — loops all companies, calls the right fetcher by `ats_type`, skips/flags `unsupported`, updates `last_checked`
- [ ] De-duplication: before inserting, check if a job with the same `url` already exists in `jobs` — skip if so, so re-running discovery doesn't create duplicate rows
- [ ] Build `POST /api/discovery/run`, wire to a "Refresh Jobs" button in the dashboard
- [ ] Click the button for real, confirm new rows appear in the tracker with `status = found` and blank `match_percent` (matching comes next phase)

### Phase 6 — Matching Engine
- [ ] `matching.py`: `keyword_score(job_description, profile_keywords)` — simple overlap/TF-IDF-style scoring, returns 0-100
- [ ] On discovery, run `keyword_score` against every profile for every new job, store the best-fitting profile + score in `match_percent` / `profile_used`
- [ ] `matching.py`: `explain_match(job_description, profile)` — Claude API call, returns one-line reasoning string; only called for jobs above a score threshold (e.g. 60%) to control cost
- [ ] Store the reasoning in `match_reasoning`, display it in the dashboard (e.g. on row hover/expand)
- [ ] Sort/filter the dashboard by `match_percent` descending by default so best matches surface first
- [ ] Add a "3 new matches" banner after a refresh completes, based on rows changed in that run

### Phase 7 — Cover Letter Generation
- [ ] `cover_letter.py`: `generate_cover_letter(cv_data, job_description, profile)` — Claude call producing a tailored draft
- [ ] Build `POST /api/jobs/{id}/cover-letter`, wire to a "Generate Cover Letter" button per row
- [ ] Show the generated letter in an editable textarea (modal or expandable row) so you can revise before it's used
- [ ] Save edits back via the existing `PATCH /api/jobs/{id}` (cover_letter field)

### Phase 8 — Apply Pipeline (Simple Forms First)
- [ ] `apply_pipeline.py`: classify a job's application form as "simple" (single page, no login, no free-text essay fields, no CAPTCHA) vs "complex" — start with a manual allowlist of known-simple ATS patterns (many Greenhouse/Lever forms qualify) rather than trying to auto-detect every case
- [ ] Playwright script: open the application URL, fill name/email/phone/LinkedIn from `cv_data`, upload resume file, fill cover letter field if present
- [ ] For "simple" forms: click submit, capture confirmation, update `applied = yes`, `date_applied = now`, `status = applied`
- [ ] Build `POST /api/jobs/{id}/apply`, wire to an "Apply" button per row (only enabled once `status = shortlisted` or better)
- [ ] Test end-to-end on 1-2 real simple-form postings, verify the submission actually lands (check confirmation email/page)

### Phase 9 — Apply Pipeline (Complex Forms)
- [ ] Extend `apply_pipeline.py`: for "complex" forms, run the same auto-fill logic but stop before clicking submit
- [ ] Leave the Playwright browser window open (non-headless mode) at the filled-in review screen so you can check it and submit manually
- [ ] Update `status` to `ready_for_review` instead of `applied` in this path, so the tracker reflects "filled but not yet sent"
- [ ] Test on a company site that requires login or has custom questions, confirm the hand-off point feels right (not too early, not too late)

### Phase 10 — Polish & Edge Cases
- [ ] Handle discovery failures gracefully (network error, ATS API change) — log and flag the company row rather than crashing the whole run
- [ ] Add a "last checked" timestamp per company, visible in the company management screen
- [ ] Add basic input validation (can't add a company with a blank URL, etc.)
- [ ] Add a lightweight loading state in the dashboard while discovery/matching/apply runs are in progress
- [ ] Write a short `README.md`: how to install, set up `.env`, run the server, and use each screen

---

## 6. Future Scope (explicitly deferred past v1)

| Feature | What it adds | Why deferred |
|---|---|---|
| Open discovery (aggregators) | Finds jobs/companies beyond your named list | Aggregators have heavy anti-scraping protection; get the company-anchored loop solid first |
| Bulk apply | "Apply to all shortlisted" in one click | Per-row keeps you in control while trust in the pipeline builds |
| Cron scheduling | Discovery runs automatically (e.g. daily) | Unreliable on a laptop that's sometimes off; pairs with the existing manual button as fallback |
| Salary estimation | Claude estimates a pay range when not listed, clearly labeled as an estimate | Avoids fabricated numbers being mistaken for real listings in v1 |
| Notifications | Desktop/email alert on new matches | Only useful once discovery is background/scheduled |
| Hosted/cloud version | Deploy on your existing domain | Prove the local tool first; hosting adds auth/security scope |
| More ATS support | Workday, iCIMS, etc. beyond Greenhouse/Lever | Expand as "unsupported" companies accumulate in your real list |
