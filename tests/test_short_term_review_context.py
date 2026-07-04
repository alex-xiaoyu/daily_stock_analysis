# -*- coding: utf-8 -*-

from src.services.short_term_review_context import build_short_term_review_context


def test_build_short_term_review_context_from_report_md() -> None:
    ctx = build_short_term_review_context()
    assert "status" in ctx
    assert ctx.get("llm_excerpt") == ""
    assert ctx.get("do_not_copy_recommendations") is True
    assert "note" in ctx
    if ctx.get("report_file"):
        assert "short_term_review" in ctx["report_file"]
