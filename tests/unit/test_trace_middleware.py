from unittest.mock import MagicMock

from fastapi.testclient import TestClient

from app.api.negotiation import get_db
from app.main import app


class _FakeSupabaseClient:
    def __init__(self, user_id: str = "00000000-0000-0000-0000-000000000001"):
        self.auth = MagicMock()
        self.auth.get_user.return_value = MagicMock(user=MagicMock(id=user_id))


def _auth_headers() -> dict[str, str]:
    return {"Authorization": "Bearer fake-test-token"}


def test_health_response_includes_trace_header():
    client = TestClient(app)
    response = client.get("/health")
    assert response.status_code == 200
    assert response.headers.get("X-Trace-Id")


def test_profile_create_response_includes_trace_header(monkeypatch):
    monkeypatch.setattr("app.middleware.auth._get_supabase_client", _FakeSupabaseClient)
    fake_db = MagicMock()
    fake_profile = MagicMock(
        id="profile-1",
        activity_category="other",
        completeness_score=0.0,
        autonomy_level="supervised",
    )
    fake_db.refresh.side_effect = lambda profile: setattr(profile, "id", "profile-1")

    def override_get_db():
        yield fake_db

    app.dependency_overrides[get_db] = override_get_db
    client = TestClient(app)
    response = client.post("/api/v1/negotiation/profiles", headers=_auth_headers())
    app.dependency_overrides.clear()

    assert response.status_code == 201
    assert response.headers.get("X-Trace-Id")
