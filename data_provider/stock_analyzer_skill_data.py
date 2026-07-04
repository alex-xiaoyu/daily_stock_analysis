# -*- coding: utf-8 -*-
"""
[AltenLi/stock-analyzer-skill](https://github.com/AltenLi/stock-analyzer-skill) 数据层（仅此）。

- **只负责拉数**：vendored ``scripts/vendor/stock_analyzer_skill/fetch_stock.py``
- **不负责打分/报告/HTML**：打分、复盘、跟踪池逻辑在 ``src/``（本仓库）

用法::

    from data_provider.stock_analyzer_skill_data import fetch_skill_stock_data

    snap = fetch_skill_complete_data("600519")
    if snap.ok:
        ...  # 交给 stock_memory / pipeline 自己的规则与 Agent
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field
from typing import Any, Dict, Optional

from data_provider.base import normalize_stock_code
from data_provider.realtime_types import RealtimeSource, UnifiedRealtimeQuote, safe_float

logger = logging.getLogger(__name__)


def skill_data_enabled() -> bool:
    return os.getenv("EASTMONEY_SKILL_ENABLED", "true").lower() != "false"


def skill_fund_flow_enabled() -> bool:
    if os.getenv("EASTMONEY_SKILL_BROWSER", "false").lower() == "true":
        return True
    from data_provider.eastmoney_skill_bridge import is_eastmoney_skill_html_enabled

    return is_eastmoney_skill_html_enabled()


def skill_complete_data_enabled() -> bool:
    """与上游 skill 一致拉全量行情 + zjlx 资金流（默认开）。"""
    if os.getenv("EASTMONEY_SKILL_COMPLETE_DATA", "true").lower() == "false":
        return False
    return skill_data_enabled()


def skill_html_bundle_enabled() -> bool:
    """complete 流程默认附带东财 HTML 全页正文。"""
    if os.getenv("EASTMONEY_SKILL_HTML_BUNDLE", "true").lower() == "false":
        return False
    from data_provider.eastmoney_skill_pages import skill_html_page_kinds

    return bool(skill_html_page_kinds())


def skill_auto_fetch_all() -> bool:
    """为 True 时不再按场景缩减抓取面（默认 True）。"""
    return os.getenv("EASTMONEY_SKILL_AUTO_FETCH_ALL", "true").lower() != "false"


@dataclass
class SkillStockData:
    """上游 skill 程序一次拉取的标准化结果。"""

    code: str
    name: str = ""
    ok: bool = False
    error: Optional[str] = None
    source: str = "stock_analyzer_skill"
    quote: Dict[str, Any] = field(default_factory=dict)
    fund_flow: Dict[str, Any] = field(default_factory=dict)
    urls: Dict[str, str] = field(default_factory=dict)
    raw_quote: Dict[str, Any] = field(default_factory=dict)
    raw_fund_flow: Dict[str, Any] = field(default_factory=dict)
    html_pages: Dict[str, Any] = field(default_factory=dict)

    def realtime_dict(self) -> Dict[str, Any]:
        """供本仓库 enrich / 复盘消费，不含 skill 打分。"""
        return {
            "price": self.quote.get("price"),
            "change_pct": self.quote.get("change_pct"),
            "change_amount": self.quote.get("change_amount"),
            "volume_ratio": self.quote.get("volume_ratio"),
            "turnover_rate": self.quote.get("turnover_rate"),
            "pe_ratio": self.quote.get("pe_ratio"),
            "pb_ratio": self.quote.get("pb_ratio"),
            "amount": self.quote.get("amount"),
            "volume": self.quote.get("volume"),
            "market_cap": self.quote.get("market_cap"),
            "float_cap": self.quote.get("float_cap"),
            "limit_up": self.quote.get("limit_up"),
            "limit_down": self.quote.get("limit_down"),
            "open": self.quote.get("open"),
            "high": self.quote.get("high"),
            "low": self.quote.get("low"),
            "pre_close": self.quote.get("pre_close"),
            "source": self.source,
            "data_layer": "stock_analyzer_skill",
        }

    def capital_flow_dict(self) -> Dict[str, Any]:
        """主力净比等（来自 skill --fund-flow，若有）。"""
        if not self.fund_flow:
            return {}
        out: Dict[str, Any] = {
            "source": self.fund_flow.get("source", self.source),
            "data_layer": "stock_analyzer_skill",
        }
        if self.fund_flow.get("main_net_ratio_pct") is not None:
            out["main_net_ratio_pct"] = self.fund_flow.get("main_net_ratio_pct")
        if self.fund_flow.get("main_flow_text"):
            out["main_net_inflow_text"] = self.fund_flow.get("main_flow_text")
        if self.fund_flow.get("main_flow_5d_text"):
            out["inflow_5d_text"] = self.fund_flow.get("main_flow_5d_text")
        if self.fund_flow.get("main_flow_10d_text"):
            out["inflow_10d_text"] = self.fund_flow.get("main_flow_10d_text")
        for key in (
            "super_large_flow_text",
            "large_flow_text",
            "medium_flow_text",
            "small_flow_text",
        ):
            if self.fund_flow.get(key):
                out[key] = self.fund_flow.get(key)
        return out

    def html_pages_dict(self) -> Dict[str, Any]:
        """东财页面正文摘要（浏览器可见内容），供复盘 LLM 直接阅读。"""
        if not self.html_pages:
            return {}
        pages = self.html_pages.get("pages") if isinstance(self.html_pages, dict) else {}
        if not isinstance(pages, dict):
            return {}
        out: Dict[str, Any] = {
            "source": self.html_pages.get("source", "eastmoney_skill_html"),
            "data_layer": "stock_analyzer_skill",
        }
        for kind, block in pages.items():
            if not isinstance(block, dict) or not block.get("success"):
                continue
            out[kind] = {
                "url": block.get("url"),
                "title": block.get("title"),
                "text": block.get("text"),
            }
        return out

    def to_unified_quote(self) -> Optional[UnifiedRealtimeQuote]:
        if not self.ok or self.quote.get("price") is None:
            return None
        return UnifiedRealtimeQuote(
            code=self.code,
            name=self.name,
            source=RealtimeSource.AKSHARE_EM,
            price=safe_float(self.quote.get("price")),
            change_pct=safe_float(self.quote.get("change_pct")),
            change_amount=safe_float(self.quote.get("change_amount")),
            open_price=safe_float(self.quote.get("open")),
            high=safe_float(self.quote.get("high")),
            low=safe_float(self.quote.get("low")),
            pre_close=safe_float(self.quote.get("pre_close")),
            turnover_rate=safe_float(self.quote.get("turnover_rate")),
            volume_ratio=safe_float(self.quote.get("volume_ratio")),
            pe_ratio=safe_float(self.quote.get("pe_ratio")),
            pb_ratio=safe_float(self.quote.get("pb_ratio")),
            amount=safe_float(self.quote.get("amount")),
        )


def _normalize_quote_payload(payload: Dict[str, Any]) -> SkillStockData:
    code = normalize_stock_code(
        str((payload.get("data") or {}).get("code") or payload.get("code") or "")
    )
    d = payload.get("data") or {}
    name = str(d.get("name") or payload.get("search_name") or "")
    quote: Dict[str, Any] = {
        "code": code,
        "name": name,
        "price": safe_float(d.get("price")),
        "change_pct": safe_float(d.get("change_pct")),
        "change_amount": safe_float(d.get("change_amount")),
        "open": safe_float(d.get("open") or d.get("open_num")),
        "high": safe_float(d.get("high") or d.get("high_num")),
        "low": safe_float(d.get("low") or d.get("low_num")),
        "pre_close": safe_float(d.get("pre_close") or d.get("prev_close_num")),
        "turnover_rate": safe_float(d.get("turnover_rate")),
        "volume_ratio": safe_float(d.get("volume_ratio")),
        "pe_ratio": safe_float(d.get("pe") or d.get("pe_num")),
        "pb_ratio": safe_float(d.get("pb") or d.get("pb_num")),
        "amount": d.get("amount") if d.get("amount") not in (None, "-") else safe_float(d.get("amount")),
        "volume": d.get("volume"),
        "market_cap": d.get("market_cap"),
        "float_cap": d.get("float_cap"),
        "limit_up": safe_float(d.get("limit_up") or d.get("limit_up_num")),
        "limit_down": safe_float(d.get("limit_down") or d.get("limit_down_num")),
    }
    urls = payload.get("urls") if isinstance(payload.get("urls"), dict) else {}
    ok = payload.get("success") and quote.get("price") is not None
    return SkillStockData(
        code=code,
        name=name,
        ok=bool(ok),
        error=None if ok else str(payload.get("error") or "无有效价格"),
        source=str(payload.get("source") or "stock_analyzer_skill"),
        quote=quote,
        urls=urls,
        raw_quote=payload,
    )


def _attach_skill_urls(snap: SkillStockData, market: str) -> None:
    if snap.urls:
        return
    try:
        from data_provider.eastmoney_skill_pages import (
            f10_page_url,
            quote_page_url,
            zjlx_page_url,
        )

        m = market if market != "auto" else "sh"
        from data_provider.eastmoney_skill_pages import (
            guba_page_url,
            news_page_url,
            notice_page_url,
            report_page_url,
            stockdata_page_url,
        )

        snap.urls = {
            "quote": quote_page_url(snap.code, m),
            "fund_flow": zjlx_page_url(snap.code, m),
        }
        for key, fn in (
            ("f10", f10_page_url),
            ("news", news_page_url),
            ("report", report_page_url),
            ("notice", notice_page_url),
            ("stockdata", stockdata_page_url),
            ("guba", guba_page_url),
        ):
            u = fn(snap.code, m)
            if u:
                snap.urls[key] = u
    except Exception:
        pass


def _merge_fund_flow(snap: SkillStockData, ff: Dict[str, Any]) -> None:
    if ff.get("success"):
        data = ff.get("data") or {}
        snap.fund_flow = {
            "main_flow_text": data.get("main_flow_text"),
            "main_net_ratio_pct": data.get("main_net_ratio_pct"),
            "main_flow_5d_text": data.get("main_flow_5d_text"),
            "main_flow_10d_text": data.get("main_flow_10d_text"),
            "super_large_flow_text": data.get("super_large_flow_text"),
            "large_flow_text": data.get("large_flow_text"),
            "medium_flow_text": data.get("medium_flow_text"),
            "small_flow_text": data.get("small_flow_text"),
            "source": ff.get("source", "stock_analyzer_skill_fund_flow"),
        }
        snap.raw_fund_flow = ff
    else:
        snap.fund_flow = {"error": ff.get("error"), "source": ff.get("source")}


def fetch_skill_complete_data(
    code: str,
    *,
    market: Optional[str] = None,
    include_fund_flow: bool = True,
    include_html_pages: Optional[bool] = None,
) -> SkillStockData:
    """
    与 stock-analyzer-skill 数据层一致：API 行情 + zjlx 资金流 + 可选多页 HTML 正文。

    HTML 正文为浏览器可见文本（quote/F10/新闻/研报等），供本仓库 LLM 阅读；
    不做 skill 打分/HTML 报告模板。
    """
    if not skill_data_enabled():
        return SkillStockData(
            code=normalize_stock_code(code),
            ok=False,
            error="EASTMONEY_SKILL_ENABLED=false",
        )

    from data_provider.eastmoney_skill_bridge import (
        fetch_fund_flow_via_browser,
        fetch_stock_snapshot,
    )

    m = (market or "auto").lower()
    raw = fetch_stock_snapshot(code, market=m if m != "auto" else None)
    snap = _normalize_quote_payload(raw)
    _attach_skill_urls(snap, m)

    want_flow = include_fund_flow and skill_fund_flow_enabled()
    if want_flow:
        ff = fetch_fund_flow_via_browser(
            snap.code,
            market=m if m != "auto" else None,
            force=True,
        )
        _merge_fund_flow(snap, ff)
        # skill --fund-flow 会在 API 有行情时合并价量；若仅有资金流成功也视为部分可用
        if not snap.ok and snap.fund_flow.get("main_net_ratio_pct") is not None:
            snap.ok = True
            snap.error = None

    want_html = skill_html_bundle_enabled() and skill_auto_fetch_all()
    if include_html_pages is False:
        want_html = False
    elif include_html_pages is True:
        want_html = True
    if want_html:
        try:
            from data_provider.eastmoney_skill_pages import fetch_stock_html_pages

            bundle = fetch_stock_html_pages(
                snap.code,
                market=m if m != "auto" else None,
            )
            snap.html_pages = bundle
            if bundle.get("success") and not snap.ok:
                snap.ok = True
                snap.error = None
        except Exception as exc:
            logger.debug("[SkillData] html_pages %s: %s", snap.code, exc)
            snap.html_pages = {"success": False, "error": str(exc), "pages": {}}

    return snap


def fetch_skill_stock_data(
    code: str,
    *,
    market: Optional[str] = None,
    include_fund_flow: bool = False,
) -> SkillStockData:
    """兼容入口；``skill_complete_data_enabled`` 时等同 ``fetch_skill_complete_data``。"""
    if skill_complete_data_enabled():
        return fetch_skill_complete_data(
            code,
            market=market,
            include_fund_flow=include_fund_flow or skill_fund_flow_enabled(),
        )
    return fetch_skill_complete_data(
        code,
        market=market,
        include_fund_flow=include_fund_flow,
    )


def _parse_ratio(val: Any) -> Optional[float]:
    if val is None:
        return None
    if isinstance(val, (int, float)):
        return float(val)
    text = str(val).strip()
    if text.endswith("%"):
        text = text[:-1]
    try:
        return float(text)
    except ValueError:
        return None
