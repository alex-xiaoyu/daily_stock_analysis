# -*- coding: utf-8 -*-
"""跟踪复盘：可选 Agent 工具循环（补数 + 推理，不得改判 system_verdict）。"""

from __future__ import annotations

import json
import logging
from typing import Any, Dict, List, Optional

from src.agent.factory import get_tool_registry
from src.agent.llm_adapter import LLMToolAdapter
from src.agent.runner import run_agent_loop
from src.agent.tools.registry import ToolRegistry
from src.config import Config, get_config

logger = logging.getLogger(__name__)

# 跟踪复盘允许的工具（单股、低频）
STOCK_MEMORY_AGENT_TOOL_NAMES = frozenset(
    {
        "get_realtime_quote",
        "get_daily_history",
        "get_capital_flow",
        "get_chip_distribution",
        "search_stock_news",
        "get_stock_info",
        "get_market_indices",
    }
)

STOCK_MEMORY_AGENT_SYSTEM = """你是 A 股跟踪复盘助手。输入 JSON 含机器已算好的 system_verdict（对错判定），你不得修改或推翻该结论。

任务：
1. **优先**阅读 supplemental.skill_data（含 quote、fund_flow、html_pages 东财页面正文）；这些已是 Playwright 抓取的可见数据，勿重复索要用户已能在网页看到的信息。
2. 仅当 skill_data 与 html_pages 仍缺关键字段时，再调用工具补全（单只、勿重复无效调用）。
3. 列出仍缺失的重要字段（若有）。
4. 输出 Markdown 小节，必须包含：
   - **数据完整性**（已有/缺失/工具补全结果）
   - **昨日预测 vs 今日实际**（引用 facts，勿编造涨跌）
   - **错因诊断**（仅当 verdict 为 wrong/false_negative/false_positive 时展开）
   - **明日行动计划**（条件与价位表述，保守务实）
   - **风险提示**

禁止编造未在 facts 或工具结果中出现的数字。"""


def build_stock_memory_agent_registry() -> ToolRegistry:
    """从全局注册表复制跟踪复盘白名单工具。"""
    subset = ToolRegistry()
    full = get_tool_registry()
    for name in STOCK_MEMORY_AGENT_TOOL_NAMES:
        tool_def = full.get(name)
        if tool_def is not None:
            subset.register(tool_def)
        else:
            logger.warning("[StockMemory] Agent 工具未注册: %s", name)
    return subset


def run_stock_memory_agent_review(
    facts: Dict[str, Any],
    *,
    config: Optional[Config] = None,
) -> Optional[str]:
    """
    对单只跟踪标的运行短 Agent 循环。

    Returns:
        Markdown 段落；失败返回 None。
    """
    cfg = config or get_config()
    code = str(facts.get("code") or "")
    name = str(facts.get("name") or code)

    try:
        llm_adapter = LLMToolAdapter(cfg)
    except Exception as exc:
        logger.warning("[StockMemory] Agent LLM 初始化失败: %s", exc)
        return None

    registry = build_stock_memory_agent_registry()
    if len(registry) < 2:
        logger.warning("[StockMemory] Agent 工具不足，跳过")
        return None

    max_steps = max(2, int(getattr(cfg, "stock_memory_agent_max_steps", 6)))
    timeout = float(getattr(cfg, "stock_memory_agent_timeout_s", 120) or 120)

    payload = json.dumps(facts, ensure_ascii=False, indent=2)
    user_msg = (
        f"请复盘标的：{code} {name}\n\n"
        f"```json\n{payload}\n```\n\n"
        "先通读 supplemental.skill_data（尤其 html_pages 各页 text），再查 missing_data；能由已有正文回答的不要再调工具。"
    )
    messages: List[Dict[str, Any]] = [
        {"role": "system", "content": STOCK_MEMORY_AGENT_SYSTEM},
        {"role": "user", "content": user_msg},
    ]

    try:
        result = run_agent_loop(
            messages=messages,
            tool_registry=registry,
            llm_adapter=llm_adapter,
            max_steps=max_steps,
            max_wall_clock_seconds=timeout if timeout > 0 else None,
        )
    except Exception as exc:
        logger.warning("[StockMemory] Agent 循环失败 %s: %s", code, exc)
        return None

    content = (result.content or "").strip()
    if not content:
        logger.warning(
            "[StockMemory] Agent 无正文 %s (steps=%s tools=%s)",
            code,
            result.total_steps,
            len(result.tool_calls_log),
        )
        return None
    return content
