# -*- coding: utf-8 -*-
"""
通过 stock-analyzer-skill（Playwright）打开东财 HTML 页面并解析。

与 SKILL.md 一致：zjlx 资金流、quote 行情页、F10/公告等任意 URL。
"""

from __future__ import annotations

import json
import logging
import os
import re
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from data_provider.base import normalize_stock_code
from data_provider.eastmoney_skill_bridge import _market_tag

logger = logging.getLogger(__name__)
_CN_TZ = timezone(timedelta(hours=8))
_last_page_fetch_at: float = 0.0

# 默认全抓：与东财站内个股相关页一致（Playwright 取可见正文）
ALL_HTML_PAGE_KINDS: Tuple[str, ...] = (
    "quote",
    "zjlx",
    "f10",
    "news",
    "report",
    "notice",
    "stockdata",
    "guba",
)


def skill_html_pages_enabled() -> bool:
    """是否用 Playwright 打开东财页面（默认 true）。"""
    if os.getenv("EASTMONEY_SKILL_USE_HTML", "true").lower() == "false":
        return False
    return os.getenv("EASTMONEY_SKILL_ENABLED", "true").lower() != "false"


def page_request_delay_s() -> float:
    return max(0.5, float(os.getenv("EASTMONEY_SKILL_PAGE_DELAY_S", "1.0") or 1.0))


def _throttle_page_fetch() -> None:
    global _last_page_fetch_at
    delay = page_request_delay_s()
    now = time.time()
    wait = delay - (now - _last_page_fetch_at)
    if wait > 0:
        time.sleep(wait)
    _last_page_fetch_at = time.time()


def _cache_dir() -> Path:
    d = Path(__file__).resolve().parents[1] / "data" / "skill_page_cache"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _cache_path(kind: str, code: str) -> Path:
    day = datetime.now(_CN_TZ).strftime("%Y-%m-%d")
    return _cache_dir() / f"{day}_{kind}_{normalize_stock_code(code)}.json"


def _read_cache(path: Path, max_age_s: int = 3600) -> Optional[Dict[str, Any]]:
    if not path.is_file():
        return None
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        fetched = raw.get("fetched_at_ts")
        if fetched and time.time() - float(fetched) > max_age_s:
            return None
        return raw
    except Exception:
        return None


def _write_cache(path: Path, payload: Dict[str, Any]) -> None:
    payload = dict(payload)
    payload["fetched_at_ts"] = time.time()
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def quote_page_url(code: str, market: Optional[str] = None) -> str:
    m = _market_tag(code, market)
    c = normalize_stock_code(code)
    if m == "hk":
        return f"https://quote.eastmoney.com/hk/{c}.html"
    if m == "us":
        return f"https://quote.eastmoney.com/us/{c.upper()}.html"
    return f"https://quote.eastmoney.com/{m}{c}.html"


def zjlx_page_url(code: str, market: Optional[str] = None) -> str:
    c = normalize_stock_code(code)
    m = _market_tag(code, market)
    if m == "hk":
        return f"https://data.eastmoney.com/zjlx/hk{c}.html"
    return f"https://data.eastmoney.com/zjlx/{c}.html"


def news_page_url(code: str, market: Optional[str] = None) -> str:
    c = normalize_stock_code(code)
    return f"https://so.eastmoney.com/news/s?keyword={c}"


def notice_page_url(code: str, market: Optional[str] = None) -> str:
    c = normalize_stock_code(code)
    m = _market_tag(code, market)
    if m not in ("sh", "sz", "bj"):
        return ""
    return f"https://data.eastmoney.com/notices/stock/{c}.html"


def stockdata_page_url(code: str, market: Optional[str] = None) -> str:
    c = normalize_stock_code(code)
    m = _market_tag(code, market)
    if m not in ("sh", "sz", "bj"):
        return ""
    return f"https://data.eastmoney.com/stockdata/{c}.html"


def guba_page_url(code: str, market: Optional[str] = None) -> str:
    c = normalize_stock_code(code)
    m = _market_tag(code, market)
    if m not in ("sh", "sz", "bj"):
        return ""
    return f"https://guba.eastmoney.com/list,{c}.html"


def report_page_url(code: str, market: Optional[str] = None) -> str:
    c = normalize_stock_code(code)
    m = _market_tag(code, market)
    if m not in ("sh", "sz", "bj"):
        return ""
    return f"https://data.eastmoney.com/report/stock/{c}.html"


def f10_page_url(code: str, market: Optional[str] = None) -> str:
    m = _market_tag(code, market)
    c = normalize_stock_code(code)
    if m not in ("sh", "sz", "bj"):
        return ""
    return (
        "https://emweb.securities.eastmoney.com/pc_hsf10/pages/index.html"
        f"?type=web&code={m.upper()}{c}"
    )


def html_text_max_chars() -> int:
    return max(2000, int(os.getenv("EASTMONEY_SKILL_HTML_TEXT_MAX_CHARS", "16000") or 16000))


def skill_html_page_kinds() -> List[str]:
    """东财 HTML 页面列表；默认 ``all``（全量），仅显式 ``false`` 时关闭。"""
    raw = (os.getenv("EASTMONEY_SKILL_HTML_PAGES") or "all").strip().lower()
    if raw in ("", "false", "0", "none", "off"):
        return []
    if raw in ("all", "*"):
        return list(ALL_HTML_PAGE_KINDS)
    return [k.strip() for k in raw.split(",") if k.strip()]


def _page_url_for_kind(code: str, kind: str, market: Optional[str] = None) -> str:
    c = normalize_stock_code(code)
    if kind == "quote":
        return quote_page_url(c, market)
    if kind == "f10":
        return f10_page_url(c, market)
    if kind == "news":
        return news_page_url(c, market)
    if kind == "report":
        return report_page_url(c, market)
    if kind == "zjlx":
        return zjlx_page_url(c, market)
    if kind == "notice":
        return notice_page_url(c, market)
    if kind == "stockdata":
        return stockdata_page_url(c, market)
    if kind == "guba":
        return guba_page_url(c, market)
    return ""


def _compact_page_result(
    kind: str,
    url: str,
    page: Dict[str, Any],
    *,
    max_chars: int,
) -> Dict[str, Any]:
    text = (
        page.get("markdown")
        or page.get("text")
        or ""
    )
    if len(text) > max_chars:
        text = text[:max_chars] + "\n…(正文已截断)"
    return {
        "kind": kind,
        "url": url,
        "success": bool(page.get("success")),
        "title": page.get("title"),
        "text": text,
        "error": page.get("error"),
        "source": "eastmoney_skill_html",
        "char_count": len(text),
    }


def fetch_stock_html_pages(
    code: str,
    *,
    market: Optional[str] = None,
    kinds: Optional[List[str]] = None,
    use_cache: bool = True,
) -> Dict[str, Any]:
    """
    按配置打开多只东财 HTML 页，返回页面正文（供 LLM/复盘阅读，非 skill 报告模板）。
    """
    if not skill_html_pages_enabled():
        return {"success": False, "error": "EASTMONEY_SKILL_USE_HTML=false", "pages": {}}

    want = kinds if kinds is not None else skill_html_page_kinds()
    if not want:
        return {"success": True, "pages": {}, "skipped": True}

    c = normalize_stock_code(code)
    max_chars = html_text_max_chars()
    pages: Dict[str, Any] = {}
    errors: List[str] = []

    for kind in want:
        url = _page_url_for_kind(c, kind, market)
        if not url:
            pages[kind] = {
                "kind": kind,
                "success": False,
                "error": "该市场不支持此页面",
            }
            continue
        cache_key = f"{datetime.now(_CN_TZ).strftime('%Y-%m-%d')}_{c}_{kind}"
        page = fetch_page_via_skill(url, use_cache=use_cache, cache_key=cache_key)
        compact = _compact_page_result(kind, url, page, max_chars=max_chars)
        pages[kind] = compact
        if not compact.get("success"):
            err = str(compact.get("error") or "页面抓取失败")
            errors.append(f"{kind}:{err[:80]}")

    ok = any(p.get("success") for p in pages.values())
    return {
        "success": ok,
        "code": c,
        "pages": pages,
        "errors": errors,
        "source": "eastmoney_skill_html_bundle",
    }


def fetch_page_via_skill(url: str, *, use_cache: bool = False, cache_key: str = "") -> Dict[str, Any]:
    """Playwright 打开 URL，返回 ``fetch_stock.py --url`` 的 JSON。"""
    if not skill_html_pages_enabled():
        return {"success": False, "error": "EASTMONEY_SKILL_USE_HTML=false"}

    cache_path = _cache_dir() / f"url_{hash(url) & 0xFFFFFFFF:08x}.json"
    if use_cache and cache_key:
        cache_path = _cache_dir() / f"{cache_key}.json"
        hit = _read_cache(cache_path)
        if hit:
            return hit

    _throttle_page_fetch()
    from data_provider.stock_analyzer_skill_runner import run_upstream_url

    result = run_upstream_url(url)
    if use_cache and cache_key and result.get("success"):
        _write_cache(cache_path, result)
    return result


def _parse_quote_from_text(text: str) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    if not text:
        return out
    for pat, key in (
        (r"最新[价价]?\s*[:：]?\s*([\d,.]+)", "price"),
        (r"当前价\s*[:：]?\s*([\d,.]+)", "price"),
        (r"涨跌幅\s*[:：]?\s*([-\d.]+%)", "change_percent"),
    ):
        m = re.search(pat, text)
        if m and key not in out:
            out[key] = m.group(1).replace(",", "")
    return out


def fetch_quote_via_html(
    code: str,
    *,
    market: Optional[str] = None,
    use_cache: bool = True,
) -> Dict[str, Any]:
    """行情页 HTML → 解析价量（API 失败时的 fallback）。"""
    c = normalize_stock_code(code)
    path = _cache_path("quote_html", c)
    if use_cache:
        hit = _read_cache(path)
        if hit and hit.get("parsed"):
            return hit

    url = quote_page_url(c, market)
    page = fetch_page_via_skill(url)
    if not page.get("success"):
        return page

    text = page.get("text") or page.get("markdown") or ""
    parsed = _parse_quote_from_text(text)
    stock = page.get("stock_data") or {}
    if isinstance(stock, dict):
        parsed = {**stock, **{k: v for k, v in parsed.items() if v}}

    result = {
        "success": bool(parsed.get("price")),
        "code": c,
        "url": url,
        "parsed": parsed,
        "source": "eastmoney_skill_quote_html",
        "error": None if parsed.get("price") else "HTML 未解析到价格",
    }
    if use_cache and result.get("success"):
        _write_cache(path, result)
    return result


def fetch_fund_flow_via_html(
    code: str,
    *,
    market: Optional[str] = None,
    use_cache: bool = True,
) -> Dict[str, Any]:
    """zjlx 页 HTML → 主力净比（与 SKILL Step 5 一致）。"""
    from data_provider.eastmoney_skill_bridge import fetch_fund_flow_via_browser

    c = normalize_stock_code(code)
    path = _cache_path("zjlx", c)
    if use_cache:
        hit = _read_cache(path)
        if hit and hit.get("success"):
            return hit

    ff = fetch_fund_flow_via_browser(code, market=market, force=True)
    if use_cache and ff.get("success"):
        _write_cache(path, ff)
    return ff
