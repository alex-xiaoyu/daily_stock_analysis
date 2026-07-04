# -*- coding: utf-8 -*-
"""
东财 skill **数据层**（拉数 only）。

- 优先：vendored ``scripts/vendor/stock_analyzer_skill/fetch_stock.py``
- 失败：内联 ``push2`` ``stock/get``（与上游同源 API）
- **打分 / 复盘 / 报告**：见 ``src/``，勿在本模块做 skill 模板打分

高层入口：``data_provider.stock_analyzer_skill_data.fetch_skill_stock_data``
"""

from __future__ import annotations

import logging
import os
import re
import time
from typing import Any, Dict, Optional

import requests

from data_provider.base import normalize_stock_code
from data_provider.realtime_types import RealtimeSource, UnifiedRealtimeQuote, safe_float

logger = logging.getLogger(__name__)

_STOCK_GET = "https://push2.eastmoney.com/api/qt/stock/get"
_SEARCH = "https://searchadapter.eastmoney.com/api/suggest/get"


def is_eastmoney_skill_enabled() -> bool:
    return os.getenv("EASTMONEY_SKILL_ENABLED", "true").lower() != "false"


def is_eastmoney_skill_browser_enabled() -> bool:
    return os.getenv("EASTMONEY_SKILL_BROWSER", "false").lower() == "true"


def is_eastmoney_skill_html_enabled() -> bool:
    """Playwright 打开东财页面（zjlx/quote 等）；默认开，与 skill 一致。"""
    if os.getenv("EASTMONEY_SKILL_USE_HTML", "true").lower() == "false":
        return False
    return is_eastmoney_skill_enabled()


def _skill_browser_allowed(*, force: bool = False) -> bool:
    return force or is_eastmoney_skill_browser_enabled() or is_eastmoney_skill_html_enabled()


def secid_for_code(code: str, market: str) -> str:
    market = (market or "auto").lower()
    c = normalize_stock_code(code)
    if market == "hk":
        return f"116.{c.zfill(5)}"
    if market == "us":
        return f"105.{c.upper()}"
    if market == "sh":
        return f"1.{c}"
    if market in ("sz", "bj"):
        return f"0.{c}"
    if c.startswith("6"):
        return f"1.{c}"
    if c.startswith(("0", "3", "8", "4")):
        return f"0.{c}"
    if len(c) == 5:
        return f"116.{c}"
    return f"105.{c.upper()}"


def _market_tag(code: str, market: Optional[str] = None) -> str:
    if market and market.lower() != "auto":
        return market.lower()
    c = normalize_stock_code(code)
    if len(c) == 5:
        return "hk"
    if c.isdigit():
        if c.startswith("6"):
            return "sh"
        if c.startswith(("0", "3", "8", "4")):
            return "sz"
    return "us"


def search_stock_code(name: str) -> Optional[Dict[str, str]]:
    params = {
        "input": name,
        "type": "14",
        "token": "D43BF722C8E33BDC906FB84D85E326E8",
        "count": "5",
    }
    headers = {
        "User-Agent": "Mozilla/5.0",
        "Referer": "https://quote.eastmoney.com/",
    }
    try:
        resp = requests.get(_SEARCH, params=params, headers=headers, timeout=15)
        resp.raise_for_status()
        data = resp.json()
        rows = (data.get("QuotationCodeTable") or {}).get("Data") or []
        if not rows:
            return None
        first = rows[0]
        code = str(first.get("Code") or "")
        mkt = str(first.get("MktNum") or "")
        market = {
            "1": "sh",
            "0": "sz",
            "116": "hk",
            "105": "us",
        }.get(mkt, "auto")
        return {
            "code": code,
            "name": str(first.get("Name") or ""),
            "market": market,
            "secid": f"{mkt}.{code}",
        }
    except Exception as exc:
        logger.debug("[EastmoneySkill] search %s: %s", name, exc)
        return None


def _fetch_stock_snapshot_inline(
    code: str,
    *,
    market: Optional[str] = None,
    retry: int = 3,
) -> Dict[str, Any]:
    """内联复刻上游 API 模式（仅在上游脚本失败时使用）。"""
    m = _market_tag(code, market)
    c = normalize_stock_code(code)
    result: Dict[str, Any] = {
        "success": False,
        "code": c,
        "market": m.upper(),
        "data": {},
        "error": None,
        "source": "eastmoney_skill_stock_get",
        "fetch_time": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
    secid = secid_for_code(c, m)
    params = {
        "secid": secid,
        "fields": (
            "f43,f44,f45,f46,f47,f48,f49,f50,f51,f52,f55,f57,f58,f60,"
            "f116,f117,f162,f163,f167,f168,f169,f170"
        ),
        "ut": "fa5fd1943c7b386f172d6893dbfba10b",
    }
    headers = {
        "User-Agent": "Mozilla/5.0",
        "Referer": "https://quote.eastmoney.com/",
    }
    api_data = None
    last_err: Optional[Exception] = None
    for attempt in range(max(1, retry)):
        try:
            resp = requests.get(_STOCK_GET, params=params, headers=headers, timeout=15)
            resp.raise_for_status()
            api_data = resp.json()
            break
        except Exception as exc:
            last_err = exc
            if attempt < retry - 1:
                time.sleep(1)
    if not api_data or api_data.get("rc") != 0 or not api_data.get("data"):
        result["error"] = str(last_err or "API返回数据为空")
        return result

    raw = api_data["data"]

    def _p(val: Any, div: int = 100) -> Optional[float]:
        if val is None or val == "-":
            return None
        try:
            return float(val) / div
        except (TypeError, ValueError):
            return None

    def _amount(val: Any) -> Any:
        if val is None or val == "-":
            return None
        try:
            v = float(val)
            if v >= 1e12:
                return f"{v / 1e12:.2f}万亿"
            if v >= 1e8:
                return f"{v / 1e8:.2f}亿"
            if v >= 1e4:
                return f"{v / 1e4:.2f}万"
            return f"{v:.2f}"
        except (TypeError, ValueError):
            return None

    data = {
        "code": str(raw.get("f57") or c),
        "name": str(raw.get("f58") or ""),
        "price": _p(raw.get("f43")),
        "change_amount": _p(raw.get("f169")),
        "change_pct": _p(raw.get("f170")),
        "open": _p(raw.get("f46")),
        "pre_close": _p(raw.get("f60")),
        "high": _p(raw.get("f44")),
        "low": _p(raw.get("f45")),
        "turnover_rate": _p(raw.get("f168")),
        "volume_ratio": _p(raw.get("f50")),
        "pe": _p(raw.get("f162")) or _p(raw.get("f163")),
        "pb": _p(raw.get("f167")),
        "amount": _amount(raw.get("f48")),
        "volume": raw.get("f47"),
        "market_cap": _amount(raw.get("f116")),
        "float_cap": _amount(raw.get("f117")),
        "limit_up": _p(raw.get("f51")),
        "limit_down": _p(raw.get("f52")),
    }
    try:
        from data_provider.eastmoney_skill_pages import quote_page_url, zjlx_page_url, f10_page_url

        urls = {
            "quote": quote_page_url(c, m),
            "fund_flow": zjlx_page_url(c, m) if m in ("sh", "sz", "bj") else "",
        }
        f10 = f10_page_url(c, m)
        if f10:
            urls["f10"] = f10
        result["urls"] = {k: v for k, v in urls.items() if v}
    except Exception:
        pass
    result["data"] = data
    if data.get("price") is not None:
        result["success"] = True
    else:
        result["error"] = "无有效价格"
    return result


def fetch_stock_snapshot(
    code: str,
    *,
    market: Optional[str] = None,
    retry: int = 3,
) -> Dict[str, Any]:
    """优先上游 fetch_stock.py，失败再内联 API。"""
    if not is_eastmoney_skill_enabled():
        return {
            "success": False,
            "error": "EASTMONEY_SKILL_ENABLED=false",
            "source": "eastmoney_skill",
        }
    m = _market_tag(code, market)
    try:
        from data_provider.stock_analyzer_skill_runner import (
            run_upstream_fetch,
            use_upstream_script,
        )

        if use_upstream_script():
            upstream = run_upstream_fetch(code, market=m)
            if upstream.get("success"):
                logger.info("[EastmoneySkill] 上游 fetch_stock.py: %s", code)
                return upstream
            logger.warning(
                "[EastmoneySkill] 上游失败，内联 fallback: %s",
                upstream.get("error"),
            )
    except Exception as exc:
        logger.warning("[EastmoneySkill] 上游异常: %s", exc)

    inline = _fetch_stock_snapshot_inline(code, market=market, retry=retry)
    if inline.get("success"):
        return inline

    if is_eastmoney_skill_html_enabled():
        try:
            from data_provider.eastmoney_skill_pages import fetch_quote_via_html

            html = fetch_quote_via_html(code, market=market)
            if html.get("success"):
                parsed = html.get("parsed") or {}
                price = safe_float(parsed.get("price"))
                cp = parsed.get("change_percent")
                if isinstance(cp, str) and cp.endswith("%"):
                    try:
                        cp = float(cp.rstrip("%"))
                    except ValueError:
                        cp = None
                if price is not None:
                    logger.info("[EastmoneySkill] quote HTML fallback: %s", code)
                    return {
                        "success": True,
                        "code": normalize_stock_code(code),
                        "market": m.upper(),
                        "data": {
                            "code": normalize_stock_code(code),
                            "price": price,
                            "change_pct": safe_float(cp),
                            "change_percent": parsed.get("change_percent"),
                        },
                        "source": "eastmoney_skill_quote_html",
                        "urls": {"quote": html.get("url")},
                    }
        except Exception as exc:
            logger.debug("[EastmoneySkill] quote HTML %s: %s", code, exc)

    return inline


def snapshot_to_unified_quote(snapshot: Dict[str, Any]) -> Optional[UnifiedRealtimeQuote]:
    if not snapshot.get("success"):
        return None
    d = snapshot.get("data") or {}
    code = normalize_stock_code(str(d.get("code") or snapshot.get("code") or ""))
    if not code:
        return None
    price = safe_float(d.get("price"))
    if price is None and isinstance(d.get("price"), str):
        try:
            price = float(str(d.get("price")).replace(",", ""))
        except ValueError:
            price = None
    cp = d.get("change_pct")
    if cp is None and isinstance(d.get("change_percent"), str):
        text = str(d.get("change_percent")).rstrip("%")
        try:
            cp = float(text)
        except ValueError:
            cp = None
    tr = d.get("turnover_rate")
    if tr is None and isinstance(d.get("turnover"), str):
        text = str(d.get("turnover")).rstrip("%")
        try:
            tr = float(text)
        except ValueError:
            tr = None
    return UnifiedRealtimeQuote(
        code=code,
        name=str(d.get("name") or ""),
        source=RealtimeSource.AKSHARE_EM,
        price=price,
        change_pct=safe_float(cp),
        change_amount=safe_float(d.get("change_amount") or d.get("change")),
        open_price=safe_float(d.get("open")),
        high=safe_float(d.get("high")),
        low=safe_float(d.get("low")),
        pre_close=safe_float(d.get("pre_close") or d.get("prev_close")),
        turnover_rate=safe_float(tr),
        volume_ratio=safe_float(d.get("volume_ratio")),
        pe_ratio=safe_float(d.get("pe")),
        pb_ratio=safe_float(d.get("pb")),
        amount=safe_float(d.get("amount")),
    )


def get_realtime_quote_via_skill(stock_code: str) -> Optional[UnifiedRealtimeQuote]:
    if not is_eastmoney_skill_enabled():
        return None
    return snapshot_to_unified_quote(fetch_stock_snapshot(stock_code))


def _parse_ratio_pct(text: str) -> Optional[float]:
    m = re.search(r"([-\d.]+)\s*%", text or "")
    if not m:
        return None
    return safe_float(m.group(1))


def fetch_fund_flow_via_browser(
    code: str,
    *,
    market: Optional[str] = None,
    wait_seconds: int = 4,
    force: bool = False,
) -> Dict[str, Any]:
    """资金流：优先上游 ``fetch_stock.py --fund-flow``（Playwright 读 zjlx 页主力净比）。"""
    result: Dict[str, Any] = {
        "success": False,
        "source": "stock_analyzer_skill_fund_flow",
        "data": {},
        "error": None,
    }
    if not _skill_browser_allowed(force=force):
        result["error"] = "EASTMONEY_SKILL_USE_HTML=false 且 EASTMONEY_SKILL_BROWSER=false"
        return result
    m = _market_tag(code, market)
    try:
        from data_provider.stock_analyzer_skill_runner import run_upstream_fetch

        upstream = run_upstream_fetch(code, market=m, fund_flow=True)
        if upstream.get("success"):
            data = upstream.get("data") or {}
            ratio = _parse_ratio_pct(
                str(data.get("main_ratio") or data.get("main_ratio_text") or "")
            )
            result["success"] = True
            result["data"] = {
                "main_net_ratio_pct": ratio,
                "main_flow_text": data.get("main_flow") or data.get("main_flow_text"),
                "main_flow_5d_text": data.get("main_flow_5d") or data.get("main_flow_5d_text"),
                "main_flow_10d_text": data.get("main_flow_10d") or data.get("main_flow_10d_text"),
                "super_large_flow_text": data.get("super_large_flow"),
                "large_flow_text": data.get("large_flow"),
                "medium_flow_text": data.get("medium_flow"),
                "small_flow_text": data.get("small_flow"),
            }
            result["source"] = upstream.get(
                "source", "stock_analyzer_skill_script_fund_flow"
            )
            return result
        result["error"] = upstream.get("error")
    except Exception as exc:
        result["error"] = str(exc)
    return result
