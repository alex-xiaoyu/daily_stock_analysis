# -*- coding: utf-8 -*-

from src.core.cn_index_codes import (
    classify_instrument,
    history_lookup_candidates,
    is_plausible_index_close,
    resolve_index_fetch_code,
)


def test_classify_index_vs_stock() -> None:
    assert classify_instrument("sh000001") == "index"
    assert classify_instrument("000001.SH") == "index"
    assert classify_instrument("000001.SZ") == "stock"
    assert classify_instrument("600519") == "stock"


def test_history_candidates_keep_index_legacy() -> None:
    cands, canonical, kind = history_lookup_candidates("sh000001")
    assert kind == "index"
    assert canonical == "sh000001"
    assert "sh000001" in cands


def test_plausible_index_close() -> None:
    assert is_plausible_index_close(4068.0) is True
    assert is_plausible_index_close(10.93) is False


def test_resolve_index_fetch_code() -> None:
    assert resolve_index_fetch_code("上证指数") == "sh000001"
