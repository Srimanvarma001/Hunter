"""Cover letter generation — Phase 7.

generate_cover_letter(cv_data, job, profile) -> str  (Claude Sonnet 3-4 paragraphs)
"""

from config import DEEPSEEK_API_KEY, DEEPSEEK_BASE_URL, MODEL_COVER_LETTER


class CoverLetterError(Exception):
    """UI-safe error for cover-letter generation failures."""


def generate_cover_letter(cv_data: dict, job: dict, profile: dict | None = None) -> str:
    """Generate a tailored cover letter via Claude.

    Args:
        cv_data: structured CV dict from db/queries.get_cv() (must contain
                 full_name, skills, experience etc; skills/experience are
                 lists already decoded).
        job: job row dict with at least {company, role, description}.
        profile: optional profile dict {name, cv_summary, target_keywords}.

    Returns:
        Markdown/text cover letter string (3-4 paragraphs).

    Raises:
        CoverLetterError on missing key or API failure (message is UI-safe).
    """
    if not DEEPSEEK_API_KEY:
        raise CoverLetterError("DEEPSEEK_API_KEY is missing from .env — add it to generate cover letters.")

    if not cv_data:
        raise CoverLetterError("no CV found — upload and parse a CV first")
    if not job:
        raise CoverLetterError("job not found")

    try:
        import anthropic
    except ImportError as exc:
        raise CoverLetterError(f"anthropic package not installed: {exc}") from None

    role = (job.get("role") or "").strip() or "this role"
    company = (job.get("company") or "").strip() or "your company"
    description = (job.get("description") or "")[:2000]
    profile_name = (profile.get("name") if profile else "") or ""
    profile_summary = (profile.get("cv_summary") if profile else "") or ""

    # Build a compact CV summary for the prompt
    full_name = (cv_data.get("full_name") or "").strip()
    skills = cv_data.get("skills") or []
    if isinstance(skills, str):
        # Defensive: if caller passed raw TEXT JSON string, keep as-is
        import json as _json

        try:
            skills = _json.loads(skills)
        except Exception:
            skills = [skills]
    experience = cv_data.get("experience") or []
    education = cv_data.get("education") or []

    # Format CV snippet
    cv_lines = []
    if full_name:
        cv_lines.append(f"Candidate: {full_name}")
    if skills:
        cv_lines.append(f"Skills: {', '.join(str(s) for s in skills[:20])}")
    if experience:
        for exp in experience[:3]:
            if isinstance(exp, dict):
                title = exp.get("title") or ""
                comp = exp.get("company") or ""
                bullets = exp.get("bullets") or []
                bullet_text = "; ".join(str(b) for b in bullets[:3]) if bullets else ""
                cv_lines.append(f"Experience: {title} at {comp} — {bullet_text}".strip(" —"))
            else:
                cv_lines.append(str(exp))
    if education:
        for edu in education[:2]:
            if isinstance(edu, dict):
                cv_lines.append(f"Education: {edu.get('degree','')} at {edu.get('school','')} ({edu.get('year','')})")
            else:
                cv_lines.append(str(edu))
    cv_text = "\n".join(cv_lines) if cv_lines else str(cv_data)[:1500]

    profile_block = ""
    if profile_name or profile_summary:
        profile_block = f"\nProfile: {profile_name}\nProfile summary: {profile_summary}"

    system = (
        "You are a professional cover-letter writer. Write a concise, specific "
        "cover letter. Return only the letter body — no preamble, no placeholders, "
        "no bracketed instructions like [Your Name]."
    )
    user = (
        f"Write a 3-4 paragraph cover letter for {role} at {company}. "
        f"Use the candidate's CV and the profile summary to tailor it. "
        f"Reference 2-3 specific skills from the CV that the job description calls for. "
        f"Tone: professional but warm. No placeholders, no 'Dear Hiring Manager' filler beyond one line.\n\n"
        f"Candidate CV:\n{cv_text}"
        f"{profile_block}\n\n"
        f"Job description (truncated):\n{description}"
    )

    try:
        client = anthropic.Anthropic(api_key=DEEPSEEK_API_KEY, base_url=DEEPSEEK_BASE_URL)
        response = client.messages.create(
            model=MODEL_COVER_LETTER,
            # Thinking tokens come out of max_tokens; 1200 left no headroom
            # for thinking + letter and flaked with empty replies.
            max_tokens=4000,
            system=system,
            messages=[{"role": "user", "content": user}],
            # anthropic SDK v1 removed temperature (TypeError if passed).
            # Forward via extra_body; DeepSeek still honors it.
            extra_body={"temperature": 0.7},
        )
        text = "".join(
            block.text for block in response.content if getattr(block, "type", None) == "text"
        ).strip()
        if not text:
            raise CoverLetterError("DeepSeek returned an empty cover letter — try again")
        return text
    except CoverLetterError:
        raise
    except Exception as exc:
        raise CoverLetterError(f"cover letter generation failed: {exc}") from None
