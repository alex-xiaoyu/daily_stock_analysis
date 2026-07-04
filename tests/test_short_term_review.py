from src.services.short_term_review import (
    _build_candidate_type_buckets,
    _infer_candidate_type,
    _merge_candidate_rows,
    _pick_diverse_candidate_rows,
)


def test_infer_candidate_type_relay_for_multi_board():
    row = {
        "breakdown": {"capital_flow": 28, "technical": 11, "chip": 6},
        "signals": ["涨停池", "3连板", "主线板块"],
        "market_snapshot": {"consecutive_boards": 3, "change_pct": 10.0},
    }
    result = _infer_candidate_type(row)
    assert result["label"] == "接力票"


def test_infer_candidate_type_trend_and_dip_buy():
    trend_row = {
        "breakdown": {"capital_flow": 24, "technical": 14, "chip": 5},
        "signals": ["多头趋势", "主线板块"],
        "market_snapshot": {"consecutive_boards": 0, "change_pct": 5.2},
        "skill_data": {"quote": {"volume_ratio": 1.35}},
    }
    dip_buy_row = {
        "breakdown": {"capital_flow": 23, "technical": 8, "chip": 11},
        "signals": ["筹码集中度改善", "获利盘55%"],
        "market_snapshot": {"consecutive_boards": 0, "change_pct": 2.5},
    }
    assert _infer_candidate_type(trend_row)["label"] == "趋势票"
    assert _infer_candidate_type(dip_buy_row)["label"] == "低吸票"


def test_track_pool_stock_without_market_confirmation_is_not_trend():
    row = {
        "source": "track_pool",
        "breakdown": {"capital_flow": 21, "technical": 14, "chip": 6},
        "signals": ["多头趋势"],
        "market_snapshot": {"consecutive_boards": 0, "change_pct": 1.2},
        "skill_data": {"quote": {"volume_ratio": 0.98}},
    }
    result = _infer_candidate_type(row)
    assert result["label"] != "趋势票"
    assert result["label"] == "补涨票"


def test_build_candidate_type_buckets_preserves_two_types():
    rows = _merge_candidate_rows(
        [
            {
                "code": "600001",
                "candidate_type": {"label": "趋势票", "key": "trend"},
                "candidate_type_label": "趋势票",
            },
            {
                "code": "600002",
                "candidate_type": {"label": "接力票", "key": "relay"},
                "candidate_type_label": "接力票",
            },
        ],
        [
            {
                "code": "600001",
                "candidate_type": {"label": "趋势票", "key": "trend"},
                "candidate_type_label": "趋势票",
            }
        ],
    )
    buckets = _build_candidate_type_buckets(rows)
    summary = buckets["summary"]
    assert [item["type"] for item in summary] == ["趋势票", "接力票"]
    assert all(item["count"] == 1 for item in summary)


def test_build_candidate_type_buckets_supports_dip_buy_and_catch_up_dominance():
    rows = [
        {
            "code": "600101",
            "candidate_type": {"label": "低吸票", "key": "dip_buy"},
            "candidate_type_label": "低吸票",
        },
        {
            "code": "600102",
            "candidate_type": {"label": "低吸票", "key": "dip_buy"},
            "candidate_type_label": "低吸票",
        },
        {
            "code": "600103",
            "candidate_type": {"label": "补涨票", "key": "catch_up"},
            "candidate_type_label": "补涨票",
        },
        {
            "code": "600104",
            "candidate_type": {"label": "补涨票", "key": "catch_up"},
            "candidate_type_label": "补涨票",
        },
    ]
    buckets = _build_candidate_type_buckets(rows)
    summary = {item["type"]: item["count"] for item in buckets["summary"]}
    assert summary["低吸票"] == 2
    assert summary["补涨票"] == 2


def test_pick_diverse_candidate_rows_prefers_multiple_types():
    rows = [
        {
            "code": "600201",
            "total": 50.6,
            "candidate_type": {"label": "接力票", "key": "relay"},
            "candidate_type_label": "接力票",
        },
        {
            "code": "600202",
            "total": 50.1,
            "candidate_type": {"label": "接力票", "key": "relay"},
            "candidate_type_label": "接力票",
        },
        {
            "code": "600203",
            "total": 40.2,
            "candidate_type": {"label": "低吸票", "key": "dip_buy"},
            "candidate_type_label": "低吸票",
        },
        {
            "code": "600204",
            "total": 39.9,
            "candidate_type": {"label": "补涨票", "key": "catch_up"},
            "candidate_type_label": "补涨票",
        },
    ]
    picked = _pick_diverse_candidate_rows(rows, max_n=3, min_distinct_types=2)
    picked_types = {row["candidate_type_label"] for row in picked}
    assert "接力票" in picked_types
    assert len(picked_types) >= 2
