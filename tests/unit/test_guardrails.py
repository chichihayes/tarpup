"""Unit tests for app/manager_agent/guardrails.py.

All tests are pure in-memory — no database, no network calls, no mocking needed.
"""

from unittest.mock import MagicMock

import pytest

from app.manager_agent.guardrails import (
    GuardrailVerdict,
    candidate_passes_guardrails,
    check_activity_similarity,
    check_candidate,
    check_location_type,
)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

def _make_mandate(location_type: str = "in_person") -> MagicMock:
    """Return a mock NegotiationMandate with standard flexibility_ranges."""
    mandate = MagicMock()
    mandate.flexibility_ranges = {
        "activity_similarity_threshold": 0.70,
        "location_type": location_type,
        "location": "Victoria Island Lagos",
        "availability": "weekends",
        "skill_level": "intermediate",
        "vibe": "casual",
    }
    return mandate


# Standard search result helpers

FOOTBALL_RESULT = {
    "listing_id": "alex-listing-uuid",
    "score_breakdown": {
        "activity_similarity": 0.91,
    },
    "listing": {
        "location_type": "in_person",
        "activity": "5-a-side football",
    },
}

TENNIS_RESULT = {
    "listing_id": "tennis-listing-uuid",
    "score_breakdown": {
        "activity_similarity": 0.35,
    },
    "listing": {
        "location_type": "in_person",
        "activity": "tennis",
    },
}

ONLINE_RESULT = {
    "listing_id": "online-listing-uuid",
    "score_breakdown": {
        "activity_similarity": 0.88,
    },
    "listing": {
        "location_type": "online",
        "activity": "5-a-side football",
    },
}

EITHER_RESULT = {
    "listing_id": "either-listing-uuid",
    "score_breakdown": {
        "activity_similarity": 0.88,
    },
    "listing": {
        "location_type": "either",
        "activity": "5-a-side football",
    },
}


# ---------------------------------------------------------------------------
# TEST 1: football candidate passes activity similarity check (0.91 >= 0.70)
# ---------------------------------------------------------------------------

def test_football_passes_activity_similarity():
    mandate = _make_mandate()
    verdict = check_activity_similarity(FOOTBALL_RESULT, mandate)

    assert verdict.proceed is True
    assert verdict.check_name == "activity_similarity"


# ---------------------------------------------------------------------------
# TEST 2: tennis candidate fails activity similarity check (0.35 < 0.70)
# ---------------------------------------------------------------------------

def test_tennis_fails_activity_similarity():
    mandate = _make_mandate()
    verdict = check_activity_similarity(TENNIS_RESULT, mandate)

    assert verdict.proceed is False
    assert "below threshold" in verdict.reason


# ---------------------------------------------------------------------------
# TEST 3: in_person vs in_person passes location type check
# ---------------------------------------------------------------------------

def test_in_person_vs_in_person_passes():
    mandate = _make_mandate(location_type="in_person")
    verdict = check_location_type(FOOTBALL_RESULT, mandate)

    assert verdict.proceed is True
    assert verdict.check_name == "location_type"


# ---------------------------------------------------------------------------
# TEST 4: in_person vs online fails location type check
# ---------------------------------------------------------------------------

def test_in_person_vs_online_fails():
    mandate = _make_mandate(location_type="in_person")
    verdict = check_location_type(ONLINE_RESULT, mandate)

    assert verdict.proceed is False
    assert verdict.candidate_listing_id == "online-listing-uuid"


# ---------------------------------------------------------------------------
# TEST 5: in_person vs either passes location type check
# ---------------------------------------------------------------------------

def test_in_person_vs_either_passes():
    mandate = _make_mandate(location_type="in_person")
    verdict = check_location_type(EITHER_RESULT, mandate)

    assert verdict.proceed is True


# ---------------------------------------------------------------------------
# TEST 6: check_candidate on football returns two passing verdicts
# ---------------------------------------------------------------------------

def test_check_candidate_football_returns_two_verdicts():
    mandate = _make_mandate()
    verdicts = check_candidate(FOOTBALL_RESULT, mandate)

    assert len(verdicts) == 2
    assert all(v.proceed for v in verdicts)


# ---------------------------------------------------------------------------
# TEST 7: check_candidate on tennis returns one failed verdict
# ---------------------------------------------------------------------------

def test_check_candidate_tennis_one_failure():
    mandate = _make_mandate()
    verdicts = check_candidate(TENNIS_RESULT, mandate)

    assert len(verdicts) == 2
    assert not all(v.proceed for v in verdicts)

    failed = [v for v in verdicts if not v.proceed]
    assert len(failed) == 1
    assert failed[0].check_name == "activity_similarity"


# ---------------------------------------------------------------------------
# TEST 8: candidate_passes_guardrails returns True when all verdicts pass
# ---------------------------------------------------------------------------

def test_candidate_passes_guardrails_true():
    mandate = _make_mandate()
    verdicts = check_candidate(FOOTBALL_RESULT, mandate)

    assert candidate_passes_guardrails(verdicts) is True


# ---------------------------------------------------------------------------
# TEST 9: candidate_passes_guardrails returns False when any verdict fails
# ---------------------------------------------------------------------------

def test_candidate_passes_guardrails_false():
    mandate = _make_mandate()
    verdicts = check_candidate(ONLINE_RESULT, mandate)

    assert candidate_passes_guardrails(verdicts) is False


# ---------------------------------------------------------------------------
# TEST 10: missing score_breakdown defaults to 0.0 and fails threshold
# ---------------------------------------------------------------------------

def test_missing_score_breakdown_fails_threshold():
    empty_result = {
        "listing_id": "empty-uuid",
        "score_breakdown": {},
        "listing": {"location_type": "in_person"},
    }
    mandate = _make_mandate()
    verdict = check_activity_similarity(empty_result, mandate)

    assert verdict.proceed is False


# ---------------------------------------------------------------------------
# TEST 11: online mandate vs online listing passes
# ---------------------------------------------------------------------------

def test_online_mandate_vs_online_listing_passes():
    mandate = _make_mandate(location_type="online")
    online_listing_result = {
        "listing_id": "chess-listing-uuid",
        "score_breakdown": {"activity_similarity": 0.90},
        "listing": {"location_type": "online", "activity": "chess"},
    }
    verdict = check_location_type(online_listing_result, mandate)

    assert verdict.proceed is True


# ---------------------------------------------------------------------------
# TEST 12: either mandate vs anything passes
# ---------------------------------------------------------------------------

def test_either_mandate_passes_all_location_types():
    mandate = _make_mandate(location_type="either")

    in_person_result = {
        "listing_id": "ip-uuid",
        "score_breakdown": {"activity_similarity": 0.90},
        "listing": {"location_type": "in_person"},
    }
    online_result = {
        "listing_id": "on-uuid",
        "score_breakdown": {"activity_similarity": 0.90},
        "listing": {"location_type": "online"},
    }
    either_result = {
        "listing_id": "ei-uuid",
        "score_breakdown": {"activity_similarity": 0.90},
        "listing": {"location_type": "either"},
    }

    assert check_location_type(in_person_result, mandate).proceed is True
    assert check_location_type(online_result, mandate).proceed is True
    assert check_location_type(either_result, mandate).proceed is True
