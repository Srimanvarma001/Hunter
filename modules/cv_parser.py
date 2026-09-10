"""CV text extraction + Claude structured parsing (Phase 2).

extract_text(path):      PDF/DOCX → plain-text string (no OCR in v1).
parse_with_claude(text): CV text → structured CV dict via Claude (Haiku).

The only network call is to Claude. The prompt is the quality lever — if a
section is missed, tune the prompt, not the code.
"""

import json
import re
from pathlib import Path

import anthropic
import pdfplumber
from docx import Document

from config import DEEPSEEK_API_KEY, DEEPSEEK_BASE_URL, MODEL_PARSER

# Below this many characters we assume the upload is a scanned/image PDF.
MIN_TEXT_CHARS = 100

SYSTEM_PROMPT = (
    "You are a CV parser. Extract structured data from the CV text I provide. "
    "Return ONLY a single JSON object with this EXACT shape — no markdown, no "
    "code fences, no commentary, no prose before or after the JSON:\n"
    '{ "full_name": string, "email": string, "phone": string, '
    '"linkedin_url": string, "skills": [string], '
    '"experience": [ {"title": string, "company": string, "dates": string, '
    '"bullets": [string]} ], '
    '"education": [ {"degree": string, "school": string, "year": string} ] }'
)


class CVParseError(Exception):
    """Raised when a CV can't be extracted or parsed; message is UI-safe."""


def extract_text(path):
    """Extract plain text from a PDF or DOCX.

    Raises CVParseError for unsupported extensions or files that yield too
    little text (assumed scanned — no OCR in v1).
    """
    suffix = Path(path).suffix.lower()
    if suffix == ".pdf":
        text = _extract_pdf(path)
    elif suffix == ".docx":
        text = _extract_docx(path)
    else:
        raise CVParseError("unsupported file type — upload a .pdf or .docx")

    text = "\n".join(line.strip() for line in text.splitlines() if line.strip())
    if len(text) < MIN_TEXT_CHARS:
        raise CVParseError(
            "this looks like a scanned or image-only PDF — Hunter can't OCR it in v1. "
            "Export the CV as a text PDF or DOCX and try again."
        )
    return text


def _extract_pdf(path):
    pages = []
    with pdfplumber.open(path) as pdf:
        for page in pdf.pages:
            text = page.extract_text()
            if text:
                pages.append(text)
    return "\n".join(pages)


def _extract_docx(path):
    doc = Document(path)
    return "\n".join(p.text for p in doc.paragraphs)


def parse_with_claude(text):
    """Send CV text to Claude and return the structured CV dict.

    Strips markdown code fences before json.loads and retries once on malformed
    JSON before surfacing an error.
    """
    if not DEEPSEEK_API_KEY:
        raise CVParseError(
            "DEEPSEEK_API_KEY is missing from .env — add it to parse CVs."
        )

    client = anthropic.Anthropic(api_key=DEEPSEEK_API_KEY, base_url=DEEPSEEK_BASE_URL)
    last_error = None
    for _attempt in range(2):
        try:
            response = client.messages.create(
                model=MODEL_PARSER,
                max_tokens=4096,
                system=SYSTEM_PROMPT,
                messages=[{"role": "user", "content": f"CV text:\n\n{text}"}],
                # anthropic SDK v1 removed temperature/top_p/top_k from the
                # signature (TypeError if passed). Forward via extra_body so
                # DeepSeek (which still honors temperature) stays deterministic.
                extra_body={"temperature": 0},
            )
            content = "".join(
                getattr(block, "text", "")
                for block in response.content
                if getattr(block, "type", None) == "text"
            )
            data = _parse_json(content)
            if not isinstance(data, dict):
                raise ValueError("DeepSeek returned a non-object payload")
            return _normalize(data)
        except (json.JSONDecodeError, ValueError) as exc:
            last_error = exc  # malformed JSON — retry once, then give up
        except Exception as exc:
            # Network / API errors: let the SDK's own retries handle them, don't
            # blindly loop and burn credits.
            raise CVParseError(f"DeepSeek parse failed: {exc}") from None

    raise CVParseError(f"DeepSeek returned unparseable JSON ({last_error})")


def _parse_json(content):
    return json.loads(_strip_fences(content))


def _strip_fences(content):
    """Pull the JSON object out of Claude's reply (code fences, prose, etc.)."""
    content = content.strip()
    match = re.search(r"```(?:json)?\s*(.*?)```", content, re.DOTALL | re.IGNORECASE)
    if match:
        return match.group(1).strip()
    start = content.find("{")
    end = content.rfind("}")
    if start != -1 and end > start:
        return content[start : end + 1]
    return content


def _normalize(data):
    """Coerce whatever Claude returned into the canonical CV dict shape."""
    return {
        "full_name": str(data.get("full_name") or "").strip(),
        "email": str(data.get("email") or "").strip(),
        "phone": str(data.get("phone") or "").strip(),
        "linkedin_url": str(data.get("linkedin_url") or "").strip(),
        "skills": _as_string_list(data.get("skills")),
        "experience": data.get("experience") if isinstance(data.get("experience"), list) else [],
        "education": data.get("education") if isinstance(data.get("education"), list) else [],
    }


def _as_string_list(value):
    if not isinstance(value, list):
        return []
    return [str(item).strip() for item in value if str(item).strip()]
