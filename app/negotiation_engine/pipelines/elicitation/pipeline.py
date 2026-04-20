"""Pipeline A runner wiring for elicitation flow."""

from __future__ import annotations

from app.negotiation_engine.pipelines.elicitation.filters import completeness_gate, enforce_one_question
from app.negotiation_engine.pipelines.elicitation.stages import (
    stage_ask_question,
    stage_confirm,
    stage_extract,
    stage_gap_analyze,
    stage_score,
)
from app.negotiation_engine.pipelines.pipe import Pipeline, Stage
from app.negotiation_engine.tools.executor import executor

_pipeline = Pipeline(
    stages=[
        Stage("extract", stage_extract),
        Stage("gap_analyze", stage_gap_analyze),
        Stage("ask_question", stage_ask_question),
        Stage("score", stage_score),
        Stage("confirm", stage_confirm),
    ],
    executor=executor,
    filters_by_stage={
        "ask_question": [enforce_one_question],
        "confirm": [completeness_gate],
    },
)


def run_elicitation_pipeline(context: dict) -> dict:
    """Execute Pipeline A once for a single owner message."""
    return _pipeline.run(context)
