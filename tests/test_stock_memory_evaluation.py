# -*- coding: utf-8 -*-

from src.services.stock_memory_evaluation import (
    VERDICT_BASELINE,
    VERDICT_CORRECT,
    VERDICT_FALSE_NEGATIVE,
    evaluate_daily_prediction,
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


def test_false_negative_when_flat_but_rally():
    r = evaluate_daily_prediction(
        next_day_action="观望，暂不介入",
        today_pct=5.0,
        band_pct=1.5,
    )
    assert r["verdict"] == VERDICT_FALSE_NEGATIVE
