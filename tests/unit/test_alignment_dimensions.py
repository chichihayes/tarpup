from app.negotiation_engine.alignment_scorer import (
    AlignmentScorer,
    availability_overlap_score,
    location_compatible_score,
    skill_level_score,
)
from app.negotiation_engine.tools.builtin.negotiation_tools import thread_advance


def test_availability_exact_overlap_scores_1():
    assert availability_overlap_score(["Sunday mornings"], ["Sunday mornings"]) == 1.0


def test_availability_adjacent_scores_0_5():
    assert availability_overlap_score(["Sunday mornings"], ["Sunday afternoons"]) == 0.5


def test_availability_no_overlap_scores_0():
    assert availability_overlap_score(["weekday mornings"], ["weekends"]) == 0.0


def test_availability_missing_data_scores_neutral():
    assert availability_overlap_score([], ["weekends"]) == 0.5


def test_vibe_compatible_group_scores_1():
    scorer = AlignmentScorer()

    assert scorer.vibe_compatibility_score("social", "casual") == 1.0


def test_vibe_incompatible_scores_0_3():
    scorer = AlignmentScorer()

    assert scorer.vibe_compatibility_score("competitive", "casual") == 0.3


def test_intent_compatible_pair_scores_1():
    scorer = AlignmentScorer()

    assert scorer.intent_compatibility_score("learn", "practice") == 1.0


def test_intent_incompatible_scores_0_4():
    scorer = AlignmentScorer()

    assert scorer.intent_compatibility_score("compete", "social") == 0.4


def test_compute_weights_sum_to_1():
    assert sum(AlignmentScorer.WEIGHTS.values()) == 1.0


def test_full_data_confidence_is_1():
    scorer = AlignmentScorer()

    result = scorer.compute(
        profile={
            "availability": ["weekends"],
            "location": "Houston",
            "location_type": "in_person",
            "skill_level_wanted": "intermediate",
            "vibe": "social",
            "intent": "practice",
        },
        listing={
            "availability": ["weekends"],
            "location": "Houston",
            "location_type": "in_person",
            "skill_level": "intermediate",
            "vibe": "casual",
            "intent": "practice",
        },
        activity_similarity=0.9,
    )

    assert result["score_confidence"] == 1.0


def test_partial_data_confidence_is_0_5():
    scorer = AlignmentScorer()

    result = scorer.compute(
        profile={
            "availability": ["weekends"],
            "location_type": "in_person",
        },
        listing={
            "availability": ["weekends"],
            "location_type": "in_person",
        },
        activity_similarity=0.0,
    )

    assert result["score_confidence"] == 0.5


def test_effective_threshold_increases_with_low_confidence(monkeypatch):
    monkeypatch.setattr(
        "app.negotiation_engine.tools.builtin.negotiation_tools.get_runtime_config_value",
        lambda key, default, db=None: 0.65,
    )

    result = thread_advance(
        thread={
            "id": "thread-1",
            "state": "aligning",
            "max_rounds": 3,
            "autonomy_level": "supervised",
            "score_confidence": 0.5,
        },
        seeker_terms={
            "message_type": "response",
            "interest_confirmed": True,
            "questions_asked": [],
            "declined": False,
        },
        match_terms={
            "message_type": "response",
            "interest_confirmed": True,
            "questions_asked": [],
            "declined": False,
        },
        alignment_score=0.68,
        current_round=2,
        db=None,
    )

    assert result["effective_threshold"] == 0.7
    assert result["score_breakdown"]["effective_threshold"] == 0.7


def test_availability_overlap_full_score():
    assert availability_overlap_score(["weekends"], ["weekends", "flexible"]) == 1.0


def test_availability_overlap_matches_weekend_mornings_to_weekends():
    assert availability_overlap_score(["weekend mornings"], ["weekends"]) == 1.0


def test_availability_overlap_matches_specific_sunday_time_to_weekends():
    assert availability_overlap_score(["10 AM on Sundays"], ["weekends"]) == 1.0


def test_availability_no_overlap():
    assert availability_overlap_score(["weekday_mornings"], ["weekends"]) == 0.0


def test_location_same_city():
    assert location_compatible_score("Houston", "Houston", "in_person", "in_person") == 1.0


def test_location_online_acceptable():
    assert location_compatible_score("Houston", "Austin", "in_person", "online") == 1.0


def test_skill_same_level():
    assert skill_level_score("intermediate", "intermediate") == 1.0


def test_skill_one_apart():
    assert skill_level_score("beginner", "intermediate") == 0.5


def test_skill_two_apart():
    assert skill_level_score("beginner", "advanced") == 0.0
