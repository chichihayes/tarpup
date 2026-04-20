from app.negotiation_engine.tools.builtin.search_tools import (
    _normalized_city,
    _should_apply_in_person_location_filter,
)


def test_normalized_city_lowercases_and_trims():
    assert _normalized_city("  Houston ") == "houston"


def test_normalized_city_none_when_missing():
    assert _normalized_city(None) is None
    assert _normalized_city("   ") is None


def test_hard_filter_applies_for_in_person_with_location():
    profile = {"location_type": "in_person", "location": "Houston"}
    assert _should_apply_in_person_location_filter(profile) is True


def test_hard_filter_not_applied_for_online_mode():
    profile = {"location_type": "online", "location": "Houston"}
    assert _should_apply_in_person_location_filter(profile) is False


def test_hard_filter_not_applied_when_location_missing():
    profile = {"location_type": "in_person", "location": None}
    assert _should_apply_in_person_location_filter(profile) is False
