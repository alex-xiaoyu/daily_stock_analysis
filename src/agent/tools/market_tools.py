# -*- coding: utf-8 -*-
"""大盘/指数专用 Agent 工具（禁止用个股 K 线冒充指数）。"""

from __future__ import annotations

import os
from typing import Optional

from src.agent.tools.registry import ToolDefinition, ToolParameter


def _astock_enabled() -> bool:
    return os.getenv("A_STOCK_DATA_ENABLED", "true").lower() != "false"


def _handle_get_market_facts(bar_date: Optional[str] = None) -> dict:
    """返回结构化大盘事实包（指数点位、宽度、板块、情绪、连板；优先 a-stock-data live）。"""
    from src.services.short_term_market_facts import build_market_facts_for_chat, sanitize_market_index_rows

    live = _astock_enabled()
    facts = build_market_facts_for_chat(bar_date, cache_only=not live)
    if not facts:
        return {
            "error": "无本地大盘缓存",
            "hint": "请先运行 python main.py --short-term-fetch-market",
        }
    indices = sanitize_market_index_rows(list(facts.get("indices") or []))
    return {
        "instrument_note": facts.get("instrument_note"),
        "bar_date": facts.get("bar_date"),
        "data_sources": facts.get("data_sources"),
        "indices": indices,
        "market_stats": facts.get("market_stats"),
        "amount_metrics": facts.get("amount_metrics"),
        "amount_history_yi": facts.get("amount_history_yi"),
        "emotion": facts.get("emotion"),
        "limit_pool_summary": facts.get("limit_pool_summary"),
        "board_ladder": facts.get("board_ladder"),
        "sector_top5": facts.get("sector_top5"),
        "sector_bottom5": facts.get("sector_bottom5"),
        "hot_sectors": facts.get("hot_sectors"),
        "capital_flows": facts.get("capital_flows"),
        "a_stock_capital_flow": facts.get("a_stock_capital_flow"),
        "limit_up_premium": facts.get("limit_up_premium"),
        "sector_news_drivers": facts.get("sector_news_drivers"),
        "capital_rotation_seeds": facts.get("capital_rotation_seeds"),
        "logic_seeds": facts.get("logic_seeds"),
        "digest": facts.get("digest"),
        "missing_fields": facts.get("missing_fields"),
        "source": "a_stock_data+short_term_market" if live else "short_term_market_cache+digest",
        "warning": (
            "分析大盘/上证指数时只许使用本工具返回的 indices；"
            "禁止对 000001 调用 get_daily_history（会误取平安银行个股）。"
        ),
    }


def _handle_get_hot_sectors(bar_date: Optional[str] = None, top_n: int = 10) -> dict:
    """热点板块涨跌排名 + 主力净流入排名（a-stock-data 东财 push2）。"""
    if not _astock_enabled():
        return {"status": "disabled", "error": "A_STOCK_DATA_ENABLED=false"}
    from data_provider.data_fetcher import get_a_stock_data_client

    return get_a_stock_data_client().get_hot_sectors(bar_date, top_n=int(top_n or 10))


def _handle_get_sector_news_drivers(
    bar_date: Optional[str] = None,
    top_n: int = 5,
) -> dict:
    """板块新闻驱动：财联社+东财快讯关键词匹配，不足 fallback THS。"""
    if not _astock_enabled():
        from src.services.short_term_market_facts import build_market_facts_for_chat

        facts = build_market_facts_for_chat(bar_date, cache_only=True)
        return (facts or {}).get("sector_news_drivers") or {"status": "disabled"}
    from data_provider.data_fetcher import get_a_stock_data_client
    from src.services.short_term_market_facts import build_market_facts_for_chat

    sectors = None
    facts = build_market_facts_for_chat(bar_date, cache_only=True)
    if facts:
        sectors = list(facts.get("sector_top5") or []) + list(facts.get("sector_bottom5") or [])
    return get_a_stock_data_client().get_sector_news_drivers(
        bar_date,
        top_n=int(top_n or 5),
        sectors=sectors,
    )


def _handle_get_market_capital_flow(bar_date: Optional[str] = None) -> dict:
    """全市场资金流：北向 + 大盘主力 + 板块主力净流入排名（a-stock-data 优先）。"""
    if not _astock_enabled():
        from src.services.market_capital_flow_fetch import build_capital_flows_package
        from src.services.short_term_market_facts import build_market_facts_for_chat

        bd = bar_date or ""
        if not bd:
            facts = build_market_facts_for_chat(None, cache_only=True)
            bd = str((facts or {}).get("bar_date") or "")
        return build_capital_flows_package(bd) if bd else {"status": "error", "error": "no bar_date"}
    from data_provider.data_fetcher import get_a_stock_data_client

    return get_a_stock_data_client().get_capital_flow(bar_date)


get_market_facts_tool = ToolDefinition(
    name="get_market_facts",
    description=(
        "获取 A 股大盘结构化事实：五大指数点位/涨跌幅、涨跌家数、成交额、"
        "情绪阶段、炸板率、连板高度、板块涨跌 Top5、sector_news_drivers、capital_flows。"
        "用户问「今天大盘」「上证」「指数全景」时必须**第一步**调用本工具。"
        "不要用 get_daily_history('000001')。"
    ),
    parameters=[
        ToolParameter(
            name="bar_date",
            type="string",
            description="行情基准日 YYYY-MM-DD，默认最近复盘日/有效交易日",
            required=False,
            default=None,
        ),
    ],
    handler=_handle_get_market_facts,
    category="data",
)

get_hot_sectors_tool = ToolDefinition(
    name="get_hot_sectors",
    description=(
        "获取热点板块：行业涨跌幅 Top/Bottom + 主力净流入排名（东财 push2，a-stock-data）。"
        "大盘/板块分析时须在 get_market_facts 之后调用，用于【资金轮动】小节。"
    ),
    parameters=[
        ToolParameter(
            name="bar_date",
            type="string",
            description="行情基准日 YYYY-MM-DD",
            required=False,
            default=None,
        ),
        ToolParameter(
            name="top_n",
            type="integer",
            description="Top/Bottom 各取 N 个板块，默认 10",
            required=False,
            default=10,
        ),
    ],
    handler=_handle_get_hot_sectors,
    category="data",
)

get_sector_news_drivers_tool = ToolDefinition(
    name="get_sector_news_drivers",
    description=(
        "获取板块新闻驱动（为什么涨/跌）：匹配财联社+东财快讯标题到 Top/Bottom 板块。"
        "大盘第三节每板块须引用本工具返回的具体新闻标题写【新闻驱动】。"
    ),
    parameters=[
        ToolParameter(
            name="bar_date",
            type="string",
            description="行情基准日 YYYY-MM-DD",
            required=False,
            default=None,
        ),
        ToolParameter(
            name="top_n",
            type="integer",
            description="参与匹配的板块数量，默认 5",
            required=False,
            default=5,
        ),
    ],
    handler=_handle_get_sector_news_drivers,
    category="data",
)

get_market_capital_flow_tool = ToolDefinition(
    name="get_market_capital_flow",
    description=(
        "全市场资金面：北向（同花顺实时/历史）、大盘主力、行业板块主力净流入排名。"
        "用于「资金轮动与跷跷板」：高低切换、抽血效应、流出/流入板块对照。"
    ),
    parameters=[
        ToolParameter(
            name="bar_date",
            type="string",
            description="行情基准日 YYYY-MM-DD",
            required=False,
            default=None,
        ),
    ],
    handler=_handle_get_market_capital_flow,
    category="data",
)

ALL_MARKET_TOOLS = [
    get_market_facts_tool,
    get_hot_sectors_tool,
    get_sector_news_drivers_tool,
    get_market_capital_flow_tool,
]
