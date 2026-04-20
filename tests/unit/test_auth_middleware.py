from types import SimpleNamespace

from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


class _FakeSupabaseClient:
    def __init__(self, user_id: str):
        self.auth = SimpleNamespace(get_user=lambda token: SimpleNamespace(user=SimpleNamespace(id=user_id)))


def test_health_no_auth_required():
    response = client.get("/health")
    assert response.status_code == 200


def test_ping_no_auth_returns_401():
    response = client.get("/api/v1/negotiation/ping")
    assert response.status_code == 401


def test_ping_invalid_token_returns_401(monkeypatch):
    def _boom():
        raise RuntimeError("invalid")

    monkeypatch.setattr("app.middleware.auth._get_supabase_client", _boom)

    response = client.get(
        "/api/v1/negotiation/ping",
        headers={"Authorization": "Bearer not-a-real-token"},
    )
    assert response.status_code == 401


def test_ping_valid_token_returns_owner_id(monkeypatch):
    monkeypatch.setattr(
        "app.middleware.auth._get_supabase_client",
        lambda: _FakeSupabaseClient(user_id="00000000-0000-0000-0000-000000000123"),
    )

    response = client.get(
        "/api/v1/negotiation/ping",
        headers={"Authorization": "Bearer valid-token"},
    )
    assert response.status_code == 200
    assert response.json() == {
        "pong": True,
        "owner_id": "00000000-0000-0000-0000-000000000123",
    }


def test_cors_preflight_allows_local_next_dev_ports():
    response = client.options(
        "/api/v1/negotiation/profiles",
        headers={
            "Origin": "http://localhost:3003",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "authorization,content-type",
        },
    )

    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == "http://localhost:3003"
