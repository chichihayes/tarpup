from app.negotiation_engine.alignment_scorer import AlignmentScorer


scorer = AlignmentScorer()


def test_full_score_perfect_match():
    score = scorer.compute(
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
        activity_similarity=1.0,
    )
    assert score["score"] == 1.0


def test_low_score_no_overlap():
    score = scorer.compute(
        profile={
            "availability": ["weekday_mornings"],
            "location": "Houston",
            "location_type": "in_person",
            "skill_level_wanted": "advanced",
        },
        listing={
            "availability": ["weekends"],
            "location": "Austin",
            "location_type": "in_person",
            "skill_level": "beginner",
        },
        activity_similarity=0.2,
    )
    assert score["score"] < 0.40


def test_score_breakdown_has_all_dimensions():
    result = scorer.compute(
        profile={
            "availability": ["weekends"],
            "location": "Houston",
            "location_type": "in_person",
            "skill_level_wanted": "intermediate",
        },
        listing={
            "availability": ["weekends"],
            "location": "Houston",
            "location_type": "in_person",
            "skill_level": "intermediate",
        },
        activity_similarity=0.85,
    )
    breakdown = result["breakdown"]
    assert "activity_similarity" in breakdown
    assert "availability_overlap" in breakdown
    assert "location_compatibility" in breakdown
    assert "skill_level_compatibility" in breakdown


def test_football_perfect_match_satisfies_done_when_threshold():
    result = scorer.compute(
        profile={
            "availability": ["weekends"],
            "location": "Houston",
            "location_type": "in_person",
            "skill_level_wanted": "intermediate",
        },
        listing={
            "availability": ["weekends"],
            "location": "Houston",
            "location_type": "in_person",
            "skill_level": "intermediate",
        },
        activity_similarity=0.92,
    )
    assert result["score"] >= 0.90
