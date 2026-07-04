# -*- coding: utf-8 -*-
from src.services.short_term_stock_data_cache import skill_data_for_llm


def test_skill_data_for_llm_strips_full_html_text():
    raw = {
        "quote": {"price": 10.0},
        "fund_flow": {"main_net_ratio_pct": -5.0},
        "html_pages": {
            "pages": {
                "quote": {
                    "success": True,
                    "title": "t",
                    "text": "x" * 5000,
                }
            }
        },
    }
    out = skill_data_for_llm(raw, text_preview_chars=100)
    assert out is not None
    assert out["quote"]["price"] == 10.0
    summary = out["html_pages_summary"]["quote"]
    assert len(summary["preview"]) <= 101
    assert "text" not in summary
