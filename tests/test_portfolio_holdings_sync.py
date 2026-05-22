# -*- coding: utf-8 -*-

import os
import tempfile
import unittest
from datetime import date
from pathlib import Path

from src.config import Config
from src.services.holdings_snapshot import (
    HoldingPosition,
    build_snapshot_from_positions,
    save_holdings_snapshot,
)
from src.services.portfolio_holdings_sync import sync_holdings_snapshot_to_portfolio
from src.services.portfolio_service import PortfolioService
from src.storage import DatabaseManager


class TestPortfolioHoldingsSync(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "portfolio_sync.db"
        os.environ["DATABASE_PATH"] = str(self.db_path)
        os.environ["ENV_FILE"] = str(Path(self.temp_dir.name) / "missing.env")
        os.environ["PORTFOLIO_HOLDINGS_AUTO_SYNC"] = "false"
        Config.reset_instance()
        DatabaseManager.reset_instance()
        DatabaseManager.get_instance()

    def tearDown(self) -> None:
        DatabaseManager.reset_instance()
        Config.reset_instance()
        os.environ.pop("DATABASE_PATH", None)
        os.environ.pop("ENV_FILE", None)
        os.environ.pop("PORTFOLIO_HOLDINGS_AUTO_SYNC", None)
        self.temp_dir.cleanup()

    def test_sync_from_holdings_snapshot(self) -> None:
        snap = build_snapshot_from_positions(
            [
                HoldingPosition(
                    code="600519",
                    name="贵州茅台",
                    cost_price=100.0,
                    current_price=105.0,
                    quantity=10,
                )
            ],
            source="test",
        )
        import src.services.holdings_snapshot as hs_mod

        holdings_path = Path(self.temp_dir.name) / "holdings.json"
        old_default = hs_mod.DEFAULT_SNAPSHOT_PATH
        hs_mod.DEFAULT_SNAPSHOT_PATH = holdings_path
        try:
            save_holdings_snapshot(snap, path=holdings_path)
            result = sync_holdings_snapshot_to_portfolio(
                account_name="测试国信",
                broker="guosen",
            )
        finally:
            hs_mod.DEFAULT_SNAPSHOT_PATH = old_default

        self.assertTrue(result["ok"])
        self.assertEqual(result["position_count"], 1)
        aid = result["account_id"]
        self.assertIsNotNone(aid)

        service = PortfolioService()
        snap_resp = service.get_portfolio_snapshot(account_id=aid, as_of=date.today())
        accounts = snap_resp.get("accounts") or []
        self.assertEqual(len(accounts), 1)
        positions = accounts[0].get("positions") or []
        self.assertEqual(len(positions), 1)
        self.assertEqual(positions[0]["symbol"], "600519")

        trades = service.list_trade_events(account_id=aid, page=1, page_size=20)
        self.assertGreaterEqual(trades.get("total") or 0, 1)


if __name__ == "__main__":
    unittest.main()
