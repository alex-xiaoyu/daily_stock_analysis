# -*- coding: utf-8 -*-
"""跟踪复盘：反思 Agent（日 K + 盘中结构 → 错因诊断，非基本面报告）。"""

from __future__ import annotations

import json
import logging
import re
from typing import Any, Dict, List, Optional

from src.agent.factory import get_tool_registry
from src.agent.llm_adapter import LLMToolAdapter
from src.agent.runner import run_agent_loop
from src.agent.tools.registry import ToolRegistry
from src.config import Config, get_config

logger = logging.getLogger(__name__)

REFLECTION_AGENT_TOOL_NAMES = frozenset(
    {
        "get_daily_history",
        "get_realtime_quote",
        "get_market_indices",
        "search_stock_news",
        "get_stock_info",
    }
)

REFLECTION_AGENT_SYSTEM = """你是 A 股「预测失败复盘」助手，不是基本面研究员。

输入 JSON 含：
- `reflection_context`：近 N 日 K 线、均线关系、当日盘中结构（开高低收、冲高回落等）——这是主证据
- `yesterday_*`：昨日全量分析中的预测
- `system_verdict` / `system_verdict_label`：机器对错标签（不得修改或推翻）

任务（按顺序）：
1. **昨日预测摘要**：引用 yesterday_next_day_action / 操作建议 / 趋势预测，勿编造。
2. **今日走势事实**：必须引用 reflection_context.daily_bars 最后一根 + intraday_session（形态、振幅、收盘相对昨收、量比等）。
3. **对错说明**：复述 system_verdict_label；说明规则判定与盘面是否一致。
4. **错因诊断**（verdict 为 wrong / partial / false_negative / false_positive 时**必填** 2–4 条，禁止空节）：
   - 回答「为什么预测有问题」：预测方向/操作建议 vs 今日涨跌、盘中结构、均线、量能
   - 每条必须对应 reflection_context 中的 K 线或 intraday_session 事实
   - 禁止用未给出的筹码/财报数字；禁止只写「部分正确/错误」而不解释原因
5. **若重来**：昨天 prediction 应如何改表述（条件与价位，保守）。
6. **明日开盘纪律**（面向 target_trade_date，相对昨收跳空%）：
   - 优先引用 JSON 中 `tomorrow_open_plan.table` / `detail`；
   - 必须写明：低开多少%**不买**、多少%**可买**、**超预期**区间、高开多少%**禁追**；
   - 禁止只写「观察」「观望」而无数字阈值。
7. **档案教训**：一句可复用、可检验的经验（≤80 字）。

工具使用：
- 优先阅读 JSON 内 reflection_context；仅当 K 线明显不足时再调 get_daily_history。
- 勿为凑字数调用筹码/资金流；可选 search_stock_news 1 次。

输出 Markdown，全文 ≤ 600 字，标题用 ##。"""


def build_reflection_agent_registry() -> ToolRegistry:
    subset = ToolRegistry()
    full = get_tool_registry()
    for name in REFLECTION_AGENT_TOOL_NAMES:
        tool_def = full.get(name)
        if tool_def is not None:
            subset.register(tool_def)
    return subset


def extract_reflection_lesson(markdown: str) -> Optional[str]:
    """从 Agent 输出中提取「档案教训」一句。"""
    if not markdown or not markdown.strip():
        return None
    for pattern in (
        r"档案教训[：:]\s*(.+)",
        r"\*\*档案教训\*\*[：:]\s*(.+)",
        r"##\s*档案教训\s*\n+(.+)",
    ):
        m = re.search(pattern, markdown, re.MULTILINE)
        if m:
            line = m.group(1).strip().split("\n")[0]
            return line[:200] if line else None
    return None


def run_stock_reflection_agent_review(
    facts: Dict[str, Any],
    *,
    config: Optional[Config] = None,
) -> Optional[str]:
    """运行反思 Agent，返回 Markdown 复盘段落。"""
    cfg = config or get_config()
    code = str(facts.get("code") or "")
    name = str(facts.get("name") or code)

    try:
        llm_adapter = LLMToolAdapter(cfg)
    except Exception as exc:
        logger.warning("[StockMemory] Reflection Agent LLM 初始化失败: %s", exc)
        return None

    registry = build_reflection_agent_registry()
    if len(registry) < 2:
        logger.warning("[StockMemory] Reflection Agent 工具不足，跳过")
        return None

    max_steps = max(3, int(getattr(cfg, "stock_memory_reflection_agent_max_steps", 8)))
    timeout = float(
        getattr(cfg, "stock_memory_reflection_agent_timeout_s", 180) or 180
    )

    payload = json.dumps(facts, ensure_ascii=False, indent=2)
    user_msg = (
        f"请对 {code} {name} 做预测失败复盘。\n\n"
        f"```json\n{payload}\n```\n\n"
        "以 reflection_context 为主证据；先读 JSON 再决定是否调工具。"
    )
    messages: List[Dict[str, Any]] = [
        {"role": "system", "content": REFLECTION_AGENT_SYSTEM},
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
        logger.warning("[StockMemory] Reflection Agent 失败 %s: %s", code, exc)
        return None

    content = (result.content or "").strip()
    if not content:
        logger.warning(
            "[StockMemory] Reflection Agent 无正文 %s steps=%s",
            code,
            result.total_steps,
        )
        return None
    return content
