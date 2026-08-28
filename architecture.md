# Hunter — Detailed Architecture & Build Plan (v2)

> **What this document is:** the single source of truth for the Hunter project — how it works, how it's built, and the exact order to build it. Every feature below ends in something you can click and verify. Build in phase order; don't skip ahead.
>
> **Companion files:** the repo-level skill at `.opencode/skills/hunter/SKILL.md` mirrors the conventions in Sections 3, 4, 5, and 9. If you change the schema, status enum, or form-classification rule, update the skill file in the same commit.

---

## 1. Overview

### 1.1 What Hunter is

Hunter is a **local-first job-search and auto-apply tool** that runs entirely on your laptop. It:

1. Stores your **CV** (uploaded once, parsed into structured data, then hand-correctable).
2. Stores one or more **role profiles** (e.g. "Backend Engineer", "Data Analyst") — each a name, a set of target keywords, and a tailored summary.
3. Watches a list of **companies you choose** by reading their public careers feeds (Greenhouse and Lever in v1).
4. **Scores** every discovered job posting against each profile and shows you a match percentage with a one-line reason.
5. Tracks everything in an **editable spreadsheet-style dashboard** — every cell is editable by hand, like Excel.
6. **Generates tailored cover letters** you can edit before they're used.
7. **Auto-fills application forms** on your command — and auto-submits only when the form is reliably automatable; otherwise it fills the form and hands it to you for the final click.

The working name is **Hunter** — it hunts for you; you stay in control of every application.

### 1.2 Why it exists (the problem)

Job boards (LinkedIn, Indeed) are noisy, apply-tracking is done in haphazard spreadsheets, and applying to 20+ companies by hand means re-typing the same CV, cover letters, and form fields over and over. Hunter replaces that with: a single CV + profiles, a live ranked list of matching open roles from companies you actually want to work at, and a one-click apply path where the boring parts (form filling) are automated.

### 1.3 The core loop (at a glance)

```
                         ┌──────────────────────────────────────────────┐
                         │                HUNTER (local)                │
                         │                                              │
  Your CV ───────────►  CV Parser ──► cv_data (structured, editable)   │
  (PDF/docx)                          ▲                                │
                                      │ fed into                       │
  Role profiles ──►  profiles table   │                                │
                                      │                                │
  Companies ──► Discovery ──► jobs table ──► Matching ──► cover letter │
  (careers URL)      (fetch feeds)   (found rows)  (score + reason)    │
                                              │                        │
  YOU: edit cells / shortlist / apply ◄───────┘                        │
        │                                                              │
        ▼                                                              │
  Apply pipeline (Playwright) ──► status = applied / ready_for_review │
                                                                       │
  Dashboard: HTML table, every cell editable, PATCHes back to SQLite  │
                      └──────────────────────────────────────────────┘
```

### 1.4 Design principles (locked in, with why)

| # | Principle | Why |
|---|---|---|
| 1 | **Local-first.** Runs on your laptop. No hosting, no external accounts, no cloud sync in v1. | Your CV, salary notes, and application history are private. No server to maintain or pay for. You can delete `hunter.db` and it's gone. |
| 2 | **Manual-trigger discovery.** Discovery runs when you press "Refresh Jobs", not on a cron. | Laptops sleep and go offline; background jobs fail silently. A manual button is predictable and debuggable. (Automation is a future-scope item.) |
| 3 | **Per-row apply.** Apply to one job at a time, always. | Trust in automation must be built job-by-job. Bulk apply is future scope. |
| 4 | **Company-anchored discovery.** We read Greenhouse/Lever **public JSON feeds** for the companies on *your* list. No aggregator scraping (LinkedIn/Indeed/Google Jobs). | Public feeds are official, stable, and ToS-friendly. Aggregators are heavily anti-bot protected and legally murky. |
| 5 | **Real spreadsheet.** The tracker is not a read-only report — every cell is editable and persists. | This is the single feature that makes the tool usable as a daily driver. You should be able to fix a typo in a company name or bump a status without touching SQL. |
| 6 | **Auto-submit only on "simple" forms.** Complex forms get auto-filled but stopped before submit. | Never let automation send an application you can't review. Simple = single page, no login, no essays, no CAPTCHA. |

### 1.5 User stories (the shapes we build for)

- **AS A** job seeker, **I WANT** to upload my CV once and have my name/email/phone/skills extracted, **SO THAT** I never re-type them into a form.
- **AS A** job seeker, **I WANT** to maintain 1–2 target role profiles, **SO THAT** a single "Refresh" tells me which of the newest postings at my target companies fit best.
- **AS A** job seeker, **I WANT** to click one button and see new jobs ranked by match % with a one-line reason, **SO THAT** I can prioritize where to spend effort.
- **AS A** job seeker, **I WANT** the tracker to behave like a spreadsheet (edit any cell), **SO THAT** I can keep notes, set statuses, and record salary figures by hand.
- **AS A** job seeker, **I WANT** a tailored cover letter generated and editable per job, **SO THAT** I don't write 20 letters from scratch.
- **AS A** job seeker, **I WANT** to press "Apply" and have the form filled (and submitted when safe), **SO THAT** the 5 minutes of typing turns into a few seconds of review.

### 1.6 Non-goals for v1 (explicit)

- No job aggregation beyond your named companies.
- No automatic/scheduled discovery.
- No bulk apply.
- No multi-user / accounts / cloud.
- No mobile app.
- No support for Workday / iCIMS / SmartRecruiters (they're flagged `unsupported` and skipped).
- No OCR of scanned CVs (must be text-extractable PDF/DOCX; scanned pages are a future-scope item).

---

## 2. Project Structure

### 2.1 Full annotated tree

```
hunter/                            # ← this repo (folder name is "Hunter")
├── .env                           # API keys, local only, GITIGNORED
├── .gitignore
├── requirements.txt
├── README.md                      # how to install, run, use (written in Phase 10)
├── hunter.db                      # SQLite file — created on first run, GITIGNORED
├── main.py                        # FastAPI app entrypoint: routes + static serving
├── config.py                      # every constant, threshold, path, and ATS selector lives here
├── db/
│   ├── schema.sql                 # canonical CREATE TABLE statements (source of truth)
│   ├── connection.py              # SQLite connection helper (row factory, FK pragma)
│   ├── init_db.py                 # runs schema.sql idempotently (CREATE TABLE IF NOT EXISTS)
│   └── queries.py                 # ALL SQL lives here — modules never inline SQL
├── modules/
│   ├── cv_parser.py               # extract_text(path) + parse_with_claude(text) → cv_data JSON
│   ├── discovery.py               # detect_ats_type() + fetch_greenhouse() + fetch_lever() + run_discovery()
│   ├── matching.py                # keyword_score() + explain_match() + match_new_jobs()
│   ├── cover_letter.py            # generate_cover_letter(cv, job, profile) → markdown text
│   └── apply_pipeline.py          # classify_form() + apply_to_job() + Playwright automation
├── static/
│   ├── index.html                 # dashboard shell (table + top bar + modals)
│   ├── dashboard.js               # rendering, inline edit, fetch/PATCH wiring
│   └── styles.css
├── uploads/                       # original CV files, GITIGNORED
│   └── cv_original.pdf            # (your uploaded file)
└── tests/
    ├── conftest.py                # test DB fixture (in-memory or temp file)
    ├── test_discovery.py          # ATS detection + fetcher mapping (mocked HTTP)
    ├── test_matching.py           # keyword scoring + reasoning gating
    └── test_apply_pipeline.py     # form classification + selector mapping (Playwright off by default)
```

### 2.2 What each module is responsible for (and what it must NOT do)

| File | Owns | Must NOT |
|---|---|---|
| `main.py` | HTTP routes, request validation, orchestration between frontend and modules | No SQL, no Playwright, no Claude calls inline — delegate to modules |
| `config.py` | All constants: paths, thresholds, model names, ATS selector maps, simple-form allowlist | No imports of other project modules (keep it dependency-free so tests can import it) |
| `db/connection.py` | `get_connection()` — opens a connection, sets `row_factory = sqlite3.Row`, runs `PRAGMA foreign_keys = ON` | No business logic |
| `db/queries.py` | Parameterized SQL for every table; every function returns plain dicts / lists | No side effects beyond the DB |
| `db/init_db.py` | Executes `schema.sql` on a fresh DB | Called once at startup; must be idempotent |
| `modules/cv_parser.py` | PDF/DOCX text extraction + Claude structured parsing | No network calls other than Claude |
| `modules/discovery.py` | ATS detection + HTTP fetch of Greenhouse/Lever feeds + insert-with-dedupe | No Claude, no scoring |
| `modules/matching.py` | Keyword scoring + Claude explanation + assigning best profile per job | No HTTP fetching of job feeds |
| `modules/cover_letter.py` | Claude cover-letter generation | No DB writes (saving is the caller's job) |
| `modules/apply_pipeline.py` | Playwright browser automation: classify → fill → submit/hand-off → update DB | No rendering; reports result back to the API layer |
| `static/*` | All UI | No server logic |

**Convention that matters:** *modules never inline SQL* — they call `db/queries.py`. *Queries never call Claude or the browser.* This keeps every piece independently testable and lets you swap the AI provider without touching the database layer.

---

## 3. Data Model — Full SQL Schema & Field Reference

### 3.1 Canonical schema

```sql
-- profiles: role profiles you're targeting
CREATE TABLE profiles (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,                  -- e.g. "Backend Engineer"
    target_keywords TEXT,                -- comma-separated skills/title terms, e.g. "python, fastapi, sql, backend"
    cv_summary TEXT,                     -- tailored summary used in cover letters for this profile
    created_at TEXT DEFAULT CURRENT_TIMESTAMP
);

-- cv_data: your structured CV (single row, editable)
CREATE TABLE cv_data (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    full_name TEXT,
    email TEXT,
    phone TEXT,
    linkedin_url TEXT,
    skills TEXT,                         -- JSON array as text, e.g. '["Python", "SQL", ...]'
    experience TEXT,                     -- JSON array as text: [{title, company, dates, bullets: [...]}, ...]
    education TEXT,                      -- JSON array as text: [{degree, school, year}, ...]
    raw_file_path TEXT,                  -- absolute path to original uploaded PDF/DOCX
    updated_at TEXT DEFAULT CURRENT_TIMESTAMP
);

-- companies: your tracked company list
CREATE TABLE companies (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    careers_url TEXT NOT NULL,           -- the URL you pasted (see 3.4 ATS detection)
    ats_type TEXT DEFAULT 'unsupported', -- 'greenhouse' | 'lever' | 'unsupported'
    last_checked TEXT,                   -- timestamp of last successful discovery run
    created_at TEXT DEFAULT CURRENT_TIMESTAMP
);

-- jobs: the main tracker table (what the dashboard displays)
CREATE TABLE jobs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    company_id INTEGER REFERENCES companies(id),
    company TEXT NOT NULL,               -- denormalized for easy display/edit
    role TEXT NOT NULL,
    url TEXT,
    description TEXT,                    -- plain-text (HTML stripped) job description
    match_percent INTEGER,               -- 0-100, from matching engine; NULL = not yet scored
    profile_id INTEGER REFERENCES profiles(id),
    profile_used TEXT,                   -- denormalized profile name, for display without a JOIN
    match_reasoning TEXT,                -- Claude's one-line "why this fits"
    pay TEXT,                            -- free text: "Not listed" if absent, or as written on the posting
    applied TEXT DEFAULT 'no',           -- 'yes' | 'no' (derived from status — see 3.5)
    status TEXT DEFAULT 'found',         -- see status lifecycle in 3.5
    cover_letter TEXT,                   -- generated, editable before use
    date_found TEXT DEFAULT CURRENT_TIMESTAMP,
    date_applied TEXT,
    notes TEXT,                          -- your free-text scratchpad
    extra_1 TEXT,                        -- reserved open columns (future: add without migrations)
    extra_2 TEXT,
    extra_3 TEXT
);

CREATE INDEX idx_jobs_status  ON jobs(status);
CREATE INDEX idx_jobs_company ON jobs(company_id);
CREATE INDEX idx_jobs_url     ON jobs(url);          -- dedupe is url-based; index it
```

### 3.2 Field-by-field notes

**`profiles`**
- `target_keywords` is a **comma-separated plain string** (not JSON) — it's typed by hand in a simple text field, and the keyword scorer splits on commas. If we ever need weighting (e.g. `python:3`), that's a v2 schema change — don't build it now.
- `cv_summary` is the profile-flavored elevator pitch fed into cover letters.

**`cv_data`**
- Single row (id always 1 in practice). It's an upsert: upload → parse → replace the one row.
- `skills`, `experience`, `education` are **JSON arrays stored as TEXT** — this is deliberate. SQLite has no native array type, and we always read/write the whole CV at once, so a JSON blob is simpler than child tables and keeps `queries.py` trivial. Downside (can't query "all jobs matching skill X" in SQL) is acceptable for v1.
- `experience` item shape: `{ "title", "company", "dates", "bullets": [ ... ] }`. Enforce this shape in the Claude parsing prompt (Section 5, Phase 2).
- `raw_file_path` stores where the uploaded original lives so the apply pipeline can re-upload it.

**`companies`**
- `careers_url` is **whatever the user pastes** (see 3.4). We don't normalize it beyond the ATS detection regex.
- `ats_type` is computed at add-time and shown in the UI so "unsupported" companies are visible immediately.

**`jobs`**
- `company` and `profile_used` are **denormalized** — copied from the company/profile rows at insert time. Rationale: the dashboard table should render without N JOINs, and cells stay editable (if you hand-edit the displayed company name, you edit the job row, not the canonical company row).
- `url` is the **dedupe key** (Section 5, Phase 5) — index it.
- `description` stores **plain text, HTML stripped** (Greenhouse/Lever return HTML in `content`/`descriptionPlain`-ish forms). Matching and cover letters read this field.
- `match_percent` is `NULL` until scored, so "Refresh" can re-score only unscored rows (idempotent re-runs don't burn Claude calls).
- `extra_1..3` are reserved so you can add columns (e.g. "salary offered", "referral contact") without a migration — Phase 1 wires them into the editable table generically.

### 3.3 Relationships

```
profiles 1 ──── * jobs
              (job.profile_id → profile; job.profile_used copies the name)

companies 1 ─── * jobs
              (job.company_id → company; job.company copies the name)
```

There are deliberately **no** FK-enforced cascade rules: deleting a company leaves its historical jobs in the tracker (you still want the record), but the API layer orphans their `company_id` (sets it NULL) before deleting the company row.

### 3.4 ATS type detection (v1 rule)

`detect_ats_type(careers_url)` returns one of `greenhouse | lever | unsupported`, matched by regex:

| Input URL pattern | ats_type |
|---|---|
| `boards.greenhouse.io/<board>` or `boards.eu.greenhouse.io/<board>` | `greenhouse` |
| `jobs.lever.co/<company>` | `lever` |
| anything else | `unsupported` |

The **board token** (Greenhouse) and **company slug** (Lever) are extracted from the same URL by `discovery.py` at fetch time. If the user pastes a bare careers homepage (e.g. `https://careers.acme.com`), v1 marks it `unsupported` and shows a hint in the UI telling them to paste the Greenhouse/Lever link instead. (Auto-detecting via scraping the homepage for embedded ATS links is a listed Phase 5 stretch step — see 5.5.)

### 3.5 Status lifecycle & the `applied` column

```
                       ┌─────────────────────────────────────────────┐
  discovered ──► found ──► saved ──► shortlisted ──► ready_for_review│
      │         (new)     (mark     (match % ≥       (complex form   │
      │                    for later) threshold OR   auto-filled,    │
      │                               you set it)     awaiting you)  │
      │                                                              │
      └────────────────────────────► applied ──► interview ──► rejected
                                       (form submitted)
```

**Canonical status enum:** `found | saved | shortlisted | ready_for_review | applied | interview | rejected`

- `found` — discovered by refresh, not yet scored (match_percent NULL).
- `saved` — you want to apply later but haven't acted. *(Optional; you can skip straight to shortlisted.)*
- `shortlisted` — match % is at/above threshold **or** you manually marked it. This is the minimum state that unlocks the Apply button.
- `ready_for_review` — the apply pipeline auto-filled a **complex** form and stopped; the browser is open, waiting for your final click (Phase 9).
- `applied` — form submitted (auto for simple forms, manually after review for complex).
- `interview` / `rejected` — outcome statuses you set by hand (or from future integrations).

**The `applied` column is derived, but stored:** `applied = 'yes'` when `status` moves to `applied`, `interview`, or `rejected`. It exists so the dashboard column and simple filters (`show only unapplied`) are a plain `WHERE applied = 'no'` — no enum-membership logic in SQL. **Keep them consistent:** any code that sets `status` must set `applied` in the same `UPDATE`.

### 3.6 Conventions recap (these go in the skill file too)

- JSON arrays stored as TEXT (skills, experience, education).
- `company` / `profile_used` denormalized in `jobs` for display + hand-editing.
- `applied` is TEXT `'yes'`/`'no'` (not a boolean), derived from `status`.
- `status` is one of the 7 values above; transitions are manual or pipeline-driven.
- `match_percent` NULL until scored; scoring is one-shot per job (idempotent re-runs).
- Dedupe key for jobs is `url`.
- Indexes: `jobs(status)`, `jobs(company_id)`, `jobs(url)`.

---

## 4. API Endpoints (FastAPI)

### 4.1 Conventions

- Base: `http://localhost:8000`. All data endpoints under `/api/...`.
- **No auth** — localhost-only by design. Do not expose this app to a network; bind `127.0.0.1` in uvicorn.
- Every response is JSON. Successes return the affected row/object or `{"ok": true}`.
- Errors return `{"error": "<message>"}` with a status code:
  - `400` — bad input (missing field, blank URL, unparseable CV).
  - `404` — unknown id.
  - `409` — conflict (e.g. duplicate company name).
  - `500` — internal error (network failure, Claude failure, browser failure). The message should be safe to show in the UI.
- `db/queries.py` functions take and return **plain dicts** (SQLite rows converted via `sqlite3.Row` + `dict()`), so routes never leak raw tuples.
- Long operations (discovery, apply) run as **FastAPI background tasks** (`BackgroundTasks`); the endpoint returns immediately with `{"started": true}` and the frontend polls a status endpoint. This keeps the UI responsive and avoids proxy timeouts.

### 4.2 Endpoint table

| Method | Path | Purpose | Long-running? |
|---|---|---|---|
| `POST` | `/api/cv/upload` | Upload CV file (multipart), trigger parse | yes (parse) |
| `GET` | `/api/cv` | Get parsed CV data | |
| `PUT` | `/api/cv` | Save manual corrections to parsed CV | |
| `GET` | `/api/profiles` | List role profiles | |
| `POST` | `/api/profiles` | Create a role profile | |
| `PUT` | `/api/profiles/{id}` | Edit a role profile | |
| `DELETE` | `/api/profiles/{id}` | Delete a role profile | |
| `GET` | `/api/companies` | List tracked companies | |
| `POST` | `/api/companies` | Add a company (name + careers URL) | |
| `PUT` | `/api/companies/{id}` | Edit a company (rename / fix URL, re-detect ATS) | |
| `DELETE` | `/api/companies/{id}` | Remove a company (jobs orphaned, kept) | |
| `POST` | `/api/discovery/run` | Trigger discovery + matching for all companies | **yes** |
| `GET` | `/api/discovery/status` | Poll progress of the running discovery run | |
| `GET` | `/api/jobs` | List jobs (`?status=`, `?sort=`, `?applied=`) | |
| `PATCH` | `/api/jobs/{id}` | Inline-edit any cell of a job | |
| `POST` | `/api/jobs/{id}/cover-letter` | Generate/regenerate cover letter | yes |
| `POST` | `/api/jobs/{id}/apply` | Start the apply pipeline for one job | **yes** |
| `GET` | `/api/jobs/{id}/apply-status` | Poll status of an in-progress apply run | |
| `GET` | `/api/health` | Health check (`{"ok": true, "db": "ok"}`) | |

### 4.3 Detailed specs for the important endpoints

#### `POST /api/cv/upload`
- Request: `multipart/form-data`, field `file` (`.pdf` or `.docx`).
- Behavior: saves file to `uploads/` (timestamped name to avoid clobbering), runs `cv_parser.extract_text()` then `cv_parser.parse_with_claude()`, upserts `cv_data`.
- Response `200`:
  ```json
  {
    "cv": { "full_name": "...", "email": "...", "phone": "...",
            "skills": ["Python", "SQL"], "experience": [...], "education": [...],
            "raw_file_path": "uploads/cv_original_2026-08-28.pdf" }
  }
  ```
- Errors: `400` if not PDF/DOCX, `400` if text extraction yields < 100 chars (likely scanned — tell user), `500` if Claude parse fails (retry once, then surface).

#### `PATCH /api/jobs/{id}` — the workhorse for the "spreadsheet" feel
- Request: any subset of editable fields: `status`, `applied`, `company`, `role`, `pay`, `notes`, `cover_letter`, `match_percent`, `profile_used`, `extra_1..3`.
- Behavior: whitelist the incoming keys (never trust arbitrary column names), build a parameterized `UPDATE`, refresh `date_applied` when `status` → `applied`, and sync `applied` per rule 3.5.
- Response `200`: the full updated job row.
- Errors: `404` unknown id; `400` if `status` isn't one of the 7 enum values.

#### `POST /api/discovery/run`
- Request: `{}` (optional `{"company_id": 3}` to target one company).
- Behavior: spawns background task → `discovery.run_discovery()` for each company: fetch feed, dedupe by url, insert new rows (`status='found'`), then run `matching.match_new_jobs()` on unscored rows. Returns immediately.
- Response `202`:
  ```json
  { "started": true, "run_id": "d5f2..." }
  ```
- Progress is read via `GET /api/discovery/status`:
  ```json
  { "run_id": "d5f2...", "state": "running", "companies_done": 2, "companies_total": 5,
    "new_jobs": 14, "matched": 11, "errors": [ {"company": "Acme", "reason": "timeout"} ] }
  ```

#### `POST /api/jobs/{id}/apply`
- Preconditions: job exists, `status` is `shortlisted` or better (`ready_for_review`, `applied` blocks re-apply), CV parsed, resume file exists.
- Request: `{}` or `{"mode": "auto" | "preview"}`. `preview` = fill but don't submit (used to test selectors safely — Phase 8 uses it during development).
- Behavior: spawns background task → `apply_pipeline.apply_to_job(job_id, mode)`.
- Response `202` `{ "started": true }`; poll `GET /api/jobs/{id}/apply-status`:
  ```json
  { "state": "filling" | "submitting" | "done" | "handed_off" | "error",
    "message": "...", "status_after": "applied" | "ready_for_review" }
  ```

### 4.4 Frontend route map (what the static UI calls when)

| UI action | API call |
|---|---|
| Page load | `GET /api/jobs?sort=match_percent:desc` + `GET /api/cv` (to know if CV uploaded) |
| Edit any cell | `PATCH /api/jobs/{id}` (debounced) |
| Upload CV | `POST /api/cv/upload` then `GET /api/cv` → open edit modal |
| Add / edit / delete profile | `POST`/`PUT`/`DELETE /api/profiles...` |
| Add / edit / delete company | `POST`/`PUT`/`DELETE /api/companies...` |
| Refresh Jobs | `POST /api/discovery/run` then poll `/api/discovery/status`, then re-`GET /api/jobs` |
| Generate cover letter | `POST /api/jobs/{id}/cover-letter` → open textarea modal |
| Apply | `POST /api/jobs/{id}/apply` then poll `apply-status` |
| Save cover letter / notes edits | `PATCH /api/jobs/{id}` |

---

## 5. Feature-by-Feature Build Plan

> **How to read this section.** Each phase is one feature, in the order that keeps a *working tool* alive from day one. For every phase: **Goal** (what it is), **Acceptance Criteria** (how you'll know it's done — always testable), **Steps** (the actual build order, with real file/function names), and **Gotchas** (things that will bite you).
>
> **Build order logic:** shell → parse → profile → companies → discovery → match → letters → apply. You have a usable tracker *long* before the riskiest feature (apply automation) exists.

---

### Phase 0 — Project Setup & Bare-Bones Server

**Goal:** a clean environment and an empty FastAPI app that boots and renders a blank page.

**Acceptance criteria**
- [ ] `python -m venv venv` + `pip install -r requirements.txt` works on your machine.
- [ ] `uvicorn main:app --reload` serves `http://127.0.0.1:8000` → loads `static/index.html` (blank shell).
- [ ] `GET /api/health` returns `{"ok": true, "db": "ok"}`.
- [ ] `hunter.db` exists with all 4 tables created; running init again is a no-op.

**Steps**
1. Create venv, `.gitignore` (`.env`, `venv/`, `hunter.db`, `uploads/`, `__pycache__/`, `.opencode/` state if any).
2. `requirements.txt`:
   ```
   fastapi
   uvicorn[standard]
   python-dotenv
   anthropic          # Claude API (structured parsing, matching, cover letters)
   pdfplumber         # PDF text extraction
   python-docx        # DOCX text extraction
   beautifulsoup4     # strip HTML from ATS descriptions
   requests           # Greenhouse/Lever feed fetching
   playwright         # apply pipeline browser automation
   pytest             # tests
   ```
3. `.env` → `ANTHROPIC_API_KEY=...` (load via `config.py` + `python-dotenv`; **never** commit).
4. `config.py` — start it now, it's the project's brain:
   ```python
   BASE_DIR = Path(__file__).parent
   DB_PATH = BASE_DIR / "hunter.db"
   UPLOADS_DIR = BASE_DIR / "uploads"
   MATCH_THRESHOLD = 60                 # jobs ≥ this get a Claude explanation
   DISCOVERY_DELAY_SECONDS = 1.0        # polite pause between company fetches
   MODEL_PARSER = "claude-haiku-4-5-20251001"          # cheap: CV structurifying
   MODEL_REASONING = "claude-haiku-4-5-20251001"       # cheap: one-line match reason
   MODEL_COVER_LETTER = "claude-sonnet-5"              # quality: letters
   ```
   (Models are a constant, so you can swap tiers without code changes.)
5. `db/connection.py`: `get_connection()` with `row_factory = sqlite3.Row`, `PRAGMA foreign_keys = ON`, `PRAGMA journal_mode = WAL` (better concurrent read/write).
6. `db/schema.sql` = Section 3.1 verbatim.
7. `db/init_db.py`: `CREATE TABLE IF NOT EXISTS ...` idempotent run. Call it from `main.py` at startup (`@app.on_event("startup")` or lifespan).
8. `main.py`: FastAPI app, mount `static/`, route `/` → `index.html`, add `/api/health`.
9. Run it, confirm. **Then commit this phase before moving on** — every phase should end with a working checkpoint.

**Gotchas**
- On Windows, use `python -m venv .venv` and activate with `.venv\Scripts\activate` (bash: `source .venv/Scripts/activate`).
- `PRAGMA foreign_keys` is per-connection — set it in `connection.py`, not once.
- WAL mode creates `hunter.db-wal` / `hunter.db-shm` files — add `*.db-wal`, `*.db-shm` to `.gitignore`.

---

### Phase 1 — Dashboard Shell (Editable Tracker, No Data Yet)

**Goal:** the spreadsheet feel exists with zero backend complexity — an empty table whose every cell you can click, edit, and persist.

**Acceptance criteria**
- [ ] `GET /api/jobs` returns `[]`.
- [ ] Dashboard renders columns: Company, Role, Match %, Pay, Applied, Status, Date Found, Notes, + the three `extra_*` columns.
- [ ] Text cells are inline-editable (click → type → Enter/blur commits).
- [ ] Status is a dropdown of the 7 enum values; Applied is a yes/no toggle.
- [ ] A manually inserted row (via `sqlite3` CLI) survives edit → refresh.
- [ ] All 7 statuses render correctly (including `ready_for_review`).

**Steps**
1. `db/queries.py`: `list_jobs(status=None, applied=None, sort="match_percent:desc")`, `get_job(id)`, `update_job(id, **fields)` (whitelist + parameterized). Return dicts.
2. `main.py` routes: `GET /api/jobs`, `PATCH /api/jobs/{id}` per Section 4.3.
3. `static/index.html`: top bar (brand, buttons: Upload CV, Profiles, Companies, **Refresh Jobs**, and a status line) + `<table>` scaffold.
4. `static/dashboard.js`:
   - `renderJobs(jobs)` — build rows from the API payload.
   - Inline edit: for text columns swap the cell for an `<input>`/`<textarea>` on click; commit on blur/Enter → `PATCH` → update row locally.
   - Status `<select>` and Applied toggle → `PATCH` on change.
   - Debounce the PATCH (e.g. 400 ms) so typing doesn't fire per keystroke.
5. `static/styles.css` — keep it minimal but make editable cells show a hover affordance (border/background).
6. Manual test: `sqlite3 hunter.db "INSERT INTO jobs (company, role, status) VALUES ('TestCo','Engineer','found');"` → refresh page → edit → refresh → change persisted.

**Gotchas**
- Debounce or you'll hit the API dozens of times per cell edit.
- Commit on blur **and** Enter, but cancel on Escape.
- `update_job` must whitelist field names — never interpolate `**fields` keys into SQL.

---

### Phase 2 — CV Upload & Parsing

**Goal:** upload a real CV, get structured data back (name/email/phone/skills/experience/education), fix it by hand, and have the result available to every later phase.

**Acceptance criteria**
- [ ] Upload a PDF or DOCX CV → parsed fields appear in a review form within a few seconds.
- [ ] Skills/experience/education render as editable lists (add/remove/rename items).
- [ ] Saving edits persists via `PUT /api/cv` and survives refresh.
- [ ] Your real CV parses with no section silently missing (verify visually).

**Steps**
1. `db/queries.py`: `get_cv()`, `upsert_cv(data)`.
2. `main.py`: `POST /api/cv/upload` (save file → run parser in background → return `202` or parse inline for simplicity since it's fast for text PDFs), `GET /api/cv`, `PUT /api/cv`.
3. `modules/cv_parser.py`:
   - `extract_text(path)` → `.pdf` via `pdfplumber` (iterate `page.extract_text()`), `.docx` via `python-docx` (join paragraph texts). Return the raw string.
   - Guard: if extracted text < ~100 chars, raise a "looks like a scanned/image PDF" error (no OCR in v1).
4. `parse_with_claude(text)` — the important prompt:
   - System: *"You are a CV parser. Return **only** a JSON object with this exact shape — no markdown, no commentary."* Then embed the shape:
     ```json
     { "full_name": string, "email": string, "phone": string,
       "linkedin_url": string, "skills": [string],
       "experience": [ {"title": string, "company": string, "dates": string, "bullets": [string]} ],
       "education": [ {"degree": string, "school": string, "year": string} ] }
     ```
   - Set `temperature: 0`, `max_tokens` generous (CVs are long). Use `MODEL_PARSER` (Haiku — cheap and fine here).
   - Defensive: wrap `json.loads` in a retry; strip code fences (` ```json ... ``` `) before parsing.
5. `static/`: "Upload CV" opens a modal → file picker + upload button → on success render the parsed CV as an editable form (skills/experience/education as lists with add/remove). "Save" → `PUT /api/cv`.
6. Test with your real CV. If a section is missed, improve the prompt (it's the lever) rather than the code.

**Gotchas**
- Claude sometimes wraps JSON in markdown fences — always strip them before `json.loads`.
- Scanned CVs are a hard stop in v1 — surface a clear message instead of a cryptic parse error.
- Keep `raw_file_path` — the apply pipeline re-uploads this exact file.

---

### Phase 3 — Role Profiles

**Goal:** manage your target roles so matching has something to match *against*.

**Acceptance criteria**
- [ ] Profiles list, create, edit, delete all work from the UI.
- [ ] You have at least 2 real profiles saved (e.g. "Backend Engineer", "Data Analyst").

**Steps**
1. `db/queries.py`: `list_profiles()`, `create_profile(name, keywords, summary)`, `update_profile(id, ...)`, `delete_profile(id)`.
2. `main.py`: the 4 profile routes (Section 4.2).
3. `static/`: a "Profiles" modal/screen — list + add form (name, comma-separated keywords, summary) + edit/delete per row.
4. Create your real profiles now (Phase 6 needs them). Keywords are the fuel: for "Backend Engineer" something like `python, sql, fastapi, rest, docker, postgres, aws`.

**Gotchas**
- Keyword quality directly determines matching quality — spend 5 minutes on each profile now.
- Deleting a profile should NULL out `profile_id` on jobs that referenced it (keep the rows; don't cascade-delete job history).

---

### Phase 4 — Company List & ATS Detection

**Goal:** track the companies you care about and instantly know which ones Hunter can read.

**Acceptance criteria**
- [ ] Add a company with a Greenhouse URL → `ats_type` shows `greenhouse`.
- [ ] Add a company with a Lever URL → `ats_type` shows `lever`.
- [ ] Add a random URL → `ats_type` shows `unsupported` and the UI hints what to paste instead.
- [ ] Edit a company (fix a URL) re-detects and updates `ats_type`.
- [ ] Delete a company leaves its historical jobs in the tracker (orphaned, still visible).

**Steps**
1. `db/queries.py`: `list_companies()`, `create_company(name, url)`, `update_company(id, ...)`, `delete_company(id)` (this one orphans jobs: `UPDATE jobs SET company_id = NULL WHERE company_id = ?` **before** the delete).
2. `modules/discovery.py` — start with just:
   - `detect_ats_type(url) -> str` (Section 3.4 regexes) + `extract_board_token(url)` and `extract_lever_slug(url)`.
3. `main.py`: company routes; on create/update, run `detect_ats_type` and store it.
4. `static/`: "Companies" modal — add form (name + careers URL), list showing `ats_type` (badge/color), edit + delete buttons.
5. Add 3–5 real companies you're targeting. Verify the detection column is correct.

**Gotchas**
- Greenhouse EU boards use `boards.eu.greenhouse.io` — include that pattern.
- Some companies host careers at `careers.<domain>` and embed a Greenhouse iframe; v1 says `unsupported` — tell the user to paste the `boards.greenhouse.io/...` URL directly. (Stretch: auto-find it — Phase 5, step 5.)

---

### Phase 5 — Discovery Engine

**Goal:** press "Refresh Jobs" and get new rows in the tracker, deduplicated, from every Greenhouse/Lever company on your list.

**Acceptance criteria**
- [ ] "Refresh Jobs" against a real Greenhouse company inserts its open roles as `status='found'` rows.
- [ ] Same against a real Lever company.
- [ ] Pressing refresh again adds **zero** duplicate rows (dedupe by url works).
- [ ] A company whose feed errors (bad URL / offline) is skipped with a visible error, and the rest still run.
- [ ] `last_checked` updates on the company row after a run.
- [ ] Unsupported companies are skipped with a clear flag.

**Steps**
1. `modules/discovery.py`:
   - `fetch_greenhouse(careers_url)`:
     - Extract board token from URL.
     - `GET https://boards-api.greenhouse.io/v1/boards/{token}/jobs?content=true&per_page=100` — paginate on `meta.total` / `meta.page`.
     - Map each job: `role = title`, `url = absolute_url`, `description = strip HTML(content)` (via BeautifulSoup `get_text()`), `pay = "Not listed"` (Greenhouse content includes salary only inside the HTML — optional: regex for `$X–Y` later).
   - `fetch_lever(careers_url)`:
     - Extract company slug.
     - `GET https://api.lever.co/v0/postings/{slug}?mode=json` → array.
     - Map: `role = text`, `url = hostedUrl` (or `applyUrl`), `description = descriptionPlain` (already plain), `pay = salaryRange string if present else "Not listed"`.
   - `run_discovery()`:
     - For each company: branch on `ats_type` → call fetcher → `upsert_jobs()` (dedupe by url, insert only new) → update `last_checked`. Sleep `DISCOVERY_DELAY_SECONDS` between companies. Catch per-company exceptions into an `errors` list; never abort the whole run.
   - `upsert_jobs(company, jobs)` lives in `db/queries.py`: `SELECT url FROM jobs WHERE url = ?` to skip, else insert.
2. `main.py`: `POST /api/discovery/run` (background task + run_id), `GET /api/discovery/status` (Section 4.3). Track run state in a module-level dict (single-user local tool — a dict is fine, no Redis).
3. `static/`: wire "Refresh Jobs" → spinner on the button → poll status → on done, re-fetch jobs and show a banner **"N new jobs found"**.
4. Real test: run against your real companies. Check rows appear, re-run → no dupes.

**Stretch steps (do if the base works and you're bored)**
5. `auto_find_ats(url)` — when a pasted URL is a bare homepage, `requests.get` it and regex-search the HTML for `boards.greenhouse.io/...` or `jobs.lever.co/...`; if found, upgrade `ats_type` and store the resolved board URL. (Phase 4 hint message becomes unnecessary for common cases.)

**Gotchas**
- Greenhouse returns **no `content` field unless `?content=true`** — include it or descriptions come back empty.
- HTML in `content` needs stripping before it goes into `description` (matching reads plain text).
- Don't hammer feeds: 1 s pause between companies is polite and sufficient for a personal tool.
- Re-runs must be **idempotent**: dedupe by `url`, never by role name (two companies can share a role title; the same job can be reposted).

---

### Phase 6 — Matching Engine

**Goal:** every discovered job shows a match % against your best profile, with a one-line reason for the good ones.

**Acceptance criteria**
- [ ] After a refresh, new jobs have `match_percent` and `profile_used` populated (best profile wins).
- [ ] Jobs ≥ `MATCH_THRESHOLD` (60) have a sensible `match_reasoning` line.
- [ ] Default sort is match % descending.
- [ ] Re-running refresh does **not** re-score already-scored jobs (no wasted Claude calls).
- [ ] Hover/expand on a row shows the reasoning.

**Steps**
1. `modules/matching.py`:
   - `keyword_score(description, profile_keywords) -> int`:
     - Tokenize description (lowercase, strip punctuation); split `profile_keywords` on commas.
     - Score = weighted hits: exact title-term match counts more than a single keyword; normalize to 0–100 (e.g. `hits / distinct_terms * 100`, cap at 100).
     - Keep it deliberately simple (no TF-IDF library in v1) — tuning is easier than cleverness.
   - `explain_match(job, profile) -> str`:
     - Claude call, one sentence: *"In ≤20 words, why does this job fit a {profile}? Cite specific skills from the description."* Model: `MODEL_REASONING` (Haiku). `temperature: 0`.
   - `match_new_jobs()`:
     - `SELECT * FROM jobs WHERE match_percent IS NULL` → for each, score against every profile, keep best; if best ≥ `MATCH_THRESHOLD`, call `explain_match` (cost control) and store `match_reasoning`; `UPDATE jobs SET match_percent, profile_id, profile_used, match_reasoning`.
2. `discovery.run_discovery()` calls `match_new_jobs()` at the end of each run (or the API layer does it after discovery completes — pick one; the skill file says the API layer triggers it).
3. `db/queries.py`: `list_jobs` default `sort="match_percent:desc"`, and NULLs sort last (`ORDER BY match_percent DESC` handles this since SQLite sorts NULL last for DESC... **verify** and if not, use `ORDER BY match_percent IS NULL, match_percent DESC`).
4. `static/dashboard.js`: hover tooltip or click-to-expand showing `match_reasoning`; color-code match % (green ≥ 70, amber ≥ 50, grey below).
5. Banner on refresh completion: **"N new matches"** — count rows whose `match_percent` changed in this run.

**Gotchas**
- The Claude explanation is **only for jobs ≥ threshold** — that's the single biggest cost lever in the project.
- Strip HTML before scoring (already done in Phase 5) or keywords get matched against tags.
- Keep keyword scoring deterministic and unit-testable (Phase 8 test file) — you'll tweak it a lot.

---

### Phase 7 — Cover Letter Generation

**Goal:** a tailored, editable cover letter per job, generated in one click.

**Acceptance criteria**
- [ ] "Generate Cover Letter" on a job row produces a readable, specific letter (mentions the company, the role, and 2–3 skills from your CV that match the description).
- [ ] The letter opens in an editable textarea; edits persist via the existing PATCH.
- [ ] Re-generating overwrites (with a confirm, since you may have edited).

**Steps**
1. `modules/cover_letter.py`: `generate_cover_letter(cv_data, job, profile) -> str`:
   - Prompt to Claude: *"Write a 3–4 paragraph cover letter for {job.role} at {job.company}. Use the candidate's CV ({cv_data}) and the profile summary ({profile.cv_summary}). Reference 2–3 specific skills from the CV that the job description ({job.description[:2000]}) calls for. No placeholders, no 'Dear Hiring Manager' filler beyond one line, tone professional but warm."*
   - Model: `MODEL_COVER_LETTER` (Sonnet 5 — this one should be good). `temperature: 0.7` (some variety is fine).
   - Truncate `job.description` to ~2000 chars before sending (token cost + focus).
2. `main.py`: `POST /api/jobs/{id}/cover-letter` → generate → store into `cover_letter` → return the text.
3. `static/`: row action "Cover letter" → modal with textarea + "Save" (PATCH `cover_letter`). Regenerate button with `confirm()`.
4. Test: generate for your top match, read it, edit two words, save, refresh → persists.

**Gotchas**
- Truncate the description — full ATS descriptions are long and don't improve the letter's signal-per-token.
- The letter is stored **on the job row** (`jobs.cover_letter`) — one letter per job, not per (job, profile). If you have multiple profiles, the letter reflects the profile that was matched (`profile_used`).

---

### Phase 8 — Apply Pipeline: Simple Forms (Auto-Submit)

**Goal:** the risky feature, de-risked. On your command, Hunter fills and submits an application — but only for forms it classifies as simple.

**Acceptance criteria**
- [ ] `classify_form(url)` returns `simple` for a known-simple Greenhouse/Lever posting and `complex` for anything ambiguous.
- [ ] In `preview` mode, the browser fills the form correctly and **does not** click submit; screenshots/proof captured.
- [ ] In `auto` mode on a real simple form, the form submits and the row becomes `status='applied'`, `applied='yes'`, `date_applied` set.
- [ ] You verify via the confirmation email that the application actually landed.
- [ ] CV must be parsed and resume file must exist before Apply is clickable — the API rejects otherwise.

**Steps**
1. `config.py` — selector maps live here, not in code (they change when ATS pages change):
   - `GREENHOUSE_APPLY_URL = "https://boards.greenhouse.io/embed/job_app?for={board}&token={job_id}"` (embed form is simpler than the careers page flow).
   - `GREENHOUSE_SELECTORS = {"name": 'input[name="job_application[name]"]', "email": 'input[name="job_application[email]"]', "phone": 'input[name="job_application[phone]"]', "resume": 'input[name="job_application[resume]"]', "cover_letter": 'textarea[name="job_application[cover_letter]"]'}`.
   - `LEVER_SELECTORS = {"name": 'input[name="name"]', "email": 'input[name="email"]', "phone": 'input[name="phone"]', "linkedin": 'input[name="urls[LinkedIn]"]', "cover_letter": 'textarea[name="comments"]', "resume": 'input[type="file"][name="resume"]'}`.
2. `modules/apply_pipeline.py`:
   - `classify_form(job) -> "simple" | "complex"` — v1 rule: **allowlist, not heuristics.** Check the apply URL against `config.SIMPLE_SIMPLE_PATTERNS` (e.g. contains `boards.greenhouse.io/embed` or is a Lever hosted URL). Everything else → `complex`. (You extend the allowlist after real testing, one pattern at a time.)
   - `apply_to_job(job_id, mode="auto" | "preview")`:
     1. Load job + `cv_data` + resume file path. Abort with a clear error if any missing.
     2. `sync_playwright.launch_chromium(headless=(mode=="auto"))` — non-headless in preview so you *see* it fill.
     3. Goto the apply URL; wait for the form.
     4. Fill base fields from `cv_data`; `set_input_files` the resume path; fill `cover_letter` if the field exists (job.cover_letter or a generated fallback).
     5. If any required field's selector is missing on the page → classify **complex on the fly** and hand off (never guess-submit).
     6. In `preview`: stop here, screenshot, wait 15 s, close.
     7. In `auto`: click the final submit button (selector `button[type="submit"]`-ish, but Greenhouse's real button has a custom selector — see gotchas), wait for confirmation (URL change to a success page, or a `.application--success` element), then `UPDATE jobs SET status='applied', applied='yes', date_applied=now`.
3. `main.py`: `POST /api/jobs/{id}/apply` (validate preconditions, background task) + `GET /api/jobs/{id}/apply-status` (Section 4.3).
4. `static/`: "Apply" button per row, enabled only when `status` ∈ {shortlisted, ready_for_review, interview}; shows a per-row progress line while running.
5. **Development workflow (important):** use `mode="preview"` against a real simple posting to verify selectors, *then* flip to auto. Never test auto-submit against a job you don't actually want.

**Gotchas**
- **Greenhouse's real submit button is a styled `<button>` that can be invisible/disabled until required questions are answered.** In v1, only treat forms as simple if there are no mandatory custom questions. Check for `textarea[name*="answer"]` or required `select`s — if any required custom field exists, hand off as complex.
- Uploads: use `locator.set_input_files(path)`, never `fill`, on file inputs.
- Selectors are ATS-specific and will drift when ATS pages change — that's exactly what the **Playwright MCP** server is for during development (Section 9): iterate on selectors live.
- Never auto-submit when any required field is unfilled or unverifiable — the failure mode you fear (a mangled application going out) must be impossible. When in doubt, hand off.
- Verify with the **confirmation email**, not just the browser. Some submissions silently fail server-side.

---

### Phase 9 — Apply Pipeline: Complex Forms (Fill, Then Hand Off)

**Goal:** the same automation, but it stops at the review screen so you make the final click on forms Hunter can't safely auto-submit.

**Acceptance criteria**
- [ ] For a login-gated or multi-step form, Playwright opens **non-headless**, fills what it can, and pauses at the review/submit screen.
- [ ] The row status becomes `ready_for_review`, not `applied`.
- [ ] After you submit manually and mark it in the UI, the tracker reflects `applied`.
- [ ] The browser is never closed mid-review, and the hand-off point is predictable (not too early, not too late).

**Steps**
1. Extend `apply_to_job`: when `classify_form` → `complex` (or the on-the-fly reclassification fires in Phase 8 step 2.5):
   - Launch **non-headless** browser (always, both modes).
   - Goto apply URL.
   - If a login wall appears: `page.pause()`-style wait / just wait — **let the user log in manually**, then continue filling after a detection of the form appearing (or a 60 s wait with a console message: "log in, then press Enter here").
   - Fill base fields; upload resume; fill cover letter; stop **before** clicking submit.
   - Leave the window open. Set `status='ready_for_review'`, `applied='no'`.
2. UI: the Apply button for these rows now reads "Resume form" — after you submit manually, you click a "Mark as applied" action (or the pipeline can prompt: "Did you submit? [Yes, mark applied] [Not yet]").
3. Update `db/queries.py` status sync (rule 3.5) to handle `ready_for_review`.

**Gotchas**
- Login-gated flows are the messiest: timeouts, 2FA, SSO redirects. Do **not** try to automate the login. Automate *up to* the login and hand the keyboard to the user.
- Never submit a complex form automatically even if the last field looks filled — one custom validation we can't see = a broken application.
- Keep the window open; don't `browser.close()` on the hand-off path.

---

### Phase 10 — Polish, Edge Cases & Documentation

**Goal:** make it robust enough to be your daily driver, and written down so you (or a future session) can come back to it.

**Acceptance criteria**
- [ ] A refresh run with one dead/unsupported company still processes the others and reports the failure.
- [ ] Input validation: blank URL, duplicate company name, bad file type, empty profile name — all rejected with a clear message.
- [ ] The UI shows loading states for discovery, cover-letter, and apply operations.
- [ ] `README.md` walks a stranger (or future-you) from clone to first successful apply.
- [ ] Logs exist: a `hunter.log` (file + console) that captures errors from Claude/network/browser.

**Steps**
1. **Graceful failure** in `run_discovery`: per-company `try/except` → collect `errors` → report in `/api/discovery/status` → never abort the batch.
2. **Validation:** FastAPI `Body(...)` + small helpers (`is_valid_url`, `non_blank`); duplicate-company check returns `409`.
3. **Loading states** in `dashboard.js` for every long call (disable buttons, per-row spinners, the refresh banner).
4. **Logging:** `logging` module, `basicConfig` to `hunter.log` at INFO; wrap Claude calls and Playwright steps in `logger.info/error`. Grep-able, deletable, never committed (gitignore `hunter.log`).
5. **README.md**: prerequisites, `pip install`, `playwright install chromium`, `.env` setup, `uvicorn main:app --reload`, then a tour of each screen and the simple-vs-complex apply rules.
6. Re-run the whole checklist from Phase 1 through 9 once, end to end, on real data.

**Gotchas**
- Don't let error handling balloon: the goal is *one* clear message per failure mode, not defensive everywhere.
- READMEs rot fast — write it the day the code works, not "later."

---

### Feature spec quick-reference (what each phase delivers to the user)

| Feature | User-visible result | Phase |
|---|---|---|
| Project boots | A blank page at localhost | 0 |
| Editable tracker | Excel-like job table, every cell editable & persistent | 1 |
| CV parsing | Upload once → structured, editable CV | 2 |
| Role profiles | "Backend Engineer" + "Data Analyst" profiles ready | 3 |
| Company list | Companies tracked with ATS badges | 4 |
| Discovery | One click → new jobs from your companies, deduped | 5 |
| Matching | Jobs ranked by fit + one-line reasons | 6 |
| Cover letters | One click → editable tailored letter | 7 |
| Simple auto-apply | "Apply" fills + submits safe forms | 8 |
| Complex hand-off | "Apply" fills, you click submit | 9 |
| Hardening | Failures explained, docs written | 10 |

---

## 6. Core Workflows (End-to-End Walkthroughs)

### 6.1 Onboarding (once, ~10 minutes)

```
1. Upload CV ──► cv_data parsed ──► fix a skill name by hand
2. Create profile "Backend Engineer" (keywords: python, sql, fastapi, docker, postgres, aws)
3. Create profile "Data Analyst" (keywords: sql, python, tableau, excel, statistics, power bi)
4. Add companies:
     • https://boards.greenhouse.io/stripe        → ats_type = greenhouse
     • https://jobs.lever.co/figma                → ats_type = lever
     • https://careers.somebank.com               → ats_type = unsupported  (edit URL later)
```

### 6.2 Morning refresh (~20 seconds)

```
Click "Refresh Jobs"
  → discovery.run_discovery()
      for each company: fetch feed → dedupe → insert status='found'
      (unsupported companies: skipped + listed in the run report)
  → matching.match_new_jobs()
      for each unscored job: keyword_score vs every profile → best wins
      if best ≥ 60: explain_match() → match_reasoning
  → banner: "14 new jobs · 9 matched · 1 company error (Acme: timeout)"
Dashboard re-sorts by match % desc. You shortlist the top 3.
```

### 6.3 Apply to one job (from shortlist)

```
Click "Apply" on job #1 (status = shortlisted)
  → apply_to_job(job_id, mode="auto")
      classify_form → simple  (Greenhouse embed URL, no custom questions)
      browser fills name/email/phone/resume/cover letter
      clicks submit → confirmation detected
  → row becomes status='applied', applied='yes', date_applied=today
You open the confirmation email to verify. Then click "Cover letter" for job #2,
  edit it, and click Apply for it too.
```

### 6.4 The failure paths (designed to be safe)

- **Feed error** (network / ATS change): that company is flagged in the run report; others proceed.
- **Selector missing** mid-fill: pipeline classifies the form complex *on the fly*, opens the browser non-headless, fills what it can, hands off. **Never** submits a partial/uncertain form.
- **Claude unavailable** (no key / out of credit): discovery still works (matching falls back to keyword score only, no `match_reasoning`); cover-letter and parsing show a clear error.
- **User not logged in** (login-gated form): browser opens, user logs in, filling continues.

---

## 7. Security, Privacy & Compliance

- **Local-only by design.** Bind uvicorn to `127.0.0.1` (default) and do not port-forward or deploy. `hunter.db` holds your CV, salary notes, and application history — treat it like a wallet.
- **API key.** `ANTHROPIC_API_KEY` lives in `.env` (gitignored). If you ever use GitHub, add `.env` to `.gitignore` **before** the first commit (Phase 0 does this).
- **What leaves your laptop.** Only: (a) requests to the Greenhouse/Lever public feeds, (b) Claude API calls carrying CV text / job descriptions / the cover-letter prompt, (c) the form submission you explicitly trigger. Nothing is stored remotely.
- **Respect feed terms.** Discovery uses public, documented JSON endpoints at a polite rate (1 request per second). Don't scale this up or script it against anti-bot-protected sites.
- **Application submissions are irreversible-ish.** Auto-submit only for allowlisted simple forms; every submit is user-initiated, per row, with a visible progress state. The preview mode (Phase 8) exists so you never fire blind.
- **Don't auto-fill fields you can't see.** The pipeline fills only what its selectors can locate; everything else stays empty for you.

---

## 8. Testing Strategy

| File | What it covers | Notes |
|---|---|---|
| `tests/conftest.py` | In-memory SQLite fixture (`:memory:`) with schema loaded per test; seeded companies/jobs helpers | Keeps tests fast and isolated; no real `hunter.db` |
| `tests/test_discovery.py` | `detect_ats_type` (all 3 outcomes + EU greenhouse), `extract_board_token` / `extract_lever_slug`, fetcher **mapping** (mock `requests.get` with canned Greenhouse/Lever JSON → assert mapped dicts), dedupe (`upsert_jobs` called twice → one row) | No live network in tests |
| `tests/test_matching.py` | `keyword_score` (overlap, caps at 100, empty description), `match_new_jobs` gating (only unscored rows, only ≥ threshold gets `explain_match` — mock Claude) | Deterministic scoring is the point |
| `tests/test_apply_pipeline.py` | `classify_form` for simple/complex patterns, selector-map completeness, precondition validation (missing CV → error), the complex-form hand-off branch (asserts `status=ready_for_review`) | Playwright browser **not** launched in tests — keep it unit-level; real browser flows are exercised via the live app + Playwright MCP |

**Manual test checklist (before each phase is "done"):** run the phase's acceptance criteria against real data at least once — a real company feed, a real CV, a real (preview-mode) form fill.

---

## 9. Tooling: MCP Servers & Skills

### 9.1 MCP servers (configured in `opencode.json`)

| Server | Package | Why Hunter needs it |
|---|---|---|
| **Playwright** | `@playwright/mcp` | Phase 8–9 development. Drive a real browser to inspect Greenhouse/Lever form DOM, iterate on selectors live, and test `preview` fills — instead of guessing at markup blind. |
| **SQLite** | `@anthropic/mcp-server-sqlite` | Inspect `hunter.db` mid-build: verify schema, check dedupe worked, debug matching scores without copy-pasting queries into chat. |
| **Fetch** | `mcp-server-fetch` (via `uvx`) | Check live Greenhouse/Lever API response shapes while writing `discovery.py` — their JSON drifts, and training data can be stale. |
| **Context7** | `@upstash/context7-mcp` | Current FastAPI / Playwright / pdfplumber docs on demand — library APIs change faster than model knowledge. |

> MCP server syntax is version-sensitive. Before changing `opencode.json`, verify the current schema at `https://opencode.ai/config.json`. The skill file at `.opencode/skills/hunter/SKILL.md` documents this too — keep them in sync.

### 9.2 Project skill (`.opencode/skills/hunter/SKILL.md`)

The skill is **auto-loaded by opencode in this repo** and exists so every session on this project re-derives nothing. It documents:

- **Schema conventions** (Section 3) — tables, JSON-as-TEXT, denormalization, the 7-value status enum, `applied` derived column, url-dedupe.
- **Form classification rule** (Phase 8) — simple = allowlist; auto-submit only for allowlisted simple forms; everything else → complex hand-off; selectors live in `config.py`.
- **File/folder layout** (Section 2) — where every module lives and what it owns / must not do.
- **MCP server inventory** (Section 9.1).

**Rule:** if this architecture doc changes the schema, status enum, or classification rule, update `SKILL.md` in the same commit. The doc and skill are one logical unit.

---

## 10. Future Scope (explicitly deferred past v1)

| Feature | What it adds | Why deferred | Would sit in |
|---|---|---|---|
| Open discovery (aggregators) | Finds jobs/companies beyond your named list | Heavy anti-scraping + murky ToS; nail the company-anchored loop first | `modules/discovery.py` |
| Bulk apply | "Apply to all shortlisted" | Per-row builds trust; bulk comes after real-world confidence | `main.py` + `apply_pipeline.py` |
| Cron scheduling | Daily auto-discovery | Laptops sleep; manual button already works. Pair with a reminder instead | `main.py` |
| OCR for scanned CVs | Parse image PDFs via OCR | Extra dep (`pytesseract`); most CVs are text PDFs | `cv_parser.py` |
| Salary estimation | Claude estimates a range when unlisted, clearly labeled | Avoid fabricated numbers being mistaken for real listings | `matching.py` / `cover_letter.py` |
| Follow-up reminders | "Nudged company X 3 weeks ago" | Only meaningful once applied-tracked volume grows | new `jobs.notes` logic + dashboard |
| Notifications | Desktop/email alert on new matches | Only useful once discovery is scheduled | — |
| More ATS support | Workday, iCIMS, SmartRecruiters | Expand as real `unsupported` companies accumulate | `discovery.py` + `apply_pipeline.py` |
| Hosted/cloud version | Deploy on your existing domain | Local tool first; hosting adds auth/security scope | — |
| Multi-CV variants | A "stylist" profile per target role | Profiles + tailored cover letters already cover most of the value | `cv_data` schema change |
| Interview prep notes | A per-job checklist of the company/team to prep | Natural extension of `notes`; build after real interviews | `jobs.notes` + dashboard |

---

## 11. Glossary

| Term | Meaning |
|---|---|
| **ATS** | Applicant Tracking System — the software companies use to run job postings and accept applications. Hunter v1 reads Greenhouse and Lever. |
| **Board token / company slug** | The identifier in a Greenhouse (`boards.greenhouse.io/<token>`) or Lever (`jobs.lever.co/<slug>`) careers URL; used to construct the public feed request. |
| **Simple form** | An application form Hunter can fully fill *and* safely submit: single page, no login, no required free-text essays, no CAPTCHA, no mandatory custom questions. |
| **Complex form** | Everything else. Hunter fills it and stops before submit (`ready_for_review`). |
| **match_percent** | 0–100 keyword-fit score of a job against its best-matching profile. NULL until the matching pass runs. |
| **match_reasoning** | One-sentence Claude explanation for jobs at/above `MATCH_THRESHOLD`. |
| **ready_for_review** | Status meaning "the complex form is filled and waiting for your final click." |
| **Denormalized** | Copying a value (e.g. company name) into a row where it's queried, so rendering avoids JOINs and hand-editing a display cell doesn't ripple. |
| **Run** | One execution of `run_discovery()` (fetch + dedupe + insert + match). Tracked by a `run_id` so the UI can poll progress. |
