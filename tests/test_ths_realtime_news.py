# -*- coding: utf-8 -*-

from unittest.mock import MagicMock, patch

from data_provider.ths_realtime_news import (
    fetch_ths_push_page,
    normalize_ths_news_item,
)


def test_normalize_ths_news_item() -> None:
    raw = {
        "id": "123",
        "seq": "456",
        "title": "测试快讯",
        "digest": "摘要",
        "url": "https://example.com/a",
        "rtime": 1716883200,
        "tag": "A股",
        "stock": [{"stockCode": "600519", "name": "贵州茅台", "stockMarket": "17"}],
    }
    item = normalize_ths_news_item(raw)
    assert item["title"] == "测试快讯"
    assert item["seq"] == "456"
    assert item["published_at"]
    assert item["stocks"][0]["code"] == "600519"
    assert item["source"] == "ths_realtime"


@patch("data_provider.ths_realtime_news.requests.get")
def test_fetch_ths_push_page_ok(mock_get: MagicMock) -> None:
    mock_get.return_value = MagicMock(
        status_code=200,
        json=lambda: {
            "code": "200",
            "data": {
                "list": [
                    {
                        "id": "1",
                        "seq": "s1",
                        "title": "A",
                        "digest": "d",
                        "url": "u",
                        "rtime": 1716883200,
                    }
                ]
            },
        },
    )
    rows = fetch_ths_push_page(page=1)
    assert len(rows) == 1
    assert rows[0]["title"] == "A"
