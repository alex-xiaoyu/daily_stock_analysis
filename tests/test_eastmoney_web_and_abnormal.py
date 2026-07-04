# -*- coding: utf-8 -*-
import os
import sys
import unittest
from unittest.mock import MagicMock, patch

import pandas as pd

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from data_provider.eastmoney_web import quote_page_url, search_stock_on_eastmoney
from src.services.a_share_abnormal_movement import (
    _board_rule,
    compute_abnormal_movement,
    format_abnormal_movement_markdown,
)


class TestEastmoneyWeb(unittest.TestCase):
    def test_quote_page_url_a_share(self) -> None:
        self.assertIn("sh600519", quote_page_url("600519"))

    def test_search_parses_quote_links(self) -> None:
        html = '<a href="https://quote.eastmoney.com/sh600519.html">茅台</a>'
        with patch("data_provider.eastmoney_web.requests.get") as mock_get:
            mock_get.return_value.status_code = 200
            mock_get.return_value.text = html
            mock_get.return_value.raise_for_status = MagicMock()
            rows = search_stock_on_eastmoney("贵州茅台")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["code"], "600519")


class TestAbnormalMovement(unittest.TestCase):
    def test_board_rule_gem(self) -> None:
        rule = _board_rule("300750")
        self.assertIsNotNone(rule)
        assert rule is not None
        self.assertEqual(rule.threshold_pct, 30.0)

    def test_compute_with_mock_fetcher(self) -> None:
        dates = pd.date_range("2026-04-01", periods=35, freq="B")
        stock = pd.DataFrame(
            {
                "date": dates,
                "close": [10 + i * 0.1 for i in range(len(dates))],
            }
        )
        index = pd.DataFrame(
            {
                "date": dates,
                "close": [10 + i * 0.02 for i in range(len(dates))],
            }
        )

        def fake_daily(symbol, days=40):
            if symbol == "600519":
                return (stock, "mock")
            return (index, "mock")

        fetcher = MagicMock()
        fetcher.get_daily_data.side_effect = fake_daily
        block = compute_abnormal_movement("600519", fetcher)
        self.assertEqual(block.get("status"), "ok")
        self.assertIn("deviation_3d_pct", block)
        md = format_abnormal_movement_markdown(block)
        self.assertIn("3日偏离", md)


if __name__ == "__main__":
    unittest.main()
