# -*- coding: utf-8 -*-

from datetime import date

import pandas as pd

from src.services.stock_memory_evaluation import (
    VERDICT_BASELINE,
    VERDICT_CORRECT,
    VERDICT_FALSE_NEGATIVE,
    evaluate_daily_prediction,
    is_spot_degraded_for_daily_picks_llm,
    resolve_today_pct,
    should_skip_stock_memory_llm,
)


def test_baseline_when_no_prediction():
    r = evaluate_daily_prediction(next_day_action=None, today_pct=2.0)
    assert r["verdict"] == VERDICT_BASELINE


def test_correct_when_up_matches():
    r = evaluate_daily_prediction(
        next_day_action="明日逢低买入，看涨",
        operation_advice="买入",
        today_pct=3.0,
        band_pct=1.5,
    )
    assert r["verdict"] == VERDICT_CORRECT
    assert r["direction_correct"] is True


def test_should_skip_llm_on_baseline():
    skip, reason = should_skip_stock_memory_llm(
        {"system_verdict": VERDICT_BASELINE, "missing_data": []}
    )
    assert skip is True
    assert "首日" in reason


def test_should_skip_llm_when_missing_today_pct():
    skip, _ = should_skip_stock_memory_llm(
        {
            "system_verdict": "unknown",
            "missing_data": [{"key": "today_pct", "label": "今日涨跌幅"}],
        }
    )
    assert skip is True


def test_spot_degraded_for_sina_without_turnover():
    assert is_spot_degraded_for_daily_picks_llm("新浪", has_turnover=False) is True
    assert is_spot_degraded_for_daily_picks_llm("东财", has_turnover=True) is False


def test_resolve_today_pct_uses_pct_chg_on_bar_date():
    df = pd.DataFrame(
        [
            {"date": "2026-05-22", "close": 10.0, "pct_chg": 10.0},
            {"date": "2026-05-25", "close": 10.32, "pct_chg": 0.19},
        ]
    )
    pct, meta = resolve_today_pct(df, date(2026, 5, 25))
    assert pct == 0.19
    assert meta["source"] == "daily_pct_chg"


def test_resolve_today_pct_not_blind_last_two_rows_when_kline_behind():
    """K 线止于 5/22 时不应把 5/22 的 +10% 当成 5/25 的涨跌。"""
    df = pd.DataFrame(
        [
            {"date": "2026-05-21", "close": 9.0, "pct_chg": 5.0},
            {"date": "2026-05-22", "close": 10.0, "pct_chg": 10.0},
        ]
    )
    pct, meta = resolve_today_pct(df, date(2026, 5, 25), realtime_change_pct=0.19)
    assert pct == 0.19
    assert meta["source"] == "realtime"
    assert meta.get("reason") == "kline_behind_bar_date"


def test_false_negative_when_flat_but_rally():
    r = evaluate_daily_prediction(
        next_day_action="观望，暂不介入",
        today_pct=5.0,
        band_pct=1.5,
    )
    assert r["verdict"] == VERDICT_FALSE_NEGATIVE
