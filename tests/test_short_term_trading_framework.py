# -*- coding: utf-8 -*-

from src.services.short_term_emotion import classify_emotion_cycle
from src.services.short_term_trading_framework import (
    build_trading_framework,
    participation_mode_for_phase,
)


def test_participation_mode_mapping():
    assert participation_mode_for_phase("ice_chaos") == "empty_or_minimal"
    assert participation_mode_for_phase("climax") == "light_only"
    assert participation_mode_for_phase("startup") == "full"


def test_ice_chaos_emotion_has_empty_framework():
    stats = {
        "up_count": 100,
        "down_count": 4000,
        "flat_count": 100,
        "limit_up_count": 10,
        "limit_down_count": 30,
    }
    em = classify_emotion_cycle(stats, limit_summary={"count": 5, "max_boards": 1})
    assert em.phase == "ice_chaos"
    assert em.participation_mode == "empty_or_minimal"
    assert em.trading_framework is not None
    assert em.trading_framework["position_caps"]["max_total_position_pct"] == 5


def test_climax_framework_caps():
    fw = build_trading_framework(
        phase="climax",
        phase_label="高潮",
        limit_summary={"count": 60, "max_boards": 6, "broken_rate": 0.2},
        stats={"limit_up_count": 60},
    )
    assert fw["participation_mode"] == "light_only"
    assert fw["position_caps"]["max_total_position_pct"] == 20
    assert fw["position_caps"]["max_single_position_pct"] == 10
    assert fw["max_recommendations"] == 7
    assert fw["primary_play_style"] in ("mixed_low_absorb_primary", "low_absorb")
    assert fw["version"] == "2.0"
    assert any("弱转强" in s["label"] for s in fw["strategies"])


def test_fermentation_startup_play_style():
    fw = build_trading_framework(
        phase="startup",
        phase_label="发酵/主升",
        limit_summary={"count": 40, "max_boards": 4, "broken_rate": 0.2},
        stats={"limit_up_count": 100},
    )
    assert fw["primary_play_style"] == "relay"
    assert fw["max_recommendations"] == 10


def test_max_recommendations_for_climax():
    from src.services.short_term_trading_framework import max_recommendations_for_mode

    assert max_recommendations_for_mode("light_only", 10) == 7
    assert max_recommendations_for_mode("empty_or_minimal", 10) == 5
    assert max_recommendations_for_mode("full", 10) == 10
