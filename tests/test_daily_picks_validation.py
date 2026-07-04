# -*- coding: utf-8 -*-
from __future__ import annotations

import os
import sys
import unittest
from datetime import date
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pandas as pd

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from src.services.daily_picks_action_plan import (
    build_tomorrow_action_plan,
    classify_gap_pct,
)
from src.services.daily_picks_validation import (
    summarize_outcomes,
    validate_pick_outcome,
    validate_pending_daily_picks,
)
from src.services.daily_picks_regime import MarketRegime


class TestClassifyGapPct(unittest.TestCase):
    def test_momentum_buy_zone(self) -> None:
        plan = build_tomorrow_action_plan(
            SimpleNamespace(current_price=10.0, ma5=9.5, ma10=9.0, support_ma5=True),
            today_change_pct=8.0,
            track="momentum",
        )
        self.assertEqual(classify_gap_pct(-2.0, plan), "buy")
        self.assertEqual(classify_gap_pct(-5.0, plan), "skip")
        self.assertEqual(classify_gap_pct(2.0, plan), "no_chase")


class TestValidatePickOutcome(unittest.TestCase):
    def test_validate_with_mock_fetcher(self) -> None:
        ref_d = date(2026, 5, 25)
        tgt_d = date(2026, 5, 26)
        df = pd.DataFrame(
            [
                {
                    "date": "2026-05-25",
                    "open": 100,
                    "high": 101,
                    "low": 99,
                    "close": 100,
                    "volume": 1,
                },
                {
                    "date": "2026-05-26",
                    "open": 97,
                    "high": 98,
                    "low": 96,
                    "close": 98,
                    "volume": 1,
                },
            ]
        )
        fetcher = MagicMock()
        fetcher.get_daily_data.return_value = (df, "mock")

        out = validate_pick_outcome(
            {
                "code": "600519",
                "name": "测试",
                "track": "momentum",
                "ref_close": 100.0,
                "today_change_pct": 8.0,
            },
            target_trade_date=tgt_d,
            ref_bar_date=ref_d,
            regime=MarketRegime.CONSOLIDATION,
            fetcher=fetcher,
        )
        self.assertEqual(out["status"], "ok")
        self.assertEqual(out["zone"], "buy")
        self.assertTrue(out["tradable"])
        self.assertAlmostEqual(out["gap_pct"], -3.0)
        self.assertAlmostEqual(out["day_return_pct"], (98 - 97) / 97 * 100, places=1)

    def test_prefers_ref_bar_close_over_stale_stored_ref(self) -> None:
        """选股在 T-1 盘中生成时 ref_close 可能仍是 T-2 收盘，验证应取 ref_bar_date K 线。"""
        ref_d = date(2026, 5, 26)
        tgt_d = date(2026, 5, 27)
        df = pd.DataFrame(
            [
                {
                    "date": "2026-05-26",
                    "open": 209.61,
                    "high": 223.9,
                    "low": 209.61,
                    "close": 218.99,
                    "volume": 1,
                },
                {
                    "date": "2026-05-27",
                    "open": 207.31,
                    "high": 231.69,
                    "low": 206.0,
                    "close": 226.99,
                    "volume": 1,
                },
            ]
        )
        fetcher = MagicMock()
        fetcher.get_daily_data.return_value = (df, "mock")

        out = validate_pick_outcome(
            {
                "code": "300959",
                "name": "线上线下",
                "track": "momentum",
                "ref_close": 186.58,
                "today_change_pct": 17.37,
            },
            target_trade_date=tgt_d,
            ref_bar_date=ref_d,
            regime=MarketRegime.CONSOLIDATION,
            fetcher=fetcher,
        )
        self.assertEqual(out["status"], "ok")
        self.assertAlmostEqual(out["ref_close"], 218.99, places=2)
        self.assertAlmostEqual(out["gap_pct"], -5.33, places=1)
        self.assertAlmostEqual(out["low_gap_pct"], -5.93, places=1)
        self.assertEqual(out["zone"], "skip")
        self.assertFalse(out["tradable"])
        self.assertAlmostEqual(out["close_chg_pct"], 3.65, places=1)


class TestSummarizeOutcomes(unittest.TestCase):
    def test_summary_rates(self) -> None:
        rows = [
            {
                "status": "ok",
                "tradable": True,
                "close_chg_pct": 1.0,
                "day_return_pct": 0.5,
            },
            {
                "status": "ok",
                "tradable": False,
                "close_chg_pct": -1.0,
                "day_return_pct": None,
            },
        ]
        s = summarize_outcomes([], rows)["momentum"]
        self.assertEqual(s["ok"], 2)
        self.assertEqual(s["tradable"], 1)
        self.assertEqual(s["close_win_rate"], 0.5)
        self.assertEqual(s["discipline_win_rate"], 1.0)


class TestValidatePending(unittest.TestCase):
    @patch("src.services.daily_picks_validation.save_history_with_outcomes")
    @patch("src.services.daily_picks_validation.validate_history_entry")
    @patch("src.services.daily_picks_validation.load_history")
    @patch("src.services.daily_picks_validation.is_cn_session_in_progress")
    @patch("src.services.daily_picks_validation.get_session_trade_date")
    @patch("src.services.daily_picks_validation.get_effective_trading_date")
    def test_intraday_validates_today(
        self,
        mock_effective,
        mock_session,
        mock_in_progress,
        mock_load,
        mock_validate_entry,
        mock_save,
    ) -> None:
        mock_effective.return_value = date(2026, 5, 25)
        mock_session.return_value = date(2026, 5, 26)
        mock_in_progress.return_value = True
        mock_load.return_value = [
            {"date": "2026-05-26", "picks": [], "momentum_picks": [{"code": "600519"}]},
        ]
        mock_validate_entry.side_effect = lambda e, **kw: {**e, "outcome": {"status": "partial"}}
        n = validate_pending_daily_picks(allow_intraday=True)
        self.assertEqual(n, 1)
        mock_validate_entry.assert_called_once()

    @patch("src.services.daily_picks_validation.save_history_with_outcomes")
    @patch("src.services.daily_picks_validation.validate_history_entry")
    @patch("src.services.daily_picks_validation.load_history")
    @patch("src.services.daily_picks_validation.is_cn_session_in_progress")
    @patch("src.services.daily_picks_validation.get_session_trade_date")
    @patch("src.services.daily_picks_validation.get_effective_trading_date")
    def test_skips_future_when_not_intraday(
        self,
        mock_effective,
        mock_session,
        mock_in_progress,
        mock_load,
        mock_validate_entry,
        mock_save,
    ) -> None:
        mock_effective.return_value = date(2026, 5, 25)
        mock_session.return_value = date(2026, 5, 26)
        mock_in_progress.return_value = False
        mock_load.return_value = [
            {"date": "2026-05-26", "picks": [], "momentum_picks": []},
        ]
        n = validate_pending_daily_picks(allow_intraday=False)
        self.assertEqual(n, 0)
        mock_validate_entry.assert_not_called()


if __name__ == "__main__":
    unittest.main()
