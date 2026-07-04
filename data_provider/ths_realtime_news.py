# -*- coding: utf-8 -*-
"""
同花顺 7×24 实时要闻（JSON API，非 HTML 爬虫）。

数据源：https://news.10jqka.com.cn/tapp/news/push/stock
页面：https://news.10jqka.com.cn/realtimenews.html
"""

from __future__ import annotations

import logging
import random
import time
from datetime import datetime, timezone, timedelta
from typing import Any, Dict, List, Optional

import requests

from data_provider.base import normalize_stock_code

logger = logging.getLogger(__name__)

THS_PUSH_URL = "https://news.10jqka.com.cn/tapp/news/push/stock"

_DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    ),
    "Referer": "https://news.10jqka.com.cn/realtimenews.html",
    "Accept": "application/json",
}


def _sleep() -> None:
    time.sleep(random.uniform(0.3, 0.6))


def _ts_to_iso(ts: Any) -> Optional[str]:
    try:
        sec = int(ts)
    except (TypeError, ValueError):
        return None
    if sec > 1_000_000_000_000:
        sec = sec // 1000
    try:
        dt = datetime.fromtimestamp(sec, tz=timezone(timedelta(hours=8)))
        return dt.strftime("%Y-%m-%d %H:%M:%S")
    except (OSError, ValueError, OverflowError):
        return None


def _normalize_stock_row(raw: Any) -> Optional[Dict[str, str]]:
    if not isinstance(raw, dict):
        return None
    code = normalize_stock_code(str(raw.get("stockCode") or raw.get("code") or ""))
    if not code or len(code) != 6 or not code.isdigit():
        return None
    return {
        "code": code,
        "name": str(raw.get("name") or "").strip(),
        "market": str(raw.get("stockMarket") or ""),
    }


def normalize_ths_news_item(raw: Dict[str, Any]) -> Dict[str, Any]:
    """单条快讯标准化。"""
    stocks: List[Dict[str, str]] = []
    for s in raw.get("stock") or []:
        row = _normalize_stock_row(s)
        if row:
            stocks.append(row)

    published = _ts_to_iso(raw.get("rtime") or raw.get("ctime"))
    seq = str(raw.get("seq") or raw.get("id") or "")
    return {
        "id": str(raw.get("id") or ""),
        "seq": seq,
        "title": str(raw.get("title") or "").strip(),
        "digest": str(raw.get("digest") or raw.get("short") or "").strip(),
        "url": str(raw.get("url") or "").strip(),
        "published_at": published,
        "tag": str(raw.get("tag") or ""),
        "importance": str(raw.get("import") or "0"),
        "stocks": stocks,
        "source": "ths_realtime",
    }


def fetch_ths_push_page(
    *,
    page: int = 1,
    tag: str = "",
    timeout: float = 15.0,
) -> List[Dict[str, Any]]:
    """拉取一页快讯，失败返回空列表。"""
    params = {"page": str(max(1, page)), "tag": tag, "track": "website"}
    try:
        resp = requests.get(
            THS_PUSH_URL,
            params=params,
            headers=_DEFAULT_HEADERS,
            timeout=timeout,
        )
        resp.raise_for_status()
        payload = resp.json()
    except Exception as exc:
        logger.warning("[THSNews] 拉取失败 page=%s: %s", page, exc)
        return []

    if str(payload.get("code")) != "200":
        logger.warning(
            "[THSNews] API 非成功 code=%s msg=%s",
            payload.get("code"),
            payload.get("msg"),
        )
        return []

    data = payload.get("data") or {}
    items = data.get("list") or []
    if not isinstance(items, list):
        return []

    out: List[Dict[str, Any]] = []
    for row in items:
        if isinstance(row, dict) and row.get("title"):
            out.append(normalize_ths_news_item(row))
    return out


def fetch_ths_realtime_news(
    *,
    max_pages: int = 2,
    timeout: float = 15.0,
) -> List[Dict[str, Any]]:
    """拉取多页并去重（按 seq）。"""
    seen: set[str] = set()
    merged: List[Dict[str, Any]] = []
    for page in range(1, max(1, max_pages) + 1):
        batch = fetch_ths_push_page(page=page, timeout=timeout)
        if not batch and page > 1:
            break
        for item in batch:
            key = item.get("seq") or item.get("id") or item.get("title")
            if not key or key in seen:
                continue
            seen.add(str(key))
            merged.append(item)
        if page < max_pages:
            _sleep()
    logger.info("[THSNews] 拉取 %s 条（pages=%s）", len(merged), max_pages)
    return merged
