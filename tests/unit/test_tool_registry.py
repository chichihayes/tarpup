import pytest

from app.negotiation_engine.tools.registry import ToolNotFoundError, ToolRegistry


def test_register_and_lookup():
    reg = ToolRegistry()
    reg.register("my_tool", lambda: "result", "A test tool")
    fn = reg.lookup("my_tool")
    assert fn() == "result"


def test_lookup_missing_raises():
    reg = ToolRegistry()
    with pytest.raises(ToolNotFoundError):
        reg.lookup("nonexistent_tool")


def test_list_tools_empty_on_init():
    reg = ToolRegistry()
    assert reg.list_tools() == []


def test_list_tools_returns_name_and_description():
    reg = ToolRegistry()
    reg.register("tool_a", lambda: None, "Tool A description")
    tools = reg.list_tools()
    assert len(tools) == 1
    assert tools[0]["name"] == "tool_a"
    assert tools[0]["description"] == "Tool A description"
