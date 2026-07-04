# -*- coding: utf-8 -*-

from src.services.short_term_emotion import (
    classify_emotion_cycle,
    summarize_limit_up_pool,
)


def test_summarize_limit_up_pool_empty():
    s = summarize_limit_up_pool([])
    assert s["count"] == 0
    assert s["max_boards"] == 0


def test_classify_ice_chaos():
    stats = {
        "up_count": 800,
        "down_count": 4000,
        "flat_count": 200,
        "limit_up_count": 20,
        "limit_down_count": 30,
    }
    limit = summarize_limit_up_pool(
        [{"code": "000001", "consecutive_boards": 1, "break_count": 0, "industry": "银行"}]
    )
    r = classify_emotion_cycle(stats, limit_summary=limit)
    assert r.phase == "ice_chaos"
    assert "冰点" in r.phase_label


def test_classify_climax():
    stats = {
        "up_count": 3500,
        "down_count": 1200,
        "flat_count": 300,
        "limit_up_count": 80,
        "limit_down_count": 5,
    }
    limit = summarize_limit_up_pool(
        [
            {"code": "600001", "consecutive_boards": 6, "break_count": 0, "industry": "AI"},
            {"code": "600002", "consecutive_boards": 5, "break_count": 1, "industry": "AI"},
        ]
    )
    r = classify_emotion_cycle(stats, limit_summary=limit)
    assert r.phase == "climax"


def test_high_broken_rate_shifts_to_divergence():
    stats = {
        "up_count": 2200,
        "down_count": 2500,
        "flat_count": 300,
        "limit_up_count": 55,
        "limit_down_count": 8,
    }
    rows = [
        {"code": f"60{i:04d}", "consecutive_boards": 2, "break_count": 2, "industry": "X"}
        for i in range(10)
    ]
    limit = summarize_limit_up_pool(rows)
    r = classify_emotion_cycle(stats, limit_summary=limit)
    assert r.phase == "divergence"
