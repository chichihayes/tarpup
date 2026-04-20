"""Deterministic alignment scoring helpers for social activity matching."""

from __future__ import annotations

import re
from typing import Any


_TIME_BUCKET_PATTERNS: dict[str, tuple[re.Pattern[str], ...]] = {
    "mornings": (
        re.compile(r"\bmorning(s)?\b"),
        re.compile(r"\b(1[0-1]|[6-9])(?::[0-5]\d)?\s*am\b"),
    ),
    "afternoons": (
        re.compile(r"\bafternoon(s)?\b"),
        re.compile(r"\b12(?::[0-5]\d)?\s*pm\b"),
        re.compile(r"\b([1-4])(?::[0-5]\d)?\s*pm\b"),
    ),
    "evenings": (
        re.compile(r"\bevening(s)?\b"),
        re.compile(r"\b([5-9]|10|11)(?::[0-5]\d)?\s*pm\b"),
    ),
    "nights": (
        re.compile(r"\bnight(s)?\b"),
    ),
}

_DAY_FAMILY_PATTERNS: dict[str, tuple[re.Pattern[str], ...]] = {
    "weekends": (
        re.compile(r"\bweekend(s)?\b"),
    ),
    "weekdays": (
        re.compile(r"\bweekday(s)?\b"),
    ),
}

_DAY_NAME_PATTERNS: dict[str, tuple[str, ...]] = {
    "monday": ("monday", "mondays", "mon"),
    "tuesday": ("tuesday", "tuesdays", "tue", "tues"),
    "wednesday": ("wednesday", "wednesdays", "wed"),
    "thursday": ("thursday", "thursdays", "thu", "thurs"),
    "friday": ("friday", "fridays", "fri"),
    "saturday": ("saturday", "saturdays", "sat"),
    "sunday": ("sunday", "sundays", "sun"),
}

_DAY_TO_FAMILY = {
    "monday": "weekdays",
    "tuesday": "weekdays",
    "wednesday": "weekdays",
    "thursday": "weekdays",
    "friday": "weekdays",
    "saturday": "weekends",
    "sunday": "weekends",
}

_ADJACENT_TIME_BUCKETS: frozenset[tuple[str, str]] = frozenset(
    {
        ("mornings", "afternoons"),
        ("afternoons", "evenings"),
        ("evenings", "nights"),
    }
)

_VIBE_GROUPS: dict[str, frozenset[str]] = {
    "competitive": frozenset({"competitive"}),
    "social": frozenset({"social", "casual"}),
    "focused": frozenset({"focused", "competitive"}),
    "casual": frozenset({"casual", "social"}),
}

_COMPATIBLE_INTENTS: frozenset[tuple[str, str]] = frozenset(
    {
        ("play", "play"),
        ("practice", "practice"),
        ("compete", "compete"),
        ("learn", "practice"),
        ("practice", "learn"),
        ("play", "social"),
        ("social", "play"),
    }
)


def _normalize_slot_text(slot: str) -> str:
    return re.sub(r"\s+", " ", str(slot).strip().lower().replace("_", " ").replace("-", " "))


def _availability_facets(slot: str) -> dict[str, set[str] | bool]:
    normalized = _normalize_slot_text(slot)
    families: set[str] = set()
    days: set[str] = set()
    times: set[str] = set()

    for family, patterns in _DAY_FAMILY_PATTERNS.items():
        if any(pattern.search(normalized) for pattern in patterns):
            families.add(family)

    for day, aliases in _DAY_NAME_PATTERNS.items():
        if any(re.search(rf"\b{re.escape(alias)}\b", normalized) for alias in aliases):
            days.add(day)
            families.add(_DAY_TO_FAMILY[day])

    for bucket, patterns in _TIME_BUCKET_PATTERNS.items():
        if any(pattern.search(normalized) for pattern in patterns):
            times.add(bucket)

    return {
        "flexible": "flexible" in normalized,
        "families": families,
        "days": days,
        "times": times,
    }


def _facets_overlap(left: dict[str, set[str] | bool], right: dict[str, set[str] | bool]) -> bool:
    if left["flexible"] or right["flexible"]:
        return True

    left_days = set(left["families"]) | set(left["days"])
    right_days = set(right["families"]) | set(right["days"])
    if left_days and right_days and not left_days.intersection(right_days):
        return False

    left_times = set(left["times"])
    right_times = set(right["times"])
    if left_times and right_times and not left_times.intersection(right_times):
        return False

    return bool(left_days or right_days or left_times or right_times)


def _facets_adjacent(left: dict[str, set[str] | bool], right: dict[str, set[str] | bool]) -> bool:
    """Return whether two availability facet sets are close enough to count as adjacent."""
    left_days = set(left["families"]) | set(left["days"])
    right_days = set(right["families"]) | set(right["days"])
    if not left_days or not right_days or not left_days.intersection(right_days):
        return False

    left_times = set(left["times"])
    right_times = set(right["times"])
    if not left_times or not right_times:
        return False

    for left_time in left_times:
        for right_time in right_times:
            if (left_time, right_time) in _ADJACENT_TIME_BUCKETS or (right_time, left_time) in _ADJACENT_TIME_BUCKETS:
                return True
    return False


class AlignmentScorer:
    """Computes deterministic weighted social compatibility scores."""

    WEIGHTS: dict[str, float] = {
        "activity_similarity": 0.35,
        "availability_overlap": 0.22,
        "location_compatibility": 0.18,
        "skill_level_compatibility": 0.12,
        "vibe_compatibility": 0.08,
        "intent_compatibility": 0.05,
    }

    def availability_overlap_score(self, profile_avail: list[str], listing_avail: list[str]) -> float:
        """Return graded availability overlap using exact, adjacent, and neutral fallbacks."""
        if not profile_avail or not listing_avail:
            return 0.5

        profile_slots = [_availability_facets(slot) for slot in (profile_avail or []) if slot]
        listing_slots = [_availability_facets(slot) for slot in (listing_avail or []) if slot]
        for profile_slot in profile_slots:
            for listing_slot in listing_slots:
                if _facets_overlap(profile_slot, listing_slot):
                    return 1.0
        for profile_slot in profile_slots:
            for listing_slot in listing_slots:
                if _facets_adjacent(profile_slot, listing_slot):
                    return 0.5
        return 0.0

    def location_compatible_score(
        self,
        profile_loc: str | None,
        listing_loc: str | None,
        profile_type: str | None,
        listing_type: str | None,
    ) -> float:
        """Compute location compatibility using city and interaction-type rules."""
        profile_mode = (profile_type or "").strip().lower()
        listing_mode = (listing_type or "").strip().lower()

        if profile_mode in {"online", "either"} or listing_mode in {"online", "either"}:
            return 1.0

        profile_city = (profile_loc or "").strip().lower()
        listing_city = (listing_loc or "").strip().lower()
        if profile_city and listing_city and profile_city == listing_city:
            return 1.0
        return 0.0

    def skill_level_score(self, wanted: str | None, offered: str | None) -> float:
        """Score skill compatibility with neutral fallback for missing values."""
        if not wanted or not offered:
            return 0.5

        ordering = {"beginner": 0, "intermediate": 1, "advanced": 2}
        wanted_rank = ordering.get(str(wanted).lower())
        offered_rank = ordering.get(str(offered).lower())
        if wanted_rank is None or offered_rank is None:
            return 0.5

        delta = abs(wanted_rank - offered_rank)
        if delta == 0:
            return 1.0
        if delta == 1:
            return 0.5
        return 0.0

    def vibe_compatibility_score(self, profile_vibe: str | None, listing_vibe: str | None) -> float:
        """Return high scores for compatible vibe groups and a softer penalty for mismatches."""
        if not profile_vibe or not listing_vibe:
            return 0.75

        group_a = _VIBE_GROUPS.get(str(profile_vibe).lower(), frozenset({str(profile_vibe).lower()}))
        group_b = _VIBE_GROUPS.get(str(listing_vibe).lower(), frozenset({str(listing_vibe).lower()}))
        return 1.0 if group_a.intersection(group_b) else 0.3

    def intent_compatibility_score(self, profile_intent: str | None, listing_intent: str | None) -> float:
        """Return strong scores for compatible intent pairs and a mild penalty for divergence."""
        if not profile_intent or not listing_intent:
            return 0.75

        pair = (str(profile_intent).lower(), str(listing_intent).lower())
        return 1.0 if pair in _COMPATIBLE_INTENTS else 0.4

    def compute(self, profile: dict[str, Any], listing: dict[str, Any], activity_similarity: float) -> dict[str, Any]:
        """Return weighted score, per-dimension breakdown, and confidence metadata."""
        activity = round(float(activity_similarity), 4)
        availability = self.availability_overlap_score(profile.get("availability") or [], listing.get("availability") or [])
        location = self.location_compatible_score(
            profile.get("location"),
            listing.get("location"),
            profile.get("location_type"),
            listing.get("location_type"),
        )
        skill = self.skill_level_score(profile.get("skill_level_wanted"), listing.get("skill_level"))
        vibe = self.vibe_compatibility_score(profile.get("vibe"), listing.get("vibe"))
        intent = self.intent_compatibility_score(profile.get("intent"), listing.get("intent"))

        score = (
            (activity * self.WEIGHTS["activity_similarity"])
            + (availability * self.WEIGHTS["availability_overlap"])
            + (location * self.WEIGHTS["location_compatibility"])
            + (skill * self.WEIGHTS["skill_level_compatibility"])
            + (vibe * self.WEIGHTS["vibe_compatibility"])
            + (intent * self.WEIGHTS["intent_compatibility"])
        )
        score = round(max(0.0, min(score, 1.0)), 4)
        score_breakdown = {
            "activity_similarity": activity,
            "availability_overlap": availability,
            "location_compatibility": location,
            "skill_level_compatibility": skill,
            "vibe_compatibility": vibe,
            "intent_compatibility": intent,
        }
        dimensions_populated = sum(
            [
                1 if activity > 0 else 0,
                1 if (profile.get("availability") or listing.get("availability")) else 0,
                1 if (profile.get("location_type") and listing.get("location_type")) else 0,
                1 if (profile.get("skill_level_wanted") and listing.get("skill_level")) else 0,
            ]
        )
        score_confidence = round(dimensions_populated / 4, 4)

        return {
            "score": score,
            "breakdown": score_breakdown,
            "score_confidence": score_confidence,
        }


_DEFAULT_SCORER = AlignmentScorer()


def availability_overlap_score(profile_availability: list[str], listing_availability: list[str]) -> float:
    return _DEFAULT_SCORER.availability_overlap_score(profile_availability, listing_availability)


def location_compatible_score(
    profile_location: str | None,
    listing_location: str | None,
    profile_location_type: str | None,
    listing_location_type: str | None,
) -> float:
    return _DEFAULT_SCORER.location_compatible_score(
        profile_location,
        listing_location,
        profile_location_type,
        listing_location_type,
    )


def skill_level_score(profile_level: str | None, listing_level: str | None) -> float:
    return _DEFAULT_SCORER.skill_level_score(profile_level, listing_level)


def composite_alignment_score(
    *,
    activity_similarity: float,
    profile_availability: list[str],
    listing_availability: list[str],
    profile_location: str | None,
    listing_location: str | None,
    profile_location_type: str | None,
    listing_location_type: str | None,
    profile_skill_level: str | None,
    listing_skill_level: str | None,
) -> dict[str, Any]:
    """Backward-compatible wrapper for listing_search tool output shape."""
    profile = {
        "availability": profile_availability,
        "location": profile_location,
        "location_type": profile_location_type,
        "skill_level_wanted": profile_skill_level,
    }
    listing = {
        "availability": listing_availability,
        "location": listing_location,
        "location_type": listing_location_type,
        "skill_level": listing_skill_level,
    }
    computed = _DEFAULT_SCORER.compute(profile=profile, listing=listing, activity_similarity=activity_similarity)
    breakdown = computed["breakdown"]
    matched_dimensions = [dimension for dimension, value in breakdown.items() if value >= 0.5]
    return {
        "alignment_score": computed["score"],
        "matched_dimensions": matched_dimensions,
        "score_breakdown": breakdown,
    }
