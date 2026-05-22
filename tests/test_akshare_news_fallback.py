# -*- coding: utf-8 -*-

from datetime import date
from unittest.mock import MagicMock, patch

import pandas as pd

from src.search_service import SearchResponse, SearchResult
from src.services.akshare_news_fallback import (
    AKSHARE_NEWS_PROVIDER,
    build_akshare_intel_context,
    build_akshare_search_response,
    is_ashare_stock_code,
    persist_akshare_news_intel,
)


def test_is_ashare_stock_code() -> None:
    assert is_ashare_stock_code("600519")
    assert is_ashare_stock_code("sh600519")
    assert not is_ashare_stock_code("AAPL")
    assert not is_ashare_stock_code("hk00700")


def test_build_akshare_intel_context_formats_rows() -> None:
    sample = pd.DataFrame(
        [
            {
                "新闻标题": "测试标题",
                "新闻内容": "测试内容" * 5,
                "发布时间": "2026-05-20 12:00:00",
                "文章来源": "测试源",
                "新闻链接": "http://finance.eastmoney.com/a/1.html",
            }
        ]
    )
    with patch(
        "src.services.akshare_news_fallback.fetch_akshare_stock_news",
        return_value=sample,
    ):
        text = build_akshare_intel_context("600519", "贵州茅台")

    assert text is not None
    assert "测试标题" in text
    assert "akshare_em" in text


def test_build_akshare_intel_context_returns_none_when_fetch_empty() -> None:
    with patch(
        "src.services.akshare_news_fallback.fetch_akshare_stock_news",
        return_value=None,
    ):
        assert build_akshare_intel_context("600519", "贵州茅台") is None


def test_build_akshare_search_response_filters_stale_news() -> None:
    sample = pd.DataFrame(
        [
            {
                "新闻标题": "旧闻",
                "新闻内容": "旧内容",
                "发布时间": "2026-04-25 10:15:22",
                "文章来源": "测试源",
                "新闻链接": "http://finance.eastmoney.com/a/old.html",
            },
            {
                "新闻标题": "新闻",
                "新闻内容": "新内容",
                "发布时间": "2026-05-20 09:00:00",
                "文章来源": "测试源",
                "新闻链接": "http://finance.eastmoney.com/a/new.html",
            },
        ]
    )
    with patch(
        "src.services.akshare_news_fallback.fetch_akshare_stock_news",
        return_value=sample,
    ):
        response = build_akshare_search_response(
            "600519",
            "贵州茅台",
            anchor_date=date(2026, 5, 20),
        )

    assert response is not None
    assert response.provider == AKSHARE_NEWS_PROVIDER
    assert len(response.results) == 1
    assert response.results[0].title == "新闻"
    assert response.results[0].url.endswith("new.html")


def test_persist_akshare_news_intel_calls_save() -> None:
    response = SearchResponse(
        query="贵州茅台(600519) 东财个股新闻",
        results=[
            SearchResult(
                title="新闻",
                snippet="摘要",
                url="http://finance.eastmoney.com/a/new.html",
                source="测试源",
                published_date="2026-05-20",
            )
        ],
        provider=AKSHARE_NEWS_PROVIDER,
        success=True,
    )
    db = MagicMock(save_news_intel=MagicMock(return_value=1))

    saved = persist_akshare_news_intel(
        db,
        code="600519",
        name="贵州茅台",
        stock_name="贵州茅台",
        response=response,
    )

    assert saved == 1
    db.save_news_intel.assert_called_once()
    kwargs = db.save_news_intel.call_args.kwargs
    assert kwargs["dimension"] == "latest_news"
    assert kwargs["response"].provider == AKSHARE_NEWS_PROVIDER
