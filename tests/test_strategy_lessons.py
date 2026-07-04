# -*- coding: utf-8 -*-

from __future__ import annotations

from datetime import date
from pathlib import Path
from unittest.mock import MagicMock, patch

from src.modules.knowledge_manager import KnowledgeManager
from src.services import strategy_lessons as sl


SAMPLE_REPORT = """# 短线日复盘

> 技术面基准日：2026-05-28  |  生成：2026-05-28 18:00

## LLM 短线复盘与操作建议

**一、今天（2026-05-28）大盘总结**
- 情绪阶段：退潮

**二、明天（2026-05-29）推荐个股**

| 优先级 | 代码 | 名称 | 总分 | 类型 | 打法 | 买点触发 | 仓位 | 止损 | 止盈 | 禁做条件 | 核心理由 |
|--------|------|------|------|------|------|----------|------|------|------|----------|----------|
| 1 | 600172 | 黄河旋风 | 70 | 接力票 | 接力 | 突破 | 3% | -1.5% | +8% | 禁追 | 测试 |
| 2 | 600519 | 贵州茅台 | 68 | 趋势票 | 低吸 | 回踩 | 3% | -1.5% | +8% | 禁追 | 测试 |

"""


def test_extract_codes_and_eval_date() -> None:
    codes = sl.extract_short_term_reco_codes(SAMPLE_REPORT)
    assert codes == ["600172", "600519"]
    rows = sl.extract_reco_rows(SAMPLE_REPORT)
    assert rows[0]["play_style"] == "接力"
    assert sl._dominant_play_style(rows) == "接力"
    ev = sl.eval_date_for_signal_bar(date(2026, 5, 28))
    assert ev.weekday() < 5


def test_generate_lesson_skips_pending(tmp_path: Path, monkeypatch) -> None:
    reports = tmp_path / "reports"
    reports.mkdir()
    (reports / "short_term_review_20260528.md").write_text(
        SAMPLE_REPORT, encoding="utf-8"
    )

    monkeypatch.setattr(sl, "_REPORTS", reports)
    monkeypatch.setattr(
        sl,
        "get_effective_trading_date",
        lambda market="cn": date(2026, 5, 28),
    )

    validation = sl.validate_report_recommendations(
        reports / "short_term_review_20260528.md"
    )
    assert validation is not None
    assert validation.get("pending") is True

    km = KnowledgeManager(tmp_path / "knowledge.json")
    entry = sl.generate_lesson_from_validation(validation, km=km)
    assert entry is None


def test_generate_lesson_with_mock_llm(tmp_path: Path, monkeypatch) -> None:
    reports = tmp_path / "reports"
    reports.mkdir()
    (reports / "short_term_review_20260528.md").write_text(
        SAMPLE_REPORT, encoding="utf-8"
    )

    monkeypatch.setattr(sl, "_REPORTS", reports)
    monkeypatch.setattr(
        sl,
        "get_effective_trading_date",
        lambda market="cn": date(2026, 5, 30),
    )

    validation = {
        "signal_date": "2026-05-28",
        "eval_date": "2026-05-29",
        "report_file": "short_term_review_20260528.md",
        "pending": False,
        "stage_from_report": "退潮",
        "stage_from_json": "",
        "play_style_dominant": "接力",
        "close_win_rate": 0.5,
        "discipline_win_rate": 0.5,
        "codes": ["600172", "600519"],
        "outcomes": [
            {
                "code": "600172",
                "status": "ok",
                "close_chg_pct": 1.0,
                "tradable": True,
                "day_return_pct": 0.5,
            },
            {
                "code": "600519",
                "status": "ok",
                "close_chg_pct": -0.5,
                "tradable": False,
            },
        ],
    }

    analyzer = MagicMock()
    analyzer.is_available.return_value = True
    analyzer.generate_text.return_value = (
        '{"stage":"退潮","type":"接力","lesson":"接力胜率一般",'
        '"suggestion":"优先低吸","rule":"退潮禁中后排接力"}'
    )

    km = KnowledgeManager(tmp_path / "knowledge.json")

    with patch("src.analyzer.GeminiAnalyzer", return_value=analyzer):
        entry = sl.generate_lesson_from_validation(validation, km=km)

    assert entry is not None
    assert entry["stage"] == "退潮"
    assert "接力" in entry["lesson"] or entry["lesson"]
    assert km.find_lesson(signal_date="2026-05-28", eval_date="2026-05-29")


def test_chat_snapshot_includes_knowledge(tmp_path: Path, monkeypatch) -> None:
    from src.services import short_term_chat_context as ctx

    km = KnowledgeManager(tmp_path / "k.json")
    km.add_lesson(
        "2026-05-27",
        "高潮",
        "接力",
        0.35,
        "高潮接力溢价回落",
        "减少追高",
        rule="高潮接力胜率<45%时减至7只",
        eval_date="2026-05-28",
    )

    monkeypatch.setattr(ctx, "KnowledgeManager", lambda: km)
    monkeypatch.setattr(
        ctx,
        "_latest_glob",
        lambda pattern: None,
    )
    monkeypatch.setattr(
        ctx,
        "get_effective_trading_date",
        lambda market="cn": __import__("datetime").date(2026, 5, 29),
    )

    snap = ctx.build_short_term_chat_memory_snapshot()
    assert "strategy_knowledge_summary" in snap
    assert "高潮" in snap["strategy_knowledge_summary"]
