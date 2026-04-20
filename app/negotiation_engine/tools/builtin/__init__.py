"""Builtin tool registration entrypoints."""

from app.negotiation_engine.tools.builtin.profile_tools import register_tools as register_profile_tools
from app.negotiation_engine.tools.builtin.search_tools import register_tools as register_search_tools
from app.negotiation_engine.tools.builtin.negotiation_tools import register_tools as register_negotiation_tools


def register_all_builtin_tools() -> None:
    register_profile_tools()
    register_search_tools()
    register_negotiation_tools()
