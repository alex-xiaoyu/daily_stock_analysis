# -*- coding: utf-8 -*-

from unittest.mock import MagicMock, patch

from src.agent.tools.review_tools import _handle_search_market_review


@patch("src.search_service.get_search_service")
def test_search_market_review_unavailable(mock_get_svc) -> None:
    svc = MagicMock()
    svc.is_available = False
    mock_get_svc.return_value = svc
    out = _handle_search_market_review("2026-05-29")
    assert out["status"] == "unavailable"


@patch("src.search_service.get_search_service")
def test_search_market_review_merges_results(mock_get_svc) -> None:
    svc = MagicMock()
    svc.is_available = True
    provider = MagicMock()
    provider.is_available = True
    resp = MagicMock()
    resp.success = True
    resp.provider = "TestProvider"
    resp.error_message = ""
    item = MagicMock()
    item.title = "A股复盘：电力主线"
    item.snippet = "情绪退潮"
    item.url = "https://example.com/1"
    item.source = "example"
    item.published_date = "2026-05-29"
    resp.results = [item]
    provider.search.return_value = resp
    svc._providers = [provider]
    mock_get_svc.return_value = svc

    out = _handle_search_market_review("2026-05-29", max_results=5)
    assert out["status"] == "ok"
    assert out["count"] >= 1
    assert "articles" in out
