# -*- coding: utf-8 -*-

import json
from pathlib import Path

from src.services.ths_realtime_news_store import (
    build_sector_news_drivers,
    classify_driver_type,
    expand_keywords_for_sector,
    filter_items_by_keywords,
    search_news_by_keyword,
)


def test_classify_driver_type_policy() -> None:
    assert classify_driver_type("国务院印发新能源规划", "") == "政策"


def test_expand_keywords_for_sector() -> None:
    kws = expand_keywords_for_sector("电力、热力生产和供应业")
    assert "电力" in kws


def test_filter_items_by_keywords(tmp_path: Path) -> None:
    store = {
        "version": 1,
        "updated_at": "2026-05-29 12:00:00",
        "items": [
            {
                "title": "电力板块政策利好频出",
                "digest": "新能源补贴",
                "published_at": "2026-05-29 10:00:00",
                "url": "http://example.com/1",
            },
            {
                "title": "无关新闻",
                "digest": "",
                "published_at": "2026-05-29 09:00:00",
                "url": "",
            },
        ],
    }
    p = tmp_path / "ths_realtime_news.json"
    p.write_text(json.dumps(store, ensure_ascii=False), encoding="utf-8")

    rows = filter_items_by_keywords(
        ["电力、热力生产和供应业"],
        days=3,
        path=p,
    )
    assert rows[0]["driver_count"] == 1
    assert rows[0]["drivers"][0]["driver_type"] == "政策"


def test_search_news_by_keyword(tmp_path: Path) -> None:
    store = {
        "items": [
            {
                "title": "房地产政策调整",
                "digest": "",
                "published_at": "2026-05-28 15:00:00",
            }
        ]
    }
    p = tmp_path / "ths.json"
    p.write_text(json.dumps(store), encoding="utf-8")
    out = search_news_by_keyword("房地产", days=3, path=p)
    assert out["status"] == "ok"
    assert out["driver_count"] == 1


def test_build_sector_news_drivers(tmp_path: Path) -> None:
    store = {
        "items": [
            {
                "title": "一般零售消费复苏",
                "published_at": "2026-05-29 08:00:00",
            }
        ]
    }
    p = tmp_path / "news.json"
    p.write_text(json.dumps(store), encoding="utf-8")
    out = build_sector_news_drivers(
        [{"name": "零售业", "change_pct": 2.1}],
        days=3,
        path=p,
    )
    assert "sectors" in out
    assert out["lookback_days"] == 3
