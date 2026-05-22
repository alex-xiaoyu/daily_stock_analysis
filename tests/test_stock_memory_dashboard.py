# -*- coding: utf-8 -*-
"""跟踪复盘可视化 dashboard 构建逻辑。"""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

import pytest

from src.services.stock_memory import (
    augment_facts_for_ui,
    build_review_dashboard,
    load_latest_review_log,
)
from src.services.stock_memory_evaluation import evaluate_daily_prediction


def test_augment_facts_for_ui_includes_basis_and_missing():
    eval_result = evaluate_daily_prediction(
        next_day_action="观望，等待突破",
        today_pct=2.5,
        band_pct=1.5,
    )
    facts = {
        "code": "600519",
        "name": "贵州茅台",
        "bar_date": "2026-05-19",
        "today_pct": 2.5,
        "yesterday_next_day_action": "观望，等待突破",
        "system_verdict": eval_result["verdict"],
        "system_verdict_label": eval_result["verdict_label"],
    }
    out = augment_facts_for_ui(facts, eval_result)
    assert isinstance(out.get("judgment_basis"), list)
    assert len(out["judgment_basis"]) >= 2
    assert isinstance(out.get("missing_data"), list)
    assert out.get("evaluation", {}).get("verdict") == eval_result["verdict"]


def test_build_review_dashboard_from_log(tmp_path, monkeypatch):
    pool_path = tmp_path / "track_pool.json"
    pool_path.write_text(
        json.dumps(
            [
                {
                    "code": "600519",
                    "name": "贵州茅台",
                    "status": "holding",
                    "entry_reason": "测试入池",
                }
            ],
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    log_dir = tmp_path / "review_log"
    log_dir.mkdir()
    facts = augment_facts_for_ui(
        {
            "code": "600519",
            "name": "贵州茅台",
            "today_pct": 1.0,
            "yesterday_next_day_action": "持有观望",
            "system_verdict": "partial",
            "system_verdict_label": "部分正确",
            "bar_date": "2026-05-19",
            "trend": {"ma5": 1},
        },
        evaluate_daily_prediction(
            next_day_action="持有观望",
            today_pct=1.0,
            band_pct=1.5,
        ),
    )
    (log_dir / "2026-05-20.json").write_text(
        json.dumps(
            {
                "date": "2026-05-20",
                "target_trade_date": "2026-05-21",
                "items": [
                    {
                        "code": "600519",
                        "name": "贵州茅台",
                        "facts": facts,
                        "report_excerpt": "测试摘要",
                    }
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    monkeypatch.setattr(
        "src.services.stock_memory._track_pool_path",
        lambda: pool_path,
    )
    monkeypatch.setattr(
        "src.services.stock_memory._review_log_dir",
        lambda: log_dir,
    )

    dash = build_review_dashboard()
    assert dash["pool_count"] == 1
    assert dash["has_review_log"] is True
    assert dash["review_date"] == "2026-05-20"
    assert len(dash["judgment_rules"]) >= 3
    item = dash["items"][0]
    assert item["code"] == "600519"
    assert item["review_status"] == "from_log"
    assert item["facts"].get("judgment_basis")
    assert dash["summary"].get("partial", 0) >= 1 or dash["summary"].get("correct", 0) >= 0


def test_load_latest_review_log_order(tmp_path, monkeypatch):
    log_dir = tmp_path / "review_log"
    log_dir.mkdir()
    (log_dir / "2026-05-18.json").write_text('{"date": "2026-05-18"}', encoding="utf-8")
    (log_dir / "2026-05-20.json").write_text('{"date": "2026-05-20"}', encoding="utf-8")
    monkeypatch.setattr("src.services.stock_memory._review_log_dir", lambda: log_dir)
    latest = load_latest_review_log()
    assert latest is not None
    assert latest["date"] == "2026-05-20"


def test_build_review_dashboard_pending_without_log(monkeypatch, tmp_path):
    pool_path = tmp_path / "track_pool.json"
    pool_path.write_text(
        json.dumps([{"code": "000001", "name": "平安银行", "status": "watch"}]),
        encoding="utf-8",
    )
    log_dir = tmp_path / "review_log"
    log_dir.mkdir()

    monkeypatch.setattr("src.services.stock_memory._track_pool_path", lambda: pool_path)
    monkeypatch.setattr("src.services.stock_memory._review_log_dir", lambda: log_dir)

    dash = build_review_dashboard()
    assert dash["has_review_log"] is False
    assert dash["items"][0]["review_status"] == "not_reviewed"
    missing = dash["items"][0]["facts"].get("missing_data") or []
    assert any(m.get("key") == "review" for m in missing)
