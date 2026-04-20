from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


def test_negotiation_ping_requires_auth():
    response = client.get("/api/v1/negotiation/ping")
    assert response.status_code == 401
