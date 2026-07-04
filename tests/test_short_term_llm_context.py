from src.services.short_term_agent import compact_short_term_llm_context


def test_compact_drops_bulk_candidate_lists():
    huge_row = {
        "code": "600001",
        "name": "测试",
        "total": 80.0,
        "signals": [f"s{i}" for i in range(20)],
        "skill_data": {
            "quote": {"price": 10, "change_pct": 5.0, "volume_ratio": 1.2},
            "html_pages_summary": {
                "zjlx": {"success": True, "char_count": 50000, "preview": "x" * 5000},
            },
        },
    }
    ctx = {
        "date": "2026-05-29",
        "bar_date": "2026-05-29",
        "emotion": {"phase": "climax"},
        "selected_candidate_rows": [huge_row],
        "track_pool_scores": [huge_row] * 50,
        "eligible_market_candidates": [huge_row] * 40,
        "fallback_relative_strong_market": [huge_row] * 10,
    }
    compact = compact_short_term_llm_context(ctx)
    assert "eligible_market_candidates" not in compact
    assert len(compact["track_pool_scores"]) <= 20
    assert compact["selected_candidate_rows"][0]["signals"] == [f"s{i}" for i in range(8)]
