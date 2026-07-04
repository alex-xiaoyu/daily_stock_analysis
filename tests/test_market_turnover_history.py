# -*- coding: utf-8 -*-

from unittest.mock import patch

from src.services.market_turnover_history import (
    assess_market_stats_trust,
    is_live_market_stats_applicable,
    patch_market_stats_amount,
)


def test_is_live_market_stats_applicable_same_day() -> None:
    assert is_live_market_stats_applicable("2026-05-29", "2026-05-29T16:21:19+08:00")
    assert not is_live_market_stats_applicable("2026-05-28", "2026-05-29T15:05:21+08:00")


def test_assess_untrusted_when_fetched_wrong_day() -> None:
    trust = assess_market_stats_trust(
        "2026-05-28",
        {"total_amount": 33408.0},
        "2026-05-29T15:05:21+08:00",
        exchange_amount_yi=29701.0,
    )
    assert trust["trusted"] is False
    assert any("fetched_at" in r for r in trust["reasons"])


@patch("src.services.market_turnover_history.fetch_official_two_market_amount_yi")
def test_patch_market_stats_uses_exchange_when_untrusted(mock_fetch) -> None:
    mock_fetch.return_value = {
        "bar_date": "2026-05-28",
        "total_amount_yi": 29701.06,
        "source": "exchange_sse_szse_stock",
    }
    stats = patch_market_stats_amount(
        "2026-05-28",
        {"total_amount": 33408.58, "up_count": 100},
        "2026-05-29T15:05:21+08:00",
    )
    assert round(stats["total_amount"]) == 29701
    assert stats["total_amount_source"] == "exchange_sse_szse_stock"
    assert stats["amount_trust"]["trusted"] is False


@patch("src.services.market_turnover_history.fetch_official_two_market_amount_yi")
def test_patch_keeps_trusted_spot_same_day(mock_fetch) -> None:
    mock_fetch.return_value = {
        "bar_date": "2026-05-29",
        "total_amount_yi": 33208.78,
        "source": "exchange_sse_szse_stock",
    }
    stats = patch_market_stats_amount(
        "2026-05-29",
        {"total_amount": 33404.5, "up_count": 1542},
        "2026-05-29T16:21:19+08:00",
    )
    assert round(stats["total_amount"]) == 33404
    assert stats["amount_trust"]["trusted"] is True
