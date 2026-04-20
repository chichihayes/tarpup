import importlib
import dotenv
import sqlalchemy


def test_db_base_loads_dotenv_before_reading_database_url(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)

    import app.db.base as db_base

    calls: list[str] = []

    def fake_load_dotenv(*args, **kwargs):
        calls.append("called")
        monkeypatch.setenv("DATABASE_URL", "postgresql://example:test@localhost:6543/postgres")
        return True

    monkeypatch.setattr(dotenv, "load_dotenv", fake_load_dotenv)

    reloaded = importlib.reload(db_base)

    assert calls == ["called"]
    assert reloaded.SessionLocal is not None


def test_db_base_enables_pool_health_checks_for_runtime_connections(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql://example:test@localhost:6543/postgres")

    import app.db.base as db_base

    captured: dict[str, object] = {}

    def fake_create_engine(url, **kwargs):
        captured["url"] = url
        captured["kwargs"] = kwargs
        return object()

    monkeypatch.setattr(sqlalchemy, "create_engine", fake_create_engine)

    reloaded = importlib.reload(db_base)

    assert captured["url"] == "postgresql://example:test@localhost:6543/postgres"
    assert captured["kwargs"]["pool_pre_ping"] is True
    assert captured["kwargs"]["pool_recycle"] == 300
    assert reloaded.SessionLocal is not None
