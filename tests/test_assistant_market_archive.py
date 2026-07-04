# -*- coding: utf-8 -*-

from src.services.short_term_assistant_practice import (
    normalize_market_review_title_date,
    save_assistant_market_analysis,
)


def test_skip_archive_when_validation_fails(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(
        "src.services.short_term_assistant_practice._REPO",
        tmp_path,
    )
    monkeypatch.setattr(
        "src.services.short_term_assistant_practice._REPORTS",
        tmp_path / "reports",
    )
    monkeypatch.setattr(
        "src.services.short_term_assistant_practice._DATA_DIR",
        tmp_path / "data" / "short_term_assistant",
    )
    content = (
        "### 一、客观数据\n数据\n### 资金轮动与跷跷板\n"
        "因为所以" * 20
    )
    path = save_assistant_market_analysis(
        message="极致复盘",
        content=content,
        session_id="st-agent:test",
        validation={"ok": False, "errors": ["第三节缺失"]},
    )
    assert path is None


def test_normalize_market_review_title_date() -> None:
    raw = "**极致复盘（2026-06-01）**\n### 一、客观数据"
    out = normalize_market_review_title_date(raw, "2026-06-02")
    assert "2026‑06‑02" in out
