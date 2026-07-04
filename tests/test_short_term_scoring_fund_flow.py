# -*- coding: utf-8 -*-

from src.services.short_term_scoring import _score_capital_flow


def test_score_capital_flow_main_net_ratio_strong():
    pts, sig = _score_capital_flow(
        {"status": "ok", "main_net_ratio_pct": 12.0},
        35.0,
    )
    assert pts == 35.0
    assert any("强势" in s for s in sig)


def test_score_capital_flow_missing_uses_default():
    pts, sig = _score_capital_flow(None, 35.0, missing_default_score=16.0)
    assert pts == 16.0
    assert any("中性" in s for s in sig)


def test_score_capital_flow_main_net_ratio_outflow():
    pts, sig = _score_capital_flow(
        {"status": "ok", "main_net_ratio_pct": -6.89},
        35.0,
    )
    assert pts == 35.0 * 0.2
    assert any("明显流出" in s for s in sig)
