# -*- coding: utf-8 -*-
import os
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from data_provider.eastmoney_skill_pages import (
    f10_page_url,
    fetch_stock_html_pages,
    quote_page_url,
    skill_html_page_kinds,
    skill_html_pages_enabled,
    zjlx_page_url,
)
from data_provider.stock_analyzer_skill_data import skill_fund_flow_enabled


class TestEastmoneySkillPages(unittest.TestCase):
    def test_quote_url(self) -> None:
        self.assertIn("sh600519", quote_page_url("600519", "sh"))

    def test_zjlx_url(self) -> None:
        self.assertEqual(
            zjlx_page_url("600519"),
            "https://data.eastmoney.com/zjlx/600519.html",
        )

    def test_f10_url(self) -> None:
        u = f10_page_url("600519", "sh")
        self.assertIn("SH600519", u)

    def test_html_page_kinds_default_all(self) -> None:
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("EASTMONEY_SKILL_HTML_PAGES", None)
            kinds = skill_html_page_kinds()
        self.assertIn("quote", kinds)
        self.assertIn("guba", kinds)
        self.assertGreaterEqual(len(kinds), 8)

    @patch("data_provider.eastmoney_skill_pages.fetch_page_via_skill")
    def test_fetch_stock_html_pages_bundle(self, mock_page) -> None:
        mock_page.return_value = {
            "success": True,
            "title": "贵州茅台",
            "markdown": "最新价 100.00\n涨跌幅 -1.00%",
        }
        with patch.dict(
            os.environ,
            {
                "EASTMONEY_SKILL_ENABLED": "true",
                "EASTMONEY_SKILL_USE_HTML": "true",
                "EASTMONEY_SKILL_HTML_PAGES": "quote",
            },
        ):
            bundle = fetch_stock_html_pages("600519", kinds=["quote"], use_cache=False)
        self.assertTrue(bundle.get("success"))
        self.assertIn("quote", bundle.get("pages", {}))
        self.assertIn("100.00", bundle["pages"]["quote"].get("text", ""))

    def test_skill_fund_flow_follows_html_flag(self) -> None:
        with patch.dict(
            os.environ,
            {
                "EASTMONEY_SKILL_BROWSER": "false",
                "EASTMONEY_SKILL_USE_HTML": "true",
                "EASTMONEY_SKILL_ENABLED": "true",
            },
            clear=False,
        ):
            self.assertTrue(skill_html_pages_enabled())
            self.assertTrue(skill_fund_flow_enabled())
        with patch.dict(
            os.environ,
            {"EASTMONEY_SKILL_USE_HTML": "false", "EASTMONEY_SKILL_BROWSER": "false"},
            clear=False,
        ):
            self.assertFalse(skill_fund_flow_enabled())


if __name__ == "__main__":
    unittest.main()
