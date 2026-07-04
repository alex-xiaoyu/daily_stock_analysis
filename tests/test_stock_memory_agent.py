# -*- coding: utf-8 -*-
"""跟踪复盘 Agent 模式。"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from src.agent.runner import RunLoopResult
from src.agent.tools.registry import ToolRegistry
from src.services.stock_memory_agent import (
    STOCK_MEMORY_AGENT_TOOL_NAMES,
    build_stock_memory_agent_registry,
    run_stock_memory_agent_review,
)


def test_build_stock_memory_agent_registry_subset():
    from src.agent.tools.data_tools import get_realtime_quote_tool

    full = ToolRegistry()
    full.register(get_realtime_quote_tool)
    with patch("src.services.stock_memory_agent.get_tool_registry", return_value=full):
        subset = build_stock_memory_agent_registry()
    assert "get_realtime_quote" in subset.list_names()


@patch("src.services.stock_memory_agent.run_agent_loop")
@patch("src.services.stock_memory_agent.LLMToolAdapter")
def test_run_stock_memory_agent_review_returns_content(mock_llm_cls, mock_loop):
    mock_llm_cls.return_value = MagicMock()
    mock_loop.return_value = RunLoopResult(
        success=True,
        content="### 复盘\n数据完整。",
        total_steps=2,
    )

    facts = {
        "code": "600519",
        "name": "贵州茅台",
        "system_verdict": "correct",
        "system_verdict_label": "正确",
    }
    cfg = MagicMock()
    cfg.stock_memory_agent_max_steps = 4
    cfg.stock_memory_agent_timeout_s = 60

    text = run_stock_memory_agent_review(facts, config=cfg)
    assert text and "复盘" in text
    mock_loop.assert_called_once()
