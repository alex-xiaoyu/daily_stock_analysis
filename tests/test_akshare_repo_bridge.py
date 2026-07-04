# -*- coding: utf-8 -*-

from unittest.mock import MagicMock, patch

import pandas as pd
import pytest

from data_provider import akshare_repo_bridge as bridge


def test_a_share_market():
    assert bridge.a_share_market("600519") == "sh"
    assert bridge.a_share_market("000001") == "sz"
    assert bridge.a_share_market("920001") == "bj"


def test_fetch_fund_flow_snapshot_fields(monkeypatch):
    monkeypatch.setenv("AKSHARE_BRIDGE_ENABLED", "true")

    df = pd.DataFrame(
        [
            {
                "日期": "2026-05-27",
                "主力净流入-净占比": 3.5,
                "主力净流入-净额": 1200000.0,
            }
        ]
    )
    fake_ak = MagicMock()
    fake_ak.stock_individual_fund_flow.return_value = df

    with patch.object(bridge, "get_akshare_module", return_value=fake_ak):
        out = bridge.fetch_fund_flow_snapshot_fields("600519")

    assert out["main_net_ratio_pct"] == pytest.approx(3.5)
    assert out["source"] == "akshare_bridge_fund_flow"
    fake_ak.stock_individual_fund_flow.assert_called_once_with(
        stock="600519", market="sh"
    )


def test_fetch_chip_dict_skips_without_miniracer(monkeypatch):
    monkeypatch.setenv("AKSHARE_BRIDGE_ENABLED", "true")
    with patch(
        "data_provider.miniracer_probe.is_miniracer_usable",
        return_value=False,
    ):
        out = bridge.fetch_chip_dict("600519")
    assert out.get("error")


def test_enrich_fund_flow_via_akshare(monkeypatch):
    from src.services.short_term_stock_data_cache import enrich_fund_flow_via_akshare

    with patch.object(
        bridge,
        "fetch_fund_flow_snapshot_fields",
        return_value={"main_net_ratio_pct": 2.0, "source": "akshare_bridge_fund_flow"},
    ):
        merged = enrich_fund_flow_via_akshare({"error": "zjlx failed"}, "600519")
    assert merged["main_net_ratio_pct"] == 2.0
    assert "error" not in merged
