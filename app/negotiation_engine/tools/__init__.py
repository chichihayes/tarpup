"""Negotiation engine tool package."""

from app.negotiation_engine.tools.builtin import register_all_builtin_tools


def register_all_tools() -> None:
    register_all_builtin_tools()
