"""Matching engine — Phase 6.

keyword_score(description, profile_keywords) -> int
explain_match(job, profile) -> str   (Claude one-liner, threshold-gated)
match_new_jobs() -> dict             (scores every unscored job once)
"""

import re

from config import DEEPSEEK_API_KEY, DEEPSEEK_BASE_URL, MATCH_THRESHOLD, MODEL_REASONING

# ---------------------------------------------------------------------------
# Keyword scoring
# ---------------------------------------------------------------------------

_PUNCT_RE = re.compile(r"[^a-z0-9]+")


def _tokenize(text: str) -> set[str]:
    """Lowercase, punctuation->space, split into token set."""
    if not text:
        return set()
    lowered = text.lower()
    normalized = _PUNCT_RE.sub(" ", lowered)
    return {tok for tok in normalized.split() if tok}


def _split_keywords(profile_keywords: str | None) -> list[str]:
    """Split comma-separated keywords string into distinct, normalized terms.

    Empty entries are dropped. Deduped case-insensitively, preserving first
    occurrence order.
    """
    if not profile_keywords or not isinstance(profile_keywords, str):
        return []
    raw = [k.strip() for k in profile_keywords.split(",")]
    # filter empty, dedupe lowercased
    seen: set[str] = set()
    distinct: list[str] = []
    for term in raw:
        if not term:
            continue
        low = term.lower()
        if low not in seen:
            seen.add(low)
            distinct.append(term.strip())
    return distinct


def keyword_score(description: str | None, profile_keywords: str | None) -> int:
    """Score a job description against a profile's keyword list.

    Returns 0-100 int. Formula: hits / distinct_terms * 100 (capped).

    - Tokenize description (lowercase, punctuation stripped).
    - Split profile_keywords on commas.
    - Each distinct keyword term that appears counts as one hit.
      * Single-word term: token-set membership.
      * Multi-word term (e.g. "machine learning"): phrase substring after
        normalising punctuation to spaces, lowercased.
    - Empty description or empty keywords -> 0.
    """
    terms = _split_keywords(profile_keywords)
    if not terms:
        return 0
    if not description or not str(description).strip():
        return 0

    desc_lower = str(description).lower()
    # Normalized description with punctuation -> space, collapsed
    desc_norm = _PUNCT_RE.sub(" ", desc_lower)
    desc_norm = re.sub(r"\s+", " ", desc_norm).strip()
    tokens = set(desc_norm.split()) if desc_norm else set()

    hits = 0
    for term in terms:
        term_norm = _PUNCT_RE.sub(" ", term.lower()).strip()
        term_norm = re.sub(r"\s+", " ", term_norm)
        if not term_norm:
            continue
        if " " in term_norm:
            # phrase match: substring in normalized description
            if term_norm in desc_norm:
                hits += 1
        else:
            if term_norm in tokens:
                hits += 1

    score = int(round(hits / len(terms) * 100)) if terms else 0
    if score > 100:
        score = 100
    if score < 0:
        score = 0
    return score


# ---------------------------------------------------------------------------
# Claude one-line explanation (threshold-gated)
# ---------------------------------------------------------------------------

def explain_match(job: dict, profile: dict) -> str:
    """Return a one-sentence explanation of why a job fits a profile.

    Uses MODEL_REASONING (Haiku), temperature 0, ≤20 words. Returns "" if
    Claude is unavailable (no API key) or the call fails — caller should
    treat empty string as "no reasoning available" and still store the score.

    `job` expects at least {role, company, description}; `profile` expects
    {name, target_keywords, cv_summary}.
    """
    if not DEEPSEEK_API_KEY:
        return ""

    try:
        import anthropic  # lazy import so tests without the key can still import matching
    except ImportError:
        return ""

    role = (job.get("role") or "").strip() or "this role"
    company = (job.get("company") or "").strip() or "this company"
    description = (job.get("description") or "")[:2000]
    profile_name = (profile.get("name") or "").strip() or "this profile"

    system = (
        "You are a job-matching assistant. Given a job description and a "
        "candidate profile, explain in ONE sentence (≤20 words) why the job "
        "fits. Cite specific skills from the description that overlap the "
        "profile's keywords. Return only the sentence, no prefix or quotes."
    )
    user = (
        f"Profile: {profile_name}\n"
        f"Profile keywords: {profile.get('target_keywords') or ''}\n"
        f"Job: {role} at {company}\n"
        f"Description:\n{description}"
    )

    try:
        client = anthropic.Anthropic(api_key=DEEPSEEK_API_KEY, base_url=DEEPSEEK_BASE_URL)
        response = client.messages.create(
            model=MODEL_REASONING,
            # DeepSeek Flash is a thinking model: thinking tokens come out of
            # max_tokens. 120 was enough for the sentence but not for thinking
            # + sentence, causing flaky empty replies (stop_reason=max_tokens).
            max_tokens=1000,
            system=system,
            messages=[{"role": "user", "content": user}],
            # anthropic SDK v1 removed temperature (TypeError if passed).
            # Forward via extra_body; DeepSeek still honors it.
            extra_body={"temperature": 0},
        )
        text = "".join(
            block.text for block in response.content if getattr(block, "type", None) == "text"
        ).strip()
        # Claude may wrap in quotes; strip them.
        if text and len(text) >= 2 and text[0] == '"' and text[-1] == '"':
            text = text[1:-1].strip()
        # Enforce ~20 words soft cap: truncate to 25 words max to avoid runaway.
        words = text.split()
        if len(words) > 25:
            text = " ".join(words[:25]).rstrip(".,") + "."
        return text
    except Exception:
        return ""


# ---------------------------------------------------------------------------
# Batch matcher
# ---------------------------------------------------------------------------

def match_new_jobs() -> dict:
    """Score every job where match_percent IS NULL against all profiles.

    - For each unscored job, score vs every profile, keep best.
    - If best >= MATCH_THRESHOLD, call explain_match for reasoning.
    - UPDATE jobs SET match_percent, profile_id, profile_used, match_reasoning.
    - Idempotent: already-scored rows are never re-scored.
    - If no profiles exist, unscored jobs get match_percent=0 (no profile).

    Returns {"scored": int, "matched": int} where `matched` counts jobs
    that met the threshold (got a reasoning attempt).
    """
    from db.connection import get_connection
    import db.queries as queries

    profiles = queries.list_profiles()

    conn = get_connection()
    try:
        rows = conn.execute("SELECT * FROM jobs WHERE match_percent IS NULL").fetchall()
        unscored = [dict(r) for r in rows]
    finally:
        conn.close()

    if not unscored:
        return {"scored": 0, "matched": 0}

    # No profiles -> score all 0 without Claude.
    if not profiles:
        conn = get_connection()
        try:
            for job in unscored:
                conn.execute(
                    "UPDATE jobs SET match_percent = 0, match_reasoning = NULL WHERE id = ?",
                    (job["id"],),
                )
            conn.commit()
        finally:
            conn.close()
        return {"scored": len(unscored), "matched": 0}

    scored = 0
    matched = 0

    for job in unscored:
        description = job.get("description") or ""
        best_score = -1
        best_profile = None

        for profile in profiles:
            score = keyword_score(description, profile.get("target_keywords"))
            if score > best_score:
                best_score = score
                best_profile = profile

        if best_profile is None:
            best_score = 0

        reasoning = None
        if best_score >= MATCH_THRESHOLD and best_profile is not None:
            reasoning = explain_match(job, best_profile)
            # explain_match returns "" when Claude unavailable — store NULL
            # rather than empty string so UI can distinguish "not attempted"
            # from "empty". But spec says match_reasoning is TEXT; empty -> NULL.
            if not reasoning:
                reasoning = None
            matched += 1

        # Persist
        conn = get_connection()
        try:
            conn.execute(
                """
                UPDATE jobs
                SET match_percent = ?,
                    profile_id = ?,
                    profile_used = ?,
                    match_reasoning = ?
                WHERE id = ?
                """,
                (
                    int(best_score),
                    best_profile["id"] if best_profile else None,
                    (best_profile["name"] if best_profile else None),
                    reasoning,
                    job["id"],
                ),
            )
            conn.commit()
        finally:
            conn.close()
        scored += 1

    return {"scored": scored, "matched": matched}
