# -*- coding: utf-8 -*-

import pytest

from src.services.stock_memory import (
    build_auto_entry_reason,
    normalize_track_pool_item,
    validate_entry_reason,
    add_to_track_pool,
    remove_from_track_pool,
    ENTRY_REASON_MIN_LEN,
)


def test_validate_entry_reason_manual_required():
    assert validate_entry_reason("", required=True, source="manual") is not None
    short = "a" * (ENTRY_REASON_MIN_LEN - 1)
    assert validate_entry_reason(short, required=True, source="manual_pick") is not None
    ok = "a" * ENTRY_REASON_MIN_LEN
    assert validate_entry_reason(ok, required=True, source="manual") is None


def test_normalize_migrates_initial_notes():
    row = normalize_track_pool_item(
        {
            "code": "600519",
            "name": "茅台",
            "initial_notes": "旧备注",
            "status": "watch",
        }
    )
    assert row["notes"] == "旧备注"
    assert "entry_reason" in row
    assert row.get("target_price") is None


def test_build_auto_entry_reason_min_length():
    text = build_auto_entry_reason({"signal_score": 72, "inflow_5d": 1.2}, source="daily_picks_momentum")
    assert len(text) >= ENTRY_REASON_MIN_LEN


def test_add_manual_requires_reason(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "src.services.stock_memory._track_pool_path",
        lambda: tmp_path / "track_pool.json",
    )
    with pytest.raises(ValueError, match="入池理由"):
        add_to_track_pool("600519", "茅台", source="manual", entry_reason="太短")


def test_remove_from_track_pool(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "src.services.stock_memory._track_pool_path",
        lambda: tmp_path / "track_pool.json",
    )
    reason = "a" * ENTRY_REASON_MIN_LEN
    assert add_to_track_pool("600519", "茅台", source="manual", entry_reason=reason)
    assert remove_from_track_pool("600519") is True
    assert remove_from_track_pool("600519") is False
