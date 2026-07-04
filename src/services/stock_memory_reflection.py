# -*- coding: utf-8 -*-
"""跟踪复盘：日 K + 盘中结构事实包（供反思 Agent，不依赖基本面）。"""

from __future__ import annotations

import logging
from datetime import date
from typing import Any, Dict, List, Optional

import pandas as pd

from src.core.trading_calendar import get_effective_trading_date
from src.services.daily_picks_fetch import unwrap_daily_dataframe
from src.services.intraday_context import build_intraday_session_context

logger = logging.getLogger(__name__)


def _row_date_value(row: pd.Series) -> Optional[date]:
    if "date" not in row.index:
        return None
    try:
        return pd.Timestamp(row["date"]).date()
    except Exception:
        return None


def summarize_daily_bars(
    df: Optional[pd.DataFrame],
    *,
    tail_n: int = 15,
    bar_date: Optional[date] = None,
) -> List[Dict[str, Any]]:
    """压缩近 N 根日 K 为 Agent 可读摘要。"""
    if df is None or df.empty:
        return []

    work = df.sort_values("date").copy()
    if "date" in work.columns:
        work["date"] = pd.to_datetime(work["date"], errors="coerce").dt.date

    if bar_date is not None and "date" in work.columns:
        work = work[work["date"] <= bar_date]

    if work.empty:
        return []

    tail = work.tail(max(2, tail_n))
    rows: List[Dict[str, Any]] = []
    for _, row in tail.iterrows():
        d = _row_date_value(row)
        close = pd.to_numeric(row.get("close"), errors="coerce")
        pct = pd.to_numeric(row.get("pct_chg"), errors="coerce")
        vol = pd.to_numeric(row.get("volume"), errors="coerce")
        entry: Dict[str, Any] = {
            "date": d.isoformat() if d else None,
            "open": _round_or_none(row.get("open")),
            "high": _round_or_none(row.get("high")),
            "low": _round_or_none(row.get("low")),
            "close": _round_or_none(close),
            "pct_chg": _round_or_none(pct),
            "volume": _round_or_none(vol),
        }
        rows.append(entry)
    return rows


def _round_or_none(value: Any, digits: int = 4) -> Optional[float]:
    try:
        if pd.isna(value):
            return None
        return round(float(value), digits)
    except (TypeError, ValueError):
        return None


def _ma_relation(df: Optional[pd.DataFrame], bar_date: date) -> Dict[str, Any]:
    """基准日收盘相对均线位置（程序计算，供反思引用）。"""
    if df is None or df.empty:
        return {}
    work = df.sort_values("date").copy()
    if "date" in work.columns:
        work["date"] = pd.to_datetime(work["date"], errors="coerce").dt.date
        work = work[work["date"] <= bar_date]
    if work.empty:
        return {}

    close = pd.to_numeric(work["close"], errors="coerce")
    last_close = float(close.iloc[-1]) if len(close) else None
    if last_close is None or last_close <= 0:
        return {}

    out: Dict[str, Any] = {"close": round(last_close, 4)}
    for window, key in ((5, "ma5"), (10, "ma10"), (20, "ma20")):
        if len(close) >= window:
            ma = float(close.tail(window).mean())
            bias = (last_close - ma) / ma * 100.0 if ma > 0 else None
            out[key] = round(ma, 4)
            out[f"bias_{key}"] = round(bias, 2) if bias is not None else None
    return out


def build_reflection_context(
    df: Optional[pd.DataFrame],
    *,
    bar_date: Optional[date] = None,
    realtime: Optional[Dict[str, Any]] = None,
    tail_n: int = 15,
) -> Dict[str, Any]:
    """
    构建复盘主证据：近 N 日 K 线 + 当日盘中结构（由日 K OHLC 推导）。

    不依赖筹码/财报/新闻。
    """
    bar = bar_date or get_effective_trading_date("cn")
    daily_bars = summarize_daily_bars(df, tail_n=tail_n, bar_date=bar)

    intraday = None
    if daily_bars:
        today_row = daily_bars[-1]
        yesterday_row = daily_bars[-2] if len(daily_bars) >= 2 else None
        intraday = build_intraday_session_context(
            today_row,
            yesterday_row,
            realtime=realtime,
        )

    return {
        "bar_date": bar.isoformat(),
        "daily_bars": daily_bars,
        "daily_bar_count": len(daily_bars),
        "ma_relation": _ma_relation(df, bar),
        "intraday_session": intraday,
        "note": (
            "复盘主证据为日 K 与当日 OHLC 推导的盘中结构；"
            "若需 5 分钟分时细节可后续扩展，当前不包含基本面字段。"
        ),
    }


def build_reflection_context_from_fetcher(
    code: str,
    fetcher: Any,
    *,
    days: int = 90,
    tail_n: int = 15,
) -> Dict[str, Any]:
    """拉取日 K 并构建 reflection_context。"""
    bar = get_effective_trading_date("cn")
    realtime: Dict[str, Any] = {}
    quote = None
    try:
        quote = fetcher.get_realtime_quote(code)
        if quote is not None:
            realtime = {
                "price": quote.price,
                "change_pct": quote.change_pct,
                "volume_ratio": quote.volume_ratio,
                "turnover_rate": quote.turnover_rate,
            }
    except Exception as exc:
        logger.debug("[StockMemory] reflection realtime %s: %s", code, exc)

    raw = fetcher.get_daily_data(code, days=days)
    df = unwrap_daily_dataframe(raw)
    ctx = build_reflection_context(
        df,
        bar_date=bar,
        realtime=realtime or None,
        tail_n=tail_n,
    )
    try:
        from src.services.a_share_abnormal_movement import compute_abnormal_movement

        name = ""
        if quote is not None:
            name = str(getattr(quote, "name", "") or "")
        is_st = "ST" in name.upper()
        ctx["abnormal_movement"] = compute_abnormal_movement(
            code, fetcher, is_st=is_st
        )
    except Exception as exc:
        logger.debug("[StockMemory] abnormal_movement %s: %s", code, exc)
    return ctx
