from unittest.mock import patch

from app.negotiation_engine.tools.executor import ToolExecutor
from app.negotiation_engine.tools.registry import ToolRegistry


def test_executor_returns_tool_result_on_success():
    reg = ToolRegistry()
    reg.register("add", lambda a, b: a + b, "Adds two numbers")
    exe = ToolExecutor(reg)

    with patch("app.negotiation_engine.tools.executor.log_event") as mock_log_event:
        result = exe.execute("add", a=2, b=3)

    assert result.success is True
    assert result.data == 5
    assert result.tool_name == "add"
    assert result.trace_id is not None
    assert result.latency_ms >= 0
    mock_log_event.assert_called_once()


def test_executor_returns_failure_on_missing_tool():
    reg = ToolRegistry()
    exe = ToolExecutor(reg)

    with patch("app.negotiation_engine.tools.executor.log_event") as mock_log_event:
        result = exe.execute("nonexistent")

    assert result.success is False
    assert result.error_code == "TOOL_NOT_FOUND"
    mock_log_event.assert_called_once()


def test_executor_returns_failure_on_tool_exception():
    reg = ToolRegistry()

    def exploding_tool():
        raise ValueError("Something went wrong")

    reg.register("bomb", exploding_tool, "Explodes")
    exe = ToolExecutor(reg)

    with patch("app.negotiation_engine.tools.executor.log_event") as mock_log_event:
        result = exe.execute("bomb")

    assert result.success is False
    assert result.error_code == "TOOL_EXCEPTION"
    assert "Something went wrong" in result.error_message
    mock_log_event.assert_called_once()
