# -*- coding: utf-8 -*-

from unittest.mock import MagicMock, patch

import pandas as pd

from src.services.market_capital_flow_fetch import (
    fetch_market_main_force_for_date,
    fetch_northbound_for_date,
)


def test_fetch_northbound_picks_date_row() -> None:
    df = pd.DataFrame(
        {
            "日期": ["2026-05-28", "2026-05-29"],
            "当日成交净买额": [1e9, -2e9],
            "当日资金流入": [0, 0],
        }
    )
    with patch("akshare.stock_hsgt_hist_em", return_value=df):
        out = fetch_northbound_for_date("2026-05-29")
    assert out["status"] == "ok"
    assert out["net_buy_amount_yi"] == -20.0


def test_fetch_market_main_force() -> None:
    df = pd.DataFrame(
        {
            "日期": [pd.Timestamp("2026-05-29").date()],
            "主力净流入-净额": [-3e9],
            "主力净流入-净占比": [-1.2],
            "小单净流入-净额": [1e9],
            "小单净流入-净占比": [0.5],
            "上证-涨跌幅": [-0.7],
            "深证-涨跌幅": [-1.8],
        }
    )
    with patch("akshare.stock_market_fund_flow", return_value=df):
        out = fetch_market_main_force_for_date("2026-05-29")
    assert out["status"] == "ok"
    assert out["main_force_net_yi"] == -30.0
