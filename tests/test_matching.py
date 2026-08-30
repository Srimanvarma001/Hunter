"""Matching tests — keyword scoring + match_new_jobs gating.

Deterministic scoring is the point (architecture.md Section 8).
Claude is never called: explain_match is mocked via monkeypatch.
"""

import pytest

from modules.matching import keyword_score


# --- keyword scoring --------------------------------------------------------

def test_full_overlap_100():
    assert keyword_score("python sql fastapi docker", "python, sql, fastapi, docker") == 100


def test_partial_overlap():
    # 2 of 4 terms present → 50
    assert keyword_score("python sql only", "python, sql, fastapi, docker") == 50


def test_no_overlap_zero():
    assert keyword_score("ruby rails", "python, sql") == 0


def test_empty_description_zero():
    assert keyword_score("", "python") == 0
    assert keyword_score(None, "python") == 0


def test_empty_keywords_zero():
    assert keyword_score("python", "") == 0
    assert keyword_score("python", None) == 0


def test_case_and_punctuation_insensitive():
    # Punctuation and case should not affect token matching.
    assert keyword_score("Python, SQL — FastAPI!", "python, sql, fastapi") == 100


def test_phrase_keyword():
    # Multi-word term matches as a normalized substring.
    assert keyword_score("We love machine learning here", "machine learning, python") == 50
    assert keyword_score("machine learning and python", "machine learning, python") == 100


def test_score_caps_at_100():
    # No way to exceed 100 even with messy inputs.
    score = keyword_score("python " * 50, "python")
    assert score == 100


def test_keyword_dedup():
    # Duplicate keywords shouldn't inflate the denominator.
    assert keyword_score("python", "python, PYTHON, Python") == 100


# --- match_new_jobs gating --------------------------------------------------

def test_match_new_jobs_scores_and_gates(db, make_profile, make_job, monkeypatch):
    from db.queries import get_job
    from modules import matching

    profile = make_profile(keywords="python, sql, fastapi, docker")

    # Above threshold (all 4 keywords present → 100).
    high = make_job(url="https://boards.greenhouse.io/acme/jobs/1",
                    description="python sql fastapi docker")
    # Below threshold (1 of 4 → 25).
    low = make_job(url="https://boards.greenhouse.io/acme/jobs/2",
                   description="ruby only, no python here")

    explain_calls = []

    def fake_explain(job, prof):
        explain_calls.append(job["id"])
        return "Great fit because of python and sql."

    monkeypatch.setattr(matching, "explain_match", fake_explain)

    result = matching.match_new_jobs()

    assert result["scored"] == 2
    assert result["matched"] == 1  # only the >= threshold job got reasoning
    assert explain_calls == [high["id"]]

    high = get_job(high["id"])
    low = get_job(low["id"])
    assert high["match_percent"] == 100
    assert high["profile_id"] == profile["id"]
    assert high["profile_used"] == profile["name"]
    assert high["match_reasoning"] == "Great fit because of python and sql."
    assert low["match_percent"] == 25
    assert low["match_reasoning"] is None


def test_match_new_jobs_idempotent(db, make_profile, make_job, monkeypatch):
    from modules import matching

    make_profile(keywords="python")
    make_job(description="python")
    monkeypatch.setattr(matching, "explain_match", lambda job, prof: "ok")

    first = matching.match_new_jobs()
    second = matching.match_new_jobs()

    assert first["scored"] == 1
    assert second["scored"] == 0  # already scored rows never re-scored


def test_match_new_jobs_no_profiles(db, make_job, monkeypatch):
    from modules import matching

    make_job(description="python")
    # Guard: even if explain were called, no profiles exist to score against.
    monkeypatch.setattr(matching, "explain_match", lambda job, prof: "should not happen")

    result = matching.match_new_jobs()
    assert result == {"scored": 1, "matched": 0}


def test_match_new_jobs_threshold_uses_constant(db, make_profile, make_job, monkeypatch):
    """Jobs scoring exactly MATCH_THRESHOLD still get reasoning."""
    from config import MATCH_THRESHOLD
    from modules import matching

    profile = make_profile(keywords="python, sql, fastapi, docker, a, b, c, d, e, f")
    # 6 of 10 → 60 == threshold.
    make_job(description="python sql fastapi docker a b")

    calls = []

    def fake_explain(job, prof):
        calls.append(job["id"])
        return "reason"

    monkeypatch.setattr(matching, "explain_match", fake_explain)
    matching.match_new_jobs()

    assert len(calls) == 1
    assert MATCH_THRESHOLD == 60
