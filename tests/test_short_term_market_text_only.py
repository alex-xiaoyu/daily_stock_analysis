# -*- coding: utf-8 -*-

from unittest.mock import MagicMock, patch

from src.core.core_analysis_prompt import (
    build_market_only_review_addon,
    build_market_only_text_user_addon,
)
from src.services.short_term_chat_agent import (
    _build_user_message,
    _is_market_facts_ready,
    build_short_term_chat_system,
)


def _sample_facts() -> dict:
    return {
        "bar_date": "2026-06-02",
        "market_stats": {"total_amount": 18500, "up_count": 2100},
        "indices": [{"code": "000001.SH", "status": "ok", "current": 3400}],
        "emotion": {"phase": "climax"},
        "sector_top5": [{"name": "元件", "change_pct": 3.2}],
    }


def test_is_market_facts_ready() -> None:
    assert not _is_market_facts_ready(None)
    assert not _is_market_facts_ready({})
    assert _is_market_facts_ready(_sample_facts())


def test_build_market_only_review_addon_text_only() -> None:
    addon = build_market_only_review_addon(text_only=True)
    assert "禁止工具" in addon
    assert "get_market_facts" in addon
    assert "禁止" in addon and "调用" in addon


def test_build_short_term_chat_system_market_text_only() -> None:
    sys_prompt = build_short_term_chat_system(
        market_only=True, market_text_only=True
    )
    assert "禁止" in sys_prompt and "工具" in sys_prompt
    assert "大盘分析第一步（强制）" not in sys_prompt


def test_build_user_message_market_text_only() -> None:
    snapshot = {
        "effective_trading_date": "2026-06-02",
        "market_bar_date": "2026-06-02",
        "market_facts": _sample_facts(),
        "summary_line": "有效交易日: 2026-06-02",
    }
    msg = _build_user_message(
        "请做今日极致复盘（仅大盘八节，不要荐股）",
        snapshot=snapshot,
        is_first_turn=True,
        deep_market=True,
        market_text_only=True,
    )
    assert "无工具模式" in msg
    assert "禁止" in msg and "工具" in msg
    assert "market_facts" in msg


def test_run_short_term_chat_deep_market_calls_prefetch(monkeypatch) -> None:
    """deep_market 分支须能调用模块级 ensure_short_term_market_cache（无 UnboundLocalError）。"""
    from src.services.short_term_chat_agent import run_short_term_chat

    mock_ensure = MagicMock(return_value=({"bar_date": "2026-06-02"}, "cache"))
    mock_snapshot = {
        "effective_trading_date": "2026-06-02",
        "market_bar_date": "2026-06-02",
        "market_facts": _sample_facts(),
        "summary_line": "x",
    }
    monkeypatch.setattr(
        "src.services.short_term_chat_agent.ensure_short_term_market_cache",
        mock_ensure,
    )
    monkeypatch.setattr(
        "src.services.short_term_chat_agent.build_short_term_chat_memory_snapshot",
        lambda **_k: mock_snapshot,
    )
    monkeypatch.setattr(
        "src.services.short_term_chat_agent._run_market_only_text",
        lambda **_k: MagicMock(
            success=True,
            content="### 一、客观数据\n" + ("x" * 2000),
            tool_calls_log=[],
            total_steps=1,
            total_tokens=0,
            provider="test",
            models_used=[],
            finish_reason="stop",
            messages=[],
            error=None,
        ),
    )
    monkeypatch.setattr(
        "src.services.short_term_chat_agent._build_market_external_review_block",
        lambda *_a, **_k: "【外部复盘检索 · 2026-06-02】status=empty\n\n",
    )
    monkeypatch.setattr(
        "src.agent.conversation.conversation_manager.get_history",
        lambda _sid: [],
    )
    monkeypatch.setattr(
        "src.agent.conversation.conversation_manager.add_message",
        lambda *_a, **_k: None,
    )

    cfg = MagicMock()
    cfg.short_term_llm_temperature = 0.4
    cfg.short_term_market_text_only_enabled = True
    cfg.short_term_market_prefetch_external_review = False
    cfg.short_term_market_text_timeout_s = 480
    cfg.short_term_agent_max_steps = 6
    cfg.short_term_agent_timeout_s = 120
    cfg.short_term_agent_max_tokens = 8192
    cfg.short_term_assistant_validate_retry = False

    with patch("src.services.short_term_chat_agent.LLMToolAdapter"):
        result = run_short_term_chat(
            "请做今日极致复盘（仅大盘八节，不要荐股）",
            config=cfg,
        )
    mock_ensure.assert_called_once()
    assert result.success or result.content
