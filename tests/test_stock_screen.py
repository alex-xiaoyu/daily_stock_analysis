# -*- coding: utf-8 -*-

from src.services.stock_screen import (
    RuleResult,
    StockScreenConfig,
    _all_passed,
    _evaluate_deep_rules,
    _evaluate_spot_rules,
    _gain_20d_from_tail,
    _kline_as_of_bar_date,
    _merge_rules,
    _sum_main_inflow_5d,
    build_stock_screen_markdown,
)


def test_spot_rules_st_and_board() -> None:
    cfg = StockScreenConfig(bar_date="2026-06-03")
    ok = _evaluate_spot_rules(
        "600519",
        "贵州茅台",
        turnover_pct=2.5,
        amount_yi=10.0,
        change_pct=2.0,
        cfg=cfg,
    )
    assert _all_passed(ok)
    st = _evaluate_spot_rules(
        "600519", "ST某某", turnover_pct=2.0, amount_yi=1.0, change_pct=1.0, cfg=cfg
    )
    assert not any(r.rule_id == "r1_not_st" and r.passed for r in st)
    kcb = _evaluate_spot_rules(
        "688001", "科创", turnover_pct=2.0, amount_yi=1.0, change_pct=1.0, cfg=cfg
    )
    assert not any(r.rule_id == "r2_board" and r.passed for r in kcb)


def test_main_inflow_5d_sum() -> None:
    rows = [{"main_net": 1e8}, {"main_net": 2e8}, {"main_net": -0.5e8}]
    assert _sum_main_inflow_5d(rows) == 2.5


def test_gain_20d_from_tail() -> None:
    tail = [{"close": 10.0 + i * 0.1} for i in range(25)]
    g = _gain_20d_from_tail(tail)
    assert g is not None
    assert g > 0


def test_spot_rules_amount_and_day_change() -> None:
    cfg = StockScreenConfig(bar_date="2026-06-03")
    low_amt = _evaluate_spot_rules(
        "600519", "贵州茅台", turnover_pct=2.0, amount_yi=0.8, change_pct=2.0, cfg=cfg
    )
    assert not any(r.rule_id == "r4_amount" and r.passed for r in low_amt)
    dump = _evaluate_spot_rules(
        "600519", "贵州茅台", turnover_pct=2.0, amount_yi=2.0, change_pct=-5.0, cfg=cfg
    )
    assert not any(r.rule_id == "r11_day_change" and r.passed for r in dump)


def test_deep_rules_all_pass() -> None:
    cfg = StockScreenConfig(bar_date="2026-06-03")
    rules = _evaluate_deep_rules(
        main_5d_yi=1.2,
        gain_20d=5.0,
        ma5=11.0,
        ma20=10.0,
        close=11.5,
        cfg=cfg,
    )
    assert _all_passed(rules)


def test_deep_rules_main_and_gain_limits() -> None:
    cfg = StockScreenConfig(bar_date="2026-06-03")
    weak_main = _evaluate_deep_rules(
        main_5d_yi=0.2,
        gain_20d=5.0,
        ma5=11.0,
        ma20=10.0,
        close=11.5,
        cfg=cfg,
    )
    assert not any(r.rule_id == "r7_main_inflow_5d" and r.passed for r in weak_main)
    hot = _evaluate_deep_rules(
        main_5d_yi=1.0,
        gain_20d=60.0,
        ma5=11.0,
        ma20=10.0,
        close=11.5,
        cfg=cfg,
    )
    assert not any(r.rule_id == "r8_gain_20d" and r.passed for r in hot)
    below_ma5 = _evaluate_deep_rules(
        main_5d_yi=1.0,
        gain_20d=5.0,
        ma5=12.0,
        ma20=10.0,
        close=11.0,
        cfg=cfg,
    )
    assert not any(r.rule_id == "r10_above_ma5" and r.passed for r in below_ma5)


def test_merge_rules_overrides() -> None:
    a = [RuleResult("r5_turnover", "t", True, 2.0, "1-20")]
    b = [RuleResult("r5_turnover", "t2", False, 0.5, "1-20")]
    merged = _merge_rules(a, b)
    assert len(merged) == 1
    assert not merged[0].passed


def test_kline_as_of_bar_date_truncates_future_bars() -> None:
    kline = {
        "daily_tail": [
            {"date": "2026-05-29", "close": 8.0},
            {"date": "2026-05-30", "close": 9.0},
            {"date": "2026-06-02", "close": 10.0},
            {"date": "2026-06-03", "close": 10.0},
            {"date": "2026-06-04", "close": 11.0},
            {"date": "2026-06-05", "close": 12.0},
        ],
        "close": 12.0,
        "ma5": 99.0,
    }
    cut = _kline_as_of_bar_date(kline, "2026-06-04")
    assert len(cut["daily_tail"]) == 5
    assert cut["close"] == 11.0
    assert cut["ma5"] == 9.6


def test_markdown_empty_passed() -> None:
    md = build_stock_screen_markdown(
        {"bar_date": "2026-06-03", "generated_at": "t", "stats": {"passed": 0}, "passed": []}
    )
    assert "无标的通过" in md
