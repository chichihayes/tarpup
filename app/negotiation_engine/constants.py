"""Shared state sets for negotiation thread lifecycle handling."""

from __future__ import annotations

from app.negotiation_engine.models import ConnectionState


TERMINAL_STATES: frozenset[str] = frozenset(
    {
        ConnectionState.declined.value,
        ConnectionState.incompatible.value,
        ConnectionState.connected.value,
        ConnectionState.agreed.value,
    }
)

AWAITING_STATES: frozenset[str] = frozenset(
    {
        ConnectionState.awaiting_seeker_human_input.value,
        ConnectionState.awaiting_match_human_input.value,
        ConnectionState.awaiting_human_confirmation.value,
    }
)
