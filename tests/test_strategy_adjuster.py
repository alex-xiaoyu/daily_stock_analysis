# -*- coding: utf-8 -*-

from __future__ import annotations

import json
from pathlib import Path

from src.modules.knowledge_manager import KnowledgeManager
from src.modules.strategy_adjuster import (
    adjust_candidate_rows,
    append_adjustment_history,
    compute_strategy_adjustments,
    enforce_relay_cap_on_selection,
    format_adjustment_report_section,
    format_strategy_display,
    generate_explanation,
    list_adjustment_history,
    persist_strategy_state,
)


def _row(code: str, total: float, key: str, label: str) -> dict:
    return {
        "code": code,
        "name": code,
        "total": total,
        "candidate_type": {"key": key, "label": label},
        "candidate_type_label": label,
    }


def test_compute_lowers_relay_cap_on_bad_winrate(tmp_path: Path) -> None:
    km = KnowledgeManager(tmp_path / "k.json")
    for i in range(3):
        km.add_lesson(
            "2026-05-2" + str(i),
            "高潮",
            "接力",
            0.3,
            "接力连续亏损",
            "减少接力",
            rule="高潮期接力收盘胜率<45%时降至3只",
            eval_date=f"2026-05-3{i}",
        )

    state = compute_strategy_adjustments(
        phase="climax",
        phase_label="高潮",
        participation_mode="light_only",
        broken_rate=0.55,
        bar_date="2026-05-29",
        km=km,
    )
    assert state.max_relay_in_pool <= 3
    assert state.prefer_low_absorb_ratio >= 0.5
    assert any(a.get("rule_id") for a in state.adjustments)


def test_adjust_candidate_rows_penalty(tmp_path: Path) -> None:
    state = compute_strategy_adjustments(
        phase="climax",
        phase_label="高潮",
        participation_mode="light_only",
        bar_date="2026-05-29",
        km=KnowledgeManager(tmp_path / "k2.json"),
    )
    state.score_penalties["relay"] = 10.0
    rows = [
        _row("600001", 80.0, "relay", "接力票"),
        _row("600002", 70.0, "dip_buy", "低吸票"),
    ]
    out = adjust_candidate_rows(rows, state)
    assert out[0]["total"] == 70.0
    assert out[0].get("total_base") == 80.0
    assert out[1]["total"] == 70.0


def test_enforce_relay_cap() -> None:
    state = compute_strategy_adjustments(
        phase="climax",
        phase_label="高潮",
        participation_mode="light_only",
        bar_date="2026-05-29",
        km=KnowledgeManager(Path("/dev/null") / "x.json"),
    )
    state.max_relay_in_pool = 1
    rows = [
        _row("1", 90, "relay", "接力票"),
        _row("2", 80, "relay", "接力票"),
        _row("3", 70, "dip_buy", "低吸票"),
    ]
    capped = enforce_relay_cap_on_selection(rows, state)
    relay_n = sum(
        1 for r in capped if (r.get("candidate_type") or {}).get("key") == "relay"
    )
    assert relay_n <= 1


def test_generate_explanation_and_history(tmp_path: Path) -> None:
    import src.modules.strategy_adjuster as sa_mod

    hist_path = tmp_path / "adjustment_history.json"
    old_hist = sa_mod.ADJUSTMENT_HISTORY_PATH
    sa_mod.ADJUSTMENT_HISTORY_PATH = hist_path
    km = KnowledgeManager(tmp_path / "k.json")
    state = compute_strategy_adjustments(
        phase="climax",
        phase_label="高潮",
        participation_mode="light_only",
        broken_rate=0.55,
        bar_date="2026-05-29",
        km=km,
    )
    rows = [_row("600001", 80, "relay", "接力票")]
    expl = generate_explanation(state, selected_candidate_rows=rows, km=km)
    assert "## 策略调整说明" in expl["markdown"]
    assert expl["params_before"]
    assert expl["params_after"]
    md = format_adjustment_report_section(expl)
    assert "情绪阶段" in md

    persist_strategy_state(state, km=km, explanation=expl, selected_candidate_rows=rows)
    assert len(list_adjustment_history(limit=5)) >= 1
    sa_mod.ADJUSTMENT_HISTORY_PATH = old_hist


def test_persist_and_show_strategy(tmp_path: Path) -> None:
    path = tmp_path / "k.json"
    km = KnowledgeManager(path)
    state = compute_strategy_adjustments(
        phase="divergence",
        phase_label="退潮",
        participation_mode="empty_or_minimal",
        bar_date="2026-05-29",
        km=km,
    )
    persist_strategy_state(state, km=km)
    data = km.load()
    assert data.get("active_strategy")
    text = format_strategy_display(km=km)
    assert "推荐上限" in text
    assert state.max_relay_in_pool == 0
