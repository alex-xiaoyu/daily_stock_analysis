# -*- coding: utf-8 -*-
"""AkShare 东财个股新闻兜底（无需 API Key）。"""

from __future__ import annotations

import logging
import re
from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional

import pandas as pd

from data_provider.base import normalize_stock_code
from src.config import get_config, resolve_news_window_days
from src.search_service import SearchResponse, SearchResult

logger = logging.getLogger(__name__)

_A_SHARE_CODE_RE = re.compile(r"^\d{6}$")
AKSHARE_NEWS_PROVIDER = "akshare_em"
_FUTURE_TOLERANCE_DAYS = 1


def is_ashare_stock_code(stock_code: str) -> bool:
    """Return True for mainland A-share numeric codes (6 digits)."""
    normalized = normalize_stock_code(stock_code or "")
    return bool(_A_SHARE_CODE_RE.fullmatch(normalized))


def fetch_akshare_stock_news(stock_code: str, max_items: int = 8) -> Optional[pd.DataFrame]:
    """
    Fetch recent stock news via AkShare ``stock_news_em`` (East Money).

    Returns None on failure; does not raise.
    """
    if not is_ashare_stock_code(stock_code):
        return None

    code = normalize_stock_code(stock_code)
    try:
        import akshare as ak  # lazy import: optional runtime dependency surface
    except ImportError:
        logger.warning("[AkShare新闻兜底] akshare 未安装，跳过")
        return None

    try:
        df = ak.stock_news_em(symbol=code)
    except Exception as exc:
        logger.warning("[AkShare新闻兜底] %s 获取失败: %s", code, exc)
        return None

    if df is None or df.empty:
        logger.info("[AkShare新闻兜底] %s 无新闻数据", code)
        return None

    return df.head(max(1, max_items * 3))


def _parse_publish_date(value: Any) -> Optional[date]:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value

    text = str(value).strip()
    if not text:
        return None

    try:
        return datetime.fromisoformat(text).date()
    except ValueError:
        pass

    for fmt in (
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%d %H:%M",
        "%Y-%m-%d",
        "%Y/%m/%d %H:%M:%S",
        "%Y/%m/%d %H:%M",
        "%Y/%m/%d",
    ):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return None


def _filter_results_by_window(
    results: List[SearchResult],
    *,
    anchor_date: date,
    window_days: int,
) -> List[SearchResult]:
    earliest = anchor_date - timedelta(days=max(0, int(window_days) - 1))
    latest = anchor_date + timedelta(days=_FUTURE_TOLERANCE_DAYS)

    kept: List[SearchResult] = []
    dropped_unknown = 0
    dropped_old = 0
    dropped_future = 0

    for item in results:
        published = _parse_publish_date(item.published_date)
        if published is None:
            dropped_unknown += 1
            continue
        if published < earliest:
            dropped_old += 1
            continue
        if published > latest:
            dropped_future += 1
            continue
        kept.append(
            SearchResult(
                title=item.title,
                snippet=item.snippet,
                url=item.url,
                source=item.source,
                published_date=published.isoformat(),
            )
        )

    if dropped_unknown or dropped_old or dropped_future:
        logger.info(
            "[AkShare新闻过滤] kept=%s, drop_unknown=%s, drop_old=%s, drop_future=%s, window=[%s,%s]",
            len(kept),
            dropped_unknown,
            dropped_old,
            dropped_future,
            earliest.isoformat(),
            latest.isoformat(),
        )
    return kept


def _df_to_search_results(df: pd.DataFrame, *, max_items: int) -> List[SearchResult]:
    title_col = "新闻标题" if "新闻标题" in df.columns else None
    snippet_col = "新闻内容" if "新闻内容" in df.columns else None
    date_col = "发布时间" if "发布时间" in df.columns else None
    source_col = "文章来源" if "文章来源" in df.columns else None
    url_col = "新闻链接" if "新闻链接" in df.columns else None

    if not title_col:
        return []

    results: List[SearchResult] = []
    for _, row in df.iterrows():
        title = str(row.get(title_col, "") or "").strip()
        if not title:
            continue
        published = row.get(date_col) if date_col else None
        published_str = str(published).strip() if published is not None and str(published).strip() else None
        snippet = ""
        if snippet_col and row.get(snippet_col):
            snippet = str(row.get(snippet_col, "")).strip().replace("\n", " ")
            if len(snippet) > 500:
                snippet = snippet[:500]
        source = str(row.get(source_col, "") or "").strip() if source_col else ""
        url = str(row.get(url_col, "") or "").strip() if url_col else ""
        results.append(
            SearchResult(
                title=title,
                snippet=snippet,
                url=url,
                source=source or AKSHARE_NEWS_PROVIDER,
                published_date=published_str,
            )
        )
        if len(results) >= max_items * 3:
            break
    return results


def build_akshare_search_response(
    stock_code: str,
    stock_name: str,
    max_items: int = 8,
    *,
    anchor_date: Optional[date] = None,
) -> Optional[SearchResponse]:
    """Build filtered SearchResponse from AkShare East Money news."""
    if not is_ashare_stock_code(stock_code):
        return None

    code = normalize_stock_code(stock_code)
    df = fetch_akshare_stock_news(code, max_items=max_items)
    if df is None:
        return None

    cfg = get_config()
    window_days = resolve_news_window_days(
        news_max_age_days=getattr(cfg, "news_max_age_days", 3),
        news_strategy_profile=getattr(cfg, "news_strategy_profile", "short"),
    )
    anchor = anchor_date or datetime.now().date()

    raw_results = _df_to_search_results(df, max_items=max_items)
    filtered = _filter_results_by_window(
        raw_results,
        anchor_date=anchor,
        window_days=window_days,
    )[: max(1, max_items)]

    if not filtered:
        logger.info("[AkShare新闻兜底] %s 时效窗口内无可用新闻", code)
        return None

    query = f"{stock_name}({code}) 东财个股新闻"
    return SearchResponse(
        query=query,
        results=filtered,
        provider=AKSHARE_NEWS_PROVIDER,
        success=True,
    )


def build_akshare_intel_context(
    stock_code: str,
    stock_name: str,
    max_items: int = 8,
    *,
    response: Optional[SearchResponse] = None,
) -> Optional[str]:
    """Format AkShare news as pipeline intel context text."""
    resolved = response or build_akshare_search_response(stock_code, stock_name, max_items=max_items)
    if not resolved or not resolved.results:
        return None

    lines = [f"【{stock_name} 情报搜索结果】", "\n📰 最新消息 (来源: akshare_em):"]
    for i, item in enumerate(resolved.results, 1):
        date_str = f" [{item.published_date}]" if item.published_date else ""
        lines.append(f"  {i}. {item.title}{date_str}")
        if item.snippet:
            lines.append(f"     {item.snippet[:150]}...")
        if item.source:
            lines.append(f"     来源: {item.source}")

    if len(lines) <= 2:
        return None

    lines.append("\n📋 公司公告 (来源: akshare_em):")
    lines.append("  （与最新消息同源，未单独检索）")
    lines.append("\n⚠️ 风险排查 (来源: akshare_em):")
    lines.append("  未单独检索，请结合上方新闻标题判断")
    lines.append("\n📊 业绩预期 (来源: akshare_em):")
    lines.append("  未单独检索，请结合财报/业绩类新闻标题判断")

    return "\n".join(lines)


def persist_akshare_news_intel(
    db: Any,
    *,
    code: str,
    name: str,
    stock_name: str,
    query_context: Optional[Dict[str, str]] = None,
    max_items: int = 8,
    response: Optional[SearchResponse] = None,
) -> int:
    """Persist AkShare fallback news for Web/API history views."""
    resolved = response or build_akshare_search_response(code, stock_name or name, max_items=max_items)
    if not resolved or not resolved.results:
        return 0

    return db.save_news_intel(
        code=normalize_stock_code(code),
        name=name or stock_name,
        dimension="latest_news",
        query=resolved.query,
        response=resolved,
        query_context=query_context,
    )
