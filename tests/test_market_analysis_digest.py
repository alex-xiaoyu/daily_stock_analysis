# -*- coding: utf-8 -*-

from unittest.mock import patch

from src.services.market_analysis_digest import (
    build_board_ladder,
    compute_amount_metrics,
    enrich_indices_with_returns,
    refine_emotion_sub_phase,
)


def test_refine_emotion_sub_phase_retreat() -> None:
    assert refine_emotion_sub_phase(
        "divergence",
        limit_up=71,
        limit_down=64,
        up_ratio=0.28,
        broken_rate=0.47,
        max_boards=5,
    ) in ("退潮初期", "退潮中期", "退潮")


def test_compute_amount_metrics_mom() -> None:
    hist = [
        {"bar_date": "2026-05-28", "total_amount_yi": 30000},
        {"bar_date": "2026-05-29", "total_amount_yi": 33405},
    ]
    m = compute_amount_metrics("2026-05-29", 33405.0, hist)
    assert m["mom_vs_prev_day_pct"] is not None
    assert m["mom_vs_prev_day_pct"] > 0


def test_build_board_ladder() -> None:
    rows = [
        {"code": "600726", "name": "华电", "consecutive_boards": 5, "industry": "电力"},
        {"code": "000539", "name": "粤电力", "consecutive_boards": 3, "industry": "电力"},
    ]
    ladder = build_board_ladder(rows)
    assert ladder["ladder"][0]["boards"] == 5


@patch("src.services.market_analysis_digest.compute_index_snapshot")
def test_enrich_indices_with_returns(mock_snap) -> None:
    mock_snap.return_value = {
        "status": "ok",
        "vs_5d_pct": -1.2,
        "vs_20d_pct": 3.4,
        "ma5": 4100.0,
        "ma10": 4050.0,
        "ma20": 4000.0,
        "ma60": 3900.0,
        "ma_arrangement": "多头排列",
        "support_20d": 3950.0,
        "pressure_20d": 4200.0,
        "price_vs_ma20_pct": 1.7,
    }
    out = enrich_indices_with_returns(
        [{"code": "000001", "name": "上证指数", "status": "ok", "current": 4068}]
    )
    assert out[0]["period_returns"]["vs_5d_pct"] == -1.2
    assert out[0]["technicals"]["ma20"] == 4000.0
