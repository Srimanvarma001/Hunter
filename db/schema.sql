-- profiles: role profiles you're targeting
CREATE TABLE IF NOT EXISTS profiles (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,                  -- e.g. "Backend Engineer"
    target_keywords TEXT,                -- comma-separated skills/title terms, e.g. "python, fastapi, sql, backend"
    cv_summary TEXT,                     -- tailored summary used in cover letters for this profile
    created_at TEXT DEFAULT CURRENT_TIMESTAMP
);

-- cv_data: your structured CV (single row, editable)
CREATE TABLE IF NOT EXISTS cv_data (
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
CREATE TABLE IF NOT EXISTS companies (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    careers_url TEXT NOT NULL,           -- the URL you pasted (see 3.4 ATS detection)
    ats_type TEXT DEFAULT 'unsupported', -- 'greenhouse' | 'lever' | 'unsupported'
    last_checked TEXT,                   -- timestamp of last successful discovery run
    created_at TEXT DEFAULT CURRENT_TIMESTAMP
);

-- jobs: the main tracker table (what the dashboard displays)
CREATE TABLE IF NOT EXISTS jobs (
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

CREATE INDEX IF NOT EXISTS idx_jobs_status  ON jobs(status);
CREATE INDEX IF NOT EXISTS idx_jobs_company ON jobs(company_id);
CREATE INDEX IF NOT EXISTS idx_jobs_url     ON jobs(url);          -- dedupe is url-based; index it
