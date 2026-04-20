"""Unit tests for Anthropic client initialization safety and startup warming."""

from __future__ import annotations

import asyncio
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

from app import main as main_module
from app.negotiation_engine import term_extractor
from app.negotiation_engine.agents import match_agent, seeker_agent


@pytest.mark.parametrize(
    ("module_under_test", "module_name"),
    [
        (seeker_agent, "seeker_agent"),
        (match_agent, "match_agent"),
        (term_extractor, "term_extractor"),
    ],
)
def test_client_initialized_once_under_concurrent_calls(monkeypatch, module_under_test, module_name):
    """Concurrent callers should all observe the same singleton client instance."""

    creation_count = 0
    creation_lock = threading.Lock()
    start_gate = threading.Barrier(21)

    class FakeAnthropic:
        """Slow fake client that makes the lazy-init race visible under contention."""

        def __init__(self, api_key: str | None = None):
            """Count constructor calls so the test can detect duplicate singleton creation."""

            nonlocal creation_count
            with creation_lock:
                creation_count += 1
            time.sleep(0.02)
            self.api_key = api_key

    def build_client() -> object:
        """Release all worker threads together and return the module's singleton client."""

        start_gate.wait()
        return module_under_test._get_anthropic_client()

    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-api-key")
    monkeypatch.setitem(sys.modules, "anthropic", SimpleNamespace(Anthropic=FakeAnthropic))
    monkeypatch.setattr(module_under_test, "anthropic_client", None)

    with ThreadPoolExecutor(max_workers=20) as pool:
        futures = [pool.submit(build_client) for _ in range(20)]
        start_gate.wait()
        clients = [future.result(timeout=5) for future in futures]

    assert creation_count == 1, f"{module_name} should create exactly one Anthropic client"
    assert len({id(client) for client in clients}) == 1


def test_startup_eager_init_calls_all_three_modules(monkeypatch):
    """FastAPI startup should warm every negotiation-engine Anthropic client singleton."""

    seeker_init = MagicMock(name="seeker_init")
    match_init = MagicMock(name="match_init")
    extractor_init = MagicMock(name="extractor_init")

    async def no_op_sweep() -> None:
        """Prevent the expiry background loop from doing work during the startup test."""

        await asyncio.sleep(0)

    monkeypatch.setattr("app.negotiation_engine.agents.seeker_agent._get_anthropic_client", seeker_init)
    monkeypatch.setattr("app.negotiation_engine.agents.match_agent._get_anthropic_client", match_init)
    monkeypatch.setattr("app.negotiation_engine.term_extractor._get_anthropic_client", extractor_init)
    monkeypatch.setattr(main_module, "register_all_tools", MagicMock())
    monkeypatch.setattr(main_module, "warm_runtime_config_cache", MagicMock())
    monkeypatch.setattr(main_module, "set_loop", MagicMock())
    monkeypatch.setattr(main_module, "_sweep_expired_threads_loop", no_op_sweep)

    with TestClient(main_module.app):
        pass

    seeker_init.assert_called_once_with()
    match_init.assert_called_once_with()
    extractor_init.assert_called_once_with()


def test_startup_logs_warning_when_anthropic_api_key_missing(monkeypatch):
    """Startup should emit a warning when eager initialization is attempted without an API key."""

    async def no_op_sweep() -> None:
        """Prevent the expiry background loop from doing work during the startup test."""

        await asyncio.sleep(0)

    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setattr("app.negotiation_engine.agents.seeker_agent._get_anthropic_client", MagicMock())
    monkeypatch.setattr("app.negotiation_engine.agents.match_agent._get_anthropic_client", MagicMock())
    monkeypatch.setattr("app.negotiation_engine.term_extractor._get_anthropic_client", MagicMock())
    monkeypatch.setattr(main_module, "register_all_tools", MagicMock())
    monkeypatch.setattr(main_module, "warm_runtime_config_cache", MagicMock())
    monkeypatch.setattr(main_module, "set_loop", MagicMock())
    monkeypatch.setattr(main_module, "_sweep_expired_threads_loop", no_op_sweep)
    warning_logger = MagicMock()
    monkeypatch.setattr(main_module, "_logger", warning_logger)

    with TestClient(main_module.app):
        pass

    warning_logger.warning.assert_called_once()
