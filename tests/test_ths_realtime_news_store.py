# -*- coding: utf-8 -*-

import json
from pathlib import Path
from unittest.mock import patch

from src.services.ths_realtime_news_store import (
    filter_items_for_stock,
    merge_items,
    run_fetch_and_store,
)


def test_merge_items_dedup_and_cap() -> None:
    existing = [{"seq": "1", "title": "old", "published_at": "2026-05-28 10:00:00"}]
    new = [
        {"seq": "1", "title": "dup", "published_at": "2026-05-28 11:00:00"},
        {"seq": "2", "title": "new", "published_at": "2026-05-28 12:00:00"},
    ]
    merged = merge_items(existing, new, max_items=10)
    assert len(merged) == 2
    assert merged[0]["seq"] == "2"
    assert merged[1]["title"] == "dup"


def test_filter_items_for_stock(tmp_path: Path) -> None:
    store_path = tmp_path / "ths.json"
    payload = {
        "items": [
            {
                "seq": "a",
                "title": "茅台涨价",
                "digest": "",
                "published_at": "2099-01-01 10:00:00",
                "stocks": [{"code": "600519", "name": "贵州茅台"}],
            },
            {
                "seq": "b",
                "title": "无关",
                "digest": "",
                "published_at": "2099-01-01 09:00:00",
                "stocks": [{"code": "000001", "name": "平安银行"}],
            },
        ]
    }
    store_path.write_text(json.dumps(payload), encoding="utf-8")
    rows = filter_items_for_stock("600519", "贵州茅台", path=store_path)
    assert len(rows) == 1
    assert rows[0]["seq"] == "a"


@patch("src.services.ths_realtime_news_store.fetch_ths_realtime_news")
def test_run_fetch_and_store(mock_fetch, tmp_path: Path) -> None:
    mock_fetch.return_value = [
        {
            "seq": "x1",
            "title": "t",
            "published_at": "2026-05-28 08:00:00",
            "stocks": [],
        }
    ]
    out = run_fetch_and_store(max_pages=1, max_items=50, path=tmp_path / "out.json")
    assert len(out["items"]) == 1
    assert (tmp_path / "out.json").is_file()
