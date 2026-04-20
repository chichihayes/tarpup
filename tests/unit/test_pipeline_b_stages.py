from dataclasses import dataclass
from types import SimpleNamespace
import uuid

from app.db.models import ConnectionMessage
from app.negotiation_engine.models import ConnectionState
from app.negotiation_engine.pipelines.negotiation.filters import round_limit_guard
from unittest.mock import patch

from app.negotiation_engine.pipelines.negotiation.stages import (
    _build_history_window,
    stage_alignment_score,
    stage_context_assembly,
    stage_human_input_pause,
    stage_log_event,
    stage_match_generate,
    stage_match_term_extract,
    stage_privacy_filter,
    stage_round_adjudication,
    stage_seeker_generate,
    stage_seeker_term_extract,
    stage_thread_advance,
)


@dataclass
class _Result:
    success: bool
    tool_name: str
    data: dict | None
    error_code: str | None = None
    error_message: str | None = None
    latency_ms: int = 0


class _FakeExecutor:
    def __init__(self):
        self.calls = []

    def execute(self, name: str, **kwargs):
        self.calls.append((name, kwargs))
        return _Result(
            success=True,
            tool_name=name,
            data={
                "new_state": ConnectionState.aligning.value,
                "reason": "ok",
                "requires_human_confirmation": False,
            },
        )


class _RetryExecutor:
    def __init__(self):
        self.calls = 0

    def execute(self, name: str, **kwargs):  # noqa: ARG002
        self.calls += 1
        if self.calls == 1:
            return _Result(success=False, tool_name=name, data=None, error_message="boom")
        return _Result(success=True, tool_name=name, data={"agent_message": "hello", "message_type": "response"})


class _AlwaysFailExecutor:
    def execute(self, name: str, **kwargs):  # noqa: ARG002
        return _Result(success=False, tool_name=name, data=None, error_message="still failing")


class _FakeDbSession:
    def __init__(self, query_rows=None):
        self.added = []
        self.query_rows = query_rows or []

    def add(self, obj):
        self.added.append(obj)

    def flush(self):
        for obj in self.added:
            if getattr(obj, "id", None) is None:
                obj.id = uuid.uuid4()

    class _Nested:
        def __enter__(self_inner):
            return self_inner

        def __exit__(self_inner, exc_type, exc, tb):
            return False

    def begin_nested(self):
        return self._Nested()

    class _Query:
        def __init__(self, rows):
            self.rows = rows

        def filter(self, *args, **kwargs):  # noqa: ARG002
            return self

        def all(self):
            return self.rows

    def query(self, model):  # noqa: ARG002
        return self._Query(self.query_rows)


class _FailThreadAdvanceExecutor:
    def __init__(self):
        self.calls = []

    def execute(self, name: str, **kwargs):
        self.calls.append((name, kwargs))
        return _Result(success=False, tool_name=name, data=None, error_message="advance blew up")


def test_stage_thread_advance_maps_open_to_match_responding_for_round_resolution():
    executor = _FakeExecutor()
    context = {
        "thread": {
            "id": "thread-1",
            "state": ConnectionState.open.value,
            "max_rounds": 3,
            "autonomy_level": "supervised",
        },
        "current_round": 1,
        "alignment_score": 0.66,
        "seeker_terms": {"message_type": "introduction", "declined": False},
        "match_terms": {"message_type": "response", "declined": False},
    }

    out = stage_thread_advance(context, executor)

    assert out["new_state"] == ConnectionState.aligning.value
    call_name, kwargs = executor.calls[0]
    assert call_name == "thread_advance"
    assert kwargs["thread"]["state"] == ConnectionState.match_responding.value


def test_stage_seeker_generate_retries_once_then_succeeds():
    context = {
        "profile": {"owner_id": "owner-1"},
        "listing": {"id": "listing-1"},
        "thread": {"id": "thread-1", "state": ConnectionState.open.value},
        "current_round": 1,
        "thread_history": [],
    }
    out = stage_seeker_generate(context, _RetryExecutor())
    assert out["seeker_message"] == "hello"
    assert out.get("halt") is None


def test_stage_seeker_generate_sets_error_after_retry_exhausted():
    context = {
        "profile": {"owner_id": "owner-1"},
        "listing": {"id": "listing-1"},
        "thread": {"id": "thread-1", "state": ConnectionState.open.value},
        "current_round": 1,
        "thread_history": [],
    }
    out = stage_seeker_generate(context, _AlwaysFailExecutor())
    assert out["halt"] is True
    assert out["error_code"] == "SEEKER_GENERATE_RETRY_EXHAUSTED"


def test_stage_match_generate_succeeds_on_retry():
    context = {
        "listing": {"id": "listing-1", "owner_id": "match-owner"},
        "thread": {"id": "thread-1", "state": ConnectionState.open.value},
        "current_round": 1,
        "thread_history": [],
        "seeker_message": "Want to play this weekend?",
    }

    out = stage_match_generate(context, _RetryExecutor())

    assert out["match_message"] == "hello"
    assert out.get("halt") is None
    assert out["match_generate_retry_used"] is True


def test_stage_match_generate_halts_on_retry_exhaustion():
    context = {
        "db": _FakeDbSession(),
        "listing": {"id": "listing-1", "owner_id": "match-owner"},
        "thread": {"id": "thread-1", "state": ConnectionState.open.value},
        "current_round": 1,
        "thread_history": [],
        "seeker_message": "Want to play this weekend?",
    }

    out = stage_match_generate(context, _AlwaysFailExecutor())

    assert out["halt"] is True
    assert out["error_code"] == "MATCH_GENERATE_RETRY_EXHAUSTED"
    assert out["error"] == "still failing"


def test_stage_match_generate_passes_current_round_to_tool():
    executor = _FakeExecutor()
    context = {
        "listing": {"id": "listing-1", "owner_id": "match-owner"},
        "thread": {"id": "thread-1", "state": ConnectionState.open.value},
        "current_round": 3,
        "thread_history": [],
        "seeker_message": "Want to play this weekend?",
    }

    stage_match_generate(context, executor)

    call_name, kwargs = executor.calls[0]
    assert call_name == "match_agent_generate"
    assert kwargs["round_number"] == 3


def test_stage_round_adjudication_fallback_on_tool_failure():
    context = {
        "db": _FakeDbSession(),
        "thread_id": "thread-1",
        "current_round": 2,
        "seeker_terms": {
            "message_type": "question",
            "questions_asked": ["Would Thursday at 9pm work for you?"],
        },
        "match_terms": {"message_type": "response", "questions_asked": []},
        "seeker_message": "Would Thursday at 9pm work for you?",
        "match_message": "I am interested.",
    }

    with patch(
        "app.negotiation_engine.pipelines.negotiation.stages.get_runtime_config_value",
        return_value=True,
    ):
        out = stage_round_adjudication(context, _AlwaysFailExecutor())

    assert out["adjudication_result"]["should_pause"] is True
    assert out["adjudication_result"]["fallback"] is True


def test_stage_human_input_pause_reads_adjudication_result():
    context = {
        "adjudication_result": {
            "should_pause": True,
            "pause_role": "match_human",
            "user_question_rewrite": "The user is asking if Thursday at 9pm works for you.",
            "adjudication_reason": "The exact requested time is not explicitly confirmed.",
            "confidence": 0.88,
        },
    }

    with patch(
        "app.negotiation_engine.pipelines.negotiation.stages.get_runtime_config_value",
        return_value=True,
    ):
        out = stage_human_input_pause(context, executor=None)

    assert out["requires_human_input"] is True
    assert out["awaiting_human_role"] == "match_human"
    assert out["pending_question_text"] == "The user is asking if Thursday at 9pm works for you."
    assert out["new_state"] == ConnectionState.awaiting_match_human_input.value


def test_stage_round_adjudication_emits_round_adjudicated_event():
    context = {
        "db": _FakeDbSession(),
        "profile": {"owner_id": "owner-1"},
        "thread": {"id": "thread-1", "state": ConnectionState.aligning.value},
        "thread_id": "thread-1",
        "current_round": 2,
        "profile_row": None,
        "listing_row": None,
        "seeker_terms": {"message_type": "question", "questions_asked": ["Would Thursday at 9pm work for you?"]},
        "match_terms": {"message_type": "response", "questions_asked": []},
        "seeker_message": "Would Thursday at 9pm work for you?",
        "match_message": "I am interested.",
        "thread_history": [],
    }

    class _AdjudicationExecutor:
        def execute(self, name: str, **kwargs):  # noqa: ARG002
            return _Result(
                success=True,
                tool_name=name,
                data={
                    "should_pause": True,
                    "pause_role": "match_human",
                    "user_question_rewrite": "The user is asking if Thursday at 9pm works for you.",
                    "adjudication_reason": "The exact requested time is not explicitly confirmed.",
                    "confidence": 0.88,
                },
            )

    with patch(
        "app.negotiation_engine.pipelines.negotiation.stages.get_runtime_config_value",
        return_value=True,
    ), patch("app.negotiation_engine.pipelines.negotiation.stages.log_event") as mock_log_event:
        stage_round_adjudication(context, _AdjudicationExecutor())

    emitted_event_names = [call.args[0] for call in mock_log_event.call_args_list]
    assert "round_adjudicated" in emitted_event_names


def test_context_assembly_labels_human_reply_messages():
    history_row = SimpleNamespace(
        role="seeker_human",
        message_type="response",
        content="Sunday mornings work for me.",
        created_at=None,
    )
    db = _FakeDbSession(query_rows=[history_row])
    thread_id = uuid.uuid4()
    profile_id = uuid.uuid4()
    listing_id = uuid.uuid4()
    owner_id = uuid.uuid4()
    context = {
        "db": db,
        "thread_row": SimpleNamespace(
            id=thread_id,
            state=ConnectionState.awaiting_seeker_human_input.value,
            max_rounds=3,
            current_round=2,
            pending_question_text="Would Sunday mornings work for you?",
        ),
        "profile_row": SimpleNamespace(
            id=profile_id,
            owner_id=owner_id,
            activity="5-a-side football",
            activity_category="sports",
            intent="find a partner",
            skill_level_self="intermediate",
            skill_level_wanted="intermediate",
            availability=["weekends"],
            location="Houston",
            location_type="in_person",
            vibe="social",
            notes="Weekend mornings are best.",
            autonomy_level="supervised",
        ),
        "listing_row": SimpleNamespace(
            id=listing_id,
            owner_id=uuid.uuid4(),
            activity="5-a-side football",
            activity_category="sports",
            skill_level="intermediate",
            availability=["weekends"],
            location="Houston",
            location_type="in_person",
            vibe="social",
            about="Casual weekend football.",
        ),
        "current_round": 2,
    }

    out = stage_context_assembly(context, executor=None)

    assert out["thread_history"][0]["context_label"] == "Direct human answer to prior agent question"
    assert out["thread_history"][0]["answers_question"] == "Would Sunday mornings work for you?"


def test_build_history_window_includes_round_labels():
    history_rows = [
        SimpleNamespace(
            role="seeker_agent",
            message_type="introduction",
            content="Want to play on Saturday?",
            round_number=1,
        ),
        SimpleNamespace(
            role="match_agent",
            message_type="response",
            content="Saturday morning works for me.",
            round_number=1,
        ),
    ]

    out = _build_history_window(history_rows, max_messages=8)

    assert out[0]["round"] == 1
    assert out[1]["round"] == 1


def test_build_history_window_labels_human_messages():
    history_rows = [
        SimpleNamespace(
            role="seeker_human",
            message_type="response",
            content="Sunday mornings work for me.",
            round_number=2,
        ),
    ]

    out = _build_history_window(history_rows, max_messages=8)

    assert out[0]["context_label"] == "Direct human answer to prior agent question"


def test_context_assembly_labels_agent_messages():
    history_row = SimpleNamespace(
        role="match_agent",
        message_type="response",
        content="Sunday mornings should work well.",
        created_at=None,
    )
    db = _FakeDbSession(query_rows=[history_row])
    thread_id = uuid.uuid4()
    profile_id = uuid.uuid4()
    listing_id = uuid.uuid4()
    owner_id = uuid.uuid4()
    context = {
        "db": db,
        "thread_row": SimpleNamespace(
            id=thread_id,
            state=ConnectionState.aligning.value,
            max_rounds=3,
            current_round=2,
            pending_question_text="Would Sunday mornings work for you?",
        ),
        "profile_row": SimpleNamespace(
            id=profile_id,
            owner_id=owner_id,
            activity="5-a-side football",
            activity_category="sports",
            intent="find a partner",
            skill_level_self="intermediate",
            skill_level_wanted="intermediate",
            availability=["weekends"],
            location="Houston",
            location_type="in_person",
            vibe="social",
            notes="Weekend mornings are best.",
            autonomy_level="supervised",
        ),
        "listing_row": SimpleNamespace(
            id=listing_id,
            owner_id=uuid.uuid4(),
            activity="5-a-side football",
            activity_category="sports",
            skill_level="intermediate",
            availability=["weekends"],
            location="Houston",
            location_type="in_person",
            vibe="social",
            about="Casual weekend football.",
        ),
        "current_round": 2,
    }

    out = stage_context_assembly(context, executor=None)

    assert out["thread_history"][0]["context_label"] == "Agent message"
    assert "answers_question" not in out["thread_history"][0]


def test_stage_alignment_score_marks_unavailable_on_tool_failure():
    class _FailAlignmentExecutor:
        def execute(self, name: str, **kwargs):  # noqa: ARG002
            return _Result(success=False, tool_name=name, data=None, error_message="embedding down")

    context = {
        "profile": {"owner_id": "owner-1"},
        "listing": {"id": "listing-1"},
        "thread": {"id": "thread-1"},
        "seeker_terms": {},
        "match_terms": {},
    }
    out = stage_alignment_score(context, _FailAlignmentExecutor())
    assert out["alignment_score"] == 0.0
    assert out["score_breakdown"]["unavailable"] is True


def test_stage_alignment_score_persists_score_confidence():
    class _AlignmentExecutor:
        def execute(self, name: str, **kwargs):  # noqa: ARG002
            return _Result(
                success=True,
                tool_name=name,
                data={
                    "alignment_score": 0.72,
                    "score_breakdown": {"activity_similarity": 0.8},
                    "score_confidence": 0.5,
                },
            )

    context = {
        "profile": {"owner_id": "owner-1"},
        "listing": {"id": "listing-1"},
        "thread": {"id": "thread-1"},
        "seeker_terms": {},
        "match_terms": {},
    }

    out = stage_alignment_score(context, _AlignmentExecutor())

    assert out["score_confidence"] == 0.5


def test_stage_seeker_term_extract_emits_failure_event_and_sets_safe_defaults():
    context = {
        "db": _FakeDbSession(),
        "profile": {"owner_id": "owner-1"},
        "thread": {"id": "thread-1"},
        "seeker_message": "Any message",
    }

    with patch("app.negotiation_engine.pipelines.negotiation.stages.log_event") as mock_log_event:
        out = stage_seeker_term_extract(context, _AlwaysFailExecutor())

    assert out["seeker_term_extraction_failed"] is True
    assert out["seeker_terms"]["declined"] is False
    assert out["seeker_terms"]["questions_asked"] == []
    assert out.get("halt") is None
    mock_log_event.assert_any_call(
        "term_extraction_failed",
        {
            "role": "seeker",
            "thread_id": "thread-1",
            "error": "still failing",
        },
        db=context["db"],
        level="warning",
    )


def test_stage_alignment_score_sets_extraction_incomplete_and_reduces_confidence():
    class _AlignmentExecutor:
        def execute(self, name: str, **kwargs):  # noqa: ARG002
            return _Result(
                success=True,
                tool_name=name,
                data={
                    "alignment_score": 0.72,
                    "score_breakdown": {"activity_similarity": 0.8},
                    "score_confidence": 1.0,
                },
            )

    context = {
        "profile": {"owner_id": "owner-1"},
        "listing": {"id": "listing-1"},
        "thread": {"id": "thread-1"},
        "seeker_terms": {},
        "match_terms": {},
        "seeker_term_extraction_failed": True,
        "match_term_extraction_failed": True,
    }

    out = stage_alignment_score(context, _AlignmentExecutor())

    assert out["extraction_incomplete"] is True
    assert out["score_confidence"] == 0.75


def test_pipeline_continues_after_match_term_extraction_failure():
    class _SoftFailureExecutor:
        def execute(self, name: str, **kwargs):  # noqa: ARG002
            return _Result(
                success=True,
                tool_name=name,
                data={
                    "message_type": "response",
                    "interest_confirmed": None,
                    "availability_shared": [],
                    "location_shared": None,
                    "skill_level_shared": None,
                    "questions_asked": [],
                    "declined": False,
                    "term_extraction_failed": True,
                },
            )

    class _AlignmentExecutor:
        def execute(self, name: str, **kwargs):  # noqa: ARG002
            return _Result(
                success=True,
                tool_name=name,
                data={
                    "alignment_score": 0.58,
                    "score_breakdown": {"activity_similarity": 0.8},
                    "score_confidence": 1.0,
                },
            )

    context = {
        "db": _FakeDbSession(),
        "profile": {"owner_id": "owner-1"},
        "listing": {"id": "listing-1", "owner_id": "match-owner"},
        "thread": {
            "id": "thread-1",
            "state": ConnectionState.aligning.value,
            "max_rounds": 3,
            "autonomy_level": "supervised",
        },
        "match_message": "Sounds good.",
        "seeker_terms": {"message_type": "response", "declined": False},
        "current_round": 2,
        "alignment_score": 0.0,
    }

    out = stage_match_term_extract(context, _SoftFailureExecutor())
    out = stage_alignment_score(out, _AlignmentExecutor())
    out = stage_thread_advance(out, _FakeExecutor())

    assert out["match_term_extraction_failed"] is True
    assert out["extraction_incomplete"] is True
    assert out["new_state"] == ConnectionState.aligning.value


def test_round_limit_guard_keeps_awaiting_human_confirmation():
    context = {
        "current_round": 3,
        "max_rounds": 3,
        "new_state": ConnectionState.awaiting_human_confirmation.value,
        "alignment_score": 0.92,
        "profile": {"owner_id": "owner-1"},
        "thread": {"id": "thread-1"},
    }

    out = round_limit_guard(context)

    assert out["new_state"] == ConnectionState.awaiting_human_confirmation.value


def test_stage_human_input_pause_waits_for_match_when_seeker_asks_question():
    context = {
        "thread": {"id": "thread-1"},
        "current_round": 1,
        "seeker_message": "Would weekday evenings work for you?",
        "match_message": "That sounds promising.",
        "seeker_message_type": "question",
        "match_message_type": "response",
        "seeker_terms": {"message_type": "question", "questions_asked": ["Would weekday evenings work for you?"]},
        "match_terms": {"message_type": "response", "questions_asked": []},
    }

    out = stage_human_input_pause(context, executor=None)

    assert out["requires_human_input"] is True
    assert out["awaiting_human_role"] == "match_human"
    assert out["new_state"] == ConnectionState.awaiting_match_human_input.value
    assert out["pending_question_text"] == "Would weekday evenings work for you?"


def test_stage_human_input_pause_prefers_match_question_when_both_agents_ask():
    context = {
        "thread": {"id": "thread-1"},
        "current_round": 2,
        "seeker_message": "What day works for you?",
        "match_message": "Would online be easier for you?",
        "seeker_message_type": "question",
        "match_message_type": "question",
        "seeker_terms": {"message_type": "question", "questions_asked": ["What day works for you?"]},
        "match_terms": {"message_type": "question", "questions_asked": ["Would online be easier for you?"]},
    }

    out = stage_human_input_pause(context, executor=None)

    assert out["requires_human_input"] is True
    assert out["awaiting_human_role"] == "seeker_human"
    assert out["new_state"] == ConnectionState.awaiting_seeker_human_input.value
    assert out["pending_question_text"] == "Would online be easier for you?"


def test_stage_human_input_pause_skips_when_match_already_declined():
    context = {
        "thread": {"id": "thread-1"},
        "profile": {"activity": "basketball"},
        "listing": {"activity": "table tennis"},
        "current_round": 1,
        "seeker_message": "Would you switch to basketball?",
        "match_message": "I'm focused on table tennis only.",
        "seeker_message_type": "question",
        "match_message_type": "response",
        "seeker_terms": {"message_type": "question", "questions_asked": ["Would you switch to basketball?"]},
        "match_terms": {"message_type": "declination", "questions_asked": [], "declined": False},
    }

    out = stage_human_input_pause(context, executor=None)

    assert out["requires_human_input"] is False
    assert out["awaiting_human_role"] is None
    assert out["pending_question_text"] is None
    assert "new_state" not in out


def test_stage_thread_advance_allows_executor_to_resolve_activity_mismatch():
    executor = _FakeExecutor()
    context = {
        "thread": {
            "id": "thread-1",
            "state": ConnectionState.aligning.value,
            "max_rounds": 3,
            "autonomy_level": "supervised",
        },
        "profile": {"activity": "basketball"},
        "listing": {"activity": "table tennis"},
        "current_round": 1,
        "alignment_score": 0.22,
        "seeker_terms": {"message_type": "question", "declined": False},
        "match_terms": {"message_type": "response", "declined": False},
    }

    out = stage_thread_advance(context, executor)

    assert out["new_state"] == ConnectionState.aligning.value
    call_name, kwargs = executor.calls[0]
    assert call_name == "thread_advance"
    assert kwargs["thread"]["state"] == ConnectionState.aligning.value


def test_stage_thread_advance_passes_score_confidence_to_tool():
    executor = _FakeExecutor()
    context = {
        "thread": {
            "id": "thread-1",
            "state": ConnectionState.aligning.value,
            "max_rounds": 3,
            "autonomy_level": "supervised",
        },
        "current_round": 2,
        "alignment_score": 0.68,
        "score_confidence": 0.5,
        "score_breakdown": {"activity_similarity": 0.8},
        "seeker_terms": {"message_type": "response", "declined": False},
        "match_terms": {"message_type": "response", "declined": False},
    }

    stage_thread_advance(context, executor)

    call_name, kwargs = executor.calls[0]
    assert call_name == "thread_advance"
    assert kwargs["thread"]["score_confidence"] == 0.5


def test_stage_thread_advance_marks_declination_without_declined_flag():
    executor = _FakeExecutor()
    context = {
        "thread": {
            "id": "thread-1",
            "state": ConnectionState.aligning.value,
            "max_rounds": 3,
            "autonomy_level": "supervised",
        },
        "profile": {"activity": "basketball"},
        "listing": {"activity": "basketball"},
        "current_round": 1,
        "alignment_score": 0.48,
        "seeker_terms": {"message_type": "question", "declined": False},
        "match_terms": {"message_type": "declination", "declined": False, "interest_confirmed": False},
    }

    out = stage_thread_advance(context, executor)

    assert out["new_state"] == ConnectionState.declined.value
    assert out["transition_reason"] == "Match agent declined the connection."
    assert executor.calls == []


def test_stage_thread_advance_halts_when_tool_fails():
    context = {
        "db": _FakeDbSession(),
        "profile": {"owner_id": "owner-1"},
        "thread": {
            "id": "thread-1",
            "state": ConnectionState.aligning.value,
            "max_rounds": 3,
            "autonomy_level": "supervised",
        },
        "current_round": 2,
        "alignment_score": 0.44,
        "seeker_terms": {"message_type": "response", "declined": False},
        "match_terms": {"message_type": "response", "declined": False},
    }

    out = stage_thread_advance(context, _FailThreadAdvanceExecutor())

    assert out["halt"] is True
    assert out["error_code"] == "THREAD_ADVANCE_FAILED"
    assert out["error"] == "advance blew up"


def test_stage_thread_advance_summarizes_incompatible_state_from_weak_dimensions():
    class _IncompatibleExecutor:
        def execute(self, name: str, **kwargs):  # noqa: ARG002
            return _Result(
                success=True,
                tool_name=name,
                data={
                    "new_state": ConnectionState.incompatible.value,
                    "reason": "Alignment stayed below threshold.",
                    "requires_human_confirmation": False,
                },
            )

    context = {
        "thread": {
            "id": "thread-1",
            "state": ConnectionState.aligning.value,
            "max_rounds": 3,
            "autonomy_level": "supervised",
        },
        "current_round": 3,
        "alignment_score": 0.31,
        "score_breakdown": {
            "availability_overlap": 0.2,
            "location_compatibility": 0.4,
            "activity_similarity": 0.81,
        },
        "seeker_terms": {"message_type": "response", "declined": False},
        "match_terms": {"message_type": "response", "declined": False},
    }

    out = stage_thread_advance(context, _IncompatibleExecutor())

    assert out["termination_reason_summary"] == "Your scheduling and location didn't align after three rounds."


def test_stage_thread_advance_uses_incompatible_summary_fallback_when_no_weak_dimensions():
    class _IncompatibleExecutor:
        def execute(self, name: str, **kwargs):  # noqa: ARG002
            return _Result(
                success=True,
                tool_name=name,
                data={
                    "new_state": ConnectionState.incompatible.value,
                    "reason": "Alignment stayed below threshold.",
                    "requires_human_confirmation": False,
                },
            )

    context = {
        "thread": {
            "id": "thread-1",
            "state": ConnectionState.aligning.value,
            "max_rounds": 3,
            "autonomy_level": "supervised",
        },
        "current_round": 3,
        "alignment_score": 0.48,
        "score_breakdown": {
            "availability_overlap": 0.7,
            "location_compatibility": 0.8,
        },
        "seeker_terms": {"message_type": "response", "declined": False},
        "match_terms": {"message_type": "response", "declined": False},
    }

    out = stage_thread_advance(context, _IncompatibleExecutor())

    assert out["termination_reason_summary"] == "Preferences didn't align after three rounds."


def test_stage_log_event_increments_round_counter_for_non_terminal_state():
    db = _FakeDbSession()
    thread_row = SimpleNamespace(
        id=uuid.uuid4(),
        seeker_id=uuid.uuid4(),
        state=ConnectionState.match_responding.value,
        current_round=1,
        alignment_score=None,
        agreed_terms=None,
        awaiting_human_role=None,
        pending_question_message_id=None,
        pending_question_text=None,
    )
    context = {
        "db": db,
        "thread_row": thread_row,
        "current_round": 1,
        "new_state": ConnectionState.aligning.value,
        "alignment_score": 0.61,
        "seeker_message": "Hi there",
        "match_message": "Sounds good",
        "seeker_terms": {"message_type": "response"},
        "match_terms": {"message_type": "response"},
    }

    out = stage_log_event(context, executor=None)

    assert thread_row.current_round == 2
    assert len(out["persisted_message_ids"]) == 2


def test_stage_log_event_sets_round_number_on_messages():
    db = _FakeDbSession()
    thread_row = SimpleNamespace(
        id=uuid.uuid4(),
        seeker_id=uuid.uuid4(),
        state=ConnectionState.match_responding.value,
        current_round=2,
        alignment_score=None,
        agreed_terms=None,
        awaiting_human_role=None,
        pending_question_message_id=None,
        pending_question_text=None,
        paused_at=None,
        pause_expires_at=None,
        termination_reason=None,
    )
    context = {
        "db": db,
        "thread_row": thread_row,
        "current_round": 2,
        "new_state": ConnectionState.aligning.value,
        "alignment_score": 0.61,
        "seeker_message": "Hi there",
        "match_message": "Sounds good",
        "seeker_terms": {"message_type": "response"},
        "match_terms": {"message_type": "response"},
    }

    stage_log_event(context, executor=None)

    persisted_messages = [obj for obj in db.added if isinstance(obj, ConnectionMessage)]
    assert len(persisted_messages) == 2
    assert persisted_messages[0].round_number == 2
    assert persisted_messages[1].round_number == 2


def test_stage_log_event_does_not_increment_on_terminal_state():
    db = _FakeDbSession()
    thread_row = SimpleNamespace(
        id=uuid.uuid4(),
        seeker_id=uuid.uuid4(),
        state=ConnectionState.aligning.value,
        current_round=2,
        alignment_score=None,
        agreed_terms=None,
        awaiting_human_role=None,
        pending_question_message_id=None,
        pending_question_text=None,
    )
    context = {
        "db": db,
        "thread_row": thread_row,
        "current_round": 2,
        "new_state": ConnectionState.declined.value,
        "alignment_score": 0.18,
        "seeker_message": "No worries",
        "match_message": "I'll pass",
        "seeker_terms": {"message_type": "response"},
        "match_terms": {"message_type": "declination", "declined": True},
    }

    stage_log_event(context, executor=None)

    assert thread_row.current_round == 2


def test_stage_log_event_persists_incompatible_termination_reason_summary():
    db = _FakeDbSession()
    thread_row = SimpleNamespace(
        id=uuid.uuid4(),
        seeker_id=uuid.uuid4(),
        state=ConnectionState.aligning.value,
        current_round=3,
        alignment_score=None,
        agreed_terms=None,
        awaiting_human_role=None,
        pending_question_message_id=None,
        pending_question_text=None,
        paused_at=None,
        pause_expires_at=None,
        termination_reason=None,
    )
    context = {
        "db": db,
        "thread_row": thread_row,
        "current_round": 3,
        "new_state": ConnectionState.incompatible.value,
        "alignment_score": 0.24,
        "termination_reason_summary": "Your scheduling and location didn't align after three rounds.",
        "seeker_message": "I can only do Saturday mornings.",
        "match_message": "I only play weekday evenings.",
        "seeker_terms": {"message_type": "response"},
        "match_terms": {"message_type": "response"},
    }

    stage_log_event(context, executor=None)

    assert thread_row.termination_reason == "Your scheduling and location didn't align after three rounds."


def test_stage_privacy_filter_skips_semantic_scan_when_config_disabled():
    context = {
        "thread_id": "thread-1",
        "seeker_message": "Sunday mornings work well for me.",
        "match_message": "Memorial Park would be great.",
    }

    with patch(
        "app.negotiation_engine.pipelines.negotiation.stages.get_runtime_config_value",
        return_value=False,
    ), patch(
        "app.negotiation_engine.pipelines.negotiation.stages.privacy_gate.semantic_scan"
    ) as mock_semantic_scan:
        out = stage_privacy_filter(context, executor=None)

    assert out["privacy_gate_passed"] is True
    mock_semantic_scan.assert_not_called()


def test_stage_privacy_filter_sets_flag_false_on_semantic_detection():
    context = {
        "thread_id": "thread-1",
        "seeker_message": "Reach me at five five five zero one two three.",
        "match_message": "Sunday still works for me.",
    }

    with patch(
        "app.negotiation_engine.pipelines.negotiation.stages.get_runtime_config_value",
        return_value=True,
    ), patch(
        "app.negotiation_engine.pipelines.negotiation.stages.privacy_gate.semantic_scan",
        side_effect=[
            ("[Message redacted: potential contact information detected]", True),
            ("Sunday still works for me.", False),
        ],
    ):
        out = stage_privacy_filter(context, executor=None)

    assert out["privacy_gate_passed"] is False
    assert out["seeker_message"] == "[Message redacted: potential contact information detected]"


def test_stage_privacy_filter_sets_flag_false_when_regex_filter_strips_message():
    context = {
        "thread_id": "thread-1",
        "seeker_message": "Email me at jordan@example.com",
        "match_message": "Sunday still works for me.",
    }

    with patch(
        "app.negotiation_engine.pipelines.negotiation.stages.get_runtime_config_value",
        return_value=False,
    ):
        out = stage_privacy_filter(context, executor=None)

    assert out["privacy_gate_passed"] is False
