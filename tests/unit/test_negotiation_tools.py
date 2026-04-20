from __future__ import annotations

from app.negotiation_engine.tools.builtin import negotiation_tools


def test_alignment_score_accepts_optional_db_kwarg(monkeypatch):
    monkeypatch.setattr(
        negotiation_tools,
        "_embed_text",
        lambda text: [1.0, 0.0] if "football" in text else [0.5, 0.5],
    )

    result = negotiation_tools.alignment_score(
        profile={
            "activity": "5-a-side football",
            "notes": "",
            "availability": ["weekends"],
            "location": "Houston",
            "location_type": "in_person",
            "skill_level_wanted": "intermediate",
        },
        listing={
            "activity": "5-a-side football",
            "about": "Friendly football near Memorial Park",
            "availability": ["weekends"],
            "location": "Houston",
            "location_type": "in_person",
            "skill_level": "intermediate",
        },
        seeker_terms={},
        match_terms={},
        db=None,
    )

    assert result["alignment_score"] > 0.0
    assert "score_breakdown" in result


def test_alignment_score_uses_extracted_shared_availability(monkeypatch):
    monkeypatch.setattr(
        negotiation_tools,
        "_embed_text",
        lambda text: [1.0, 0.0] if "football" in text else [0.8, 0.2],
    )

    result = negotiation_tools.alignment_score(
        profile={
            "activity": "5-a-side football",
            "notes": "",
            "availability": ["weekday_evenings"],
            "location": "Houston",
            "location_type": "in_person",
            "skill_level_wanted": "intermediate",
        },
        listing={
            "activity": "5-a-side football",
            "about": "Friendly football near Memorial Park",
            "availability": ["weekends"],
            "location": "Houston",
            "location_type": "in_person",
            "skill_level": "intermediate",
        },
        seeker_terms={"availability_shared": ["Sunday at 10 AM"]},
        match_terms={"availability_shared": ["Sunday mornings"]},
        db=None,
    )

    assert result["score_breakdown"]["availability_overlap"] == 1.0
    assert result["alignment_score"] >= 0.80


def test_alignment_score_returns_score_confidence(monkeypatch):
    monkeypatch.setattr(
        negotiation_tools,
        "_embed_text",
        lambda text: [1.0, 0.0] if "football" in text else [0.7, 0.3],
    )

    result = negotiation_tools.alignment_score(
        profile={
            "activity": "5-a-side football",
            "notes": "",
            "availability": ["weekends"],
            "location": "Houston",
            "location_type": "in_person",
            "skill_level_wanted": "intermediate",
            "vibe": "social",
            "intent": "practice",
        },
        listing={
            "activity": "5-a-side football",
            "about": "Friendly football near Memorial Park",
            "availability": ["weekends"],
            "location": "Houston",
            "location_type": "in_person",
            "skill_level": "intermediate",
            "vibe": "casual",
            "intent": "practice",
        },
        seeker_terms={},
        match_terms={},
        db=None,
    )

    assert result["score_confidence"] == 1.0
