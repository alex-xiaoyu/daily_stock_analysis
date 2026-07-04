# -*- coding: utf-8 -*-
"""
===================================
交易日历模块 (Issue #373)
===================================

职责：
1. 按市场（A股/港股/美股）判断当日是否为交易日
2. 按市场时区取“今日”日期，避免服务器 UTC 导致日期错误
3. 支持 per-stock 过滤：只分析当日开市市场的股票

依赖：exchange-calendars（可选，不可用时 fail-open）
"""

import logging
from datetime import date, datetime, timedelta
from typing import Optional, Set
from zoneinfo import ZoneInfo

logger = logging.getLogger(__name__)

# Exchange-calendars availability
_XCALS_AVAILABLE = False
try:
    import exchange_calendars as xcals
    _XCALS_AVAILABLE = True
except ImportError:
    logger.warning(
        "exchange-calendars not installed; trading day check disabled. "
        "Run: pip install exchange-calendars"
    )

# Market -> exchange code (exchange-calendars)
MARKET_EXCHANGE = {"cn": "XSHG", "hk": "XHKG", "us": "XNYS"}

# Market -> IANA timezone for "today"
MARKET_TIMEZONE = {
    "cn": "Asia/Shanghai",
    "hk": "Asia/Hong_Kong",
    "us": "America/New_York",
}


def get_market_for_stock(code: str) -> Optional[str]:
    """
    Infer market region for a stock code.

    Returns:
        'cn' | 'hk' | 'us' | None (None = unrecognized, fail-open: treat as open)
    """
    if not code or not isinstance(code, str):
        return None
    code = (code or "").strip().upper()

    from data_provider import is_us_stock_code, is_us_index_code, is_hk_stock_code

    if is_us_stock_code(code) or is_us_index_code(code):
        return "us"
    if is_hk_stock_code(code):
        return "hk"
    # A-share: 6-digit numeric
    if code.isdigit() and len(code) == 6:
        return "cn"
    return None


def is_market_open(market: str, check_date: date) -> bool:
    """
    Check if the given market is open on the given date.

    Fail-open: returns True if exchange-calendars unavailable or date out of range.

    Args:
        market: 'cn' | 'hk' | 'us'
        check_date: Date to check

    Returns:
        True if trading day (or fail-open), False otherwise
    """
    if not _XCALS_AVAILABLE:
        return True
    ex = MARKET_EXCHANGE.get(market)
    if not ex:
        return True
    try:
        cal = xcals.get_calendar(ex)
        session = datetime(check_date.year, check_date.month, check_date.day)
        return cal.is_session(session)
    except Exception as e:
        logger.warning("trading_calendar.is_market_open fail-open: %s", e)
        return True


def get_market_now(
    market: Optional[str], current_time: Optional[datetime] = None
) -> datetime:
    """
    Return current time in the market's local timezone.

    If current_time is naive, treat it as already expressed in the market timezone.
    Unknown markets fall back to the given datetime (or local system time).
    """
    tz_name = MARKET_TIMEZONE.get(market or "")

    if current_time is None:
        if tz_name:
            return datetime.now(ZoneInfo(tz_name))
        return datetime.now()

    if not tz_name:
        return current_time

    tz = ZoneInfo(tz_name)
    if current_time.tzinfo is None:
        return current_time.replace(tzinfo=tz)
    return current_time.astimezone(tz)


def get_effective_trading_date(
    market: Optional[str], current_time: Optional[datetime] = None
) -> date:
    """
    Resolve the latest reusable daily-bar date for checkpoint/resume logic.

    Rules:
    - Non-trading day / holiday: previous trading session
    - Trading day before market close: previous completed trading session
    - Trading day after market close: current trading session
    - Calendar lookup failure: fail-open to market-local natural date
    """
    market_now = get_market_now(market, current_time=current_time)
    fallback_date = market_now.date()

    if not _XCALS_AVAILABLE:
        return fallback_date

    ex = MARKET_EXCHANGE.get(market or "")
    tz_name = MARKET_TIMEZONE.get(market or "")
    if not ex or not tz_name:
        return fallback_date

    try:
        cal = xcals.get_calendar(ex)
        local_date = market_now.date()

        if not cal.is_session(local_date):
            return cal.date_to_session(local_date, direction="previous").date()

        session = cal.date_to_session(local_date, direction="previous")
        session_close = cal.session_close(session)
        if hasattr(session_close, "tz_convert"):
            close_local = session_close.tz_convert(tz_name).to_pydatetime()
        elif session_close.tzinfo is not None:
            close_local = session_close.astimezone(ZoneInfo(tz_name))
        else:
            close_local = session_close.replace(tzinfo=ZoneInfo(tz_name))

        if market_now >= close_local:
            return session.date()

        return cal.previous_session(session).date()
    except Exception as e:
        logger.warning("trading_calendar.get_effective_trading_date fail-open: %s", e)
        return fallback_date


def get_session_trade_date(
    market: str = "cn",
    current_time: Optional[datetime] = None,
) -> date:
    """
    当前所在交易日（盘中也为当日；休市日则回退到上一交易日）。

    与 get_effective_trading_date 区别：收盘前 effective 仍是上一交易日，
    本函数在交易日上午/午盘仍返回「今天」。
    """
    market_now = get_market_now(market, current_time=current_time)
    local_date = market_now.date()

    if not _XCALS_AVAILABLE:
        d = local_date
        while d.weekday() >= 5:
            d -= timedelta(days=1)
        return d

    ex = MARKET_EXCHANGE.get(market or "")
    if not ex:
        return local_date

    try:
        cal = xcals.get_calendar(ex)
        if cal.is_session(local_date):
            return local_date
        return cal.date_to_session(local_date, direction="previous").date()
    except Exception as e:
        logger.warning("get_session_trade_date fail-open: %s", e)
        return local_date


def is_cn_session_in_progress(current_time: Optional[datetime] = None) -> bool:
    """A 股当日交易时段尚未收盘（含午盘），可用于盘中快照验证。"""
    session = get_session_trade_date("cn", current_time=current_time)
    effective = get_effective_trading_date("cn", current_time=current_time)
    return session > effective


def get_previous_trading_date(
    market: str = "cn",
    before_date: Optional[date] = None,
) -> date:
    """
    给定日期（默认今日）之前的最近一个 A 股交易日。

    用于每日选股次日验证：目标交易日 T 的昨收 = T 的前一交易日收盘。
    """
    if before_date is None:
        before_date = get_effective_trading_date(market)

    if not _XCALS_AVAILABLE:
        d = before_date - timedelta(days=1)
        while d.weekday() >= 5:
            d -= timedelta(days=1)
        return d

    ex = MARKET_EXCHANGE.get(market)
    if not ex:
        d = before_date - timedelta(days=1)
        while d.weekday() >= 5:
            d -= timedelta(days=1)
        return d

    try:
        cal = xcals.get_calendar(ex)
        session = cal.date_to_session(before_date, direction="previous")
        return cal.previous_session(session).date()
    except Exception as e:
        logger.warning("get_previous_trading_date fail-open: %s", e)
        d = before_date - timedelta(days=1)
        while d.weekday() >= 5:
            d -= timedelta(days=1)
        return d


def get_next_trading_date(
    market: str = "cn",
    current_time: Optional[datetime] = None,
) -> date:
    """
    下一交易日（用于收盘后「明日选股」报告日期）。

    例：5/21 19:00 A 股已收盘 → 返回 5/22（若开市）。
    """
    if not _XCALS_AVAILABLE:
        base = get_effective_trading_date(market, current_time=current_time)
        nxt = base + timedelta(days=1)
        while nxt.weekday() >= 5:
            nxt += timedelta(days=1)
        return nxt

    ex = MARKET_EXCHANGE.get(market)
    if not ex:
        return get_effective_trading_date(market, current_time=current_time)

    try:
        cal = xcals.get_calendar(ex)
        anchor = get_effective_trading_date(market, current_time=current_time)
        session = cal.date_to_session(anchor, direction="previous")
        return cal.next_session(session).date()
    except Exception as e:
        logger.warning("get_next_trading_date fail-open: %s", e)
        return get_effective_trading_date(market, current_time=current_time) + timedelta(days=1)


def get_open_markets_today() -> Set[str]:
    """
    Get markets that are open today (by each market's local timezone).

    Returns:
        Set of market keys ('cn', 'hk', 'us') that are trading today
    """
    if not _XCALS_AVAILABLE:
        return {"cn", "hk", "us"}
    result: Set[str] = set()
    for mkt, tz_name in MARKET_TIMEZONE.items():
        try:
            tz = ZoneInfo(tz_name)
            today = datetime.now(tz).date()
            if is_market_open(mkt, today):
                result.add(mkt)
        except Exception as e:
            logger.warning("get_open_markets_today fail-open for %s: %s", mkt, e)
            result.add(mkt)
    return result


def compute_effective_region(
    config_region: str, open_markets: Set[str]
) -> Optional[str]:
    """
    Compute effective market review region given config and open markets.

    Args:
        config_region: From MARKET_REVIEW_REGION ('cn' | 'hk' | 'us' | 'both')
        open_markets: Markets open today

    Returns:
        None: caller uses config default (check disabled)
        '': all relevant markets closed, skip market review
        'cn' | 'hk' | 'us' | 'both': effective subset for today
    """
    if config_region not in ("cn", "hk", "us", "both"):
        config_region = "cn"
    if config_region in ("cn", "hk", "us"):
        return config_region if config_region in open_markets else ""
    # both: return only the markets that are actually open today
    parts = [m for m in ("cn", "hk", "us") if m in open_markets]
    if not parts:
        return ""
    if len(parts) == 1:
        return parts[0]
    return ",".join(parts)
