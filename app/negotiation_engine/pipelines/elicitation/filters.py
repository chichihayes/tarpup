"""Pipeline A post-stage filters."""

from __future__ import annotations

import re

from app.negotiation_engine.runtime_config import get_runtime_config_value


def enforce_one_question(context: dict) -> dict:
    """Keep at most one question sentence in `agent_response`.

    If the response contains multiple question sentences, only the first is kept.
    Non-question text is preserved.
    """
    response = (context.get("agent_response") or "").strip()
    if not response:
        return context

    sentence_parts = re.split(r"(?<=[.!?])\s+", response)
    kept: list[str] = []
    question_seen = False

    for sentence in sentence_parts:
        if sentence.strip().endswith("?"):
            if question_seen:
                continue
            question_seen = True
        kept.append(sentence)

    context["agent_response"] = " ".join(part for part in kept if part).strip()
    return context


def completeness_gate(context: dict) -> dict:
    """Block confirm-stage output until completeness reaches threshold."""
    threshold = float(get_runtime_config_value("completeness_threshold", 0.70, db=context.get("db")))
    if context.get("stage") == "confirm" and float(context.get("completeness_score", 0.0)) < threshold:
        context["halt"] = True
    return context
