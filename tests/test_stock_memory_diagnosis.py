# -*- coding: utf-8 -*-
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from src.services.stock_memory_diagnosis import (
    build_programmatic_diagnosis,
    extract_diagnosis_from_reflection,
    merge_diagnosis_into_facts,
)
from src.services.stock_memory_evaluation import VERDICT_PARTIAL, VERDICT_BASELINE


def test_extract_diagnosis_from_reflection_table() -> None:
    md = """## 4. 错因诊断
| # | 诊断 | 依据 |
|---|------|------|
| 1 | 误判震荡 | 今日涨 2% 突破带 |
"""
    items = extract_diagnosis_from_reflection(md)
    assert len(items) == 1
    assert items[0]["title"] == "误判震荡"


def test_programmatic_partial_has_direction_mismatch() -> None:
    facts = {
        "system_verdict": VERDICT_PARTIAL,
        "system_verdict_label": "部分正确",
        "today_pct": 2.5,
        "evaluation": {
            "verdict": VERDICT_PARTIAL,
            "direction_expected": "flat",
            "today_pct": 2.5,
            "band_pct": 1.5,
            "prediction_text": "观望 减仓",
        },
    }
    items = build_programmatic_diagnosis(facts)
    assert any("方向" in i["title"] or "背离" in i["title"] for i in items)


def test_baseline_explains_no_prediction() -> None:
    facts = {"system_verdict": VERDICT_BASELINE}
    items = build_programmatic_diagnosis(facts)
    assert items and "全量分析" in items[0]["detail"]


def test_merge_prefers_agent_diagnosis() -> None:
    facts = {"system_verdict": VERDICT_PARTIAL, "evaluation": {"verdict": VERDICT_PARTIAL}}
    md = "## 4. 错因诊断\n| 1 | A | B |\n"
    out = merge_diagnosis_into_facts(facts, md)
    assert out.get("error_diagnosis_source") == "reflection_agent"
