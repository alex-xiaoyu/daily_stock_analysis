# -*- coding: utf-8 -*-
"""adata 桥接层单元测试。"""

from __future__ import annotations

import pandas as pd

from unittest.mock import patch

from data_provider.adata_bridge import (
    collect_a_share_code_list,
    normalize_adata_spot_to_picks,
    parse_capital_flow_summary,
)


def test_normalize_adata_spot_to_picks():
    raw = pd.DataFrame(
        {
            "stock_code": ["300442", "600519"],
            "short_name": ["润泽科技", "贵州茅台"],
            "change_pct": [1.2, -0.5],
            "amount": [1.5e9, 2.0e9],
        }
    )
    out = normalize_adata_spot_to_picks(raw)
    assert len(out) == 2
    assert out.iloc[0]["_code"] == "300442"
    assert float(out.iloc[0]["_pct"]) == 1.2


@patch("data_provider.adata_bridge.is_adata_available", return_value=False)
def test_collect_a_share_code_list_sina_fallback(_mock_adata):
    fake = pd.DataFrame({"代码": ["000001", "600519"]})
    with patch("akshare.stock_zh_a_spot", return_value=fake, create=True):
        import akshare as ak

        with patch.object(ak, "stock_zh_a_spot", return_value=fake):
            codes, note = collect_a_share_code_list(max_codes=10)
    assert codes == ["000001", "600519"]
    assert "新浪" in note


def test_parse_capital_flow_summary():
    df = pd.DataFrame(
        {
            "trade_date": ["2026-05-20", "2026-05-21"],
            "main_force_net": [100.0, 200.0],
        }
    )
    summary = parse_capital_flow_summary(df)
    assert summary["main_net_inflow"] == 200.0
    assert summary["inflow_5d"] == 300.0
