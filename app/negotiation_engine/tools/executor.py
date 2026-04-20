"""Tool executor that wraps registry lookup, timing, and error handling."""

from __future__ import annotations

import time
from uuid import uuid4

from app.negotiation_engine.events import log_event
from app.negotiation_engine.models import ToolResult
from app.negotiation_engine.tools.registry import ToolNotFoundError, ToolRegistry, registry

# Ensure tools are registered when executor module is imported
# This provides a fallback if the FastAPI lifespan event doesn't run
if not registry._tools:
    from app.negotiation_engine.tools import register_all_tools
    register_all_tools()


class ToolExecutor:
    def __init__(self, tool_registry: ToolRegistry) -> None:
        # The executor is intentionally thin: lookup + run + envelope + logging.
        self._registry = tool_registry

    def execute(self, name: str, **kwargs) -> ToolResult:
        """Execute one named tool and always return a ToolResult envelope.

        Never propagates tool errors to callers; failures are converted to
        ToolResult(success=False, ...), then logged via `tool_called`.
        """
        tool_trace_id = str(uuid4())
        start = time.perf_counter()
        db = kwargs.get("db")
        correlation_fields = {
            "owner_id": kwargs.get("owner_id"),
            "profile_id": kwargs.get("profile_id"),
            "search_id": kwargs.get("search_id"),
            "listing_id": kwargs.get("listing_id"),
            "thread_id": kwargs.get("thread_id"),
        }

        try:
            tool_fn = self._registry.lookup(name)
        except ToolNotFoundError as exc:
            latency_ms = int((time.perf_counter() - start) * 1000)
            result = ToolResult(
                success=False,
                tool_name=name,
                data=None,
                error_code="TOOL_NOT_FOUND",
                error_message=str(exc),
                trace_id=tool_trace_id,
                latency_ms=latency_ms,
            )
            log_event(
                "tool_called",
                {
                    "tool_name": name,
                    "tool_trace_id": tool_trace_id,
                    "success": result.success,
                    "latency_ms": latency_ms,
                    "error_code": result.error_code,
                    **{key: value for key, value in correlation_fields.items() if value is not None},
                },
                db=db,
            )
            return result

        try:
            data = tool_fn(**kwargs)
            latency_ms = int((time.perf_counter() - start) * 1000)
            result = ToolResult(
                success=True,
                tool_name=name,
                data=data,
                error_code=None,
                error_message=None,
                trace_id=tool_trace_id,
                latency_ms=latency_ms,
            )
        except Exception as exc:  # noqa: BLE001 - convert all tool errors to ToolResult
            latency_ms = int((time.perf_counter() - start) * 1000)
            result = ToolResult(
                success=False,
                tool_name=name,
                data=None,
                error_code="TOOL_EXCEPTION",
                error_message=str(exc),
                trace_id=tool_trace_id,
                latency_ms=latency_ms,
            )

        log_event(
            "tool_called",
            {
                "tool_name": name,
                "tool_trace_id": tool_trace_id,
                "success": result.success,
                "latency_ms": result.latency_ms,
                "error_code": result.error_code,
                **{key: value for key, value in correlation_fields.items() if value is not None},
            },
            db=db,
        )
        return result


executor = ToolExecutor(registry)
