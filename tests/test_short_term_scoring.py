# -*- coding: utf-8 -*-

from unittest.mock import MagicMock, patch

from src.services.short_term_scoring import (
    ShortTermScore,
    _score_chip,
    _tier,
    build_limit_pool_index,
    resolve_short_term_weights,
    score_one_stock,
)


def test_tier_thresholds():
    assert _tier(91) == "A+"
    assert _tier(85) == "A"
    assert _tier(72) == "B"
    assert _tier(50) == "C"


def test_score_chip_enabled_uses_concentration():
    pts, signals = _score_chip(
        {"profit_ratio": 0.55, "concentration_90": 0.12},
        max_pts=15.0,
        enabled=True,
    )
    assert pts > 8
    assert any("集中度" in s for s in signals)


def test_build_limit_pool_index():
    idx = build_limit_pool_index(
        [{"code": "600519", "consecutive_boards": 2, "industry": "白酒"}]
    )
    assert "600519" in idx


def test_resolve_short_term_weights_from_config():
    cfg = MagicMock(
        short_term_funds_weight=40,
        short_term_emotion_weight=18,
        short_term_chip_weight=15,
        short_term_technical_weight=20,
        short_term_catalyst_weight=7,
    )
    weights = resolve_short_term_weights(cfg)
    assert weights["capital_flow"] == 40
    assert weights["emotion_position"] == 18
    assert weights["chip"] == 15
    assert weights["technical"] == 20
    assert weights["catalyst"] == 7


@patch("src.services.short_term_scoring._score_technical", return_value=(12.0, ["多头"]))
@patch("src.services.short_term_scoring._score_catalyst", return_value=(6.0, []))
@patch("src.services.short_term_scoring._score_chip", return_value=(7.0, []))
@patch("src.agent.tools.data_tools._handle_get_capital_flow")
def test_score_one_stock_in_limit_pool(mock_cf, *_mocks):
    mock_cf.return_value = {"status": "ok", "inflow_5d": 1e8}
    fetcher = MagicMock()
    lp = {
        "600519": {
            "consecutive_boards": 2,
            "change_pct": 10.0,
            "industry": "白酒",
        }
    }
    s = score_one_stock(
        "600519",
        "贵州茅台",
        fetcher=fetcher,
        config=MagicMock(short_term_enrich_chip=False, short_term_enrich_news=False),
        limit_pool_index=lp,
        hot_industries={"白酒"},
    )
    assert isinstance(s, ShortTermScore)
    assert s.total > 40
    assert s.breakdown["emotion_position"] > 10
