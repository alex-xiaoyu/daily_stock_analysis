# -*- coding: utf-8 -*-
"""个股当日盘中结构（供 LLM 分析，与券商截图持仓盈亏区分）。"""

from __future__ import annotations

from typing import Any, Dict, Optional


def _safe_float(value: Any) -> Optional[float]:
    if value is None:
        return None
    try:
        numeric = float(value)
        if numeric != numeric:  # NaN
            return None
        return numeric
    except (TypeError, ValueError):
        return None


def _classify_intraday_pattern(
    open_price: float,
    high: float,
    low: float,
    close: float,
) -> str:
    body = close - open_price
    upper_shadow = high - max(close, open_price)
    lower_shadow = min(close, open_price) - low
    threshold = max(abs(open_price) * 0.003, 0.01)

    if body >= threshold:
        base = "阳线"
    elif body <= -threshold:
        base = "阴线"
    else:
        base = "平盘"

    if upper_shadow > max(abs(body), threshold) * 0.75 and upper_shadow >= lower_shadow:
        return f"冲高回落（{base}）"
    if lower_shadow > max(abs(body), threshold) * 0.75 and lower_shadow > upper_shadow:
        return f"下探回升（{base}）"
    if body > 0 and close >= high * 0.998:
        return "强势收盘"
    if body < 0 and close <= low * 1.002:
        return "弱势收盘"
    return base


def build_intraday_session_context(
    today: Optional[Dict[str, Any]],
    yesterday: Optional[Dict[str, Any]],
    *,
    realtime: Optional[Dict[str, Any]] = None,
) -> Optional[Dict[str, Any]]:
    """
    从日线/实时行情构建「个股今日波动」上下文（喂给 LLM）。

    - close_change_pct：收盘相对昨收（行情口径）
    - 与 user_holdings.daily_pnl_pct（券商截图）可能因截图时点不同而有差异
    """
    if not isinstance(today, dict):
        return None

    open_price = _safe_float(today.get("open"))
    high = _safe_float(today.get("high"))
    low = _safe_float(today.get("low"))
    close = _safe_float(today.get("close"))

    prev_close = None
    if isinstance(yesterday, dict):
        prev_close = _safe_float(yesterday.get("close"))
    if prev_close is None:
        prev_close = _safe_float(today.get("pre_close"))

    if close is None and isinstance(realtime, dict):
        close = _safe_float(realtime.get("price"))
    if None in (open_price, high, low, close):
        return None

    close_change_pct = _safe_float(today.get("pct_chg"))
    if close_change_pct is None and prev_close and prev_close > 0:
        close_change_pct = (close - prev_close) / prev_close * 100.0

    amplitude_pct = None
    if prev_close and prev_close > 0:
        amplitude_pct = (high - low) / prev_close * 100.0

    drawdown_from_high_pct = None
    if high and high > 0:
        drawdown_from_high_pct = (close - high) / high * 100.0

    rebound_from_low_pct = None
    if low and low > 0:
        rebound_from_low_pct = (close - low) / low * 100.0

    volume_ratio = None
    turnover_rate = None
    if isinstance(realtime, dict):
        volume_ratio = realtime.get("volume_ratio")
        turnover_rate = realtime.get("turnover_rate")

    return {
        "open": round(open_price, 4),
        "high": round(high, 4),
        "low": round(low, 4),
        "close": round(close, 4),
        "prev_close": round(prev_close, 4) if prev_close else None,
        "close_change_pct": round(close_change_pct, 2) if close_change_pct is not None else None,
        "amplitude_pct": round(amplitude_pct, 2) if amplitude_pct is not None else None,
        "intraday_pattern": _classify_intraday_pattern(open_price, high, low, close),
        "drawdown_from_high_pct": round(drawdown_from_high_pct, 2)
        if drawdown_from_high_pct is not None
        else None,
        "rebound_from_low_pct": round(rebound_from_low_pct, 2)
        if rebound_from_low_pct is not None
        else None,
        "volume_ratio": volume_ratio,
        "turnover_rate": turnover_rate,
        "data_role": "official_market_session",
        "note": (
            "以上为该股今日行情（开高低收、收盘相对昨收涨跌、振幅与冲高回落结构）。"
            "与用户持仓截图中的「当日盈亏%」可能不一致：截图是账户展示口径/截屏时点，"
            "分析次日操作时必须同时参考本块与 user_holdings。"
        ),
    }
