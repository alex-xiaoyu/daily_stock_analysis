# -*- coding: utf-8 -*-

from datetime import date

import pandas as pd

from src.services.stock_memory_reflection import (
    build_reflection_context,
    summarize_daily_bars,
)
from src.services.stock_reflection_agent import extract_reflection_lesson


def test_summarize_daily_bars_tail():
    df = pd.DataFrame(
        [
            {"date": "2026-05-22", "open": 10, "high": 10.5, "low": 9.8, "close": 10.2, "pct_chg": 1.0, "volume": 1000},
            {"date": "2026-05-25", "open": 10.3, "high": 10.8, "low": 10.1, "close": 10.5, "pct_chg": 2.9, "volume": 1200},
        ]
    )
    rows = summarize_daily_bars(df, tail_n=5, bar_date=date(2026, 5, 25))
    assert len(rows) == 2
    assert rows[-1]["close"] == 10.5
    assert rows[-1]["pct_chg"] == 2.9


def test_build_reflection_context_intraday():
    df = pd.DataFrame(
        [
            {"date": "2026-05-22", "open": 93.0, "high": 94.0, "low": 92.0, "close": 93.35, "pct_chg": -1.0, "volume": 1e6},
            {"date": "2026-05-25", "open": 93.5, "high": 95.0, "low": 93.0, "close": 94.58, "pct_chg": 1.32, "volume": 1.1e6},
        ]
    )
    ctx = build_reflection_context(
        df,
        bar_date=date(2026, 5, 25),
        realtime={"volume_ratio": 0.9},
    )
    assert ctx["daily_bar_count"] == 2
    assert ctx["intraday_session"]["close"] == 94.58
    assert ctx["intraday_session"]["intraday_pattern"]


def test_extract_reflection_lesson():
    md = "## 档案教训\n看好但应等回踩 MA5 再动手。"
    assert "MA5" in (extract_reflection_lesson(md) or "")
