"""Runtime configuration with hard-coded defaults.

Provides get_runtime_config_value() as a single lookup point for all
tunable thresholds so that call sites are never littered with magic numbers.
The db parameter is accepted for API compatibility but is unused — there is
no runtime_config DB table in the manager-clone schema.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from sqlalchemy.orm import Session

# All tunable defaults in one place.  Change a value here to affect every
# call site that uses it without touching individual files.
_DEFAULTS: dict[str, Any] = {
    "search_top_n": 3,
    "min_candidates": 10,
    "activity_similarity_threshold": 0.45,
    "about_similarity_weight": 0.7,
    "activity_similarity_weight": 0.3,
    "negotiation_max_rounds": 3,
    "alignment_threshold": 0.65,
    "completeness_threshold": 0.70,
    "escalation_suggestion_threshold": 0.45,
    "contact_reveal_hourly_limit": 10,
    "async_round_execution_enabled": True,
    "llm_cost_alert_usd": 0.05,
}


def get_runtime_config_value(key: str, default: Any = None, *, db: "Session | None" = None) -> Any:
    """Return the configured value for key, falling back to default.

    Lookup order:
      1. _DEFAULTS dict  (hard-coded in this module)
      2. caller-supplied default

    The db parameter is accepted for call-site compatibility but is not used.
    """
    if key in _DEFAULTS:
        return _DEFAULTS[key]
    return default
