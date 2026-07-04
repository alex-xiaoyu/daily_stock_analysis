# -*- coding: utf-8 -*-
"""跟踪复盘：程序侧补全行情/资金/筹码/基本面/新闻，供 LLM 或 Agent 使用。"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from data_provider.base import DataFetcherManager, normalize_stock_code
from src.config import Config, get_config

logger = logging.getLogger(__name__)


def _fundamental_has_usable_blocks(compact: Dict[str, Any]) -> bool:
    coverage = compact.get("coverage") or {}
    if not isinstance(coverage, dict):
        return False
    return any(str(status) in ("ok", "partial") for status in coverage.values())


def _fundamental_gap_detail(compact: Dict[str, Any]) -> str:
    status = str(compact.get("status") or "")
    coverage = compact.get("coverage") or {}
    if not isinstance(coverage, dict):
        return f"status={status} coverage=空"
    failed = [k for k, v in coverage.items() if str(v) == "failed"]
    unsupported = [k for k, v in coverage.items() if str(v) == "not_supported"]
    parts = [f"status={status}"]
    if failed:
        parts.append(f"failed={failed}")
    if unsupported:
        parts.append(f"not_supported={unsupported}")
    return " ".join(parts)


def _fetch_review_news(
    code: str,
    name: str,
    *,
    config: Config,
) -> Dict[str, Any]:
    """SearXNG/付费搜索失败后尝试东财个股新闻（AkShare，无需 Key）。"""
    from src.agent.tools.search_tools import _handle_search_stock_news

    news = _handle_search_stock_news(code, name)
    if isinstance(news, dict) and news.get("success") and (
        news.get("results") or news.get("items")
    ):
        return news

    if not getattr(config, "stock_memory_akshare_news_fallback", True):
        return news if isinstance(news, dict) else {"error": "新闻搜索失败"}

    err_primary = ""
    if isinstance(news, dict):
        err_primary = str(news.get("error") or "搜索无结果")

    try:
        from src.services.stock_news_fallback import build_stock_news_fallback_response

        response = build_stock_news_fallback_response(code, name, max_items=8)
        if response and response.success and response.results:
            provider = response.provider or "fallback"
            logger.info(
                "[StockMemory] %s 新闻改用兜底 %s (%s 条)",
                code,
                provider,
                len(response.results),
            )
            return {
                "query": response.query,
                "provider": response.provider,
                "success": True,
                "fallback": True,
                "primary_error": err_primary[:200] if err_primary else None,
                "results_count": len(response.results),
                "results": [
                    {
                        "title": r.title,
                        "snippet": r.snippet,
                        "url": r.url,
                        "source": r.source,
                        "published_date": r.published_date,
                    }
                    for r in response.results
                ],
            }
    except Exception as exc:
        logger.warning("[StockMemory] %s 东财新闻兜底失败: %s", code, exc)
        if isinstance(news, dict):
            news.setdefault("fallback_error", str(exc)[:120])
            return news
        return {
            "success": False,
            "error": f"{err_primary}; 东财兜底: {exc}"[:240],
        }

    if isinstance(news, dict):
        news["fallback"] = False
        if err_primary and not news.get("error"):
            news["error"] = err_primary
        return news
    return {"success": False, "error": err_primary or "所有搜索引擎都不可用或搜索失败"}


def _gap(key: str, label: str, detail: str) -> Dict[str, str]:
    return {"key": key, "label": label, "detail": detail}


def _is_a_share_equity(code: str) -> bool:
    c = normalize_stock_code(code)
    if not c:
        return False
    if c.startswith(("sh", "sz", "bj")):
        c = c[2:]
    return c.isdigit() and len(c) == 6 and not c.startswith(("5", "1"))


def enrich_review_supplemental(
    code: str,
    name: str,
    *,
    fetcher: Optional[DataFetcherManager] = None,
    config: Optional[Config] = None,
    enrich_capital_flow: Optional[bool] = None,
    enrich_chip: Optional[bool] = None,
    enrich_fundamental: Optional[bool] = None,
    enrich_news: Optional[bool] = None,
) -> Dict[str, Any]:
    """
    为单只跟踪标的拉取补充数据（fail-open，不抛异常）。

    Returns:
        supplemental: 各块原始/压缩结果
        enrichment_gaps: 拉取失败或未支持的项（并入 facts.missing_data）
    """
    cfg = config or get_config()
    fetcher = fetcher or DataFetcherManager()
    code = normalize_stock_code(code)
    name = (name or code).strip()

    reflection_mode = getattr(cfg, "stock_memory_reflection_mode", True)
    do_capital = (
        enrich_capital_flow
        if enrich_capital_flow is not None
        else (not reflection_mode and getattr(cfg, "stock_memory_enrich_data", True))
    )
    do_chip = (
        enrich_chip
        if enrich_chip is not None
        else (
            getattr(cfg, "stock_memory_enrich_chip", False)
            if reflection_mode
            else getattr(cfg, "enable_chip_distribution", True)
        )
    )
    do_fundamental = (
        enrich_fundamental
        if enrich_fundamental is not None
        else (
            getattr(cfg, "stock_memory_enrich_fundamental", False)
            if reflection_mode
            else getattr(cfg, "stock_memory_enrich_data", True)
        )
    )
    do_news = (
        enrich_news
        if enrich_news is not None
        else getattr(cfg, "stock_memory_enrich_news", True)
    )

    supplemental: Dict[str, Any] = {}
    gaps: List[Dict[str, str]] = []

    # 数据层：上游 stock-analyzer-skill 程序；逻辑层：本仓库打分/复盘（不在此模块）
    skill_snap = None
    try:
        from data_provider.stock_analyzer_skill_data import (
            fetch_skill_complete_data,
            skill_data_enabled,
        )

        if skill_data_enabled():
            skill_snap = fetch_skill_complete_data(
                code,
                include_fund_flow=_is_a_share_equity(code),
            )
            if skill_snap.ok or skill_snap.fund_flow:
                supplemental["skill_data"] = {
                    "quote": skill_snap.realtime_dict(),
                    "fund_flow": skill_snap.capital_flow_dict(),
                    "html_pages": skill_snap.html_pages_dict(),
                    "urls": skill_snap.urls,
                    "source": skill_snap.source,
                }
                if skill_snap.ok:
                    supplemental["realtime"] = skill_snap.realtime_dict()
    except Exception as exc:
        logger.debug("[StockMemory] skill_data %s: %s", code, exc)

    # 实时行情（skill 未命中时再走 DataFetcherManager；仍失败则 Playwright 打开 quote 页）
    if not supplemental.get("realtime"):
        try:
            quote = fetcher.get_realtime_quote(code)
            if quote is not None:
                supplemental["realtime"] = {
                    "price": quote.price,
                    "change_pct": quote.change_pct,
                    "volume_ratio": quote.volume_ratio,
                    "turnover_rate": quote.turnover_rate,
                    "pe_ratio": quote.pe_ratio,
                    "source": getattr(quote.source, "value", str(quote.source)),
                }
            else:
                gaps.append(_gap("realtime", "实时行情", "各数据源均无报价"))
        except Exception as exc:
            logger.debug("[StockMemory] realtime %s: %s", code, exc)
            gaps.append(_gap("realtime", "实时行情", str(exc)[:120]))

        if not supplemental.get("realtime"):
            try:
                from data_provider.eastmoney_skill_pages import fetch_quote_via_html

                html_q = fetch_quote_via_html(code)
                if html_q.get("success"):
                    parsed = html_q.get("parsed") or {}
                    supplemental["realtime"] = {
                        "price": parsed.get("price"),
                        "change_pct": parsed.get("change_pct"),
                        "source": "eastmoney_skill_quote_html",
                    }
                    gaps = [g for g in gaps if g.get("key") != "realtime"]
            except Exception as exc:
                logger.debug("[StockMemory] quote HTML %s: %s", code, exc)

    # 主力资金（反思模式默认关闭，避免 timeout 拖垮复盘）
    if do_capital:
        if _is_a_share_equity(code):
            if skill_snap and skill_snap.fund_flow and not skill_snap.fund_flow.get("error"):
                supplemental["capital_flow"] = skill_snap.capital_flow_dict()
            try:
                if supplemental.get("capital_flow"):
                    cf = supplemental["capital_flow"]
                else:
                    from src.agent.tools.data_tools import _handle_get_capital_flow

                    supplemental["capital_flow"] = _handle_get_capital_flow(code)
                    cf = supplemental["capital_flow"]
                if isinstance(cf, dict) and cf.get("status") in (
                    "error",
                    "not_supported",
                ):
                    gaps.append(
                        _gap(
                            "capital_flow",
                            "主力资金",
                            str(cf.get("error") or cf.get("note") or cf.get("status")),
                        )
                    )
            except Exception as exc:
                logger.debug("[StockMemory] capital_flow %s: %s", code, exc)
                gaps.append(_gap("capital_flow", "主力资金", str(exc)[:120]))
        else:
            gaps.append(
                _gap("capital_flow", "主力资金", "非 A 股个股或指数类标的，跳过")
            )

    # 筹码
    if (
        do_chip
        and getattr(cfg, "enable_chip_distribution", True)
        and _is_a_share_equity(code)
    ):
        try:
            from src.agent.tools.data_tools import _handle_get_chip_distribution

            supplemental["chip"] = _handle_get_chip_distribution(code)
            chip = supplemental["chip"]
            if isinstance(chip, dict) and chip.get("error"):
                gaps.append(
                    _gap("chip", "筹码分布", str(chip.get("error"))[:120])
                )
        except Exception as exc:
            logger.debug("[StockMemory] chip %s: %s", code, exc)
            gaps.append(_gap("chip", "筹码分布", str(exc)[:120]))

    # 基本面（压缩；反思模式默认跳过）
    if not do_fundamental:
        supplemental["fundamental"] = {"status": "skipped", "reason": "reflection_mode"}
    else:
        try:
            from src.agent.tools.data_tools import _compact_fundamental_context

            budget = float(
                getattr(cfg, "stock_memory_fundamental_timeout_seconds", 45) or 45
            )
            fetch_timeout = float(
                getattr(cfg, "stock_memory_fundamental_fetch_timeout_seconds", 12) or 12
            )
            ctx = fetcher.get_fundamental_context(
                code,
                budget_seconds=budget,
                fetch_timeout_seconds=fetch_timeout,
            )
            compact = _compact_fundamental_context(ctx if isinstance(ctx, dict) else {})
            supplemental["fundamental"] = compact
            status = str(compact.get("status") or "")
            coverage = compact.get("coverage") or {}
            if not _fundamental_has_usable_blocks(compact):
                gaps.append(
                    _gap(
                        "fundamental",
                        "基本面/财报",
                        _fundamental_gap_detail(compact),
                    )
                )
            else:
                failed_only = [
                    k
                    for k, v in (coverage.items() if isinstance(coverage, dict) else [])
                    if str(v) == "failed"
                ]
                if failed_only:
                    gaps.append(
                        _gap(
                            "fundamental",
                            "基本面/财报(部分)",
                            f"以下块仍失败: {failed_only}",
                        )
                    )
        except Exception as exc:
            logger.debug("[StockMemory] fundamental %s: %s", code, exc)
            gaps.append(_gap("fundamental", "基本面/财报", str(exc)[:120]))

    # 新闻：付费/公共搜索 → 东财 AkShare 兜底
    if do_news:
        try:
            news = _fetch_review_news(code, name, config=cfg)
            supplemental["news_search"] = news
            if isinstance(news, dict) and news.get("error"):
                gaps.append(
                    _gap("news_search", "最新新闻", str(news.get("error"))[:120])
                )
            elif isinstance(news, dict) and not (
                news.get("results") or news.get("items")
            ):
                gaps.append(_gap("news_search", "最新新闻", "搜索无结果"))
        except Exception as exc:
            logger.debug("[StockMemory] news_search %s: %s", code, exc)
            gaps.append(_gap("news_search", "最新新闻", str(exc)[:120]))

    return {"supplemental": supplemental, "enrichment_gaps": gaps}


def merge_enrichment_into_facts(
    facts: Dict[str, Any],
    enrich: Dict[str, Any],
) -> Dict[str, Any]:
    """将 supplemental / enrichment_gaps 写入 facts。"""
    out = dict(facts)
    out["supplemental"] = enrich.get("supplemental") or {}
    gaps = list(enrich.get("enrichment_gaps") or [])
    out["enrichment_gaps"] = gaps
    existing = list(out.get("missing_data") or [])
    seen = {str(m.get("key")) for m in existing if isinstance(m, dict)}
    for gap in gaps:
        key = str(gap.get("key") or "")
        if key and key not in seen:
            existing.append(gap)
            seen.add(key)
    out["missing_data"] = existing
    return out
