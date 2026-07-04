# -*- coding: utf-8 -*-
"""Tests for Tencent batch spot fallback in daily picks."""

import os
import sys
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from src.services.daily_picks_fetch import (
    _parse_tencent_spot_payload_line,
    spot_has_turnover_column,
)


class TestTencentSpotParse(unittest.TestCase):
    def test_parse_valid_line(self) -> None:
        fields = ["0"] * 50
        fields[1] = "贵州茅台"
        fields[2] = "600519"
        fields[3] = "1500.0"
        fields[32] = "1.25"
        fields[37] = "88.5"
        fields[38] = "0.42"
        line = f'v_sh600519="{"~".join(fields)}";'
        row = _parse_tencent_spot_payload_line(line)
        self.assertIsNotNone(row)
        assert row is not None
        self.assertEqual(row["代码"], "600519")
        self.assertEqual(row["名称"], "贵州茅台")
        self.assertAlmostEqual(row["涨跌幅"], 1.25)
        self.assertAlmostEqual(row["成交额"], 88.5 * 1e4)
        self.assertAlmostEqual(row["换手率"], 0.42)

    def test_parse_rejects_empty_price(self) -> None:
        fields = ["0"] * 50
        fields[2] = "600519"
        fields[3] = "0"
        line = f'v_sh600519="{"~".join(fields)}";'
        self.assertIsNone(_parse_tencent_spot_payload_line(line))

    def test_spot_has_turnover_on_tencent_df(self) -> None:
        import pandas as pd

        df = pd.DataFrame(
            [{"代码": "600519", "名称": "x", "涨跌幅": 1.0, "成交额": 1e9, "换手率": 0.5}]
        )
        self.assertTrue(spot_has_turnover_column(df))


if __name__ == "__main__":
    unittest.main()
