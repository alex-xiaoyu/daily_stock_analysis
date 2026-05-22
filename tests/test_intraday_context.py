# -*- coding: utf-8 -*-

import unittest

from src.services.intraday_context import build_intraday_session_context


class TestIntradayContext(unittest.TestCase):
    def test_build_session_with_drawdown(self):
        today = {
            "open": 80.0,
            "high": 85.0,
            "low": 70.0,
            "close": 71.15,
            "pct_chg": -10.5,
        }
        yesterday = {"close": 79.5}
        ctx = build_intraday_session_context(today, yesterday)
        self.assertIsNotNone(ctx)
        self.assertEqual(ctx["close_change_pct"], -10.5)
        self.assertLess(ctx["drawdown_from_high_pct"], -15)
        self.assertGreater(ctx["amplitude_pct"], 15)

    def test_returns_none_without_ohlc(self):
        self.assertIsNone(build_intraday_session_context({}, {}))


if __name__ == "__main__":
    unittest.main()
