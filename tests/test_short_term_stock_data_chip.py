# -*- coding: utf-8 -*-

import json
from unittest.mock import patch

from src.services.short_term_stock_data_cache import (
    cached_chip_for_scoring,
    chip_distribution_usable,
    list_candidate_data_gaps,
    merge_chip_into_snapshot,
    stock_data_dir,
)


def test_chip_distribution_usable():
    assert chip_distribution_usable({"profit_ratio": 0.5, "concentration_90": 0.1})
    assert not chip_distribution_usable({"error": "x"})
    assert not chip_distribution_usable(None)


def test_cached_chip_for_scoring(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "src.services.short_term_stock_data_cache._repo_root",
        lambda: tmp_path,
    )
    bar = "2026-05-27"
    code = "600519"
    d = stock_data_dir(bar)
    d.mkdir(parents=True, exist_ok=True)
    payload = {
        "cache_version": 1,
        "code": code,
        "chip_distribution": {"profit_ratio": 0.42, "concentration_90": 0.11},
    }
    (d / f"{code}.json").write_text(json.dumps(payload), encoding="utf-8")
    got = cached_chip_for_scoring(bar, code)
    assert got is not None
    assert got["profit_ratio"] == 0.42


def test_list_candidate_data_gaps_detects_missing_chip(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "src.services.short_term_stock_data_cache._repo_root",
        lambda: tmp_path,
    )
    bar = "2026-05-27"
    code = "600744"
    d = stock_data_dir(bar)
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{code}.json").write_text(
        json.dumps(
            {
                "cache_version": 1,
                "code": code,
                "fund_flow": {"main_net_ratio_pct": 1.2},
                "quote": {"price": 10.0},
            }
        ),
        encoding="utf-8",
    )
    gaps = list_candidate_data_gaps(
        [{"code": code, "name": "test"}],
        bar,
        track_pool_codes=set(),
    )
    assert code in gaps


@patch(
    "src.services.short_term_stock_data_cache.fetch_chip_distribution_dict",
    return_value={"profit_ratio": 0.3, "concentration_90": 0.2},
)
def test_merge_chip_into_snapshot(_mock_fetch, tmp_path, monkeypatch):
    monkeypatch.setattr(
        "src.services.short_term_stock_data_cache._repo_root",
        lambda: tmp_path,
    )
    bar = "2026-05-27"
    code = "002579"
    merge_chip_into_snapshot(bar, code, {"profit_ratio": 0.3, "concentration_90": 0.2})
    got = cached_chip_for_scoring(bar, code)
    assert got is not None
    assert got["profit_ratio"] == 0.3
