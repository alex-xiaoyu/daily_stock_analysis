# -*- coding: utf-8 -*-
"""每日选股历史记录（用于对比与后续胜率统计）。"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

logger = logging.getLogger(__name__)

_CN_TZ = timezone(timedelta(hours=8))


def _history_path() -> Path:
    root = Path(__file__).resolve().parents[2]
    data_dir = root / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    return data_dir / "daily_picks_history.json"


def load_history() -> List[Dict[str, Any]]:
    path = _history_path()
    if not path.exists():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except Exception as exc:
        logger.warning("[每日选股] 读取历史失败: %s", exc)
        return []


def save_history_entry(
    *,
    date_str: str,
    mode: str,
    regime: str,
    picks: Sequence[Dict[str, Any]],
    market_note: str = "",
    momentum_picks: Optional[Sequence[Dict[str, Any]]] = None,
) -> None:
    history = load_history()
    entry: Dict[str, Any] = {
        "date": date_str,
        "mode": mode,
        "regime": regime,
        "market_note": market_note,
        "picks": picks,
        "saved_at": datetime.now(_CN_TZ).isoformat(),
    }
    if momentum_picks:
        entry["momentum_picks"] = list(momentum_picks)
    history = [h for h in history if h.get("date") != date_str]
    history.append(entry)
    history.sort(key=lambda x: x.get("date", ""))
    if len(history) > 120:
        history = history[-120:]
    try:
        _history_path().write_text(
            json.dumps(history, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    except Exception as exc:
        logger.warning("[每日选股] 写入历史失败: %s", exc)


def get_previous_pick_codes(before_date: Optional[str] = None) -> List[str]:
    """取上一交易日的候选代码（用于「新晋」标记）。"""
    history = load_history()
    if not history:
        return []
    if before_date:
        prior = [h for h in history if h.get("date", "") < before_date]
    else:
        prior = history[:-1] if len(history) > 1 else []
    if not prior:
        return []
    last = prior[-1]
    codes = []
    for item in last.get("picks") or []:
        if isinstance(item, dict) and item.get("code"):
            codes.append(str(item["code"]))
    return codes


def format_history_summary_lines() -> List[str]:
    """简要历史统计说明（样本不足时提示）。"""
    history = load_history()
    if len(history) < 3:
        return [
            "- 历史命中率：样本不足（需累计至少 3 个交易日选股记录后统计）",
        ]
    lines = [f"- 已记录 {len(history)} 个交易日选股快照（见 `data/daily_picks_history.json`）"]
    lines.append("- 后续可基于该文件回填 7/14/30 日涨跌，做胜率与盈亏比复盘")
    return lines
