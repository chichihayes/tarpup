"""Tool registry for named tool lookup and metadata listing."""

from __future__ import annotations

from collections.abc import Callable


class ToolNotFoundError(Exception):
    """Raised when a requested tool name has not been registered."""


class ToolRegistry:
    def __init__(self) -> None:
        # _tools holds executable callables keyed by stable tool names.
        self._tools: dict[str, Callable] = {}
        # _descriptions is kept separately for lightweight discovery/list endpoints.
        self._descriptions: dict[str, str] = {}

    def register(self, name: str, fn: Callable, description: str) -> None:
        """Register or replace a named tool implementation."""
        self._tools[name] = fn
        self._descriptions[name] = description

    def lookup(self, name: str) -> Callable:
        """Return a callable tool by name or raise ToolNotFoundError."""
        try:
            return self._tools[name]
        except KeyError as exc:
            raise ToolNotFoundError(f"Tool '{name}' is not registered") from exc

    def list_tools(self) -> list[dict[str, str]]:
        """Return deterministic tool metadata for discovery and tests."""
        return [
            {"name": name, "description": self._descriptions[name]}
            for name in sorted(self._tools.keys())
        ]


registry = ToolRegistry()
