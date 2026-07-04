# -*- coding: utf-8 -*-

from unittest.mock import MagicMock, patch

from src.search_service import SearchResponse, SearchResult
from src.services.stock_news_fallback import build_stock_news_fallback_response


@patch("src.services.stock_news_fallback.build_akshare_search_response")
@patch("src.services.ths_realtime_news_store.build_search_response_for_stock")
def test_prefers_ths_over_akshare(mock_ths, mock_ak) -> None:
    mock_ths.return_value = SearchResponse(
        query="q",
        results=[SearchResult(title="THS", snippet="", url="", source="ths")],
        provider="ths_realtime",
        success=True,
    )
    resp = build_stock_news_fallback_response("600519", "贵州茅台")
    assert resp is not None
    assert resp.provider == "ths_realtime"
    mock_ak.assert_not_called()


@patch("src.services.stock_news_fallback.build_akshare_search_response")
@patch("src.services.ths_realtime_news_store.build_search_response_for_stock")
def test_falls_back_to_akshare(mock_ths, mock_ak) -> None:
    mock_ths.return_value = None
    mock_ak.return_value = SearchResponse(
        query="q",
        results=[SearchResult(title="EM", snippet="", url="", source="em")],
        provider="akshare_em",
        success=True,
    )
    resp = build_stock_news_fallback_response("600519", "贵州茅台")
    assert resp is not None
    assert resp.provider == "akshare_em"
    mock_ak.assert_called_once()
