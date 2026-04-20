from __future__ import annotations

from app.negotiation_engine.pipelines.pipe import Pipeline, ParallelStage, Stage


class _FakeExecutor:
    """Provide the executor dependency required by Pipeline without using tools."""


def test_parallel_stage_merges_outputs_without_collision():
    """Parallel stages should merge only their declared write keys back into shared context."""

    def seeker_term_extract(context: dict, executor) -> dict:  # noqa: ARG001
        """Return seeker extraction output plus a local scratch key that must not leak."""

        next_context = context.copy()
        next_context["seeker_terms"] = {"interest_confirmed": True}
        next_context["seeker_term_extraction_failed"] = False
        next_context["local_only"] = "scratch"
        return next_context

    def match_generate(context: dict, executor) -> dict:  # noqa: ARG001
        """Return match generation output plus another undeclared local key."""

        next_context = context.copy()
        next_context["match_message"] = "Sounds great."
        next_context["match_generate_retry_used"] = True
        next_context["another_local_only"] = "ignore-me"
        return next_context

    pipeline = Pipeline(
        stages=[
            ParallelStage(
                "parallel_generation",
                [
                    Stage("seeker_term_extract", seeker_term_extract),
                    Stage("match_generate", match_generate),
                ],
            )
        ],
        executor=_FakeExecutor(),
    )

    result = pipeline.run({"thread_id": "thread-1"})

    assert result["thread_id"] == "thread-1"
    assert result["seeker_terms"] == {"interest_confirmed": True}
    assert result["seeker_term_extraction_failed"] is False
    assert result["match_message"] == "Sounds great."
    assert result["match_generate_retry_used"] is True
    assert "local_only" not in result
    assert "another_local_only" not in result


def test_parallel_stage_halt_propagates_correctly():
    """A halt raised by any nested stage must stop the overall pipeline immediately."""

    downstream_calls: list[str] = []

    def seeker_term_extract(context: dict, executor) -> dict:  # noqa: ARG001
        """Return a normal seeker extraction payload."""

        next_context = context.copy()
        next_context["seeker_terms"] = {"interest_confirmed": True}
        return next_context

    def match_generate(context: dict, executor) -> dict:  # noqa: ARG001
        """Simulate a retry-exhausted match generation failure inside the parallel block."""

        next_context = context.copy()
        next_context["halt"] = True
        next_context["error_code"] = "MATCH_GENERATE_RETRY_EXHAUSTED"
        next_context["error"] = "match agent unavailable"
        return next_context

    def downstream_stage(context: dict, executor) -> dict:  # noqa: ARG001
        """Record if execution incorrectly continues past the halted parallel block."""

        downstream_calls.append("called")
        return context

    pipeline = Pipeline(
        stages=[
            ParallelStage(
                "parallel_generation",
                [
                    Stage("seeker_term_extract", seeker_term_extract),
                    Stage("match_generate", match_generate),
                ],
            ),
            Stage("downstream", downstream_stage),
        ],
        executor=_FakeExecutor(),
    )

    result = pipeline.run({"thread_id": "thread-1"})

    assert result["halt"] is True
    assert result["error_code"] == "MATCH_GENERATE_RETRY_EXHAUSTED"
    assert result["error"] == "match agent unavailable"
    assert downstream_calls == []


def test_parallel_stage_runs_filters_for_nested_stage_names():
    """Filters keyed to nested stage names must still run after parallel execution."""

    def seeker_term_extract(context: dict, executor) -> dict:  # noqa: ARG001
        """Return a normal seeker extraction payload."""

        next_context = context.copy()
        next_context["seeker_terms"] = {"interest_confirmed": True}
        return next_context

    def match_generate(context: dict, executor) -> dict:  # noqa: ARG001
        """Return a match message that a filter is expected to sanitize."""

        next_context = context.copy()
        next_context["match_message"] = "Reach me at jordan@example.com"
        next_context["match_generate_retry_used"] = False
        return next_context

    def match_privacy_filter(context: dict) -> dict:
        """Sanitize the match message using the same filter-by-stage mechanism as Pipeline B."""

        next_context = context.copy()
        next_context["match_message"] = "[Message redacted]"
        return next_context

    pipeline = Pipeline(
        stages=[
            ParallelStage(
                "parallel_generation",
                [
                    Stage("seeker_term_extract", seeker_term_extract),
                    Stage("match_generate", match_generate),
                ],
            )
        ],
        executor=_FakeExecutor(),
        filters_by_stage={"match_generate": [match_privacy_filter]},
    )

    result = pipeline.run({"thread_id": "thread-1"})

    assert result["match_message"] == "[Message redacted]"
