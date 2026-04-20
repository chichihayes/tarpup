import structlog

from app.negotiation_engine.events import REQUIRED_EVENT_TYPES, log_event


def test_required_event_catalog_has_all_24_events():
    expected = {
        "profile_created",
        "profile_updated",
        "extraction_completed",
        "profile_confirmed",
        "listing_created",
        "search_run",
        "thread_created",
        "negotiation_round_started",
        "tool_called",
        "seeker_message_generated",
        "match_message_generated",
        "terms_extracted",
        "alignment_scored",
        "state_transitioned",
        "privacy_gate_event",
        "negotiation_round_completed",
        "thread_connected",
        "thread_declined",
        "thread_incompatible",
        "thread_advance_failed",
        "match_generate_retry_exhausted",
        "contact_revealed",
        "term_extraction_failed",
        "round_adjudicated",
    }
    assert set(REQUIRED_EVENT_TYPES) == expected
    assert len(REQUIRED_EVENT_TYPES) == 24


def test_log_event_adds_required_metadata(monkeypatch):
    captured = {}

    class _Logger:
        def info(self, event_name, **kwargs):
            captured["event_name"] = event_name
            captured["kwargs"] = kwargs

    monkeypatch.setattr("app.negotiation_engine.events._logger", _Logger())

    log_event("profile_created", {"profile_id": "p1"})

    assert captured["event_name"] == "profile_created"
    assert captured["kwargs"]["event_type"] == "profile_created"
    assert captured["kwargs"]["owner_id"] == "system"
    assert "created_at" in captured["kwargs"]


def test_log_event_includes_bound_trace_id(monkeypatch):
    captured = {}

    class _Logger:
        def info(self, event_name, **kwargs):
            captured["kwargs"] = kwargs

    monkeypatch.setattr("app.negotiation_engine.events._logger", _Logger())

    with structlog.contextvars.bound_contextvars(trace_id="trace-xyz"):
        log_event("profile_created", {"profile_id": "p1"})

    assert captured["kwargs"]["trace_id"] == "trace-xyz"
