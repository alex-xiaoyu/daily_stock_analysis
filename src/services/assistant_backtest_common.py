# -*- coding: utf-8 -*-
"""小助手 AM/AP 回测共用：eval 日解析、pending、落盘。"""

from __future__ import annotations

import json
import re
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from data_provider.base import DataFetcherManager
from src.core.trading_calendar import get_effective_trading_date
from src.services.daily_picks_regime import MarketRegime
from src.services.daily_picks_validation import validate_pick_outcome

_REPO = Path(__file__).resolve().parents[2]
_DATA_DIR = _REPO / "data" / "short_term_assistant"
_REPORTS_DIR = _REPO / "reports"

_RE_BAR_DATE_HEADER = re.compile(r"行情基准日[：:]\s*(\d{4}-\d{2}-\d{2})")


def parse_signal_date_from_market_md(text: str) -> Optional[str]:
    m = _RE_BAR_DATE_HEADER.search(text or "")
    return m.group(1) if m else None


def parse_signal_date_from_market_filename(path: Path) -> Optional[str]:
    m = re.search(r"assistant_market_(\d{8})\.md$", path.name)
    if not m:
        return None
    s = m.group(1)
    return f"{s[:4]}-{s[4:6]}-{s[6:8]}"


def eval_date_after_signal(signal_date: date, market: str = "cn") -> date:
    """信号日之后的下一 A 股交易日（日历，跳过周末/节假日）。"""
    try:
        import exchange_calendars as xcals

        from src.core.trading_calendar import MARKET_EXCHANGE

        ex = MARKET_EXCHANGE.get(market, "XSHG")
        cal = xcals.get_calendar(ex)
        session = cal.date_to_session(signal_date, direction="next")
        if session.date() == signal_date:
            return cal.next_session(session).date()
        return session.date()
    except Exception:
        nxt = signal_date + timedelta(days=1)
        while nxt.weekday() >= 5:
            nxt += timedelta(days=1)
        return nxt


def resolve_eval_trade_date(
    signal_date: date,
    *,
    fetcher: Optional[DataFetcherManager] = None,
    probe_code: str = "600519",
    max_lookahead_days: int = 10,
) -> Optional[date]:
    """信号日 bar_date 的下一交易日；优先日历，再以 K 线确认或顺延。"""
    fetcher = fetcher or DataFetcherManager()
    regime = MarketRegime.CONSOLIDATION
    candidates: List[date] = []
    first = eval_date_after_signal(signal_date)
    candidates.append(first)
    for i in range(1, max_lookahead_days):
        candidates.append(first + timedelta(days=i))

    seen: set[date] = set()
    for tgt in candidates:
        if tgt in seen:
            continue
        seen.add(tgt)
        out = validate_pick_outcome(
            {"code": probe_code, "name": probe_code, "track": "momentum", "today_change_pct": 0.0},
            target_trade_date=tgt,
            ref_bar_date=signal_date,
            regime=regime,
            fetcher=fetcher,
            allow_intraday=True,
        )
        if out.get("status") == "ok":
            return tgt
    return first


def latest_closed_bar_date() -> date:
    return get_effective_trading_date("cn")


def is_eval_pending(eval_date: date, *, latest_closed: Optional[date] = None) -> Tuple[bool, str]:
    lc = latest_closed or latest_closed_bar_date()
    if eval_date > lc:
        return True, f"验证日 {eval_date.isoformat()} 尚未收盘（最近已收盘 {lc.isoformat()}）"
    return False, ""


def backtest_json_path(kind: str, signal_date: str) -> Path:
    """kind: market | practice"""
    _DATA_DIR.mkdir(parents=True, exist_ok=True)
    return _DATA_DIR / f"backtest_{kind}_{signal_date}.json"


def backtest_report_path(kind: str, signal_date: str) -> Path:
    compact = signal_date.replace("-", "")
    return _REPORTS_DIR / f"backtest_{kind}_{compact}.md"


def save_backtest_artifacts(
    kind: str,
    signal_date: str,
    payload: Dict[str, Any],
    *,
    markdown: str,
) -> Tuple[Path, Path]:
    jp = backtest_json_path(kind, signal_date)
    jp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    rp = backtest_report_path(kind, signal_date)
    rp.parent.mkdir(parents=True, exist_ok=True)
    rp.write_text(markdown.strip() + "\n", encoding="utf-8")
    return jp, rp


def load_backtest_json(kind: str, signal_date: str) -> Optional[Dict[str, Any]]:
    p = backtest_json_path(kind, signal_date)
    if not p.is_file():
        return None
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except json.JSONDecodeError:
        return None


def list_signal_dates_from_glob(pattern: str) -> List[str]:
    dates: List[str] = []
    for p in sorted(_REPORTS_DIR.glob(pattern)):
        m = re.search(r"_(\d{8})\.md$", p.name)
        if not m:
            continue
        s = m.group(1)
        dates.append(f"{s[:4]}-{s[4:6]}-{s[6:8]}")
    return dates
