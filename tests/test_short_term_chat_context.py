from src.services.short_term_chat_context import build_short_term_chat_memory_snapshot


def test_build_short_term_chat_memory_snapshot_shape():
    snap = build_short_term_chat_memory_snapshot()
    assert "summary_line" in snap
    assert "as_of" in snap
    assert "effective_trading_date" in snap
    assert "market_bar_date" in snap
    assert snap.get("assistant_mode") == "independent_practice"
    assert "review_llm_excerpt" not in snap
    assert "data_roots" in snap
