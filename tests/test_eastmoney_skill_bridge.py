# -*- coding: utf-8 -*-
import json
import os
import sys
import unittest
from unittest.mock import MagicMock, patch

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from data_provider.eastmoney_skill_bridge import (
    _fetch_stock_snapshot_inline,
    fetch_stock_snapshot,
    search_stock_code,
    secid_for_code,
    snapshot_to_unified_quote,
)


class TestEastmoneySkillBridge(unittest.TestCase):
    def test_secid_sh(self) -> None:
        self.assertEqual(secid_for_code("600519", "sh"), "1.600519")

    @patch("data_provider.eastmoney_skill_bridge.requests.get")
    def test_inline_snapshot_parses_api(self, mock_get) -> None:
        mock_get.return_value.status_code = 200
        mock_get.return_value.json.return_value = {
            "rc": 0,
            "data": {
                "f57": "600519",
                "f58": "贵州茅台",
                "f43": 128588,
                "f170": -33,
                "f169": -100,
                "f168": 50,
            },
        }
        mock_get.return_value.raise_for_status = MagicMock()
        snap = _fetch_stock_snapshot_inline("600519", market="sh")
        self.assertTrue(snap["success"])
        q = snapshot_to_unified_quote(snap)
        assert q is not None
        self.assertAlmostEqual(q.price, 1285.88, places=2)

    @patch("data_provider.stock_analyzer_skill_runner.subprocess.run")
    def test_prefers_upstream_script(self, mock_run) -> None:
        mock_run.return_value = MagicMock(
            returncode=0,
            stdout=json.dumps(
                {
                    "success": True,
                    "code": "600519",
                    "market": "SH",
                    "data": {
                        "name": "贵州茅台",
                        "price": "100.0",
                        "change_percent": "1.00%",
                    },
                    "source": "东方财富API",
                }
            ),
            stderr="",
        )
        with patch.dict(os.environ, {"EASTMONEY_SKILL_USE_UPSTREAM_SCRIPT": "true"}):
            snap = fetch_stock_snapshot("600519", market="sh")
        self.assertTrue(snap["success"])
        self.assertEqual(snap.get("source"), "stock_analyzer_skill_script")
        mock_run.assert_called()

    @unittest.skipUnless(
        os.getenv("RUN_NETWORK_TESTS") == "1",
        "set RUN_NETWORK_TESTS=1 for live eastmoney",
    )
    def test_live_upstream_script(self) -> None:
        with patch.dict(os.environ, {"EASTMONEY_SKILL_USE_UPSTREAM_SCRIPT": "true"}):
            snap = fetch_stock_snapshot("600519", market="sh")
        self.assertTrue(snap["success"], snap.get("error"))


if __name__ == "__main__":
    unittest.main()
