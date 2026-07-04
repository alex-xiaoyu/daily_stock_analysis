# -*- coding: utf-8 -*-
"""每日选股：翌日开盘纪律（相对昨收的跳空阈值，程序生成，非空泛「观察」）。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Optional, Tuple

import pandas as pd

from src.services.daily_picks_regime import MarketRegime


@dataclass
class TomorrowActionPlan:
    """相对昨收（最近一根已收盘 K 线收盘价）的开盘预案。"""

    ref_close: float
    skip_if_gap_lte_pct: float
    buy_gap_min_pct: float
    buy_gap_max_pct: float
    surprise_gap_min_pct: float
    surprise_gap_max_pct: float
    no_chase_if_gap_gte_pct: float
    ma5: float = 0.0
    ma10: float = 0.0
    track: str = "winrate"
    notes: str = ""

    def to_table_cell(self) -> str:
        """表格用短句。"""
        return (
            f"不买≤{self.skip_if_gap_lte_pct:+.1f}%"
            f"｜可买{self.buy_gap_min_pct:+.1f}~{self.buy_gap_max_pct:+.1f}%"
            f"｜超预期{self.surprise_gap_min_pct:+.1f}~{self.surprise_gap_max_pct:+.1f}%"
            f"｜禁追≥{self.no_chase_if_gap_gte_pct:+.1f}%"
        )

    def to_detail_block(self, code: str, name: str) -> str:
        """报告逐只细则。"""
        ma = ""
        if self.ma5 > 0:
            ma = f" 参考 MA5={self.ma5:.2f}"
            if self.ma10 > 0:
                ma += f" MA10={self.ma10:.2f}"
        lines = [
            f"#### {code} {name}（{'保守' if self.track == 'winrate' else '强势'}）",
            "",
            f"- **基准昨收**：{self.ref_close:.2f}{ma}",
            f"- **放弃/不买**：开盘较昨收低开 **≤ {self.skip_if_gap_lte_pct:.1f}%**，"
            f"或开盘后 30 分钟内无法站稳 MA5/跌破 MA10。",
            f"- **可买区间**：低开 **{self.buy_gap_min_pct:.1f}% ~ {self.buy_gap_max_pct:.1f}%**"
            f"（相对昨收），分时回踩 MA5 不破、量能不缩至地量。",
            f"- **超预期可买**：高开 **{self.surprise_gap_min_pct:.1f}% ~ {self.surprise_gap_max_pct:.1f}%**"
            f"且放量不破 MA5、不冲涨停。",
            f"- **禁止追涨**：高开 **≥ {self.no_chase_if_gap_gte_pct:.1f}%** 一律不追；"
            f"涨停价挂单不参与。",
        ]
        if self.notes:
            lines.append(f"- **补充**：{self.notes}")
        lines.append("")
        return "\n".join(lines)


def _last_closed_close(df: Optional[pd.DataFrame]) -> float:
    if df is None or df.empty:
        return 0.0
    try:
        return float(df.iloc[-1]["close"])
    except (TypeError, ValueError, KeyError):
        return 0.0


def build_tomorrow_action_plan(
    result: Any,
    *,
    df: Optional[pd.DataFrame] = None,
    today_change_pct: float = 0.0,
    track: str = "winrate",
    regime: Optional[MarketRegime] = None,
) -> TomorrowActionPlan:
    """
    生成翌日开盘操作阈值（相对昨收百分比）。

    track: winrate | momentum
    """
    ref = _last_closed_close(df)
    if ref <= 0 and getattr(result, "current_price", 0) > 0:
        ref = float(result.current_price)
    ma5 = float(getattr(result, "ma5", 0) or 0)
    ma10 = float(getattr(result, "ma10", 0) or 0)
    weak = regime == MarketRegime.WEAK

    if track == "momentum":
        skip = -4.0 if not weak else -3.0
        buy_min = skip + 0.5
        buy_max = -0.8
        surprise_min = -0.8
        surprise_max = 1.2 if not weak else 0.8
        no_chase = 1.5 if not weak else 1.2
        notes = (
            "强势表：仅昨强股分歧日低吸；平开高走需回踩昨收或 MA5 确认，"
            "禁止集合竞价抢高开。"
        )
        if today_change_pct >= 7.0:
            notes += f" 当日已涨{today_change_pct:.1f}%，翌日更忌追高。"
    else:
        skip = -2.5 if weak else -2.0
        buy_min = skip + 0.3
        buy_max = 0.8 if not weak else 0.5
        surprise_min = buy_max
        surprise_max = 2.5 if not weak else 2.0
        no_chase = surprise_max + 0.3
        notes = "保守表：分批低吸；弱市仅小仓试错。"
        if getattr(result, "support_ma5", False) and ma5 > 0:
            notes += f" 回踩 MA5≈{ma5:.2f} 为首选买点。"
        elif ma10 > 0:
            notes += f" 跌破 MA10≈{ma10:.2f} 当日放弃。"

    return TomorrowActionPlan(
        ref_close=ref,
        skip_if_gap_lte_pct=skip,
        buy_gap_min_pct=buy_min,
        buy_gap_max_pct=buy_max,
        surprise_gap_min_pct=surprise_min,
        surprise_gap_max_pct=surprise_max,
        no_chase_if_gap_gte_pct=no_chase,
        ma5=ma5,
        ma10=ma10,
        track=track,
        notes=notes,
    )


def classify_gap_pct(gap_pct: float, plan: TomorrowActionPlan) -> str:
    """
    按翌日开盘跳空相对昨收划分纪律区间。

    Returns:
        skip | buy | surprise | no_chase | neutral（未落入可交易区间）
    """
    if gap_pct <= plan.skip_if_gap_lte_pct:
        return "skip"
    if gap_pct >= plan.no_chase_if_gap_gte_pct:
        return "no_chase"
    if plan.buy_gap_min_pct <= gap_pct <= plan.buy_gap_max_pct:
        return "buy"
    if plan.surprise_gap_min_pct <= gap_pct <= plan.surprise_gap_max_pct:
        return "surprise"
    return "neutral"


def plan_entry_stop_from_plan(plan: TomorrowActionPlan) -> Tuple[str, str]:
    """与旧字段兼容的简短介入/止损。"""
    entry = plan.to_table_cell()
    stop = (
        f"跌破 MA10({plan.ma10:.2f})或较买入亏损≥3%减仓"
        if plan.ma10 > 0
        else "跌破昨收或亏损≥3%减仓"
    )
    return entry, stop
