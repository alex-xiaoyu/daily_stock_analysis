# -*- coding: utf-8 -*-

import json
from unittest.mock import MagicMock

from src.services.short_term_market_cache import (
    fetch_market_snapshot,
    get_or_fetch_market_snapshot,
    is_full_market_bundle,
    load_market_snapshot,
    market_snapshot_path,
    save_market_snapshot,
    sector_dict_to_tuple,
    slice_market_snapshot,
)


def test_save_and_load_market_snapshot(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "src.services.short_term_market_cache.market_snapshot_dir",
        lambda: tmp_path,
    )
    monkeypatch.setattr(
        "src.services.short_term_market_cache.market_snapshot_path",
        lambda bar_date: tmp_path / f"{bar_date}.json",
    )
    payload = {
        "bar_date": "2026-05-25",
        "market_stats": {"limit_up_count": 30},
        "limit_up_pool": [{"code": "600519", "consecutive_boards": 1}],
        "sector_rankings": {"top": [{"name": "元件", "change_pct": 2.0}], "bottom": []},
    }
    save_market_snapshot(payload)
    loaded = load_market_snapshot("2026-05-25")
    assert loaded is not None
    assert loaded["market_stats"]["limit_up_count"] == 30
    assert len(loaded["limit_up_pool"]) == 1


def test_get_or_fetch_uses_cache(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "src.services.short_term_market_cache.market_snapshot_path",
        lambda bar_date: tmp_path / f"{bar_date}.json",
    )
    snap = {
        "cache_version": 2,
        "bar_date": "2026-05-25",
        "fetched_at": "2026-05-26T12:00:00+08:00",
        "limit_up_pool": [{"code": "000001"}],
        "hot_stocks": [],
        "market_stats": None,
        "sector_rankings": None,
    }
    (tmp_path / "2026-05-25.json").write_text(
        json.dumps(snap, ensure_ascii=False), encoding="utf-8"
    )
    fetcher = MagicMock()
    out, source = get_or_fetch_market_snapshot(
        fetcher, "2026-05-25", force_refresh=False, cache_enabled=True
    )
    assert source == "cache"
    assert out["limit_up_pool"][0]["code"] == "000001"
    fetcher.get_limit_up_pool.assert_not_called()


def test_sector_dict_to_tuple():
    t = sector_dict_to_tuple({"top": [{"name": "A"}], "bottom": [{"name": "B"}]})
    assert t is not None
    assert t[0][0]["name"] == "A"
    assert t[1][0]["name"] == "B"


def test_fetch_market_snapshot_includes_hot_stocks():
    fetcher = MagicMock()
    fetcher.get_market_stats.return_value = {"up_count": 100}
    fetcher.get_limit_up_pool.return_value = [{"code": "000001"}]
    fetcher.get_hot_stocks.return_value = [{"code": "300750", "name": "宁德时代", "rank": 1}]
    fetcher.get_sector_rankings.return_value = ([{"name": "AI", "change_pct": 2.1}], [])

    snap = fetch_market_snapshot(
        fetcher,
        "2026-05-26",
        limit_pool_n=30,
        hot_stocks_n=20,
        sector_n=8,
        use_live_market_stats=True,
    )

    assert snap["hot_stocks"][0]["code"] == "300750"
    assert snap["hot_stocks_n"] == 20
    fetcher.get_hot_stocks.assert_called_once_with(n=20, date="20260526")


def test_slice_market_snapshot_from_full_bundle():
    snap = {
        "cache_version": 3,
        "bundle": "full",
        "limit_up_pool": [{"code": f"{i:06d}"} for i in range(50)],
        "hot_stocks": [{"code": f"h{i}"} for i in range(30)],
        "sector_rankings": {
            "top": [{"name": f"T{i}"} for i in range(20)],
            "bottom": [{"name": f"B{i}"} for i in range(20)],
        },
    }
    sliced = slice_market_snapshot(snap, limit_pool_n=10, hot_stocks_n=5, sector_n=3)
    assert len(sliced["limit_up_pool"]) == 10
    assert len(sliced["hot_stocks"]) == 5
    assert len(sliced["sector_rankings"]["top"]) == 3
    assert sliced["runtime_slice"]["from_bundle"] is True


def test_get_or_fetch_slices_full_bundle_without_network(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "src.services.short_term_market_cache.market_snapshot_path",
        lambda bar_date: tmp_path / f"{bar_date}.json",
    )
    snap = {
        "cache_version": 3,
        "bundle": "full",
        "bar_date": "2026-05-27",
        "fetched_at": "2026-05-27T12:00:00+08:00",
        "limit_up_pool": [{"code": f"{i:06d}"} for i in range(40)],
        "hot_stocks": [{"code": "300750"} for _ in range(25)],
        "market_stats": {"up_count": 1},
        "sector_rankings": {"top": [{"name": "A"}], "bottom": []},
    }
    (tmp_path / "2026-05-27.json").write_text(
        json.dumps(snap, ensure_ascii=False), encoding="utf-8"
    )
    fetcher = MagicMock()
    out, source = get_or_fetch_market_snapshot(
        fetcher,
        "2026-05-27",
        limit_pool_n=12,
        hot_stocks_n=8,
        sector_n=5,
        force_refresh=False,
        cache_enabled=True,
    )
    assert source == "cache"
    assert is_full_market_bundle(snap)
    assert len(out["limit_up_pool"]) == 12
    assert len(out["hot_stocks"]) == 8
    fetcher.get_limit_up_pool.assert_not_called()
