# -*- coding: utf-8 -*-

from unittest.mock import patch

from src.services.short_term_market_facts import build_market_facts_for_chat


@patch("src.services.market_capital_flow_fetch.build_capital_flows_package")
@patch("src.services.market_analysis_digest.enrich_indices_with_returns")
@patch("src.services.short_term_market_facts._fetch_core_indices_live")
def test_market_facts_from_cache(mock_idx, mock_enrich, mock_cap) -> None:
    mock_cap.return_value = {
        "northbound": {"status": "ok", "net_buy_amount_yi": 12.3},
        "market_main_force": {"status": "ok", "main_force_net_yi": -50.0},
        "sector_fund_flow_rank": {"status": "ok"},
    }
    mock_idx.return_value = [
        {
            "code": "000001",
            "name": "上证指数",
            "instrument_type": "index",
            "current": 4068.57,
            "change_pct": -0.73,
            "status": "ok",
        }
    ]
    mock_enrich.side_effect = lambda rows: [
        {**r, "period_returns": {"status": "ok", "vs_5d_pct": -2.1}}
        for r in rows
    ]
    facts = build_market_facts_for_chat("2026-05-29")
    assert facts is not None
    assert facts["market_stats"]["up_count"] == 1542
    assert facts["indices"][0]["instrument_type"] == "index"
    assert facts["limit_pool_summary"]["max_boards"] == 5
    assert "amount_metrics" in facts
    assert "board_ladder" in facts
    assert facts["emotion"].get("sub_phase")
    assert isinstance(facts["missing_fields"], list)
    assert facts.get("capital_flows")
    assert facts.get("logic_seeds")


def test_market_facts_cache_only_skips_live_fetch() -> None:
    facts = build_market_facts_for_chat("2026-05-29", cache_only=True)
    assert facts is not None
    assert facts.get("cache_only") is True
    assert facts["indices"][0]["status"] == "cache_only"
    assert (facts.get("capital_flows") or {}).get("status") == "skipped"
