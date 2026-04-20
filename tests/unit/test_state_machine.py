from app.negotiation_engine.models import ConnectionState, ConnectionTerms
from app.negotiation_engine.state_machine import advance_state


def make_terms(interest=None, declined=False, avail=None):
    return ConnectionTerms(
        message_type="response",
        interest_confirmed=interest,
        declined=declined,
        availability_shared=avail or [],
        location_shared=None,
        skill_level_shared=None,
        questions_asked=[],
    )


def test_match_decline_always_transitions_to_declined():
    state, _ = advance_state(
        thread={"state": "match_responding"},
        seeker_terms=make_terms(interest=True),
        match_terms=make_terms(declined=True),
        alignment_score=0.80,
        current_round=1,
        autonomy_level="supervised",
    )
    assert state == ConnectionState.declined


def test_high_score_and_both_confirmed_transitions_to_agreed():
    state, _ = advance_state(
        thread={"state": "aligning"},
        seeker_terms=make_terms(interest=True),
        match_terms=make_terms(interest=True),
        alignment_score=0.75,
        current_round=2,
        autonomy_level="supervised",
    )
    assert state == ConnectionState.agreed


def test_supervised_mode_goes_to_awaiting_not_connected():
    state, _ = advance_state(
        thread={"state": "agreed"},
        seeker_terms=make_terms(interest=True),
        match_terms=make_terms(interest=True),
        alignment_score=0.80,
        current_round=2,
        autonomy_level="supervised",
    )
    assert state == ConnectionState.awaiting_human_confirmation


def test_full_autonomy_goes_directly_to_connected():
    state, _ = advance_state(
        thread={"state": "agreed"},
        seeker_terms=make_terms(interest=True),
        match_terms=make_terms(interest=True),
        alignment_score=0.80,
        current_round=2,
        autonomy_level="full",
    )
    assert state == ConnectionState.connected


def test_max_rounds_without_agreement_transitions_to_incompatible():
    state, _ = advance_state(
        thread={"state": "aligning", "max_rounds": 3},
        seeker_terms=make_terms(interest=True),
        match_terms=make_terms(interest=None),
        alignment_score=0.45,
        current_round=3,
        autonomy_level="supervised",
    )
    assert state == ConnectionState.incompatible


def test_open_transitions_to_seeker_introducing():
    state, _ = advance_state(
        thread={"state": "open"},
        seeker_terms=make_terms(),
        match_terms=make_terms(),
        alignment_score=0.0,
        current_round=0,
        autonomy_level="supervised",
    )
    assert state == ConnectionState.seeker_introducing


def test_seeker_introducing_transitions_to_match_responding():
    state, _ = advance_state(
        thread={"state": "seeker_introducing"},
        seeker_terms=make_terms(),
        match_terms=make_terms(),
        alignment_score=0.0,
        current_round=1,
        autonomy_level="supervised",
    )
    assert state == ConnectionState.match_responding


def test_match_interest_transitions_to_aligning():
    state, _ = advance_state(
        thread={"state": "match_responding"},
        seeker_terms=make_terms(),
        match_terms=make_terms(interest=True),
        alignment_score=0.1,
        current_round=1,
        autonomy_level="supervised",
    )
    assert state == ConnectionState.aligning


def test_match_responding_with_null_interest_transitions_to_aligning():
    state, reason = advance_state(
        thread={"state": "match_responding"},
        seeker_terms=make_terms(),
        match_terms=make_terms(interest=None, declined=False),
        alignment_score=0.1,
        current_round=1,
        autonomy_level="supervised",
    )
    assert state == ConnectionState.aligning
    assert reason == "Match response ambiguous; advancing optimistically to alignment."


def test_aligning_with_either_decline_transitions_to_declined():
    state, _ = advance_state(
        thread={"state": "aligning"},
        seeker_terms=make_terms(declined=True),
        match_terms=make_terms(interest=True),
        alignment_score=0.5,
        current_round=2,
        autonomy_level="supervised",
    )
    assert state == ConnectionState.declined


def test_awaiting_human_confirm_transitions_to_connected():
    state, _ = advance_state(
        thread={"state": "awaiting_human_confirmation", "human_confirmed": True},
        seeker_terms=make_terms(),
        match_terms=make_terms(),
        alignment_score=0.0,
        current_round=2,
        autonomy_level="supervised",
    )
    assert state == ConnectionState.connected


def test_awaiting_human_decline_transitions_to_declined():
    state, _ = advance_state(
        thread={"state": "awaiting_human_confirmation", "human_declined": True},
        seeker_terms=make_terms(),
        match_terms=make_terms(),
        alignment_score=0.0,
        current_round=2,
        autonomy_level="supervised",
    )
    assert state == ConnectionState.declined


def test_awaiting_seeker_human_input_remains_paused():
    state, reason = advance_state(
        thread={"state": "awaiting_seeker_human_input"},
        seeker_terms=make_terms(),
        match_terms=make_terms(),
        alignment_score=0.0,
        current_round=2,
        autonomy_level="supervised",
    )
    assert state == ConnectionState.awaiting_seeker_human_input
    assert reason == "Awaiting seeker human input."


def test_awaiting_match_human_input_remains_paused():
    state, reason = advance_state(
        thread={"state": "awaiting_match_human_input"},
        seeker_terms=make_terms(),
        match_terms=make_terms(),
        alignment_score=0.0,
        current_round=2,
        autonomy_level="supervised",
    )
    assert state == ConnectionState.awaiting_match_human_input
    assert reason == "Awaiting match human input."
