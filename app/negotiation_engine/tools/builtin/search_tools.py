"""Listing search tool for semantic + deterministic alignment matching."""

from __future__ import annotations

import os
import time
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.db.base import engine
from app.negotiation_engine.alignment_scorer import composite_alignment_score
from app.negotiation_engine.embeddings import EMBEDDING_DIM, embed_text, validate_embedding_dim, vector_literal
from app.negotiation_engine.events import log_event
from app.negotiation_engine.runtime_config import get_runtime_config_value
from app.negotiation_engine.tools.registry import registry

MIN_CANDIDATES = int(os.getenv("MIN_CANDIDATES", "10"))
ACTIVITY_SIM_THRESHOLD = float(os.getenv("ACTIVITY_SIM_THRESHOLD", "0.45"))
ABOUT_SIM_WEIGHT = float(os.getenv("ABOUT_SIM_WEIGHT", "0.7"))
ACTIVITY_SIM_WEIGHT = float(os.getenv("ACTIVITY_SIM_WEIGHT", "0.3"))

_PARENT_CATEGORY: dict[str, list[str]] = {
    "sports": ["sports", "fitness"],
    "fitness": ["fitness", "sports"],
    "music": ["music", "arts"],
    "arts": ["arts", "music"],
    "education": ["education", "tech"],
    "tech": ["tech", "education"],
    "games": ["games"],
    "food": ["food"],
    "other": ["other"],
}


def _normalized_city(value: str | None) -> str | None:
    if not value:
        return None
    normalized = value.strip().lower()
    return normalized or None


def _should_apply_in_person_location_filter(interest_profile: dict[str, Any]) -> bool:
    return (interest_profile.get("location_type") or "").strip().lower() == "in_person" and bool(
        _normalized_city(interest_profile.get("location"))
    )


def _embed_text(text_value: str) -> list[float]:
    """Backward-compatible helper used by existing negotiation tools."""
    return embed_text(text_value)


def _vector_from_profile(interest_profile: dict[str, Any], key: str) -> list[float]:
    raw_vector = interest_profile.get(key)
    if raw_vector is None:
        raise RuntimeError(f"{key} is required for listing_search")
    vector = list(raw_vector)
    validate_embedding_dim(vector, expected_dim=EMBEDDING_DIM, context=f"listing_search:{key}")
    return vector


def _optional_vector_from_profile(interest_profile: dict[str, Any], key: str) -> list[float] | None:
    raw_vector = interest_profile.get(key)
    if raw_vector is None:
        return None
    vector = list(raw_vector)
    validate_embedding_dim(vector, expected_dim=EMBEDDING_DIM, context=f"listing_search:{key}")
    return vector


def _run_branch(conn, sql_text: str, params: dict[str, Any]) -> list[dict[str, Any]]:
    rows = conn.execute(text(sql_text), params).mappings().all()
    return [dict(row) for row in rows]


def listing_search(
    interest_profile: dict[str, Any],
    top_n: int | None = 5,
    *,
    owner_id: str | None = None,
    profile_id: str | None = None,
    search_id: str | None = None,
    db: Session | None = None,
) -> list[dict[str, Any]]:
    """Find compatible Activity Listings using pgvector similarity + rule-based scoring."""
    if engine is None:
        raise RuntimeError("DATABASE_URL is required for listing_search")

    activity = (interest_profile.get("activity") or "").strip()
    if not activity:
        return []

    if top_n is None:
        top_n = int(get_runtime_config_value("search_top_n", 5, db=db))
    min_candidates = int(get_runtime_config_value("min_candidates", MIN_CANDIDATES, db=db))
    activity_threshold = float(get_runtime_config_value("activity_similarity_threshold", ACTIVITY_SIM_THRESHOLD, db=db))
    about_weight = float(get_runtime_config_value("about_similarity_weight", ABOUT_SIM_WEIGHT, db=db))
    activity_weight = float(get_runtime_config_value("activity_similarity_weight", ACTIVITY_SIM_WEIGHT, db=db))

    query_vector = _vector_from_profile(interest_profile, "query_embedding")
    query_activity_vector = _optional_vector_from_profile(interest_profile, "query_activity_embedding") or query_vector

    category = str(interest_profile.get("activity_category") or "other")
    profile_location = _normalized_city(interest_profile.get("location"))
    profile_location_type = (interest_profile.get("location_type") or "").strip().lower()

    parent_categories = _PARENT_CATEGORY.get(category, [category])
    candidate_limit = max(top_n * 4, min_candidates)
    log_event(
        "listing_search_started",
        {
            "owner_id": str(owner_id or interest_profile.get("owner_id") or "system"),
            "profile_id": profile_id,
            "search_id": search_id,
            "activity": activity[:120],
            "activity_category": interest_profile.get("activity_category"),
            "top_n": top_n,
            "location_type": interest_profile.get("location_type"),
            "has_query_embedding": interest_profile.get("query_embedding") is not None,
            "has_activity_embedding": interest_profile.get("query_activity_embedding") is not None,
        },
        db=db,
        level="debug",
    )

    base_select = """
        SELECT
            id,
            owner_id,
            activity,
            activity_category,
            skill_level,
            availability,
            location,
            location_type,
            vibe,
            about,
            is_open,
            created_at,
            updated_at,
            (1 - (about_embedding <=> CAST(:query_embedding AS vector))) AS about_similarity,
            (1 - (activity_embedding <=> CAST(:activity_query_embedding AS vector))) AS activity_similarity
        FROM activity_listings
        WHERE is_open = TRUE
          AND about_embedding IS NOT NULL
          AND activity_embedding IS NOT NULL
          AND owner_id != :seeker_owner_id
    """

    branch_sql = [
        # Branch 1: vector + location + activity threshold
        (
            base_select
            + """
            AND activity_category = :category
            AND lower(trim(location)) = :profile_location
            AND (1 - (activity_embedding <=> CAST(:activity_query_embedding AS vector))) >= :activity_threshold
            ORDER BY ((:about_w * (1 - (about_embedding <=> CAST(:query_embedding AS vector)))) +
                      (:activity_w * (1 - (activity_embedding <=> CAST(:activity_query_embedding AS vector))))) DESC
            LIMIT :limit
            """,
            {"require_location": True},
        ),
        # Branch 2: vector + location
        (
            base_select
            + """
            AND activity_category = :category
            AND lower(trim(location)) = :profile_location
            ORDER BY ((:about_w * (1 - (about_embedding <=> CAST(:query_embedding AS vector)))) +
                      (:activity_w * (1 - (activity_embedding <=> CAST(:activity_query_embedding AS vector))))) DESC
            LIMIT :limit
            """,
            {"require_location": True},
        ),
        # Branch 3: vector + activity threshold
        (
            base_select
            + """
            AND activity_category = :category
            AND (1 - (activity_embedding <=> CAST(:activity_query_embedding AS vector))) >= :activity_threshold
            ORDER BY ((:about_w * (1 - (about_embedding <=> CAST(:query_embedding AS vector)))) +
                      (:activity_w * (1 - (activity_embedding <=> CAST(:activity_query_embedding AS vector))))) DESC
            LIMIT :limit
            """,
            {"require_location": False},
        ),
        # Branch 4: vector only
        (
            base_select
            + """
            ORDER BY ((:about_w * (1 - (about_embedding <=> CAST(:query_embedding AS vector)))) +
                      (:activity_w * (1 - (activity_embedding <=> CAST(:activity_query_embedding AS vector))))) DESC
            LIMIT :limit
            """,
            {"require_location": False},
        ),
    ]

    params = {
        "query_embedding": vector_literal(query_vector),
        "activity_query_embedding": vector_literal(query_activity_vector),
        "category": category,
        "profile_location": profile_location,
        "activity_threshold": activity_threshold,
        "seeker_owner_id": str(owner_id or interest_profile.get("owner_id") or ""),
        "about_w": about_weight,
        "activity_w": activity_weight,
        "limit": candidate_limit,
    }

    rows: list[dict[str, Any]] = []
    selected_branch = 4

    with engine.begin() as conn:
        conn.execute(text("SET LOCAL ivfflat.probes = 10"))

        for idx, (sql_text, branch_meta) in enumerate(branch_sql, start=1):
            if branch_meta["require_location"] and not profile_location:
                continue
            branch_started = time.perf_counter()
            used_broadening = False
            broadening_reason = None
            candidate_rows = _run_branch(conn, sql_text, params)

            # deterministic sparse-result broadening fallback (hard-filter phase)
            if len(candidate_rows) < min_candidates:
                if idx <= 2 and profile_location_type == "in_person":
                    relaxed_sql = sql_text.replace("AND lower(trim(location)) = :profile_location", "")
                    candidate_rows = _run_branch(conn, relaxed_sql, params)
                    used_broadening = True
                    broadening_reason = "removed_location_filter"

                if len(candidate_rows) < min_candidates and ":category" in sql_text and len(parent_categories) > 1:
                    broaden_sql = sql_text.replace("activity_category = :category", "activity_category = ANY(:category_options)")
                    broaden_params = dict(params)
                    broaden_params["category_options"] = parent_categories
                    candidate_rows = _run_branch(conn, broaden_sql, broaden_params)
                    used_broadening = True
                    broadening_reason = "broadened_parent_categories"

            log_event(
                "listing_search_branch_executed",
                {
                    "owner_id": str(owner_id or interest_profile.get("owner_id") or "system"),
                    "profile_id": profile_id,
                    "search_id": search_id,
                    "branch_number": idx,
                    "category": category,
                    "profile_location": profile_location,
                    "activity_threshold": activity_threshold,
                    "candidate_limit": candidate_limit,
                    "candidates_returned": len(candidate_rows),
                    "broadened_for_sparse_results": used_broadening,
                    "broaden_reason": broadening_reason,
                    "sql_preview": sql_text[:400],
                    "latency_ms": int((time.perf_counter() - branch_started) * 1000),
                },
                db=db,
                level="debug",
            )

            if candidate_rows:
                rows = candidate_rows
            if len(rows) >= min_candidates:
                selected_branch = idx
                break

        if not rows:
            return []

    scored = []
    for row in rows:
        semantic_similarity = max(
            0.0,
            min(1.0, (about_weight * float(row.get("about_similarity") or 0.0)) + (activity_weight * float(row.get("activity_similarity") or 0.0))),
        )
        detail = composite_alignment_score(
            activity_similarity=semantic_similarity,
            profile_availability=interest_profile.get("availability") or [],
            listing_availability=row.get("availability") or [],
            profile_location=interest_profile.get("location"),
            listing_location=row.get("location"),
            profile_location_type=interest_profile.get("location_type"),
            listing_location_type=row.get("location_type"),
            profile_skill_level=interest_profile.get("skill_level_wanted") or interest_profile.get("skill_level_self"),
            listing_skill_level=row.get("skill_level"),
        )
        scored_item = {
            "listing_id": str(row["id"]),
            "alignment_score": detail["alignment_score"],
            "matched_dimensions": detail["matched_dimensions"],
            "score_breakdown": detail.get("score_breakdown", {}),
            "listing": {
                "id": str(row["id"]),
                "owner_id": str(row["owner_id"]),
                "activity": row.get("activity"),
                "activity_category": row.get("activity_category"),
                "skill_level": row.get("skill_level"),
                "availability": row.get("availability") or [],
                "location": row.get("location"),
                "location_type": row.get("location_type"),
                "vibe": row.get("vibe"),
                "about": row.get("about"),
                "is_open": bool(row.get("is_open")),
                "created_at": row.get("created_at"),
                "updated_at": row.get("updated_at"),
            },
        }
        scored.append(scored_item)

    scored.sort(key=lambda item: item["alignment_score"], reverse=True)
    final_results = scored[:top_n]
    log_event(
        "listing_search_scored",
        {
            "owner_id": str(owner_id or interest_profile.get("owner_id") or "system"),
            "profile_id": profile_id,
            "search_id": search_id,
            "candidates_ranked": len(scored),
            "top_n_returned": top_n,
            "selected_branch": selected_branch,
            "scores": [
                {
                    "listing_id": str(item["listing_id"]),
                    "alignment_score": item["alignment_score"],
                    "score_breakdown": item.get("score_breakdown", {}),
                    "matched_dimensions": item.get("matched_dimensions", []),
                }
                for item in scored
            ],
        },
        db=db,
        level="debug",
    )

    for rank, item in enumerate(final_results, start=1):
        log_event(
            "search_result_scored",
            {
                "owner_id": str(owner_id or interest_profile.get("owner_id") or "system"),
                "profile_id": profile_id,
                "search_id": search_id,
                "listing_id": item["listing_id"],
                "rank": rank,
                "weights": {
                    "activity_similarity": 0.40,
                    "availability_overlap": 0.25,
                    "location_compatibility": 0.20,
                    "skill_level_compatibility": 0.15,
                },
                "breakdown": item.get("score_breakdown", {}),
                "final_score": item["alignment_score"],
                "retrieval_branch": selected_branch,
            },
            db=db,
        )

    return final_results


def register_tools() -> None:
    registry.register(
        "listing_search",
        listing_search,
        "Find compatible Activity Listings by semantic similarity and alignment scoring",
    )
