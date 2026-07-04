# -*- coding: utf-8 -*-
from __future__ import annotations

import os
import sys
import unittest

import pandas as pd
from types import SimpleNamespace

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from src.services.daily_picks_action_plan import build_tomorrow_action_plan
from src.services.daily_picks_regime import MarketRegime


class TestDailyPicksActionPlan(unittest.TestCase):
    def test_winrate_plan_has_gap_thresholds(self) -> None:
        df = pd.DataFrame({"close": [10.0 + i * 0.05 for i in range(40)]})
        result = SimpleNamespace(
            current_price=12.0,
            ma5=11.5,
            ma10=11.0,
            support_ma5=True,
        )
        plan = build_tomorrow_action_plan(
            result,
            df=df,
            today_change_pct=1.0,
            track="winrate",
            regime=MarketRegime.CONSOLIDATION,
        )
        self.assertGreater(plan.ref_close, 0)
        cell = plan.to_table_cell()
        self.assertIn("不买", cell)
        self.assertIn("可买", cell)
        self.assertIn("超预期", cell)
        detail = plan.to_detail_block("600519", "测试")
        self.assertIn("放弃/不买", detail)

    def test_momentum_stricter_no_chase(self) -> None:
        df = pd.DataFrame({"close": [8.0 + i * 0.08 for i in range(40)]})
        result = SimpleNamespace(current_price=11.0, ma5=10.5, ma10=10.0, support_ma5=True)
        plan = build_tomorrow_action_plan(
            result,
            df=df,
            today_change_pct=8.0,
            track="momentum",
        )
        self.assertLess(plan.no_chase_if_gap_gte_pct, 3.0)


if __name__ == "__main__":
    unittest.main()
