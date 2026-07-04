# -*- coding: utf-8 -*-
"""短线助手专用：日复盘底稿 + 外部复盘搜索。"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from src.agent.tools.registry import ToolDefinition, ToolParameter

logger = logging.getLogger(__name__)


def _handle_get_short_term_review_context(bar_date: Optional[str] = None) -> dict:
    from src.services.short_term_review_context import build_short_term_review_context

    return build_short_term_review_context(bar_date)


get_short_term_review_context_tool = ToolDefinition(
    name="get_short_term_review_context",
    description=(
        "Optional CLI archive: emotion, constraints, top_scores universe for a bar_date. "
        "Do NOT copy recommendations from reports/*.md; assistant must pick stocks independently "
        "from market_facts + tools."
    ),
    parameters=[
        ToolParameter(
            name="bar_date",
            type="string",
            description="Trading bar date YYYY-MM-DD; default latest review",
            required=False,
            default=None,
        ),
    ],
    handler=_handle_get_short_term_review_context,
    category="data",
)


def _handle_search_market_review(bar_date: Optional[str] = None, max_results: int = 6) -> dict:
    """自动搜索当日 A 股复盘文章（公众号/财经站），无需用户粘贴。"""
    from src.core.trading_calendar import get_effective_trading_date
    from src.search_service import get_search_service

    service = get_search_service()
    if not service.is_available:
        return {
            "status": "unavailable",
            "error": "未配置搜索引擎（请在 .env 配置 SearXNG / Tavily / Bocha 等）",
            "hint": "仍可用 THS 快讯 + get_market_facts；外部对照小节标注「搜索未配置」",
        }

    bd = (bar_date or "").strip() or get_effective_trading_date("cn").strftime("%Y-%m-%d")
    try:
        limit = max(3, min(int(max_results), 10))
    except (TypeError, ValueError):
        limit = 6

    queries = [
        f"A股 复盘 {bd} 盘面 情绪 主线",
        f"沪深两市 收盘复盘 {bd} 涨停",
        f"A股 今日复盘 资金 板块",
    ]

    merged: List[Dict[str, Any]] = []
    seen_urls: set[str] = set()
    providers_used: List[str] = []
    last_error = ""

    for q in queries:
        if len(merged) >= limit:
            break
        for provider in service._providers:
            if not provider.is_available:
                continue
            try:
                resp = provider.search(q, max_results=limit, days=3)
            except Exception as exc:
                last_error = str(exc)
                logger.debug("[search_market_review] %s failed: %s", q, exc)
                continue
            if not resp.success or not resp.results:
                if resp.error_message:
                    last_error = resp.error_message
                continue
            providers_used.append(resp.provider)
            for item in resp.results:
                url = str(item.url or "")
                if url and url in seen_urls:
                    continue
                if url:
                    seen_urls.add(url)
                merged.append(
                    {
                        "title": item.title,
                        "snippet": (item.snippet or "")[:400],
                        "url": url,
                        "source": item.source,
                        "published_date": item.published_date,
                        "query": q,
                        "provider": resp.provider,
                    }
                )
                if len(merged) >= limit:
                    break
            if len(merged) >= limit:
                break

    if not merged:
        return {
            "status": "empty",
            "bar_date": bd,
            "queries_tried": queries,
            "error": last_error or "未搜到近期复盘文章",
            "note": "抖音口播多数不在网页索引中；可依赖 THS 快讯与本地数据做【资金流动推断】",
        }

    return {
        "status": "ok",
        "bar_date": bd,
        "count": len(merged),
        "providers": sorted(set(providers_used)),
        "articles": merged,
        "usage_hint": (
            "输出「外部观点对照」：逐条写标题要点 + 与本地数据一致/冲突/缺依据；"
            "禁止把搜索摘要当唯一真源。"
        ),
    }


search_market_review_tool = ToolDefinition(
    name="search_market_review",
    description=(
        "Automatically search the web for today's A-share market recap articles "
        "(WeChat public accounts, finance sites — NOT user paste). "
        "Use for 极致复盘/次日推荐 to build 「外部观点对照」 vs local market_facts. "
        "Does not scrape Douyin video; may find reposts/snippets via web search."
    ),
    parameters=[
        ToolParameter(
            name="bar_date",
            type="string",
            description="Review bar date YYYY-MM-DD",
            required=False,
            default=None,
        ),
        ToolParameter(
            name="max_results",
            type="integer",
            description="Max articles (3-10, default 6)",
            required=False,
            default=6,
        ),
    ],
    handler=_handle_search_market_review,
    category="search",
)


ALL_REVIEW_TOOLS = [
    get_short_term_review_context_tool,
    search_market_review_tool,
]
