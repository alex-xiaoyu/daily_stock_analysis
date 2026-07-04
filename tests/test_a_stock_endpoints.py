# -*- coding: utf-8 -*-

from unittest.mock import MagicMock, patch

import pytest

from data_provider import a_stock_endpoints as ep
from data_provider.data_fetcher import AStockDataClient, ENDPOINT_CATALOG


def test_endpoint_catalog_has_28_plus() -> None:
    assert len(ENDPOINT_CATALOG) >= 28


def test_probe_endpoint_unknown() -> None:
    row = ep.probe_endpoint("not_a_real_endpoint")
    assert row["status"] == "error"


def test_tencent_quote_parses_mock() -> None:
    session = MagicMock()
    vals = [""] * 53
    vals[1] = "贵州茅台"
    vals[3] = "1688.0"
    vals[4] = "1670.0"
    vals[32] = "1.08"
    vals[37] = "500000"
    vals[38] = "2.1"
    vals[39] = "25.0"
    session.get.return_value.text = f'v_sh600519="{ "~".join(vals)}";'
    session.get.return_value.encoding = "gbk"
    out = ep.tencent_quote(["600519"], session=session)
    assert "600519" in out
    assert out["600519"]["name"] == "贵州茅台"


def test_iwencai_skipped_without_key(monkeypatch) -> None:
    monkeypatch.delenv("IWENCAI_API_KEY", raising=False)
    out = ep.iwencai_search("电力")
    assert out["status"] == "skipped"


def test_mootdx_skipped_without_package(monkeypatch) -> None:
    monkeypatch.setattr(ep, "_mootdx_client", lambda: None)
    out = ep.mootdx_bars("600519")
    assert out["status"] == "skipped"


def test_index_prefix_sh000001() -> None:
    from data_provider.a_stock_endpoints import get_prefix, tencent_quote

    assert get_prefix("000001") == "sh"
    session = MagicMock()
    vals = [""] * 53
    vals[1] = "上证指数"
    vals[3] = "4068.57"
    vals[32] = "-0.73"
    session.get.return_value.text = f'v_sh000001="{ "~".join(vals)}";'
    session.get.return_value.encoding = "gbk"
    out = tencent_quote(["000001"], session=session)
    assert out["000001"]["name"] == "上证指数"


def test_client_list_endpoints() -> None:
    client = AStockDataClient(cache_enabled=False)
    assert len(client.list_endpoints()) >= 28


def test_probe_all_endpoints_mocked() -> None:
    client = AStockDataClient(cache_enabled=False)

    def fake_probe(**kwargs):
        return {
            "trade_date": "2026-05-29",
            "sample_code": "600519",
            "total": 2,
            "ok": 2,
            "error": 0,
            "skipped": 0,
            "endpoints": {},
        }

    with patch.object(ep, "probe_all_endpoints", side_effect=fake_probe):
        report = client.fetch_all_endpoints(sample_code="600519", bar_date="2026-05-29", force_refresh=True)
    assert report["ok"] == 2


@pytest.mark.network
def test_live_probe_all_endpoints_smoke() -> None:
    """全端点在线冒烟（耗时长，标记 network）。"""
    client = AStockDataClient(cache_enabled=False)
    report = client.fetch_all_endpoints(sample_code="600519", bar_date="2026-05-29", force_refresh=True)
    assert report["total"] >= 28
    assert report["ok"] + report["error"] + report["skipped"] + report.get("empty", 0) == report["total"]
