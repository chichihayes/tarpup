"""Deterministic state transition logic for connection threads."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from app.negotiation_engine.models import ConnectionState, ConnectionTerms


@dataclass(frozen=True)
class TransitionRule:
    """A single allowed transition from one state to another."""

    condition: Callable[..., bool]
    to_state: ConnectionState
    action: str


def _both_confirmed(seeker_terms: ConnectionTerms, match_terms: ConnectionTerms) -> bool:
    return seeker_terms.interest_confirmed is True and match_terms.interest_confirmed is True


def _either_declined(seeker_terms: ConnectionTerms, match_terms: ConnectionTerms) -> bool:
    return seeker_terms.declined is True or match_terms.declined is True


TRANSITION_TABLE: dict[ConnectionState, list[TransitionRule]] = {
    ConnectionState.open: [
        TransitionRule(
            condition=lambda **_: True,
            to_state=ConnectionState.seeker_introducing,
            action="Trigger Pipeline B round 1.",
        )
    ],
    ConnectionState.seeker_introducing: [
        TransitionRule(
            condition=lambda **_: True,
            to_state=ConnectionState.match_responding,
            action="Trigger match agent response stage.",
        )
    ],
    ConnectionState.match_responding: [
        TransitionRule(
            condition=lambda match_terms, **_: match_terms.declined is True,
            to_state=ConnectionState.declined,
            action="Match agent declined connection.",
        ),
        TransitionRule(
            condition=lambda match_terms, **_: match_terms.interest_confirmed is True,
            to_state=ConnectionState.aligning,
            action="Match agent confirmed interest; move to alignment rounds.",
        ),
        TransitionRule(
            condition=lambda match_terms, **_: match_terms.interest_confirmed is None and match_terms.declined is not True,
            to_state=ConnectionState.aligning,
            action="Match response ambiguous; advancing optimistically to alignment.",
        ),
    ],
    ConnectionState.aligning: [
        TransitionRule(
            condition=lambda seeker_terms, match_terms, alignment_score, agreement_threshold, **_: _both_confirmed(
                seeker_terms, match_terms
            )
            and alignment_score >= agreement_threshold,
            to_state=ConnectionState.agreed,
            action="Alignment threshold met with mutual interest.",
        ),
        TransitionRule(
            condition=lambda seeker_terms, match_terms, **_: _either_declined(seeker_terms, match_terms),
            to_state=ConnectionState.declined,
            action="One party declined during alignment.",
        ),
        TransitionRule(
            condition=lambda current_round, alignment_score, max_rounds, agreement_threshold, **_: current_round >= max_rounds
            and alignment_score < agreement_threshold,
            to_state=ConnectionState.incompatible,
            action="Maximum rounds reached without sufficient alignment.",
        ),
    ],
    ConnectionState.awaiting_seeker_human_input: [],
    ConnectionState.awaiting_match_human_input: [],
    ConnectionState.agreed: [
        TransitionRule(
            condition=lambda autonomy_level, **_: autonomy_level == "full",
            to_state=ConnectionState.connected,
            action="Full autonomy allows immediate connection.",
        ),
        TransitionRule(
            condition=lambda autonomy_level, **_: autonomy_level != "full",
            to_state=ConnectionState.awaiting_human_confirmation,
            action="Supervised/manual autonomy requires human confirmation.",
        ),
    ],
    ConnectionState.awaiting_human_confirmation: [
        TransitionRule(
            condition=lambda thread, **_: bool(thread.get("human_confirmed")),
            to_state=ConnectionState.connected,
            action="Human confirmed connection.",
        ),
        TransitionRule(
            condition=lambda thread, **_: bool(thread.get("human_declined")),
            to_state=ConnectionState.declined,
            action="Human declined connection.",
        ),
    ],
}


def advance_state(
    thread: dict,
    seeker_terms: ConnectionTerms,
    match_terms: ConnectionTerms,
    alignment_score: float,
    current_round: int,
    autonomy_level: str,
    agreement_threshold: float = 0.65,
) -> tuple[ConnectionState, str]:
    """Advance a thread state deterministically and return (new_state, reason)."""
    raw_state = thread.get("state", ConnectionState.open)
    state = raw_state if isinstance(raw_state, ConnectionState) else ConnectionState(str(raw_state))
    max_rounds = int(thread.get("max_rounds", 3))

    if match_terms.declined is True:
        return ConnectionState.declined, "Match agent declined the connection."

    if state == ConnectionState.awaiting_seeker_human_input:
        return ConnectionState.awaiting_seeker_human_input, "Awaiting seeker human input."

    if state == ConnectionState.awaiting_match_human_input:
        return ConnectionState.awaiting_match_human_input, "Awaiting match human input."

    if current_round >= max_rounds and state != ConnectionState.agreed:
        return ConnectionState.incompatible, "Maximum rounds reached before agreement."

    rules = TRANSITION_TABLE.get(state, [])
    for rule in rules:
        if rule.condition(
            thread=thread,
            seeker_terms=seeker_terms,
            match_terms=match_terms,
            alignment_score=alignment_score,
            current_round=current_round,
            max_rounds=max_rounds,
            autonomy_level=autonomy_level,
            agreement_threshold=agreement_threshold,
        ):
            new_state = rule.to_state
            if state == ConnectionState.agreed and new_state == ConnectionState.connected and autonomy_level != "full":
                return (
                    ConnectionState.awaiting_human_confirmation,
                    "Autonomy level requires human confirmation before connection.",
                )
            return new_state, rule.action

    return state, "No state transition conditions were met."
