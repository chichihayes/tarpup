"""Pipeline B runner wiring for agent-to-agent negotiation rounds."""

from __future__ import annotations

import time

from app.negotiation_engine.events import log_event
from app.negotiation_engine.pipelines.negotiation.filters import privacy_filter, round_limit_guard
from app.negotiation_engine.pipelines.negotiation.stages import (
    stage_alignment_score,
    stage_context_assembly,
    stage_human_input_pause,
    stage_log_event,
    stage_match_generate,
    stage_match_term_extract,
    stage_privacy_filter,
    stage_round_adjudication,
    stage_seeker_generate,
    stage_seeker_term_extract,
    stage_thread_advance,
)
from app.negotiation_engine.pipelines.pipe import ParallelStage, Pipeline, Stage
from app.negotiation_engine.tools.executor import executor

_pipeline = Pipeline(
    stages=[
        Stage("context_assembly", stage_context_assembly),
        Stage("seeker_generate", stage_seeker_generate),
        ParallelStage(
            "seeker_extract_and_match_generate",
            [
                Stage("seeker_term_extract", stage_seeker_term_extract),
                Stage("match_generate", stage_match_generate),
            ],
        ),
        Stage("match_term_extract", stage_match_term_extract),
        Stage("round_adjudication", stage_round_adjudication),
        Stage("human_input_pause", stage_human_input_pause),
        Stage("alignment_score", stage_alignment_score),
        Stage("thread_advance", stage_thread_advance),
        Stage("privacy_filter", stage_privacy_filter),
        Stage("log_event", stage_log_event),
    ],
    executor=executor,
    filters_by_stage={
        "seeker_generate": [privacy_filter],
        "match_generate": [privacy_filter],
        "thread_advance": [round_limit_guard],
    },
)


def run_negotiation_round(context: dict) -> dict:
    """Execute one full Pipeline B round with mandatory observability markers."""

    start = time.perf_counter()
    thread_row = context["thread_row"]

    log_event(
        "negotiation_round_started",
        {
            "owner_id": str(thread_row.seeker_id),
            "thread_id": str(thread_row.id),
            "round_number": int(context.get("current_round", 1)),
            "current_state": thread_row.state,
        },
        db=context.get("db"),
    )

    result = _pipeline.run(context)
    result["round_latency_ms"] = int((time.perf_counter() - start) * 1000)

    if result.get("halt") and result.get("new_state") == "declined":
        # Ensure declined rounds still persist and emit completion if halted early.
        result = stage_log_event(result, executor)

    return result
