# -*- coding: utf-8 -*-
"""A 股异动监控（监管偏离值，数据源不依赖 push2his）。"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, Dict, Optional, Tuple

import pandas as pd

from data_provider.base import normalize_stock_code
from src.services.daily_picks_fetch import unwrap_daily_dataframe

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class BoardRule:
    board: str
    threshold_pct: float
    index_code: str
    st_threshold_pct: Optional[float] = None


def _board_rule(code: str, *, is_st: bool = False) -> Optional[BoardRule]:
    c = normalize_stock_code(code)
    if not c or len(c) != 6:
        return None
    if c.startswith("688"):
        rule = BoardRule("科创板", 30.0, "000688")
    elif c.startswith("30"):
        rule = BoardRule("创业板", 30.0, "399102")
    elif c.startswith(("8", "4")):
        rule = BoardRule("北交所", 40.0, "899050")
    elif c.startswith("60"):
        rule = BoardRule("上证主板", 20.0, "000001", st_threshold_pct=12.0)
    elif c.startswith(("00", "001", "002", "003")):
        rule = BoardRule("深证主板", 20.0, "399106", st_threshold_pct=12.0)
    else:
        return None
    if is_st and rule.st_threshold_pct is not None:
        return BoardRule(rule.board + "(ST)", rule.st_threshold_pct, rule.index_code, rule.st_threshold_pct)
    return rule


def _period_return_pct(df: pd.DataFrame, n: int) -> Optional[float]:
    if df is None or len(df) < n + 1:
        return None
    work = df.sort_values("date")
    close = pd.to_numeric(work["close"], errors="coerce")
    if close.isna().iloc[-1] or close.isna().iloc[-(n + 1)]:
        return None
    base = float(close.iloc[-(n + 1)])
    last = float(close.iloc[-1])
    if base <= 0:
        return None
    return round((last / base - 1.0) * 100.0, 2)


def _fetch_daily(fetcher: Any, symbol: str, days: int = 40) -> Optional[pd.DataFrame]:
    try:
        raw = fetcher.get_daily_data(symbol, days=days)
        return unwrap_daily_dataframe(raw)
    except Exception as exc:
        logger.debug("[异动] 日K %s 失败: %s", symbol, exc)
        return None


def _warning_level(progress_pct: float) -> Tuple[str, str]:
    if progress_pct >= 100:
        return "已触发异动", "🔴"
    if progress_pct >= 80:
        return "临近异动", "🟠"
    if progress_pct >= 60:
        return "异动警戒", "🟡"
    if progress_pct >= 40:
        return "轻度偏离", "🟢"
    return "安全区间", "⚪"


def compute_abnormal_movement(
    stock_code: str,
    fetcher: Any,
    *,
    is_st: bool = False,
) -> Dict[str, Any]:
    """
    计算 3/10/30 日偏离值与异动进度（skill Step 6.6，K 线走 fetcher 多源）。
    """
    code = normalize_stock_code(stock_code)
    rule = _board_rule(code, is_st=is_st)
    if rule is None:
        return {"status": "not_applicable", "reason": "非 A 股或无法识别板块"}

    stock_df = _fetch_daily(fetcher, code)
    index_df = _fetch_daily(fetcher, rule.index_code)
    if stock_df is None or index_df is None:
        return {
            "status": "failed",
            "reason": "个股或基准指数日 K 不可用",
            "board": rule.board,
            "index_code": rule.index_code,
        }

    out: Dict[str, Any] = {
        "status": "ok",
        "code": code,
        "board": rule.board,
        "threshold_pct": rule.threshold_pct,
        "index_code": rule.index_code,
    }

    for n, label in ((3, "3d"), (10, "10d"), (30, "30d")):
        s_ret = _period_return_pct(stock_df, n)
        i_ret = _period_return_pct(index_df, n)
        if s_ret is None or i_ret is None:
            continue
        deviation = round(s_ret - i_ret, 2)
        out[f"stock_{label}_pct"] = s_ret
        out[f"index_{label}_pct"] = i_ret
        out[f"deviation_{label}_pct"] = deviation

    dev3 = out.get("deviation_3d_pct")
    if dev3 is not None:
        progress = round(abs(dev3) / rule.threshold_pct * 100.0, 1)
        remaining = round(rule.threshold_pct - abs(dev3), 2)
        level, emoji = _warning_level(progress)
        out["deviation_3d_progress_pct"] = progress
        out["deviation_3d_remaining_pct"] = remaining
        out["warning_level"] = level
        out["warning_emoji"] = emoji

    dev10 = out.get("deviation_10d_pct")
    if dev10 is not None:
        out["severe_10d_near"] = dev10 >= 80 or dev10 <= -40
    dev30 = out.get("deviation_30d_pct")
    if dev30 is not None:
        out["severe_30d_near"] = dev30 >= 160 or dev30 <= -56

    return out


def format_abnormal_movement_markdown(block: Dict[str, Any]) -> str:
    if block.get("status") != "ok":
        return f"- 异动监控: {block.get('reason', block.get('status'))}"

    lines = [
        f"- 板块: **{block.get('board')}** | 阈值: **{block.get('threshold_pct')}%** | "
        f"基准: `{block.get('index_code')}`",
    ]
    if block.get("deviation_3d_pct") is not None:
        lines.append(
            f"- 3日偏离: **{block['deviation_3d_pct']}%** "
            f"（个股 {block.get('stock_3d_pct')}% − 指数 {block.get('index_3d_pct')}%）| "
            f"进度 **{block.get('deviation_3d_progress_pct')}%** "
            f"{block.get('warning_emoji')} {block.get('warning_level')}"
        )
    if block.get("deviation_10d_pct") is not None:
        flag = " ⚠️临近严重异动" if block.get("severe_10d_near") else ""
        lines.append(f"- 10日偏离: **{block['deviation_10d_pct']}%**{flag}")
    if block.get("deviation_30d_pct") is not None:
        flag = " ⚠️临近严重异动" if block.get("severe_30d_near") else ""
        lines.append(f"- 30日偏离: **{block['deviation_30d_pct']}%**{flag}")
    return "\n".join(lines)
