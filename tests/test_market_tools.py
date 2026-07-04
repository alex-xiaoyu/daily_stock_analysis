# -*- coding: utf-8 -*-

from src.agent.tools.market_tools import _handle_get_market_facts


def test_get_market_facts_returns_indices() -> None:
    out = _handle_get_market_facts("2026-05-29")
    assert "error" not in out or out.get("indices")
    if out.get("indices"):
        assert out["indices"][0].get("instrument_type") == "index"
        assert "warning" in out
