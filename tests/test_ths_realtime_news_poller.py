# -*- coding: utf-8 -*-

from unittest.mock import MagicMock, patch

from src.services.ths_realtime_news_poller import (
    is_ths_realtime_news_poller_running,
    start_ths_realtime_news_poller,
    stop_ths_realtime_news_poller,
)


def test_poller_skipped_when_disabled() -> None:
    cfg = MagicMock()
    cfg.ths_realtime_news_enabled = False
    cfg.ths_realtime_news_background_poll = True
    assert start_ths_realtime_news_poller(cfg) is False


@patch("src.services.ths_realtime_news_poller.run_fetch_and_store")
def test_poller_starts_daemon(mock_fetch) -> None:
    mock_fetch.return_value = {"fetch_meta": {"fetched_count": 1, "total_count": 1}}
    cfg = MagicMock()
    cfg.ths_realtime_news_enabled = True
    cfg.ths_realtime_news_background_poll = True
    cfg.ths_realtime_news_poll_interval_seconds = 60
    cfg.ths_realtime_news_poll_pages = 1
    cfg.ths_realtime_news_max_items = 100

    try:
        assert start_ths_realtime_news_poller(cfg) is True
        assert is_ths_realtime_news_poller_running() is True
        assert mock_fetch.called
    finally:
        stop_ths_realtime_news_poller()
