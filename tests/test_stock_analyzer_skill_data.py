# -*- coding: utf-8 -*-
import json
import os
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from data_provider.stock_analyzer_skill_data import (
    SkillStockData,
    _normalize_quote_payload,
    fetch_skill_complete_data,
    skill_complete_data_enabled,
)


class TestStockAnalyzerSkillData(unittest.TestCase):
    def test_normalize_quote_extra_fields(self) -> None:
        snap = _normalize_quote_payload(
            {
                "success": True,
                "data": {
                    "code": "600519",
                    "name": "贵州茅台",
                    "price": 100.0,
                    "market_cap": "2.10万亿",
                    "float_cap": "2.10万亿",
                    "limit_up": 110.0,
                    "limit_down": 90.0,
                },
                "urls": {"quote": "https://example.com"},
            }
        )
        self.assertTrue(snap.ok)
        self.assertEqual(snap.quote.get("market_cap"), "2.10万亿")
        self.assertEqual(snap.urls.get("quote"), "https://example.com")

    def test_capital_flow_dict_full(self) -> None:
        snap = SkillStockData(
            code="600519",
            ok=True,
            fund_flow={
                "main_net_ratio_pct": -6.89,
                "main_flow_text": "-1.2亿",
                "main_flow_5d_text": "-3亿",
                "super_large_flow_text": "-0.5亿",
            },
        )
        cf = snap.capital_flow_dict()
        self.assertEqual(cf["main_net_ratio_pct"], -6.89)
        self.assertIn("super_large_flow_text", cf)

    @patch("data_provider.eastmoney_skill_bridge.fetch_stock_snapshot")
    @patch("data_provider.eastmoney_skill_bridge.fetch_fund_flow_via_browser")
    def test_fetch_skill_complete_merges_flow(
        self, mock_ff, mock_snap
    ) -> None:
        mock_snap.return_value = {
            "success": True,
            "data": {"code": "600519", "name": "茅台", "price": 100.0},
            "urls": {"quote": "https://q"},
        }
        mock_ff.return_value = {
            "success": True,
            "data": {
                "main_net_ratio_pct": 5.0,
                "main_flow_text": "1亿",
                "super_large_flow_text": "0.5亿",
            },
        }
        with patch.dict(
            os.environ,
            {"EASTMONEY_SKILL_ENABLED": "true", "EASTMONEY_SKILL_USE_HTML": "true"},
        ):
            snap = fetch_skill_complete_data("600519")
        self.assertTrue(snap.ok)
        self.assertEqual(snap.fund_flow.get("main_net_ratio_pct"), 5.0)
        self.assertEqual(snap.fund_flow.get("super_large_flow_text"), "0.5亿")

    def test_skill_complete_default_on(self) -> None:
        with patch.dict(os.environ, {"EASTMONEY_SKILL_COMPLETE_DATA": "true"}):
            self.assertTrue(skill_complete_data_enabled())


if __name__ == "__main__":
    unittest.main()
