# -*- coding: utf-8 -*-
"""东财网页域兜底（so/quote/data 可访问，push2 API 不可用时）。"""

from __future__ import annotations

import logging
import random
import re
import time
from typing import Any, Dict, List, Optional
from urllib.parse import quote

import requests

from data_provider.base import normalize_stock_code

logger = logging.getLogger(__name__)

_USER_AGENTS = [
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
]

_QUOTE_LINK_RE = re.compile(
    r"https?://quote\.eastmoney\.com/(?:unify/)?"
    r"(?:(sh|sz|bj)(\d{6})|hk/(\d{5})|us/([A-Za-z.]+))\.html",
    re.I,
)


def _sleep_between_requests() -> None:
    time.sleep(random.uniform(0.8, 1.2))


def search_stock_on_eastmoney(
    keyword: str,
    *,
    limit: int = 8,
) -> List[Dict[str, str]]:
    """
    模拟东财首页搜索（Step 1），解析 quote 链接得到代码与市场。
    """
    kw = (keyword or "").strip()
    if not kw:
        return []

    url = f"https://so.eastmoney.com/Web/s?keyword={quote(kw)}"
    headers = {"User-Agent": random.choice(_USER_AGENTS)}
    try:
        resp = requests.get(url, headers=headers, timeout=15)
        resp.raise_for_status()
        html = resp.text
    except Exception as exc:
        logger.warning("[EastmoneyWeb] 搜索失败 keyword=%s: %s", kw, exc)
        return []

    _sleep_between_requests()

    seen: set[str] = set()
    results: List[Dict[str, str]] = []
    for match in _QUOTE_LINK_RE.finditer(html):
        market, a_code, hk_code, us_code = match.groups()
        if a_code:
            code = normalize_stock_code(a_code)
            if not code or code in seen:
                continue
            seen.add(code)
            mkt = (market or "").lower()
            results.append(
                {
                    "code": code,
                    "market": mkt,
                    "quote_url": f"https://quote.eastmoney.com/{mkt}{code}.html",
                    "source": "eastmoney_web_search",
                }
            )
        elif hk_code:
            key = f"hk{hk_code}"
            if key in seen:
                continue
            seen.add(key)
            results.append(
                {
                    "code": hk_code,
                    "market": "hk",
                    "quote_url": f"https://quote.eastmoney.com/hk/{hk_code}.html",
                    "source": "eastmoney_web_search",
                }
            )
        elif us_code:
            sym = us_code.upper()
            key = f"us{sym}"
            if key in seen:
                continue
            seen.add(key)
            results.append(
                {
                    "code": sym,
                    "market": "us",
                    "quote_url": f"https://quote.eastmoney.com/us/{sym}.html",
                    "source": "eastmoney_web_search",
                }
            )
        if len(results) >= limit:
            break
    return results


def quote_page_url(stock_code: str, market: Optional[str] = None) -> str:
    """各市场详情页 URL（与 stock-analyzer-skill 一致）。"""
    code = (stock_code or "").strip()
    mkt = (market or "").lower()
    if mkt == "hk" or (not mkt and code.isdigit() and len(code) == 5):
        return f"https://quote.eastmoney.com/hk/{code.zfill(5)}.html"
    if mkt == "us" or (not mkt and code.isalpha()):
        return f"https://quote.eastmoney.com/us/{code.upper()}.html"
    norm = normalize_stock_code(code)
    if norm.startswith("6"):
        return f"https://quote.eastmoney.com/sh{norm}.html"
    if norm.startswith(("4", "8")):
        return f"https://quote.eastmoney.com/bj{norm}.html"
    return f"https://quote.eastmoney.com/sz{norm}.html"
