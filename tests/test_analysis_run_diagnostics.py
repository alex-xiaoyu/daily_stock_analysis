# -*- coding: utf-8 -*-

import json
from pathlib import Path

from src.services.analysis_run_diagnostics import AnalysisRunDiagnostics


def test_diagnostics_records_slow_step_and_saves(tmp_path: Path) -> None:
    diag = AnalysisRunDiagnostics(
        run_type="test_run",
        bar_date="2026-05-29",
        slow_step_ms=1,
    )
    with diag.step("fast"):
        pass
    diag.issue("data_gap", "missing x", severity="warning", field="x")
    diag.record_market_facts_gaps(
        {
            "missing_fields": ["capital_flows"],
            "sector_news_drivers": {
                "status": "ok",
                "source": "data/ths_realtime_news.json",
                "sectors": [{"driver_count": 1}, {"driver_count": 0}],
            },
        }
    )
    path = diag.save(base_dir=tmp_path)
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert payload["run_type"] == "test_run"
    assert payload["issue_count"] >= 2
    assert any(i["code"] == "data_gap" for i in payload["issues"])
    assert payload["meta"]["sector_news_drivers"]["sectors_with_news"] == 1
