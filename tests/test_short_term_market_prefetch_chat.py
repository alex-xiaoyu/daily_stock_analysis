# -*- coding: utf-8 -*-

from unittest.mock import MagicMock

from src.services.short_term_chat_context import ensure_short_term_market_cache


def test_ensure_short_term_market_cache_calls_fetch_when_missing(monkeypatch) -> None:
    mock_snap = {"bar_date": "2026-06-01", "bundle": "full"}
    monkeypatch.setattr(
        "src.services.short_term_market_cache.get_or_fetch_market_snapshot",
        lambda *_a, **_k: (mock_snap, "network"),
    )
    snap, source = ensure_short_term_market_cache("2026-06-01", force_refresh=True)
    assert snap["bar_date"] == "2026-06-01"
    assert source == "network"


def test_ensure_short_term_market_cache_reuses_full_bundle(monkeypatch) -> None:
    cached = {
        "bar_date": "2026-06-01",
        "bundle": "full",
        "cache_version": 3,
        "limit_up_pool": [],
        "hot_stocks": [],
    }
    mock_get = MagicMock(return_value=(cached, "cache"))
    monkeypatch.setattr(
        "src.services.short_term_market_cache.get_or_fetch_market_snapshot",
        mock_get,
    )
    snap, source = ensure_short_term_market_cache("2026-06-01", force_refresh=False)
    assert snap is cached
    assert source == "cache"
    mock_get.assert_called_once()
