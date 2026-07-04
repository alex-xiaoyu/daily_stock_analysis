# -*- coding: utf-8 -*-

from src.services.short_term_emotion import EmotionCycleResult
from src.services.short_term_risk import apply_risk_score_adjustment
from src.services.short_term_scoring import ShortTermScore


def _emotion(broken_rate=0.6, max_boards=2):
    return EmotionCycleResult(
        phase="neutral",
        phase_label="中性",
        tomorrow_hint="",
        position_advice="",
        stats={},
        limit_pool_summary={
            "broken_rate": broken_rate,
            "max_boards": max_boards,
        },
    )


def test_risk_penalty_high_broken():
    scores = [
        ShortTermScore("600519", "茅台", 58.0, "C", {}, [], "track_pool"),
    ]
    out, penalty = apply_risk_score_adjustment(
        scores, _emotion(), enabled=True, max_bomb_deduction=8.0
    )
    assert penalty == 8.0
    assert out[0].total == 50.0
