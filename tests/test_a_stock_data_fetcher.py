# -*- coding: utf-8 -*-

from unittest.mock import MagicMock, patch

import pytest

from data_provider.data_fetcher import AStockDataClient, is_a_stock_data_enabled


def test_is_a_stock_data_enabled_default() -> None:
    assert is_a_stock_data_enabled() is True


def test_match_news_to_sectors() -> None:
    client = AStockDataClient(cache_enabled=False)
    sectors = [{"name": "电力", "change_pct": 3.1}]
    news = [
        {"title": "电力板块政策利好出台", "content": "", "time": "2026-05-29", "source": "财联社"},
        {"title": "无关新闻", "content": "", "time": "2026-05-29", "source": "东财"},
    ]
    blocks = client._match_news_to_sectors(sectors, news, max_per_sector=3)
    assert blocks[0]["driver_count"] == 1
    assert "电力" in blocks[0]["drivers"][0]["title"]


def test_get_market_facts_uses_local_cache() -> None:
    client = AStockDataClient(cache_enabled=False)
    local = {
        "bar_date": "2026-05-29",
        "market_stats": {"up_count": 100, "down_count": 200, "total_amount": 30000},
        "limit_up_pool": [],
    }
    with patch.object(client, "tencent_quote", return_value={}):
        with patch.object(client, "_fallback_indices", return_value=[{"code": "000001", "status": "ok"}]):
            mf = client.get_market_facts("2026-05-29", local_cache=local)
    assert mf["market_stats"]["up_count"] == 100
    assert mf["bar_date"] == "2026-05-29"


def test_cached_call_writes_json(tmp_path, monkeypatch) -> None:
    import data_provider.data_fetcher as mod

    root = tmp_path
    monkeypatch.setattr(mod, "_repo_root", lambda: root)
    client = AStockDataClient(cache_enabled=True)
    n = {"status": "ok", "value": 1}
    client._write_cache("2026-05-29", "test_key", n)
    hit = client._read_cache("2026-05-29", "test_key")
    assert hit == n


@pytest.mark.network
def test_live_market_facts_20260529() -> None:
    """生成 2026-05-29 market_facts 片段（需网络）。"""
    from src.services.short_term_market_facts import build_market_facts_for_chat

    facts = build_market_facts_for_chat("2026-05-29", cache_only=False)
    assert facts is not None
    assert facts.get("bar_date") == "2026-05-29"
    assert facts.get("sector_news_drivers") is not None
    assert facts.get("capital_flows") is not None
    snd = facts.get("sector_news_drivers") or {}
    cf = facts.get("capital_flows") or {}
    assert snd.get("status") in ("ok", "empty", "fetch_failed")
    assert "northbound" in cf or cf.get("status") in ("skipped", "fetch_failed")
