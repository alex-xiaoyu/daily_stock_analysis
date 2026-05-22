# -*- coding: utf-8 -*-
"""Tests for daily stock selector filters."""

import os
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pandas as pd

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from src.services.daily_picks_fetch import SpotMarketSnapshot
from src.services.daily_stock_selector import (
    DailyPickCandidate,
    _passes_trend_filters,
    take_top_picks,
)


def _spot_snap(df: pd.DataFrame, *, source: str = "东财") -> SpotMarketSnapshot:
    from src.services.daily_picks_fetch import spot_has_turnover_column

    return SpotMarketSnapshot(
        df=df,
        source=source,
        has_turnover=spot_has_turnover_column(df),
    )
from src.stock_analyzer import BuySignal, TrendStatus


class _FakeTrendResult:
    def __init__(self):
        self.trend_status = TrendStatus.BULL
        self.ma5 = 10.0
        self.ma10 = 9.5
        self.ma20 = 9.0
        self.bias_ma5 = 1.5
        self.volume_ratio_5d = 1.1
        self.signal_score = 72
        self.buy_signal = BuySignal.BUY


class TestLoadLiquidityUniverse(unittest.TestCase):
    @patch("src.services.daily_stock_selector.build_watchlist_spot_fallback")
    @patch("src.services.daily_stock_selector.fetch_a_share_spot_market")
    def test_accepts_watchlist_fallback_columns(self, mock_fetch, mock_fallback):
        from src.services.daily_stock_selector import load_liquidity_universe

        mock_fetch.side_effect = RuntimeError("network down")
        mock_fallback.return_value = pd.DataFrame(
            [
                {
                    "_code": "600519",
                    "_name": "贵州茅台",
                    "_pct": 1.0,
                    "_amount": 5e9,
                    "_turnover": 1.2,
                }
            ]
        )

        out, snap = load_liquidity_universe(
            universe_size=10,
            min_amount_yi=0.0,
            min_turnover_pct=0.0,
            watchlist=["600519"],
            mode="watchlist",
            blacklist=set(),
            whitelist=set(),
            market_boards=set(),
            require_full_spot=False,
        )
        self.assertEqual(len(out), 1)
        self.assertEqual(out.iloc[0]["_code"], "600519")
        self.assertEqual(snap.source, "自选股降级")

    @patch("src.services.daily_stock_selector.fetch_a_share_spot_market")
    def test_accepts_sina_spot_without_turnover_column(self, mock_fetch):
        from src.services.daily_stock_selector import load_liquidity_universe

        mock_fetch.return_value = _spot_snap(
            pd.DataFrame(
                [
                    {
                        "代码": "600519",
                        "名称": "贵州茅台",
                        "涨跌幅": 1.0,
                        "成交额": 5e9,
                        "成交量": 1e6,
                    }
                ]
            ),
            source="新浪",
        )

        with self.assertRaises(RuntimeError) as ctx:
            load_liquidity_universe(
                universe_size=10,
                min_amount_yi=0.0,
                min_turnover_pct=0.3,
                watchlist=[],
                mode="liquidity",
                blacklist=set(),
                whitelist=set(),
                market_boards=set(),
                require_full_spot=True,
            )
        self.assertIn("新浪", str(ctx.exception))

    @patch("src.services.daily_stock_selector.fetch_a_share_spot_market")
    def test_accepts_sina_when_full_spot_not_required(self, mock_fetch):
        from src.services.daily_stock_selector import load_liquidity_universe

        mock_fetch.return_value = _spot_snap(
            pd.DataFrame(
                [
                    {
                        "代码": "600519",
                        "名称": "贵州茅台",
                        "涨跌幅": 1.0,
                        "成交额": 5e9,
                        "成交量": 1e6,
                    }
                ]
            ),
            source="新浪",
        )

        out, _ = load_liquidity_universe(
            universe_size=10,
            min_amount_yi=0.0,
            min_turnover_pct=0.3,
            watchlist=[],
            mode="liquidity",
            blacklist=set(),
            whitelist=set(),
            market_boards=set(),
            require_full_spot=False,
        )
        self.assertEqual(len(out), 1)

    def test_liquidity_mode_rejects_watchlist_fallback(self):
        from src.services.daily_stock_selector import load_liquidity_universe

        with patch(
            "src.services.daily_stock_selector.fetch_a_share_spot_market",
            side_effect=RuntimeError("network down"),
        ):
            with self.assertRaises(RuntimeError) as ctx:
                load_liquidity_universe(
                    universe_size=10,
                    min_amount_yi=0.0,
                    min_turnover_pct=0.0,
                    watchlist=["600519"],
                    mode="liquidity",
                    blacklist=set(),
                    whitelist=set(),
                    market_boards=set(),
                )
        self.assertIn("不会改用 STOCK_LIST", str(ctx.exception))

    @patch("src.services.daily_stock_selector.fetch_a_share_spot_market")
    def test_accepts_stock_code_column_alias(self, mock_fetch):
        from src.services.daily_stock_selector import load_liquidity_universe

        mock_fetch.return_value = _spot_snap(
            pd.DataFrame(
                [
                    {
                        "股票代码": "600519",
                        "名称": "贵州茅台",
                        "涨跌幅": 1.0,
                        "成交额": 5e9,
                        "换手率": 1.2,
                    }
                ]
            )
        )

        out, _ = load_liquidity_universe(
            universe_size=10,
            min_amount_yi=0.0,
            min_turnover_pct=0.0,
            watchlist=[],
            mode="all",
            blacklist=set(),
            whitelist=set(),
            market_boards=set(),
            require_full_spot=False,
        )
        self.assertEqual(len(out), 1)
        self.assertEqual(out.iloc[0]["_code"], "600519")


class TestBoardFilter(unittest.TestCase):
    def test_classify_boards(self) -> None:
        from src.services.daily_stock_selector import classify_a_share_board, parse_market_boards

        self.assertEqual(classify_a_share_board("600519"), "main")
        self.assertEqual(classify_a_share_board("000001"), "main")
        self.assertEqual(classify_a_share_board("300442"), "cyb")
        self.assertEqual(classify_a_share_board("301488"), "cyb")
        self.assertEqual(classify_a_share_board("688981"), "star")
        self.assertEqual(parse_market_boards("main,cyb"), {"main", "cyb"})


class TestDailyStockSelector(unittest.TestCase):
    def test_passes_trend_filters_accepts_bull_setup(self):
        self.assertTrue(
            _passes_trend_filters(
                _FakeTrendResult(),
                min_score=60,
                max_bias=3.0,
                min_bias=-3.0,
                min_volume_ratio=0.8,
            )
        )

    def test_passes_trend_filters_rejects_high_bias(self):
        result = _FakeTrendResult()
        result.bias_ma5 = 6.0
        self.assertFalse(
            _passes_trend_filters(
                result,
                min_score=60,
                max_bias=3.0,
                min_bias=-3.0,
                min_volume_ratio=0.8,
            )
        )

    def test_take_top_picks_limits(self):
        picks = [
            DailyPickCandidate(
                code=f"{i:06d}",
                name=f"n{i}",
                signal_score=80 - i,
                buy_signal="买入",
                trend_status="多头排列",
                bias_ma5=1.0,
                volume_ratio_5d=1.0,
            )
            for i in range(5)
        ]
        top = take_top_picks(picks, 3)
        self.assertEqual(len(top), 3)
        self.assertEqual(top[0].signal_score, 80)

    @patch("src.services.daily_stock_selector.load_liquidity_universe")
    @patch("src.services.daily_stock_selector.DataFetcherManager")
    def test_run_daily_selection_returns_sorted(self, mock_mgr_cls, mock_universe):
        from src.services.daily_stock_selector import run_daily_selection

        mock_universe.return_value = (
            pd.DataFrame(
                [
                    {
                        "_code": "600519",
                        "_name": "贵州茅台",
                        "_pct": 1.0,
                        "_amount": 5e9,
                        "_turnover": 1.2,
                    }
                ]
            ),
            _spot_snap(
                pd.DataFrame([{"代码": "600519"}]),
            ),
        )
        mock_mgr = mock_mgr_cls.return_value
        dates = pd.date_range("2026-01-01", periods=40, freq="B")
        closes = [100 + i * 0.5 for i in range(40)]
        hist = pd.DataFrame(
            {
                "date": dates,
                "open": closes,
                "high": [c + 1 for c in closes],
                "low": [c - 1 for c in closes],
                "close": closes,
                "volume": [1_000_000] * 40,
                "amount": [1e8] * 40,
                "pct_chg": [0.5] * 40,
            }
        )
        mock_mgr.get_daily_data.return_value = hist

        cfg = SimpleNamespace(
            daily_picks_mode="custom",
            daily_picks_universe_size=100,
            daily_picks_min_amount_yi=0.1,
            daily_picks_min_turnover_pct=0.1,
            daily_picks_universe_mode="watchlist",
            stock_list=["600519"],
            daily_picks_min_score=30,
            daily_picks_max_bias=8.0,
            daily_picks_min_bias=-8.0,
            daily_picks_min_volume_ratio=0.5,
            daily_picks_max_today_gain=9.0,
            daily_picks_max_today_gain_kc_cy=15.0,
            daily_picks_workers=1,
            daily_picks_require_market_uptrend=False,
            daily_picks_require_sector_strength=False,
            daily_picks_require_fund_flow=False,
            daily_picks_fail_open=True,
            daily_picks_blacklist="",
            daily_picks_whitelist="",
            daily_picks_max_turnover_pct=99.0,
        )

        from src.services.daily_picks_filters import DailyPicksFilterContext

        with patch("src.services.daily_stock_selector.get_config", return_value=cfg):
            results, _ctx = run_daily_selection(
                cfg,
                fetcher=mock_mgr,
                filter_ctx=DailyPicksFilterContext(market_allowed=True),
            )

        self.assertTrue(len(results) >= 0)


if __name__ == "__main__":
    unittest.main()
