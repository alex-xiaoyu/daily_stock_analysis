# -*- coding: utf-8 -*-
"""Tests for daily picks macro filters and regime detection."""

import unittest

import pandas as pd

from src.services.daily_picks_regime import MarketRegime, detect_market_regime


class DailyPicksFiltersTestCase(unittest.TestCase):
    def _index_df(self, closes: list) -> pd.DataFrame:
        dates = pd.date_range("2026-01-01", periods=len(closes), freq="B")
        return pd.DataFrame({"date": dates, "close": closes})

    def test_strong_regime(self) -> None:
        closes = [3000 + i * 12 for i in range(30)]
        regime, note, allowed = detect_market_regime(self._index_df(closes))
        self.assertEqual(regime, MarketRegime.STRONG)
        self.assertTrue(allowed)
        self.assertIn("强市", note)

    def test_blocks_weak_market(self) -> None:
        closes = [3200.0] * 22 + [3150.0, 3120.0, 3100.0, 3020.0]
        regime, note, allowed = detect_market_regime(self._index_df(closes), weak_decline_pct=1.5)
        self.assertEqual(regime, MarketRegime.WEAK)
        self.assertFalse(allowed)
        self.assertIn("弱市", note)

    def test_consolidation_regime(self) -> None:
        closes = [3100 + (i % 3 - 1) * 2 for i in range(30)]
        regime, _, allowed = detect_market_regime(
            self._index_df(closes),
            range_low=-2.0,
            range_high=3.0,
        )
        self.assertEqual(regime, MarketRegime.CONSOLIDATION)
        self.assertTrue(allowed)


if __name__ == "__main__":
    unittest.main()
