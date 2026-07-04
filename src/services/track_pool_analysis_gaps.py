# -*- coding: utf-8 -*-
"""跟踪池 vs 首页全量分析：找出尚未生成 analysis_history 的标的。"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from data_provider.base import normalize_stock_code
from src.services.stock_memory import (
    ACTIVE_TRACK_STATUSES,
    get_active_track_pool_codes,
    load_track_pool,
)
from src.storage import DatabaseManager

logger = logging.getLogger(__name__)

_CN_TZ = timezone(timedelta(hours=8))


def _has_analysis_record(code: str, *, stale_days: int) -> bool:
    db = DatabaseManager.get_instance()
    records = db.get_analysis_history(code=code, days=max(1, stale_days), limit=1)
    return bool(records)


def list_track_pool_analysis_gaps(
    *,
    stale_days: int = 30,
) -> Dict[str, Any]:
    """
    返回跟踪池中「在 stale_days 内无全量分析记录」的标的。

    首页历史列表只展示 analysis_history；跟踪复盘 ≠ 首页个股分析。
    """
    stale_days = max(1, int(stale_days))
    pool = [
        p
        for p in load_track_pool(persist_migration=False)
        if str(p.get("status", "")) in ACTIVE_TRACK_STATUSES
    ]
    missing: List[Dict[str, Any]] = []
    covered: List[str] = []

    for item in pool:
        code = normalize_stock_code(str(item.get("code") or ""))
        if not code:
            continue
        if _has_analysis_record(code, stale_days=stale_days):
            covered.append(code)
            continue
        missing.append(
            {
                "code": code,
                "name": str(item.get("name") or code),
                "status": item.get("status"),
                "source": item.get("source"),
                "reason": "no_home_analysis",
                "detail": (
                    f"近 {stale_days} 天内无首页/定时全量分析记录；"
                    "跟踪复盘不能替代首屏个股报告。"
                ),
            }
        )

    return {
        "stale_days": stale_days,
        "checked_at": datetime.now(_CN_TZ).strftime("%Y-%m-%d %H:%M"),
        "pool_count": len(pool),
        "covered_count": len(covered),
        "missing_count": len(missing),
        "missing": missing,
        "missing_codes": [m["code"] for m in missing],
        "covered_codes": covered,
    }


def list_active_track_pool_for_batch() -> Dict[str, Any]:
    """跟踪池全部活跃标的（供首页一键批量分析）。"""
    pool = [
        p
        for p in load_track_pool(persist_migration=False)
        if str(p.get("status", "")) in ACTIVE_TRACK_STATUSES
    ]
    codes = get_active_track_pool_codes()
    items = [
        {
            "code": normalize_stock_code(str(p.get("code") or "")),
            "name": str(p.get("name") or p.get("code") or ""),
            "status": p.get("status"),
        }
        for p in pool
        if normalize_stock_code(str(p.get("code") or ""))
    ]
    return {
        "pool_count": len(items),
        "codes": codes,
        "items": items,
    }
