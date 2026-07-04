# -*- coding: utf-8 -*-
"""每日选股：目标交易日收盘后自动验证（跳空纪律 + 日内盈亏模拟）。"""

from __future__ import annotations

import logging
from datetime import date, datetime, timezone, timedelta
from types import SimpleNamespace
from typing import Any, Dict, List, Optional, Sequence, Tuple

import pandas as pd

from data_provider.base import DataFetcherManager
from src.core.trading_calendar import (
    get_effective_trading_date,
    get_previous_trading_date,
    get_session_trade_date,
    is_cn_session_in_progress,
)
from src.services.daily_picks_action_plan import (
    TomorrowActionPlan,
    build_tomorrow_action_plan,
    classify_gap_pct,
)
from src.services.daily_picks_history import load_history, save_history_with_outcomes
from src.services.daily_picks_regime import MarketRegime

logger = logging.getLogger(__name__)

_CN_TZ = timezone(timedelta(hours=8))

_ZONE_LABELS = {
    "skip": "不买",
    "buy": "可买",
    "surprise": "超预期",
    "no_chase": "禁追",
    "neutral": "观望",
}


def _parse_date(value: str) -> Optional[date]:
    try:
        return datetime.strptime(str(value)[:10], "%Y-%m-%d").date()
    except ValueError:
        return None


def _row_on_date(df: Optional[pd.DataFrame], target: date) -> Optional[pd.Series]:
    if df is None or df.empty or "date" not in df.columns:
        return None
    series = pd.to_datetime(df["date"]).dt.date
    matched = df.loc[series == target]
    if matched.empty:
        return None
    return matched.iloc[-1]


def _build_plan_for_pick(
    pick: Dict[str, Any],
    *,
    regime: MarketRegime,
    ref_close: float,
) -> TomorrowActionPlan:
    track = str(pick.get("track") or "winrate")
    today_chg = float(pick.get("today_change_pct") or 0.0)
    plan = build_tomorrow_action_plan(
        SimpleNamespace(
            current_price=ref_close,
            ma5=float(pick.get("ma5") or 0.0),
            ma10=float(pick.get("ma10") or 0.0),
            support_ma5=False,
        ),
        today_change_pct=today_chg,
        track=track,
        regime=regime,
    )
    if ref_close > 0:
        plan.ref_close = ref_close
    return plan


def _fetch_bars(
    fetcher: DataFetcherManager,
    code: str,
    *,
    start: date,
    end: date,
) -> Optional[pd.DataFrame]:
    try:
        df, _src = fetcher.get_daily_data(
            code,
            start_date=start.isoformat(),
            end_date=end.isoformat(),
            days=max(10, (end - start).days + 5),
        )
        return df
    except Exception as exc:
        logger.debug("[每日选股验证] %s 日线失败: %s", code, exc)
        return None


def _intraday_prices_from_quote(
    quote: Any,
    *,
    ref_close: float,
) -> Optional[Tuple[float, float, float, float]]:
    """从实时行情取 (open, last, high, low)。"""
    if quote is None:
        return None
    last = float(quote.price) if quote.price else None
    if last is None or last <= 0:
        return None
    open_px = float(quote.open_price) if quote.open_price else None
    if open_px is None or open_px <= 0:
        pre = float(quote.pre_close) if quote.pre_close else None
        if pre and pre > 0 and quote.change_pct is not None:
            try:
                open_px = pre * (1.0 + float(quote.change_pct) / 100.0)
            except (TypeError, ValueError):
                open_px = None
        if (open_px is None or open_px <= 0) and ref_close > 0:
            open_px = ref_close
    high_px = float(quote.high) if quote.high else last
    low_px = float(quote.low) if quote.low else last
    return open_px, last, high_px, low_px


def validate_pick_outcome(
    pick: Dict[str, Any],
    *,
    target_trade_date: date,
    ref_bar_date: date,
    regime: MarketRegime,
    fetcher: Optional[DataFetcherManager] = None,
    allow_intraday: bool = False,
) -> Dict[str, Any]:
    """
    验证单只候选在目标交易日的表现。

    - gap_pct: 开盘相对推荐日昨收
    - close_chg_pct: 收盘（或盘中最新价）相对昨收
    - day_return_pct: 纪律允许交易时 (最新-开盘)/开盘
    - allow_intraday: 无收盘 K 线时用实时行情做盘中快照（status=partial）
    """
    code = str(pick.get("code") or "")
    name = str(pick.get("name") or code)
    track = str(pick.get("track") or "winrate")
    fetcher = fetcher or DataFetcherManager()

    stored_ref = float(pick.get("ref_close") or 0.0)
    start = ref_bar_date - timedelta(days=5)
    end = target_trade_date
    df = _fetch_bars(fetcher, code, start=start, end=end)

    ref_row = _row_on_date(df, ref_bar_date)
    day_row = _row_on_date(df, target_trade_date)

    # 验证必须以 ref_bar_date 实际昨收为准（选股日盘中快照的 ref_close 可能滞后一日）
    ref_close = stored_ref
    if ref_row is not None:
        bar_ref = float(ref_row["close"])
        if bar_ref > 0:
            ref_close = bar_ref
    elif ref_close <= 0:
        ref_close = 0.0
    if ref_close <= 0:
        return {
            "code": code,
            "name": name,
            "track": track,
            "status": "missing_ref",
            "error": "无推荐日昨收",
        }
    snapshot = "close"
    price_label = "close"
    as_of: Optional[str] = None

    # 收盘后数据源日线常有延迟：当日 K 未入库时用实时价兜底（仍标 complete）
    use_intraday_fallback = (
        allow_intraday
        or target_trade_date >= get_effective_trading_date("cn")
    )

    if day_row is not None:
        open_px = float(day_row["open"])
        close_px = float(day_row["close"])
        high_px = float(day_row.get("high", close_px))
        low_px = float(day_row.get("low", close_px))
    elif use_intraday_fallback:
        quote = fetcher.get_realtime_quote(code)
        prices = _intraday_prices_from_quote(quote, ref_close=ref_close)
        if prices is None:
            return {
                "code": code,
                "name": name,
                "track": track,
                "status": "missing_bar",
                "ref_close": ref_close,
                "ref_bar_date": ref_bar_date.isoformat(),
                "target_trade_date": target_trade_date.isoformat(),
                "error": "目标交易日无 K 线且实时行情不可用",
            }
        open_px, close_px, high_px, low_px = prices
        if allow_intraday and target_trade_date > get_effective_trading_date("cn"):
            snapshot = "intraday"
            price_label = "last"
            as_of = datetime.now(_CN_TZ).isoformat(timespec="seconds")
        else:
            snapshot = "close_delayed"
            price_label = "last"
            as_of = datetime.now(_CN_TZ).isoformat(timespec="seconds")
    else:
        return {
            "code": code,
            "name": name,
            "track": track,
            "status": "missing_bar",
            "ref_close": ref_close,
            "ref_bar_date": ref_bar_date.isoformat(),
            "target_trade_date": target_trade_date.isoformat(),
            "error": "目标交易日无 K 线（收盘后自动验证）",
        }

    gap_pct = (open_px - ref_close) / ref_close * 100.0
    close_chg_pct = (close_px - ref_close) / ref_close * 100.0
    low_gap_pct = (low_px - ref_close) / ref_close * 100.0

    plan = _build_plan_for_pick(pick, regime=regime, ref_close=ref_close)
    zone = classify_gap_pct(gap_pct, plan)
    tradable = zone in ("buy", "surprise")
    day_return_pct: Optional[float] = None
    if tradable and open_px > 0:
        day_return_pct = (close_px - open_px) / open_px * 100.0

    row: Dict[str, Any] = {
        "code": code,
        "name": name,
        "track": track,
        "status": "ok",
        "snapshot": snapshot,
        "price_label": price_label,
        "ref_close": round(ref_close, 4),
        "ref_bar_date": ref_bar_date.isoformat(),
        "target_trade_date": target_trade_date.isoformat(),
        "open": round(open_px, 4),
        "close": round(close_px, 4),
        "high": round(high_px, 4),
        "low": round(low_px, 4),
        "gap_pct": round(gap_pct, 2),
        "low_gap_pct": round(low_gap_pct, 2),
        "close_chg_pct": round(close_chg_pct, 2),
        "zone": zone,
        "zone_label": _ZONE_LABELS.get(zone, zone),
        "tradable": tradable,
        "day_return_pct": round(day_return_pct, 2) if day_return_pct is not None else None,
    }
    if as_of:
        row["as_of"] = as_of
    return row


def _entry_needs_validation(
    entry: Dict[str, Any],
    *,
    latest_bar: date,
    session_trade_date: date,
    allow_intraday: bool,
) -> bool:
    target = _parse_date(str(entry.get("date") or ""))
    if target is None:
        return False
    outcome = entry.get("outcome")
    if isinstance(outcome, dict) and outcome.get("status") == "complete":
        picks = list(outcome.get("picks") or []) + list(
            outcome.get("momentum_picks") or []
        )
        if picks and all(p.get("status") == "ok" for p in picks if p.get("code")):
            return False
        if not picks:
            return False
    if target <= latest_bar:
        return True
    if (
        allow_intraday
        and target == session_trade_date
        and target > latest_bar
    ):
        return True
    return False


def _resolve_validation_mode(
    target: date,
    *,
    latest_bar: date,
    allow_intraday: bool,
) -> str:
    """complete=收盘 K 线；partial=盘中实时快照。"""
    if target <= latest_bar:
        return "complete"
    if allow_intraday and target > latest_bar:
        return "partial"
    return "skip"


def validate_history_entry(
    entry: Dict[str, Any],
    *,
    fetcher: Optional[DataFetcherManager] = None,
    latest_bar: Optional[date] = None,
    allow_intraday: bool = True,
) -> Dict[str, Any]:
    """验证一条历史记录（保守 + 强势）。"""
    target = _parse_date(str(entry.get("date") or ""))
    if target is None:
        return entry

    latest_bar = latest_bar or get_effective_trading_date("cn")
    mode = _resolve_validation_mode(
        target, latest_bar=latest_bar, allow_intraday=allow_intraday
    )
    if mode == "skip":
        return entry

    ref_bar_date = get_previous_trading_date("cn", before_date=target)
    use_intraday = mode == "partial"
    try:
        regime = MarketRegime(str(entry.get("regime") or "consolidation"))
    except ValueError:
        regime = MarketRegime.CONSOLIDATION

    fetcher = fetcher or DataFetcherManager()
    win_out: List[Dict[str, Any]] = []
    mom_out: List[Dict[str, Any]] = []

    for pick in entry.get("picks") or []:
        if isinstance(pick, dict) and pick.get("code"):
            win_out.append(
                validate_pick_outcome(
                    pick,
                    target_trade_date=target,
                    ref_bar_date=ref_bar_date,
                    regime=regime,
                    fetcher=fetcher,
                    allow_intraday=use_intraday,
                )
            )
    for pick in entry.get("momentum_picks") or []:
        if isinstance(pick, dict) and pick.get("code"):
            item = dict(pick)
            item.setdefault("track", "momentum")
            mom_out.append(
                validate_pick_outcome(
                    item,
                    target_trade_date=target,
                    ref_bar_date=ref_bar_date,
                    regime=regime,
                    fetcher=fetcher,
                    allow_intraday=use_intraday,
                )
            )

    entry = dict(entry)
    entry["outcome"] = {
        "status": mode,
        "validated_at": datetime.now(_CN_TZ).isoformat(),
        "target_trade_date": target.isoformat(),
        "ref_bar_date": ref_bar_date.isoformat(),
        "picks": win_out,
        "momentum_picks": mom_out,
        "summary": summarize_outcomes(win_out, mom_out),
    }
    if use_intraday:
        entry["outcome"]["note"] = (
            "盘中快照：最新价非收盘价；收盘后将自动覆盖为 complete"
        )
    return entry


def summarize_outcomes(
    win_out: Sequence[Dict[str, Any]],
    mom_out: Sequence[Dict[str, Any]],
) -> Dict[str, Any]:
    """汇总验证统计。"""

    def _agg(rows: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
        ok = [r for r in rows if r.get("status") == "ok"]
        tradable = [r for r in ok if r.get("tradable")]
        wins_close = [r for r in ok if (r.get("close_chg_pct") or 0) > 0]
        wins_day = [
            r for r in tradable if (r.get("day_return_pct") or 0) > 0
        ]
        rets = [
            float(r["day_return_pct"])
            for r in tradable
            if r.get("day_return_pct") is not None
        ]
        return {
            "total": len(rows),
            "ok": len(ok),
            "tradable": len(tradable),
            "close_win_rate": round(len(wins_close) / len(ok), 3) if ok else None,
            "discipline_win_rate": round(len(wins_day) / len(tradable), 3)
            if tradable
            else None,
            "avg_day_return_pct": round(sum(rets) / len(rets), 2) if rets else None,
        }

    return {
        "winrate": _agg(win_out),
        "momentum": _agg(mom_out),
        "combined": _agg(list(win_out) + list(mom_out)),
    }


def validate_pending_daily_picks(
    *,
    fetcher: Optional[DataFetcherManager] = None,
    latest_bar: Optional[date] = None,
    allow_intraday: bool = True,
) -> int:
    """
    回填尚未验证的历史记录（含盘中快照）。

    Returns:
        本次更新的交易日条数
    """
    history = load_history()
    if not history:
        return 0

    latest_bar = latest_bar or get_effective_trading_date("cn")
    session_trade_date = get_session_trade_date("cn")
    if allow_intraday and not is_cn_session_in_progress():
        allow_intraday = False

    fetcher = fetcher or DataFetcherManager()
    updated = 0
    new_history: List[Dict[str, Any]] = []

    for entry in history:
        if _entry_needs_validation(
            entry,
            latest_bar=latest_bar,
            session_trade_date=session_trade_date,
            allow_intraday=allow_intraday,
        ):
            try:
                entry = validate_history_entry(
                    entry,
                    fetcher=fetcher,
                    latest_bar=latest_bar,
                    allow_intraday=allow_intraday,
                )
                updated += 1
                ostatus = (entry.get("outcome") or {}).get("status", "")
                logger.info(
                    "[每日选股验证] 已回填 %s (%s) 保守 %d 强势 %d",
                    entry.get("date"),
                    ostatus,
                    len(entry.get("outcome", {}).get("picks") or []),
                    len(entry.get("outcome", {}).get("momentum_picks") or []),
                )
            except Exception as exc:
                logger.warning(
                    "[每日选股验证] %s 失败: %s",
                    entry.get("date"),
                    exc,
                )
        new_history.append(entry)

    if updated:
        save_history_with_outcomes(new_history)
    return updated


def format_validation_summary_lines(
    *,
    min_samples: int = 3,
) -> List[str]:
    """供报告「历史复盘」展示的验证摘要。"""
    history = load_history()
    completed = [
        h for h in history
        if isinstance(h.get("outcome"), dict)
        and h["outcome"].get("status") in ("complete", "partial")
    ]
    if len(completed) < min_samples:
        pending = sum(
            1
            for h in history
            if _entry_needs_validation(
                h,
                latest_bar=get_effective_trading_date("cn"),
                session_trade_date=get_session_trade_date("cn"),
                allow_intraday=is_cn_session_in_progress(),
            )
        )
        lines = [
            f"- 次日验证：已验证 **{len(completed)}** 个交易日（至少 {min_samples} 个后展示胜率）",
        ]
        if pending:
            lines.append(
                f"- 待验证 **{pending}** 条（目标交易日收盘后将自动回填）"
            )
        return lines

    combined_wins = 0
    combined_ok = 0
    tradable_wins = 0
    tradable_n = 0
    rets: List[float] = []

    for entry in completed[-30:]:
        summary = (entry.get("outcome") or {}).get("summary") or {}
        comb = summary.get("combined") or {}
        ok = int(comb.get("ok") or 0)
        if ok <= 0:
            continue
        wr = comb.get("close_win_rate")
        if wr is not None:
            combined_wins += int(round(float(wr) * ok))
            combined_ok += ok
        t_n = int(comb.get("tradable") or 0)
        dwr = comb.get("discipline_win_rate")
        if t_n > 0 and dwr is not None:
            tradable_wins += int(round(float(dwr) * t_n))
            tradable_n += t_n
        avg = comb.get("avg_day_return_pct")
        if avg is not None and t_n > 0:
            rets.append(float(avg))

    lines = [
        f"- 次日验证：近 **{len(completed)}** 个交易日已自动回填（见 `data/daily_picks_history.json` → `outcome`）",
    ]
    if combined_ok > 0:
        lines.append(
            f"- 收盘相对昨收上涨占比（全部候选）：**{combined_wins}/{combined_ok}** "
            f"（{combined_wins / combined_ok:.1%}）"
        )
    if tradable_n > 0:
        avg_ret = sum(rets) / len(rets) if rets else 0.0
        lines.append(
            f"- 按跳空纪律可交易：**{tradable_wins}/{tradable_n}** 当日收涨 "
            f"（{tradable_wins / tradable_n:.1%}）；可交易样本均日内收益约 **{avg_ret:+.2f}%**"
        )
    lines.append(
        "- 说明：「禁追/不买」区间不计入纪律胜率；收盘涨跌仅作参考，不等于推荐失败"
    )
    return lines


def format_latest_outcome_detail_lines() -> List[str]:
    """最近一条已验证记录的逐只摘要（写入报告）。"""
    history = load_history()
    completed = [
        h for h in history
        if isinstance(h.get("outcome"), dict)
        and h["outcome"].get("status") in ("complete", "partial")
    ]
    if not completed:
        return []

    entry = completed[-1]
    outcome = entry.get("outcome") or {}
    partial_note = ""
    if outcome.get("status") == "partial":
        partial_note = "（**盘中快照**，非收盘价）"
    rows = list(outcome.get("momentum_picks") or []) + list(outcome.get("picks") or [])
    ok_rows = [r for r in rows if r.get("status") == "ok"]
    if not ok_rows:
        return []

    lines = [
        "",
        "### 四、上一交易日推荐验证（自动）",
        "",
        f"> 目标交易日 **{entry.get('date')}**；昨收基准日 **{outcome.get('ref_bar_date')}**{partial_note}。",
        "",
        "| 代码 | 名称 | 跳空% | 区间 | 现价vs昨收% | 纪律可交易 | 日内收益% |",
        "|---|------|-------|------|-------------|------------|-----------|",
    ]
    for r in ok_rows[:12]:
        tradable = "是" if r.get("tradable") else "否"
        day_ret = r.get("day_return_pct")
        day_s = f"{day_ret:+.2f}" if day_ret is not None else "-"
        chg_label = r.get("close_chg_pct")
        lines.append(
            f"| {r.get('code')} | {r.get('name')} | {r.get('gap_pct'):+.2f}% | "
            f"{r.get('zone_label')} | {chg_label:+.2f}% | {tradable} | {day_s} |"
        )
    lines.append("")
    return lines
