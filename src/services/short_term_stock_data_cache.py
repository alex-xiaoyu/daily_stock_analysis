# -*- coding: utf-8 -*-
"""短线复盘：按基准日缓存个股 skill 全量数据（供评分/次日推荐，与 LLM 报告解耦）。"""

from __future__ import annotations

import json
import logging
import os
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

from data_provider.base import normalize_stock_code

logger = logging.getLogger(__name__)
_CN_TZ = timezone(timedelta(hours=8))
_CACHE_VERSION = 1


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def stock_data_dir(bar_date: str) -> Path:
    d = _repo_root() / "data" / "short_term_stock_data" / bar_date.strip()[:10]
    d.mkdir(parents=True, exist_ok=True)
    return d


def stock_data_path(bar_date: str, code: str) -> Path:
    return stock_data_dir(bar_date) / f"{normalize_stock_code(code)}.json"


def _snap_to_payload(snap: Any) -> Dict[str, Any]:
    from data_provider.stock_analyzer_skill_data import SkillStockData

    if isinstance(snap, SkillStockData):
        return {
            "cache_version": _CACHE_VERSION,
            "code": snap.code,
            "name": snap.name,
            "ok": snap.ok,
            "error": snap.error,
            "source": snap.source,
            "quote": snap.quote,
            "fund_flow": snap.fund_flow,
            "urls": snap.urls,
            "html_pages": snap.html_pages,
            "chip_distribution": getattr(snap, "chip_distribution", None),
            "fetched_at": datetime.now(_CN_TZ).isoformat(timespec="seconds"),
        }
    return dict(snap)


def save_stock_data_snapshot(bar_date: str, snap: Any) -> Path:
    payload = _snap_to_payload(snap)
    path = stock_data_path(bar_date, str(payload.get("code") or ""))
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def load_stock_data_snapshot(
    bar_date: str,
    code: str,
) -> Optional[Dict[str, Any]]:
    path = stock_data_path(bar_date, code)
    if not path.is_file():
        return None
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if int(raw.get("cache_version") or 0) != _CACHE_VERSION:
            return None
        return raw
    except Exception:
        return None


def skill_data_for_llm(
    raw: Optional[Dict[str, Any]],
    *,
    text_preview_chars: int = 200,
) -> Optional[Dict[str, Any]]:
    """LLM 用精简 skill_data：保留行情/资金；HTML 正文仅保留短预览，避免超上下文。"""
    if not raw:
        return None
    out: Dict[str, Any] = {}
    quote = raw.get("quote")
    fund_flow = raw.get("fund_flow")
    urls = raw.get("urls")
    if quote:
        out["quote"] = quote
    if fund_flow:
        out["fund_flow"] = fund_flow
    if urls:
        out["urls"] = urls
    pages = (raw.get("html_pages") or {}).get("pages") or {}
    html_summary: Dict[str, Any] = {}
    for key, page in pages.items():
        if not isinstance(page, dict):
            continue
        text = str(page.get("text") or "")
        preview = text[:text_preview_chars].replace("\n", " ").strip()
        if len(text) > text_preview_chars:
            preview = f"{preview}…"
        html_summary[str(key)] = {
            "success": page.get("success"),
            "title": page.get("title"),
            "char_count": page.get("char_count") or len(text),
            "preview": preview,
        }
    if html_summary:
        out["html_pages_summary"] = html_summary
    return out or None


def chip_prefetch_enabled() -> bool:
    """预拉/评分是否尝试落盘筹码（与 SHORT_TERM_ENRICH_CHIP 一致）。"""
    return os.getenv("SHORT_TERM_ENRICH_CHIP", "true").lower() != "false"


def chip_prefetch_delay_s() -> float:
    return max(0.0, float(os.getenv("SHORT_TERM_CHIP_PREFETCH_DELAY_S", "0.35") or 0.35))


def chip_distribution_usable(chip: Optional[Dict[str, Any]]) -> bool:
    if not chip or chip.get("error"):
        return False
    if chip.get("profit_ratio") is not None:
        return True
    if chip.get("concentration_90") is not None:
        return True
    return False


def fetch_chip_distribution_dict(code: str) -> Dict[str, Any]:
    """拉取筹码分布，返回可落盘 dict（含 error 字段时表示失败）。"""
    result: Dict[str, Any] = {}
    try:
        from src.agent.tools.data_tools import _handle_get_chip_distribution

        raw = _handle_get_chip_distribution(code)
        if isinstance(raw, dict):
            result = raw
    except Exception as exc:
        logger.debug("[ShortTerm] chip fetch %s: %s", code, exc)
    if chip_distribution_usable(result):
        return result
    try:
        from data_provider.akshare_repo_bridge import fetch_chip_dict

        bridged = fetch_chip_dict(code)
        if chip_distribution_usable(bridged):
            return bridged
    except Exception as exc:
        logger.debug("[ShortTerm] chip akshare_bridge %s: %s", code, exc)
    if result:
        return result
    return {"error": f"No chip distribution data available for {code}"}


def enrich_fund_flow_via_akshare(ff: Optional[Dict[str, Any]], code: str) -> Dict[str, Any]:
    """skill/zjlx 缺主力净比时，用 AKShare 个股资金流补全。"""
    base = dict(ff or {})
    if base.get("main_net_ratio_pct") is not None and not base.get("error"):
        return base
    try:
        from data_provider.akshare_repo_bridge import fetch_fund_flow_snapshot_fields

        extra = fetch_fund_flow_snapshot_fields(code)
        if extra.get("main_net_ratio_pct") is not None:
            merged = {**base, **extra}
            merged.pop("error", None)
            return merged
    except Exception as exc:
        logger.debug("[ShortTerm] fund_flow akshare_bridge %s: %s", code, exc)
    return base


def merge_chip_into_snapshot(bar_date: str, code: str, chip: Dict[str, Any]) -> None:
    """向已有个股缓存合并筹码字段。"""
    path = stock_data_path(bar_date, code)
    raw: Dict[str, Any]
    if path.is_file():
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            raw = {"cache_version": _CACHE_VERSION, "code": normalize_stock_code(code)}
    else:
        raw = {
            "cache_version": _CACHE_VERSION,
            "code": normalize_stock_code(code),
            "fetched_at": datetime.now(_CN_TZ).isoformat(timespec="seconds"),
        }
    raw["chip_distribution"] = chip
    raw["chip_fetched_at"] = datetime.now(_CN_TZ).isoformat(timespec="seconds")
    path.write_text(json.dumps(raw, ensure_ascii=False, indent=2), encoding="utf-8")


def cached_chip_for_scoring(bar_date: str, code: str) -> Optional[Dict[str, Any]]:
    """评分用：从缓存还原筹码 dict（与 get_chip_distribution 工具结构一致）。"""
    raw = load_stock_data_snapshot(bar_date, code)
    if not raw:
        return None
    chip = raw.get("chip_distribution")
    if not chip_distribution_usable(chip):
        return None
    return dict(chip)


def cached_fund_flow_for_scoring(bar_date: str, code: str) -> Optional[Dict[str, Any]]:
    """评分用：从缓存还原资金流 dict。"""
    raw = load_stock_data_snapshot(bar_date, code)
    if not raw:
        return None
    ff = raw.get("fund_flow") or {}
    if ff.get("error"):
        return None
    ratio = ff.get("main_net_ratio_pct")
    if ratio is None:
        return None
    return {
        "status": "ok",
        "source": "short_term_stock_data_cache",
        "main_net_ratio_pct": ratio,
        "main_flow_text": ff.get("main_flow_text"),
        "main_flow_5d_text": ff.get("main_flow_5d_text"),
        "main_flow_10d_text": ff.get("main_flow_10d_text"),
        "super_large_flow_text": ff.get("super_large_flow_text"),
        "large_flow_text": ff.get("large_flow_text"),
    }


def short_term_data_first_enabled() -> bool:
    return os.getenv("SHORT_TERM_DATA_FIRST", "true").lower() != "false"


def _has_usable_snapshot(raw: Optional[Dict[str, Any]], *, require_html: bool) -> bool:
    if not raw:
        return False
    ff = raw.get("fund_flow") or {}
    quote = raw.get("quote") or {}
    pages = (raw.get("html_pages") or {}).get("pages") or {}
    has_fund_flow = not ff.get("error") and ff.get("main_net_ratio_pct") is not None
    has_quote = any(
        quote.get(key) is not None
        for key in ("price", "change_pct", "amount", "turnover_rate", "volume_ratio")
    )
    has_html = any(
        isinstance(p, dict) and p.get("success") and p.get("text")
        for p in pages.values()
    )
    if require_html:
        return has_html
    return has_fund_flow or has_quote or has_html


def stock_data_readiness(
    bar_date: str,
    codes: List[str],
    *,
    require_html: bool = False,
) -> Dict[str, Any]:
    """检查基准日个股缓存是否满足分析前置条件。"""
    missing: List[str] = []
    ready: List[str] = []
    for code in codes:
        c = normalize_stock_code(code)
        if not c:
            continue
        raw = load_stock_data_snapshot(bar_date, c)
        if _has_usable_snapshot(raw, require_html=require_html):
            ready.append(c)
        else:
            missing.append(c)
    return {
        "bar_date": bar_date,
        "required": len(ready) + len(missing),
        "ready_count": len(ready),
        "missing_codes": missing,
        "ready": len(missing) == 0,
    }


def list_candidate_data_gaps(
    candidates: List[Dict[str, str]],
    bar_date: str,
    *,
    track_pool_codes: Set[str],
) -> List[str]:
    """候选池中缺 skill 快照或筹码的代码。"""
    bar_date = bar_date.strip()[:10]
    gaps: List[str] = []
    enrich_chip = chip_prefetch_enabled()
    for item in candidates:
        code = normalize_stock_code(str(item.get("code") or ""))
        if not code:
            continue
        raw = load_stock_data_snapshot(bar_date, code)
        full_html = code in track_pool_codes
        if not raw:
            gaps.append(code)
            continue
        if _snapshot_needs_skill_refresh(raw, full_html=full_html):
            gaps.append(code)
            continue
        if enrich_chip and not chip_distribution_usable(raw.get("chip_distribution")):
            gaps.append(code)
    return gaps


def ensure_short_term_stock_data(
    candidates: List[Dict[str, str]],
    bar_date: str,
    *,
    track_pool_codes: Set[str],
    force_refresh: bool = False,
) -> Dict[str, Any]:
    """数据优先：缺什么补什么，再进入评分/LLM。"""
    bar_date = bar_date.strip()[:10]
    track_list = sorted(track_pool_codes)
    readiness = stock_data_readiness(
        bar_date, track_list, require_html=True
    )
    gap_codes = list_candidate_data_gaps(
        candidates, bar_date, track_pool_codes=track_pool_codes
    )
    if force_refresh or readiness["missing_codes"] or gap_codes:
        logger.info(
            "[ShortTerm] 数据优先：补全个股缓存 track_missing=%s gaps=%d force=%s",
            readiness["missing_codes"],
            len(gap_codes),
            force_refresh,
        )
        return prefetch_short_term_stock_data(
            candidates,
            bar_date,
            track_pool_codes=track_pool_codes,
            force_refresh=force_refresh,
        )
    logger.info(
        "[ShortTerm] 个股数据缓存已就绪 (跟踪池 %d 只, 候选 %d 只)",
        len(track_list),
        len(candidates),
    )
    return {
        "bar_date": bar_date,
        "skipped": True,
        "ready_count": readiness["ready_count"],
    }


def prefetch_short_term_stock_data(
    candidates: List[Dict[str, str]],
    bar_date: str,
    *,
    track_pool_codes: Optional[Set[str]] = None,
    force_refresh: bool = False,
) -> Dict[str, Any]:
    """
    预拉 skill 数据并落盘；不评分、不调 LLM。

    跟踪池：HTML 全页 + 行情 + zjlx + 筹码；其余候选：行情 + zjlx + 筹码。
    """
    from data_provider.stock_analyzer_skill_data import fetch_skill_complete_data

    bar_date = bar_date.strip()[:10]
    track_pool_codes = track_pool_codes or set()
    ok_n = 0
    partial_n = 0
    fail_n = 0
    skipped = 0
    chip_ok_n = 0
    chip_fail_n = 0
    enrich_chip = chip_prefetch_enabled()
    chip_delay = chip_prefetch_delay_s()

    def _attach_chip(code: str) -> bool:
        nonlocal chip_ok_n, chip_fail_n
        if not enrich_chip:
            return False
        if chip_delay > 0:
            time.sleep(chip_delay)
        chip = fetch_chip_distribution_dict(code)
        merge_chip_into_snapshot(bar_date, code, chip)
        if chip_distribution_usable(chip):
            chip_ok_n += 1
            return True
        chip_fail_n += 1
        return False

    for item in candidates:
        code = normalize_stock_code(str(item.get("code") or ""))
        name = str(item.get("name") or code)
        if not code:
            continue
        full_html = code in track_pool_codes
        existing = None if force_refresh else load_stock_data_snapshot(bar_date, code)
        if existing:
            needs_skill = _snapshot_needs_skill_refresh(existing, full_html=full_html)
            needs_chip = enrich_chip and not chip_distribution_usable(
                existing.get("chip_distribution")
            )
            if not needs_skill:
                if needs_chip:
                    _attach_chip(code)
                else:
                    skipped += 1
                continue

        try:
            snap = fetch_skill_complete_data(
                code,
                include_fund_flow=True,
                include_html_pages=full_html,
            )
            snap.name = snap.name or name
            snap.fund_flow = enrich_fund_flow_via_akshare(snap.fund_flow, code)
            if enrich_chip:
                if chip_delay > 0:
                    time.sleep(chip_delay)
                chip = fetch_chip_distribution_dict(code)
                setattr(snap, "chip_distribution", chip)
                if chip_distribution_usable(chip):
                    chip_ok_n += 1
                else:
                    chip_fail_n += 1
            save_stock_data_snapshot(bar_date, snap)
            has_ratio = (snap.fund_flow or {}).get("main_net_ratio_pct") is not None
            if snap.ok or has_ratio:
                ok_n += 1
                if not snap.ok and has_ratio:
                    partial_n += 1
            else:
                fail_n += 1
            logger.info(
                "[ShortTerm] 数据缓存 %s html=%s ok=%s ratio=%s chip=%s",
                code,
                full_html,
                snap.ok,
                has_ratio,
                chip_distribution_usable(getattr(snap, "chip_distribution", None)),
            )
        except Exception as exc:
            fail_n += 1
            logger.warning("[ShortTerm] 数据缓存失败 %s: %s", code, exc)

    summary = {
        "bar_date": bar_date,
        "dir": str(stock_data_dir(bar_date)),
        "total": len(candidates),
        "ok": ok_n,
        "partial": partial_n,
        "failed": fail_n,
        "skipped_cached": skipped,
        "chip_ok": chip_ok_n,
        "chip_failed": chip_fail_n,
    }


def _snapshot_needs_skill_refresh(
    raw: Dict[str, Any],
    *,
    full_html: bool,
) -> bool:
    """是否需重拉 skill（行情/资金/HTML）。"""
    if full_html and not _has_html_pages(raw):
        return True
    ff = raw.get("fund_flow") or {}
    quote = raw.get("quote") or {}
    has_fund_flow = not ff.get("error") and ff.get("main_net_ratio_pct") is not None
    has_quote = any(
        quote.get(key) is not None
        for key in ("price", "change_pct", "amount", "turnover_rate", "volume_ratio")
    )
    return not (has_fund_flow or has_quote)


def _has_html_pages(raw: Dict[str, Any]) -> bool:
    pages = (raw.get("html_pages") or {}).get("pages") or {}
    return any(
        isinstance(p, dict) and p.get("success") and p.get("text")
        for p in pages.values()
    )
    index_path = stock_data_dir(bar_date) / "_index.json"
    index_path.write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    logger.info("[ShortTerm] 个股数据预取完成 %s", summary)
    return summary
