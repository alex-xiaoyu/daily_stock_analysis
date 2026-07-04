# -*- coding: utf-8 -*-

from src.agent.tools.registry import ToolRegistry, ToolDefinition, ToolParameter


def _dummy_handler(**kwargs):
    return kwargs


def test_resolve_tool_name_strips_channel_suffix() -> None:
    reg = ToolRegistry()
    reg.register(
        ToolDefinition(
            name="get_hot_sectors",
            description="hot",
            parameters=[],
            handler=_dummy_handler,
        )
    )
    assert reg.resolve_tool_name("get_hot_sectors<|channel|>json") == "get_hot_sectors"
    assert reg.execute("get_hot_sectors<|channel|>json") == {}
