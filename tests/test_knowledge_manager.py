# -*- coding: utf-8 -*-

from __future__ import annotations

import json
from pathlib import Path

from src.modules.knowledge_manager import KnowledgeManager


def test_add_lesson_and_summary(tmp_path: Path) -> None:
    path = tmp_path / "strategy_knowledge.json"
    km = KnowledgeManager(path)

    km.add_lesson(
        "2026-05-28",
        "退潮",
        "低吸",
        0.4,
        "接力票次日溢价不足",
        "退潮期减少接力数量",
        rule="退潮期接力收盘胜率<45%时推荐上限降至5只",
        eval_date="2026-05-29",
        report_file="short_term_review_20260528.md",
    )

    data = json.loads(path.read_text(encoding="utf-8"))
    assert len(data["lessons"]) == 1
    assert data["lessons"][0]["date"] == "2026-05-28"
    assert data["lessons"][0]["win_rate"] == 0.4

    summary = km.build_summary(max_chars=800)
    assert "退潮" in summary
    assert "接力" in summary or "低吸" in summary

    found = km.find_lesson(signal_date="2026-05-28", eval_date="2026-05-29")
    assert found is not None
    assert found.get("rule")


def test_build_summary_empty(tmp_path: Path) -> None:
    km = KnowledgeManager(tmp_path / "empty.json")
    text = km.build_summary()
    assert "暂无" in text


def test_master_playbook_summary(tmp_path: Path) -> None:
    path = tmp_path / "strategy_knowledge.json"
    path.write_text(
        json.dumps(
            {
                "version": 1,
                "master_selection_playbook": {
                    "mandate_short": "只做龙头与正宗题材",
                    "core_philosophy": "情绪周期为王",
                    "selection_system": {"一级过滤": ["放量"], "禁做": ["高位接力"]},
                    "stage_based_strategy": {"退潮期": "极轻仓"},
                },
                "lessons": [],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    km = KnowledgeManager(path)
    summary = km.build_summary(max_chars=800)
    assert "游资选票心法" in summary
    assert "只做龙头" in summary
    assert "情绪周期为王" in summary
