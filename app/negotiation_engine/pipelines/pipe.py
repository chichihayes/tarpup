"""Pipeline primitive for ordered stage execution with post-stage filters."""

from __future__ import annotations

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass

from app.negotiation_engine.tools.executor import ToolExecutor

StageFn = Callable[[dict, ToolExecutor], dict]
FilterFn = Callable[[dict], dict]

_PARALLEL_STAGE_WRITE_KEYS: dict[str, set[str]] = {
    "seeker_term_extract": {"seeker_terms", "seeker_term_extraction_failed"},
    "match_generate": {"match_message", "match_generate_retry_used"},
}


@dataclass(frozen=True)
class Stage:
    """Named stage wrapper used to wire execution order and filter mapping."""

    name: str
    fn: StageFn


@dataclass(frozen=True)
class ParallelStage:
    """Named wrapper for a small set of stages that can safely run concurrently.

    Each nested stage receives a shallow copy of the shared context so local
    mutations do not race. After all stages complete, only the explicitly
    declared write keys for each nested stage are merged back into shared state.
    """

    name: str
    stages: list[Stage]


class Pipeline:
    """Reusable pipeline runner for stage-based workflows.

    Design notes:
    - Stages run in strict order.
    - Filters run *after* specific stages based on `filters_by_stage`.
    - Any stage or filter may set `context["halt"] = True` to stop execution.
    """

    def __init__(
        self,
        stages: list[Stage | ParallelStage],
        executor: ToolExecutor,
        filters_by_stage: dict[str, list[FilterFn]] | None = None,
    ) -> None:
        self._stages = stages
        self._executor = executor
        self._filters_by_stage = filters_by_stage or {}

    def _apply_filters(self, stage_name: str, context: dict) -> dict:
        """Run all post-stage filters registered for one stage name."""

        current = context
        current["stage"] = stage_name
        if current.get("halt"):
            return current

        for filter_fn in self._filters_by_stage.get(stage_name, []):
            current = filter_fn(current)
            if current.get("halt"):
                return current

        return current

    def _run_parallel_stage(self, parallel_stage: ParallelStage, context: dict) -> dict:
        """Execute a ParallelStage, then merge only the nested stages' declared outputs."""

        results_by_stage: dict[str, dict] = {}
        with ThreadPoolExecutor(max_workers=len(parallel_stage.stages)) as pool:
            futures = {
                pool.submit(nested_stage.fn, context.copy(), self._executor): nested_stage
                for nested_stage in parallel_stage.stages
            }
            for future in as_completed(futures):
                nested_stage = futures[future]
                results_by_stage[nested_stage.name] = future.result()

        for nested_stage in parallel_stage.stages:
            partial_context = results_by_stage[nested_stage.name]
            if partial_context.get("halt"):
                return self._apply_filters(nested_stage.name, partial_context)

        current = context
        for nested_stage in parallel_stage.stages:
            partial_context = results_by_stage[nested_stage.name]
            write_keys = _PARALLEL_STAGE_WRITE_KEYS.get(nested_stage.name, set())
            for write_key in write_keys:
                if write_key in partial_context:
                    current[write_key] = partial_context[write_key]
            current = self._apply_filters(nested_stage.name, current)
            if current.get("halt"):
                return current

        current["stage"] = parallel_stage.name
        return current

    def run(self, context: dict) -> dict:
        """Run stages in order and return the final context state."""
        current = context

        for stage in self._stages:
            if isinstance(stage, ParallelStage):
                current = self._run_parallel_stage(stage, current)
                if current.get("halt"):
                    return current
                continue

            current = stage.fn(current, self._executor)
            current = self._apply_filters(stage.name, current)
            if current.get("halt"):
                return current

        return current
