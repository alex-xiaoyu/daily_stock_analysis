# -*- coding: utf-8 -*-

import unittest
from types import SimpleNamespace

from src.services.action_plan_context import (
    build_holdings_risk,
    build_trading_action_context,
    classify_market_regime,
    is_passive_next_day_action,
    strengthen_next_day_action,
    summarize_market_overview,
)


class TestActionPlanContext(unittest.TestCase):
    def test_classify_market_regime_weak(self):
        ov = SimpleNamespace(
            up_count=800,
            down_count=4500,
            median_change_pct=-1.5,
            main_board_median_change_pct=-2.0,
        )
        self.assertEqual(classify_market_regime(ov), "偏弱")

    def test_holdings_risk_deep_loss(self):
        risk = build_holdings_risk(
            {"cost_price": 100.0, "current_price": 90.0, "unrealized_pnl_pct": -10.0}
        )
        self.assertTrue(risk["deep_loss_triggered"])
        self.assertEqual(risk["cost_based_stop_price"], 92.0)

    def test_strengthen_passive_action(self):
        from src.analyzer import AnalysisResult

        ctx = {
            "trading_action_context": build_trading_action_context(
                market_environment={
                    "available": True,
                    "regime": "偏弱",
                    "note": "test",
                },
                user_holdings={"cost_price": 100, "current_price": 90, "unrealized_pnl_pct": -10},
            ),
            "today": {"high": 95.0},
        }
        result = AnalysisResult(
            code="300442",
            name="测试",
            sentiment_score=40,
            trend_prediction="震荡",
            operation_advice="观望",
            success=True,
            dashboard={
                "core_conclusion": {
                    "position_advice": {"next_day_action": "持有观察"},
                },
                "battle_plan": {
                    "sniper_points": {
                        "stop_loss": "止损位：88.00元",
                        "take_profit": "目标位：95.00元",
                    }
                },
            },
        )
        out = strengthen_next_day_action(result, ctx)
        action = out.dashboard["core_conclusion"]["position_advice"]["next_day_action"]
        self.assertIn("明天主操作", action)
        self.assertIn("止损", action)
        self.assertFalse(is_passive_next_day_action(action))

    def test_summarize_market_overview(self):
        idx = SimpleNamespace(
            name="上证指数",
            code="000001",
            change_pct=-2.0,
            amount=1.2e12,
            amplitude=1.5,
        )
        ov = SimpleNamespace(
            date="2026-05-21",
            indices=[idx],
            up_count=700,
            down_count=4700,
            flat_count=0,
            limit_up_count=30,
            limit_down_count=80,
            total_amount=1.5e4,
            median_change_pct=-1.8,
            main_board_median_change_pct=-2.1,
            top_sectors=[{"name": "银行", "change_pct": 1.2}],
            bottom_sectors=[{"name": "传媒", "change_pct": -3.5}],
        )
        summary = summarize_market_overview(ov)
        self.assertTrue(summary["available"])
        self.assertEqual(summary["regime"], "偏弱")


if __name__ == "__main__":
    unittest.main()
