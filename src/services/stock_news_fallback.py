# -*- coding: utf-8 -*-
"""个股新闻兜底：优先同花顺 7×24 本地库，失败再东财 AkShare。"""

from __future__ import annotations

import logging
from typing import Optional

from src.config import get_config
from src.search_service import SearchResponse
from src.services.akshare_news_fallback import (
    build_akshare_intel_context,
    build_akshare_search_response,
    is_ashare_stock_code,
)

logger = logging.getLogger(__name__)


def build_stock_news_fallback_response(
    stock_code: str,
    stock_name: str,
    *,
    max_items: int = 8,
) -> Optional[SearchResponse]:
    """A 股新闻兜底：THS 实时快讯 → 东财个股新闻。"""
    if not is_ashare_stock_code(stock_code):
        return None

    cfg = get_config()
    if getattr(cfg, "ths_realtime_news_enabled", True):
        try:
            from src.services.ths_realtime_news_store import build_search_response_for_stock

            ths = build_search_response_for_stock(
                stock_code,
                stock_name,
                max_items=max_items,
                auto_fetch=getattr(cfg, "ths_realtime_news_auto_fetch", True),
                stale_minutes=float(
                    getattr(cfg, "ths_realtime_news_stale_minutes", 5.0)
                ),
            )
            if ths and ths.results:
                return ths
        except Exception as exc:
            logger.warning("[NewsFallback] 同花顺快讯失败 %s: %s", stock_code, exc)

    if not getattr(cfg, "stock_memory_akshare_news_fallback", True):
        return None

    return build_akshare_search_response(stock_code, stock_name, max_items=max_items)


def build_stock_news_fallback_intel_context(
    stock_code: str,
    stock_name: str,
    *,
    max_items: int = 8,
    response: Optional[SearchResponse] = None,
) -> Optional[str]:
    """格式化兜底新闻为 pipeline intel 文本。"""
    resolved = response or build_stock_news_fallback_response(
        stock_code, stock_name, max_items=max_items
    )
    if not resolved or not resolved.results:
        return None

    provider = resolved.provider or "news_fallback"
    if provider == "ths_realtime":
        label = "同花顺7×24"
    elif provider == "akshare_em":
        return build_akshare_intel_context(
            stock_code, stock_name, max_items=max_items, response=resolved
        )
    else:
        label = provider

    lines = [f"【{stock_name} 情报搜索结果】", f"\n📰 最新消息 (来源: {label}):"]
    for i, item in enumerate(resolved.results, 1):
        date_str = f" [{item.published_date}]" if item.published_date else ""
        lines.append(f"  {i}. {item.title}{date_str}")
        if item.snippet:
            lines.append(f"     {item.snippet[:150]}...")
        if item.url:
            lines.append(f"     {item.url[:120]}")

    if len(lines) <= 2:
        return None
    return "\n".join(lines)


def maybe_refresh_ths_realtime_news(config=None) -> bool:
    """按配置刷新同花顺快讯库（复盘/定时任务入口）。"""
    cfg = config or get_config()
    if not getattr(cfg, "ths_realtime_news_enabled", True):
        return False
    if not getattr(cfg, "ths_realtime_news_auto_fetch", True):
        return False
    try:
        from src.services.ths_realtime_news_poller import (
            is_ths_realtime_news_poller_running,
            start_ths_realtime_news_poller,
        )
        from src.services.ths_realtime_news_store import run_fetch_if_stale

        if is_ths_realtime_news_poller_running():
            return False
        if getattr(cfg, "ths_realtime_news_background_poll", True):
            start_ths_realtime_news_poller(cfg)
            return True

        interval = int(getattr(cfg, "ths_realtime_news_poll_interval_seconds", 10))
        return run_fetch_if_stale(
            stale_seconds=float(interval),
            max_pages=int(getattr(cfg, "ths_realtime_news_fetch_pages", 2)),
            max_items=int(getattr(cfg, "ths_realtime_news_max_items", 800)),
        )
    except Exception as exc:
        logger.warning("[NewsFallback] 刷新同花顺快讯失败: %s", exc)
        return False
