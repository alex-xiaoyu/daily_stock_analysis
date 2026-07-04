# -*- coding: utf-8 -*-
"""跟踪复盘数据补全。"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from src.services.stock_memory_enrich import (
    _fetch_review_news,
    _fundamental_has_usable_blocks,
    enrich_review_supplemental,
    merge_enrichment_into_facts,
)
from src.config import Config


def test_merge_enrichment_into_facts_appends_gaps():
    facts = {
        "code": "600519",
        "missing_data": [{"key": "prediction", "label": "x", "detail": "y"}],
    }
    enrich = {
        "supplemental": {"realtime": {"price": 100}},
        "enrichment_gaps": [{"key": "chip", "label": "筹码", "detail": "失败"}],
    }
    out = merge_enrichment_into_facts(facts, enrich)
    assert out["supplemental"]["realtime"]["price"] == 100
    keys = {m["key"] for m in out["missing_data"]}
    assert "prediction" in keys
    assert "chip" in keys


def test_fundamental_has_usable_blocks_partial_ok():
    assert _fundamental_has_usable_blocks(
        {"status": "partial", "coverage": {"growth": "ok", "capital_flow": "failed"}}
    )
    assert not _fundamental_has_usable_blocks(
        {"status": "partial", "coverage": {"valuation": "not_supported", "growth": "failed"}}
    )


@patch("src.services.akshare_news_fallback.build_akshare_search_response")
@patch("src.agent.tools.search_tools._handle_search_stock_news")
def test_fetch_review_news_akshare_fallback(mock_search, mock_akshare):
    mock_search.return_value = {"success": False, "error": "SearXNG 429"}
    mock_akshare.return_value = type(
        "R",
        (),
        {
            "success": True,
            "query": "q",
            "provider": "akshare_em",
            "results": [
                type(
                    "Item",
                    (),
                    {
                        "title": "公告",
                        "snippet": "snippet",
                        "url": "http://x",
                        "source": "东财",
                        "published_date": "2026-05-25",
                    },
                )()
            ],
        },
    )()
    cfg = Config()
    out = _fetch_review_news("300442", "润泽科技", config=cfg)
    assert out["success"] is True
    assert out.get("fallback") is True
    assert out["results_count"] == 1


@patch("src.services.stock_memory_enrich.get_config")
@patch("src.agent.tools.search_tools._handle_search_stock_news")
@patch("src.agent.tools.data_tools._handle_get_capital_flow")
@patch("src.agent.tools.data_tools._compact_fundamental_context")
def test_enrich_review_supplemental_fail_open(
    mock_compact,
    mock_capital,
    mock_news,
    mock_get_config,
):
    mock_cfg = Config()
    mock_cfg.stock_memory_reflection_mode = False
    mock_cfg.stock_memory_enrich_data = True
    mock_get_config.return_value = mock_cfg
    mock_capital.return_value = {"status": "ok", "main_net_inflow": 1.0}
    mock_news.return_value = {"success": True, "results": [{"title": "test"}]}
    mock_compact.return_value = {
        "status": "partial",
        "coverage": {"valuation": "ok", "growth": "failed"},
    }

    fetcher = MagicMock()
    fetcher.get_realtime_quote.return_value = None
    fetcher.get_fundamental_context.return_value = {"status": "ok"}

    result = enrich_review_supplemental(
        "600519",
        "贵州茅台",
        fetcher=fetcher,
    )

    assert "supplemental" in result
    assert result["supplemental"].get("capital_flow", {}).get("status") == "ok"
    assert any(g["key"] == "realtime" for g in result["enrichment_gaps"])
    fetcher.get_fundamental_context.assert_called_once()
    kwargs = fetcher.get_fundamental_context.call_args.kwargs
    assert float(kwargs.get("budget_seconds", 0)) >= 45.0
    assert kwargs.get("fetch_timeout_seconds") == 12.0
    assert any(
        g["key"] == "fundamental" and "部分" in g.get("label", "")
        for g in result["enrichment_gaps"]
    )
